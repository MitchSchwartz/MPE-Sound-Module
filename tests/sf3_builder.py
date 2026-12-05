"""A minimal sf3 built in the test: a `smpl` chunk of fake Ogg streams (a first
page and a last page whose granule position is the stream's frame count) and a
`shdr` that points at them. Nothing here decodes audio."""

from __future__ import annotations

import struct
from pathlib import Path

VORBIS = 0x10 | 1  # a mono sample stored as Ogg Vorbis


def ogg_page(granule: int, payload: int, *, last: bool = False) -> bytes:
    lacing = [255] * (payload // 255) + [payload % 255]
    return (b"OggS" + bytes([0, 4 if last else 0]) + struct.pack("<qIII", granule, 1, 0, 0)
            + bytes([len(lacing)]) + bytes(lacing) + b"\x00" * payload)


def ogg_stream(frames: int, payload: int = 600) -> bytes:
    """Two pages; the last one carries the decoded length."""
    return ogg_page(0, 100) + ogg_page(frames, payload, last=True)


def make_sf3(path: Path, samples, *, drop_terminal: bool = False) -> Path:
    """`samples`: ("vorbis", frames) streams, or ("pcm", frames) uncompressed
    16-bit samples (the start/end of those are in frames)."""
    smpl = b""
    records = b""
    for index, (kind, frames) in enumerate(samples):
        if kind == "vorbis":
            data = ogg_stream(frames)
            start, end, sample_type = len(smpl), len(smpl) + len(data), VORBIS
        else:
            data = b"\0" * (2 * frames)
            start, end, sample_type = len(smpl) // 2, len(smpl) // 2 + frames, 1
        smpl += data
        records += struct.pack("<20sIIIIIBbHH", f"S{index}".encode(), start, end, start, end, 44100, 60, 0, 0, sample_type)
    if not drop_terminal:
        records += struct.pack("<20sIIIIIBbHH", b"EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0)
    shdr = b"shdr" + struct.pack("<I", len(records)) + records
    pdta = b"LIST" + struct.pack("<I", 4 + len(shdr)) + b"pdta" + shdr
    sdta_body = b"smpl" + struct.pack("<I", len(smpl)) + smpl + (b"\0" if len(smpl) & 1 else b"")
    sdta = b"LIST" + struct.pack("<I", 4 + len(sdta_body)) + b"sdta" + sdta_body
    info = b"LIST" + struct.pack("<I", 4) + b"INFO"
    body = b"sfbk" + info + sdta + pdta
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path
