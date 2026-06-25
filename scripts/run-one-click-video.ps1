param(
    [string] $ContentJson = "samples\sample-content.json",
    [string] $OutputRoot = "",
    [string] $VoiceProfileName = "",
    [string] $VoiceboxRoot = "",
    [string] $VoiceboxApi = "http://127.0.0.1:3847/api/voicebox",
    [int] $TargetDuration = 45,
    [double] $VoiceSpeed = 1.0,
    [switch] $SkipPpt,
    [switch] $SkipVoice,
    [switch] $SkipComposer
)

$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$ContentPath = Resolve-Path -LiteralPath (Join-Path $Root $ContentJson)
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$NotebookLmExe = Join-Path $Root ".venv\Scripts\notebooklm.exe"
$Runner = Join-Path $Root "skills\wenan-one-click-video\scripts\run_one_click_video.py"

function Resolve-FirstExistingPath {
    param([string[]] $Candidates)
    foreach ($candidate in $Candidates) {
        if (-not $candidate) { continue }
        if (Test-Path -LiteralPath $candidate) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    return ""
}

function Set-PortableVenvConfig {
    param(
        [string] $VenvRoot,
        [string] $RuntimePython
    )
    if (-not (Test-Path -LiteralPath $RuntimePython)) { return }
    $VenvPythonPath = Join-Path $VenvRoot "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPythonPath)) { return }
    $RuntimeRoot = Split-Path -Parent $RuntimePython
    $RuntimeVersion = (& $RuntimePython -c "import sys; print('.'.join(map(str, sys.version_info[:3])))").Trim()
    $ConfigLines = @(
        "home = $RuntimeRoot",
        "include-system-site-packages = false",
        "version = $RuntimeVersion",
        "executable = $RuntimePython",
        "command = $RuntimePython -m venv $VenvRoot"
    )
    [System.IO.File]::WriteAllLines(
        (Join-Path $VenvRoot "pyvenv.cfg"),
        $ConfigLines,
        [System.Text.UTF8Encoding]::new($false)
    )
}

if (-not $OutputRoot.Trim()) {
    $OutputRoot = Join-Path $Root "outputs"
}

$VoiceboxRootPath = Resolve-FirstExistingPath @(
    $VoiceboxRoot,
    $env:VOICEBOX_PACKAGE_ROOT,
    (Join-Path $Root "..\voicebox-local-synthesis-no-env-deps"),
    (Join-Path $Root "voicebox-local-synthesis-no-env-deps")
)
if (-not $VoiceboxRootPath) {
    throw "Voicebox runtime was not found. Pass -VoiceboxRoot or set VOICEBOX_PACKAGE_ROOT."
}

$BundledPython = Join-Path $VoiceboxRootPath "python-runtime\python.exe"
Set-PortableVenvConfig -VenvRoot (Join-Path $Root ".venv") -RuntimePython $BundledPython

$env:PATH = "$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:PATH"
$env:NOTEBOOKLM_EXE = $NotebookLmExe
$env:NOTEBOOKLM_PPT_SERVER = Join-Path $Root "skills\notebooklm-ppt-studio\scripts\server.py"
$env:VOICEBOX_PACKAGE_ROOT = $VoiceboxRootPath
$env:VOICEBOX_START_SCRIPT = Join-Path $VoiceboxRootPath "scripts\start.ps1"
$env:VOICEBOX_API = $VoiceboxApi
$env:VIDEO_COMPOSER_BUILD = Join-Path $Root "skills\video-auto-composer\scripts\build_video.py"
$env:ONE_CLICK_OUTPUT_ROOT = $OutputRoot
$env:ONE_CLICK_VISUAL_ENGINE = "local"
$env:VAC_WHISPER_MODEL = "base"
$env:VAC_WHISPER_DEVICE = "cpu"
$env:VAC_WHISPER_COMPUTE_TYPE = "int8"

if ($VoiceProfileName.Trim()) {
    $env:ONE_CLICK_VOICE_PROFILE_NAME = $VoiceProfileName
}

$argsList = @(
    $Runner,
    "--content-json", $ContentPath,
    "--output-root", $OutputRoot,
    "--target-duration", "$TargetDuration",
    "--speed-factor", "$VoiceSpeed"
)

if ($SkipPpt) { $argsList += "--skip-ppt" }
if ($SkipVoice) { $argsList += "--skip-voice" }
if ($SkipComposer) { $argsList += "--skip-composer" }
if ($VoiceProfileName.Trim()) { $argsList += @("--voice-profile-name", $VoiceProfileName) }

& $Python @argsList
