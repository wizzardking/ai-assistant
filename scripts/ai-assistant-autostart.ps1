<#
.SYNOPSIS
    Autostart-Wrapper für den AI Assistant unter Windows.

.DESCRIPTION
    - Startet die App nicht doppelt, solange das venv zur neuesten Python-Version passt.
    - Auf den Branches master/main wird "git pull --ff-only" versucht.
    - Auf jedem anderen Branch bleibt der lokale Stand unangetastet.
    - Fehlt der Basisinterpreter oder ist eine neuere Python-Version installiert,
      wird .venv neu erstellt (scripts\ensure-venv.ps1).
    - Loggt nach %LOCALAPPDATA%\ai-assistant\app.log.
#>

param(
    [string]$RepoPath = "",
    [string]$VenvPython = ""
)

$ErrorActionPreference = 'Continue'

if (-not $RepoPath) {
    $RepoPath = Split-Path -Parent $PSScriptRoot
}

$LogDir = Join-Path $env:LOCALAPPDATA 'ai-assistant'
$LogFile = Join-Path $LogDir 'app.log'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Log {
    param([string]$Message)
    $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    "[autostart $stamp] $Message" | Out-File -FilePath $LogFile -Append -Encoding UTF8
}

function Get-AppProcesses {
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like 'python*' -and $_.CommandLine -and $_.CommandLine -match 'ai_assistant\.main'
    }
}

if (-not (Test-Path -LiteralPath $RepoPath)) {
    Write-Log "Repo-Pfad nicht gefunden: $RepoPath"
    exit 1
}

$ensureScript = Join-Path $PSScriptRoot 'ensure-venv.ps1'
if (-not (Test-Path -LiteralPath $ensureScript)) {
    Write-Log "ensure-venv.ps1 nicht gefunden: $ensureScript"
    exit 1
}

$decisionLines = @(& $ensureScript -RepoPath $RepoPath -CheckOnly)
$decision = @($decisionLines | ForEach-Object { "$_" } | Where-Object { $_ -eq 'OK' -or $_ -eq 'RECREATE' -or $_ -eq 'FAIL' } | Select-Object -Last 1)
if (-not $decision -or $decision -eq 'FAIL') {
    Write-Log "Python-Umgebung konnte nicht geprüft werden."
    exit 1
}

$running = @(Get-AppProcesses)
if ($running.Count -gt 0 -and $decision -eq 'OK') {
    Write-Log "AI Assistant läuft bereits (PID $($running[0].ProcessId)) – Start übersprungen."
    exit 0
}

Push-Location $RepoPath
try {
    $headBefore = ""
    $headAfter = ""
    $branch = (git rev-parse --abbrev-ref HEAD 2>$null)
    if ($LASTEXITCODE -ne 0) { $branch = 'unknown' }

    if ($branch -in @('master', 'main')) {
        $dirty = $false
        git diff --quiet
        if ($LASTEXITCODE -ne 0) { $dirty = $true }
        git diff --cached --quiet
        if ($LASTEXITCODE -ne 0) { $dirty = $true }

        if (-not $dirty) {
            $headBefore = (git rev-parse HEAD).Trim()
            Write-Log "Branch=$branch – versuche git pull --ff-only"
            $pullResult = git pull --ff-only --quiet 2>&1
            if ($LASTEXITCODE -ne 0) {
                Write-Log "git pull fehlgeschlagen: $pullResult"
            }
            $headAfter = (git rev-parse HEAD).Trim()
        } else {
            Write-Log "Branch=$branch hat uncommittete Änderungen – kein Pull."
        }
    } else {
        Write-Log "Branch=$branch – kein automatischer Pull (Entwicklungs-Branch)."
    }

    & $ensureScript -RepoPath $RepoPath
    if ($LASTEXITCODE -ne 0) {
        Write-Log "venv konnte nicht hergestellt werden."
        exit 1
    }

    if ($headBefore -and $headAfter -and $headBefore -ne $headAfter -and $decision -eq 'OK') {
        $changed = @(git diff --name-only $headBefore $headAfter)
        $depsChanged = $false
        foreach ($path in $changed) {
            if ($path -match '(^|/)(pyproject\.toml|requirements.*)$') { $depsChanged = $true }
        }
        if ($depsChanged) {
            Write-Log "Abhängigkeiten geändert – pip install"
            $venvPy = Join-Path $RepoPath '.venv\Scripts\python.exe'
            & $venvPy -m pip install -e $RepoPath 2>&1 | ForEach-Object { Write-Log "$_" }
        }
    }

    $pythonw = Join-Path $RepoPath '.venv\Scripts\pythonw.exe'
    if (-not (Test-Path -LiteralPath $pythonw)) {
        $pythonw = Join-Path $RepoPath '.venv\Scripts\python.exe'
    }
    if ($VenvPython -and -not (Test-Path -LiteralPath $pythonw) -and (Test-Path -LiteralPath $VenvPython)) {
        $pythonw = $VenvPython
    }
    if (-not (Test-Path -LiteralPath $pythonw)) {
        Write-Log "Python (venv) nicht gefunden: $pythonw"
        exit 1
    }

    Write-Log "Starte AI Assistant ($pythonw)"
    $StdoutLog = Join-Path $LogDir 'app.stdout.log'
    $StderrLog = Join-Path $LogDir 'app.stderr.log'
    Start-Process -FilePath $pythonw `
        -ArgumentList @('-m', 'ai_assistant.main') `
        -WorkingDirectory $RepoPath `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdoutLog `
        -RedirectStandardError $StderrLog
} finally {
    Pop-Location
}
