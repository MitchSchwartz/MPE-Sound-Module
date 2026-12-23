"""Shared UI colors for pygame surfaces (touch browser, calibration loader).

Live knobs: ACCENT, TEXT, MUTED, ACCENT_STYLE — set via apply_theme_preferences() /
reload_theme_from_prefs() from ~/.patch_browser_ui.json.

Surface tiers (bg, surface, surface_elevated, …) come from Theme for standard vs
oled_black base mode. Boot/shutdown splashes and calibration loader reload prefs
so load screens match the active theme.

See docs/TOUCH_PATCH_BROWSER.md § UI theme.
"""

from __future__ import annotations

import json
import secrets
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path

UI_STATE_FILE = Path.home() / ".patch_browser_ui.json"

THEME_MODE_SOFT = "soft"  # "Soft": the modern-instrument look (soft_skin)
THEME_MODE_STANDARD = "standard"  # "Flat": the flat dark panel
THEME_MODE_OLED_BLACK = "oled_black"  # "Black": true black, flat
THEME_MODES = (THEME_MODE_SOFT, THEME_MODE_STANDARD, THEME_MODE_OLED_BLACK)
#: A prefs file with no (or an unknown) base theme gets this one. A stored
#: "standard" stays Flat.
DEFAULT_THEME_MODE = THEME_MODE_SOFT

ACCENT_STYLE_MONOCHROME = "monochrome"
ACCENT_STYLE_MINIMAL = "minimal"
ACCENT_STYLE_FULL = ACCENT_STYLE_MONOCHROME  # legacy alias
ACCENT_STYLES = (ACCENT_STYLE_MONOCHROME, ACCENT_STYLE_MINIMAL)
LEGACY_ACCENT_STYLES = {"full": ACCENT_STYLE_MONOCHROME}

DEFAULT_ACCENT_RGB: tuple[int, int, int] = (100, 110, 203)  # #646ecb, the logo's blueberry
DEFAULT_ACCENT_STYLE = ACCENT_STYLE_MONOCHROME

MINIMAL_TEXT_STANDARD: tuple[int, int, int] = (232, 232, 236)
MINIMAL_TEXT_OLED: tuple[int, int, int] = (235, 235, 240)
MINIMAL_MUTED_STANDARD: tuple[int, int, int] = (130, 130, 140)
MINIMAL_MUTED_OLED: tuple[int, int, int] = (150, 150, 158)

ACCENT_PRESETS: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("Blueberry", DEFAULT_ACCENT_RGB),
    ("Purple", (127, 27, 228)),
    ("Blue", (107, 159, 255)),
    ("Teal", (78, 205, 196)),
    ("Amber", (255, 159, 67)),
    ("Rose", (230, 90, 130)),
)

MAX_CUSTOM_ACCENT_COLORS = 12

THEME_VIEW_MAIN = "main"
THEME_VIEW_COLORS = "colors"
THEME_VIEW_PICKER = "picker"

# Primary label / title color (replaces near-white body text).
TEXT: tuple[int, int, int] = DEFAULT_ACCENT_RGB
TEXT_HEX = "#646ecb"

# Secondary labels, hints, list rows, slider captions (replaces gray "muted" white).
MUTED: tuple[int, int, int] = (75, 71, 158)  # #4b479e
MUTED_HEX = "#4b479e"

# Interactive chrome — sliders, checkbox fills, accent buttons, progress fills, etc.
ACCENT: tuple[int, int, int] = DEFAULT_ACCENT_RGB
ACCENT_HEX = "#646ecb"

# Active accent style — updated by apply_theme_preferences().
ACCENT_STYLE: str = DEFAULT_ACCENT_STYLE


def text_color() -> tuple[int, int, int]:
    """Return the active primary text RGB."""
    return TEXT


def muted_color() -> tuple[int, int, int]:
    """Return the active secondary text RGB."""
    return MUTED


def accent_color() -> tuple[int, int, int]:
    """Return the active accent RGB."""
    return ACCENT


def accent_style_name() -> str:
    """Return the active accent style id."""
    return ACCENT_STYLE


def is_monochrome_style() -> bool:
    """True when semantic UI colors map to the accent (CPU meter excluded)."""
    return ACCENT_STYLE == ACCENT_STYLE_MONOCHROME


def normalize_accent_style(raw: object) -> str | None:
    if raw in ACCENT_STYLES:
        return str(raw)
    if isinstance(raw, str) and raw in LEGACY_ACCENT_STYLES:
        return LEGACY_ACCENT_STYLES[raw]
    return None


def theme_semantic_color(theme: Theme, kind: str) -> tuple[int, int, int]:
    """Resolve semantic UI colors for ok / danger / playing.

    ok → accent (all accent styles). danger → theme danger red (all styles).
    playing → accent in monochrome; semantic amber in minimal.
    CPU meter bypasses this helper and keeps green/yellow/red thresholds.
    """
    if kind == "ok":
        return accent_color()
    if kind == "danger":
        return theme.danger
    if is_monochrome_style():
        return accent_color()
    return getattr(theme, kind)


# --- the "modern instrument" palette (drawn by soft_skin) ---

RGB = tuple[int, int, int]


@dataclass(frozen=True)
class SoftPalette:
    bg: RGB
    card: RGB  # Rack cards, the Patch screen's control card, panels
    card_open: RGB  # the open (expanded) card: one step up
    card_dim: RGB  # a collapsed strip beside the open card: one step down
    button: RGB  # pills and buttons
    chip: RGB  # the bottom row's chips
    shadow_light: RGB
    shadow_dark: RGB
    slot: RGB  # recessed fader slot
    slot_light: RGB
    slot_dark: RGB
    cap: RGB
    cap_light: RGB
    cap_dark: RGB
    lcd: RGB
    text: RGB  # names
    pill_text: RGB
    label: RGB  # the slot label and other dim text
    font_line: RGB  # the font or category line under the label
    icon: RGB
    chip_text: RGB


INSTRUMENT = SoftPalette(
    bg=(0x1D, 0x1E, 0x21),
    card=(0x23, 0x24, 0x28),
    card_open=(0x28, 0x29, 0x2E),
    card_dim=(0x20, 0x21, 0x24),
    button=(0x2A, 0x2B, 0x2F),
    chip=(0x26, 0x27, 0x2B),
    shadow_light=(0x33, 0x34, 0x39),  # the mockup's #2b2c30, lifted: the Pi panel is lower-contrast
    shadow_dark=(0x08, 0x08, 0x0A),
    slot=(0x16, 0x17, 0x1A),
    slot_light=(0x2A, 0x2B, 0x2F),
    slot_dark=(0x0A, 0x0A, 0x0B),
    cap=(0x2E, 0x2F, 0x34),
    cap_light=(0x34, 0x35, 0x3A),
    cap_dark=(0x0B, 0x0B, 0x0C),
    lcd=(0x12, 0x13, 0x16),
    text=(0xEC, 0xEC, 0xF0),
    pill_text=(0xE6, 0xE6, 0xEA),
    label=(0x8D, 0x8E, 0x96),
    font_line=(0x6F, 0x70, 0x78),
    icon=(0xA8, 0xA9, 0xB2),
    chip_text=(0xC3, 0xC4, 0xCC),
)


def mix_rgb(a: RGB, b: RGB, t: float) -> RGB:
    """`a` moved `t` of the way to `b`."""
    return tuple(max(0, min(255, round(x + (y - x) * t))) for x, y in zip(a, b))  # type: ignore[return-value]


@dataclass(frozen=True)
class AccentTones:
    bar: RGB  # the cap's lit line
    fill_top: RGB  # a fader's fill, at the cap
    fill_bottom: RGB  # a fader's fill, at the foot
    text: RGB  # accent text on a pill (the scene's name, a pressed control)
    lcd_text: RGB  # a value in its well


WHITE: RGB = (255, 255, 255)
BLACK: RGB = (0, 0, 0)


@lru_cache(maxsize=16)  # drawn every frame; the accent changes rarely
def accent_tones(accent: RGB) -> AccentTones:
    """Tones of the user's accent. On the Purple preset (#7f1be4) they land on
    the reference look: bar and fill top #8a3cf0, fill foot #4b1890, accent
    text #b98cff, readouts #d9c4ff (each within a few steps)."""
    return AccentTones(
        bar=mix_rgb(accent, WHITE, 0.12),
        fill_top=mix_rgb(accent, WHITE, 0.12),
        fill_bottom=mix_rgb(accent, BLACK, 0.40),
        text=mix_rgb(accent, WHITE, 0.47),
        lcd_text=mix_rgb(accent, WHITE, 0.72),
    )



#: Each Rack slot's controls (fader fill, cap line, value text, pressed
#: chips) wear their own shade of the accent, so the three cards form a
#: gradient (Mitch, 2026-12-06). The default spread is "trio" (below): the
#: middle slot is the accent itself. The older "medium" and "wide" spreads
#: keep slot 1 as the accent and make each later slot a step lighter with a
#: small hue drift. The card backgrounds stay neutral.
#: How far apart the three slot shades sit. Each is (OKLCH lightness step per
#: slot, hue drift in degrees per slot). Stepping in OKLCH keeps the chroma up,
#: where mixing toward white greys the colour out.
SLOT_ACCENT_SPREADS = {
    "medium": (0.09, 4.0),
    "wide": (0.15, 8.0),
}
SLOT_ACCENT_SPREAD = "trio"
#: "trio" (Mitch, 2026-12-06: the medium steps were too close to tell apart
#: on the panel): the accent sits on the middle slot and the outer two step
#: this many degrees of hue either side of it (slot 1 toward blue on purple,
#: slot 3 toward pink), at the same OKLCH lightness and
#: chroma, so the three read as neighbours of one colour.
SLOT_ACCENT_TRIO_DEG = 25.0
#: Below this OKLCH chroma an accent has no usable hue (white, greys, black),
#: so turning it round the wheel changes nothing and the three slots would
#: match. Those step lightness instead: slot 1 darker, slot 3 lighter, by
#: SLOT_ACCENT_GREY_STEP (both darker under white, both lighter over black).
SLOT_ACCENT_MIN_CHROMA = 0.04
SLOT_ACCENT_GREY_STEP = 0.12
#: The darkest grey an outer slot takes (OKLCH lightness): darker reads as
#: black on the panel.
SLOT_ACCENT_GREY_FLOOR = 0.3


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _rgb_to_oklch(rgb: RGB) -> tuple[float, float, float]:
    import math

    r, g, b = (_srgb_to_linear(c / 255) for c in rgb)
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    big_l = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    bb = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return big_l, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360


def _oklch_to_linear(big_l: float, chroma: float, hue: float) -> tuple[float, float, float]:
    import math

    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    l = (big_l + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (big_l - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (big_l - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )


def _oklch_to_rgb(big_l: float, chroma: float, hue: float) -> RGB:
    """Into sRGB, giving up only as much chroma as the gamut needs."""
    lo, hi = 0.0, chroma
    lin = _oklch_to_linear(big_l, chroma, hue)
    if not all(-1e-6 <= c <= 1 + 1e-6 for c in lin):
        for _ in range(24):
            mid = (lo + hi) / 2
            if all(-1e-6 <= c <= 1 + 1e-6 for c in _oklch_to_linear(big_l, mid, hue)):
                lo = mid
            else:
                hi = mid
        lin = _oklch_to_linear(big_l, lo, hue)
    return tuple(max(0, min(255, round(_linear_to_srgb(max(0.0, min(1.0, c))) * 255))) for c in lin)  # type: ignore[return-value]


def _grey_trio_lightness(big_l: float, index: int) -> float:
    """Slot `index`'s OKLCH lightness (0 or 2) for an accent with no usable
    hue: one step either side of the accent's. Where the scale runs out both
    go the same way, slot 1 always the darker: two greys under white, two
    visible greys over black."""
    step = SLOT_ACCENT_GREY_STEP
    if big_l + step > 1.0:
        return big_l - step * (2 if index == 0 else 1)
    if big_l - step < SLOT_ACCENT_GREY_FLOOR:
        darker = max(big_l + step, SLOT_ACCENT_GREY_FLOOR)
        return darker if index == 0 else darker + step
    return big_l + step * (index - 1)


@lru_cache(maxsize=32)
def slot_accent(accent: RGB, index: int, spread: str | None = None) -> RGB:
    """Slot `index`'s accent (0..2). "trio" (the default): the middle slot is
    the accent and the outer two one hue step either side (a lightness step
    either side for an accent with no usable hue); the lightness
    spreads: slot 0 the accent, each later slot a step lighter in OKLCH. A
    function of the index alone, so a slot keeps its shade in 1-, 2- and
    3-slot layouts, for any accent colour."""
    index = max(0, min(2, index))
    accent = tuple(accent)  # type: ignore[assignment]
    if (spread or SLOT_ACCENT_SPREAD) == "trio":
        if index == 1:
            return accent  # type: ignore[return-value]
        big_l, chroma, hue = _rgb_to_oklch(accent)
        if chroma < SLOT_ACCENT_MIN_CHROMA:
            return _oklch_to_rgb(_grey_trio_lightness(big_l, index), chroma, hue)
        return _oklch_to_rgb(big_l, chroma, (hue + SLOT_ACCENT_TRIO_DEG * (index - 1)) % 360)
    if index == 0:
        return accent  # type: ignore[return-value]
    step, drift = SLOT_ACCENT_SPREADS.get(spread or SLOT_ACCENT_SPREAD, SLOT_ACCENT_SPREADS["medium"])
    big_l, chroma, hue = _rgb_to_oklch(accent)
    return _oklch_to_rgb(min(0.97, big_l + step * index), chroma, (hue + drift * index) % 360)


@dataclass(frozen=True)
class Theme:
    bg: tuple[int, int, int]
    surface: tuple[int, int, int]
    surface_alt: tuple[int, int, int]
    playing: tuple[int, int, int]
    danger: tuple[int, int, int]
    ok: tuple[int, int, int]
    # Tiered OLED surfaces — None keeps standard-theme legacy draw behavior.
    surface_elevated: tuple[int, int, int] | None = None
    surface_content: tuple[int, int, int] | None = None
    backdrop_alpha: int | None = None
    hairline_alpha: int = 0
    elevated_top_highlight: bool = False
    # The skin the shared draw primitives use: "flat" (pygame.draw fills, the
    # look before 2026-12-06) or "soft" (soft_skin: raised and recessed
    # surfaces with cached soft shadows, faders filled to the cap).
    skin: str = "flat"

    @property
    def soft(self) -> bool:
        return self.skin == "soft"

    @property
    def text(self) -> tuple[int, int, int]:
        return text_color()

    @property
    def muted(self) -> tuple[int, int, int]:
        return muted_color()

    @property
    def accent(self) -> tuple[int, int, int]:
        return accent_color()

    def panel_surface(self) -> tuple[int, int, int]:
        """2dp — settings slide-out, modals."""
        return self.surface_elevated if self.surface_elevated is not None else self.surface

    def content_surface(self) -> tuple[int, int, int]:
        """Main detail canvas — true black on OLED, raised card on standard."""
        return self.surface_content if self.surface_content is not None else self.surface


STANDARD_THEME = Theme(
    bg=(10, 10, 12),
    surface=(22, 22, 28),
    surface_alt=(32, 32, 40),
    playing=(255, 180, 90),
    danger=(220, 90, 90),
    ok=(90, 200, 140),
)

# "Soft", the default since 2026-12-06: the modern-instrument palette.
SOFT_THEME = Theme(
    bg=INSTRUMENT.bg,
    surface=INSTRUMENT.card,
    surface_alt=INSTRUMENT.button,
    playing=(255, 180, 90),
    danger=(220, 90, 90),
    ok=(90, 200, 140),
    skin="soft",
)

OLED_BLACK_THEME = Theme(
    bg=(0, 0, 0),
    surface=(6, 6, 8),  # #060608 — 1dp header / nav
    surface_alt=(14, 14, 18),  # #0E0E12 — row hover / selected
    playing=(210, 155, 75),
    danger=(210, 85, 85),
    ok=(80, 185, 125),
    surface_elevated=(10, 10, 14),  # #0A0A0E — 2dp panels / modals
    surface_content=(0, 0, 0),  # true-black main content (OLED power)
    backdrop_alpha=128,  # ~50% dim behind overlays
    hairline_alpha=24,  # ~9% accent hairline (bumped for darker surfaces)
    elevated_top_highlight=True,
)


def theme_oled_black() -> Theme:
    return OLED_BLACK_THEME


def theme_for_mode(mode: str) -> Theme:
    if mode == THEME_MODE_OLED_BLACK:
        return theme_oled_black()
    if mode == THEME_MODE_STANDARD:
        return STANDARD_THEME
    return SOFT_THEME


@dataclass(frozen=True)
class ThemePreferences:
    theme_mode: str
    accent_rgb: tuple[int, int, int]
    accent_style: str


@dataclass(frozen=True)
class SavedAccentColor:
    color_id: str
    name: str
    rgb: tuple[int, int, int]


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    red, green, blue = rgb
    return f"#{red:02x}{green:02x}{blue:02x}"


def clamp_rgb_channel(value: int) -> int:
    return max(0, min(255, int(value)))


def clamp_rgb(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    red, green, blue = rgb
    return (clamp_rgb_channel(red), clamp_rgb_channel(green), clamp_rgb_channel(blue))


def new_custom_color_id() -> str:
    return secrets.token_hex(4)


def default_custom_color_name(rgb: tuple[int, int, int]) -> str:
    return rgb_to_hex(clamp_rgb(rgb))


def _parse_saved_accent_color(raw: object) -> SavedAccentColor | None:
    if not isinstance(raw, dict):
        return None
    color_id = raw.get("id")
    if not isinstance(color_id, str) or not color_id.strip():
        return None
    parsed_rgb = _parse_accent_rgb(raw.get("rgb"))
    if parsed_rgb is None:
        return None
    rgb = clamp_rgb(parsed_rgb)
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        name = default_custom_color_name(rgb)
    return SavedAccentColor(color_id=color_id.strip(), name=name.strip(), rgb=rgb)


def parse_custom_accent_colors(raw: object) -> list[SavedAccentColor]:
    if not isinstance(raw, list):
        return []
    colors: list[SavedAccentColor] = []
    seen_ids: set[str] = set()
    for item in raw:
        parsed = _parse_saved_accent_color(item)
        if parsed is None or parsed.color_id in seen_ids:
            continue
        seen_ids.add(parsed.color_id)
        colors.append(parsed)
        if len(colors) >= MAX_CUSTOM_ACCENT_COLORS:
            break
    return colors


def load_custom_accent_colors() -> list[SavedAccentColor]:
    if not UI_STATE_FILE.exists():
        return []
    try:
        data = json.loads(UI_STATE_FILE.read_text())
        return parse_custom_accent_colors(data.get("custom_accent_colors"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return []


def serialize_custom_accent_colors(colors: list[SavedAccentColor]) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for color in colors[:MAX_CUSTOM_ACCENT_COLORS]:
        payload.append(
            {
                "id": color.color_id,
                "name": color.name,
                "rgb": list(color.rgb),
            }
        )
    return payload


def find_custom_accent_color(colors: list[SavedAccentColor], color_id: str) -> SavedAccentColor | None:
    for color in colors:
        if color.color_id == color_id:
            return color
    return None


def find_custom_accent_by_rgb(colors: list[SavedAccentColor], rgb: tuple[int, int, int]) -> SavedAccentColor | None:
    target = clamp_rgb(rgb)
    for color in colors:
        if color.rgb == target:
            return color
    return None


def derive_muted_from_accent(accent: tuple[int, int, int]) -> tuple[int, int, int]:
    """Tint secondary labels from the active accent (full-accent style)."""
    red, green, blue = accent
    return (
        max(0, min(255, int(red * 0.75))),
        max(0, min(255, int(green * 0.65))),
        max(0, min(255, int(blue * 0.78))),
    )


def minimal_text_for_mode(mode: str) -> tuple[int, int, int]:
    if mode == THEME_MODE_OLED_BLACK:
        return MINIMAL_TEXT_OLED
    if mode == THEME_MODE_SOFT:
        return INSTRUMENT.text
    return MINIMAL_TEXT_STANDARD


def minimal_muted_for_mode(mode: str) -> tuple[int, int, int]:
    if mode == THEME_MODE_OLED_BLACK:
        return MINIMAL_MUTED_OLED
    if mode == THEME_MODE_SOFT:
        return INSTRUMENT.label
    return MINIMAL_MUTED_STANDARD


#: The soft skin's neutral inks by role, under Minimal accent (the reference
#: look). Under Monochrome each role takes the accent-tinted text or muted
#: colour, as the flat skin's text does.
_SOFT_MONO_ROLE = {"icon": "text", "pill_text": "text", "chip_text": "muted", "font_line": "muted"}


def soft_tone(role: str) -> tuple[int, int, int]:
    """A soft-skin ink (`icon`, `pill_text`, `chip_text`, `font_line`) for the
    active accent style."""
    if ACCENT_STYLE == ACCENT_STYLE_MINIMAL:
        return getattr(INSTRUMENT, role)
    return TEXT if _SOFT_MONO_ROLE[role] == "text" else MUTED


def apply_theme_preferences(prefs: ThemePreferences) -> None:
    """Apply accent/text/muted globals from saved or draft preferences."""
    global ACCENT, TEXT, MUTED, ACCENT_STYLE

    ACCENT = prefs.accent_rgb
    ACCENT_STYLE = prefs.accent_style
    if prefs.accent_style == ACCENT_STYLE_MINIMAL:
        TEXT = minimal_text_for_mode(prefs.theme_mode)
        MUTED = minimal_muted_for_mode(prefs.theme_mode)
    else:
        TEXT = prefs.accent_rgb
        MUTED = derive_muted_from_accent(prefs.accent_rgb)


def _parse_accent_rgb(raw: object) -> tuple[int, int, int] | None:
    if not isinstance(raw, list) or len(raw) != 3:
        return None
    try:
        return (int(raw[0]), int(raw[1]), int(raw[2]))
    except (TypeError, ValueError):
        return None


def load_theme_preferences(*, default_mode: str = DEFAULT_THEME_MODE) -> ThemePreferences:
    mode = load_theme_mode_from_prefs(default=default_mode)
    accent = DEFAULT_ACCENT_RGB
    style = DEFAULT_ACCENT_STYLE
    if UI_STATE_FILE.exists():
        try:
            data = json.loads(UI_STATE_FILE.read_text())
            parsed = _parse_accent_rgb(data.get("accent_rgb"))
            if parsed is not None:
                accent = parsed
            raw_style = data.get("accent_style")
            normalized = normalize_accent_style(raw_style)
            if normalized is not None:
                style = normalized
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    return ThemePreferences(theme_mode=mode, accent_rgb=accent, accent_style=style)


def reload_theme_from_prefs(*, default_mode: str = DEFAULT_THEME_MODE) -> ThemePreferences:
    prefs = load_theme_preferences(default_mode=default_mode)
    apply_theme_preferences(prefs)
    return prefs


def load_theme_mode_from_prefs(*, default: str = DEFAULT_THEME_MODE) -> str:
    if UI_STATE_FILE.exists():
        try:
            data = json.loads(UI_STATE_FILE.read_text())
            mode = data.get("theme_mode", default)
            if mode in THEME_MODES:
                return str(mode)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    return default
