"""Settings cards wrap their own text: nothing runs past a card.

Draws every settings view (and a deliberately long label and subtitle on each
row kind), records every text blit, and checks each one against the card it was
drawn in: not past the card's inner right edge, not under a chevron or a
switch, not below the card's bottom. A row added without wrapping its text
(the USB install row was the latest) fails here.

Text widths are the fake font's (8 px a character), so a long string needs no
real font to overflow.
"""

from __future__ import annotations

import re
import sys
from dataclasses import replace
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.geometry import Rect  # noqa: E402
from tests.test_update_ui import (  # noqa: E402
    INSTALLED_BUILD,
    NEW_BUILD,
    _Files,
    _offer,
    _status,
)

CARD_RADIUS = 10
CARD_MARGIN = 16  # the card's own padding: text stops this far from its right edge
HEADER_MARGIN = 4

LONG_LABEL = (
    "A deliberately long settings label that has to wrap inside its card and never run off, "
    "however many lines it takes, because nothing in a settings card is ever cut short"
)
LONG_SUBTITLE = (
    "A deliberately long subtitle that also has to wrap inside the card, "
    "with an unbroken-token-" + "x" * 90 + " in the middle of it"
)
LONG_VERSION = "2026.12.21-release-candidate-with-a-very-long-version-string"
LONG_SUMMARY = "Own build for the demo unit, with a summary long enough to need several lines in the card."


def _box(rect):
    return rect.x, rect.y, rect.x + rect.w, rect.y + rect.h


def _contains(rect, x, y) -> bool:
    left, top, right, bottom = _box(rect)
    return left <= x < right and top <= y < bottom


class _Sweep(_Files):
    """Draws a view and checks every text blit against its card."""

    def setUp(self):
        super().setUp()
        self.pg = sys.modules["pygame"]
        self.blits: list[str] = []  # every text drawn in the settings panel, one entry per line drawn

    # -- recording ----------------------------------------------------------

    def record(self, b, draw):
        """Run *draw*; return (text blits, card rects, chevron rects, switch rects)."""
        texts, chevrons, switches = [], [], []

        def tag(font):
            real = font.render

            def render(text, *args, **kwargs):
                surf = real(text, *args, **kwargs)
                surf.drawn_text = text
                return surf

            patcher = mock.patch.object(font, "render", side_effect=render)
            patcher.start()
            self.addCleanup(patcher.stop)

        for font in (b.font_xs, b.font_sm, b.font_md, b.font_lg):
            tag(font)

        def chevron(surface, rect, *args, **kwargs):
            chevrons.append(rect)

        def switch(surface, rect, **kwargs):
            switches.append(rect)

        self.pg.draw.rect.reset_mock()
        b.screen.blit.reset_mock()
        with mock.patch("patch_browser.touch_browser_settings.draw_chevron", side_effect=chevron), mock.patch(
            "patch_browser.touch_browser_normalization.draw_toggle_switch", side_effect=switch
        ):
            draw()
        cards = [
            call.args[2]
            for call in self.pg.draw.rect.call_args_list
            if call.kwargs.get("border_radius") == CARD_RADIUS and len(call.args) > 2
        ]
        for call in b.screen.blit.call_args_list:
            surf, pos = call.args[0], call.args[1]
            text = getattr(surf, "drawn_text", None)
            if text is None:
                continue
            x, y = (pos[0], pos[1]) if isinstance(pos, tuple) else (pos.x, pos.y)
            texts.append((text, Rect(x, y, surf.get_width(), surf.get_height())))
        return texts, cards, chevrons, switches

    def check(self, b, view, draw, *, headers=(), scroll_only=True, expect=()):
        """Fail if any text of *draw* leaves its card. *headers*: screen rects of section headers."""
        texts, cards, chevrons, switches = self.record(b, draw)
        panel = b._settings_panel_screen_rect()
        in_panel = [(t, r) for t, r in texts if r.x >= panel.x]
        self.assertTrue(in_panel, f"{view}: nothing drawn in the settings panel")
        self.blits.extend(text for text, _ in in_panel)
        cards = [c for c in cards if c.x >= panel.x]
        scroll = b._settings_scroll_viewport_screen()
        problems = []
        for text, r in in_panel:
            if r.right > panel.right:
                problems.append(f"{text!r} runs past the panel ({r.right} > {panel.right})")
            if scroll_only and not _contains(scroll, r.x, r.y):
                continue  # the panel title, the footer, or a row scrolled out of sight
            card, margin = next(((c, CARD_MARGIN) for c in cards if _contains(c, r.x, r.y)), (None, 0))
            if card is None:
                card, margin = next(((h, HEADER_MARGIN) for h in headers if _contains(h, r.x, r.y)), (None, 0))
            if card is None:
                continue  # the panel title, a close mark: not in a settings card
            if r.right > card.right - margin:
                problems.append(f"{text!r} runs past its card's right edge ({r.right} > {card.right - margin})")
            if r.bottom > card.y + card.h:
                problems.append(f"{text!r} runs below its card ({r.bottom} > {card.y + card.h})")
            for other in chevrons + switches:
                if _contains(card, other.x, other.y) and r.right > other.x and r.y < other.y + other.h and r.bottom > other.y:
                    problems.append(f"{text!r} runs under a chevron or switch at x={other.x}")
        self.assertEqual(problems, [], f"{view}: text outside its card")
        drawn = "".join(text for text, _ in in_panel).replace(" ", "")
        self.assert_whole(view, drawn, expect)
        return drawn

    def assert_whole(self, view, drawn, expect):
        """Nothing is truncated: every string a row was given is drawn whole."""
        for wanted in expect:
            self.assertIn(wanted.replace(" ", ""), drawn, f"{view}: {wanted!r} was cut short")

    def settings_headers(self, b):
        return [b._panel_local_to_screen(rect, scrolled=True) for rect, _label, _exp in b._settings_section_headers]

    def sweep(self, b, view, *, expect=()):
        """Check the open settings view at every scroll position."""
        viewport_h = b._settings_scroll_viewport.h
        top = 0
        drawn = ""
        while True:
            b._settings_content_scroll._scroll_pixels = float(top)
            drawn += self.check(b, view, b._draw_settings_panel, headers=self.settings_headers(b))
            if top >= b._settings_content_height - viewport_h:
                break
            top += max(1, viewport_h // 2)
        self.assert_whole(view, drawn, expect)

    def open_view(self, b, view):
        b._open_settings_panel()
        b._settings_slide = 1.0
        b._settings_view = view
        self.refresh(software_open=view == "software")
        b._layout_settings_content()
        b._sync_settings_scroll_viewport()


class RealViews(_Sweep):
    """Every settings view the player can open."""

    def test_root(self):
        b = self.browser()
        self.open_view(b, "root")
        self.sweep(b, "root")

    def test_root_with_advanced_open(self):
        b = self.browser()
        b.surge_monitor.get_status_summary.return_value = {"status": "Running", "details": "ok", "can_restart": True}
        self.open_view(b, "root")
        b._settings_advanced_open = True
        b._layout_settings_content()
        b._sync_settings_scroll_viewport()
        self.assertGreater(b.cpu_meter_toggle_rect.h, 0)
        self.sweep(b, "root+advanced")

    def test_root_with_a_long_software_summary(self):
        self.put("status.json", _status())
        b = self.browser()
        self.open_view(b, "root")
        self.sweep(b, "root+update available")

    def test_audio(self):
        b = self.browser()
        self.open_view(b, "audio")
        self.sweep(b, "audio")

    def software(self, name, *, setup=None):
        if setup:
            setup()
        b = self.browser()
        self.open_view(b, "software")
        return b

    def test_software_current(self):
        self.put("status.json", _status("current"))
        b = self.software("current")
        self.sweep(b, "software, up to date")

    def test_software_not_an_image(self):
        self.cmdline.write_text("console=tty1 quiet")
        b = self.software("dev")
        self.sweep(b, "software, development checkout")

    def test_software_update_ready_with_a_long_summary_and_note(self):
        status = _status()
        status["available"]["summary"] = LONG_SUMMARY * 2
        status["available"]["version"] = LONG_VERSION
        self.put("status.json", status)
        b = self.software("ready")
        ctl = b._update_card_controller()
        ctl.ui = replace(ctl.ui, newer_note=(NEW_BUILD, f"Newer than {LONG_VERSION}, found just now"))
        b._layout_settings_content()
        b._sync_settings_scroll_viewport()
        self.assertGreater(b.software_check_rect.h, 0)
        self.sweep(b, "software, update ready")

    def test_software_usb_offer_with_a_long_version_and_key(self):
        self.put("status.json", _status("current"))
        self.put("settings.json", {"schema": 1, "beta": False, "allow_unsigned": True})
        offer = _offer("unchecked", version=LONG_VERSION)
        offer["summary"] = LONG_SUMMARY
        key = {"device": "sda1", "path": "/run/mpe/usb/sda1/MPE-Update/keys/mine.gpg",
               "fingerprint": "40D2B7F1A9C3E58B6D14F0A2C79E3B58A1D6F4C0", "uid": "Own Builds"}
        self.put("usb-update.json", {"schema": 1, "updated": 1, "offers": [offer], "keys": [key]}, where=self.run)
        b = self.software("usb")
        self.assertGreater(b.software_usb_rect.h, 0)
        self.assertGreater(b.software_key_rect.h, 0)
        self.sweep(b, "software, long USB offer", expect=[f"Install update from USB ({LONG_VERSION})", LONG_SUMMARY])

    def test_software_installing_with_cancel(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "restarting", "source": "online",
                                          "restart_at": 1007.2}, where=self.run)
        with mock.patch("patch_browser.update_status.time.time", return_value=1000.0):
            b = self.software("installing")
            self.assertGreater(b.software_cancel_rect.h, 0)
            self.sweep(b, "software, installing")
            self.assertBarInsideCard(b)

    def assertBarInsideCard(self, b):
        """The bar's track sits inside the Installing card, under its text, at the card's text width."""
        from patch_browser.progress_bar import PROGRESS_BAR_H

        card = b.software_check_rect
        self.assertGreater(card.h, 0)
        text_h = b._settings_row_height_for("info", "Installing", " ".join(b._software_lines["software_check_rect"][1]), card.w)
        self.assertGreaterEqual(card.h - text_h, PROGRESS_BAR_H, "the card has no room for the bar")

    def test_software_installing_determinate_has_room_for_the_bar(self):
        self.put("status.json", _status())
        self.put("update-progress.json", {"schema": 1, "state": "downloading", "source": "online",
                                          "chunk": 10, "of": 32}, where=self.run)
        b = self.software("downloading")
        self.sweep(b, "software, downloading")
        self.assertBarInsideCard(b)

    def refused(self, *, stick, source="usb", version=LONG_VERSION):
        """A code 11 refusal: the finish step, on the USB row (or the main button when online)."""
        self.put("status.json", _status("current"))
        self.put("pending.json", {"build": NEW_BUILD + 1, "to_slot": "b", "version": version})
        self.put("update-progress.json", {"schema": 1, "state": "failed", "source": source,
                                          "error": {"code": 11, "message": "x"}}, where=self.run)
        offers = [_offer(version=version)] if stick else []
        self.put("usb-update.json", {"schema": 1, "updated": 1, "offers": offers, "keys": []}, where=self.run)
        return self.software("finish")

    def test_software_finish_rows(self):
        for name, kw, rect, label in (
            ("stick attached", dict(stick=True), "software_usb_rect", "Remove the USB stick to finish"),
            ("stick removed", dict(stick=False), "software_usb_rect", "Finish update"),
            ("online refusal", dict(stick=True, source="online"), "software_check_rect",
             "Remove the USB stick to finish"),
        ):
            with self.subTest(name):
                b = self.refused(**kw)
                self.assertGreater(getattr(b, rect).h, 0)
                self.sweep(b, f"software, finish ({name})", expect=[label])

    def test_software_outcomes(self):
        self.put("status.json", _status("current"))
        self.put("pending.json", {"build": NEW_BUILD, "to_slot": "b"})
        b = self.software("interrupted")
        self.assertGreater(b.software_check_rect.h, 0)  # an interrupted install reads Finish on the main button
        self.sweep(b, "software, interrupted", expect=["Finish update"])
        (self.state / "pending.json").unlink()
        self.put("update-progress.json", {"schema": 1, "state": "failed", "source": "usb",
                                          "error": {"code": 9, "message": "x"}}, where=self.run)
        b = self.software("failed")
        self.assertGreater(b.software_outcome_rect.h, 0)
        self.sweep(b, "software, failed", expect=["Install failed (code 9)"])
        (self.run / "update-progress.json").unlink()
        self.put("last-result.json", {"result": "rolled_back", "build": NEW_BUILD,
                                      "reason": "audio check failed " + LONG_SUMMARY})
        b = self.software("rolled back")
        self.assertGreater(b.software_outcome_rect.h, 0)
        self.sweep(b, "software, rolled back", expect=["Rolled back: audio check failed"])


class UpdateCardPhases(_Sweep):
    """The update card, drawn in every phase through the shared row helpers.

    Mitch, 2026-12-16: the card read "Last updated to" with the date cut off, and
    "we had a standard for these cards ... this should be templated". The standard
    is the one every settings row uses: wrapped by the shared helpers, never
    clipped, and one fact per detail line, so a version or a time is never split
    by a wrap. Each phase is swept at every scroll position for text outside its
    card, and every fact must come out of the wrap as one whole line.
    """

    LONG = LONG_SUMMARY * 2

    def open(self, *, status=None, files=(), dev=False, tap=None, ui=None):
        if status is not None:
            self.put("status.json", status)
        for name, data, where in files:
            self.put(name, data, where=where)
        if dev:
            git = self.dev_checkout / ".git"
            (git / "refs" / "heads").mkdir(parents=True)
            (git / "HEAD").write_text("ref: refs/heads/dev\n")
            (git / "refs" / "heads" / "dev").write_text("5e6125e7aa" * 4 + "\n")
            self.dev_flag.write_text("")
        if tap:
            self.reader.note_check_tap(tap)
        b = self.browser()
        if ui:
            ctl = b._update_card_controller()
            ctl.ui = replace(ctl.ui, **ui)
        self.open_view(b, "software")
        return b

    def assert_facts_whole(self, name, facts):
        """Each fact is drawn as one whole line: a wrap never splits a version or a time."""
        for fact in facts:
            pattern = fact if isinstance(fact, re.Pattern) else re.compile(re.escape(fact))
            self.assertTrue(
                any(pattern.fullmatch(line) for line in self.blits),
                f"{name}: no line says {pattern.pattern!r} whole; drawn: {sorted(set(self.blits))}",
            )

    def phase(self, name, b, *, expect, facts):
        self.assertEqual(b._software_card_laid.phase.value, expect, name)
        self.assertGreater(b.software_check_rect.h, 0, name)
        self.blits.clear()
        self.sweep(b, f"update card, {name}")
        self.assert_facts_whole(name, facts)

    VERSION = ["2026.12.15.11", f"Build {INSTALLED_BUILD}"]
    CHECKED = re.compile(r"Checked (today|yesterday)? ?[0-9:\- ]+")

    def test_idle(self):
        self.phase("idle", self.open(status=_status("current")), expect="idle",
                   facts=[*self.VERSION, "Check for updates", "Up to date", self.CHECKED])

    def test_idle_after_an_update(self):
        with mock.patch.object(
            sys.modules["patch_browser.update_status"].UpdateStatusReader,
            "_record_outcome",
            return_value=("updated", "Updated to 2026.12.15.11"),
        ):
            b = self.open(status=_status("current"), files=[("pending.json", {"build": 1}, None)])
            self.assertGreater(b.software_outcome_rect.h, 0)
            self.phase("idle, after an update", b, expect="idle",
                       facts=["Last update", "Updated", "Version 2026.12.15.11", "Up to date", self.CHECKED])

    def test_dev_mode(self):
        self.phase("dev mode", self.open(status=_status("current"), dev=True), expect="dev-mode",
                   facts=[*self.VERSION, "Dev mode", "Branch dev", "Commit 5e6125e", "Up to date", self.CHECKED])

    def test_checking(self):
        self.put("update-check.json", {"schema": 1, "request_id": None, "attempt_at": "x", "outcome": "ok"}, where=self.run)
        self.phase("checking", self.open(status=_status("current"), tap="7.5"), expect="checking",
                   facts=[*self.VERSION, "Check for updates", "Checking…"])

    def test_available_with_a_long_summary(self):
        status = _status()
        status["available"]["summary"] = self.LONG
        self.phase("available", self.open(status=status), expect="available",
                   facts=[*self.VERSION, "Install update", "Version 2026.12.20"])

    def test_installing(self):
        progress = {"schema": 1, "state": "downloading", "source": "online", "chunk": 10, "of": 32,
                    "version": "2026.12.20"}
        b = self.open(status=_status(), files=[("update-progress.json", progress, self.run)])
        self.phase("installing", b, expect="installing",
                   facts=["Installing", "Version 2026.12.20", "Downloading 10 of 32"])

    def test_failed(self):
        progress = {"schema": 1, "state": "failed", "source": "online", "error": {"code": 9, "message": "x"}}
        ui = dict(install_asked_at=0.0, install_baseline=None, install_version="2026.12.20")
        b = self.open(status=_status(), files=[("update-progress.json", progress, self.run)], ui=ui)
        self.phase("failed", b, expect="failed", facts=[*self.VERSION, "Update failed"])

    def test_finish_pending(self):
        progress = {"schema": 1, "state": "failed", "source": "online", "error": {"code": 11, "message": "x"}}
        b = self.open(
            status=_status("current"),
            files=[
                ("pending.json", {"build": NEW_BUILD + 1, "to_slot": "b", "version": "2026.12.21"}, None),
                ("update-progress.json", progress, self.run),
                ("usb-update.json", {"schema": 1, "updated": 1, "offers": [_offer(version="2026.12.21")], "keys": []},
                 self.run),
            ],
        )
        self.phase("finish pending", b, expect="finish-pending",
                   facts=[*self.VERSION, "Version 2026.12.21"])


class LongRows(_Sweep):
    """A deliberately long label and subtitle on every row kind, drawn as the views draw them."""

    def setUp(self):
        super().setUp()
        self.b = self.browser()
        self.open_view(self.b, "root")
        self.panel = self.b._settings_panel_screen_rect()
        self.inner_w = self.b.settings_panel_rect.w - 40

    def card(self, h, y=120):
        return Rect(self.panel.x + 20, y, self.inner_w, h)

    def check_row(self, name, draw, rect, expect=(LONG_LABEL, LONG_SUBTITLE)):
        self.check(self.b, name, lambda: draw(rect), headers=[rect], scroll_only=False, expect=expect)

    def test_drill_row(self):
        b = self.b
        rect = self.card(b._settings_drill_row_height(LONG_LABEL, LONG_SUBTITLE, self.inner_w))
        self.check_row("drill row", lambda r: b._draw_settings_drill_row(r, LONG_LABEL, LONG_SUBTITLE), rect)

    def test_drill_row_with_pre_wrapped_paragraphs(self):
        b = self.b
        paragraphs = [LONG_SUBTITLE, "A second paragraph that is also long enough to wrap on its own in the card"]
        rect = self.card(b._settings_drill_row_height(LONG_LABEL, paragraphs, self.inner_w))
        self.check_row(
            "drill row, paragraphs",
            lambda r: b._draw_settings_drill_row(r, LONG_LABEL, paragraphs),
            rect,
            expect=[LONG_LABEL, *paragraphs],
        )

    def test_chevron_row_with_a_value(self):
        b = self.b
        rect = self.card(b._settings_chevron_row_height(LONG_LABEL, LONG_SUBTITLE, self.inner_w))
        self.check_row("chevron row", lambda r: b._draw_settings_chevron_row(r, LONG_LABEL, LONG_SUBTITLE), rect)

    def test_chevron_row_without_a_value(self):
        b = self.b
        rect = self.card(b._settings_chevron_row_height(LONG_LABEL, None, self.inner_w))
        self.check_row(
            "chevron row, no value", lambda r: b._draw_settings_chevron_row(r, LONG_LABEL), rect, expect=[LONG_LABEL]
        )

    def test_action_row(self):
        b = self.b
        rect = self.card(b._settings_row_height(LONG_LABEL, self.inner_w))
        self.check_row("action row", lambda r: b._draw_settings_action_row(r, LONG_LABEL), rect, expect=[LONG_LABEL])

    def test_toggle_row(self):
        b = self.b
        rect = self.card(b._settings_row_height(LONG_LABEL, self.inner_w, toggle=True))
        self.check_row(
            "toggle row", lambda r: b._draw_settings_toggle_row(r, True, label=LONG_LABEL), rect, expect=[LONG_LABEL]
        )

    def test_info_row(self):
        b = self.b
        rect = self.card(b._settings_row_height_for("info", LONG_LABEL, LONG_SUBTITLE, self.inner_w))
        self.check_row("info row", lambda r: b._draw_settings_info_row(r, LONG_LABEL, LONG_SUBTITLE), rect)

    def test_expand_row(self):
        b = self.b
        rect = self.card(b._settings_row_height_for("expand", LONG_LABEL, None, self.inner_w))
        self.check_row(
            "expand row",
            lambda r: b._draw_settings_expand_row(r, LONG_LABEL, expanded=False),
            rect,
            expect=[LONG_LABEL],
        )

    def test_section_headers(self):
        b = self.b
        for expandable in (False, True):
            b._settings_section_headers = []
            b._layout_settings_section_header(20, self.inner_w, 0, LONG_LABEL, expandable=expandable)
            local = b._settings_section_headers[0][0]
            rect = Rect(self.panel.x + local.x, 120, local.w, local.h)
            self.check_row(
                f"section header, expandable={expandable}",
                lambda r, e=expandable: b._draw_settings_section_header(r, LONG_LABEL, expandable=e),
                rect,
                expect=[LONG_LABEL.upper()],
            )

    def test_heights_and_draw_agree_on_the_lines(self):
        """The height of a row is computed from the very lines its draw blits."""
        b = self.b
        for kind in ("chevron", "info", "check", "toggle", "action", "expand"):
            label_lines, detail_lines = b._settings_row_lines(kind, LONG_LABEL, LONG_SUBTITLE, self.inner_w)
            width = b._settings_text_width(kind, self.inner_w)
            for line in label_lines:
                self.assertLessEqual(b.font_md.size(line)[0], width, kind)
            for line in detail_lines:
                self.assertLessEqual(b.font_sm.size(line)[0], width, kind)

    def test_text_a_caller_already_wrapped_is_left_alone(self):
        b = self.b
        sentence = "Wrapping a line that already fits is a no-op, so callers that wrap keep working"
        for kind in ("chevron", "info", "check", "toggle", "action"):
            label_lines, detail_lines = b._settings_row_lines(kind, sentence, sentence, self.inner_w)
            self.assertGreater(len(detail_lines), 1, kind)
            again = b._settings_row_lines(kind, " ".join(label_lines), detail_lines, self.inner_w)
            self.assertEqual(again, (label_lines, detail_lines), kind)


if __name__ == "__main__":
    unittest.main()
