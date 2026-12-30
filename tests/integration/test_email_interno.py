"""PE-117: avisos internos por email, para quem os prefere. PE-008: o link de acesso enviado por email."""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import comunicacao as cm
from lacatoni_ops.comunicacao import (
    CanalIndisponivel,
    CanalInternoEmail,
    CanalPorPreferencia,
    Notificacao,
    definir_preferencia,
    enviar_pendentes,
    ler_inbox,
)
from lacatoni_ops.platform import acesso
from lacatoni_ops.platform.authz import Papel
from tests.email_falso import CanalEmailFalso
from tests.helpers import novo_utilizador
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]


def _email(conn: psycopg.Connection, uid: int) -> str:
    row = conn.execute("SELECT email FROM utilizador WHERE id = %s", (uid,)).fetchone()
    assert row
    return str(row[0])


def test_a_notice_reaches_by_email_only_who_prefers_it(conn: psycopg.Connection) -> None:
    na_app, por_email = novo_utilizador(conn, Papel.DESIGN), novo_utilizador(conn, Papel.DESIGN)
    definir_preferencia(conn, por_email.id, "email")
    correio = CanalEmailFalso()
    canal = CanalPorPreferencia(conn, email=CanalInternoEmail(conn, correio))
    n = Notificacao("evt:1", "papel:design", "Maquete pedida: LAC-P-2026-0001", "Maquete pedida na proposta.")
    canal.notificar(n)
    canal.notificar(n)                                                  # repetir não volta a enviar
    assert [m["To"] for m in correio.smtp.enviadas] == [_email(conn, por_email.id)]
    assert correio.smtp.enviadas[0]["Subject"] == n.assunto
    assert [i.assunto for i in ler_inbox(conn, na_app.id)] == [n.assunto]
    assert ler_inbox(conn, por_email.id) == []


def test_a_mail_failure_keeps_the_notice_in_the_app_and_retries(conn: psycopg.Connection) -> None:
    primeiro, segundo = novo_utilizador(conn, Papel.DESIGN), novo_utilizador(conn, Papel.DESIGN)
    for u in (primeiro, segundo):
        definir_preferencia(conn, u.id, "email")
    correio = CanalEmailFalso()
    correio.smtp.recusar = {_email(conn, primeiro.id)}
    canal = CanalPorPreferencia(conn, email=CanalInternoEmail(conn, correio))
    conn.execute("INSERT INTO notificacao (chave, tipo, destinatario_papel, assunto, corpo)"
                 " VALUES ('evt:1', 'maquete_pedida', 'design', 'a', 'b')")
    assert enviar_pendentes(conn, canal) == (0, 1)
    assert [m["To"] for m in correio.smtp.enviadas] == [_email(conn, segundo.id)]    # um não atrasa o outro
    assert len(ler_inbox(conn, primeiro.id)) == 1                                    # não se perde
    correio.smtp.recusar = set()
    assert enviar_pendentes(conn, canal) == (1, 0)
    assert [m["To"] for m in correio.smtp.enviadas] == [_email(conn, segundo.id), _email(conn, primeiro.id)]


def test_a_line_break_in_the_subject_does_not_add_headers(conn: psycopg.Connection) -> None:
    u = novo_utilizador(conn, Papel.DESIGN)
    correio = CanalEmailFalso()
    CanalInternoEmail(conn, correio).notificar(
        Notificacao("k", f"utilizador:{u.id}", "Aviso\r\nBcc: outro@x.pt", "corpo"))
    [m] = correio.smtp.enviadas
    assert m["Bcc"] is None and "\n" not in m["Subject"]


# ------------------------------------------------------------------ link de acesso
@pytest.fixture
def correio(monkeypatch: pytest.MonkeyPatch) -> Iterator[CanalEmailFalso]:
    c = CanalEmailFalso()
    monkeypatch.setenv("LACATONI_SMTP_HOST", "smtp.falso")
    monkeypatch.setenv("LACATONI_URL_PUBLICA", "https://app.lacatoni.pt/")
    monkeypatch.setattr(cm, "canal_email_do_ambiente", lambda: c)
    yield c


def test_the_access_link_goes_to_the_person_and_not_to_who_asked(
        api: TestClient, conn: psycopg.Connection, correio: CanalEmailFalso, caplog: pytest.LogCaptureFixture) -> None:
    adm, ana = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_utilizador(conn, Papel.COMERCIAL)
    velho = acesso.criar_convite(conn, utilizador_id=ana.id, autor=adm)
    with caplog.at_level(logging.DEBUG):
        r = api.post(f"/api/utilizadores/{ana.id}/convite/email", headers=h(adm.id))
    assert r.status_code == 200 and r.json() == {"enviado_para": _email(conn, ana.id)}
    [m] = correio.smtp.enviadas
    link = re.search(r"https://app\.lacatoni\.pt/#/definir/([\w-]+)", m.get_content())
    assert m["To"] == _email(conn, ana.id) and link
    assert link.group(1) not in caplog.text and link.group(1) not in r.text
    with pytest.raises(acesso.ConviteInvalido):
        acesso.definir_senha(conn, token=velho, senha="uma frase bem comprida")
    assert acesso.definir_senha(conn, token=link.group(1), senha="uma frase bem comprida") == ana.id
    acoes = [a for (a,) in conn.execute("SELECT acao FROM auditoria WHERE objeto_id = %s", (str(ana.id),))]
    assert "convite_enviado_por_email" in acoes


def test_only_the_administration_sends_access_links(api: TestClient, conn: psycopg.Connection,
                                                    correio: CanalEmailFalso) -> None:
    ana, rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
    assert api.post(f"/api/utilizadores/{rui.id}/convite/email", headers=h(ana.id)).status_code == 403
    assert correio.smtp.enviadas == []


def test_without_a_public_address_or_with_the_mail_down_nothing_is_said_to_be_sent(
        api: TestClient, conn: psycopg.Connection, correio: CanalEmailFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    adm, ana = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_utilizador(conn, Papel.COMERCIAL)
    url = f"/api/utilizadores/{ana.id}/convite/email"
    correio.smtp.disponivel = False
    assert api.post(url, headers=h(adm.id)).status_code == 502
    correio.smtp.disponivel = True
    for mau in ("", "http://app.lacatoni.pt", "https://", "https://a.pt/?x=1"):
        monkeypatch.setenv("LACATONI_URL_PUBLICA", mau)
        # o cabeçalho Host nunca serve de endereço: quem o controla ficava com o link
        r = api.post(url, headers={**h(adm.id), "Host": "mau.pt"})
        assert r.status_code == 502 and "LACATONI_URL_PUBLICA" in r.json()["erro"]
    assert correio.smtp.enviadas == []


def test_preferences_say_whether_email_is_available(api: TestClient, conn: psycopg.Connection,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    monkeypatch.delenv("LACATONI_SMTP_HOST", raising=False)
    assert api.get("/api/preferencias", headers=h(ana.id)).json()["email_disponivel"] is False
    monkeypatch.setenv("LACATONI_SMTP_HOST", "smtp.falso")
    assert api.get("/api/preferencias", headers=h(ana.id)).json()["email_disponivel"] is True


def test_a_new_recipient_without_address_is_a_failure(conn: psycopg.Connection) -> None:
    with pytest.raises(CanalIndisponivel):
        CanalInternoEmail(conn, CanalEmailFalso()).notificar(Notificacao("k", "papel:design", "a", "b"))
