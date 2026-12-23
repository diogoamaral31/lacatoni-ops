"""QR code em SVG, gerado no servidor com o reportlab (já é dependência): o segredo do 2FA nunca sai para um
serviço de fora. Devolve-se como data URI para pôr num <img>."""
from __future__ import annotations

import base64

from reportlab.graphics import renderSVG
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing

LADO = 200   # pontos


def qr_data_uri(texto: str) -> str:
    w = QrCodeWidget(texto, barLevel="M")
    x0, y0, x1, y1 = w.getBounds()
    d = Drawing(LADO, LADO, transform=[LADO / (x1 - x0), 0, 0, LADO / (y1 - y0), 0, 0])
    d.add(w)
    return "data:image/svg+xml;base64," + base64.b64encode(renderSVG.drawToString(d).encode()).decode()
