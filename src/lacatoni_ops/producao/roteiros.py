"""Roteiros da produção (regras puras, sem base de dados). Fonte: transferência de conhecimento da app de produção
atual, secções 2.3 e 2.4."""
from __future__ import annotations

AREAS = ("compras", "armazem", "design", "impressao", "calandra", "corte_posicional", "corte_estendimento",
         "transferes", "envio_confeccao", "confeccao", "aplicacoes", "embalamento")
NOMES = {"compras": "Compras", "armazem": "Armazém", "design": "Design", "impressao": "Impressão",
         "calandra": "Calandra", "corte_posicional": "Corte posicional", "corte_estendimento": "Corte estendimento",
         "transferes": "Transferes", "envio_confeccao": "Envio p/ confeção", "confeccao": "Confeção externa",
         "aplicacoes": "Aplicações", "embalamento": "Embalamento"}

ROTEIROS: dict[str, tuple[str, ...]] = {
    "sublimado": ("design", "impressao", "calandra", "corte_posicional", "envio_confeccao", "confeccao",
                  "aplicacoes", "embalamento"),
    "corte": ("design", "corte_estendimento", "envio_confeccao", "confeccao", "aplicacoes", "embalamento"),
    "mercadoria": ("compras", "armazem", "aplicacoes", "embalamento"),
}
_DO_CATALOGO = {"corte": "corte", "sublimado": "sublimado", "merchandise": "mercadoria"}


def roteiro(*, processo: str | None, malha: str, categoria: str | None) -> str:
    """O processo da malha no catálogo manda. Sem ele: mercadoria se o Sage diz MERC; senão a regra antiga
    (malha `CO` é corte, o resto do produto acabado é sublimado)."""
    if processo in _DO_CATALOGO:
        return _DO_CATALOGO[processo]
    if (categoria or "").upper() == "MERC":
        return "mercadoria"
    return "corte" if malha.upper() == "CO" else "sublimado"


def passos(nome: str, *, personalizado: bool) -> tuple[str, ...]:
    """As Aplicações só existem se a peça leva personalizações."""
    return tuple(a for a in ROTEIROS[nome] if personalizado or a != "aplicacoes")
