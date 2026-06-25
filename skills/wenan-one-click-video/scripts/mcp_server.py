from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

try:
    from agent_tools import call_tool as call_agent_tool
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from agent_tools import call_tool as call_agent_tool


SERVER_NAME = "universal-ai-video"
SERVER_VERSION = "2.0.0"
LATEST_PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS = {
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
}
PROJECT_ROOT = Path(__file__).resolve().parents[3]
AGENT_RUNNER = Path(
    os.environ.get("ONE_CLICK_AGENT_RUNNER")
    or Path(__file__).resolve().with_name("agent_create_video.py")
)
DEFAULT_OUTPUT_ROOT = Path(
    os.environ.get("ONE_CLICK_OUTPUT_ROOT") or PROJECT_ROOT / "outputs"
).expanduser().resolve()
JOBS_ROOT = Path(
    os.environ.get("ONE_CLICK_MCP_JOBS_ROOT")
    or DEFAULT_OUTPUT_ROOT / "_mcp_jobs"
).expanduser().resolve()
ASSET_ROOT = Path(
    os.environ.get("ONE_CLICK_MCP_ASSET_ROOT")
    or DEFAULT_OUTPUT_ROOT / "_agent_assets" / "sound-effects"
).expanduser().resolve()
ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
MAX_AUDIO_BYTES = 50 * 1024 * 1024
PROCESSES: dict[str, subprocess.Popen[Any]] = {}


VIDEO_REQUEST_PROPERTIES = {
    "script": {
        "type": "string",
        "minLength": 20,
        "description": "Agent-generated final narration text.",
    },
    "client_request_id": {"type": "string"},
    "topic": {"type": "string"},
    "video_title": {"type": "string"},
    "cover_title": {"type": "string"},
    "keywords": {
        "oneOf": [
            {"type": "array", "items": {"type": "string"}},
            {"type": "string"},
        ]
    },
    "xiaohongshu_note": {"type": "string"},
    "ppt_brief": {"type": "string"},
    "cover_image_path": {"type": "string"},
    "target_duration": {"type": "integer", "minimum": 30, "maximum": 600, "default": 45},
    "voice_speed": {"type": "number", "minimum": 0.85, "maximum": 1.2, "default": 1.0},
    "voice_profile_name": {"type": "string"},
    "sound_effects_enabled": {"type": "boolean", "default": False},
    "sound_effects_volume": {"type": "integer", "minimum": 0, "maximum": 100, "default": 45},
    "opening_sound_effect_path": {"type": "string"},
    "transition_sound_effect_path": {"type": "string"},
    "output_root": {"type": "string"},
    "skip_ppt": {"type": "boolean", "default": False},
    "skip_voice": {"type": "boolean", "default": False},
    "skip_composer": {"type": "boolean", "default": False},
    "timeout_seconds": {"type": "integer", "minimum": 60, "maximum": 43200, "default": 7200},
}


TOOLS = [
    {
        "name": "get_video_schema",
        "title": "Get video request schema",
        "description": "Return the universal JSON schema and supported MCP, HTTP, and CLI interfaces.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "create_video",
        "title": "Create AI video",
        "description": (
            "Start an asynchronous video job using final narration text. "
            "Returns a job_id immediately; call get_video_job until completed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": VIDEO_REQUEST_PROPERTIES,
            "required": ["script"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_video_job",
        "title": "Get video job",
        "description": "Return current status, logs, and result paths for one job.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "minLength": 1}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_video_jobs",
        "title": "List video jobs",
        "description": "List recent MCP video jobs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_video_result",
        "title": "Get completed video result",
        "description": (
            "Return final video, browser preview, output directory, and manifest for one job. "
            "Open `final_video` in a media player or `preview` in a browser."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "minLength": 1}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "register_sound_effect",
        "title": "Register local sound effect",
        "description": (
            "Copy a local audio file into the shared agent asset directory. "
            "Use the returned path in create_video."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "local_path": {"type": "string", "minLength": 1},
                "kind": {"type": "string", "enum": ["opening", "transition"]},
            },
            "required": ["local_path", "kind"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_agent_tool_schema",
        "title": "Get all agent tool schemas",
        "description": "Return schemas for video, hotspot, and safe publishing tools.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "fetch_hotspots",
        "title": "Fetch platform hotspots",
        "description": "Fetch current hotspots and optionally generate a JSON and HTML report.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platforms": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["weibo", "zhihu", "baidu", "36kr", "douyin", "bilibili"],
                    },
                },
                "max_items": {"type": "integer", "minimum": 1, "maximum": 100, "default": 30},
                "top_n": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "output_root": {"type": "string"},
                "write_report": {"type": "boolean", "default": True},
                "dry_run": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "pick_hotspot_for_video",
        "title": "Pick a hotspot for video",
        "description": "Select a hotspot and return topic, title, cover, keywords, and script prompt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hotspots_json": {"type": "string"},
                "hotspots": {"type": "object"},
                "platforms": {"type": "array", "items": {"type": "string"}},
                "max_items": {"type": "integer", "minimum": 1, "maximum": 100},
                "keyword": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "check_publish_sessions",
        "title": "Check publish login sessions",
        "description": "Check login session files for Douyin, Kuaishou, and WeChat Channels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platforms": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["douyin", "kuaishou", "channels"]},
                },
                "account_id": {"type": "string", "default": "default"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "start_publish_login",
        "title": "Start interactive platform login",
        "description": (
            "Open a visible browser for platform login. "
            "The caller must explicitly pass interactive=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {
                    "type": "string",
                    "enum": ["douyin", "kuaishou", "channels"],
                    "default": "douyin",
                },
                "account_id": {"type": "string", "default": "default"},
                "interactive": {"type": "boolean", "default": False},
                "timeout_seconds": {
                    "type": "integer",
                    "minimum": 60,
                    "maximum": 1800,
                    "default": 300,
                },
            },
            "required": ["interactive"],
            "additionalProperties": False,
        },
    },
    {
        "name": "prepare_publish",
        "title": "Prepare a platform publish job",
        "description": (
            "Validate video metadata and create a pending publish job. "
            "This tool never clicks publish."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_path": {"type": "string", "minLength": 1},
                "title": {"type": "string", "minLength": 2},
                "platforms": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["douyin", "kuaishou", "channels"]},
                },
                "tags": {
                    "oneOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "string"},
                    ]
                },
                "cover_path": {"type": "string"},
                "schedule_time": {"type": "string"},
                "account_id": {"type": "string", "default": "default"},
            },
            "required": ["video_path", "title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "confirm_publish",
        "title": "Confirm and execute a publish job",
        "description": (
            "Execute a prepared publish job. Requires the returned token and phrase, "
            "execute=true, and ONE_CLICK_ENABLE_REAL_PUBLISH=1."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "publish_job_id": {"type": "string", "minLength": 1},
                "confirmation_token": {"type": "string", "minLength": 1},
                "confirm_phrase": {"type": "string", "minLength": 1},
                "execute": {"type": "boolean"},
                "timeout_seconds": {
                    "type": "integer",
                    "minimum": 60,
                    "maximum": 21600,
                    "default": 3600,
                },
            },
            "required": [
                "publish_job_id",
                "confirmation_token",
                "confirm_phrase",
                "execute",
            ],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_publish_job",
        "title": "Get a publish job",
        "description": "Return one prepared or completed publish job without its secret token.",
        "inputSchema": {
            "type": "object",
            "properties": {"publish_job_id": {"type": "string", "minLength": 1}},
            "required": ["publish_job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_publish_jobs",
        "title": "List publish jobs",
        "description": "List recent prepared and completed publish jobs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
            },
            "additionalProperties": False,
        },
    },
]


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def emit(payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def log(message: str) -> None:
    sys.stderr.write(f"[universal-ai-video-mcp] {message}\n")
    sys.stderr.flush()


def tool_result(payload: dict, is_error: bool = False) -> dict:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    result = {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload,
    }
    if is_error:
        result["isError"] = True
    return result


def metadata_path(job_id: str) -> Path:
    return JOBS_ROOT / job_id / "job.json"


def load_job(job_id: str) -> dict:
    path = metadata_path(job_id)
    if not path.exists():
        raise ValueError(f"Video job not found: {job_id}")
    return read_json(path)


def refresh_job(job_id: str) -> dict:
    job = load_job(job_id)
    process = PROCESSES.get(job_id)
    result_path = Path(job["result_json"])
    if process is not None:
        returncode = process.poll()
        if returncode is None:
            job["status"] = "running"
        else:
            job["returncode"] = returncode
            job["updated_at"] = time.time()
            if result_path.exists():
                result = read_json(result_path)
                job["result"] = result
                job["status"] = "completed" if result.get("ok") else "failed"
                job["final_video"] = result.get("final_video")
                job["output_directory"] = result.get("output_directory")
                job["preview"] = result.get("preview")
            else:
                job["status"] = "failed"
                job["error"] = "Agent runner exited without writing result JSON."
            PROCESSES.pop(job_id, None)
        write_json(metadata_path(job_id), job)
    elif result_path.exists() and job.get("status") not in {"completed", "failed"}:
        result = read_json(result_path)
        job["result"] = result
        job["status"] = "completed" if result.get("ok") else "failed"
        job["final_video"] = result.get("final_video")
        job["output_directory"] = result.get("output_directory")
        job["preview"] = result.get("preview")
        job["updated_at"] = time.time()
        write_json(metadata_path(job_id), job)
    return job


def create_video(arguments: dict) -> dict:
    script = str(arguments.get("script") or "").strip()
    if len(script) < 20:
        raise ValueError("`script` must contain at least 20 characters.")
    output_root = Path(
        str(arguments.get("output_root") or DEFAULT_OUTPUT_ROOT)
    ).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=False)
    request_path = job_dir / "request.json"
    result_path = job_dir / "result.json"
    stdout_path = job_dir / "stdout.log"
    stderr_path = job_dir / "stderr.log"

    request = {
        key: value
        for key, value in arguments.items()
        if key not in {"timeout_seconds", "voice_profile_name"}
    }
    request["script"] = script
    request["output_root"] = str(output_root)
    request.setdefault("client_request_id", job_id)
    write_json(request_path, request)

    cmd = [
        sys.executable,
        str(AGENT_RUNNER),
        "--input-json",
        str(request_path),
        "--output-json",
        str(result_path),
        "--mode",
        "direct",
        "--output-root",
        str(output_root),
        "--timeout-seconds",
        str(int(arguments.get("timeout_seconds") or 7200)),
    ]
    voice_profile_name = str(arguments.get("voice_profile_name") or "").strip()
    if voice_profile_name:
        cmd.extend(["--voice-profile-name", voice_profile_name])
    if arguments.get("skip_ppt"):
        cmd.append("--skip-ppt")
    if arguments.get("skip_voice"):
        cmd.append("--skip-voice")
    if arguments.get("skip_composer"):
        cmd.append("--skip-composer")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    stdout_file = stdout_path.open("w", encoding="utf-8")
    stderr_file = stderr_path.open("w", encoding="utf-8")
    try:
        process = subprocess.Popen(
            cmd,
            cwd=str(job_dir),
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=stdout_file,
            stderr=stderr_file,
            creationflags=creationflags,
        )
    finally:
        stdout_file.close()
        stderr_file.close()

    now = time.time()
    job = {
        "ok": True,
        "job_id": job_id,
        "status": "running",
        "created_at": now,
        "updated_at": now,
        "pid": process.pid,
        "client_request_id": request.get("client_request_id"),
        "video_title": request.get("video_title") or request.get("topic"),
        "output_root": str(output_root),
        "job_directory": str(job_dir),
        "request_json": str(request_path),
        "result_json": str(result_path),
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
    }
    PROCESSES[job_id] = process
    write_json(metadata_path(job_id), job)
    return job


def public_job(job: dict, include_result: bool = True) -> dict:
    payload = dict(job)
    for log_key in ("stdout_log", "stderr_log"):
        path_value = payload.get(log_key)
        if path_value and Path(path_value).exists():
            payload[f"{log_key}_tail"] = Path(path_value).read_text(
                encoding="utf-8",
                errors="replace",
            )[-3000:]
    if not include_result:
        payload.pop("result", None)
    return payload


def list_video_jobs(arguments: dict) -> dict:
    limit = max(1, min(int(arguments.get("limit") or 20), 100))
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
    paths = sorted(
        JOBS_ROOT.glob("*/job.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    jobs = []
    for path in paths[:limit]:
        try:
            jobs.append(public_job(refresh_job(path.parent.name), include_result=False))
        except Exception as exc:
            jobs.append({"job_id": path.parent.name, "status": "unknown", "error": str(exc)})
    return {"ok": True, "jobs": jobs, "count": len(jobs)}


def get_video_result(arguments: dict) -> dict:
    job = refresh_job(str(arguments.get("job_id") or "").strip())
    if job.get("status") != "completed":
        return {
            "ok": False,
            "job_id": job.get("job_id"),
            "status": job.get("status"),
            "error": "Video is not completed yet.",
        }
    result = job.get("result") or {}
    return {
        "ok": True,
        "job_id": job["job_id"],
        "status": job["status"],
        "final_video": result.get("final_video"),
        "output_directory": result.get("output_directory"),
        "preview": result.get("preview"),
        "poster_path": result.get("poster_path"),
        "manifest": result.get("manifest"),
    }


def register_sound_effect(arguments: dict) -> dict:
    kind = str(arguments.get("kind") or "").strip().lower()
    if kind not in {"opening", "transition"}:
        raise ValueError("`kind` must be opening or transition.")
    source = Path(str(arguments.get("local_path") or "")).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"Sound effect file not found: {source}")
    extension = source.suffix.lower()
    if extension not in ALLOWED_AUDIO_EXTENSIONS:
        raise ValueError("Supported formats: WAV, MP3, M4A, AAC, FLAC, OGG, OPUS.")
    if source.stat().st_size > MAX_AUDIO_BYTES:
        raise ValueError("Sound effect file must be 50 MB or smaller.")
    ASSET_ROOT.mkdir(parents=True, exist_ok=True)
    target = ASSET_ROOT / (
        f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}{extension}"
    )
    shutil.copy2(source, target)
    return {
        "ok": True,
        "kind": kind,
        "source": str(source),
        "path": str(target),
        "size": target.stat().st_size,
    }


def get_video_schema() -> dict:
    return {
        "ok": True,
        "name": SERVER_NAME,
        "version": SERVER_VERSION,
        "protocols": {
            "mcp": "stdio JSON-RPC",
            "http_openapi": "/openapi.json",
            "cli": ["agent-create-video.ps1", "agent-tool.ps1"],
        },
        "create_video_schema": {
            "type": "object",
            "properties": VIDEO_REQUEST_PROPERTIES,
            "required": ["script"],
            "additionalProperties": False,
        },
        "tools": [tool["name"] for tool in TOOLS],
    }


def call_tool(name: str, arguments: dict) -> dict:
    if name == "get_video_schema":
        return get_video_schema()
    if name == "create_video":
        return create_video(arguments)
    if name == "get_video_job":
        return public_job(refresh_job(str(arguments.get("job_id") or "").strip()))
    if name == "list_video_jobs":
        return list_video_jobs(arguments)
    if name == "get_video_result":
        return get_video_result(arguments)
    if name == "register_sound_effect":
        return register_sound_effect(arguments)
    if name in {
        "get_agent_tool_schema",
        "fetch_hotspots",
        "pick_hotspot_for_video",
        "check_publish_sessions",
        "start_publish_login",
        "prepare_publish",
        "confirm_publish",
        "get_publish_job",
        "list_publish_jobs",
    }:
        return call_agent_tool(name, arguments)
    raise ValueError(f"Unknown tool: {name}")


def handle_request(message: dict) -> dict | None:
    method = message.get("method")
    request_id = message.get("id")
    if method and method.startswith("notifications/"):
        return None
    if request_id is None:
        return None
    try:
        if method == "initialize":
            requested = str((message.get("params") or {}).get("protocolVersion") or "")
            protocol_version = (
                requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
            )
            result = {
                "protocolVersion": protocol_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": (
                    "Use create_video to start a job, then poll get_video_job. "
                    "Use get_video_result after the job is completed."
                ),
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = message.get("params") or {}
            name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise ValueError("Tool arguments must be a JSON object.")
            result = tool_result(call_tool(name, arguments))
        else:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    except Exception as exc:
        if method == "tools/call":
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": tool_result({"ok": False, "error": str(exc)}, is_error=True),
            }
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32603, "message": str(exc)},
        }


def main() -> int:
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
    log(f"{SERVER_NAME} {SERVER_VERSION} ready on stdio")
    for raw_line in sys.stdin.buffer:
        if not raw_line.strip():
            continue
        try:
            message = json.loads(raw_line.decode("utf-8"))
            response = handle_request(message)
            if response is not None:
                emit(response)
        except json.JSONDecodeError as exc:
            emit(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
            )
        except Exception as exc:
            log(f"Unhandled error: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
