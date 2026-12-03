"""The sampler's effects: FluidSynth's built-in reverb and chorus.

Same shape as the Surge FX (`fx_policy`): the touch UI owns the state and
publishes it to a small file in the run dir, the router (the one process that
talks MIDI to the engine) applies it. No new channel between them.

  amounts   reverb and chorus, 0-1 in the UI, sent as MIDI CC 91 (reverb send)
            and CC 93 (chorus send) on the sampler's channel(s)
  wheel     where the mod wheel goes while the Sampler slot is active:
            `passthrough` (CC 1 reaches FluidSynth, its vibrato), `reverb` or
            `chorus` (CC 1 becomes that send, the wheel position being the amount)

Amounts are remembered per SoundFont, the way Surge remembers FX per patch
(`~/.patch_browser_sampler_fx.json`). A SoundFont with no entry plays dry, the
factory default, as a Surge patch with no entry plays no effect. The wheel
target is one global setting.

`read_published` / `CC_REVERB` / `CC_CHORUS` are what the router imports, so
the file's shape has one definition.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from patch_browser.fx_host_protocol import EFFECT_CHORUS, EFFECT_NAMES
from patch_browser.json_store import atomic_write_json, read_json_dict

FX_REVERB = "reverb"
FX_CHORUS = "chorus"
WHEEL_PASSTHROUGH = "passthrough"
WHEEL_TARGETS = (WHEEL_PASSTHROUGH, FX_REVERB, FX_CHORUS)
FX_LABELS = {FX_REVERB: "Reverb", FX_CHORUS: EFFECT_NAMES[EFFECT_CHORUS]}
WHEEL_LABELS = {WHEEL_PASSTHROUGH: "Sampler", **FX_LABELS}

CC_REVERB = 91
CC_CHORUS = 93
WHEEL_CC = {FX_REVERB: CC_REVERB, FX_CHORUS: CC_CHORUS}

ROUTE_FILE_NAME = "sampler-fx.json"
STORE_FILE = Path.home() / ".patch_browser_sampler_fx.json"
#: Slider drags are written at most this often; the release always writes.
PUBLISH_S = 0.05


FX_ROUTE_FILE_NAME = "sampler-fx-route.json"
FX_LEVELS_FILE_NAME = "sampler-fx-levels.json"


def fx_route_path() -> Path:
    """UI -> router: the sampler's effect route (`sampler_fx_policy`), in the
    same shape as Surge's fx-route.json (`fx_policy.Route`)."""
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / FX_ROUTE_FILE_NAME


def fx_levels_path() -> Path:
    """Router -> UI: the depth in force and the last CC 1 sent (fx_policy.Levels)."""
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / FX_LEVELS_FILE_NAME


def route_path() -> Path:
    from patch_browser.mpe_run_dir import run_dir

    return run_dir() / ROUTE_FILE_NAME


def to_cc(amount: float) -> int:
    return max(0, min(127, int(round(float(amount) * 127))))


@dataclass(frozen=True)
class Published:
    """What the router reads: CC values and the wheel's destination. An effect
    the wheel owns is None: the router sends nothing for it, so a publish for
    some other reason cannot snap the wheel's live position back to the slider."""

    reverb: int | None = 0
    chorus: int | None = 0
    wheel: str = WHEEL_PASSTHROUGH


def read_published(path: Path | None = None) -> Published:
    """A missing or malformed file is the factory default: dry, wheel to the engine."""
    raw = read_json_dict(path or route_path(), label="sampler FX")

    def cc(key: str) -> int | None:
        value = raw.get(key)
        if key in raw and value is None:
            return None
        return max(0, min(127, int(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0

    wheel = raw.get("wheel")
    return Published(cc("reverb"), cc("chorus"), wheel if wheel in WHEEL_TARGETS else WHEEL_PASSTHROUGH)


def wheel_cc(wheel: str) -> int | None:
    """The CC a wheel target converts CC 1 to; None for passthrough."""
    return WHEEL_CC.get(wheel)


class SamplerFx:
    """The UI's half."""

    def __init__(self, *, store_path: Path | None = None, publish_path: Path | None = None,
                 clock=time.monotonic) -> None:
        self._store_path = store_path
        self._publish_path = publish_path
        self._clock = clock
        self.reverb = 0.0
        self.chorus = 0.0
        self.wheel = self._stored().get("wheel", WHEEL_PASSTHROUGH)
        if self.wheel not in WHEEL_TARGETS:
            self.wheel = WHEEL_PASSTHROUGH
        self._font: str | None = None
        self._next_write = 0.0
        self._unsent = False

    # --- the per-SoundFont store -----------------------------------------------

    def _stored(self) -> dict:
        return read_json_dict(self._store_path or STORE_FILE, label="sampler FX store")

    def _save(self) -> None:
        data = self._stored()
        fonts = data.get("fonts") if isinstance(data.get("fonts"), dict) else {}
        if self._font is not None:
            fonts[self._font] = {FX_REVERB: self.reverb, FX_CHORUS: self.chorus}
        try:
            atomic_write_json(self._store_path or STORE_FILE, {"wheel": self.wheel, "fonts": fonts})
        except OSError as exc:
            print(f"Warning: could not save sampler FX ({exc})")

    def follow_font(self, font: Path | str) -> None:
        """The SoundFont in force changed (or was first seen): load its amounts
        and tell the router. The same font again does nothing."""
        key = str(font)
        if key == self._font:
            return
        self._font = key
        entry = self._stored().get("fonts", {})
        entry = entry.get(key) if isinstance(entry, dict) else None
        entry = entry if isinstance(entry, dict) else {}
        self.reverb = _unit(entry.get(FX_REVERB))
        self.chorus = _unit(entry.get(FX_CHORUS))
        self.publish()

    # --- state ---------------------------------------------------------------------

    def level(self, fx: str) -> float:
        return self.reverb if fx == FX_REVERB else self.chorus

    def locked(self, fx: str) -> bool:
        """The wheel owns this effect's amount: the slider is greyed out."""
        return self.wheel == fx

    def set_level(self, fx: str, value: float, *, final: bool = False) -> None:
        value = _unit(value)
        if fx == FX_REVERB:
            self.reverb = value
        else:
            self.chorus = value
        now = self._clock()
        if final or now >= self._next_write:
            self._next_write = now + PUBLISH_S
            self.publish()
        else:
            self._unsent = True
        if final:
            self._save()

    def finish(self) -> None:
        if self._unsent:
            self.publish()
        self._save()

    def cycle_wheel(self) -> str:
        """Sampler -> Reverb -> Chorus -> Sampler."""
        order = WHEEL_TARGETS
        self.wheel = order[(order.index(self.wheel) + 1) % len(order)]
        self.publish()
        self._save()
        return self.wheel

    def publish(self) -> None:
        self._unsent = False
        try:
            atomic_write_json(
                self._publish_path or route_path(),
                {"reverb": None if self.locked(FX_REVERB) else to_cc(self.reverb),
                 "chorus": None if self.locked(FX_CHORUS) else to_cc(self.chorus),
                 "wheel": self.wheel, "font": self._font},
            )
        except OSError as exc:
            print(f"Warning: could not publish sampler FX ({exc})")


def _unit(value) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0
