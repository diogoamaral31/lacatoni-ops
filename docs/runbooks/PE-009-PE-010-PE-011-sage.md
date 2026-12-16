# Sage: conta de leitura, ambiente de testes e rotação do `sa`

Estado a 2026-12-09, em pleno pico (dez–jan). Estes passos dependem de terceiros; o código
está preparado, mas **nada foi executado contra o Sage**.

## Leitura do Sage (decisão de 2026-12-16)
**Não se cria conta só de leitura.** A app liga-se como o `sage_con` e o `lacatoni_sage`: cadeia ODBC em `SAGE_CONN_STR`, com a conta que eles já usam (`sa`), e pyodbc em modo de leitura.

- **Risco aceite:** a conta pode escrever em tudo. Quem impede escritas é só o código (`assert_read_only`: uma única instrução `SELECT`); o `readonly=True` do driver é uma indicação, não uma barreira.
- A cadeia fica no `.env` (ignorado pelo Git) ou num ficheiro de segredo (`SAGE_CONN_STR_FILE`). **Nunca no repositório**, que é público.
- Instalar, numa máquina com o ODBC Driver 18 e acesso ao servidor: `pip install -e ".[sage]"`.
- Primeiro só ler e contar: `python -m lacatoni_ops.sage --dry-run`. Depois `python -m lacatoni_ops.sage` (precisa de `LACATONI_DATABASE_URL`). Correr fora de horas durante o pico.
- A rotação do `sa` (PE-011) passa a incluir o `.env` desta app.

## PE-009 · Conta só de leitura (não adotado; os passos ficam para o caso de se rever a decisão)
Quem executa: Diogo (não há equipa de TI), com a conta `sa` já usada por `sage_con` e `lacatoni_sage`. Passos:
1. Corre [pe009_conta_leitura.sql](../../scripts/sage/pe009_conta_leitura.sql) fora de horas,
   (SSMS ou `sqlcmd`) com uma palavra-passe nova gerada (gestor de palavras-passe).
2. Corre [pe009_verificar_leitura.sql](../../scripts/sage/pe009_verificar_leitura.sql): escritas e DDL têm de falhar.
3. Os tickets PE-001, PE-006 e PE-207 ligam-se com esta conta por variável de ambiente/cofre.
   **Nunca** a palavra-passe em ficheiros.

## PE-010 · Ambiente de testes (precisa da Q1)
Pedir hoje (0,5 d), porque tem espera longa:
- [ ] Versão exata do Sage 100c, onde está instalado, e contacto do parceiro Sage (Q1).
- [ ] Máquina separada da de produção, empresa de testes com cópia **anonimizada**.
- [ ] Licença da API COM (`ApiGestao`) para essa máquina.
- [ ] Conta própria para o serviço da Bridge (COM, mínimo).
- Aceitação: escrita na empresa de testes não aparece na real.
- Sem isto, **não há teste de escrita COM** (P13) e o PE-004 não arranca.

## PE-011 · Inventário e rotação do `sa` (só depois do pico)
**Não fazer antes do fim de janeiro.** Passos quando chegar a hora:
1. Inventariar consumidores do `sa` (já conhecidos: `sage_con` e a tarefa agendada `lacatoni_sage` no servidor, cujo `.env` tem `SAGE_CONN_STR`; descobrir os outros).
2. Migrar cada um para conta própria; ensaiar o rollback.
3. Rodar numa janela acordada.
4. A palavra-passe antiga está **comprometida** (estava em claro em `db.py` e `test.py` do `sage_con`):
   remover dos ficheiros **e do histórico do Git** (`git filter-repo`), e assumir que já foi vista.
