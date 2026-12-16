"""Registo dos artigos gerados (PE-114) e validação humana dos SKUs (PE-115, guardrail D17)."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

import psycopg

from lacatoni_ops.platform.auditoria import registar
from lacatoni_ops.platform.authz import (
    Acao,
    Recusado,
    Utilizador,
    desligar_flag_autorizado,
    pode,
    pode_validar_sku,
)
from lacatoni_ops.platform.flags import set_flag

from .catalogos import valores_ativos
from .codigos import decompor, montar
from .gerador import Catalogos, EntradaSku, Existente, Resultado

FLAG_GUARDRAIL = "sku.aprovacao_humana"
_LOCK_MOLDE = 74_001_002


class ConflitoCatalogo(Exception):
    pass


def carregar_catalogos(conn: psycopg.Connection) -> Catalogos:
    return Catalogos(*(frozenset(valores_ativos(conn, c))
                       for c in ("prefixo", "molde", "malha", "cor", "tamanho")))


def codigos_dos_niveis(entradas: Iterable[EntradaSku], aa: str) -> set[str]:
    """Todos os códigos (4 níveis) que as entradas produziriam; entradas inválidas são ignoradas
    (o gerador reporta-as)."""
    out: set[str] = set()
    for e in entradas:
        try:
            s = decompor(montar(aa, e.prefixo, e.molde, e.malha, e.cor, e.tamanho))
        except ValueError:
            continue
        if s:
            out |= {s.pai, s.nivel_malha, s.nivel_cor, s.sku}
    return out


def carregar_existentes(conn: psycopg.Connection, codigos: Iterable[str]) -> dict[str, Existente]:
    """O que já existe com cada código: com registo na app (componentes) ou só no Sage."""
    cods = sorted(set(codigos))
    out: dict[str, Existente] = {}
    if not cods:
        return out
    for cod, aa, xx, mo in conn.execute(
            "SELECT p.codigo, p.aa, x.codigo, m.codigo FROM artigo_pai p JOIN prefixo x ON x.id = p.prefixo_id"
            " JOIN molde m ON m.id = p.molde_id WHERE p.codigo = ANY(%s)", (cods,)):
        out[cod] = Existente((aa, xx, mo))
    for cod, aa, xx, mo, ml in conn.execute(
            "SELECT am.codigo, p.aa, x.codigo, mo.codigo, ml.codigo FROM artigo_malha am"
            " JOIN artigo_pai p ON p.id = am.artigo_pai_id JOIN prefixo x ON x.id = p.prefixo_id"
            " JOIN molde mo ON mo.id = p.molde_id JOIN malha ml ON ml.id = am.malha_id"
            " WHERE am.codigo = ANY(%s)", (cods,)):
        out[cod] = Existente((aa, xx, mo, ml))
    for cod, aa, xx, mo, ml, ca, cb in conn.execute(
            "SELECT ac.codigo, p.aa, x.codigo, mo.codigo, ml.codigo, a.codigo, b.codigo FROM artigo_cor ac"
            " JOIN artigo_malha am ON am.id = ac.artigo_malha_id JOIN artigo_pai p ON p.id = am.artigo_pai_id"
            " JOIN prefixo x ON x.id = p.prefixo_id JOIN molde mo ON mo.id = p.molde_id"
            " JOIN malha ml ON ml.id = am.malha_id JOIN cor a ON a.id = ac.cor_a_id JOIN cor b ON b.id = ac.cor_b_id"
            " WHERE ac.codigo = ANY(%s)", (cods,)):
        out[cod] = Existente((aa, xx, mo, ml, ca + cb))
    for cod, aa, xx, mo, ml, ca, cb, ta in conn.execute(
            "SELECT s.codigo, p.aa, x.codigo, mo.codigo, ml.codigo, a.codigo, b.codigo, t.codigo FROM sku s"
            " JOIN artigo_cor ac ON ac.id = s.artigo_cor_id JOIN artigo_malha am ON am.id = ac.artigo_malha_id"
            " JOIN artigo_pai p ON p.id = am.artigo_pai_id JOIN prefixo x ON x.id = p.prefixo_id"
            " JOIN molde mo ON mo.id = p.molde_id JOIN malha ml ON ml.id = am.malha_id"
            " JOIN cor a ON a.id = ac.cor_a_id JOIN cor b ON b.id = ac.cor_b_id JOIN tamanho t ON t.id = s.tamanho_id"
            " WHERE s.codigo = ANY(%s)", (cods,)):
        out[cod] = Existente((aa, xx, mo, ml, ca + cb, ta))
    # só existem sem registo hierárquico: SKUs "soltos" da app e artigos do Sage
    for (cod,) in conn.execute("SELECT codigo FROM sku WHERE codigo = ANY(%s) AND artigo_cor_id IS NULL", (cods,)):
        out.setdefault(cod, Existente(None))
    for (cod,) in conn.execute("SELECT codigo FROM artigo_sage WHERE codigo = ANY(%s)", (cods,)):
        out.setdefault(cod, Existente(None))
    return out


def _id(conn: psycopg.Connection, tabela: str, codigo: str) -> int:
    row = conn.execute(f"SELECT id FROM {tabela} WHERE codigo = %s", (codigo,)).fetchone()  # noqa: S608
    if row is None:
        raise LookupError(f"{tabela} {codigo} não existe")
    return int(row[0])


def materializar(conn: psycopg.Connection, resultado: Resultado, *, guardrail_ativa: bool) -> dict[str, int]:
    """Cria os níveis em falta, de cima para baixo (`ON CONFLICT DO NOTHING`: duas propostas
    concorrentes que partilhem o pai não colidem). Devolve linha_key -> id do SKU."""
    if not resultado.ok or resultado.skus is None:
        raise ValueError("só se materializa um resultado sem erros")
    with conn.transaction():
        for n in resultado.novos:
            c = n.codigo
            if n.nivel == "pai":
                conn.execute(
                    "INSERT INTO artigo_pai (codigo, aa, prefixo_id, molde_id) VALUES (%s, %s, %s, %s)"
                    " ON CONFLICT (codigo) DO NOTHING",
                    (c, c[0:2], _id(conn, "prefixo", c[2:4]), _id(conn, "molde", c[4:7])))
            elif n.nivel == "malha":
                conn.execute(
                    "INSERT INTO artigo_malha (codigo, artigo_pai_id, malha_id) VALUES (%s, %s, %s)"
                    " ON CONFLICT (codigo) DO NOTHING",
                    (c, _id(conn, "artigo_pai", c[:7]), _id(conn, "malha", c[7:9])))
            elif n.nivel == "cor":
                conn.execute(
                    "INSERT INTO artigo_cor (codigo, artigo_malha_id, cor_a_id, cor_b_id) VALUES (%s,%s,%s,%s)"
                    " ON CONFLICT (codigo) DO NOTHING",
                    (c, _id(conn, "artigo_malha", c[:9]), _id(conn, "cor", c[9:11]), _id(conn, "cor", c[11:13])))
            else:
                conn.execute(
                    "INSERT INTO sku (codigo, artigo_cor_id, tamanho_id, validacao, validado_em, validacao_automatica)"
                    " VALUES (%s, %s, %s, %s, CASE WHEN %s THEN NULL ELSE now() END, NOT %s)"
                    " ON CONFLICT (codigo) DO NOTHING",
                    (c, _id(conn, "artigo_cor", c[:13]), _id(conn, "tamanho", c[13:15]),
                     "pendente" if guardrail_ativa else "aprovado", guardrail_ativa, guardrail_ativa))
        return {lk: _id(conn, "sku", cod) for lk, cod in resultado.skus.items()}


def garantir_sku(conn: psycopg.Connection, codigo: str) -> int:
    """Id do SKU de um artigo que já existe no Sage (sem validação: é histórico). Cria o registo
    na app se faltar; recusa códigos que o Sage nunca viu nem a app gerou."""
    row = conn.execute("SELECT id FROM sku WHERE codigo = %s", (codigo,)).fetchone()
    if row:
        return int(row[0])
    if conn.execute("SELECT 1 FROM artigo_sage WHERE codigo = %s", (codigo,)).fetchone() is None:
        raise LookupError(f"artigo {codigo} não existe no Sage nem na app")
    new = conn.execute("INSERT INTO sku (codigo) VALUES (%s) ON CONFLICT (codigo) DO UPDATE"
                       " SET codigo = EXCLUDED.codigo RETURNING id", (codigo,)).fetchone()
    if new is None:
        raise RuntimeError("falha ao registar o SKU")
    return int(new[0])


def proximo_molde(conn: psycopg.Connection, nome: str) -> str:
    """Atribui o próximo número de molde, de forma única (sequência no catálogo)."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_MOLDE,))
        row = conn.execute("SELECT coalesce(max(codigo::int), 0) + 1 FROM molde").fetchone()
        n = int(row[0]) if row else 1
        if n > 999:
            raise ConflitoCatalogo("esgotados os números de molde (999)")
        codigo = f"{n:03d}"
        conn.execute("INSERT INTO molde (codigo, nome) VALUES (%s, %s)", (codigo, nome or codigo))
        return codigo


@dataclass(frozen=True)
class DadosPedido:
    descricao: str
    molde: str | None
    malha: str | None
    prefixo: str | None


def dados_pedido(conn: psycopg.Connection, pedido_id: int) -> DadosPedido:
    row = conn.execute(
        "SELECT p.descricao, mo.codigo, ml.codigo, x.codigo FROM pedido_artigo p"
        " LEFT JOIN molde mo ON mo.id = p.molde_id LEFT JOIN malha ml ON ml.id = p.malha_id"
        " LEFT JOIN prefixo x ON x.id = p.prefixo_id WHERE p.id = %s", (pedido_id,)).fetchone()
    if row is None:
        raise LookupError(f"pedido de artigo {pedido_id} não existe")
    return DadosPedido(*row)


def garantir_molde(conn: psycopg.Connection, pedido_id: int) -> str:
    """Molde do pedido; se ainda não tem, atribui-se um novo (Q4: molde global, número seguinte)."""
    with conn.transaction():
        d = dados_pedido(conn, pedido_id)
        if d.molde:
            return d.molde
        codigo = proximo_molde(conn, d.descricao)
        conn.execute("UPDATE pedido_artigo SET molde_id = (SELECT id FROM molde WHERE codigo = %s)"
                     " WHERE id = %s", (codigo, pedido_id))
        return codigo


def corrigir_pedido_artigo(conn: psycopg.Connection, pedido_id: int, *, prefixo: str | None = None,
                           malha: str | None = None, molde: str | None = None) -> bool:
    """Muda o prefixo, a malha ou o molde de um pedido de artigo (None = fica como está).
    Devolve se mudou alguma coisa."""
    atual = dados_pedido(conn, pedido_id)
    mudou = False
    for categoria, novo, antes in (("prefixo", prefixo, atual.prefixo), ("malha", malha, atual.malha),
                                   ("molde", molde, atual.molde)):
        if not novo or novo == antes:
            continue
        if novo not in valores_ativos(conn, categoria):
            raise ValueError(f"{categoria} {novo!r} inexistente ou inativo no catálogo")
        conn.execute(f"UPDATE pedido_artigo SET {categoria}_id = (SELECT id FROM {categoria}"  # noqa: S608
                     " WHERE codigo = %s) WHERE id = %s", (novo, pedido_id))
        mudou = True
    return mudou


def codigos_rejeitados(conn: psycopg.Connection, codigos: Iterable[str]) -> set[str]:
    """Dos códigos dados, os que a guardrail já rejeitou: não se voltam a usar (PE-115)."""
    return {str(r[0]) for r in conn.execute(
        "SELECT codigo FROM sku WHERE codigo = ANY(%s) AND validacao = 'rejeitado'", (sorted(set(codigos)),))}


# ---------------------------------------------------------------- guardrail (PE-115)
class AcaoValidacao(StrEnum):
    APROVAR = "aprovado"
    CORRIGIR = "corrigido"     # o validador corrigiu o pedido/catálogo e aprova: conta como correção (KN4)
    REJEITAR = "rejeitado"     # volta a `a_codificar` até ser refeito


def validar_skus(conn: psycopg.Connection, *, sku_ids: Sequence[int], acao: AcaoValidacao,
                 validador: Utilizador, aprovador_da_versao_id: int | None,
                 motivo: str | None = None, tipo_erro: str | None = None) -> int:
    """Valida um lote de SKUs pendentes. Segregação de funções: quem aprovou a versão não valida."""
    if not pode_validar_sku(validador, aprovador_da_versao_id=aprovador_da_versao_id):
        raise Recusado(f"utilizador {validador.id} não pode validar estes SKUs")
    if acao != AcaoValidacao.APROVAR and not ((motivo or "").strip() and (tipo_erro or "").strip()):
        raise ValueError("corrigir ou rejeitar exige motivo e tipo de erro")
    ids = sorted(set(sku_ids))
    if not ids:
        raise ValueError("lote vazio")
    with conn.transaction():
        n = conn.execute(
            "UPDATE sku SET validacao = %s, validado_por = %s, validado_em = now(), motivo_validacao = %s,"
            " tipo_erro = %s WHERE id = ANY(%s) AND validacao = 'pendente'",
            (acao.value, validador.id, (motivo or "").strip() or None, (tipo_erro or "").strip() or None,
             ids)).rowcount
        if n != len(ids):
            raise ConflitoCatalogo("há SKUs que não estão pendentes: nada foi alterado")
        registar(conn, utilizador_id=validador.id, acao=f"sku.{acao.value}", objeto_tipo="sku_lote",
                 objeto_id=",".join(map(str, ids)),
                 dados={"motivo": motivo, "tipo_erro": tipo_erro, "n": n})
    return n


@dataclass(frozen=True)
class KN4:
    gerados: int
    corrigidos: int
    rejeitados: int

    @property
    def taxa(self) -> float | None:
        return (self.corrigidos + self.rejeitados) / self.gerados if self.gerados else None


def kn4(conn: psycopg.Connection, desde: datetime, ate: datetime) -> KN4:
    """KN4: SKUs corrigidos ou rejeitados na guardrail ÷ SKUs gerados (com validação humana)."""
    row = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE validacao = 'corrigido'),"
        " count(*) FILTER (WHERE validacao = 'rejeitado') FROM sku"
        " WHERE validacao IS NOT NULL AND NOT validacao_automatica AND gerado_em >= %s AND gerado_em < %s",
        (desde, ate)).fetchone()
    return KN4(*(int(x) for x in row)) if row else KN4(0, 0, 0)


@dataclass(frozen=True)
class CriterioGuardrail:
    unidades: int                     # nós de catálogo (artigo_cor) validados sem correção desde a última
    ultima_correcao: datetime | None
    cumpre: bool
    data_cumprimento: date | None


def criterio_guardrail(conn: psycopg.Connection, hoje: date, *, min_unidades: int = 200,
                       dias: int = 28) -> CriterioGuardrail:
    """Critério para desligar a guardrail (A10): `dias` dias **e** `min_unidades` nós de catálogo
    validados sem nenhuma correção humana (por nó, porque os SKUs de uma proposta partilham pai,
    malha e cor). Uma correção ou rejeição reinicia a contagem."""
    ultima = conn.execute(
        "SELECT max(validado_em) FROM sku WHERE validacao IN ('corrigido', 'rejeitado')").fetchone()
    ultima_correcao: datetime | None = ultima[0] if ultima else None
    rows = conn.execute(
        "SELECT min(validado_em) AS primeira FROM sku WHERE validacao = 'aprovado' AND NOT validacao_automatica"
        " AND artigo_cor_id IS NOT NULL AND (%s::timestamptz IS NULL OR validado_em > %s::timestamptz)"
        " GROUP BY artigo_cor_id ORDER BY primeira", (ultima_correcao, ultima_correcao)).fetchall()
    primeiras = [r[0] for r in rows]
    if len(primeiras) < min_unidades:
        return CriterioGuardrail(len(primeiras), ultima_correcao, False, None)
    inicio = ultima_correcao or primeiras[0]
    data = max(primeiras[min_unidades - 1].date(), inicio.date() + timedelta(days=dias))
    return CriterioGuardrail(len(primeiras), ultima_correcao, hoje >= data, data)


def desligar_guardrail(conn: psycopg.Connection, *, autores: Sequence[Utilizador]) -> None:
    """Desligar exige duas pessoas distintas com permissão (5.E). Fica auditado."""
    if not desligar_flag_autorizado(autores):
        raise Recusado("desligar a guardrail exige duas pessoas distintas com permissão de administração")
    ids = sorted({a.id for a in autores})
    with conn.transaction():
        set_flag(conn, FLAG_GUARDRAIL, False, autor="+".join(map(str, ids)))
        registar(conn, utilizador_id=ids[0], acao="flag.desligada", objeto_tipo="flag",
                 objeto_id=FLAG_GUARDRAIL, dados={"autores": ids})


def ligar_guardrail(conn: psycopg.Connection, *, autor: Utilizador) -> None:
    if not pode(autor, Acao.ALTERAR_FLAG):
        raise Recusado("sem permissão")
    with conn.transaction():
        set_flag(conn, FLAG_GUARDRAIL, True, autor=str(autor.id))
        registar(conn, utilizador_id=autor.id, acao="flag.ligada", objeto_tipo="flag", objeto_id=FLAG_GUARDRAIL)

