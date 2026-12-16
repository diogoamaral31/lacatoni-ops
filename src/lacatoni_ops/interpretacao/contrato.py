"""O que o interpretador pode devolver (lista fechada, arquitetura 5.F). Tudo o que não está aqui é
descartado: nunca IDs de proposta, preços, estados, comandos Sage, envios, SKUs nem "pode aprovar"."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Intent(StrEnum):
    APROVACAO = "aprovacao"
    ALTERACAO = "alteracao"
    DUVIDA = "duvida"
    PEDIDO_NOVO = "pedido_novo"
    OUTRO = "outro"


TipoOperacao = Literal["acrescentar", "remover", "alterar_quantidade", "alterar_tamanho", "alterar_cor"]


class OperacaoSugerida(BaseModel):
    model_config = ConfigDict(extra="ignore")
    tipo: TipoOperacao
    linha_key: str | None = Field(default=None, max_length=64)
    tamanho: str | None = Field(default=None, max_length=8)
    cor: str | None = Field(default=None, max_length=8)
    quantidade: float | None = Field(default=None, allow_inf_nan=False)    # inteiro: verifica-se por operação


class PersonalizacaoSugerida(BaseModel):
    model_config = ConfigDict(extra="ignore")
    linha_key: str = Field(max_length=64)
    codigo: str = Field(max_length=8)
    valor: str = Field(min_length=1, max_length=60)


class Sugestao(BaseModel):
    model_config = ConfigDict(extra="ignore")
    intent: Intent
    confianca: float = Field(ge=0, le=1, allow_inf_nan=False)
    operacoes: list[OperacaoSugerida] = Field(default_factory=list, max_length=200)
    personalizacoes: list[PersonalizacaoSugerida] = Field(default_factory=list, max_length=1000)
    rascunho_resposta: str = Field(default="", max_length=4000)
    total_declarado: int | None = Field(default=None, ge=0, le=1_000_000)


def esquema() -> dict[str, Any]:
    return Sugestao.model_json_schema()


def ler_sugestao(bruto: object) -> tuple[Sugestao, list[str]]:
    """(sugestão, campos descartados). Levanta ValueError se não cumprir o contrato."""
    if not isinstance(bruto, dict):
        raise ValueError("a saída não é um objeto JSON")
    ignorados = {str(k) for k in bruto if k not in Sugestao.model_fields}
    for chave, modelo in (("operacoes", OperacaoSugerida), ("personalizacoes", PersonalizacaoSugerida)):
        itens = bruto.get(chave)
        for item in itens if isinstance(itens, list) else []:
            if isinstance(item, dict):
                ignorados |= {f"{chave}.{k}" for k in item if k not in modelo.model_fields}
    return Sugestao.model_validate(bruto), sorted(ignorados)
