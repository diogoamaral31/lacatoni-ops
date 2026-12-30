"""PE-215: o que protege todas as respostas e todos os pedidos, sem depender do proxy: cabeçalhos de segurança e um
limite para o tamanho do corpo (o FastAPI lê o corpo inteiro para a memória antes de verificar a sessão)."""
from __future__ import annotations

import re

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lacatoni_ops.platform.segredos import em_producao

_KB, _MB = 1024, 1024 * 1024
# a primeira regra que serve; os ficheiros vão em base64 (mais um terço do tamanho)
LIMITES: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"^/api/auth/"), 64 * _KB),                               # sem sessão: o mais apertado
    (re.compile(r"^/api/design/tarefas/\d+/maquete$"), 36 * _MB),          # maquetes: 25 MB de ficheiro
    (re.compile(r"^/api/(.*/csv|precos|adocao)/|^/bridge/"), 9 * _MB),    # CSV e leituras do Sage
)
LIMITE = _MB
_POLITICA = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'self' blob:;"
             " base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def limite_do_corpo(caminho: str) -> int:
    return next((n for regra, n in LIMITES if regra.match(caminho)), LIMITE)


def cabecalhos_de_seguranca(caminho: str) -> dict[str, str]:
    out = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
    if caminho != "/api/docs":                    # só existe em desenvolvimento e carrega scripts de fora
        out["Content-Security-Policy"] = _POLITICA
    if caminho.startswith(("/api/", "/bridge/")):
        out["Cache-Control"] = "no-store"         # dados de clientes: nem no browser nem em proxies
    if em_producao():
        out["Strict-Transport-Security"] = "max-age=31536000"
    return out


class LimiteDoCorpo:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limite = limite_do_corpo(scope["path"])
        declarado = dict(scope["headers"]).get(b"content-length", b"0")
        if declarado.isdigit() and int(declarado) > limite:
            return await JSONResponse({"erro": "pedido demasiado grande"}, status_code=413)(scope, receive, send)
        lidos = 0

        async def contar() -> Message:            # sem Content-Length, conta-se à medida que chega
            nonlocal lidos
            m = await receive()
            lidos += len(m.get("body", b""))
            if lidos > limite:
                raise HTTPException(413, "pedido demasiado grande")
            return m
        await self.app(scope, contar, send)
