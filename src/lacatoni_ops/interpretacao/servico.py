"""PE-307: interpretar uma mensagem contra a versão vigente. A chamada ao fornecedor é feita fora de
qualquer transação; uma falha definitiva deixa "sem sugestão" e não bloqueia o comercial."""
from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

import psycopg

from lacatoni_ops.catalogo import listar_valores
from lacatoni_ops.comercial import Conflito, LinhaSnapshot, carregar_snapshot
from lacatoni_ops.ingestao import LinhaExtraida

from .artigos import verificador_de_artigo
from .contrato import Intent, Sugestao, esquema, ler_sugestao
from .custos import (
    PRECO_OMISSAO,
    Limites,
    OrcamentoEsgotado,
    PrecoModelo,
    acertar,
    estimar_tokens,
    reservar,
)
from .porta import (
    INSTRUCAO,
    VERSAO_PROMPT,
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorMensagens,
    LimitadorConcorrencia,
    PedidoInterpretacao,
    RespostaFornecedor,
)
from .pseudonimos import Pseudonimizador, repor, sem_assinatura
from .validacao import validar
from .veto import vetos_de_aprovacao

LOG = logging.getLogger("lacatoni.interpretacao")
TEXTO_MAX = 20_000
TENTATIVAS = 4
ESPERA_MAX_S = 65.0       # os limites por minuto repõem-se em 60 s
LIMITADOR = LimitadorConcorrencia()


class SugestaoObsoleta(Conflito):
    """A versão-base já não é a vigente (C16): a sugestão tem de ser recalculada."""


@dataclass(frozen=True)
class Interpretacao:
    id: int
    estado: str
    motivo: str
    versao_base_id: int
    sugestao: dict[str, Any] | None = None
    relatorio: dict[str, Any] | None = None


def _vigente(conn: psycopg.Connection, proposta_id: int) -> int:
    row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND desistida_em IS NULL"
                       " ORDER BY n DESC LIMIT 1", (proposta_id,)).fetchone()
    if row is None:
        raise LookupError(f"a proposta {proposta_id} não tem versões")
    return int(row[0])


def montar_pedido(base: Mapping[str, LinhaSnapshot], texto: str, extraidas: Sequence[LinhaExtraida],
                  catalogo: Mapping[str, Mapping[str, str]], nomes_conhecidos: Sequence[str] = ()
                  ) -> tuple[PedidoInterpretacao, Pseudonimizador]:
    """O que sai para o fornecedor, e o mapa para repor os dados pessoais. Só dados desta proposta, sem
    preços (vêm sempre da tabela) nem IDs internos. A avaliação (PE-309) usa esta mesma função."""
    texto = texto[:TEXTO_MAX]
    p = Pseudonimizador([*nomes_conhecidos, *(x.nome for x in extraidas if x.nome),
                         *(z.valor for x in base.values() for z in x.personalizacoes if z.codigo == "NOME")],
                        mantem=[t for valores in catalogo.values() for par in valores.items() for t in par])
    vigentes = [
        {"linha_key": x.linha_key, "cor": x.cor, "tamanho": x.tamanho, "quantidade": x.qtd,
         "personalizacoes": [{"codigo": z.codigo, "valor": p.aplicar(z.valor) if z.codigo == "NOME" else z.valor}
                             for z in x.personalizacoes]}
        for x in base.values()]
    dados = {
        "catalogo": catalogo,           # código -> nome, para traduzir "azul" ou "M"
        "mensagem": p.aplicar(sem_assinatura(texto)),
        "linhas_vigentes": vigentes,
        "linhas_do_anexo": [{**asdict(x), "nome": p.aplicar(x.nome) if x.nome else "",
                             "artigo": p.aplicar(x.artigo)} for x in extraidas],
    }
    return PedidoInterpretacao(INSTRUCAO, "DADOS:\n" + json.dumps(dados, ensure_ascii=False),
                               json.dumps(esquema()), VERSAO_PROMPT), p


def chamar(interpretador: InterpretadorMensagens, pedido: PedidoInterpretacao,
            limitador: LimitadorConcorrencia, dormir: Callable[[float], None]) -> str | RespostaFornecedor:
    for tentativa in range(TENTATIVAS - 1):
        try:
            with limitador:
                return interpretador.interpretar(pedido)
        except FornecedorIndisponivel as e:
            espera = max(2.0 ** tentativa, min(e.esperar_s, ESPERA_MAX_S))
            dormir(espera + random.random() / 2)             # noqa: S311 - jitter, não é criptografia
    with limitador:                                          # última tentativa: a exceção segue
        return interpretador.interpretar(pedido)


def _guardar(conn: psycopg.Connection, *, proposta_id: int, versao: int, ref: str, modelo: str, estado: str,
             motivo: str = "", sugestao: dict[str, Any] | None = None,
             relatorio: dict[str, Any] | None = None, intent_modelo: str | None = None,
             vetos: Sequence[str] = ()) -> Interpretacao:
    row = conn.execute(
        "INSERT INTO interpretacao (proposta_id, versao_base_id, mensagem_ref, modelo, versao_prompt, estado,"
        " motivo, intent, confianca, sugestao, relatorio, intent_modelo, vetos)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (mensagem_ref, versao_base_id, modelo, versao_prompt) DO UPDATE SET estado = EXCLUDED.estado,"
        " motivo = EXCLUDED.motivo, intent = EXCLUDED.intent, confianca = EXCLUDED.confianca,"
        " sugestao = EXCLUDED.sugestao, relatorio = EXCLUDED.relatorio, intent_modelo = EXCLUDED.intent_modelo,"
        " vetos = EXCLUDED.vetos, apagada_em = NULL WHERE interpretacao.estado NOT IN ('aceite', 'rejeitada')"
        " RETURNING id",
        (proposta_id, versao, ref, modelo, VERSAO_PROMPT, estado, motivo,
         sugestao["intent"] if sugestao else None, sugestao["confianca"] if sugestao else None,
         json.dumps(sugestao, ensure_ascii=False) if sugestao else None,
         json.dumps(relatorio, ensure_ascii=False) if relatorio else None, intent_modelo,
         json.dumps(list(vetos), ensure_ascii=False))).fetchone()
    if row is None:             # decidida entretanto: o que a pessoa decidiu não se reescreve
        raise Conflito("a sugestão desta mensagem já foi decidida")
    return Interpretacao(int(row[0]), estado, motivo, versao, sugestao, relatorio)


def ler_resposta(bruto: str, mapa: Mapping[str, str]) -> tuple[Sugestao, list[str]]:
    """A resposta do fornecedor segundo o contrato, com os dados pessoais repostos."""
    sugestao, ignorados = ler_sugestao(json.loads(bruto))
    for p in sugestao.personalizacoes:
        p.valor = repor(p.valor, mapa)
    sugestao.rascunho_resposta = repor(sugestao.rascunho_resposta, mapa)
    return sugestao, ignorados


def interpretar_mensagem(conn: psycopg.Connection, *, proposta_id: int, mensagem_ref: str, texto: str,
                         interpretador: InterpretadorMensagens, linhas_extraidas: Sequence[LinhaExtraida] = (),
                         nomes_conhecidos: Sequence[str] = (), limitador: LimitadorConcorrencia | None = None,
                         dormir: Callable[[float], None] = time.sleep, limites: Limites | None = None,
                         preco: PrecoModelo = PRECO_OMISSAO, finalidade: str = "producao",
                         caixa_id: int | None = None) -> Interpretacao:
    limites = limites or Limites()
    versao = _vigente(conn, proposta_id)
    feita = conn.execute(
        "SELECT id, estado, motivo, sugestao, relatorio, versao_base_id FROM interpretacao WHERE mensagem_ref = %s"
        " AND proposta_id = %s AND (estado IN ('aceite', 'rejeitada') OR (versao_base_id = %s AND modelo = %s"
        " AND versao_prompt = %s AND estado = 'pendente')) ORDER BY (estado = 'pendente'), id DESC LIMIT 1",
        (mensagem_ref, proposta_id, versao, interpretador.modelo, VERSAO_PROMPT)).fetchone()
    if feita:       # a mesma mensagem não paga duas chamadas nem volta depois de decidida; uma falha volta a tentar
        return Interpretacao(int(feita[0]), feita[1], feita[2], int(feita[5]), feita[3], feita[4])
    base = carregar_snapshot(conn, versao)
    texto = texto[:TEXTO_MAX]
    catalogo = {chave: {v["codigo"]: v["nome"] for v in listar_valores(conn, nome) if v["ativo"]}
                for chave, nome in (("cores", "cor"), ("tamanhos", "tamanho"))}
    pedido, pseud = montar_pedido(base, texto, linhas_extraidas, catalogo, nomes_conhecidos)
    comum: dict[str, Any] = {"proposta_id": proposta_id, "versao": versao, "ref": mensagem_ref,
                             "modelo": interpretador.modelo}
    pedido = replace(pedido, max_tokens_saida=limites.tokens_saida_max)
    entrada = estimar_tokens(pedido.instrucao + pedido.dados + pedido.esquema)
    if entrada > limites.tokens_entrada_max:
        return _guardar(conn, **comum, estado="sem_sugestao",
                        motivo="mensagem demasiado grande para o limite de tokens")
    try:                        # reserva o custo antes de chamar: o orçamento nunca é ultrapassado
        uso = reservar(conn, finalidade=finalidade, caixa_id=caixa_id, mensagem_ref=mensagem_ref,
                       modelo=interpretador.modelo, tokens_entrada=entrada, limites=limites, preco=preco)
    except OrcamentoEsgotado as e:
        return _guardar(conn, **comum, estado="sem_sugestao", motivo=str(e))
    try:
        resposta = chamar(interpretador, pedido, limitador or LIMITADOR, dormir)
    except (FornecedorIndisponivel, ErroDoFornecedor) as e:
        acertar(conn, uso, 0, 0, preco)
        LOG.warning("o LLM não respondeu", extra={"motivo": f"{type(e).__name__}: {e}"[:200]})
        return _guardar(conn, **comum, estado="sem_sugestao", motivo=f"fornecedor: {type(e).__name__}")
    if isinstance(resposta, RespostaFornecedor):
        acertar(conn, uso, resposta.tokens_entrada, resposta.tokens_saida, preco)
        bruto = resposta.texto
    else:
        acertar(conn, uso, entrada, estimar_tokens(resposta), preco)
        bruto = resposta
    try:
        sugestao, ignorados = ler_resposta(bruto, pseud.mapa)
    except ValueError:
        return _guardar(conn, **comum, estado="sem_sugestao", motivo="saída inválida do interpretador")
    intent_modelo = sugestao.intent.value
    vetos = (vetos_de_aprovacao(conn, proposta_id, mensagem_ref)
             if sugestao.intent == Intent.APROVACAO else [])
    if vetos:                   # o modelo não decide: uma aprovação vetada lê-se como dúvida (PE-314)
        sugestao.intent = Intent.DUVIDA
    relatorio = validar(sugestao, base, texto_fonte=texto, cores=catalogo["cores"],
                        tamanhos=catalogo["tamanhos"], linhas_extraidas=linhas_extraidas,
                        maximo_historico=max((x.qtd for x in base.values()), default=0),
                        artigo=verificador_de_artigo(conn, base, texto)).como_dict()
    relatorio["campos_descartados"] = ignorados
    estado = "pendente" if _vigente(conn, proposta_id) == versao else "obsoleta"
    return _guardar(conn, **comum, estado=estado, sugestao=sugestao.model_dump(mode="json"), relatorio=relatorio,
                    intent_modelo=intent_modelo, vetos=vetos)


def verificar_base_vigente(conn: psycopg.Connection, interpretacao_id: int) -> int:
    """Chamar ao aceitar, com a proposta bloqueada. Devolve a versão-base ou marca a sugestão obsoleta."""
    row = conn.execute("SELECT proposta_id, versao_base_id, estado FROM interpretacao WHERE id = %s",
                       (interpretacao_id,)).fetchone()
    if row is None:
        raise LookupError(f"interpretação {interpretacao_id} não existe")
    if row[2] != "pendente" or _vigente(conn, row[0]) != row[1]:
        conn.execute("UPDATE interpretacao SET estado = 'obsoleta' WHERE id = %s AND estado = 'pendente'",
                     (interpretacao_id,))
        raise SugestaoObsoleta("a versão mudou desde que a sugestão foi feita: recalcular")
    return int(row[1])
