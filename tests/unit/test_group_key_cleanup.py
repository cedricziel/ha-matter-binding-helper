"""Device-less tests for group key cleanup (issue #323).

Removing a member or deleting a group used to leave the node's GroupKeyMap entry
and key set behind, so after a few add/remove cycles the device ran out of
key-set slots and AddGroup provisioning failed with RESOURCE_EXHAUSTED (137).
These tests drive the real group flows against the fake Matter client, which
simulates a small key-set table.
"""

import itertools
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from matter_server.common.errors import NodeNotExists

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter.group_keys import (
    cleanup_stale_group_keys,
    is_resource_exhausted,
    parse_key_set_indices,
    removable_key_sets,
    remove_group_key,
)
from custom_components.matter_binding_helper.matter.group_store import (
    _GROUP_STORE_KEY,
    GroupStore,
)
from custom_components.matter_binding_helper.matter.groups import (
    add_to_group,
    cleanup_group_keys,
    create_group,
    delete_group,
    get_groups,
    remove_from_group,
)

from .fake_matter import (
    FakeMatterClient,
    FakeStatusError,
    KeySetWrite,
    patch_group_commands,
)

NODE = 1
OTHER = 2


class _MemStore:
    def __init__(self):
        self.saved = None

    async def async_load(self):
        return self.saved

    async def async_save(self, data):
        self.saved = data


@pytest.fixture
def fake(monkeypatch):
    patch_group_commands(monkeypatch)
    return FakeMatterClient(node_ids=(NODE, OTHER))


@pytest.fixture
def hass(fake):
    counter = itertools.count(1)
    store = GroupStore(
        MagicMock(), store=_MemStore(), key_factory=lambda: f"{next(counter):032x}"
    )
    hass = MagicMock()
    hass.data = {
        DOMAIN: {
            "e1": {"connection": SimpleNamespace(client=fake)},
            _GROUP_STORE_KEY: store,
        }
    }
    hass.config_entries.async_entries = lambda domain: []  # live mode
    return hass


def _store(hass) -> GroupStore:
    return hass.data[DOMAIN][_GROUP_STORE_KEY]


# --- pure helpers -----------------------------------------------------------


def test_is_resource_exhausted_detects_status_and_message():
    assert is_resource_exhausted(FakeStatusError(0x89, "Resource exhausted"))
    assert is_resource_exhausted(
        Exception("Group key provisioning failed: Resource exhausted (code 137)")
    )
    assert not is_resource_exhausted(FakeStatusError(0x87, "Constraint error"))
    assert not is_resource_exhausted(Exception("timeout"))


def test_parse_key_set_indices_shapes():
    assert parse_key_set_indices({"groupKeySetIDs": [0, 256]}) == [0, 256]
    assert parse_key_set_indices({"0": [0, 257]}) == [0, 257]
    assert parse_key_set_indices([0, 258]) == [0, 258]
    assert parse_key_set_indices(SimpleNamespace(groupKeySetIDs=[1])) == [1]
    assert parse_key_set_indices(None) is None


def test_removable_key_sets_protects_shared_and_ipk():
    remaining = [{"groupId": 5, "groupKeySetID": 0x100}]
    assert removable_key_sets({0, 0x100, 0x101}, remaining) == [0x101]


# --- member removal / group deletion ----------------------------------------


@pytest.mark.asyncio
async def test_remove_member_cleans_key_map_and_key_set(hass, fake):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    assert fake.group_key_map(NODE) == [(1, 0x100)]
    assert fake.key_sets[NODE] == {0, 0x100}

    result = await remove_from_group(hass, 1, NODE, 1)

    assert result.success, result.message
    assert fake.group_key_map(NODE) == []
    assert fake.key_sets[NODE] == {0}
    assert fake.group_table[NODE][1] == set()


@pytest.mark.asyncio
async def test_add_remove_cycles_do_not_exhaust_key_sets(hass, fake):
    """Issue #323 repro: add, remove/delete, re-add over and over."""
    for cycle in range(5):
        created = await create_group(hass, None, f"G{cycle}")
        gid = created.group_id
        added = await add_to_group(hass, gid, NODE, 1)
        assert added.success, added.message
        if cycle % 2:
            assert (await remove_from_group(hass, gid, NODE, 1)).success
        assert (await delete_group(hass, gid)).success
        assert fake.key_sets[NODE] == {0}
        assert fake.group_key_map(NODE) == []


@pytest.mark.asyncio
async def test_remove_one_endpoint_keeps_key_for_other_endpoint(hass, fake):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    assert (await add_to_group(hass, 1, NODE, 2)).success

    assert (await remove_from_group(hass, 1, NODE, 1)).success

    # Endpoint 2 is still a member and needs the key.
    assert fake.group_key_map(NODE) == [(1, 0x100)]
    assert fake.key_sets[NODE] == {0, 0x100}


@pytest.mark.asyncio
async def test_remove_member_keeps_key_set_shared_with_other_group(hass, fake):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    # Another group on the same fabric maps to the same key set.
    fake.set_group_key_map(NODE, [(1, 0x100), (7, 0x100)])

    assert (await remove_from_group(hass, 1, NODE, 1)).success

    assert fake.group_key_map(NODE) == [(7, 0x100)]
    assert fake.key_sets[NODE] == {0, 0x100}  # still referenced by group 7


@pytest.mark.asyncio
async def test_remove_deleted_node_drops_member(hass, fake, monkeypatch):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    send = AsyncMock(side_effect=NodeNotExists(f"Node {NODE} does not exist"))
    read = AsyncMock(side_effect=NodeNotExists(f"Node {NODE} does not exist"))
    monkeypatch.setattr(fake, "send_device_command", send)
    monkeypatch.setattr(fake, "read_attribute", read)

    result = await remove_from_group(hass, 1, NODE, 1)

    assert result.success, result.message
    assert (await get_groups(hass))[0].members == []
    # No key cleanup: the client sent only RemoveGroup and didn't read GroupKeyMap.
    send.assert_awaited_once()
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_remove_offline_node_keeps_member(hass, fake, monkeypatch):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    send = AsyncMock(side_effect=Exception(f"Node {NODE} is not (yet) available."))
    monkeypatch.setattr(fake, "send_device_command", send)

    result = await remove_from_group(hass, 1, NODE, 1)

    assert result.success is False
    assert result.error_code == "device_error"
    assert (await get_groups(hass))[0].members == [{"node_id": NODE, "endpoint_id": 1}]


@pytest.mark.asyncio
async def test_delete_group_cleans_every_member_node(hass, fake):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    assert (await add_to_group(hass, 1, OTHER, 1)).success

    assert (await delete_group(hass, 1)).success

    for node in (NODE, OTHER):
        assert fake.group_key_map(node) == []
        assert fake.key_sets[node] == {0}
        assert fake.group_table[node][1] == set()


@pytest.mark.asyncio
async def test_remove_group_key_never_removes_ipk(hass, fake):
    fake.set_group_key_map(NODE, [(1, 0)])

    result = await remove_group_key(hass, NODE, 1, key_set_id=0)

    assert result.success, result.message
    assert fake.group_key_map(NODE) == []
    assert 0 in fake.key_sets[NODE]
    removes = [c for _, _, c in fake.commands if type(c).__name__ == "KeySetRemove"]
    assert removes == []


# --- self-healing provisioning ----------------------------------------------


@pytest.mark.asyncio
async def test_exhausted_key_sets_are_garbage_collected_and_retried(hass, fake):
    """A node with key sets leaked by pre-fix group removals self-heals."""
    # Leaked state: a deleted group (99) still mapped to 0x1FF, plus an orphan
    # key set (0x1FE) nothing references. The table (3 slots) is full.
    fake.key_sets[NODE] = {0, 0x1FE, 0x1FF}
    fake.set_group_key_map(NODE, [(99, 0x1FF)])
    fake.group_table[NODE] = {99: {1}}

    await create_group(hass, 1, "Lights")
    result = await add_to_group(hass, 1, NODE, 1)

    assert result.success, result.message
    assert fake.key_sets[NODE] == {0, 0x100}
    assert fake.group_key_map(NODE) == [(1, 0x100)]
    assert fake.group_table[NODE][99] == set()  # dead group removed from ep 1
    writes = [c for _, _, c in fake.commands if isinstance(c, KeySetWrite)]
    assert len(writes) == 2  # first attempt + one retry


@pytest.mark.asyncio
async def test_exhaustion_gc_keeps_live_groups_and_their_key_sets(hass, fake):
    fake.max_key_sets = 2  # IPK + one group
    await create_group(hass, 1, "Lights")
    await create_group(hass, 2, "Fans")
    assert (await add_to_group(hass, 1, NODE, 1)).success

    # Group 1 is live, so the node genuinely has no room for group 2.
    result = await add_to_group(hass, 2, NODE, 1)

    assert result.success is False
    assert "Resource exhausted" in result.message
    assert fake.key_sets[NODE] == {0, 0x100}
    assert fake.group_key_map(NODE) == [(1, 0x100)]


@pytest.mark.asyncio
async def test_rewriting_existing_key_set_needs_no_free_slot(hass, fake):
    """Re-adding a member reuses its existing key set id (overwrite in place)."""
    fake.max_key_sets = 2
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    # Second endpoint: KeySetWrite of 0x100 again must not need a new slot.
    assert (await add_to_group(hass, 1, NODE, 2)).success
    assert fake.key_sets[NODE] == {0, 0x100}


# --- explicit cleanup command -------------------------------------------------


@pytest.mark.asyncio
async def test_cleanup_group_keys_all_nodes(hass, fake):
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    # Leaked material on both nodes.
    fake.key_sets[NODE] |= {0x1FF}
    fake.key_sets[OTHER] = {0, 0x1FE}
    fake.set_group_key_map(OTHER, [(42, 0x1FE)])

    results = await cleanup_group_keys(hass)

    by_node = {r["node_id"]: r for r in results}
    assert by_node[NODE]["success"] and by_node[NODE]["removed_key_sets"] == [0x1FF]
    assert by_node[OTHER]["removed_groups"] == [42]
    assert by_node[OTHER]["removed_key_sets"] == [0x1FE]
    # The live group is untouched.
    assert fake.key_sets[NODE] == {0, 0x100}
    assert fake.group_key_map(NODE) == [(1, 0x100)]
    assert fake.key_sets[OTHER] == {0}


@pytest.mark.asyncio
async def test_cleanup_without_live_groups_only_removes_orphans(hass, fake):
    fake.key_sets[NODE] = {0, 0x100, 0x101}
    fake.set_group_key_map(NODE, [(5, 0x100)])

    summary = await cleanup_stale_group_keys(hass, NODE)

    assert summary["success"]
    assert summary["removed_key_sets"] == [0x101]
    assert fake.key_sets[NODE] == {0, 0x100}
    assert fake.group_key_map(NODE) == [(5, 0x100)]


@pytest.mark.asyncio
async def test_cleanup_never_touches_other_tools_key_material(hass, fake):
    """Groups/key sets outside our reserved block belong to other controllers."""
    await create_group(hass, 1, "Lights")
    assert (await add_to_group(hass, 1, NODE, 1)).success
    # Another tool's group 7 on key set 0x1A1 (outside 0x0100-0x0FFF), plus an
    # unreferenced foreign key set 0x2000 it may be about to map.
    fake.key_sets[NODE] |= {0x1A1 + 0x1000, 0x2000}
    fake.set_group_key_map(NODE, [(1, 0x100), (7, 0x1A1 + 0x1000)])

    results = await cleanup_group_keys(hass)

    by_node = {r["node_id"]: r for r in results}
    assert by_node[NODE]["removed_groups"] == []
    assert by_node[NODE]["removed_key_sets"] == []
    assert fake.group_key_map(NODE) == [(1, 0x100), (7, 0x1A1 + 0x1000)]
    assert {0x1A1 + 0x1000, 0x2000} <= fake.key_sets[NODE]
