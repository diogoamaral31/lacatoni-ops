"""Calendário útil (PE-119): horas úteis 09:00-18:00 em Lisboa, sem fins de semana nem feriados.

Os KPIs de duração (KN2, KN7, KN8...) medem-se em horas úteis. O feriado municipal é
configuração (a Lacatoni indica o seu concelho); os nacionais calculam-se."""
from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

LISBOA = ZoneInfo("Europe/Lisbon")
ABERTURA = time(9, 0)
FECHO = time(18, 0)


def pascoa(ano: int) -> date:
    """Domingo de Páscoa (algoritmo gregoriano anónimo)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    mes = (h + el - 7 * m + 114) // 31
    dia = (h + el - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


@lru_cache(maxsize=64)      # consultado uma vez por dia contado: sem cache, dominava o cálculo dos KPIs
def feriados_nacionais(ano: int) -> frozenset[date]:
    p = pascoa(ano)
    fixos = [(1, 1), (4, 25), (5, 1), (6, 10), (8, 15), (10, 5), (11, 1), (12, 1), (12, 8),
             (12, 25)]
    return frozenset({date(ano, m, d) for m, d in fixos}
                     | {p - timedelta(days=2), p, p + timedelta(days=60)})


def e_dia_util(dia: date, municipais: Collection[date] = ()) -> bool:
    return (dia.weekday() < 5 and dia not in feriados_nacionais(dia.year)
            and dia not in municipais)


def _lisboa(valor: datetime) -> datetime:
    if valor.tzinfo is None:
        raise ValueError("datetime sem fuso horário")
    return valor.astimezone(LISBOA)


def horas_uteis_entre(inicio: datetime, fim: datetime,
                      municipais: Collection[date] = ()) -> float:
    a, b = _lisboa(inicio), _lisboa(fim)
    if b < a:
        raise ValueError("fim anterior ao início")
    total = 0.0
    dia = a.date()
    while dia <= b.date():
        if e_dia_util(dia, municipais):
            abre = datetime.combine(dia, ABERTURA, tzinfo=LISBOA)
            fecha = datetime.combine(dia, FECHO, tzinfo=LISBOA)
            ini, fi = max(a, abre), min(b, fecha)
            if fi > ini:
                total += (fi - ini).total_seconds() / 3600
        dia += timedelta(days=1)
    return total


def minutos_uteis(inicio: datetime, fim: datetime, municipais: Collection[date] = ()) -> list[datetime]:
    """O início (em UTC) de cada minuto útil inteiro em [inicio, fim)."""
    a, b = _lisboa(inicio), _lisboa(fim)
    out: list[datetime] = []
    dia = a.date()
    while dia <= b.date():
        if e_dia_util(dia, municipais):
            m = max(a, datetime.combine(dia, ABERTURA, tzinfo=LISBOA))
            if m.second or m.microsecond:
                m = m.replace(second=0, microsecond=0) + timedelta(minutes=1)
            fecha = min(b, datetime.combine(dia, FECHO, tzinfo=LISBOA))
            while m + timedelta(minutes=1) <= fecha:
                out.append(m.astimezone(UTC))
                m += timedelta(minutes=1)
        dia += timedelta(days=1)
    return out
