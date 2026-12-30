"""PE-605: o que o LLM pode devolver sobre um email que pode ser um pedido novo. Lista fechada: nunca preços, SKUs,
clientes, IDs, estados, envios nem aprovações."""
from __future__ import annotations

import json
from typing import Any

import pytest

from lacatoni_ops.interpretacao import esquema_pedido, ler_extracao


def _linha(**extra: Any) -> dict[str, Any]:
    return {"descricao": "camisola de jogo", "molde": "gola em V", "malha": "dry-fit", "cores": ["verde", "branco"],
            "tamanhos": [{"tamanho": "M", "quantidade": 10}], **extra}


def test_forbidden_fields_are_dropped_and_listed() -> None:
    bruto = {"classe": "pedido", "confianca": 0.9, "linhas": [_linha(preco_unit=12.5, sku="26AB12345CDAZBRMM",
                                                                      tamanhos=[{"tamanho": "M", "quantidade": 3,
                                                                                 "preco": 1}])],
             "preco": 99, "sku": "X", "cliente_id": 7, "proposta_id": 3, "aprovar": True}
    extracao, descartados = ler_extracao(bruto)
    assert descartados == ["aprovar", "cliente_id", "linhas.preco_unit", "linhas.sku", "linhas.tamanhos.preco",
                           "preco", "proposta_id", "sku"]
    assert extracao.linhas[0].tamanhos[0].quantidade == 3
    assert "preco" not in json.dumps(extracao.model_dump(mode="json"))


@pytest.mark.parametrize("mudanca", [
    {"confianca": 1.5},
    {"classe": "aprovacao"},
    {"linhas": [_linha()] * 51},
    {"linhas": [_linha(cores=["a", "b", "c", "d", "e"])]},
    {"linhas": [_linha(tamanhos=[{"tamanho": "M", "quantidade": 0}])]},
    {"linhas": [_linha(tamanhos=[{"tamanho": "M", "quantidade": 100_001}])]},
    {"linhas": [_linha(descricao="x" * 201)]},
    {"notas_design": "x" * 1501},
])
def test_size_limits(mudanca: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        ler_extracao({"classe": "pedido", "confianca": 0.9, "linhas": [_linha()], **mudanca})


def test_the_schema_offers_no_forbidden_field() -> None:
    texto = json.dumps(esquema_pedido()).lower()
    for proibido in ("preco", "sku", "cliente", "proposta", "aprov", "envi", "estado"):
        assert proibido not in texto
