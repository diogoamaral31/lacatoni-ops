import pytest

from lacatoni_ops.platform.estatistica import n_minimo_zero_erros, percentil, wilson


def test_percentile_interpolates_and_handles_edges() -> None:
    assert percentil([], 50) is None
    assert percentil([5.0], 90) == 5.0
    assert percentil([1, 2, 3, 4], 50) == 2.5
    assert percentil([4, 1, 3, 2], 100) == 4 and percentil([4, 1, 3, 2], 0) == 1
    assert percentil(list(range(1, 11)), 90) == pytest.approx(9.1)
    with pytest.raises(ValueError):
        percentil([1], 101)


def test_wilson_known_values() -> None:
    lo, hi = wilson(0, 299)
    assert lo == 0.0 and 0.008 < hi <= 0.01   # regra dos três: ≤ 1 % com 299
    lo, hi = wilson(50, 100)
    assert lo < 0.5 < hi and lo == pytest.approx(0.418, abs=0.005)
    assert wilson(10, 10)[1] == 1.0
    for args in ((0, 0), (5, 3), (-1, 3)):
        with pytest.raises(ValueError):
            wilson(*args)


def test_rule_of_three_minimum_n() -> None:
    assert n_minimo_zero_erros(0.01) == 299
    with pytest.raises(ValueError):
        n_minimo_zero_erros(0)
