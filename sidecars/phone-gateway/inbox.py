"""Alerts for the phone app's inbox, read from the file the assistant-stocks job writes in Ubuntu.

Ubuntu cannot reach Windows (decision 14), so the job writes in its own home folder and this gateway reads
it through the \\\\wsl.localhost share. Set ASSISTANT_INBOX to read another file.
"""
from __future__ import annotations

import getpass
import json
import os
from pathlib import Path

MAX_ITEMS = 100


def default_path() -> Path:
    if os.environ.get("ASSISTANT_INBOX"):
        return Path(os.environ["ASSISTANT_INBOX"])
    return Path(rf"\\wsl.localhost\Ubuntu-24.04\home\{getpass.getuser()}\.assistant\stocks\inbox.jsonl")


def read_inbox(path: Path, limit: int = 50) -> list[dict]:
    """Newest first. A missing file is an empty inbox; broken lines are skipped."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return []
    out = []
    for line in reversed(lines):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            out.append(item)
            if len(out) >= max(1, min(limit, MAX_ITEMS)):
                break
    return out
