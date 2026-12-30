"""Q13: adaptador do Gemini (Google), pela API REST e só com a biblioteca padrão.

Plano gratuito, por decisão do utilizador (2026-12-30): só emails inventados. Por isso a app recusa este adaptador
em produção e nada o liga ao worker. Os limites por minuto respeitam-se antes de pedir; acabada a quota do dia,
não se volta a chamar até à meia-noite do Pacífico, que é quando a Google a repõe."""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from lacatoni_ops.platform.segredos import em_producao, ler_segredo

from .custos import estimar_tokens
from .porta import (
    ErroDoFornecedor,
    FornecedorIndisponivel,
    PedidoInterpretacao,
    QuotaDiariaEsgotada,
    RespostaFornecedor,
)

BASE = "https://generativelanguage.googleapis.com"
MODELO_OMISSAO = "gemini-3.5-flash-lite"
_PACIFICO = ZoneInfo("America/Los_Angeles")
_TRANSITORIOS = frozenset({408, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class PlanoGemini:
    pedidos_minuto: int
    tokens_minuto: int
    pedidos_dia: int


# Limites da conta no plano gratuito (ditos pelo utilizador, 2026-12-30). Os 5 por minuto do 3.8 são prudência.
PLANOS = {MODELO_OMISSAO: PlanoGemini(15, 250_000, 500), "gemini-3.8-flash": PlanoGemini(5, 250_000, 20)}
# A Google recusa esquemas com muitos limites; `ler_sugestao` verifica-os na resposta.
_FORA_DO_ESQUEMA = frozenset({"$defs", "title", "default", "minLength", "maxLength", "maxItems", "minimum", "maximum"})
_PENSAR = {MODELO_OMISSAO: "minimal"}           # os outros modelos não têm "minimal"


class Quota(Protocol):
    """Quem conta os pedidos: `QuotaGemini` (num processo, para a gravação offline) ou `QuotaPartilhada` (no Postgres)."""

    def pedir(self, tokens: int) -> None: ...

    def acabou(self) -> None: ...


class QuotaGemini:
    """Conta os pedidos de um modelo. Com `ficheiro`, a conta do dia sobrevive entre execuções."""

    def __init__(self, plano: PlanoGemini, *, modelo: str = "", ficheiro: Path | None = None,
                 agora: Callable[[], float] = time.time, dormir: Callable[[float], None] = time.sleep) -> None:
        self.plano, self._modelo, self._ficheiro = plano, modelo, ficheiro
        self._agora, self._dormir = agora, dormir
        self._trinco = threading.Lock()
        self._minuto: deque[tuple[float, int]] = deque()
        self._dia, self._pedidos = "", 0

    def _hoje(self) -> str:
        return datetime.fromtimestamp(self._agora(), _PACIFICO).date().isoformat()

    def _guardadas(self) -> dict[str, Any]:
        if self._ficheiro is None or not self._ficheiro.exists():
            return {}
        return dict(json.loads(self._ficheiro.read_text(encoding="utf-8")))

    def _ler_dia(self) -> None:
        if self._dia != self._hoje():
            self._dia = self._hoje()
            guardado = self._guardadas().get(self._modelo, {})
            self._pedidos = int(guardado.get("pedidos", 0)) if guardado.get("dia") == self._dia else 0

    def _gravar_dia(self) -> None:
        if self._ficheiro is not None:
            self._ficheiro.parent.mkdir(parents=True, exist_ok=True)
            novo = {**self._guardadas(), self._modelo: {"dia": self._dia, "pedidos": self._pedidos}}
            self._ficheiro.write_text(json.dumps(novo, indent=1), encoding="utf-8")

    def pedir(self, tokens: int) -> None:
        """Espera pela vez. O trinco fica preso durante a espera: os outros pedidos também têm de esperar."""
        with self._trinco:
            self._ler_dia()
            if self._pedidos >= self.plano.pedidos_dia:
                raise QuotaDiariaEsgotada("a quota diária do modelo acabou")
            while True:
                agora = self._agora()
                while self._minuto and agora - self._minuto[0][0] >= 60:
                    self._minuto.popleft()
                cheio = (len(self._minuto) >= self.plano.pedidos_minuto
                         or sum(t for _, t in self._minuto) + tokens > self.plano.tokens_minuto)
                if not self._minuto or not cheio:
                    break
                self._dormir(60 - (agora - self._minuto[0][0]) + 0.1)
            self._ler_dia()                              # a espera pode ter passado a meia-noite
            self._minuto.append((self._agora(), tokens))
            self._pedidos += 1
            self._gravar_dia()

    def acabou(self) -> None:
        """A Google diz que a quota do dia acabou, qualquer que seja a nossa conta."""
        with self._trinco:
            self._ler_dia()
            self._pedidos = max(self._pedidos, self.plano.pedidos_dia)
            self._gravar_dia()


def _sem_refs(no: Any, defs: Mapping[str, Any]) -> Any:
    """O esquema numa só peça, sem `$ref` nem os limites."""
    if isinstance(no, list):
        return [_sem_refs(x, defs) for x in no]
    if not isinstance(no, dict):
        return no
    if ref := no.get("$ref"):
        return _sem_refs(defs[str(ref).rsplit("/", 1)[-1]], defs)
    return {k: ({n: _sem_refs(p, defs) for n, p in v.items()} if k == "properties" else _sem_refs(v, defs))
            for k, v in no.items() if k not in _FORA_DO_ESQUEMA}


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:     # levaria a chave para outro endereço
        return None


def _erro(estado: int, corpo: bytes) -> tuple[str, bool, float]:
    """(estado da Google, é a quota do dia?, segundos a esperar). A mensagem dela não se usa: pode trazer dados."""
    try:
        erro = json.loads(corpo)["error"]
        detalhes = [d for d in erro.get("details", []) if isinstance(d, dict)]
        nome = re.sub(r"[^A-Z_]", "", str(erro.get("status", "")))
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", False, 0.0
    do_dia = estado == 429 and any("PerDay" in str(v.get("quotaId", "")) for d in detalhes for v in d.get("violations", []))
    esperas = [re.fullmatch(r"(\d+(?:\.\d+)?)s", str(d.get("retryDelay", ""))) for d in detalhes]
    return nome, do_dia, max((float(m.group(1)) for m in esperas if m), default=0.0)


class InterpretadorGemini:
    def __init__(self, chave: str, modelo: str = MODELO_OMISSAO, *, quota: Quota, base: str = BASE,
                 tempo_limite: float = 60) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", modelo):
            raise ValueError("nome de modelo inválido")
        self.modelo, self._chave, self._quota, self._tempo_limite = modelo, chave, quota, tempo_limite
        self._url = f"{base}/v1beta/models/{modelo}:generateContent"
        self._abrir = urllib.request.build_opener(_SemRedirecionar).open

    def interpretar(self, pedido: PedidoInterpretacao) -> RespostaFornecedor:
        self._quota.pedir(estimar_tokens(pedido.instrucao + pedido.dados + pedido.esquema))
        esquema = json.loads(pedido.esquema)
        corpo = {
            "systemInstruction": {"parts": [{"text": pedido.instrucao}]},
            "contents": [{"role": "user", "parts": [{"text": pedido.dados}]}],
            "generationConfig": {"responseMimeType": "application/json",
                                 "responseJsonSchema": _sem_refs(esquema, esquema.get("$defs", {})),
                                 "maxOutputTokens": pedido.max_tokens_saida,
                                 "thinkingConfig": {"thinkingLevel": _PENSAR.get(self.modelo, "low")}}}
        http_pedido = urllib.request.Request(  # noqa: S310 - o endereço é fixo
            self._url, data=json.dumps(corpo).encode(), method="POST",
            headers={"x-goog-api-key": self._chave, "Content-Type": "application/json"})
        try:
            with self._abrir(http_pedido, timeout=self._tempo_limite) as r:
                return self._ler(json.loads(r.read()))
        except urllib.error.HTTPError as e:
            raise self._traduzir(e.code, e.read()) from None
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise FornecedorIndisponivel(f"sem resposta útil do Gemini ({type(e).__name__})") from None

    def _traduzir(self, estado: int, corpo: bytes) -> Exception:
        nome, do_dia, esperar = _erro(estado, corpo)
        if do_dia:
            self._quota.acabou()
            return QuotaDiariaEsgotada("a quota diária do modelo acabou")
        texto = f"Gemini: {estado} {nome}".strip()
        return FornecedorIndisponivel(texto, esperar_s=esperar) if estado in _TRANSITORIOS else ErroDoFornecedor(texto)

    @staticmethod
    def _ler(r: Any) -> RespostaFornecedor:
        if not isinstance(r, dict):
            raise ValueError("resposta inesperada")
        candidato = (r.get("candidates") or [{}])[0]
        partes = (candidato.get("content") or {}).get("parts") or []
        texto = "".join(str(p.get("text", "")) for p in partes if not p.get("thought"))   # vazio = bloqueada
        uso = r.get("usageMetadata") or {}
        return RespostaFornecedor(texto, int(uso.get("promptTokenCount", 0)),
                                  int(uso.get("candidatesTokenCount", 0)) + int(uso.get("thoughtsTokenCount", 0)))


def gemini_do_ambiente(env: Mapping[str, str] | None = None, *, modelo: str | None = None,
                       ficheiro_quota: Path | None = None, url_quota: str | None = None) -> InterpretadorGemini:
    """Com `url_quota` (a base de dados), a quota é partilhada por todos os processos (PE-603); sem ela, conta-se neste
    processo e, com `ficheiro_quota`, num ficheiro (a gravação offline, `interpretacao.gravar`)."""
    e = env if env is not None else os.environ
    if em_producao(e):
        raise ValueError("o plano gratuito do Gemini não serve para produção: a Google pode usar o que lhe é enviado")
    chave = ler_segredo("LACATONI_LLM_API_KEY", e)
    if not chave:
        raise ValueError("falta LACATONI_LLM_API_KEY_FILE (o ficheiro com a chave)")
    nome = modelo or e.get("LACATONI_LLM_MODELO") or MODELO_OMISSAO
    if nome not in PLANOS:
        raise ValueError(f"modelo sem limites conhecidos: {nome}. Conhecidos: {', '.join(PLANOS)}")
    from .quota import QuotaPartilhada  # aqui: o módulo da quota importa o plano deste

    quota: Quota = (QuotaPartilhada(PLANOS[nome], modelo=nome, url=url_quota) if url_quota
                    else QuotaGemini(PLANOS[nome], modelo=nome, ficheiro=ficheiro_quota))
    return InterpretadorGemini(chave, nome, quota=quota)
