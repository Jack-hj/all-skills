param(
    [Parameter(Mandatory=$true)]
    [string] $Tool,
    [string] $InputJson = "",
    [string] $OutputJson = "",
    [string] $PythonExe = ""
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if ((Split-Path -Leaf $ScriptDir) -ieq "portable") {
    $PackageRoot = Resolve-Path (Join-Path $ScriptDir "..")
} else {
    $PackageRoot = Resolve-Path $ScriptDir
}

$AppRoot = Join-Path $PackageRoot "ai-fully-automatic"
if (-not (Test-Path -LiteralPath $AppRoot)) {
    $AppRoot = $PackageRoot
}

$VenvPython = Join-Path $AppRoot ".venv\Scripts\python.exe"
$BundledPython = Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps\python-runtime\python.exe"
$ToolRunner = Join-Path $AppRoot "skills\wenan-one-click-video\scripts\agent_tool_cli.py"
$VendorRoot = Join-Path $AppRoot "skills\wenan-one-click-video\vendor"
$PlaywrightBrowsers = Join-Path $PackageRoot "tools\ms-playwright"

if (-not (Test-Path -LiteralPath $ToolRunner)) {
    throw "Agent tool runner not found: $ToolRunner"
}

if ($PythonExe) {
    $Python = $PythonExe
} elseif (Test-Path -LiteralPath $VenvPython) {
    $Python = $VenvPython
} elseif (Test-Path -LiteralPath $BundledPython) {
    $Python = $BundledPython
} else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Python was not found. Run portable\setup.ps1 first." }
    $Python = $cmd.Source
}

if ($env:PYTHONPATH) {
    $env:PYTHONPATH = "$VendorRoot;$env:PYTHONPATH"
} else {
    $env:PYTHONPATH = $VendorRoot
}
if (Test-Path -LiteralPath $PlaywrightBrowsers) {
    $env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightBrowsers
}

$argsList = @("--tool", $Tool)
if ($InputJson) { $argsList += @("--input-json", (Resolve-Path $InputJson)) }
if ($OutputJson) { $argsList += @("--output-json", $OutputJson) }

& $Python $ToolRunner @argsList
exit $LASTEXITCODE
