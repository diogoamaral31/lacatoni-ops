"""PE-305: extrator CSV (C06). Codificações do Excel português, separador detetado, limites (C21)."""
from __future__ import annotations

import codecs
import csv
import io

from .tabelas import Extracao, Mapeamento, extrair_linhas

BYTES_MAX = 2 * 1024 * 1024
LINHAS_MAX = 5000
_SEPARADORES = (";", ",", "\t", "|")


class CsvRecusado(ValueError):
    pass


def _descodificar(dados: bytes) -> str:
    if dados.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codificacoes = ["utf-16"]
    else:
        codificacoes = ["utf-8-sig", "cp1252"]
    for enc in codificacoes:
        try:
            texto = dados.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" in texto:
            break
        return texto
    raise CsvRecusado("o ficheiro não é texto legível (binário ou codificação desconhecida)")


def _separador(texto: str) -> str:
    primeira = next((x for x in texto.splitlines() if x.strip()), "")
    fora_de_aspas = "".join(primeira.split('"')[::2])
    melhor = max(_SEPARADORES, key=fora_de_aspas.count)
    return melhor if melhor in fora_de_aspas else ";"


def ler_csv(dados: bytes) -> list[tuple[int, list[str]]]:
    """As linhas com conteúdo e o seu número no ficheiro; a primeira é o cabeçalho."""
    if not dados:
        raise CsvRecusado("ficheiro vazio")
    if len(dados) > BYTES_MAX:
        raise CsvRecusado(f"ficheiro demasiado grande (máximo {BYTES_MAX // (1024 * 1024)} MB)")
    texto = _descodificar(dados)
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=_separador(texto))
    linhas: list[tuple[int, list[str]]] = []
    inicio = 1
    try:
        for celulas in leitor:
            if any(c.strip() for c in celulas):
                linhas.append((inicio, celulas))
            inicio = leitor.line_num + 1
            if len(linhas) > LINHAS_MAX + 1:
                raise CsvRecusado(f"demasiadas linhas (máximo {LINHAS_MAX})")
    except csv.Error as e:
        raise CsvRecusado(f"CSV mal formado: {e}") from e
    if not linhas:
        raise CsvRecusado("ficheiro sem conteúdo")
    return linhas


def extrair_csv(dados: bytes, *, mapeamento: Mapeamento | None = None) -> Extracao:
    """Cada linha de dados dá uma linha extraída ou um erro com o número da linha no ficheiro.
    Cabeçalho desconhecido: `reconhecido=False`, para pedir o mapeamento (nunca adivinha)."""
    linhas = ler_csv(dados)
    return extrair_linhas(linhas[0][1], linhas[1:], mapeamento)
