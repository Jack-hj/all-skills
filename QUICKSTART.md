# Quick Start

This guide is for people who downloaded or cloned this repository and want to run the workflow locally.

## 1. Understand What You Downloaded

This repository is the source/workflow version. It includes scripts, skills, examples, and docs.

It does not include the heavy local runtime:

```text
Python virtual environment
FFmpeg binary bundle
Playwright browser runtime
Voicebox runtime package
model caches
voice profiles
generated videos or audio
```

Read [docs/runtime-setup.md](docs/runtime-setup.md) before expecting the full workflow to run.

## 2. Recommended Folder Layout

Place this project and the Voicebox runtime beside each other:

```text
workspace/
  ai-video-agent-workflow/
  voicebox-local-synthesis-no-env-deps/
```

The scripts also check `VOICEBOX_PACKAGE_ROOT` if your Voicebox runtime is somewhere else.

Example:

```powershell
$env:VOICEBOX_PACKAGE_ROOT = "D:\voicebox-local-synthesis-no-env-deps"
```

## 3. Install Or Repair Dependencies

From the project root:

```powershell
cd D:\path\to\ai-video-agent-workflow
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

This prepares the local Python environment and Playwright dependencies used by the workflow. It does not download private models or voice profiles.

## 4. Start The Web UI

```powershell
.\start-local-web.cmd
```

or:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1
```

Default URL:

```text
http://127.0.0.1:3851/
```

## 5. Run A CLI Example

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

Generated results are written to:

```text
outputs/
```

## 6. Start MCP

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-mcp.ps1
```

Use `mcp-config.example.json` as a template. Replace `<PACKAGE_ROOT>` with the full path to this repository.

## 7. Use HTTP/OpenAPI

Start the service without opening a browser:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 -NoBrowser
```

OpenAPI schema:

```text
http://127.0.0.1:3851/openapi.json
```

If exposing the service outside localhost, set an API key:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 `
  -NoBrowser `
  -HostAddress 0.0.0.0 `
  -ApiKey "replace-with-a-long-random-key"
```

## 8. For AI Agents

AI agents should follow this order:

1. Read `README.md` for project scope.
2. Read this `QUICKSTART.md` for startup order.
3. Read `docs/runtime-setup.md` to check missing runtime dependencies.
4. Read `AGENT-USAGE.md` for concrete CLI and HTTP calls.
5. Read `UNIVERSAL-AGENT-USAGE.md` for MCP / HTTP / CLI integration.
6. Do not assume Voicebox runtime, models, browser sessions, generated outputs, or private voice profiles are included.

## 9. Next Files To Read

- [Runtime setup](docs/runtime-setup.md)
- [Voicebox runtime](docs/voicebox-runtime.md)
- [Troubleshooting](docs/troubleshooting.md)

