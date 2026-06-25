param(
    [int] $TargetDuration = 45,
    [double] $VoiceSpeed = 1.0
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

$VoiceboxRoot = Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps"
$FfmpegDir = Join-Path $PackageRoot "tools\ffmpeg\bin"
if (Test-Path -LiteralPath $FfmpegDir) {
    $env:PATH = "$FfmpegDir;$env:PATH"
}

& (Join-Path $AppRoot "scripts\run-one-click-video.ps1") `
    -ContentJson "samples\sample-content.json" `
    -OutputRoot (Join-Path $PackageRoot "outputs") `
    -VoiceboxRoot $VoiceboxRoot `
    -TargetDuration $TargetDuration `
    -VoiceSpeed $VoiceSpeed
