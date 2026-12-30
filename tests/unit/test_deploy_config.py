"""PE-215: o que se publica arranca mesmo. Lê o compose e o script de deploy e confere-os com o que o código exige."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from lacatoni_ops.platform.segredos import problemas_de_configuracao

DEPLOY = Path(__file__).parents[2] / "deploy"
COMPOSE: dict[str, Any] = yaml.safe_load((DEPLOY / "docker-compose.prod.yml").read_text(encoding="utf-8"))
CORREIO = ("LACATONI_IMAP_HOST", "LACATONI_SMTP_HOST", "LACATONI_EMAIL_REMETENTE", "LACATONI_EMAIL_SENHA_FILE",
           "LACATONI_URL_PUBLICA")


@pytest.mark.parametrize("servico", ["app", "worker"])
def test_the_service_starts_with_the_secrets_the_compose_gives_it(servico: str, tmp_path: Path) -> None:
    env = {}
    for nome, valor in COMPOSE["services"][servico]["environment"].items():
        if nome.endswith("_FILE") and valor.startswith("/run/secrets/"):
            segredo = valor.rsplit("/", 1)[-1]
            assert segredo in COMPOSE["services"][servico]["secrets"], f"{servico}: {segredo} não está montado"
            (tmp_path / segredo).write_text("postgresql://u:p@h/b" if segredo == "database_url" else "s" * 40,
                                            encoding="utf-8")
            env[nome] = str(tmp_path / segredo)
        else:
            env[nome] = "" if valor.startswith("${") else valor
    assert problemas_de_configuracao(env) == []


@pytest.mark.parametrize("servico", ["app", "worker"])
def test_the_mail_settings_reach_both_services(servico: str) -> None:
    assert set(CORREIO) <= set(COMPOSE["services"][servico]["environment"])


def test_the_login_limit_sees_the_client_address_and_not_the_proxy() -> None:
    """Sem isto, o uvicorn ignora o X-Forwarded-For do proxy e o limite por IP bloqueia toda a empresa."""
    assert COMPOSE["services"]["app"]["environment"].get("FORWARDED_ALLOW_IPS")


def test_deploy_and_rollback_update_the_worker_too() -> None:
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    arranques = re.findall(r"up -d ([a-z ]+)", script)
    assert len(arranques) == 2 and all(a.split() == ["app", "worker"] for a in arranques)
