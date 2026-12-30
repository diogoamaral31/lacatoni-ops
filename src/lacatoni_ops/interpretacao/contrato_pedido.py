"""PE-605: o que o LLM pode devolver sobre um email que pode ser um pedido novo (ADR-0007). Lista fechada: diz se é um
pedido e copia as linhas com as palavras do cliente. Nunca preços, SKUs, clientes, IDs, estados, envios nem aprovações:
isso resolve-se de forma determinística do lado de cá (`agente`). Campos a mais são descartados e listados."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ClassePedido = Literal["pedido", "nao_pedido", "incerto"]
Cor = Annotated[str, Field(min_length=1, max_length=30)]


class QuantidadeTamanho(BaseModel):
    model_config = ConfigDict(extra="ignore")
    tamanho: str = Field(min_length=1, max_length=8)
    quantidade: int = Field(ge=1, le=100_000)


class LinhaPedido(BaseModel):
    model_config = ConfigDict(extra="ignore")
    descricao: str = Field(default="", max_length=200)          # o artigo, como o cliente o descreve
    molde: str = Field(default="", max_length=60)
    malha: str = Field(default="", max_length=60)
    personalizacao: str = Field(default="", max_length=200)
    cores: list[Cor] = Field(default_factory=list, max_length=4)
    tamanhos: list[QuantidadeTamanho] = Field(default_factory=list, max_length=20)


class ExtracaoPedido(BaseModel):
    model_config = ConfigDict(extra="ignore")
    classe: ClassePedido
    confianca: float = Field(ge=0, le=1, allow_inf_nan=False)
    linhas: list[LinhaPedido] = Field(default_factory=list, max_length=50)
    prazo_texto: str = Field(default="", max_length=60)          # como o cliente o escreveu; a data calcula-se cá
    notas_design: str = Field(default="", max_length=1500)


def esquema_pedido() -> dict[str, Any]:
    return ExtracaoPedido.model_json_schema()


def ler_extracao(bruto: object) -> tuple[ExtracaoPedido, list[str]]:
    """(extração, campos descartados). Levanta ValueError se não cumprir o contrato."""
    if not isinstance(bruto, dict):
        raise ValueError("a saída não é um objeto JSON")
    ignorados = {str(k) for k in bruto if k not in ExtracaoPedido.model_fields}
    linhas = bruto.get("linhas")
    for linha in linhas if isinstance(linhas, list) else []:
        if not isinstance(linha, dict):
            continue
        ignorados |= {f"linhas.{k}" for k in linha if k not in LinhaPedido.model_fields}
        tamanhos = linha.get("tamanhos")
        for t in tamanhos if isinstance(tamanhos, list) else []:
            if isinstance(t, dict):
                ignorados |= {f"linhas.tamanhos.{k}" for k in t if k not in QuantidadeTamanho.model_fields}
    return ExtracaoPedido.model_validate(bruto), sorted(ignorados)
