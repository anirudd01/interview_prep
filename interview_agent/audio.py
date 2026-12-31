"""Mic capture and speaker playback with sounddevice (PortAudio ships inside the wheel on Windows).

Both streams are raw 24 kHz / 16-bit / mono PCM, which is exactly what the Realtime API speaks,
so no resampling or numpy conversion is needed on the hot path.
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque

import sounddevice as sd

from . import config

BYTES_PER_SAMPLE = 2


def _ms_to_bytes(ms: float) -> int:
    return int(config.SAMPLE_RATE * ms / 1000) * BYTES_PER_SAMPLE


class Mic:
    """Pushes mic chunks onto an asyncio queue. `enabled=False` drops audio (used for push-to-talk)."""

    def __init__(self, loop: asyncio.AbstractEventLoop, device=None):
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.enabled = True
        self._loop = loop
        self._stream = sd.RawInputStream(
            samplerate=config.SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=int(config.SAMPLE_RATE * config.CHUNK_MS / 1000),
            device=device,
            callback=self._callback,
        )

    def _callback(self, indata, frames, time_info, status) -> None:
        if self.enabled:
            self._loop.call_soon_threadsafe(self.queue.put_nowait, bytes(indata))

    def start(self) -> None:
        self._stream.start()

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()


class Player:
    """Plays model audio as it streams in, and reports what was actually heard to the playback tracker.

    The model sends audio much faster than real time, so several seconds can sit in this buffer.
    On interruption we drop the buffer, and the tracker tells the server how much was really
    played so it truncates the assistant's transcript at the right word.
    """

    def __init__(self, device=None, tracker=None):
        self.tracker = tracker
        self._lock = threading.Lock()
        self._chunks: deque[list] = deque()  # [item_id, content_index, data, offset]
        self._stream = sd.RawOutputStream(
            samplerate=config.SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=int(config.SAMPLE_RATE * config.CHUNK_MS / 1000),
            device=device,
            callback=self._callback,
        )

    def enqueue(self, data: bytes, item_id: str = "", content_index: int = 0) -> None:
        with self._lock:
            self._chunks.append([item_id, content_index, data, 0])

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return bool(self._chunks)

    def _callback(self, outdata, frames, time_info, status) -> None:
        need = frames * BYTES_PER_SAMPLE
        filled = 0
        played = []
        with self._lock:
            while filled < need and self._chunks:
                chunk = self._chunks[0]
                item_id, content_index, data, offset = chunk
                take = min(need - filled, len(data) - offset)
                outdata[filled : filled + take] = data[offset : offset + take]
                filled += take
                chunk[3] += take
                played.append((item_id, content_index, take))
                if chunk[3] >= len(data):
                    self._chunks.popleft()
        if filled < need:
            outdata[filled:need] = b"\x00" * (need - filled)
        if self.tracker:
            for item_id, content_index, n in played:
                if item_id:
                    self.tracker.on_play_ms(item_id, content_index, n / BYTES_PER_SAMPLE / config.SAMPLE_RATE * 1000)

    def start(self) -> None:
        self._stream.start()

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()


def check_devices(input_device=None, output_device=None) -> tuple[str, str]:
    """Fail fast with a readable message if there's no usable mic or speaker."""
    try:
        mic = sd.query_devices(input_device, "input")
        spk = sd.query_devices(output_device, "output")
        sd.check_input_settings(device=input_device, channels=1, dtype="int16", samplerate=config.SAMPLE_RATE)
        sd.check_output_settings(device=output_device, channels=1, dtype="int16", samplerate=config.SAMPLE_RATE)
    except (ValueError, sd.PortAudioError) as exc:
        raise SystemExit(
            f"Audio device problem: {exc}\n"
            "Run `python -m interview_agent.audio_check --list` and set INPUT_DEVICE / OUTPUT_DEVICE in .env."
        ) from exc
    return mic["name"], spk["name"]
