"""Teste de arquitetura (PE-007): fronteiras entre módulos e grafo acíclico."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "lacatoni_ops"
PKG = "lacatoni_ops"

# Grafo declarado (arquitetura 4): catalogo <- comercial <- sage; design e comunicacao -> comercial.
DEPENDENCIES: dict[str, set[str]] = {
    "catalogo": set(),
    "comercial": {"catalogo"},
    "sage": {"comercial", "catalogo"},
    "design": {"comercial", "catalogo"},
    "comunicacao": {"comercial", "design"},
    "web": {"comercial", "catalogo", "design", "comunicacao", "kpi", "sage", "pipeline", "ingestao",
            "interpretacao", "operacao", "adocao", "producao", "agente"},
    "pipeline": {"comercial", "design"},   # vista operacional: estado, espera e limiares
    "kpi": {"comercial", "catalogo", "design", "interpretacao", "sage"},   # só leitura, para o painel
    "ingestao": {"comercial", "catalogo"},        # correio, triagem e extração determinística (F3)
    "interpretacao": {"comercial", "catalogo", "ingestao"},   # porta do LLM e validação (F3)
    "adocao": {"comercial", "catalogo", "ingestao"},
    "producao": {"comercial", "catalogo"},    # encomendas de produção e carteira por área (ADR-0006)
    "operacao": {"adocao", "comunicacao", "ingestao", "interpretacao", "kpi", "sage"},   # alertas (PE-126)
    "agente": {"comercial", "catalogo", "design", "ingestao", "interpretacao"},   # pedidos por email (ADR-0007); sem comunicacao: não envia
    "worker": {"agente", "comunicacao", "ingestao", "interpretacao", "kpi", "operacao", "producao", "sage"},   # trabalho periódico (PE-117)
}
SHARED = {"kernel", "platform"}  # qualquer módulo os pode usar; não dependem dos módulos


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append(node.module)
    return found


def _module_of(path: Path) -> str:
    return path.relative_to(ROOT).parts[0]


def test_declared_graph_is_acyclic() -> None:
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(n: str) -> None:
        assert n not in visiting, f"ciclo entre módulos a passar por {n}"
        if n in done:
            return
        visiting.add(n)
        for d in DEPENDENCIES[n]:
            visit(d)
        visiting.discard(n)
        done.add(n)

    for m in DEPENDENCIES:
        visit(m)


def test_modules_only_import_declared_dependencies_through_public_api() -> None:
    violations: list[str] = []
    for path in ROOT.rglob("*.py"):
        module = _module_of(path)
        if module not in DEPENDENCIES and module not in SHARED:
            continue
        for imp in _imports(path):
            parts = imp.split(".")
            if parts[0] != PKG or len(parts) < 2:
                continue
            target = parts[1]
            if target == module or target in SHARED and module in DEPENDENCIES:
                continue
            if target in SHARED:
                continue
            if module in SHARED:
                violations.append(f"{path.name}: {module} não pode depender de {target}")
            elif target not in DEPENDENCIES[module]:
                violations.append(f"{path.name}: {module} -> {target} não declarado")
            elif len(parts) > 2:
                violations.append(f"{path.name}: {imp} importa o interior de {target}")
    assert not violations, "\n".join(violations)


def test_shared_modules_do_not_import_domain_modules() -> None:
    for shared in SHARED:
        for path in (ROOT / shared).rglob("*.py"):
            for imp in _imports(path):
                parts = imp.split(".")
                assert not (parts[0] == PKG and len(parts) > 1 and parts[1] in DEPENDENCIES), (
                    f"{path.name} importa {imp}"
                )
