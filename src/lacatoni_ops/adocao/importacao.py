"""Importa as propostas que já estavam em curso quando o piloto arranca.

O ficheiro tem uma linha por artigo; as linhas com a mesma `referencia` formam uma proposta. Cada proposta entra
inteira, como v1 em rascunho do seu comercial, ou fica de fora com motivo. As que têm erros não entram e aparecem
em `por_tratar`; importar outra vez o ficheiro corrigido não repete as que já entraram."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import psycopg

from lacatoni_ops.catalogo import (
    criar_pedido_artigo,
    decompor,
    garantir_sku,
    listar_valores,
    pesquisar_e_registar,
)
from lacatoni_ops.comercial import adicionar_linha, criar_proposta, criar_versao, emitir_evento
from lacatoni_ops.ingestao import CsvRecusado, ler_csv
from lacatoni_ops.platform.auditoria import registar
from lacatoni_ops.platform.authz import Acao, Papel, Utilizador, exigir

COLUNAS = ("referencia", "cliente", "comercial", "artigo", "descricao", "cor", "tamanho", "quantidade", "preco", "fora")
QTD_MAX = 1_000_000
PRECO_MAX = Decimal(1_000_000)
_PRECO = re.compile(r"(\d{1,3}(\.\d{3})+|\d{1,8})(,\d{1,4})?|\d{1,8}\.(\d{1,2}|\d{4})")
_LOCK = 124


@dataclass(frozen=True)
class Erro:
    linha: int            # no ficheiro; o cabeçalho é a 1
    motivo: str


@dataclass(frozen=True)
class LinhaArtigo:
    codigo: str | None    # artigo existente
    descricao: str        # ou artigo novo
    cor: str
    tamanho: str
    qtd: int
    preco: Decimal


@dataclass(frozen=True)
class PorImportar:
    referencia: str
    cliente: str
    comercial: str = ""
    fora: str | None = None       # motivo de ficar de fora
    cliente_id: int = 0
    comercial_id: int = 0
    linhas: tuple[LinhaArtigo, ...] = ()

    @property
    def unidades(self) -> int:
        return sum(x.qtd for x in self.linhas)

    @property
    def total(self) -> Decimal:
        return sum((x.qtd * x.preco for x in self.linhas), Decimal(0))


@dataclass(frozen=True)
class PreVisualizacao:
    propostas: tuple[PorImportar, ...]       # as que entram, ou ficam de fora com motivo
    ja_tratadas: tuple[str, ...]
    por_tratar: tuple[str, ...]              # têm erros
    erros: tuple[Erro, ...]


@dataclass(frozen=True)
class Resultado:
    criadas: int
    fora: int
    ja_tratadas: int
    por_tratar: tuple[str, ...]
    erros: tuple[Erro, ...]


@dataclass(frozen=True)
class Tratada:
    referencia: str
    cliente: str
    proposta_id: int | None
    numero: str | None
    comercial: str | None
    motivo: str | None
    por: str
    em: datetime


def _chave(texto: str) -> str:
    return " ".join(texto.split()).casefold()


def _preco(texto: str) -> Decimal:
    """`12,50`, `12.50` e `1.234,50`. `1.234` recusa-se: tanto pode ser mil como um e pouco."""
    limpo = texto.replace("€", "").replace(" ", "").replace("\xa0", "")
    if re.fullmatch(r"\d{1,3}\.\d{3}", limpo):
        raise ValueError(f"preço ambíguo: {texto!r} (escreva os decimais com vírgula, por exemplo 1234,00)")
    if not _PRECO.fullmatch(limpo):
        raise ValueError(f"preço inválido: {texto!r}")
    valor = Decimal(limpo.replace(".", "").replace(",", ".") if "," in limpo or limpo.count(".") > 1 else limpo)
    if valor >= PRECO_MAX:
        raise ValueError(f"preço demasiado alto: {texto!r}")
    return valor


class _Leitor:
    """O que é preciso da base para validar o ficheiro, lido uma vez."""

    def __init__(self, conn: psycopg.Connection, codigos: set[str]) -> None:
        self.por_codigo: dict[str, int] = {}
        self.por_nome: dict[str, list[int]] = {}
        for cid, nome, codigo in conn.execute("SELECT id, nome, codigo_sage FROM cliente WHERE ativo"):
            self.por_nome.setdefault(_chave(nome), []).append(cid)
            if codigo:
                self.por_codigo[codigo.strip().upper()] = cid
        self.comerciais = {e.strip().lower(): int(i) for i, e in conn.execute(
            "SELECT u.id, u.email FROM utilizador u JOIN utilizador_papel p ON p.utilizador_id = u.id"
            " WHERE u.ativo AND p.papel = %s", (Papel.COMERCIAL.value,))}
        self.artigos = {r[0] for r in conn.execute(
            "SELECT codigo FROM artigo_sage WHERE codigo = ANY(%(c)s) UNION SELECT codigo FROM sku"
            " WHERE codigo = ANY(%(c)s)", {"c": sorted(codigos)})}
        self.cores = {v["codigo"] for v in listar_valores(conn, "cor") if v["ativo"]}
        self.tamanhos: dict[str, set[str]] = {}
        for v in listar_valores(conn, "tamanho"):
            if v["ativo"]:
                for nome in (v["codigo"], v["nome"]):
                    self.tamanhos.setdefault(_chave(nome), set()).add(v["codigo"])

    def cliente(self, texto: str) -> int:
        if texto.upper() in self.por_codigo:
            return self.por_codigo[texto.upper()]
        ids = self.por_nome.get(_chave(texto), [])
        if not ids:
            raise ValueError(f"cliente desconhecido: {texto!r}")
        if len(ids) > 1:
            raise ValueError(f"há mais do que um cliente com o nome {texto!r}: use o código do Sage")
        return ids[0]

    def comercial(self, texto: str) -> int:
        if (uid := self.comerciais.get(texto.lower())) is None:
            raise ValueError(f"não há um comercial ativo com o email {texto!r}")
        return uid

    def _tamanho(self, texto: str) -> str:
        codigos = self.tamanhos.get(_chave(texto), set())
        if len(codigos) != 1:
            raise ValueError(f"tamanho {'ambíguo' if codigos else 'desconhecido'}: {texto!r}")
        return next(iter(codigos))

    def linha(self, c: dict[str, str]) -> LinhaArtigo:
        if not re.fullmatch(r"[0-9]{1,7}", c["quantidade"]) or not 1 <= int(c["quantidade"]) <= QTD_MAX:
            raise ValueError(f"quantidade inválida: {c['quantidade']!r}")
        qtd, preco = int(c["quantidade"]), _preco(c["preco"])
        cor = c["cor"].upper()
        if codigo := c["artigo"].upper():
            seg = decompor(codigo)
            if seg is None or codigo not in self.artigos:
                raise ValueError(f"o artigo {codigo!r} não existe no Sage nem na app")
            if cor and cor != seg.cor:
                raise ValueError(f"a cor {cor!r} não é a do artigo ({seg.cor})")
            if c["tamanho"] and c["tamanho"].upper() != seg.tamanho and self._tamanho(c["tamanho"]) != seg.tamanho:
                raise ValueError(f"o tamanho {c['tamanho']!r} não é o do artigo ({seg.tamanho})")
            return LinhaArtigo(codigo, "", seg.cor, seg.tamanho, qtd, preco)
        if not c["descricao"]:
            raise ValueError("falta o código do artigo, ou a descrição de um artigo novo")
        if len(cor) != 4 or {cor[:2], cor[2:]} - self.cores:
            raise ValueError(f"cor desconhecida: {c['cor']!r} (dois códigos seguidos, por exemplo AZBR)")
        return LinhaArtigo(None, " ".join(c["descricao"].split()), cor, self._tamanho(c["tamanho"]), qtd, preco)


def _ler(dados: bytes) -> list[tuple[int, dict[str, str]]]:
    cabecalho, *linhas = ler_csv(dados)
    nomes = [c.strip().lower() for c in cabecalho[1]]
    if faltam := [c for c in COLUNAS if c not in nomes]:
        raise CsvRecusado(f"colunas em falta: {', '.join(faltam)}")
    if repetidas := [c for c in COLUNAS if nomes.count(c) > 1]:
        raise CsvRecusado(f"colunas repetidas: {', '.join(repetidas)}")
    if not linhas:
        raise CsvRecusado("ficheiro sem linhas")
    return [(n, {c: (x[i].strip() if (i := nomes.index(c)) < len(x) else "") for c in COLUNAS}) for n, x in linhas]


def pre_visualizar(conn: psycopg.Connection, dados: bytes, *, autor: Utilizador) -> PreVisualizacao:
    """Diz o que a importação faria, com os erros por linha. Não escreve nada."""
    exigir(autor, Acao.GERIR_ADOCAO)
    linhas = _ler(dados)
    leitor = _Leitor(conn, {c["artigo"].upper() for _, c in linhas if c["artigo"]})
    tratada = {r[0]: r[1] for r in conn.execute("SELECT referencia, motivo FROM proposta_em_curso")}   # motivo: ficou de fora
    grupos: dict[str, list[tuple[int, dict[str, str]]]] = {}
    erros: list[Erro] = []
    for n, c in linhas:
        if c["referencia"]:
            grupos.setdefault(c["referencia"].upper(), []).append((n, c))
        else:
            erros.append(Erro(n, "falta a referência da proposta"))
    boas: list[PorImportar] = []
    ja: list[str] = []
    por_tratar: list[str] = []
    for ref, grupo in grupos.items():
        motivos = {c["fora"] for _, c in grupo if c["fora"]}
        if ref in tratada and (tratada[ref] is None or motivos == {tratada[ref]}):
            ja.append(ref)
            continue
        if motivos:
            if len(motivos) > 1 or not all(c["fora"] for _, c in grupo):
                erros.append(Erro(grupo[0][0], f"{ref}: as linhas da mesma proposta têm de ter o mesmo motivo em «fora»"))
                por_tratar.append(ref)
            else:
                boas.append(PorImportar(ref, grupo[0][1]["cliente"], fora=motivos.pop()))
            continue
        p, errada = _proposta(leitor, ref, grupo)
        erros += errada
        if p is None:
            por_tratar.append(ref)
        else:
            boas.append(p)
    return PreVisualizacao(tuple(boas), tuple(ja), tuple(por_tratar), tuple(sorted(erros, key=lambda e: e.linha)))


def _proposta(leitor: _Leitor, ref: str, grupo: list[tuple[int, dict[str, str]]]) -> tuple[PorImportar | None, list[Erro]]:
    cliente_id = comercial_id = 0
    artigos: list[LinhaArtigo] = []
    erros: list[Erro] = []
    for n, c in grupo:
        try:
            cid, uid = leitor.cliente(c["cliente"]), leitor.comercial(c["comercial"])
            if cliente_id not in (0, cid):
                raise ValueError(f"{ref} tem outro cliente numa linha anterior")
            if comercial_id not in (0, uid):
                raise ValueError(f"{ref} tem outro comercial numa linha anterior")
            cliente_id, comercial_id = cid, uid
            artigos.append(leitor.linha(c))
        except ValueError as e:
            erros.append(Erro(n, str(e)))
    if erros:
        return None, erros
    primeira = grupo[0][1]
    return PorImportar(ref, primeira["cliente"], primeira["comercial"], None, cliente_id, comercial_id, tuple(artigos)), []


def _criar(conn: psycopg.Connection, p: PorImportar, autor: Utilizador) -> int:
    dono = Utilizador(p.comercial_id, frozenset({Papel.COMERCIAL}))
    pid = criar_proposta(conn, cliente_id=p.cliente_id, comercial=dono).id
    vid = criar_versao(conn, proposta_id=pid, autor=dono)
    cores: dict[str, set[str]] = {}
    for x in p.linhas:
        if x.codigo is None:
            cores.setdefault(_chave(x.descricao), set()).update((x.cor[:2], x.cor[2:]))
    pedidos: dict[str, int] = {}          # a mesma peça em várias cores e tamanhos é um só artigo novo
    for i, x in enumerate(p.linhas, start=1):
        sku_id = garantir_sku(conn, x.codigo) if x.codigo else None
        chave = _chave(x.descricao)
        if sku_id is None and chave not in pedidos:
            pesquisa = pesquisar_e_registar(conn, utilizador_id=autor.id, texto=x.descricao)
            pedidos[chave] = criar_pedido_artigo(
                conn, pesquisa_id=pesquisa.id, descricao=x.descricao, criado_por=dono.id, cores=sorted(cores[chave]),
                motivo_nao_reutilizar=f"proposta em curso importada no arranque ({p.referencia})")
        adicionar_linha(conn, versao_id=vid, linha_key=f"M{i}", cor=x.cor, tamanho=x.tamanho, qtd=x.qtd,
                        preco_unit=x.preco, sku_id=sku_id, pedido_artigo_id=None if sku_id else pedidos[chave])
    emitir_evento(conn, tipo="proposta_importada", chave=str(pid), proposta_id=pid, versao_id=vid, autor=autor.id,
                  dados={"referencia": p.referencia})
    return pid


def importar(conn: psycopg.Connection, dados: bytes, *, autor: Utilizador) -> Resultado:
    """Cria as propostas sem erros e regista as que ficam de fora. Pode repetir-se com o ficheiro corrigido."""
    exigir(autor, Acao.GERIR_ADOCAO)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))      # duas importações ao mesmo tempo não duplicam
        pv = pre_visualizar(conn, dados, autor=autor)
        for p in pv.propostas:
            pid = None if p.fora else _criar(conn, p, autor)
            conn.execute(
                "INSERT INTO proposta_em_curso (referencia, cliente, proposta_id, motivo, por) VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (referencia) DO UPDATE SET cliente = EXCLUDED.cliente, proposta_id = EXCLUDED.proposta_id,"
                " motivo = EXCLUDED.motivo, por = EXCLUDED.por, em = now()",
                (p.referencia, p.cliente, pid, p.fora, autor.id))
        n = Counter("fora" if p.fora else "criadas" for p in pv.propostas)
        registar(conn, utilizador_id=autor.id, acao="importar_propostas_em_curso", objeto_tipo="ficheiro",
                 objeto_id=hashlib.sha256(dados).hexdigest(),
                 dados={"criadas": n["criadas"], "fora": {p.referencia: p.fora for p in pv.propostas if p.fora}})
    return Resultado(n["criadas"], n["fora"], len(pv.ja_tratadas), pv.por_tratar, pv.erros)


def tratadas(conn: psycopg.Connection, *, autor: Utilizador) -> list[Tratada]:
    exigir(autor, Acao.GERIR_ADOCAO)
    return [Tratada(*r) for r in conn.execute(
        "SELECT e.referencia, e.cliente, e.proposta_id, p.numero, c.nome, e.motivo, u.nome, e.em FROM proposta_em_curso e"
        " JOIN utilizador u ON u.id = e.por LEFT JOIN proposta p ON p.id = e.proposta_id"
        " LEFT JOIN utilizador c ON c.id = p.comercial_id ORDER BY e.referencia")]
