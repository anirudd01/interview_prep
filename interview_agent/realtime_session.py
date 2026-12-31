"""The live voice session: Realtime agent + tools, mic/speaker wiring, live transcript, persona switching.

Flow: mic chunks -> session.send_audio(); model audio events -> Player; history events -> transcript.
Server-side semantic VAD handles turn-taking and barge-in. In push-to-talk mode VAD is off: recording is
started/stopped explicitly (SPACE in the console, the Talk button in the app), then we commit the audio
buffer and ask for a response ourselves.

Two personas share one connection: "teach" (educator) and "interview". Switching swaps the agent's
instructions with session.update_agent(), so the transcript and audio stay continuous.

Output goes through a small UI object (ConsoleUI here, the tray window in tray.py), and the public
`*_threadsafe` methods let another thread (the tray app) control a running session.
"""

from __future__ import annotations

import asyncio
import threading
import time

from agents import function_tool
from agents.realtime import (
    RealtimeAgent,
    RealtimePlaybackTracker,
    RealtimeRunner,
    RealtimeToolCallItem,
)
from agents.realtime.model_inputs import RealtimeModelSendRawMessage

from . import config, context_loader
from .audio import Mic, Player
from .transcript import TranscriptWriter

PENDING = object()  # history item not final yet (transcription or response still running)
PENDING_TIMEOUT_S = 20  # give up waiting on a transcription after this long
APP_END_GRACE_S = 20  # after "End session" in the app, close even if the model never calls end_session

TIME_UP_INSTRUCTIONS = """

## TIME IS UP
The session's time limit has been reached. If you just asked a question, wait for him to finish answering it.
In your next reply: brief feedback on that answer, then the two-sentence wrap-up (in teaching mode, call
save_teaching_progress first), say goodbye, and call end_session. Do not start anything new."""

MODE_LABELS = {"teach": "Teacher", "interview": "Interviewer"}

DIM, BOLD, CYAN, YELLOW, RED, GREEN, RESET = (
    "\033[2m", "\033[1m", "\033[36m", "\033[33m", "\033[31m", "\033[32m", "\033[0m")


class ConsoleUI:
    """Prints status and transcript lines to the terminal. The tray app supplies its own UI with the same methods."""

    COLORS = {"user": CYAN, "assistant": BOLD, "tool": DIM, "status": DIM, "warn": YELLOW, "error": RED,
              "mode": GREEN, "info": ""}

    def line(self, text: str, kind: str = "info") -> None:
        color = self.COLORS.get(kind, "")
        print(f"{color}{text}{RESET}" if color else text, flush=True)

    def status(self, text: str) -> None:
        self.line(f"  · {text}", "status")

    def mode(self, mode: str) -> None:
        self.line(f"[{MODE_LABELS.get(mode, mode)} mode]", "mode")

    def stage(self, name: str) -> None:
        """Lifecycle hook ("review" while the summary is written); the console needs nothing extra."""


class VoiceSession:
    def __init__(
        self,
        *,
        personas: dict[str, str],
        mode: str,
        transcript: TranscriptWriter,
        push_to_talk: bool = False,
        minutes: float | None = None,
        kickoff: str = "",
        ui=None,
        keyboard_ptt: bool = True,
    ):
        self.personas = personas
        self.mode = mode
        self.transcript = transcript
        self.push_to_talk = push_to_talk
        self.minutes = minutes
        self.kickoff = kickoff
        self.ui = ui or ConsoleUI()
        self.keyboard_ptt = keyboard_ptt
        self.end_reason = ""
        self.connected = False
        self.usage = {"requests": 0, "input_tokens": 0, "output_tokens": 0, "input_audio_tokens": 0,
                      "output_audio_tokens": 0, "cached_tokens": 0}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._end_requested_at: float | None = None
        self._force_end_at: float | None = None
        self._time_up = False
        self._taught_since_save = False
        self._save_reminded = False
        self._stop = asyncio.Event()
        self._responding = False
        self._tool_running = ""
        self._recording = False
        self._items: dict = {}
        self._written: set[str] = set()
        self._first_seen: dict[str, float] = {}
        self._status = ""

    def _instructions(self) -> str:
        return self.personas[self.mode] + (TIME_UP_INSTRUCTIONS if self._time_up else "")

    # ------------------------------------------------------------ tools

    def _tools(self) -> list:
        @function_tool
        def list_files() -> str:
            """List the prep files in the repo (question banks, model answers, lesson plans, progress logs)."""
            return context_loader.list_files_text()

        @function_tool
        def read_file(path: str, find: str = "", start_char: int = 0) -> str:
            """Read a prep file (read-only). Returns up to 12k characters.

            Args:
                path: Repo-relative path from list_files, e.g. "questions/ROUND_3_python_and_backend_advanced.txt".
                find: Optional text to jump to, e.g. "16." or "TaskGroup". Reading starts just before the first match.
                start_char: Optional character offset to continue reading a long file.
            """
            try:
                return context_loader.read_file_window(path, find=find, start_char=start_char)
            except (ValueError, FileNotFoundError, OSError) as exc:
                return f"Error: {exc}"

        @function_tool
        async def switch_persona(mode: str) -> str:
            """Switch between teaching and interviewing when he asks (e.g. "teach me this", "interview me now").

            Args:
                mode: "teach" for the educator, "interview" for the interviewer.
            """
            if mode not in self.personas:
                return f"Unknown mode {mode!r}; use one of {sorted(self.personas)}."
            if mode == self.mode:
                return f"Already in {mode} mode."
            await self._apply_mode(mode)
            return (f"Switched to {mode} mode; your instructions are now the {MODE_LABELS[mode]} persona. "
                    "Acknowledge the switch in one sentence and continue in the new role.")

        @function_tool
        def save_teaching_progress(lesson: str, covered: str, next_up: str, notes: str = "") -> str:
            """Save where the teaching stands so the next session resumes there. Call after each finished concept
            and before ending a teaching session.

            Args:
                lesson: Lesson plan path, e.g. "teach/W02_python_internals.md" (or the topic name if there is no plan).
                covered: Short summary of everything covered so far in this lesson.
                next_up: The next concept to teach.
                notes: Doubts or shaky spots to revisit next time.
            """
            context_loader.save_teach_progress(lesson, covered, next_up, notes)
            self._taught_since_save = False
            return "Saved."

        @function_tool
        def end_session(reason: str = "asked to stop") -> str:
            """End the session. Call this after your spoken wrap-up and goodbye, when he asks to stop or time is up.

            Args:
                reason: Short reason for ending.
            """
            if self._taught_since_save and not self._save_reminded:
                # Resume depends on this; ask once, then allow ending regardless.
                self._save_reminded = True
                return ("Not ended yet: there was teaching since the last save. Call save_teaching_progress first "
                        "(lesson, covered, next_up, notes), then call end_session again. Don't say anything extra.")
            self._request_end(f"end_session tool ({reason})")
            return "Session is ending now. Do not ask anything else; at most one short goodbye sentence."

        return [list_files, read_file, switch_persona, save_teaching_progress, end_session]

    def _request_end(self, reason: str) -> None:
        if self._end_requested_at is None:
            self._end_requested_at = time.monotonic()
            self.end_reason = reason

    async def _apply_mode(self, mode: str) -> None:
        self.mode = mode
        await self.session.update_agent(self.agent.clone(instructions=self._instructions()))
        self.transcript.write("note", f"[Mode] Switched to {mode} mode.")
        self.ui.mode(mode)

    # ------------------------------------------------------------ control from another thread (tray app)

    def _call_threadsafe(self, fn, *args) -> None:
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(fn, *args)

    def switch_mode_threadsafe(self, mode: str) -> None:
        self._call_threadsafe(lambda: asyncio.ensure_future(self._switch_from_app(mode)))

    def end_threadsafe(self) -> None:
        self._call_threadsafe(lambda: asyncio.ensure_future(self._end_from_app()))

    def set_recording_threadsafe(self, on: bool) -> None:
        self._call_threadsafe(self._set_recording, on)

    async def _switch_from_app(self, mode: str) -> None:
        if not self.connected or mode == self.mode:
            return
        await self._apply_mode(mode)
        await self.session.send_message(
            f"[Control] He switched you to {mode} mode from the app. Acknowledge it in one sentence and "
            "continue in that role.")

    async def _end_from_app(self) -> None:
        if not self.connected or self._force_end_at is not None:  # second click: stop right now
            self._request_stop("ended from app")
            return
        self._force_end_at = time.monotonic() + APP_END_GRACE_S
        self.transcript.write("note", "[Control] He pressed End session in the app.")
        await self.session.send_message(
            "[Control] He pressed End session in the app. If teaching, call save_teaching_progress. Then say a "
            "one-sentence goodbye and call end_session.")

    # ------------------------------------------------------------ config

    def _run_config(self) -> dict:
        turn_detection = None if self.push_to_talk else {
            "type": "semantic_vad",
            "eagerness": "low",  # he's thinking out loud; don't jump in on short pauses
            "create_response": True,
            "interrupt_response": True,
        }
        return {
            "model_settings": {
                "model_name": config.REALTIME_MODEL,
                "audio": {
                    "input": {
                        "format": "pcm16",
                        "transcription": {"model": config.TRANSCRIBE_MODEL, "language": "en"},
                        "turn_detection": turn_detection,
                        "noise_reduction": {"type": "near_field"},
                    },
                    "output": {"format": "pcm16", "voice": config.REALTIME_VOICE},
                },
            },
            "tracing_disabled": True,  # don't upload session traces
        }

    # ------------------------------------------------------------ main loop

    async def run(self, api_key: str) -> str:
        loop = self._loop = asyncio.get_running_loop()
        tracker = RealtimePlaybackTracker()
        self.player = Player(config.parse_device(config.OUTPUT_DEVICE), tracker)
        self.mic = Mic(loop, config.parse_device(config.INPUT_DEVICE))
        self.mic.enabled = not self.push_to_talk

        self.agent = RealtimeAgent(name="Coach", instructions=self._instructions(), tools=self._tools())
        runner = RealtimeRunner(self.agent, config=self._run_config())
        self.ui.line(f"Connecting to {config.REALTIME_MODEL}...", "status")
        session = await runner.run(model_config={"api_key": api_key, "playback_tracker": tracker})

        tasks: list[asyncio.Task] = []
        try:
            async with session:
                self.session = session
                self.connected = True
                hint = ("Press SPACE to start/stop talking." if self.push_to_talk and self.keyboard_ptt
                        else "Use the Talk button to speak." if self.push_to_talk
                        else "Just talk. Say \"end session\" to stop.")
                self.ui.line(f"Connected. {hint}", "info")
                self.ui.mode(self.mode)
                self.player.start()
                self.mic.start()
                tasks = [
                    asyncio.create_task(self._consume_events()),
                    asyncio.create_task(self._pump_mic()),
                    asyncio.create_task(self._watch()),
                ]
                if self.minutes:
                    tasks.append(asyncio.create_task(self._timer()))
                if self.push_to_talk and self.keyboard_ptt:
                    threading.Thread(target=self._key_listener, args=(loop,), daemon=True).start()
                if self.kickoff:
                    await session.send_message(self.kickoff)
                await self._stop.wait()
        finally:
            self.connected = False
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._flush_history(force=True)
            for dev in (getattr(self, "mic", None), getattr(self, "player", None)):
                try:
                    dev.close()
                except Exception:
                    pass
        return self.end_reason

    async def _consume_events(self) -> None:
        try:
            async for event in self.session:
                await self._handle(event)
                if self._stop.is_set():
                    break
            self._request_stop("connection closed by server")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # network drop, auth failure mid-session, etc.
            self.ui.line(f"! Connection error: {exc!r}", "error")
            self._request_stop(f"connection error: {exc!r}")

    def _request_stop(self, reason: str) -> None:
        if not self.end_reason:
            self.end_reason = reason
        self._stop.set()

    async def _handle(self, event) -> None:
        etype = event.type
        if etype == "audio":
            self.player.enqueue(event.audio.data, event.item_id, event.content_index)
        elif etype == "audio_interrupted":
            self.player.clear()
        elif etype == "agent_start":
            self._responding = True
        elif etype == "agent_end":
            self._responding = False
        elif etype == "tool_start":
            self._tool_running = event.tool.name
        elif etype == "tool_end":
            self._tool_running = ""
        elif etype == "history_added":
            self._items[event.item.item_id] = event.item
            self._flush_history()
        elif etype == "history_updated":
            self._items = {item.item_id: item for item in event.history}
            self._flush_history()
        elif etype == "error":
            self.ui.line(f"! Error: {event.error}", "error")
        elif etype == "raw_model_event":
            data = event.data
            if data.type == "usage":
                self._add_usage(data)
            elif data.type == "end_of_stream":
                self._request_stop("connection ended (end of stream)")
            elif data.type == "connection_status" and data.status == "disconnected":
                self._request_stop("connection lost")
            elif data.type == "error":
                self.ui.line(f"! Model error: {getattr(data, 'error', data)}", "error")

    def _add_usage(self, data) -> None:
        u = self.usage
        u["requests"] += 1
        u["input_tokens"] += data.usage.input_tokens or 0
        u["output_tokens"] += data.usage.output_tokens or 0
        if data.input_tokens_details:
            u["input_audio_tokens"] += data.input_tokens_details.audio_tokens or 0
            u["cached_tokens"] += data.input_tokens_details.cached_tokens or 0
        if data.output_tokens_details:
            u["output_audio_tokens"] += data.output_tokens_details.audio_tokens or 0

    async def _pump_mic(self) -> None:
        while True:
            chunk = await self.mic.queue.get()
            if chunk is None:  # push-to-talk released: commit and ask for a reply
                await self._raw({"type": "input_audio_buffer.commit"})
                await self._raw({"type": "response.create"})
                continue
            await self.session.send_audio(chunk)

    async def _raw(self, message: dict) -> None:
        await self.session.model.send_event(RealtimeModelSendRawMessage(message=message))

    async def _watch(self) -> None:
        """Status line, pending-transcript flush, and graceful close after end_session."""
        while True:
            await asyncio.sleep(0.1)
            self._set_status()
            self._flush_history()
            now = time.monotonic()
            if self._force_end_at is not None and now > self._force_end_at:
                self._request_stop(self.end_reason or "ended from app")
            if self._end_requested_at is not None:
                waited = now - self._end_requested_at
                idle = not self._responding and not self.player.is_playing
                if (idle and waited > 1.5) or waited > 25:
                    self._request_stop(self.end_reason)

    async def _timer(self) -> None:
        """At the soft limit, change the instructions rather than sending a message.

        A message would trigger an immediate reply and cut him off if he was about to answer;
        updated instructions only apply to the next turn, after his answer.
        """
        await asyncio.sleep(self.minutes * 60)
        self.ui.line(f"[time limit of {self.minutes:g} min reached; wrapping up after your current answer]", "warn")
        self.transcript.write("note", "[Timer] Time limit reached; told to wrap up after the current answer.")
        self._time_up = True
        await self.session.update_agent(self.agent.clone(instructions=self._instructions()))
        await asyncio.sleep(240)  # backstop if the model never calls end_session
        self._request_end("time limit backstop")

    # ------------------------------------------------------------ push-to-talk

    def _key_listener(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            import msvcrt
        except ImportError:  # non-Windows fallback: Enter toggles
            while not self._stop.is_set():
                input()
                loop.call_soon_threadsafe(self._set_recording, not self._recording)
            return
        while not self._stop.is_set():
            if msvcrt.kbhit() and msvcrt.getwch() in (" ", "\r"):
                loop.call_soon_threadsafe(self._set_recording, not self._recording)
            time.sleep(0.03)

    def _set_recording(self, on: bool) -> None:
        if not self.push_to_talk or on == self._recording:
            return
        self._recording = on
        if on:
            if self.player.is_playing or self._responding:
                self.player.clear()
                asyncio.ensure_future(self.session.interrupt())
            self.mic.enabled = True
        else:
            self.mic.enabled = False
            self.mic.queue.put_nowait(None)

    # ------------------------------------------------------------ transcript

    def _entry(self, item):
        """(role, text) for a finished item, None to skip it, PENDING if not final yet."""
        if isinstance(item, RealtimeToolCallItem):
            if item.status != "completed":
                return PENDING
            return ("tool", f"{item.name}({item.arguments})")
        if item.role == "user":
            parts = []
            for c in item.content:
                if c.type == "input_audio":
                    if c.transcript is None:
                        return PENDING
                    parts.append(c.transcript)
                elif c.type == "input_text":
                    return ("note", c.text or "")
            text = " ".join(p.strip() for p in parts if p and p.strip())
            return ("user", text) if text else None
        if item.role == "assistant":
            if item.status in (None, "in_progress"):
                return PENDING
            text = " ".join((getattr(c, "transcript", None) or getattr(c, "text", None) or "").strip()
                            for c in item.content).strip()
            return ("assistant", text) if text else None
        return None

    def _flush_history(self, force: bool = False) -> None:
        """Write finished items in conversation order; wait (up to a timeout) on unfinished ones."""
        now = time.monotonic()
        for item_id, item in list(self._items.items()):
            if item_id in self._written:
                continue
            entry = self._entry(item)
            if entry is PENDING:
                first = self._first_seen.setdefault(item_id, now)
                if not force and now - first < PENDING_TIMEOUT_S:
                    break
                entry = None
            self._written.add(item_id)
            if entry:
                role, text = entry
                if role == "assistant" and self.mode == "teach":
                    self._taught_since_save = True
                self.transcript.write(role, text)
                self._show_turn(role, text)

    # ------------------------------------------------------------ UI

    def _set_status(self) -> None:
        if self.player.is_playing:
            status = "speaking"
        elif self._tool_running:
            status = f"thinking (using: {self._tool_running})"
        elif self._responding:
            status = "thinking"
        elif self.push_to_talk:
            status = ("recording..." if self._recording
                      else "press SPACE to talk" if self.keyboard_ptt else "press Talk to speak")
        else:
            status = "listening"
        if status != self._status:
            self._status = status
            self.ui.status(status)

    def _show_turn(self, role: str, text: str) -> None:
        if role == "user":
            self.ui.line(f"You: {text}", "user")
        elif role == "assistant":
            self.ui.line(f"{MODE_LABELS.get(self.mode, 'Coach')}: {text}", "assistant")
        elif role == "tool":
            self.ui.line(f"  [tool] {text[:120]}", "tool")
