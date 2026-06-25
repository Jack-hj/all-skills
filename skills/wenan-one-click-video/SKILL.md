---
name: wenan-one-click-video
description: "One-click video workflow for final scripts. Trigger when the user says '按照这个终稿文案一键生视频', wants to turn a final script into a video, or wants to open the local web form. Generates a 16:9 NotebookLM PPT, cloned-voice narration, and hands assets to compose-video."
---

# WenAn One-Click Video

Use this skill when the user provides a finalized short-video script and wants a finished video generated automatically.

## Entry Points

### 1. From the copywriting workflow

When the user says:

```text
按照这个终稿文案一键生视频
```

Structure the confirmed script and related metadata into `content.json`, then run:

```powershell
python scripts/run_one_click_video.py content.json
```

### 2. Local Web Form

Start the local page:

```powershell
python scripts/server.py
```

Open:

```text
http://127.0.0.1:3851/
```

The form accepts script, title, keywords, and output path.

## Required Environment Variables

This deliverable package contains no personal account data, no cloned voice data, no fixed username paths, and no login cache. Configure dependency paths on the target machine:

```powershell
$env:NOTEBOOKLM_PPT_SERVER = "<path-to-notebooklm-ppt-studio>\scripts\server.py"
$env:VOICEBOX_START_SCRIPT = "<path-to-voicebox-local-synthesis>\scripts\start.ps1"
$env:VIDEO_COMPOSER_BUILD = "<path-to-compose-video>\scripts\build_video.py"
```

Optional:

```powershell
$env:ONE_CLICK_VOICE_PROFILE_NAME = "<voice-profile-name>"
$env:ONE_CLICK_OUTPUT_ROOT = "D:\短视频\AI"
$env:VOICEBOX_API = "http://127.0.0.1:3848/api/voicebox"
$env:WENAN_ONE_CLICK_VIDEO_PORT = "3851"
```

If `ONE_CLICK_VOICE_PROFILE_NAME` is empty, the workflow uses the currently selected Voicebox profile, or the first available cloned profile.

## Behavior

- NotebookLM PPT is requested as true 16:9 landscape slides.
- The final compose-video output remains a short-video composition using the compose-video template.
- If a generated PPTX is not 16:9, the runner creates a `_16x9.pptx` copy before composition.
- Voicebox uses local model size `0.6B` by default.
- Long narration silences are compressed before video composition.
- Final output normally lands under `D:\短视频\AI` unless overridden.

## Files

- `scripts/run_one_click_video.py`: main CLI workflow.
- `scripts/server.py`: local web UI backend.
- `assets/index.html`: local web form.
- `agents/openai.yaml`: OpenClaw/Codex agent metadata.
