"""Which SoundFonts the sampler engine loads, and at which bank offsets.

One FluidSynth plays both Sampler slots. Sampler A's font is the engine's
positional argument, at offset 0. Sampler B's font, when it differs, is loaded
from a generated `-f` config file at bank offset `B_BANK_OFFSET`, so its presets
are selected at offset + their own bank. The same font in both slots is loaded
once, at offset 0 for both.

`scripts/start-sampler.sh` calls this module's command line (a unit start has no
Python of its own to ask) and reads what it leaves in the run directory:

  sampler-fonts.cfg     the `-f` config: one `load <symlink> 1 <offset>` line per
                        extra font. Absent when A's font is the only one.
  sampler-font-b.<ext>  the symlink the config loads, so the config never carries
                        a path with a space in it
  sampler-fonts.marker  what the ready marker says once the engine has loaded
                        everything: one line per font, A first: `path<TAB>offset`, or the bare path at offset 0
                        (an older UI compares a whole line to one path)

The router and the UI read the offsets from the marker (`engine_slots.
marker_offsets`), never from here.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from patch_browser import engine_slots
from patch_browser.soundfont_presets import read_presets

#: Sampler B's font is loaded at this bank offset. A font with a preset at or
#: above it could collide with the offset bank numbers, so it cannot be B's.
B_BANK_OFFSET = 4096

CONFIG_NAME = "sampler-fonts.cfg"
MARKER_NAME = "sampler-fonts.marker"
LINK_STEM = "sampler-font-b"


@dataclass(frozen=True)
class FontPlan:
    #: (path, bank offset) of every font the engine loads, A's first.
    fonts: tuple[tuple[Path, int], ...]
    #: Why Sampler B has no font of its own in the engine, if it was refused.
    notes: tuple[str, ...] = ()

    @property
    def extra(self) -> tuple[tuple[Path, int], ...]:
        """The fonts loaded from the `-f` file: everything after A's."""
        return self.fonts[1:]


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return a == b


def b_refusal(a: Path | None, b: Path) -> str | None:
    """Why the engine could not serve `b` as Sampler B's own font, None when it
    can (it is Sampler A's file, or it loads at B's bank offset). The one place
    that decides; the plan and the touch UI both ask it."""
    if a is not None and _same_file(a, b):
        return None
    presets = read_presets(b)
    if presets is None:
        return "not a readable SoundFont"
    if any(p.bank >= B_BANK_OFFSET for p in presets):
        return f"has presets in bank {B_BANK_OFFSET} or above"
    return None


def plan_fonts(a: Path, b: Path | None) -> FontPlan:
    """A's font at offset 0; B's after it at `B_BANK_OFFSET` when it is a
    different file the engine can serve as B's. Never raises: a B that cannot
    be loaded is left out and said so."""
    fonts: list[tuple[Path, int]] = [(a, 0)]
    notes: list[str] = []
    if b is not None and not _same_file(a, b):
        presets = read_presets(b)
        if presets is None:
            notes.append(f"Sampler B's font {b} is not a readable SoundFont; Sampler B stays silent")
        elif any(p.bank >= B_BANK_OFFSET for p in presets):
            notes.append(
                f"Sampler B's font {b} has presets in bank {B_BANK_OFFSET} or above, which its "
                f"bank offset would collide with; Sampler B stays silent"
            )
        else:
            fonts.append((b, B_BANK_OFFSET))
    return FontPlan(tuple(fonts), tuple(notes))


def plan_fonts_a_empty(default: Path, b: Path | None) -> FontPlan:
    """The plan for an engine start with Sampler A emptied (`engine_slots.
    A_EMPTY`). B's font, when it can be read, is the positional font at offset 0:
    FluidSynth needs one, and a font loaded there needs no bank-offset check. With
    B empty too, nothing is wanted, but the engine still starts: it loads
    `default` as its positional font and the marker lists it, because it is in
    memory. No slot plays it (A's choice is `@empty`, B has none), and the
    runtime swap unloads it when a slot picks a font. Never raises."""
    notes: list[str] = []
    if b is not None:
        if read_presets(b) is not None:
            return FontPlan(((b, 0),))
        notes.append(f"Sampler B's font {b} is not a readable SoundFont; Sampler B stays silent")
    notes.append("Sampler A and B are empty")
    return FontPlan(((default, 0),), tuple(notes))


def write_plan(plan: FontPlan, directory: Path) -> None:
    """Leave the plan in `directory` (the run directory): the `-f` config and
    its symlink when there are extra fonts, and the marker's content. Stale
    files from an earlier start are removed first."""
    for name in (CONFIG_NAME, MARKER_NAME):
        (directory / name).unlink(missing_ok=True)
    for stale in (*directory.glob(f"{LINK_STEM}.*"), *directory.glob(f"{engine_slots.SWAP_LINK_STEM}-*")):
        stale.unlink(missing_ok=True)  # the swap links of the engine that has just gone
    lines = []
    for path, offset in plan.extra:
        link = directory / f"{LINK_STEM}{path.suffix.lower()}"
        os.symlink(path.resolve(), link)
        lines.append(f"{engine_slots.load_command(link, offset, reset=True)}\n")
    if lines:
        (directory / CONFIG_NAME).write_text("".join(lines), encoding="utf-8")
    (directory / MARKER_NAME).write_text(
        "".join(f"{path}\t{offset}\n" if offset else f"{path}\n" for path, offset in plan.fonts), encoding="utf-8"
    )


def main(argv: list[str]) -> int:
    """`python3 -m patch_browser.sampler_fonts <A's font> <run directory>`:
    plan from Sampler B's saved choice and write the plan files. Notes go to
    stderr, which is the unit's log."""
    a_empty = "--a-empty" in argv
    argv = [arg for arg in argv if arg != "--a-empty"]
    if len(argv) != 2:
        print("usage: sampler_fonts <font of Sampler A> <run directory> [--a-empty]", file=sys.stderr)
        return 2
    a, directory = Path(argv[0]), Path(argv[1])
    chosen = engine_slots.effective_soundfont(slot=engine_slots.SLOT_B)
    b = None if chosen is None else chosen.path
    # --a-empty: A's choice file says `@empty`; `a` is then the default font, used
    # only when B is empty too.
    plan = plan_fonts_a_empty(a, b) if a_empty else plan_fonts(a, b)
    write_plan(plan, directory)
    for note in plan.notes:
        print(f"mpe-sampler: {note}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
