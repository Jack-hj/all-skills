# Voicebox Runtime

Voicebox is the local voice synthesis step in this workflow. It is responsible for turning the final narration script into WAV audio.

## Role In The Video Workflow

```text
final script -> Voicebox runtime -> narration WAV -> video-auto-composer -> final MP4
```

## Recommended Layout

Place the Voicebox runtime beside this project:

```text
workspace/
  ai-video-agent-workflow/
  voicebox-local-synthesis-no-env-deps/
```

The Voicebox runtime package usually has this shape:

```text
voicebox-local-synthesis-no-env-deps/
  scripts/
    start.ps1
  skill/
    voicebox-local-synthesis/
  voicebox/
  models/
  python-runtime/        optional
  voicebox-data/         created automatically
  outputs/               created automatically
```

## Configure A Custom Location

If the runtime is not beside the project, set:

```powershell
$env:VOICEBOX_PACKAGE_ROOT = "D:\path\to\voicebox-local-synthesis-no-env-deps"
```

## Start Voicebox Directly

From the Voicebox package root:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

Default Voicebox page:

```text
http://127.0.0.1:3847/voicebox-clone
```

## What Not To Commit

Do not commit Voicebox runtime data to this repository:

```text
voicebox/
models/
python-runtime/
voicebox-data/
outputs/
personal voice samples
generated private narration audio
cookies
API keys
```

## Optional Skill Copy

If you want AI agents to understand the Voicebox local workflow directly, you can include a cleaned `voicebox-local-synthesis` skill in your private or public package. Keep only the lightweight skill files and docs. Do not include models or personal voice data.

## Common Checks

Check whether the runtime path is set:

```powershell
echo $env:VOICEBOX_PACKAGE_ROOT
```

Check whether the startup script exists:

```powershell
Test-Path "$env:VOICEBOX_PACKAGE_ROOT\scripts\start.ps1"
```

