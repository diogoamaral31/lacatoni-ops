"""PE-610: as cores de texto da app têm contraste AA (≥ 4,5:1) sobre os fundos onde aparecem, no tema claro (a app não tem tema escuro).
Lê os valores de `frontend/app/app.css`, para o teste falhar se alguém mudar uma cor."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).parents[2] / "frontend" / "app" / "app.css").read_text(encoding="utf-8")


def _vars(bloco: str) -> dict[str, str]:
    """`--nome:#rgb` ou `--nome:#rrggbb`, sempre em 6 dígitos."""
    pares = re.findall(r"--([\w-]+):#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", bloco)
    return {k: "#" + ("".join(c * 2 for c in v) if len(v) == 3 else v) for k, v in pares}


CLARO = _vars(re.search(r":root\{([^}]*)\}", CSS).group(1))  # type: ignore[union-attr]


def _rgb(c: str) -> tuple[float, float, float]:
    return tuple(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def _lum(rgb: tuple[float, float, float]) -> float:
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contraste(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mistura(cor: str, fundo: str, pct: float) -> tuple[float, float, float]:
    """`color-mix(in srgb, cor pct%, transparent)` pintado sobre `fundo`."""
    c, f = _rgb(cor), _rgb(fundo)
    return tuple(pct * x + (1 - pct) * y for x, y in zip(c, f, strict=True))  # type: ignore[return-value]


@pytest.mark.parametrize("texto", ["warn", "bad", "ok", "acc", "mut", "ink"])
@pytest.mark.parametrize("fundo", ["card", "bg"])
def test_text_colours_have_aa_contrast(texto: str, fundo: str) -> None:
    assert _contraste(_rgb(CLARO[texto]), _rgb(CLARO[fundo])) >= 4.5


@pytest.mark.parametrize(("texto", "pct"), [("warn", 0.18), ("bad", 0.16), ("ok", 0.16)])
def test_the_pills_have_aa_contrast(texto: str, pct: float) -> None:
    """As etiquetas: o texto na cor, sobre a mesma cor misturada com o cartão (ver `.pill.*` no CSS)."""
    assert f"color-mix(in srgb,var(--{texto}) {int(pct * 100)}%,transparent)" in CSS
    assert _contraste(_rgb(CLARO[texto]), _mistura(CLARO[texto], CLARO["card"], pct)) >= 4.5


def test_the_default_pill_has_aa_contrast() -> None:
    assert ".pill{" in CSS and "background:var(--accs);color:var(--acc)" in CSS
    assert _contraste(_rgb(CLARO["acc"]), _rgb(CLARO["accs"])) >= 4.5
