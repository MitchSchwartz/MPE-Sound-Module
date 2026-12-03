"""The engines the browser has, in tab order.

Adding an engine is a provider class (`engine_provider.EngineProvider`: its
slot, session, mixer controls, Settings row, activation) and one line below.
The browser builds its sessions, slots, right panel and Settings rows from this
list; nothing else names an engine.
"""

from __future__ import annotations

from patch_browser.engine_provider import LooperSwitch, SurgeProvider
from patch_browser.sampler_provider import SamplerProvider

PROVIDERS: list[type] = [
    SurgeProvider,
    SamplerProvider,
]

#: Engines with a Settings switch but no tab, after the providers' own rows.
SWITCHES: list[type] = [
    LooperSwitch,
]


def build_switches(host) -> dict[str, object]:
    return {cls.engine: cls.build(host) for cls in SWITCHES}


def build_providers(host) -> dict[str, object]:
    return {cls.engine: cls.build(host) for cls in PROVIDERS}
