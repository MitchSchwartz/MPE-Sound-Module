"""Which MIDI channel a SoundFont is played on: the one decision.

General MIDI puts drums on channel 10 and everything else on any other. A
drum-kit SoundFont (every preset in bank 128) is silent on channel 1, and a
melodic one is silent on channel 10, so the sampler's channel follows the font:

    every preset in bank 128      -> 10
    any other preset              -> 1   (a GM font with a drum bank too, like
                                          FluidR3, is played melodically)
    unreadable / not a SoundFont  -> None (the caller's fallback,
                                          `MPE_SAMPLER_CHANNEL`)

Only the `phdr` (preset header) chunk is read; the sample data, which is most
of the file, is seeked over. SF3 uses the same layout.
"""

from __future__ import annotations

import struct
from pathlib import Path

CHANNEL_MELODIC = 1
CHANNEL_DRUMS = 10
DRUM_BANK = 128

_PHDR_RECORD = 38  # SoundFont 2 `sfPresetHeader`
_MAX_CHUNK_WALK = 64


def preset_banks(path: Path) -> set[int] | None:
    """The bank of every real preset in the file, None if it is not a SoundFont."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
                return None
            for _ in range(_MAX_CHUNK_WALK):
                chunk = f.read(8)
                if len(chunk) < 8:
                    return None
                tag, size = struct.unpack("<4sI", chunk)
                if tag == b"LIST":
                    kind = f.read(4)
                    if kind == b"pdta":
                        return _read_phdr(f, size - 4)
                    f.seek(size - 4, 1)
                else:
                    f.seek(size + (size & 1), 1)
    except (OSError, struct.error):
        return None
    return None


def _read_phdr(f, remaining: int) -> set[int] | None:
    while remaining >= 8:
        chunk = f.read(8)
        if len(chunk) < 8:
            return None
        tag, size = struct.unpack("<4sI", chunk)
        remaining -= 8 + size + (size & 1)
        if tag == b"phdr":
            data = f.read(size)
            # The last record is the terminal "EOP" entry, not a preset.
            count = len(data) // _PHDR_RECORD - 1
            banks = set()
            for i in range(max(0, count)):
                _preset, bank = struct.unpack_from("<HH", data, i * _PHDR_RECORD + 20)
                banks.add(bank)
            return banks
        f.seek(size + (size & 1), 1)
    return None


def channel_for_soundfont(path: Path) -> int | None:
    """1-based MIDI channel, or None when the file cannot be judged."""
    banks = preset_banks(path)
    if not banks:
        return None
    return CHANNEL_DRUMS if banks == {DRUM_BANK} else CHANNEL_MELODIC
