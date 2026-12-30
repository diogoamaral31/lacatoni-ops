"""Rotas da triagem (PE-303), da importação de CSV (PE-305), da caixa de avisos (PE-501), dos tamanhos
por molde (PE-308) e das definições do painel (PE-118)."""
from __future__ import annotations

import os
from dataclasses import asdict
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter
from pydantic import BaseModel, Field

from lacatoni_ops import agente as ag
from lacatoni_ops import catalogo as cat
from lacatoni_ops import comunicacao as cm
from lacatoni_ops import ingestao as ing
from lacatoni_ops import kpi
from lacatoni_ops.platform.authz import Acao, exigir

from .comum import Conn, User, dados_base64, proposta_ou_404, versao_info

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ triagem
def _item(i: ing.ItemTriagem, nomes: dict[int, str], pedidos: dict[int, dict[str, Any]]) -> dict[str, Any]:
    return {"id": i.id, "remetente": i.remetente, "assunto": i.assunto, "corpo": i.corpo,
            "recebida_em": i.recebida_em.isoformat(), "estado": i.estado, "aviso": i.aviso, "filtro": i.filtro,
            "proposta_id": i.proposta_id,
            "clientes_sugeridos": [{"id": c, "nome": nomes.get(c, "")} for c in i.clientes_sugeridos],
            "propostas_sugeridas": [{"id": p, "numero": n} for p, n in i.propostas_sugeridas],
            "pedido": pedidos.get(i.id),          # PE-612: o que o agente leu, se o pedido for de quem vê
            "anexos": [{"nome": n, "aviso": a} for n, a in i.anexos]}


@router.get("/triagem")
def triagem(conn: Conn, u: User, estado: str = "por_triar") -> list[dict[str, Any]]:
    itens = ing.listar_triagem(conn, u, estado=estado)
    nomes: dict[int, str] = dict(conn.execute("SELECT id, nome FROM cliente WHERE id = ANY(%s)",
                                              (sorted({c for i in itens for c in i.clientes_sugeridos}),)).fetchall())
    pedidos = ag.pedidos_das_mensagens(conn, u, [i.id for i in itens])
    return [_item(i, nomes, pedidos) for i in itens]


class Associar(BaseModel):
    proposta_id: int


class NovaDeMensagem(BaseModel):
    cliente_id: int


class Motivo(BaseModel):
    motivo: str = Field(max_length=500)


@router.post("/triagem/{mid}/associar")
def associar(mid: int, body: Associar, conn: Conn, u: User) -> dict[str, str]:
    ing.associar(conn, mensagem_id=mid, proposta_id=body.proposta_id, autor=u)
    return {"estado": "associada"}


@router.post("/triagem/{mid}/proposta", status_code=201)
def proposta_de_mensagem(mid: int, body: NovaDeMensagem, conn: Conn, u: User) -> dict[str, int]:
    return {"proposta_id": ing.criar_proposta_de_mensagem(conn, mensagem_id=mid, cliente_id=body.cliente_id, autor=u)}


@router.post("/triagem/{mid}/descartar")
def descartar(mid: int, body: Motivo, conn: Conn, u: User) -> dict[str, str]:
    ing.descartar(conn, mensagem_id=mid, motivo=body.motivo, autor=u)
    return {"estado": "descartada"}


@router.post("/triagem/{mid}/recuperar")
def recuperar(mid: int, conn: Conn, u: User) -> dict[str, str]:
    ing.recuperar(conn, mensagem_id=mid, autor=u)
    return {"estado": "por_triar"}


# ------------------------------------------------------------------ CSV do cliente
CSV_B64 = Annotated[str, Field(max_length=8_000_000)]
CORES = Annotated[dict[Annotated[str, Field(max_length=200)], Annotated[str, Field(max_length=8)]], Field(max_length=100)]


class Csv(BaseModel):
    conteudo_base64: CSV_B64
    artigo: str | None = Field(default=None, max_length=200)
    cor_padrao: str = Field(default="", max_length=8)
    cores: CORES = {}


class ImportarCsv(Csv):
    revisao: str
    sku_codigo: str | None = Field(default=None, max_length=15)
    pedido_artigo_id: int | None = None


class MapeamentoCsv(BaseModel):
    cabecalho: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=50)]
    colunas: dict[Annotated[str, Field(max_length=20)], Annotated[str, Field(max_length=200)]]


def _cliente(conn: psycopg.Connection, u: User, vid: int) -> int:
    pid, _, _ = versao_info(conn, vid)
    proposta_ou_404(conn, u, pid)
    row = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (pid,)).fetchone()
    return int(row[0]) if row else 0


@router.post("/versoes/{vid}/csv/pre-visualizar")
def pre_visualizar(vid: int, body: Csv, conn: Conn, u: User) -> dict[str, Any]:
    _cliente(conn, u, vid)
    exigir(u, Acao.EDITAR_PROPOSTA)
    p = ing.pre_visualizar_csv(conn, versao_id=vid, dados=dados_base64(body.conteudo_base64), artigo=body.artigo,
                               cor_padrao=body.cor_padrao, cores=body.cores)
    return {**asdict(p), "unidades": p.unidades}


@router.post("/versoes/{vid}/csv/mapeamento")
def mapeamento(vid: int, body: MapeamentoCsv, conn: Conn, u: User) -> dict[str, str]:
    ing.guardar_mapeamento(conn, cliente_id=_cliente(conn, u, vid), cabecalho=body.cabecalho,
                           mapeamento=ing.Mapeamento(body.colunas), autor=u)
    return {"estado": "guardado"}


@router.post("/versoes/{vid}/csv/importar", status_code=201)
def importar(vid: int, body: ImportarCsv, conn: Conn, u: User) -> dict[str, Any]:
    _cliente(conn, u, vid)
    ids, revisao, unidades = ing.importar_csv(
        conn, versao_id=vid, autor=u, revisao=body.revisao, dados=dados_base64(body.conteudo_base64),
        sku_codigo=body.sku_codigo, pedido_artigo_id=body.pedido_artigo_id, artigo=body.artigo,
        cor_padrao=body.cor_padrao, cores=body.cores)
    return {"linhas": len(ids), "unidades": unidades, "revisao": revisao}


# ------------------------------------------------------------------ avisos na app
class Preferencia(BaseModel):
    canal: str = Field(max_length=10)


@router.get("/inbox")
def inbox(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"id": i.id, "assunto": i.assunto, "corpo": i.corpo, "criada_em": i.criada_em.isoformat(), "lida": i.lida}
            for i in cm.ler_inbox(conn, u.id)]


@router.post("/inbox/{item}/lida")
def lida(item: int, conn: Conn, u: User) -> dict[str, str]:
    cm.marcar_lida(conn, u.id, item)
    return {"estado": "lida"}


@router.get("/preferencias")
def preferencias(conn: Conn, u: User) -> dict[str, Any]:
    return {"canal": cm.preferencia_de(conn, u.id), "email_disponivel": bool(os.environ.get("LACATONI_SMTP_HOST"))}


@router.put("/preferencias")
def guardar_preferencias(body: Preferencia, conn: Conn, u: User) -> dict[str, str]:
    cm.definir_preferencia(conn, u.id, body.canal)
    return {"canal": body.canal}


# ------------------------------------------------------------------ tamanhos por molde
class Tamanhos(BaseModel):
    tamanhos: Annotated[list[Annotated[str, Field(max_length=8)]], Field(max_length=60)]


@router.get("/moldes/{molde}/tamanhos")
def tamanhos(molde: str, conn: Conn, u: User) -> dict[str, list[str]]:
    return {"tamanhos": sorted(cat.tamanhos_do_molde(conn, molde))}


@router.put("/moldes/{molde}/tamanhos")
def definir_tamanhos(molde: str, body: Tamanhos, conn: Conn, u: User) -> dict[str, list[str]]:
    cat.definir_tamanhos_do_molde(conn, autor=u, molde=molde, tamanhos=body.tamanhos)
    return {"tamanhos": sorted(cat.tamanhos_do_molde(conn, molde))}


# ------------------------------------------------------------------ painel
class Baseline(BaseModel):
    valor: float | None = Field(allow_inf_nan=False)
    nota: str = Field(max_length=500)


@router.get("/kpis/por-medir")
def por_medir(u: User) -> list[dict[str, str]]:
    exigir(u, Acao.VER_KPIS)
    return [{"id": i, "nome": n, "motivo": m} for i, n, m in kpi.POR_MEDIR]


@router.post("/kpis/{id_kpi}/baseline", status_code=201)
def baseline(id_kpi: str, body: Baseline, conn: Conn, u: User) -> dict[str, str]:
    exigir(u, Acao.GERIR_PIPELINE)
    kpi.definir_baseline(conn, kpi=id_kpi, valor=body.valor, nota=body.nota, autor_id=u.id)
    return {"estado": "registada"}
