"""PE-008: o QR code do ecrã de configuração do 2FA gera-se no servidor (SVG), sem serviços de fora."""
from __future__ import annotations

import base64

from lacatoni_ops.platform.qr import qr_data_uri


def test_the_qr_is_an_inline_svg_and_the_same_text_gives_the_same_image() -> None:
    uri = qr_data_uri("otpauth://totp/Lacatoni:rui%40lacatoni.pt?secret=JBSWY3DPEHPK3PXP&issuer=Lacatoni")
    assert uri.startswith("data:image/svg+xml;base64,")
    svg = base64.b64decode(uri.split(",", 1)[1]).decode()
    assert "<svg" in svg and svg.count("<rect") > 50 and "otpauth" not in svg    # o segredo não fica em texto
    assert qr_data_uri("otpauth://totp/x?secret=A") == qr_data_uri("otpauth://totp/x?secret=A")
    assert qr_data_uri("otpauth://totp/x?secret=A") != qr_data_uri("otpauth://totp/x?secret=B")
