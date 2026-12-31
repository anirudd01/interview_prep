"""Paths, model names and settings. Every setting can be overridden from interview_agent/.env."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

AGENT_DIR = Path(__file__).resolve().parent
REPO_ROOT = AGENT_DIR.parent
PROMPTS_DIR = AGENT_DIR / "prompts"
SESSIONS_DIR = AGENT_DIR / "sessions"
STATE_DIR = AGENT_DIR / "state"
TEACH_PROGRESS_FILE = STATE_DIR / "teach_progress.json"
ICON_FILE = AGENT_DIR / "assets" / "coach.ico"

MODES = ("teach", "interview")
DEFAULT_MODE = os.getenv("DEFAULT_MODE", "teach")

load_dotenv(AGENT_DIR / ".env")

REALTIME_MODEL = os.getenv("REALTIME_MODEL", "gpt-realtime-2.1")
REALTIME_VOICE = os.getenv("REALTIME_VOICE", "cedar")
TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe")
SUMMARY_MODEL = os.getenv("SUMMARY_MODEL", "gpt-5.5")

# Realtime API pcm16 is 24 kHz, 16-bit, mono.
SAMPLE_RATE = 24_000
CHUNK_MS = 40
INPUT_DEVICE = os.getenv("INPUT_DEVICE") or None
OUTPUT_DEVICE = os.getenv("OUTPUT_DEVICE") or None

# USD per 1M tokens for the realtime model, used only for the cost estimate printed after a session.
# List prices as of mid-2026; check https://openai.com/api/pricing/ and adjust.
REALTIME_PRICES = {"audio_in": 32.0, "audio_out": 64.0, "text_in": 4.0, "text_out": 24.0, "cached_in": 0.40}

# ~4 chars per token, so 48k chars is roughly 12k tokens of instructions.
CONTEXT_CHAR_BUDGET = int(os.getenv("CONTEXT_CHAR_BUDGET", "64000"))
READ_FILE_MAX_CHARS = 12_000

# Folders under the repo root that are never treated as prep material.
SKIP_DIRS = {".git", ".venv", "__pycache__", "interview_agent", "notebooklm", "node_modules"}
PREP_SUFFIXES = {".txt", ".md", ".json", ".docx", ".pdf"}


def require_api_key() -> str:
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key or key.startswith("sk-..."):
        raise SystemExit(
            "OPENAI_API_KEY is missing. Copy interview_agent/.env.example to "
            "interview_agent/.env and set your key."
        )
    return key


def parse_device(value: str | None) -> int | str | None:
    """sounddevice accepts an index or a name substring."""
    if value is None:
        return None
    return int(value) if value.isdigit() else value
