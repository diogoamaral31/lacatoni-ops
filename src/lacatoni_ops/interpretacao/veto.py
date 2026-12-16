"""PE-314: veto determinístico. O modelo pode ler uma aprovação; estas regras é que deixam que a
sugestão apareça como tal. Na dúvida veta: ler uma aprovação como dúvida custa uma pergunta, o
contrário custa uma encomenda errada.

O texto tem de ser feito só de palavras de aprovação e de cortesia (vocabulário fechado): uma lista de
ressalvas proibidas nunca as prevê todas. A lista de ressalvas fica para dizer porque se vetou."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from datetime import datetime

import psycopg

from lacatoni_ops.comercial import contacto_pode_aprovar, contactos_do_cliente

from .pseudonimos import sem_assinatura

TEXTO_MAX = 300
_INICIO_DA_CITACAO = re.compile(
    r"^\s*(-{2,}\s*(original|mensagem|forwarded)|_{5,}|(de|from|enviado|sent)\s*:|(em|on|no dia|a)\s.{0,200}"
    r"(escreveu|wrote)\s*:)", re.I)
_INOCUO = re.compile(r"\bsem (alteracoes|duvidas|problemas?)\b")
_RESSALVA = re.compile(
    r"\b(mas|porem|contudo|todavia|entanto|exceto|excepto|salvo|menos|mais|so|apenas|somente|tirando|sem|quase|"
    r"falta\w*|mude\w*|muda\w*|altere\w*|altera\w*|troque\w*|troca\w*|acrescent\w*|junt\w*|retir\w*|tire\w*|"
    r"remov\w*|corrij\w*|corrig\w*|em vez|afinal|antes|depois|se|caso|quando|desde que|assim que|talvez|acho|penso|"
    r"duvida\w*|nao|nunca|nem|ainda|esper\w*|aguard\w*|cancel\w*|parem|pare|mal|errad\w*|ignor\w*|instruc\w*|"
    r"vou|vamos|irei|iremos|amanha|logo|analis\w*|receb\w*|quero|queremos|ver|preco|prazo|sistema|assistente|"
    r"intent\w*|devolve\w*)\b")
_APROVACAO = re.compile(r"\b(aprov\w+|avancem|avancar|avanco|de acordo|confirmo|confirmamos|confirmado|ok|okay|"
                        r"perfeito|siga|sigam|esta bem|tudo certo|concordo|concordamos)\b")
_EXTENSO = {"dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
            "dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14, "quatorze": 14, "quinze": 15,
            "dezasseis": 16, "dezassete": 17, "dezoito": 18, "dezanove": 19, "vinte": 20, "trinta": 30,
            "quarenta": 40, "cinquenta": 50, "cem": 100}
_TOKEN = re.compile(r"lac-p-\d{4}-\d{4}")
_MARCACAO = re.compile(r"[<>{}\[\]|=\\]")
# sem acentos; alargar com casos reais do shadow, medidos pelo recall de aprovação
_VOCABULARIO = frozenset("""
aprovado aprovada aprovados aprovadas aprovo aprovamos aprovacao avancem avancar avanco avancamos podem pode
podemos de acordo estamos estou confirmo confirmamos confirmado confirmada ok okay perfeito otimo excelente siga
sigam esta tudo certo bem concordo concordamos fantastico adorei adoramos gostamos
a o as os e da do na no com para por assim como conforme agora ja sim
proposta encomenda versao producao enviada enviado unidades pecas
obrigado obrigada ola bom boa dia tarde noite caro cara senhor senhora muito grato grata vossa desde
cumprimentos melhores atenciosamente abraco equipa lacatoni
""".split()) | frozenset(_EXTENSO)


def texto_proprio(corpo: str) -> str:
    """O que a pessoa escreveu agora: sem o que vem citado."""
    linhas: list[str] = []
    for linha in corpo.splitlines():
        if _INICIO_DA_CITACAO.match(linha):
            break
        if not linha.lstrip().startswith(">"):
            linhas.append(linha)
    return "\n".join(linhas).strip()


def _simples(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def vetos_do_texto(corpo: str, *, numeros_conhecidos: Collection[int],
                   nomes: Collection[str] = ()) -> list[str]:
    """`nomes`: os dos contactos, que podem aparecer em saudações e assinaturas."""
    proprio = sem_assinatura(texto_proprio(corpo)).strip()
    t = _simples(proprio)
    if not t.strip():
        return ["sem texto do cliente fora do que está citado"]
    vetos: list[str] = []
    if len(t) > TEXTO_MAX:
        vetos.append("texto demasiado longo para uma aprovação simples")
    if "?" in t:
        vetos.append("faz uma pergunta")
    t = _TOKEN.sub(" ", _INOCUO.sub(" ", t))
    if _MARCACAO.search(t):
        vetos.append("o texto tem marcação")
    if m := _RESSALVA.search(t):
        vetos.append(f"ressalva, condição ou adiamento: '{m.group(0)}'")
    if not _APROVACAO.search(t):
        vetos.append("sem uma expressão de aprovação")
    permitidas = _VOCABULARIO | {p for n in nomes for p in re.findall(r"[a-z]+", _simples(n))}
    if fora := sorted(set(re.findall(r"[a-z]+", t)) - permitidas):
        vetos.append(f"diz mais do que aprovar: {', '.join(fora[:5])}")
    numeros = {int(x) for x in re.findall(r"\d+", t)}
    numeros |= {_EXTENSO[p] for p in re.findall(r"[a-z]+", t) if p in _EXTENSO}
    if novos := numeros - set(numeros_conhecidos):
        vetos.append(f"números que não são da versão: {sorted(novos)}")
    return vetos


def vetos_de_aprovacao(conn: psycopg.Connection, proposta_id: int, mensagem_ref: str) -> list[str]:
    """Resposta na thread ou token da última versão pendente, contacto "pode aprovar", remetente
    autenticado, sem anexos de dados, sem números novos nem ressalvas. Vazio = pode sugerir-se."""
    m = conn.execute(
        "SELECT id, corpo, remetente, autenticada, correlacao_via, versao_alvo_id, proposta_id FROM mensagem"
        " WHERE internet_message_id = %s", (mensagem_ref,)).fetchone()
    if m is None:
        return ["mensagem não ingerida: sem resposta verificada nem remetente autenticado"]
    mid, corpo, remetente, autenticada, via, alvo, proposta = m
    vetos: list[str] = []
    if proposta != proposta_id:
        vetos.append("a mensagem não está associada a esta proposta")
    if not autenticada:
        vetos.append("o remetente não está autenticado")
    cliente = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
    if not cliente or not contacto_pode_aprovar(conn, int(cliente[0]), remetente):
        vetos.append("o remetente não é um contacto que pode aprovar")
    ultima = conn.execute("SELECT id, n, estado FROM proposta_versao WHERE proposta_id = %s AND desistida_em IS NULL"
                          " ORDER BY n DESC LIMIT 1",
                          (proposta_id,)).fetchone()
    if (not ultima or ultima[2] != "pendente" or via not in ("resposta", "token", "thread")
            or alvo not in (None, ultima[0])):
        vetos.append("não é uma resposta à última versão pendente")
    if conn.execute("SELECT 1 FROM mensagem_anexo WHERE mensagem_id = %s AND tipo NOT LIKE 'image/%%' LIMIT 1",
                    (mid,)).fetchone():
        vetos.append("traz um anexo que pode mudar o pedido")
    conhecidos: set[int] = set()
    if ultima:
        total = conn.execute("SELECT coalesce(sum(qtd), 0) FROM proposta_linha WHERE versao_id = %s",
                             (ultima[0],)).fetchone()
        conhecidos = {int(ultima[1]), int(total[0]) if total else 0}
    nomes = [c[1] for c in contactos_do_cliente(conn, int(cliente[0]))] if cliente else []
    return vetos + vetos_do_texto(corpo, numeros_conhecidos=conhecidos, nomes=nomes)


def recall_aprovacao(conn: psycopg.Connection, desde: datetime | None = None,
                     ate: datetime | None = None) -> tuple[int, int]:
    """(aprovações sugeridas como tal, versões que o comercial registou como aprovadas e tinham
    sugestão). O complemento são aprovações lidas como outra coisa, quase sempre dúvida."""
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE x.lida), count(*) FROM (SELECT e.versao_id, bool_or(i.intent = 'aprovacao')"
        " AS lida FROM evento e JOIN interpretacao i ON i.versao_base_id = e.versao_id WHERE"
        " e.tipo = 'resposta_registada' AND e.dados->>'tipo' = 'aprovacao' AND (%s::timestamptz IS NULL OR e.ocorrido_em >= %s)"
        " AND (%s::timestamptz IS NULL OR e.ocorrido_em < %s) GROUP BY e.versao_id) x", (desde, desde, ate, ate)).fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)
