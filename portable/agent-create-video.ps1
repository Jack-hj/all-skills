param(
    [string] $RequestJson = "samples\agent-request.json",
    [string] $OutputRoot = "",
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

if (-not $OutputRoot.Trim()) {
    $OutputRoot = Join-Path $PackageRoot "outputs"
}

$VoiceboxRoot = Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps"
$Script = Join-Path $AppRoot "scripts\agent-create-video.ps1"
$invokeParams = @{
    RequestJson = $RequestJson
    OutputRoot = $OutputRoot
    VoiceboxRoot = $VoiceboxRoot
    Mode = $Mode
    ServerUrl = $ServerUrl
    TimeoutSeconds = $TimeoutSeconds
}

if ($ApiKey.Trim()) { $invokeParams.ApiKey = $ApiKey }
if ($TargetDuration -gt 0) { $invokeParams.TargetDuration = $TargetDuration }
if ($VoiceSpeed -gt 0) { $invokeParams.VoiceSpeed = $VoiceSpeed }
if ($Wait) { $invokeParams.Wait = $true }
if ($SkipPpt) { $invokeParams.SkipPpt = $true }
if ($SkipVoice) { $invokeParams.SkipVoice = $true }
if ($SkipComposer) { $invokeParams.SkipComposer = $true }
if ($DryRun) { $invokeParams.DryRun = $true }

& $Script @invokeParams
