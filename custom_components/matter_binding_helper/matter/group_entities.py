"""Pure logic behind the Matter group entities (issue #397).

Each Matter group managed by this integration is exposed as a Home Assistant
entity so it can be used from scenes and automations. The entity does not (yet)
send a real Matter groupcast: python-matter-server exposes no group/multicast
command API, and the controller is not itself a group member. Instead commands
fan out to the members' existing Matter entities and state is aggregated from
them, the same way HA's own light group works.

This module holds everything that can be tested without the HA entity platforms:
picking the entity domain for a group, resolving member endpoints to HA Matter
entities, aggregating member state and forwarding commands.
"""

from __future__ import annotations

import asyncio
import re
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from math import atan2, cos, degrees, radians, sin
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from ..const import CLUSTER_COLOR_CONTROL, CLUSTER_LEVEL_CONTROL, CLUSTER_ON_OFF

LIGHT_DOMAIN = "light"
SWITCH_DOMAIN = "switch"
MATTER_PLATFORM = "matter"

# Member entity domains each group entity domain controls, in preference order
# (used when one endpoint exposes entities in several domains).
MEMBER_DOMAINS: dict[str, tuple[str, ...]] = {
    LIGHT_DOMAIN: (LIGHT_DOMAIN, SWITCH_DOMAIN),
    SWITCH_DOMAIN: (SWITCH_DOMAIN, LIGHT_DOMAIN),
}

# Light service data passed through to light members; switches take none.
LIGHT_PASSTHROUGH_ATTRS = (
    "brightness",
    "color_temp_kelvin",
    "hs_color",
    "transition",
    "xy_color",
)

# Home Assistant color modes that Matter lights can use to report color.
COLOR_MODES = frozenset({"color_temp", "hs", "xy"})

# Defaults for limits that no member reports, the same as in HA's light group.
DEFAULT_MIN_COLOR_TEMP_KELVIN = 2000
DEFAULT_MAX_COLOR_TEMP_KELVIN = 6500

STATE_ON = "on"
STATE_OFF = "off"
STATE_UNAVAILABLE = "unavailable"
STATE_UNKNOWN = "unknown"

# HA Matter entity unique_id:
#   {fabric:016X}-{node:016X}-{postfix}-{endpoint}-{key}-{cluster}-{attribute}
# where postfix is "MatterNodeDevice" or e.g. "MatterBridgedNodeDevice-<ep>".
_MATTER_UNIQUE_ID_RE = re.compile(
    r"^(?P<fabric>[0-9A-Fa-f]{16})-(?P<node>[0-9A-Fa-f]{16})-"
    r"(?P<postfix>Matter[A-Za-z]+(?:-\d+)?)-(?P<endpoint>\d+)-"
)


def group_entity_domain(clusters: Iterable[int]) -> str | None:
    """Return the HA entity domain to expose a group as, or None if unsupported.

    The group's recorded clusters are the only type information Matter groups
    have: Level/Color control means lights, On/Off alone means plugs/switches.
    Untyped (legacy) groups are exposed as lights; the light entity forwards to
    switch members as well. Window-covering groups are not supported yet.
    """
    cluster_set = set(clusters)
    if not cluster_set:
        return LIGHT_DOMAIN
    if cluster_set & {CLUSTER_LEVEL_CONTROL, CLUSTER_COLOR_CONTROL}:
        return LIGHT_DOMAIN
    if CLUSTER_ON_OFF in cluster_set:
        return SWITCH_DOMAIN
    return None


def group_unique_id(group_id: int) -> str:
    """Stable unique_id of the entity for ``group_id``."""
    return f"group_{group_id}"


def parse_matter_unique_id(unique_id: str) -> tuple[int, int] | None:
    """Extract ``(node_id, endpoint_id)`` from a Matter entity unique_id."""
    match = _MATTER_UNIQUE_ID_RE.match(unique_id or "")
    if match is None:
        return None
    return int(match["node"], 16), int(match["endpoint"])


def resolve_member_entities(
    hass: HomeAssistant,
    members: Iterable[dict[str, int]],
    domains: tuple[str, ...],
) -> list[str]:
    """Map group members (node_id, endpoint_id) to HA Matter entity ids.

    Uses the entity registry only, so it works at startup before the Matter
    integration has restored states. Disabled entities are skipped. For each
    member the first matching domain in ``domains`` wins. Members without a
    matching entity are left out.
    """
    wanted = {(int(m["node_id"]), int(m["endpoint_id"])) for m in members}
    if not wanted:
        return []

    candidates: dict[tuple[int, int], dict[str, str]] = {}
    for entry in er.async_get(hass).entities.values():
        if entry.platform != MATTER_PLATFORM or entry.domain not in domains:
            continue
        if entry.disabled_by is not None:
            continue
        key = parse_matter_unique_id(entry.unique_id)
        if key is None or key not in wanted:
            continue
        # Keep the first entity per domain (sorted below for determinism).
        per_domain = candidates.setdefault(key, {})
        current = per_domain.get(entry.domain)
        if current is None or entry.entity_id < current:
            per_domain[entry.domain] = entry.entity_id

    resolved: list[str] = []
    for member in members:
        per_domain = candidates.get(
            (int(member["node_id"]), int(member["endpoint_id"]))
        )
        if not per_domain:
            continue
        for domain in domains:
            entity_id = per_domain.get(domain)
            if entity_id is not None:
                if entity_id not in resolved:
                    resolved.append(entity_id)
                break
    return resolved


@dataclass
class AggregatedState:
    """Group state derived from member states."""

    available: bool
    is_on: bool | None
    brightness: int | None
    supports_brightness: bool
    # The modes in COLOR_MODES that any member supports.
    supported_color_modes: set[str] = field(default_factory=set)
    # None if no member supports color. Otherwise the result of _pick_color_mode, which
    # can be "unknown".
    color_mode: str | None = None
    # Mean hue and saturation of the members that are on, or None if none report them.
    hs_color: tuple[float, float] | None = None
    # Mean x and y of the members that are on, or None if none report them.
    xy_color: tuple[float, float] | None = None
    # Mean color temperature of the members that are on, or None if none report it.
    color_temp_kelvin: int | None = None
    # The lowest limit that any member reports, or the default if none do.
    min_color_temp_kelvin: int = DEFAULT_MIN_COLOR_TEMP_KELVIN
    # The highest limit that any member reports, or the default if none do.
    max_color_temp_kelvin: int = DEFAULT_MAX_COLOR_TEMP_KELVIN


def _attribute_values(states: Iterable[Any], name: str) -> list[Any]:
    """Return all values of attribute ``name`` except None."""
    values = []
    for state in states:
        value = state.attributes.get(name)
        if value is not None:
            values.append(value)
    return values


def _mean_hs(colors: list[Any]) -> tuple[float, float] | None:
    """Average saturation directly and hue as an angle.

    >>> hue, saturation = _mean_hs([(350, 100), (20, 50)])
    >>> round(hue), saturation
    (5, 75.0)
    """
    if not colors:
        return None
    if len(colors) == 1:
        return tuple(colors[0])
    x = 0.0
    y = 0.0
    for hue, _ in colors:
        angle = radians(hue)
        x += cos(angle)
        y += sin(angle)
    saturation = statistics.fmean(saturation for _, saturation in colors)
    mean_hue = degrees(atan2(y, x))
    return mean_hue % 360, saturation


def _mean_xy(colors: list[Any]) -> tuple[float, float] | None:
    """Average x and y separately."""
    if not colors:
        return None
    mean_x = statistics.fmean(x for x, _ in colors)
    mean_y = statistics.fmean(y for _, y in colors)
    return mean_x, mean_y


def _rounded_mean(values: list[Any]) -> int | None:
    """Return the rounded mean, or None if there are no values."""
    if not values:
        return None
    return round(statistics.fmean(values))


def _pick_color_mode(on_states: list[Any], supported: set[str]) -> str | None:
    """Pick the group's color mode from the modes that its members report.

    - None if the group supports no color mode.
    - "unknown" if no member that is on reports a mode.
    - Otherwise the most common one, counting only "unknown" and supported modes.
      On a tie, the one that comes first in ``on_states``.
    - The alphabetically first supported mode if every reported mode is "brightness"
      or "onoff". HA raises if a color group reports one of those.
    """
    if not supported:
        return None
    reported = _attribute_values(on_states, "color_mode")
    if not reported:
        return STATE_UNKNOWN
    eligible = [m for m in reported if m in supported or m == STATE_UNKNOWN]
    if not eligible:
        return min(supported)
    return statistics.mode(eligible)


def aggregate_states(states: Iterable[Any]) -> AggregatedState:
    """Aggregate member ``State`` objects like HA's light group.

    - available if at least one member is available;
    - on if any member is on, off if no member is on but at least one is off, and
      unknown otherwise;
    - brightness and each color value are the average of what members report while on;
    - color modes are every mode in ``COLOR_MODES`` that any member supports, even while
      that member is unavailable.
    """
    present = [s for s in states if s is not None]
    available_states = [s for s in present if s.state != STATE_UNAVAILABLE]
    on_states = [s for s in available_states if s.state == STATE_ON]

    supported_color_modes: set[str] = set()
    for modes in _attribute_values(present, "supported_color_modes"):
        supported_color_modes |= COLOR_MODES.intersection(modes)

    is_on: bool | None
    if on_states:
        is_on = True
    elif any(s.state == STATE_OFF for s in available_states):
        is_on = False
    else:
        is_on = None

    supports_brightness = any(
        any(
            mode != "onoff"
            for mode in (s.attributes.get("supported_color_modes") or [])
        )
        for s in available_states
    )

    return AggregatedState(
        available=bool(available_states),
        is_on=is_on,
        brightness=_rounded_mean(_attribute_values(on_states, "brightness")),
        supports_brightness=supports_brightness,
        supported_color_modes=supported_color_modes,
        color_mode=_pick_color_mode(on_states, supported_color_modes),
        hs_color=_mean_hs(_attribute_values(on_states, "hs_color")),
        xy_color=_mean_xy(_attribute_values(on_states, "xy_color")),
        color_temp_kelvin=_rounded_mean(
            _attribute_values(on_states, "color_temp_kelvin")
        ),
        min_color_temp_kelvin=min(
            _attribute_values(present, "min_color_temp_kelvin"),
            default=DEFAULT_MIN_COLOR_TEMP_KELVIN,
        ),
        max_color_temp_kelvin=max(
            _attribute_values(present, "max_color_temp_kelvin"),
            default=DEFAULT_MAX_COLOR_TEMP_KELVIN,
        ),
    )


def plan_service_calls(
    entity_ids: Iterable[str], turn_on: bool, light_data: dict[str, Any] | None = None
) -> list[tuple[str, str, dict[str, Any]]]:
    """Return the ``(domain, service, data)`` calls that send a command to members.

    Each domain gets one call for all of its entities. On ``turn_on``, lights also get
    the ``LIGHT_PASSTHROUGH_ATTRS`` that are in ``light_data``. On ``turn_off``, they
    only get its ``transition``. Switches only get the on/off command.
    """
    service = "turn_on" if turn_on else "turn_off"
    light_attrs = LIGHT_PASSTHROUGH_ATTRS if turn_on else ("transition",)
    by_domain: dict[str, list[str]] = {}
    for entity_id in entity_ids:
        by_domain.setdefault(entity_id.split(".", 1)[0], []).append(entity_id)

    calls: list[tuple[str, str, dict[str, Any]]] = []
    for domain, ids in by_domain.items():
        data: dict[str, Any] = {"entity_id": ids}
        if domain == LIGHT_DOMAIN and light_data:
            for attr in light_attrs:
                if attr in light_data:
                    data[attr] = light_data[attr]
        calls.append((domain, service, data))
    return calls


async def async_forward_command(
    hass: HomeAssistant,
    entity_ids: Iterable[str],
    turn_on: bool,
    light_data: dict[str, Any] | None = None,
    context: Any = None,
) -> None:
    """Send the on/off command to all member entities at once."""
    calls = plan_service_calls(entity_ids, turn_on, light_data)
    if not calls:
        return
    await asyncio.gather(
        *(
            hass.services.async_call(
                domain, service, data, blocking=True, context=context
            )
            for domain, service, data in calls
        )
    )
