"""Sandbox entrypoint for predicted-stocks-week-01 (Python 3.13, stdlib only).

Copies the bind receipt PREDICTED.json that ships at the repository root to
$output/PREDICTED.json (default /output). The copy is byte-identical on every
run, needs no network, and reads no secrets. Designed to be cwd-robust: the
grader runs with cwd=/, so the repository directory is resolved from the
MAKEFUN_BOT_DIR environment variable when set, else from __file__.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def repo_dir() -> Path:
    override = os.environ.get("MAKEFUN_BOT_DIR", "").strip()
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent


def output_dir() -> Path:
    return Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "").strip() or "/output")


def main() -> int:
    src = repo_dir() / "PREDICTED.json"
    if not src.is_file():
        print(f"main.py: missing {src}", file=sys.stderr)
        return 1
    payload = src.read_bytes()
    dest_dir = output_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "PREDICTED.json"
    # Atomic publish: write to a sibling temp file, chmod, then rename, so a
    # reader never observes a half-written receipt.
    tmp = dest_dir / "PREDICTED.json.part"
    tmp.write_bytes(payload)
    os.chmod(tmp, 0o644)
    os.replace(tmp, dest)
    print(f"main.py: wrote {dest} ({len(payload)} bytes, sha-stable copy)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
