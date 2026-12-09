from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from lacatoni_ops.catalogo import Catalogos, EntradaSku, Existente, aa_da_aprovacao, gerar

CAT = Catalogos(frozenset({"AB", "CD"}), frozenset({"012", "013"}), frozenset({"MA", "MB"}),
                frozenset({"AZ", "BR", "VE"}), frozenset({"XS", "XL", "TS"}))


def e(k: str = "1", **kw: str) -> EntradaSku:
    d = dict(prefixo="AB", molde="012", malha="MA", cor="AZBR", tamanho="XS")
    d.update(kw)
    return EntradaSku(k, **d)


def test_aa_uses_lisbon_year_at_new_year() -> None:
    assert aa_da_aprovacao(datetime(2026, 12, 31, 23, 59, tzinfo=UTC)) == "26"
    assert aa_da_aprovacao(datetime(2027, 1, 1, 0, 30, tzinfo=UTC)) == "27"
    with pytest.raises(ValueError):
        aa_da_aprovacao(datetime(2027, 1, 1))


def test_generates_four_levels_top_down() -> None:
    r = gerar([e()], aa="26", catalogos=CAT, existentes={})
    assert r.ok and r.skus == {"1": "26AB012MAAZBRXS"}
    assert [n.nivel for n in r.novos] == ["pai", "malha", "cor", "sku"]
    assert len(r.skus["1"]) == 15


def test_shared_levels_created_once() -> None:
    r = gerar([e("1"), e("2", tamanho="XL")], aa="26", catalogos=CAT, existentes={})
    assert [n.nivel for n in r.novos].count("pai") == 1 and len(r.novos) == 5


def test_reuse_same_components_and_collision_otherwise() -> None:
    ex = {"26AB012": Existente(("26", "AB", "012"))}
    assert gerar([e()], aa="26", catalogos=CAT, existentes=ex).reutilizados == ("26AB012",)
    ruim = {"26AB012": Existente(("26", "CD", "012"))}
    r = gerar([e()], aa="26", catalogos=CAT, existentes=ruim)
    assert not r.ok and r.erros[0].tipo == "colisao" and r.skus is None and r.novos == ()


def test_only_in_sage_is_never_silently_reused() -> None:
    r = gerar([e()], aa="26", catalogos=CAT, existentes={"26AB012": Existente(None)})
    assert r.erros[0].tipo == "sem_registo"


@pytest.mark.parametrize("kw", [dict(prefixo="ZZ"), dict(molde="999"), dict(malha="ZZ"),
                                dict(tamanho="XXL"), dict(cor="AZ"), dict(cor="AZZZ")])
def test_values_outside_catalog_are_rejected(kw: dict[str, str]) -> None:
    r = gerar([e(**kw)], aa="26", catalogos=CAT, existentes={})
    assert r.erros and r.erros[0].tipo == "catalogo"


def test_bad_aa_rejected() -> None:
    assert not gerar([e()], aa="2x", catalogos=CAT, existentes={}).ok


@settings(max_examples=10000, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(sorted(CAT.prefixos)), st.sampled_from(sorted(CAT.moldes)),
                          st.sampled_from(sorted(CAT.malhas)), st.sampled_from(sorted(CAT.cores)),
                          st.sampled_from(sorted(CAT.cores)), st.sampled_from(sorted(CAT.tamanhos))),
                min_size=1, max_size=6))
def test_properties(ts: list[tuple[str, ...]]) -> None:
    es = [EntradaSku(str(i), p, m, ml, a + b, t) for i, (p, m, ml, a, b, t) in enumerate(ts)]
    r = gerar(es, aa="26", catalogos=CAT, existentes={})
    assert r.ok and r.skus is not None
    assert all(len(c) == 15 for c in r.skus.values())            # 15 caracteres
    codigos = [n.codigo for n in r.novos]
    assert len(codigos) == len(set(codigos))                      # sem duplicados
    assert {c for c in r.skus.values()} <= set(codigos)           # só as combinações pedidas
    assert r == gerar(list(reversed(es)), aa="26", catalogos=CAT, existentes={})  # determinístico
