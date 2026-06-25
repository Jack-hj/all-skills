$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$NotebookLmExe = Join-Path $Root ".venv\Scripts\notebooklm.exe"
$NotebookLmServer = Join-Path $Root "skills\notebooklm-ppt-studio\scripts\server.py"
$VideoComposerBuild = Join-Path $Root "skills\video-auto-composer\scripts\build_video.py"

$env:PATH = "$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:PATH"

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

$VoiceboxRoot = Resolve-FirstExistingPath @(
    $env:VOICEBOX_PACKAGE_ROOT,
    (Join-Path $Root "..\voicebox-local-synthesis-no-env-deps"),
    (Join-Path $Root "voicebox-local-synthesis-no-env-deps")
)
$VoiceboxStart = if ($VoiceboxRoot) { Join-Path $VoiceboxRoot "scripts\start.ps1" } else { "" }

function Show-Check($Name, $Ok, $Detail = "") {
    $status = if ($Ok) { "OK" } else { "FAIL" }
    if ($Detail) {
        Write-Host "[$status] $Name - $Detail"
    } else {
        Write-Host "[$status] $Name"
    }
}

Show-Check "venv python" (Test-Path $VenvPython) $VenvPython
Show-Check "notebooklm cli" (Test-Path $NotebookLmExe) $NotebookLmExe
Show-Check "notebooklm server" (Test-Path $NotebookLmServer) $NotebookLmServer
Show-Check "voicebox start" (Test-Path $VoiceboxStart) $VoiceboxStart
Show-Check "video composer" (Test-Path $VideoComposerBuild) $VideoComposerBuild

$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
$ffprobe = Get-Command ffprobe -ErrorAction SilentlyContinue
Show-Check "ffmpeg" ($null -ne $ffmpeg) $(if ($ffmpeg) { $ffmpeg.Source } else { "" })
Show-Check "ffprobe" ($null -ne $ffprobe) $(if ($ffprobe) { $ffprobe.Source } else { "" })

& $VenvPython -c "import importlib.util; mods=['pptx','fitz']; [print('[OK] python module ' + m if importlib.util.find_spec(m) else '[FAIL] python module ' + m) for m in mods]"

try {
    $response = Invoke-WebRequest -Uri "http://127.0.0.1:3847/api/voicebox/status" -UseBasicParsing -TimeoutSec 3
    $json = $response.Content | ConvertFrom-Json
    Show-Check "voicebox api" ($json.ok -eq $true) "profiles=$($json.profiles.Count)"
} catch {
    Show-Check "voicebox api" $false $_.Exception.Message
}

try {
    & $NotebookLmExe auth check --test --json
    if ($LASTEXITCODE -eq 0) {
        Show-Check "notebooklm auth (optional)" $true
    } else {
        Show-Check "local visual engine" $true "NotebookLM auth is optional"
    }
} catch {
    Show-Check "local visual engine" $true "NotebookLM auth is optional"
}
