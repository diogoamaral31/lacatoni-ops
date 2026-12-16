<#
Uma sincronização de artigos e clientes do Sage (só leitura no Sage), com registo em var\sage-sync.log.
É o que a tarefa agendada corre; ver agendar.ps1 e docs\DEPLOY.md.

A cadeia do Sage lê-se do .env (SAGE_CONN_STR). O endereço da base da app vem de -FicheiroBd (um
ficheiro com o URL, para a palavra-passe não aparecer na tarefa) ou da variável LACATONI_DATABASE_URL.
#>
param(
    [string]$FicheiroBd,
    [string]$Python
)

$raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Python) { $Python = Join-Path $raiz ".venv\Scripts\python.exe" }
if ($FicheiroBd) { $env:LACATONI_DATABASE_URL_FILE = $FicheiroBd }
$env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$pasta = Join-Path $raiz "var"
New-Item -ItemType Directory -Force $pasta | Out-Null
$registo = Join-Path $pasta "sage-sync.log"
if ((Test-Path $registo) -and (Get-Item $registo).Length -gt 5MB) {
    Move-Item -Force $registo "$registo.1"
}

Set-Location $raiz          # o .env lê-se da pasta corrente
$codigo = 1
try {
    $saida = & $Python -m lacatoni_ops.sage 2>&1 | ForEach-Object { "$_" }
    $codigo = $LASTEXITCODE
} catch {
    $saida = "não foi possível correr ${Python}: $($_.Exception.Message)"
}
$quando = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
@("$quando  código $codigo") + @($saida) | Add-Content -Path $registo -Encoding UTF8
exit $codigo
