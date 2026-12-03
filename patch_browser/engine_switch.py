"""The one authority for "should engine X run now?" (engines: sampler, looper).

Every consumer asks here and none re-derives the answer: the unit gate
(`scripts/engine-gate.sh`), the watchdogs, the router, the restart and deploy
scripts, the status screens, the touch UI. `RULES` is a total mapping from
(engine, owner choice, provisioned) to a `Decision`; a missing row stops the
import, so a new engine or choice cannot ship half-decided.

Inputs
  owner choice   the owner's switch file, `engine=on|off` lines. A legacy bare
                 `engine` line means off. An engine with no (valid) line takes
                 its entry in `DEFAULTS`.
  provisioned    whether the unit has what it needs. The sampler needs
                 `MPE_SAMPLER` (process environment, else the appliance env
                 file); the looper always has it.

Not this question: whether an APC is plugged in (`apc_presence`), and the
`MPE_LOOPER_ENABLED` guard (a different thing, shown as `guard=`).

A garbled line or an unknown name is "no owner choice", so the defaults apply.
A file that exists but cannot be read leaves the engine on (fail-open) and says
so on stderr. Nothing here raises into a caller.

Published answer
  Shell loops cannot afford a fork per cycle and must not carry the rules, so
  this module PUBLISHES its resolved decisions (`publish`): one
  `engine=<decision>` line per engine (the `Decision` values) in
  `engines.state` under the run directory, written atomically whenever the
  owner's choice is set and whenever the authority is asked from the command
  line (the unit gate does that at every engine start and at boot). A reader of
  that file applies no default, grammar or provisioning rule of its own, and an
  absent or unreadable file means "run" (fail-open) and "unknown" in status.

The switch file lives in the appliance user's home, resolved from the account
rather than `$HOME`, so units that run as root read the same file the touch UI
writes. `python3 -m patch_browser.engine_switch` is the command line.
"""

from __future__ import annotations

import enum
import os
import pwd
import re
import sys
import tempfile
from pathlib import Path
from typing import Mapping

#: The engine names, defined once, here: every other module imports them. Surge
#: is not in `ENGINES` because it has no owner Off switch.
ENGINE_SURGE = "surge"
ENGINE_SAMPLER = "sampler"
ENGINE_LOOPER = "looper"
ENGINES = (ENGINE_SAMPLER, ENGINE_LOOPER)

ON = "on"
OFF = "off"
CHOICES = (ON, OFF)

#: What an engine does when the owner has made no choice.
DEFAULTS: Mapping[str, str] = {ENGINE_SAMPLER: ON, ENGINE_LOOPER: OFF}


class Decision(str, enum.Enum):
    RUN = "run"
    OFF_OWNER = "off-owner"
    #: Off because no owner choice exists and the engine's default is off. Not in
    #: RULES: `decide` derives it from an OFF_OWNER row when the choice is a default.
    OFF_DEFAULT = "off-default"
    OFF_UNPROVISIONED = "off-unprovisioned"


RULES: Mapping[tuple[str, str, bool], Decision] = {
    (ENGINE_SAMPLER, ON, True): Decision.RUN,
    (ENGINE_SAMPLER, ON, False): Decision.OFF_UNPROVISIONED,
    (ENGINE_SAMPLER, OFF, True): Decision.OFF_OWNER,
    (ENGINE_SAMPLER, OFF, False): Decision.OFF_OWNER,
    (ENGINE_LOOPER, ON, True): Decision.RUN,
    (ENGINE_LOOPER, ON, False): Decision.OFF_UNPROVISIONED,
    (ENGINE_LOOPER, OFF, True): Decision.OFF_OWNER,
    (ENGINE_LOOPER, OFF, False): Decision.OFF_OWNER,
}

#: The units each engine owns, in start order (stop is the reverse). The
#: session starts from udev when an APC appears; it is listed so the owner's
#: off stops it and the gate holds it.
UNITS: Mapping[str, tuple[str, ...]] = {
    ENGINE_SAMPLER: ("mpe-sampler",),
    ENGINE_LOOPER: ("mpe-sooperlooper", "mpe-looper-session"),
}


#: Always runs, whatever either engine's state: besides the looper it repairs the
#: CPU governor and Surge's live path. It is not an engine, so no switch gates it;
#: it is named here so no installer or caller spells it a second time.
WATCHDOG_UNIT = "sl-watchdog"


def _require_total() -> None:
    wanted = {(e, c, p) for e in ENGINES for c in CHOICES for p in (True, False)}
    missing = wanted - set(RULES)
    extra = set(RULES) - wanted
    if missing or extra:
        raise RuntimeError(f"engine_switch.RULES is not total: missing={sorted(missing)} extra={sorted(extra)}")
    if set(DEFAULTS) != set(ENGINES) or not set(DEFAULTS.values()) <= set(CHOICES):
        raise RuntimeError("engine_switch.DEFAULTS must give every engine on or off")
    if set(UNITS) != set(ENGINES) or not all(UNITS.values()):
        raise RuntimeError("engine_switch.UNITS must list units for every engine")


_require_total()

EXIT_RUN = 0
EXIT_OFF = 10
EXIT_ERROR = 2

_FILE_NAME = ".patch_browser_engines_off"
_PUBLISHED_NAME = "engines.state"
_APPLIANCE_ENV = "/etc/mpe/mpe.env"
_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


def _appliance_env_value(key: str, env: Mapping[str, str]) -> str:
    """`key` from the process environment, else from the appliance env file that
    systemd loads as EnvironmentFile. That file has no `export` lines, so a shell
    that sourced it hands its children nothing: ssh one-shots, mpe-cli and
    hand-run scripts must see what a unit sees. Last line wins, as in systemd."""
    if env.get(key):
        return env[key]
    value = ""
    try:
        for line in Path(env.get("MPE_APPLIANCE_ENV_FILE", _APPLIANCE_ENV)).read_text().splitlines():
            if line.startswith(f"{key}="):
                value = line.split("=", 1)[1].strip().strip("\"'")
    except (OSError, UnicodeDecodeError):
        pass
    return value


def _appliance_home(env: Mapping[str, str]) -> Path:
    """MPE_HOME, else the appliance user's home from the account database,
    else the process's own home. Root units resolve the same file this way."""
    if env.get("MPE_HOME"):
        return Path(env["MPE_HOME"])
    user = _appliance_env_value("MPE_PI_USER", env)
    if user and _USER_RE.match(user):
        try:
            return Path(pwd.getpwnam(user).pw_dir)
        except KeyError:
            pass
    return Path.home()


def appliance_home(env: Mapping[str, str] | None = None) -> Path:
    """The appliance user's home: the one rule for where per-device state lives,
    shared with every other store that must be found by a root caller too."""
    return _appliance_home(os.environ if env is None else env)


def resolve_off_file(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("MPE_ENGINES_OFF_FILE"):
        return Path(env["MPE_ENGINES_OFF_FILE"])
    return _appliance_home(env) / _FILE_NAME


OFF_FILE = resolve_off_file()


def resolve_published_file(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("MPE_ENGINES_STATE_FILE"):
        return Path(env["MPE_ENGINES_STATE_FILE"])
    return Path(env.get("MPE_RUN_DIR") or "/run/mpe") / _PUBLISHED_NAME


_warned_unreadable: set[str] = set()


def _read_owner_file(path: Path | None) -> tuple[str, bool]:
    """(text, unreadable). Absent is ("", False): no choice made. A file that is
    there but cannot be read is ("", True): the owner may well have chosen."""
    target = path or OFF_FILE
    try:
        return target.read_text(encoding="utf-8"), False
    except FileNotFoundError:
        return "", False
    except (OSError, UnicodeDecodeError):
        return "", True


def owner_choices(path: Path | None = None) -> dict[str, str]:
    """Engine -> `on`/`off` for the engines the file has a valid line for.

    `engine=on|off`, or a bare `engine` (the legacy form) meaning off. Later
    lines win. Anything else on a line is ignored."""
    text, _ = _read_owner_file(path)
    choices: dict[str, str] = {}
    for raw in text.split("\n"):
        line = raw.strip(" \t\r")
        name, sep, value = line.partition("=")
        name, value = name.strip(" \t"), value.strip(" \t")
        if name not in ENGINES:
            continue
        if not sep:
            choices[name] = OFF
        elif value in CHOICES:
            choices[name] = value
    return choices


def owner_choice(engine: str, path: Path | None = None) -> str:
    """The owner's switch for an engine, or its default when there is none.

    A file that is there but unreadable is not "no choice": the engine is left
    ON, as the fail-open gate intends, so a restore that left the file
    unreadable cannot turn a running engine off silently."""
    _, unreadable = _read_owner_file(path)
    choices = {} if unreadable else owner_choices(path)
    if engine in choices:
        return choices[engine]
    if unreadable:
        if engine not in _warned_unreadable:
            _warned_unreadable.add(engine)
            print(f"engine_switch: owner file unreadable, leaving {engine} on", file=sys.stderr)
        return ON
    return DEFAULTS[engine]


def provisioned(engine: str, env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    if engine == ENGINE_SAMPLER:
        return (_appliance_env_value("MPE_SAMPLER", env).strip() or "0") != "0"
    return True


def decide(engine: str, path: Path | None = None, env: Mapping[str, str] | None = None) -> Decision:
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}")
    decision = RULES[(engine, owner_choice(engine, path), provisioned(engine, env))]
    if decision is Decision.OFF_OWNER and engine not in owner_choices(path) and not _read_owner_file(path)[1]:
        return Decision.OFF_DEFAULT
    return decision


def is_off(engine: str, path: Path | None = None) -> bool:
    """True when the owner's switch (or the default) says off. An engine that
    is on but not provisioned is not "off" here: the owner has not turned it off."""
    return owner_choice(engine, path) == OFF


def off_engines(path: Path | None = None) -> frozenset[str]:
    return frozenset(e for e in ENGINES if is_off(e, path))


def off_stamp(path: Path | None = None) -> int | None:
    """What a cheap change check compares: the file's mtime, None when absent.
    A stat, never a fork, so periodic loops may call it every cycle."""
    try:
        return (path or OFF_FILE).stat().st_mtime_ns
    except OSError:
        return None


class CachedDecision:
    """`decide` that rereads the file only when its mtime moves. For loops."""

    def __init__(self, engine: str, path: Path | None = None, env: Mapping[str, str] | None = None) -> None:
        self.engine, self.path, self.env = engine, path, env
        self._stamp: object = object()
        self._decision = Decision.RUN

    def decision(self) -> Decision:
        stamp = off_stamp(self.path)
        if stamp != self._stamp:
            self._stamp = stamp
            self._decision = decide(self.engine, self.path, self.env)
        return self._decision

    def running(self) -> bool:
        return self.decision() is Decision.RUN


def set_off(engine: str, off: bool, path: Path | None = None) -> bool:
    """Record the owner's choice, on or off (atomic: temp file + rename). The
    choice is written explicitly either way: `on` must beat a default of off.

    Returns whether the published answer was refreshed too (True for an explicit
    `path`, which publishes nothing). A False means the choice is saved but
    shell readers still hold the old answer: the caller must say so.

    Refuses (OSError) when the file is there but cannot be read: rewriting it
    from nothing would drop the other engine's choice."""
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}")
    target = path or OFF_FILE
    if _read_owner_file(target)[1]:
        raise OSError(f"owner file {target} exists but cannot be read; not rewriting it")
    choices = owner_choices(target)
    choices[engine] = OFF if off else ON
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{name}={choices[name]}\n" for name in ENGINES if name in choices))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise
    return publish() if path is None else True


def publish(state_path: Path | None = None, owner_path: Path | None = None,
            env: Mapping[str, str] | None = None) -> bool:
    """Write every engine's resolved decision where shell readers look (atomic).
    False when it could not be written: a reader then finds the old file or
    none, and fails open. Never raises.

    What is published is the appliance's answer, never the caller's view of it:
    a caller's own `MPE_SAMPLER` is ignored (provisioning comes from the
    appliance env file), and a caller that redirects the inputs (another owner
    file or env file) publishes nothing unless it also redirects the output,
    so a test or a one-off run cannot overwrite what the shell loops read."""
    env = os.environ if env is None else env
    redirected_inputs = bool(owner_path or env.get("MPE_ENGINES_OFF_FILE") or env.get("MPE_APPLIANCE_ENV_FILE"))
    redirected_output = bool(state_path or env.get("MPE_ENGINES_STATE_FILE") or env.get("MPE_RUN_DIR"))
    if redirected_inputs and not redirected_output:
        return False
    target = state_path or resolve_published_file(env)
    canonical = {k: v for k, v in env.items() if k != "MPE_SAMPLER"}
    try:
        body = "".join(f"{e}={decide(e, owner_path, canonical).value}\n" for e in ENGINES)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(body)
            os.chmod(tmp, 0o644)
            os.replace(tmp, target)
        except Exception:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError:
        return False
    return True


def _publish_or_warn() -> bool:
    """`publish`, saying so on stderr (the journal, for the unit gate) when the
    answer could not be written: loops then read an old file or none."""
    ok = publish()
    if not ok:
        print(f"engine_switch: published answer not written ({resolve_published_file()}); "
              "shell loops keep the old answer or fail open", file=sys.stderr)
    return ok


def start_order(engine: str) -> tuple[str, ...]:
    return UNITS[engine]


def stop_order(engine: str) -> tuple[str, ...]:
    return tuple(reversed(UNITS[engine]))


def apply_argv(engine: str, on: bool, verb: str | None = None) -> list[list[str]]:
    """The privileged commands that make the running state match the switch:
    one batched `systemctl` (`start` for on, `stop` for off, or `verb`).
    Always `sudo -n`: a prompt would hang a UI thread or an ssh session."""
    units = [f"{u}.service" for u in (start_order(engine) if on else stop_order(engine))]
    return [["sudo", "-n", "systemctl", verb or ("start" if on else "stop"), *units]]


def describe(engine: str, path: Path | None = None, env: Mapping[str, str] | None = None) -> dict[str, str]:
    choice = owner_choice(engine, path)
    explicit = engine in owner_choices(path)
    unreadable = _read_owner_file(path)[1]
    decision = decide(engine, path, env)
    source = "unknown" if unreadable else ("owner" if explicit else "default")
    if decision is Decision.OFF_UNPROVISIONED:
        reason = "not provisioned on this unit"
    elif decision is Decision.OFF_OWNER:
        reason = "switched off by owner"
    elif decision is Decision.OFF_DEFAULT:
        reason = "off by default (no owner choice)"
    elif unreadable:
        reason = "left on: owner file unreadable"
    else:
        reason = "switched on by owner" if explicit else "on by default (no owner choice)"
    return {"engine": engine, "decision": decision.value, "choice": choice,
            "source": source, "reason": reason}


def main(argv: list[str]) -> int:
    usage = "usage: engine_switch (check <engine> | publish | provisioned <engine> | show | set <engine> on|off | units <engine> | all-units | watchdog-unit | off-units | apply <engine> on|off)"
    if not argv:
        print(usage, file=sys.stderr)
        return EXIT_ERROR
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "check" and len(rest) == 1:
            info = describe(rest[0])
            _publish_or_warn()
            print(f"engine={info['engine']} decision={info['decision']} reason={info['reason']}")
            return EXIT_RUN if info["decision"] == Decision.RUN.value else EXIT_OFF
        if cmd == "publish" and not rest:
            return EXIT_RUN if _publish_or_warn() else EXIT_ERROR
        if cmd == "provisioned" and len(rest) == 1:
            return EXIT_RUN if provisioned(rest[0]) else EXIT_OFF
        if cmd == "show" and not rest:
            _publish_or_warn()
            for engine in ENGINES:
                info = describe(engine)
                print(f"{engine}={info['decision']} source={info['source']}")
            print(f"file={OFF_FILE}")
            return EXIT_RUN
        if cmd in ("set", "apply") and len(rest) == 2 and rest[1] in CHOICES:
            engine, on = rest[0], rest[1] == ON
            published = set_off(engine, not on)
            if not published:
                print(f"engine_switch: {engine} choice saved, but the published answer could not be "
                      f"written ({resolve_published_file()}); shell readers keep the old one until "
                      "an engine unit next starts", file=sys.stderr)
            if cmd == "apply":
                import subprocess

                for command in apply_argv(engine, on):
                    code = subprocess.run(command, check=False).returncode
                    if code:
                        return code
            return EXIT_RUN if published else EXIT_ERROR
        if cmd == "off-units" and not rest:
            print("\n".join(f"{u}\t{describe(e)['reason']}" for e in ENGINES
                             if decide(e) is not Decision.RUN for u in start_order(e)))
            return EXIT_RUN
        if cmd == "watchdog-unit" and not rest:
            print(WATCHDOG_UNIT)
            return EXIT_RUN
        if cmd == "all-units" and not rest:
            print("\n".join(u for e in ENGINES for u in start_order(e)))
            return EXIT_RUN
        if cmd == "units" and len(rest) == 1 and rest[0] in ENGINES:
            print("\n".join(start_order(rest[0])))
            return EXIT_RUN
    except (ValueError, KeyError, OSError) as exc:
        print(f"engine_switch: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(usage, file=sys.stderr)
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
