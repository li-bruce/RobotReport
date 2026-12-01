<#
Restore into a new directory and optionally start local review mode.
Requires Python 3.10+ on PATH. This script never enables live messages.
#>
param(
    [Parameter(Mandatory=$true)][string]$Bundle,
    [Parameter(Mandatory=$true)][string]$Destination,
    [switch]$Start,
    [string]$Python = 'python',
    [ValidateRange(1,1048576)][int]$MaxGiB = 100
)
$ErrorActionPreference = 'Stop'
& $Python -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10+ is required"'
if ($LASTEXITCODE -ne 0) { throw 'Python version check failed' }
& $Python (Join-Path $PSScriptRoot 'restore_system.py') $Bundle $Destination --max-gib $MaxGiB
if ($LASTEXITCODE -ne 0) { throw 'Restore failed; destination was not activated' }
$restoredRoot = (Resolve-Path -LiteralPath $Destination).Path
$runtimeRoot = Join-Path $restoredRoot 'application'
& $Python -m venv (Join-Path $runtimeRoot '.venv')
if ($LASTEXITCODE -ne 0) { throw 'Environment setup failed; restored files are preserved' }
$runtimePython = Join-Path $runtimeRoot '.venv\Scripts\python.exe'
& $runtimePython -m pip install -r (Join-Path $runtimeRoot 'requirements.lock')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed; retry pip against the restored requirements.lock' }
if ($Start) { & $runtimePython (Join-Path $runtimeRoot 'scripts\run_restored.py') }
else { Write-Output "Restored. Run $runtimePython scripts\run_restored.py from $runtimeRoot for review." }
