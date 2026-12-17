#!/usr/bin/env python3
"""Regenerate the docs site's screenshots and walkthroughs from the real touch UI.

    python3 tools/docs-capture/capture.py              every shot
    python3 tools/docs-capture/capture.py --only rack  one shot (comma-separate several)
    python3 tools/docs-capture/capture.py --list       the shot names

Writes stills to site/src/assets/screens/ and clips to site/public/walkthroughs/
(or under --out). Each shot runs in its own process, against a fresh fake
library, so no shot sees another's state. Needs pygame and DejaVu Sans; clips
also need ffmpeg. See README.md.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

#: Seconds the UI is left alone before a still is saved (animations settle).
SETTLE_S = 0.6
#: Space kept round a label that extends a crop.
LABEL_MARGIN = 6
#: H.264 settings. Fixed, single-threaded and bit-exact, so an unchanged shot
#: encodes to the same bytes and git stores nothing new.
X264 = ["-c:v", "libx264", "-preset", "slow", "-crf", "26", "-tune", "animation",
        "-pix_fmt", "yuv420p", "-threads", "1", "-x264-params", "threads=1:lookahead-threads=1",
        "-g", "60", "-movflags", "+faststart", "-map_metadata", "-1",
        "-fflags", "+bitexact", "-flags:v", "+bitexact", "-an"]


def encoder(out_mp4: Path, popen):
    """An ffmpeg process taking raw RGB frames on stdin."""
    from harness import FPS, HEIGHT, WIDTH

    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-", *X264, str(out_mp4)]
    return popen(cmd, stdin=subprocess.PIPE)


def run_worker(name: str, out_root: Path) -> None:
    """One shot, in this process."""
    sys.path.insert(0, str(HERE))
    import harness as H

    import shots  # imports nothing from the UI, so it may come before prepare()

    shot = shots.by_name()[name]
    real_popen = subprocess.Popen  # kept for ffmpeg before guard() cuts subprocesses off
    paths = H.prepare(shot.library)
    clock = H.Clock()
    clock.install()
    H.guard()
    import pygame

    import touch

    browser = H.build(paths, clock, shot.favorites)
    driver = H.Driver(browser, clock)
    driver.idle(3)
    H.seed(browser, paths)
    driver.idle(3)
    target = out_root / shot.path
    target.parent.mkdir(parents=True, exist_ok=True)

    if not shot.clip:
        driver.run(touch.events(browser, driver.finger, clock, shot.steps))
        driver.idle(round(SETTLE_S * H.FPS))
        frame = browser.screen.copy()
        screen_rect = frame.get_rect()
        box = screen_rect
        if shot.crop:
            r = touch.rect_of(browser, shot.crop)
            box = pygame.Rect(r.x - shot.pad, r.y - shot.pad, r.w + 2 * shot.pad, r.h + 2 * shot.pad).clip(screen_rect)
        if shot.markup:
            layout = touch.layout_markup(browser, shot.markup, screen_rect)
            if shot.crop:
                # A label outside the crop widens it onto plain background,
                # so it never sits on a half-cut piece of the screen.
                grown = box.copy()
                for _text, label in layout[1]:
                    grown.union_ip(label.inflate(2 * LABEL_MARGIN, 2 * LABEL_MARGIN))
                grown = grown.clip(screen_rect)
                if grown != box:
                    kept = frame.subsurface(box).copy()
                    frame.fill(browser.theme.bg, grown)
                    frame.blit(kept, box.topleft)
                    box = grown
            touch.draw_markup(frame, browser, layout)
        if shot.crop:
            frame = frame.subsurface(box).copy()
        pygame.image.save(frame, str(target))
        print(f"{name}: {target.relative_to(out_root)}")
        return

    driver.run(touch.events(browser, driver.finger, clock, shot.prelude))
    driver.idle(round(SETTLE_S * H.FPS))
    mp4, poster = target.with_suffix(".mp4"), target.with_suffix(".png")
    proc = encoder(mp4, real_popen)
    first = {"saved": False}

    def on_frame(d) -> None:
        frame = browser.screen.copy()
        if not first["saved"]:
            pygame.image.save(frame, str(poster))  # the poster: the screen before any touch
            first["saved"] = True
        touch.draw_marker(frame, d.finger, clock.t)
        proc.stdin.write(pygame.image.tobytes(frame, "RGB"))

    steps = list(shot.steps) + [("wait", shot.tail)]
    count = driver.run(touch.events(browser, driver.finger, clock, steps), on_frame=on_frame)
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit(f"{name}: ffmpeg failed")
    print(f"{name}: {mp4.relative_to(out_root)} ({count} frames, {mp4.stat().st_size // 1024} KB)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma-separated shot names")
    ap.add_argument("--list", action="store_true", help="print the shot names and exit")
    ap.add_argument("--out", type=Path, default=REPO, help="write under this root instead of the repo")
    ap.add_argument("--no-clips", action="store_true", help="stills only (no ffmpeg needed)")
    ap.add_argument("--worker", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.worker:
        run_worker(args.worker, args.out.resolve())
        return 0

    sys.path.insert(0, str(HERE))
    import shots

    table = shots.by_name()
    if args.list:
        for shot in shots.SHOTS:
            print(f"{shot.name:28} {'clip ' if shot.clip else 'still'}  {shot.path}")
        return 0
    names = args.only.split(",") if args.only else [s.name for s in shots.SHOTS]
    unknown = [n for n in names if n not in table]
    if unknown:
        ap.error(f"unknown shot(s): {', '.join(unknown)} (see --list)")
    if args.no_clips:
        names = [n for n in names if not table[n].clip]
    failed = []
    for name in names:
        # A fresh process per shot: the UI's modules read their paths at import.
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", name,
                                 "--out", str(args.out.resolve())],
                                capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": "0"})
        if result.returncode != 0:
            failed.append(name)
            sys.stderr.write(f"--- {name} failed:\n{result.stdout[-2000:]}{result.stderr[-4000:]}\n")
        else:
            print(result.stdout.strip().splitlines()[-1])
    if failed:
        print(f"failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
