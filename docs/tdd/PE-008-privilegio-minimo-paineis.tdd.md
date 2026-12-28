# PE-008: privilégio mínimo nos painéis

## Origem

Pedido do utilizador (2026-12-23): "as dashboards têm de seguir a regra do privilégio mínimo: uma pessoa de comercial só precisa de ter acesso ao seu painel".

## Percursos

- Como comercial, vejo o meu pipeline e as minhas notificações. Não vejo os KPIs da empresa nem a produção das encomendas dos colegas.
- Como planeamento ou administração, vejo os KPIs e a produção.
- Como produção, vejo e registo a produção, mas não vejo os KPIs.

## O que mudou

- Nova ação `VER_KPIS`, para planeamento e administração. É exigida em `GET /api/kpis` e em `GET /api/kpis/por-medir`.
- `VER_PRODUCAO` deixou de incluir comercial e design. Fica para planeamento, administração e produção.
- O menu passou a mostrar "KPIs" só a quem tem `ver_kpis`.
- O pipeline não mudou: já limitava o comercial às suas propostas. Agora há um teste que o prova pela API.

## Evidência

| # | O que fica garantido | Teste | Tipo | RED | GREEN |
|---|---|---|---|---|---|
| 1 | Comercial, design e validador recebem 403 nos KPIs e na produção | `tests/integration/test_privilegio_minimo.py::test_company_dashboards_are_refused_to_who_does_not_manage_them` | integração | 3 falhas (200) | passa |
| 2 | Os KPIs abrem para planeamento e administração; a produção recebe 403 | `…::test_kpis_are_for_planning_and_administration` | integração | falha | passa |
| 3 | O detalhe de uma encomenda é recusado ao comercial dono da proposta | `…::test_a_production_order_detail_is_refused_to_the_commercial` | integração | falha | passa |
| 4 | Um comercial que filtra por outro comercial recebe uma lista vazia | `…::test_the_commercial_pipeline_ignores_a_filter_for_another_commercial` | integração | já passava | passa |
| 5 | A matriz papel × ação, escrita à mão | `tests/unit/test_authz.py` | unitário | erro de recolha (`AttributeError: VER_KPIS`) | passa |
| 6 | O menu do comercial tem o pipeline, mas não tem KPIs nem Produção | `tests/e2e/test_interface.py::test_the_commercial_menu_has_only_their_own_dashboards` | e2e | não corrido antes da mudança | passa |

A suite completa deu 1325 passed e 1 skipped; os testes de browser deram 23 passed. O ruff e o mypy estão limpos.
