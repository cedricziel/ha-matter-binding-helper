"""Only the accessing fabric's ACL / Binding entries are read back and rewritten.

matter-server's ``read_attribute`` is not fabric-filtered (both matterjs-server
and python-matter-server default ``fabricFiltered`` to false and the client
can't override it), so on a multi-admin device the returned fabric-scoped lists
include other fabrics' entries. Per spec their fabric-sensitive fields are
omitted, so matter.js returns them as e.g. ``{"254": 2}``. Those must never be
copied into our fabric's rewrite or satisfy the admin lockout guard.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter.acl import add_acl_entry, get_acl
from custom_components.matter_binding_helper.matter.bindings import (
    _parse_binding_value,
    create_binding,
    get_bindings,
    read_bindings_strict,
)
from custom_components.matter_binding_helper.matter.wire import cached_fabric_index

from .fake_matter import FakeMatterClient

OPERATE, ADMIN, CASE = 3, 5, 2
ON_OFF = 6
SOURCE, TARGET = 5, 2
OURS, THEIRS = 1, 2

# matter.js (numeric TLV tag) ACL entries.
OUR_ADMIN = {"1": ADMIN, "2": CASE, "3": [112233], "4": None, "254": OURS}
OUR_OPERATE = {
    "1": OPERATE,
    "2": CASE,
    "3": [7],
    "4": [{"0": ON_OFF, "1": 1, "2": None}],
    "254": OURS,
}
# Another fabric's entry as a non-fabric-filtered read returns it: only the
# fabric index (fabric-sensitive fields omitted).
THEIR_STRIPPED = {"254": THEIRS}
# A non-compliant device that leaks the other fabric's admin entry in full.
THEIR_ADMIN = {"1": ADMIN, "2": CASE, "3": [999], "4": None, "254": THEIRS}


def _hass(fake):
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    hass.config_entries.async_entries = lambda domain: []
    return hass


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["matterjs", "python"])
async def test_get_acl_drops_other_fabrics(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(TARGET,), fabric_index=OURS)
    fake.acl[TARGET] = [OUR_ADMIN, THEIR_STRIPPED, OUR_OPERATE, THEIR_ADMIN]

    entries = await get_acl(_hass(fake), TARGET)

    assert [(e.privilege, e.subjects, e.fabric_index) for e in entries] == [
        (ADMIN, [112233], OURS),
        (OPERATE, [7], OURS),
    ]


@pytest.mark.asyncio
async def test_get_acl_uses_our_fabric_index_not_1():
    fake = FakeMatterClient(node_ids=(TARGET,), fabric_index=THEIRS)
    fake.acl[TARGET] = [OUR_ADMIN, THEIR_ADMIN]

    entries = await get_acl(_hass(fake), TARGET)

    assert [e.subjects for e in entries] == [[999]]


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["matterjs", "python"])
async def test_add_acl_entry_does_not_copy_other_fabrics(backend):
    fake = FakeMatterClient(
        backend=backend, node_ids=(SOURCE, TARGET), fabric_index=OURS
    )
    fake.acl[TARGET] = [OUR_ADMIN, THEIR_STRIPPED, THEIR_ADMIN]

    result = await add_acl_entry(_hass(fake), TARGET, SOURCE, 1, ON_OFF)

    assert result.success, result.message
    written = fake.acl[TARGET]
    assert len(written) == 2  # our admin + the new grant, nothing foreign
    assert [e["subjects"] for e in written] == [[112233], [SOURCE]]


@pytest.mark.asyncio
async def test_other_fabric_admin_does_not_satisfy_lockout_guard():
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET), fabric_index=OURS)
    original = [THEIR_ADMIN, OUR_OPERATE]
    fake.acl[TARGET] = list(original)

    result = await add_acl_entry(_hass(fake), TARGET, SOURCE, 1, ON_OFF)

    assert not result.success
    assert "admin" in result.message.lower()
    assert fake.acl[TARGET] == original  # nothing written


def test_parse_binding_value_filters_by_fabric_index():
    value = [
        {"1": TARGET, "3": 1, "4": ON_OFF, "254": OURS},  # matter.js tag keys
        {"1": 42, "3": 1, "4": ON_OFF, "254": THEIRS},
        {"node": 43, "endpoint": 1, "cluster": ON_OFF, "fabricIndex": THEIRS},
        {"node": 44, "endpoint": 1, "cluster": ON_OFF, "fabricIndex": OURS},
    ]

    parsed = _parse_binding_value(SOURCE, 1, value, fabric_index=OURS)

    assert [b.target_node_id for b in parsed] == [TARGET, 44]
    # Unknown fabric index: nothing is filtered.
    assert len(_parse_binding_value(SOURCE, 1, value)) == 4


@pytest.mark.asyncio
async def test_get_bindings_drops_other_fabrics():
    fake = FakeMatterClient(node_ids=(SOURCE,), fabric_index=OURS)
    fake.attrs[(SOURCE, "1/30/0")] = [
        {"1": TARGET, "3": 1, "4": ON_OFF, "254": OURS},
        {"1": 42, "3": 1, "4": ON_OFF, "254": THEIRS},
    ]

    found = await get_bindings(_hass(fake), SOURCE, 1)

    assert [b.target_node_id for b in found] == [TARGET]


class _CachedEndpoint:
    """Node-cache endpoint serving a Binding value (matter.js tag keys)."""

    def __init__(self, value):
        self._value = value

    def get_attribute_value(self, cluster_id, attribute_id):
        return self._value


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [False, True])
async def test_read_bindings_strict_drops_other_fabrics(cached):
    fake = FakeMatterClient(node_ids=(SOURCE,), fabric_index=OURS)
    value = [
        {"1": TARGET, "3": 1, "4": ON_OFF, "254": OURS},
        {"1": 42, "3": 1, "4": ON_OFF, "254": THEIRS},
    ]
    if cached:
        fake.get_nodes()[0].endpoints[1] = _CachedEndpoint(value)
    else:
        fake.attrs[(SOURCE, "1/30/0")] = value

    found = await read_bindings_strict(_hass(fake), SOURCE, 1)

    assert [b.target_node_id for b in found] == [TARGET]


@pytest.mark.asyncio
async def test_create_binding_does_not_copy_other_fabrics_bindings():
    fake = FakeMatterClient(node_ids=(SOURCE,), fabric_index=OURS)
    fake.attrs[(SOURCE, "1/30/0")] = [
        {"1": 42, "3": 1, "4": ON_OFF, "254": THEIRS},
    ]

    result = await create_binding(
        _hass(fake),
        SOURCE,
        1,
        ON_OFF,
        target_node_id=TARGET,
        target_endpoint_id=1,
        verify=False,
        provision_acl=False,
    )

    assert result.success, result.message
    written = fake.attrs[(SOURCE, "1/30/0")]
    assert [e.get("node", e.get("1")) for e in written] == [TARGET]


def test_cached_fabric_index_reads_node_cache():
    node = SimpleNamespace(
        node_id=SOURCE,
        node_data=SimpleNamespace(attributes={"0/62/5": 3}),
    )
    client = MagicMock()
    client.get_nodes.return_value = [node]

    assert cached_fabric_index(client, SOURCE) == 3
    assert cached_fabric_index(client, 99) is None
