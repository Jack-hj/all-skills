from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


SKILL_DIR = Path(__file__).resolve().parents[1]
HTML_PATH = SKILL_DIR / "assets" / "notebooklm-ppt.html"
OUTPUT_ROOT = Path(r"D:\桌面\视频材料\ppt")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
NOTEBOOKLM_EXE = os.environ.get("NOTEBOOKLM_EXE") or shutil.which("notebooklm")
PYTHON_NOTEBOOKLM_EXE = Path(sys.executable).with_name("notebooklm.exe")
PYTHON_SCRIPTS_NOTEBOOKLM_EXE = Path(sys.executable).parent / "Scripts" / "notebooklm.exe"

if PYTHON_SCRIPTS_NOTEBOOKLM_EXE.exists():
    NOTEBOOKLM_EXE = str(PYTHON_SCRIPTS_NOTEBOOKLM_EXE)
elif PYTHON_NOTEBOOKLM_EXE.exists():
    NOTEBOOKLM_EXE = str(PYTHON_NOTEBOOKLM_EXE)


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^\w\u4e00-\u9fff]+", "-", value, flags=re.UNICODE)
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:48] or "notebooklm-ppt"


def run_cli(args: list[str], cwd: Path, timeout: int = 300) -> dict:
    if not NOTEBOOKLM_EXE:
        raise RuntimeError("notebooklm CLI not found. Install notebooklm-py first.")

    completed = subprocess.run(
        [NOTEBOOKLM_EXE, *args],
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    stdout = completed.stdout.strip()
    stderr = completed.stderr.strip()
    if completed.returncode != 0:
        raise RuntimeError(
            "NotebookLM command failed: "
            + " ".join(args)
            + (f"\nSTDOUT:\n{stdout}" if stdout else "")
            + (f"\nSTDERR:\n{stderr}" if stderr else "")
        )
    if stdout:
        try:
            return json.loads(stdout)
        except json.JSONDecodeError:
            return {"raw": stdout, "stderr": stderr}
    return {"stderr": stderr}


def generate_ppt(payload: dict) -> dict:
    source_text = str(payload.get("sourceText", "")).strip()
    description = str(payload.get("description", "")).strip()
    title = str(payload.get("title", "")).strip() or "NotebookLM 中文演示文稿"
    deck_format = payload.get("format") if payload.get("format") in {"detailed", "presenter"} else "presenter"
    length = payload.get("length") if payload.get("length") in {"default", "short"} else "default"
    requested_output_root = str(payload.get("outputRoot", "")).strip()

    if len(source_text) < 20:
        raise ValueError("请先粘贴至少 20 个字符的资料文本。")
    if len(description) < 4:
        raise ValueError("请填写“请描述你想要创建的演示文稿”。")

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    slug = slugify(title or description)
    output_root = Path(requested_output_root).expanduser() if requested_output_root else OUTPUT_ROOT
    output_dir = output_root / f"{slug}-{timestamp}"
    output_dir.mkdir(parents=True, exist_ok=True)

    source_file = output_dir / "source.md"
    source_file.write_text(source_text, encoding="utf-8")
    prompt_file = output_dir / "prompt.txt"
    prompt_file.write_text(description, encoding="utf-8")

    run_cli(["auth", "check", "--test", "--json"], output_dir, timeout=120)

    notebook_title = f"{slug} {timestamp}"
    created = run_cli(["create", notebook_title, "--use", "--json"], output_dir, timeout=180)
    notebook_id = created.get("notebook", {}).get("id") or created.get("active_notebook_id")
    if not notebook_id:
        raise RuntimeError(f"Notebook created but id was not returned: {created}")

    run_cli(["language", "set", "zh_Hans", "--json"], output_dir, timeout=180)
    source = run_cli(
        [
            "source",
            "add",
            str(source_file),
            "--type",
            "file",
            "--title",
            "用户粘贴文本",
            "--json",
        ],
        output_dir,
        timeout=300,
    )
    source_id = source.get("source", {}).get("id")
    if source_id:
        run_cli(["source", "wait", source_id, "--timeout", "180", "--json"], output_dir, timeout=220)

    generation = run_cli(
        [
            "generate",
            "slide-deck",
            "--prompt-file",
            str(prompt_file),
            "--format",
            deck_format,
            "--length",
            length,
            "--language",
            "zh_Hans",
            "--wait",
            "--timeout",
            "1200",
            "--interval",
            "5",
            "--json",
        ],
        output_dir,
        timeout=1300,
    )

    pptx_path = output_dir / "NotebookLM_中文演示文稿.pptx"
    pdf_path = output_dir / "NotebookLM_中文演示文稿.pdf"
    pptx = run_cli(["download", "slide-deck", str(pptx_path), "--format", "pptx", "--force", "--json"], output_dir, timeout=300)
    pdf = run_cli(["download", "slide-deck", str(pdf_path), "--format", "pdf", "--force", "--json"], output_dir, timeout=300)

    return {
        "ok": True,
        "notebookId": notebook_id,
        "sourceId": source_id,
        "taskId": generation.get("task_id") or generation.get("artifact", {}).get("id"),
        "status": generation.get("status", "completed"),
        "outputDir": str(output_dir),
        "pptxPath": str(pptx_path),
        "pdfPath": str(pdf_path),
        "pptxDownload": pptx,
        "pdfDownload": pdf,
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[notebooklm-ppt] {self.address_string()} - {fmt % args}")

    def send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path in {"/", "/index.html"}:
            data = HTML_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/health":
            self.send_json(
                200,
                {
                    "ok": True,
                    "language": "zh_Hans",
                    "notebooklm": NOTEBOOKLM_EXE,
                    "outputRoot": str(OUTPUT_ROOT),
                },
            )
            return
        self.send_error(404)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/generate":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = generate_ppt(payload)
            self.send_json(200, result)
        except Exception as exc:
            self.send_json(500, {"ok": False, "error": str(exc)})


def main() -> None:
    port = int(os.environ.get("NOTEBOOKLM_PPT_PORT", DEFAULT_PORT))
    while True:
        try:
            with socket.create_connection((DEFAULT_HOST, port), timeout=0.2):
                port += 1
        except OSError:
            break
    server = ThreadingHTTPServer((DEFAULT_HOST, port), Handler)
    url = f"http://{DEFAULT_HOST}:{port}/"
    print(f"NotebookLM PPT Studio running at {url}")
    print("Press Ctrl+C to stop.")
    if os.environ.get("NOTEBOOKLM_PPT_NO_OPEN") != "1":
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping NotebookLM PPT Studio.")


if __name__ == "__main__":
    main()
