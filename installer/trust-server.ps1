# Makes this computer trust the certificate of a Face Recognition server, so that the console can
# connect to it over HTTPS. Run once on every station (the installer does it when you give it the
# server's address; later it is in the Start menu as "Trust a server certificate").
#
#   trust-server.ps1 -Server 192.168.1.10
#
# The certificate is fetched from the server, its fingerprint is shown so you can compare it with
# Settings > General on the server, and it is added to this computer's trusted root certificates.
param(
  [string]$Server = "",
  [int]$Port = 8750,
  [switch]$Quiet
)
$ErrorActionPreference = "Stop"

function Finish([int]$code) {
  if (-not $Quiet) { Read-Host "Press Enter to close" | Out-Null }
  exit $code
}

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
  if ($Quiet) { Write-Host "Administrator rights are needed."; exit 5 }
  # Start again with administrator rights (Windows asks for permission).
  $again = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Port $Port"
  if ($Server) { $again += " -Server `"$Server`"" }
  Start-Process powershell.exe -Verb RunAs -ArgumentList $again
  exit 0
}

if (-not $Server) { $Server = Read-Host "Server address (for example 192.168.1.10)" }
$Server = ($Server.Trim() -replace '^https?://', '') -replace '/.*$', ''
if ($Server -match '^(.+):(\d+)$') { $Server = $Matches[1]; $Port = [int]$Matches[2] }
if (-not $Server) { Write-Host "No server address given."; Finish 1 }

$url = "https://${Server}:$Port/api/tls/ca.cer"
$file = Join-Path $env:TEMP "face-recognition-engine.cer"
Add-Type @"
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
public static class FrTrustOnce {
  static bool Any(object s, X509Certificate c, X509Chain ch, SslPolicyErrors e) { return true; }
  public static void On() { ServicePointManager.ServerCertificateValidationCallback = Any; }
  public static void Off() { ServicePointManager.ServerCertificateValidationCallback = null; }
}
"@
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  [FrTrustOnce]::On()   # the certificate is not trusted yet - that is what this script is for
  (New-Object Net.WebClient).DownloadFile($url, $file)
} catch {
  Write-Host "The server did not answer at $url"
  Write-Host $_.Exception.Message
  [FrTrustOnce]::Off()
  Finish 2
}
[FrTrustOnce]::Off()

$cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2 $file
if ($cert.Subject -notmatch "Face Recognition") {
  Write-Host "That is not the certificate of a Face Recognition engine: $($cert.Subject)"
  Finish 3
}
$sha = [Security.Cryptography.SHA256]::Create()
$print = ([BitConverter]::ToString($sha.ComputeHash($cert.RawData))) -replace '-', ':'
Write-Host ""
Write-Host "Server certificate : $($cert.Subject)"
Write-Host "Fingerprint SHA-256: $print"
Write-Host ""
if (-not $Quiet) {
  Write-Host "Compare the fingerprint with Settings > General on the server. They must be the same."
  $answer = Read-Host "Trust this server? (y/n)"
  if ($answer -notmatch '^[yYeE]') { Write-Host "Nothing was changed."; Finish 1 }
}
Import-Certificate -FilePath $file -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Remove-Item $file -ErrorAction SilentlyContinue

try {
  $r = Invoke-RestMethod "https://${Server}:$Port/api/health" -TimeoutSec 15
  Write-Host "This computer now trusts the server. Engine version $($r.version) answered over HTTPS."
  Write-Host "In the console, use this engine address: https://${Server}:$Port"
} catch {
  Write-Host "The certificate was added, but the test connection failed:"
  Write-Host $_.Exception.Message
  Write-Host "Use exactly the address the server is known by (its IP address or computer name)."
  Finish 4
}
Finish 0
