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


# --- a font with zones and modulators (the breath detector's fixtures) ---------

GEN_INSTRUMENT = 41
GEN_SAMPLE_ID = 53
CC_FLAG = 0x0080


def cc_source(number: int) -> int:
    """A modulator source operator: MIDI continuous controller `number`."""
    return CC_FLAG | number


def mod(src: int, dest: int, amount: int = 960, amt_src: int = 0) -> tuple:
    """(source, destination generator, amount, amount source), the fields the
    detector reads of a `sfModList` record."""
    return (src, dest, amount, amt_src)


def make_sf2_with_mods(path: Path, presets) -> Path:
    """A SoundFont with the whole pdta chain: phdr, pbag, pmod, pgen, inst, ibag,
    imod, igen. `presets` are dicts: bank, program, name, and any of
    `preset_mods` (a preset-level global zone), `inst_global_mods` (the
    instrument's global zone) and `inst_mods` (its one sample zone). Each preset
    plays its own instrument."""
    phdr = pbag = pmod = pgen = inst = ibag = imod = igen = b""
    n_pbag = n_pmod = n_pgen = n_ibag = n_imod = n_igen = 0

    def mods(items):
        return b"".join(struct.pack("<HHhHH", s, d, a, x, 0) for s, d, a, x in items)

    for i, p in enumerate(presets):
        phdr += struct.pack("<20sHHHIII", p.get("name", f"P{i}").encode(), p["program"], p["bank"], n_pbag, 0, 0, 0)
        pm = p.get("preset_mods", [])
        if pm:  # a global zone: modulators, no instrument
            pbag += struct.pack("<HH", n_pgen, n_pmod)
            n_pbag += 1
            pmod += mods(pm)
            n_pmod += len(pm)
        pbag += struct.pack("<HH", n_pgen, n_pmod)  # the zone that plays instrument i
        n_pbag += 1
        pgen += struct.pack("<HH", GEN_INSTRUMENT, i)
        n_pgen += 1

        inst += struct.pack("<20sH", f"I{i}".encode(), n_ibag)
        gm = p.get("inst_global_mods", [])
        if gm:
            ibag += struct.pack("<HH", n_igen, n_imod)
            n_ibag += 1
            imod += mods(gm)
            n_imod += len(gm)
        zm = p.get("inst_mods", [])
        ibag += struct.pack("<HH", n_igen, n_imod)
        n_ibag += 1
        imod += mods(zm)
        n_imod += len(zm)
        igen += struct.pack("<HH", GEN_SAMPLE_ID, 0)
        n_igen += 1
    phdr += struct.pack("<20sHHHIII", b"EOP", 0, 0, n_pbag, 0, 0, 0)
    pbag += struct.pack("<HH", n_pgen, n_pmod)
    pmod += struct.pack("<HHhHH", 0, 0, 0, 0, 0)
    pgen += struct.pack("<HH", 0, 0)
    inst += struct.pack("<20sH", b"EOI", n_ibag)
    ibag += struct.pack("<HH", n_igen, n_imod)
    imod += struct.pack("<HHhHH", 0, 0, 0, 0, 0)
    igen += struct.pack("<HH", 0, 0)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return tag + struct.pack("<I", len(data)) + data

    body = b"".join(chunk(t, d) for t, d in (
        (b"phdr", phdr), (b"pbag", pbag), (b"pmod", pmod), (b"pgen", pgen),
        (b"inst", inst), (b"ibag", ibag), (b"imod", imod), (b"igen", igen)))
    pdta = b"LIST" + struct.pack("<I", 4 + len(body)) + b"pdta" + body
    sdta_body = b"smpl" + struct.pack("<I", 8) + b"\0" * 8
    sdta = b"LIST" + struct.pack("<I", 4 + len(sdta_body)) + b"sdta" + sdta_body
    info = b"LIST" + struct.pack("<I", 4) + b"INFO"
    out = b"sfbk" + info + sdta + pdta
    path.write_bytes(b"RIFF" + struct.pack("<I", len(out)) + out)
    return path
