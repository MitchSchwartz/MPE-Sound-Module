#!/usr/bin/env python3
"""Read-only report on SoundFonts: which presets are breath presets (take their
level or filter from CC 2), the bank 0 twin of each, any preset with CC 2 routed
elsewhere, and how long the parse took. One-shot, never in a loop.

    scan-breath-presets.py FONT [FONT ...]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from patch_browser import soundfont_presets as sp  # noqa: E402


def report(path: Path) -> None:
    print(f"== {path}")
    start = time.perf_counter()
    breath = sp.read_breath_presets(path)
    other = sp.read_cc2_other_destinations(path)
    elapsed_ms = (time.perf_counter() - start) * 1000
    if breath is None or other is None:
        print("not a SoundFont")
        return
    presets = sp.read_presets(path) or ()
    names = {p.key: p.name for p in presets}
    print(f"presets: {len(presets)}")
    print(f"parse: {elapsed_ms:.1f} ms")
    print(f"breath presets: {len(breath)}")
    banks = sorted({bank for bank, _ in breath})
    if banks:
        print(f"breath banks: {', '.join(map(str, banks))}")
    for bank, program in sorted(breath):
        twin = (0, program)
        twin_text = f"twin 0:{program} {names[twin]}" if twin in names and twin != (bank, program) else "no twin"
        print(f"  {bank}:{program} {names.get((bank, program), '')} ({twin_text})")
    print(f"cc2 elsewhere: {len(other)}")
    for (bank, program), dests in sorted(other.items()):
        print(f"  {bank}:{program} {names.get((bank, program), '')} -> generators {sorted(dests)}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    for arg in argv:
        report(Path(arg))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
