from __future__ import annotations

import json
import hmac
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

try:
    from agent_tools import call_tool as call_agent_tool
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from agent_tools import call_tool as call_agent_tool


SKILL_DIR = Path(__file__).resolve().parents[1]
HTML_PATH = SKILL_DIR / "assets" / "index.html"
RUNNER = SKILL_DIR / "scripts" / "run_one_click_video.py"
DEFAULT_OUTPUT_ROOT = Path(
    os.environ.get("ONE_CLICK_OUTPUT_ROOT") or Path.cwd() / "outputs"
).expanduser()
UPLOAD_ROOT = Path(
    os.environ.get("ONE_CLICK_UPLOAD_ROOT")
    or DEFAULT_OUTPUT_ROOT / "_uploads" / "sound-effects"
).expanduser()
HOST = os.environ.get("WENAN_ONE_CLICK_VIDEO_HOST", "127.0.0.1").strip() or "127.0.0.1"
API_KEY = os.environ.get("ONE_CLICK_API_KEY", "").strip()
DEFAULT_PORT = 3851
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus"}

JOBS: dict[str, dict] = {}


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^\w\u4e00-\u9fff]+", "-", value, flags=re.UNICODE)
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:48] or "one-click-video"


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_keywords(value) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in re.split(r"[#,\s\uff0c\u3001]+", str(value or "")) if item.strip()]


def normalize_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no", "off", "disabled"}


def safe_filename(value: str) -> str:
    name = Path(value.replace("\\", "/")).name
    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", Path(name).stem, flags=re.UNICODE)
    stem = stem.strip("-.")[:80] or "sound-effect"
    return f"{stem}{Path(name).suffix.lower()}"


def parse_multipart(content_type: str, body: bytes):
    match = re.search(r"boundary=(.+)", content_type)
    if not match:
        raise ValueError("Missing multipart boundary.")
    boundary = match.group(1).strip().strip('"').encode("utf-8")
    for chunk in body.split(b"--" + boundary):
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        if not chunk or chunk == b"--":
            continue
        header_blob, _, data = chunk.partition(b"\r\n\r\n")
        if not data:
            continue
        disposition = ""
        for raw_header in header_blob.decode("utf-8", errors="replace").split("\r\n"):
            if raw_header.lower().startswith("content-disposition:"):
                disposition = raw_header.split(":", 1)[1].strip()
                break
        name_match = re.search(r'name="([^"]+)"', disposition)
        file_match = re.search(r'filename="([^"]*)"', disposition)
        if not name_match:
            continue
        yield name_match.group(1), file_match.group(1) if file_match else None, data


def build_content(payload: dict) -> dict:
    script = str(payload.get("script") or "").strip()
    if len(script) < 20:
        raise ValueError("Please enter a final script with at least 20 characters.")
    video_title = str(payload.get("video_title") or payload.get("videoTitle") or "").strip()
    cover_title = str(payload.get("cover_title") or payload.get("coverTitle") or "").strip()
    if not video_title:
        video_title = cover_title or script[:28]
    if not cover_title:
        cover_title = video_title
    keywords = normalize_keywords(payload.get("keywords"))
    raw_sound_effects_volume = payload.get("sound_effects_volume")
    if raw_sound_effects_volume is None:
        raw_sound_effects_volume = payload.get("soundEffectsVolume")
    if raw_sound_effects_volume in {None, ""}:
        raw_sound_effects_volume = 45
    try:
        sound_effects_volume = int(round(float(raw_sound_effects_volume)))
    except (TypeError, ValueError):
        sound_effects_volume = 45
    return {
        "topic": str(payload.get("topic") or video_title).strip(),
        "script": script,
        "cover_title": cover_title,
        "video_title": video_title,
        "keywords": keywords,
        "xiaohongshu_note": str(payload.get("xiaohongshu_note") or payload.get("xiaohongshuNote") or "").strip(),
        "cover_image_path": str(payload.get("cover_image_path") or payload.get("coverImagePath") or "").strip(),
        "ppt_brief": str(payload.get("ppt_brief") or payload.get("pptBrief") or "").strip(),
        "target_duration": payload.get("target_duration") or payload.get("targetDuration") or 45,
        "voice_speed": payload.get("voice_speed") or payload.get("voiceSpeed") or 1.0,
        "sound_effects_enabled": normalize_bool(
            payload.get("sound_effects_enabled", payload.get("soundEffectsEnabled")),
            default=False,
        ),
        "sound_effects_volume": max(0, min(sound_effects_volume, 100)),
        "opening_sound_effect_path": str(
            payload.get("opening_sound_effect_path")
            or payload.get("openingSoundEffectPath")
            or ""
        ).strip(),
        "transition_sound_effect_path": str(
            payload.get("transition_sound_effect_path")
            or payload.get("transitionSoundEffectPath")
            or ""
        ).strip(),
    }


def agent_schema_payload() -> dict:
    return {
        "ok": True,
        "endpoint": "/api/agent/create-video",
        "status_endpoint": "/api/agent/jobs/{job_id}",
        "method": "POST",
        "content_type": "application/json",
        "required": ["script"],
        "fields": {
            "script": "Final narration/copy text. The agent should generate this before calling the video tool.",
            "topic": "Optional topic, used for task naming when titles are omitted.",
            "video_title": "Optional final video title.",
            "cover_title": "Optional cover/title-card text.",
            "keywords": "Optional list or # separated string.",
            "xiaohongshu_note": "Optional companion post/caption.",
            "ppt_brief": "Optional visual brief for page/image generation.",
            "cover_image_path": "Optional local cover image path.",
            "target_duration": "Optional target seconds, 30 to 600. Default 45.",
            "voice_speed": "Optional voice speed, 0.85 to 1.2. Default 1.0.",
            "sound_effects_enabled": "Optional boolean. Default false; enable only for custom uploaded effects.",
            "sound_effects_volume": "Optional 0 to 100. Default 45.",
            "opening_sound_effect_path": "Optional local audio file path for opening sound effect.",
            "transition_sound_effect_path": "Optional local audio file path for transition sound effect.",
            "output_root": "Optional output directory.",
            "skip_ppt": "Optional boolean for health checks/debug only.",
            "skip_voice": "Optional boolean for health checks/debug only.",
            "skip_composer": "Optional boolean for dry handoff/debug only.",
            "client_request_id": "Optional id supplied by the calling agent.",
        },
        "example": {
            "client_request_id": "agent-demo-001",
            "topic": "Claude Fable 5",
            "video_title": "Claude Fable 5 真正可怕的不是跑分",
            "cover_title": "Claude 进入下一阶段",
            "keywords": ["Claude", "AI智能体", "AI工具"],
            "target_duration": 45,
            "voice_speed": 1.0,
            "sound_effects_enabled": False,
            "sound_effects_volume": 45,
            "script": "这里放 Agent 生成好的最终口播文案，至少二十个字。",
        },
    }


def video_request_json_schema() -> dict:
    return {
        "type": "object",
        "required": ["script"],
        "properties": {
            "script": {"type": "string", "minLength": 20},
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
            "target_duration": {
                "type": "integer",
                "minimum": 30,
                "maximum": 600,
                "default": 45,
            },
            "voice_speed": {
                "type": "number",
                "minimum": 0.85,
                "maximum": 1.2,
                "default": 1.0,
            },
            "sound_effects_enabled": {"type": "boolean", "default": False},
            "sound_effects_volume": {
                "type": "integer",
                "minimum": 0,
                "maximum": 100,
                "default": 45,
            },
            "opening_sound_effect_path": {"type": "string"},
            "transition_sound_effect_path": {"type": "string"},
            "output_root": {"type": "string"},
            "skip_ppt": {"type": "boolean", "default": False},
            "skip_voice": {"type": "boolean", "default": False},
            "skip_composer": {"type": "boolean", "default": False},
        },
        "additionalProperties": True,
    }


def openapi_payload() -> dict:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Universal AI Video API",
            "version": "2.0.0",
            "description": (
                "Agent-friendly API for video generation, hotspot discovery, "
                "safe two-step platform publishing, and sound effects."
            ),
        },
        "servers": [{"url": f"http://{HOST}:{os.environ.get('WENAN_ONE_CLICK_VIDEO_PORT', DEFAULT_PORT)}"}],
        "paths": {
            "/api/health": {
                "get": {
                    "operationId": "getHealth",
                    "summary": "Check service health",
                    "responses": {"200": {"description": "Service status"}},
                }
            },
            "/api/agent/schema": {
                "get": {
                    "operationId": "getVideoSchema",
                    "summary": "Get video request schema",
                    "responses": {"200": {"description": "Video schema"}},
                }
            },
            "/api/agent/tools/schema": {
                "get": {
                    "operationId": "getAgentToolSchema",
                    "summary": "Get hotspot and publishing tool schemas",
                    "responses": {"200": {"description": "Agent tool schemas"}},
                }
            },
            "/api/agent/hotspots/fetch": {
                "post": {
                    "operationId": "fetchHotspots",
                    "summary": "Fetch multi-platform hotspots",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "platforms": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "max_items": {"type": "integer", "default": 30},
                                        "top_n": {"type": "integer", "default": 20},
                                        "write_report": {"type": "boolean", "default": True},
                                        "dry_run": {"type": "boolean", "default": False},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Hotspot results"}},
                }
            },
            "/api/agent/hotspots/pick": {
                "post": {
                    "operationId": "pickHotspotForVideo",
                    "summary": "Pick a hotspot and generate video planning hints",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {"schema": {"type": "object"}}
                        },
                    },
                    "responses": {"200": {"description": "Selected hotspot"}},
                }
            },
            "/api/agent/publish/sessions": {
                "post": {
                    "operationId": "checkPublishSessions",
                    "summary": "Check platform login sessions",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {"schema": {"type": "object"}}
                        },
                    },
                    "responses": {"200": {"description": "Session status"}},
                }
            },
            "/api/agent/publish/login": {
                "post": {
                    "operationId": "startPublishLogin",
                    "summary": "Open an interactive platform login browser",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["interactive"],
                                    "properties": {
                                        "platform": {
                                            "type": "string",
                                            "enum": ["douyin", "kuaishou", "channels"],
                                            "default": "douyin",
                                        },
                                        "account_id": {
                                            "type": "string",
                                            "default": "default",
                                        },
                                        "interactive": {
                                            "type": "boolean",
                                            "default": False,
                                        },
                                        "timeout_seconds": {
                                            "type": "integer",
                                            "default": 300,
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Login result"}},
                }
            },
            "/api/agent/publish/prepare": {
                "post": {
                    "operationId": "preparePublish",
                    "summary": "Prepare a publish job without publishing",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["video_path", "title"],
                                    "properties": {
                                        "video_path": {"type": "string"},
                                        "title": {"type": "string"},
                                        "platforms": {
                                            "type": "array",
                                            "items": {
                                                "type": "string",
                                                "enum": ["douyin", "kuaishou", "channels"],
                                            },
                                        },
                                        "tags": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "cover_path": {"type": "string"},
                                        "schedule_time": {"type": "string"},
                                        "account_id": {"type": "string", "default": "default"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Prepared publish job"}},
                }
            },
            "/api/agent/publish/confirm": {
                "post": {
                    "operationId": "confirmPublish",
                    "summary": "Confirm and execute a prepared publish job",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": [
                                        "publish_job_id",
                                        "confirmation_token",
                                        "confirm_phrase",
                                        "execute",
                                    ],
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Publish result"},
                        "409": {"description": "Publish blocked by safety gate"},
                    },
                }
            },
            "/api/agent/publish/jobs": {
                "get": {
                    "operationId": "listPublishJobs",
                    "summary": "List publish jobs",
                    "responses": {"200": {"description": "Publish jobs"}},
                }
            },
            "/api/agent/publish/jobs/{publish_job_id}": {
                "get": {
                    "operationId": "getPublishJob",
                    "summary": "Get a publish job",
                    "parameters": [
                        {
                            "name": "publish_job_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {"200": {"description": "Publish job"}},
                }
            },
            "/api/agent/create-video": {
                "post": {
                    "operationId": "createVideo",
                    "summary": "Create an asynchronous video job",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": video_request_json_schema()}
                        },
                    },
                    "responses": {
                        "202": {"description": "Video job accepted"},
                        "400": {"description": "Invalid request"},
                    },
                }
            },
            "/api/agent/jobs": {
                "get": {
                    "operationId": "listVideoJobs",
                    "summary": "List in-memory video jobs",
                    "responses": {"200": {"description": "Video jobs"}},
                }
            },
            "/api/agent/jobs/{job_id}": {
                "get": {
                    "operationId": "getVideoJob",
                    "summary": "Get one video job",
                    "parameters": [
                        {
                            "name": "job_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {"description": "Video job"},
                        "404": {"description": "Job not found"},
                    },
                }
            },
            "/api/agent/results/{job_id}": {
                "get": {
                    "operationId": "getVideoResult",
                    "summary": "Get final video result",
                    "parameters": [
                        {
                            "name": "job_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {"description": "Completed video result"},
                        "409": {"description": "Job not completed"},
                        "404": {"description": "Job not found"},
                    },
                }
            },
            "/api/agent/results/{job_id}/video": {
                "get": {
                    "operationId": "viewVideoResult",
                    "summary": "Stream the completed MP4 video",
                    "parameters": [
                        {
                            "name": "job_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "Completed MP4 video",
                            "content": {"video/mp4": {}},
                        },
                        "206": {"description": "Partial video content"},
                        "404": {"description": "Job or video not found"},
                        "409": {"description": "Job not completed"},
                    },
                }
            },
            "/api/agent/results/{job_id}/preview": {
                "get": {
                    "operationId": "previewVideoResult",
                    "summary": "Open the completed video in a browser preview page",
                    "parameters": [
                        {
                            "name": "job_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "Browser video preview",
                            "content": {"text/html": {}},
                        },
                        "404": {"description": "Job or preview not found"},
                        "409": {"description": "Job not completed"},
                    },
                }
            },
            "/api/upload-sfx": {
                "post": {
                    "operationId": "uploadSoundEffect",
                    "summary": "Upload an opening or transition sound effect",
                    "parameters": [
                        {
                            "name": "kind",
                            "in": "query",
                            "required": True,
                            "schema": {
                                "type": "string",
                                "enum": ["opening", "transition"],
                            },
                        }
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "multipart/form-data": {
                                "schema": {
                                    "type": "object",
                                    "required": ["file"],
                                    "properties": {
                                        "file": {"type": "string", "format": "binary"}
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Uploaded sound effect"},
                        "400": {"description": "Invalid upload"},
                    },
                }
            },
        },
        "components": {
            "securitySchemes": {
                "ApiKey": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-API-Key",
                },
                "BearerAuth": {"type": "http", "scheme": "bearer"},
            }
        },
    }


def extract_manifest(status_payload: dict | None) -> dict:
    if not isinstance(status_payload, dict):
        return {}
    composer = ((status_payload.get("steps") or {}).get("composer") or {})
    manifest = composer.get("manifest") or {}
    return manifest if isinstance(manifest, dict) else {}


def agent_job_payload(job_id: str, job: dict) -> dict:
    manifest = extract_manifest(job.get("runner_status"))
    completed = job.get("status") == "completed"
    return {
        "ok": True,
        "job_id": job_id,
        "status": job.get("status"),
        "video_title": job.get("video_title"),
        "client_request_id": job.get("client_request_id"),
        "output_root": job.get("output_root"),
        "workspace": job.get("workspace"),
        "task_dir": job.get("task_dir"),
        "content_json": job.get("content_json"),
        "final_video": job.get("output_video") or manifest.get("output_video"),
        "output_directory": manifest.get("output_directory"),
        "preview": manifest.get("output_preview"),
        "video_url": f"/api/agent/results/{job_id}/video" if completed else None,
        "preview_url": f"/api/agent/results/{job_id}/preview" if completed else None,
        "poster_path": manifest.get("poster_path"),
        "manifest": manifest or None,
        "returncode": job.get("returncode"),
        "error": job.get("error"),
        "stderr_tail": (job.get("stderr") or "")[-1800:],
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
    }


def run_job(
    job_id: str,
    content: dict,
    output_root: Path,
    skip_ppt: bool,
    skip_voice: bool,
    skip_composer: bool,
) -> None:
    job = JOBS[job_id]
    try:
        workspace = output_root / "_one_click_video_ui" / f"{slugify(content['video_title'])}-{time.strftime('%Y%m%d-%H%M%S')}-{job_id[:6]}"
        workspace.mkdir(parents=True, exist_ok=True)
        content_path = workspace / "content.json"
        write_json(content_path, content)
        job["content_json"] = str(content_path)
        job["workspace"] = str(workspace)
        job["status"] = "running"
        job["updated_at"] = time.time()

        cmd = [
            sys.executable,
            str(RUNNER),
            "--content-json",
            str(content_path),
            "--output-root",
            str(output_root),
        ]
        if skip_ppt:
            cmd.append("--skip-ppt")
        if skip_voice:
            cmd.append("--skip-voice")
        if skip_composer:
            cmd.append("--skip-composer")

        process = subprocess.Popen(
            cmd,
            cwd=str(workspace),
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        stdout, stderr = process.communicate()
        job["stdout"] = stdout
        job["stderr"] = stderr
        job["returncode"] = process.returncode
        job["updated_at"] = time.time()

        status_payload = None
        try:
            status_payload = json.loads(stdout)
        except Exception:
            pass
        job["runner_status"] = status_payload

        output_video = None
        if isinstance(status_payload, dict):
            composer = ((status_payload.get("steps") or {}).get("composer") or {})
            manifest = composer.get("manifest") or {}
            output_video = manifest.get("output_video")
            job["task_dir"] = status_payload.get("task_dir")
        job["output_video"] = output_video
        job["status"] = "completed" if process.returncode == 0 else "failed"
    except Exception as exc:
        job["status"] = "failed"
        job["error"] = str(exc)
        job["updated_at"] = time.time()


class Handler(BaseHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, X-API-Key",
        )
        super().end_headers()

    def is_authorized(self) -> bool:
        if not API_KEY:
            return True
        supplied = self.headers.get("X-API-Key", "").strip()
        authorization = self.headers.get("Authorization", "").strip()
        if authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        return bool(supplied) and hmac.compare_digest(supplied, API_KEY)

    def require_api_authorization(self, path: str) -> bool:
        if not path.startswith("/api/") or self.is_authorized():
            return True
        self.send_json({"ok": False, "error": "unauthorized"}, status=401)
        return False

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path in {"/", "/index.html"}:
            return self.serve_file(HTML_PATH, "text/html; charset=utf-8")
        if path in {"/openapi.json", "/api/openapi.json"}:
            return self.send_json(openapi_payload())
        if not self.require_api_authorization(path):
            return
        if path == "/api/health":
            return self.send_json(
                {
                    "ok": True,
                    "output_root": str(DEFAULT_OUTPUT_ROOT),
                    "runner": str(RUNNER),
                    "host": HOST,
                    "api_key_required": bool(API_KEY),
                    "openapi": "/openapi.json",
                    "agent_tools": "/api/agent/tools/schema",
                }
            )
        if path == "/api/agent/schema":
            return self.send_json(agent_schema_payload())
        if path == "/api/agent/tools/schema":
            return self.send_json(call_agent_tool("get_agent_tool_schema", {}))
        if path == "/api/agent/publish/jobs":
            query = parse_qs(parsed.query)
            limit = (query.get("limit") or [20])[0]
            return self.send_json(call_agent_tool("list_publish_jobs", {"limit": limit}))
        if path.startswith("/api/agent/publish/jobs/"):
            publish_job_id = path.rsplit("/", 1)[-1]
            try:
                return self.send_json(
                    call_agent_tool(
                        "get_publish_job",
                        {"publish_job_id": publish_job_id},
                    )
                )
            except Exception as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=404)
        if path == "/api/agent/jobs":
            jobs = [
                agent_job_payload(job_id, job)
                for job_id, job in sorted(
                    JOBS.items(),
                    key=lambda item: item[1].get("created_at", 0),
                    reverse=True,
                )
            ]
            return self.send_json({"ok": True, "jobs": jobs, "count": len(jobs)})
        if path.startswith("/api/agent/results/"):
            result_path = path[len("/api/agent/results/"):].strip("/")
            result_parts = result_path.split("/") if result_path else []
            job_id = result_parts[0] if result_parts else ""
            job = JOBS.get(job_id)
            if not job:
                return self.send_json({"ok": False, "error": "job not found"}, status=404)
            payload = agent_job_payload(job_id, job)
            if payload.get("status") != "completed":
                return self.send_json(payload, status=409)
            if len(result_parts) == 2:
                asset = result_parts[1]
                if asset in {"video", "final.mp4"}:
                    video_path = payload.get("final_video")
                    if not video_path:
                        return self.send_json({"ok": False, "error": "video not found"}, status=404)
                    return self.serve_file(Path(video_path), "video/mp4")
                if asset == "preview":
                    preview_path = payload.get("preview")
                    if not preview_path:
                        return self.send_json({"ok": False, "error": "preview not found"}, status=404)
                    return self.serve_file(Path(preview_path), "text/html; charset=utf-8")
                return self.send_json({"ok": False, "error": "result asset not found"}, status=404)
            if len(result_parts) != 1:
                return self.send_json({"ok": False, "error": "invalid result path"}, status=404)
            return self.send_json(payload)
        if path.startswith("/api/agent/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            job = JOBS.get(job_id)
            if not job:
                return self.send_json({"ok": False, "error": "job not found"}, status=404)
            return self.send_json(agent_job_payload(job_id, job))
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            job = JOBS.get(job_id)
            if not job:
                return self.send_json({"ok": False, "error": "job not found"}, status=404)
            return self.send_json({"ok": True, "job": job})
        return self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if not self.require_api_authorization(parsed.path):
            return
        if parsed.path == "/api/upload-sfx":
            return self.handle_sfx_upload(parsed)
        agent_tool_routes = {
            "/api/agent/hotspots/fetch": "fetch_hotspots",
            "/api/agent/hotspots/pick": "pick_hotspot_for_video",
            "/api/agent/publish/sessions": "check_publish_sessions",
            "/api/agent/publish/login": "start_publish_login",
            "/api/agent/publish/prepare": "prepare_publish",
            "/api/agent/publish/confirm": "confirm_publish",
        }
        if parsed.path in agent_tool_routes:
            try:
                result = call_agent_tool(agent_tool_routes[parsed.path], self.read_json())
                status = 200
                if result.get("status") == "blocked_by_safety_gate":
                    status = 409
                return self.send_json(result, status=status)
            except Exception as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
        is_agent_request = parsed.path == "/api/agent/create-video"
        if parsed.path != "/api/run" and not is_agent_request:
            return self.send_error(HTTPStatus.NOT_FOUND, "Not found")
        try:
            payload = self.read_json()
            content = build_content(payload)
            output_root = Path(str(payload.get("output_root") or payload.get("outputRoot") or DEFAULT_OUTPUT_ROOT)).expanduser()
            skip_ppt = bool(payload.get("skip_ppt") or payload.get("skipPpt"))
            skip_voice = bool(payload.get("skip_voice") or payload.get("skipVoice"))
            skip_composer = bool(payload.get("skip_composer") or payload.get("skipComposer"))
            job_id = uuid.uuid4().hex[:12]
            JOBS[job_id] = {
                "id": job_id,
                "status": "queued",
                "created_at": time.time(),
                "updated_at": time.time(),
                "video_title": content["video_title"],
                "output_root": str(output_root),
                "client_request_id": str(payload.get("client_request_id") or payload.get("clientRequestId") or "").strip(),
                "agent": is_agent_request,
                "skip_ppt": skip_ppt,
                "skip_voice": skip_voice,
                "skip_composer": skip_composer,
            }
            thread = threading.Thread(
                target=run_job,
                args=(job_id, content, output_root, skip_ppt, skip_voice, skip_composer),
                daemon=True,
            )
            thread.start()
            if is_agent_request:
                return self.send_json(
                    {
                        "ok": True,
                        "job_id": job_id,
                        "status": "queued",
                        "client_request_id": JOBS[job_id]["client_request_id"] or None,
                        "status_url": f"/api/agent/jobs/{job_id}",
                        "legacy_status_url": f"/api/jobs/{job_id}",
                    },
                    status=202,
                )
            return self.send_json({"ok": True, "job_id": job_id})
        except Exception as exc:
            return self.send_json({"ok": False, "error": str(exc)}, status=400)

    def handle_sfx_upload(self, parsed) -> None:
        try:
            kind = (parse_qs(parsed.query).get("kind") or [""])[0].strip().lower()
            if kind not in {"opening", "transition"}:
                raise ValueError("Invalid sound effect type.")
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                raise ValueError("Please select an audio file.")
            if length > MAX_UPLOAD_BYTES:
                raise ValueError("Audio file must be 50 MB or smaller.")
            content_type = self.headers.get("Content-Type", "")
            if "multipart/form-data" not in content_type.lower():
                raise ValueError("Upload must use multipart/form-data.")
            body = self.rfile.read(length)
            upload = next(
                (
                    (filename, data)
                    for field_name, filename, data in parse_multipart(content_type, body)
                    if field_name == "file" and filename
                ),
                None,
            )
            if not upload:
                raise ValueError("No audio file found in upload.")
            filename, data = upload
            clean_name = safe_filename(filename)
            extension = Path(clean_name).suffix.lower()
            if extension not in ALLOWED_AUDIO_EXTENSIONS:
                raise ValueError("Supported formats: WAV, MP3, M4A, AAC, FLAC, OGG, OPUS.")
            if not data:
                raise ValueError("Uploaded audio file is empty.")
            UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
            target = UPLOAD_ROOT / (
                f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}-{clean_name}"
            )
            target.write_bytes(data)
            if not target.exists() or target.stat().st_size != len(data):
                raise OSError("Uploaded audio file could not be saved completely.")
            return self.send_json(
                {
                    "ok": True,
                    "kind": kind,
                    "filename": filename,
                    "path": str(target.resolve()),
                    "size": len(data),
                }
            )
        except Exception as exc:
            return self.send_json({"ok": False, "error": str(exc)}, status=400)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw else {}

    def serve_file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            return self.send_error(HTTPStatus.NOT_FOUND, "Not found")
        file_size = path.stat().st_size
        start = 0
        end = max(file_size - 1, 0)
        status = HTTPStatus.OK
        range_header = self.headers.get("Range", "").strip()
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
            if not match or (not match.group(1) and not match.group(2)):
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else end
            else:
                suffix_length = int(match.group(2))
                start = max(file_size - suffix_length, 0)
            end = min(end, file_size - 1)
            if start >= file_size or start > end:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            status = HTTPStatus.PARTIAL_CONTENT
        content_length = max(end - start + 1, 0)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = content_length
            while remaining > 0:
                chunk = handle.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def send_json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[wenan-one-click-video] {fmt % args}")


def main() -> None:
    port = int(os.environ.get("WENAN_ONE_CLICK_VIDEO_PORT", DEFAULT_PORT))
    if HOST not in {"127.0.0.1", "localhost", "::1"} and not API_KEY:
        raise RuntimeError(
            "ONE_CLICK_API_KEY is required when WENAN_ONE_CLICK_VIDEO_HOST is not loopback."
        )
    server = ThreadingHTTPServer((HOST, port), Handler)
    url = f"http://{HOST}:{port}/"
    print(f"Wenan One-Click Video Studio running at {url}")
    print("Press Ctrl+C to stop.")
    server.serve_forever()


if __name__ == "__main__":
    main()
