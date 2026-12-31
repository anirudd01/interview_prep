"""Post-session review: transcript + his progress-file formats -> session_log.md and update proposals.

Runs automatically at the end of a session. To (re)run it by hand:

    python -m interview_agent.summarizer                      # latest session
    python -m interview_agent.summarizer interview_agent/sessions/2026-10-26_1930
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

from openai import OpenAI

from . import config, context_loader
from .transcript import format_transcript, read_transcript

OUTPUT_FILES = ("session_log.md", "knowledge_map_update.md", "misses_update.md")


def _file_block(title: str, path: Path | None, max_chars: int | None = None) -> str:
    if not path or not path.exists():
        return f"## {title}\n(not found)"
    text = context_loader.read_text(path)
    if max_chars and len(text) > max_chars:
        text = text[:max_chars] + "\n[...truncated]"
    return f"## {title} ({path.relative_to(config.REPO_ROOT).as_posix()})\n{text}"


def _question_banks_for(transcript_text: str) -> list[Path]:
    """The question banks for rounds mentioned in the transcript; all banks if none are named."""
    banks = [config.REPO_ROOT / p for p in context_loader.iter_prep_files() if p.parts[0].lower() == "questions"]
    rounds = set(re.findall(r"\bround\s*(\d)|\bR(\d)\b", transcript_text, re.IGNORECASE))
    nums = {a or b for a, b in rounds}
    picked = [b for b in banks if any(f"ROUND_{n}" in b.name.upper() for n in nums)]
    if re.search(r"\b(SQL|DSA)\b", transcript_text):
        picked += [b for b in banks if "DSA" in b.name.upper()]
    return picked or banks


def build_input(session_dir: Path) -> str:
    turns = read_transcript(session_dir / "transcript.jsonl")
    meta_path = session_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    transcript_text = format_transcript(turns)

    find = context_loader._find
    reference = [
        _file_block("EXISTING SESSION LOG (match this format)", find(r"^session_log.*\.md$"), 8000),
        _file_block("EXISTING KNOWLEDGE MAP", find(r"^knowledge_map.*\.json$")),
        _file_block("EXISTING MISSES LIST (match the Open table format)", find(r"^misses.*\.md$")),
        f"## CURRENT PREP WEEK\n{context_loader._current_week(_session_date(meta, turns))}",
        f"## FILES IN THE REPO (only point at these paths)\n{context_loader.list_files_text()}",
    ]
    reference += [_file_block(f"QUESTION BANK {b.name}", b) for b in _question_banks_for(transcript_text)]
    return (
        f"# SESSION META\n{json.dumps(meta, indent=2)}\n\n"
        f"# TRANSCRIPT\n{transcript_text}\n\n"
        f"# REFERENCE MATERIAL\n\n" + "\n\n".join(reference)
    )


def _session_date(meta: dict, turns: list[dict]) -> date:
    ts = meta.get("started") or (turns[0]["ts"] if turns else None)
    return datetime.fromisoformat(ts).date() if ts else date.today()


def split_outputs(text: str) -> dict[str, str]:
    parts = re.split(r"^=== ([\w.]+\.md) ===\s*$", text, flags=re.MULTILINE)
    return {name: body.strip() + "\n" for name, body in zip(parts[1::2], parts[2::2]) if name in OUTPUT_FILES}


def summarize(session_dir: Path, model: str | None = None, quiet: bool = False) -> list[Path]:
    session_dir = Path(session_dir)
    turns = read_transcript(session_dir / "transcript.jsonl")
    if not any(t["role"] in ("user", "assistant") for t in turns):
        if not quiet:
            print(f"Nothing to summarize in {session_dir} (no spoken turns).")
        return []

    model = model or config.SUMMARY_MODEL
    if not quiet:
        print(f"Writing session review with {model}...", flush=True)
    client = OpenAI(api_key=config.require_api_key())
    response = client.responses.create(
        model=model,
        instructions=(config.PROMPTS_DIR / "summarizer.md").read_text(encoding="utf-8"),
        input=build_input(session_dir),
    )
    text = response.output_text
    outputs = split_outputs(text)
    written = []
    if not outputs:  # model ignored the markers: keep everything rather than lose it
        outputs = {"session_log.md": text}
    for name, body in outputs.items():
        path = session_dir / name
        path.write_text(body, encoding="utf-8")
        written.append(path)
    if response.usage and not quiet:
        print(f"Review tokens: {response.usage.input_tokens} in / {response.usage.output_tokens} out")
    return written


def latest_session_dir() -> Path | None:
    dirs = sorted(p for p in config.SESSIONS_DIR.glob("*") if (p / "transcript.jsonl").exists())
    return dirs[-1] if dirs else None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session_dir", nargs="?", help="session folder (default: latest)")
    parser.add_argument("--model", help=f"text model (default: {config.SUMMARY_MODEL})")
    args = parser.parse_args()
    session_dir = Path(args.session_dir) if args.session_dir else latest_session_dir()
    if not session_dir or not session_dir.exists():
        raise SystemExit("No session folder found.")
    for path in summarize(session_dir, args.model):
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
