"""Mic/speaker test: plays a tone, records a few seconds, plays the recording back.

    python -m interview_agent.audio_check            # full test
    python -m interview_agent.audio_check --list     # list devices
"""

from __future__ import annotations

import argparse
import math
import struct
import sys
import time

import sounddevice as sd

from . import config
from .audio import BYTES_PER_SAMPLE, check_devices


def tone(freq: float = 440.0, seconds: float = 0.6) -> bytes:
    n = int(config.SAMPLE_RATE * seconds)
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / config.SAMPLE_RATE))) for i in range(n)
    )


def peak(pcm: bytes) -> int:
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    return max((abs(s) for s in samples), default=0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="list audio devices and exit")
    parser.add_argument("--seconds", type=float, default=4.0, help="how long to record")
    args = parser.parse_args()

    if args.list:
        print(sd.query_devices())
        print("\n> = default input, < = default output. Set INPUT_DEVICE / OUTPUT_DEVICE in .env to override.")
        return

    in_dev = config.parse_device(config.INPUT_DEVICE)
    out_dev = config.parse_device(config.OUTPUT_DEVICE)
    mic_name, spk_name = check_devices(in_dev, out_dev)
    print(f"Mic:     {mic_name}\nSpeaker: {spk_name}\nFormat:  {config.SAMPLE_RATE} Hz, 16-bit, mono")

    print("\n1) Playing a short tone; you should hear a beep.")
    with sd.RawOutputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16", device=out_dev) as out:
        out.write(tone())
        time.sleep(0.1)

    print(f"2) Recording {args.seconds:.0f} s. Say something now...")
    frames = int(config.SAMPLE_RATE * args.seconds)
    with sd.RawInputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16", device=in_dev) as inp:
        data, overflowed = inp.read(frames)
    pcm = bytes(data)
    level = peak(pcm)
    print(f"   captured {len(pcm) // BYTES_PER_SAMPLE} samples, peak level {level} / 32767"
          + (" (overflow)" if overflowed else ""))

    print("3) Playing your recording back.")
    with sd.RawOutputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16", device=out_dev) as out:
        out.write(pcm)

    if level < 300:
        print("\nWARNING: the recording is almost silent. Check the mic is unmuted, Windows privacy settings "
              "(Settings > Privacy & security > Microphone > allow desktop apps), or pick another INPUT_DEVICE.")
        sys.exit(1)
    print("\nAudio OK.")


if __name__ == "__main__":
    main()
