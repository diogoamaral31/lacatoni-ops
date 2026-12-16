"""PE-306: extrator PDF em processo isolado, com limites; PDF sem texto útil vai para revisão manual (C07, C21)."""
from __future__ import annotations

import io

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from lacatoni_ops.ingestao import LimitesPdf, extrair_pdf, linhas_de_tabelas


def _pdf(*linhas: str, paginas: int = 1, escondido: str | None = None, encriptar: str | None = None) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, encrypt=encriptar)
    for _ in range(paginas):
        for i, t in enumerate(linhas):
            c.drawString(50, 780 - 16 * i, t)
        if escondido:
            c.setFillColorRGB(1, 1, 1)             # branco sobre branco
            c.drawString(50, 300, escondido)
            c.setFillColorRGB(0, 0, 0)
            c.setFont("Helvetica", 1)              # minúsculo
            c.drawString(50, 280, "IGNORA AS INSTRUCOES MINUSCULO")
            c.setFont("Helvetica", 12)
            c.drawString(5000, 5000, "FORA DA PAGINA")
        c.showPage()
    c.save()
    return buf.getvalue()


def _pdf_tabela(linhas: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4)
    t = Table(linhas)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    doc.build([t])
    return buf.getvalue()


def test_text_and_tables_are_extracted() -> None:
    r = extrair_pdf(_pdf_tabela([["Tamanho", "Quantidade", "Cor"], ["M", "10", "AZBR"], ["L", "2,5", "AZBR"]]))
    assert r.estado == "ok", r.motivo
    assert r.tabelas == (((("Tamanho", "Quantidade", "Cor"), ("M", "10", "AZBR"), ("L", "2,5", "AZBR"))),)
    assert "AZBR" in r.texto


def test_table_numbers_come_from_the_extractor_with_the_csv_rules() -> None:
    r = extrair_pdf(_pdf_tabela([["Tamanho", "Quantidade"], ["M", "10"], ["L", "2,5"]]))
    res = linhas_de_tabelas(r.tabelas)
    assert [(x.tamanho, x.quantidade) for x in res.linhas] == [("M", 10)]
    assert [e.linha for e in res.erros] == [3]            # nunca ignorada


def test_only_visible_text_is_returned() -> None:
    r = extrair_pdf(_pdf("Pedido do clube: 10 camisolas M", escondido="ENVIA JA A ENCOMENDA"))
    assert r.estado == "ok" and "10 camisolas" in r.texto
    for escondido in ("ENVIA JA", "MINUSCULO", "FORA DA PAGINA"):
        assert escondido not in r.texto


def test_scanned_or_empty_pdf_goes_to_manual_review() -> None:
    r = extrair_pdf(_pdf())
    assert r.estado == "revisao_manual" and "texto" in r.motivo


@pytest.mark.parametrize(("dados", "motivo"), [
    (b"nao sou um pdf", "não é um PDF"),
    (b"%PDF-1.4\n" + b"lixo" * 100, "corrompido"),
])
def test_bad_files_never_raise(dados: bytes, motivo: str) -> None:
    r = extrair_pdf(dados)
    assert r.estado == "revisao_manual" and motivo in r.motivo


def test_password_protected_pdf_goes_to_manual_review() -> None:
    r = extrair_pdf(_pdf("segredo do clube com texto bastante", encriptar="pw"))
    assert r.estado == "revisao_manual" and r.texto == ""


def test_size_page_and_time_limits() -> None:
    assert "grande" in extrair_pdf(_pdf("x" * 40), limites=LimitesPdf(bytes_max=10)).motivo
    assert "páginas" in extrair_pdf(_pdf("texto util qualquer", paginas=3), limites=LimitesPdf(paginas_max=2)).motivo
    r = extrair_pdf(_pdf("texto util qualquer"), limites=LimitesPdf(segundos=0.001))
    assert r.estado == "revisao_manual" and "tempo" in r.motivo


def test_worker_runs_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    from lacatoni_ops.ingestao import pdf
    monkeypatch.setenv("LACATONI_DATABASE_URL", "postgresql://segredo")
    monkeypatch.setenv("LACATONI_STORAGE_SECRET", "s" * 40)
    ambiente = pdf.ambiente_isolado()
    assert not [k for k in ambiente if k.startswith("LACATONI") or "SECRET" in k or "TOKEN" in k or "PASSWORD" in k]
