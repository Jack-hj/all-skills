param(
    [switch] $SkipBrowserLaunch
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

$VenvPython = Join-Path $AppRoot ".venv\Scripts\python.exe"
$VoiceboxRoot = Join-Path $PackageRoot "voicebox-local-synthesis-no-env-deps"
$BundledPython = Join-Path $VoiceboxRoot "python-runtime\python.exe"
$FfmpegExe = Join-Path $PackageRoot "tools\ffmpeg\bin\ffmpeg.exe"
$FfprobeExe = Join-Path $PackageRoot "tools\ffmpeg\bin\ffprobe.exe"
$PlaywrightBrowsers = Join-Path $PackageRoot "tools\ms-playwright"
$Chromium = Get-ChildItem -LiteralPath $PlaywrightBrowsers -Recurse -Filter chrome.exe -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -match "chromium" } |
    Select-Object -First 1
$QwenModel = Get-ChildItem -LiteralPath (Join-Path $PackageRoot "models\huggingface\hub") -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "models--Qwen--Qwen3-TTS-12Hz-0.6B-Base*" } |
    Select-Object -First 1

$results = [ordered]@{
    ok = $true
    package_root = $PackageRoot
    checks = [ordered]@{}
}

function Add-Check {
    param(
        [string] $Name,
        [bool] $Ok,
        [string] $Detail = ""
    )
    $results.checks[$Name] = [ordered]@{ ok = $Ok; detail = $Detail }
    if (-not $Ok) { $results.ok = $false }
}

Add-Check "app_root" (Test-Path -LiteralPath $AppRoot) $AppRoot
Add-Check "venv_python" (Test-Path -LiteralPath $VenvPython) $VenvPython
Add-Check "bundled_python" (Test-Path -LiteralPath $BundledPython) $BundledPython
Add-Check "ffmpeg" (Test-Path -LiteralPath $FfmpegExe) $FfmpegExe
Add-Check "ffprobe" (Test-Path -LiteralPath $FfprobeExe) $FfprobeExe
Add-Check "qwen_tts_model" ($null -ne $QwenModel) $(if ($QwenModel) { $QwenModel.FullName } else { "missing" })
Add-Check "playwright_browsers_dir" (Test-Path -LiteralPath $PlaywrightBrowsers) $PlaywrightBrowsers
Add-Check "chromium_exe" ($null -ne $Chromium) $(if ($Chromium) { $Chromium.FullName } else { "missing" })

if (Test-Path -LiteralPath $VenvPython) {
    $env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightBrowsers
    $env:PATH = "$(Split-Path -Parent $FfmpegExe);$env:PATH"
    $importCode = @"
import importlib.util, json
mods = ['fitz','PIL','pptx','faster_whisper','httpx','bs4','lxml','playwright','requests']
print(json.dumps({m: importlib.util.find_spec(m) is not None for m in mods}, ensure_ascii=False))
"@
    try {
        $importsRaw = & $VenvPython -c $importCode
        $imports = $importsRaw | ConvertFrom-Json
        $missing = @()
        foreach ($prop in $imports.PSObject.Properties) {
            if (-not [bool]$prop.Value) { $missing += $prop.Name }
        }
        Add-Check "python_imports" ($missing.Count -eq 0) $(if ($missing.Count) { "missing: $($missing -join ', ')" } else { "ok" })
    } catch {
        Add-Check "python_imports" $false $_.Exception.Message
    }

    if (-not $SkipBrowserLaunch) {
        $browserCode = @"
from playwright.sync_api import sync_playwright
p = sync_playwright().start()
b = p.chromium.launch(headless=True)
print(b.version)
b.close()
p.stop()
"@
        try {
            $browserVersion = (& $VenvPython -c $browserCode).Trim()
            Add-Check "playwright_chromium_launch" $true $browserVersion
        } catch {
            Add-Check "playwright_chromium_launch" $false $_.Exception.Message
        }
    }
}

$json = $results | ConvertTo-Json -Depth 6
Write-Output $json
if (-not $results.ok) { exit 1 }
