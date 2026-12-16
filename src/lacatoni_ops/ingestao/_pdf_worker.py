"""Processo isolado que abre o PDF. Recebe o ficheiro no stdin e os limites no primeiro argumento;
devolve JSON no stdout. Não lê configuração nem segredos."""
from __future__ import annotations

import io
import json
import sys
from typing import Any

TAMANHO_MINIMO_PT = 3.0
ALFANUMERICOS_MINIMOS = 20


def _limitar(memoria_mb: int, segundos: float) -> None:
    try:
        import resource
    except ImportError:      # Windows: fica só o limite de tempo do processo pai
        return
    bytes_max = memoria_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (bytes_max, bytes_max))
    cpu = int(segundos) + 1
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))       # não escreve ficheiros


def _branco(cor: Any) -> bool:
    if cor is None:
        return False
    if isinstance(cor, int | float):
        return float(cor) >= 0.99
    valores = [v for v in cor if isinstance(v, int | float)]
    if len(valores) == 4:           # CMYK: branco é tinta nenhuma
        return all(v <= 0.01 for v in valores)
    return bool(valores) and all(v >= 0.99 for v in valores)


def _motivo_de_falha(e: Exception) -> str:
    if "Password" in repr(e):
        return "PDF protegido por palavra-passe"
    return "ficheiro corrompido ou ilegível"


def processar(dados: bytes, paginas_max: int, caracteres_max: int) -> dict[str, Any]:
    import pdfplumber

    vazio: dict[str, Any] = {"motivo": "", "texto": "", "tabelas": [], "paginas": 0}
    try:
        with pdfplumber.open(io.BytesIO(dados)) as pdf:
            if len(pdf.pages) > paginas_max:
                return {**vazio, "motivo": f"demasiadas páginas (máximo {paginas_max})"}
            textos: list[str] = []
            tabelas: list[Any] = []
            for pagina in pdf.pages:
                largura, altura = float(pagina.width), float(pagina.height)

                def visivel(o: dict[str, Any], largura: float = largura, altura: float = altura) -> bool:
                    if o.get("object_type") != "char":
                        return True
                    return (o["size"] >= TAMANHO_MINIMO_PT and o["x0"] >= 0 and o["x1"] <= largura
                            and o["top"] >= 0 and o["bottom"] <= altura and not _branco(o.get("non_stroking_color")))

                limpa = pagina.filter(visivel)
                textos.append(limpa.extract_text() or "")
                tabelas += limpa.extract_tables()
                if sum(map(len, textos)) > caracteres_max:
                    return {**vazio, "motivo": "demasiado texto"}
            texto = "\n".join(textos).strip()
            if sum(c.isalnum() for c in texto) < ALFANUMERICOS_MINIMOS:
                return {**vazio, "motivo": "sem texto útil (digitalizado?)", "paginas": len(pdf.pages)}
            return {"motivo": "", "texto": texto, "tabelas": tabelas, "paginas": len(pdf.pages)}
    except MemoryError:
        return {**vazio, "motivo": "ficheiro demasiado pesado (memória)"}
    except Exception as e:  # noqa: BLE001 - qualquer PDF mau vai para revisão manual
        return {**vazio, "motivo": _motivo_de_falha(e)}


def main() -> None:
    lim = json.loads(sys.argv[1])
    _limitar(lim["memoria_mb"], lim["segundos"])
    dados = sys.stdin.buffer.read()
    sys.stdout.write(json.dumps(processar(dados, lim["paginas_max"], lim["caracteres_max"])))


if __name__ == "__main__":
    main()
