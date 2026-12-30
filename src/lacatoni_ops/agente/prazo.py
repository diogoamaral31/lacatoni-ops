"""PE-609: o prazo que o cliente escreveu, passado a data por regras fixas (ADR-0007). O LLM só copia o texto.
Lê "15 de março [de 2027]", "15 mar", "15/03[/2027]", "15-03-27", "15.03.2027" e "2027-03-15". Sem ano, é a próxima
vez que a data chega (hoje conta). Na dúvida (nenhuma data, duas datas diferentes, "15 ou 20 de março", uma data que
não existe), não há data: a Design recebe só o texto."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

_MESES = {"janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
          "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
_MES = r"(?P<mes>" + "|".join(f"{m[:3]}(?:{m[3:]})?" for m in _MESES) + r")\b"
_POR_EXTENSO = re.compile(r"\b(?P<dia>\d{1,2})o?\s+(?:de\s+)?" + _MES + r"(?:\s+(?:de\s+)?(?P<ano>\d{4}))?")
_NUMERICA = re.compile(r"(?<![\d/.-])(?P<dia>\d{1,2})(?P<sep>[/.-])(?P<mes>\d{1,2})(?:(?P=sep)(?P<ano>\d{4}|\d{2}))?"
                       r"(?![\d/.-]*\d)")
_ISO = re.compile(r"\b(?P<ano>\d{4})-(?P<mes>\d{1,2})-(?P<dia>\d{1,2})\b")
_INTERVALO = re.compile(r"\b\d{1,2}o?\s*(?:ou|e|a|-)\s*\d{1,2}o?\s+(?:de\s+)?" + _MES)


def _normalizar(texto: str) -> str:
    sem_acentos = unicodedata.normalize("NFKD", texto.replace("º", "o").replace("ª", "a"))
    return "".join(c for c in sem_acentos if not unicodedata.combining(c)).lower()


def _data(dia: int, mes: int, ano: int | None, hoje: date) -> date | None:
    try:
        if ano is not None:
            return date(ano + 2000 if ano < 100 else ano, mes, dia)
        este = date(hoje.year, mes, dia) if (mes, dia) != (2, 29) else None
        if este is not None and este >= hoje:
            return este
        return date(hoje.year + 1, mes, dia)
    except ValueError:
        return None


def interpretar_prazo(texto: str | None, *, hoje: date) -> date | None:
    """A data do prazo, ou None se não houver uma só data clara."""
    if not texto:
        return None
    t = _normalizar(texto)
    if _INTERVALO.search(t):
        return None
    datas: set[date | None] = set()
    for m in _ISO.finditer(t):
        datas.add(_data(int(m["dia"]), int(m["mes"]), int(m["ano"]), hoje))
    t = _ISO.sub(" ", t)
    for m in _POR_EXTENSO.finditer(t):
        datas.add(_data(int(m["dia"]), _MESES[next(k for k in _MESES if k.startswith(m["mes"][:3]))],
                        int(m["ano"]) if m["ano"] else None, hoje))
    for m in _NUMERICA.finditer(t):
        datas.add(_data(int(m["dia"]), int(m["mes"]), int(m["ano"]) if m["ano"] else None, hoje))
    return datas.pop() if len(datas) == 1 else None
