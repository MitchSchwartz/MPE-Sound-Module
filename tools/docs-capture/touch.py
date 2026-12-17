"""Touch scripts, element lookup, and the touch marker.

A script is a list of steps. Targets are names of UI elements, looked up in
the browser's own layout at the moment the step runs (see `rect_of`), never
pixel coordinates:

    ("tap", "rack_cards.surge.patch_rect")   finger down, lifted 0.1 s later
    ("press", "nav:Acid Reese")               finger down, left down
    ("hold", 0.8)                              keep it down; the marker's ring fills
    ("release",)                               lift it
    ("drag", "from", "to", 0.6)               down at one element, slide, lift at the other
    ("slide", "to", 0.6)                       slide the finger that is down
    ("wait", 1.0)                              nothing for a while
    ("reveal", "settings:<row>")               drag the settings panel until the row shows
    ("call", fn)                               fn(browser), for a state a touch cannot reach

A target can also be ("name", dx, dy): a point at a fraction of the element's
size from its centre, e.g. ("mixer:surge:patch_mod", 0, -0.4).
"""

from __future__ import annotations

import math

import harness as H

TAP_DOWN_S = 0.12

# --- finding elements ------------------------------------------------------------


def rect_of(browser, name: str):
    """The on-screen rectangle of a named element.

    - a dotted attribute path on the browser: "vol_chip_rect",
      "rack_cards.surge.patch_rect" (dict keys and attributes alike); a part
      ending in "()" is a method the UI uses for its own hit test
    - "nav:<label>": the left list's row with that label
    - "mixer:<engine>:<channel>": a fader's track on the Rack or Patch screen;
      add ":column" for the whole fader (track, value and name)
    - "settings:<attr>": a row of the settings panel, on screen
    - "panel:<attr>": a fixed part of the settings panel (close, back, Power…)
    - "menu:<label>": a row of the long-press menu
    - "routing:<controller>:<Surge|A|B|Layer>": a control in the MIDI routing sheet
    - "fx:<effect>" / "fxlevel:<effect>": an effect's row or its level slider
    - "choice:<attr>:<value>": the row for a value in a picker's (rect, value) list
    - "scene:<name>": a tile on the Scenes screen ("scene:+" is + Save current
      as scene); "scenes:done" is its ✓
    - "key:<label>": a key of the on-screen keyboard that is up ("key:space",
      "key:backspace")
    - "chip:<instrument>": a chip in the instrument filter pane ("chip:__all__" is All)
    - "az:<letter>": a letter on the A to Z list's rail
    - "swatch:<id>": a colour in the theme's colour list ("swatch:preset:1",
      "swatch:custom_new")
    - "wifi:<network>": a network's row in the Wi‑Fi list
    """
    from patch_browser.geometry import Rect

    if name.startswith("scene:"):
        from patch_browser.rack_home import scene_tile_rect

        want = name[6:]
        viewport = browser._scenes_viewport()
        scroll = browser._scenes_scroll.scroll_pixels
        for index, (_kind, scene) in enumerate(browser._scene_tiles()):
            if (scene is None and want == "+") or (scene is not None and scene.name == want):
                return scene_tile_rect(index, viewport, scroll)
        raise LookupError(f"no scene tile {want!r}")
    if name == "scenes:done":
        from patch_browser.rack_home import scenes_done_rect

        return scenes_done_rect(browser.width)
    if name.startswith("key:"):
        label = {"space": " ", "backspace": "backspace"}.get(name[4:], name[4:])
        keyboard = (getattr(browser, "_wifi_keyboard", None)
                    if browser.screen_state.name == "WIFI_MODAL" else None) or browser._name_entry_keyboard
        if label == " ":
            return keyboard.space_rect
        if label == "backspace":
            return keyboard.backspace_rect
        for rect, key in keyboard.keys:
            if key == label:
                return rect
        raise LookupError(f"no key {label!r} on the keyboard")
    if name.startswith("chip:"):
        for tag_id, rect in browser.browse_filter_tag_rects:
            if tag_id == name[5:]:
                return rect
        raise LookupError(f"no chip {name[5:]!r} (it has {[t for t, _r in browser.browse_filter_tag_rects]})")
    if name.startswith("az:"):
        for letter, rect in browser.az_rail_letter_rects:
            if letter == name[3:]:
                return rect
        raise LookupError(f"no letter {name[3:]!r} on the A to Z rail")
    if name.startswith("swatch:"):
        viewport = browser._theme_colors_scroll.viewport
        scroll = int(browser._theme_colors_scroll.scroll_pixels)
        for r, _rgb, hit_id in browser._theme_color_swatch_rects_content:
            if hit_id == name[7:]:
                return Rect(viewport.x + r.x, viewport.y + r.y - scroll, r.w, r.h)
        raise LookupError(f"no swatch {name[7:]!r}")
    if name.startswith("wifi:"):
        scroll = int(browser._wifi_scroll.scroll_pixels)
        for r, network in browser._wifi_network_rows:
            if network.ssid == name[5:]:
                return Rect(r.x, r.y - scroll, r.w, r.h)
        raise LookupError(f"no network {name[5:]!r} in the Wi‑Fi list")

    if name.startswith("nav:"):
        label = name[4:]
        nav = browser.nav_list
        for index, y, h in nav.visible_rows():
            if _row_label(nav.items[index]) == label:
                return Rect(nav.rect.x, y, nav.rect.w, h)
        seen = [str(nav.items[i]) for i, _y, _h in nav.visible_rows()]
        raise LookupError(f"no row {label!r} on screen in the left list (it shows {seen})")
    if name.startswith("menu:"):
        sheet = browser._context_action_sheet
        scroll = int(sheet.scroll.scroll_pixels)
        for row in sheet.rows:
            if not row.is_section and row.label == name[5:]:
                r = row.content_rect
                return Rect(r.x + sheet.scroll_viewport.x, r.y + sheet.scroll_viewport.y - scroll, r.w, r.h)
        raise LookupError(f"no menu row {name[5:]!r} (it has {[r.label for r in sheet.rows]})")
    if name.startswith("settings:"):
        # The settings panel lays its rows out in its own scrolled coordinates.
        # Power… is fixed over the bottom of the scrolled rows. A row counts as
        # on screen when at least half of it shows; the part that shows is
        # returned, so a tap lands on what can be seen.
        from patch_browser.touch_ui_constants import SETTINGS_PANEL_FOOTER_H, SETTINGS_PANEL_HEADER_H

        local = rect_of(browser, name[9:])
        top = browser.settings_panel_rect.y + SETTINGS_PANEL_HEADER_H
        bottom = browser.settings_panel_rect.bottom - SETTINGS_PANEL_FOOTER_H
        y = local.y + top - int(browser._settings_content_scroll.scroll_pixels)
        shown_top, shown_bottom = max(y, top), min(y + local.h, bottom)
        if local.w <= 0 or shown_bottom - shown_top < local.h / 2:
            raise LookupError(f"{name!r} is not on screen in the settings panel")
        return Rect(local.x + browser._settings_panel_x(), shown_top, local.w, shown_bottom - shown_top)
    if name.startswith("panel:"):
        # The settings panel's fixed parts (close, back, Power…), in its own coordinates.
        return browser._panel_local_to_screen(rect_of(browser, name[6:]))
    if name.startswith("routing:"):
        # "routing:<controller name>:<Surge|A|B|Layer>", in the MIDI routing sheet.
        from patch_browser import midi_routing

        device, part = name[8:].rsplit(":", 1)
        keys = {row["key"] for row in browser._midi_routing_rows
                if midi_routing.device_display_name(row["key"]).startswith(device)
                or str(row.get("name", "")).startswith(device)}
        if part == "Layer":
            found = [r for k, r in browser._midi_routing_layer_rects if k in keys]
        else:
            target = {"Surge": midi_routing.TARGET_SURGE, "A": midi_routing.TARGET_SAMPLER_A,
                      "B": midi_routing.TARGET_SAMPLER_B}[part]
            found = [r for k, t, r in browser._midi_routing_segment_rects if k in keys and t == target]
        if len(found) != 1:
            raise LookupError(f"{name!r} matches {len(found)} controls in the routing sheet")
        return found[0]
    if name.startswith(("fx:", "fxlevel:")):
        # An effect's row (its box and name) or its level slider, in the Effects sheet.
        kind, label = name.split(":", 1)
        model = browser.fx_model
        for level, _track, effect_id in browser._fx_effect_level_layout():
            if model.effect_label(effect_id) == label:
                if kind == "fxlevel":
                    return level
                return next(r for r, eid in browser._fx_effect_modal_layout()[1] if eid == effect_id)
        raise LookupError(f"no effect {label!r} in the Effects sheet")
    if name.startswith("choice:"):
        # "choice:<attr>:<value>": the row for `value` in a picker's [(rect, value)] list.
        _, attr, value = name.split(":", 2)
        for rect, option in getattr(browser, attr):
            if str(option) == value:
                return rect
        raise LookupError(f"no {value!r} in {attr}")
    if name.startswith("mixer:"):
        _, engine, channel, *part = name.split(":")
        for ch in list(getattr(browser, "rack_channels", [])) + list(browser.mixer_channels):
            if ch.channel_id == channel and (getattr(ch, "engine", None) in (engine, None)):
                return ch.column_rect if part == ["column"] else ch.track_rect
        raise LookupError(f"no fader {channel!r} for {engine!r} on screen")
    obj = browser
    for part in name.split("."):
        if part.endswith("()"):
            obj = getattr(obj, part[:-2])()
        elif isinstance(obj, dict):
            obj = obj[part]
        elif isinstance(obj, (list, tuple)) and part.isdigit():
            obj = obj[int(part)]
        else:
            obj = getattr(obj, part)
    if obj is None or not hasattr(obj, "w"):
        raise LookupError(f"{name!r} is not a rectangle on screen")
    return obj


def _row_label(item) -> str:
    """A list row as it reads: no folder marker, no hidden-name "!"."""
    return str(item).strip().removesuffix(">").strip().lstrip("!")


def point_of(browser, target) -> tuple[int, int]:
    if isinstance(target, tuple) and len(target) == 2 and all(isinstance(v, (int, float)) for v in target):
        raise TypeError("targets are element names, not pixel coordinates")
    dx = dy = 0.0
    if isinstance(target, tuple):
        target, dx, dy = target
    r = rect_of(browser, target)
    return (int(r.x + r.w / 2 + dx * r.w), int(r.y + r.h / 2 + dy * r.h))


# --- running a script -------------------------------------------------------------


def _frames(seconds: float) -> int:
    return max(1, round(seconds * H.FPS))


def events(browser, finger: "H.Finger", clock: "H.Clock", steps):
    """Yields each frame's pygame events; keeps `finger` current for the marker."""
    import pygame

    def down(pos):
        finger.down, finger.pos, finger.down_at = True, pos, clock.t
        finger.trail = [pos]
        return [pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1})]

    def move(pos):
        last = finger.pos or pos
        finger.pos = pos
        finger.trail = (finger.trail + [pos])[-10:]
        return [pygame.event.Event(pygame.MOUSEMOTION, {
            "pos": pos, "rel": (pos[0] - last[0], pos[1] - last[1]), "buttons": (1, 0, 0)})]

    def up(tap: bool):
        pos = finger.pos
        finger.down, finger.hold_s, finger.trail = False, 0.0, []
        if tap:
            finger.taps.append((pos, clock.t))
        return [pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": pos, "button": 1})]

    def slide(to, seconds):
        start = finger.pos
        n = _frames(seconds)
        for i in range(1, n + 1):
            t = i / n
            e = 0.5 - 0.5 * math.cos(math.pi * t)  # ease in and out, like a hand
            yield move((round(start[0] + (to[0] - start[0]) * e), round(start[1] + (to[1] - start[1]) * e)))

    for step in steps:
        kind, args = step[0], step[1:]
        if kind == "wait":
            for _ in range(_frames(args[0])):
                yield []
        elif kind == "tap":
            yield down(point_of(browser, args[0]))
            for _ in range(_frames(TAP_DOWN_S) - 1):
                yield []
            yield up(tap=True)
        elif kind == "press":
            yield down(point_of(browser, args[0]))
        elif kind == "hold":
            finger.hold_s = args[0]
            for _ in range(_frames(args[0])):
                yield []
        elif kind == "release":
            yield up(tap=False)
        elif kind == "slide":
            yield from slide(point_of(browser, args[0]), args[1])
        elif kind == "drag":
            yield down(point_of(browser, args[0]))
            yield []
            yield from slide(point_of(browser, args[1]), args[2])
            yield []
            yield up(tap=False)
        elif kind == "reveal":
            # Scroll the settings panel with a slow finger drag until the row
            # is on screen: a drag that stops before it lifts does not fling.
            for _ in range(8):
                try:
                    rect_of(browser, args[0])
                    break
                except LookupError:
                    pass
                panel = browser.settings_panel_rect
                local = rect_of(browser, args[0].removeprefix("settings:"))
                scroll = browser._settings_content_scroll.scroll_pixels
                want = local.y - (panel.h - local.h) / 3
                delta = max(-160, min(160, want - scroll))
                x, y = panel.x + panel.w // 2, panel.y + panel.h // 2 + 60
                finger.down, finger.pos, finger.down_at, finger.trail = True, (x, y), clock.t, [(x, y)]
                yield [pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (x, y), "button": 1})]
                yield from slide((x, int(y - delta)), 0.4)
                for _ in range(_frames(0.25)):
                    yield []
                yield up(tap=False)
                for _ in range(_frames(0.3)):
                    yield []
            else:
                raise LookupError(f"could not scroll {args[0]!r} into view")
        elif kind == "call":
            args[0](browser)
            yield []
        else:
            raise ValueError(f"unknown step {kind!r}")


# --- the marker -------------------------------------------------------------------

MARK_R = 22
RIPPLE_S = 0.4


def draw_marker(surface, finger: "H.Finger", now: float) -> None:
    """The finger, drawn on a saved frame (never in the app): a soft disc while
    it is down, a trail while it moves, a ring that fills during a long-press,
    and a short ripple where a tap lifted."""
    import pygame

    overlay = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
    white = (255, 255, 255)
    for pos, lifted in finger.taps:
        age = now - lifted
        if 0 <= age < RIPPLE_S:
            k = age / RIPPLE_S
            r = int(MARK_R + 22 * k)
            pygame.draw.circle(overlay, (*white, int(150 * (1 - k))), pos, r, width=3)
    if finger.down and finger.pos:
        trail = finger.trail
        for i in range(1, len(trail)):
            a = int(90 * i / len(trail))
            pygame.draw.line(overlay, (*white, a), trail[i - 1], trail[i], width=max(2, int(14 * i / len(trail))))
        pygame.draw.circle(overlay, (*white, 80), finger.pos, MARK_R)
        pygame.draw.circle(overlay, (*white, 170), finger.pos, MARK_R, width=2)
        if finger.hold_s > 0:
            from patch_browser.touch_ui_constants import LONG_PRESS_S

            k = min(1.0, (now - finger.down_at) / LONG_PRESS_S)
            rect = pygame.Rect(0, 0, 2 * (MARK_R + 7), 2 * (MARK_R + 7))
            rect.center = finger.pos
            if k > 0:
                pygame.draw.arc(overlay, (*white, 230), rect, math.pi / 2 - 2 * math.pi * k, math.pi / 2, width=4)
    surface.blit(overlay, (0, 0))


# --- markup on stills -------------------------------------------------------------
#
# Two marks, both anchored to named elements and never carrying sentences:
#
#   ("outline", name)     a thin white outline round the element
#   ("label", n, name)    the outline, plus a small label reading n, beside it
#
# Labels never sit on a marked element. `place_labels` puts them all in one row
# (or column) on a common side when one fits, else each where it fits.

OUTLINE_INSET = 3      # px the outline stands off the element
OUTLINE_W = 2
LABEL_GAP = 5          # px between an outline and its label
LABEL_SPACING = 6      # px kept between two labels
WHITE = (255, 255, 255)


def _outline_rect(r):
    import pygame

    return pygame.Rect(r.x - OUTLINE_INSET, r.y - OUTLINE_INSET, r.w + 2 * OUTLINE_INSET, r.h + 2 * OUTLINE_INSET)


def _spread(spans, lo, hi):
    """Start positions for (centre, size) spans along one axis: each centred on
    its anchor, pushed apart so none overlap, then kept inside lo..hi.
    None when they cannot all fit."""
    order = sorted(range(len(spans)), key=lambda i: spans[i][0])
    total = sum(size for _c, size in spans) + LABEL_SPACING * (len(spans) - 1)
    if total > hi - lo:
        return None
    pos = [0] * len(spans)
    edge = lo
    for i in order:  # left to right: push right
        centre, size = spans[i]
        pos[i] = max(edge, round(centre - size / 2))
        edge = pos[i] + size + LABEL_SPACING
    edge = hi
    for i in reversed(order):  # right to left: pull back inside
        size = spans[i][1]
        pos[i] = min(pos[i], edge - size)
        edge = pos[i] - LABEL_SPACING
    return pos


def _side_rects(side, sizes, targets, bounds):
    """Every label on one side of its element, in a common row (above, below)
    or column (left, right). None when they do not fit inside `bounds`."""
    import pygame

    if side in ("below", "above"):
        if side == "below":
            y = max(t.bottom for t in targets) + LABEL_GAP
        else:
            y = min(t.top for t in targets) - LABEL_GAP - max(h for _w, h in sizes)
        xs = _spread([(t.centerx, w) for t, (w, _h) in zip(targets, sizes)], bounds.left, bounds.right)
        if xs is None:
            return None
        return [pygame.Rect(x, y, w, h) for x, (w, h) in zip(xs, sizes)]
    if side == "right":
        x = max(t.right for t in targets) + LABEL_GAP
    else:
        x = min(t.left for t in targets) - LABEL_GAP - max(w for w, _h in sizes)
    ys = _spread([(t.centery, h) for t, (_w, h) in zip(targets, sizes)], bounds.top, bounds.bottom)
    if ys is None:
        return None
    return [pygame.Rect(x, y, w, h) for y, (w, h) in zip(ys, sizes)]


def _clear(rect, bounds, avoid, placed) -> bool:
    if not bounds.contains(rect):
        return False
    if any(rect.colliderect(a) for a in avoid):
        return False
    return not any(rect.inflate(LABEL_SPACING, LABEL_SPACING).colliderect(p) for p in placed)


def place_labels(sizes, targets, bounds, avoid=()):
    """Where each label goes: a pygame.Rect per (w, h) in `sizes`, beside the
    matching target rect.

    First choice is one shared side for every label (below, above, right,
    left), so a row of callouts reads as a row. A side is used only if every
    label stays inside `bounds` and off every target and `avoid` rect. Failing
    that, each label takes the first side that is clear of the others."""
    blocked = list(targets) + list(avoid)
    for side in ("below", "above", "right", "left"):
        rects = _side_rects(side, sizes, targets, bounds)
        if rects is None:
            continue
        placed = []
        for r in rects:
            if not _clear(r, bounds, blocked, placed):
                break
            placed.append(r)
        else:
            return rects
    placed = []
    for size, target in zip(sizes, targets):
        for side in ("below", "above", "right", "left"):
            r = _side_rects(side, [size], [target], bounds)
            if r and _clear(r[0], bounds, blocked, placed):
                placed.append(r[0])
                break
        else:
            raise LookupError(f"no room for a label beside {target}")
    return placed


def layout_markup(browser, marks, bounds):
    """(outline rects, [(label text, label rect)]) for `marks`, labels placed
    inside `bounds` by `place_labels`."""
    outlines, labels = [], []
    for mark in marks:
        if mark[0] == "outline":
            outlines.append(_outline_rect(rect_of(browser, mark[1])))
        elif mark[0] == "label":
            target = _outline_rect(rect_of(browser, mark[2]))
            outlines.append(target)
            labels.append((str(mark[1]), target))
        else:
            raise ValueError(f"unknown mark {mark[0]!r}")
    if not labels:
        return outlines, []
    font = browser.font_xs
    sizes = []
    for text, _t in labels:
        w, h = font.size(text)
        sizes.append((max(h + 2, w + 10), h + 2))
    rects = place_labels(sizes, [t for _x, t in labels], bounds, avoid=outlines)
    return outlines, [(text, rect) for (text, _t), rect in zip(labels, rects)]


def draw_markup(surface, browser, layout) -> None:
    """Draws a `layout_markup` result: white outlines, then each label as white
    text in a small white-bordered box on a dark fill."""
    import pygame

    outlines, labels = layout
    for box in outlines:
        pygame.draw.rect(surface, WHITE, box, width=OUTLINE_W, border_radius=8)
    for text, rect in labels:
        glyphs = browser.font_xs.render(text, True, WHITE)
        fill = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(fill, (0, 0, 0, 170), fill.get_rect(), border_radius=4)
        surface.blit(fill, rect.topleft)
        pygame.draw.rect(surface, WHITE, rect, width=1, border_radius=4)
        surface.blit(glyphs, (rect.centerx - glyphs.get_width() // 2, rect.centery - glyphs.get_height() // 2))
