"""PE-127: segredos fora do código e do Git.

Os segredos chegam por variável de ambiente ou, de preferência, por ficheiro montado pelo cofre
(`NOME_FILE=/run/secrets/nome`, o padrão dos Docker/Kubernetes secrets). Nunca se registam em log.
A rotação sem downtime faz-se com `NOME` (atual) e `NOME_ANTERIOR`: assina-se com o atual e
aceita-se o anterior até os artefactos assinados expirarem.

O cofre em si (Azure Key Vault na UE ou outro) fica fora do código: este módulo só lê o que o
cofre montou. A chave que assina os comandos para o Sage (D20) nunca passa por aqui: ver
`AssinadorComandos`.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

MIN_BYTES = 32
# valores de desenvolvimento conhecidos: recusados em produção
CONHECIDOS_DE_DEV = frozenset({"dev-" + "x" * 40, "lacatoni_dev", "changeme", "password"})


class SegredoEmFalta(RuntimeError):
    """O nome entra na mensagem, nunca o valor."""


def _ler(nome: str, env: Mapping[str, str]) -> str | None:
    ficheiro = env.get(f"{nome}_FILE")
    if ficheiro:
        try:
            return Path(ficheiro).read_text(encoding="utf-8-sig").strip() or None   # o Windows pode gravar com BOM
        except OSError as e:
            raise SegredoEmFalta(f"{nome}: ficheiro {ficheiro} ilegível") from e
    valor = env.get(nome)
    return valor.strip() if valor and valor.strip() else None


AMBIENTES_SEM_PRODUCAO = frozenset({"dev", "test"})


def em_producao(env: Mapping[str, str] | None = None) -> bool:
    """Falha fechado: só `dev` e `test` explícitos dispensam as regras de produção (um valor em falta,
    com erro de escrita ou desconhecido conta como produção)."""
    valor = (env if env is not None else os.environ).get("LACATONI_ENV", "").strip().lower()
    return valor not in AMBIENTES_SEM_PRODUCAO


def ler_segredo(nome: str, env: Mapping[str, str] | None = None) -> str | None:
    """Valor de `nome` (ou do ficheiro `NOME_FILE`), sem validar a força. None se não existir."""
    return _ler(nome, env if env is not None else os.environ)


def obter_segredo(nome: str, *, env: Mapping[str, str] | None = None, padrao_dev: str | None = None,
                  min_bytes: int = MIN_BYTES) -> str:
    """O segredo `nome`. Em produção é obrigatório, longo e não pode ser um valor de desenvolvimento."""
    e = env if env is not None else os.environ
    valor = _ler(nome, e)
    if em_producao(e):
        if valor is None:
            raise SegredoEmFalta(f"{nome} não está definido (obrigatório em produção)")
        if valor in CONHECIDOS_DE_DEV or len(valor.encode()) < min_bytes:
            raise SegredoEmFalta(f"{nome} é fraco ou de desenvolvimento (mín. {min_bytes} bytes)")
        return valor
    if valor is not None:
        return valor
    if padrao_dev is None:
        raise SegredoEmFalta(f"{nome} não está definido")
    return padrao_dev


def segredos_para_verificar(nome: str, *, env: Mapping[str, str] | None = None,
                            padrao_dev: str | None = None) -> tuple[str, tuple[str, ...]]:
    """(atual, anteriores) para rotação sem downtime."""
    e = env if env is not None else os.environ
    atual = obter_segredo(nome, env=e, padrao_dev=padrao_dev)
    anterior = _ler(f"{nome}_ANTERIOR", e)
    if anterior and anterior != atual:
        if em_producao(e) and len(anterior.encode()) < MIN_BYTES:
            raise SegredoEmFalta(f"{nome}_ANTERIOR é fraco (mín. {MIN_BYTES} bytes)")
        return atual, (anterior,)
    return atual, ()


def _problemas_do_entra(e: Mapping[str, str]) -> list[str]:
    """O login Microsoft configura-se todo ou nada, e o regresso é sempre por https."""
    nomes = ("LACATONI_ENTRA_TENANT", "LACATONI_ENTRA_CLIENT_ID", "LACATONI_ENTRA_REDIRECT_URI")
    try:
        valores = [e.get(n, "").strip() for n in nomes] + [_ler("LACATONI_ENTRA_CLIENT_SECRET", e) or ""]
    except SegredoEmFalta as exc:
        return [str(exc)]
    if not any(valores):
        return []
    if not all(valores):
        return ["configuração do Entra incompleta: tenant, client id, client secret e redirect URI"]
    if not valores[2].startswith("https://"):
        return ["LACATONI_ENTRA_REDIRECT_URI tem de ser https"]
    return []


def problemas_de_configuracao(env: Mapping[str, str] | None = None) -> list[str]:
    """Verificações de arranque em produção. Vazio = configuração aceitável."""
    e = env if env is not None else os.environ
    if not em_producao(e):
        return []
    out: list[str] = []
    if e.get("LACATONI_DEV_LOGIN") == "1":
        out.append("LACATONI_DEV_LOGIN=1 não é permitido em produção (login sem autenticação)")
    try:
        url = _ler("LACATONI_DATABASE_URL", e)
    except SegredoEmFalta as exc:
        out.append(str(exc))
    else:
        if url is None:
            out.append("LACATONI_DATABASE_URL não definida")
        elif "lacatoni_dev" in url:
            out.append("a base de dados usa a palavra-passe de desenvolvimento")
    try:
        obter_segredo("LACATONI_STORAGE_SECRET", env=e)
        segredos_para_verificar("LACATONI_STORAGE_SECRET", env=e)
    except SegredoEmFalta as exc:
        out.append(str(exc))
    out += _problemas_do_entra(e)
    if e.get("LACATONI_SAGE_VERIFICADO") == "1":
        out.append("LACATONI_SAGE_VERIFICADO=1 assume o Sage verificado: só serve em desenvolvimento")
    return out


class AssinadorIndisponivel(RuntimeError):
    pass


class AssinadorComandos(Protocol):
    """Quem assina os comandos para a Bridge (D20). A chave vive no cofre/KMS, nunca na app: a app
    só pede a assinatura de `payload_hash` ligado a proposta, versão e `nonce`. Assina-se o número da
    proposta, e não ids internos, porque é o que a Bridge vê e pode verificar."""

    def assinar(self, *, proposta_numero: str, versao_n: int, payload_hash: str, nonce: str) -> str: ...


class SemAssinador:
    """Por omissão a app não consegue assinar: falha de forma explícita em vez de usar uma chave local."""

    def assinar(self, *, proposta_numero: str, versao_n: int, payload_hash: str, nonce: str) -> str:
        raise AssinadorIndisponivel("não há KMS configurado para assinar os comandos do Sage")


def assinador_do_ambiente() -> AssinadorComandos:
    """Ainda não há KMS escolhido: liga-se aqui quando houver."""
    return SemAssinador()
