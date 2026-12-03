"""A minimal SoundFont built in the test: INFO, a stub sdta, and a pdta that
holds just `phdr`. Tens of bytes per preset, no binary fixture."""

from __future__ import annotations

import struct
from pathlib import Path


def make_sf2(path: Path, presets, *, junk_before=b"") -> Path:
    """`presets` are (bank, program, name) tuples; a bare int is a bank, with
    the program and name made up."""
    records = b""
    for i, item in enumerate(presets):
        bank, program, name = item if isinstance(item, tuple) else (item, i, f"P{i}")
        records += struct.pack("<20sHHHIII", name.encode(), program, bank, 0, 0, 0, 0)
    records += struct.pack("<20sHHHIII", b"EOP", 0, 0, 0, 0, 0, 0)
    phdr = b"phdr" + struct.pack("<I", len(records)) + records
    pdta = b"LIST" + struct.pack("<I", 4 + len(phdr)) + b"pdta" + phdr
    sdta_body = b"smpl" + struct.pack("<I", 8) + b"\0" * 8
    sdta = b"LIST" + struct.pack("<I", 4 + len(sdta_body)) + b"sdta" + sdta_body
    info = b"LIST" + struct.pack("<I", 4 + len(junk_before)) + b"INFO" + junk_before
    body = b"sfbk" + info + sdta + pdta
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path
