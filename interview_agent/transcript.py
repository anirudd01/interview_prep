"""Append-only JSONL transcript. Every line is flushed and fsynced, so a crash loses nothing."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path


class TranscriptWriter:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(path, "a", encoding="utf-8")

    def write(self, role: str, text: str) -> None:
        line = {"ts": datetime.now().isoformat(timespec="seconds"), "role": role, "text": text}
        self._f.write(json.dumps(line, ensure_ascii=False) + "\n")
        self._f.flush()
        os.fsync(self._f.fileno())

    def close(self) -> None:
        if not self._f.closed:
            self._f.close()


def read_transcript(path: Path) -> list[dict]:
    """Read a transcript, skipping a half-written last line if the process died mid-write."""
    turns = []
    if not path.exists():
        return turns
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            turns.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return turns


def format_transcript(turns: list[dict]) -> str:
    return "\n".join(f"[{t['ts']}] {t['role'].upper()}: {t['text']}" for t in turns)
