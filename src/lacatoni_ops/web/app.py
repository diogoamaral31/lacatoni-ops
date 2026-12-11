"""API HTTP da app (JSON) e servidor do front-end. Fina por desenho: autoriza, converte erros em
códigos HTTP e delega nos serviços dos módulos.

Login de desenvolvimento: cabeçalho `X-Utilizador: <id>`. Em produção entra o SSO do ADR-0001
(ainda por aceitar): este mecanismo só se ativa com LACATONI_DEV_LOGIN=1."""
from __future__ import annotations

import base64
import binascii
import os
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from lacatoni_ops import catalogo as cat
from lacatoni_ops import comercial as com
from lacatoni_ops import comunicacao as cm
from lacatoni_ops import design as des
from lacatoni_ops import kpi
from lacatoni_ops.platform.authz import (
    Acao,
    Papel,
    Recusado,
    Utilizador,
    pode,
    pode_ver_proposta,
)
from lacatoni_ops.platform.flags import is_enabled
from lacatoni_ops.platform.storage import (
    ArmazemLocal,
    ConteudoRecusado,
    SemAntivirus,
    cabecalhos_descarga,
)

FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "app"


def _url() -> str:
    url = os.environ.get("LACATONI_DATABASE_URL")
    if not url:
        raise RuntimeError("LACATONI_DATABASE_URL não definida")
    return url


def get_conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(_url(), autocommit=True) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def get_user(conn: Conn, x_utilizador: Annotated[str | None, Header()] = None) -> Utilizador:
    if os.environ.get("LACATONI_DEV_LOGIN") != "1":
        raise HTTPException(401, "autenticação SSO ainda não disponível (ADR-0001)")
    if not x_utilizador or not x_utilizador.isdigit():
        raise HTTPException(401, "sem sessão")
    row = conn.execute("SELECT id, ativo FROM utilizador WHERE id = %s", (int(x_utilizador),)).fetchone()
    if row is None or not row[1]:
        raise HTTPException(401, "utilizador inválido")
    papeis = frozenset(Papel(r[0]) for r in conn.execute(
        "SELECT papel FROM utilizador_papel WHERE utilizador_id = %s", (row[0],)))
    return Utilizador(int(row[0]), papeis)


User = Annotated[Utilizador, Depends(get_user)]
router = APIRouter(prefix="/api")


def _armazem() -> ArmazemLocal:
    segredo = os.environ.get("LACATONI_STORAGE_SECRET", "dev-" + "x" * 40).encode()
    return ArmazemLocal(Path(os.environ.get("LACATONI_STORAGE_DIR", "var/storage")),
                        antivirus=SemAntivirus(), segredo=segredo)


# ------------------------------------------------------------------ sessão
@router.get("/dev/utilizadores")
def dev_utilizadores(conn: Conn) -> list[dict[str, Any]]:
    if os.environ.get("LACATONI_DEV_LOGIN") != "1":
        raise HTTPException(404)
    return [{"id": r[0], "nome": r[1], "papeis": r[2]} for r in conn.execute(
        "SELECT u.id, u.nome, coalesce(array_agg(p.papel) FILTER (WHERE p.papel IS NOT NULL), '{}')"
        " FROM utilizador u LEFT JOIN utilizador_papel p ON p.utilizador_id = u.id WHERE u.ativo"
        " GROUP BY u.id ORDER BY u.id")]


@router.get("/me")
def me(conn: Conn, u: User) -> dict[str, Any]:
    nome = conn.execute("SELECT nome FROM utilizador WHERE id = %s", (u.id,)).fetchone()
    return {"id": u.id, "nome": nome[0] if nome else "", "papeis": sorted(p.value for p in u.papeis),
            "pode": sorted(a.value for a in Acao if pode(u, a)),
            "guardrail": is_enabled(conn, cat.FLAG_GUARDRAIL)}


# ------------------------------------------------------------------ apoio
@router.get("/clientes")
def clientes(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"id": r[0], "nome": r[1], "codigo_sage": r[2]} for r in conn.execute(
        "SELECT id, nome, codigo_sage FROM cliente WHERE ativo ORDER BY nome")]


@router.get("/catalogos")
def catalogos(conn: Conn, u: User) -> dict[str, list[dict[str, str]]]:
    colunas = {"prefixo": "descricao", "molde": "nome", "malha": "nome", "cor": "nome", "tamanho": "nome"}
    return {t: [{"codigo": r[0], "nome": r[1]} for r in conn.execute(
        f"SELECT codigo, {c} FROM {t} WHERE ativo ORDER BY codigo")]  # noqa: S608
        for t, c in colunas.items()}


# ------------------------------------------------------------------ propostas
def _total(conn: psycopg.Connection, versao_id: int) -> Decimal:
    row = conn.execute("SELECT coalesce(sum(qtd * preco_unit), 0) FROM proposta_linha WHERE versao_id = %s",
                       (versao_id,)).fetchone()
    return Decimal(row[0]) if row else Decimal(0)


@router.get("/propostas")
def listar_propostas(conn: Conn, u: User, estado: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    if not pode(u, Acao.VER_PROPOSTA):
        raise Recusado("sem permissão")
    out: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT p.id, p.numero, c.nome, p.comercial_id, u.nome, p.criada_em, p.versao_vigente_id,"
        " (SELECT n FROM proposta_versao WHERE id = p.versao_vigente_id) FROM proposta p"
        " JOIN cliente c ON c.id = p.cliente_id JOIN utilizador u ON u.id = p.comercial_id"
        " ORDER BY p.id DESC LIMIT 300").fetchall()
    for pid, numero, cliente, dono, dono_nome, criada, vig, n in rows:
        if not pode_ver_proposta(u, dono):
            continue
        if q and q.lower() not in f"{numero} {cliente}".lower():
            continue
        est = des.estado_proposta(conn, pid)
        if estado and est.value != estado:
            continue
        out.append({"id": pid, "numero": numero, "cliente": cliente, "comercial": dono_nome,
                    "estado": est.value, "versao": n, "total": str(_total(conn, vig)) if vig else "0",
                    "criada_em": criada.isoformat()})
    return out


class NovaProposta(BaseModel):
    cliente_id: int


@router.post("/propostas", status_code=201)
def nova_proposta(body: NovaProposta, conn: Conn, u: User) -> dict[str, Any]:
    ref = com.criar_proposta(conn, cliente_id=body.cliente_id, comercial=u)
    com.criar_versao(conn, proposta_id=ref.id, autor=u)
    return {"id": ref.id, "numero": ref.numero}


def _proposta_ou_404(conn: psycopg.Connection, u: Utilizador, pid: int) -> tuple[int, str, str, int]:
    row = conn.execute("SELECT p.id, p.numero, c.nome, p.comercial_id FROM proposta p"
                       " JOIN cliente c ON c.id = p.cliente_id WHERE p.id = %s", (pid,)).fetchone()
    if row is None or not pode_ver_proposta(u, int(row[3])):
        raise HTTPException(404, "proposta não encontrada")   # sem distinguir (sem IDOR)
    return int(row[0]), str(row[1]), str(row[2]), int(row[3])


def _linhas(conn: psycopg.Connection, versao_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT l.id, l.linha_key, l.cor, l.tamanho, l.qtd, l.preco_unit, l.preco_tabela_valor,"
        " l.preco_editado_por, s.codigo, pa.id, pa.descricao, ss.codigo FROM proposta_linha l"
        " LEFT JOIN sku s ON s.id = l.sku_id LEFT JOIN pedido_artigo pa ON pa.id = l.pedido_artigo_id"
        " LEFT JOIN linha_sku ls ON ls.linha_id = l.id LEFT JOIN sku ss ON ss.id = ls.sku_id"
        " WHERE l.versao_id = %s ORDER BY l.ordem, l.id", (versao_id,)).fetchall()
    pers: dict[int, list[dict[str, str]]] = {}
    for lid, cod, val in conn.execute(
            "SELECT p.linha_id, p.codigo, p.valor FROM personalizacao p JOIN proposta_linha l"
            " ON l.id = p.linha_id WHERE l.versao_id = %s ORDER BY p.linha_id, p.ordem", (versao_id,)):
        pers.setdefault(lid, []).append({"codigo": cod, "valor": val})
    return [{"id": r[0], "linha_key": r[1], "cor": r[2], "tamanho": r[3], "qtd": r[4],
             "preco_unit": str(r[5]), "preco_tabela": str(r[6]) if r[6] is not None else None,
             "preco_editado": r[7] is not None, "sku": r[8], "pedido_artigo_id": r[9],
             "artigo_novo": r[10], "sku_gerado": r[11], "personalizacoes": pers.get(r[0], [])}
            for r in rows]


def _diff_json(d: com.Diff | None) -> dict[str, Any] | None:
    if d is None:
        return None

    def linha(x: com.LinhaSnapshot) -> dict[str, Any]:
        return {"linha_key": x.linha_key, "cor": x.cor, "tamanho": x.tamanho, "qtd": x.qtd,
                "preco_unit": str(x.preco_unit)}

    return {"vazio": d.vazio, "acrescentadas": [linha(x) for x in d.acrescentadas],
            "removidas": [linha(x) for x in d.removidas],
            "alteradas": [{"linha_key": a.linha_key,
                           "campos": {k: [str(v[0]), str(v[1])] for k, v in a.campos.items()}}
                          for a in d.alteradas]}


@router.get("/propostas/{pid}")
def detalhe_proposta(pid: int, conn: Conn, u: User, versao: int | None = None) -> dict[str, Any]:
    _, numero, cliente, dono = _proposta_ou_404(conn, u, pid)
    vers = conn.execute(
        "SELECT id, n, estado, enviada_em, decidida_em, aa, evidencia FROM proposta_versao"
        " WHERE proposta_id = %s ORDER BY n", (pid,)).fetchall()
    alvo = next((v for v in vers if v[0] == versao), vers[-1] if vers else None)
    est = des.estado_proposta(conn, pid)
    eventos = [{"tipo": r[0], "quando": r[1].isoformat(), "de": r[2], "para": r[3]} for r in conn.execute(
        "SELECT tipo, ocorrido_em, de, para FROM evento WHERE proposta_id = %s ORDER BY id DESC LIMIT 40", (pid,))]
    tarefas = [{"id": r[0], "pedido_artigo_id": r[1], "artigo": r[2], "estado": r[3], "briefing": r[4],
                "maquetes": [{"n": m[0], "nome": m[1], "hash": m[2]} for m in conn.execute(
                    "SELECT n, nome, hash FROM maquete WHERE tarefa_id = %s ORDER BY n", (r[0],))]}
               for r in conn.execute(
                   "SELECT t.id, t.pedido_artigo_id, pa.descricao, t.estado, t.briefing FROM design_tarefa t"
                   " JOIN pedido_artigo pa ON pa.id = t.pedido_artigo_id WHERE t.proposta_id = %s"
                   " AND t.estado <> 'cancelada' ORDER BY t.id", (pid,))]
    cancelada = conn.execute("SELECT cancelada_em IS NOT NULL FROM proposta WHERE id = %s", (pid,)).fetchone()
    return {
        "id": pid, "numero": numero, "cliente": cliente, "dono": dono, "estado": est.value,
        "cancelada": bool(cancelada and cancelada[0]), "e_dono": u.id == dono,
        "versoes": [{"id": v[0], "n": v[1], "estado": v[2], "tipo": com.tipo_versao(v[1], com.EstadoVersao(v[2])).value,
                     "enviada_em": v[3].isoformat() if v[3] else None,
                     "decidida_em": v[4].isoformat() if v[4] else None, "aa": v[5], "evidencia": v[6],
                     "total": str(_total(conn, v[0]))} for v in vers],
        "versao": alvo[0] if alvo else None,
        "linhas": _linhas(conn, alvo[0]) if alvo else [],
        "revisao": com.revisao_da_versao(conn, alvo[0]) if alvo else None,
        "diff": _diff_json(com.diff_para_decisao(conn, alvo[0])) if alvo else None,
        "tarefas": tarefas, "eventos": eventos,
    }


@router.post("/propostas/{pid}/versoes", status_code=201)
def nova_versao(pid: int, conn: Conn, u: User) -> dict[str, int]:
    _proposta_ou_404(conn, u, pid)
    return {"id": com.criar_versao(conn, proposta_id=pid, autor=u)}


class NovaLinha(BaseModel):
    sku_codigo: str | None = None
    pedido_artigo_id: int | None = None
    cor: str
    tamanho: str
    qtd: int
    preco_unit: Decimal | None = None
    personalizacoes: list[dict[str, str]] = []
    revisao: str | None = None   # se vier, só grava se ninguém alterou a versão entretanto


@router.post("/versoes/{vid}/linhas", status_code=201)
def nova_linha(vid: int, body: NovaLinha, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    if (body.sku_codigo is None) == (body.pedido_artigo_id is None):
        raise ValueError("indique um SKU existente ou um artigo novo")
    if body.revisao is not None and body.revisao != com.revisao_da_versao(conn, vid):
        raise com.ConflitoEdicao("a proposta foi alterada entretanto: recarrega antes de gravar")
    sku_id = cat.garantir_sku(conn, body.sku_codigo) if body.sku_codigo else None
    chave = f"L{int(datetime.now(UTC).timestamp() * 1000)}"
    lid = com.adicionar_linha(
        conn, versao_id=vid, linha_key=chave, cor=body.cor.upper(), tamanho=body.tamanho.upper(), qtd=body.qtd,
        preco_unit=body.preco_unit or Decimal(0), sku_id=sku_id, pedido_artigo_id=body.pedido_artigo_id,
        personalizacoes=tuple(com.Personalizacao(p["codigo"], p["valor"]) for p in body.personalizacoes))
    sugerido = None
    if body.preco_unit is None:
        s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=u, em=date.today())
        sugerido = str(s.valor) if s else None
    return {"id": lid, "preco_sugerido": sugerido, "revisao": com.revisao_da_versao(conn, vid)}


class Grelha(BaseModel):
    sku_codigo: str | None = None
    pedido_artigo_id: int | None = None
    cor: str
    preco_unit: Decimal | None = None
    quantidades: dict[str, int]
    personalizacoes: list[dict[str, str]] = []
    revisao: str


@router.post("/versoes/{vid}/grelha", status_code=201)
def nova_grelha(vid: int, body: Grelha, conn: Conn, u: User) -> dict[str, Any]:
    """Uma cor × vários tamanhos de uma vez (tudo ou nada)."""
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    if (body.sku_codigo is None) == (body.pedido_artigo_id is None):
        raise ValueError("indique um SKU existente ou um artigo novo")
    sku_id = cat.garantir_sku(conn, body.sku_codigo) if body.sku_codigo else None
    ids, rev = com.adicionar_grelha(
        conn, versao_id=vid, autor=u, revisao=body.revisao, cor=body.cor, preco_unit=body.preco_unit or Decimal(0),
        quantidades=body.quantidades, sku_id=sku_id, pedido_artigo_id=body.pedido_artigo_id,
        personalizacoes=tuple(com.Personalizacao(p["codigo"], p["valor"]) for p in body.personalizacoes))
    sugerido = None
    if body.preco_unit is None:
        for lid in ids:
            s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=u, em=date.today())
            sugerido = str(s.valor) if s else sugerido
        rev = com.revisao_da_versao(conn, vid)
    return {"ids": ids, "revisao": rev, "preco_sugerido": sugerido}


class EditarLinha(BaseModel):
    qtd: int | None = None
    cor: str | None = None
    tamanho: str | None = None
    personalizacoes: list[dict[str, str]] | None = None
    revisao: str


def _pid_da_linha(conn: psycopg.Connection, lid: int) -> int:
    row = conn.execute("SELECT v.proposta_id FROM proposta_linha l JOIN proposta_versao v ON v.id = l.versao_id"
                       " WHERE l.id = %s", (lid,)).fetchone()
    if row is None:
        raise HTTPException(404, "linha não encontrada")
    return int(row[0])


@router.patch("/linhas/{lid}")
def editar_linha(lid: int, body: EditarLinha, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, _pid_da_linha(conn, lid))
    pers = None if body.personalizacoes is None else tuple(
        com.Personalizacao(p["codigo"].upper(), p["valor"]) for p in body.personalizacoes)
    rev = com.editar_linha(conn, linha_id=lid, autor=u, revisao=body.revisao, qtd=body.qtd, cor=body.cor,
                           tamanho=body.tamanho, personalizacoes=pers)
    return {"revisao": rev}


@router.delete("/linhas/{lid}")
def remover_linha(lid: int, revisao: str, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, _pid_da_linha(conn, lid))
    return {"revisao": com.remover_linha(conn, linha_id=lid, autor=u, revisao=revisao)}


@router.get("/propostas/{pid}/revisao")
def revisao_proposta(pid: int, conn: Conn, u: User, versao: int | None = None) -> dict[str, Any]:
    """Leve, para a interface detetar que outra pessoa alterou a versão aberta."""
    _proposta_ou_404(conn, u, pid)
    if versao:
        row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND id = %s",
                           (pid, versao)).fetchone()
    else:
        row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s ORDER BY n DESC LIMIT 1",
                           (pid,)).fetchone()
    if row is None:
        return {"versao": None, "revisao": None}
    return {"versao": row[0], "revisao": com.revisao_da_versao(conn, row[0])}


def _versao_info(conn: psycopg.Connection, vid: int) -> tuple[int, int, str]:
    row = conn.execute("SELECT proposta_id, n, estado FROM proposta_versao WHERE id = %s", (vid,)).fetchone()
    if row is None:
        raise HTTPException(404, "versão não encontrada")
    return int(row[0]), int(row[1]), str(row[2])


class Preco(BaseModel):
    preco: Decimal | None = None   # None = aplicar o da tabela


@router.post("/linhas/{lid}/preco")
def preco_linha(lid: int, body: Preco, conn: Conn, u: User) -> dict[str, Any]:
    if body.preco is None:
        s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=u, em=date.today())
        return {"preco": str(s.valor) if s else None}
    com.definir_preco_linha(conn, linha_id=lid, preco=body.preco, autor=u)
    return {"preco": str(body.preco)}


# Canal de email de desenvolvimento: guarda o que "enviou" em memória. O adaptador Graph substitui-o (PE-003).
CANAL_DEV = cm.CanalClienteFake()


@router.get("/propostas/{pid}/contactos")
def contactos(pid: int, conn: Conn, u: User) -> list[dict[str, Any]]:
    _proposta_ou_404(conn, u, pid)
    cli = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (pid,)).fetchone()
    return [{"id": c[0], "nome": c[1], "email": c[2], "pode_aprovar": c[3]}
            for c in com.contactos_do_cliente(conn, int(cli[0]) if cli else -1)]


class PrepararEnvio(BaseModel):
    para: str


@router.post("/versoes/{vid}/envio", status_code=201)
def preparar_envio(vid: int, body: PrepararEnvio, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    p = cm.preparar_envio(conn, versao_id=vid, para=body.para, autor=u, armazem=_armazem())
    return {"envio_id": p.envio_id, "para": p.para, "assunto": p.assunto, "corpo": p.corpo,
            "pdf_hash": p.pdf_hash, "maquetes": p.maquetes}


def _envio_da_proposta(conn: psycopg.Connection, u: Utilizador, eid: int) -> tuple[str, int]:
    row = conn.execute(
        "SELECT e.pdf_hash, p.id, p.comercial_id, p.numero, v.n FROM envio_versao e JOIN proposta_versao v"
        " ON v.id = e.versao_id JOIN proposta p ON p.id = v.proposta_id WHERE e.id = %s", (eid,)).fetchone()
    if row is None or not pode_ver_proposta(u, int(row[2])):
        raise HTTPException(404, "envio não encontrado")
    return str(row[0]), int(row[1])


@router.get("/envios/{eid}/pdf")
def pdf_do_envio(eid: int, conn: Conn, u: User) -> Response:
    sha, _ = _envio_da_proposta(conn, u, eid)
    return Response(_armazem().ler(f"{sha[:2]}/{sha}"), media_type="application/pdf",
                    headers=cabecalhos_descarga(f"proposta-{eid}.pdf", "application/pdf"))


@router.post("/envios/{eid}/confirmar")
def confirmar_envio(eid: int, conn: Conn, u: User) -> dict[str, Any]:
    _, pid = _envio_da_proposta(conn, u, eid)
    r = cm.confirmar_envio(conn, envio_id=eid, autor=u, armazem=_armazem(), canal=CANAL_DEV)
    return {"message_id": r.message_id, "ja_enviado": r.ja_enviado, "estado": des.estado_proposta(conn, pid).value}


@router.get("/dev/emails")
def dev_emails(u: User) -> list[dict[str, Any]]:
    """Emails que o canal de desenvolvimento 'enviou' (só em memória)."""
    return [{"para": m.para, "assunto": m.assunto, "anexos": [a.nome for a in m.anexos]}
            for m in CANAL_DEV.mensagens.values()]


class Resposta(BaseModel):
    tipo: com.TipoResposta
    evidencia: str
    in_reply_to: str | None = None
    versao_id: int | None = None
    remetente_email: str | None = None
    justificacao: str | None = None
    com_alteracoes: bool = False


@router.post("/propostas/{pid}/resposta")
def resposta(pid: int, body: Resposta, conn: Conn, u: User) -> dict[str, Any]:
    _proposta_ou_404(conn, u, pid)
    r = com.registar_resposta(conn, proposta_id=pid, autor=u, resposta=com.RespostaCliente(**body.model_dump()))
    return {"versao_id": r.versao_id, "tipo": r.tipo.value, "nova_versao_id": r.nova_versao_id}


class Cancelar(BaseModel):
    motivo: str


@router.post("/propostas/{pid}/cancelar")
def cancelar(pid: int, body: Cancelar, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, pid)
    com.cancelar_proposta(conn, proposta_id=pid, motivo=body.motivo, autor=u)
    return {"estado": des.estado_proposta(conn, pid).value}


@router.post("/versoes/{vid}/gerar-skus")
def gerar_skus(vid: int, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    # TODO(PE-201): a verificação no Sage (C11) passa a vir do job; em desenvolvimento assume-se OK.
    ok = os.environ.get("LACATONI_SAGE_VERIFICADO", "1") == "1"
    ids = com.gerar_skus_da_versao(conn, versao_id=vid, verificacao_sage_ok=ok)
    return {"skus": len(ids), "estado": des.estado_proposta(conn, pid).value}


# ------------------------------------------------------------------ artigos
@router.get("/artigos/pesquisa")
def pesquisa(conn: Conn, u: User, molde: str | None = None, malha: str | None = None, cor: str | None = None,
             texto: str | None = None, cliente_id: int | None = None) -> dict[str, Any]:
    prefixos = None
    if cliente_id:
        prefixos = [r[0] for r in conn.execute(
            "SELECT x.codigo FROM cliente_prefixo cp JOIN prefixo x ON x.id = cp.prefixo_id"
            " WHERE cp.cliente_id = %s", (cliente_id,))]
    r = cat.pesquisar_e_registar(conn, utilizador_id=u.id, molde=molde or None, malha=malha or None,
                                 cor=cor or None, texto=texto or None, prefixos=prefixos)
    return {"pesquisa_id": r.id, "total": r.candidatos,
            "resultados": [{"codigo": c.codigo, "categoria": c.categoria, "origem": c.origem} for c in r.resultados]}


class PedidoArtigo(BaseModel):
    pesquisa_id: int
    descricao: str
    malha: str | None = None
    molde: str | None = None
    cores: list[str] = []
    motivo_nao_reutilizar: str | None = None


@router.post("/pedidos-artigo", status_code=201)
def pedido_artigo(body: PedidoArtigo, conn: Conn, u: User) -> dict[str, int]:
    if not pode(u, Acao.EDITAR_PROPOSTA):
        raise Recusado("sem permissão")
    return {"id": cat.criar_pedido_artigo(conn, criado_por=u.id, **body.model_dump())}


# ------------------------------------------------------------------ design
@router.get("/design/tarefas")
def tarefas_design(conn: Conn, u: User) -> list[dict[str, Any]]:
    if not (pode(u, Acao.GERIR_TAREFA_DESIGN) or pode(u, Acao.EDITAR_PROPOSTA)):
        raise Recusado("sem permissão")
    return [{"id": r[0], "proposta_id": r[1], "numero": r[2], "artigo": r[3], "briefing": r[4],
             "estado": r[5], "prazo": r[6].isoformat() if r[6] else None, "dono": r[7]}
            for r in conn.execute(
                "SELECT t.id, p.id, p.numero, pa.descricao, t.briefing, t.estado, t.prazo, p.comercial_id"
                " FROM design_tarefa t JOIN proposta p ON p.id = t.proposta_id JOIN pedido_artigo pa"
                " ON pa.id = t.pedido_artigo_id WHERE t.estado <> 'cancelada' ORDER BY t.estado, t.id DESC")
            if pode_ver_proposta(u, r[7])]


class NovaTarefa(BaseModel):
    pedido_artigo_id: int
    briefing: str
    prazo: datetime | None = None


@router.post("/propostas/{pid}/design", status_code=201)
def criar_tarefa(pid: int, body: NovaTarefa, conn: Conn, u: User) -> dict[str, int]:
    _proposta_ou_404(conn, u, pid)
    return {"id": des.criar_tarefa(conn, proposta_id=pid, pedido_artigo_id=body.pedido_artigo_id,
                                   briefing=body.briefing, autor=u, prazo=body.prazo)}


class Maquete(BaseModel):
    nome: str
    tipo: str
    conteudo_base64: str


@router.post("/design/tarefas/{tid}/maquete", status_code=201)
def entregar(tid: int, body: Maquete, conn: Conn, u: User) -> dict[str, Any]:
    try:
        bruto = base64.b64decode(body.conteudo_base64, validate=True)
    except binascii.Error as exc:
        raise ValueError("ficheiro inválido (base64)") from exc
    try:
        obj = _armazem().guardar(bruto, tipo=body.tipo, nome=body.nome)
    except ConteudoRecusado as exc:
        raise ValueError(str(exc)) from exc
    mid = des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash=obj.sha256, nome=body.nome, autor=u)
    return {"id": mid, "hash": obj.sha256}


class AlteracaoMaquete(BaseModel):
    motivo: str


@router.post("/design/tarefas/{tid}/alteracao")
def alteracao_maquete(tid: int, body: AlteracaoMaquete, conn: Conn, u: User) -> dict[str, str]:
    des.pedir_alteracao_maquete(conn, tarefa_id=tid, motivo=body.motivo, autor=u)
    return {"estado": "pedida"}


@router.get("/ficheiros/{sha}")
def ficheiro(sha: str, conn: Conn, u: User) -> Response:
    if not pode(u, Acao.VER_PROPOSTA) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise HTTPException(404)
    row = conn.execute("SELECT nome FROM maquete WHERE hash = %s LIMIT 1", (sha,)).fetchone()
    if row is None:
        raise HTTPException(404)
    dados = _armazem().ler(f"{sha[:2]}/{sha}")
    tipo = "application/pdf" if dados.startswith(b"%PDF") else "image/png" if dados.startswith(b"\x89PNG") \
        else "image/jpeg" if dados.startswith(b"\xff\xd8") else "application/octet-stream"
    return Response(dados, media_type=tipo, headers=cabecalhos_descarga(str(row[0]), tipo))


# ------------------------------------------------------------------ SKUs / guardrail
@router.get("/skus/pendentes")
def skus_pendentes(conn: Conn, u: User) -> list[dict[str, Any]]:
    if not pode(u, Acao.VALIDAR_SKU):
        raise Recusado("sem permissão")
    return [{"id": r[0], "codigo": r[1], "numero": r[2], "gerado_em": r[3].isoformat(), "aprovador": r[4]}
            for r in conn.execute(
                "SELECT s.id, s.codigo, p.numero, s.gerado_em, v.decidida_por FROM sku s"
                " JOIN linha_sku ls ON ls.sku_id = s.id JOIN proposta_linha l ON l.id = ls.linha_id"
                " JOIN proposta_versao v ON v.id = l.versao_id JOIN proposta p ON p.id = v.proposta_id"
                " WHERE s.validacao = 'pendente' ORDER BY s.gerado_em, s.codigo")]


class Validacao(BaseModel):
    ids: list[int]
    acao: cat.AcaoValidacao
    motivo: str | None = None
    tipo_erro: str | None = None


@router.post("/skus/validar")
def validar(body: Validacao, conn: Conn, u: User) -> dict[str, int]:
    aprovadores = {r[0] for r in conn.execute(
        "SELECT DISTINCT v.decidida_por FROM linha_sku ls JOIN proposta_linha l ON l.id = ls.linha_id"
        " JOIN proposta_versao v ON v.id = l.versao_id WHERE ls.sku_id = ANY(%s)", (body.ids,))}
    n = cat.validar_skus(conn, sku_ids=body.ids, acao=body.acao, validador=u,
                         aprovador_da_versao_id=u.id if u.id in aprovadores else None,
                         motivo=body.motivo, tipo_erro=body.tipo_erro)
    return {"validados": n}


@router.get("/guardrail")
def guardrail(conn: Conn, u: User) -> dict[str, Any]:
    c = cat.criterio_guardrail(conn, date.today())
    return {"ativa": is_enabled(conn, cat.FLAG_GUARDRAIL), "unidades": c.unidades, "cumpre": c.cumpre,
            "data_cumprimento": c.data_cumprimento.isoformat() if c.data_cumprimento else None,
            "ultima_correcao": c.ultima_correcao.isoformat() if c.ultima_correcao else None}


# ------------------------------------------------------------------ preços
class CsvPrecos(BaseModel):
    texto: str
    nome: str = "tabela"


@router.post("/precos/pre-visualizar")
def pv_precos(body: CsvPrecos, conn: Conn, u: User) -> dict[str, Any]:
    if not pode(u, Acao.GERIR_PRECOS):
        raise Recusado("sem permissão")
    pv = com.pre_visualizar(body.texto)
    return {"ok": pv.ok, "erros": [{"linha": n, "motivo": m} for n, m in pv.erros],
            "linhas": [{"tipo": x.tipo, "chave": x.chave, "escalao": x.escalao_qtd, "valor": str(x.valor),
                        "inicio": x.inicio.isoformat(), "fim": x.fim.isoformat() if x.fim else None}
                       for x in pv.linhas[:200]], "total": len(pv.linhas)}


@router.post("/precos/importar", status_code=201)
def importar(body: CsvPrecos, conn: Conn, u: User) -> dict[str, int]:
    return {"linhas": com.importar_precos(conn, body.texto, nome=body.nome, autor=u)}


@router.get("/precos")
def precos(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"id": r[0], "nome": r[1], "importada_em": r[2].isoformat(), "por": r[3]} for r in conn.execute(
        "SELECT t.id, t.nome, t.importada_em, u.nome FROM tabela_preco t JOIN utilizador u"
        " ON u.id = t.importada_por ORDER BY t.id DESC LIMIT 20")]


# ------------------------------------------------------------------ KPIs, notificações
@router.get("/kpis")
def kpis(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"id": linha.id, "nome": linha.nome, "versao_query": linha.versao_query, "n": linha.medida.n,
             "p50": linha.medida.p50, "p90": linha.medida.p90, "extra": linha.medida.extra,
             "baseline": linha.baseline, "meta": linha.meta, "janela_dias": linha.janela_dias,
             "amostra_suficiente": linha.amostra_suficiente}
            for linha in kpi.painel(conn, datetime.now(UTC))]


@router.get("/notificacoes")
def notificacoes(conn: Conn, u: User) -> list[dict[str, Any]]:
    papeis = [p.value for p in u.papeis]
    return [{"id": r[0], "tipo": r[1], "assunto": r[2], "numero": r[3], "estado": r[4], "criada_em": r[5].isoformat()}
            for r in conn.execute(
                "SELECT n.id, n.tipo, n.assunto, p.numero, n.estado, n.criada_em FROM notificacao n"
                " LEFT JOIN proposta p ON p.id = n.proposta_id WHERE n.destinatario_id = %s"
                " OR (n.destinatario_id IS NULL AND n.destinatario_papel = ANY(%s)) ORDER BY n.id DESC LIMIT 30",
                (u.id, papeis))]


# ------------------------------------------------------------------ erros -> HTTP
def criar_app() -> FastAPI:
    app = FastAPI(title="Lacatoni · Pré-encomenda", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.include_router(router)

    def erro(codigo: int, exc: Exception) -> JSONResponse:
        return JSONResponse({"erro": str(exc) or exc.__class__.__name__, "tipo": exc.__class__.__name__},
                            status_code=codigo)

    @app.exception_handler(Recusado)
    async def _recusado(_: Request, exc: Recusado) -> JSONResponse:
        return erro(403, exc)

    @app.exception_handler(com.Conflito)
    async def _conflito(_: Request, exc: com.Conflito) -> JSONResponse:
        return erro(409, exc)

    @app.exception_handler(com.ErrosGeracao)
    async def _geracao(_: Request, exc: com.ErrosGeracao) -> JSONResponse:
        return erro(409, exc)

    @app.exception_handler(cm.EnvioFalhou)
    async def _envio(_: Request, exc: cm.EnvioFalhou) -> JSONResponse:
        return erro(502, exc)

    @app.exception_handler(com.VerificacaoPendente)
    async def _verif(_: Request, exc: com.VerificacaoPendente) -> JSONResponse:
        return erro(503, exc)

    @app.exception_handler(cat.ConflitoCatalogo)
    async def _cc(_: Request, exc: cat.ConflitoCatalogo) -> JSONResponse:
        return erro(409, exc)

    @app.exception_handler(LookupError)
    async def _lookup(_: Request, exc: LookupError) -> JSONResponse:
        return erro(404, exc)

    @app.exception_handler(ValueError)
    async def _valor(_: Request, exc: ValueError) -> JSONResponse:
        return erro(422, exc)

    @app.exception_handler(InvalidOperation)
    async def _dec(_: Request, exc: InvalidOperation) -> JSONResponse:
        return erro(422, exc)

    @app.exception_handler(psycopg.errors.UniqueViolation)
    async def _uq(_: Request, exc: psycopg.errors.UniqueViolation) -> JSONResponse:
        return erro(409, Exception("já existe um registo igual"))

    @app.exception_handler(psycopg.errors.RaiseException)
    async def _db(_: Request, exc: psycopg.errors.RaiseException) -> JSONResponse:
        return erro(409, Exception(str(exc).splitlines()[0]))

    if FRONTEND.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="fe")
    return app


app = criar_app()
