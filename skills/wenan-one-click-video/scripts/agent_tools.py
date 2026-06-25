from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


SKILL_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = Path(__file__).resolve().parents[3]
VENDOR_DIR = SKILL_DIR / "vendor"
DEFAULT_OUTPUT_ROOT = Path(
    os.environ.get("ONE_CLICK_OUTPUT_ROOT") or PROJECT_ROOT / "outputs"
).expanduser().resolve()
HOTSPOT_ROOT = Path(
    os.environ.get("ONE_CLICK_HOTSPOT_ROOT") or DEFAULT_OUTPUT_ROOT / "_agent_hotspots"
).expanduser().resolve()
PUBLISH_ROOT = Path(
    os.environ.get("ONE_CLICK_PUBLISH_ROOT") or DEFAULT_OUTPUT_ROOT / "_agent_publish"
).expanduser().resolve()
DEFAULT_DOUYIN_AGENT_HOME = Path(
    os.environ.get("DOUYIN_AGENT_HOME")
    or DEFAULT_OUTPUT_ROOT / "_platform_sessions" / "douyin-agent"
).expanduser().resolve()
DEFAULT_PLAYWRIGHT_BROWSERS = (
    PROJECT_ROOT.parent / "tools" / "ms-playwright"
    if (PROJECT_ROOT.parent / "tools" / "ms-playwright").exists()
    else PROJECT_ROOT / "tools" / "ms-playwright"
)

HOTSPOT_PLATFORMS = {"weibo", "zhihu", "baidu", "36kr", "douyin", "bilibili"}
PUBLISH_PLATFORMS = {
    "douyin": {
        "name": "Douyin",
        "upload_module": "douyin_agent.scripts.upload",
        "auth_module": "douyin_agent.scripts.auth",
    },
    "kuaishou": {
        "name": "Kuaishou",
        "upload_module": "douyin_agent.scripts.kuaishou_upload",
        "auth_module": "douyin_agent.scripts.kuaishou_auth",
    },
    "channels": {
        "name": "WeChat Channels",
        "upload_module": "douyin_agent.scripts.channels_upload",
        "auth_module": "douyin_agent.scripts.channels_auth",
    },
}


def ensure_vendor_path() -> None:
    vendor = str(VENDOR_DIR)
    if vendor not in sys.path:
        sys.path.insert(0, vendor)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [
        item.strip()
        for item in re.split(r"[#,\s\uff0c\u3001]+", str(value))
        if item.strip()
    ]


def normalize_platforms(value: Any, allowed: set[str], default: list[str]) -> list[str]:
    platforms = normalize_list(value) or list(default)
    normalized = []
    invalid = []
    for platform in platforms:
        key = platform.strip().lower()
        if key in allowed:
            normalized.append(key)
        else:
            invalid.append(platform)
    if invalid:
        raise ValueError(f"Unsupported platform(s): {', '.join(invalid)}")
    return list(dict.fromkeys(normalized))


def missing_modules(modules: list[str]) -> list[str]:
    return [module for module in modules if importlib.util.find_spec(module) is None]


def run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise RuntimeError("agent_tools cannot run inside an already running event loop.")


def tool_schemas() -> dict[str, Any]:
    return {
        "ok": True,
        "tools": {
            "fetch_hotspots": {
                "description": "Fetch current hotspots from supported Chinese content platforms.",
                "platforms": sorted(HOTSPOT_PLATFORMS),
                "fields": ["platforms", "max_items", "output_root", "write_report", "dry_run"],
            },
            "pick_hotspot_for_video": {
                "description": "Pick a hotspot and return video-friendly topic/title/keyword hints.",
                "fields": ["hotspots_json", "hotspots", "platforms", "max_items", "keyword"],
            },
            "check_publish_sessions": {
                "description": "Check saved login sessions for publishing platforms.",
                "platforms": sorted(PUBLISH_PLATFORMS),
                "fields": ["platforms", "account_id"],
            },
            "start_publish_login": {
                "description": "Open an interactive platform login browser after explicit confirmation.",
                "platforms": sorted(PUBLISH_PLATFORMS),
                "fields": ["platform", "account_id", "interactive", "timeout_seconds"],
            },
            "prepare_publish": {
                "description": "Create a pending publish job. This never clicks publish.",
                "platforms": sorted(PUBLISH_PLATFORMS),
                "fields": [
                    "video_path",
                    "title",
                    "platforms",
                    "tags",
                    "cover_path",
                    "schedule_time",
                    "account_id",
                ],
            },
            "confirm_publish": {
                "description": "Execute a prepared publish job after token and phrase confirmation.",
                "safety": (
                    "Requires confirmation_token, confirm_phrase, execute=true, "
                    "and ONE_CLICK_ENABLE_REAL_PUBLISH=1."
                ),
                "fields": [
                    "publish_job_id",
                    "confirmation_token",
                    "confirm_phrase",
                    "execute",
                    "timeout_seconds",
                ],
            },
            "get_publish_job": {"fields": ["publish_job_id"]},
            "list_publish_jobs": {"fields": ["limit"]},
        },
    }


def fetch_hotspots(arguments: dict[str, Any]) -> dict[str, Any]:
    if arguments.get("dry_run"):
        return {
            "ok": True,
            "dry_run": True,
            "platforms": sorted(HOTSPOT_PLATFORMS),
            "required_python_modules": ["httpx", "bs4", "lxml"],
        }

    missing = missing_modules(["httpx", "bs4", "lxml"])
    if missing:
        return {
            "ok": False,
            "error": "missing_dependencies",
            "missing": missing,
            "install_hint": "Run portable/setup.ps1 or pip install httpx beautifulsoup4 lxml.",
        }

    ensure_vendor_path()
    from multi_platform_hotspot.scripts.fetch_hotspots import HotspotFetcher
    from multi_platform_hotspot.scripts.generate_report import generate_html_report

    platforms = normalize_platforms(
        arguments.get("platforms"),
        HOTSPOT_PLATFORMS,
        ["weibo", "zhihu", "baidu", "36kr", "douyin", "bilibili"],
    )
    max_items = max(1, min(int(arguments.get("max_items") or 30), 100))
    output_root = Path(str(arguments.get("output_root") or HOTSPOT_ROOT)).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    fetcher = HotspotFetcher(max_items_per_platform=max_items)
    raw = run_async(fetcher.run(platforms=platforms))
    data = json.loads(raw)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = output_root / f"hotspots-{stamp}.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    report_path = None
    if arguments.get("write_report", True):
        report_path = output_root / f"hotspots-{stamp}.html"
        try:
            generate_html_report(str(json_path), str(report_path))
        except Exception as exc:
            report_path = None
            data.setdefault("report_error", str(exc))

    top_items = flatten_hotspots(data, limit=int(arguments.get("top_n") or 20))
    return {
        "ok": True,
        "platforms": platforms,
        "total_items": data.get("total_items", 0),
        "sources": data.get("sources", []),
        "errors": data.get("errors"),
        "hotspots_json": str(json_path),
        "report_html": str(report_path) if report_path else None,
        "top_items": top_items,
    }


def flatten_hotspots(data: dict[str, Any], limit: int = 20) -> list[dict[str, Any]]:
    rows = []
    results = data.get("results") if isinstance(data, dict) else {}
    if not isinstance(results, dict):
        return rows
    for platform, items in results.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append(
                {
                    "platform": platform,
                    "rank": item.get("rank"),
                    "title": item.get("title"),
                    "heat": item.get("heat"),
                    "heat_raw": item.get("heat_raw"),
                    "url": item.get("url"),
                    "is_hot": item.get("is_hot", False),
                }
            )
    rows.sort(key=lambda item: (int(item.get("rank") or 9999), item.get("platform") or ""))
    return rows[: max(1, min(limit, 100))]


def pick_hotspot_for_video(arguments: dict[str, Any]) -> dict[str, Any]:
    data = arguments.get("hotspots")
    if not isinstance(data, dict):
        hotspots_json = str(arguments.get("hotspots_json") or "").strip()
        if hotspots_json:
            data = read_json(Path(hotspots_json).expanduser().resolve())
        else:
            fetched = fetch_hotspots(
                {
                    "platforms": arguments.get("platforms"),
                    "max_items": arguments.get("max_items") or 20,
                    "write_report": False,
                }
            )
            if not fetched.get("ok"):
                return fetched
            data = read_json(Path(fetched["hotspots_json"]))

    keyword = str(arguments.get("keyword") or "").strip().lower()
    rows = flatten_hotspots(data, limit=100)
    if keyword:
        filtered = [row for row in rows if keyword in str(row.get("title") or "").lower()]
        if filtered:
            rows = filtered
    if not rows:
        return {"ok": False, "error": "No hotspot items available."}
    item = rows[0]
    title = str(item.get("title") or "").strip()
    platform = str(item.get("platform") or "hotspot")
    return {
        "ok": True,
        "selected": item,
        "topic": title,
        "video_title": f"{title}: 这件事为什么突然火了",
        "cover_title": title[:24],
        "keywords": [title, platform, "热点", "短视频"],
        "script_prompt": (
            f"请围绕热点「{title}」生成一条30-60秒短视频文案，"
            "结构为开场钩子、背景解释、关键看点、结尾观点。"
        ),
    }


def publish_job_path(job_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)
    if not safe:
        raise ValueError("Invalid publish_job_id.")
    return PUBLISH_ROOT / safe / "job.json"


def prepare_publish(arguments: dict[str, Any]) -> dict[str, Any]:
    video_path = Path(
        str(arguments.get("video_path") or arguments.get("final_video") or "").strip()
    ).expanduser().resolve()
    if not video_path.is_file():
        raise ValueError(f"Video file not found: {video_path}")
    title = str(arguments.get("title") or arguments.get("video_title") or "").strip()
    if len(title) < 2:
        raise ValueError("`title` is required.")
    platforms = normalize_platforms(arguments.get("platforms"), set(PUBLISH_PLATFORMS), ["douyin"])
    cover_path = str(arguments.get("cover_path") or "").strip()
    if cover_path and not Path(cover_path).expanduser().is_file():
        raise ValueError(f"Cover file not found: {cover_path}")

    tags = normalize_list(arguments.get("tags") or arguments.get("keywords"))
    account_id = str(arguments.get("account_id") or "default").strip() or "default"
    job_id = secrets.token_hex(8)
    token = secrets.token_urlsafe(18)
    phrase_seed = hashlib.sha256(f"{job_id}:{token}:{video_path}".encode("utf-8")).hexdigest()[:8]
    confirm_phrase = f"CONFIRM_PUBLISH:{job_id}:{phrase_seed}"
    now = time.time()
    job = {
        "ok": True,
        "publish_job_id": job_id,
        "status": "prepared",
        "created_at": now,
        "updated_at": now,
        "expires_at": now + 24 * 3600,
        "video_path": str(video_path),
        "title": title,
        "platforms": platforms,
        "tags": tags,
        "cover_path": str(Path(cover_path).expanduser().resolve()) if cover_path else "",
        "schedule_time": str(arguments.get("schedule_time") or "").strip(),
        "account_id": account_id,
        "confirmation_token": token,
        "confirm_phrase": confirm_phrase,
        "safety": {
            "will_publish_now": False,
            "requires_confirm_publish": True,
            "requires_execute_true": True,
            "requires_env": "ONE_CLICK_ENABLE_REAL_PUBLISH=1",
        },
    }
    write_json(publish_job_path(job_id), job)
    return {
        "ok": True,
        "publish_job_id": job_id,
        "status": "prepared",
        "video_path": str(video_path),
        "title": title,
        "platforms": platforms,
        "confirmation_token": token,
        "confirm_phrase": confirm_phrase,
        "expires_at": job["expires_at"],
        "will_publish_now": False,
        "next_step": "Call confirm_publish with the token, phrase, and execute=true.",
    }


def child_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(VENDOR_DIR) + (os.pathsep + existing if existing else "")
    env.setdefault("DOUYIN_AGENT_HOME", str(DEFAULT_DOUYIN_AGENT_HOME))
    if DEFAULT_PLAYWRIGHT_BROWSERS.exists():
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(DEFAULT_PLAYWRIGHT_BROWSERS))
    return env


def check_publish_sessions(arguments: dict[str, Any]) -> dict[str, Any]:
    ensure_vendor_path()
    platforms = normalize_platforms(
        arguments.get("platforms"),
        set(PUBLISH_PLATFORMS),
        ["douyin", "kuaishou", "channels"],
    )
    account_id = str(arguments.get("account_id") or "default").strip() or "default"
    results = {}
    old_home = os.environ.get("DOUYIN_AGENT_HOME")
    os.environ.setdefault("DOUYIN_AGENT_HOME", str(DEFAULT_DOUYIN_AGENT_HOME))
    try:
        for platform in platforms:
            info = PUBLISH_PLATFORMS[platform]
            try:
                module = importlib.import_module(info["auth_module"])
                valid = bool(module.check_session_valid(account_id))
                results[platform] = {
                    "ok": True,
                    "logged_in": valid,
                    "account_id": account_id,
                    "platform_name": info["name"],
                }
            except Exception as exc:
                results[platform] = {
                    "ok": False,
                    "logged_in": False,
                    "account_id": account_id,
                    "platform_name": info["name"],
                    "error": str(exc),
                }
    finally:
        if old_home is None:
            os.environ.pop("DOUYIN_AGENT_HOME", None)
    return {
        "ok": True,
        "account_id": account_id,
        "douyin_agent_home": str(DEFAULT_DOUYIN_AGENT_HOME),
        "results": results,
    }


def start_publish_login(arguments: dict[str, Any]) -> dict[str, Any]:
    platform = normalize_platforms(
        [arguments.get("platform") or "douyin"],
        set(PUBLISH_PLATFORMS),
        ["douyin"],
    )[0]
    account_id = str(arguments.get("account_id") or "default").strip() or "default"
    info = PUBLISH_PLATFORMS[platform]
    if not bool(arguments.get("interactive")):
        return {
            "ok": False,
            "status": "interactive_confirmation_required",
            "platform": platform,
            "account_id": account_id,
            "will_open_browser": False,
            "next_step": "Call start_publish_login again with interactive=true.",
        }
    timeout = max(60, min(int(arguments.get("timeout_seconds") or 300), 1800))
    cmd = [
        sys.executable,
        "-m",
        info["auth_module"],
        "login",
        "--account",
        account_id,
    ]
    completed = subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        env=child_env(),
        cwd=str(PROJECT_ROOT),
    )
    return {
        "ok": completed.returncode == 0,
        "status": "completed" if completed.returncode == 0 else "failed",
        "platform": platform,
        "account_id": account_id,
        "will_open_browser": True,
        "returncode": completed.returncode,
        "stdout_tail": completed.stdout[-4000:],
        "stderr_tail": completed.stderr[-4000:],
        "session_check": check_publish_sessions(
            {"platforms": [platform], "account_id": account_id}
        ),
    }


def confirm_publish(arguments: dict[str, Any]) -> dict[str, Any]:
    job_id = str(arguments.get("publish_job_id") or arguments.get("job_id") or "").strip()
    job = read_json(publish_job_path(job_id))
    if job.get("status") != "prepared":
        raise ValueError(f"Publish job is not prepared: {job.get('status')}")
    if time.time() > float(job.get("expires_at") or 0):
        job["status"] = "expired"
        job["updated_at"] = time.time()
        write_json(publish_job_path(job_id), job)
        return {"ok": False, "publish_job_id": job_id, "status": "expired"}
    if str(arguments.get("confirmation_token") or "") != job.get("confirmation_token"):
        raise ValueError("Invalid confirmation_token.")
    if str(arguments.get("confirm_phrase") or "") != job.get("confirm_phrase"):
        raise ValueError("Invalid confirm_phrase.")
    if not bool(arguments.get("execute")):
        return {
            "ok": False,
            "publish_job_id": job_id,
            "status": "confirmation_checked",
            "will_publish_now": False,
            "error": "`execute` must be true to publish.",
        }
    if os.environ.get("ONE_CLICK_ENABLE_REAL_PUBLISH") != "1":
        return {
            "ok": False,
            "publish_job_id": job_id,
            "status": "blocked_by_safety_gate",
            "will_publish_now": False,
            "error": (
                "Real publishing is disabled. Set ONE_CLICK_ENABLE_REAL_PUBLISH=1 "
                "before calling confirm_publish."
            ),
        }

    timeout = max(60, min(int(arguments.get("timeout_seconds") or 3600), 21600))
    results = {}
    job["status"] = "running"
    job["updated_at"] = time.time()
    write_json(publish_job_path(job_id), job)
    (PUBLISH_ROOT / job_id).mkdir(parents=True, exist_ok=True)
    for platform in job["platforms"]:
        info = PUBLISH_PLATFORMS[platform]
        cmd = [
            sys.executable,
            "-m",
            info["upload_module"],
            "--video",
            job["video_path"],
            "--title",
            job["title"],
            "--account",
            job["account_id"],
        ]
        if job.get("tags"):
            cmd.append("--tags")
            cmd.extend(job["tags"])
        if job.get("cover_path"):
            cmd.extend(["--cover", job["cover_path"]])
        if job.get("schedule_time"):
            cmd.extend(["--schedule", job["schedule_time"]])
        started = time.time()
        try:
            completed = subprocess.run(
                cmd,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                env=child_env(),
                cwd=str(PUBLISH_ROOT / job_id),
            )
        except subprocess.TimeoutExpired as exc:
            results[platform] = {
                "ok": False,
                "returncode": None,
                "duration_seconds": round(time.time() - started, 2),
                "stdout_tail": str(exc.stdout or "")[-3000:],
                "stderr_tail": str(exc.stderr or "")[-3000:],
                "error": f"Publish timed out after {timeout} seconds.",
                "result": None,
            }
            continue
        except Exception as exc:
            results[platform] = {
                "ok": False,
                "returncode": None,
                "duration_seconds": round(time.time() - started, 2),
                "stdout_tail": "",
                "stderr_tail": "",
                "error": str(exc),
                "result": None,
            }
            continue
        parsed = None
        try:
            parsed = json.loads(completed.stdout)
        except Exception:
            pass
        results[platform] = {
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "duration_seconds": round(time.time() - started, 2),
            "stdout_tail": completed.stdout[-3000:],
            "stderr_tail": completed.stderr[-3000:],
            "result": parsed,
        }
    job["results"] = results
    job["status"] = "completed" if all(item["ok"] for item in results.values()) else "failed"
    job["updated_at"] = time.time()
    write_json(publish_job_path(job_id), job)
    return public_publish_job(job)


def public_publish_job(job: dict[str, Any]) -> dict[str, Any]:
    payload = dict(job)
    payload.pop("confirmation_token", None)
    return payload


def get_publish_job(arguments: dict[str, Any]) -> dict[str, Any]:
    job_id = str(arguments.get("publish_job_id") or arguments.get("job_id") or "").strip()
    return public_publish_job(read_json(publish_job_path(job_id)))


def list_publish_jobs(arguments: dict[str, Any]) -> dict[str, Any]:
    limit = max(1, min(int(arguments.get("limit") or 20), 100))
    PUBLISH_ROOT.mkdir(parents=True, exist_ok=True)
    jobs = []
    paths = sorted(
        PUBLISH_ROOT.glob("*/job.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for path in paths[:limit]:
        try:
            jobs.append(public_publish_job(read_json(path)))
        except Exception as exc:
            jobs.append({"publish_job_id": path.parent.name, "ok": False, "error": str(exc)})
    return {"ok": True, "jobs": jobs, "count": len(jobs)}


def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "get_agent_tool_schema":
        return tool_schemas()
    if name == "fetch_hotspots":
        return fetch_hotspots(arguments)
    if name == "pick_hotspot_for_video":
        return pick_hotspot_for_video(arguments)
    if name == "check_publish_sessions":
        return check_publish_sessions(arguments)
    if name == "start_publish_login":
        return start_publish_login(arguments)
    if name == "prepare_publish":
        return prepare_publish(arguments)
    if name == "confirm_publish":
        return confirm_publish(arguments)
    if name == "get_publish_job":
        return get_publish_job(arguments)
    if name == "list_publish_jobs":
        return list_publish_jobs(arguments)
    raise ValueError(f"Unknown agent tool: {name}")
