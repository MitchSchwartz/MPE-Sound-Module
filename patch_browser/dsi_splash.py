"""Branded fullscreen splash frames for the Pi DSI touch display (kmsdrm).

Used for boot, shutdown, and calibration handoff so Linux console or stale
pygame frames never flash on the panel.
"""

from __future__ import annotations

import math
import os
import signal
import struct
import subprocess
import sys
import time
from enum import Enum
from pathlib import Path

try:
    import pygame
except ImportError:
    pygame = None  # type: ignore[assignment]

from patch_browser import brand_logo
from patch_browser.ui_theme import reload_theme_from_prefs, theme_for_mode
from patch_browser.shutdown_trace import (
    log_shutdown_event,
    shutdown_splash_disabled,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WIDTH = 800
DEFAULT_HEIGHT = 480
BOOT_MIN_SECONDS = 1.2
BOOT_MAX_SECONDS = 3.0
BOOT_SETTLE_SECONDS = 0.5  # the logo fills back in before the app appears
SHUTDOWN_SECONDS = 3.0
BOOT_HOLD_MAX_SECONDS = 180.0
SPLASH_FINISH_TIMEOUT_SECONDS = BOOT_SETTLE_SECONDS + 1.0
SHUTDOWN_FAILED_HINT_SECONDS = 8.0
SHUTDOWN_SPINNER_PERIOD = 1.2
SHUTDOWN_LOG = Path("/tmp/mpe-shutdown-splash.log")
CAL_RETURN_HOLD_SECONDS = 1.2
FAST_RESTART_DEBOUNCE_S = 30.0
LAST_SPLASH_STAMP = Path("/tmp/mpe-dsi-splash-last.ts")
BOOT_ANIMATION_STAMP = Path("/tmp/mpe-boot-animation-start")
BROWSER_READY_FLAG = Path("/run/mpe-touch-browser-ready")
# In /run/mpe, which the app's user owns: a file straight in /run needs root, so
# the app's request was never written and the splash had to be killed.
DISPLAY_REQUEST_FLAG = Path(os.environ.get("MPE_RUN_DIR") or "/run/mpe") / "touch-display-request"
PANEL_FRAMEBUFFER = Path("/dev/fb0")
PANEL_FRAMEBUFFER_INFO = Path("/sys/class/graphics/fb0")
VT_CONSOLES = Path("/sys/class/vtconsole")
PANEL_FRAMEBUFFER_WAIT_SECONDS = 2.0
DISPLAY_OPEN_SECONDS = 12.0
DISPLAY_RETRY_SECONDS = 0.1
BOOT_SPLASH_UNIT = "touch-boot-animation.service"
SHUTDOWN_SPLASH_UNIT = "mpe-shutdown-splash.service"
# The splash layout on the 800x480 panel.
MARK_TOP = 52
NAME_TOP = 288
NAME_SIZE = 58
LINE_TOP = 366
LINE_SIZE = 24
_boot_animation_origin: float | None = None


class SplashMode(str, Enum):
    BOOT = "boot"
    SHUTDOWN = "shutdown"
    CAL_ENTER = "cal_enter"
    CAL_RETURN = "cal_return"
    HOLD = "hold"


def configure_kmsdrm_env() -> None:
    """Set SDL kmsdrm env when running headless on the Pi DSI panel."""
    if os.environ.get("MPE_TOUCH_WINDOWED") == "1" or os.environ.get("DISPLAY"):
        return
    driver = os.environ.get("SDL_VIDEODRIVER", "").strip()
    if driver and driver != "kmsdrm":
        return
    os.environ["SDL_VIDEODRIVER"] = "kmsdrm"
    if not os.environ.get("SDL_KMSDRM_DEVICE"):
        detect = REPO_ROOT / "scripts" / "lib" / "detect-drm-card.sh"
        if detect.is_file():
            try:
                card = subprocess.check_output(["bash", str(detect)], text=True).strip()
                if card:
                    os.environ["SDL_KMSDRM_DEVICE"] = card
            except (subprocess.CalledProcessError, OSError):
                pass
    os.environ.setdefault("SDL_KMSDRM_REQUIRE_DRM_MASTER", "1")
    os.environ.setdefault("SDL_VIDEO_EGL", "0")


def _open_fullscreen_surface(
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> "pygame.Surface":
    """Open kmsdrm fullscreen with short retries while DRM comes up at boot."""
    windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
    if windowed:
        return pygame.display.set_mode((width, height))
    started = time.monotonic()
    attempts = 0
    while True:
        attempts += 1
        try:
            surface = pygame.display.set_mode((width, height), pygame.FULLSCREEN)
        except pygame.error as exc:
            waited = time.monotonic() - started
            if "kmsdrm" not in str(exc).lower() or waited >= DISPLAY_OPEN_SECONDS:
                raise
            time.sleep(DISPLAY_RETRY_SECONDS)
            continue
        now = time.monotonic()
        print(
            f"dsi-splash: display open at {now:.2f}s ({attempts} tries, {now - started:.2f}s)",
            file=sys.stderr,
        )
        return surface


def _write_frame_to_panel(screen: "pygame.Surface") -> bool:
    """Copy *screen* to the kernel's framebuffer. False when it isn't a match."""
    try:
        width, height = screen.get_size()
        info = PANEL_FRAMEBUFFER_INFO
        size = (info / "virtual_size").read_text().strip()
        depth = int((info / "bits_per_pixel").read_text())
        stride = int((info / "stride").read_text())
        if size != f"{width},{height}" or depth != 32 or stride < width * 4:
            return False
        pixels = pygame.image.tobytes(screen, "BGRA")
        row = width * 4
        if stride != row:
            pad = bytes(stride - row)
            pixels = b"".join(pixels[y * row : (y + 1) * row] + pad for y in range(height))
        with PANEL_FRAMEBUFFER.open("r+b", buffering=0) as panel:
            panel.write(pixels)
        return True
    except (OSError, ValueError, pygame.error):
        return False


def leave_frame_on_panel(screen: "pygame.Surface") -> bool:
    """Leave the current frame up for the next process.

    When a process lets go of the panel, the kernel shows its own framebuffer
    until the next one draws. With the last frame in it, the logo stays up
    through the handover.
    """
    if os.environ.get("MPE_TOUCH_WINDOWED") == "1" or os.environ.get("DISPLAY"):
        return False
    return _write_frame_to_panel(screen)


def _console_draws_on_a_framebuffer() -> bool:
    """True when the text console is on a framebuffer, where it would write over us."""
    for console in VT_CONSOLES.glob("vtcon*"):
        try:
            if "frame buffer" in (console / "name").read_text() and (console / "bind").read_text().strip() == "1":
                return True
        except OSError:
            continue
    return False


def _light_panel_framebuffer() -> None:
    """Ask the kernel to show its framebuffer, as the console does when it has one."""
    import fcntl

    get_info, put_info, activate_at, activate_now_force = 0x4600, 0x4601, 84, 128
    with PANEL_FRAMEBUFFER.open("r+b", buffering=0) as panel:
        info = bytearray(160)  # struct fb_var_screeninfo
        fcntl.ioctl(panel, get_info, info)
        struct.pack_into("I", info, activate_at, activate_now_force)
        fcntl.ioctl(panel, put_info, info)


def _open_framebuffer_surface() -> "pygame.Surface | None":
    """A surface to copy to the kernel's framebuffer, or None to use kmsdrm.

    kmsdrm loads the whole GL stack, over a second from a cold card at boot. The
    logo needs none of it.
    """
    if os.environ.get("MPE_TOUCH_WINDOWED") == "1" or os.environ.get("DISPLAY"):
        return None
    if _console_draws_on_a_framebuffer():
        return None
    driver = os.environ.get("SDL_VIDEODRIVER")
    os.environ["SDL_VIDEODRIVER"] = "dummy"
    try:
        pygame.display.init()
        pygame.font.init()
        screen = pygame.display.set_mode((DEFAULT_WIDTH, DEFAULT_HEIGHT), 0, 32)
        screen.fill((0, 0, 0))
        deadline = time.monotonic() + PANEL_FRAMEBUFFER_WAIT_SECONDS
        while True:
            if _write_frame_to_panel(screen):
                _light_panel_framebuffer()
                print(f"dsi-splash: framebuffer open at {time.monotonic():.2f}s", file=sys.stderr)
                return screen
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
    except (OSError, pygame.error) as exc:
        print(f"dsi-splash: framebuffer not usable ({exc}); using kmsdrm", file=sys.stderr)
    pygame.quit()
    if driver is None:
        os.environ.pop("SDL_VIDEODRIVER", None)
    else:
        os.environ["SDL_VIDEODRIVER"] = driver
    return None


def _load_font(size: int) -> "pygame.font.Font":
    for name in ("dejavusans", "dejavusansmono", "liberationsans", "arial", None):
        try:
            if name:
                path = pygame.font.match_font(name)
                if path:
                    return pygame.font.Font(path, size)
            return pygame.font.SysFont(name, size)
        except (OSError, TypeError):
            continue
    return pygame.font.Font(None, size)


def _hide_cursor() -> None:
    if pygame is not None:
        pygame.mouse.set_visible(False)


def _log_shutdown(message: str) -> None:
    try:
        with SHUTDOWN_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def spinner_animation_phase(
    elapsed: float,
    *,
    period: float = SHUTDOWN_SPINNER_PERIOD,
) -> float:
    """Return 0..1 cycle phase for rotating-dot spinners."""
    if period <= 0:
        return 0.0
    return (elapsed % period) / period


def shutdown_animation_phase(elapsed: float, *, period: float = SHUTDOWN_SPINNER_PERIOD) -> float:
    """Return 0..1 cycle phase for the shutdown spinner."""
    return spinner_animation_phase(elapsed, period=period)


def shutdown_subtitle(elapsed: float, *, failed: bool = False) -> str:
    if failed:
        return "Shutdown failed — check sudo/logs"
    if elapsed >= SHUTDOWN_FAILED_HINT_SECONDS:
        return "Still shutting down…"
    return "Shutting down…"


def _subtitle_for_mode(mode: SplashMode) -> str:
    if mode == SplashMode.SHUTDOWN:
        return "Shutting down…"
    if mode == SplashMode.CAL_ENTER:
        return "Starting calibration…"
    if mode == SplashMode.CAL_RETURN:
        return "Returning to patch browser…"
    return ""


def _recent_splash_debounce() -> bool:
    try:
        if not LAST_SPLASH_STAMP.is_file():
            return False
        last = float(LAST_SPLASH_STAMP.read_text().strip())
        return (time.time() - last) < FAST_RESTART_DEBOUNCE_S
    except (OSError, ValueError):
        return False


def recent_splash_debounce() -> bool:
    """True when a full boot animation ran within FAST_RESTART_DEBOUNCE_S."""
    return _recent_splash_debounce()


def _mark_splash_ran() -> None:
    try:
        LAST_SPLASH_STAMP.write_text(f"{time.time():.3f}\n", encoding="utf-8")
    except OSError:
        pass


def _systemctl(*args: str) -> None:
    try:
        subprocess.run(["sudo", "systemctl", *args], check=False, capture_output=True)
    except OSError:
        pass


def boot_splash_service_active() -> bool:
    """True while the early-boot splash unit holds DRM."""
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "--quiet", BOOT_SPLASH_UNIT],
            check=False,
        )
        return result.returncode == 0
    except OSError:
        return False


def stop_boot_splash_service(*, wait: bool = True, timeout: float = 2.5) -> None:
    """Stop the systemd boot splash so this process can claim kmsdrm."""
    if not boot_splash_service_active():
        return
    _systemctl("stop", BOOT_SPLASH_UNIT)
    if not wait:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not boot_splash_service_active():
            return
        time.sleep(0.05)


def start_boot_splash_service() -> None:
    """Re-arm the boot splash (calibration return / async browser restart)."""
    _systemctl("start", BOOT_SPLASH_UNIT)


def stop_getty_tty1() -> None:
    """Hide login prompt on the panel framebuffer during shutdown."""
    _systemctl("stop", "getty@tty1.service")


def signal_browser_ready() -> None:
    try:
        BROWSER_READY_FLAG.write_text(f"{time.time():.3f}\n", encoding="utf-8")
    except OSError:
        pass


def clear_browser_ready_flag() -> None:
    try:
        BROWSER_READY_FLAG.unlink(missing_ok=True)
    except OSError:
        pass


def request_display_handoff() -> None:
    """Ask touch-boot-animation to release kmsdrm (cooperative exit)."""
    try:
        DISPLAY_REQUEST_FLAG.write_text(f"{time.time():.3f}\n", encoding="utf-8")
    except OSError:
        pass


def clear_display_handoff_request() -> None:
    try:
        DISPLAY_REQUEST_FLAG.unlink(missing_ok=True)
    except OSError:
        pass


def display_handoff_requested() -> bool:
    return DISPLAY_REQUEST_FLAG.is_file()


def wait_for_boot_splash_release(*, timeout: float = 5.0) -> None:
    """Wait until the boot splash unit exits after a cooperative handoff."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not boot_splash_service_active():
            return
        time.sleep(0.05)
    stop_boot_splash_service(wait=True, timeout=max(1.0, timeout / 2))


def _draw_spinner(
    screen: "pygame.Surface",
    theme,
    center_x: int,
    center_y: int,
    phase: float,
    *,
    radius: int = 16,
    dot: int = 5,
) -> None:
    """Rotating dot spinner (*phase* 0..1)."""
    dot_count = 8
    active = int(phase * dot_count) % dot_count
    for index in range(dot_count):
        angle = (2 * math.pi * index / dot_count) - (math.pi / 2)
        x = int(center_x + radius * math.cos(angle))
        y = int(center_y + radius * math.sin(angle))
        trail = (active - index) % dot_count
        dot_radius = dot if trail == 0 else max(2, dot - trail)
        color = theme.accent if trail <= 1 else theme.muted
        pygame.draw.circle(screen, color, (x, y), dot_radius)


def start_boot_animation_clock() -> None:
    """Start the boot animation now, and leave the time for the app to pick up."""
    global _boot_animation_origin
    _boot_animation_origin = time.monotonic()
    try:
        BOOT_ANIMATION_STAMP.write_text(f"{_boot_animation_origin:.3f}\n", encoding="utf-8")
    except OSError:
        pass


def boot_animation_elapsed() -> float:
    """Seconds into the boot animation, across the splash unit and the app.

    The splash unit starts the animation and the app finishes it. They are two
    processes, so the start time goes through a file; the monotonic clock is the
    same in both and doesn't jump when the network sets the time. With no start
    time to pick up (the app restarted on its own), the logo is already drawn
    and the light is running.
    """
    global _boot_animation_origin
    now = time.monotonic()
    if _boot_animation_origin is None:
        _boot_animation_origin = now - brand_logo.LIGHT_AT
        try:
            started = float(BOOT_ANIMATION_STAMP.read_text().strip())
            if 0 <= now - started <= BOOT_HOLD_MAX_SECONDS:
                _boot_animation_origin = started
        except (OSError, ValueError):
            pass
    return now - _boot_animation_origin


def _blit_centered(screen: "pygame.Surface", surface: "pygame.Surface", y: int, opacity: float = 1.0) -> None:
    if opacity <= 0:
        return
    if opacity < 1:
        surface = surface.copy()
        surface.set_alpha(round(255 * opacity))
    screen.blit(surface, ((screen.get_width() - surface.get_width()) // 2, y))


def draw_splash_frame(
    screen: "pygame.Surface",
    *,
    mode: SplashMode,
    theme=None,
    elapsed: float = 0.0,
    settle: float = 0.0,
    subtitle: str | None = None,
) -> None:
    """Paint one branded frame, in the active accent colour, onto *screen*.

    *elapsed* is seconds into the boot or shutdown animation. *settle* (0..1)
    ends the boot animation: the light fades and the mark fills back in.
    """
    if theme is None:
        theme = theme_for_mode(reload_theme_from_prefs().theme_mode)
    screen.fill(theme.bg)
    accent = theme.accent
    if mode == SplashMode.BOOT:
        colors = brand_logo.boot_palette(theme.bg, accent, elapsed, settle)
    elif mode == SplashMode.SHUTDOWN:
        colors = brand_logo.shutdown_palette(theme.bg, accent, elapsed)
    else:
        colors = brand_logo.shutdown_palette(theme.bg, accent, 0.0)  # drawn, and still
    brand_logo.draw_mark(screen, theme.bg, colors, screen.get_width() // 2, MARK_TOP)

    booting = mode == SplashMode.BOOT
    if mode != SplashMode.SHUTDOWN:
        name = brand_logo.name_font(NAME_SIZE).render(brand_logo.NAME, True, accent)
        fade = brand_logo.ease((elapsed - brand_logo.NAME_AT) / brand_logo.FADE_SECONDS)
        _blit_centered(screen, name, NAME_TOP, fade if booting else 1.0)
    text = brand_logo.TAGLINE if booting else subtitle or _subtitle_for_mode(mode)
    if text:
        line = brand_logo.line_font(LINE_SIZE).render(text, True, brand_logo.tagline_color(accent))
        fade = brand_logo.ease((elapsed - brand_logo.TAGLINE_AT) / brand_logo.FADE_SECONDS)
        _blit_centered(screen, line, LINE_TOP, fade if booting else 1.0)

    pygame.display.flip()


#: The splash unit has the panel, and this process draws on a hidden screen.
_splash_on_panel = False


def splash_on_panel() -> bool:
    """True from `acquire_browser_display(keep_splash=True)` until `show_on_panel`."""
    return _splash_on_panel


def _open_hidden_surface(width: int, height: int) -> "pygame.Surface | None":
    """A screen to draw on that isn't the panel, or None if there isn't one.

    Opening it loads the same GL stack kmsdrm uses, over a second from a cold
    card. After that the panel itself opens in about 0.2 s.
    """
    driver = os.environ.get("SDL_VIDEODRIVER")
    os.environ["SDL_VIDEODRIVER"] = "offscreen"
    try:
        pygame.init()
        return pygame.display.set_mode((width, height), 0, 32)
    except pygame.error as exc:
        print(f"dsi-splash: no hidden screen ({exc})", file=sys.stderr)
        pygame.quit()
        return None
    finally:
        if driver is None:
            os.environ.pop("SDL_VIDEODRIVER", None)
        else:
            os.environ["SDL_VIDEODRIVER"] = driver


def show_on_panel(hidden: "pygame.Surface") -> "pygame.Surface":
    """Have the splash play its ending, then put *hidden* on the panel.

    Returns the panel's surface, to draw on from here. Opening the panel takes it
    from the splash at once, blank until something is drawn, which is why it
    comes last and the picture is ready before it.
    """
    global _splash_on_panel
    _splash_on_panel = False
    picture = hidden.copy()
    request_display_handoff()
    pygame.display.quit()
    configure_kmsdrm_env()
    pygame.display.init()
    # The splash removes the request on its way out.
    deadline = time.monotonic() + SPLASH_FINISH_TIMEOUT_SECONDS
    while display_handoff_requested() and time.monotonic() < deadline:
        time.sleep(0.005)
    if display_handoff_requested():
        wait_for_boot_splash_release(timeout=1.0)
        clear_display_handoff_request()
    screen = _open_fullscreen_surface(*picture.get_size())
    screen.blit(picture, (0, 0))
    pygame.display.flip()
    _hide_cursor()
    return screen


def acquire_browser_display(
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    *,
    mode: SplashMode = SplashMode.BOOT,
    keep_splash: bool = False,
) -> "pygame.Surface":
    """Stop the boot splash if needed and open kmsdrm with retries.

    With *keep_splash*, a running splash goes on animating and the surface is a
    hidden one, so the caller's setup doesn't freeze the logo. `splash_on_panel`
    says whether that happened; the caller draws its screen, then swaps the
    surface for the one from `show_on_panel`.
    """
    global _splash_on_panel
    if pygame is None:
        raise RuntimeError("pygame is required for dsi_splash")
    windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
    if windowed or os.environ.get("DISPLAY"):
        if not pygame.get_init():
            pygame.init()
        screen = pygame.display.set_mode((width, height))
        _hide_cursor()
        return screen

    splash_running = boot_splash_service_active()
    if keep_splash and splash_running:
        hidden = _open_hidden_surface(width, height)
        if hidden is not None:
            _splash_on_panel = True
            return hidden

    configure_kmsdrm_env()
    if not pygame.get_init():
        pygame.init()
    try:
        if splash_running:
            request_display_handoff()
            wait_for_boot_splash_release()
        clear_display_handoff_request()
        screen = _open_fullscreen_surface(width, height)
        _hide_cursor()
        theme = theme_for_mode(reload_theme_from_prefs().theme_mode)
        draw_splash_frame(
            screen,
            mode=mode,
            theme=theme,
            elapsed=boot_animation_elapsed() if mode == SplashMode.BOOT else 0.0,
        )
        return screen
    except Exception:
        # Release pygame/DRM so systemd restart loops do not orphan /dev/dri/card*.
        if pygame.get_init():
            pygame.quit()
        raise


def paint_immediate(
    *,
    mode: SplashMode,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> tuple["pygame.Surface", tuple[int, int, int]]:
    """Open kmsdrm, paint one splash frame, return (screen, theme.bg). Caller keeps DRM."""
    if pygame is None:
        raise RuntimeError("pygame is required for dsi_splash")
    screen = acquire_browser_display(width=width, height=height, mode=mode)
    _hide_cursor()
    theme = theme_for_mode(reload_theme_from_prefs().theme_mode)
    draw_splash_frame(screen, mode=mode, theme=theme)
    return screen, theme.bg


def run_boot_animation(*, duration: float | None = None, debounce: bool = True) -> None:
    """Fullscreen boot splash until *duration* elapses or the process is killed."""
    if pygame is None:
        return
    if debounce and _recent_splash_debounce():
        paint_hold_black()
        return

    configure_kmsdrm_env()
    pygame.init()
    windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
    if windowed:
        screen = pygame.display.set_mode((DEFAULT_WIDTH, DEFAULT_HEIGHT))
    else:
        screen = _open_fullscreen_surface()
    _hide_cursor()
    theme = theme_for_mode(reload_theme_from_prefs().theme_mode)

    total = duration
    if total is None:
        env = os.environ.get("MPE_BOOT_SPLASH_SECONDS", "").strip()
        total = float(env) if env else BOOT_MAX_SECONDS
    total = max(BOOT_MIN_SECONDS, min(total, BOOT_MAX_SECONDS))

    start = time.monotonic()
    start_boot_animation_clock()
    clock = pygame.time.Clock()
    _mark_splash_ran()

    try:
        while True:
            elapsed = time.monotonic() - start
            draw_splash_frame(
                screen,
                mode=SplashMode.BOOT,
                theme=theme,
                elapsed=boot_animation_elapsed(),
            )
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return
            if duration is not None and elapsed >= duration:
                return
            if duration is None and elapsed >= total:
                # Hold final frame until systemd stops us (touch browser start).
                clock.tick(30)
                continue
            clock.tick(30)
    finally:
        pygame.quit()


def run_shutdown_animation(
    *,
    screen: "pygame.Surface | None" = None,
    hold_until_halt: bool = False,
) -> None:
    """Animated shutdown splash; reuse *screen* when called from the live browser."""
    if pygame is None:
        return
    owns_display = screen is None
    theme = theme_for_mode(reload_theme_from_prefs().theme_mode)

    if owns_display:
        configure_kmsdrm_env()
        pygame.init()
        windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
        if windowed:
            screen = pygame.display.set_mode((DEFAULT_WIDTH, DEFAULT_HEIGHT))
        else:
            screen = _open_fullscreen_surface()

    assert screen is not None
    _hide_cursor()
    windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
    if not windowed and not os.environ.get("DISPLAY"):
        stop_getty_tty1()

    start = time.monotonic()
    clock = pygame.time.Clock()
    _log_shutdown(f"shutdown splash started hold={hold_until_halt}")
    log_shutdown_event("shutdown_splash_hold_loop", hold_until_halt=hold_until_halt)
    # systemd halt/reboot path: hold until this unit is killed (TimeoutStopSec=infinity).
    # Do not exit on SIGTERM — that hands the panel back to a console or stale frame.
    if hold_until_halt:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)

    while True:
        elapsed = time.monotonic() - start
        if not hold_until_halt and elapsed >= SHUTDOWN_SECONDS:
            break
        draw_splash_frame(
            screen,
            mode=SplashMode.SHUTDOWN,
            theme=theme,
            elapsed=elapsed,
            subtitle=shutdown_subtitle(elapsed),
        )
        clock.tick(30)

    if not hold_until_halt:
        screen.fill((0, 0, 0))
        pygame.display.flip()
        if owns_display:
            pygame.quit()


def _run_systemctl(args: list[str], *, log_label: str) -> bool:
    """Run ``systemctl`` with sudo; log outcome to SHUTDOWN_LOG."""
    cmd = ["sudo", "systemctl", *args]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            err = (result.stderr or result.stdout or "").strip()
            _log_shutdown(f"{log_label} failed rc={result.returncode} {err}")
            return False
        _log_shutdown(f"{log_label} ok")
        return True
    except (OSError, subprocess.TimeoutExpired) as exc:
        _log_shutdown(f"{log_label} error: {exc}")
        return False


def start_shutdown_splash_service() -> bool:
    """Start the dedicated shutdown splash unit (Plymouth-like pattern).

    The splash runs in its own systemd unit ordered ``Before=systemd-poweroff.service``,
    not inside the patch browser process.
    """
    if shutdown_splash_disabled():
        _log_shutdown(f"skip {SHUTDOWN_SPLASH_UNIT} (MPE_SHUTDOWN_SKIP_SPLASH)")
        log_shutdown_event("shutdown_step_splash_service_skipped")
        return True
    log_shutdown_event("shutdown_step_splash_service_start")
    ok = _run_systemctl(
        ["start", SHUTDOWN_SPLASH_UNIT],
        log_label=f"systemctl start {SHUTDOWN_SPLASH_UNIT}",
    )
    log_shutdown_event("shutdown_step_splash_service_done", ok=ok)
    return ok


def request_system_power_action(power_action: str) -> bool:
    """Ask systemd to halt or reboot (kiosk pattern).

    Uses ``systemctl poweroff`` / ``systemctl reboot`` so systemd owns the
    shutdown transaction (see systemd.special(7)). Detached ``poweroff(8)`` from
    Python can fail silently and leave the UI running.
    """
    verb = "poweroff" if power_action == "shutdown" else "reboot"
    return _run_systemctl([verb], log_label=f"systemctl {verb}")


def release_display_for_shutdown(
    screen: "pygame.Surface | None" = None,
    *,
    theme=None,
) -> None:
    """Paint one shutdown frame and release kmsdrm before the splash unit starts.

    Without this, ``mpe-shutdown-splash`` can block up to ~12s retrying while the
    browser still holds DRM (``sys.exit`` from the power menu skips ``pygame.quit``).
    """
    log_shutdown_event("shutdown_step_release_display_begin")
    if pygame is None:
        log_shutdown_event("shutdown_step_release_display_no_pygame")
        return
    # Hide login prompt before releasing DRM — prevents console flash on tty1.
    stop_getty_tty1()
    skip_splash = shutdown_splash_disabled()
    if theme is None and not skip_splash:
        theme = theme_for_mode(reload_theme_from_prefs().theme_mode)
    if skip_splash:
        log_shutdown_event("shutdown_step_paint_shutdown_frame_skipped")
        if screen is not None and pygame.get_init():
            screen.fill((0, 0, 0))
            pygame.display.flip()
    elif screen is not None and pygame.get_init():
        log_shutdown_event("shutdown_step_paint_shutdown_frame")
        draw_splash_frame(
            screen,
            mode=SplashMode.SHUTDOWN,
            theme=theme,
        )
        leave_frame_on_panel(screen)
    if pygame.get_init():
        log_shutdown_event("shutdown_step_pygame_quit")
        pygame.quit()
    log_shutdown_event("shutdown_step_stop_boot_splash")
    stop_boot_splash_service(wait=False)
    clear_display_handoff_request()
    log_shutdown_event("shutdown_step_release_display_done")


def trigger_user_shutdown(power_action: str) -> bool:
    """UI-confirmed shutdown: splash unit first, then systemd poweroff/reboot.

    Call :func:`release_display_for_shutdown` from the browser **before** this so
    the splash unit can claim DRM immediately. Splash is held by
    ``mpe-shutdown-splash.service``, not an in-process pygame loop.
    """
    _log_shutdown(
        f"trigger_user_shutdown action={power_action} "
        f"skip_splash={shutdown_splash_disabled()}",
    )
    log_shutdown_event("shutdown_step_trigger_begin", action=power_action)
    stop_getty_tty1()
    stop_boot_splash_service(wait=False)
    splash_ok = start_shutdown_splash_service()
    log_shutdown_event(
        "shutdown_splash_started" if splash_ok else "shutdown_splash_failed",
        action=power_action,
    )
    log_shutdown_event("shutdown_step_request_power_action", action=power_action)
    power_ok = request_system_power_action(power_action)
    log_shutdown_event(
        "system_power_action",
        action=power_action,
        ok=power_ok,
    )
    if not splash_ok and not shutdown_splash_disabled():
        _log_shutdown("shutdown splash unit failed to start — poweroff may show console")
    log_shutdown_event("shutdown_step_trigger_done", action=power_action, ok=power_ok)
    return power_ok


def hold_shutdown_frame(*, screen: "pygame.Surface | None" = None) -> None:
    """Paint shutdown splash once and loop until systemd kills the process."""
    run_shutdown_animation(screen=screen, hold_until_halt=True)


def paint_hold_black() -> None:
    """Fill panel true black (fast path after debounced restart)."""
    if pygame is None:
        return
    configure_kmsdrm_env()
    pygame.init()
    try:
        windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
        if windowed:
            screen = pygame.display.set_mode((DEFAULT_WIDTH, DEFAULT_HEIGHT))
        else:
            screen = _open_fullscreen_surface()
        _hide_cursor()
        screen.fill((0, 0, 0))
        pygame.display.flip()
    finally:
        pygame.quit()


def _play_boot_ending(screen: "pygame.Surface", theme, *, on_framebuffer: bool) -> None:
    """The light fades and the logo fills back in: the app is ready behind it."""
    clock = pygame.time.Clock()
    started = time.monotonic()
    settle = 0.0
    while settle < 1.0:
        settle = min(1.0, (time.monotonic() - started) / BOOT_SETTLE_SECONDS)
        draw_splash_frame(
            screen,
            mode=SplashMode.BOOT,
            theme=theme,
            elapsed=boot_animation_elapsed(),
            settle=settle,
        )
        if on_framebuffer:
            _write_frame_to_panel(screen)
        clock.tick(30)


def run_hold_loop() -> None:
    """Hold branded boot frame until killed or display handoff is requested."""
    if pygame is None:
        sys.exit(0)
    clear_display_handoff_request()  # one left from an earlier start isn't for this one
    screen = _open_framebuffer_surface()
    on_framebuffer = screen is not None
    if screen is None:
        configure_kmsdrm_env()
        pygame.init()
        windowed = os.environ.get("MPE_TOUCH_WINDOWED") == "1"
        if windowed:
            screen = pygame.display.set_mode((DEFAULT_WIDTH, DEFAULT_HEIGHT))
        else:
            screen = _open_fullscreen_surface()
    _hide_cursor()
    theme = theme_for_mode(reload_theme_from_prefs().theme_mode)
    _mark_splash_ran()
    clock = pygame.time.Clock()
    hold_start = time.monotonic()
    start_boot_animation_clock()
    exiting = False

    def _request_exit(*_args: object) -> None:
        nonlocal exiting
        exiting = True

    signal.signal(signal.SIGTERM, _request_exit)
    signal.signal(signal.SIGINT, _request_exit)

    try:
        while not exiting and not display_handoff_requested():
            elapsed = time.monotonic() - hold_start
            if elapsed >= BOOT_HOLD_MAX_SECONDS:
                _log_shutdown(
                    f"boot hold exceeded {BOOT_HOLD_MAX_SECONDS:.0f}s, exiting splash",
                )
                break
            draw_splash_frame(
                screen,
                mode=SplashMode.BOOT,
                theme=theme,
                elapsed=boot_animation_elapsed(),
            )
            if on_framebuffer:
                _write_frame_to_panel(screen)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return
            clock.tick(30)
        if display_handoff_requested() and not exiting:
            _play_boot_ending(screen, theme, on_framebuffer=on_framebuffer)
        leave_frame_on_panel(screen)
    finally:
        pygame.quit()
        clear_display_handoff_request()
        print(f"dsi-splash: display released at {time.monotonic():.2f}s", file=sys.stderr)
