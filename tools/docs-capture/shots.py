"""The shot list. Each shot starts from the seeded Rack (harness.seed) and
reaches its screen the way a player would: by touching named elements.

A still runs its steps unrecorded, waits for animations to settle, and saves
the last frame. A clip records every frame of its steps, with the touch marker,
and saves an MP4 and a poster (its first frame).

Add a shot: append a Shot below, run `capture.py --only <name>`, look at it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SCREENS = "site/src/assets/screens"
CLIPS = "site/public/walkthroughs"

TO_SURGE_PATCH = [("tap", "rack_cards.surge.patch_rect"), ("wait", 0.5)]
TO_SETTINGS = [("tap", "system_settings_btn"), ("wait", 0.6)]
TO_AUDIO = TO_SETTINGS + [("tap", "settings:settings_audio_drill_rect"), ("wait", 0.6)]


def looper_on(browser) -> None:
    """The looper switched on, as Settings > Looper leaves it: its tab joins
    the top bar. (The switch itself would start a service.)"""
    browser.switches["looper"].off = False
    browser._layout()


def surge_level_down(browser) -> None:
    """Surge's Level moved off the scene's value: the scene's changed dot."""
    import harness

    harness.set_fader(browser, "surge", "level", -4.0)
    browser._refresh_engine_slots(force=True)


def buffer_script_succeeds(browser) -> None:
    """set-surge-audio.sh answers success and leaves the new buffer in the
    environment, where the Buffer row reads it back. (It would restart the
    audio graph and Surge.)"""
    import os

    import harness

    def effect(argv):
        if "--buffer" in argv:
            os.environ["MPE_JACK_BUFFER"] = argv[argv.index("--buffer") + 1]

    harness.script_succeeds("set-surge-audio.sh", effect)


def profile_script_succeeds(browser) -> None:
    """set-audio-profile.sh answers success. (It would start the USB audio
    device and restart Surge; the UI records the new mode itself.)"""
    import harness

    harness.script_succeeds("set-audio-profile.sh")


def router_publishes(browser) -> None:
    """The MIDI router daemon picks up the routes the sheet saved and
    publishes them, as it does within a moment on the appliance."""
    from patch_browser import midi_routing

    import harness

    routes, multi = midi_routing.load_routes(), midi_routing.load_multi()
    devices = []
    for row in harness.CONTROLLERS:
        row = dict(row)
        if row["key"] in routes:
            row["targets"] = list(routes[row["key"]])
        if multi.get(row["key"]):
            row["multi"] = True
        devices.append(row)
    midi_routing.write_live_devices(devices, sampler_enabled=True, sampler_provisioned=True)


@dataclass
class Shot:
    name: str
    steps: list = field(default_factory=list)
    clip: bool = False
    #: A clip's unrecorded steps: how it gets to the screen its poster shows.
    prelude: list = field(default_factory=list)
    #: Crop a still to this element's rectangle (plus `pad` px), or None.
    crop: str | None = None
    pad: int = 0
    #: ("outline", element) / ("label", n, element): see touch.draw_markup.
    markup: list = field(default_factory=list)
    #: Seconds of stillness at the end of a clip, before it loops.
    tail: float = 1.2

    @property
    def path(self) -> str:
        return f"{CLIPS}/{self.name}" if self.clip else f"{SCREENS}/{self.name}.png"


SHOTS: list[Shot] = [
    # The images the site already had.
    Shot("rack"),
    Shot("patch", TO_SURGE_PATCH),
    Shot("routing", TO_SURGE_PATCH + [("tap", "patch_controller_rect")]),
    Shot("scenes", [("tap", "scenes_btn_rect")]),
    Shot("effects", TO_SURGE_PATCH + [("tap", "_effect_label_rect()")]),

    # Stills for the pages, beside the text they show.
    Shot("top-bar", [("call", looper_on)], crop="status_rect", pad=14, markup=[
        ("label", 1, "scenes_btn_rect"), ("label", 2, "looper_hud_rect"), ("label", 3, "audio_profile_badge_rect"),
        ("label", 4, "vol_chip_rect"), ("label", 5, "cpu_meter_rect"), ("label", 6, "system_settings_btn")]),
    Shot("scene-changed", [("call", surge_level_down)], crop="status_rect", pad=14,
         markup=[("outline", "scenes_btn_rect")]),
    Shot("cpu-meter", [], crop="status_rect", pad=14, markup=[("outline", "cpu_meter_rect")]),
    Shot("settings", TO_SETTINGS),
    Shot("calibrate-confirm", TO_AUDIO + [("reveal", "settings:_calibrate_missing_btn"),
                                          ("tap", "settings:_calibrate_missing_btn"), ("wait", 0.6)]),
    Shot("patch-octave", TO_SURGE_PATCH, markup=[("outline", "mixer:surge:octave:column")]),
    Shot("patch-long-press", TO_SURGE_PATCH + [("press", "nav:Fingered Bass"), ("hold", 0.8), ("release",)]),
    Shot("faders-sampler", [("tap", "rack_cards.sampler.patch_rect"), ("wait", 0.5)]),

    Shot("settings-theme", TO_SETTINGS + [("reveal", "settings:theme_btn_rect"),
                                          ("tap", "settings:theme_btn_rect"), ("wait", 0.6)]),
    Shot("settings-brightness", TO_SETTINGS + [("reveal", "settings:brightness_row_rect"),
                                               ("tap", "settings:brightness_row_rect"), ("wait", 0.6)]),

    # Walkthroughs.
    Shot("load-a-patch", clip=True,
         prelude=TO_SURGE_PATCH + [("tap", "nav_back_btn"), ("wait", 0.6)],
         steps=[("wait", 0.8), ("tap", "nav:Pads"), ("wait", 1.0), ("tap", "nav:Warm Pad"), ("wait", 0.6)]),
    Shot("show-every-fader", clip=True,
         steps=[("wait", 0.8), ("tap", "rack_cards.surge.expand_rect"), ("wait", 1.6),
                ("tap", "rack_expanded_card.collapse_rect"), ("wait", 0.4)]),
    Shot("add-to-quick-select", clip=True, prelude=TO_SURGE_PATCH,
         steps=[("wait", 0.6), ("press", "nav:Fingered Bass"), ("hold", 0.9), ("release",), ("wait", 0.8),
                ("tap", "menu:Add to Quick Select"), ("wait", 0.6)]),
    Shot("route-and-layer", clip=True,
         steps=[("wait", 0.6), ("tap", "rack_cards.surge.controller_rect"), ("wait", 1.0),
                ("tap", "routing:Keystation:Surge"), ("wait", 0.8),
                ("tap", "routing:Seaboard:Layer"), ("wait", 0.8),
                ("tap", "routing:Seaboard:A"), ("wait", 1.0), ("call", router_publishes),
                ("tap", "_midi_routing_done_rect"), ("wait", 0.8)]),
    Shot("choose-effects", clip=True, prelude=TO_SURGE_PATCH,
         steps=[("wait", 0.6), ("tap", "_effect_label_rect()"), ("wait", 0.8),
                ("tap", "fx:Chorus"), ("wait", 0.6),
                ("drag", ("fxlevel:Chorus", 0.36, 0), ("fxlevel:Chorus", -0.08, 0), 0.9), ("wait", 0.8),
                ("tap", "_fx_effect_modal_layout().2"), ("wait", 0.6)]),
    Shot("open-audio-settings", clip=True,
         steps=[("wait", 0.6), ("tap", "system_settings_btn"), ("wait", 0.9),
                ("tap", "settings:settings_audio_drill_rect"), ("wait", 0.6)]),
    Shot("change-buffer", clip=True, prelude=TO_AUDIO + [("call", buffer_script_succeeds)],
         steps=[("wait", 0.6), ("tap", "settings:surge_buffer_row_rect"), ("wait", 0.9),
                ("tap", "choice:_surge_buffer_option_rects:128"), ("wait", 2.8)]),
    Shot("usb-direct", clip=True, prelude=TO_AUDIO + [("call", profile_script_succeeds)],
         steps=[("wait", 0.6), ("tap", "settings:audio_profile_row_rect"), ("wait", 0.9),
                ("tap", "choice:_audio_profile_option_rects:usb-host"), ("wait", 2.8),
                ("tap", "panel:_close_settings_btn"), ("wait", 0.6)]),
    Shot("patch-normalization", clip=True, prelude=TO_AUDIO,
         steps=[("wait", 0.6), ("reveal", "settings:norm_global_toggle_rect"), ("wait", 0.4),
                ("tap", "settings:norm_global_toggle_rect"), ("wait", 1.2)]),
]


def by_name() -> dict[str, Shot]:
    names = [s.name for s in SHOTS]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise SystemExit(f"duplicate shot names: {sorted(dupes)}")
    return {s.name: s for s in SHOTS}
