"""PE-105: diff entre versões por linha_key."""
from __future__ import annotations

import time
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from lacatoni_ops.comercial import LinhaSnapshot, Personalizacao, aplicar, diff, renderizar_texto


def linha(key: str, **kw: object) -> LinhaSnapshot:
    base: dict[str, object] = dict(linha_key=key, sku_id=1, pedido_artigo_id=None, cor="AZ",
                                   tamanho="M", qtd=10, preco_unit=Decimal("10.00"))
    base.update(kw)
    return LinhaSnapshot(**base)  # type: ignore[arg-type]


def snap(*ls: LinhaSnapshot) -> dict[str, LinhaSnapshot]:
    return {x.linha_key: x for x in ls}


def test_added_removed_changed() -> None:
    a = snap(linha("a"), linha("b"), linha("c"))
    b = snap(linha("a"), linha("c", qtd=12, tamanho="L"), linha("d"))
    d = diff(a, b)
    assert [x.linha_key for x in d.acrescentadas] == ["d"]
    assert [x.linha_key for x in d.removidas] == ["b"]
    assert len(d.alteradas) == 1
    assert d.alteradas[0].linha_key == "c"
    assert d.alteradas[0].campos == {"qtd": (10, 12), "tamanho": ("M", "L")}


@pytest.mark.parametrize(("campo", "valor"), [
    ("qtd", 11), ("tamanho", "XL"), ("cor", "VM"), ("preco_unit", Decimal("11.00")),
    ("personalizacoes", (Personalizacao("NOME", "Rui"),)), ("maquete_versao_id", 5),
    ("sku_id", 2),
])
def test_each_tracked_field_is_detected(campo: str, valor: object) -> None:
    d = diff(snap(linha("a")), snap(linha("a", **{campo: valor})))
    assert list(d.alteradas[0].campos) == [campo]


def test_equal_decimals_with_different_scale_are_not_a_change() -> None:
    d = diff(snap(linha("a", preco_unit=Decimal("10.0000"))),
             snap(linha("a", preco_unit=Decimal("10"))))
    assert d.vazio


def test_personalization_order_is_significant() -> None:
    p1 = (Personalizacao("NOME", "A"), Personalizacao("NUMC", "7"))
    assert not diff(snap(linha("a", personalizacoes=p1)),
                    snap(linha("a", personalizacoes=p1[::-1]))).vazio


def test_identical_versions_have_empty_diff() -> None:
    s = snap(linha("a"), linha("b"))
    assert diff(s, s).vazio


def test_apply_rejects_diff_over_wrong_base() -> None:
    d = diff(snap(linha("a")), snap(linha("a", qtd=12)))
    with pytest.raises(ValueError, match="antes"):
        aplicar(d, snap(linha("a", qtd=99)))
    with pytest.raises(ValueError, match="removida"):
        aplicar(diff(snap(linha("a")), snap()), snap())
    with pytest.raises(ValueError, match="acrescentada"):
        aplicar(diff(snap(), snap(linha("a"))), snap(linha("a")))
    with pytest.raises(ValueError, match="alterada"):
        aplicar(d, snap())


def test_text_rendering() -> None:
    d = diff(snap(linha("a"), linha("b")), snap(linha("a", qtd=12), linha("c")))
    texto = renderizar_texto(d)
    assert "+ c" in texto and "- b" in texto and "~ a" in texto and "qtd: 10 -> 12" in texto
    assert renderizar_texto(diff(snap(), snap())) == "sem diferenças"


@st.composite
def linhas(draw: st.DrawFn) -> LinhaSnapshot:
    return linha(
        draw(st.sampled_from(list("abcdefgh"))),
        qtd=draw(st.integers(1, 50)),
        tamanho=draw(st.sampled_from(["S", "M", "L"])),
        preco_unit=Decimal(draw(st.integers(0, 5000))) / 100,
        personalizacoes=tuple(Personalizacao(draw(st.sampled_from(["NOME", "NUMC"])),
                                             draw(st.text("xyz", max_size=3)))
                              for _ in range(draw(st.integers(0, 2)))),
        maquete_versao_id=draw(st.none() | st.integers(1, 3)),
    )


snapshots = st.lists(linhas(), max_size=8).map(lambda ls: snap(*ls))


@given(snapshots, snapshots)
def test_property_apply_diff_gives_next_version(a: dict[str, LinhaSnapshot],
                                                b: dict[str, LinhaSnapshot]) -> None:
    assert aplicar(diff(a, b), a) == b


@given(snapshots)
def test_property_diff_with_self_is_empty(a: dict[str, LinhaSnapshot]) -> None:
    assert diff(a, a).vazio


def test_500_lines_in_under_300ms() -> None:
    a = snap(*[linha(f"k{i}", qtd=i + 1) for i in range(500)])
    b = snap(*[linha(f"k{i}", qtd=i + 2 if i % 5 == 0 else i + 1) for i in range(500)])
    t = time.perf_counter()
    d = diff(a, b)
    assert time.perf_counter() - t < 0.3
    assert len(d.alteradas) == 100
