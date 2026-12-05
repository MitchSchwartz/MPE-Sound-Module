"""The engines the browser has, in tab order.

Adding an engine is a provider class (`engine_provider.EngineProvider`: its
slot, session, mixer controls, Settings row, activation) and one line below.
The browser builds its sessions, slots, right panel and Settings rows from this
list; nothing else names an engine.
"""

from __future__ import annotations

from patch_browser.engine_provider import LooperSwitch, SurgeProvider
from patch_browser.sampler_provider import SamplerBProvider, SamplerProvider

PROVIDERS: list[type] = [
    SurgeProvider,
    SamplerProvider,
    SamplerBProvider,
]

#: Engines with a Settings switch but no tab, after the providers' own rows.
SWITCHES: list[type] = [
    LooperSwitch,
]


def build_switches(host) -> dict[str, object]:
    return {cls.engine: cls.build(host) for cls in SWITCHES}


def build_providers(host) -> dict[str, object]:
    """In tab order. `host.providers` is the dict while it fills, so a provider
    that builds on an earlier one (Sampler B on Sampler A) can find it."""
    built: dict[str, object] = {}
    host.providers = built
    for cls in PROVIDERS:
        built[cls.engine] = cls.build(host)
    return built
