param([switch]$Provision)

$ErrorActionPreference = 'Stop'
if ($Provision) {
    $service = Get-Service -Name sshd -ErrorAction SilentlyContinue
    if (!$service) {
        Add-WindowsCapability -Online -Name 'OpenSSH.Server~~~~0.0.1.0' | Out-Null
        $inbound = Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue
        if ($inbound) { $inbound | Disable-NetFirewallRule | Out-Null }
        $sshConfig = 'HKLM:\SOFTWARE\OpenSSH'
        $defaultShell = Get-ItemProperty -Path $sshConfig -Name DefaultShell -ErrorAction SilentlyContinue
        if (!$defaultShell) {
            New-Item -Path $sshConfig -Force | Out-Null
            $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            New-ItemProperty -Path $sshConfig -Name DefaultShell -PropertyType String -Value $shell -Force | Out-Null
        }
        Set-Service -Name sshd -StartupType Automatic
    }
    Start-Service sshd
    if (!(Get-NetFirewallRule -Name 'RemoteHwinfo-LAN' -ErrorAction SilentlyContinue)) {
        $rule = @{
            Name = 'RemoteHwinfo-LAN'
            DisplayName = 'RemoteHwinfo LAN'
            Direction = 'Inbound'
            Protocol = 'TCP'
            LocalPort = 8780
            Profile = 'Private'
            RemoteAddress = 'LocalSubnet'
            Action = 'Allow'
        }
        New-NetFirewallRule @rule | Out-Null
    }
    return
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$helper = Join-Path $PSScriptRoot 'terminal_tls.py'
& $python -X utf8 $helper --check-default
if ($LASTEXITCODE -eq 2) { return }
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$principal = [Security.Principal.WindowsPrincipal]::new(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    & $PSCommandPath -Provision
} else {
    $path = $PSCommandPath.Replace("'", "''")
    $command = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes("& '$path' -Provision"))
    $arguments = "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $command"
    $process = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList $arguments
    if ($process.ExitCode -ne 0) { throw 'Nie udalo sie przygotowac OpenSSH Server.' }
}
& $python -c "import socket; socket.create_connection(('127.0.0.1', 22), 3).close()"
if ($LASTEXITCODE -ne 0) { throw 'OpenSSH nie nasluchuje lokalnie na 127.0.0.1:22.' }
& $python -X utf8 $helper
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$ca = Join-Path $PSScriptRoot 'tls\root-ca.cer'
if (Test-Path -LiteralPath $ca -PathType Leaf) {
    $thumbprint = [Security.Cryptography.X509Certificates.X509Certificate2]::new($ca).Thumbprint
    if (!(Test-Path "Cert:\CurrentUser\Root\$thumbprint")) {
        Import-Certificate -FilePath $ca -CertStoreLocation 'Cert:\CurrentUser\Root' | Out-Null
    }
}
