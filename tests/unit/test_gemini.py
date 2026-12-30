"""Q13: o adaptador do Gemini, contra um servidor HTTP local que responde como a API da Google. Sem rede e sem chave."""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from lacatoni_ops.interpretacao import (
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorFalso,
    InterpretadorGemini,
    InterpretadorMensagens,
    PedidoInterpretacao,
    PlanoGemini,
    QuotaDiariaEsgotada,
    QuotaGemini,
    RespostaFornecedor,
    esquema,
    gemini_do_ambiente,
    ler_sugestao,
)
from lacatoni_ops.interpretacao.custos import estimar_tokens

CHAVE = "AQ.chave-inventada"
DUVIDA = json.dumps({"intent": "duvida", "confianca": 0.8})
PEDIDO = PedidoInterpretacao("instrução", "DADOS: {}", json.dumps(esquema()), "v1", max_tokens_saida=321)


def certa(texto: str = DUVIDA) -> tuple[int, dict[str, Any]]:
    return 200, {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
        {"text": "a pensar", "thought": True}, {"text": texto}]}}],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 7}}


def limite(quota: str, espera: str | None = "34s") -> tuple[int, dict[str, Any]]:
    detalhes: list[dict[str, Any]] = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]}]
    if espera:
        detalhes.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": espera})
    return 429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": f"chave {CHAVE}", "details": detalhes}}


POR_MINUTO = limite("GenerateRequestsPerMinutePerProjectPerModel-FreeTier")
POR_DIA = limite("GenerateRequestsPerDayPerProjectPerModel-FreeTier")


class Google:
    def __init__(self) -> None:
        self.respostas: list[tuple[int, Any]] = [certa()]
        self.pedidos: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.url = ""


@pytest.fixture
def google() -> Iterator[Google]:
    g = Google()

    class Pedido(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            estado, resposta = g.respostas[min(len(g.pedidos), len(g.respostas) - 1)]
            g.pedidos.append((self.path, {k.lower(): v for k, v in self.headers.items()}, corpo))
            dados = resposta.encode() if isinstance(resposta, str) else json.dumps(resposta).encode()
            self.send_response(estado)
            if estado == 302:
                self.send_header("Location", f"{g.url}/outro")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def do_GET(self) -> None:
            g.pedidos.append(("GET " + self.path, {k.lower(): v for k, v in self.headers.items()}, {}))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    servidor = HTTPServer(("127.0.0.1", 0), Pedido)
    g.url = f"http://127.0.0.1:{servidor.server_port}"
    fio = threading.Thread(target=servidor.serve_forever, daemon=True)
    fio.start()
    yield g
    servidor.shutdown()
    servidor.server_close()


class Relogio:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 30, 12, 0, tzinfo=UTC).timestamp()
        self.esperas: list[float] = []

    def agora(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.esperas.append(s)
        self.t += s


def quota(plano: PlanoGemini | None = None, relogio: Relogio | None = None, ficheiro: Path | None = None) -> QuotaGemini:
    r = relogio or Relogio()
    return QuotaGemini(plano or PlanoGemini(1000, 10_000_000, 1000), ficheiro=ficheiro, agora=r.agora, dormir=r.dormir)


def gemini(g: Google, q: QuotaGemini | None = None) -> InterpretadorGemini:
    return InterpretadorGemini(CHAVE, "gemini-3.5-flash-lite", quota=q or quota(), base=g.url)


def test_both_adapters_honour_the_same_contract(google: Google) -> None:
    """PE-307: o real e o falso são intermutáveis."""
    adaptadores: list[InterpretadorMensagens] = [gemini(google), InterpretadorFalso(RespostaFornecedor(DUVIDA, 100, 27))]
    for a in adaptadores:
        r = a.interpretar(PEDIDO)
        assert a.modelo and isinstance(r, RespostaFornecedor)
        assert ler_sugestao(json.loads(r.texto))[0].intent == "duvida"
        assert (r.tokens_entrada, r.tokens_saida) == (100, 27)          # pensar também conta como saída


def test_the_request_keeps_the_key_in_the_header_and_the_instructions_apart(google: Google) -> None:
    gemini(google).interpretar(PEDIDO)
    caminho, cabecalhos, corpo = google.pedidos[0]
    assert caminho == "/v1beta/models/gemini-3.5-flash-lite:generateContent"
    assert cabecalhos["x-goog-api-key"] == CHAVE
    assert corpo["systemInstruction"]["parts"] == [{"text": "instrução"}]
    assert corpo["contents"] == [{"role": "user", "parts": [{"text": "DADOS: {}"}]}]
    cfg = corpo["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and cfg["maxOutputTokens"] == 321
    assert cfg["thinkingConfig"] == {"thinkingLevel": "minimal"}
    enviado = json.dumps(cfg["responseJsonSchema"])
    for recusado in ("$ref", "$defs", "maxItems", "minimum", "maximum", "maxLength"):     # a Google responde 400: "too many states"
        assert f'"{recusado}"' not in enviado
    assert cfg["responseJsonSchema"]["properties"]["intent"]["enum"][0] == "aprovacao"


def test_a_minute_limit_is_transient_and_says_how_long_to_wait(google: Google) -> None:
    google.respostas = [POR_MINUTO]
    with pytest.raises(FornecedorIndisponivel) as e:
        gemini(google).interpretar(PEDIDO)
    assert e.value.esperar_s == 34


def test_the_daily_limit_stops_the_calls_until_the_next_day_in_california(google: Google) -> None:
    google.respostas = [POR_DIA, certa()]
    r = Relogio()
    a = gemini(google, quota(relogio=r))
    for _ in range(3):
        with pytest.raises(QuotaDiariaEsgotada):
            a.interpretar(PEDIDO)
    assert len(google.pedidos) == 1                                     # não insiste
    r.t = datetime(2026, 12, 31, 7, 59, tzinfo=UTC).timestamp()         # 23:59 no Pacífico
    with pytest.raises(QuotaDiariaEsgotada):
        a.interpretar(PEDIDO)
    r.t = datetime(2026, 12, 31, 8, 1, tzinfo=UTC).timestamp()
    a.interpretar(PEDIDO)
    assert len(google.pedidos) == 2


def test_our_own_count_stops_before_the_provider_does_and_survives_a_restart(google: Google, tmp_path: Path) -> None:
    plano, ficheiro = PlanoGemini(1000, 10_000_000, 2), tmp_path / "quota.json"
    for _ in range(2):
        gemini(google, quota(plano, ficheiro=ficheiro)).interpretar(PEDIDO)
    with pytest.raises(QuotaDiariaEsgotada):
        gemini(google, quota(plano, ficheiro=ficheiro)).interpretar(PEDIDO)
    assert len(google.pedidos) == 2


def test_waits_before_going_over_the_requests_or_tokens_per_minute(google: Google) -> None:
    r = Relogio()
    a = gemini(google, quota(PlanoGemini(2, 10_000_000, 100), r))
    for _ in range(3):
        a.interpretar(PEDIDO)
    assert 59 <= sum(r.esperas) <= 62
    r = Relogio()
    um = estimar_tokens(PEDIDO.instrucao + PEDIDO.dados + PEDIDO.esquema)
    a = gemini(google, quota(PlanoGemini(100, um * 3 // 2, 100), r))    # dois pedidos já não cabem num minuto
    a.interpretar(PEDIDO)
    a.interpretar(PEDIDO)
    assert 59 <= sum(r.esperas) <= 62


@pytest.mark.parametrize("estado", [400, 401, 403, 404])
def test_a_refused_request_is_definitive_and_never_shows_the_key(google: Google, estado: int) -> None:
    google.respostas = [(estado, {"error": {"status": "PERMISSION_DENIED", "message": f"a chave {CHAVE} não serve"}})]
    with pytest.raises(ErroDoFornecedor) as e:
        gemini(google).interpretar(PEDIDO)
    assert str(estado) in str(e.value) and "PERMISSION_DENIED" in str(e.value) and CHAVE not in str(e.value)


@pytest.mark.parametrize("resposta", [(500, {}), (503, "<html>"), (408, {}), (200, "isto não é JSON"), (429, "")])
def test_a_failure_on_their_side_is_transient(google: Google, resposta: tuple[int, Any]) -> None:
    google.respostas = [resposta]
    with pytest.raises(FornecedorIndisponivel):
        gemini(google).interpretar(PEDIDO)


def test_without_network_is_transient() -> None:
    a = InterpretadorGemini(CHAVE, "gemini-3.5-flash-lite", quota=quota(), base="http://127.0.0.1:9")
    with pytest.raises(FornecedorIndisponivel):
        a.interpretar(PEDIDO)


def test_a_redirect_never_takes_the_key_elsewhere(google: Google) -> None:
    google.respostas = [(302, "")]
    with pytest.raises(ErroDoFornecedor):
        gemini(google).interpretar(PEDIDO)
    assert len(google.pedidos) == 1


@pytest.mark.parametrize("resposta", [{"promptFeedback": {"blockReason": "SAFETY"}}, {"candidates": [{"finishReason": "SAFETY"}]}])
def test_a_blocked_answer_is_an_empty_text_that_becomes_no_suggestion(google: Google, resposta: dict[str, Any]) -> None:
    google.respostas = [(200, resposta)]
    assert gemini(google).interpretar(PEDIDO).texto == ""


def test_the_free_plan_is_refused_in_production(tmp_path: Path) -> None:
    ficheiro = tmp_path / "chave.txt"
    ficheiro.write_text(CHAVE + "\n", encoding="utf-8-sig")
    env = {"LACATONI_ENV": "dev", "LACATONI_LLM_API_KEY_FILE": str(ficheiro)}
    assert gemini_do_ambiente(env).modelo == "gemini-3.5-flash-lite"
    with pytest.raises(ValueError, match="gratuito"):
        gemini_do_ambiente({**env, "LACATONI_ENV": "prod"})
    with pytest.raises(ValueError, match="LACATONI_LLM_API_KEY"):
        gemini_do_ambiente({"LACATONI_ENV": "dev"})
    with pytest.raises(ValueError, match="modelo"):
        gemini_do_ambiente(env, modelo="../outro")


