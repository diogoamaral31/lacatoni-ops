"""PE-608: o comercial revê e confirma o rascunho do agente (ADR-0007).

- Só o comercial a quem o pedido foi atribuído o edita, confirma ou descarta (`CONFIRMAR_PEDIDO`). A administração vê-os
  todos (`VER_PEDIDOS`), mas não os confirma. Um email de uma caixa pessoal só existe para o dono da caixa.
- Cada escrita leva a revisão que a pessoa viu. Se o rascunho mudou entretanto, é um conflito, e nada se grava.
- A confirmação corre numa só transação, em nome do comercial: a proposta e a versão (pela triagem), as linhas (pela
  grelha), os pedidos de artigo (com a pesquisa registada) e as tarefas de Design. Uma falha desfaz tudo.
- O preço da tabela escolhe o escalão pela quantidade do artigo todo, a mesma que o comercial viu no rascunho."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from lacatoni_ops import catalogo as cat
from lacatoni_ops import comercial as com
from lacatoni_ops import design
from lacatoni_ops import ingestao as ing
from lacatoni_ops.interpretacao import FLAG_AGENTE
from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import VE_TODOS_OS_PEDIDOS, Acao, Utilizador, exigir, pode
from lacatoni_ops.platform.calendario import FECHO, LISBOA
from lacatoni_ops.platform.flags import is_enabled

from .estados import EstadoPedido
from .fase import fases
from .prazo import interpretar_prazo
from .resolucao import LinhaResolvida, briefing, preco_da_tabela, preco_sugerido

QTD_MAX = 100_000
DESCARTAVEIS = (EstadoPedido.RASCUNHO_PRONTO, EstadoPedido.NAO_PEDIDO, EstadoPedido.FALHOU)
_VISIVEL = ("EXISTS (SELECT 1 FROM mensagem_caixa mc JOIN caixa_pasta cp ON cp.id = mc.pasta_id JOIN caixa_email ce"
            " ON ce.id = cp.caixa_id WHERE mc.mensagem_id = p.mensagem_id AND (ce.tipo = 'PARTILHADA' OR ce.dono_id = %s))")
_COLS_LINHA = ("ordem", "descricao", "molde_texto", "malha_texto", "cores_texto", "personalizacao", "quantidades",
               "decisao", "molde", "malha", "cor", "sku_codigo", "candidatos", "briefing", "motivo_nao_reutilizar",
               "preco_unit", "preco_origem")


class RascunhoDesatualizado(com.Conflito):
    """O rascunho mudou desde que a pessoa o viu."""


class ConfirmacaoBloqueada(ValueError):
    def __init__(self, bloqueios: list[str]) -> None:
        super().__init__("ainda não se pode confirmar: " + "; ".join(bloqueios))
        self.bloqueios = bloqueios


@dataclass(frozen=True)
class AlteracaoLinhaPedido:
    """O que o comercial muda numa linha do rascunho (`None` = fica como está)."""

    ordem: int
    decisao: str | None = None                    # existente | novo
    sku_codigo: str | None = None                 # o artigo existente: AA+XX+molde+malha+cores (13)
    molde: str | None = None
    malha: str | None = None
    cor: str | None = None                        # duas cores (4)
    quantidades: tuple[tuple[str, int], ...] | None = None   # (código do tamanho, quantidade)
    preco_unit: Decimal | None = None
    motivo_nao_reutilizar: str | None = None
    briefing: str | None = None


def agente_ligado(conn: psycopg.Connection) -> bool:
    return is_enabled(conn, FLAG_AGENTE)


def _visibilidade(u: Utilizador) -> tuple[str, list[object]]:
    exigir(u, Acao.VER_PEDIDOS)
    if u.papeis & VE_TODOS_OS_PEDIDOS:
        return _VISIVEL, [u.id]
    return f"p.comercial_id = %s AND {_VISIVEL}", [u.id, u.id]


def listar_pedidos(conn: psycopg.Connection, u: Utilizador, *, limite: int = 200) -> list[dict[str, Any]]:
    onde, args = _visibilidade(u)
    rows = conn.execute(
        "SELECT p.id, p.estado, p.classe, m.assunto, m.remetente, m.recebida_em,"  # noqa: S608 - `onde` é texto fixo
        " c.nome, u.nome, p.proposta_id,"
        " (SELECT count(*) FROM pedido_agente_linha l WHERE l.pedido_id = p.id), p.criado_em"
        " FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id JOIN utilizador u ON u.id = p.comercial_id"
        f" LEFT JOIN cliente c ON c.id = p.cliente_id WHERE {onde}"
        " ORDER BY (p.estado = 'rascunho_pronto') DESC, p.criado_em DESC, p.id DESC LIMIT %s", [*args, limite]).fetchall()
    fs = fases(conn, [r[8] for r in rows if r[8] is not None])
    return [{"id": r[0], "estado": r[1], "classe": r[2], "assunto": r[3], "remetente": r[4], "recebida_em": r[5],
             "cliente": r[6], "comercial": r[7], "proposta_id": r[8], "linhas": r[9], "criado_em": r[10],
             "fase": fs.get(r[8]) if r[8] is not None else None} for r in rows]


def pedidos_das_mensagens(conn: psycopg.Connection, u: Utilizador, mensagem_ids: Sequence[int]
                          ) -> dict[int, dict[str, Any]]:
    """PE-612: o pedido de cada mensagem (para a triagem ligar a ele), só os que `u` pode abrir. Uma consulta."""
    if not mensagem_ids or not pode(u, Acao.VER_PEDIDOS) or not agente_ligado(conn):
        return {}
    onde, args = _visibilidade(u)
    rows = conn.execute(
        f"SELECT p.mensagem_id, p.id, p.classe, p.estado FROM pedido_agente p WHERE p.mensagem_id = ANY(%s) AND {onde}",  # noqa: S608
        [list(mensagem_ids), *args]).fetchall()
    return {int(r[0]): {"id": int(r[1]), "classe": r[2], "estado": r[3]} for r in rows}


def _prazo(texto: str | None) -> date | None:
    """A data do prazo que o cliente escreveu (dia de hoje em Lisboa), ou None."""
    return interpretar_prazo(texto, hoje=datetime.now(LISBOA).date())


def _cabecalho(conn: psycopg.Connection, pedido_id: int, onde: str, args: list[object], *,
               bloquear: bool = False) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.id, p.estado, p.revisao, p.comercial_id, p.mensagem_id,"  # noqa: S608 - `onde` é texto fixo
        " p.cliente_id, p.cliente_via, p.proposta_id,"
        " p.classe, p.confianca, p.motivo, p.prazo_texto, p.notas_design, p.modelo FROM pedido_agente p"
        f" WHERE p.id = %s AND {onde}{' FOR UPDATE OF p' if bloquear else ''}",
        [pedido_id, *args]).fetchone()
    if row is None:
        raise LookupError(f"pedido {pedido_id} não existe")
    chaves = ("id", "estado", "revisao", "comercial_id", "mensagem_id", "cliente_id", "cliente_via", "proposta_id",
              "classe", "confianca", "motivo", "prazo_texto", "notas_design", "modelo")
    return dict(zip(chaves, row, strict=True))


def _linhas(conn: psycopg.Connection, pedido_id: int) -> list[dict[str, Any]]:
    return [dict(zip(_COLS_LINHA, r, strict=True)) for r in conn.execute(
        f"SELECT {', '.join(_COLS_LINHA)} FROM pedido_agente_linha WHERE pedido_id = %s ORDER BY ordem",  # noqa: S608
        (pedido_id,))]


def bloqueios(pedido: dict[str, Any], linhas: list[dict[str, Any]]) -> list[str]:
    """O que ainda falta decidir antes de confirmar. Vazio = pode confirmar-se."""
    falta: list[str] = []
    if pedido["cliente_id"] is None:
        falta.append("escolhe o cliente")
    if not linhas:
        falta.append("o pedido não tem linhas: trata o email na triagem e descarta o pedido")
    for li in linhas:
        n = f"linha {li['ordem']}"
        if li["decisao"] == "por_decidir":
            falta.append(f"{n}: decide se é um artigo existente ou novo")
        elif li["decisao"] == "existente" and not li["sku_codigo"]:
            falta.append(f"{n}: escolhe o artigo")
        elif li["decisao"] == "novo":
            if li["candidatos"] and not li["motivo_nao_reutilizar"]:
                falta.append(f"{n}: há artigos parecidos: indica o motivo de não reutilizar nenhum")
            if not li["briefing"]:
                falta.append(f"{n}: falta o briefing para a Design")
        if not li["cor"]:
            falta.append(f"{n}: falta a cor")
        if not li["quantidades"] or any(not q.get("codigo") for q in li["quantidades"]):
            falta.append(f"{n}: faltam os tamanhos")
        if li["preco_unit"] is None:
            falta.append(f"{n}: sem preço na tabela: escreve o preço")
    return falta


def ler_pedido(conn: psycopg.Connection, u: Utilizador, pedido_id: int) -> dict[str, Any]:
    onde, args = _visibilidade(u)
    p = _cabecalho(conn, pedido_id, onde, args)
    m = conn.execute("SELECT assunto, remetente, recebida_em, corpo FROM mensagem WHERE id = %s",
                     (p["mensagem_id"],)).fetchone()
    cliente = conn.execute("SELECT nome FROM cliente WHERE id = %s", (p["cliente_id"],)).fetchone()
    proposta = conn.execute("SELECT numero FROM proposta WHERE id = %s", (p["proposta_id"],)).fetchone()
    prazo = _prazo(p["prazo_texto"])
    nomes = cat.Nomes(conn)
    linhas = _linhas(conn, pedido_id)
    falta = bloqueios(p, linhas) if p["estado"] == EstadoPedido.RASCUNHO_PRONTO else []
    dono = p["comercial_id"] == u.id and pode(u, Acao.CONFIRMAR_PEDIDO)
    edita = dono and p["estado"] == EstadoPedido.RASCUNHO_PRONTO
    return {**{k: v for k, v in p.items() if k not in ("mensagem_id", "comercial_id")},
            "cliente": cliente[0] if cliente else None,
            "prazo": prazo.isoformat() if prazo else None,
            "proposta_numero": proposta[0] if proposta else None,
            "fase": fases(conn, [p["proposta_id"]]).get(p["proposta_id"]) if p["proposta_id"] else None,
            "mensagem": {"assunto": m[0], "remetente": m[1], "recebida_em": m[2], "corpo": m[3]} if m else None,
            "linhas": [{**li, "preco_unit": None if li["preco_unit"] is None else str(li["preco_unit"]),
                        "nomes": {"molde": nomes.nome("molde", li["molde"]) if li["molde"] else None,
                                  "malha": nomes.nome("malha", li["malha"]) if li["malha"] else None}}
                       for li in linhas],
            "bloqueios": falta, "pode_editar": edita, "pode_confirmar": edita and not falta,
            "pode_descartar": dono and p["estado"] in DESCARTAVEIS}


def estado_do_pedido(conn: psycopg.Connection, u: Utilizador, pedido_id: int) -> dict[str, Any]:
    onde, args = _visibilidade(u)
    p = _cabecalho(conn, pedido_id, onde, args)
    return {"estado": p["estado"], "revisao": p["revisao"], "proposta_id": p["proposta_id"]}


def _abrir(conn: psycopg.Connection, pedido_id: int, autor: Utilizador, revisao: int,
           estados: Sequence[str] = (EstadoPedido.RASCUNHO_PRONTO,)) -> dict[str, Any]:
    """Dentro da transação: o pedido bloqueado, do autor, num estado que se altera e na revisão que o autor viu."""
    exigir(autor, Acao.CONFIRMAR_PEDIDO)
    p = _cabecalho(conn, pedido_id, f"p.comercial_id = %s AND {_VISIVEL}", [autor.id, autor.id], bloquear=True)
    if p["estado"] == EstadoPedido.CONFIRMADO:
        raise com.Conflito(f"o pedido já foi confirmado (proposta {p['proposta_id']})")
    if p["estado"] not in estados:
        raise com.Conflito(f"o pedido está {p['estado']}: já não se altera")
    if p["revisao"] != revisao:
        raise RascunhoDesatualizado("o rascunho mudou entretanto: recarrega antes de gravar")
    return p


def _prefixos(conn: psycopg.Connection, cliente_id: int | None) -> Sequence[str] | None:
    return (com.prefixos_do_cliente(conn, cliente_id) or None) if cliente_id is not None else None


def _variante_existe(conn: psycopg.Connection, nivel_cor: str) -> str | None:
    """Um código completo (com tamanho) do artigo, se existir no catálogo."""
    _, cands = cat.pesquisar_artigos(conn, texto=nivel_cor, limite=50)
    return next((c.codigo for c in cands if c.codigo.startswith(nivel_cor)), None)


def _aplicar(conn: psycopg.Connection, li: dict[str, Any], a: AlteracaoLinhaPedido, nomes: cat.Nomes,
             p: dict[str, Any], cliente: str, *, autor: Utilizador, mudou_cliente: bool = False) -> dict[str, Any]:
    novo = dict(li)
    if a.decisao is not None:
        if a.decisao not in ("existente", "novo"):
            raise ValueError("a decisão é existente ou novo")
        novo["decisao"] = a.decisao
        if a.decisao == "novo":
            novo["sku_codigo"] = None
    if a.sku_codigo:
        codigo = a.sku_codigo.strip().upper()
        if a.decisao == "novo":                  # escolher um artigo é dizer que é existente
            raise ValueError(f"linha {li['ordem']}: um artigo novo não leva o código de um existente")
        if len(codigo) != 13 or cat.decompor(codigo + "XX") is None or _variante_existe(conn, codigo) is None:
            raise ValueError(f"o artigo {codigo} não existe no catálogo")
        novo.update(decisao="existente", sku_codigo=codigo, molde=codigo[4:7], malha=codigo[7:9], cor=codigo[9:13],
                    candidatos=[])
    for campo, catalogo in (("molde", "molde"), ("malha", "malha")):
        valor = getattr(a, campo)
        if valor is not None:
            if not nomes.existe(catalogo, valor.strip().upper()):
                raise ValueError(f"{catalogo} inexistente ou inativo: {valor}")
            novo[campo] = valor.strip().upper()
    if a.cor is not None:
        cor = a.cor.strip().upper()
        if len(cor) != 4 or not (nomes.existe("cor", cor[:2]) and nomes.existe("cor", cor[2:])):
            raise ValueError(f"cor inválida: {a.cor} (duas cores do catálogo, ex.: AZBR)")
        novo["cor"] = cor
    if a.quantidades is not None:
        codigos = [c.strip().upper() for c, _ in a.quantidades]
        if not codigos or len(set(codigos)) != len(codigos):
            raise ValueError("indica os tamanhos, cada um uma vez")
        for c, (_, q) in zip(codigos, a.quantidades, strict=True):
            if not nomes.existe("tamanho", c):
                raise ValueError(f"tamanho inexistente: {c}")
            if not 1 <= q <= QTD_MAX:
                raise ValueError(f"quantidade inválida: {q}")
        novo["quantidades"] = [{"tamanho": nomes.nome("tamanho", c), "quantidade": q, "codigo": c}
                               for c, (_, q) in zip(codigos, a.quantidades, strict=True)]
    if novo["decisao"] == "novo" and li["decisao"] != "novo":    # passou a novo: os parecidos e o briefing
        total, cands = cat.pesquisar_artigos(conn, molde=novo["molde"], malha=novo["malha"],
                                             cor=(novo["cor"] or "")[:2] or None,
                                             prefixos=_prefixos(conn, p["cliente_id"]), limite=10)
        novo["candidatos"] = sorted({c.codigo[:13] for c in cands}) if total else []
        if not novo["briefing"]:
            r = LinhaResolvida(li["ordem"], molde=novo["molde"], malha=novo["malha"])
            novo["briefing"] = briefing({**novo, "quantidades": novo["quantidades"]}, r, nomes, cliente, p)
    if a.preco_unit is not None:
        if a.preco_unit <= 0:
            raise ValueError("o preço tem de ser maior que zero")
        novo["preco_unit"], novo["preco_origem"] = a.preco_unit.quantize(Decimal("0.01")), "humano"
    elif novo["preco_origem"] != "humano" and (mudou_cliente or any(
            novo[k] != li[k] for k in ("quantidades", "sku_codigo", "molde", "malha", "cor"))):
        novo["preco_unit"], novo["preco_origem"] = preco_sugerido(
            conn, para=autor, cliente_id=p["cliente_id"], molde=novo["molde"], malha=novo["malha"], cor=novo["cor"],
            sku_codigo=novo["sku_codigo"], total=sum(int(q["quantidade"]) for q in novo["quantidades"]))
    if a.motivo_nao_reutilizar is not None:
        novo["motivo_nao_reutilizar"] = a.motivo_nao_reutilizar.strip()[:500] or None
    if a.briefing is not None:
        novo["briefing"] = a.briefing.strip()[:4000]
    return novo


def editar_rascunho(conn: psycopg.Connection, *, pedido_id: int, autor: Utilizador, revisao: int,
                    cliente_id: int | None = None, linhas: Sequence[AlteracaoLinhaPedido] = ()) -> int:
    """Grava o que o comercial mudou, tudo ou nada. Devolve a revisão nova."""
    with conn.transaction():
        p = _abrir(conn, pedido_id, autor, revisao)
        mudou_cliente = cliente_id is not None and cliente_id != p["cliente_id"]
        if cliente_id is not None:
            if conn.execute("SELECT 1 FROM cliente WHERE id = %s AND ativo", (cliente_id,)).fetchone() is None:
                raise ValueError("cliente inexistente ou inativo")
            conn.execute("UPDATE pedido_agente SET cliente_id = %s, cliente_via = 'humano' WHERE id = %s",
                         (cliente_id, pedido_id))
            p["cliente_id"] = cliente_id
        atuais = {li["ordem"]: li for li in _linhas(conn, pedido_id)}
        nome = conn.execute("SELECT nome FROM cliente WHERE id = %s", (p["cliente_id"],)).fetchone()
        nomes = cat.Nomes(conn)
        if falta := sorted({a.ordem for a in linhas} - atuais.keys()):
            raise ValueError(f"a linha {falta[0]} não existe")
        # outro cliente: as sugestões de preço praticado das outras linhas também mudam
        resto = [AlteracaoLinhaPedido(o) for o in atuais if mudou_cliente and o not in {a.ordem for a in linhas}]
        for a in (*linhas, *resto):
            n = _aplicar(conn, atuais[a.ordem], a, nomes, p, str(nome[0]) if nome else "cliente por identificar",
                         autor=autor, mudou_cliente=mudou_cliente)
            conn.execute(
                "UPDATE pedido_agente_linha SET decisao = %s, molde = %s, malha = %s, cor = %s, sku_codigo = %s,"
                " candidatos = %s, briefing = %s, motivo_nao_reutilizar = %s, quantidades = %s, preco_unit = %s,"
                " preco_origem = %s WHERE pedido_id = %s AND ordem = %s",
                (n["decisao"], n["molde"], n["malha"], n["cor"], n["sku_codigo"], Jsonb(n["candidatos"]),
                 n["briefing"], n["motivo_nao_reutilizar"], Jsonb(n["quantidades"]), n["preco_unit"],
                 n["preco_origem"], pedido_id, a.ordem))
        row = conn.execute("UPDATE pedido_agente SET revisao = revisao + 1, atualizado_em = now() WHERE id = %s"
                           " RETURNING revisao", (pedido_id,)).fetchone()
        return int(row[0])  # type: ignore[index]


def confirmar_pedido(conn: psycopg.Connection, *, pedido_id: int, autor: Utilizador, revisao: int) -> int:
    """Cria a proposta do rascunho, em nome do comercial. Devolve o id da proposta."""
    with conn.transaction():
        p = _abrir(conn, pedido_id, autor, revisao)
        linhas = _linhas(conn, pedido_id)
        if falta := bloqueios(p, linhas):
            raise ConfirmacaoBloqueada(falta)
        pid = ing.criar_proposta_de_mensagem(conn, mensagem_id=p["mensagem_id"], cliente_id=p["cliente_id"],
                                             autor=autor)
        # now() é a hora do início desta transação: uma proposta de outra altura quer dizer que o email (ou a conversa)
        # já tinha proposta, e o rascunho não se junta a ela sem uma pessoa ver
        nova = conn.execute("SELECT criada_em = now() FROM proposta WHERE id = %s", (pid,)).fetchone()
        if not (nova and nova[0]):
            raise com.Conflito(f"este email já pertence à proposta {pid}: trata-o aí e descarta o pedido")
        vid = int(conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s", (pid,)).fetchone()[0])  # type: ignore[index]
        rev = com.revisao_da_versao(conn, vid)
        prefixos = _prefixos(conn, p["cliente_id"])
        prazo = _prazo(p["prazo_texto"])            # PE-609: a Design recebe a data; no briefing fica o texto
        prazo_design = datetime.combine(prazo, FECHO, tzinfo=LISBOA) if prazo else None
        for li in linhas:
            qtds = {str(q["codigo"]): int(q["quantidade"]) for q in li["quantidades"]}
            if li["decisao"] == "existente":
                codigo = _variante_existe(conn, li["sku_codigo"])
                if codigo is None:
                    raise ValueError(f"linha {li['ordem']}: o artigo {li['sku_codigo']} já não existe no catálogo")
                ids, rev = com.adicionar_grelha(conn, versao_id=vid, autor=autor, revisao=rev, cor=li["cor"],
                                                preco_unit=li["preco_unit"], quantidades=qtds,
                                                sku_id=cat.garantir_sku(conn, codigo))
            else:
                pesquisa = cat.pesquisar_e_registar(conn, utilizador_id=autor.id, molde=li["molde"], malha=li["malha"],
                                                    cor=li["cor"][:2], prefixos=prefixos)
                pedido_artigo = cat.criar_pedido_artigo(
                    conn, pesquisa_id=pesquisa.id, descricao=li["descricao"] or li["briefing"].split("\n", 1)[0],
                    criado_por=autor.id, molde=li["molde"], malha=li["malha"],
                    cores=list(dict.fromkeys((li["cor"][:2], li["cor"][2:]))),
                    motivo_nao_reutilizar=li["motivo_nao_reutilizar"])
                ids, rev = com.adicionar_grelha(conn, versao_id=vid, autor=autor, revisao=rev, cor=li["cor"],
                                                preco_unit=li["preco_unit"], quantidades=qtds,
                                                pedido_artigo_id=pedido_artigo)
                design.criar_tarefa(conn, proposta_id=pid, pedido_artigo_id=pedido_artigo, briefing=li["briefing"],
                                    autor=autor, prazo=prazo_design)
            if li["preco_origem"] in ("humano", "praticado") and li["molde"] and li["malha"] and preco_da_tabela(
                    conn, molde=li["molde"], sku_codigo=li["sku_codigo"], total=sum(qtds.values())) is None:
                com.registar_preco_praticado(conn, proposta_id=pid, molde=li["molde"], malha=li["malha"], cor=li["cor"],
                                             preco=li["preco_unit"], autor=autor)    # PE-614: para a próxima vez
            if li["preco_origem"] == "tabela":           # a ligação à tabela fica, com o escalão do rascunho
                for lid in ids:
                    s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=autor, em=date.today(),
                                                    qtd_escalao=sum(qtds.values()))
                    if s is None or s.valor != li["preco_unit"]:
                        raise com.Conflito(f"linha {li['ordem']}: a tabela de preços mudou desde o rascunho:"
                                           " revê o preço")
                rev = com.revisao_da_versao(conn, vid)
        conn.execute("UPDATE pedido_agente SET estado = 'confirmado', proposta_id = %s, confirmado_por = %s,"
                     " confirmado_em = now(), revisao = revisao + 1, atualizado_em = now() WHERE id = %s",
                     (pid, autor.id, pedido_id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="confirmar_pedido_agente", objeto_tipo="pedido_agente",
                           objeto_id=pedido_id, dados={"proposta_id": pid})
        return pid


def descartar_pedido(conn: psycopg.Connection, *, pedido_id: int, autor: Utilizador, revisao: int,
                     motivo: str) -> None:
    """O agente não ajuda neste email: o pedido fecha e o email continua na triagem, para tratar à mão."""
    if not motivo.strip():
        raise ValueError("motivo obrigatório")
    with conn.transaction():
        _abrir(conn, pedido_id, autor, revisao, estados=DESCARTAVEIS)
        conn.execute("UPDATE pedido_agente SET estado = 'descartado', motivo = %s, revisao = revisao + 1,"
                     " atualizado_em = now() WHERE id = %s", (motivo.strip()[:500], pedido_id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="descartar_pedido_agente", objeto_tipo="pedido_agente",
                           objeto_id=pedido_id, dados={"motivo": motivo.strip()[:500]})
