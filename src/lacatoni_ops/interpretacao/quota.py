"""PE-603: a quota do fornecedor de LLM, partilhada por todos os processos (app, agente, worker).

A mesma interface que a `QuotaGemini` (`pedir`, `acabou`), mas contada no Postgres:
- a reserva é atómica (`INSERT … ON CONFLICT DO UPDATE … WHERE pedidos < limite`): dois processos nunca passam o limite;
- corre numa ligação própria, em autocommit: conta mesmo que o job que a pediu faça rollback (a chamada foi feita);
- as janelas vêm do relógio injetado (o minuto, e o dia que começa à meia-noite do Pacífico), para os testes."""
from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from .gemini import PlanoGemini
from .porta import QuotaDiariaEsgotada

_PACIFICO = ZoneInfo("America/Los_Angeles")


class _MinutoCheio(Exception):
    pass


class QuotaPartilhada:
    def __init__(self, plano: PlanoGemini, *, modelo: str, url: str,
                 agora: Callable[[], float] = time.time, dormir: Callable[[float], None] = time.sleep) -> None:
        self.plano, self._modelo, self._url = plano, modelo, url
        self._agora, self._dormir = agora, dormir

    def _janelas(self) -> tuple[datetime, datetime, float]:
        t = self._agora()
        minuto = datetime.fromtimestamp(t - t % 60, UTC)
        dia = datetime.fromtimestamp(t, _PACIFICO).replace(hour=0, minute=0, second=0, microsecond=0)
        return minuto, dia, 60 - t % 60

    def pedir(self, tokens: int) -> None:
        """Reserva um pedido. Com o minuto cheio, espera pelo seguinte; com o dia esgotado, `QuotaDiariaEsgotada`."""
        while True:
            minuto, dia, falta = self._janelas()
            try:
                with psycopg.connect(self._url, autocommit=True) as c, c.transaction():
                    if c.execute(
                        "INSERT INTO llm_quota (modelo, janela, inicio, pedidos, tokens) VALUES (%(m)s, 'dia', %(i)s, 1, %(t)s)"
                        " ON CONFLICT (modelo, janela, inicio) DO UPDATE SET pedidos = llm_quota.pedidos + 1,"
                        " tokens = llm_quota.tokens + EXCLUDED.tokens"
                        " WHERE NOT llm_quota.esgotada AND llm_quota.pedidos < %(lim)s RETURNING pedidos",
                        {"m": self._modelo, "i": dia, "t": tokens, "lim": self.plano.pedidos_dia},
                    ).fetchone() is None:
                        raise QuotaDiariaEsgotada("a quota diária do modelo acabou")
                    if c.execute(
                        "INSERT INTO llm_quota (modelo, janela, inicio, pedidos, tokens) VALUES (%(m)s, 'minuto', %(i)s, 1, %(t)s)"
                        " ON CONFLICT (modelo, janela, inicio) DO UPDATE SET pedidos = llm_quota.pedidos + 1,"
                        " tokens = llm_quota.tokens + EXCLUDED.tokens"
                        " WHERE llm_quota.pedidos < %(lim)s AND llm_quota.tokens + EXCLUDED.tokens <= %(tok)s RETURNING pedidos",
                        {"m": self._modelo, "i": minuto, "t": tokens, "lim": self.plano.pedidos_minuto,
                         "tok": self.plano.tokens_minuto},
                    ).fetchone() is None:
                        raise _MinutoCheio      # desfaz também a reserva do dia
                return
            except _MinutoCheio:
                self._dormir(falta + 0.1)

    def acabou(self) -> None:
        """A Google diz que a quota do dia acabou, qualquer que seja a nossa conta: ninguém pede até ao dia seguinte."""
        _, dia, _ = self._janelas()
        with psycopg.connect(self._url, autocommit=True) as c:
            c.execute(
                "INSERT INTO llm_quota (modelo, janela, inicio, pedidos, esgotada) VALUES (%s, 'dia', %s, %s, true)"
                " ON CONFLICT (modelo, janela, inicio) DO UPDATE SET esgotada = true",
                (self._modelo, dia, self.plano.pedidos_dia))


def apagar_quota_antiga(conn: psycopg.Connection, *, dias: int = 7) -> int:
    return conn.execute("DELETE FROM llm_quota WHERE inicio < now() - %s", (timedelta(days=dias),)).rowcount
