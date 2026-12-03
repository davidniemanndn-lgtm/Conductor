<#
.SYNOPSIS
    Installs or updates the Conductor Agent (Windows service) and Conductor Helper.

.DESCRIPTION
    Compiles the C# sources with the csc.exe that ships with the .NET Framework 4
    (no extra software needed), installs the service "ConductorAgent" (LocalSystem),
    registers the helper as a scheduled task that starts at every user logon,
    opens the firewall port and prints the key for Home Assistant.

    Run in an elevated Windows PowerShell 5.1:
        powershell -ExecutionPolicy Bypass -File .\install.ps1

.PARAMETER Port
    TCP port of the HTTP API. Default 8765.

.PARAMETER Key
    Shared key. If omitted, an existing key is kept or a new random one is created.

.PARAMETER NewKey
    Create a new random key even if one exists (Home Assistant must be reconfigured).

.PARAMETER RemoteAddress
    Firewall scope for the port, e.g. "LocalSubnet" (default) or "192.168.1.10".

.PARAMETER EnableRdp
    Also enable Remote Desktop and its firewall rules (not available on Windows Home).

.PARAMETER DisableScreenshots
    Do not allow Home Assistant to take screenshots of the main monitor.
    Run again without this switch to allow them again.
#>
[CmdletBinding()]
param(
    [int]$Port = 8765,
    [string]$Key,
    [switch]$NewKey,
    [string]$RemoteAddress = "LocalSubnet",
    [switch]$EnableRdp,
    [switch]$DisableScreenshots
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2

$ServiceName   = "ConductorAgent"
$TaskName      = "Conductor Helper"
$TaskPath      = "\Conductor\"
$FirewallName  = "ConductorAgent-HTTP"
$RegistryPath  = "HKLM:\SOFTWARE\Conductor"
$InstallDir    = Join-Path $env:ProgramFiles "Conductor"
$SourceDir     = $PSScriptRoot

function Write-Step([string]$text) { Write-Host "==> $text" -ForegroundColor Cyan }

# ---- Checks ----

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Please run this script as Administrator."
}
if ($Port -lt 1 -or $Port -gt 65535) { throw "Invalid port: $Port" }
if ($Key -and $Key.Length -lt 16) { throw "The key must have at least 16 characters." }

$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe" }
if (-not (Test-Path $csc)) { throw ".NET Framework 4 compiler not found: $csc" }

$agentSources  = "Agent.cs", "HttpApi.cs", "SystemInfo.cs", "Power.cs", "HelperPipe.cs", "Native.cs", "Hardware.cs"
$helperSources = "Helper.cs"
foreach ($f in $agentSources + $helperSources) {
    if (-not (Test-Path (Join-Path $SourceDir $f))) { throw "Source file missing: $f" }
}

# ---- Stop old instances ----

$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing -and $existing.Status -ne "Stopped") {
    Write-Step "Stopping existing service"
    Stop-Service -Name $ServiceName -Force
    (Get-Service -Name $ServiceName).WaitForStatus("Stopped", [TimeSpan]::FromSeconds(30))
}
Get-Process -Name "ConductorHelper" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 500

# ---- Compile ----

Write-Step "Compiling to $InstallDir"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$agentExe  = Join-Path $InstallDir "ConductorAgent.exe"
$helperExe = Join-Path $InstallDir "ConductorHelper.exe"

function Invoke-Csc([string]$target, [string]$out, [string[]]$sources) {
    $files = $sources | ForEach-Object { Join-Path $SourceDir $_ }
    $cscArgs = @("/nologo", "/optimize+", "/target:$target", "/out:$out",
        "/r:System.dll", "/r:System.Core.dll", "/r:System.ServiceProcess.dll", "/r:System.Web.Extensions.dll",
        "/r:System.Management.dll", "/r:System.Drawing.dll")
    $icon = Join-Path $SourceDir "conductor.ico"
    if (Test-Path $icon) { $cscArgs += "/win32icon:$icon" }
    $cscArgs += $files
    $output = & $csc $cscArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        $output | ForEach-Object { Write-Host $_ }
        throw "Compilation of $out failed."
    }
}
Invoke-Csc "exe" $agentExe $agentSources
Invoke-Csc "winexe" $helperExe $helperSources

New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir "logs") | Out-Null
# Users may run the helper; only administrators may change the files.
$acl = Get-Acl $InstallDir
$acl.SetAccessRuleProtection($true, $false)
$sidSystem = New-Object Security.Principal.SecurityIdentifier("S-1-5-18")
$sidAdmins = New-Object Security.Principal.SecurityIdentifier("S-1-5-32-544")
$sidUsers  = New-Object Security.Principal.SecurityIdentifier("S-1-5-32-545")
$inherit = [Security.AccessControl.InheritanceFlags]"ContainerInherit, ObjectInherit"
$none = [Security.AccessControl.PropagationFlags]::None
foreach ($rule in @(
    (New-Object Security.AccessControl.FileSystemAccessRule($sidSystem, "FullControl", $inherit, $none, "Allow")),
    (New-Object Security.AccessControl.FileSystemAccessRule($sidAdmins, "FullControl", $inherit, $none, "Allow")),
    (New-Object Security.AccessControl.FileSystemAccessRule($sidUsers, "ReadAndExecute", $inherit, $none, "Allow")))) {
    $acl.AddAccessRule($rule)
}
Set-Acl -Path $InstallDir -AclObject $acl

# ---- Configuration (registry, readable by SYSTEM and Administrators only) ----

Write-Step "Writing configuration"
if (-not (Test-Path $RegistryPath)) { New-Item -Path $RegistryPath -Force | Out-Null }
$currentKey = (Get-ItemProperty -Path $RegistryPath -Name "Key" -ErrorAction SilentlyContinue)
if ($Key) {
    $useKey = $Key
} elseif ($currentKey -and -not $NewKey) {
    $useKey = $currentKey.Key
} else {
    $bytes = New-Object byte[] 32
    $rng = New-Object Security.Cryptography.RNGCryptoServiceProvider
    $rng.GetBytes($bytes)
    $rng.Dispose()
    $useKey = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}
Set-ItemProperty -Path $RegistryPath -Name "Key" -Value $useKey -Type String
Set-ItemProperty -Path $RegistryPath -Name "Port" -Value $Port -Type DWord
Set-ItemProperty -Path $RegistryPath -Name "Screenshots" -Value ([int](-not $DisableScreenshots)) -Type DWord

$regAcl = Get-Acl $RegistryPath
$regAcl.SetAccessRuleProtection($true, $false)
foreach ($r in @($regAcl.Access)) { [void]$regAcl.RemoveAccessRule($r) }
$regInherit = [Security.AccessControl.InheritanceFlags]::ContainerInherit
foreach ($sid in @($sidSystem, $sidAdmins)) {
    $regAcl.AddAccessRule((New-Object Security.AccessControl.RegistryAccessRule($sid, "FullControl", $regInherit, $none, "Allow")))
}
Set-Acl -Path $RegistryPath -AclObject $regAcl

# ---- Service ----

Write-Step "Installing service $ServiceName"
$binPath = "`"$agentExe`""
if (-not $existing) {
    New-Service -Name $ServiceName -BinaryPathName $binPath -DisplayName "Conductor Agent" `
        -Description "Lets Home Assistant monitor and control this PC (Conductor)." -StartupType Automatic | Out-Null
} else {
    # Same path as before; only make sure it starts automatically.
    Set-Service -Name $ServiceName -StartupType Automatic
}
& sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/10000/restart/60000 | Out-Null
Start-Service -Name $ServiceName
(Get-Service -Name $ServiceName).WaitForStatus("Running", [TimeSpan]::FromSeconds(30))

# ---- Firewall ----

Write-Step "Opening TCP port $Port in the firewall ($RemoteAddress)"
Get-NetFirewallRule -Name $FirewallName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -Name $FirewallName -DisplayName "Conductor Agent (HTTP $Port)" -Direction Inbound `
    -Protocol TCP -LocalPort $Port -RemoteAddress $RemoteAddress -Action Allow -Profile Any | Out-Null

# ---- Helper task (runs in every user session at logon) ----

Write-Step "Registering helper task"
$action = New-ScheduledTaskAction -Execute $helperExe
$trigger = New-ScheduledTaskTrigger -AtLogOn
$taskPrincipal = New-ScheduledTaskPrincipal -GroupId "S-1-5-32-545" -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances Parallel -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -Action $action -Trigger $trigger `
    -Principal $taskPrincipal -Settings $settings -Description "Reports windows and dialogs to the Conductor Agent." `
    -Force | Out-Null
# Start it now for users who are already logged on.
Start-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -ErrorAction SilentlyContinue

# ---- Remote Desktop (optional) ----

if ($EnableRdp) {
    Write-Step "Enabling Remote Desktop"
    $edition = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion").EditionID
    if ($edition -like "Core*") {
        Write-Warning "Windows $edition cannot accept Remote Desktop connections. Skipped."
    } else {
        Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server" -Name "fDenyTSConnections" -Value 0
        # Group name is language independent when given as resource string.
        Enable-NetFirewallRule -Group "@FirewallAPI.dll,-28752"
    }
}

# ---- Summary ----

$ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -ExpandProperty IPAddress

Write-Host ""
Write-Host "Conductor Agent is running." -ForegroundColor Green
Write-Host "Enter the following in Home Assistant (Settings > Devices & services > Add integration > Conductor):"
Write-Host ""
Write-Host ("  Host: {0} ({1})" -f $env:COMPUTERNAME, ($ips -join ", "))
Write-Host ("  Port: {0}" -f $Port)
Write-Host ("  Key:  {0}" -f $useKey)
Write-Host ""
if ($DisableScreenshots) { Write-Host "Screenshots are disabled." } else { Write-Host "Screenshots are allowed (disable with -DisableScreenshots)." }
