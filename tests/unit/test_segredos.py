"""PE-127: leitura de segredos, rotação e verificações de produção."""
from __future__ import annotations

from pathlib import Path

import pytest

from lacatoni_ops.platform.segredos import (
    CONHECIDOS_DE_DEV,
    SegredoEmFalta,
    SemAssinador,
    em_producao,
    ler_segredo,
    obter_segredo,
    problemas_de_configuracao,
    segredos_para_verificar,
)
from lacatoni_ops.platform.storage import AcessoNegado, ArmazemLocal, SemAntivirus

FORTE = "s" * 40
CHAVE = "ab/" + "c" * 64
PROD = {"LACATONI_ENV": "prod", "LACATONI_DATABASE_URL": "postgresql://u:p@h/db", "LACATONI_STORAGE_SECRET": FORTE,
        "LACATONI_2FA_SECRET": FORTE[::-1]}


def test_file_takes_precedence_and_is_stripped(tmp_path: Path) -> None:
    f = tmp_path / "s"
    f.write_text(FORTE + "\n")
    assert obter_segredo("X", env={"X": "outro", "X_FILE": str(f)}) == FORTE


def test_missing_file_names_the_secret_but_not_a_value(tmp_path: Path) -> None:
    with pytest.raises(SegredoEmFalta, match="X"):
        obter_segredo("X", env={"X_FILE": str(tmp_path / "nao-existe")})


def test_dev_uses_the_default_prod_does_not() -> None:
    assert obter_segredo("X", env={"LACATONI_ENV": "dev"}, padrao_dev="dev") == "dev"
    with pytest.raises(SegredoEmFalta):
        obter_segredo("X", env={"LACATONI_ENV": "prod"}, padrao_dev="dev")


@pytest.mark.parametrize("fraco", [*CONHECIDOS_DE_DEV, "curto"])
def test_prod_refuses_weak_or_dev_values(fraco: str) -> None:
    with pytest.raises(SegredoEmFalta) as e:
        obter_segredo("X", env={"LACATONI_ENV": "prod", "X": fraco})
    assert fraco not in str(e.value)               # o valor nunca vai para a mensagem


def test_production_config_checks() -> None:
    assert problemas_de_configuracao(PROD) == []
    assert problemas_de_configuracao({"LACATONI_ENV": "dev", "LACATONI_DEV_LOGIN": "1"}) == []   # fora de produção não verifica
    ruim = problemas_de_configuracao({**PROD, "LACATONI_DEV_LOGIN": "1", "LACATONI_SAGE_VERIFICADO": "1",
                                      "LACATONI_DATABASE_URL": "postgresql://lacatoni:lacatoni_dev@db/x"})
    assert len(ruim) == 3
    assert any("STORAGE" in p for p in problemas_de_configuracao({**PROD, "LACATONI_STORAGE_SECRET": ""}))


@pytest.mark.parametrize("valor", ["", "production", "Prod", "prod ", "staging", "qualquer"])
def test_anything_but_explicit_dev_or_test_is_production(valor: str) -> None:
    """Falha fechado: um LACATONI_ENV mal escrito não pode desligar as verificações."""
    assert em_producao({"LACATONI_ENV": valor})
    assert em_producao({})
    assert problemas_de_configuracao({"LACATONI_ENV": valor, "LACATONI_DEV_LOGIN": "1"})


@pytest.mark.parametrize("valor", ["dev", "test", " DEV ", "Test"])
def test_explicit_dev_and_test_are_not_production(valor: str) -> None:
    assert not em_producao({"LACATONI_ENV": valor})


def test_database_url_from_a_file_is_also_checked(tmp_path: Path) -> None:
    f = tmp_path / "url"
    f.write_text("postgresql://lacatoni:lacatoni_dev@db/x\n")
    env = {"LACATONI_ENV": "prod", "LACATONI_DATABASE_URL_FILE": str(f), "LACATONI_STORAGE_SECRET": FORTE,
           "LACATONI_2FA_SECRET": FORTE[::-1]}
    assert any("desenvolvimento" in p for p in problemas_de_configuracao(env))
    f.write_text("postgresql://u:forte@db/x\n")
    assert problemas_de_configuracao(env) == []
    assert ler_segredo("LACATONI_DATABASE_URL", env) == "postgresql://u:forte@db/x"


def test_weak_previous_secret_is_refused_in_production() -> None:
    env = {"LACATONI_ENV": "prod", "X": "n" * 40, "X_ANTERIOR": "curto"}
    with pytest.raises(SegredoEmFalta, match="ANTERIOR"):
        segredos_para_verificar("X", env=env)
    assert any("ANTERIOR" in p for p in problemas_de_configuracao({**PROD, "LACATONI_STORAGE_SECRET_ANTERIOR": "curto"}))


def test_rotation_accepts_the_previous_secret_until_removed() -> None:
    antigo, novo = b"a" * 32, b"b" * 32
    velho = ArmazemLocal(Path("."), antivirus=SemAntivirus(), segredo=antigo)
    token = velho.url_temporaria(CHAVE, autorizado=True, agora=0)
    rodado = ArmazemLocal(Path("."), antivirus=SemAntivirus(), segredo=novo, segredos_anteriores=(antigo,))
    assert rodado.validar_token(token, agora=1) == CHAVE            # sem downtime
    assert rodado.validar_token(rodado.url_temporaria(CHAVE, autorizado=True, agora=0), agora=1)
    final = ArmazemLocal(Path("."), antivirus=SemAntivirus(), segredo=novo)
    with pytest.raises(AcessoNegado):
        final.validar_token(token, agora=1)                           # depois de remover o anterior
    with pytest.raises(ValueError):
        ArmazemLocal(Path("."), antivirus=SemAntivirus(), segredo=novo, segredos_anteriores=(b"curto",))


def test_previous_secret_is_read_from_env() -> None:
    assert segredos_para_verificar("X", env={"X": "n" * 40, "X_ANTERIOR": "o" * 40}) == ("n" * 40, ("o" * 40,))
    assert segredos_para_verificar("X", env={"X": "n" * 40, "X_ANTERIOR": "n" * 40}) == ("n" * 40, ())


def test_app_cannot_sign_commands_without_a_kms() -> None:
    from lacatoni_ops.platform.segredos import AssinadorIndisponivel
    with pytest.raises(AssinadorIndisponivel):
        SemAssinador().assinar(proposta_numero="LAC-P-2026-0001", versao_n=1, payload_hash="x", nonce="n")


def test_secret_file_saved_by_windows_with_a_bom_is_read_clean(tmp_path: Path) -> None:
    f = tmp_path / "bd"
    f.write_text("postgresql://u:p@servidor/bd\r\n", encoding="utf-8-sig")
    assert ler_segredo("X", {"X_FILE": str(f)}) == "postgresql://u:p@servidor/bd"


def test_production_needs_the_key_of_the_second_factor() -> None:
    sem = {k: v for k, v in PROD.items() if k != "LACATONI_2FA_SECRET"}
    assert any("LACATONI_2FA_SECRET" in p for p in problemas_de_configuracao(sem))
    assert any("LACATONI_2FA_SECRET" in p for p in problemas_de_configuracao({**PROD, "LACATONI_2FA_SECRET": "curto"}))


def test_reading_real_mail_in_production_needs_the_authserv_id() -> None:
    """PE-602: sem o `authserv_id`, um cabeçalho Authentication-Results forjado pelo remetente passaria por bom."""
    imap = {**PROD, "LACATONI_IMAP_HOST": "imap.lacatoni.pt"}
    assert any("LACATONI_AUTHSERV_ID" in p for p in problemas_de_configuracao(imap))
    assert problemas_de_configuracao({**imap, "LACATONI_AUTHSERV_ID": "mx.lacatoni.pt"}) == []
