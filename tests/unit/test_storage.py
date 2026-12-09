"""PE-111: armazenamento de objetos (original nunca sobrescrito, integridade, anexos seguros)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from lacatoni_ops.platform.storage import (
    AcessoNegado,
    ArmazemLocal,
    ConteudoRecusado,
    IntegridadeViolada,
    SemAntivirus,
    cabecalhos_descarga,
    neutralizar_celula_csv,
)

PDF = b"%PDF-1.7\n conteudo"


class AntivirusQueRecusa:
    def limpo(self, conteudo: bytes) -> bool:
        return b"EICAR" not in conteudo


def armazem(tmp_path: Path, **kw: object) -> ArmazemLocal:
    return ArmazemLocal(tmp_path, antivirus=kw.pop("antivirus", SemAntivirus()),  # type: ignore[arg-type]
                        segredo=b"s" * 32, **kw)  # type: ignore[arg-type]


def test_put_get_roundtrip_is_content_addressed(tmp_path: Path) -> None:
    a = armazem(tmp_path)
    o = a.guardar(PDF, tipo="application/pdf", nome="proposta.pdf")
    assert o.sha256 == hashlib.sha256(PDF).hexdigest() and o.tamanho == len(PDF)
    assert a.ler(o.chave) == PDF
    assert a.guardar(PDF, tipo="application/pdf", nome="outra.pdf").chave == o.chave  # mesmo hash


def test_original_is_never_overwritten_and_tampering_is_detected(tmp_path: Path) -> None:
    a = armazem(tmp_path)
    o = a.guardar(PDF, tipo="application/pdf", nome="p.pdf")
    ficheiro = tmp_path / o.chave
    ficheiro.write_bytes(b"adulterado")
    with pytest.raises(IntegridadeViolada):
        a.ler(o.chave)
    with pytest.raises(IntegridadeViolada):  # guardar o mesmo conteúdo não "cura" em silêncio
        a.guardar(PDF, tipo="application/pdf", nome="p.pdf")
    assert ficheiro.read_bytes() == b"adulterado"


@pytest.mark.parametrize(("conteudo", "tipo"), [
    (b"nao e pdf", "application/pdf"),                 # magic errado
    (b"%PDF-1.4", "image/png"),                        # tipo declarado != conteúdo
    (b"x", "application/x-msdownload"),                # tipo fora da lista
    (b"", "application/pdf"),                          # vazio
    (b"a,b\n\x00\x01", "text/csv"),                    # binário a fingir de CSV
])
def test_rejects_bad_type_or_content(tmp_path: Path, conteudo: bytes, tipo: str) -> None:
    with pytest.raises(ConteudoRecusado):
        armazem(tmp_path).guardar(conteudo, tipo=tipo, nome="x")


def test_size_limit_and_antivirus(tmp_path: Path) -> None:
    with pytest.raises(ConteudoRecusado, match="tamanho"):
        armazem(tmp_path, limite_bytes=10).guardar(PDF + b"0" * 20, tipo="application/pdf", nome="x")
    a = armazem(tmp_path, antivirus=AntivirusQueRecusa())
    with pytest.raises(ConteudoRecusado, match="antivírus"):
        a.guardar(b"%PDF-1.7 EICAR", tipo="application/pdf", nome="x")
    assert not any(tmp_path.rglob("*"))  # nada ficou gravado


@pytest.mark.parametrize("chave", ["../../etc/passwd", "ab/xyz", "", "aa/" + "g" * 64,
                                   "/abs/" + "a" * 64])
def test_keys_are_validated_against_path_traversal(tmp_path: Path, chave: str) -> None:
    with pytest.raises(ConteudoRecusado, match="chave"):
        armazem(tmp_path).ler(chave)


def test_temporary_url_requires_permission_and_expires(tmp_path: Path) -> None:
    a = armazem(tmp_path)
    o = a.guardar(PDF, tipo="application/pdf", nome="p.pdf")
    with pytest.raises(AcessoNegado):
        a.url_temporaria(o.chave, autorizado=False)
    token = a.url_temporaria(o.chave, autorizado=True, ttl=60, agora=1000)
    assert a.validar_token(token, agora=1059) == o.chave
    with pytest.raises(AcessoNegado, match="expirou"):
        a.validar_token(token, agora=1061)
    with pytest.raises(AcessoNegado, match="assinatura"):
        a.validar_token(token[:-2] + "00", agora=1010)
    with pytest.raises(AcessoNegado):
        a.validar_token("lixo", agora=1010)


def test_download_headers_force_attachment_and_sanitize_name() -> None:
    h = cabecalhos_descarga('..\\"evil"\r\nX-Injected: 1/proposta ç.pdf', "application/pdf")
    assert h["Content-Disposition"].startswith("attachment;")
    assert "\r" not in str(h) and "\n" not in str(h) and "/" not in h["Content-Disposition"]
    assert h["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize(("valor", "esperado"), [
    ("=SUM(A1)", "'=SUM(A1)"), ("+1", "'+1"), ("-1", "'-1"), ("@x", "'@x"),
    ("\tx", "'\tx"), ("normal", "normal"), ("", ""),
])
def test_csv_formula_neutralization(valor: str, esperado: str) -> None:
    assert neutralizar_celula_csv(valor) == esperado
