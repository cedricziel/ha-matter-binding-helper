"""Binding/ACL writes that don't land must not be reported as success.

- create/delete_binding: a Binding write the device never persisted is a
  failure, even with verify=False.
- create_binding: a failed ACL/group provisioning keeps success=True (the
  binding *is* on the device) but carries an explicit ``warning``.
- provision_group_acl / remove_acl_entry: read the ACL back after writing,
  like add_acl_entry, so a silently dropped write is reported.

Device-level cases run against both python-matter-server (camelCase) and
matter.js (numeric TLV tag keys) value shapes.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter import acl, bindings
from custom_components.matter_binding_helper.matter.acl import (
    group_acl_entry_exists,
    provision_group_acl,
    remove_acl_entry,
)

from .fake_matter import FakeMatterClient

SOURCE, TARGET, EP = 1, 2, 1
BINDING_PATH = f"{EP}/30/0"
ON_OFF, LEVEL = 6, 8
GROUP = 0x10
ADMIN, OPERATE, CASE = 5, 3, 2

BACKENDS = ["python", "matterjs"]


@pytest.fixture(autouse=True)
def _fast_sleep(monkeypatch):
    real_sleep = asyncio.sleep

    async def no_wait(_delay, *args, **kwargs):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", no_wait)


def _hass(fake: FakeMatterClient):
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    hass.config_entries.async_entries = lambda domain: []  # live mode
    return hass


def _binding_entry(backend, cluster):
    if backend == "matterjs":
        return {"1": TARGET, "3": EP, "4": cluster, "254": 1}
    return {"node": TARGET, "endpoint": EP, "cluster": cluster, "fabricIndex": 1}


def _acl_seed(backend, *extra_subjects_clusters):
    """Admin entry plus CASE operate entries (subject, cluster) on endpoint EP."""
    if backend == "matterjs":
        admin = {"1": ADMIN, "2": CASE, "3": [112233], "4": None, "254": 1}
        rest = [
            {"1": OPERATE, "2": CASE, "3": [s], "4": [{"0": c, "1": EP}], "254": 1}
            for s, c in extra_subjects_clusters
        ]
    else:
        admin = {
            "privilege": ADMIN,
            "authMode": CASE,
            "subjects": [112233],
            "targets": None,
            "fabricIndex": 1,
        }
        rest = [
            {
                "privilege": OPERATE,
                "authMode": CASE,
                "subjects": [s],
                "targets": [{"cluster": c, "endpoint": EP}],
                "fabricIndex": 1,
            }
            for s, c in extra_subjects_clusters
        ]
    return [admin, *rest]


def _drop_binding_writes(fake):
    """Device acknowledges Binding writes but never stores them."""
    real_write = fake.write_attribute

    async def write(node_id, attribute_path, value):
        if attribute_path == BINDING_PATH:
            return [{"Status": 0}]
        await real_write(node_id=node_id, attribute_path=attribute_path, value=value)

    fake.write_attribute = write


def _drop_acl_writes(fake):
    """Device answers set_acl_entry with success but keeps its old ACL."""
    fake._set_acl_entry = lambda node_id, entries: [{"Status": 0} for _ in entries]


# --- create / delete binding ------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_create_binding_not_persisted_is_failure(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    _drop_binding_writes(fake)

    result = await bindings.create_binding(
        _hass(fake),
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        cluster_id=ON_OFF,
        target_node_id=TARGET,
        target_endpoint_id=EP,
        verify=False,
        provision_acl=False,
    )

    assert not result.success
    assert result.error_type.value == "device_rejected"


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_delete_binding_not_persisted_is_failure(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    fake.attrs[(SOURCE, BINDING_PATH)] = [_binding_entry(backend, ON_OFF)]
    _drop_binding_writes(fake)

    result = await bindings.delete_binding(
        _hass(fake),
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        target_node_id=TARGET,
        target_endpoint_id=EP,
        verify=False,
        remove_acl=False,
    )

    assert not result.success
    assert result.error_type.value == "device_rejected"


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_create_binding_acl_failure_is_reported_as_warning(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    # No admin entry on the target -> write_acl's lockout guard refuses.
    fake.acl[TARGET] = []

    result = await bindings.create_binding(
        _hass(fake),
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        cluster_id=ON_OFF,
        target_node_id=TARGET,
        target_endpoint_id=EP,
        verify=False,
        provision_acl=True,
    )

    assert result.success  # the binding itself is on the device
    assert result.warning and "acl" in result.warning.lower()
    assert result.to_dict()["warning"] == result.warning


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_create_binding_acl_success_has_no_warning(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    fake.acl[TARGET] = _acl_seed(backend)

    result = await bindings.create_binding(
        _hass(fake),
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        cluster_id=ON_OFF,
        target_node_id=TARGET,
        target_endpoint_id=EP,
        verify=False,
        provision_acl=True,
    )

    assert result.success, result.message
    assert result.warning is None


@pytest.mark.asyncio
async def test_create_binding_group_failure_is_reported_as_warning(monkeypatch):
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    monkeypatch.setattr(
        bindings,
        "provision_group_for_binding",
        AsyncMock(return_value=SimpleNamespace(success=False, message="no key")),
    )

    result = await bindings.create_binding(
        _hass(fake),
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        cluster_id=ON_OFF,
        target_group_id=GROUP,
        verify=False,
    )

    assert result.success
    assert result.warning and "no key" in result.warning


# --- ACL read-after-write ---------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_provision_group_acl_verifies_write(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    fake.acl[TARGET] = _acl_seed(backend)

    result = await provision_group_acl(_hass(fake), TARGET, GROUP, ON_OFF, EP)

    assert result.success, result.message
    entries = await acl.get_acl(_hass(fake), TARGET)
    assert group_acl_entry_exists(entries, GROUP, ON_OFF, EP)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_provision_group_acl_dropped_write_is_failure(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    fake.acl[TARGET] = _acl_seed(backend)
    _drop_acl_writes(fake)

    result = await provision_group_acl(_hass(fake), TARGET, GROUP, ON_OFF, EP)

    assert not result.success
    assert result.error_type.value == "device_rejected"


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_remove_acl_entry_verifies_write(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    fake.acl[TARGET] = _acl_seed(backend, (SOURCE, ON_OFF), (SOURCE, LEVEL))

    result = await remove_acl_entry(_hass(fake), TARGET, SOURCE, EP, ON_OFF)

    assert result.success, result.message
    entries = await acl.get_acl(_hass(fake), TARGET)
    clusters = [t.cluster for e in entries if SOURCE in e.subjects for t in e.targets]
    assert clusters == [LEVEL]


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", BACKENDS)
async def test_remove_acl_entry_dropped_write_is_failure(backend):
    fake = FakeMatterClient(backend=backend, node_ids=(SOURCE, TARGET))
    fake.acl[TARGET] = _acl_seed(backend, (SOURCE, ON_OFF))
    _drop_acl_writes(fake)

    result = await remove_acl_entry(_hass(fake), TARGET, SOURCE, EP, ON_OFF)

    assert not result.success
    assert result.error_type.value == "device_rejected"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["remove", "provision_group"])
async def test_acl_read_back_runs_inside_the_held_lock(operation):
    """The read-back happens under the caller's ACL lock without re-taking it."""
    from custom_components.matter_binding_helper.matter.locks import attribute_lock

    fake = FakeMatterClient(backend="matterjs", node_ids=(SOURCE, TARGET))
    fake.acl[TARGET] = _acl_seed("matterjs", (SOURCE, ON_OFF))
    lock = attribute_lock(TARGET, acl.ACL_PATH)
    held_during_reads = []
    real_get_acl = acl.get_acl

    async def spy_get_acl(hass, node_id):
        held_during_reads.append(lock.locked())
        return await real_get_acl(hass, node_id)

    acl.get_acl = spy_get_acl
    try:
        if operation == "remove":
            call = remove_acl_entry(_hass(fake), TARGET, SOURCE, EP, ON_OFF)
        else:
            call = provision_group_acl(_hass(fake), TARGET, GROUP, ON_OFF, EP)
        result = await asyncio.wait_for(call, timeout=5)  # deadlock -> timeout
    finally:
        acl.get_acl = real_get_acl

    assert result.success, result.message
    assert len(held_during_reads) >= 2  # initial read + read-back
    assert all(held_during_reads)
