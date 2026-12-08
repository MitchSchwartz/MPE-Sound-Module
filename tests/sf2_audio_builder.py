"""A small SoundFont with real, loopable audio, built in the test.

`sf2_builder.make_sf2` writes headers only (enough for the catalog). The
calibration tool renders through FluidSynth, which needs samples, zones and
generators, so this builder writes the whole file: one sine sample per preset
(a whole number of cycles, so a continuous loop is seamless), one instrument
zone and one preset zone each. Tens of kilobytes, no binary fixture.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path

GEN_KEY_RANGE = 43
GEN_VEL_RANGE = 44
GEN_INSTRUMENT = 41
GEN_SAMPLE_MODES = 54
GEN_SAMPLE_ID = 53

RATE = 44100
CYCLES = 44  # 44 cycles in 4410 frames = 440 Hz
FRAMES = 4410
ROOT_KEY = 69
PAD = 46  # SF2 wants 46 zero points after every sample


@dataclass(frozen=True)
class Voice:
    """One preset. `amp` is the sample's peak in int16 units (0 = silent
    sample); `keys` and `vel` are the zone's key and velocity ranges, None for all."""

    bank: int
    program: int
    name: str
    amp: int = 8000
    keys: tuple[int, int] | None = None
    vel: tuple[int, int] | None = None


def _chunk(tag: bytes, body: bytes) -> bytes:
    pad = b"\0" if len(body) % 2 else b""
    return tag + struct.pack("<I", len(body)) + body + pad


def _list(kind: bytes, *chunks: bytes) -> bytes:
    return _chunk(b"LIST", kind + b"".join(chunks))


def _gen(oper: int, lo: int, hi: int | None = None) -> bytes:
    amount = struct.pack("<BB", lo, hi) if hi is not None else struct.pack("<H", lo)
    return struct.pack("<H", oper) + amount


def make_audio_sf2(path: Path, voices: list[Voice]) -> Path:
    smpl = b""
    shdr = b""
    for voice in voices:
        start = len(smpl) // 2
        for n in range(FRAMES):
            smpl += struct.pack("<h", int(voice.amp * math.sin(2 * math.pi * CYCLES * n / FRAMES)))
        end = len(smpl) // 2
        smpl += b"\0" * (2 * PAD)
        shdr += struct.pack("<20sIIIIIBbHH", voice.name.encode(), start, end, start, end,
                            RATE, ROOT_KEY, 0, 0, 1)
    shdr += struct.pack("<20sIIIIIBbHH", b"EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0)

    phdr = pbag = pgen = inst = ibag = igen = b""
    for i, voice in enumerate(voices):
        phdr += struct.pack("<20sHHHIII", voice.name.encode(), voice.program, voice.bank, i, 0, 0, 0)
        pbag += struct.pack("<HH", len(pgen) // 4, 0)
        if voice.keys:
            pgen += _gen(GEN_KEY_RANGE, *voice.keys)
        pgen += _gen(GEN_INSTRUMENT, i)
        inst += struct.pack("<20sH", voice.name.encode(), i)
        ibag += struct.pack("<HH", len(igen) // 4, 0)
        if voice.keys:
            igen += _gen(GEN_KEY_RANGE, *voice.keys)
        if voice.vel:
            igen += _gen(GEN_VEL_RANGE, *voice.vel)
        igen += _gen(GEN_SAMPLE_MODES, 1)
        igen += _gen(GEN_SAMPLE_ID, i)
    phdr += struct.pack("<20sHHHIII", b"EOP", 0, 0, len(voices), 0, 0, 0)
    pbag += struct.pack("<HH", len(pgen) // 4, 0)
    pgen += _gen(0, 0)
    inst += struct.pack("<20sH", b"EOI", len(voices))
    ibag += struct.pack("<HH", len(igen) // 4, 0)
    igen += _gen(0, 0)
    pmod = imod = b"\0" * 10

    info = _list(b"INFO", _chunk(b"ifil", struct.pack("<HH", 2, 1)),
                 _chunk(b"isng", b"EMU8000\0"), _chunk(b"INAM", b"fixture\0"))
    sdta = _list(b"sdta", _chunk(b"smpl", smpl))
    pdta = _list(b"pdta", _chunk(b"phdr", phdr), _chunk(b"pbag", pbag), _chunk(b"pmod", pmod),
                 _chunk(b"pgen", pgen), _chunk(b"inst", inst), _chunk(b"ibag", ibag),
                 _chunk(b"imod", imod), _chunk(b"igen", igen), _chunk(b"shdr", shdr))
    body = b"sfbk" + info + sdta + pdta
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path
