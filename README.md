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

---

# 中文说明

这是一个面向 Windows 本地环境的 AI 短视频 Agent 工作流项目。它的目标不是把所有运行时、大模型、浏览器和生成结果都塞进 Git 仓库，而是保存一套干净、可维护、可复现的源码与流程。

完整流程可以理解为：

```text
选题/资料
  -> 文案成长助手生成口播稿和发布文案
  -> 一键视频主流程负责调度
  -> NotebookLM/PPT 辅助生成视觉页
  -> 本地语音合成生成配音
  -> Video Auto Composer 合成最终短视频
  -> 可选：发布准备、登录检查、确认发布
```

## 包含哪些内容

本仓库包含 4 个核心 skill：

```text
skills/notebooklm-ppt-studio
skills/video-auto-composer
skills/wenan-chengzhang-zhushou-v5
skills/wenan-one-click-video
```

它们的作用分别是：

- `wenan-chengzhang-zhushou-v5`：通用文案成长助手，用于梳理选题、确认核心观点、生成口播稿、标题、关键词和平台文案。
- `wenan-one-click-video`：一键视频主流程，提供 Web、CLI、HTTP、MCP 等入口。
- `notebooklm-ppt-studio`：视觉页/PPT 辅助服务，用于生成视频中间画面。
- `video-auto-composer`：视频合成模块，用 FFmpeg 把视觉页、配音、字幕、背景和素材合成为短视频。

## 不包含哪些内容

以下内容不建议提交到 GitHub：

```text
.venv/
outputs/
creative-video-outputs/
test-runs/
dist/
tools/ms-playwright/
tools/ffmpeg/
models/
voicebox-local-synthesis-no-env-deps/
浏览器登录态、Cookie、密钥、个人声音档案、客户素材
```

这些内容要么太大，要么是本地生成结果，要么可能包含隐私或账号信息。需要完整便携包时，建议通过 GitHub Releases 或单独压缩包分发。

## 快速启动

初始化或修复依赖：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

启动本地 Web 页面：

```powershell
.\start-local-web.cmd
```

或者：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1
```

默认访问地址：

```text
http://127.0.0.1:3851/
```

## CLI 使用

用示例请求生成视频：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\agent-create-video.ps1 `
  -RequestJson .\samples\agent-request.json `
  -Mode direct
```

运行示例内容流程：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\run-sample.ps1
```

调用热点工具：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\agent-tool.ps1 `
  -Tool fetch_hotspots `
  -InputJson .\samples\hotspot-fetch.json
```

生成结果默认写入：

```text
outputs/
```

## MCP 使用

启动 MCP 服务：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-mcp.ps1
```

客户端配置可参考：

```text
mcp-config.example.json
```

把其中的 `<PACKAGE_ROOT>` 替换为本仓库的完整路径。

## HTTP/OpenAPI 使用

启动服务但不自动打开浏览器：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 -NoBrowser
```

OpenAPI 地址：

```text
http://127.0.0.1:3851/openapi.json
```

如果要开放给局域网或远程访问，必须设置 API Key：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 `
  -NoBrowser `
  -HostAddress 0.0.0.0 `
  -ApiKey "replace-with-a-long-random-key"
```

请求时使用：

```text
X-API-Key: replace-with-a-long-random-key
```

## 上传 GitHub 的建议

这个仓库适合作为“源码和流程版”上传。它不是完整便携运行包，因为没有包含 Python 虚拟环境、FFmpeg、Playwright Chromium、Voicebox 运行包和模型缓存。

首次上传时，如果 GitHub 仓库里只有占位 README，可以使用：

```powershell
git push -u origin main --force-with-lease
```

如果只是后续普通更新，用：

```powershell
git push
```

## 许可证

当前项目还没有选择开源许可证。如果你要公开给别人复制、修改或商用，建议后续补充 `LICENSE` 文件。
