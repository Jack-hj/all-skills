from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from agent_tools import call_tool, write_json
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from agent_tools import call_tool, write_json


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Universal agent tool runner.")
    parser.add_argument("--tool", required=True, help="Tool name, e.g. fetch_hotspots.")
    parser.add_argument("--input-json", default="", help="JSON request file.")
    parser.add_argument("--output-json", default="", help="Optional JSON result file.")
    args = parser.parse_args()

    try:
        payload = read_json(Path(args.input_json)) if args.input_json else {}
        result = call_tool(args.tool, payload)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}

    if args.output_json:
        write_json(Path(args.output_json), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
