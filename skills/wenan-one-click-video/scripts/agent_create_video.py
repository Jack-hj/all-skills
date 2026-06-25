from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUNNER = Path(
    os.environ.get("ONE_CLICK_RUNNER")
    or Path(__file__).resolve().with_name("run_one_click_video.py")
)
DEFAULT_OUTPUT_ROOT = Path(
    os.environ.get("ONE_CLICK_OUTPUT_ROOT") or PROJECT_ROOT / "outputs"
)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^\w\u4e00-\u9fff]+", "-", value, flags=re.UNICODE)
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:48] or "agent-video"


def normalize_request(raw: dict, args: argparse.Namespace) -> dict:
    request = dict(raw)
    if not str(request.get("script") or "").strip():
        request["script"] = str(
            request.get("final_script")
            or request.get("narration")
            or request.get("voice_text")
            or ""
        ).strip()
    if len(str(request.get("script") or "").strip()) < 20:
        raise ValueError("Agent request must include `script` with at least 20 characters.")

    if args.output_root:
        request["output_root"] = args.output_root
    if args.target_duration is not None:
        request["target_duration"] = args.target_duration
    if args.voice_speed is not None:
        request["voice_speed"] = args.voice_speed
    if args.voice_profile_name:
        request["voice_profile_name"] = args.voice_profile_name
    if args.skip_ppt:
        request["skip_ppt"] = True
    if args.skip_voice:
        request["skip_voice"] = True
    if args.skip_composer:
        request["skip_composer"] = True

    request.setdefault("topic", request.get("video_title") or request.get("cover_title") or "Agent 一键视频")
    request.setdefault("target_duration", 45)
    request.setdefault("voice_speed", 1.0)
    request.setdefault("sound_effects_enabled", False)
    request.setdefault("sound_effects_volume", 45)
    return request


def http_json(
    url: str,
    payload: dict | None = None,
    timeout: int = 60,
    api_key: str = "",
) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        method = "POST"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
    return json.loads(text) if text else {}


def manifest_from_status(status: dict | None) -> dict:
    if not isinstance(status, dict):
        return {}
    composer = ((status.get("steps") or {}).get("composer") or {})
    manifest = composer.get("manifest") or {}
    return manifest if isinstance(manifest, dict) else {}


def direct_create_video(request: dict, args: argparse.Namespace) -> dict:
    output_root = Path(
        str(request.get("output_root") or DEFAULT_OUTPUT_ROOT)
    ).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    request_id = str(
        request.get("client_request_id")
        or request.get("request_id")
        or f"agent-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    workspace = output_root / "_agent_requests" / f"{slugify(request.get('video_title') or request.get('topic') or request_id)}-{request_id}"
    workspace.mkdir(parents=True, exist_ok=True)
    content_path = workspace / "content.json"
    write_json(content_path, request)

    cmd = [
        sys.executable,
        str(RUNNER),
        "--content-json",
        str(content_path),
        "--output-root",
        str(output_root),
    ]
    if args.target_duration is not None:
        cmd.extend(["--target-duration", str(args.target_duration)])
    if args.voice_speed is not None:
        cmd.extend(["--speed-factor", str(args.voice_speed)])
    if args.voice_profile_name:
        cmd.extend(["--voice-profile-name", args.voice_profile_name])
    if args.skip_ppt:
        cmd.append("--skip-ppt")
    if args.skip_voice:
        cmd.append("--skip-voice")
    if args.skip_composer:
        cmd.append("--skip-composer")

    completed = subprocess.run(
        cmd,
        cwd=str(workspace),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=args.timeout_seconds,
    )
    try:
        status = json.loads(completed.stdout)
    except json.JSONDecodeError:
        status = None
    manifest = manifest_from_status(status)
    ok = completed.returncode == 0 and bool(status and status.get("ok"))
    return {
        "ok": ok,
        "mode": "direct",
        "request_id": request_id,
        "content_json": str(content_path),
        "workspace": str(workspace),
        "task_dir": status.get("task_dir") if isinstance(status, dict) else None,
        "final_video": manifest.get("output_video"),
        "output_directory": manifest.get("output_directory"),
        "preview": manifest.get("output_preview"),
        "poster_path": manifest.get("poster_path"),
        "manifest": manifest or None,
        "runner_status": status,
        "returncode": completed.returncode,
        "stderr_tail": completed.stderr[-3000:],
    }


def http_create_video(request: dict, args: argparse.Namespace) -> dict:
    server_url = args.server_url.rstrip("/")
    api_key = args.api_key or os.environ.get("ONE_CLICK_API_KEY", "")
    create_result = http_json(
        f"{server_url}/api/agent/create-video",
        request,
        timeout=60,
        api_key=api_key,
    )
    result = {
        "ok": bool(create_result.get("ok")),
        "mode": "http",
        "server_url": server_url,
        "create_result": create_result,
        "job_id": create_result.get("job_id"),
        "status_url": f"{server_url}{create_result.get('status_url') or ''}",
    }
    if not create_result.get("ok") or not args.wait:
        return result

    deadline = time.time() + args.timeout_seconds
    while time.time() < deadline:
        status = http_json(
            f"{server_url}/api/agent/jobs/{create_result['job_id']}",
            timeout=60,
            api_key=api_key,
        )
        result["job"] = status
        if status.get("status") in {"completed", "failed"}:
            result["ok"] = status.get("status") == "completed"
            result["final_video"] = status.get("final_video")
            result["output_directory"] = status.get("output_directory")
            result["preview"] = status.get("preview")
            result["manifest"] = status.get("manifest")
            return result
        time.sleep(args.poll_interval)
    result["ok"] = False
    result["error"] = "Timed out waiting for video job."
    return result


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Agent-friendly one-click video creator.")
    parser.add_argument("--input-json", required=True, help="Agent request JSON.")
    parser.add_argument("--output-json", default="", help="Optional path to write normalized result JSON.")
    parser.add_argument("--mode", choices=["direct", "http"], default="direct")
    parser.add_argument("--server-url", default="http://127.0.0.1:3851")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--wait", action="store_true", help="Wait for HTTP jobs to finish. Direct mode always waits.")
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--output-root", default="")
    parser.add_argument("--voice-profile-name", default="")
    parser.add_argument("--target-duration", type=int, default=None)
    parser.add_argument("--voice-speed", type=float, default=None)
    parser.add_argument("--skip-ppt", action="store_true")
    parser.add_argument("--skip-voice", action="store_true")
    parser.add_argument("--skip-composer", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Only normalize and echo the agent request.")
    args = parser.parse_args()

    try:
        request = normalize_request(read_json(Path(args.input_json)), args)
        if args.dry_run:
            result = {"ok": True, "mode": "dry-run", "request": request}
        elif args.mode == "direct":
            result = direct_create_video(request, args)
        else:
            result = http_create_video(request, args)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}

    if args.output_json:
        write_json(Path(args.output_json), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
