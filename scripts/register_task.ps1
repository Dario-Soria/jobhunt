<#
Registra la tarea programada de Windows que corre el agente a las 08:00, 12:00 y 16:00 (hora local).
"Ejecutar en cuanto sea posible" queda activado: si la PC estaba apagada, corre al prenderla.

Uso:
  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1            # registra
  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Remove    # elimina
#>
param(
  [string]$TaskName = "jobhunt",
  [string[]]$Times = @("08:00", "12:00", "16:00"),
  [switch]$Remove
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
# pythonw: sin ventana de consola (el log queda en data/logs). Las pestañas de Chrome para completar sí se ven.
$python = Join-Path $root ".venv\Scripts\pythonw.exe"

if ($Remove) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
  Write-Output "Tarea '$TaskName' eliminada."
  exit 0
}

if (-not (Test-Path $python)) { throw "No existe $python. Creá el venv primero (ver README)." }

$action = New-ScheduledTaskAction -Execute $python -Argument "-m jobhunt run" -WorkingDirectory $root
$triggers = $Times | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal `
  -Description "Agente de búsqueda de trabajo (jobhunt)" -Force | Out-Null

Write-Output "Tarea '$TaskName' registrada: $($Times -join ', '). Verificá con: schtasks /Query /TN $TaskName /V /FO LIST"
