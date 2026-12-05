"""Concurrent read-modify-writes of the same list attribute must not lose updates.

Binding, ACL and GroupKeyMap are whole-list attributes: every change reads the
list, edits it and writes it back. Two overlapping changes on the same node /
attribute must be serialized, or the second write drops the first's entry.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter import acl, wire
from custom_components.matter_binding_helper.matter.acl import (
    _parse_acl_entry,
    acl_entry_exists,
    add_acl_entry,
)
from custom_components.matter_binding_helper.matter.bindings import (
    create_binding,
    get_bindings,
)
from custom_components.matter_binding_helper.matter.group_keys import (
    provision_group_key,
)

from .fake_matter import FakeMatterClient, patch_group_commands

ON_OFF = 6
SOURCE, OTHER_SOURCE, TARGET = 5, 7, 2
ADMIN_ENTRY = {
    "privilege": 5,
    "authMode": 2,
    "subjects": [112233],
    "targets": None,
    "fabricIndex": 1,
}

_real_sleep = asyncio.sleep


class YieldingFake(FakeMatterClient):
    """Yields after taking each read's snapshot, like a real network round-trip."""

    async def read_attribute(self, node_id, attribute_path):
        value = await super().read_attribute(node_id, attribute_path)
        await _real_sleep(0)
        return value


@pytest.fixture(autouse=True)
def _fast_sleeps(monkeypatch):
    # A lost update makes the verify loops poll with real delays; keep the
    # (failing) run fast while still yielding.
    fast = SimpleNamespace(sleep=lambda _d: _real_sleep(0))
    monkeypatch.setattr(wire, "asyncio", fast)
    monkeypatch.setattr(acl, "asyncio", fast)


def _hass(fake):
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    hass.config_entries.async_entries = lambda domain: []
    return hass


@pytest.mark.asyncio
async def test_concurrent_binding_creates_on_same_endpoint_keep_both():
    fake = YieldingFake(node_ids=(SOURCE,))
    hass = _hass(fake)

    await asyncio.gather(
        *(
            create_binding(
                hass,
                SOURCE,
                1,
                ON_OFF,
                target_node_id=target,
                target_endpoint_id=1,
                verify=False,
                provision_acl=False,
            )
            for target in (TARGET, 3)
        )
    )

    found = await get_bindings(hass, SOURCE, 1)
    assert sorted(b.target_node_id for b in found) == [TARGET, 3]


@pytest.mark.asyncio
async def test_concurrent_acl_adds_on_same_node_keep_both():
    fake = YieldingFake(node_ids=(SOURCE, OTHER_SOURCE, TARGET))
    fake.acl[TARGET] = [ADMIN_ENTRY]
    hass = _hass(fake)

    results = await asyncio.gather(
        add_acl_entry(hass, TARGET, SOURCE, 1, ON_OFF),
        add_acl_entry(hass, TARGET, OTHER_SOURCE, 1, ON_OFF),
    )

    assert all(r.success for r in results), [r.message for r in results]
    entries = [_parse_acl_entry(e) for e in fake.acl[TARGET]]
    assert acl_entry_exists(entries, SOURCE, 1, ON_OFF)
    assert acl_entry_exists(entries, OTHER_SOURCE, 1, ON_OFF)


@pytest.mark.asyncio
async def test_concurrent_group_key_maps_on_same_node_keep_both(monkeypatch):
    patch_group_commands(monkeypatch)
    fake = YieldingFake(node_ids=(SOURCE,))
    hass = _hass(fake)

    await asyncio.gather(
        provision_group_key(hass, SOURCE, 0x101, 0x4101, "00" * 16),
        provision_group_key(hass, SOURCE, 0x102, 0x4102, "00" * 16),
    )

    assert fake.group_key_map(SOURCE) == [(0x101, 0x4101), (0x102, 0x4102)]


@pytest.mark.asyncio
async def test_different_nodes_are_not_serialized():
    from custom_components.matter_binding_helper.matter.locks import attribute_lock

    assert attribute_lock(1, "0/31/0") is attribute_lock(1, "0/31/0")
    assert attribute_lock(1, "0/31/0") is not attribute_lock(2, "0/31/0")
    assert attribute_lock(1, "0/31/0") is not attribute_lock(1, "1/30/0")
