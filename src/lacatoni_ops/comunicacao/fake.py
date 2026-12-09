"""Adaptadores em memória: servem os testes e o desenvolvimento sem Graph."""
from __future__ import annotations

from collections.abc import Sequence

from .portas import CanalIndisponivel, MensagemEntrada, MensagemSaida, Notificacao


class CanalClienteFake:
    def __init__(self) -> None:
        self.caixa: list[MensagemEntrada] = []
        self.enviadas: dict[str, str] = {}
        self.mensagens: dict[str, MensagemSaida] = {}
        self.disponivel = True

    def receber(self, cursor: str | None) -> tuple[Sequence[MensagemEntrada], str]:
        if not self.disponivel:
            raise CanalIndisponivel("canal em baixo")
        inicio = int(cursor or 0)
        return tuple(self.caixa[inicio:]), str(len(self.caixa))

    def enviar(self, msg: MensagemSaida) -> str:
        if not self.disponivel:
            raise CanalIndisponivel("canal em baixo")
        self.mensagens.setdefault(msg.chave, msg)
        return self.enviadas.setdefault(msg.chave, f"<out{len(self.enviadas) + 1}@fake>")


class CanalInternoFake:
    def __init__(self) -> None:
        self.recebidas: dict[str, Notificacao] = {}
        self.disponivel = True

    def notificar(self, n: Notificacao) -> None:
        if not self.disponivel:
            raise CanalIndisponivel("canal em baixo")
        self.recebidas.setdefault(n.chave, n)
