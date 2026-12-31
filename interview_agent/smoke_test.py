"""Hands-free end-to-end check: connect, use a tool, speak one reply, write the transcript, end the session.

    python -m interview_agent.smoke_test

The mic stays off (push-to-talk mode, never pressed), so nobody needs to talk. You should hear one
short sentence. Output goes to interview_agent/sessions/<timestamp>_smoke/.
"""

from __future__ import annotations

import asyncio
import sys

from . import config
from .main import estimate_cost, new_session_dir
from .realtime_session import VoiceSession
from .transcript import TranscriptWriter, read_transcript


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    api_key = config.require_api_key()
    session_dir = new_session_dir()
    session_dir = session_dir.rename(session_dir.with_name(session_dir.name + "_smoke"))
    transcript = TranscriptWriter(session_dir / "transcript.jsonl")
    session = VoiceSession(
        personas={"interview": "You are a terse test assistant. Use tools when asked. Keep spoken replies to one sentence."},
        mode="interview",
        transcript=transcript,
        push_to_talk=True,
        kickoff="Automated connection test: call list_files, then say in one sentence how many files are under "
                "questions/, then call end_session.",
    )
    reason = asyncio.run(asyncio.wait_for(session.run(api_key), timeout=90))
    transcript.close()

    turns = read_transcript(session_dir / "transcript.jsonl")
    roles = [t["role"] for t in turns]
    print(f"\nEnd reason: {reason}")
    print(f"Transcript roles: {roles}")
    print(f"Usage: {session.usage} (about ${estimate_cost(session.usage):.3f})")
    ok = "assistant" in roles and any(t["role"] == "tool" and "list_files" in t["text"] for t in turns)
    print("SMOKE TEST PASSED" if ok else "SMOKE TEST FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
