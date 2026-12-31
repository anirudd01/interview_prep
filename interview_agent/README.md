# Interview Coach (voice teacher + mock interviewer)

A live voice coach that runs on the OpenAI Realtime API (speech to speech). It has two personas, and you can switch between them at any time by voice:

- **Teacher** (the default): teaches from your `teach/Wxx_*.md` lesson plans in small chunks. After each chunk it stops to check in: any doubts, explain it back, or a quick question. You can also just ask it things. It saves where the lesson stopped, and the next teach session picks up from there.
- **Interviewer:** asks cold questions from your question banks, one at a time, and pushes back when you're wrong.

Both personas read the same material from this repo: your resume, the knowledge map, open misses, recent sessions and the current week of `plan/PREP_TODO.md`. The transcript is saved as you go. When the session ends, a text model writes a session log plus proposed updates for `progress/knowledge_map.json` and `progress/misses.md`, in the formats those files already use.

It never edits anything outside `interview_agent/`. You merge the proposals by hand.

## Setup (once, in PowerShell, from the repo root)

```powershell
cd C:\Users\aniruddha.murthy\ani\interview
Copy-Item interview_agent\.env.example interview_agent\.env
notepad interview_agent\.env                     # set OPENAI_API_KEY=sk-...
.\interview_agent\run.ps1 audio_check            # first run creates .venv and installs requirements
.\interview_agent\run.ps1 smoke_test             # hands-free API check: you should hear one sentence
.\interview_agent\install_shortcut.ps1           # "Interview Coach" on the Desktop and in the Start Menu
```

`run.ps1` needs the default `RemoteSigned` execution policy (`Get-ExecutionPolicy -List`). If scripts are blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or do the setup by hand:

```powershell
py -3.11 -m venv interview_agent\.venv
interview_agent\.venv\Scripts\python -m pip install -r interview_agent\requirements.txt
interview_agent\.venv\Scripts\python -m interview_agent.main
```

## Desktop app (no terminal)

Double-click **Interview Coach** on the desktop. A window opens, and a microphone icon appears in the taskbar notification area. Click `^` if the icon is hidden, or drag it onto the taskbar to keep it visible.

- **To pin it to the taskbar**, right-click the desktop shortcut, choose *Show more options*, then *Pin to taskbar*. Windows 11 doesn't let scripts do this.
- **The window** lets you pick *Teach me* or *Interview me*, plus an optional topic, an optional time limit and push-to-talk, then **Start**. During a session it shows the live transcript and status, with **Switch to Interviewer/Teacher** and **End session** buttons. Clicking End a second time stops at once.
- **Push-to-talk:** hold the *Hold to talk* button, or hold **SPACE** while the window is focused.
- **Other buttons:** *Open last review*, *Sessions folder* and *Edit personas*, which opens `prompts/`.
- **The tray icon:** left-click shows the window. Right-click gives Start teaching (resume), Start interview, Switch mode, End session, Open last review, and Exit. The icon colour shows the state: blue when idle, green while teaching, orange while interviewing, purple while the review is being written.
- **Closing the window** (X) only hides it. To quit, use **Exit**. If a session is running, Exit ends it and writes the review first.
- **Only one copy runs at a time.** A second double-click points you to the tray icon.

## Terminal

```powershell
.\interview_agent\run.ps1                                        # teach: resume where the last lesson stopped
.\interview_agent\run.ps1 --topic async                          # teach a specific lesson plan or topic
.\interview_agent\run.ps1 --mode interview --topic R3 --minutes 30
.\interview_agent\run.ps1 --mode interview --topic "system design" --push-to-talk
```

| Flag | What it does |
| --- | --- |
| `--mode teach` or `--mode interview` | The starting persona. The default is `teach`, which you can change with `DEFAULT_MODE` in `.env`. You can switch at any time by voice. |
| `--topic X` | Focus area, matched against file names. `R3` or `round 3` maps to `ROUND_3_*`, and `async` maps to `teach/W03_async.md`. In teach mode a matching `teach/` lesson plan is loaded in full; otherwise the matching question bank or file is. |
| `--minutes N` | Soft time limit. When it's reached, the coach lets you finish your current answer, gives feedback, wraps up and ends the session. If it doesn't, the session closes 4 minutes later anyway. |
| `--push-to-talk` | Turns voice detection off. Press **SPACE** to start talking and SPACE again to send. Pressing SPACE while the coach is talking cuts it off. |
| `--no-summary` | Skips the post-session review. |

**The console** shows a status line (`listening` / `thinking` / `speaking`) and transcript lines.

**Use headphones.** With speakers, the mic hears the coach, and voice detection takes that as you interrupting. If you can't use headphones, or voice detection cuts you off mid-thought, use push-to-talk. Voice detection is already set to low eagerness, so it tolerates thinking pauses.

## Things you can say

| When | What to say |
| --- | --- |
| Any time | "**switch to interviewer**" / "**interview me now**", or "**teach me this**" / "**switch to teaching mode**". The persona switches live, in the same session and transcript. |
| Teaching | "slower", "simpler", "give me an example", "go deeper", "skip this", "repeat that", "pick a topic", "quiz me on what we just did". Or just ask a question; it answers first, then checks you got it. |
| Interviewing | "skip", "harder" / "easier", "repeat", "explain that", "switch topic to Kubernetes", "how am I doing?" |
| Ending | "let's stop" / "end session". If there was teaching, the coach always saves the lesson position before it ends. |

**How resuming works.** The teacher calls `save_teaching_progress` after each finished concept and before ending. This records the lesson, what's been covered, what's next, and the doubts you raised. The position is kept in `interview_agent/state/teach_progress.json`, along with a short history. The next teach session without a topic starts from "next up". To start over, delete that file. To teach something else, pass a topic.

**How teaching affects your progress files.** A check question answered right after being taught isn't cold recall:

- In teaching segments, a wrong or shaky answer adds a new miss, but a correct one never bumps `Hits` and never raises a knowledge-map level.
- Interview segments are graded exactly as before.

## Outputs

Each session gets its own folder, `interview_agent/sessions/<YYYY-MM-DD_HHMM>/`:

| File | Contents |
| --- | --- |
| `transcript.jsonl` | One `{ts, role, text}` line per turn, written and fsynced live. Roles: `user`, `assistant`, `tool` (file reads, progress saves), `note` (session start, mode switches, timer and app messages). |
| `session_log.md` | A ready-to-paste entry for `progress/session_log.md` in your existing format, then a Teaching section (concepts covered, how your explain-backs went, where the lesson stopped), a question-by-question review of interview segments (your answer, verdict, what was wrong, the correction, the likely follow-up), a rating per topic and what to practise next. |
| `knowledge_map_update.md` | Proposed field changes per `skill_areas` key and in `meta`. Merge by hand. |
| `misses_update.md` | New rows for the Open table and `Hits` changes for misses that came up again. Merge by hand. |
| `meta.json` | Models, devices, end reason, token usage and estimated cost. |
| `instructions.md` | The exact prompt the starting persona got (persona plus context), for debugging. |

`examples/sample_review/` holds a review generated from a short synthetic transcript, so you can see what the output looks like before your first real session.

If the summary didn't run, or you want it again, use `.\interview_agent\run.ps1 summarizer` for the latest session or `... summarizer interview_agent\sessions\<folder>` for a specific one.

**How endings are handled.** The transcript is saved line by line, so nothing already said is lost, however the session ends. The review still runs afterwards in every case:

- **The interviewer ends it** (you say "end session"): the review runs straight away.
- **Ctrl+C:** the review runs straight away.
- **A dropped connection:** the review runs on whatever was recorded.
- **Closing the console window:** Windows only gives a closing process about 5 seconds, so the review is handed to a detached background process. Its output goes to `summarizer.log` in the session folder.

## Cost (rough, per 30-minute session)

| Item | Cost |
| --- | --- |
| Realtime model `gpt-realtime-2.1` (list prices of $32 / $64 per 1M audio tokens in / out) | About $2–5 |
| Transcription of your speech (`gpt-4o-mini-transcribe`) | A few cents |
| Post-session review (`gpt-5.5`, about 30–50k tokens in) | About $0.20–0.40 |

Most of the realtime cost comes from the model re-reading the growing conversation on every turn, and prompt caching absorbs much of that. Long monologues from either side cost more. After each session the app prints an estimate from actual token usage, also saved in `meta.json`. The prices it uses are in `REALTIME_PRICES` in `config.py`, so check <https://openai.com/api/pricing/> and update them there. To spend about a third as much, set `REALTIME_MODEL=gpt-realtime-2.1-mini` in `.env`. Expect weaker judging.

## Configuration (`interview_agent/.env`)

| Variable | Default | Notes |
| --- | --- | --- |
| `OPENAI_API_KEY` | (required) | Read only from `.env` or the environment. Never logged. |
| `REALTIME_MODEL` | `gpt-realtime-2.1` | The voice model. |
| `REALTIME_VOICE` | `cedar` | Also try `marin`, `ash`, `verse`. |
| `TRANSCRIBE_MODEL` | `gpt-4o-mini-transcribe` | Transcribes your speech for the transcript. |
| `SUMMARY_MODEL` | `gpt-5.5` | The text model for the post-session review. |
| `INPUT_DEVICE` / `OUTPUT_DEVICE` | system default | A device index or part of its name, as shown by `run.ps1 audio_check --list`. |
| `DEFAULT_MODE` | `teach` | The starting persona when none is chosen: `teach` or `interview`. |
| `CONTEXT_CHAR_BUDGET` | `64000` | About 16k tokens of material in the prompt, including the lesson plan in teach mode. The rest is reachable through `read_file`. |

To change how the teacher behaves, edit `prompts/educator.md`. For the interviewer, edit `prompts/interviewer.md`. To change what the review produces, edit `prompts/summarizer.md`.

## How it works

| File | Role |
| --- | --- |
| `main.py` | CLI. Also `run_session()`, shared with the tray app: builds both personas, sets up the session folder, handles endings and crashes, estimates cost, runs the summarizer. |
| `realtime_session.py` | `RealtimeAgent` / `RealtimeRunner` from the `openai-agents` SDK, the event loop, tools (`list_files`, `read_file`, `switch_persona`, `save_teaching_progress`, `end_session`), live persona switching through `session.update_agent()`, push-to-talk, transcript capture, and thread-safe controls for the tray app. |
| `tray.py` | The desktop app: a pystray icon plus a Tk window. Sessions run in a worker thread. |
| `install_shortcut.ps1` | Creates the Desktop and Start Menu shortcuts, which run `pythonw -m interview_agent.tray`. |
| `audio.py` | sounddevice mic and speaker streams at 24 kHz mono pcm16. Playback reports how much audio you actually heard, so an interruption cuts the interviewer's transcript at the right word. |
| `context_loader.py` | Finds the prep files by name pattern and builds the prompt context. `read_file` only reads from the repo, never from `interview_agent/`. |
| `transcript.py` | The live JSONL writer and reader. |
| `summarizer.py` | Post-session review through the Responses API. |
| `audio_check.py` | Plays a tone, records you, plays the recording back. |
| `smoke_test.py` | Connects, calls a tool, speaks one sentence and ends the session, with no mic needed. |

Pinned versions: `openai-agents` 0.24.0, `openai` 3.37.0, `sounddevice` 0.5.6, `numpy` 2.4.6, `python-dotenv` 1.2.4, `pystray` 0.19.5, `Pillow` 13.0.0, all on Python 3.11.

## Troubleshooting

- **No audio, or a "device" error:** run `run.ps1 audio_check --list` and set `INPUT_DEVICE` / `OUTPUT_DEVICE`. If the recording is silent, check Settings → Privacy & security → Microphone → "Let desktop apps access your microphone".
- **The interviewer keeps cutting itself off:** that's echo. Use headphones or `--push-to-talk`.
- **The interviewer jumps in after your first sentence:** semantic voice detection can end your turn at a complete sentence. Keep talking: your next sentence interrupts it, and both parts land in the transcript. If it happens a lot, use `--push-to-talk`.
- **The model is not found:** your account may not have the default model yet. Set `REALTIME_MODEL=gpt-realtime` (or another model your key can use) in `.env`.
- **The desktop app shows nothing, or closes straight away:** look at `interview_agent/state/tray.log`, or run `.\interview_agent\run.ps1 audio_check` to see audio and API-key errors in a console.
- **Resume as PDF:** `.docx` and `.txt`/`.md` are read directly. Export a PDF to text first.
