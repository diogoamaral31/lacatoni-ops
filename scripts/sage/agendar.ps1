<#
PE-122: agenda (ou remove) a sincronização do Sage de 15 em 15 minutos, no Agendador de Tarefas.

  .\scripts\sage\agendar.ps1 -FicheiroBd C:\segredos\lacatoni-bd.txt          # regista
  .\scripts\sage\agendar.ps1 -FicheiroBd C:\segredos\lacatoni-bd.txt -WhatIf  # só mostra
  .\scripts\sage\agendar.ps1 -Remover

Sem -SemSessao só corre com a sessão iniciada. Com -SemSessao corre sempre (pede PowerShell como
administrador). Fazer antes a primeira leitura à mão (docs\DEPLOY.md).
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$FicheiroBd,
    [switch]$SemSessao,
    [switch]$Remover
)

$ErrorActionPreference = "Stop"
$nome = "Lacatoni - sincronizar Sage"

if ($Remover) {
    if ($PSCmdlet.ShouldProcess($nome, "remover a tarefa agendada")) {
        Unregister-ScheduledTask -TaskName $nome -Confirm:$false
        Write-Output "Tarefa '$nome' removida."
    }
    return
}

$raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $raiz ".venv\Scripts\python.exe"))) {
    throw "Falta o ambiente Python: py -m venv .venv; .venv\Scripts\python -m pip install -e "".[sage]"""
}
if (-not $FicheiroBd -or -not (Test-Path -PathType Leaf $FicheiroBd)) {
    throw "Indique -FicheiroBd com um ficheiro que tenha o URL da base da app (postgresql://...)."
}
$ficheiro = (Resolve-Path $FicheiroBd).Path
$script = Join-Path $PSScriptRoot "sincronizar.ps1"

$acao = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $raiz -Argument (
    "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" -FicheiroBd `"$ficheiro`"")
$quando = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 15)
$opcoes = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$tarefa = @{ TaskName = $nome; Action = $acao; Trigger = $quando; Settings = $opcoes; Force = $true
    Description = "Lê artigos e clientes do Sage (só leitura) para a app. Registo em var\sage-sync.log." }
if ($SemSessao) {
    $tarefa.Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U
}

if ($PSCmdlet.ShouldProcess($nome, "registar tarefa de 15 em 15 minutos")) {
    Register-ScheduledTask @tarefa | Out-Null
    Write-Output "Tarefa '$nome' registada. Ver o resultado em $raiz\var\sage-sync.log."
}
