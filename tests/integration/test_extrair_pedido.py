"""PE-605: extrair um pedido novo de um email. Pseudonimiza, faz uma só tentativa e, se o fornecedor não puder
responder agora, levanta `Indisponivel` em vez de gravar uma interpretação vazia (o job fica adiado)."""
from __future__ import annotations

import json

import psycopg
import pytest

from lacatoni_ops.interpretacao import (
    ErroDoFornecedor,
    FornecedorIndisponivel,
    Indisponivel,
    InterpretadorFalso,
    QuotaDiariaEsgotada,
    extrair_pedido,
)
from lacatoni_ops.platform.flags import set_flag

pytestmark = pytest.mark.db

EMAIL = ("Bom dia, sou o Rui Mendes (rui@leoes.pt, 912 345 678).\n"
         "Queremos 20 camisolas de jogo verdes, gola em V, 10 M e 10 L, com o nome Rui Mendes nas costas.")
RESPOSTA = json.dumps({"classe": "pedido", "confianca": 0.9, "linhas": [{
    "descricao": "camisolas de jogo", "molde": "gola em V", "cores": ["verde"],
    "tamanhos": [{"tamanho": "M", "quantidade": 10}, {"tamanho": "L", "quantidade": 10}],
    "personalizacao": "nome [[P1]] nas costas"}]})


def _ligar(conn: psycopg.Connection, *flags: str) -> None:
    for f in flags:
        set_flag(conn, f, True, autor="teste")


def _extrair(conn: psycopg.Connection, falso: InterpretadorFalso):  # type: ignore[no-untyped-def]
    return extrair_pedido(conn, mensagem_ref="<m@leoes>", texto=EMAIL, interpretador=falso,
                          nomes_conhecidos=["Rui Mendes"])


def test_names_and_contacts_do_not_reach_the_provider(conn: psycopg.Connection) -> None:
    _ligar(conn, "llm.assistido", "agente.pedidos")
    falso = InterpretadorFalso(RESPOSTA)
    r = _extrair(conn, falso)
    enviado = falso.pedidos[0].dados
    for dado in ("Rui", "Mendes", "rui@leoes.pt", "912 345 678"):
        assert dado not in enviado
    assert r.extracao is not None and r.extracao.classe == "pedido"
    assert r.extracao.linhas[0].personalizacao == "nome Rui Mendes nas costas"      # reposto do lado de cá
    assert conn.execute("SELECT count(*) FROM llm_uso").fetchone() == (1,)


@pytest.mark.parametrize(("erro", "minimo"), [
    (FornecedorIndisponivel("429", esperar_s=20), 20),
    (QuotaDiariaEsgotada("acabou"), 60),
])
def test_unavailable_raises_instead_of_saving_an_empty_interpretation(conn: psycopg.Connection, erro: Exception,
                                                                      minimo: float) -> None:
    _ligar(conn, "llm.assistido", "agente.pedidos")
    falso = InterpretadorFalso(erro, RESPOSTA)
    with pytest.raises(Indisponivel) as e:
        _extrair(conn, falso)
    assert minimo <= e.value.segundos <= 25 * 3600
    assert len(falso.pedidos) == 1                       # uma só tentativa: quem repete é a fila
    assert conn.execute("SELECT count(*) FROM interpretacao").fetchone() == (0,)


def test_a_definitive_provider_error_goes_up(conn: psycopg.Connection) -> None:
    _ligar(conn, "llm.assistido", "agente.pedidos")
    with pytest.raises(ErroDoFornecedor):
        _extrair(conn, InterpretadorFalso(ErroDoFornecedor("400")))


@pytest.mark.parametrize("ligadas", [(), ("llm.assistido",), ("agente.pedidos",)])
def test_with_a_flag_off_the_provider_is_not_called(conn: psycopg.Connection, ligadas: tuple[str, ...]) -> None:
    _ligar(conn, *ligadas)
    falso = InterpretadorFalso(RESPOSTA)
    with pytest.raises(Indisponivel):
        _extrair(conn, falso)
    assert falso.pedidos == []


def test_an_invalid_output_gives_no_extraction_and_says_why(conn: psycopg.Connection) -> None:
    _ligar(conn, "llm.assistido", "agente.pedidos")
    r = _extrair(conn, InterpretadorFalso('{"classe": "talvez"}'))
    assert r.extracao is None and r.motivo == "saída inválida do interpretador"
