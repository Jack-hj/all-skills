# AI Video Agent Workflow

Windows-oriented local workflow for generating short videos from agent-produced scripts. It exposes the same pipeline through a local Web UI, CLI scripts, HTTP/OpenAPI, and MCP.

> Human readers: start with [QUICKSTART.md](QUICKSTART.md).  
> AI agents: read [AGENT-USAGE.md](AGENT-USAGE.md) and [UNIVERSAL-AGENT-USAGE.md](UNIVERSAL-AGENT-USAGE.md), then check [docs/runtime-setup.md](docs/runtime-setup.md).

## Workflow

```text
topic / research
  -> copywriting skill
  -> one-click video orchestrator
  -> visual pages
  -> local voice synthesis
  -> FFmpeg video composition
  -> optional publish preparation
```

## Included Skills

```text
skills/
  notebooklm-ppt-studio/          visual page / PPT helper
  video-auto-composer/            FFmpeg-based video composition
  wenan-chengzhang-zhushou-v5/    generic copywriting workflow
  wenan-one-click-video/          main orchestration, Web, CLI, HTTP, MCP
```

## Repository Layout

```text
.
  portable/                 portable startup scripts
  scripts/                  project-level PowerShell wrappers
  skills/                   agent skills and local workflow modules
  samples/                  public sample requests
  docs/                     setup and troubleshooting docs
  AGENT-USAGE.md            agent-oriented usage examples
  UNIVERSAL-AGENT-USAGE.md  MCP / HTTP / CLI integration notes
  mcp-config.example.json   MCP client configuration example
  requirements-runtime.txt  Python runtime dependency list
  start-local-web.cmd       Windows local Web launcher
```

## What This Repository Is

This is a clean source/workflow repository. It contains scripts, skills, docs, examples, and small default assets required to understand and reproduce the workflow.

It is not a full portable runtime bundle.

## What Is Not Included

Large or private runtime data is intentionally excluded:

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
browser sessions, cookies, credentials, voice profiles, customer assets
```

Use GitHub Releases or a private delivery package if you need to distribute a complete runtime bundle.

## Quick Start

Read:

```text
QUICKSTART.md
```

Short version:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
.\start-local-web.cmd
```

Default local URL:

```text
http://127.0.0.1:3851/
```

## Integration Paths

- Web UI: `portable/start-web.ps1`
- CLI video generation: `portable/agent-create-video.ps1`
- Tool calls: `portable/agent-tool.ps1`
- MCP server: `portable/start-mcp.ps1`
- HTTP/OpenAPI: `http://127.0.0.1:3851/openapi.json`

## Runtime Docs

- [Runtime setup](docs/runtime-setup.md)
- [Voicebox runtime](docs/voicebox-runtime.md)
- [Troubleshooting](docs/troubleshooting.md)

## License

No open-source license has been selected yet. Add a `LICENSE` file before public distribution if you want others to copy, modify, or reuse this project under specific terms.

---

# 中文说明

这是一个面向 Windows 本地环境的 AI 短视频 Agent 工作流项目。它保存的是源码、脚本、skill、示例请求和运行说明，不包含完整运行时、大模型、浏览器缓存、生成视频或个人账号数据。

> 普通用户：先看 [QUICKSTART.md](QUICKSTART.md)。  
> 智能体：先看 [AGENT-USAGE.md](AGENT-USAGE.md) 和 [UNIVERSAL-AGENT-USAGE.md](UNIVERSAL-AGENT-USAGE.md)，再检查 [docs/runtime-setup.md](docs/runtime-setup.md)。

## 完整流程

```text
选题 / 资料
  -> 文案成长助手
  -> 一键视频主流程
  -> 视觉页 / PPT
  -> 本地语音合成
  -> FFmpeg 视频合成
  -> 可选：发布准备
```

## 包含的 Skill

```text
skills/
  notebooklm-ppt-studio/          视觉页 / PPT 辅助
  video-auto-composer/            FFmpeg 视频合成
  wenan-chengzhang-zhushou-v5/    通用文案工作流
  wenan-one-click-video/          主流程，提供 Web / CLI / HTTP / MCP 入口
```

## 快速启动

先阅读：

```text
QUICKSTART.md
```

简短版本：

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
.\start-local-web.cmd
```

默认访问地址：

```text
http://127.0.0.1:3851/
```

## 运行时说明

- [运行环境准备](docs/runtime-setup.md)
- [Voicebox 运行包说明](docs/voicebox-runtime.md)
- [常见问题](docs/troubleshooting.md)

