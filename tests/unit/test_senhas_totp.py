"""PE-008 (login próprio): palavras-passe e códigos de 6 dígitos da app autenticadora."""
from __future__ import annotations

import base64

import pytest

from lacatoni_ops.platform import senhas, totp

RFC = base64.b32encode(b"12345678901234567890").decode()     # segredo dos vetores do RFC 6238 (SHA-1)


@pytest.mark.parametrize(("instante", "esperado"), [(59, "94287082"), (1111111109, "07081804"),
                                                    (1234567890, "89005924"), (2000000000, "69279037")])
def test_rfc6238_vectors(instante: int, esperado: str) -> None:
    assert totp.codigo(RFC, instante, digitos=8) == esperado
    assert totp.codigo(RFC, instante) == esperado[-6:]


def test_a_code_is_accepted_once_and_only_close_to_its_time() -> None:
    s, t = totp.novo_segredo(), 1_700_000_010
    c = totp.codigo(s, t)
    assert totp.verificar(s, c, agora=t + 25, ultimo_passo=None) == t // 30       # relógio do telemóvel atrasado
    assert totp.verificar(s, c, agora=t - 25, ultimo_passo=None) == t // 30
    assert totp.verificar(s, c, agora=t + 95, ultimo_passo=None) is None
    assert totp.verificar(s, c, agora=t, ultimo_passo=t // 30) is None            # o mesmo código não serve duas vezes
    for errado in ("12345", "1234567", "abcdef", "", " " + c):
        assert totp.verificar(s, errado, agora=t, ultimo_passo=None) is None


def test_setup_link_for_the_authenticator_app() -> None:
    u = totp.uri("JBSWY3DPEHPK3PXP", "ana@lacatoni.pt")
    assert u.startswith("otpauth://totp/Lacatoni:ana%40lacatoni.pt?")
    assert "secret=JBSWY3DPEHPK3PXP" in u and "issuer=Lacatoni" in u and "digits=6" in u and "period=30" in u
    assert len(totp.novo_segredo()) == 32 and totp.novo_segredo() != totp.novo_segredo()


def test_password_hash_is_salted_and_slow_to_guess() -> None:
    h = senhas.gerar_hash("cavalo correto bateria")
    assert h.startswith("scrypt$") and "cavalo" not in h
    assert senhas.verificar("cavalo correto bateria", h)
    assert not senhas.verificar("cavalo correto bateriA", h)
    assert senhas.gerar_hash("cavalo correto bateria") != h
    assert not senhas.verificar("qualquer", "lixo") and not senhas.verificar("qualquer", None)


@pytest.mark.parametrize("senha", ["curta", "a" * 129, "palavrapasse123", "Lacatoni2026!!", "aaaaaaaaaaaab",
                                   "ana.silva.2026", "123456789012"])
def test_weak_passwords_are_refused(senha: str) -> None:
    with pytest.raises(ValueError):
        senhas.validar(senha, email="ana.silva@exemplo.pt")


def test_a_long_passphrase_is_enough() -> None:
    senhas.validar("cavalo correto bateria", email="ana.silva@exemplo.pt")
    senhas.validar("Ç£ação €ste ano", email="ana.silva@exemplo.pt")
