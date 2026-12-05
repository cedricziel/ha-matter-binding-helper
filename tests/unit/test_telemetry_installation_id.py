"""Unit tests for the telemetry installation ID persistence.

The ID must be stable across restarts and options saves, and persisting it
must not touch the config entry (any entry update fires the update listener,
which reloads the whole integration).
"""

from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper import telemetry
from custom_components.matter_binding_helper.config_flow import (
    MatterBindingHelperConfigFlow,
)
from custom_components.matter_binding_helper.const import (
    CONF_DEMO_MODE,
    CONF_GROUP_ENTITIES,
    CONF_MATTER_SERVER_URL,
    CONF_TELEMETRY_ENABLED,
)
from tests.unit.conftest import MockConfigEntry, MockHomeAssistant


class FakeStore:
    """In-memory stand-in for homeassistant.helpers.storage.Store."""

    def __init__(self, initial=None):
        self.saved = initial
        self.save_count = 0

    async def async_load(self):
        return self.saved

    async def async_save(self, data):
        self.saved = dict(data)
        self.save_count += 1


def _hass_with_entries(*entries):
    hass = MockHomeAssistant()
    hass.config_entries = MagicMock()
    hass.config_entries.async_entries.return_value = list(entries)
    return hass


@pytest.mark.asyncio
async def test_new_installation_id_is_stored_without_updating_entry():
    entry = MockConfigEntry(options={CONF_TELEMETRY_ENABLED: True})
    hass = _hass_with_entries(entry)
    store = FakeStore()

    installation_id = await telemetry.async_get_or_create_installation_id(
        hass, store=store
    )

    assert installation_id
    assert store.saved == {"installation_id": installation_id}
    # Updating the entry would trigger the update listener -> full reload.
    hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_installation_id_is_stable_across_calls():
    hass = _hass_with_entries(MockConfigEntry())
    store = FakeStore()

    first = await telemetry.async_get_or_create_installation_id(hass, store=store)
    second = await telemetry.async_get_or_create_installation_id(hass, store=store)

    assert first == second
    assert store.save_count == 1


@pytest.mark.asyncio
async def test_legacy_installation_id_in_options_is_migrated():
    entry = MockConfigEntry(options={"installation_id": "legacy-id"})
    hass = _hass_with_entries(entry)
    store = FakeStore()

    installation_id = await telemetry.async_get_or_create_installation_id(
        hass, store=store
    )

    assert installation_id == "legacy-id"
    assert store.saved == {"installation_id": "legacy-id"}
    hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_stored_installation_id_wins():
    entry = MockConfigEntry(options={"installation_id": "legacy-id"})
    hass = _hass_with_entries(entry)
    store = FakeStore({"installation_id": "stored-id"})

    installation_id = await telemetry.async_get_or_create_installation_id(
        hass, store=store
    )

    assert installation_id == "stored-id"
    assert store.save_count == 0


@pytest.mark.asyncio
async def test_options_flow_merges_instead_of_replacing_options():
    entry = MockConfigEntry(
        options={
            CONF_TELEMETRY_ENABLED: True,
            "installation_id": "legacy-id",
        }
    )
    flow = MatterBindingHelperConfigFlow.async_get_options_flow(entry)
    flow.config_entry = entry  # set by HA's options flow manager

    result = await flow.async_step_init(
        {
            CONF_TELEMETRY_ENABLED: False,
            CONF_GROUP_ENTITIES: True,
            CONF_DEMO_MODE: False,
            CONF_MATTER_SERVER_URL: "",
        }
    )

    assert result["type"] == "create_entry"
    assert result["data"]["installation_id"] == "legacy-id"
    assert result["data"][CONF_TELEMETRY_ENABLED] is False
