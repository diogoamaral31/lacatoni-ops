"""Armazenamento de objetos (PE-111): MIME, anexos e maquetes.

O adaptador local serve dev/testes. Em produção o adaptador é S3-compatível na UE, sem acesso
público (PE-125); a porta é a mesma. Regras: endereçamento por conteúdo (um original nunca é
sobrescrito), tipo e hash verificados, antivírus antes de gravar (C21), descarga sempre como
`attachment`, URLs temporários só depois de verificar permissões."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from .segredos import segredos_para_verificar


class ConteudoRecusado(ValueError):
    pass


class IntegridadeViolada(RuntimeError):
    pass


class AcessoNegado(PermissionError):
    pass


class Antivirus(Protocol):
    def limpo(self, conteudo: bytes) -> bool: ...


class SemAntivirus:
    """Explícito: só para desenvolvimento. Produção liga um adaptador real (ex.: ClamAV)."""

    def limpo(self, conteudo: bytes) -> bool:
        return True


# tipo -> assinatura obrigatória no início (None: texto, validado à parte)
TIPOS_PERMITIDOS: dict[str, bytes | None] = {
    "application/pdf": b"%PDF-",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
    "text/csv": None,
    "text/plain": None,
    "message/rfc822": None,
}
_CHAVE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{64}$")


@dataclass(frozen=True)
class Objeto:
    chave: str
    sha256: str
    tamanho: int
    tipo: str
    nome: str


class ArmazemObjetos(Protocol):
    def guardar(self, conteudo: bytes, *, tipo: str, nome: str) -> Objeto: ...
    def ler(self, chave: str) -> bytes: ...
    def apagar(self, chave: str) -> None: ...


class ArmazemLocal:
    def __init__(self, raiz: Path, *, antivirus: Antivirus, segredo: bytes,
                 limite_bytes: int = 25 * 1024 * 1024, segredos_anteriores: Sequence[bytes] = ()) -> None:
        # `segredos_anteriores` permite rodar o segredo sem downtime (PE-127): assina-se com o atual
        # e aceitam-se, até expirarem, os URLs assinados com o anterior.
        if any(len(x) < 32 for x in (segredo, *segredos_anteriores)):
            raise ValueError("segredo demasiado curto")
        self._raiz, self._av, self._segredo, self._limite = raiz, antivirus, segredo, limite_bytes
        self._anteriores = tuple(segredos_anteriores)

    # ---- escrita
    def guardar(self, conteudo: bytes, *, tipo: str, nome: str) -> Objeto:
        self._validar(conteudo, tipo)
        sha = hashlib.sha256(conteudo).hexdigest()
        chave = f"{sha[:2]}/{sha}"
        destino = self._raiz / chave
        if destino.exists():
            # Nunca sobrescreve; e não finge que está bem se o existente foi adulterado.
            if hashlib.sha256(destino.read_bytes()).hexdigest() != sha:
                raise IntegridadeViolada(f"objeto existente adulterado: {chave}")
        else:
            destino.parent.mkdir(parents=True, exist_ok=True)
            tmp = destino.with_name(destino.name + f".{os.getpid()}.tmp")
            tmp.write_bytes(conteudo)
            try:
                os.link(tmp, destino)  # falha se já existir: nunca substitui
            except FileExistsError:
                pass
            finally:
                tmp.unlink(missing_ok=True)
        return Objeto(chave, sha, len(conteudo), tipo, nome)

    def _validar(self, conteudo: bytes, tipo: str) -> None:
        if tipo not in TIPOS_PERMITIDOS:
            raise ConteudoRecusado(f"tipo não permitido: {tipo}")
        if not conteudo:
            raise ConteudoRecusado("conteúdo vazio")
        if len(conteudo) > self._limite:
            raise ConteudoRecusado(f"tamanho acima do limite ({self._limite} bytes)")
        magic = TIPOS_PERMITIDOS[tipo]
        if magic is not None and not conteudo.startswith(magic):
            raise ConteudoRecusado(f"o conteúdo não é {tipo}")
        if magic is None and b"\x00" in conteudo:
            raise ConteudoRecusado(f"o conteúdo binário não é {tipo}")
        if not self._av.limpo(conteudo):
            raise ConteudoRecusado("rejeitado pelo antivírus")

    # ---- leitura
    def ler(self, chave: str) -> bytes:
        if not _CHAVE.match(chave):
            raise ConteudoRecusado("chave inválida")
        dados = (self._raiz / chave).read_bytes()
        if hashlib.sha256(dados).hexdigest() != chave.split("/")[1]:
            raise IntegridadeViolada(f"hash não bate: {chave}")
        return dados

    def apagar(self, chave: str) -> None:
        """Só para a retenção (PE-311); quem chama confirma que nada mais referencia o ficheiro."""
        if not _CHAVE.match(chave):
            raise ConteudoRecusado("chave inválida")
        (self._raiz / chave).unlink(missing_ok=True)

    # ---- URLs temporários (só depois de verificar permissões)
    def _assinar(self, texto: str, segredo: bytes | None = None) -> str:
        return hmac.new(segredo or self._segredo, texto.encode(), hashlib.sha256).hexdigest()[:32]

    def url_temporaria(self, chave: str, *, autorizado: bool, ttl: int = 300,
                       agora: float | None = None) -> str:
        if not autorizado:
            raise AcessoNegado("sem permissão para este objeto")
        if not _CHAVE.match(chave):
            raise ConteudoRecusado("chave inválida")
        exp = int((agora if agora is not None else time.time()) + ttl)
        corpo = f"{chave.replace('/', '-')}.{exp}"
        return f"{corpo}.{self._assinar(corpo)}"

    def validar_token(self, token: str, *, agora: float | None = None) -> str:
        partes = token.split(".")
        if len(partes) != 3 or not partes[1].isdigit():
            raise AcessoNegado("token inválido")
        corpo = f"{partes[0]}.{partes[1]}"
        if not any(hmac.compare_digest(self._assinar(corpo, seg), partes[2])
                   for seg in (self._segredo, *self._anteriores)):
            raise AcessoNegado("assinatura inválida")
        if (agora if agora is not None else time.time()) > int(partes[1]):
            raise AcessoNegado("o token expirou")
        return partes[0].replace("-", "/", 1)


def cabecalhos_descarga(nome: str, tipo: str) -> dict[str, str]:
    """Descarga sempre como `attachment` (nunca renderizada no browser), nome saneado."""
    base = re.sub(r"[\\/\r\n\t\"]+", "_", nome.split("/")[-1].split("\\")[-1]).strip(". ") or "ficheiro"
    ascii_ = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return {
        "Content-Type": tipo,
        "Content-Disposition": f"attachment; filename=\"{ascii_}\"; filename*=UTF-8''{quote(base)}",
        "X-Content-Type-Options": "nosniff",
    }


def neutralizar_celula_csv(valor: str) -> str:
    """Células que começam por = + - @ (ou TAB/CR) viram texto: sem fórmulas em ficheiros gerados."""
    return "'" + valor if valor and valor[0] in "=+-@\t\r" else valor


def armazem_do_ambiente() -> ArmazemLocal:
    """O armazém configurado por variáveis de ambiente (app e worker usam o mesmo)."""
    atual, anteriores = segredos_para_verificar("LACATONI_STORAGE_SECRET", padrao_dev="dev-" + "x" * 40)
    return ArmazemLocal(Path(os.environ.get("LACATONI_STORAGE_DIR", "var/storage")), antivirus=SemAntivirus(),
                        segredo=atual.encode(), segredos_anteriores=tuple(x.encode() for x in anteriores))
