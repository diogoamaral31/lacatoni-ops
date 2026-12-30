"""PE-615: emails de encomenda inventados, para testar o fluxo do agente sem clientes reais (Q13).

- `injetar_simulados` põe-nos numa caixa sintética, pela ingestão a sério. Recusado em produção.
- `InterpretadorSimulado` responde com a extração esperada de cada email, sem LLM nem quota. Reconhece o email pelas
  palavras que chegam (o pseudonimizador esconde nomes e algumas palavras com maiúscula, por isso não serve o assunto
  exato). Serve para ver o fluxo no ecrã e para os testes. Um email que não conhece fica `incerto`.
- Cada email traz `decisoes`: o que a resolução determinística deve concluir em cada linha (teste do fluxo)."""
from __future__ import annotations

import json
import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import psycopg

from lacatoni_ops import ingestao as ing
from lacatoni_ops.interpretacao import PedidoInterpretacao
from lacatoni_ops.platform.segredos import em_producao
from lacatoni_ops.platform.storage import ArmazemObjetos

CAIXA_SIMULADOS = "simulados@lacatoni.local"
FICHEIRO = Path(__file__).with_name("simulados.json")
SEMELHANCA_MIN = 0.8                 # parte das palavras do email simulado que tem de chegar ao intérprete
_PALAVRA = re.compile(r"\w+")


@lru_cache(maxsize=1)
def casos() -> tuple[dict[str, Any], ...]:
    return tuple(json.loads(FICHEIRO.read_text(encoding="utf-8")))


def _palavras(texto: str) -> set[str]:
    return set(_PALAVRA.findall(texto.lower()))


class InterpretadorSimulado:
    modelo = "simulado-1"

    def interpretar(self, pedido: PedidoInterpretacao) -> str:
        chegou = _palavras(json.loads(pedido.dados.split("\n", 1)[1]).get("mensagem", ""))

        def semelhanca(caso: dict[str, Any]) -> float:
            palavras = _palavras(f"{caso['assunto']} {caso['corpo']}")
            return len(palavras & chegou) / len(palavras)

        melhor = max(casos(), key=semelhanca)
        if semelhanca(melhor) >= SEMELHANCA_MIN:
            return json.dumps(melhor["esperado"], ensure_ascii=False)
        return json.dumps({"classe": "incerto", "confianca": 0.0})


def injetar_simulados(conn: psycopg.Connection, armazem: ArmazemObjetos, *, caixa: str = CAIXA_SIMULADOS,
                      ids: list[str] | None = None) -> int:
    """Entrega os emails simulados (todos, ou os `ids`) numa caixa sintética e ingere-os. Cada chamada gera Message-IDs
    novos: pode correr-se várias vezes."""
    if em_producao():
        raise PermissionError("os emails simulados só existem em desenvolvimento e testes")
    row = conn.execute("SELECT id, sintetica FROM caixa_email WHERE endereco = %s", (caixa,)).fetchone()
    if row is None:
        caixa_id = ing.adicionar_caixa(conn, endereco=caixa, tipo="PARTILHADA", sintetica=True)
    elif not row[1]:
        raise ValueError(f"{caixa} é uma caixa real: os simulados só entram em caixas sintéticas")
    else:
        caixa_id = int(row[0])
    # cada chamada é uma fonte nova, que recomeça do zero: o cursor guardado da última vez saltaria tudo
    conn.execute("UPDATE caixa_pasta SET delta_cursor = NULL WHERE caixa_id = %s", (caixa_id,))
    fonte = ing.FonteFalsa()
    escolhidos = [c for c in casos() if ids is None or c["id"] in ids]
    for c in escolhidos:
        mid = f"<sim-{c['id']}-{uuid.uuid4().hex[:8]}@simulados.lacatoni.local>"
        fonte.entregar(caixa, "INBOX", ing.email_falso(mid=mid, de=c["de"], para=caixa, assunto=c["assunto"],
                                                        corpo=c["corpo"]))
    ing.ingerir_caixa(conn, caixa_id, fonte=fonte, armazem=armazem)
    return len(escolhidos)
