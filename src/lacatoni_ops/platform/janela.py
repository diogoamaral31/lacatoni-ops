"""PE-125: nenhum deploy nem migração em produção durante o pico (dez–jan) sem janela acordada."""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

MESES_DE_PICO = frozenset({12, 1})
FUSO = ZoneInfo("Europe/Lisbon")
_JANELA = re.compile(r"^[A-Za-z0-9._#/-]{1,64}$")


def hoje() -> date:
    """O dia em Lisboa (o servidor pode estar em UTC: perto da meia-noite o mês pode ser outro)."""
    return datetime.now(FUSO).date()


def em_pico(dia: date) -> bool:
    return dia.month in MESES_DE_PICO


def pode_publicar(dia: date, *, janela_acordada: str | None = None) -> tuple[bool, str]:
    """(pode, motivo). Fora do pico pode sempre; no pico exige uma referência de janela acordada
    (letras, dígitos e `._#/-`, até 64 caracteres: vai para registos e para o CI)."""
    if not em_pico(dia):
        return True, "fora do pico"
    ref = (janela_acordada or "").strip()
    if ref and _JANELA.match(ref):
        return True, f"janela acordada: {ref}"
    if ref:
        return False, "referência de janela inválida (use letras, dígitos e ._#/-, até 64 caracteres)"
    return False, "pico (dez–jan): é preciso uma janela acordada (--janela <referência>)"


if __name__ == "__main__":  # pragma: no cover
    import sys

    ok, motivo = pode_publicar(hoje(), janela_acordada=(sys.argv[sys.argv.index("--janela") + 1]
                                                        if "--janela" in sys.argv and sys.argv.index("--janela") + 1 < len(sys.argv)
                                                        else None))
    print(motivo)
    sys.exit(0 if ok else 1)
