#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Generate original, quiet dashboard cues, stereo 48 kHz S16_LE PCM."""
import math
import pathlib
import struct
import sys

output = pathlib.Path(sys.argv[1])
output.mkdir(parents=True, exist_ok=True)
rate = 48000
for name, tones in {
    "move": [(0.035, 0.065, 620, 760, 0.10)],
    "select": [(0.035, 0.075, 520, 660, 0.13), (0.09, 0.10, 780, 880, 0.11)],
    "back": [(0.035, 0.09, 650, 370, 0.12)],
    "pause": [(0.015, 0.095, 1120, 1640, 0.17), (0.075, 0.15, 1680, 2200, 0.12)],
    "launch": [(0.035, 0.10, 440, 660, 0.12), (0.11, 0.12, 880, 1040, 0.10)],
}.items():
    data = bytearray()
    for frame in range(rate * 256 // 1000):
        t = frame / rate
        sample = 0.0
        for start, duration, low, high, amplitude in tones:
            elapsed = t - start
            if 0 <= elapsed < duration:
                envelope = math.sin(math.pi * elapsed / duration)**2
                phase = 2 * math.pi * (low*elapsed + (high-low)*elapsed**2/(2*duration))
                sample += amplitude*envelope*(math.sin(phase) + 0.15*math.sin(2*phase))
        value = int(max(-1, min(1, sample))*32767)
        data.extend(struct.pack("<hh", value, value))
    (output / (name + ".pcm")).write_bytes(data)
