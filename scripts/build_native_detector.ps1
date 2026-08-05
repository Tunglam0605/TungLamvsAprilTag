param(
    [string]$Python = ".\.venv\Scripts\python.exe",
    [string]$Zig = ".\.tools\zig-0.16.0-clean\zig.exe"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = (Resolve-Path (Join-Path $projectRoot $Python)).Path
$zigPath = (Resolve-Path (Join-Path $projectRoot $Zig)).Path
$env:ZIG_GLOBAL_CACHE_DIR = Join-Path $projectRoot ".tools\zig-cache-global"
$env:ZIG_LOCAL_CACHE_DIR = Join-Path $projectRoot ".tools\zig-cache-local"
New-Item -ItemType Directory -Force -Path $env:ZIG_GLOBAL_CACHE_DIR | Out-Null
New-Item -ItemType Directory -Force -Path $env:ZIG_LOCAL_CACHE_DIR | Out-Null

$pythonInfo = & $pythonPath -c `
    "import json,sys,sysconfig; print(json.dumps({'include':sysconfig.get_path('include'),'libs':sys.base_prefix + r'\libs','suffix':sysconfig.get_config_var('EXT_SUFFIX'),'version':sysconfig.get_config_var('py_version_nodot')}))"
if ($LASTEXITCODE -ne 0) { throw "Khong doc duoc cau hinh Python." }
$info = $pythonInfo | ConvertFrom-Json

$source = Join-Path $projectRoot "native\native_detector.cpp"
$output = Join-Path $projectRoot ("src\tunglam_apriltag\detection\_native_detector" + $info.suffix)
$pythonLibrary = Join-Path $info.libs ("python" + $info.version + ".lib")

& $zigPath c++ `
    -target x86_64-windows-gnu `
    -std=c++17 `
    -O3 `
    -shared `
    -fno-exceptions `
    -fno-rtti `
    -nostdlib++ `
    -DNDEBUG `
    ("-I" + $info.include) `
    $pythonLibrary `
    $source `
    -o $output
if ($LASTEXITCODE -ne 0) { throw "Build native detector that bai." }

Write-Host "Da build: $output"
& $pythonPath -c "from tunglam_apriltag.detection import _native_detector; print('Native detector import OK:', _native_detector.__file__)"
if ($LASTEXITCODE -ne 0) { throw "Build xong nhung Python khong import duoc native detector." }
