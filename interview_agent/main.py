"""Live voice coach: teacher (default) or mock interviewer, switchable by voice mid-session.

    python -m interview_agent.main                          # teach: resume where the last lesson stopped
    python -m interview_agent.main --mode interview --topic R3 --minutes 30
    python -m interview_agent.main --topic async --push-to-talk
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config, context_loader
from .audio import check_devices
from .realtime_session import ConsoleUI, VoiceSession
from .summarizer import summarize
from .transcript import TranscriptWriter

_close_handler = None  # keep the ctypes callback alive for the life of the process


PERSONA_FILES = {"teach": "educator.md", "interview": "interviewer.md"}

INTERVIEW_KICKOFF = ("[Session start] Greet the candidate in one short sentence, say in one sentence what you'll "
                     "focus on today and why, then ask the first question.")


def build_kickoff(opts: SessionOptions) -> str:
    """State the facts up front, so the model doesn't go hunting with tools for a resume point."""
    if opts.mode == "interview":
        return INTERVIEW_KICKOFF
    position = context_loader.load_teach_progress().get("current")
    plan = context_loader.lesson_plan_path(opts.topic, datetime.now().date())
    if position and not opts.topic:
        start = (f"There is a saved teaching position (lesson {position['lesson']}; next up: {position['next_up']}). "
                 "Say in one sentence where you're picking up, then continue from there.")
    elif plan:
        rel = plan.relative_to(config.REPO_ROOT).as_posix()
        start = (f"There is no saved position for this; start the lesson plan {rel} from its first concept. "
                 "It is already in your instructions in full, so don't read it with read_file.")
    else:
        start = (f"There is no lesson plan for '{opts.topic}'; teach it from the material in your instructions, "
                 "using read_file on the matching answers file if you need more.")
    return f"[Session start] Greet him in one short sentence. {start} Then teach the first small chunk and check in."


@dataclass
class SessionOptions:
    mode: str = config.DEFAULT_MODE
    topic: str | None = None
    minutes: float | None = None
    push_to_talk: bool = False
    summary: bool = True


def parse_args() -> SessionOptions:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=config.MODES, default=config.DEFAULT_MODE,
                        help=f"start as teacher or interviewer (default: {config.DEFAULT_MODE}); switch any time by voice")
    parser.add_argument("--topic", help='focus topic, e.g. "R3", "system design", "async", "kubernetes"')
    parser.add_argument("--minutes", type=float, help="soft time limit; wraps up after your current answer")
    parser.add_argument("--push-to-talk", action="store_true", help="SPACE starts/stops recording (no VAD)")
    parser.add_argument("--no-summary", action="store_true", help="skip the post-session review")
    a = parser.parse_args()
    return SessionOptions(mode=a.mode, topic=a.topic, minutes=a.minutes, push_to_talk=a.push_to_talk,
                          summary=not a.no_summary)


def new_session_dir() -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    path = config.SESSIONS_DIR / stamp
    if path.exists():
        path = config.SESSIONS_DIR / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    path.mkdir(parents=True)
    return path


def build_personas(opts: SessionOptions) -> dict[str, str]:
    """Full instructions for both personas, sharing one context block (so switching keeps the material)."""
    today = datetime.now().strftime("%A %Y-%m-%d")
    setup = [f"Today is {today}."]
    setup.append(f"Focus topic: {opts.topic}." if opts.topic else
                 "No focus topic was given: use the saved teaching position, open misses, weak areas and the "
                 "current prep week.")
    if opts.minutes:
        setup.append(f"Planned length: about {opts.minutes:g} minutes.")
    if opts.push_to_talk:
        setup.append("He is using push-to-talk, so he can't interrupt you mid-sentence; keep replies extra short.")
    context = context_loader.build_context(opts.topic, mode=opts.mode)
    personas = {}
    for mode, filename in PERSONA_FILES.items():
        template = (config.PROMPTS_DIR / filename).read_text(encoding="utf-8")
        personas[mode] = template.replace("{{SESSION_SETUP}}", " ".join(setup)).replace("{{CONTEXT}}", context)
    return personas


def estimate_cost(usage: dict) -> float:
    """Rough USD cost. Cached tokens get the cached rate; the rest splits audio/text in the reported ratio."""
    p = config.REALTIME_PRICES
    total_in = usage["input_tokens"]
    audio_share = usage["input_audio_tokens"] / total_in if total_in else 0
    uncached = max(total_in - usage["cached_tokens"], 0)
    cost_in = usage["cached_tokens"] * p["cached_in"] + uncached * (
        audio_share * p["audio_in"] + (1 - audio_share) * p["text_in"])
    audio_out = usage["output_audio_tokens"]
    cost_out = audio_out * p["audio_out"] + max(usage["output_tokens"] - audio_out, 0) * p["text_out"]
    return (cost_in + cost_out) / 1e6


def write_meta(path: Path, meta: dict) -> None:
    path.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def spawn_detached_summarizer(session_dir: Path) -> None:
    """Run the summarizer in a background process that survives this console closing."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    log = open(session_dir / "summarizer.log", "w", encoding="utf-8")
    subprocess.Popen(
        [sys.executable, "-m", "interview_agent.summarizer", str(session_dir)],
        cwd=config.REPO_ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        creationflags=flags, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def install_window_close_handler(on_close) -> None:
    """Windows gives a console app ~5 s after the window is closed. Use them to hand off the summary."""
    global _close_handler
    if os.name != "nt":
        return
    import ctypes

    CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN = 2, 5, 6

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
    def handler(ctrl_type):
        if ctrl_type in (CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN):
            try:
                on_close()
            except Exception:
                pass
            return 1
        return 0  # Ctrl+C / Ctrl+Break: let Python raise KeyboardInterrupt as usual

    _close_handler = handler
    ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)


def run_session(opts: SessionOptions, ui=None, keyboard_ptt: bool = True, on_session=None,
                install_close_handler: bool = False) -> Path:
    """Run one session end to end (connect, talk, save, review). Shared by the CLI and the tray app.

    `on_session(session)` is called once the session object exists, so a caller can control it.
    """
    ui = ui or ConsoleUI()
    api_key = config.require_api_key()
    mic_name, spk_name = check_devices(config.parse_device(config.INPUT_DEVICE),
                                       config.parse_device(config.OUTPUT_DEVICE))

    session_dir = new_session_dir()
    personas = build_personas(opts)
    (session_dir / "instructions.md").write_text(personas[opts.mode], encoding="utf-8")
    meta = {
        "started": datetime.now().isoformat(timespec="seconds"),
        "mode": opts.mode, "topic": opts.topic, "minutes_limit": opts.minutes, "push_to_talk": opts.push_to_talk,
        "realtime_model": config.REALTIME_MODEL, "transcribe_model": config.TRANSCRIBE_MODEL,
        "voice": config.REALTIME_VOICE, "mic": mic_name, "speaker": spk_name,
    }
    write_meta(session_dir / "meta.json", meta)
    transcript = TranscriptWriter(session_dir / "transcript.jsonl")
    transcript.write("note", f"Session start. Mode: {opts.mode}. Topic: {opts.topic or 'adaptive'}.")

    ui.line(f"Session folder: {session_dir}")
    ui.line(f"Mic: {mic_name} | Speaker: {spk_name} | Context: {len(personas[opts.mode]):,} chars")
    ui.line("Tip: use headphones so the coach doesn't hear (and interrupt) itself.")

    session = VoiceSession(
        personas=personas, mode=opts.mode, transcript=transcript, push_to_talk=opts.push_to_talk,
        minutes=opts.minutes, kickoff=build_kickoff(opts), ui=ui, keyboard_ptt=keyboard_ptt,
    )
    if on_session:
        on_session(session)

    if install_close_handler:
        def on_window_close() -> None:
            meta.update(ended=datetime.now().isoformat(timespec="seconds"), end_reason="console window closed",
                        usage=session.usage)
            write_meta(session_dir / "meta.json", meta)
            transcript.close()
            if opts.summary:
                spawn_detached_summarizer(session_dir)

        install_window_close_handler(on_window_close)

    try:
        reason = asyncio.run(session.run(api_key))
    except KeyboardInterrupt:
        reason = session.end_reason or "Ctrl+C"
    except Exception as exc:
        ui.line(traceback.format_exc(), "error")
        reason = f"crashed: {exc!r}"
    finally:
        transcript.close()

    cost = estimate_cost(session.usage)
    meta.update(ended=datetime.now().isoformat(timespec="seconds"), end_reason=reason, final_mode=session.mode,
                usage=session.usage, estimated_cost_usd=round(cost, 3))
    write_meta(session_dir / "meta.json", meta)
    ui.line(f"Session ended: {reason}")
    ui.line(f"Realtime usage: {session.usage['input_tokens']:,} in / {session.usage['output_tokens']:,} out tokens, "
            f"about ${cost:.2f} at list prices")
    ui.line(f"Transcript: {session_dir / 'transcript.jsonl'}")

    if not opts.summary:
        return session_dir
    ui.stage("review")
    ui.line(f"Writing session review with {config.SUMMARY_MODEL}...", "status")
    try:
        for path in summarize(session_dir, quiet=True):
            ui.line(f"wrote {path}")
    except KeyboardInterrupt:
        ui.line("Summary skipped.", "warn")
        ui.line(f"Run it later with: python -m interview_agent.summarizer {session_dir}")
    except Exception as exc:
        ui.line(f"Summary failed: {exc!r}", "error")
        ui.line(f"Run it later with: python -m interview_agent.summarizer {session_dir}")
    return session_dir


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if os.name == "nt":
        os.system("")  # enables ANSI colours in the classic Windows console
    run_session(parse_args(), install_close_handler=True)


if __name__ == "__main__":
    main()
