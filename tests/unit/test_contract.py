"""PE-012 (rascunho): as fixtures validam contra o schema e o OpenAPI é carregável."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

jsonschema = pytest.importorskip("jsonschema")
yaml = pytest.importorskip("yaml")

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


def test_fixtures_validate_against_schema() -> None:
    schema = json.loads((CONTRACTS / "comando.schema.json").read_text())
    fixtures = sorted((CONTRACTS / "fixtures").glob("*.json"))
    assert fixtures
    for f in fixtures:
        jsonschema.validate(json.loads(f.read_text()), schema)


def test_invalid_command_is_rejected() -> None:
    schema = json.loads((CONTRACTS / "comando.schema.json").read_text())
    bad = json.loads((CONTRACTS / "fixtures" / "criar_artigo.json").read_text())
    bad["tipo"] = "APAGAR_TUDO"  # fora da allowlist
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, schema)


def test_openapi_declares_required_endpoints() -> None:
    spec = yaml.safe_load((CONTRACTS / "bridge.openapi.yaml").read_text())
    for p in ("/lease", "/comandos/{id}/renovar", "/comandos/{id}/executando",
              "/comandos/{id}/resultado", "/leituras/{tipo}", "/heartbeat"):
        assert p in spec["paths"]
