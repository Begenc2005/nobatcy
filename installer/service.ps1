# Registers or removes the engine's autostart.
#   single : the engine starts when a user signs in (it can use the PC's own camera) and listens on this PC only
#   server : the engine starts with Windows, without anyone signed in, and accepts stations from the network
param(
  [Parameter(Mandatory = $true)][ValidateSet("install", "remove")][string]$Action,
  [ValidateSet("single", "server")][string]$Mode = "single",
  [string]$Exe = ""
)
$ErrorActionPreference = "Continue"
$Task = "FaceRecognitionEngine"
$Rule = "Face Recognition Engine"

Get-Process -Name "fr-engine" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
netsh advfirewall firewall delete rule name="$Rule" | Out-Null

if ($Action -eq "install") {
  $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
  if ($Mode -eq "server") {
    $action = New-ScheduledTaskAction -Execute $Exe -Argument "serve --host 0.0.0.0 --port 8750"
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Settings $settings `
      -User "SYSTEM" -RunLevel Highest -Force | Out-Null
    netsh advfirewall firewall add rule name="$Rule" dir=in action=allow protocol=TCP localport=8750 | Out-Null
    Start-ScheduledTask -TaskName $Task
  }
  else {
    $action = New-ScheduledTaskAction -Execute $Exe -Argument "serve --host 127.0.0.1 --port 8750"
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $principal = New-ScheduledTaskPrincipal -GroupId "S-1-5-32-545" -RunLevel Limited
    Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Settings $settings `
      -Principal $principal -Force | Out-Null
    Start-Process -FilePath $Exe -ArgumentList "serve", "--host", "127.0.0.1", "--port", "8750" -WindowStyle Hidden
  }
}
exit 0
