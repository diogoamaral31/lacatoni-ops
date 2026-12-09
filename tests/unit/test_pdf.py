from datetime import UTC, datetime
from decimal import Decimal

from lacatoni_ops.comunicacao import DadosPdf, LinhaPdf, MaquetePdf, gerar_pdf

QUANDO = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def dados(qtd: int = 10, maquetes: tuple[MaquetePdf, ...] = ()) -> DadosPdf:
    return DadosPdf("LAC-P-2026-0001", "Clube", 2, "provisoria", QUANDO,
                    (LinhaPdf("26LC012COAZBRXL", "AZBR", "XL", qtd, Decimal("12.5"), ("NOME: Rui", "NUMC: 7")),
                     LinhaPdf("Artigo novo: Polo", "VM", "LL", 3, Decimal("9"))), maquetes)


def test_pdf_is_a_pdf_and_deterministic() -> None:
    a = gerar_pdf(dados())
    assert a.startswith(b"%PDF-") and gerar_pdf(dados()) == a        # mesmos dados, mesmos bytes (hash estável)
    assert gerar_pdf(dados(qtd=11)) != a                              # outro conteúdo, outro PDF


def test_unreadable_image_and_pdf_mockups_do_not_break_the_document() -> None:
    m = (MaquetePdf("Polo (maquete 1)", "image/png", b"nao e uma imagem"),
         MaquetePdf("Emblema (maquete 2)", "application/pdf", b"%PDF-1.4"))
    assert gerar_pdf(dados(maquetes=m)).startswith(b"%PDF-")
