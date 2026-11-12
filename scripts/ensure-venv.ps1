<#
.SYNOPSIS
    Stellt sicher, dass .venv die neueste installierte Python-Version nutzt.

.DESCRIPTION
    Sucht die neueste nutzbare Python-Installation, die pyproject.toml
    (requires-python) erfüllt. Fehlt das venv, ist der Basisinterpreter weg
    oder ist er älter als diese Version, wird .venv neu erstellt und das
    Projekt installiert.

    -CheckOnly schreibt genau ein Wort nach stdout: OK, RECREATE oder FAIL.
    Es wird dabei nichts verändert.
#>
param(
    [string]$RepoPath = "",
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Continue'
if (-not $RepoPath) {
    $RepoPath = Split-Path -Parent $PSScriptRoot
}

$LogDir = Join-Path $env:LOCALAPPDATA 'ai-assistant'
$LogFile = Join-Path $LogDir 'app.log'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'

$script:Candidates = New-Object System.Collections.Generic.List[object]

function Write-Log {
    param([string]$Message)
    $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    "[venv $stamp] $Message" | Out-File -FilePath $LogFile -Append -Encoding UTF8
}

function Add-Candidate {
    param(
        [string]$Path,
        [bool]$Preferred = $false
    )
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    $Path = $Path.Trim().Trim('"')
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer) { return }
    if ($item.Length -eq 0) { return }
    if ($item.FullName -match '\\.venv\\') { return }
    $full = $item.FullName
    foreach ($existing in $script:Candidates) {
        if ([string]::Equals($existing.Path, $full, [StringComparison]::OrdinalIgnoreCase)) {
            if ($Preferred) { $existing.Preferred = $true }
            return
        }
    }
    $script:Candidates.Add([pscustomobject]@{
        Path = $full
        Preferred = [bool]$Preferred
    }) | Out-Null
}

function Get-InterpreterVersion {
    param([string]$Exe)
    if (-not (Test-Path -LiteralPath $Exe)) { return $null }
    $out = & $Exe -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>&1
    $code = $LASTEXITCODE
    $text = $out | ForEach-Object { "$_".Trim() } | Where-Object { $_ -match '^\d+\.\d+\.\d+$' } | Select-Object -Last 1
    if ($text) {
        try { return [version]([string]$text) } catch { return $null }
    }
    $detail = ($out | ForEach-Object { "$_".Trim() }) -join ' | '
    Write-Log "Version von $Exe nicht lesbar (Exit $code): $detail"
    return $null
}

function Convert-ToVersion {
    param([string]$Text)
    if ($Text -match '^(\d+)\.(\d+)(?:\.(\d+))?') {
        $micro = '0'
        if ($Matches[3]) { $micro = $Matches[3] }
        return [version]"$($Matches[1]).$($Matches[2]).$micro"
    }
    return $null
}

function Get-MinPythonVersion {
    $pyproject = Join-Path $RepoPath 'pyproject.toml'
    if (Test-Path -LiteralPath $pyproject) {
        $text = [System.IO.File]::ReadAllText($pyproject)
        if ($text -match 'requires-python\s*=\s*"\s*>=\s*(\d+\.\d+)') {
            return (Convert-ToVersion $Matches[1])
        }
    }
    return [version]'3.11.0'
}

function Read-PyVenvConfig {
    param([string]$Path)
    $map = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $map }
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        if ($line -match '^\s*([A-Za-z0-9_-]+)\s*=\s*(.*?)\s*$') {
            $map[$Matches[1].ToLower()] = $Matches[2].Trim()
        }
    }
    return $map
}

function Add-PythonFromRegistry {
    param([string]$Root)
    if (-not (Test-Path $Root)) { return }
    Get-ChildItem $Root -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            $install = Join-Path $_.PSPath 'InstallPath'
            if (-not (Test-Path $install)) { return }
            $key = Get-Item $install
            $exe = $key.GetValue('ExecutablePath')
            $dir = $key.GetValue('')
            if ($exe) {
                Add-Candidate -Path $exe
            } elseif ($dir) {
                Add-Candidate -Path (Join-Path $dir 'python.exe')
            }
        } catch {
            Write-Log "Registry-Eintrag ignoriert: $($_.Exception.Message)"
        }
    }
}

function Find-NewestPython {
    param([version]$MinVersion)

    $pyCmd = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $listing = & $pyCmd.Source -0p 2>&1
        foreach ($line in @($listing)) {
            $text = "$line"
            if ($text -match '-V:(\d+\.\d+)\S*\s+(\*)?\s*([A-Za-z]:\\.+\.exe)') {
                $preferred = -not [string]::IsNullOrEmpty($Matches[2])
                Add-Candidate -Path $Matches[3] -Preferred $preferred
            }
        }
    }

    $scanRoots = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python')
    )
    if ($env:ProgramFiles) {
        $scanRoots += (Join-Path $env:ProgramFiles 'Python')
    }
    if (${env:ProgramFiles(x86)}) {
        $scanRoots += (Join-Path ${env:ProgramFiles(x86)} 'Python')
    }
    foreach ($root in $scanRoots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        Get-ChildItem -Path $root -Directory -Filter 'Python*' -ErrorAction SilentlyContinue | ForEach-Object {
            Add-Candidate -Path (Join-Path $_.FullName 'python.exe')
        }
    }

    Add-PythonFromRegistry 'HKCU:\Software\Python\PythonCore'
    Add-PythonFromRegistry 'HKLM:\Software\Python\PythonCore'

    $best = $null
    foreach ($cand in $script:Candidates) {
        $ver = Get-InterpreterVersion -Exe $cand.Path
        if (-not $ver) {
            Write-Log "Überspringe $($cand.Path): Version nicht lesbar"
            continue
        }
        if ($ver -lt $MinVersion) {
            continue
        }
        $isNewer = $false
        if (-not $best) {
            $isNewer = $true
        } elseif ($ver.Major -gt $best.Version.Major -or ($ver.Major -eq $best.Version.Major -and $ver.Minor -gt $best.Version.Minor)) {
            $isNewer = $true
        } elseif ($ver.Major -eq $best.Version.Major -and $ver.Minor -eq $best.Version.Minor -and $cand.Preferred -and -not $best.Preferred) {
            $isNewer = $true
        }
        if ($isNewer) {
            $best = [pscustomobject]@{
                Path = $cand.Path
                Version = $ver
                Preferred = [bool]$cand.Preferred
            }
        }
    }
    return $best
}

function Install-Project {
    param([string]$Python)
    Write-Log "Installiere Abhängigkeiten mit $Python"
    $upgrade = & $Python -m pip install --upgrade pip 2>&1
    $upgradeCode = $LASTEXITCODE
    foreach ($line in @($upgrade)) { Write-Log "$line" }
    if ($upgradeCode -ne 0) {
        Write-Log "pip-Update fehlgeschlagen (Exit $upgradeCode), Installation wird trotzdem versucht."
    }
    $install = & $Python -m pip install -e $RepoPath 2>&1
    $installCode = $LASTEXITCODE
    foreach ($line in @($install)) { Write-Log "$line" }
    if ($installCode -ne 0) {
        throw "pip install fehlgeschlagen (Exit $installCode)"
    }
}

function Stop-RunningAssistant {
    $running = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like 'python*' -and $_.CommandLine -and (
            $_.CommandLine -match 'ai_assistant\.main' -or
            $_.CommandLine -match '\\ai-assistant\\.venv\\'
        )
    }
    foreach ($proc in @($running)) {
        Write-Log "Beende laufende Instanz PID $($proc.ProcessId)"
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if ($running) { Start-Sleep -Seconds 1 }
}

try {
    $minVersion = Get-MinPythonVersion
    $newest = Find-NewestPython -MinVersion $minVersion
    if (-not $newest) {
        Write-Log "Kein Python >= $minVersion gefunden."
        if ($CheckOnly) { Write-Output 'FAIL' }
        exit 1
    }
    Write-Log "Neueste Python-Version: $($newest.Version) ($($newest.Path))"

    $venvPython = Join-Path $RepoPath '.venv\Scripts\python.exe'
    $cfgPath = Join-Path $RepoPath '.venv\pyvenv.cfg'
    $needsRecreate = $true
    $reason = 'venv fehlt'

    if (Test-Path -LiteralPath $venvPython) {
        $cfg = Read-PyVenvConfig -Path $cfgPath
        $base = $cfg['executable']
        if (-not $base -and $cfg['home']) {
            $base = Join-Path $cfg['home'] 'python.exe'
        }
        if (-not $base -or -not (Test-Path -LiteralPath $base)) {
            $reason = "Basisinterpreter fehlt ($base)"
        } else {
            $baseVersion = Get-InterpreterVersion -Exe $base
            if (-not $baseVersion) {
                $reason = "Basisinterpreter startet nicht ($base)"
            } elseif ($baseVersion.Major -lt $newest.Version.Major -or ($baseVersion.Major -eq $newest.Version.Major -and $baseVersion.Minor -lt $newest.Version.Minor)) {
                $reason = "venv ist $baseVersion, neueste Version ist $($newest.Version)"
            } else {
                $needsRecreate = $false
                $reason = "venv ist aktuell ($baseVersion)"
            }
        }
    }

    Write-Log $reason
    if ($CheckOnly) {
        if ($needsRecreate) { Write-Output 'RECREATE' } else { Write-Output 'OK' }
        exit 0
    }

    $installed = $false
    if ($needsRecreate) {
        Stop-RunningAssistant
        $venvDir = Join-Path $RepoPath '.venv'
        if (Test-Path -LiteralPath $venvDir) {
            Write-Log "Entferne $venvDir"
            Remove-Item -LiteralPath $venvDir -Recurse -Force
        }
        Write-Log "Erstelle venv mit $($newest.Path)"
        & $newest.Path -m venv $venvDir
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
            throw "venv konnte nicht erstellt werden (Exit $LASTEXITCODE)"
        }
        Install-Project -Python $venvPython
        $installed = $true
    } else {
        $shown = & $venvPython -m pip show ai-assistant 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Log "Paket ai-assistant fehlt im vorhandenen venv."
            Install-Project -Python $venvPython
            $installed = $true
        }
    }

    if ($installed) {
        $smoke = & $venvPython -c "import PyQt6.QtWidgets, pynput, win32api, ai_assistant, sys; print(sys.version.split()[0])" 2>&1
        $smokeCode = $LASTEXITCODE
        foreach ($line in @($smoke)) { Write-Log "$line" }
        if ($smokeCode -ne 0) {
            throw "Import-Prüfung fehlgeschlagen (Exit $smokeCode)"
        }
    }
    exit 0
} catch {
    Write-Log ("Fehler: " + $_.Exception.Message)
    if ($CheckOnly) { Write-Output 'FAIL' }
    exit 1
}
