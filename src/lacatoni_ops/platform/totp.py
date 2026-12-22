"""PE-008 (ADR-0005): códigos de 6 dígitos da app autenticadora (RFC 6238, SHA-1, 30 s), como os da Google e da Microsoft."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
from urllib.parse import quote

PERIODO = 30
DIGITOS = 6
JANELA = 1          # aceita o código anterior e o seguinte: o relógio do telemóvel pode estar desacertado


def novo_segredo() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def segredo_derivado(chave: bytes, rotulo: str) -> str:
    """O segredo de um utilizador calcula-se a partir de uma chave fora da base: uma cópia da base não o revela."""
    return base64.b32encode(hmac.new(chave, rotulo.encode(), hashlib.sha256).digest()[:20]).decode()


def codigo(segredo: str, instante: float, digitos: int = DIGITOS) -> str:
    chave = base64.b32decode(segredo.upper() + "=" * (-len(segredo) % 8))
    h = hmac.new(chave, struct.pack(">Q", int(instante) // PERIODO), hashlib.sha1).digest()
    i = h[-1] & 0x0F
    valor = struct.unpack(">I", h[i:i + 4])[0] & 0x7FFFFFFF
    return str(valor % 10**digitos).zfill(digitos)


def verificar(segredo: str, recebido: str, *, agora: float, ultimo_passo: int | None) -> int | None:
    """O passo de tempo do código, se estiver certo e ainda não tiver sido usado; senão None."""
    if not re.fullmatch(rf"[0-9]{{{DIGITOS}}}", recebido):
        return None
    atual = int(agora) // PERIODO
    for passo in (atual, atual - JANELA, atual + JANELA):
        if ultimo_passo is not None and passo <= ultimo_passo:
            continue
        if hmac.compare_digest(codigo(segredo, passo * PERIODO), recebido):
            return passo
    return None


def uri(segredo: str, email: str, emissor: str = "Lacatoni") -> str:
    """O link `otpauth://` que as apps autenticadoras leem (tocado no telemóvel ou num código QR)."""
    return (f"otpauth://totp/{quote(emissor)}:{quote(email, safe='')}?secret={segredo}&issuer={quote(emissor)}"
            f"&algorithm=SHA1&digits={DIGITOS}&period={PERIODO}")
