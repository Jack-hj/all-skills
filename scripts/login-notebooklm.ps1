$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$NotebookLmExe = Join-Path $Root ".venv\Scripts\notebooklm.exe"

if (-not (Test-Path $NotebookLmExe)) {
    throw "notebooklm.exe not found: $NotebookLmExe"
}

& $NotebookLmExe login
