"""PE-311 (custos e retenção) e o que faltava do PE-308 (SKU existente, tamanho do molde, recálculo)."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from lacatoni_ops.catalogo import adicionar_valor, definir_tamanhos_do_molde, tamanhos_do_molde
from lacatoni_ops.comercial import (
    adicionar_contacto,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    enviar_versao,
    pedir_alteracao,
)
from lacatoni_ops.ingestao import (
    FonteFalsa,
    adicionar_caixa,
    apagar_mensagens_antigas,
    email_falso,
    ingerir_caixa,
)
from lacatoni_ops.interpretacao import (
    InterpretadorFalso,
    Limites,
    PrecoModelo,
    RespostaFornecedor,
    apagar_interpretacoes_antigas,
    custo_por_email,
    estado_orcamento,
    interpretar_mensagem,
    recalcular,
)
from lacatoni_ops.platform import restauro
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus
from tests.helpers import novo_cliente, novo_utilizador

pytestmark = pytest.mark.db
PRECO = PrecoModelo(Decimal(1), Decimal(1))             # 1 € por milhão de tokens
DUVIDA = json.dumps({"intent": "duvida", "confianca": 1})


def sku(conn: psycopg.Connection, codigo: str) -> int:
    row = conn.execute("INSERT INTO sku (codigo) VALUES (%s) RETURNING id", (codigo,)).fetchone()
    assert row
    return int(row[0])


def preparar(conn: psycopg.Connection) -> tuple[Utilizador, int, int]:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    for cat, cod in (("cor", "AZ"), ("cor", "BR"), ("cor", "PR"), ("tamanho", "MM"), ("tamanho", "LL"),
                     ("tamanho", "XL"), ("molde", "012")):
        adicionar_valor(conn, cat, cod, cod, ordem={"MM": 1, "LL": 2, "XL": 3}.get(cod))
    pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana).id
    vid = criar_versao(conn, proposta_id=pid, autor=ana)
    adicionar_linha(conn, versao_id=vid, linha_key="k1", cor="AZBR", tamanho="MM", qtd=10, preco_unit=Decimal(9),
                    sku_id=sku(conn, "26LC012COAZBRMM"))
    return ana, pid, vid


def correr(conn: psycopg.Connection, pid: int, falso: InterpretadorFalso, ref: str = "<m1@x>",
           texto: str = "duas?", **kw: object):  # type: ignore[no-untyped-def]
    return interpretar_mensagem(conn, proposta_id=pid, mensagem_ref=ref, texto=texto, interpretador=falso,
                                dormir=lambda _: None, preco=PRECO, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------- PE-308
def operacao(**op: object) -> InterpretadorFalso:
    return InterpretadorFalso(json.dumps({"intent": "alteracao", "confianca": 1, "operacoes": [op]}))


def motivo(r) -> str:  # type: ignore[no-untyped-def]
    return str(r.relatorio["operacoes"][0]["motivo"])


def test_new_line_needs_an_existing_sku_for_that_article(conn: psycopg.Connection) -> None:
    _, pid, _ = preparar(conn)
    sem = correr(conn, pid, operacao(tipo="acrescentar", cor="AZBR", tamanho="LL", quantidade=2), "<a@x>", "mais 2 LL")
    assert "SKU" in motivo(sem) and sem.relatorio and not sem.relatorio["aplicavel"]
    sku(conn, "25LC012COAZBRLL")                       # mesmo artigo, criado noutro ano: reutiliza-se
    com = correr(conn, pid, operacao(tipo="acrescentar", cor="AZBR", tamanho="LL", quantidade=2), "<b@x>", "mais 2 LL")
    assert com.relatorio and com.relatorio["aplicavel"]
    troca = correr(conn, pid, operacao(tipo="alterar_cor", linha_key="k1", cor="PRBR"), "<c@x>", "em preto")
    assert "SKU" in motivo(troca)


def test_two_articles_make_a_new_line_ambiguous_unless_the_code_is_written(conn: psycopg.Connection) -> None:
    _, pid, vid = preparar(conn)
    adicionar_linha(conn, versao_id=vid, linha_key="k2", cor="AZBR", tamanho="XL", qtd=1, preco_unit=Decimal(9),
                    sku_id=sku(conn, "26LC013COAZBRXL"))
    sku(conn, "26LC013COAZBRLL")
    op = {"tipo": "acrescentar", "cor": "AZBR", "tamanho": "LL", "quantidade": 2}
    r = correr(conn, pid, operacao(**op), "<a@x>", "mais 2 LL")
    assert "artigo" in motivo(r)
    r = correr(conn, pid, operacao(**op), "<b@x>", "mais 2 LL do 26LC013COAZBRLL")
    assert r.relatorio and r.relatorio["aplicavel"]


def test_size_must_exist_in_the_mould_when_the_mould_is_configured(conn: psycopg.Connection) -> None:
    _, pid, _ = preparar(conn)
    admin = novo_utilizador(conn, Papel.ADMINISTRACAO)
    with pytest.raises(Recusado):
        definir_tamanhos_do_molde(conn, autor=novo_utilizador(conn, Papel.COMERCIAL), molde="012", tamanhos=["MM"])
    definir_tamanhos_do_molde(conn, autor=admin, molde="012", tamanhos=["mm"])
    assert tamanhos_do_molde(conn, "012") == {"MM"} and tamanhos_do_molde(conn, "999") == set()
    sku(conn, "26LC012COAZBRLL")
    r = correr(conn, pid, operacao(tipo="alterar_tamanho", linha_key="k1", tamanho="LL"), "<a@x>", "em L")
    assert "molde" in motivo(r)


def test_obsolete_suggestion_is_recalculated_against_the_new_version(conn: psycopg.Connection, tmp_path: Path) -> None:
    ana, pid, vid = preparar(conn)
    cliente = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (pid,)).fetchone()
    assert cliente is not None      # a resposta vem de um contacto: só assim entra sozinha na proposta (PE-602)
    adicionar_contacto(conn, cliente_id=cliente[0], nome="Carla", email="carla@clube.pt")
    armazem = ArmazemLocal(tmp_path, antivirus=SemAntivirus(), segredo=b"s" * 32)
    caixa = adicionar_caixa(conn, endereco="c@lacatoni.pt", tipo="PARTILHADA")
    fonte = FonteFalsa()
    fonte.entregar("c@lacatoni.pt", "INBOX", email_falso(mid="<m1@x>", corpo="duas?", in_reply_to="<v1@x>"))
    enviar_versao(conn, versao_id=vid, autor=ana, email_envio_id="<v1@x>")
    ingerir_caixa(conn, caixa, fonte=fonte, armazem=armazem)
    velha = correr(conn, pid, InterpretadorFalso(DUVIDA))
    nova_versao = pedir_alteracao(conn, versao_id=vid, autor=ana, evidencia="muda")
    nova = recalcular(conn, velha.id, interpretador=InterpretadorFalso(DUVIDA), armazem=armazem)
    assert nova and nova.versao_base_id == nova_versao and nova.estado == "pendente"
    assert conn.execute("SELECT estado FROM interpretacao WHERE id = %s", (velha.id,)).fetchone() == ("obsoleta",)


# ---------------------------------------------------------------- PE-311
def test_every_call_is_costed_with_the_real_usage(conn: psycopg.Connection) -> None:
    _, pid, _ = preparar(conn)
    correr(conn, pid, InterpretadorFalso(RespostaFornecedor(DUVIDA, 6000, 800)))
    assert conn.execute("SELECT tokens_entrada, tokens_saida, custo_eur FROM llm_uso").fetchone() == (
        6000, 800, Decimal("0.006800"))
    agora = datetime.now(UTC)
    assert custo_por_email(conn, agora - timedelta(days=1), agora + timedelta(days=1)) == (
        Decimal("0.006800"), 1, Decimal("0.006800"))


def test_failed_calls_cost_nothing(conn: psycopg.Connection) -> None:
    from lacatoni_ops.interpretacao import ErroDoFornecedor
    _, pid, _ = preparar(conn)
    correr(conn, pid, InterpretadorFalso(ErroDoFornecedor("x")))
    assert conn.execute("SELECT coalesce(sum(custo_eur), 0) FROM llm_uso").fetchone() == (0,)


def test_budget_cuts_at_the_limit_without_calling_the_supplier(conn: psycopg.Connection) -> None:
    _, pid, _ = preparar(conn)
    limites = Limites(dia_eur=Decimal("0.0030"), tokens_saida_max=1000)    # cada chamada reserva ~0,0015
    falso = InterpretadorFalso(RespostaFornecedor(DUVIDA, 1000, 1000))     # e custa 0,0020
    assert correr(conn, pid, falso, "<1@x>", limites=limites).estado == "pendente"
    assert estado_orcamento(conn, limites).aviso is False
    r = correr(conn, pid, falso, "<2@x>", limites=limites)
    assert r.estado == "sem_sugestao" and "orçamento" in r.motivo and len(falso.pedidos) == 1
    com_75 = Limites(dia_eur=Decimal("0.0025"))
    assert estado_orcamento(conn, com_75).aviso is True and estado_orcamento(conn, com_75).fracao >= 0.75


def test_mailbox_budget_and_separate_evaluation_budget(conn: psycopg.Connection) -> None:
    _, pid, _ = preparar(conn)
    caixa = adicionar_caixa(conn, endereco="c@lacatoni.pt", tipo="PARTILHADA")
    sem_caixa = Limites(caixa_dia_eur=Decimal("0.000001"))
    falso = InterpretadorFalso(DUVIDA)
    assert "orçamento" in correr(conn, pid, falso, "<1@x>", limites=sem_caixa, caixa_id=caixa).motivo
    so_avaliacao = Limites(dia_eur=Decimal(0))
    r = correr(conn, pid, falso, "<2@x>", limites=so_avaliacao, finalidade="avaliacao")
    assert r.estado == "pendente" and estado_orcamento(conn, so_avaliacao).gasto_eur == 0


def test_oversized_message_and_too_many_recalculations_are_refused(conn: psycopg.Connection) -> None:
    ana, pid, vid = preparar(conn)
    falso = InterpretadorFalso(DUVIDA)
    r = correr(conn, pid, falso, limites=Limites(tokens_entrada_max=10))
    assert "grande" in r.motivo and falso.pedidos == []
    limites = Limites(recalculos_max=1)
    for i in range(3):
        r = correr(conn, pid, falso, limites=limites)
        enviar_versao(conn, versao_id=vid, autor=ana, email_envio_id=f"<e{i}@x>")
        vid = pedir_alteracao(conn, versao_id=vid, autor=ana, evidencia="muda")
    assert "recálculos" in r.motivo and len(falso.pedidos) == 2


def test_old_prompts_and_mail_are_erased_except_the_golden_set(conn: psycopg.Connection, tmp_path: Path) -> None:
    ana, pid, _ = preparar(conn)
    armazem = ArmazemLocal(tmp_path, antivirus=SemAntivirus(), segredo=b"s" * 32)
    caixa = adicionar_caixa(conn, endereco="c@lacatoni.pt", tipo="PARTILHADA")
    fonte = FonteFalsa()
    pdf = b"%PDF-1.4 partilhado"
    for mid in ("<velha@x>", "<nova@x>"):
        fonte.entregar("c@lacatoni.pt", "INBOX", email_falso(mid=mid, corpo=f"Sou o Rui {mid}", anexos=[
            ("a.pdf", "application/pdf", pdf if mid == "<nova@x>" else pdf + b"2")]))
    ingerir_caixa(conn, caixa, fonte=fonte, armazem=armazem)
    normal = correr(conn, pid, InterpretadorFalso(DUVIDA), "<1@x>")
    ouro = correr(conn, pid, InterpretadorFalso(DUVIDA), "<2@x>")
    conn.execute("UPDATE interpretacao SET golden = true WHERE id = %s", (ouro.id,))
    conn.execute("UPDATE interpretacao SET criada_em = now() - interval '91 days'")
    assert apagar_interpretacoes_antigas(conn) == 1
    assert conn.execute("SELECT id FROM interpretacao WHERE sugestao IS NULL").fetchall() == [(normal.id,)]

    velha = conn.execute("SELECT raw_sha FROM mensagem WHERE internet_message_id = '<velha@x>'").fetchone()
    assert velha
    conn.execute("UPDATE mensagem SET recebida_em = now() - interval '731 days' WHERE internet_message_id = '<velha@x>'")
    assert apagar_mensagens_antigas(conn, armazem) == 1
    assert conn.execute("SELECT corpo, remetente, raw_sha FROM mensagem WHERE internet_message_id = '<velha@x>'"
                        ).fetchone() == ("", "", None)
    assert not (tmp_path / velha[0][:2] / velha[0]).exists()
    assert restauro.verificar_objetos(conn, tmp_path) == []
    nova = conn.execute("SELECT raw_sha FROM mensagem WHERE internet_message_id = '<nova@x>'").fetchone()
    assert nova and (tmp_path / nova[0][:2] / nova[0]).exists()
    (tmp_path / nova[0][:2] / nova[0]).unlink()
    assert [p.origem for p in restauro.verificar_objetos(conn, tmp_path)] == ["mensagem"]
    assert ana


def test_the_recalculation_limit_also_holds_on_a_free_plan(conn: psycopg.Connection) -> None:
    """Num plano gratuito o custo é sempre 0; o limite por mensagem tem de contar chamadas, não euros."""
    from lacatoni_ops.interpretacao.custos import OrcamentoEsgotado, reservar

    gratis = PrecoModelo(Decimal(0), Decimal(0))
    pedir = {"finalidade": "producao", "caixa_id": None, "mensagem_ref": "<g@x>", "modelo": "m", "tokens_entrada": 10,
             "limites": Limites(recalculos_max=1), "preco": gratis}
    reservar(conn, **pedir)  # type: ignore[arg-type]
    reservar(conn, **pedir)  # type: ignore[arg-type]
    with pytest.raises(OrcamentoEsgotado):
        reservar(conn, **pedir)  # type: ignore[arg-type]
