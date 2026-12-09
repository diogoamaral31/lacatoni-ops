"""PDF da versão da proposta (PE-112). Função pura e determinística: os mesmos dados dão os mesmos
bytes (por isso o hash do PDF guardado identifica o que foi enviado)."""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

LISBOA = ZoneInfo("Europe/Lisbon")


@dataclass(frozen=True)
class LinhaPdf:
    artigo: str
    cor: str
    tamanho: str
    qtd: int
    preco_unit: Decimal
    personalizacoes: tuple[str, ...] = ()

    @property
    def subtotal(self) -> Decimal:
        return self.qtd * self.preco_unit


@dataclass(frozen=True)
class MaquetePdf:
    titulo: str
    tipo: str            # image/png | image/jpeg | application/pdf
    conteudo: bytes


@dataclass(frozen=True)
class DadosPdf:
    numero: str
    cliente: str
    versao_n: int
    tipo_versao: str
    emitida_em: datetime
    linhas: tuple[LinhaPdf, ...]
    maquetes: tuple[MaquetePdf, ...] = ()


def _eur(v: Decimal) -> str:
    return f"{v:,.2f} €".replace(",", " ").replace(".", ",")


def gerar_pdf(d: DadosPdf) -> bytes:
    """Maquetes PNG/JPEG vão incorporadas; as restantes (PDF) seguem em anexo do email e ficam
    apenas referidas aqui."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"{d.numero} v{d.versao_n}", author="Lacatoni",
                            invariant=1)
    st = getSampleStyleSheet()
    pequeno = ParagraphStyle("p", parent=st["Normal"], fontSize=8, textColor=colors.grey)
    el: list[object] = [Paragraph(f"Proposta {d.numero} · versão {d.versao_n}", st["Title"]),
                        Paragraph(f"Cliente: {d.cliente} &nbsp;·&nbsp; {d.tipo_versao.capitalize()} &nbsp;·&nbsp; "
                                  f"{d.emitida_em.astimezone(LISBOA):%d/%m/%Y}", st["Normal"]),
                        Spacer(1, 8 * mm)]
    dados = [["Artigo", "Cor", "Tam.", "Qtd", "Preço", "Subtotal"]]
    for ln in d.linhas:
        artigo = ln.artigo + ("\n" + " · ".join(ln.personalizacoes) if ln.personalizacoes else "")
        dados.append([artigo, ln.cor, ln.tamanho, str(ln.qtd), _eur(ln.preco_unit), _eur(ln.subtotal)])
    total = sum((ln.subtotal for ln in d.linhas), Decimal(0))
    dados.append(["", "", "", "", "Total", _eur(total)])
    t = Table(dados, colWidths=[78 * mm, 18 * mm, 14 * mm, 14 * mm, 24 * mm, 26 * mm], repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f4fd8")),
                           ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
                           ("LINEBELOW", (0, 1), (-1, -2), 0.25, colors.lightgrey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("FONTNAME", (4, -1), (-1, -1), "Helvetica-Bold")]))
    el.append(t)
    if d.maquetes:
        el += [Spacer(1, 10 * mm), Paragraph("Maquetes", st["Heading2"])]
        for m in d.maquetes:
            el.append(Paragraph(m.titulo, st["Normal"]))
            if m.tipo in ("image/png", "image/jpeg"):
                try:
                    img = Image(io.BytesIO(m.conteudo))
                    escala = min(1.0, 150 * mm / img.drawWidth, 90 * mm / img.drawHeight)
                    img.drawWidth, img.drawHeight = img.drawWidth * escala, img.drawHeight * escala
                    el.append(img)
                except Exception:   # noqa: BLE001 - imagem ilegível não impede o PDF; fica a nota
                    el.append(Paragraph("(maquete não pôde ser incorporada: segue em anexo)", pequeno))
            else:
                el.append(Paragraph("(ficheiro PDF: segue em anexo ao email)", pequeno))
            el.append(Spacer(1, 4 * mm))
    el += [Spacer(1, 8 * mm), Paragraph("Valores sem IVA. A aprovação deve ser comunicada por resposta a este email.", pequeno)]
    doc.build(el)
    return buf.getvalue()
