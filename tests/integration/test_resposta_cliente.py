"""PE-113: registo da resposta do cliente (C01, C02, C03), sem aprovação parcial."""
from __future__ import annotations

from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.comercial import (
    EstadoProposta,
    ExcecaoAprovacao,
    RespostaCliente,
    TipoResposta,
    VersaoNaoResolvida,
    adicionar_contacto,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    diff_para_decisao,
    enviar_versao,
    estado_proposta_db,
    registar_resposta,
    resolver_versao,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_cliente, novo_sku, novo_utilizador

pytestmark = pytest.mark.db


class C:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.cli = novo_cliente(conn)
        adicionar_contacto(conn, cliente_id=self.cli, nome="Rui", email="rui@clube.pt", pode_aprovar=True)
        adicionar_contacto(conn, cliente_id=self.cli, nome="Zé", email="ze@clube.pt")
        self.pid = criar_proposta(conn, cliente_id=self.cli, comercial=self.ana).id
        self.v1 = self.versao("<v1@x>")

    def versao(self, msgid: str) -> int:
        v = criar_versao(self.conn, proposta_id=self.pid, autor=self.ana)
        if self.conn.execute("SELECT count(*) FROM proposta_linha WHERE versao_id=%s", (v,)).fetchone() == (0,):
            adicionar_linha(self.conn, versao_id=v, linha_key="k1", cor="AZ", tamanho="M", qtd=10,
                            preco_unit=Decimal("9"), sku_id=novo_sku(self.conn))
        enviar_versao(self.conn, versao_id=v, autor=self.ana, email_envio_id=msgid)
        return v

    def estado(self, v: int) -> str:
        r = self.conn.execute("SELECT estado FROM proposta_versao WHERE id=%s", (v,)).fetchone()
        assert r
        return str(r[0])


@pytest.fixture
def c(conn: psycopg.Connection) -> C:
    return C(conn)


def resp(tipo: TipoResposta = TipoResposta.APROVACAO, **kw: object) -> RespostaCliente:
    base: dict[str, object] = dict(tipo=tipo, evidencia="email do Rui", in_reply_to="<v1@x>",
                                   remetente_email="rui@clube.pt")
    return RespostaCliente(**(base | kw))  # type: ignore[arg-type]


def test_target_resolves_by_in_reply_to_then_references(c: C) -> None:
    assert resolver_versao(c.conn, c.pid, "<v1@x>", ()) == c.v1
    assert resolver_versao(c.conn, c.pid, "<outro>", ("<a>", "<v1@x>")) == c.v1
    assert resolver_versao(c.conn, c.pid, "<outro>", ()) is None
    assert resolver_versao(c.conn, c.pid, None, ()) is None


def test_c01_approval_links_version_and_evidence(c: C) -> None:
    r = registar_resposta(c.conn, proposta_id=c.pid, resposta=resp(), autor=c.ana)
    assert r.versao_id == c.v1 and r.nova_versao_id is None
    assert c.estado(c.v1) == "aprovada"
    assert c.conn.execute("SELECT evidencia FROM proposta_versao WHERE id=%s", (c.v1,)).fetchone() == ("email do Rui",)
    assert estado_proposta_db(c.conn, c.pid) == EstadoProposta.A_REGISTAR_SAGE


def test_c01_reply_to_old_superseded_version_is_an_exception(c: C) -> None:
    r = registar_resposta(c.conn, proposta_id=c.pid, resposta=resp(TipoResposta.ALTERACAO), autor=c.ana)
    v2 = r.nova_versao_id
    assert v2
    enviar_versao(c.conn, versao_id=v2, autor=c.ana, email_envio_id="<v2@x>")
    with pytest.raises(ExcecaoAprovacao):
        registar_resposta(c.conn, proposta_id=c.pid, resposta=resp(), autor=c.ana)  # responde à v1
    assert c.estado(v2) == "pendente"


def test_unresolved_target_is_an_exception_and_changes_nothing(c: C) -> None:
    with pytest.raises(VersaoNaoResolvida):
        registar_resposta(c.conn, proposta_id=c.pid, resposta=resp(in_reply_to="<desconhecido>"), autor=c.ana)
    assert c.estado(c.v1) == "pendente"


def test_manual_note_names_the_version_explicitly(c: C) -> None:
    registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana,
                      resposta=RespostaCliente(TipoResposta.APROVACAO, "telefonema 12/5", versao_id=c.v1))
    assert c.estado(c.v1) == "aprovada"


def test_c02_approve_but_change_creates_next_version(c: C) -> None:
    r = registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana,
                          resposta=resp(TipoResposta.APROVACAO, com_alteracoes=True))
    assert c.estado(c.v1) == "nao_aprovada" and r.nova_versao_id
    assert c.estado(r.nova_versao_id) == "rascunho"
    assert estado_proposta_db(c.conn, c.pid) == EstadoProposta.EM_PREPARACAO


def test_c03_partial_approval_is_never_an_approval(c: C) -> None:
    r = registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana,
                          resposta=resp(TipoResposta.ALTERACAO, evidencia="avancem só com as camisolas"))
    assert c.estado(c.v1) == "nao_aprovada" and r.nova_versao_id
    assert c.conn.execute("SELECT count(*) FROM proposta_versao WHERE estado='aprovada'").fetchone() == (0,)


def test_doubt_is_recorded_without_changing_state(c: C) -> None:
    r = registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana,
                          resposta=resp(TipoResposta.DUVIDA, evidencia="o prazo mantém-se?"))
    assert c.estado(c.v1) == "pendente" and r.nova_versao_id is None
    assert c.conn.execute("SELECT count(*) FROM evento WHERE tipo='duvida_registada'").fetchone() == (1,)


def test_contact_without_approval_right_needs_justification(c: C) -> None:
    for email in ("ze@clube.pt", "estranho@outro.pt"):
        with pytest.raises(ValueError, match="justifica"):
            registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana,
                              resposta=resp(remetente_email=email))
    registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana,
                      resposta=resp(remetente_email="ze@clube.pt", justificacao="o Rui confirmou por telefone"))
    assert c.estado(c.v1) == "aprovada"
    ev = c.conn.execute("SELECT dados FROM evento WHERE tipo='resposta_registada'").fetchone()
    assert ev and ev[0]["justificacao"] == "o Rui confirmou por telefone"


def test_evidence_required_and_only_the_owner_registers(c: C) -> None:
    with pytest.raises(ValueError):
        registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana, resposta=resp(evidencia=" "))
    outra = novo_utilizador(c.conn, Papel.COMERCIAL)
    with pytest.raises(Recusado):
        registar_resposta(c.conn, proposta_id=c.pid, autor=outra, resposta=resp())
    with pytest.raises(Recusado):
        registar_resposta(c.conn, proposta_id=c.pid, autor=outra, resposta=resp(TipoResposta.DUVIDA))


def test_decision_shows_diff_against_previous_version(c: C) -> None:
    assert diff_para_decisao(c.conn, c.v1) is None            # v1: nada com que comparar
    registar_resposta(c.conn, proposta_id=c.pid, autor=c.ana, resposta=resp(TipoResposta.ALTERACAO))
    v2 = c.conn.execute("SELECT id FROM proposta_versao WHERE n=2").fetchone()
    assert v2
    c.conn.execute("UPDATE proposta_linha SET qtd=12 WHERE versao_id=%s", (v2[0],))
    d = diff_para_decisao(c.conn, int(v2[0]))
    assert d is not None and not d.vazio
