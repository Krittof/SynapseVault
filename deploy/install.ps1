<#
.SYNOPSIS
  Cross-platform-friendly Windows installer for DSHMemory v2 (llm-memory-local).
  Zero third-party dependencies; launches headless loopback daemon via conhost.exe --headless.

.EXAMPLE
  .\deploy\install.ps1 -Port 8775 -RegisterTask
#>
[CmdletBinding()]
param(
    [string]$DataDir = "",
    [int]$Port = 8775,
    [string]$PythonExe = "python",
    [switch]$RegisterTask,
    [switch]$NoShortcut,
    [string]$TaskName = "LLMMemoryLocalDaemon"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ($Port -lt 1 -or $Port -gt 65535) { throw "Port must be between 1 and 65535 (got $Port)." }
if ($DataDir -match '["\r\n]') { throw "DataDir must not contain quotes or newlines." }

# 1. Verify Python 3.11+
$pyCmd = Get-Command $PythonExe -ErrorAction Stop
$pyPath = $pyCmd.Source
$verOut = & $pyPath -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
$parts = $verOut.Trim().Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 11)) {
    throw "Python 3.11+ is required (found $verOut at $pyPath)."
}
Write-Host "[OK] Python $verOut verified at $pyPath"

# 2. Resolve OS default data directory (overridable via -DataDir or LLM_MEMORY_DATA_DIR)
if ([string]::IsNullOrWhiteSpace($DataDir)) {
    if (-not [string]::IsNullOrWhiteSpace($env:LLM_MEMORY_DATA_DIR)) {
        $DataDir = $env:LLM_MEMORY_DATA_DIR
    } else {
        $base = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME "AppData\Local" }
        $DataDir = Join-Path $base "llm-memory"
    }
}
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Write-Host "[OK] Data directory ready: $DataDir"

# 3. Smoke-check package import & initialize DB schema v2
$env:PYTHONPATH = $RepoRoot
& $pyPath -m llm_memory.clients.cli --data-dir $DataDir status | Out-Null
Write-Host "[OK] SQLite v2 vault initialized."

# 4. Generate headless launcher command using conhost.exe --headless (zero console flash)
$launcherCmd = "cmd /c `"set PYTHONPATH=$RepoRoot&& conhost.exe --headless `"`"$pyPath`"`" -m llm_memory.clients.cli --data-dir `"`"$DataDir`"`" daemon --host 127.0.0.1 --port $Port`""
$tokenCmd = "`$env:PYTHONPATH=`"$RepoRoot`"; `"$pyPath`" -m llm_memory.clients.cli --data-dir `"$DataDir`" token bootstrap"
Write-Host "[INFO] Headless daemon command (works from any folder):"
Write-Host "       $launcherCmd"
Write-Host "[INFO] Get your first WebUI Admin Token:"
Write-Host "       $tokenCmd"

if ($RegisterTask) {
    $action = New-ScheduledTaskAction `
        -Execute "conhost.exe" `
        -Argument "--headless `"$pyPath`" -m llm_memory.clients.cli --data-dir `"$DataDir`" daemon --host 127.0.0.1 --port $Port" `
        -WorkingDirectory $RepoRoot
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "[OK] Registered Scheduled Task '$TaskName' (AtLogOn, headless, loopback-only)."
}

if (-not $NoShortcut) {
    & $pyPath -m llm_memory.clients.cli --data-dir $DataDir app shortcut install --host 127.0.0.1 --port $Port | Out-Null
    Write-Host "[OK] Desktop shortcut 'SynapseVault.lnk' installed (double-click to start daemon + tray + isolated console)."
}

Write-Host "[DONE] Double-click the Desktop 'SynapseVault' icon (or open http://127.0.0.1:$Port after starting the daemon)."
