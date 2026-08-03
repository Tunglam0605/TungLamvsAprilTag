[CmdletBinding()]
param(
    [switch]$IncludeLocalConfig,
    [switch]$IncludeTagLibrary,
    [switch]$NoZip,
    [string]$FfmpegPath
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$releaseDirectory = Join-Path $projectRoot "dist"
$releaseId = Get-Date -Format "yyyyMMdd-HHmmss"
$packageName = "TungLamAprilTag-windows-x64-$releaseId"
$portableDirectory = Join-Path $releaseDirectory $packageName
$workDirectory = Join-Path $projectRoot "build\portable\$releaseId"
$pyInstallerDirectory = Join-Path $projectRoot "build\portable-dist\$releaseId"

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Khong tim thay .venv\Scripts\python.exe. Tao moi truong build truoc khi dong goi."
}

& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) {
    throw "Chua co PyInstaller. Chay: .\.venv\Scripts\python.exe -m pip install -e '.[build]'"
}

if ([string]::IsNullOrWhiteSpace($FfmpegPath)) {
    $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($null -eq $ffmpeg) {
        throw "Khong tim thay ffmpeg.exe. Cai FFmpeg tren may build hoac dung -FfmpegPath."
    }
    $FfmpegPath = $ffmpeg.Source
}

$ffmpegItem = Get-Item -LiteralPath $FfmpegPath
if ($ffmpegItem.LinkType -eq "SymbolicLink" -and $ffmpegItem.Target) {
    $FfmpegPath = $ffmpegItem.Target[0]
}
if (-not (Test-Path -LiteralPath $FfmpegPath -PathType Leaf)) {
    throw "Khong tim thay ffmpeg.exe tai $FfmpegPath"
}

& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --name "TungLamAprilTag" `
    --paths (Join-Path $projectRoot "src") `
    --distpath $pyInstallerDirectory `
    --workpath $workDirectory `
    --specpath $workDirectory `
    --add-data "$(Join-Path $projectRoot 'src\tunglam_apriltag\web_assets');tunglam_apriltag\web_assets" `
    --collect-all pupil_apriltags `
    --collect-binaries cv2 `
    --hidden-import pupil_apriltags `
    (Join-Path $projectRoot "src\tunglam_apriltag\webui.py")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build that bai."
}

Copy-Item -LiteralPath (Join-Path $pyInstallerDirectory "TungLamAprilTag") -Destination $portableDirectory -Recurse -Force

$directories = @(
    (Join-Path $portableDirectory "config"),
    (Join-Path $portableDirectory "data"),
    (Join-Path $portableDirectory "bin")
)
foreach ($directory in $directories) {
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
}

$localConfig = Join-Path $projectRoot "config\monitoring.toml"
$exampleConfig = Join-Path $projectRoot "config\monitoring.example.toml"
$destinationConfig = Join-Path $portableDirectory "config\monitoring.toml"
if ($IncludeLocalConfig -and (Test-Path -LiteralPath $localConfig -PathType Leaf)) {
    Copy-Item -LiteralPath $localConfig -Destination $destinationConfig -Force
    Write-Warning "Da dua cau hinh cuc bo vao ban phat hanh. File nay co the chua mat khau RTSP."
}
else {
    Copy-Item -LiteralPath $exampleConfig -Destination $destinationConfig -Force
}

Copy-Item -LiteralPath (Join-Path $projectRoot "packaging\Chay-WebUI.cmd") -Destination $portableDirectory -Force
Copy-Item -LiteralPath (Join-Path $projectRoot "packaging\Chay-WebUI.ps1") -Destination $portableDirectory -Force
Copy-Item -LiteralPath (Join-Path $projectRoot "packaging\HUONG_DAN_CHAY.txt") -Destination $portableDirectory -Force
Copy-Item -LiteralPath $FfmpegPath -Destination (Join-Path $portableDirectory "bin\ffmpeg.exe") -Force
$ffprobePath = Join-Path (Split-Path -Parent $FfmpegPath) "ffprobe.exe"
if (Test-Path -LiteralPath $ffprobePath -PathType Leaf) {
    Copy-Item -LiteralPath $ffprobePath -Destination (Join-Path $portableDirectory "bin\ffprobe.exe") -Force
}
else {
    Write-Warning "Khong tim thay ffprobe.exe. Ban phat hanh van chay nhung khong tu dong ha do phan giai RTSP."
}
if ($IncludeTagLibrary) {
    $tagDirectory = Join-Path $portableDirectory "tags"
    New-Item -ItemType Directory -Path $tagDirectory -Force | Out-Null
    $tagSource = Join-Path $projectRoot "img\apriltag-imgs"
    $tagDestination = Join-Path $tagDirectory "apriltag-imgs"
    & robocopy $tagSource $tagDestination /E /XD .git /NFL /NDL /NJH /NJS /NC /NS
    if ($LASTEXITCODE -gt 7) {
        throw "Khong the sao chep thu vien anh AprilTag. Robocopy exit code: $LASTEXITCODE"
    }
}
Copy-Item -LiteralPath (Join-Path $projectRoot "LICENSE") -Destination $portableDirectory -Force

$zipPath = Join-Path $releaseDirectory "$packageName.zip"
if (-not $NoZip) {
    for ($attempt = 1; $attempt -le 10; $attempt++) {
        try {
            Compress-Archive -LiteralPath $portableDirectory -DestinationPath $zipPath -CompressionLevel Optimal -Force
            break
        }
        catch {
            if ($attempt -eq 10) {
                throw
            }
            Start-Sleep -Seconds 2
        }
    }
}

Write-Host "Da tao ban di dong: $portableDirectory"
if (-not $NoZip) {
    Write-Host "File de chuyen sang may khac: $zipPath"
}
if (-not $IncludeTagLibrary) {
    Write-Host "Khong kem toan bo anh de in. Dung -IncludeTagLibrary neu can."
}
