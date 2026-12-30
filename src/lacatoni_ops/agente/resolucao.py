"""PE-607: o passo `agente.resolver`. Determinístico: nunca chama o LLM (ADR-0007).

- Cliente: um contacto ativo, exato, do remetente (autenticado), de um cliente ativo (`contacto`). Sem contacto, um
  domínio que só corresponda a um cliente fica como sugestão (`dominio`), que o comercial vê e confirma. Senão, escolhe-o
  o comercial.
- Nomes: `catalogo.Nomes`, só por igualdade exata depois de normalizar. Na dúvida, a linha fica `por_decidir`.
- SKU citado no email: reconhecido por regex e validado no catálogo; ganha aos nomes.
- Artigo: a variante (AA+XX+molde+malha+cores) existe → `existente`; nenhum candidato → `novo`, com briefing;
  candidatos que não são a mesma variante → `por_decidir`, com a lista.
- Preço: o da tabela (`preco_para`, família = molde). Sem ele, o último preço praticado que o comercial do pedido
  já pode ver (PE-614), como sugestão. Sem nenhum, escreve-o o comercial. Nunca vem do LLM.
- Uma só cor: repete-se no código (`VD` → `VDVD`). Assunção a confirmar com a Lacatoni."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from lacatoni_ops import catalogo as cat
from lacatoni_ops import comercial as com
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.consumidor import Efeito
from lacatoni_ops.platform.queue import Job

from .estados import EstadoPedido

SKU = re.compile(r"\b\d{2}[A-Z0-9]{13}\b")
MAX_CANDIDATOS = 10


@dataclass
class LinhaResolvida:
    ordem: int
    decisao: str = "por_decidir"
    molde: str | None = None
    malha: str | None = None
    cor: str | None = None
    sku_codigo: str | None = None
    candidatos: list[str] = field(default_factory=list)
    briefing: str = ""
    quantidades: list[dict[str, Any]] = field(default_factory=list)
    preco_unit: Any = None
    preco_origem: str | None = None


def _cliente(conn: psycopg.Connection, remetente: str) -> tuple[int | None, str | None]:
    exatos = {r[0] for r in conn.execute(
        "SELECT c.cliente_id FROM contacto_cliente c JOIN cliente k ON k.id = c.cliente_id"
        " WHERE c.email = lower(%s) AND c.ativo AND k.ativo", (remetente,))}
    if len(exatos) == 1:
        return exatos.pop(), "contacto"
    sugeridos = com.sugerir_clientes_por_email(conn, remetente)
    return (sugeridos[0], "dominio") if not exatos and len(sugeridos) == 1 else (None, None)


def _existe(conn: psycopg.Connection, codigo: str) -> bool:
    return cat.decompor(codigo) is not None and cat.pesquisar_artigos(conn, texto=codigo, limite=1)[0] > 0


def briefing(linha: dict[str, Any], r: LinhaResolvida, nomes: cat.Nomes, cliente: str, pedido: dict[str, Any]) -> str:
    def com_nome(catalogo: str, codigo: str | None, texto: str) -> str:
        return f"{nomes.nome(catalogo, codigo)} (o cliente escreveu: {texto})" if codigo else (texto or "—")
    cores = ", ".join(linha["cores_texto"]) or "—"
    qtd = ", ".join(f"{q['tamanho']} {q['quantidade']}" for q in linha["quantidades"]) or "—"
    partes = [f"Artigo novo para {cliente}.", f"O cliente escreveu: {linha['descricao'] or '—'}",
              f"Molde: {com_nome('molde', r.molde, linha['molde_texto'])}",
              f"Malha: {com_nome('malha', r.malha, linha['malha_texto'])}",
              f"Cores: {cores}", f"Quantidades: {qtd}"]
    if linha["personalizacao"]:
        partes.append(f"Personalização: {linha['personalizacao']}")
    if pedido["notas_design"]:
        partes.append(f"Notas: {pedido['notas_design']}")
    if pedido["prazo_texto"]:
        partes.append(f"Prazo pedido pelo cliente: {pedido['prazo_texto']}")
    return "\n".join(partes)


def resolver_linha(conn: psycopg.Connection, linha: dict[str, Any], *, nomes: cat.Nomes, citados: list[str],
                   n_linhas: int, prefixos: tuple[str, ...] | None, cliente: str, pedido: dict[str, Any],
                   comercial: Utilizador | None = None, cliente_id: int | None = None) -> LinhaResolvida:
    r = LinhaResolvida(linha["ordem"])
    r.quantidades = [{**q, "codigo": nomes.codigo("tamanho", str(q["tamanho"]))} for q in linha["quantidades"]]
    tamanhos_ok = bool(r.quantidades) and all(q["codigo"] for q in r.quantidades)
    no_texto = [c for c in SKU.findall(f"{linha['descricao']} {linha['personalizacao']}") if _existe(conn, c)]
    citado = no_texto[0] if no_texto else (citados[0] if len(citados) == 1 and n_linhas == 1 else None)
    seg = cat.decompor(citado) if citado else None      # `_existe` já garantiu a forma
    if seg is not None:
        r.molde, r.malha, r.cor, r.sku_codigo = seg.molde, seg.malha, seg.cor, seg.nivel_cor
        r.decisao = "existente" if tamanhos_ok else "por_decidir"
    else:
        r.molde = nomes.codigo("molde", linha["molde_texto"])
        r.malha = nomes.codigo("malha", linha["malha_texto"])
        cores = [nomes.codigo("cor", c) for c in linha["cores_texto"]]
        if cores and all(cores) and len(cores) <= 2:
            r.cor = cores[0] + (cores[1] if len(cores) == 2 else cores[0])        # type: ignore[operator]
        if r.molde and r.malha and r.cor and tamanhos_ok:
            total, cands = cat.pesquisar_artigos(conn, molde=r.molde, malha=r.malha, cor=r.cor[:2],
                                                 prefixos=prefixos, limite=200)
            variantes = sorted({c.codigo[:13] for c in cands})
            iguais = [v for v in variantes if v[9:13] == r.cor]
            if total == 0:
                r.decisao = "novo"
            elif len(iguais) == 1:
                r.decisao, r.sku_codigo = "existente", iguais[0]
            else:
                r.candidatos = (iguais or variantes)[:MAX_CANDIDATOS]
    if r.decisao == "novo":
        r.briefing = briefing(linha, r, nomes, cliente, pedido)
    r.preco_unit, r.preco_origem = preco_sugerido(conn, para=comercial, cliente_id=cliente_id, molde=r.molde,
                                                  malha=r.malha, cor=r.cor, sku_codigo=r.sku_codigo,
                                                  total=sum(int(q["quantidade"]) for q in r.quantidades))
    return r


def preco_da_tabela(conn: psycopg.Connection, *, molde: str | None, sku_codigo: str | None, total: int) -> Any:
    """O preço da tabela para a quantidade do artigo todo (família = molde). None se não houver."""
    if not molde or total <= 0:
        return None
    sugerido = com.preco_para(conn, artigo_pai=sku_codigo[:7] if sku_codigo else None, familia=molde, qtd=total,
                              em=date.today())
    return sugerido.valor if sugerido is not None else None


def preco_sugerido(conn: psycopg.Connection, *, para: Utilizador | None, cliente_id: int | None, molde: str | None,
                   malha: str | None, cor: str | None, sku_codigo: str | None, total: int) -> tuple[Any, str | None]:
    """(preço, origem) do rascunho: o da tabela; sem ele, o último praticado que `para` pode ver; senão (None, None)."""
    tabela = preco_da_tabela(conn, molde=molde, sku_codigo=sku_codigo, total=total)
    if tabela is not None:
        return tabela, "tabela"
    praticado = None if para is None else com.preco_praticado(conn, para=para, molde=molde, malha=malha, cor=cor,
                                                              cliente_id=cliente_id)
    return (praticado, "praticado") if praticado is not None else (None, None)


def utilizador(conn: psycopg.Connection, uid: int) -> Utilizador:
    """O comercial do pedido, com os papéis: a sugestão de preço só usa o que ele pode ver."""
    return Utilizador(uid, frozenset(Papel(r[0]) for r in conn.execute(
        "SELECT papel FROM utilizador_papel WHERE utilizador_id = %s", (uid,))))


def _gravar(conn: psycopg.Connection, pedido_id: int, revisao: int, cliente: tuple[int | None, str | None],
            linhas: list[LinhaResolvida]) -> None:
    if conn.execute("UPDATE pedido_agente SET estado = %s, cliente_id = %s, cliente_via = %s, atualizado_em = now()"
                    " WHERE id = %s AND estado = 'por_resolver' AND revisao = %s RETURNING id",
                    (EstadoPedido.RASCUNHO_PRONTO, cliente[0], cliente[1], pedido_id, revisao)).fetchone() is None:
        return
    for r in linhas:
        conn.execute(
            "UPDATE pedido_agente_linha SET decisao = %s, molde = %s, malha = %s, cor = %s, sku_codigo = %s,"
            " candidatos = %s, briefing = %s, quantidades = %s, preco_unit = %s, preco_origem = %s"
            " WHERE pedido_id = %s AND ordem = %s",
            (r.decisao, r.molde, r.malha, r.cor, r.sku_codigo, Jsonb(r.candidatos), r.briefing, Jsonb(r.quantidades),
             r.preco_unit, r.preco_origem, pedido_id, r.ordem))


def passo_resolver(conn: psycopg.Connection, job: Job) -> Efeito | None:
    pedido_id = int(job.payload["pedido_id"])
    row = conn.execute(
        "SELECT p.estado, p.revisao, m.remetente, m.assunto, m.corpo, p.notas_design, p.prazo_texto, p.comercial_id"
        " FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id WHERE p.id = %s", (pedido_id,)).fetchone()
    if row is None or row[0] != EstadoPedido.POR_RESOLVER:
        return None
    revisao, remetente = int(row[1]), str(row[2])
    pedido = {"notas_design": row[5], "prazo_texto": row[6]}
    cliente = _cliente(conn, remetente)
    nome_cliente = "cliente por identificar"
    prefixos = None
    if cliente[0] is not None:
        nome = conn.execute("SELECT nome FROM cliente WHERE id = %s", (cliente[0],)).fetchone()
        nome_cliente = str(nome[0]) if nome else nome_cliente
        prefixos = com.prefixos_do_cliente(conn, cliente[0]) or None
    cols = ("ordem", "descricao", "molde_texto", "malha_texto", "cores_texto", "personalizacao", "quantidades")
    linhas = [dict(zip(cols, r, strict=True)) for r in conn.execute(
        f"SELECT {', '.join(cols)} FROM pedido_agente_linha WHERE pedido_id = %s ORDER BY ordem", (pedido_id,))]  # noqa: S608
    citados = sorted({c for c in SKU.findall(f"{row[3]}\n{row[4]}") if _existe(conn, c)})
    nomes = cat.Nomes(conn)
    comercial = utilizador(conn, int(row[7]))
    resolvidas = [resolver_linha(conn, linha, nomes=nomes, citados=citados, n_linhas=len(linhas), prefixos=prefixos,
                                 cliente=nome_cliente, pedido=pedido, comercial=comercial, cliente_id=cliente[0])
                  for linha in linhas]
    return lambda c: _gravar(c, pedido_id, revisao, cliente, resolvidas)
