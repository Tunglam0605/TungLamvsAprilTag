# ==============================================================================
# Script dong goi phat hanh cho Ubuntu Appliance (Chay tren Windows PowerShell)
# ==============================================================================
[CmdletBinding()]
param(
    [string]$Version = "0.9.0"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$distDir = Join-Path $projectRoot "dist"
$buildDir = Join-Path $projectRoot "build\ubuntu_release"
$packageName = "tunglam-apriltag-ubuntu-v$Version"
$stagingDir = Join-Path $buildDir $packageName
$tarGzOutput = Join-Path $distDir "$packageName.tar.gz"

Write-Host "==> [1/4] Chuan bi thu muc dong goi: $stagingDir" -ForegroundColor Cyan
if (Test-Path $stagingDir) {
    Remove-Item -Recurse -Force $stagingDir
}
New-Item -ItemType Directory -Force -Path $stagingDir | Out-Null
New-Item -ItemType Directory -Force -Path $distDir | Out-Null

# Dam bao da co file Wheel
$wheelPath = Join-Path $distDir "tunglam_apriltag-$Version-py3-none-any.whl"
if (-not (Test-Path $wheelPath)) {
    Write-Host "==> [2/4] Build Python wheel..." -ForegroundColor Cyan
    & "$projectRoot\.venv\Scripts\python.exe" -m build --wheel --outdir $distDir
}

Write-Host "==> [3/4] Sao chep cac file cau hinh, script cai dat va ma nguon..." -ForegroundColor Cyan
Copy-Item (Join-Path $projectRoot "packaging\install_ubuntu.sh") (Join-Path $stagingDir "install_ubuntu.sh")
Copy-Item (Join-Path $projectRoot "packaging\uninstall_ubuntu.sh") (Join-Path $stagingDir "uninstall_ubuntu.sh")
Copy-Item (Join-Path $projectRoot "packaging\README_UBUNTU.md") (Join-Path $stagingDir "README.md")
Copy-Item (Join-Path $projectRoot "requirements-production.lock") (Join-Path $stagingDir "requirements-production.lock")
Copy-Item (Join-Path $projectRoot "setup.py") (Join-Path $stagingDir "setup.py")
Copy-Item (Join-Path $projectRoot "pyproject.toml") (Join-Path $stagingDir "pyproject.toml")
Copy-Item $wheelPath (Join-Path $stagingDir "tunglam_apriltag-$Version-py3-none-any.whl")

# Copy thu muc native, config, systemd, scripts
Copy-Item (Join-Path $projectRoot "native") -Destination $stagingDir -Recurse
Copy-Item (Join-Path $projectRoot "config") -Destination $stagingDir -Recurse
Copy-Item (Join-Path $projectRoot "packaging\systemd") -Destination (Join-Path $stagingDir "systemd") -Recurse
Copy-Item (Join-Path $projectRoot "scripts") -Destination $stagingDir -Recurse

# Xoa cac file rinh rang trong thu muc staging
Get-ChildItem -Path $stagingDir -Include "__pycache__", "*.pyc" -Recurse -Force | Remove-Item -Recurse -Force

Write-Host "==> [4/4] Nen goi phat hanh sang $tarGzOutput..." -ForegroundColor Cyan
if (Test-Path $tarGzOutput) {
    Remove-Item -Force $tarGzOutput
}

# Su dung tar cua Windows (co san tren Windows 10/11)
Push-Location $buildDir
try {
    tar -czf $tarGzOutput $packageName
}
finally {
    Pop-Location
}

# Don dep thu muc staging tam
Remove-Item -Recurse -Force $buildDir

$fileSizeMb = [math]::Round((Get-Item $tarGzOutput).Length / 1MB, 2)
Write-Host ""
Write-Host "==========================================================================" -ForegroundColor Green
Write-Host "  DONG GOI THANH CONG BAN RELEASE CHO UBUNTU!" -ForegroundColor Green
Write-Host "==========================================================================" -ForegroundColor Green
Write-Host "  - File phat hanh: $tarGzOutput ($fileSizeMb MB)" -ForegroundColor Yellow
Write-Host "  - De trien khai tren may Ubuntu moi, chi can copy file nay va chay:" -ForegroundColor Yellow
Write-Host "      tar -xzf $packageName.tar.gz"
Write-Host "      cd $packageName"
Write-Host "      sudo ./install_ubuntu.sh"
Write-Host "==========================================================================" -ForegroundColor Green
