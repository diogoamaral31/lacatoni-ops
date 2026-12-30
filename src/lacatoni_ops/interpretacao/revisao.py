"""PE-401 a PE-404: o comercial revê a sugestão, decide e responde ao cliente.

- Nada vem pré-aceite: cada operação e cada personalização pedem uma decisão (aceitar, editar ou rejeitar). O que
  a validação recusou só passa editado, e o resultado volta a validar-se inteiro.
- Uma aprovação é uma ação à parte: só com o cliente a aprovar sem alterações, e com os vetos vistos de novo.
- Tudo o que muda a proposta passa pelos serviços do módulo comercial, com o autor humano e numa só transação.
- Fica gravado o que a pessoa mudou ou rejeitou, para medir o modelo (KI4, KI5).

Desligado por omissão (flag `llm.assistido`): com a flag desligada, nada disto existe para quem usa a app."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg

from lacatoni_ops.catalogo import codigo_da_variante, codigos_dos_skus, garantir_sku, listar_valores
from lacatoni_ops.comercial import (
    AlteracaoLinha,
    Conflito,
    ConflitoEdicao,
    Diff,
    LinhaSnapshot,
    RespostaCliente,
    TipoResposta,
    aplicar_alteracoes,
    carregar_snapshot,
    contactos_do_cliente,
    criar_versao,
    diff,
    emitir_evento,
    registar_resposta,
    revisao_da_versao,
)
from lacatoni_ops.ingestao import MensagemVisivel, mensagens_visiveis
from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir
from lacatoni_ops.platform.flags import is_enabled

from .artigos import artigo_da_linha_nova, verificador_de_artigo
from .contrato import Intent, OperacaoSugerida, PersonalizacaoSugerida, Sugestao
from .pseudonimos import sem_assinatura
from .servico import SugestaoObsoleta, verificar_base_vigente
from .validacao import EXTENSO, validar
from .veto import texto_proprio, vetos_de_aprovacao

FLAG_ASSISTIDO = "llm.assistido"
TIPOS_DE_ERRO = ("intencao", "linhas", "quantidades", "proposta_errada", "outro")
EXCERTO_MAX = 1000
RESPOSTA_MAX = 8000
ESPERA_DE_ENVIO_S = 120          # um envio "a meio" há mais tempo do que isto pode repetir-se
_CODIGO = re.compile(r"\d{2}[A-Z0-9]{13}")
_REFERENCIA = re.compile(r"LAC-P-\d{4}-\d{4}(?:/\d+)?", re.I)
_VALOR = re.compile(r"\d{1,4}[/-]\d{1,2}(?:[/-]\d{2,4})?|\d+(?:[.,]\d+)*")

# (chave de idempotência, para, assunto, corpo, in_reply_to) -> Message-ID. Quem chama escolhe o canal.
Enviar = Callable[[str, str, str, str, str], str]


# ------------------------------------------------------------------ o que se mostra
@dataclass(frozen=True)
class ItemSugestao:
    id: int
    proposta_id: int
    numero: str
    cliente: str
    intent: str
    remetente: str
    assunto: str
    recebida_em: datetime
    operacoes: int


@dataclass(frozen=True)
class LinhaVista:
    linha_key: str
    artigo: str
    cor: str
    tamanho: str
    qtd: int
    personalizacoes: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class OperacaoVista:
    indice: int
    tipo: str
    linha_key: str | None
    antes: LinhaVista | None
    cor: str | None
    tamanho: str | None
    quantidade: float | None
    valida: bool
    motivo: str


@dataclass(frozen=True)
class PersonalizacaoVista:
    indice: int
    linha_key: str
    codigo: str
    valor: str
    valida: bool
    motivo: str


@dataclass(frozen=True)
class RevisaoSugestao:
    id: int
    proposta_id: int
    numero: str
    cliente: str
    versao_id: int
    versao_n: int
    versao_estado: str
    revisao: str
    intent: str
    confianca: float
    vetos: tuple[str, ...]
    acoes: tuple[str, ...]              # o que se pode fazer, além de rejeitar
    mensagem: MensagemVisivel
    excerto: str                        # o que o cliente escreveu agora, sem o que vem citado
    linhas: tuple[LinhaVista, ...]
    operacoes: tuple[OperacaoVista, ...]
    personalizacoes: tuple[PersonalizacaoVista, ...]
    problemas: tuple[str, ...]
    avisos: tuple[str, ...]
    rascunho: str


# ------------------------------------------------------------------ o que a pessoa decide
@dataclass(frozen=True)
class DecisaoItem:
    acao: str                           # aceitar | editar | rejeitar
    cor: str | None = None
    tamanho: str | None = None
    quantidade: int | None = None
    valor: str | None = None            # personalização
    sku_codigo: str | None = None       # linha nova: um código qualquer do artigo certo


@dataclass(frozen=True)
class Decisoes:
    operacoes: Sequence[DecisaoItem]
    personalizacoes: Sequence[DecisaoItem] = ()


@dataclass(frozen=True)
class ResultadoAplicar:
    versao_id: int
    diff: Diff
    problemas: tuple[str, ...]
    avisos: tuple[str, ...]


@dataclass(frozen=True)
class SugestaoDaProposta:
    id: int
    estado: str
    acao: str | None
    remetente: str
    recebida_em: datetime
    versao_id: int | None
    erros: int
    resposta: str | None                # estado da resposta ao cliente


@dataclass(frozen=True)
class _Registo:
    id: int
    proposta_id: int
    numero: str
    cliente_id: int
    cliente: str
    versao_id: int
    versao_n: int
    versao_estado: str
    estado: str
    vetos: tuple[str, ...]
    sugestao: Sugestao | None
    relatorio: Mapping[str, Any]
    mensagem: MensagemVisivel

    @property
    def excerto(self) -> str:
        return sem_assinatura(texto_proprio(self.mensagem.corpo)).strip()[:EXCERTO_MAX]


@dataclass
class _Plano:
    """As decisões já traduzidas: a sugestão como ficou e o que nela mudou."""

    final: Sugestao
    codigos: dict[tuple[str, str], str] = field(default_factory=dict)       # artigo indicado para linhas novas
    mudancas: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


# ------------------------------------------------------------------ leitura
def assistido_ligado(conn: psycopg.Connection) -> bool:
    return is_enabled(conn, FLAG_ASSISTIDO)


def _exigir_ligado(conn: psycopg.Connection, autor: Utilizador) -> None:
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if not assistido_ligado(conn):
        raise LookupError("as sugestões estão desligadas")


def _ler(conn: psycopg.Connection, interpretacao_id: int, autor: Utilizador) -> _Registo:
    """Só o dono da proposta, e só se puder ver o email. Para os outros não existe."""
    _exigir_ligado(conn, autor)
    r = conn.execute(
        "SELECT i.id, i.proposta_id, p.numero, p.cliente_id, c.nome, v.id, v.n, v.estado, i.estado, i.vetos,"
        " i.sugestao, i.relatorio, i.mensagem_ref FROM interpretacao i JOIN proposta p ON p.id = i.proposta_id"
        " JOIN cliente c ON c.id = p.cliente_id JOIN proposta_versao v ON v.id = i.versao_base_id"
        " WHERE i.id = %s AND p.comercial_id = %s", (interpretacao_id, autor.id)).fetchone()
    mensagem = mensagens_visiveis(conn, autor, [r[12]]).get(r[12]) if r else None
    if r is None or mensagem is None:
        raise LookupError(f"sugestão {interpretacao_id} não existe")
    return _Registo(
        id=r[0], proposta_id=r[1], numero=r[2], cliente_id=r[3], cliente=r[4], versao_id=r[5], versao_n=r[6],
        versao_estado=r[7], estado=r[8], vetos=tuple(r[9]), sugestao=Sugestao.model_validate(r[10]) if r[10] else None,
        relatorio=r[11] or {}, mensagem=mensagem)


def _pendente(r: _Registo) -> Sugestao:
    if r.estado in ("aceite", "rejeitada"):
        raise Conflito("esta sugestão já foi decidida")
    if r.estado == "obsoleta":
        raise SugestaoObsoleta("a versão mudou desde que a sugestão foi feita: recalcular")
    if r.estado != "pendente" or r.sugestao is None:
        raise Conflito("esta sugestão já não tem conteúdo para rever")
    return r.sugestao


def listar_sugestoes(conn: psycopg.Connection, autor: Utilizador, *, limite: int = 100) -> list[ItemSugestao]:
    """As que esperam por uma decisão, sobre a versão vigente das propostas do próprio; as mais antigas primeiro."""
    _exigir_ligado(conn, autor)
    rows = conn.execute(
        "SELECT i.id, i.proposta_id, p.numero, c.nome, i.intent, i.mensagem_ref,"
        " jsonb_array_length(i.sugestao->'operacoes') FROM interpretacao i JOIN proposta p ON p.id = i.proposta_id"
        " JOIN cliente c ON c.id = p.cliente_id WHERE i.estado = 'pendente' AND i.sugestao IS NOT NULL"
        " AND p.comercial_id = %s AND p.cancelada_em IS NULL AND i.versao_base_id = (SELECT id FROM proposta_versao"
        " WHERE proposta_id = p.id AND desistida_em IS NULL ORDER BY n DESC LIMIT 1) ORDER BY i.id LIMIT %s",
        (autor.id, max(1, min(limite, 200)))).fetchall()
    visiveis = mensagens_visiveis(conn, autor, [r[5] for r in rows])
    return [ItemSugestao(r[0], r[1], r[2], r[3], r[4], m.remetente, m.assunto, m.recebida_em, r[6])
            for r in rows if (m := visiveis.get(r[5]))]


def sugestoes_da_proposta(conn: psycopg.Connection, proposta_id: int, autor: Utilizador) -> list[SugestaoDaProposta]:
    _exigir_ligado(conn, autor)
    rows = conn.execute(
        "SELECT i.id, i.estado, d.acao, i.mensagem_ref, d.versao_id, (SELECT count(*) FROM sugestao_erro e"
        " WHERE e.interpretacao_id = i.id), r.estado FROM interpretacao i JOIN proposta p ON p.id = i.proposta_id"
        " LEFT JOIN sugestao_decisao d ON d.interpretacao_id = i.id LEFT JOIN sugestao_resposta r"
        " ON r.interpretacao_id = i.id WHERE i.proposta_id = %s AND p.comercial_id = %s"
        " AND i.estado IN ('pendente', 'aceite', 'rejeitada') ORDER BY i.id DESC LIMIT 50",
        (proposta_id, autor.id)).fetchall()
    visiveis = mensagens_visiveis(conn, autor, [r[3] for r in rows])
    return [SugestaoDaProposta(r[0], r[1], r[2], m.remetente, m.recebida_em, r[4], int(r[5]), r[6])
            for r in rows if (m := visiveis.get(r[3]))]


def _nomes_dos_artigos(conn: psycopg.Connection, base: Mapping[str, LinhaSnapshot]) -> dict[str, str]:
    skus = codigos_dos_skus(conn, [x.sku_id for x in base.values() if x.sku_id])
    novos = {int(r[0]): str(r[1]) for r in conn.execute(
        "SELECT id, descricao FROM pedido_artigo WHERE id = ANY(%s)",
        ([x.pedido_artigo_id for x in base.values() if x.pedido_artigo_id],))}
    return {k: skus[x.sku_id] if x.sku_id else f"Artigo novo: {novos.get(x.pedido_artigo_id or 0, '')}"
            for k, x in base.items()}


def _acoes(conn: psycopg.Connection, r: _Registo, s: Sugestao) -> tuple[tuple[str, ...], list[str]]:
    """(o que se pode fazer, vetos à aprovação vistos agora)."""
    if s.operacoes or s.personalizacoes:             # com alterações nunca se aprova (C02)
        return ("aplicar",), []
    if s.intent == Intent.APROVACAO:
        vetos = vetos_de_aprovacao(conn, r.proposta_id, r.mensagem.ref)
        return (() if vetos else ("aprovar",)), vetos
    return (("duvida",) if s.intent == Intent.DUVIDA else ("sem_acao",)), []


def abrir_sugestao(conn: psycopg.Connection, interpretacao_id: int, autor: Utilizador) -> RevisaoSugestao:
    r = _ler(conn, interpretacao_id, autor)
    s = _pendente(r)
    conn.execute("UPDATE interpretacao SET aberta_em = now() WHERE id = %s AND aberta_em IS NULL", (r.id,))
    base = carregar_snapshot(conn, r.versao_id)
    artigos = _nomes_dos_artigos(conn, base)
    linhas = {k: LinhaVista(k, artigos[k], x.cor, x.tamanho, x.qtd,
                            tuple({"codigo": p.codigo, "valor": p.valor} for p in x.personalizacoes))
              for k, x in base.items()}
    rel_ops, rel_pers = r.relatorio.get("operacoes", []), r.relatorio.get("personalizacoes", [])
    acoes, vetos = _acoes(conn, r, s)
    return RevisaoSugestao(
        r.id, r.proposta_id, r.numero, r.cliente, r.versao_id, r.versao_n, r.versao_estado,
        revisao_da_versao(conn, r.versao_id), s.intent.value, s.confianca, tuple(vetos) or r.vetos, acoes, r.mensagem,
        r.excerto, tuple(linhas.values()),
        tuple(OperacaoVista(i, o.tipo, o.linha_key, linhas.get(o.linha_key or ""), o.cor, o.tamanho, o.quantidade,
                            bool(rel_ops[i]["valida"]), str(rel_ops[i]["motivo"])) for i, o in enumerate(s.operacoes)),
        tuple(PersonalizacaoVista(i, p.linha_key, p.codigo, p.valor, bool(rel_pers[i]["valida"]), str(rel_pers[i]["motivo"]))
              for i, p in enumerate(s.personalizacoes)),
        tuple(r.relatorio.get("problemas", [])), tuple(r.relatorio.get("avisos", [])), s.rascunho_resposta)


# ------------------------------------------------------------------ decidir
def marcar_obsoleta(conn: psycopg.Connection, interpretacao_id: int) -> None:
    conn.execute("UPDATE interpretacao SET estado = 'obsoleta' WHERE id = %s AND estado = 'pendente'", (interpretacao_id,))


@contextmanager
def _a_decidir(conn: psycopg.Connection, interpretacao_id: int, autor: Utilizador, *,
               ensaio: bool = False) -> Iterator[tuple[_Registo, Sugestao]]:
    """Uma transação com a proposta e a sugestão bloqueadas, sobre a versão vigente. Se a base mudou, a sugestão
    fica obsoleta mesmo com o resto desfeito."""
    r = _ler(conn, interpretacao_id, autor)
    try:
        with conn.transaction(force_rollback=ensaio):
            conn.execute("SELECT 1 FROM proposta WHERE id = %s FOR UPDATE", (r.proposta_id,))
            conn.execute("SELECT 1 FROM interpretacao WHERE id = %s FOR UPDATE", (r.id,))
            r = _ler(conn, interpretacao_id, autor)                      # relida já com o bloqueio
            s = _pendente(r)
            verificar_base_vigente(conn, r.id)
            yield r, s
    except SugestaoObsoleta:
        marcar_obsoleta(conn, interpretacao_id)
        raise


def _gravar_decisao(conn: psycopg.Connection, r: _Registo, autor: Utilizador, acao: str, *, sem_edicao: bool,
                    versao_id: int | None = None, diff_humano: Mapping[str, Any] | None = None,
                    tipo_erro: str | None = None, motivo: str = "") -> None:
    conn.execute(
        "INSERT INTO sugestao_decisao (interpretacao_id, acao, sem_edicao, diff_humano, tipo_erro, motivo, versao_id,"
        " decidida_por) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (r.id, acao, sem_edicao, json.dumps(diff_humano, ensure_ascii=False) if diff_humano else None, tipo_erro,
         motivo, versao_id, autor.id))
    conn.execute("UPDATE interpretacao SET estado = %s, aberta_em = coalesce(aberta_em, now()) WHERE id = %s",
                 ("rejeitada" if acao == "rejeitada" else "aceite", r.id))
    auditoria.registar(conn, utilizador_id=autor.id, acao="decidir_sugestao", objeto_tipo="interpretacao",
                       objeto_id=r.id, dados={"acao": acao, "sem_edicao": sem_edicao, "versao": versao_id,
                                              "tipo_erro": tipo_erro})


def _editada(op: OperacaoSugerida, d: DecisaoItem) -> OperacaoSugerida:
    if op.tipo == "remover":
        raise ValueError("uma remoção aceita-se ou rejeita-se")
    muda = {"cor": d.cor.strip().upper() if d.cor else None, "tamanho": d.tamanho.strip().upper() if d.tamanho else None,
            "quantidade": d.quantidade}
    return op.model_copy(update={k: v for k, v in muda.items() if v is not None})


def _planear(s: Sugestao, relatorio: Mapping[str, Any], d: Decisoes) -> _Plano:
    """Traduz as decisões. Exige uma por cada item e recusa aceitar o que a validação recusou."""
    if len(d.operacoes) != len(s.operacoes) or len(d.personalizacoes) != len(s.personalizacoes):
        raise ValueError("falta decidir: cada operação e cada personalização precisa de uma decisão")
    ops: list[OperacaoSugerida] = []
    pers: list[PersonalizacaoSugerida] = []
    plano = _Plano(s)

    def mudou(onde: str, i: int, acao: str, sugerido: Any, final: Any = None) -> None:
        plano.mudancas.setdefault(onde, []).append(
            {"indice": i, "acao": acao, "sugerido": sugerido.model_dump(mode="json"),
             **({"final": final.model_dump(mode="json")} if final is not None else {})})

    def exigir_valida(onde: str, nome: str, i: int) -> None:
        if not (rel := relatorio[onde][i])["valida"]:
            raise ValueError(f"a {nome} {i + 1} não se pode aceitar como está ({rel['motivo']}): corrige-a ou rejeita-a")

    for i, (op, x) in enumerate(zip(s.operacoes, d.operacoes, strict=True)):
        if x.acao == "rejeitar":
            mudou("operacoes", i, "rejeitar", op)
            continue
        final = _editada(op, x) if x.acao == "editar" else op
        codigo = (x.sku_codigo or "").strip().upper() if x.acao == "editar" and op.tipo == "acrescentar" else ""
        if codigo:
            if not _CODIGO.fullmatch(codigo):
                raise ValueError("o código do artigo tem 15 caracteres")
            plano.codigos[(final.cor or "").upper(), (final.tamanho or "").upper()] = codigo
        if final != op or codigo:
            mudou("operacoes", i, "editar", op, final)
        else:
            exigir_valida("operacoes", "operação", i)
        # as linhas novas ganham a chave que a validação lhes deu, para as personalizações as encontrarem
        ops.append(final if final.linha_key else final.model_copy(update={"linha_key": f"nova{i}"}))
    for i, (p, x) in enumerate(zip(s.personalizacoes, d.personalizacoes, strict=True)):
        if x.acao == "rejeitar":
            mudou("personalizacoes", i, "rejeitar", p)
            continue
        novo = p.model_copy(update={"valor": x.valor.strip()[:60]}) if x.acao == "editar" and x.valor and x.valor.strip() else p
        if novo != p:
            mudou("personalizacoes", i, "editar", p, novo)
        else:
            exigir_valida("personalizacoes", "personalização", i)
        pers.append(novo)
    if not ops and not pers:
        raise ValueError("não aceitaste nada: rejeita a sugestão e diz o que estava errado")
    plano.final = s.model_copy(update={"operacoes": ops, "personalizacoes": pers})
    return plano


def _alteracoes(conn: psycopg.Connection, r: _Registo, plano: _Plano, base: Mapping[str, LinhaSnapshot],
                depois: Mapping[str, LinhaSnapshot]) -> list[AlteracaoLinha]:
    """Uma alteração por linha, do que era para o que fica."""
    out = [AlteracaoLinha(k, remover=True) for k in base if k not in depois]
    for k, x in depois.items():
        antes = base.get(k)
        if antes == x:
            continue
        if antes is not None:
            out.append(AlteracaoLinha(k, qtd=x.qtd, cor=x.cor, tamanho=x.tamanho, personalizacoes=x.personalizacoes))
            continue
        variante = (x.cor, x.tamanho)
        artigo: tuple[str, int | None] | None = (
            (plano.codigos[variante][2:9], None) if variante in plano.codigos
            else artigo_da_linha_nova(conn, base, r.mensagem.corpo, x.cor + x.tamanho))
        if artigo is None:                        # a validação já o recusou antes de chegar aqui
            raise ValueError("não se sabe de que artigo é a linha nova")
        sku_id = _sku_do_artigo(conn, artigo[0], x.cor, x.tamanho) if artigo[1] is None else None
        out.append(AlteracaoLinha(None, qtd=x.qtd, cor=x.cor, tamanho=x.tamanho, personalizacoes=x.personalizacoes,
                                  sku_id=sku_id, pedido_artigo_id=artigo[1]))
    return out


def _aplicar(conn: psycopg.Connection, r: _Registo, s: Sugestao, autor: Utilizador, decisoes: Decisoes, revisao: str,
             problemas_vistos: bool) -> tuple[ResultadoAplicar, _Plano]:
    if revisao_da_versao(conn, r.versao_id) != revisao:
        raise ConflitoEdicao("a proposta foi alterada entretanto: recarrega antes de gravar")
    plano = _planear(s, r.relatorio, decisoes)
    base = dict(carregar_snapshot(conn, r.versao_id))
    cores, tamanhos = ({v["codigo"] for v in listar_valores(conn, c) if v["ativo"]} for c in ("cor", "tamanho"))
    rel = validar(plano.final, base, texto_fonte=r.mensagem.corpo, cores=cores, tamanhos=tamanhos,
                  artigo=verificador_de_artigo(conn, base, r.mensagem.corpo, plano.codigos), decidida=True)
    if erros := [x.motivo for x in rel.operacoes if not x.valida] + [x.motivo for x in rel.personalizacoes if not x.valida]:
        raise ValueError("; ".join(dict.fromkeys(erros)))
    if rel.problemas and not problemas_vistos:
        raise ValueError("confirma que viste: " + "; ".join(rel.problemas))
    alteracoes = _alteracoes(conn, r, plano, base, rel.linhas)
    if not alteracoes:
        raise ValueError("o que aceitaste não muda nada na proposta: rejeita a sugestão")
    if r.versao_estado == "pendente":             # N -> não aprovada e N+1 com origem LLM, na mesma transação
        resposta = RespostaCliente(TipoResposta.ALTERACAO, _evidencia(r), versao_id=r.versao_id,
                                   remetente_email=r.mensagem.remetente, interpretacao_id=r.id)
        nova = registar_resposta(conn, proposta_id=r.proposta_id, resposta=resposta, autor=autor).nova_versao_id
        if nova is None:
            raise RuntimeError("a alteração não abriu uma versão nova")
        alvo = nova
    elif r.versao_estado == "rascunho":
        alvo = r.versao_id
    else:
        alvo = criar_versao(conn, proposta_id=r.proposta_id, autor=autor, origem="LLM", interpretacao_id=r.id)
    aplicar_alteracoes(conn, versao_id=alvo, autor=autor, revisao=revisao_da_versao(conn, alvo), alteracoes=alteracoes)
    depois = carregar_snapshot(conn, alvo)
    sem_preco = [f"{x.cor} {x.tamanho}: sem preço de tabela, define-o antes de enviar"
                 for k, x in depois.items() if k not in base and not x.preco_unit]
    return ResultadoAplicar(alvo, diff(base, depois), rel.problemas, (*rel.avisos, *sem_preco)), plano


def _sku_do_artigo(conn: psycopg.Connection, artigo: str, cor: str, tamanho: str) -> int:
    codigo = codigo_da_variante(conn, artigo, cor + tamanho)
    if codigo is None:
        raise ValueError(f"não há SKU para {cor} {tamanho} neste artigo")
    return garantir_sku(conn, codigo)


def _evidencia(r: _Registo) -> str:
    return f"email {r.mensagem.ref} de {r.mensagem.remetente}: {r.excerto}"


def pre_visualizar_sugestao(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, decisoes: Decisoes,
                            revisao: str) -> ResultadoAplicar:
    """O que ficaria: faz tudo e desfaz."""
    with _a_decidir(conn, interpretacao_id, autor, ensaio=True) as (r, s):
        return _aplicar(conn, r, s, autor, decisoes, revisao, True)[0]


def aplicar_sugestao(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, decisoes: Decisoes,
                     revisao: str, problemas_vistos: bool = False) -> ResultadoAplicar:
    with _a_decidir(conn, interpretacao_id, autor) as (r, s):
        resultado, plano = _aplicar(conn, r, s, autor, decisoes, revisao, problemas_vistos)
        _gravar_decisao(conn, r, autor, "alteracao", sem_edicao=not plano.mudancas, versao_id=resultado.versao_id,
                        diff_humano=plano.mudancas)
        return resultado


def proposta_da_sugestao(conn: psycopg.Connection, interpretacao_id: int, autor: Utilizador) -> int:
    return _ler(conn, interpretacao_id, autor).proposta_id


def aprovar_sugestao(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador) -> int:
    """O cliente aprovou sem alterações. Os vetos (C01, C02, C18) voltam a ver-se aqui. Devolve a versão."""
    with _a_decidir(conn, interpretacao_id, autor) as (r, s):
        acoes, vetos = _acoes(conn, r, s)
        if "aprovar" not in acoes:
            raise Conflito("esta sugestão não se pode aprovar" + (f": {'; '.join(vetos)}" if vetos else ""))
        registar_resposta(conn, proposta_id=r.proposta_id, autor=autor, resposta=RespostaCliente(
            TipoResposta.APROVACAO, _evidencia(r), versao_id=r.versao_id, remetente_email=r.mensagem.remetente,
            interpretacao_id=r.id))
        _gravar_decisao(conn, r, autor, "aprovacao", sem_edicao=True, versao_id=r.versao_id)
        return r.versao_id


def fechar_sugestao(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, acao: str) -> None:
    """`duvida`: fica registada na proposta. `sem_acao`: não há nada a fazer. A versão não muda."""
    with _a_decidir(conn, interpretacao_id, autor) as (r, s):
        if acao not in _acoes(conn, r, s)[0] or acao not in ("duvida", "sem_acao"):
            raise Conflito("esta sugestão não se fecha assim")
        if acao == "duvida":
            registar_resposta(conn, proposta_id=r.proposta_id, autor=autor, resposta=RespostaCliente(
                TipoResposta.DUVIDA, _evidencia(r), versao_id=r.versao_id, remetente_email=r.mensagem.remetente,
                interpretacao_id=r.id))
        _gravar_decisao(conn, r, autor, acao, sem_edicao=True)


def rejeitar_sugestao(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, tipo_erro: str,
                      motivo: str = "") -> None:
    if tipo_erro not in TIPOS_DE_ERRO:
        raise ValueError(f"tipo de erro desconhecido: {tipo_erro}")
    if tipo_erro == "outro" and not motivo.strip():
        raise ValueError("explica o que estava errado")
    with _a_decidir(conn, interpretacao_id, autor) as (r, _):
        _gravar_decisao(conn, r, autor, "rejeitada", sem_edicao=False, tipo_erro=tipo_erro, motivo=motivo.strip()[:1000])


def registar_erro_escapado(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, descricao: str) -> None:
    """KI5: um erro que se descobriu depois de a sugestão ter sido aceite."""
    r = _ler(conn, interpretacao_id, autor)
    if not descricao.strip():
        raise ValueError("descreve o erro")
    if r.estado != "aceite":
        raise Conflito("só uma sugestão aceite pode ter um erro detetado depois")
    with conn.transaction():
        conn.execute("INSERT INTO sugestao_erro (interpretacao_id, descricao, registado_por) VALUES (%s, %s, %s)",
                     (r.id, descricao.strip()[:1000], autor.id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="erro_de_sugestao", objeto_tipo="interpretacao",
                           objeto_id=r.id, dados={})


# ------------------------------------------------------------------ PE-403: resposta ao cliente
def _decimal(texto: str) -> Decimal | None:
    """`12,50`, `12.50` e `1.234,50`. Datas e o resto: None."""
    if "/" in texto or "-" in texto:
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", texto):
        texto = texto.replace(".", "")
    try:
        return Decimal(texto.replace(",", "."))
    except InvalidOperation:
        return None


def _valores_da_proposta(conn: psycopg.Connection, r: _Registo) -> tuple[set[Decimal], set[str]]:
    """(números, datas escritas de várias formas) que a base confirma, da versão vigente."""
    v = conn.execute("SELECT id, n, (enviada_em AT TIME ZONE 'Europe/Lisbon')::date FROM proposta_versao WHERE proposta_id"
                     " = %s AND desistida_em IS NULL ORDER BY n DESC LIMIT 1", (r.proposta_id,)).fetchone()
    if v is None:
        return set(), set()
    linhas = list(carregar_snapshot(conn, int(v[0])).values())
    valores = {Decimal(v[1]), Decimal(sum(x.qtd for x in linhas)), sum((x.qtd * x.preco_unit for x in linhas), Decimal(0))}
    for x in linhas:
        valores |= {Decimal(x.qtd), x.preco_unit, x.qtd * x.preco_unit}
        valores |= {n for p in x.personalizacoes if (n := _decimal(p.valor)) is not None}
    d = v[2]
    datas = {f"{d:{f}}" for f in ("%d/%m/%Y", "%d/%m/%y", "%d/%m", "%d-%m-%Y", "%Y-%m-%d")} if d else set()
    return valores, datas


def valores_por_confirmar(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, corpo: str) -> list[str]:
    """Quantidades, preços e datas do texto que não coincidem com a proposta, pela ordem em que aparecem."""
    return _por_confirmar(conn, _ler(conn, interpretacao_id, autor), corpo)


def _por_confirmar(conn: psycopg.Connection, r: _Registo, corpo: str) -> list[str]:
    valores, datas = _valores_da_proposta(conn, r)
    texto = _REFERENCIA.sub(" ", corpo)
    fora = [x for x in _VALOR.findall(texto) if x not in datas and _decimal(x) not in valores]
    fora += [p for p in re.findall(r"\w+", texto.lower()) if EXTENSO.get(p, 1) > 1 and Decimal(EXTENSO[p]) not in valores]
    return list(dict.fromkeys(fora))


def _assunto(r: _Registo) -> str:
    assunto = " ".join(r.mensagem.assunto.split())
    if r.numero not in assunto:                   # o token é o que liga a resposta seguinte à proposta
        assunto = f"[{r.numero}] {assunto}"
    return assunto if re.match(r"re\s*:", assunto, re.I) else f"Re: {assunto}"


def responder_ao_cliente(conn: psycopg.Connection, *, interpretacao_id: int, autor: Utilizador, para: str, corpo: str,
                         enviar: Enviar, confirmados: Collection[str] = ()) -> str:
    """Envia a resposta, na thread do email. Só por ação de uma pessoa, depois de decidir a sugestão, a um contacto
    do cliente, e uma vez por sugestão. O canal chama-se fora da transação, com uma chave que não duplica."""
    corpo, para = corpo.strip(), para.strip().lower()
    with conn.transaction():
        conn.execute("SELECT 1 FROM interpretacao WHERE id = %s FOR UPDATE", (interpretacao_id,))
        r = _ler(conn, interpretacao_id, autor)
        exigir(autor, Acao.ENVIAR_VERSAO)
        if r.estado not in ("aceite", "rejeitada"):
            raise Conflito("decide primeiro a sugestão")
        if not corpo or len(corpo) > RESPOSTA_MAX:
            raise ValueError(f"a resposta tem de ter entre 1 e {RESPOSTA_MAX} caracteres")
        if para not in {c[2].lower() for c in contactos_do_cliente(conn, r.cliente_id)}:
            raise ValueError(f"{para} não é um contacto ativo de {r.cliente}")
        por_confirmar = _por_confirmar(conn, r, corpo)
        if faltam := [x for x in por_confirmar if x not in confirmados]:
            raise ValueError(f"valores que não estão na proposta, confirma-os: {', '.join(faltam)}")
        feita = conn.execute("SELECT estado, em < now() - make_interval(secs => %s) FROM sugestao_resposta WHERE"
                             " interpretacao_id = %s", (ESPERA_DE_ENVIO_S, r.id)).fetchone()
        if feita and feita[0] == "enviada":
            raise Conflito("a resposta a este email já foi enviada")
        if feita and feita[0] == "a_enviar" and not feita[1]:
            raise Conflito("a resposta está a ser enviada")
        rascunho = r.sugestao.rascunho_resposta.strip() if r.sugestao else ""
        assunto = _assunto(r)
        conn.execute(
            "INSERT INTO sugestao_resposta (interpretacao_id, para, assunto, corpo, editada, por_confirmar, estado,"
            " enviada_por) VALUES (%s, %s, %s, %s, %s, %s, 'a_enviar', %s) ON CONFLICT (interpretacao_id) DO UPDATE SET"
            " para = EXCLUDED.para, assunto = EXCLUDED.assunto, corpo = EXCLUDED.corpo, editada = EXCLUDED.editada,"
            " por_confirmar = EXCLUDED.por_confirmar, estado = 'a_enviar', erro = NULL, enviada_por = EXCLUDED.enviada_por,"
            " em = now()", (r.id, para, assunto, corpo, corpo != rascunho, json.dumps(por_confirmar), autor.id))
    try:
        mid = enviar(f"sugestao:{r.id}", para, assunto, corpo, r.mensagem.ref)
    except Exception as e:
        conn.execute("UPDATE sugestao_resposta SET estado = 'falhada', erro = %s WHERE interpretacao_id = %s",
                     (str(e)[:500], r.id))
        raise
    with conn.transaction():
        conn.execute("UPDATE sugestao_resposta SET estado = 'enviada', message_id = %s WHERE interpretacao_id = %s", (mid, r.id))
        emitir_evento(conn, tipo="resposta_ao_cliente", chave=str(r.id), proposta_id=r.proposta_id, autor=autor.id,
                      dados={"message_id": mid, "interpretacao_id": r.id})
    return mid
