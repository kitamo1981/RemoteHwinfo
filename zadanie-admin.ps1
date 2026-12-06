param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Run,
    [switch]$SetAutostart,
    [switch]$RemoveAutostart,
    [switch]$Provision,
    [string]$TargetUser,
    [string]$TargetSid,
    [string]$ConfigPath,
    [string]$BindAddress
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$taskName = 'Stan PC'
$autostartTaskName = 'Stan PC Autostart'
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'

function Test-IsAdmin {
    $principal = [Security.Principal.WindowsPrincipal]::new(
        [Security.Principal.WindowsIdentity]::GetCurrent()
    )
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-Elevated([string[]]$Switches, [hashtable]$NamedArgs = @{}) {
    $path = $PSCommandPath.Replace("'", "''")
    $parts = @("& '$path'")
    foreach ($sw in $Switches) {
        $parts += "-$sw"
    }
    foreach ($key in $NamedArgs.Keys) {
        $val = $NamedArgs[$key]
        if ($null -ne $val -and "$val" -ne '') {
            $escaped = ("$val").Replace("'", "''")
            $parts += "-$key '$escaped'"
        }
    }
    $expr = $parts -join ' '
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($expr))
    $proc = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded"
    if ($proc.ExitCode -ne 0) {
        throw "Operacja w Harmonogramie Zadan nie powiodla sie (kod $($proc.ExitCode))."
    }
}

function Test-TaskMatchesCurrentDir([string]$Name) {
    $existing = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (!$existing) { return $false }
    $act = $existing.Actions | Select-Object -First 1
    if (!$act -or !$act.WorkingDirectory -or !$act.Execute) { return $false }
    $expectedDir = $root.TrimEnd('\')
    $actualDir = $act.WorkingDirectory.TrimEnd('\')
    return ($actualDir -ieq $expectedDir) -and ($act.Execute -ieq $pythonw)
}

function Register-StanPcTask([string]$Name, [string]$Arguments, [bool]$AtLogon, [string]$User, [string]$Sid) {
    if (!(Test-Path -LiteralPath $pythonw -PathType Leaf)) {
        throw "Brak $pythonw. Uruchom najpierw instalacje Pythona."
    }
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument $Arguments -WorkingDirectory $root
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew `
        -Priority 5

    $params = @{
        TaskName  = $Name
        Action    = $action
        Principal = $principal
        Settings  = $settings
        Force     = $true
    }
    if ($AtLogon) {
        $params['Trigger'] = New-ScheduledTaskTrigger -AtLogOn -User $User
    }
    Register-ScheduledTask @params | Out-Null

    # Grant the target user Read + Execute on this exact pre-registered task so Uruchom.cmd
    # can start it without a UAC prompt, while keeping Write/Modify restricted to Administrators.
    if ($Sid) {
        $service = New-Object -ComObject 'Schedule.Service'
        $service.Connect()
        $folder = $service.GetFolder('\')
        $task = $folder.GetTask($Name)
        $sddl = $task.GetSecurityDescriptor(4)
        $ace = "(A;;GRGX;;;$Sid)"
        if ($sddl -notlike "*;$Sid)*") {
            $task.SetSecurityDescriptor($sddl + $ace, 0)
        }
    }
}

if ($Run) {
    if (!(Test-TaskMatchesCurrentDir $taskName)) { exit 1 }
    & schtasks.exe /Run /TN $taskName >$null 2>&1
    exit $LASTEXITCODE
}

if ($Install) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $user = if ($TargetUser) { $TargetUser } else { $identity.Name }
    $sid = if ($TargetSid) { $TargetSid } else { $identity.User.Value }
    if (!$Provision -and (Test-TaskMatchesCurrentDir $taskName)) {
        Write-Host "Zadanie Harmonogramu Zadan '$taskName' jest juz skonfigurowane dla tego katalogu."
        exit 0
    }
    if ($Provision -or (Test-IsAdmin)) {
        Register-StanPcTask -Name $taskName -Arguments '-X utf8 windows_tray.py' -AtLogon $false -User $user -Sid $sid
        Write-Host "Zarejestrowano zadanie Harmonogramu Zadan '$taskName' (uruchamianie jako administrator bez okna UAC)."
    } else {
        Invoke-Elevated -Switches @('Install', 'Provision') -NamedArgs @{ TargetUser = $user; TargetSid = $sid }
    }
    exit 0
}

if ($SetAutostart) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $user = if ($TargetUser) { $TargetUser } else { $identity.Name }
    $sid = if ($TargetSid) { $TargetSid } else { $identity.User.Value }
    $argParts = @('-X', 'utf8', 'windows_tray.py', '--start-hidden')
    if ($ConfigPath) { $argParts += @('--config', "`"$ConfigPath`"") }
    if ($BindAddress) { $argParts += @('--bind', $BindAddress) }
    $argString = $argParts -join ' '
    if ($Provision -or (Test-IsAdmin)) {
        Register-StanPcTask -Name $autostartTaskName -Arguments $argString -AtLogon $true -User $user -Sid $sid
    } else {
        $named = @{ TargetUser = $user; TargetSid = $sid }
        if ($ConfigPath) { $named['ConfigPath'] = $ConfigPath }
        if ($BindAddress) { $named['BindAddress'] = $BindAddress }
        Invoke-Elevated -Switches @('SetAutostart', 'Provision') -NamedArgs $named
    }
    exit 0
}

if ($RemoveAutostart) {
    if ($Provision -or (Test-IsAdmin)) {
        Unregister-ScheduledTask -TaskName $autostartTaskName -Confirm:$false -ErrorAction SilentlyContinue
    } else {
        Invoke-Elevated -Switches @('RemoveAutostart', 'Provision')
    }
    exit 0
}

if ($Uninstall) {
    if ($Provision -or (Test-IsAdmin)) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $autostartTaskName -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Usunieto zadania Harmonogramu Zadan Stan PC."
    } else {
        Invoke-Elevated -Switches @('Uninstall', 'Provision')
    }
    exit 0
}
