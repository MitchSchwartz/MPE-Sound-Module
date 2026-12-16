"""Layout and interaction constants for the touch patch browser."""

from pathlib import Path

TAP_MOVE_THRESHOLD_PX = 14
VOLUME_STATE_FILE = Path.home() / ".patch_browser_volume.json"
UI_STATE_FILE = Path.home() / ".patch_browser_ui.json"
VOLUME_MIN = 0.0
VOLUME_MAX = 1.0
SETTINGS_PANEL_W = 320
SETTINGS_ROW_H = 52
SETTINGS_ROW_GAP = 8
SETTINGS_DRILL_SUBTITLE_GAP = 4
SETTINGS_SECTION_HEADER_H = 24
SETTINGS_SECTION_GAP = 6
# Settings views that drill in from the root: view name -> panel title. Each has
# a back button; "root" is not one.
SETTINGS_DRILL_VIEWS = {"audio": "Audio", "software": "Software"}
SETTINGS_PANEL_HEADER_H = 56
SETTINGS_PANEL_FOOTER_H = 72
SETTINGS_PANEL_ANIM_SPEED = 10.0
# Narrowed from 268 (issue #142) so the play screen holds six faders plus the
# mod-wheel switch. 250 is the floor: below it the browse header's looper
# button (right - 114) runs into the All button (ends at x + 126).
LEFT_NAV_WIDTH = 250
LEFT_NAV_COLLAPSED_WIDTH = 36
# Browse carousel track. The panes
# are sized to the 800 px DSI panel.
DSI_SCREEN_W = 800
BROWSE_EDGE_GRAB_W = 48
BROWSE_FILTER_W = DSI_SCREEN_W - LEFT_NAV_WIDTH
BROWSE_PATCH_W = DSI_SCREEN_W - LEFT_NAV_WIDTH
BROWSE_TRACK_W = BROWSE_FILTER_W + LEFT_NAV_WIDTH + BROWSE_PATCH_W
BROWSE_OFFSET_HOME = -BROWSE_FILTER_W
BROWSE_OFFSET_FILTER = 0
BROWSE_SNAP_COMMIT_PX = 56  # match settings panel dismiss feel
# Live finger-tracking drag is off on Pi until a lightweight tick-based path exists
# (see DECISIONS 2026-08-15 browse carousel). Navigation uses header buttons.
BROWSE_DRAG_ENABLED = False
BROWSE_FILTER_HEADER_H = 28
BROWSE_FILTER_TAG_ROW_H = 48  # button-sized touch targets (not inline nav chips)
BROWSE_FILTER_TAG_PAD_X = 16
BROWSE_FILTER_TAG_GAP = 10
BROWSE_FILTER_TAG_MIN_W = 72
AZ_RAIL_WIDTH = 32
ALL_PATCHES_ROW_HEIGHT = 58
ALL_PATCHES_SCROLL_ANIM_S = 0.22
AZ_RAIL_FEEDBACK_S = 0.45
FADER_COLUMN_W = 54
FADER_TRACK_W = 10
FADER_HANDLE_W = 46
FADER_HANDLE_H = 24
FADER_TRACK_H = 168
DETAIL_TITLE_PAD_X = 24
DETAIL_TITLE_PAD_TOP = 10
DETAIL_TITLE_GAP = 4
DETAIL_MIXER_GAP = 8
DETAIL_HEADER_MIN_H = 48
MIXER_LABEL_H = 44
MIXER_BOTTOM_GAP = 8
NORM_ROW_W = 128
NORM_ROW_H = 40
NORM_CHECKBOX_SIZE = 22
# Play-screen mod-knob switch (same row as Norm., left of it). Its label names
# the fader the knob drives; this width holds the label (the selection alone) on one
# line in the 22 px UI font, and the row narrows it if the screen cannot.
MOD_WHEEL_SWITCH_W = 320
#: Space between the mod switch's label and its switch.
MOD_WHEEL_LABEL_GAP = 10
SETTINGS_TOGGLE_W = 48
SETTINGS_TOGGLE_H = 28
SETTINGS_TOGGLE_KNOB_PAD = 3
COMPACT_TOGGLE_W = 36
COMPACT_TOGGLE_H = 20
FAVORITES_BTN_SIZE = 40
BROWSER_BOTTOM_MARGIN = 8
NAV_FOLDER_TITLE_H = 34
INSTRUMENT_CHIP_ROW_H = 32
INSTRUMENT_CHIP_GAP = 6
INSTRUMENT_CHIP_PAD_X = 8
PATCHES_ROW_HEIGHT = 58
# Favorites section header row: about half a patch row, not tappable.
NAV_SECTION_HEADER_H = 30
# Jump strip at the right edge of a patch list that overflows: tap or drag to
# jump to a section (Favorites) or a position (any other folder). 40 px is the
# finger minimum; it comes out of the 250 px nav (rows keep 250 - 40 - gap).
JUMP_STRIP_W = 40
JUMP_STRIP_GAP = 2
JUMP_STRIP_THUMB_MIN_H = 28
# Press feedback inside a scrollable area (the Android/iOS pattern, not ours):
# ViewConfiguration.getTapTimeout() is 100 ms, and a pressed state is only
# drawn once that passes with no scroll; a tap lifted sooner still shows pressed
# for ViewConfiguration.PRESSED_STATE_DURATION (64 ms). iOS delaysContentTouches
# is the same idea at about 150 ms. Mitch, 2026-12-16: a card flashed pressed
# for half a second before the scroll took over.
PRESS_DELAY_S = 0.1
PRESS_RELEASE_FLASH_S = 0.064
SCROLL_DRAG_THRESHOLD_PX = 10
SCROLL_DRAG_THRESHOLD_CATCH_PX = 5
SCROLL_VELOCITY_DRAG_PX_S = 220.0
# Kinetic scroll. Every scroll widget reads these; nothing else sets fling physics.
# History: on 2026-08-14 the nav list "took off" (2cb6f40 damped it, 4a91cce and
# 9621924 retuned it, bd0e78f put it back on these shared values). Coast distance
# is about launch velocity / SCROLL_FRICTION, so a 3200 px/s flick stopped after
# ~1165 px (~20 rows): sluggish top to bottom (Mitch, 2026-10-13).
SCROLL_FRICTION = 2.8
SCROLL_MIN_VELOCITY = 12.0
# Cap on the *measured* finger speed. Guards a glitched sample pair (tiny dt,
# large jump) from launching the list; the fling gain applies after it.
SCROLL_VELOCITY_CAP = 3200.0
SCROLL_SAMPLE_WINDOW_S = 0.12
# Fling gain: a release at or below GENTLE coasts exactly as before (gain 1), so
# a slow drag stays where it is put. Above it the gain rises linearly to
# BOOST_MAX at FIRM, so only a firm flick travels further. Largest possible
# coast: SCROLL_VELOCITY_CAP * SCROLL_FLING_BOOST_MAX / SCROLL_FRICTION.
SCROLL_FLING_GENTLE_PX_S = 600.0
SCROLL_FLING_FIRM_PX_S = 2400.0
SCROLL_FLING_BOOST_MAX = 2.5
LONG_PRESS_S = 0.6
MIXER_DOUBLE_TAP_MS = 800
MIXER_DRAG_THRESHOLD_PX = 10
# Lift-off rollback for faders and sliders (patch_browser/lift_rollback.py).
# The panel reports only when the position changes and sends no position at
# the lift; the contact's centre drifts 1-2 px in the last ~50 ms before the
# up. So on release, the reports newer than LIFT_WINDOW_S are undone (the
# position goes back to the last report at or before the window) when they all
# stay within LIFT_JITTER_MAX_PX of it and none reaches a track end. Time, not
# a count: a still finger sends nothing, so a hold protects what came before
# it, and a move older than the window always stands. The same cap is the
# grab's dead zone: nothing is written until the finger has moved more than
# LIFT_JITTER_MAX_PX from the press.
LIFT_WINDOW_S = 0.080
LIFT_JITTER_MAX_PX = 4
DEFAULT_VOLUME = 1.0
DEFAULT_BRIGHTNESS_PERCENT = 100
CPU_METER_LABEL_GAP = 5
CPU_METER_BAR_W = 6
# OUT meter semantic fills (not accent-themed — see ui_theme.py).
PEAK_METER_YELLOW_RGB = (255, 210, 70)
PEAK_METER_ORANGE_RGB = (255, 130, 45)
STATUS_BAR_ITEM_GAP = 12
STATUS_SETTINGS_BTN_W = 48  # full-height ⋯ tap target (right edge of header)
#: Every tappable header item (tabs, scenes, badge, Vol) is this tall, centred
#: on the bar, `HEADER_ITEM_INSET` in from its top and bottom (Soft; Flat's
#: tabs always were, its badge stays 24).
HEADER_ITEM_H = 40
HEADER_ITEM_INSET = 2
AUDIO_BADGE_PAD_X = 10
LOOPER_HUD_PAD_X = 6
LOOPER_HUD_V_PAD = 4
LOOPER_HUD_COUNTER_GAP = 8
# The sweep needs pixels to move through; a narrow gap quantizes it visibly.
LOOPER_HUD_MIN_W = 132
# Taller than the badges beside it: this one is read at a glance while playing.
LOOPER_HUD_H = 30
LOOPER_HUD_TOP_PAD = 7
LOOPER_HUD_TITLE_GAP = 16
# Ceiling on how much of the status bar the patch title may claim before it
# truncates — past this the sweep matters more than the rest of the name.
LOOPER_HUD_TITLE_MAX_FRAC = 0.42
# A toast with an action (Undo after Set instrument): how long the action is
# offered, and the button's size. 48 px tall, the size of the other touch
# targets on the play screen; the hit area reaches TOAST_ACTION_HIT_PAD_PX
# past it, since a miss lands on the list or a fader underneath.
TOAST_ACTION_S = 10.0
TOAST_ACTION_H = 48
TOAST_ACTION_PAD_X = 18
TOAST_ACTION_HIT_PAD_PX = 8
