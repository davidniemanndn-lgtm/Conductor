<#
.SYNOPSIS
    Removes the Conductor Agent, the helper task, the firewall rule and the configuration.

    Run in an elevated Windows PowerShell 5.1:
        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1

.PARAMETER KeepConfig
    Keep the key in the registry (useful before a reinstall).
#>
[CmdletBinding()]
param([switch]$KeepConfig)

$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Please run this script as Administrator."
}

$ServiceName = "ConductorAgent"
$InstallDir  = Join-Path $env:ProgramFiles "Conductor"

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    if ($svc.Status -ne "Stopped") {
        Stop-Service -Name $ServiceName -Force
        (Get-Service -Name $ServiceName).WaitForStatus("Stopped", [TimeSpan]::FromSeconds(30))
    }
    & sc.exe delete $ServiceName | Out-Null
}

Unregister-ScheduledTask -TaskName "Conductor Helper" -TaskPath "\Conductor\" -Confirm:$false -ErrorAction SilentlyContinue
Get-Process -Name "ConductorHelper" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-NetFirewallRule -Name "ConductorAgent-HTTP" -ErrorAction SilentlyContinue | Remove-NetFirewallRule

Start-Sleep -Milliseconds 500
if (Test-Path $InstallDir) { Remove-Item -Path $InstallDir -Recurse -Force }
if (-not $KeepConfig) {
    Remove-Item -Path "HKLM:\SOFTWARE\Conductor" -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -Path (Join-Path $env:ProgramData "Conductor") -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "Conductor Agent removed." -ForegroundColor Green
Write-Host "Remote Desktop settings were not changed."
