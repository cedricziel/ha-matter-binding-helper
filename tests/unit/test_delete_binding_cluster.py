"""Deleting one binding must not delete its siblings to the same target.

A dimmer typically has an On/Off and a LevelControl binding to the same light
endpoint. Deleting one with an explicit cluster (including the wildcard
binding, cluster None) must leave the others alone; only an unspecified
cluster keeps the legacy "any cluster matches" behaviour.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter import bindings, demo
from custom_components.matter_binding_helper.matter.models import BindingEntry
from custom_components.matter_binding_helper.matter.utils import binding_matches

from .fake_matter import FakeMatterClient

SOURCE, TARGET, EP = 1, 2, 1
BINDING_PATH = f"{EP}/30/0"
ON_OFF, LEVEL = 6, 8


def _hass(fake: FakeMatterClient):
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"connection": SimpleNamespace(client=fake)}}}
    hass.config_entries.async_entries = lambda domain: []  # live mode
    return hass


# python-matter-server reports camelCase field names; matter.js (matterjs-server)
# reports the Binding TargetStruct keyed by numeric TLV tags.
SHAPES = {
    "python": {"node": "node", "endpoint": "endpoint", "cluster": "cluster"},
    "matterjs": {"node": "1", "endpoint": "3", "cluster": "4"},
}
FABRIC_KEY = {"python": "fabricIndex", "matterjs": "254"}


@pytest.fixture(params=sorted(SHAPES))
def shape(request):
    return request.param


def _fake_with(shape, *clusters):
    keys = SHAPES[shape]
    fake = FakeMatterClient(node_ids=(SOURCE, TARGET))
    entries = []
    for c in clusters:
        entry = {keys["node"]: TARGET, keys["endpoint"]: EP, FABRIC_KEY[shape]: 1}
        if c is not None:
            entry[keys["cluster"]] = c
        entries.append(entry)
    fake.attrs[(SOURCE, BINDING_PATH)] = entries
    return fake


def _remaining(fake):
    return [e.get("cluster", e.get("4")) for e in fake.attrs[(SOURCE, BINDING_PATH)]]


async def _delete(fake, **kwargs):
    return await bindings.delete_binding(
        _hass(fake),
        source_node_id=SOURCE,
        source_endpoint_id=EP,
        target_node_id=TARGET,
        target_endpoint_id=EP,
        verify=False,
        remove_acl=False,
        **kwargs,
    )


def _binding(cluster):
    return BindingEntry(
        node_id=SOURCE,
        endpoint_id=EP,
        cluster_id=cluster,
        target_node_id=TARGET,
        target_endpoint_id=EP,
    )


def test_binding_matches_exact_cluster():
    assert binding_matches(_binding(ON_OFF), TARGET, EP, None, ON_OFF, True)
    assert not binding_matches(_binding(LEVEL), TARGET, EP, None, ON_OFF, True)
    # Exact None selects only the wildcard binding.
    assert binding_matches(_binding(None), TARGET, EP, None, None, True)
    assert not binding_matches(_binding(ON_OFF), TARGET, EP, None, None, True)
    # Legacy: unspecified cluster matches any.
    assert binding_matches(_binding(ON_OFF), TARGET, EP, None, None)


@pytest.mark.asyncio
async def test_delete_specific_cluster_keeps_sibling(shape):
    fake = _fake_with(shape, ON_OFF, LEVEL)
    result = await _delete(fake, cluster_id=ON_OFF, exact_cluster=True)
    assert result.success, result.message
    assert _remaining(fake) == [LEVEL]


@pytest.mark.asyncio
async def test_delete_wildcard_binding_alone(shape):
    fake = _fake_with(shape, ON_OFF, None)
    result = await _delete(fake, cluster_id=None, exact_cluster=True)
    assert result.success, result.message
    assert _remaining(fake) == [ON_OFF]


@pytest.mark.asyncio
async def test_unspecified_cluster_keeps_legacy_match_all(shape):
    fake = _fake_with(shape, ON_OFF, LEVEL)
    result = await _delete(fake)
    assert result.success, result.message
    assert _remaining(fake) == []


def test_demo_delete_exact_cluster():
    key = (SOURCE, EP)
    demo._demo_bindings[key] = [_binding(ON_OFF), _binding(None)]
    try:
        assert demo.remove_demo_binding(
            SOURCE, EP, TARGET, EP, None, None, exact_cluster=True
        )
        assert [b.cluster_id for b in demo._demo_bindings[key]] == [ON_OFF]
    finally:
        demo._demo_bindings.pop(key, None)
