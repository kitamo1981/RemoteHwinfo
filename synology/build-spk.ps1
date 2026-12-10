<#
.SYNOPSIS
    Buduje gotowy pakiet instalacyjny Synology DSM 7 (.spk) dla aplikacji Stan PC.
.DESCRIPTION
    Generuje ikony PNG (64x64, 72x72, 256x256), pakuje pliki aplikacji do package.tgz
    oraz tworzy finalny plik Stan-PC-Synology-DSM7.spk w formacie POSIX ustar
    z poprawnymi uprawnieniami Unix (0755/0644), zakonczeniami LF, extractsize i MD5 checksum.
#>
[CmdletBinding()]
param(
    [string]$Version = "2.3.0-0001",
    [string]$OutputPath = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$SynoDir = $PSScriptRoot
$IconsDir = Join-Path $SynoDir "icons"
if (-not $OutputPath) {
    $OutputPath = Join-Path (Split-Path $RepoRoot -Parent) "Stan-PC-Synology-DSM7.spk"
}

Add-Type -AssemblyName System.Drawing

function New-StanPcIcon {
    param([int]$Size, [string]$Path)
    $bmp = New-Object System.Drawing.Bitmap($Size, $Size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $g.Clear([System.Drawing.Color]::Transparent)

    $s = [float]$Size
    $pad = $s * 0.04
    $w = $s - 2 * $pad
    $r = $s * 0.20

    # Rounded dark PCB background tile
    $bgPath = New-Object System.Drawing.Drawing2D.GraphicsPath
    $bgPath.AddArc($pad, $pad, $r * 2, $r * 2, 180, 90)
    $bgPath.AddArc($pad + $w - $r * 2, $pad, $r * 2, $r * 2, 270, 90)
    $bgPath.AddArc($pad + $w - $r * 2, $pad + $w - $r * 2, $r * 2, $r * 2, 0, 90)
    $bgPath.AddArc($pad, $pad + $w - $r * 2, $r * 2, $r * 2, 90, 90)
    $bgPath.CloseFigure()

    $bgBrush = [System.Drawing.Drawing2D.LinearGradientBrush]::new(
        [System.Drawing.PointF]::new([float]$pad, [float]$pad),
        [System.Drawing.PointF]::new([float]($pad + $w), [float]($pad + $w)),
        [System.Drawing.Color]::FromArgb(255, 13, 24, 44),
        [System.Drawing.Color]::FromArgb(255, 6, 12, 24)
    )
    $g.FillPath($bgBrush, $bgPath)

    # Subtle outer neon border
    $borderPen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(190, 56, 189, 248), [float][Math]::Max(1.2, $s * 0.022))
    $g.DrawPath($borderPen, $bgPath)

    # Subtle PCB traces in corners
    $tracePen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(75, 56, 189, 248), [float][Math]::Max(1.0, $s * 0.015))
    $g.DrawLine($tracePen, [float]($s * 0.14), [float]($s * 0.22), [float]($s * 0.30), [float]($s * 0.22))
    $g.DrawLine($tracePen, [float]($s * 0.70), [float]($s * 0.78), [float]($s * 0.86), [float]($s * 0.78))

    # CPU package pins (4 per side)
    $pinPen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(220, 94, 234, 212), [float][Math]::Max(1.5, $s * 0.032))
    $pinPen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $pinPen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $pinOffsets = @(0.34, 0.446, 0.553, 0.66)
    foreach ($f in $pinOffsets) {
        $p = [float]($s * $f)
        # Top & Bottom pins
        $g.DrawLine($pinPen, $p, [float]($s * 0.15), $p, [float]($s * 0.24))
        $g.DrawLine($pinPen, $p, [float]($s * 0.76), $p, [float]($s * 0.85))
        # Left & Right pins
        $g.DrawLine($pinPen, [float]($s * 0.15), $p, [float]($s * 0.24), $p)
        $g.DrawLine($pinPen, [float]($s * 0.76), $p, [float]($s * 0.85), $p)
    }

    # Central microchip body
    $chipX = [float]($s * 0.25)
    $chipW = [float]($s * 0.50)
    $chipR = [float]($s * 0.075)
    $chipPath = New-Object System.Drawing.Drawing2D.GraphicsPath
    $chipPath.AddArc($chipX, $chipX, $chipR * 2, $chipR * 2, 180, 90)
    $chipPath.AddArc($chipX + $chipW - $chipR * 2, $chipX, $chipR * 2, $chipR * 2, 270, 90)
    $chipPath.AddArc($chipX + $chipW - $chipR * 2, $chipX + $chipW - $chipR * 2, $chipR * 2, $chipR * 2, 0, 90)
    $chipPath.AddArc($chipX, $chipX + $chipW - $chipR * 2, $chipR * 2, $chipR * 2, 90, 90)
    $chipPath.CloseFigure()

    $chipBrush = [System.Drawing.Drawing2D.LinearGradientBrush]::new(
        [System.Drawing.PointF]::new($chipX, $chipX),
        [System.Drawing.PointF]::new([float]($chipX + $chipW), [float]($chipX + $chipW)),
        [System.Drawing.Color]::FromArgb(255, 45, 29, 86),
        [System.Drawing.Color]::FromArgb(255, 16, 48, 74)
    )
    $g.FillPath($chipBrush, $chipPath)

    $chipBorder = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(245, 167, 139, 250), [float][Math]::Max(1.5, $s * 0.028))
    $g.DrawPath($chipBorder, $chipPath)

    # Telemetry pulse line across chip die
    $pts = [System.Drawing.PointF[]]@(
        [System.Drawing.PointF]::new([float]($s * 0.30), [float]($s * 0.53)),
        [System.Drawing.PointF]::new([float]($s * 0.40), [float]($s * 0.53)),
        [System.Drawing.PointF]::new([float]($s * 0.46), [float]($s * 0.37)),
        [System.Drawing.PointF]::new([float]($s * 0.53), [float]($s * 0.63)),
        [System.Drawing.PointF]::new([float]($s * 0.60), [float]($s * 0.46)),
        [System.Drawing.PointF]::new([float]($s * 0.70), [float]($s * 0.46))
    )
    $glowPen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(95, 56, 189, 248), [float][Math]::Max(3.0, $s * 0.085))
    $glowPen.LineJoin = [System.Drawing.Drawing2D.LineJoin]::Round
    $glowPen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $glowPen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $g.DrawLines($glowPen, $pts)

    $pulsePen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(255, 125, 249, 255), [float][Math]::Max(1.8, $s * 0.042))
    $pulsePen.LineJoin = [System.Drawing.Drawing2D.LineJoin]::Round
    $pulsePen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $pulsePen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $g.DrawLines($pulsePen, $pts)

    # Status LED dot (mint green)
    $dotR = [float]($s * 0.038)
    $dotBrush = [System.Drawing.SolidBrush]::new([System.Drawing.Color]::FromArgb(255, 52, 211, 153))
    $g.FillEllipse($dotBrush, [float]($s * 0.80 - $dotR), [float]($s * 0.16 - $dotR), $dotR * 2, $dotR * 2)

    $dir = Split-Path $Path -Parent
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $bmp.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png)

    $dotBrush.Dispose(); $pulsePen.Dispose(); $glowPen.Dispose()
    $chipBorder.Dispose(); $chipBrush.Dispose(); $chipPath.Dispose()
    $pinPen.Dispose(); $tracePen.Dispose(); $borderPen.Dispose()
    $bgBrush.Dispose(); $bgPath.Dispose(); $g.Dispose(); $bmp.Dispose()
}

# Pure POSIX ustar tar writer (no PAX headers, exact Unix modes, LF-safe, uid=0/gid=0)
$tarCs = @"
using System;
using System.IO;
using System.IO.Compression;
using System.Text;

public sealed class UstarWriter : IDisposable {
    private readonly Stream _out;
    private readonly bool _leaveOpen;

    public UstarWriter(Stream output, bool leaveOpen = false) {
        _out = output;
        _leaveOpen = leaveOpen;
    }

    public void AddDirectory(string path, int mode = 493, long mtime = 0) {
        string clean = Normalize(path);
        if (!clean.EndsWith("/")) clean += "/";
        WriteHeader(clean, 0, mode, (byte)'5', mtime);
    }

    public void AddFile(string path, byte[] data, int mode = 420, long mtime = 0) {
        string clean = Normalize(path);
        WriteHeader(clean, data.Length, mode, (byte)'0', mtime);
        if (data.Length > 0) {
            _out.Write(data, 0, data.Length);
            int pad = (512 - (data.Length % 512)) % 512;
            if (pad > 0) _out.Write(new byte[pad], 0, pad);
        }
    }

    private static string Normalize(string path) {
        string clean = path.Replace('\\', '/').TrimStart('/');
        if (clean.StartsWith("./")) clean = clean.Substring(2);
        return clean;
    }

    private void WriteHeader(string name, long size, int mode, byte typeFlag, long mtime) {
        byte[] header = new byte[512];
        string prefix = "";
        string shortName = name;
        if (Encoding.UTF8.GetByteCount(shortName) > 100) {
            int split = shortName.LastIndexOf('/');
            if (split > 0 && split < 155) {
                prefix = shortName.Substring(0, split);
                shortName = shortName.Substring(split + 1);
            }
        }
        if (Encoding.UTF8.GetByteCount(shortName) > 100 || Encoding.UTF8.GetByteCount(prefix) > 155) {
            throw new InvalidOperationException("Path too long for ustar: " + name);
        }
        PutString(header, 0, 100, shortName);
        PutOctal(header, 100, 8, mode);
        PutOctal(header, 108, 8, 0); // uid
        PutOctal(header, 116, 8, 0); // gid
        PutOctal(header, 124, 12, size);
        PutOctal(header, 136, 12, mtime > 0 ? mtime : DateTimeOffset.UtcNow.ToUnixTimeSeconds());
        for (int i = 148; i < 156; i++) header[i] = 32; // spaces for checksum calc
        header[156] = typeFlag;
        PutString(header, 257, 6, "ustar");
        header[262] = 0;
        header[263] = (byte)'0';
        header[264] = (byte)'0';
        PutString(header, 265, 32, "root");
        PutString(header, 297, 32, "root");
        PutOctal(header, 329, 8, 0); // devmajor
        PutOctal(header, 337, 8, 0); // devminor
        if (prefix.Length > 0) PutString(header, 345, 155, prefix);

        int sum = 0;
        for (int i = 0; i < 512; i++) sum += header[i];
        string chk = Convert.ToString(sum, 8).PadLeft(6, '0');
        for (int i = 0; i < 6; i++) header[148 + i] = (byte)chk[i];
        header[154] = 0;
        header[155] = 32;

        _out.Write(header, 0, 512);
    }

    private static void PutString(byte[] buf, int off, int len, string s) {
        byte[] bytes = Encoding.UTF8.GetBytes(s);
        int n = Math.Min(bytes.Length, len);
        Array.Copy(bytes, 0, buf, off, n);
    }

    private static void PutOctal(byte[] buf, int off, int len, long val) {
        string oct = Convert.ToString(val, 8).PadLeft(len - 1, '0');
        if (oct.Length > len - 1) oct = oct.Substring(oct.Length - (len - 1));
        for (int i = 0; i < oct.Length; i++) buf[off + i] = (byte)oct[i];
        buf[off + len - 1] = 0;
    }

    public void Dispose() {
        _out.Write(new byte[1024], 0, 1024); // two 512-byte zero blocks = EOF
        _out.Flush();
        if (!_leaveOpen) _out.Dispose();
    }
}
"@

if (-not ("UstarWriter" -as [type])) {
    Add-Type -TypeDefinition $tarCs
}

function Read-UnixBytes {
    param([string]$FilePath)
    $text = [System.IO.File]::ReadAllText($FilePath, [System.Text.Encoding]::UTF8)
    $text = $text.Replace("`r`n", "`n").Replace("`r", "`n")
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    return ,$utf8NoBom.GetBytes($text)
}

function Get-TextBytes {
    param([string]$Text)
    $clean = $Text.Replace("`r`n", "`n").Replace("`r", "`n")
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    return ,$utf8NoBom.GetBytes($clean)
}

# 1. Generate crisp DSM 7 icons (64x64, 72x72, 256x256)
$icon64 = Join-Path $IconsDir "PACKAGE_ICON.PNG"
$icon72 = Join-Path $IconsDir "icon_72.png"
$icon256 = Join-Path $IconsDir "PACKAGE_ICON_256.PNG"
New-StanPcIcon -Size 64 -Path $icon64
New-StanPcIcon -Size 72 -Path $icon72
New-StanPcIcon -Size 256 -Path $icon256

# 2. Collect application payload files from wymagane-pliki.txt
$manifestPath = Join-Path $RepoRoot "wymagane-pliki.txt"
$manifestFiles = @(Get-Content $manifestPath | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
$textExts = @(".py", ".js", ".css", ".html", ".json", ".txt", ".sh", ".sc", ".md")
$nowUnix = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

# 3. Build package.tgz in memory
$pkgTgzStream = New-Object System.IO.MemoryStream
$extractBytes = [long]0
$gzip = New-Object System.IO.Compression.GZipStream($pkgTgzStream, [System.IO.Compression.CompressionLevel]::Optimal, $true)
$pkgTar = New-Object UstarWriter($gzip, $true)

$pkgTar.AddDirectory("app", 0x1ED, $nowUnix)
$pkgTar.AddDirectory("app/vendor", 0x1ED, $nowUnix)
$pkgTar.AddDirectory("app/vendor/xterm", 0x1ED, $nowUnix)
$pkgTar.AddDirectory("port_conf", 0x1ED, $nowUnix)
$pkgTar.AddDirectory("ui", 0x1ED, $nowUnix)
$pkgTar.AddDirectory("ui/images", 0x1ED, $nowUnix)

foreach ($rel in $manifestFiles) {
    $normRel = $rel.Replace('\', '/')
    # Skip Windows-only desktop/admin scripts inside NAS package
    if ($normRel -in @("windows_tray.py", "windows_update.py", "zadanie-admin.ps1", "instaluj-host-ssh.ps1")) {
        continue
    }
    $full = Join-Path $RepoRoot $rel
    if (-not (Test-Path $full)) {
        throw "Brak pliku z wymagane-pliki.txt: $rel"
    }
    $ext = [System.IO.Path]::GetExtension($full).ToLowerInvariant()
    if ($ext -in $textExts -or $normRel -match "LICENSE") {
        $bytes = Read-UnixBytes $full
    } else {
        $bytes = [System.IO.File]::ReadAllBytes($full)
    }
    $mode = if ($ext -eq ".sh") { 0x1ED } else { 0x1A4 }
    $pkgTar.AddFile("app/$normRel", $bytes, $mode, $nowUnix)
    $extractBytes += [long]([Math]::Ceiling($bytes.Length / 4096.0) * 4096)
}

# Add port_conf/stan-pc.sc and ui/*
$scBytes = Read-UnixBytes (Join-Path $SynoDir "port_conf\stan-pc.sc")
$pkgTar.AddFile("port_conf/stan-pc.sc", $scBytes, 0x1A4, $nowUnix)
$extractBytes += 4096

$uiCfgBytes = Read-UnixBytes (Join-Path $SynoDir "ui\config")
$pkgTar.AddFile("ui/config", $uiCfgBytes, 0x1A4, $nowUnix)
$extractBytes += 4096

foreach ($pair in @(
    @("ui/images/icon_64.png", $icon64),
    @("ui/images/icon_72.png", $icon72),
    @("ui/images/icon_256.png", $icon256)
)) {
    $imgBytes = [System.IO.File]::ReadAllBytes($pair[1])
    $pkgTar.AddFile($pair[0], $imgBytes, 0x1A4, $nowUnix)
    $extractBytes += [long]([Math]::Ceiling($imgBytes.Length / 4096.0) * 4096)
}

$pkgTar.Dispose()
$gzip.Dispose()
$pkgTgzBytes = $pkgTgzStream.ToArray()
$pkgTgzStream.Dispose()

# 4. Compute MD5 checksum and extractsize (KB)
$md5 = [System.Security.Cryptography.MD5]::Create()
$hashBytes = $md5.ComputeHash($pkgTgzBytes)
$md5.Dispose()
$checksum = ($hashBytes | ForEach-Object { $_.ToString("x2") }) -join ""
$extractSizeKb = [int][Math]::Ceiling($extractBytes / 1024.0) + 512

$infoText = [System.IO.File]::ReadAllText((Join-Path $SynoDir "INFO.template"), [System.Text.Encoding]::UTF8)
$infoText = $infoText.Replace("@VERSION@", $Version).Replace("@EXTRACTSIZE@", "$extractSizeKb").Replace("@CHECKSUM@", $checksum)
$infoBytes = Get-TextBytes $infoText

# 5. Build outer .spk archive (uncompressed POSIX ustar tar)
$outDir = Split-Path $OutputPath -Parent
if ($outDir -and -not (Test-Path $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}
$spkStream = [System.IO.File]::Create($OutputPath)
$spkTar = New-Object UstarWriter($spkStream, $false)

$spkTar.AddFile("INFO", $infoBytes, 0x1A4, $nowUnix)
$spkTar.AddFile("LICENSE", (Read-UnixBytes (Join-Path $SynoDir "LICENSE")), 0x1A4, $nowUnix)
$spkTar.AddFile("PACKAGE_ICON.PNG", [System.IO.File]::ReadAllBytes($icon64), 0x1A4, $nowUnix)
$spkTar.AddFile("PACKAGE_ICON_256.PNG", [System.IO.File]::ReadAllBytes($icon256), 0x1A4, $nowUnix)
$spkTar.AddFile("package.tgz", $pkgTgzBytes, 0x1A4, $nowUnix)

$spkTar.AddDirectory("conf", 0x1ED, $nowUnix)
$spkTar.AddFile("conf/privilege", (Read-UnixBytes (Join-Path $SynoDir "conf\privilege")), 0x1A4, $nowUnix)
$spkTar.AddFile("conf/resource", (Read-UnixBytes (Join-Path $SynoDir "conf\resource")), 0x1A4, $nowUnix)

$spkTar.AddDirectory("scripts", 0x1ED, $nowUnix)
foreach ($scriptName in @("preinst", "postinst", "preuninst", "postuninst", "preupgrade", "postupgrade", "start-stop-status")) {
    $scriptBytes = Read-UnixBytes (Join-Path $SynoDir "scripts\$scriptName")
    $spkTar.AddFile("scripts/$scriptName", $scriptBytes, 0x1ED, $nowUnix)
}

$spkTar.Dispose()

$spkInfo = Get-Item $OutputPath
Write-Host ("Zbudowano pakiet Synology DSM 7: {0}" -f $spkInfo.FullName)
Write-Host ("  Wersja:      {0}" -f $Version)
Write-Host ("  Rozmiar SPK: {0:N2} MB ({1} bajtow)" -f ($spkInfo.Length / 1MB), $spkInfo.Length)
Write-Host ("  extractsize: {0} KB" -f $extractSizeKb)
Write-Host ("  checksum:    {0}" -f $checksum)
