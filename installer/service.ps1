# Registers or removes the engine's autostart.
#   single : the engine starts when a user signs in (so it can use the PC's own camera) and listens on this PC only
#   server : the engine starts with Windows, without anyone signed in, and accepts stations from the network
param(
  [Parameter(Mandatory = $true)][ValidateSet("install", "remove")][string]$Action,
  [ValidateSet("single", "server")][string]$Mode = "single",
  [string]$Exe = ""
)
$ErrorActionPreference = "Continue"
$Task = "FaceRecognitionEngine"
$Rule = "Face Recognition Engine"
$RunKey = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run"
$LogDir = Join-Path $env:ProgramData "FaceRecognition"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
Start-Transcript -Path (Join-Path $LogDir "service.log") -Append | Out-Null
Write-Host "$(Get-Date -Format s) action=$Action mode=$Mode exe=$Exe"

Get-Process -Name "fr-engine" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
Remove-ItemProperty -Path $RunKey -Name $Task -ErrorAction SilentlyContinue
netsh advfirewall firewall delete rule name="$Rule" | Out-Null

if ($Action -eq "install") {
  if ($Mode -eq "server") {
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
      -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    $taskAction = New-ScheduledTaskAction -Execute $Exe -Argument "serve --host 0.0.0.0 --port 8750 --autostart"
    $taskTrigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $Task -Action $taskAction -Trigger $taskTrigger -Settings $settings `
      -User "SYSTEM" -RunLevel Highest -Force
    netsh advfirewall firewall add rule name="$Rule" dir=in action=allow protocol=TCP localport=8750
    Start-ScheduledTask -TaskName $Task
  }
  else {
    Set-ItemProperty -Path $RunKey -Name $Task -Value "`"$Exe`" serve --host 127.0.0.1 --port 8750 --autostart"
    Start-Process -FilePath $Exe -ArgumentList "serve", "--host", "127.0.0.1", "--port", "8750" -WindowStyle Hidden
  }
}
Stop-Transcript | Out-Null
exit 0
