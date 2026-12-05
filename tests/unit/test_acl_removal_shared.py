"""ACL cleanup on binding delete must not revoke access other bindings need.

* A shared entry (subjects [5, 7]) only loses the removed source's access.
* A multi-target entry only loses the removed target.
* While another binding of the same source node (any endpoint) still needs the
  grant, delete_binding leaves it in place.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter import acl
from custom_components.matter_binding_helper.matter.acl import (
    acl_entry_exists,
    build_acl_entry_for_binding,
    remove_acl_entry,
)
from custom_components.matter_binding_helper.matter.bindings import delete_binding
from custom_components.matter_binding_helper.matter.models import (
    ACLEntry,
    ACLProvisioningResult,
    ACLTarget,
)

from .fake_matter import FakeMatterClient

OPERATE, ADMIN, CASE = 3, 5, 2
ON_OFF, LEVEL = 6, 8
SOURCE, OTHER, TARGET = 5, 7, 2

ADMIN_ENTRY = ACLEntry(
    privilege=ADMIN, auth_mode=CASE, subjects=[112233], targets=[], fabric_index=1
)


def _entry(subjects, *targets):
    return ACLEntry(
        privilege=OPERATE,
        auth_mode=CASE,
        subjects=list(subjects),
        targets=[ACLTarget(cluster=c, endpoint=ep) for ep, c in targets],
        fabric_index=1,
    )


async def _remove(current, **kwargs):
    """Run remove_acl_entry against ``current``; return the written list (or None)."""
    device_acl = list(current)

    def _store(_hass, _node_id, entries):
        # Persist like a device so remove_acl_entry's read-back sees the write.
        device_acl[:] = [acl._parse_acl_entry(e) for e in entries]
        return ACLProvisioningResult(success=True, message="ok")

    write = AsyncMock(side_effect=_store)
    get = AsyncMock(side_effect=lambda *_args, **_kwargs: list(device_acl))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(acl, "get_acl", get)
        mp.setattr(acl, "write_acl", write)
        result = await remove_acl_entry(MagicMock(), TARGET, SOURCE, **kwargs)
    assert result.success, result.message
    return write.call_args.args[2] if write.called else None


def _grants(written):
    """(subjects, [(endpoint, cluster)]) for each non-admin written entry."""
    return [
        (e["subjects"], [(t["endpoint"], t["cluster"]) for t in e["targets"] or []])
        for e in written
        if e["privilege"] != ADMIN
    ]


@pytest.mark.asyncio
async def test_shared_entry_keeps_other_subjects_access():
    written = await _remove(
        [ADMIN_ENTRY, _entry([SOURCE, OTHER], (1, ON_OFF))],
        target_endpoint_id=1,
        cluster_id=ON_OFF,
    )
    assert _grants(written) == [([OTHER], [(1, ON_OFF)])]


@pytest.mark.asyncio
async def test_multi_target_entry_keeps_other_targets():
    written = await _remove(
        [ADMIN_ENTRY, _entry([SOURCE], (1, ON_OFF), (1, LEVEL))],
        target_endpoint_id=1,
        cluster_id=ON_OFF,
    )
    assert _grants(written) == [([SOURCE], [(1, LEVEL)])]


@pytest.mark.asyncio
async def test_shared_multi_target_entry_is_split():
    written = await _remove(
        [ADMIN_ENTRY, _entry([SOURCE, OTHER], (1, ON_OFF), (1, LEVEL))],
        target_endpoint_id=1,
        cluster_id=ON_OFF,
    )
    assert _grants(written) == [
        ([OTHER], [(1, ON_OFF), (1, LEVEL)]),
        ([SOURCE], [(1, LEVEL)]),
    ]


@pytest.mark.asyncio
async def test_sole_entry_is_still_dropped():
    written = await _remove(
        [ADMIN_ENTRY, _entry([SOURCE], (1, ON_OFF))],
        target_endpoint_id=1,
        cluster_id=ON_OFF,
    )
    assert _grants(written) == []


@pytest.mark.asyncio
async def test_still_required_access_is_not_removed():
    written = await _remove(
        [ADMIN_ENTRY, _entry([SOURCE], (1, ON_OFF))],
        target_endpoint_id=1,
        cluster_id=ON_OFF,
        still_required=[(1, ON_OFF)],
    )
    assert written is None  # nothing written: the grant is still needed


# --- delete_binding end to end against the fake client --------------------


class _LiveEndpoint:
    """Endpoint cache view backed by the fake's attribute store."""

    def __init__(self, fake: FakeMatterClient, node_id: int, endpoint_id: int):
        self._fake, self._node, self._ep = fake, node_id, endpoint_id

    def get_attribute_value(self, cluster_id: int, attribute_id: int):
        return self._fake.attrs.get(
            (self._node, f"{self._ep}/{cluster_id}/{attribute_id}"), []
        )


def _setup(source_bindings: dict[int, list[int | None]], acl_entries):
    """Fake with SOURCE bindings per endpoint (to TARGET ep 1) and TARGET's ACL."""
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    source = next(n for n in fake.get_nodes() if n.node_id == SOURCE)
    for ep, clusters in source_bindings.items():
        source.endpoints[ep] = _LiveEndpoint(fake, SOURCE, ep)
        fake.attrs[(SOURCE, f"{ep}/30/0")] = [
            {"node": TARGET, "endpoint": 1, "cluster": c, "fabricIndex": 1}
            for c in clusters
        ]
    fake.acl[TARGET] = [
        acl.acl_entry_to_dict(ADMIN_ENTRY),
        *acl_entries,
    ]
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    hass.config_entries.async_entries = lambda domain: []
    return fake, hass


def _target_acl(fake):
    return [acl._parse_acl_entry(e) for e in fake.acl[TARGET]]


@pytest.mark.asyncio
async def test_delete_keeps_grant_needed_by_binding_on_other_endpoint():
    fake, hass = _setup(
        {1: [ON_OFF], 2: [ON_OFF]},
        [build_acl_entry_for_binding(SOURCE, 1, ON_OFF)],
    )

    result = await delete_binding(
        hass, SOURCE, 1, TARGET, 1, cluster_id=ON_OFF, verify=False
    )

    assert result.success, result.message
    assert fake.attrs[(SOURCE, "1/30/0")] == []  # binding itself is gone
    assert acl_entry_exists(_target_acl(fake), SOURCE, 1, ON_OFF)

    # Deleting the last binding that needs it does remove the grant.
    result = await delete_binding(
        hass, SOURCE, 2, TARGET, 1, cluster_id=ON_OFF, verify=False
    )
    assert result.success, result.message
    assert not acl_entry_exists(_target_acl(fake), SOURCE, 1, ON_OFF)


@pytest.mark.asyncio
async def test_delete_wildcard_keeps_grant_a_cluster_binding_relies_on():
    # The On/Off binding was provisioned while the any-cluster grant existed,
    # so it has no grant of its own and still relies on the wildcard one.
    fake, hass = _setup(
        {1: [None], 2: [ON_OFF]},
        [build_acl_entry_for_binding(SOURCE, 1, None)],
    )

    result = await delete_binding(hass, SOURCE, 1, TARGET, 1, verify=False)

    assert result.success, result.message
    assert acl_entry_exists(_target_acl(fake), SOURCE, 1, ON_OFF)
