param(
    [string]$Address,
    [string]$SshUser,
    [string]$RemoteDirectory = 'RemoteHwinfo',
    [switch]$ReplaceCertificate,
    [switch]$VerifyOnly
)

$ErrorActionPreference = 'Stop'
if (!$Address) { $Address = Read-Host 'Adres IPv4 Ubuntu' }
$ip = $null
if ($Address -notmatch '^(\d{1,3}\.){3}\d{1,3}$' -or
    ![Net.IPAddress]::TryParse($Address, [ref]$ip) -or $ip.ToString() -ne $Address) {
    throw 'Podaj poprawny adres IPv4 Ubuntu.'
}
function Open-TerminalDashboard([string]$HostAddress) {
    $url = "https://${HostAddress}:8780/"
    # mkcert does not publish revocation lists. Schannel still validates trust and the host name.
    $state = & curl.exe --silent --show-error --fail --ssl-revoke-best-effort --retry 4 --retry-connrefused --max-time 8 "${url}api/terminal/state"
    if ($LASTEXITCODE -ne 0 -or !(($state | ConvertFrom-Json).enabled)) {
        throw "Nie udalo sie potwierdzic gotowosci terminala pod $url."
    }
    Write-Host "Terminal SSH jest gotowy pod $url"
    Start-Process $url
}

if ($VerifyOnly) {
    Open-TerminalDashboard $Address
    return
}

if (!$SshUser) { $SshUser = Read-Host 'Uzytkownik SSH na Ubuntu' }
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

function Get-PortableMkcert([string]$Directory) {
    $platform = $env:PROCESSOR_ARCHITEW6432
    if (!$platform) { $platform = $env:PROCESSOR_ARCHITECTURE }
    # The SHA-256 values match the WinGet manifest for FiloSottile.mkcert 1.4.4.
    switch ($platform) {
        'AMD64' {
            $architecture = 'amd64'
            $expected = 'D2660B50A9ED59EADA480750561C96ABC2ED4C9A38C6A24D93E30E0977631398'
        }
        'ARM64' {
            $architecture = 'arm64'
            $expected = '793747256C562622D40127C8080DF26ADD2FB44C50906CE9DB63B42A5280582E'
        }
        default { throw "Brak przenosnego mkcert dla architektury '$platform'." }
    }
    $path = Join-Path $Directory 'mkcert.exe'
    $url = "https://github.com/FiloSottile/mkcert/releases/download/v1.4.4/mkcert-v1.4.4-windows-$architecture.exe"
    Write-Host 'Pobieram przenosne mkcert z oficjalnego wydania.'
    & curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-time 60 --output $path $url
    if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie pobrac przenosnego mkcert.' }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $expected) {
        throw 'Suma SHA-256 pobranego mkcert nie zgadza sie z manifestem.'
    }
    return $path
}

$mkcert = Find-Mkcert
if (!$mkcert) {
    $elevated = $false
    if ($env:OS -eq 'Windows_NT') {
        $principal = [Security.Principal.WindowsPrincipal]::new(
            [Security.Principal.WindowsIdentity]::GetCurrent()
        )
        $elevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    }
    if (!$elevated -and (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        & winget.exe install --id FiloSottile.mkcert --exact --source winget
        if ($LASTEXITCODE -eq 0) { $mkcert = Find-Mkcert }
    }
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
    if (!$mkcert) { $mkcert = Get-PortableMkcert $localStage }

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

    Open-TerminalDashboard $Address
} finally {
    Remove-Item -LiteralPath $localStage -Recurse -Force
}
