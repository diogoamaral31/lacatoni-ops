"""Bridge e Sage falsos: falam com a app só pela API HTTP, como a Bridge a sério vai fazer.
Nada aqui toca num Sage verdadeiro."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import jsonschema
import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.platform.flags import set_flag

SCHEMA = json.loads((Path(__file__).parents[1] / "contracts" / "comando.schema.json").read_text(encoding="utf-8"))
VERSAO = "0.0.2-draft"


class AssinadorFalso:
    def assinar(self, *, proposta_numero: str, versao_n: int, payload_hash: str, nonce: str) -> str:
        return hashlib.sha256(f"teste|{proposta_numero}|{versao_n}|{payload_hash}|{nonce}".encode()).hexdigest()


def ligar_escrita(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    set_flag(conn, "sage.escrita", True, autor="teste")
    monkeypatch.setattr("lacatoni_ops.sage.comandos.assinador_do_ambiente", AssinadorFalso)


class BridgeFalsa:
    def __init__(self, api: TestClient, token: str) -> None:
        self.api = api
        self.token = token
        self.artigos: set[str] = set()
        self.encomendas: dict[str, str] = {}          # referência externa -> documento

    def post(self, caminho: str, corpo: dict[str, Any] | None = None) -> Any:
        return self.api.post(f"/bridge/v0{caminho}", json=corpo or {}, headers={"Authorization": f"Bearer {self.token}"})

    def lease(self) -> dict[str, Any] | None:
        r = self.post("/lease", {"contract_version": VERSAO})
        assert r.status_code in (200, 204), r.text
        if r.status_code == 204:
            return None
        cmd: dict[str, Any] = r.json()
        jsonschema.validate(cmd, SCHEMA)
        canonico = json.dumps(cmd["payload"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        assert cmd["payload_hash"] == hashlib.sha256(canonico.encode()).hexdigest()
        assert cmd["assinatura"] == AssinadorFalso().assinar(
            proposta_numero=cmd["proposta_numero"], versao_n=cmd["versao_n"], payload_hash=cmd["payload_hash"],
            nonce=cmd["nonce"])
        return cmd

    def executando(self, cmd: dict[str, Any]) -> int:
        return int(self.post(f"/comandos/{cmd['id']}/executando", {"lease_token": cmd["lease_token"]}).status_code)

    def escrever(self, cmd: dict[str, Any]) -> tuple[str, str]:
        """Cria no Sage falso se ainda não existir. Devolve (referência, documento)."""
        p = cmd["payload"]
        if cmd["tipo"] == "CRIAR_ARTIGO":
            self.artigos.add(p["codigo"])
            return p["codigo"], p["codigo"]
        return p["ref_externa"], self.encomendas.setdefault(p["ref_externa"], f"BC{len(self.encomendas) + 1:04d}")

    def confirmar(self, cmd: dict[str, Any], referencia: str, ref_sage: str) -> int:
        return int(self.post(f"/comandos/{cmd['id']}/resultado", {
            "lease_token": cmd["lease_token"], "estado": "CONFIRMADO", "referencia": referencia,
            "ref_sage": ref_sage}).status_code)

    def falhar(self, cmd: dict[str, Any], classe: str, mensagem: str = "erro do Sage") -> int:
        return int(self.post(f"/comandos/{cmd['id']}/resultado", {
            "lease_token": cmd["lease_token"], "estado": "FALHADO",
            "erro": {"classe": classe, "mensagem": mensagem}}).status_code)

    def correr(self) -> list[str]:
        """Executa tudo o que houver. Devolve `tipo:referência` pela ordem em que o fez."""
        feitos = []
        while cmd := self.lease():
            assert self.executando(cmd) == 204
            ref, doc = self.escrever(cmd)
            assert self.confirmar(cmd, ref, doc) == 204
            feitos.append(f"{cmd['tipo']}:{ref}")
        return feitos
