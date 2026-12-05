"""Unit tests for matter/ha_registry.py device lookup.

HA's matter integration registers one device per node with the identifier
``deviceid_{fabric}-{node_hex}-MatterNodeDevice``; bridged endpoints get their
own devices (``deviceid_{fabric}-{node_hex}-{endpoint}``), and child devices
append further suffixes. All of them contain ``-{node_hex}-``.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.matter import ha_registry

FABRIC = "0000000000000001"
NODE_HEX = "0000000000000005"


def _device(device_id, identifier, name):
    return SimpleNamespace(
        id=device_id,
        identifiers={("matter", identifier)},
        name=name,
        name_by_user=None,
        area_id=None,
    )


@pytest.fixture
def registries(monkeypatch):
    """Patch the HA registries used by get_ha_device_info."""
    device_registry = SimpleNamespace(devices=[])
    entity_registry = SimpleNamespace(entities={})
    monkeypatch.setattr(
        ha_registry, "dr", SimpleNamespace(async_get=lambda hass: device_registry)
    )
    monkeypatch.setattr(
        ha_registry, "ar", SimpleNamespace(async_get=lambda hass: MagicMock())
    )
    monkeypatch.setattr(
        ha_registry, "er", SimpleNamespace(async_get=lambda hass: entity_registry)
    )
    return device_registry


def test_prefers_node_device_over_bridged_children(registries):
    registries.devices = [
        _device("bridged", f"deviceid_{FABRIC}-{NODE_HEX}-3", "Bridged Lamp"),
        _device("child", f"deviceid_{FABRIC}-{NODE_HEX}-3-4", "Child"),
        _device("bridge", f"deviceid_{FABRIC}-{NODE_HEX}-MatterNodeDevice", "Bridge"),
    ]

    info = ha_registry.get_ha_device_info(MagicMock(), 5)

    assert info["ha_device_id"] == "bridge"
    assert info["ha_device_name"] == "Bridge"


def test_ignores_other_nodes(registries):
    registries.devices = [
        _device("other", f"deviceid_{FABRIC}-0000000000000006-MatterNodeDevice", "X"),
        _device("node", f"deviceid_{FABRIC}-{NODE_HEX}-MatterNodeDevice", "Node"),
    ]

    assert ha_registry.get_ha_device_info(MagicMock(), 5)["ha_device_id"] == "node"


def test_no_node_device_returns_empty(registries):
    registries.devices = [
        _device("bridged", f"deviceid_{FABRIC}-{NODE_HEX}-3", "Bridged Lamp"),
    ]

    info = ha_registry.get_ha_device_info(MagicMock(), 5)

    assert info["ha_device_id"] is None
