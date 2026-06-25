from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import subprocess
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from build_video import BROLL_FIELD_NAME, FIXED_DIR, FIXED_FIELD_NAMES, OUTPUT_DIR, ROOT, create_job_dir, read_active_map


HOST = "127.0.0.1"
PORT = 3847
WEB_ROOT = ROOT / "assets" / "web"
TEXT_FIELDS = {
    "script_text",
    "title_text",
    "script_keywords",
    "title_keywords",
    "intro_broll_choice",
    "outro_broll_choice",
    "output_dir",
}
FIXED_FIELDS = set(FIXED_FIELD_NAMES)
ACTIVE_PATH = FIXED_DIR / "active.json"


def sanitize_filename(name: str) -> str:
    original = name.replace("\\", "/").split("/")[-1].strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", original).strip(" .")
    if cleaned in {"", ".", ".."}:
        suffix = Path(original).suffix.lower()
        return f"upload{suffix}" if suffix else "upload.bin"
    return cleaned


def unique_target_path(directory: Path, filename: str) -> Path:
    target = directory / filename
    if not target.exists():
        return target

    path_name = Path(filename)
    stem = path_name.stem or "upload"
    suffix = path_name.suffix
    index = 2
    while True:
        candidate = directory / f"{stem}_{index}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def ensure_fixed_layout() -> None:
    FIXED_DIR.mkdir(parents=True, exist_ok=True)
    for field in FIXED_FIELD_NAMES:
        (FIXED_DIR / field).mkdir(parents=True, exist_ok=True)


def write_active_map(active: dict[str, str | None]) -> None:
    ensure_fixed_layout()
    payload = {name: active.get(name) or None for name in FIXED_FIELD_NAMES}
    ACTIVE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def fixed_assets_status() -> dict:
    ensure_fixed_layout()
    active = read_active_map()
    status: dict[str, dict] = {}
    for field in FIXED_FIELD_NAMES:
        sub = FIXED_DIR / field
        files = []
        for p in sorted(sub.iterdir()) if sub.exists() else []:
            if not p.is_file():
                continue
            files.append({"filename": p.name, "size": p.stat().st_size})
        active_name = active.get(field)
        if active_name and not any(f["filename"] == active_name for f in files):
            active_name = None
        if not active_name and files:
            active_name = files[0]["filename"]
        status[field] = {
            "folder": str(sub),
            "files": files,
            "active": active_name,
        }
    return {"fixed": status}


def build_config_payload() -> dict:
    return {
        "ok": True,
        "default_output_dir": str(OUTPUT_DIR),
        **fixed_assets_status(),
    }


def parse_multipart(content_type: str, body: bytes):
    match = re.search(r"boundary=(.+)", content_type)
    if not match:
        raise ValueError("Missing multipart boundary.")
    boundary = match.group(1).strip().strip('"').encode("utf-8")
    separator = b"--" + boundary
    for chunk in body.split(separator):
        chunk = chunk.strip()
        if not chunk or chunk == b"--":
            continue
        chunk = chunk.rstrip(b"-")
        header_blob, _, data = chunk.partition(b"\r\n\r\n")
        if not data:
            continue
        headers = {}
        for raw_header in header_blob.decode("utf-8", errors="replace").split("\r\n"):
            if ":" not in raw_header:
                continue
            key, value = raw_header.split(":", 1)
            headers[key.strip().lower()] = value.strip()
        data = data[:-2] if data.endswith(b"\r\n") else data
        disposition = headers.get("content-disposition", "")
        name_match = re.search(r'name="([^"]+)"', disposition)
        file_match = re.search(r'filename="([^"]*)"', disposition)
        if not name_match:
            continue
        field_name = name_match.group(1)
        filename = file_match.group(1) if file_match else None
        yield field_name, filename, data


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoAutoComposer/1.0"

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            return self.serve_file(WEB_ROOT / "index.html", "text/html; charset=utf-8")
        if parsed.path == "/api/configure":
            return self.send_json(build_config_payload())
        if parsed.path.startswith("/assets/"):
            local_path = (ROOT / parsed.path.lstrip("/")).resolve()
            if not str(local_path).startswith(str(ROOT.resolve())) or not local_path.exists():
                return self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            mime = mimetypes.guess_type(str(local_path))[0] or "application/octet-stream"
            return self.serve_file(local_path, mime)
        return self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/configure":
            return self.handle_configure_upload()
        if parsed.path == "/api/configure/activate":
            return self.handle_configure_activate()
        if parsed.path == "/api/configure/open-folder":
            return self.handle_open_folder()
        if parsed.path == "/api/select-output-folder":
            return self.handle_select_output_folder()
        if parsed.path == "/api/configure/delete":
            return self.handle_configure_delete()
        if parsed.path != "/api/render":
            return self.send_error(HTTPStatus.NOT_FOUND, "Not found")
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            content_type = self.headers.get("Content-Type", "")
            body = self.rfile.read(content_length)
            job_dir = create_job_dir()
            input_dir = job_dir / "input"

            for field_name, filename, data in parse_multipart(content_type, body):
                if filename:
                    safe_name = sanitize_filename(filename)
                    if field_name == BROLL_FIELD_NAME:
                        broll_dir = input_dir / BROLL_FIELD_NAME
                        broll_dir.mkdir(parents=True, exist_ok=True)
                        index = len([p for p in broll_dir.iterdir() if p.is_file()]) + 1
                        target = broll_dir / f"{index:03d}_{safe_name}"
                        manifest_path = broll_dir / "manifest.json"
                        try:
                            original_names = json.loads(manifest_path.read_text(encoding="utf-8"))
                            if not isinstance(original_names, dict):
                                original_names = {}
                        except Exception:
                            original_names = {}
                        original_names[target.name] = filename
                        manifest_path.write_text(
                            json.dumps(original_names, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                    else:
                        target = input_dir / f"{field_name}{Path(safe_name).suffix.lower()}"
                    target.write_bytes(data)
                else:
                    if field_name in TEXT_FIELDS:
                        (input_dir / f"{field_name}.txt").write_text(
                            data.decode("utf-8", errors="replace"),
                            encoding="utf-8",
                        )

            result = subprocess.run(
                ["python", str(ROOT / "scripts" / "build_video.py"), "--job-dir", str(job_dir)],
                text=True,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
            (job_dir / "build.log").write_text(
                "\n".join(
                    [
                        f"returncode={result.returncode}",
                        "",
                        "[stdout]",
                        result.stdout,
                        "",
                        "[stderr]",
                        result.stderr,
                    ]
                ),
                encoding="utf-8",
            )
            if result.returncode != 0:
                detail = result.stderr.strip() or result.stdout.strip() or "Build failed"
                raise RuntimeError(f"{detail}\nJob dir: {job_dir}")
            manifest = json.loads(result.stdout.strip())
            return self.send_json({"ok": True, **manifest})
        except Exception as exc:  # noqa: BLE001
            return self.send_json({"ok": False, "error": str(exc)}, status=500)

    def read_json_body(self) -> dict:
        content_length = int(self.headers.get("Content-Length", "0"))
        if content_length <= 0:
            return {}
        raw = self.rfile.read(content_length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def handle_configure_upload(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            content_type = self.headers.get("Content-Type", "")
            body = self.rfile.read(content_length)
            ensure_fixed_layout()
            active = read_active_map()
            saved: list[dict] = []
            for field_name, filename, data in parse_multipart(content_type, body):
                if not filename or field_name not in FIXED_FIELDS:
                    continue
                safe_name = sanitize_filename(filename) or "upload.bin"
                target = unique_target_path(FIXED_DIR / field_name, safe_name)
                target.write_bytes(data)
                active[field_name] = target.name
                saved.append({"field": field_name, "filename": target.name})
            write_active_map(active)
            return self.send_json({"saved": saved, **build_config_payload()})
        except Exception as exc:  # noqa: BLE001
            return self.send_json({"ok": False, "error": str(exc)}, status=500)

    def handle_configure_activate(self):
        try:
            payload = self.read_json_body()
            field = payload.get("field")
            filename = payload.get("filename")
            if field not in FIXED_FIELDS:
                raise ValueError(f"未知的固定素材字段: {field}")
            sub = FIXED_DIR / field
            if filename:
                target = sub / filename
                if not target.exists() or not target.is_file():
                    raise FileNotFoundError(f"文件不存在: {target}")
            active = read_active_map()
            active[field] = filename or None
            write_active_map(active)
            return self.send_json(build_config_payload())
        except Exception as exc:  # noqa: BLE001
            return self.send_json({"ok": False, "error": str(exc)}, status=500)

    def handle_configure_delete(self):
        try:
            payload = self.read_json_body()
            field = payload.get("field")
            filename = payload.get("filename")
            if field not in FIXED_FIELDS or not filename:
                raise ValueError("需要 field 和 filename。")
            target = FIXED_DIR / field / filename
            if target.exists() and target.is_file():
                target.unlink()
            active = read_active_map()
            if active.get(field) == filename:
                active[field] = None
                write_active_map(active)
            return self.send_json(build_config_payload())
        except Exception as exc:  # noqa: BLE001
            return self.send_json({"ok": False, "error": str(exc)}, status=500)

    def handle_open_folder(self):
        try:
            payload = self.read_json_body()
            field = payload.get("field")
            if field not in FIXED_FIELDS:
                raise ValueError(f"未知的固定素材字段: {field}")
            ensure_fixed_layout()
            target_dir = FIXED_DIR / field
            target_dir.mkdir(parents=True, exist_ok=True)
            try:
                import os as _os
                _os.startfile(str(target_dir))  # type: ignore[attr-defined]
            except Exception:
                subprocess.Popen(["explorer", str(target_dir)])
            return self.send_json({"ok": True, "folder": str(target_dir)})
        except Exception as exc:  # noqa: BLE001
            return self.send_json({"ok": False, "error": str(exc)}, status=500)

    def handle_select_output_folder(self):
        try:
            payload = self.read_json_body()
            initial = str(payload.get("initial") or OUTPUT_DIR)
            initial_dir = Path(initial).expanduser()
            if not initial_dir.exists():
                initial_dir = OUTPUT_DIR
            initial_dir.mkdir(parents=True, exist_ok=True)

            selected = self.select_folder_with_powershell(initial_dir)
            if selected is None:
                return self.send_json({"ok": False, "cancelled": True})
            if not selected:
                selected = self.select_folder_with_tkinter(initial_dir)
                if selected is None:
                    return self.send_json({"ok": False, "cancelled": True})
            return self.send_json({"ok": True, "folder": str(selected)})
        except Exception as exc:  # noqa: BLE001
            return self.send_json({"ok": False, "error": str(exc)}, status=500)

    def select_folder_with_powershell(self, initial_dir: Path) -> str | None:
        script = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
Add-Type -ReferencedAssemblies System.Windows.Forms @"
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;

public class WindowWrapper : IWin32Window {
  private IntPtr _handle;
  public WindowWrapper(IntPtr handle) { _handle = handle; }
  public IntPtr Handle { get { return _handle; } }
}

public class NativeWindowApi {
  [DllImport("user32.dll")]
  public static extern IntPtr GetForegroundWindow();

  [DllImport("user32.dll")]
  public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = "选择输出视频保存文件夹"
$dialog.SelectedPath = $env:VIDEO_AUTO_COMPOSER_INITIAL_DIR
$dialog.ShowNewFolderButton = $true
$dialog.RootFolder = [System.Environment+SpecialFolder]::MyComputer
$foreground = [NativeWindowApi]::GetForegroundWindow()
if ($foreground -ne [IntPtr]::Zero) {
  [NativeWindowApi]::SetForegroundWindow($foreground) | Out-Null
  $owner = New-Object WindowWrapper($foreground)
  $result = $dialog.ShowDialog($owner)
} else {
  $result = $dialog.ShowDialog()
}
if ($result -eq [System.Windows.Forms.DialogResult]::OK) {
  Write-Output $dialog.SelectedPath
  exit 0
}
exit 2
"""
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-STA",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            env={**os.environ, "VIDEO_AUTO_COMPOSER_INITIAL_DIR": str(initial_dir)},
        )
        if completed.returncode == 2:
            return None
        if completed.returncode != 0:
            return ""
        return completed.stdout.strip()

    def select_folder_with_tkinter(self, initial_dir: Path) -> str | None:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            selected = filedialog.askdirectory(
                title="选择输出视频保存文件夹",
                initialdir=str(initial_dir),
            )
            return selected or None
        finally:
            root.destroy()

    def log_message(self, format: str, *args):
        return

    def serve_file(self, path: Path, content_type: str):
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, payload: dict, status: int = 200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    url = f"http://{HOST}:{PORT}"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        if sock.connect_ex((HOST, PORT)) == 0:
            print(f"Video Auto Composer already running at {url}")
            webbrowser.open(url)
            return

    server = ThreadingHTTPServer((HOST, PORT), Handler)
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    print(f"Video Auto Composer running at {url}")
    server.serve_forever()


if __name__ == "__main__":
    main()
