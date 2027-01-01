"""Unit tests for the Matter group entity logic (issue #397).

Covers domain selection, member resolution via the entity registry, state
aggregation, command fan-out, and the GroupStore change listener that drives
live entity creation/removal.
"""

import itertools
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.matter_binding_helper.const import (
    CLUSTER_COLOR_CONTROL,
    CLUSTER_LEVEL_CONTROL,
    CLUSTER_ON_OFF,
)
from custom_components.matter_binding_helper.matter import group_entities
from custom_components.matter_binding_helper.matter.group_entities import (
    MEMBER_DOMAINS,
    aggregate_states,
    async_forward_command,
    group_entity_domain,
    group_unique_id,
    parse_matter_unique_id,
    plan_service_calls,
    resolve_member_entities,
)
from custom_components.matter_binding_helper.matter.group_store import (
    GROUP_EVENT_CREATED,
    GROUP_EVENT_DELETED,
    GROUP_EVENT_UPDATED,
    GroupStore,
)

CLUSTER_WINDOW_COVERING = 0x0102
FABRIC = "A1B2C3D4E5F60718"


def matter_uid(node_id, endpoint_id, key="MatterLight", postfix="MatterNodeDevice"):
    return f"{FABRIC}-{node_id:016X}-{postfix}-{endpoint_id}-{key}-6-0"


def reg_entry(entity_id, unique_id, platform="matter", disabled_by=None):
    return SimpleNamespace(
        entity_id=entity_id,
        domain=entity_id.split(".", 1)[0],
        unique_id=unique_id,
        platform=platform,
        disabled_by=disabled_by,
    )


def patch_registry(*entries):
    registry = MagicMock()
    registry.entities = {e.entity_id: e for e in entries}
    return patch.object(group_entities.er, "async_get", return_value=registry)


def state(value, **attributes):
    return SimpleNamespace(state=value, attributes=attributes)


# -- domain selection ---------------------------------------------------------


@pytest.mark.parametrize(
    ("clusters", "expected"),
    [
        ([CLUSTER_ON_OFF, CLUSTER_LEVEL_CONTROL, CLUSTER_COLOR_CONTROL], "light"),
        ([CLUSTER_ON_OFF, CLUSTER_LEVEL_CONTROL], "light"),
        ([CLUSTER_ON_OFF], "switch"),
        ([], "light"),  # untyped legacy group
        ([CLUSTER_WINDOW_COVERING], None),  # covers: not supported yet
    ],
)
def test_group_entity_domain(clusters, expected):
    assert group_entity_domain(clusters) == expected


def test_group_unique_id_is_stable():
    assert group_unique_id(7) == "group_7"


# -- unique_id parsing ----------------------------------------------------------


def test_parse_matter_unique_id_node_device():
    assert parse_matter_unique_id(matter_uid(0x1A, 2)) == (0x1A, 2)


def test_parse_matter_unique_id_bridged_device():
    uid = matter_uid(5, 12, postfix="MatterBridgedNodeDevice-12")
    assert parse_matter_unique_id(uid) == (5, 12)


@pytest.mark.parametrize("uid", ["", "group_1", "not-a-matter-id", None])
def test_parse_matter_unique_id_rejects_foreign_ids(uid):
    assert parse_matter_unique_id(uid) is None


# -- member resolution ------------------------------------------------------------


def test_resolve_members_maps_node_endpoint_to_entities():
    members = [{"node_id": 3, "endpoint_id": 1}, {"node_id": 4, "endpoint_id": 1}]
    with patch_registry(
        reg_entry("light.kitchen", matter_uid(3, 1)),
        reg_entry("light.hall", matter_uid(4, 1)),
        reg_entry("light.other_endpoint", matter_uid(3, 2)),
        reg_entry("sensor.kitchen_power", matter_uid(3, 1, key="Power")),
    ):
        result = resolve_member_entities(MagicMock(), members, MEMBER_DOMAINS["light"])
    assert result == ["light.kitchen", "light.hall"]


def test_resolve_members_prefers_group_domain_and_falls_back():
    members = [{"node_id": 3, "endpoint_id": 1}, {"node_id": 9, "endpoint_id": 1}]
    with patch_registry(
        reg_entry("switch.plug_3", matter_uid(3, 1, key="MatterPlug")),
        reg_entry("light.lamp_3", matter_uid(3, 1)),
        reg_entry("switch.plug_9", matter_uid(9, 1, key="MatterPlug")),
    ):
        as_light = resolve_member_entities(
            MagicMock(), members, MEMBER_DOMAINS["light"]
        )
        as_switch = resolve_member_entities(
            MagicMock(), members, MEMBER_DOMAINS["switch"]
        )
    assert as_light == ["light.lamp_3", "switch.plug_9"]
    assert as_switch == ["switch.plug_3", "switch.plug_9"]


def test_resolve_members_skips_disabled_foreign_and_unknown():
    members = [{"node_id": 3, "endpoint_id": 1}, {"node_id": 8, "endpoint_id": 1}]
    with patch_registry(
        reg_entry("light.disabled", matter_uid(3, 1), disabled_by="user"),
        reg_entry("light.not_matter", matter_uid(3, 1), platform="hue"),
    ):
        result = resolve_member_entities(MagicMock(), members, MEMBER_DOMAINS["light"])
    assert result == []


def test_resolve_members_empty_group():
    assert resolve_member_entities(MagicMock(), [], ("light",)) == []


# -- state aggregation ----------------------------------------------------------


def test_aggregate_on_if_any_member_on_and_mean_brightness():
    agg = aggregate_states(
        [
            state("on", brightness=100, supported_color_modes=["brightness"]),
            state("on", brightness=200),
            state("off", brightness=None),
        ]
    )
    assert agg.available is True
    assert agg.is_on is True
    assert agg.brightness == 150
    assert agg.supports_brightness is True


def test_aggregate_all_off():
    agg = aggregate_states([state("off"), state("off")])
    assert agg.is_on is False
    assert agg.brightness is None
    assert agg.supports_brightness is False


def test_aggregate_ignores_unavailable_members():
    agg = aggregate_states([state("unavailable"), None, state("off")])
    assert agg.available is True
    assert agg.is_on is False


def test_aggregate_all_unavailable():
    agg = aggregate_states([state("unavailable"), None])
    assert agg.available is False
    assert agg.is_on is None


def test_aggregate_no_members():
    assert aggregate_states([]).available is False


def test_aggregate_is_off_when_members_are_off_and_unknown():
    assert aggregate_states([state("unknown"), state("off")]).is_on is False


def test_aggregate_unknown_states():
    agg = aggregate_states([state("unknown")])
    assert agg.available is True
    assert agg.is_on is None


def test_aggregate_onoff_only_lights_do_not_support_brightness():
    agg = aggregate_states([state("on", supported_color_modes=["onoff"])])
    assert agg.supports_brightness is False


def color_light(value="on", **attributes):
    """Return a full-color light state with any supplied attribute overrides."""
    merged = {
        "supported_color_modes": ["color_temp", "hs", "xy"],
        "min_color_temp_kelvin": 2200,
        "max_color_temp_kelvin": 6000,
        **attributes,
    }
    return state(value, **merged)


def test_aggregate_color_modes_are_the_union_of_the_members():
    agg = aggregate_states(
        [
            state("on", supported_color_modes=["brightness"]),
            state("on", supported_color_modes=["hs"], color_mode="hs"),
            state(
                "off",
                supported_color_modes=["color_temp"],
                min_color_temp_kelvin=2700,
                max_color_temp_kelvin=5000,
            ),
        ]
    )
    assert agg.supported_color_modes == {"color_temp", "hs"}
    assert agg.color_mode == "hs"
    assert agg.min_color_temp_kelvin == 2700
    assert agg.max_color_temp_kelvin == 5000


@pytest.mark.parametrize("mode", ["color_temp", "hs", "xy"])
def test_aggregate_falls_back_to_the_only_supported_color_mode(mode):
    dimmer = state("on", supported_color_modes=["brightness"], color_mode="brightness")
    agg = aggregate_states([dimmer, state("off", supported_color_modes=[mode])])
    assert agg.supported_color_modes == {mode}
    assert agg.color_mode == mode


def test_aggregate_color_is_the_mean_of_the_members_that_are_on():
    agg = aggregate_states(
        [
            color_light(color_mode="hs", hs_color=(350, 100), xy_color=(0.6, 0.3)),
            color_light(color_mode="hs", hs_color=(20, 50), xy_color=(0.4, 0.5)),
            color_light("off", hs_color=(180, 100), xy_color=(0.1, 0.1)),
        ]
    )
    assert agg.hs_color == pytest.approx((5, 75))
    assert agg.xy_color == pytest.approx((0.5, 0.4))


def test_aggregate_color_mean_counts_every_member():
    agg = aggregate_states(
        [
            color_light(hs_color=(0, 30), xy_color=(0.1, 0.1)),
            color_light(hs_color=(0, 30), xy_color=(0.1, 0.1)),
            color_light(hs_color=(90, 90), xy_color=(0.4, 0.7)),
        ]
    )
    assert agg.hs_color == pytest.approx((26.565, 50), abs=0.001)
    assert agg.xy_color == pytest.approx((0.2, 0.3))


def test_aggregate_wraps_a_negative_mean_hue():
    agg = aggregate_states(
        [color_light(hs_color=(300, 100)), color_light(hs_color=(340, 100))]
    )
    assert agg.hs_color == pytest.approx((320, 100))


def test_aggregate_averages_skip_members_that_do_not_report_the_value():
    agg = aggregate_states(
        [
            color_light(hs_color=(350, 100), xy_color=None),
            color_light(hs_color=None, xy_color=(0.4, 0.2)),
            color_light(color_temp_kelvin=3000),
            state("on", brightness=90),
            state("on", brightness=0),
        ]
    )
    assert agg.hs_color == (350, 100)
    assert agg.xy_color == (0.4, 0.2)
    assert agg.color_temp_kelvin == 3000
    assert agg.brightness == 45


def test_aggregate_color_temp_is_the_mean_of_the_members_that_are_on():
    agg = aggregate_states(
        [
            color_light(color_mode="color_temp", color_temp_kelvin=3000),
            color_light(color_mode="color_temp", color_temp_kelvin=3001),
            color_light(color_mode="color_temp", color_temp_kelvin=5002),
            color_light("off", color_temp_kelvin=6000),
        ]
    )
    assert agg.color_temp_kelvin == 3668


def test_aggregate_rounds_mean_brightness():
    agg = aggregate_states(
        [
            state("on", brightness=100),
            state("on", brightness=101),
            state("on", brightness=101),
        ]
    )
    assert agg.brightness == 101


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        (["hs", "color_temp", "color_temp"], "color_temp"),
        (["unknown"], "unknown"),
        (["hs", "unknown", "unknown"], "unknown"),
        (["unknown", "hs", "hs"], "hs"),
        (["brightness", "brightness", "hs"], "hs"),
        (["onoff", "onoff", "hs"], "hs"),
        (["hs", "xy"], "hs"),
        (["xy", "hs"], "xy"),
        (["unknown", "hs"], "unknown"),
        (["hs", "unknown"], "hs"),
    ],
)
def test_aggregate_picks_the_most_common_color_mode(reported, expected):
    states = []
    for mode in reported:
        states.append(color_light(color_mode=mode))
    assert aggregate_states(states).color_mode == expected


def test_aggregate_color_mode_ignores_members_that_are_off():
    off = color_light("off", color_mode="xy")
    assert aggregate_states([off]).color_mode == "unknown"
    assert aggregate_states([off, color_light(color_mode="hs")]).color_mode == "hs"


def test_aggregate_ignores_the_color_of_unavailable_members():
    unavailable = color_light(
        "unavailable",
        color_mode="xy",
        color_temp_kelvin=6000,
        hs_color=(180, 100),
        xy_color=(0.1, 0.1),
    )
    on = color_light(
        color_mode="hs", color_temp_kelvin=3000, hs_color=(20, 50), xy_color=(0.4, 0.3)
    )
    agg = aggregate_states([unavailable, on])
    assert agg.color_mode == "hs"
    assert agg.color_temp_kelvin == 3000
    assert agg.hs_color == (20, 50)
    assert agg.xy_color == (0.4, 0.3)


def test_aggregate_color_temp_range_covers_every_member():
    agg = aggregate_states(
        [
            color_light(min_color_temp_kelvin=2700, max_color_temp_kelvin=6500),
            color_light(min_color_temp_kelvin=2200, max_color_temp_kelvin=5000),
        ]
    )
    assert agg.min_color_temp_kelvin == 2200
    assert agg.max_color_temp_kelvin == 6500


def test_aggregate_color_mode_falls_back_when_only_a_brightness_member_is_on():
    agg = aggregate_states(
        [
            state("on", supported_color_modes=["brightness"], color_mode="brightness"),
            color_light("off"),
        ]
    )
    assert agg.color_mode == "color_temp"
    assert agg.hs_color is None
    assert agg.xy_color is None
    assert agg.color_temp_kelvin is None


def test_aggregate_color_mode_is_unknown_when_no_member_that_is_on_reports_one():
    agg = aggregate_states([state("on"), color_light("off")])
    assert agg.color_mode == "unknown"


def test_aggregate_single_member_keeps_its_exact_color():
    agg = aggregate_states([color_light(color_mode="hs", hs_color=(120.1, 33.3))])
    assert agg.hs_color == (120.1, 33.3)


def test_aggregate_defaults_each_missing_color_temp_limit():
    agg = aggregate_states([state("on", supported_color_modes=["hs"])])
    assert agg.min_color_temp_kelvin == 2000
    assert agg.max_color_temp_kelvin == 6500

    agg = aggregate_states([state("on", min_color_temp_kelvin=2700)])
    assert agg.min_color_temp_kelvin == 2700
    assert agg.max_color_temp_kelvin == 6500


@pytest.mark.parametrize(
    ("others", "available"),
    [
        ([], False),
        ([state("on", supported_color_modes=["brightness"])], True),
    ],
)
def test_aggregate_keeps_color_modes_of_unavailable_members(others, available):
    agg = aggregate_states([color_light("unavailable"), *others])
    assert agg.available is available
    assert agg.supported_color_modes == {"color_temp", "hs", "xy"}
    assert agg.min_color_temp_kelvin == 2200
    assert agg.max_color_temp_kelvin == 6000


@pytest.mark.parametrize("mode", ["brightness", "onoff"])
def test_aggregate_without_color_members_has_no_color_mode(mode):
    off = aggregate_states([state("off", supported_color_modes=[mode])])
    assert off.color_mode is None

    agg = aggregate_states([state("on", supported_color_modes=[mode], color_mode=mode)])
    assert agg.supported_color_modes == set()
    assert agg.color_mode is None


# -- command fan-out -------------------------------------------------------------


def test_plan_turn_on_groups_by_domain_with_light_passthrough():
    calls = plan_service_calls(
        ["light.a", "switch.b", "light.c"],
        True,
        {
            "brightness": 128,
            "hs_color": (240, 100),
            "transition": 2,
            "effect": "ignored",
        },
    )
    assert calls == [
        (
            "light",
            "turn_on",
            {
                "entity_id": ["light.a", "light.c"],
                "brightness": 128,
                "hs_color": (240, 100),
                "transition": 2,
            },
        ),
        ("switch", "turn_on", {"entity_id": ["switch.b"]}),
    ]


@pytest.mark.parametrize(
    "color",
    [
        {"color_temp_kelvin": 3000},
        {"hs_color": (240, 100)},
        {"xy_color": (0.3, 0.3)},
    ],
)
def test_plan_turn_on_passes_color_to_lights_only(color):
    calls = plan_service_calls(["light.a", "switch.b"], True, color)
    assert calls == [
        ("light", "turn_on", {"entity_id": ["light.a"], **color}),
        ("switch", "turn_on", {"entity_id": ["switch.b"]}),
    ]


@pytest.mark.parametrize("transition", [0, 2])
def test_plan_turn_off_keeps_only_transition(transition):
    calls = plan_service_calls(
        ["light.a"],
        False,
        {
            "brightness": 10,
            "color_temp_kelvin": 3000,
            "hs_color": (240, 100),
            "transition": transition,
            "xy_color": (0.3, 0.3),
        },
    )
    data = {"entity_id": ["light.a"], "transition": transition}
    assert calls == [("light", "turn_off", data)]


def test_plan_turn_off_without_a_transition():
    calls = plan_service_calls(["light.a"], False)
    assert calls == [("light", "turn_off", {"entity_id": ["light.a"]})]


def test_plan_turn_on_passes_a_transition_of_zero():
    calls = plan_service_calls(["light.a"], True, {"transition": 0})
    assert calls == [("light", "turn_on", {"entity_id": ["light.a"], "transition": 0})]


def test_plan_no_members():
    assert plan_service_calls([], True) == []


@pytest.mark.asyncio
async def test_forward_command_calls_all_domains_at_once():
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    ctx = object()

    await async_forward_command(
        hass, ["light.a", "switch.b"], True, {"brightness": 50}, context=ctx
    )

    hass.services.async_call.assert_any_await(
        "light",
        "turn_on",
        {"entity_id": ["light.a"], "brightness": 50},
        blocking=True,
        context=ctx,
    )
    hass.services.async_call.assert_any_await(
        "switch", "turn_on", {"entity_id": ["switch.b"]}, blocking=True, context=ctx
    )
    assert hass.services.async_call.await_count == 2


@pytest.mark.asyncio
async def test_forward_command_without_members_is_noop():
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    await async_forward_command(hass, [], False)
    hass.services.async_call.assert_not_awaited()


# -- group store change notifications ------------------------------------------


class FakeStore:
    def __init__(self):
        self.saved = None

    async def async_load(self):
        return self.saved

    async def async_save(self, data):
        self.saved = data


def make_group_store():
    counter = itertools.count(1)
    return GroupStore(
        MagicMock(), store=FakeStore(), key_factory=lambda: f"k{next(counter)}"
    )


@pytest.mark.asyncio
async def test_store_notifies_listeners_on_changes():
    store = make_group_store()
    await store.async_load()
    events = []
    unsub = store.async_add_listener(lambda ev, gid: events.append((ev, gid)))

    rec = await store.async_create_group(None, "Kitchen", [CLUSTER_ON_OFF])
    await store.async_add_member(rec.group_id, 3, 1)
    await store.async_add_member(rec.group_id, 3, 1)  # idempotent: no event
    await store.async_remove_member(rec.group_id, 3, 1)
    await store.async_delete_group(rec.group_id)
    await store.async_delete_group(rec.group_id)  # already gone: no event

    gid = rec.group_id
    assert events == [
        (GROUP_EVENT_CREATED, gid),
        (GROUP_EVENT_UPDATED, gid),
        (GROUP_EVENT_UPDATED, gid),
        (GROUP_EVENT_DELETED, gid),
    ]

    unsub()
    await store.async_create_group(None, "Hall")
    assert len(events) == 4


@pytest.mark.asyncio
async def test_store_listener_errors_do_not_break_mutations():
    store = make_group_store()
    await store.async_load()

    def boom(_ev, _gid):
        raise RuntimeError("listener bug")

    store.async_add_listener(boom)
    rec = await store.async_create_group(None, "Kitchen")
    assert store.get_group(rec.group_id) is not None
