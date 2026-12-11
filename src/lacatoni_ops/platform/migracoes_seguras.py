"""PE-125: verificação de migrações expand/contract (a base é partilhada com a produção).

Uma migração "expand" só acrescenta (tabelas, colunas anuláveis ou com DEFAULT, índices, triggers).
Operações destrutivas ou que bloqueiam código antigo (apagar, renomear, mudar tipo, tornar NOT NULL
sem default, esvaziar) só são aceites num ficheiro de *contract*, que se reconhece pelo nome
(`NNNN_contract_*.sql`) e por um comentário `-- contract: <motivo>` — e nunca no pico.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_PROIBIDO: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("DROP", re.compile(r"^\s*DROP\s+(?!TRIGGER\s+IF\s+EXISTS\b)", re.I)),
    ("DROP COLUMN", re.compile(r"^\s*ALTER\s+TABLE\b.*?\bDROP\s+(?!CONSTRAINT\b|DEFAULT\b|NOT\b|IDENTITY\b|EXPRESSION\b)",
                               re.I | re.S)),
    ("RENAME", re.compile(r"\bRENAME\b", re.I)),
    ("ALTER COLUMN TYPE", re.compile(r"\bALTER\s+(COLUMN\s+)?\w+\s+(SET\s+DATA\s+)?TYPE\b", re.I)),
    ("SET NOT NULL", re.compile(r"\bSET\s+NOT\s+NULL\b", re.I)),
    ("TRUNCATE", re.compile(r"^\s*TRUNCATE\b", re.I)),
    ("DELETE sem WHERE", re.compile(r"^\s*DELETE\s+FROM\b(?![^;]*\bWHERE\b)", re.I | re.S)),
    ("UPDATE sem WHERE", re.compile(r"^\s*UPDATE\b(?![^;]*\bWHERE\b)", re.I | re.S)),
    ("bloco DO (SQL dinâmico não verificável)", re.compile(r"^\s*DO\b", re.I)),
)
# A regra vale a partir da 0013; as anteriores foram aplicadas antes de haver dados reais (a 0007
# acrescenta colunas NOT NULL a tabelas então vazias).
PRIMEIRA_VERIFICADA = 13
_ADD_COLUNA = re.compile(r"\bADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?!CONSTRAINT\b|PRIMARY\b|FOREIGN\b|UNIQUE\b|CHECK\b)"
                         r"(\w+)\s+(.*)$", re.I | re.S)


@dataclass(frozen=True)
class Violacao:
    ficheiro: str
    regra: str


def _sem_comentarios_e_textos(sql: str) -> str:
    """Remove comentários (`--` e `/* */`) e esvazia os literais ('...'), por esta ordem de leitura."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            i = sql.find("\n", i)
            i = n if i < 0 else i
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and sql[j + 1:j + 2] == "'":
                    j += 2
                elif sql[j] == "'":
                    break
                else:
                    j += 1
            out.append("''")
            i = j + 1
        elif sql.startswith("$$", i):          # corpo de função ($$...$$): não analisado, é código de trigger
            j = sql.find("$$", i + 2)
            out.append("$$$$")
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _instrucoes(sql: str) -> list[str]:
    return [x.strip() for x in _sem_comentarios_e_textos(sql).split(";") if x.strip()]


def _clausulas_add_coluna(instrucao: str) -> list[str]:
    """Cada `ADD [COLUMN] nome ...` de um ALTER TABLE, cortando nas vírgulas de nível 0 (respeita parênteses)."""
    if not re.match(r"ALTER\s+TABLE\b", instrucao, re.I):
        return []
    partes: list[str] = []
    nivel = 0
    atual: list[str] = []
    for ch in instrucao:
        nivel += ch == "("
        nivel -= ch == ")"
        if ch == "," and nivel == 0:
            partes.append("".join(atual))
            atual = []
        else:
            atual.append(ch)
    partes.append("".join(atual))
    return [m.group(2) for p in partes if (m := _ADD_COLUNA.search(p))]


def _add_not_null_sem_default(instrucao: str) -> bool:
    return any(re.search(r"\bNOT\s+NULL\b", c, re.I) and not re.search(r"\bDEFAULT\b", c, re.I)
               for c in _clausulas_add_coluna(instrucao))


def e_contract(path: Path) -> bool:
    return "_contract_" in path.name and "-- contract:" in path.read_text(encoding="utf-8")


def _numero(path: Path) -> int | None:
    m = re.match(r"(\d{4})_", path.name)
    return int(m.group(1)) if m else None


def verificar_migracao(path: Path) -> list[Violacao]:
    numero = _numero(path)
    if numero is None:       # o migrate.py aplica qualquer *.sql: um nome sem NNNN_ fugiria à verificação
        return [Violacao(path.name, "nome inválido: tem de começar por NNNN_")]
    if numero < PRIMEIRA_VERIFICADA:
        return []
    if e_contract(path):
        return []
    sql = path.read_text(encoding="utf-8")
    out: list[Violacao] = []
    for instr in _instrucoes(sql):
        out += [Violacao(path.name, regra) for regra, rx in _PROIBIDO if rx.search(instr)]
        if _add_not_null_sem_default(instr):
            out.append(Violacao(path.name, "ADD COLUMN NOT NULL sem DEFAULT"))
    return list(dict.fromkeys(out))


def verificar_diretorio(diretorio: Path) -> list[Violacao]:
    return [v for p in sorted(diretorio.glob("*.sql")) for v in verificar_migracao(p)]


if __name__ == "__main__":  # pragma: no cover  (python -m lacatoni_ops.platform.migracoes_seguras)
    import sys

    from .migrate import MIGRATIONS_DIR

    violacoes = verificar_diretorio(MIGRATIONS_DIR)
    for v in violacoes:
        print(f"{v.ficheiro}: {v.regra}")
    sys.exit(1 if violacoes else 0)
