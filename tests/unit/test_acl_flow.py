"""Device-less tests for the ACL write flow against both simulated backends.

These lock in the dual-key set_acl_entry fix (matter.js reads snake_case
auth_mode / device_type) as millisecond regression tests rather than a 9-minute
real-device e2e run.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter.acl import (
    build_group_acl_entry,
    write_acl,
)

from .fake_matter import FakeMatterClient

CLUSTER_ON_OFF = 6
ADMIN_ENTRY = {
    "privilege": 5,  # Administer
    "authMode": 2,
    "auth_mode": 2,
    "subjects": [112233],
    "targets": None,
    "fabricIndex": 0,
}


def _hass(fake: FakeMatterClient):
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    # No config entries -> is_demo_mode() returns falsy (live mode).
    hass.config_entries.async_entries = lambda domain: []
    return hass


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["python", "matterjs"])
async def test_write_group_acl_succeeds_on_both_backends(backend):
    fake = FakeMatterClient(backend=backend)
    group_entry = build_group_acl_entry(
        group_id=1, cluster_id=CLUSTER_ON_OFF, target_endpoint_id=1
    )
    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, group_entry]
    )

    assert result.success, result.message
    assert len(fake.acl[1]) == 2  # admin + group-auth entry persisted


@pytest.mark.asyncio
async def test_camelcase_only_group_acl_is_rejected_by_matterjs():
    """A pre-dual-key entry (camelCase only) reproduces the CONSTRAINT_ERROR."""
    fake = FakeMatterClient(backend="matterjs")
    legacy_entry = {
        "privilege": 3,
        "authMode": 3,  # Group — but no snake_case auth_mode
        "subjects": [1],
        "targets": [{"cluster": CLUSTER_ON_OFF, "endpoint": 1, "deviceType": None}],
        "fabricIndex": 0,
    }
    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, legacy_entry]
    )

    assert not result.success
    assert "rejected" in result.message.lower()


@pytest.mark.asyncio
async def test_write_acl_safety_blocks_without_admin():
    fake = FakeMatterClient(backend="python")
    group_entry = build_group_acl_entry(group_id=1, cluster_id=CLUSTER_ON_OFF)
    result = await write_acl(_hass(fake), node_id=1, acl_entries=[group_entry])

    assert not result.success
    assert "admin" in result.message.lower()
    assert 1 not in fake.acl  # nothing written


# --- matterjs-server >= 1.6 "self-ACL" filter --------------------------------
# set_acl_entry strips subjects equal to the target node id regardless of the
# auth mode, so a Group entry for group N written to node N is silently dropped
# while the write still reports success (seen in e2e: group 1 on node 1).


def _group_entries(fake: FakeMatterClient, node_id: int) -> list[dict]:
    return [e for e in fake.acl.get(node_id, []) if e.get("authMode") == 3]


@pytest.mark.asyncio
async def test_group_acl_survives_matterjs_self_acl_filter():
    fake = FakeMatterClient(backend="matterjs", self_acl_filter=True)
    group_entry = build_group_acl_entry(
        group_id=1, cluster_id=CLUSTER_ON_OFF, target_endpoint_id=1
    )

    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, group_entry]
    )

    assert result.success, result.message
    groups = _group_entries(fake, 1)
    assert len(groups) == 1, fake.acl[1]
    assert groups[0]["subjects"] == [1]
    assert groups[0]["targets"][0]["cluster"] == CLUSTER_ON_OFF
    assert groups[0]["targets"][0]["endpoint"] == 1
    # The admin entry is written along with it, never lost.
    assert any(e["privilege"] == 5 for e in fake.acl[1])


@pytest.mark.asyncio
async def test_no_fallback_when_group_id_differs_from_node_id():
    fake = FakeMatterClient(backend="matterjs", self_acl_filter=True)
    group_entry = build_group_acl_entry(group_id=7, cluster_id=CLUSTER_ON_OFF)

    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, group_entry]
    )

    assert result.success, result.message
    assert len(_group_entries(fake, 1)) == 1
    assert fake.acl_attribute_writes == []  # set_acl_entry alone sufficed


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["python", "matterjs"])
async def test_no_fallback_when_server_keeps_colliding_group_entry(backend):
    """python-matter-server and matterjs-server 1.0 have no self-ACL filter."""
    fake = FakeMatterClient(backend=backend)
    group_entry = build_group_acl_entry(group_id=1, cluster_id=CLUSTER_ON_OFF)

    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, group_entry]
    )

    assert result.success, result.message
    assert len(_group_entries(fake, 1)) == 1
    assert fake.acl_attribute_writes == []


@pytest.mark.asyncio
async def test_reports_failure_when_group_entry_cannot_be_written(monkeypatch):
    fake = FakeMatterClient(backend="matterjs", self_acl_filter=True)
    # The generic write is ignored too, so the group entry never lands.
    monkeypatch.setattr(fake, "_write_acl_attribute", lambda n, v: None)
    monkeypatch.setattr(
        "custom_components.matter_binding_helper.matter.wire.asyncio.sleep",
        _no_sleep,
    )
    group_entry = build_group_acl_entry(group_id=1, cluster_id=CLUSTER_ON_OFF)

    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, group_entry]
    )

    assert not result.success
    assert "group" in result.message.lower()


async def _no_sleep(_delay):
    return None


def test_other_fabrics_group_entry_does_not_count_as_ours():
    from custom_components.matter_binding_helper.matter.acl import (
        _acl_contains_group_entries,
    )

    wanted = [build_group_acl_entry(group_id=1, cluster_id=CLUSTER_ON_OFF)]
    foreign = {"privilege": 3, "authMode": 3, "subjects": [1], "fabricIndex": 2}
    ours = {"2": 3, "3": [1], "254": 1}  # tag-keyed readback (matter.js)

    assert not _acl_contains_group_entries([foreign], wanted, fabric_index=1)
    assert _acl_contains_group_entries([foreign, ours], wanted, fabric_index=1)


@pytest.mark.asyncio
async def test_fallback_sends_mandatory_nullable_acl_fields_as_null():
    """rs-matter behind matterjs-server 1.6 answers 0x80 (INVALID_ACTION) when
    the admin entry omits ``targets`` or a target omits ``deviceType``."""
    fake = FakeMatterClient(backend="matterjs", self_acl_filter=True)
    group_entry = build_group_acl_entry(
        group_id=1, cluster_id=CLUSTER_ON_OFF, target_endpoint_id=1
    )

    result = await write_acl(
        _hass(fake), node_id=1, acl_entries=[ADMIN_ENTRY, group_entry]
    )

    assert result.success, result.message
    _, payload = fake.acl_attribute_writes[0]
    admin, group = payload
    assert "targets" in admin and admin["targets"] is None
    assert group["targets"] == [{"cluster": 6, "endpoint": 1, "deviceType": None}]
