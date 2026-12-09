"""PE-119: horas úteis (09:00-18:00, Lisboa, sem fins de semana nem feriados)."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from lacatoni_ops.platform.calendario import (
    e_dia_util,
    feriados_nacionais,
    horas_uteis_entre,
    pascoa,
)

L = ZoneInfo("Europe/Lisbon")


def dt(y: int, m: int, d: int, h: int = 0, mi: int = 0) -> datetime:
    return datetime(y, m, d, h, mi, tzinfo=L)


@pytest.mark.parametrize(("ano", "esperada"), [
    (2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5)),
    (2027, date(2027, 3, 28)), (2028, date(2028, 4, 16)),
])
def test_easter(ano: int, esperada: date) -> None:
    assert pascoa(ano) == esperada


def test_national_holidays_2026() -> None:
    assert feriados_nacionais(2026) == {
        date(2026, 1, 1), date(2026, 4, 3), date(2026, 4, 5), date(2026, 4, 25),
        date(2026, 5, 1), date(2026, 6, 4), date(2026, 6, 10), date(2026, 8, 15),
        date(2026, 10, 5), date(2026, 11, 1), date(2026, 12, 1), date(2026, 12, 8),
        date(2026, 12, 25)}


def test_working_day_rules() -> None:
    assert e_dia_util(date(2026, 12, 9))            # quarta
    assert not e_dia_util(date(2026, 12, 12))       # sábado
    assert not e_dia_util(date(2026, 12, 8))        # feriado
    assert not e_dia_util(date(2026, 12, 10), municipais=[date(2026, 12, 10)])


def test_inside_one_day_and_clamped_to_opening_hours() -> None:
    assert horas_uteis_entre(dt(2026, 12, 9, 10), dt(2026, 12, 9, 12, 30)) == 2.5
    assert horas_uteis_entre(dt(2026, 12, 9, 7), dt(2026, 12, 9, 20)) == 9.0
    assert horas_uteis_entre(dt(2026, 12, 9, 19), dt(2026, 12, 9, 23)) == 0.0
    assert horas_uteis_entre(dt(2026, 12, 9, 12), dt(2026, 12, 9, 12)) == 0.0


def test_weekend_is_skipped() -> None:
    # sexta 17:00 -> segunda 10:00 = 1 h + 1 h
    assert horas_uteis_entre(dt(2026, 12, 4, 17), dt(2026, 12, 7, 10)) == 2.0
    assert horas_uteis_entre(dt(2026, 12, 5, 10), dt(2026, 12, 6, 17)) == 0.0


def test_holiday_is_skipped() -> None:
    # 7 dez (seg) 17:00 -> 9 dez (qua) 10:00; 8 dez é feriado: 1 h + 1 h
    assert horas_uteis_entre(dt(2026, 12, 7, 17), dt(2026, 12, 9, 10)) == 2.0


def test_municipal_holiday_is_configurable() -> None:
    a, b = dt(2026, 12, 9, 9), dt(2026, 12, 10, 18)
    assert horas_uteis_entre(a, b) == 18.0
    assert horas_uteis_entre(a, b, municipais=[date(2026, 12, 10)]) == 9.0


def test_dst_change_does_not_alter_working_window() -> None:
    # 29 mar 2026: início da hora de verão. Sexta 17:00 (UTC+0) -> segunda 10:00 (UTC+1).
    assert horas_uteis_entre(dt(2026, 3, 27, 17), dt(2026, 3, 30, 10)) == 2.0
    assert horas_uteis_entre(dt(2026, 3, 30, 9), dt(2026, 3, 30, 18)) == 9.0
    # fim da hora de verão (25 out 2026)
    assert horas_uteis_entre(dt(2026, 10, 23, 17), dt(2026, 10, 26, 10)) == 2.0


def test_other_timezones_are_converted_to_lisbon() -> None:
    utc = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("UTC"))  # 10:00 em Lisboa (inverno)
    assert horas_uteis_entre(utc, dt(2026, 12, 9, 12)) == 2.0


def test_invalid_input() -> None:
    with pytest.raises(ValueError, match="fuso"):
        horas_uteis_entre(datetime(2026, 12, 9, 10), dt(2026, 12, 9, 12))
    with pytest.raises(ValueError, match="fim"):
        horas_uteis_entre(dt(2026, 12, 9, 12), dt(2026, 12, 9, 10))
