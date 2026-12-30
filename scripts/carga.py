"""PE-215: teste de carga, cerca de um minuto. 2 000 propostas no pipeline, 2 000 emails na ingestão (um dia a
10 vezes o pico) e pedidos HTTP em paralelo a um servidor a sério.

Só corre em `dev`/`test` e numa base VAZIA, que fica cheia de dados inventados:

    LACATONI_ENV=test LACATONI_CARGA_DATABASE_URL=postgresql://…/lacatoni_carga python scripts/carga.py

Sai com 1 se algum limite falhar. Os números são da máquina onde corre: repetir no servidor antes do piloto."""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from contextlib import suppress
from pathlib import Path

import psycopg

from lacatoni_ops.comunicacao import CanalPorPreferencia
from lacatoni_ops.ingestao import FonteFalsa, adicionar_caixa, email_falso, ingerir_todas
from lacatoni_ops.platform.migrate import migrate
from lacatoni_ops.platform.segredos import em_producao
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus
from lacatoni_ops.worker.ciclo import ciclo

CAIXAS = [f"comercial{i}@lacatoni.pt" for i in range(1, 9)]
LIMITE_P95_MS = 1000                      # ninguém espera mais de 1 s por uma página, com todos a usar ao mesmo tempo
LIMITE_INGESTAO_S = 600                   # um dia a 10x cabe em 10 min, com folga para o resto do ciclo
r = random.Random(215)                    # noqa: S311 - reprodutível, não é criptografia


def semear(c: psycopg.Connection, n: int) -> None:
    """Só por SQL: criar 2 000 propostas pelos serviços demorava mais do que o teste."""
    c.execute("INSERT INTO utilizador (email, nome) SELECT 'p'||g||'@lacatoni.pt', 'Pessoa '||g FROM generate_series(1, 12) g")
    c.execute("INSERT INTO utilizador_papel SELECT id, CASE WHEN id <= 8 THEN 'comercial' WHEN id = 9 THEN 'administracao'"
              " WHEN id = 10 THEN 'design' WHEN id = 11 THEN 'planeamento' ELSE 'validador_sku' END FROM utilizador")
    c.execute("INSERT INTO cliente (nome) SELECT 'Clube '||g FROM generate_series(1, 300) g")
    c.execute("INSERT INTO cliente_dominio (cliente_id, dominio) SELECT id, 'clube'||id||'.pt' FROM cliente")
    c.execute("INSERT INTO contacto_cliente (cliente_id, nome, email) SELECT id, 'Carla', 'carla@clube'||id||'.pt' FROM cliente")
    c.execute("INSERT INTO sku (codigo) SELECT '26LC012COAZ'||lpad(g::text, 4, '0') FROM generate_series(1, 500) g")
    c.execute("INSERT INTO proposta (numero, cliente_id, comercial_id, criada_em) SELECT 'LAC-P-2026-'||lpad(g::text, 4, '0'),"
              " 1 + g %% 300, 1 + g %% 8, now() - g * interval '1 hour' FROM generate_series(1, %s) g", (n,))
    c.execute("INSERT INTO proposta_versao (proposta_id, n) SELECT id, 1 FROM proposta")
    c.execute("INSERT INTO proposta_linha (versao_id, linha_key, ordem, sku_id, cor, tamanho, qtd, preco_unit)"
              " SELECT v.id, 'k'||g, g, 1 + (v.id + g) %% 500, 'AZBR', 'M', 10, 9.5 FROM proposta_versao v, generate_series(1, 6) g",
              ())
    # um terço fica em rascunho, um terço à espera do cliente e um terço aprovado
    c.execute("UPDATE proposta_versao v SET estado = 'pendente', enviada_em = now(), enviada_por = p.comercial_id,"
              " email_envio_id = '<v'||v.id||'@lacatoni.pt>' FROM proposta p WHERE p.id = v.proposta_id AND v.id %% 3 > 0", ())
    c.execute("UPDATE proposta_versao v SET estado = 'aprovada', aa = '26', decidida_em = now(), decidida_por = p.comercial_id,"
              " evidencia = 'ok' FROM proposta p WHERE p.id = v.proposta_id AND v.id %% 3 = 2", ())
    c.execute("UPDATE proposta p SET versao_vigente_id = v.id, versao_aprovada_id = CASE WHEN v.estado = 'aprovada' THEN v.id END"
              " FROM proposta_versao v WHERE v.proposta_id = p.id")
    c.execute("INSERT INTO evento (tipo, chave, proposta_id, ocorrido_em) SELECT t, t||p.id, p.id, p.criada_em"
              " FROM proposta p, unnest(ARRAY['proposta_criada', 'versao_enviada', 'versao_aprovada']) t")
    c.execute("ANALYZE")


def correio(n: int, propostas: int) -> FonteFalsa:
    fonte = FonteFalsa()
    csv = ("cor;tamanho;quantidade\n" + "AZBR;M;12\n" * 200).encode()
    for i in range(n):
        p, sorte = r.randint(1, propostas), r.random()
        cliente = 1 + p % 300
        extra: dict[str, object] = {}
        if sorte < 0.5:
            extra = {"in_reply_to": f"<v{p}@lacatoni.pt>"}
        elif sorte < 0.6:
            extra = {"assunto": f"Re: LAC-P-2026-{p:04d}"}
        if sorte < 0.2:
            extra["anexos"] = [("encomenda.csv", "text/csv", csv)]
        elif sorte > 0.9:
            extra["anexos"] = [("maquete.pdf", "application/pdf", b"%PDF-" + r.randbytes(300_000))]
        fonte.entregar(CAIXAS[i % len(CAIXAS)], "INBOX", email_falso(
            mid=f"<e{i}@clube>", de=f"carla@clube{cliente}.pt", corpo="Bom dia, seguem as quantidades.\n" * 20, **extra))  # type: ignore[arg-type]
    return fonte


CAMINHOS = [(1, "/api/propostas"), (1, "/api/propostas/{id}"), (1, "/api/pipeline"), (1, "/api/triagem"),
            (9, "/api/propostas"), (9, "/api/pipeline"), (9, "/api/propostas?estado=aguarda_cliente"), (9, "/api/kpis"),
            (9, "/api/alertas"), (10, "/api/design/tarefas"), (11, "/api/pipeline"), (1, "/api/notificacoes")]


def http_em_paralelo(url: str, clientes: int, segundos: float) -> tuple[dict[str, list[float]], int]:
    with socket.create_server(("127.0.0.1", 0)) as s:
        porta = s.getsockname()[1]
    env = {**os.environ, "LACATONI_DATABASE_URL": url, "LACATONI_DEV_LOGIN": "1"}
    servidor = subprocess.Popen([sys.executable, "-m", "uvicorn", "lacatoni_ops.web:app", "--port", str(porta),  # noqa: S603
                                 "--no-access-log", "--log-level", "error"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tempos: dict[str, list[float]] = defaultdict(list)
    erros = 0
    try:
        for _ in range(100):
            with suppress(OSError):
                socket.create_connection(("127.0.0.1", porta), 1).close()
                break
            time.sleep(0.2)
        fim = time.monotonic() + segundos

        def pessoa(k: int) -> None:
            nonlocal erros
            sorte = random.Random(k)      # noqa: S311
            c = http.client.HTTPConnection("127.0.0.1", porta, timeout=30)
            while time.monotonic() < fim:
                uid, caminho = sorte.choice(CAMINHOS)
                rota = f"{caminho} (id {uid})"
                t = time.perf_counter()
                c.request("GET", caminho.replace("{id}", str(8 * sorte.randint(1, 200))), headers={"X-Utilizador": str(uid)})
                resposta = c.getresponse()
                resposta.read()
                tempos[rota].append((time.perf_counter() - t) * 1000)
                erros += resposta.status != 200
        pessoas = [threading.Thread(target=pessoa, args=(k,)) for k in range(clientes)]
        for p in pessoas:
            p.start()
        for p in pessoas:
            p.join()
    finally:
        servidor.terminate()
        servidor.wait(10)
    return tempos, erros


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--propostas", type=int, default=2000)
    ap.add_argument("--emails", type=int, default=2000)
    ap.add_argument("--clientes", type=int, default=10, help="pessoas a carregar páginas ao mesmo tempo, sem pausas")
    ap.add_argument("--segundos", type=float, default=20)
    a = ap.parse_args()
    url = os.environ.get("LACATONI_CARGA_DATABASE_URL", "")
    if em_producao() or not url:
        sys.exit("só em LACATONI_ENV=dev ou test, com LACATONI_CARGA_DATABASE_URL a apontar para uma base vazia")
    falhas: list[str] = []
    with psycopg.connect(url, autocommit=True) as c, tempfile.TemporaryDirectory() as pasta:
        if c.execute("SELECT 1 FROM pg_tables WHERE schemaname = 'public' LIMIT 1").fetchone():
            sys.exit("a base não está vazia: este teste nunca escreve por cima de dados")
        migrate(c)
        semear(c, a.propostas)
        for i, caixa in enumerate(CAIXAS, 1):
            adicionar_caixa(c, endereco=caixa, tipo="PESSOAL", dono_id=i, pastas=("INBOX",))
        fonte = correio(a.emails, a.propostas)
        armazem = ArmazemLocal(Path(pasta), antivirus=SemAntivirus(), segredo=b"c" * 32)
        t = time.perf_counter()
        feito = ingerir_todas(c, fonte=fonte, armazem=armazem)
        s = time.perf_counter() - t
        print(f"ingestão: {feito.novas} emails em {s:.1f} s ({1000 * s / a.emails:.1f} ms por email)")
        if feito.novas != a.emails or feito.falhas or s > LIMITE_INGESTAO_S:
            falhas.append(f"ingestão: {feito.novas}/{a.emails} em {s:.0f} s, falhas {feito.falhas}")
        for nome in ("primeiro ciclo do worker (lança a produção de um terço das propostas)", "ciclo seguinte, sem novidades"):
            t = time.perf_counter()
            volta = ciclo(c, canal=CanalPorPreferencia(c), armazem=armazem, fonte=fonte)
            s = time.perf_counter() - t
            print(f"{nome}: {s:.1f} s")
            if volta is None or volta.erros or s > 60:          # há um ciclo por minuto
                falhas.append(f"{nome}: {s:.0f} s, erros {volta and volta.erros}")
        c.execute("ANALYZE")
    tempos, erros = http_em_paralelo(url, a.clientes, a.segundos)
    todos = sorted(x for v in tempos.values() for x in v)
    print(f"HTTP: {len(todos)} pedidos com {a.clientes} pessoas em paralelo, {len(todos) / a.segundos:.0f} por segundo, {erros} erros")
    print(f"{'rota':<48}{'n':>6}{'p50 ms':>9}{'p95 ms':>9}")
    for rota, v in sorted(tempos.items(), key=lambda x: -statistics.median(x[1])):
        v.sort()
        p95 = v[int(0.95 * (len(v) - 1))]
        print(f"{rota:<48}{len(v):>6}{statistics.median(v):>9.0f}{p95:>9.0f}")
        if p95 > LIMITE_P95_MS:
            falhas.append(f"{rota}: p95 {p95:.0f} ms")
    if erros:
        falhas.append(f"{erros} respostas com erro")
    print(json.dumps({"falhas": falhas}, ensure_ascii=False))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
