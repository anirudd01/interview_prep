"""Desktop app: a notification-area (tray) icon plus a small window, so no terminal is needed.

    pythonw -m interview_agent.tray            # what the desktop shortcut runs
    python  -m interview_agent.tray --make-icon  # (re)generate assets/coach.ico for the shortcut

Threads: Tk owns the main thread (the window), pystray runs the tray icon in its own thread, and each
session runs `main.run_session()` in a worker thread with its own asyncio loop. The worker talks to the
window through a queue; the window talks to the session through VoiceSession's *_threadsafe methods.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from tkinter import messagebox, scrolledtext, ttk

import pystray
from PIL import Image, ImageDraw

from . import config
from .main import SessionOptions, run_session
from .realtime_session import MODE_LABELS
from .summarizer import latest_session_dir

APP_NAME = "Interview Coach"
MUTEX_NAME = "Local\\InterviewCoachTraySingleInstance"
TOPICS = ["", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "system design", "async", "python internals",
          "kubernetes", "SQL"]
MINUTES = ["", "15", "20", "30", "45", "60"]
STATE_COLORS = {"idle": "#3b5b92", "teach": "#2e8b57", "interview": "#d2691e", "review": "#7b4fa0"}
TAG_COLORS = {"user": "#1f6feb", "assistant": "#111111", "tool": "#888888", "status": "#888888",
              "warn": "#b8860b", "error": "#c0392b", "mode": "#2e8b57", "info": "#444444"}

_mutex = None  # keep the handle for the life of the process


def make_icon_image(color: str = STATE_COLORS["idle"], size: int = 64) -> Image.Image:
    """A filled circle with a white microphone."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64
    d.ellipse((2 * s, 2 * s, 62 * s, 62 * s), fill=color)
    d.rounded_rectangle((25 * s, 12 * s, 39 * s, 36 * s), radius=7 * s, fill="white")  # mic head
    d.arc((19 * s, 22 * s, 45 * s, 44 * s), start=0, end=180, fill="white", width=max(1, round(3 * s)))
    d.line((32 * s, 44 * s, 32 * s, 51 * s), fill="white", width=max(1, round(3 * s)))  # stand
    d.line((25 * s, 51 * s, 39 * s, 51 * s), fill="white", width=max(1, round(3 * s)))  # base
    return img


def make_icon_file() -> None:
    config.ICON_FILE.parent.mkdir(parents=True, exist_ok=True)
    make_icon_image(size=256).save(config.ICON_FILE, sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                                             (64, 64), (128, 128), (256, 256)])
    print(f"wrote {config.ICON_FILE}")


def acquire_single_instance() -> bool:
    global _mutex
    ERROR_ALREADY_EXISTS = 183
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    return ctypes.windll.kernel32.GetLastError() != ERROR_ALREADY_EXISTS


class QueueUI:
    """The UI object VoiceSession/run_session write to, from the worker thread. Tk drains the queue."""

    def __init__(self, q: queue.Queue):
        self.q = q

    def line(self, text: str, kind: str = "info") -> None:
        self.q.put(("line", text, kind))

    def status(self, text: str) -> None:
        self.q.put(("status", text))

    def mode(self, mode: str) -> None:
        self.q.put(("mode", mode))

    def stage(self, name: str) -> None:
        self.q.put((name,))


class CoachApp:
    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.session = None
        self.worker: threading.Thread | None = None
        self.quit_when_done = False
        self.mode = ""

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        scale = self.root.winfo_fpixels("1i") / 96  # display scaling (1.5 at 150%)
        self.root.geometry(f"{int(600 * scale)}x{int(680 * scale)}")
        self.root.minsize(int(480 * scale), int(420 * scale))
        if config.ICON_FILE.exists():
            self.root.iconbitmap(default=str(config.ICON_FILE))
        self.root.protocol("WM_DELETE_WINDOW", self.root.withdraw)  # X hides; Exit is in the tray menu
        self._build_window()

        self.icon = pystray.Icon("interview_coach", make_icon_image(), APP_NAME, self._tray_menu())
        self.icon.run_detached()
        self.root.after(100, self._drain)

    # ------------------------------------------------------------ window

    def _build_window(self) -> None:
        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        self.state_var = tk.StringVar(value="Idle")
        ttk.Label(top, textvariable=self.state_var, font=("Segoe UI", 11, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.status_var, foreground="#888").pack(side="right")

        # Start options (enabled when idle)
        self.opts_frame = ttk.LabelFrame(self.root, text="New session")
        self.opts_frame.pack(fill="x", **pad)
        self.mode_var = tk.StringVar(value=config.DEFAULT_MODE)
        ttk.Radiobutton(self.opts_frame, text="Teach me", variable=self.mode_var, value="teach").grid(
            row=0, column=0, sticky="w", padx=6)
        ttk.Radiobutton(self.opts_frame, text="Interview me", variable=self.mode_var, value="interview").grid(
            row=0, column=1, sticky="w", padx=6)
        self.ptt_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.opts_frame, text="Push-to-talk", variable=self.ptt_var).grid(
            row=0, column=2, sticky="w", padx=6)
        ttk.Label(self.opts_frame, text="Topic").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        self.topic_var = tk.StringVar(value="")
        ttk.Combobox(self.opts_frame, textvariable=self.topic_var, values=TOPICS, width=16).grid(
            row=1, column=1, sticky="w")
        ttk.Label(self.opts_frame, text="Minutes").grid(row=1, column=2, sticky="w", padx=6)
        self.minutes_var = tk.StringVar(value="")
        ttk.Combobox(self.opts_frame, textvariable=self.minutes_var, values=MINUTES, width=4).grid(
            row=1, column=3, sticky="w")
        ttk.Label(self.opts_frame, text="Empty topic = resume the lesson / adaptive.", foreground="#888").grid(
            row=2, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 6))
        self.start_btn = ttk.Button(self.opts_frame, text="Start", command=self.start_from_window)
        self.start_btn.grid(row=2, column=4, sticky="e", padx=6, pady=(0, 6))
        self.opts_frame.columnconfigure(4, weight=1)

        # Live controls (enabled during a session)
        live = ttk.Frame(self.root)
        live.pack(fill="x", **pad)
        self.switch_btn = ttk.Button(live, text="Switch mode", command=self.switch_mode, state="disabled")
        self.switch_btn.pack(side="left")
        self.talk_btn = tk.Button(live, text="Hold to talk (or hold SPACE)", state="disabled", relief="raised",
                                  bg="#e8f0fe", activebackground="#c6dafc")
        self.talk_btn.pack(side="left", padx=8, fill="x", expand=True)
        self.talk_btn.bind("<ButtonPress-1>", lambda e: self._talk(True))
        self.talk_btn.bind("<ButtonRelease-1>", lambda e: self._talk(False))
        self.end_btn = ttk.Button(live, text="End session", command=self.end_session, state="disabled")
        self.end_btn.pack(side="right")
        self.root.bind("<KeyPress-space>", self._space)
        self.root.bind("<KeyRelease-space>", self._space)

        bottom = ttk.Frame(self.root)  # packed before the transcript so the transcript can't push it off-screen
        bottom.pack(side="bottom", fill="x", **pad)

        self.text = scrolledtext.ScrolledText(self.root, wrap="word", state="disabled", font=("Segoe UI", 10),
                                              padx=6, pady=6, spacing3=4)
        self.text.pack(fill="both", expand=True, **pad)
        for tag, color in TAG_COLORS.items():
            self.text.tag_configure(tag, foreground=color)
        ttk.Button(bottom, text="Open last review", command=self.open_last_review).pack(side="left")
        ttk.Button(bottom, text="Sessions folder", command=lambda: self._open(config.SESSIONS_DIR)).pack(
            side="left", padx=6)
        ttk.Button(bottom, text="Edit personas", command=lambda: self._open(config.PROMPTS_DIR)).pack(side="left")
        ttk.Button(bottom, text="Exit", command=self.exit).pack(side="right")

    def _append(self, text: str, kind: str = "info") -> None:
        self.text.configure(state="normal")
        self.text.insert("end", text + "\n", kind)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _drain(self) -> None:
        """Apply queued updates from the worker thread (Tk widgets may only be touched here)."""
        try:
            while True:
                kind, *rest = self.q.get_nowait()
                if kind == "line":
                    self._append(rest[0], rest[1])
                elif kind == "status":
                    self.status_var.set(rest[0])
                elif kind == "mode":
                    self._set_mode(rest[0])
                elif kind == "done":
                    self._session_done(rest[0])
                elif kind == "review":
                    self._set_state("Writing review...", "review")
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    def _set_state(self, label: str, color_key: str) -> None:
        self.state_var.set(label)
        self.icon.icon = make_icon_image(STATE_COLORS[color_key])
        self.icon.title = f"{APP_NAME}: {label}"

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self._set_state(f"{MODE_LABELS[mode]} mode", mode)
        other = "interview" if mode == "teach" else "teach"
        self.switch_btn.configure(text=f"Switch to {MODE_LABELS[other]}")
        self.icon.update_menu()

    def _set_running(self, running: bool) -> None:
        for child in self.opts_frame.winfo_children():
            try:
                child.configure(state="disabled" if running else "normal")
            except tk.TclError:
                pass
        self.switch_btn.configure(state="normal" if running else "disabled")
        self.end_btn.configure(state="normal" if running else "disabled")
        ptt = running and self.ptt_var.get()
        self.talk_btn.configure(state="normal" if ptt else "disabled")
        self.icon.update_menu()

    # ------------------------------------------------------------ session control

    @property
    def running(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def start_from_window(self) -> None:
        minutes = self.minutes_var.get().strip()
        self.start(SessionOptions(mode=self.mode_var.get(), topic=self.topic_var.get().strip() or None,
                                  minutes=float(minutes) if minutes else None, push_to_talk=self.ptt_var.get()))

    def start(self, opts: SessionOptions) -> None:
        if self.running:
            self.show()
            return
        self.show()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self.ptt_var.set(opts.push_to_talk)
        self.mode_var.set(opts.mode)
        self._set_running(True)
        self._set_mode(opts.mode)
        self.worker = threading.Thread(target=self._run_worker, args=(opts,), daemon=True)
        self.worker.start()

    def _run_worker(self, opts: SessionOptions) -> None:
        ui = QueueUI(self.q)
        session_dir = None
        try:
            session_dir = run_session(opts, ui=ui, keyboard_ptt=False, on_session=self._attach)
        except SystemExit as exc:  # missing API key / audio device: readable message
            ui.line(str(exc), "error")
        except BaseException:
            ui.line(traceback.format_exc(), "error")
        finally:
            self.q.put(("done", session_dir))

    def _attach(self, session) -> None:
        self.session = session

    def _session_done(self, session_dir) -> None:
        self.session = None
        self._set_running(False)
        self._set_state("Idle", "idle")
        self.status_var.set("")
        review = session_dir and (session_dir / "session_log.md")
        if review and review.exists():
            self._append("Review ready: click 'Open last review'.", "mode")
            self.icon.notify("Session review is ready.", APP_NAME)
        if self.quit_when_done:
            self._quit()

    def switch_mode(self) -> None:
        if self.session and self.mode:
            self.session.switch_mode_threadsafe("interview" if self.mode == "teach" else "teach")

    def end_session(self) -> None:
        if self.session:
            self.session.end_threadsafe()
            self._append("Ending session (click End again to stop immediately)...", "warn")

    def _talk(self, on: bool) -> None:
        if self.session and self.ptt_var.get() and self.running:
            self.session.set_recording_threadsafe(on)
            self.talk_btn.configure(relief="sunken" if on else "raised", bg="#ffd7d7" if on else "#e8f0fe")

    def _space(self, event) -> None:
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        self._talk(event.type == tk.EventType.KeyPress)

    # ------------------------------------------------------------ tray + misc

    def _tray_menu(self) -> pystray.Menu:
        def idle(_item=None):
            return not self.running

        def live(_item=None):
            return self.running

        def call(fn, *args):
            return lambda icon, item: self.root.after(0, fn, *args)  # hop to the Tk thread

        return pystray.Menu(
            pystray.MenuItem("Show window", call(self.show), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Start teaching (resume)", call(self.start, SessionOptions(mode="teach")), enabled=idle),
            pystray.MenuItem("Start interview", call(self.start, SessionOptions(mode="interview")), enabled=idle),
            pystray.MenuItem(lambda item: f"Switch to {'Interviewer' if self.mode == 'teach' else 'Teacher'}",
                             call(self.switch_mode), enabled=live),
            pystray.MenuItem("End session", call(self.end_session), enabled=live),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open last review", call(self.open_last_review)),
            pystray.MenuItem("Open sessions folder", call(self._open, config.SESSIONS_DIR)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", call(self.exit)),
        )

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def open_last_review(self) -> None:
        d = latest_session_dir()
        review = d and (d / "session_log.md")
        if review and review.exists():
            os.startfile(review)
        else:
            messagebox.showinfo(APP_NAME, "No session review yet.", parent=self.root)

    @staticmethod
    def _open(path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    def exit(self) -> None:
        if self.running:
            if not messagebox.askyesno(APP_NAME, "A session is running. End it, write the review, then exit?",
                                       parent=self.root):
                return
            self.quit_when_done = True
            self.end_session()
            self.show()
            return
        self._quit()

    def _quit(self) -> None:
        self.icon.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--make-icon", action="store_true", help="write assets/coach.ico and exit")
    args = parser.parse_args()
    if args.make_icon:
        make_icon_file()
        return

    # pythonw has no console: send stray prints/tracebacks to a log instead of crashing on sys.stdout=None.
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log = open(config.STATE_DIR / "tray.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # crisp text on scaled displays
    except (AttributeError, OSError):
        pass
    if not acquire_single_instance():
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(APP_NAME, "Interview Coach is already running. Look for its icon in the taskbar "
                                      "notification area (click ^ if hidden).")
        return
    if not config.ICON_FILE.exists():
        make_icon_file()
    CoachApp().run()


if __name__ == "__main__":
    main()
