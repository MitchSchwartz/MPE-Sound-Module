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
    - "mixer:<engine>:<channel>": a fader's track on the Rack or Patch screen
    - "settings:<attr>": a row of the settings panel, on screen
    - "menu:<label>": a row of the long-press menu
    """
    from patch_browser.geometry import Rect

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
        from patch_browser.touch_ui_constants import SETTINGS_PANEL_HEADER_H

        local = rect_of(browser, name[9:])
        top = browser.settings_panel_rect.y + SETTINGS_PANEL_HEADER_H
        y = local.y + top - int(browser._settings_content_scroll.scroll_pixels)
        if local.w <= 0 or y < top or y + local.h > browser.settings_panel_rect.bottom:
            raise LookupError(f"{name!r} is not on screen in the settings panel")
        return Rect(local.x + browser._settings_panel_x(), y, local.w, local.h)
    if name.startswith("mixer:"):
        _, engine, channel = name.split(":")
        for ch in list(getattr(browser, "rack_channels", [])) + list(browser.mixer_channels):
            if ch.channel_id == channel and (getattr(ch, "engine", None) in (engine, None)):
                return ch.track_rect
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

def draw_markup(surface, browser, marks, accent) -> None:
    """Markup anchored to named elements: ("ring", name) draws a highlight ring
    round the element; ("dot", n, name) a numbered dot at its top-left corner.
    No text but the dot's number."""
    import pygame

    for mark in marks:
        if mark[0] == "ring":
            r = rect_of(browser, mark[1])
            box = pygame.Rect(r.x - 4, r.y - 4, r.w + 8, r.h + 8)
            pygame.draw.rect(surface, accent, box, width=3, border_radius=10)
        elif mark[0] == "dot":
            n, r = mark[1], rect_of(browser, mark[2])
            centre = (r.x + 2, r.y + 2)
            pygame.draw.circle(surface, accent, centre, 12)
            font = browser.font_xs
            label = font.render(str(n), True, (255, 255, 255))
            surface.blit(label, (centre[0] - label.get_width() // 2, centre[1] - label.get_height() // 2))
        else:
            raise ValueError(f"unknown mark {mark[0]!r}")
