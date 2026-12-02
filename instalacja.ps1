$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$manifest = Join-Path $root 'wymagane-pliki.txt'

function Test-Python([string]$program, [string[]]$options) {
    if (!$program) { return $false }
    $ErrorActionPreference = 'Continue'
    & $program @options -c 'import sys; sys.exit(sys.version_info < (3, 10))' >$null 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Find-Python {
    $launcher = (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue).Source
    if (Test-Python $launcher @('-3')) { return @{ Program = $launcher; Options = @('-3') } }
    $installed = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if ((Test-Path -LiteralPath $installed -PathType Leaf) -and (Test-Python $installed @())) {
        return @{ Program = $installed; Options = @() }
    }
    $python = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue).Source
    if (Test-Python $python @()) { return @{ Program = $python; Options = @() } }
}

try {
    if (!(Test-Path -LiteralPath $manifest -PathType Leaf) -or (Get-Item -LiteralPath $manifest).Length -eq 0) {
        throw 'Brak wymagane-pliki.txt. Rozpakuj ponownie cały Stan-PC.zip.'
    }
    $missing = @(foreach ($name in (Get-Content -LiteralPath $manifest)) {
        if (!$name) { continue }
        $file = Get-Item -LiteralPath (Join-Path $root $name) -ErrorAction SilentlyContinue
        if (!$file -or $file.PSIsContainer -or $file.Length -eq 0) { $name }
    })
    if ($missing.Count) {
        throw ("Brakujące lub puste pliki Stan PC. Rozpakuj ponownie cały ZIP: " + ($missing -join ', '))
    }

    $local = Join-Path $root '.venv\Scripts\python.exe'
    if ((Test-Path -LiteralPath $local -PathType Leaf) -and (Test-Python $local @())) {
        $python = @{ Program = $local; Options = @() }
    } else {
        $python = Find-Python
    }
    if (!$python) {
        $winget = (Get-Command winget.exe -CommandType Application -ErrorAction SilentlyContinue).Source
        if (!$winget) {
            throw 'Brak Python i WinGet. Zainstaluj App Installer ze sklepu Microsoft albo Python 3.12 z https://www.python.org/downloads/windows/ i ponów instalację.'
        }
        Write-Host 'Instaluję Python 3.12 dla bieżącego użytkownika przez WinGet.'
        & $winget install --id Python.Python.3.12 --exact --source winget --scope user --no-upgrade
        $python = Find-Python
        if (!$python) { throw 'WinGet nie udostępnił działającego Pythona. Sprawdź komunikat powyżej.' }
    }

    $options = $python.Options
    $program = $python.Program
    & $program @options -X utf8 (Join-Path $root 'instalacja.py')
    exit $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
