"""Dados de demonstração para a base de desenvolvimento (idempotente: só corre numa base vazia).

    python scripts/seed_demo.py            # usa LACATONI_DATABASE_URL
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal

import psycopg
from psycopg import conninfo, sql

from lacatoni_ops.catalogo import (
    ArtigoSage,
    adicionar_valor,
    criar_pedido_artigo,
    garantir_sku,
    importar_artigos,
    pesquisar_e_registar,
)
from lacatoni_ops.comercial import (
    Decisao,
    adicionar_contacto,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    decidir_versao,
    enviar_versao,
    gerar_skus_da_versao,
    importar_precos,
)
from lacatoni_ops.design import criar_tarefa, entregar_maquete, enviar_versao_com_maquetes
from lacatoni_ops.ingestao import FonteFalsa, adicionar_caixa, email_falso, ingerir_todas
from lacatoni_ops.interpretacao import FLAG_ASSISTIDO, InterpretadorFalso, interpretar_ingerida
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.flags import set_flag
from lacatoni_ops.platform.migrate import migrate
from lacatoni_ops.platform.storage import armazem_do_ambiente
from lacatoni_ops.producao import lancar_pendentes

MID_SUGESTAO = "<demo-sugestao@exemplo>"
PRECOS = """tipo;chave;escalao_qtd;valor;inicio;fim
pai;26LC012;1;12,50;2026-01-01;2026-12-31
pai;26LC012;50;11,20;2026-01-01;2026-12-31
familia;012;1;13,00;2026-01-01;2026-12-31
"""


def utilizador(conn: psycopg.Connection, nome: str, *papeis: Papel) -> Utilizador:
    row = conn.execute("INSERT INTO utilizador (email, nome) VALUES (%s, %s) RETURNING id",
                       (f"{nome.split()[0].lower()}@lacatoni.local", nome)).fetchone()
    if row is None:
        raise RuntimeError("falha ao criar utilizador")
    for p in papeis:
        conn.execute("INSERT INTO utilizador_papel VALUES (%s, %s)", (row[0], p.value))
    return Utilizador(int(row[0]), frozenset(papeis))


def garantir_base(url: str) -> None:
    """Cria a base da app se não existir (os testes usam outra e recriam o schema a cada teste)."""
    info = conninfo.conninfo_to_dict(url)
    nome = str(info["dbname"])
    with psycopg.connect(conninfo.make_conninfo(url, dbname="postgres"), autocommit=True) as c:
        if c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (nome,)).fetchone() is None:
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))


def semear_correio(conn: psycopg.Connection) -> None:
    """Uma caixa falsa com três emails por triar e uma resposta à primeira proposta, lidos pela ingestão a sério, para a triagem
    e as sugestões terem o que mostrar."""
    if conn.execute("SELECT count(*) FROM caixa_email").fetchone() != (0,):
        return
    endereco = "comercial@lacatoni.local"
    adicionar_caixa(conn, endereco=endereco, tipo="PARTILHADA")
    fonte = FonteFalsa()
    csv = "tamanho;cor;quantidade;nome;numero\nM;AZBR;1;Rui;7\nL;AZBR;3;;\n"
    for i, (de, assunto, corpo, anexos) in enumerate((
            ("rui@leoes.pt", "Equipamentos para a nova época", "Olá, seguem os tamanhos em anexo.\n\nRui",
             [("equipa.csv", "text/csv", csv.encode())]),
            ("sonia@atletico.pt", "Uma dúvida sobre prazos", "Quando é que conseguem entregar?", []),
            ("geral@outroclube.pt", "Pedido de orçamento", "Queremos 30 polos vermelhos.", []))):
        fonte.entregar(endereco, "INBOX", email_falso(mid=f"<demo{i}@exemplo>", de=de, assunto=assunto, corpo=corpo,
                                                      anexos=anexos))
    fonte.entregar(endereco, "INBOX", email_falso(
        mid=MID_SUGESTAO, de="rui@leoes.pt", assunto="Re: Proposta de equipamentos", in_reply_to="<seed-p1@lacatoni.local>",
        corpo="Boa tarde,\n\nOs polos XL passam de 40 para 45. O resto está bem.\n\nRui Mendes"))
    ingerir_todas(conn, fonte=fonte, armazem=armazem_do_ambiente())


def semear_sugestao(conn: psycopg.Connection) -> None:
    """A resposta à primeira proposta, lida pelo interpretador falso, com a revisão ligada. Só em demonstração."""
    mensagem = conn.execute("SELECT id FROM mensagem WHERE internet_message_id = %s", (MID_SUGESTAO,)).fetchone()
    if os.environ.get("LACATONI_ENV") not in ("dev", "test") or mensagem is None:
        return
    modelo = InterpretadorFalso(json.dumps({
        "intent": "alteracao", "confianca": 0.92,
        "operacoes": [{"tipo": "alterar_quantidade", "linha_key": "k0", "quantidade": 45}],
        "rascunho_resposta": "Boa tarde,\n\nFica registado: 45 polos XL. Envio já a proposta atualizada.\n\nObrigado"}))
    interpretar_ingerida(conn, mensagem_id=mensagem[0], interpretador=modelo, armazem=armazem_do_ambiente())
    set_flag(conn, FLAG_ASSISTIDO, True, autor="seed")


def main() -> None:
    url = os.environ.get("LACATONI_DATABASE_URL")
    if not url:
        sys.exit("LACATONI_DATABASE_URL não definida")
    garantir_base(url)
    with psycopg.connect(url, autocommit=True) as conn:
        migrate(conn)
        if conn.execute("SELECT count(*) FROM utilizador").fetchone() != (0,):
            semear_correio(conn)
            print("Base já tem dados.")
            return
        with conn.transaction():   # tudo ou nada: um seed falhado não deixa a base a meio
            ana = utilizador(conn, "Ana Comercial", Papel.COMERCIAL)
            rui = utilizador(conn, "Rui Comercial", Papel.COMERCIAL)
            marta = utilizador(conn, "Marta Design", Papel.DESIGN)
            utilizador(conn, "Paulo Validador", Papel.VALIDADOR_SKU)
            utilizador(conn, "Admin Lacatoni", Papel.ADMINISTRACAO, Papel.PLANEAMENTO)
            utilizador(conn, "Sofia Admin", Papel.ADMINISTRACAO)
            utilizador(conn, "Nuno Produção", Papel.PRODUCAO)

            for c, n in (("LC", "Leões do Clube"), ("MT", "Merchandising")):
                adicionar_valor(conn, "prefixo", c, n)
            for c, n in (("012", "Polo"), ("126", "T-shirt")):
                adicionar_valor(conn, "molde", c, n)
            for c, n in (("CO", "Piqué"), ("EO", "Algodão")):
                adicionar_valor(conn, "malha", c, n)
            for c, n in (("AZ", "Azul"), ("BR", "Branco"), ("VM", "Vermelho"), ("PR", "Preto")):
                adicionar_valor(conn, "cor", c, n)
            for i, (c, n) in enumerate((("XS", "XS"), ("MM", "M"), ("LL", "L"), ("XL", "XL"))):
                adicionar_valor(conn, "tamanho", c, n, ordem=i)
            importar_artigos(conn, [ArtigoSage("26LC012COAZBRXL", "PACAB"), ArtigoSage("26LC012COAZBRMM", "PACAB"),
                                    ArtigoSage("26LC012COAZBRLL", "PACAB"), ArtigoSage("26MT126EOVMPRXL", "PACAB")])
            for nome, cod in (("Leões do Clube, S.A.", "C0123"), ("Atlético do Vale", "C0456"), ("Cliente Novo, Lda.", None)):
                conn.execute("INSERT INTO cliente (nome, codigo_sage) VALUES (%s, %s)", (nome, cod))
            conn.execute("INSERT INTO cliente_prefixo SELECT c.id, p.id FROM cliente c, prefixo p"
                         " WHERE c.nome LIKE 'Leões%' AND p.codigo = 'LC'")
            adm = Utilizador(1 + 4, frozenset({Papel.ADMINISTRACAO}))
            importar_precos(conn, PRECOS, nome="Tabela 2026", autor=adm)
            cli = {r[1]: r[0] for r in conn.execute("SELECT id, nome FROM cliente")}
            for nome_c, (contacto, email) in {"Leões do Clube, S.A.": ("Rui Mendes", "rui@leoes.pt"),
                                              "Atlético do Vale": ("Sónia Vale", "sonia@atletico.pt")}.items():
                adicionar_contacto(conn, cliente_id=cli[nome_c], nome=contacto, email=email, papel="aprovador",
                                   pode_aprovar=True)

            # 1) proposta só com artigos existentes, a aguardar o cliente
            p1 = criar_proposta(conn, cliente_id=cli["Leões do Clube, S.A."], comercial=ana)
            v = criar_versao(conn, proposta_id=p1.id, autor=ana)
            for i, (t, q) in enumerate((("XL", 40), ("MM", 25), ("LL", 15))):
                adicionar_linha(conn, versao_id=v, linha_key=f"k{i}", cor="AZBR", tamanho=t, qtd=q,
                                preco_unit=Decimal("12.50"), sku_id=garantir_sku(conn, f"26LC012COAZBR{t}"))
            enviar_versao(conn, versao_id=v, autor=ana, email_envio_id="<seed-p1@lacatoni.local>")

            # 2) proposta com artigo novo, à espera do Design
            p2 = criar_proposta(conn, cliente_id=cli["Leões do Clube, S.A."], comercial=ana)
            v2 = criar_versao(conn, proposta_id=p2.id, autor=ana)
            pesq = pesquisar_e_registar(conn, utilizador_id=ana.id, texto="zzzz")
            pa = criar_pedido_artigo(conn, pesquisa_id=pesq.id, descricao="Camisola treino 2027", criado_por=ana.id,
                                     malha="EO", cores=["VM", "PR"])
            adicionar_linha(conn, versao_id=v2, linha_key="k1", cor="VMPR", tamanho="LL", qtd=30,
                            preco_unit=Decimal("14"), pedido_artigo_id=pa)
            criar_tarefa(conn, proposta_id=p2.id, pedido_artigo_id=pa, briefing="Camisola vermelha com mangas pretas, emblema ao peito.",
                         autor=ana)

            # 3) proposta aprovada com artigo novo, SKUs gerados e por validar
            p3 = criar_proposta(conn, cliente_id=cli["Atlético do Vale"], comercial=rui)
            conn.execute("INSERT INTO cliente_prefixo SELECT %s, id FROM prefixo WHERE codigo = 'MT'", (cli["Atlético do Vale"],))
            v3 = criar_versao(conn, proposta_id=p3.id, autor=rui)
            pesq3 = pesquisar_e_registar(conn, utilizador_id=rui.id, texto="zzzz")
            pa3 = criar_pedido_artigo(conn, pesquisa_id=pesq3.id, descricao="T-shirt merchandising", criado_por=rui.id,
                                      malha="EO", cores=["AZ", "BR"])
            adicionar_linha(conn, versao_id=v3, linha_key="k1", cor="AZBR", tamanho="MM", qtd=60,
                            preco_unit=Decimal("7.5"), pedido_artigo_id=pa3)
            t3 = criar_tarefa(conn, proposta_id=p3.id, pedido_artigo_id=pa3, briefing="T-shirt azul e branca.", autor=rui)
            png = b"\x89PNG\r\n\x1a\n" + b"demo" * 8
            obj = armazem_do_ambiente().guardar(png, tipo="image/png", nome="maquete.png")
            entregar_maquete(conn, tarefa_id=t3, ficheiro_hash=obj.sha256, nome="maquete.png", autor=marta)
            enviar_versao_com_maquetes(conn, versao_id=v3, autor=rui, email_envio_id="<seed-p3@lacatoni.local>")
            decidir_versao(conn, versao_id=v3, decisao=Decisao.APROVAR, autor=rui, evidencia="Email do cliente: 'aprovado'")
            gerar_skus_da_versao(conn, versao_id=v3, verificacao_sage_ok=True)
            lancar_pendentes(conn)              # as aprovadas e codificadas viram encomendas de produção
        semear_correio(conn)
        semear_sugestao(conn)
    print("Seed concluído. Utilizadores: Ana/Rui (comercial), Marta (design), Paulo (validador), Nuno (produção), Admin.")


if __name__ == "__main__":
    main()
