[CmdletBinding()]
param(
    [switch]$Lan,
    [switch]$NoLan,
    [ValidateRange(1, 65535)]
    [int]$Port = 8080
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSCommandPath
$null = Set-Location -LiteralPath $root
$application = Join-Path $root "TungLamAprilTag.exe"
$config = Join-Path $root "config\monitoring.toml"
$ffmpegDirectory = Join-Path $root "bin"

function Convert-SecureTextToPlainText {
    param([Security.SecureString]$Value)

    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Value)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

if (-not (Test-Path -LiteralPath $application -PathType Leaf)) {
    throw "Khong tim thay TungLamAprilTag.exe. Hay giai nen day du ban phat hanh."
}
if (-not (Test-Path -LiteralPath $config -PathType Leaf)) {
    throw "Khong tim thay config\monitoring.toml. Hay khoi phuc file cau hinh mau."
}

$webUiToken = Convert-SecureTextToPlainText (Read-Host "Mat khau WebUI" -AsSecureString)
if ([string]::IsNullOrWhiteSpace($webUiToken)) {
    throw "Mat khau WebUI khong duoc de trong."
}
$cameraAdminToken = Convert-SecureTextToPlainText (Read-Host "Mat khau quan tri camera" -AsSecureString)
if ([string]::IsNullOrWhiteSpace($cameraAdminToken)) {
    throw "Mat khau quan tri camera khong duoc de trong."
}
if ($cameraAdminToken -ceq $webUiToken) {
    throw "Mat khau quan tri he thong phai khac mat khau van hanh."
}

$env:APRILTAG_WEBUI_TOKEN = $webUiToken
$env:APRILTAG_CAMERA_ADMIN_TOKEN = $cameraAdminToken
$env:Path = "$ffmpegDirectory;$env:Path"
$enableLan = ($Lan -or -not $NoLan)
$bind = if ($enableLan) { "0.0.0.0" } else { "127.0.0.1" }
$url = "http://127.0.0.1:$Port"

Write-Host "Dang khoi dong WebUI tai $url"
if ($enableLan) {
    Write-Host "Che do LAN dang bat. Dien thoai cung mang mo http://IP-MAY-TINH:$Port"
}

$process = Start-Process -FilePath $application -ArgumentList @(
    "--config", $config,
    "--bind", $bind,
    "--port", $Port,
    "--log-level", "INFO"
) -NoNewWindow -PassThru

try {
    for ($attempt = 0; $attempt -lt 25 -and -not $process.HasExited; $attempt++) {
        if (Test-NetConnection -ComputerName "127.0.0.1" -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue) {
            Start-Process $url
            break
        }
        Start-Sleep -Milliseconds 200
    }
    Wait-Process -InputObject $process
}
finally {
    if (-not $process.HasExited) {
        Stop-Process -Id $process.Id -Force
    }
}
