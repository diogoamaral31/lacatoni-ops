"""O escritor do Sage por SQL (ADR-0006, PE-012): corre na rede da Lacatoni, pede os comandos à app pela mesma API
que a Bridge usava (lease, executando, resultado, leituras, heartbeat) e cria **só artigos** com um INSERT em
`dbo.ARTIGOS`. Nunca cria documentos: `CRIAR_ENCOMENDA` é da API do Sage (opção B) e falha aqui como definitivo.

Uma transação curta por comando (contrato, "O escritor, em SQL"):
- o código já existe com o mesmo nome: confirma sem escrever (idempotência);
- existe com outro nome: erro definitivo (colisão de SKU);
- não existe: INSERT e COMMIT.
Uma falha antes do COMMIT é transitória; se a ligação cai no COMMIT, o resultado é desconhecido e a leitura de
artigos que o heartbeat pede resolve-o.

Com a conta `sa`, a única defesa é o código: `assert_escrita_permitida` só deixa passar SELECTs e um INSERT
parametrizado em `dbo.ARTIGOS`. A assinatura dos comandos (D20) ainda não se verifica aqui: falta a chave pública
do KMS. O `payload_hash` verifica-se."""
from __future__ import annotations

import hashlib
import http.client
import importlib
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .bridge import CONTRATO
from .leitura import SageError, assert_read_only
from .ligacao import TEMPO_LIMITE_S, cadeia_de_ligacao

_INSERT = re.compile(
    r"^insert\s+into\s+dbo\.artigos\s*\(\s*\[?\w+\]?(\s*,\s*\[?\w+\]?)*\s*\)\s*values\s*\(\s*\?(\s*,\s*\?)*\s*\)$",
    re.I)
_COLUNA = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SELECT_NOME = "SELECT NOME FROM dbo.ARTIGOS WHERE CODIGO = ?"


def assert_escrita_permitida(sql: str) -> None:
    """SELECT (como a leitura) ou um INSERT parametrizado em dbo.ARTIGOS. Tudo o resto é recusado."""
    s = sql.strip()
    if s.lower().startswith(("select", "with")):
        assert_read_only(s)
        return
    if ";" in s or not _INSERT.match(s):
        raise SageError("o escritor só faz um INSERT parametrizado em dbo.ARTIGOS")


def insert_artigo(codigo: str, nome: str, colunas: Mapping[str, object]) -> tuple[str, tuple[object, ...]]:
    """O INSERT e os valores. As colunas extra (obrigatórias no Sage, ver o diagnóstico) vêm da configuração."""
    for c in colunas:
        if not _COLUNA.match(c) or c.upper() in ("CODIGO", "NOME"):
            raise SageError(f"nome de coluna inválido: {c!r}")
    nomes = ["CODIGO", "NOME", *colunas]
    sql = (f"INSERT INTO dbo.ARTIGOS ({', '.join(f'[{n}]' for n in nomes)})"  # noqa: S608 - nomes validados acima
           f" VALUES ({', '.join('?' for _ in nomes)})")
    assert_escrita_permitida(sql)
    return sql, (codigo, nome, *colunas.values())


class Api(Protocol):
    def post(self, caminho: str, corpo: dict[str, Any] | None = None) -> tuple[int, Any]: ...


class ApiHTTP:
    """A API da app em `base` (`https://…/bridge/v0`), com o token do dispositivo."""

    def __init__(self, base: str, token: str, tempo_limite: float = 30) -> None:
        if not base.startswith("https://") and not base.startswith("http://localhost"):
            raise SageError("a API da app tem de ser https")
        self.base, self.token, self.tempo_limite = base.rstrip("/"), token, tempo_limite

    def post(self, caminho: str, corpo: dict[str, Any] | None = None) -> tuple[int, Any]:
        pedido = urllib.request.Request(  # noqa: S310 - o esquema verifica-se no construtor
            self.base + caminho, data=json.dumps(corpo or {}).encode(), method="POST",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(pedido, timeout=self.tempo_limite) as r:  # noqa: S310
                dados = r.read()
                return r.status, json.loads(dados) if dados else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except (http.client.HTTPException, ValueError) as e:      # resposta cortada a meio, ou que não é JSON
            raise SageError(f"resposta da app ilegível ({type(e).__name__})") from None


class _Falha(Exception):
    def __init__(self, classe: str, mensagem: str) -> None:
        super().__init__(mensagem)
        self.classe = classe


def _largar(ligacao: Any) -> None:
    """ROLLBACK e fecho. Com a ligação já caída também falham, e isso não pode esconder a causa nem parar o
    escritor: o servidor desfaz sozinho uma transação cuja ligação acabou."""
    for passo in (ligacao.rollback, ligacao.close):
        with suppress(Exception):
            passo()


def _hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


@dataclass
class Escritor:
    api: Api
    abrir: Callable[[], Any]                     # ligação DB-API ao Sage, sem autocommit
    colunas: Mapping[str, object] = field(default_factory=dict)

    # ------------------------------------------------------------ SQL
    def _executar(self, cur: Any, sql: str, params: tuple[object, ...]) -> Any:
        assert_escrita_permitida(sql)
        return cur.execute(sql, params)

    def _nome_no_sage(self, cur: Any, codigo: str) -> str | None:
        self._executar(cur, _SELECT_NOME, (codigo,))
        row = cur.fetchone()
        return None if row is None else str(row[0]).strip()

    def criar_artigo(self, codigo: str, nome: str) -> None:
        sql, valores = insert_artigo(codigo, nome, self.colunas)
        try:
            ligacao = self.abrir()
        except Exception as exc:  # noqa: BLE001 - sem ligação: tenta-se mais tarde
            raise _Falha("transitorio", f"sem ligação ao Sage ({type(exc).__name__})") from None
        try:
            try:
                cur = ligacao.cursor()
                existente = self._nome_no_sage(cur, codigo)
                if existente is not None:
                    if existente != nome:
                        raise _Falha("definitivo", f"o código {codigo} já existe no Sage com outro nome: {existente}")
                    return
                self._executar(cur, sql, valores)
            except _Falha:
                raise
            except Exception as exc:  # noqa: BLE001 - antes do COMMIT nada ficou escrito
                raise _Falha("transitorio", f"o Sage recusou ({type(exc).__name__})") from None
            try:
                ligacao.commit()
            except Exception as exc:  # noqa: BLE001 - o COMMIT pode ter chegado: só a leitura diz
                raise _Falha("resultado_desconhecido", f"a ligação caiu no COMMIT ({type(exc).__name__})") from None
        finally:
            _largar(ligacao)

    def ler_artigos(self, codigos: list[str]) -> tuple[list[str], list[str]]:
        """(encontrados, não encontrados) no Sage."""
        try:
            ligacao = self.abrir()
            try:
                cur = ligacao.cursor()
                encontrados = [c for c in codigos if self._nome_no_sage(cur, c) is not None]
            finally:
                _largar(ligacao)
        except SageError:
            raise
        except Exception as exc:  # noqa: BLE001 - o erro do controlador ODBC não é um OSError
            raise SageError(f"não foi possível ler os artigos no Sage ({type(exc).__name__})") from None
        return encontrados, [c for c in codigos if c not in encontrados]

    # ------------------------------------------------------------ API
    def _resolver_incertezas(self) -> None:
        estado, corpo = self.api.post("/heartbeat")
        if estado != 200 or not corpo:
            raise SageError(f"heartbeat recusado ({estado})")
        codigos = [x["referencia"] for x in corpo.get("ler", []) if x.get("tipo") == "artigos"]
        if codigos:
            encontrados, nao = self.ler_artigos(codigos)
            self.api.post("/leituras/artigos", {"itens": [{"referencia": c, "ref_sage": c} for c in encontrados],
                                                "nao_encontrados": nao})

    def _um(self, cmd: dict[str, Any]) -> str:
        ref = str(cmd.get("payload", {}).get("codigo") or cmd.get("payload", {}).get("ref_externa") or cmd["id"])
        estado, _ = self.api.post(f"/comandos/{cmd['id']}/executando", {"lease_token": cmd["lease_token"]})
        if estado != 204:
            return f"PERDIDO:{ref}"                  # o lease já não é nosso: outro trata
        try:
            if _hash(cmd["payload"]) != cmd["payload_hash"]:
                raise _Falha("definitivo", "o payload não bate com o payload_hash")
            if cmd["tipo"] != "CRIAR_ARTIGO":
                raise _Falha("definitivo", f"{cmd['tipo']} não se faz por SQL (só pela API do Sage, opção B)")
            p = cmd["payload"]
            self.criar_artigo(p["codigo"], str(p.get("descricao") or p["codigo"]))
        except _Falha as f:
            self.api.post(f"/comandos/{cmd['id']}/resultado", {
                "lease_token": cmd["lease_token"], "estado": "FALHADO",
                "erro": {"classe": f.classe, "mensagem": str(f)[:2000]}})
            return f"FALHADO:{f.classe}:{ref}"
        self.api.post(f"/comandos/{cmd['id']}/resultado", {
            "lease_token": cmd["lease_token"], "estado": "CONFIRMADO", "referencia": ref, "ref_sage": ref})
        return f"CONFIRMADO:{ref}"

    def ciclo(self, maximo: int = 50) -> list[str]:
        """Heartbeat (e as leituras que pede), depois os comandos que houver. Devolve `estado:referência`."""
        self._resolver_incertezas()
        feitos: list[str] = []
        while len(feitos) < maximo:
            estado, cmd = self.api.post("/lease", {"contract_version": CONTRATO})
            if estado == 204 or not cmd:
                break
            if estado != 200:
                raise SageError(f"lease recusado ({estado})")
            feitos.append(self._um(cmd))
        return feitos


# ---------------------------------------------------------------- configuração (máquina da Lacatoni)
def escritor_do_ambiente(env: Mapping[str, str] | None = None, ficheiro_env: Path = Path(".env")) -> Escritor:
    """`SAGE_CONN_STR` (como a leitura), `LACATONI_BRIDGE_URL` (https), `SAGE_ESCRITOR_TOKEN_FILE` (o token do
    dispositivo, que se roda e se grava ali) e `SAGE_ARTIGOS_COLUNAS` (JSON com as colunas obrigatórias de ARTIGOS
    e os seus valores, do diagnóstico)."""
    e = env if env is not None else os.environ
    base = (e.get("LACATONI_BRIDGE_URL") or "").strip()
    if not base:
        raise SageError("LACATONI_BRIDGE_URL em falta")
    caminho = (e.get("SAGE_ESCRITOR_TOKEN_FILE") or "").strip()
    ficheiro = Path(caminho) if caminho else None
    if ficheiro is None or not ficheiro.is_file() or not ficheiro.read_text(encoding="utf-8").strip():
        raise SageError("falta o token do dispositivo (SAGE_ESCRITOR_TOKEN_FILE)")
    try:
        colunas = json.loads(e.get("SAGE_ARTIGOS_COLUNAS") or "{}")
    except json.JSONDecodeError:
        raise SageError("SAGE_ARTIGOS_COLUNAS não é JSON") from None
    if not isinstance(colunas, dict):
        raise SageError("SAGE_ARTIGOS_COLUNAS tem de ser um objeto JSON {coluna: valor}")
    insert_artigo("X", "X", colunas)                       # nomes inválidos falham já, não no primeiro comando
    cadeia = cadeia_de_ligacao(e, ficheiro_env)

    def abrir() -> Any:
        try:
            pyodbc = importlib.import_module("pyodbc")
        except ImportError:
            raise SageError('falta o pyodbc: pip install -e ".[sage]"') from None
        return pyodbc.connect(cadeia, timeout=TEMPO_LIMITE_S, autocommit=False)

    return Escritor(api=ApiHTTP(base, ficheiro.read_text(encoding="utf-8").strip()), abrir=abrir, colunas=colunas)


def rodar_token(api: ApiHTTP, ficheiro: Path) -> None:
    """O token dura 72 h: troca-se antes e grava-se logo (se o processo cair, o novo não se perde)."""
    estado, corpo = api.post("/token")
    if estado != 200 or not corpo or not corpo.get("token"):
        raise SageError(f"a app recusou rodar o token ({estado})")
    tmp = ficheiro.with_name(ficheiro.name + ".novo")
    tmp.write_text(str(corpo["token"]), encoding="utf-8")
    tmp.replace(ficheiro)
    api.token = str(corpo["token"])
