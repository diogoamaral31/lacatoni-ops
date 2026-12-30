"""PE-609: o prazo que o cliente escreveu passa a data por regras fixas (ADR-0007: o LLM copia o texto, não decide a
data). Na dúvida, não há data, e a Design recebe só o texto."""
from __future__ import annotations

from datetime import date

import pytest

from lacatoni_ops.agente.prazo import interpretar_prazo

HOJE = date(2026, 12, 30)


@pytest.mark.parametrize(("texto", "esperado"), [
    ("até 15 de março", date(2027, 3, 15)),           # sem ano: a próxima vez que a data chega
    ("15 de março de 2027", date(2027, 3, 15)),
    ("Até 15 de Marco", date(2027, 3, 15)),            # sem acento nem minúsculas
    ("1º de abril", date(2027, 4, 1)),
    ("15 mar", date(2027, 3, 15)),
    ("dia 30 de dezembro", date(2026, 12, 30)),        # hoje ainda conta
    ("29 de dezembro", date(2027, 12, 29)),
    ("15/03", date(2027, 3, 15)),
    ("15/03/2027", date(2027, 3, 15)),
    ("15-03-27", date(2027, 3, 15)),
    ("15.03.2027", date(2027, 3, 15)),
    ("2027-03-15", date(2027, 3, 15)),
    ("até 15/03, ou seja 15 de março", date(2027, 3, 15)),   # a mesma data duas vezes
])
def test_a_clear_date_is_read(texto: str, esperado: date) -> None:
    assert interpretar_prazo(texto, hoje=HOJE) == esperado


@pytest.mark.parametrize("texto", [
    None, "", "o mais rápido possível", "próxima semana", "daqui a 15 dias", "fim do mês",
    "31/02", "30 de fevereiro", "15/13", "15 ou 20 de março", "15/03 ou 20/03",
])
def test_without_a_single_clear_date_there_is_none(texto: str | None) -> None:
    assert interpretar_prazo(texto, hoje=HOJE) is None
