"""Teste de contrato das portas: corre contra cada adaptador registado. O canal de email real (SMTP para enviar,
IMAP para receber: o correio da Lacatoni é um servidor próprio) corre aqui sobre servidores falsos."""
import pytest

from lacatoni_ops.comunicacao import (
    CanalClienteFake,
    CanalIndisponivel,
    CanalInternoFake,
    MensagemEntrada,
    MensagemSaida,
    Notificacao,
)
from tests.email_falso import CanalEmailFalso

ADAPTADORES_CLIENTE = [CanalClienteFake, CanalEmailFalso]
ADAPTADORES_INTERNO = [CanalInternoFake]


@pytest.mark.parametrize("fabrica", ADAPTADORES_CLIENTE)
def test_cliente_envio_idempotente_por_chave(fabrica: type[CanalClienteFake]) -> None:
    c = fabrica()
    m = MensagemSaida("k1", "rui@clube.pt", "Proposta", "corpo")
    assert c.enviar(m) == c.enviar(m)
    assert c.enviar(MensagemSaida("k2", "rui@clube.pt", "x", "y")) != c.enviar(m)


@pytest.mark.parametrize("fabrica", ADAPTADORES_CLIENTE)
def test_cliente_receber_avanca_o_cursor(fabrica: type[CanalClienteFake]) -> None:
    c = fabrica()
    c.caixa.append(MensagemEntrada("<a>", "rui@clube.pt", "Re", "ok", in_reply_to="<v1@x>"))
    msgs, cur = c.receber(None)
    assert [m.id_externo for m in msgs] == ["<a>"]
    assert c.receber(cur)[0] == ()
    c.caixa.append(MensagemEntrada("<b>", "rui@clube.pt", "Re", "ok"))
    assert [m.id_externo for m in c.receber(cur)[0]] == ["<b>"]


@pytest.mark.parametrize("fabrica", ADAPTADORES_CLIENTE)
def test_cliente_indisponivel_levanta_excecao_da_porta(fabrica: type[CanalClienteFake]) -> None:
    c = fabrica()
    c.disponivel = False
    with pytest.raises(CanalIndisponivel):
        c.receber(None)
    with pytest.raises(CanalIndisponivel):
        c.enviar(MensagemSaida("k", "a@b.pt", "x", "y"))


@pytest.mark.parametrize("fabrica", ADAPTADORES_INTERNO)
def test_interno_idempotente_e_indisponivel(fabrica: type[CanalInternoFake]) -> None:
    c = fabrica()
    n = Notificacao("evt:1", "papel:design", "a", "b")
    c.notificar(n)
    c.notificar(n)
    assert len(c.recebidas) == 1
    c.disponivel = False
    with pytest.raises(CanalIndisponivel):
        c.notificar(Notificacao("evt:2", "papel:design", "a", "b"))
