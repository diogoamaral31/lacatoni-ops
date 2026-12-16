# Runbook · Backup e restauro (PE-212)

Objetivos: perder no máximo **5 min** de dados (KP1) e voltar ao serviço em no máximo **4 h** (KP2).
Ler tudo antes de começar. **Nunca apagar os dados danificados** antes de o restauro estar verificado.

## 1. O que se copia

| O quê | Como | Frequência |
| :--- | :--- | :--- |
| Base de dados (base + WAL) | [postgresql-pitr.conf](../../deploy/backup/postgresql-pitr.conf) e [copia_base.sh](../../deploy/backup/copia_base.sh) | WAL contínuo (≤ 5 min); base diária |
| Ficheiros (MIME, anexos, maquetes, PDFs) | [copia_objetos.sh](../../deploy/backup/copia_objetos.sh) `<armazém> <destino>` | ≤ 5 min (cron) |
| Segredos | Cofre (fora deste runbook) | na rotação |

- O destino fica **noutra máquina ou conta**, não no disco da base.
- Os ficheiros copiam-se **depois** da base: ficheiros a mais não fazem mal, a menos faltam.
- `cp` no `archive_command` não garante escrita em disco: um segmento truncado por falha de energia bloqueia o arquivo. Em produção, preferir pgBackRest ou WAL-G.
- Alertar se `SELECT last_failed_time, last_archived_time FROM pg_stat_archiver` mostrar falhas ou mais de 10 min sem arquivo com atividade.
- Guardar pelo menos 7 dias de bases e o WAL correspondente.

## 2. Restaurar

Anotar a hora de início (para medir o RTO).

1. **Parar a app:** `docker compose -f deploy/docker-compose.prod.yml stop app`. Ninguém pode escrever durante o restauro.
2. **Escolher o instante T** (imediatamente antes do erro), com fuso, ex.: `2026-12-16 14:05:00+00`.
3. **Guardar o que existe:** mover o diretório de dados atual para outro nome. Se o disco sobreviveu, copiar para o arquivo os segmentos de `pg_wal` ainda não arquivados (podem valer os últimos minutos).
4. **Repor a base** num diretório novo, a partir da última cópia de base **anterior a T**, e criar lá o ficheiro vazio `recovery.signal`.
5. Acrescentar a `postgresql.auto.conf`:
   ```
   restore_command = 'cp /mnt/backup/wal/%f %p'
   recovery_target_time = 'T'
   recovery_target_action = 'promote'
   ```
6. **Arrancar o Postgres** e esperar que `SELECT pg_is_in_recovery()` devolva `f`. Se falhar com "recovery ended before configured recovery target was reached", o arquivo não chega a T: escolher um T anterior.
7. **Repor os ficheiros:** `copia_objetos.sh <destino-do-backup> <armazém>`.
8. **Verificar os ficheiros:**
   `docker compose -f deploy/docker-compose.prod.yml run --rm app python -m lacatoni_ops.platform.restauro verificar`
   Tem de dar `ficheiros com problemas: 0`. "em falta" ou "adulterado": procurar o ficheiro numa cópia anterior.
9. **Avançar a numeração** (obrigatório, antes de ligar a app):
   `docker compose -f deploy/docker-compose.prod.yml run --rm app python -m lacatoni_ops.platform.restauro avancar --margem 1000`
   Os números `LAC-P-AAAA-NNNN` criados depois de T podem já estar em emails enviados: nunca se reutilizam.
   Correr **uma só vez** por restauro.
10. **Rever o que ficou a meio** (secção 3), **antes** de ligar a app.
11. **Ligar a app** e confirmar `/readyz`.
12. **Fazer logo uma cópia de base nova** (o restauro abre uma nova linha temporal).
13. Registar T, hora de fim, dados perdidos e problemas encontrados.

## 3. Reconciliação

**Envios a meio** (podem já ter chegado ao cliente):

```sql
SELECT id, versao_id, para, assunto, estado, confirmado_em FROM envio_versao WHERE estado IN ('a_enviar', 'enviado_canal');
```

Para cada um, procurar em "Enviados" da caixa do comercial. Se saiu, **não reenviar**.

**Envios feitos depois de T** não existem na base restaurada: comparar "Enviados" desde T com as propostas e voltar a registá-los.

**Trabalhos e notificações pendentes** podem repetir efeitos:

```sql
SELECT id, fila, chave, criado_em FROM job WHERE estado IN ('pendente', 'a_correr');
SELECT id, tipo, assunto, criada_em FROM notificacao WHERE estado = 'pendente';
```

**Sage:** a reconciliação nos dois sentidos (encomendas órfãs no Sage) só existe com o PE-207. Até lá a app não escreve no Sage; as encomendas criadas à mão depois de T têm de ser conferidas à mão.

## 4. Ensaio

`bash deploy/backup/ensaio_pitr.sh` cria dois Postgres descartáveis, escreve, mata o servidor e restaura a um instante. Não toca em nenhuma base real. Correr depois de mudar a versão do Postgres ou estes scripts, e pelo menos uma vez por trimestre.

| Data | Resultado | Recuperação | Quem |
| :--- | :--- | :--- | :--- |
| 2026-12-16 | OK: voltou ao instante pedido | 7 s (base vazia; não representa o tamanho real) | autor do runbook |

**Por fazer:** restauro completo com dados e ficheiros reais, cronometrado, **por alguém que não escreveu este runbook**.
