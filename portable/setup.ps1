param(
    [string] $PythonExe = "",
    [switch] $InstallFfmpeg,
    [switch] $SkipBrowserInstall
)

$ErrorActionPreference = "Stop"

$PackageRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$AppRoot = Join-Path $PackageRoot "ai-fully-automatic"
if (-not (Test-Path -LiteralPath $AppRoot)) {
    $AppRoot = $PackageRoot
}

$VenvPython = Join-Path $AppRoot ".venv\Scripts\python.exe"
$Requirements = Join-Path $AppRoot "requirements-runtime.txt"
$FfmpegDir = Join-Path $PackageRoot "tools\ffmpeg\bin"
$PlaywrightBrowsers = Join-Path $PackageRoot "tools\ms-playwright"
$BundledPython = Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps\python-runtime\python.exe"

if (Test-Path -LiteralPath $FfmpegDir) {
    $env:PATH = "$FfmpegDir;$env:PATH"
}
$env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightBrowsers

function Resolve-Python {
    param([string] $Preferred)
    $candidates = @()
    if ($Preferred) { $candidates += $Preferred }
    if (Test-Path -LiteralPath $BundledPython) { $candidates += $BundledPython }
    $candidates += @("python", "py")
    foreach ($candidate in $candidates) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return ""
}

$Python = Resolve-Python $PythonExe
if (-not $Python) {
    throw "Python was not found. Install Python 3.11+ first, then run this script again."
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    & $Python -m venv (Join-Path $AppRoot ".venv")
}

if (Test-Path -LiteralPath $BundledPython) {
    $VenvRoot = Join-Path $AppRoot ".venv"
    $RuntimeRoot = Split-Path -Parent $BundledPython
    $RuntimeVersion = (& $BundledPython -c "import sys; print('.'.join(map(str, sys.version_info[:3])))").Trim()
    $ConfigLines = @(
        "home = $RuntimeRoot",
        "include-system-site-packages = false",
        "version = $RuntimeVersion",
        "executable = $BundledPython",
        "command = $BundledPython -m venv $VenvRoot"
    )
    [System.IO.File]::WriteAllLines(
        (Join-Path $VenvRoot "pyvenv.cfg"),
        $ConfigLines,
        [System.Text.UTF8Encoding]::new($false)
    )
}

& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r $Requirements
if (-not $SkipBrowserInstall) {
    New-Item -ItemType Directory -Force -Path $PlaywrightBrowsers | Out-Null
    & $VenvPython -m playwright install chromium
}

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    if ($InstallFfmpeg) {
        winget install --id Gyan.FFmpeg --source winget --accept-package-agreements --accept-source-agreements
    } else {
        Write-Warning "ffmpeg was not found in PATH. Put ffmpeg.exe/ffprobe.exe under tools\ffmpeg\bin, or re-run with -InstallFfmpeg."
    }
}

Write-Host ""
Write-Host "Setup complete."
Write-Host "Hotspot and publishing dependencies are installed."
Write-Host "Playwright browsers path: $PlaywrightBrowsers"
Write-Host "Start the web UI with:"
Write-Host "powershell -ExecutionPolicy Bypass -File `"$PackageRoot\start-web.ps1`""
