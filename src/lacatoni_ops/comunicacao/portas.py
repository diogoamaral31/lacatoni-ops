"""Portas de comunicação (PE-117). Os detalhes do Graph ficam só no adaptador real."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class MensagemEntrada:
    id_externo: str                      # internetMessageId
    remetente: str
    assunto: str
    corpo: str
    in_reply_to: str | None = None
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class AnexoSaida:
    nome: str
    tipo: str
    conteudo: bytes


@dataclass(frozen=True)
class MensagemSaida:
    chave: str                           # idempotência: o mesmo envio repetido não duplica
    para: str
    assunto: str
    corpo: str
    in_reply_to: str | None = None
    anexos: tuple[AnexoSaida, ...] = ()


@dataclass(frozen=True)
class Notificacao:
    chave: str
    destinatario: str                    # papel ou utilizador, resolvido pelo adaptador
    assunto: str
    corpo: str


class CanalIndisponivel(Exception):
    pass


class CanalCliente(Protocol):
    def receber(self, cursor: str | None) -> tuple[Sequence[MensagemEntrada], str]:
        """Mensagens novas desde `cursor` (opaco) e o cursor seguinte."""
        ...

    def enviar(self, msg: MensagemSaida) -> str:
        """Envia e devolve o id externo. Repetir a mesma `chave` devolve o mesmo id."""
        ...


class CanalInterno(Protocol):
    def notificar(self, n: Notificacao) -> None:
        """Idempotente por `chave`."""
        ...
