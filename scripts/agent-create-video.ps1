param(
    [string] $RequestJson = "samples\agent-request.json",
    [string] $OutputRoot = "",
    [string] $VoiceboxRoot = "",
    [string] $VoiceboxApi = "http://127.0.0.1:3847/api/voicebox",
    [string] $VoiceProfileName = "",
    [ValidateSet("direct", "http")]
    [string] $Mode = "direct",
    [string] $ServerUrl = "http://127.0.0.1:3851",
    [string] $ApiKey = "",
    [int] $TargetDuration = 0,
    [double] $VoiceSpeed = 0,
    [int] $TimeoutSeconds = 7200,
    [switch] $Wait,
    [switch] $SkipPpt,
    [switch] $SkipVoice,
    [switch] $SkipComposer,
    [switch] $DryRun
)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$AgentRunner = Join-Path $Root "skills\wenan-one-click-video\scripts\agent_create_video.py"

function Resolve-AgentPath {
    param([string] $PathValue)
    if ([System.IO.Path]::IsPathRooted($PathValue)) {
        return (Resolve-Path -LiteralPath $PathValue).Path
    }
    return (Resolve-Path -LiteralPath (Join-Path $Root $PathValue)).Path
}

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

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Missing app virtual environment. Run portable\setup.ps1 first."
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

$FfmpegDir = Resolve-FirstExistingPath @(
    (Join-Path $Root "tools\ffmpeg\bin"),
    (Join-Path $Root "..\tools\ffmpeg\bin")
)
$PlaywrightBrowsers = Resolve-FirstExistingPath @(
    (Join-Path $Root "tools\ms-playwright"),
    (Join-Path $Root "..\tools\ms-playwright")
)
if ($FfmpegDir) {
    $env:PATH = "$FfmpegDir;$env:PATH"
}
if ($PlaywrightBrowsers) {
    $env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightBrowsers
}
$env:PATH = "$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:PATH"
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
    $AgentRunner,
    "--input-json", (Resolve-AgentPath $RequestJson),
    "--mode", $Mode,
    "--server-url", $ServerUrl,
    "--output-root", $OutputRoot,
    "--timeout-seconds", "$TimeoutSeconds"
)

if ($ApiKey.Trim()) { $argsList += @("--api-key", $ApiKey) }
if ($VoiceProfileName.Trim()) { $argsList += @("--voice-profile-name", $VoiceProfileName) }
if ($TargetDuration -gt 0) { $argsList += @("--target-duration", "$TargetDuration") }
if ($VoiceSpeed -gt 0) { $argsList += @("--voice-speed", "$VoiceSpeed") }
if ($Wait) { $argsList += "--wait" }
if ($SkipPpt) { $argsList += "--skip-ppt" }
if ($SkipVoice) { $argsList += "--skip-voice" }
if ($SkipComposer) { $argsList += "--skip-composer" }
if ($DryRun) { $argsList += "--dry-run" }

& $Python @argsList
