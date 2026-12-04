param(
    [string]$Address,
    [string]$SshUser,
    [string]$RemoteDirectory = 'RemoteHwinfo',
    [switch]$ReplaceCertificate
)

$ErrorActionPreference = 'Stop'
if (!$Address) { $Address = Read-Host 'Adres IPv4 Ubuntu' }
if (!$SshUser) { $SshUser = Read-Host 'Uzytkownik SSH na Ubuntu' }
$ip = $null
if ($Address -notmatch '^(\d{1,3}\.){3}\d{1,3}$' -or
    ![Net.IPAddress]::TryParse($Address, [ref]$ip) -or $ip.ToString() -ne $Address) {
    throw 'Podaj poprawny adres IPv4 Ubuntu.'
}
if ($SshUser -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*[$]?$') {
    throw 'Podaj login lokalnego konta Ubuntu.'
}
$target = "$SshUser@$Address"
$ssh = (Get-Command ssh.exe -CommandType Application).Source
$scp = (Get-Command scp.exe -CommandType Application).Source

function Find-Mkcert {
    $application = Get-Command mkcert.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($application) { return $application.Source }
    foreach ($directory in @($env:LOCALAPPDATA, $env:ProgramFiles)) {
        if (!$directory) { continue }
        $relative = if ($directory -eq $env:LOCALAPPDATA) {
            'Microsoft\WinGet\Links\mkcert.exe'
        } else {
            'WinGet\Links\mkcert.exe'
        }
        $link = Join-Path $directory $relative
        if (Test-Path -LiteralPath $link -PathType Leaf) { return $link }
    }
}

$mkcert = Find-Mkcert
if (!$mkcert) {
    if (!(Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'Zainstaluj mkcert lub WinGet (App Installer) i uruchom skrypt ponownie.'
    }
    & winget.exe install --id FiloSottile.mkcert --exact --source winget
    if ($LASTEXITCODE -ne 0) { throw 'WinGet nie zainstalowal mkcert.' }
    $mkcert = Find-Mkcert
    if (!$mkcert) { throw 'Otworz nowy PowerShell i uruchom skrypt ponownie, aby odswiezyc PATH.' }
}

$token = [Guid]::NewGuid().ToString('N')
$localStage = Join-Path $env:TEMP "stan-pc-$token"
$remoteStage = ".stan-pc-tls-$token"
$certificate = Join-Path $localStage 'panel.pem'
$privateKey = Join-Path $localStage 'panel-key.pem'
$directory64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($RemoteDirectory))
$replace = if ($ReplaceCertificate) { 'yes' } else { 'no' }

$bootstrap = @'
set -eu
project=$(printf '%s' "$1" | base64 -d)
stage="$HOME/$2"
trap 'rm -rf -- "$stage"' EXIT
cd "$HOME"
if [ ! -e "$project" ]; then
    git clone -- https://github.com/kitamo1981/RemoteHwinfo.git "$project" </dev/null
fi
cd -- "$project"
case "$(git remote get-url origin)" in
    https://github.com/kitamo1981/RemoteHwinfo|https://github.com/kitamo1981/RemoteHwinfo.git|git@github.com:kitamo1981/RemoteHwinfo.git) ;;
    *) printf '%s\n' 'Wybrany katalog nie jest klonem RemoteHwinfo.' >&2; exit 1 ;;
esac
if [ "$(git branch --show-current)" != main ]; then
    printf '%s\n' 'Przed instalacja przelacz RemoteHwinfo na galaz main.' >&2
    exit 1
fi
git pull --ff-only </dev/null
bash ./instaluj-terminal-ssh.sh "$3" "$stage" "$4" </dev/tty
'@
$script64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($bootstrap -replace "`r", '') + "`n"))

New-Item -ItemType Directory -Path $localStage | Out-Null
try {
    Write-Host 'Przygotowuje certyfikat HTTPS zaufany na tym komputerze.'
    & $mkcert -install
    if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie zainstalowac lokalnego urzedu certyfikacji.' }
    & $mkcert -cert-file $certificate -key-file $privateKey $Address
    if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie utworzyc certyfikatu HTTPS.' }

    Write-Host 'Sprawdzam polaczenie SSH z Ubuntu.'
    & $ssh -o StrictHostKeyChecking=ask $target "umask 077; mkdir -- $remoteStage"
    if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie przygotowac katalogu na Ubuntu.' }

    & $scp -o StrictHostKeyChecking=yes $certificate $privateKey "${target}:${remoteStage}/"
    if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie przeslac certyfikatu i klucza przez SSH.' }

    Write-Host 'Instaluje lub aktualizuje usluge stan-pc na Ubuntu.'
    & $ssh -t -o StrictHostKeyChecking=yes $target "printf %s $script64 | base64 -d | bash -s -- $directory64 $remoteStage $Address $replace"
    if ($LASTEXITCODE -ne 0) { throw 'Konfiguracja na Ubuntu nie powiodla sie. Sprawdz komunikat SSH.' }

    $url = "https://${Address}:8780/"
    $state = & curl.exe --silent --show-error --fail --retry 4 --retry-connrefused --max-time 8 "${url}api/terminal/state"
    if ($LASTEXITCODE -ne 0 -or !(($state | ConvertFrom-Json).enabled)) {
        throw "Nie udalo sie potwierdzic gotowosci terminala pod $url."
    }
    Write-Host "Terminal SSH jest gotowy pod $url"
    Start-Process $url
} finally {
    Remove-Item -LiteralPath $localStage -Recurse -Force
}
