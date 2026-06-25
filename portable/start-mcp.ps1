param(
    [string] $OutputRoot = "",
    [string] $VoiceProfileName = ""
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

$Script = Join-Path $AppRoot "scripts\start-video-mcp.ps1"
$invokeParams = @{
    OutputRoot = $OutputRoot
    VoiceboxRoot = (Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps")
}
if ($VoiceProfileName.Trim()) {
    $invokeParams.VoiceProfileName = $VoiceProfileName
}

& $Script @invokeParams
