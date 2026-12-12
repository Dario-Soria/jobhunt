<#
Registra las tareas programadas de Windows:
  - "jobhunt": corre el agente a las 08:00 y 12:00 (hora local).
  - "jobhunt-report": manda el resumen diario por mail a las 13:00. Después no corre nada hasta el día siguiente
    (una corrida que arranca tarde porque la PC estaba apagada se omite si ya pasó la hora del resumen).
"Ejecutar en cuanto sea posible" queda activado: si la PC estaba apagada, corren al prenderla.

Uso:
  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1            # registra
  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Remove    # elimina
#>
param(
  [string]$TaskName = "jobhunt",
  [string[]]$Times = @("08:00", "12:00"),
  [string]$ReportTime = "13:00",
  [switch]$Remove
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
# pythonw: sin ventana de consola (el log queda en data/logs). Las pestañas de Chrome para completar sí se ven.
$python = Join-Path $root ".venv\Scripts\pythonw.exe"
$reportTask = "$TaskName-report"

if ($Remove) {
  foreach ($t in @($TaskName, $reportTask)) {
    if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $t -Confirm:$false }
  }
  Write-Output "Tareas '$TaskName' y '$reportTask' eliminadas."
  exit 0
}

if (-not (Test-Path $python)) { throw "No existe $python. Creá el venv primero (ver README)." }

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

$action = New-ScheduledTaskAction -Execute $python -Argument "-m jobhunt run --scheduled" -WorkingDirectory $root
$triggers = $Times | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal `
  -Description "Agente de búsqueda de trabajo (jobhunt)" -Force | Out-Null

$reportAction = New-ScheduledTaskAction -Execute $python -Argument "-m jobhunt report" -WorkingDirectory $root
Register-ScheduledTask -TaskName $reportTask -Action $reportAction -Trigger (New-ScheduledTaskTrigger -Daily -At $ReportTime) `
  -Settings $settings -Principal $principal -Description "Resumen diario por mail (jobhunt)" -Force | Out-Null

Write-Output "Tareas registradas: '$TaskName' ($($Times -join ', ')) y '$reportTask' ($ReportTime). Verificá con: schtasks /Query /TN $reportTask /V /FO LIST"
