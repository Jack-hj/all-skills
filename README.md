# AI Video Agent Workflow

A Windows-oriented local workflow for generating short videos from agent-produced scripts. The project exposes the same video pipeline through CLI scripts, a local HTTP/OpenAPI service, and an MCP server.

The workflow is designed around this path:

```text
topic/script -> visual pages -> voice audio -> subtitles -> FFmpeg composition -> optional publishing helpers
```

For the full content workflow, use:

```text
topic/research
  -> wenan-chengzhang-zhushou-v5 for script and publishing copy
  -> wenan-one-click-video as the orchestration entry point
  -> notebooklm-ppt-studio for visual pages
  -> local voice synthesis
  -> video-auto-composer for final video rendering
```

## What Is Included

- Local web service for running the video workflow.
- MCP server entry point for agent clients.
- CLI wrappers for direct local execution.
- Generic copywriting growth assistant for scripts and publishing copy.
- Video composition skill with reusable fixed assets.
- NotebookLM/PPT-style visual page helper.
- One-click video orchestration skill.
- Small public sample JSON requests.

## Repository Layout

```text
.
├─ portable/                 # Portable startup and agent invocation scripts
├─ scripts/                  # Project-level PowerShell wrappers
├─ skills/
│  ├─ notebooklm-ppt-studio/ # Visual page/PPT helper service
│  ├─ video-auto-composer/   # FFmpeg-based video composition helper
│  ├─ wenan-chengzhang-zhushou-v5/ # Generic copywriting workflow
│  └─ wenan-one-click-video/       # Main one-click video workflow
├─ samples/                  # Minimal public request examples
├─ mcp-config.example.json   # MCP client configuration example
├─ requirements-runtime.txt  # Python runtime dependencies
├─ start-local-web.cmd       # Windows local web launcher
└─ README.md
```

## Not Included

The repository intentionally excludes local runtime and generated data:

- `.venv/`
- `outputs/`
- `creative-video-outputs/`
- `test-runs/`
- `dist/`
- `tools/ms-playwright/`
- `tools/ffmpeg/`
- `models/`
- local browser sessions, cookies, credentials, and backups

If you need a full portable package, put large runtime files in a release archive instead of committing them to Git.

## Requirements

- Windows 10/11 x64
- PowerShell
- Python 3.12
- FFmpeg
- Playwright Chromium
- A local Voicebox-compatible voice synthesis package, usually named `voicebox-local-synthesis-no-env-deps`

## Quick Start

Install or repair local dependencies:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

Start the local web app:

```powershell
.\start-local-web.cmd
```

or:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1
```

Default local URL:

```text
http://127.0.0.1:3851/
```

## CLI Usage

Generate a video from the public sample request:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\agent-create-video.ps1 `
  -RequestJson .\samples\agent-request.json `
  -Mode direct
```

Run the sample content workflow:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\run-sample.ps1
```

Fetch hotspot data:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\agent-tool.ps1 `
  -Tool fetch_hotspots `
  -InputJson .\samples\hotspot-fetch.json
```

Generated files are written to:

```text
outputs/
```

## MCP Usage

Start the MCP server:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-mcp.ps1
```

Use `mcp-config.example.json` as a client configuration template and replace `<PACKAGE_ROOT>` with the full path to this repository.

## HTTP/OpenAPI Usage

Start without opening a browser:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 -NoBrowser
```

OpenAPI schema:

```text
http://127.0.0.1:3851/openapi.json
```

When exposing the server beyond localhost, set an API key:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 `
  -NoBrowser `
  -HostAddress 0.0.0.0 `
  -ApiKey "replace-with-a-long-random-key"
```

Use either:

```text
X-API-Key: replace-with-a-long-random-key
```

or:

```text
Authorization: Bearer replace-with-a-long-random-key
```

## Publishing Safety

Real publishing is gated. A publish confirmation should require a valid confirmation token, confirmation phrase, `execute=true`, and:

```powershell
$env:ONE_CLICK_ENABLE_REAL_PUBLISH = "1"
```

Without this environment variable, the workflow should remain in a safe blocked or preparation-only mode.

## Public Repository Notes

This repository is a clean source/workflow version. It is not a full portable runtime bundle. Keep private voice profiles, platform login sessions, generated videos, customer assets, model caches, and local browser runtimes out of Git.

## License

No open-source license has been selected yet. Add a `LICENSE` file before public distribution if you want others to copy, modify, or reuse this project under specific terms.
