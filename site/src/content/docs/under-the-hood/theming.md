---
title: How theming works
description: How the screen's colours are chosen, where each one comes from, and what to change to add a theme or an accent preset.
type: explanation
sidebar:
  order: 4
---

The player's side of theming is in [System settings](/reference/system-settings/#theme): pick a base theme, an accent style and an accent colour. This page is for changing the engine behind it. Everything lives in two files, `patch_browser/ui_theme.py` (the colours) and `patch_browser/soft_skin.py` (how the Soft theme draws), and every shape is drawn in code. The one exception is the logo, which is a small image coloured in code (`patch_browser/brand_logo.py`).

## Three settings, one file

The choices are saved in `~/.patch_browser_ui.json` on the Pi as `theme_mode`, `accent_style` and `accent_rgb`. [Files the module keeps](/reference/state-files/) shows the file. A missing or unreadable value falls back to the default: Soft, Monochrome, and blueberry `#646ecb`.

| Setting | Stored as | What it changes |
|---|---|---|
| Base theme | `soft`, `standard` (Flat) or `oled_black` (Black) | The surfaces: background, cards, panels, and whether shapes are flat or moulded |
| Accent style | `monochrome` or `minimal` | Whether text takes the accent colour or stays white and grey |
| Accent colour | Three numbers, 0 to 255 | The accent everything else is worked out from |

## Base themes

Each base theme is a `Theme` in `ui_theme.py`: `SOFT_THEME`, `STANDARD_THEME` and `OLED_BLACK_THEME`. A `Theme` holds the surface colours (`bg`, `surface`, `surface_alt`), three status colours (`playing`, `danger`, `ok`) and a `skin`.

The skin decides how shapes are drawn. Flat and Black use `"flat"`: plain filled rectangles. Soft uses `"soft"`, and every drawing call that checks `theme.soft` hands the shape to `soft_skin.py` instead.

Black adds a few extras the others leave empty. Its main area is true black, which saves power on an OLED panel. Panels sit one step lighter, overlays dim what's behind them by about half, and a faint accent hairline edges the raised surfaces.

## The Soft look

Soft draws matte surfaces that look moulded. A raised shape (a card, a button, a fader cap) gets two soft shadows: a light one up and to the left and a dark one down and to the right. A recessed shape (a fader slot, a value well) gets the same pair on the inside. Its colours are the `INSTRUMENT` palette in `ui_theme.py`.

A soft shadow is a blur, and a blur is too slow to run every frame on the Pi. So each shadow is drawn once for its size, corner radius and style, and kept in a cache with a size limit in bytes. Shadows don't include any colour from the accent, so changing the accent never rebuilds one. The coloured parts (fills, cap glows, fader gradients) live in a second, smaller cache. Dragging the colour sliders churns that one and leaves the shadows alone. A steady frame builds nothing; it only copies cached pieces onto the screen.

Big shapes keep only the shadow ring round their edge and draw their face with a single fill, so no see-through copy ever covers a whole card.

## From one accent to many colours

The player picks one colour. The engine works out the rest.

- **Text.** Under Monochrome, titles use the accent and secondary text uses a darker version of it. Under Minimal, text stays white and grey, and only the controls carry the accent.
- **Tones for the Soft controls.** `accent_tones()` mixes the accent toward white for the fader cap's lit line and the value readouts, and toward black for the foot of a fader's fill.
- **A shade for each Rack slot.** The three slots each wear their own shade, so the cards read as a set. The middle slot takes the accent itself. The outer two turn 25° round the colour wheel either side of it, at the same lightness and strength. This is worked in OKLCH, a colour space where a hue turn keeps the colour as strong as it was; mixing toward white would grey it out. A white, grey or black accent has no hue to turn, so its outer slots step lighter and darker instead.
- **Status colours.** Success messages and the loaded-patch dot use the accent in every style. Warnings and destructive buttons stay red. The CPU meter keeps its own green, yellow and red, so a high reading always looks like one.

## Changing it live

The Theme popup previews as you choose. Each change is applied straight away without being saved. **Done** saves it to the file, and **Cancel** puts back what was saved when the popup opened. Changing the base theme also clears the drawing caches, because the shapes themselves change.

The start-up, shut-down and calibration screens are separate programs. Each one reads the same file when it starts, so they match the theme you chose. The logo on them, and the one in **Settings → Software**, take your accent colour too.

## Adding to it

- **An accent preset:** add a name and colour to `ACCENT_PRESETS` in `ui_theme.py`. It appears in **Choose color…** next to Blueberry, Purple and the rest.
- **A base theme:** add a `Theme`, a name for it in `THEME_MODES`, a case in `theme_for_mode()`, and the Minimal text colours for it. Then add it to the Theme popup's list of base themes in `patch_browser/touch_browser_draw.py`. Pick `skin="flat"` unless you're also giving it a palette for the Soft drawing code.
- **Changing Soft's look:** edit the `INSTRUMENT` palette for colours, or the shadow styles in `soft_skin.py` for depth. A change to the shadows changes the cache keys, so nothing stale is drawn.

The tests are `tests/test_ui_theme.py`, `tests/test_soft_skin.py`, `tests/test_soft_header.py` and `tests/test_soft_card_room.py`. To see a change without a Pi, the docs screenshot tool in `tools/docs-capture/` draws the real screen on your computer.
