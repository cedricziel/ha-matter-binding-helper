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


def test_aggregate_unknown_states():
    agg = aggregate_states([state("unknown")])
    assert agg.available is True
    assert agg.is_on is None


def test_aggregate_onoff_only_lights_do_not_support_brightness():
    agg = aggregate_states([state("on", supported_color_modes=["onoff"])])
    assert agg.supports_brightness is False


# -- command fan-out -------------------------------------------------------------


def test_plan_turn_on_groups_by_domain_with_light_passthrough():
    calls = plan_service_calls(
        ["light.a", "switch.b", "light.c"],
        True,
        {"brightness": 128, "transition": 2, "effect": "ignored"},
    )
    assert calls == [
        (
            "light",
            "turn_on",
            {"entity_id": ["light.a", "light.c"], "brightness": 128, "transition": 2},
        ),
        ("switch", "turn_on", {"entity_id": ["switch.b"]}),
    ]


def test_plan_turn_off_keeps_transition_but_drops_brightness():
    calls = plan_service_calls(["light.a"], False, {"brightness": 10, "transition": 1})
    assert calls == [("light", "turn_off", {"entity_id": ["light.a"], "transition": 1})]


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
