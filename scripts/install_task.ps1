# Sincroniza o snapshot do Scryfall todo dia (Task Scheduler do Windows).
#
# Uso (PowerShell como administrador):
#   pwsh -File scripts\install_task.ps1
#
# Remove:
#   Unregister-ScheduledTask -TaskName "ScryfallBulkSync" -Confirm:$false

$TaskName = "ScryfallBulkSync"
$Python = "C:\Users\Italo\projects\scryfall-bulk-venv\Scripts\python.exe"
$Project = "C:\Users\Italo\projects\scryfall-bulk"

$action = New-ScheduledTaskAction -Execute $Python `
    -Argument "-m scryfall_bulk.sync" `
    -WorkingDirectory $Project

# 05:10 daily: after Scryfall publishes the bulk files (~02:00-10:30 UTC)
$trigger = New-ScheduledTaskTrigger -Daily -At "05:10"

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Description "Atualiza o cache local dos bulk data do Scryfall (usado pelo MCP scryfall-bulk)."

Write-Host "Tarefa '$TaskName' registrada: todo dia as 05:10."
Write-Host "Testar agora: Start-ScheduledTask -TaskName '$TaskName'"
