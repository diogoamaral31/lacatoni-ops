"""PE-008: configuração e adaptador real do Entra (sem rede)."""
from __future__ import annotations

import io
import json
import urllib.error
from typing import Any
from urllib.parse import parse_qs

import pytest

from lacatoni_ops.platform import oidc
from lacatoni_ops.platform.segredos import problemas_de_configuracao

ENV = {"LACATONI_ENTRA_TENANT": "t1", "LACATONI_ENTRA_CLIENT_ID": "c1", "LACATONI_ENTRA_CLIENT_SECRET": "s3gredo",
       "LACATONI_ENTRA_REDIRECT_URI": "https://ops.lacatoni.pt/api/auth/callback"}
PROD = {"LACATONI_ENV": "prod", "LACATONI_DATABASE_URL": "postgresql://u:forte@h/db",
        "LACATONI_STORAGE_SECRET": "k" * 40}


def test_configuration_is_complete_or_absent() -> None:
    assert oidc.config_do_ambiente({}) is None
    cfg = oidc.config_do_ambiente(ENV)
    assert cfg and cfg.emissor == "https://login.microsoftonline.com/t1/v2.0"
    assert "s3gredo" not in repr(cfg)


@pytest.mark.parametrize("tenant", ["a/b", "../x", "t?x", "com espaco"])
def test_tenant_cannot_change_the_provider_address(tenant: str) -> None:
    assert oidc.config_do_ambiente({**ENV, "LACATONI_ENTRA_TENANT": tenant}) is None


def test_production_refuses_half_a_configuration_and_plain_http() -> None:
    assert problemas_de_configuracao({**PROD}) == []
    assert problemas_de_configuracao({**PROD, **ENV}) == []
    meia = {**PROD, "LACATONI_ENTRA_TENANT": "t1"}
    assert any("Entra" in p for p in problemas_de_configuracao(meia))
    http = {**PROD, **ENV, "LACATONI_ENTRA_REDIRECT_URI": "http://ops/api/auth/callback"}
    assert any("https" in p for p in problemas_de_configuracao(http))


def test_real_adapter_exchanges_the_code_with_pkce(monkeypatch: pytest.MonkeyPatch) -> None:
    pedidos: list[Any] = []

    def abrir(pedido: Any, timeout: float) -> io.BytesIO:
        pedidos.append((pedido, timeout))
        return io.BytesIO(json.dumps({"id_token": "tok", "access_token": "ignorado"}).encode())

    monkeypatch.setattr(oidc.urllib.request, "urlopen", abrir)
    cfg = oidc.config_do_ambiente(ENV)
    assert cfg
    assert oidc.FornecedorEntra().trocar_codigo(cfg, "codigo", "verificador") == "tok"
    pedido, timeout = pedidos[0]
    assert pedido.full_url == "https://login.microsoftonline.com/t1/oauth2/v2.0/token" and timeout == 10
    corpo = {k: v[0] for k, v in parse_qs(pedido.data.decode()).items()}
    assert corpo == {"grant_type": "authorization_code", "code": "codigo", "code_verifier": "verificador",
                     "client_id": "c1", "client_secret": "s3gredo", "redirect_uri": ENV["LACATONI_ENTRA_REDIRECT_URI"]}


@pytest.mark.parametrize("resposta", [urllib.error.URLError("sem rede s3gredo"), b"nao e json", b'{"error": "x"}'])
def test_real_adapter_failures_never_leak_the_secret(monkeypatch: pytest.MonkeyPatch, resposta: Any) -> None:
    def abrir(pedido: Any, timeout: float) -> io.BytesIO:
        if isinstance(resposta, Exception):
            raise resposta
        return io.BytesIO(resposta)

    monkeypatch.setattr(oidc.urllib.request, "urlopen", abrir)
    cfg = oidc.config_do_ambiente(ENV)
    assert cfg
    with pytest.raises(oidc.TokenRecusado) as e:
        oidc.FornecedorEntra().trocar_codigo(cfg, "codigo", "v")
    assert "s3gredo" not in str(e.value)
