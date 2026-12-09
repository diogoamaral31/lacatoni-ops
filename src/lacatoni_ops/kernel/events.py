"""Eventos de domínio partilhados (arquitetura 4). Vivem no kernel para que `sage` e `catalogo`
os consumam sem dependerem de `comercial` (o grafo entre módulos é acíclico)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VersaoAprovada:
    proposta_id: int
    versao_id: int


@dataclass(frozen=True)
class AlteracaoPosAprovacao:
    proposta_id: int
    versao_id: int


@dataclass(frozen=True)
class SkusValidados:
    proposta_id: int
    versao_id: int


@dataclass(frozen=True)
class EncomendaRegistada:
    proposta_id: int
    versao_id: int
