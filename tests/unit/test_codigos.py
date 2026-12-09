"""PE-102/PE-006: estrutura e classificação dos códigos de artigo."""
from __future__ import annotations

import pytest

from lacatoni_ops.catalogo import analisar, classificar, decompor, montar


def test_decompose_and_hierarchy() -> None:
    s = decompor("26LC012COAZBRXL")
    assert s is not None
    assert (s.aa, s.xx, s.molde, s.malha, s.cor, s.tamanho) == ("26", "LC", "012", "CO", "AZBR", "XL")
    assert s.cores == ("AZ", "BR")
    assert (s.pai, s.nivel_malha, s.nivel_cor, s.sku) == (
        "26LC012", "26LC012CO", "26LC012COAZBR", "26LC012COAZBRXL")
    assert montar("26", "LC", "012", "CO", "AZBR", "XL") == "26LC012COAZBRXL"


@pytest.mark.parametrize("codigo", ["", "26LC012", "26lc012COAZBRXL", "26LC012COAZBRXL1",
                                    "26LC-12COAZBRXL"])
def test_decompose_rejects_malformed(codigo: str) -> None:
    assert decompor(codigo) is None


def test_montar_rejects_wrong_length() -> None:
    with pytest.raises(ValueError, match="14"):
        montar("26", "LC", "012", "CO", "AZB", "XL")


@pytest.mark.parametrize(("codigo", "conforme", "motivo"), [
    ("26LC012COAZBRXL", True, ""),
    ("26MT126EOAZBR00", True, ""),                   # tamanho 00 (emblemas)
    ("26LC012COAZBR2X", True, ""),                   # tamanho 2X
    ("26LC012COAZBR", False, "comprimento 13"),
    ("26LC012COAZBRXLX", False, "comprimento 16"),
    ("26lc012coazbrxl", False, "caracteres"),
    ("XXLC012COAZBRXL", False, "AA"),
    ("26LCABCCOAZBRXL", False, "molde"),
    ("", False, "comprimento 0"),
])
def test_classification(codigo: str, conforme: bool, motivo: str) -> None:
    c = classificar(codigo)
    assert c.conforme is conforme
    assert all(motivo in " ".join(c.motivos) for _ in [0]) or not motivo


def test_analysis_counts_frequencies_and_anomalies() -> None:
    a = analisar(["26LC012COAZBRXL", "26LC012COAZBRL0", "26MT126EOVMBR00", "SHORT", "26lc012coazbrxl"])
    assert a.total == 5 and a.conformes == 3
    assert a.pct_conformes == 60.0
    assert a.frequencias["xx"] == {"LC": 2, "MT": 1}
    assert a.frequencias["tamanho"]["XL"] == 1
    assert a.motivos["comprimento 5 != 15"] == 1
    assert "SHORT" in a.exemplos["comprimento 5 != 15"]
    assert analisar([]).pct_conformes == 0.0
