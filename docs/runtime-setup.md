# Runtime Setup

This project depends on several local runtimes. The repository intentionally does not include large binaries, model caches, generated outputs, login sessions, or personal voice data.

## Required Environment

- Windows 10/11 x64
- PowerShell
- Python 3.12
- FFmpeg
- Playwright Chromium
- Local Voicebox-compatible synthesis package

## Python

The project expects a local virtual environment under:

```text
.venv/
```

Prepare or repair it with:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

Runtime dependencies are listed in:

```text
requirements-runtime.txt
skills/video-auto-composer/requirements.txt
```

## FFmpeg

FFmpeg must be available either:

- in the system `PATH`
- or under a local runtime directory such as `tools/ffmpeg/bin`

The source repository does not include FFmpeg binaries.

Check:

```powershell
ffmpeg -version
ffprobe -version
```

## Playwright Chromium

The workflow uses browser automation for local visual generation and publishing helpers.

If Playwright browsers are missing, run setup:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

The source repository does not include `tools/ms-playwright/`.

## Voicebox Runtime

Voice synthesis is handled by a separate Voicebox-compatible runtime package. See:

```text
docs/voicebox-runtime.md
```

The workflow searches for Voicebox in this order:

1. `VOICEBOX_PACKAGE_ROOT`
2. `voicebox-local-synthesis-no-env-deps` beside this project
3. `voicebox-local-synthesis-no-env-deps` beside the parent package
4. `D:\voicebox-local-synthesis-no-env-deps`

Set it explicitly when needed:

```powershell
$env:VOICEBOX_PACKAGE_ROOT = "D:\voicebox-local-synthesis-no-env-deps"
```

## Output Directories

Generated files are written to:

```text
outputs/
```

These outputs are ignored by Git and should not be committed.

## Public Repository Policy

Do not commit:

```text
.venv/
outputs/
creative-video-outputs/
tools/ms-playwright/
tools/ffmpeg/
models/
voicebox-local-synthesis-no-env-deps/
voicebox-data/
browser sessions
cookies
API keys
private voice profiles
customer assets
```

