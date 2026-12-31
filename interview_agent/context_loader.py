"""Find the prep material in the repo and build a compact context block for the interviewer.

Everything here is read-only. Files are discovered by name pattern (knowledge_map*, session_log*,
misses*, *TODO*, resume / SOURCE_OF_TRUTH, questions/), so it keeps working if files move.
What doesn't fit in the budget stays reachable through the list_files / read_file tools.
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

from . import config


# ---------------------------------------------------------------- file access


def iter_prep_files() -> list[Path]:
    """All prep files under the repo root, relative paths, sorted."""
    found = []
    for path in config.REPO_ROOT.rglob("*"):
        rel = path.relative_to(config.REPO_ROOT)
        if any(part in config.SKIP_DIRS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_file() and path.suffix.lower() in config.PREP_SUFFIXES:
            found.append(rel)
    return sorted(found, key=lambda p: p.as_posix().lower())


def resolve_prep_path(rel: str) -> Path:
    """Resolve a user/agent-supplied path, refusing anything outside the repo or inside interview_agent/."""
    path = (config.REPO_ROOT / rel.strip().lstrip("/\\")).resolve()
    if not path.is_relative_to(config.REPO_ROOT) or path.is_relative_to(config.AGENT_DIR):
        raise ValueError(f"{rel!r} is outside the prep material")
    if not path.is_file():
        raise FileNotFoundError(f"{rel!r} not found; call list_files to see what exists")
    return path


def read_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    if suffix == ".pdf":
        return "(PDF files can't be read; export the PDF to .txt or .md and put it in the repo.)"
    return path.read_text(encoding="utf-8", errors="replace")


def read_file_window(rel: str, find: str = "", start_char: int = 0) -> str:
    """Return up to READ_FILE_MAX_CHARS of a prep file, optionally starting near the first match of `find`."""
    path = resolve_prep_path(rel)
    text = read_text(path)
    if find:
        idx = text.lower().find(find.lower())
        if idx < 0:
            return f"'{find}' not found in {rel} ({len(text)} chars). Try a shorter search string."
        start_char = max(0, idx - 300)
    end = start_char + config.READ_FILE_MAX_CHARS
    chunk = text[start_char:end]
    if end < len(text):
        chunk += f"\n\n[truncated: showing chars {start_char}-{end} of {len(text)}; call again with start_char={end}]"
    return chunk


def list_files_text() -> str:
    lines = []
    for rel in iter_prep_files():
        size_kb = (config.REPO_ROOT / rel).stat().st_size / 1024
        lines.append(f"{rel.as_posix()} ({size_kb:.0f} KB)")
    return "\n".join(lines)


def _find(pattern: str) -> Path | None:
    """First prep file whose name matches the regex (case-insensitive)."""
    for rel in iter_prep_files():
        if re.search(pattern, rel.name, re.IGNORECASE):
            return config.REPO_ROOT / rel
    return None


# ---------------------------------------------------------------- sections


def _resume() -> str:
    path = _find(r"source_of_truth") or _find(r"resume|\bcv\b")
    return read_text(path).strip() if path else ""


def _knowledge_map() -> str:
    path = _find(r"^knowledge_map.*\.json$")
    if not path:
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return read_text(path)[:6000]
    lines = []
    for key, area in data.get("skill_areas", {}).items():
        notes = area.get("notes", "")
        lines.append(
            f"- {key} [{area.get('level', '?')}/{area.get('trend', '?')}, "
            f"{area.get('source_round', '')}]: {area.get('label', '')}. Notes: {notes[:260]}"
        )
    return "\n".join(lines)


def _open_misses() -> str:
    path = _find(r"^misses.*\.md$")
    if not path:
        return ""
    text = read_text(path)
    open_part = re.split(r"^## Open\s*$", text, flags=re.MULTILINE)[-1]
    open_part = re.split(r"^## ", open_part, flags=re.MULTILINE)[0]
    rows = []
    for line in open_part.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and re.match(r"\d{4}-\d{2}-\d{2}", cells[0]):
            added, ref, missed, fix, hits = cells[:5]
            rows.append(f"- {ref} ({hits}): {missed} -> expected: {fix[:220]}")
    return "\n".join(rows)


def _recent_sessions(n: int = 3) -> str:
    path = _find(r"^session_log.*\.md$")
    if not path:
        return ""
    entries = re.split(r"^(?=## \d{4}-\d{2}-\d{2})", read_text(path), flags=re.MULTILINE)
    entries = [e.strip().rstrip("-").strip() for e in entries if re.match(r"## \d{4}", e)]
    return "\n\n".join(entries[:n])  # newest entry is at the top


def _week_sections(today: date) -> tuple[str, str]:
    """(the PREP_TODO week whose '(Mon … → Sun …)' range contains today, the voice-agent notes section)."""
    path = _find(r"todo.*\.md$")
    if not path:
        return "", ""
    sections = re.split(r"^(?=#{2,3} )", read_text(path), flags=re.MULTILINE)
    year = today.year
    chosen = voice_notes = ""
    for sec in sections:
        heading = sec.splitlines()[0] if sec else ""
        if "voice agent" in heading.lower():
            voice_notes = sec.strip()
        m = re.search(r"\((?:\w+ )?(?:(\d{4})-)?(\d{2})-(\d{2}) → (?:\w+ )?(?:(\d{4})-)?(\d{2})-(\d{2})\)", heading)
        if not m or not heading.startswith("### Week") or chosen:
            continue
        y1 = int(m.group(1) or year)
        start = date(y1, int(m.group(2)), int(m.group(3)))
        y2 = int(m.group(4) or (y1 + 1 if int(m.group(5)) < start.month else y1))
        end = date(y2, int(m.group(5)), int(m.group(6)))
        year = y2
        if start <= today <= end:
            chosen = sec.strip()
    return chosen, voice_notes


def _week_lesson_plan(week_section: str) -> Path | None:
    week = re.search(r"Week (\d+)", week_section.splitlines()[0]) if week_section else None
    return _find(rf"^W{int(week.group(1)):02d}_.*\.md$") if week else None


def _current_week(today: date) -> str:
    chosen, voice_notes = _week_sections(today)
    if not chosen:
        return voice_notes
    teach = _week_lesson_plan(chosen)
    teach_line = f"\nLesson plan for this week: {teach.relative_to(config.REPO_ROOT).as_posix()}" if teach else ""
    return f"{chosen}{teach_line}\n\n{voice_notes}"


# ---------------------------------------------------------------- teaching position (resume)


def load_teach_progress() -> dict:
    try:
        return json.loads(config.TEACH_PROGRESS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_teach_progress(lesson: str, covered: str, next_up: str, notes: str = "") -> dict:
    """Overwrite the current position and keep a short history, so the next teach session can resume."""
    data = load_teach_progress()
    entry = {"updated": datetime.now().isoformat(timespec="seconds"), "lesson": lesson,
             "covered": covered, "next_up": next_up, "notes": notes}
    history = ([data["current"]] if data.get("current") else []) + data.get("history", [])
    data = {"current": entry, "history": history[:20]}
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.TEACH_PROGRESS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(config.TEACH_PROGRESS_FILE)
    return entry


def _teach_position() -> str:
    data = load_teach_progress()
    cur = data.get("current")
    if not cur:
        return ""
    lines = [f"Last saved {cur['updated']}: lesson {cur['lesson']}",
             f"Covered so far: {cur['covered']}", f"Next up: {cur['next_up']}"]
    if cur.get("notes"):
        lines.append(f"Notes (doubts, shaky spots): {cur['notes']}")
    for h in data.get("history", [])[:3]:
        lines.append(f"Earlier ({h['updated'][:10]}, {h['lesson']}): covered {h['covered']}")
    return "\n".join(lines)


def lesson_plan_path(topic: str | None, today: date) -> Path | None:
    """Which teach/ lesson plan to teach from: the topic's, else the saved position's, else this week's."""
    plans = [p for p in topic_files(topic) if re.match(r"W\d\d_", p.name)] if topic else []
    if plans:
        return config.REPO_ROOT / plans[0]
    saved = load_teach_progress().get("current", {}).get("lesson")
    if saved and not topic and (config.REPO_ROOT / saved).is_file():
        return config.REPO_ROOT / saved
    return None if topic else _week_lesson_plan(_week_sections(today)[0])


def _recent_voice_reviews(n: int = 2) -> str:
    """Log entries from recent voice sessions (they may not be merged into progress/ yet)."""
    out = []
    for log in sorted(config.SESSIONS_DIR.glob("*/session_log.md"), reverse=True)[:n]:
        m = re.search(r"```markdown\n(.*?)```", log.read_text(encoding="utf-8"), re.DOTALL)
        if m:
            out.append(m.group(1).strip())
    return "\n\n".join(out)


def _question_bank_headers() -> str:
    """For each question bank: its path plus the interviewer header (everything before section A / PART)."""
    blocks = []
    for rel in iter_prep_files():
        if "question" not in rel.as_posix().lower():
            continue
        text = read_text(config.REPO_ROOT / rel)
        header = re.split(r"^(?:A\. |PART [A1] )", text, maxsplit=1, flags=re.MULTILINE)[0]
        header = re.sub(r"[=\-]{10,}\n?", "", header).strip()
        blocks.append(f"### {rel.as_posix()}\n{header[:1800]}")
    return "\n\n".join(blocks)


def topic_files(topic: str) -> list[Path]:
    """Prep files whose path matches the topic, best match first. 'R3' / 'round 3' map to ROUND_3."""
    words = [w for w in re.findall(r"[a-z0-9]+", topic.lower()) if len(w) > 1 or w.isdigit()]
    m = re.search(r"\b(?:r|round\s*)(\d)\b", topic.lower())
    scored = []
    for rel in iter_prep_files():
        name = rel.as_posix().lower()
        score = sum(2 if re.search(rf"(^|[_/ ]){re.escape(w)}", name) else 0 for w in words)
        if m and f"round_{m.group(1)}" in name:
            score += 5
        if score:
            scored.append((score, "questions/" in name, rel))
    scored.sort(key=lambda t: (-t[0], not t[1], t[2].as_posix()))
    return [rel for _, _, rel in scored]


def _topic_section(topic: str, budget: int) -> str:
    matches = topic_files(topic)
    lines = [f"Requested focus topic: {topic}"]
    if matches:
        lines.append("Matching files: " + ", ".join(p.as_posix() for p in matches[:8]))
        # Prefer a question bank; otherwise the best-matching file (e.g. a teach/ lesson plan).
        best = next((p for p in matches if "questions/" in p.as_posix().lower()), matches[0])
        text = read_text(config.REPO_ROOT / best)
        lines.append(f"\nContents of {best.as_posix()}:\n{text[:budget]}")
    else:
        lines.append("No file matches this topic by name; use list_files/read_file to find material.")
    return "\n".join(lines)


# ---------------------------------------------------------------- assembly


def build_context(topic: str | None = None, today: date | None = None, mode: str = "interview") -> str:
    """One context block shared by both personas; `mode` only changes what gets priority."""
    today = today or date.today()
    budget = config.CONTEXT_CHAR_BUDGET
    # (title, text, max chars) in priority order; each section is truncated to its cap.
    sections = [
        ("CANDIDATE RESUME", _resume(), 7000),
        ("KNOWLEDGE MAP (level/trend per skill area)", _knowledge_map(), 9000),
        ("OPEN MISSES (spaced-review list: questions he got wrong before)", _open_misses(), 6000),
        ("TEACHING POSITION (where the last teach session stopped; resume here)", _teach_position(), 2500),
        ("RECENT VOICE SESSIONS (newest first; may not be in the progress log yet)", _recent_voice_reviews(), 4000),
        ("RECENT LOGGED SESSIONS (newest first)", _recent_sessions(), 4000),
        ("CURRENT PREP WEEK", _current_week(today), 4500),
    ]
    plan = lesson_plan_path(topic, today) if mode == "teach" else None
    if plan:
        rel = plan.relative_to(config.REPO_ROOT).as_posix()
        sections.append((f"LESSON PLAN TO TEACH FROM ({rel})", read_text(plan), 23000))
    if topic and not plan:
        sections.append(("FOCUS TOPIC", _topic_section(topic, 16000), 17000))
    banks_cap = 6000 if mode == "teach" else 12000
    sections.append(("QUESTION BANKS (path + how to run each round)", _question_bank_headers(), banks_cap))

    out, used = [], 0
    for title, text, cap in sections:
        if not text:
            continue
        room = min(cap, budget - used)
        if room < 500:
            break
        body = text if len(text) <= room else text[:room] + "\n[...truncated; use read_file for the rest]"
        block = f"## {title}\n{body}"
        out.append(block)
        used += len(block)
    return "\n\n".join(out)
