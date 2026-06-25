---
name: video-auto-composer
description: Build a vertical 9:16 talking-head style video from uploaded assets. Use when the user provides a PPT/PDF or material videos, narration script, title text, keywords, cover image, intro video, outro video, voiceover audio, and wants a local HTML page that renders the final combined video automatically. The 9:16 background video and background music are configured once as fixed assets and reused.
---

# Video Auto Composer

Create a local upload page and render a finished vertical video with these rules:

- Background video and background music are saved once as fixed assets under `assets/fixed/` and reused across renders.
- Voice volume is fixed at 150% and background music volume is fixed at 110%.
- The cover image, when provided, is shown as a 0.5-second hold frame at the very start of the video; the rest of the timeline (intro/middle/outro/voice/subtitles) is shifted by 0.5s.
- Total duration = voiceover duration + 0.5s when a cover image is present, otherwise equals the voiceover duration.
- Background music loops to cover the full timeline.
- The 9:16 background video runs through the whole timeline.
- The intro video stays at the beginning (after the cover hold) and the outro video stays at the end.
- The middle section can use exported PPT/PDF pages, related material videos, or both as the main 16:9 foreground in a Douyin-safe smaller frame.
- Optional uploaded material videos can replace matching middle segments: the renderer transcribes/searches those videos, picks relevant clips for script segments, and mutes their original audio.
- Slide durations are aligned to the voiceover ASR timeline when available.
- Page changes use short crossfade transitions.
- Voiceover stays primary, background music is low, and final audio is loudness-normalized.
- A user-provided title is burned into the video.
- Subtitles are generated as short sentence/phrase captions and styled after the provided DeepSeek reference video.

## Start

From this skill directory, run:

```bash
python scripts/server.py
```

The script opens a local browser page at `http://127.0.0.1:3847`.

## What the page expects

### Fixed asset library

Saved under `assets/fixed/<field>/`, with `assets/fixed/active.json` recording the currently active filename per field. Multiple files per field are kept; the active one is used at render time.

Supported fields: `background_video`, `bgm_audio`, `intro_video`, `outro_video`.

Endpoints (all rooted at `/api/configure`):
- `GET /api/configure` — returns `{fixed: {field: {folder, files:[{filename,size}], active}}}`.
- `POST /api/configure` (multipart) — uploads one or more files keyed by field; each uploaded file is kept, and the last uploaded file is set as the active one for its field.
- `POST /api/configure/activate` (JSON `{field, filename}`) — switches the active file (filename can be null to clear).
- `POST /api/configure/delete` (JSON `{field, filename}`) — removes a file from the field folder.
- `POST /api/configure/open-folder` (JSON `{field}`) — opens the field folder in Windows Explorer.

The web page exposes one panel per field with a radio-list of saved files, a multi-file upload row, an "打开文件夹" button, and per-row delete buttons.

### Per-render upload (`/api/render`)

- `ppt_file`: optional `.ppt`, `.pptx`, or `.pdf`; required only when no `broll_videos` are uploaded
- `broll_videos`: optional multiple source/material videos; required only when no `ppt_file` is uploaded; matched clips are auto-cut into the middle section and always muted
- `intro_broll_choice` / `outro_broll_choice`: optional selector values like `index:0`; used before falling back to the fixed intro/outro assets
- `title_text`: title shown near the top of the video
- `title_keywords`: optional keywords for the video title
- `script_text`: narration text
- `script_keywords`: optional keywords for the narration/script
- `cover_image`: cover image — copied to the output folder as a poster file AND shown as a 0.5s hold frame at the start of the video
- `voiceover_audio`: main narration audio

## Timing rules

Use this segmentation order:

1. Measure voiceover duration with `ffprobe`.
2. Measure intro and outro durations.
3. Reserve intro at the start and outro at the end.
4. Use the remaining duration for PPT/PDF pages and/or related material video clips.
5. Split narration text by paragraph first. If paragraph count does not match slide count, rebalance automatically.
6. Prefer ASR word timestamps from the voiceover to allocate page durations.
7. Fall back to text length timing when ASR is unavailable.
8. Generate short caption timing across the full voiceover duration.

If intro and outro together exceed the total voiceover duration, trim them proportionally and keep at least a very short middle section.

## Rendering notes

- PPT slides are exported through local PowerPoint COM automation.
- PDF pages are rendered directly with PyMuPDF, not through PowerPoint.
- Final render uses `ffmpeg`.
- Audio render uses `loudnorm` on narration and BGM separately with fixed volumes (voice 150%, BGM 110%), then applies a final `loudnorm` pass before AAC export.
- When a cover image is supplied, the voiceover and subtitles are delayed by 0.5s; background music starts immediately and covers the cover-hold segment.
- Title and subtitles are burned into the exported video with an ASS subtitle track generated locally.
- The middle page frame is intentionally smaller than full width to survive Douyin playback crop/zoom.
- Intermediate files are written to `runs/<job-id>/`; finished videos are copied to the configured output folder, defaulting to `outputs/`.
- The main output is `final.mp4`.
- If a cover image is supplied, copy it to `poster.*` in the same output folder.

## Recommended response style when invoked

- Start the local page if it is not already running.
- Tell the user the page address.
- After rendering, report the final video path and any assumptions used for slide timing.
