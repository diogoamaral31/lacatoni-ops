"""PE-008 (ADR-0005): palavras-passe. Guarda-se só um hash scrypt com sal; a verificação é lenta de propósito."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import unicodedata

N, R, P = 2**15, 8, 1          # cerca de 32 MiB e 0,1 s por tentativa
_MAXMEM = 64 * 1024 * 1024
MIN, MAX = 12, 128
# pedaços que tornam uma palavra-passe fácil de adivinhar
PROIBIDAS = ("password", "passw0rd", "palavrapasse", "palavra-passe", "123456", "654321", "qwerty", "azerty",
             "abc123", "iloveyou", "lacatoni")
_falso: str | None = None


def _norm(senha: str) -> bytes:
    return unicodedata.normalize("NFKC", senha).encode()


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def gerar_hash(senha: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(_norm(senha), salt=sal, n=N, r=R, p=P, maxmem=_MAXMEM, dklen=32)
    return f"scrypt${N}${R}${P}${_b64(sal)}${_b64(h)}"


def verificar(senha: str, guardado: str | None) -> bool:
    try:
        nome, n, r, p, sal, h = (guardado or "").split("$")
        if nome != "scrypt":
            return False
        calculado = hashlib.scrypt(_norm(senha), salt=base64.b64decode(sal), n=int(n), r=int(r), p=int(p),
                                   maxmem=_MAXMEM, dklen=32)
    except ValueError:
        return False
    return hmac.compare_digest(calculado, base64.b64decode(h))


def verificar_sem_conta(senha: str) -> bool:
    """Gasta o mesmo tempo que uma verificação verdadeira: a resposta não diz se o email existe."""
    global _falso
    if _falso is None:
        _falso = gerar_hash(secrets.token_urlsafe(16))
    verificar(senha, _falso)
    return False


def validar(senha: str, *, email: str) -> None:
    """Uma frase comprida é melhor do que símbolos: pede-se tamanho e recusa-se o óbvio."""
    if not MIN <= len(senha) <= MAX:
        raise ValueError(f"a palavra-passe tem de ter entre {MIN} e {MAX} caracteres")
    baixa = unicodedata.normalize("NFKC", senha).casefold()
    if len(set(baixa)) < 5 or baixa.isdigit():
        raise ValueError("a palavra-passe é demasiado simples: usa uma frase de várias palavras")
    local = email.split("@")[0].casefold()
    if any(p in baixa for p in PROIBIDAS) or (len(local) >= 4 and local in baixa):
        raise ValueError("a palavra-passe é fácil de adivinhar: não uses o teu nome, o email ou o nome da empresa")
