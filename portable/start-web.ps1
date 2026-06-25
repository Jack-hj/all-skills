param(
    [int] $Port = 3851,
    [string] $HostAddress = "127.0.0.1",
    [string] $ApiKey = "",
    [string] $OutputRoot = "",
    [switch] $NoBrowser
)

$ErrorActionPreference = "Stop"

$ScriptDir = (Resolve-Path $PSScriptRoot).Path
if ((Split-Path -Leaf $ScriptDir) -ieq "portable") {
    $PackageRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
} else {
    $PackageRoot = $ScriptDir
}
$AppRoot = Join-Path $PackageRoot "ai-fully-automatic"
if (-not (Test-Path -LiteralPath $AppRoot)) {
    $AppRoot = $PackageRoot
}

$VoiceboxCandidates = @(
    $env:VOICEBOX_PACKAGE_ROOT,
    (Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps"),
    (Join-Path (Split-Path -Parent $PackageRoot) "voicebox-local-synthesis-no-env-deps"),
    "D:\voicebox-local-synthesis-no-env-deps"
)
$VoiceboxRoot = $VoiceboxCandidates |
    Where-Object { $_ -and (Test-Path -LiteralPath $_) } |
    Select-Object -First 1
$FfmpegDir = Join-Path $PackageRoot "tools\ffmpeg\bin"
$PlaywrightBrowsers = Join-Path $PackageRoot "tools\ms-playwright"
$Python = Join-Path $AppRoot ".venv\Scripts\python.exe"
$VenvRoot = Join-Path $AppRoot ".venv"
$BundledPython = Join-Path $VoiceboxRoot "python-runtime\python.exe"
$Server = Join-Path $AppRoot "skills\wenan-one-click-video\scripts\server.py"

if ((Test-Path -LiteralPath $BundledPython) -and (Test-Path -LiteralPath $Python)) {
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

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Missing app virtual environment. Run portable\setup.ps1 first."
}
if (-not $VoiceboxRoot) {
    throw "Missing voicebox-local-synthesis-no-env-deps. Set VOICEBOX_PACKAGE_ROOT or place it beside the app."
}
$VoiceboxRoot = (Resolve-Path -LiteralPath $VoiceboxRoot).Path
if (-not $OutputRoot.Trim()) {
    $OutputRoot = Join-Path $PackageRoot "outputs"
}

New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null

if (Test-Path -LiteralPath $FfmpegDir) {
    $env:PATH = "$FfmpegDir;$env:PATH"
}
if (Test-Path -LiteralPath $PlaywrightBrowsers) {
    $env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightBrowsers
}
$env:PATH = "$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:PATH"
$env:VOICEBOX_PACKAGE_ROOT = $VoiceboxRoot
$env:VOICEBOX_START_SCRIPT = Join-Path $VoiceboxRoot "scripts\start.ps1"
$env:VOICEBOX_API = "http://127.0.0.1:3847/api/voicebox"
$env:VIDEO_COMPOSER_BUILD = Join-Path $AppRoot "skills\video-auto-composer\scripts\build_video.py"
$env:ONE_CLICK_OUTPUT_ROOT = $OutputRoot
$env:ONE_CLICK_VISUAL_ENGINE = "local"
$env:VAC_WHISPER_MODEL = "base"
$env:VAC_WHISPER_DEVICE = "cpu"
$env:VAC_WHISPER_COMPUTE_TYPE = "int8"
$env:WENAN_ONE_CLICK_VIDEO_PORT = "$Port"
$env:WENAN_ONE_CLICK_VIDEO_HOST = $HostAddress
if ($ApiKey.Trim()) {
    $env:ONE_CLICK_API_KEY = $ApiKey
} else {
    Remove-Item Env:ONE_CLICK_API_KEY -ErrorAction SilentlyContinue
}
$env:HF_HOME = Join-Path $PackageRoot "models\huggingface"
$env:HF_HUB_CACHE = Join-Path $env:HF_HOME "hub"

$BrowserHost = if ($HostAddress -in @("0.0.0.0", "::")) { "127.0.0.1" } else { $HostAddress }
$Url = "http://$BrowserHost`:$Port/"
if (-not $NoBrowser) {
    Start-Process $Url | Out-Null
}
& $Python $Server
