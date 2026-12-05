"""Unit tests for telemetry consent: no explicit choice means disabled."""

from unittest.mock import MagicMock

from custom_components.matter_binding_helper import telemetry
from custom_components.matter_binding_helper.const import CONF_TELEMETRY_ENABLED
from tests.unit.conftest import MockConfigEntry, MockHomeAssistant


def _hass_with_entries(*entries):
    hass = MockHomeAssistant()
    hass.config_entries = MagicMock()
    hass.config_entries.async_entries.return_value = list(entries)
    return hass


def test_entry_without_telemetry_choice_is_disabled():
    # Entries created before the telemetry opt-in step existed.
    hass = _hass_with_entries(MockConfigEntry(options={}))
    assert telemetry.is_telemetry_enabled(hass) is False


def test_no_entry_means_disabled():
    assert telemetry.is_telemetry_enabled(_hass_with_entries()) is False


def test_explicit_choice_is_respected():
    hass = _hass_with_entries(MockConfigEntry(options={CONF_TELEMETRY_ENABLED: True}))
    assert telemetry.is_telemetry_enabled(hass) is True
    hass = _hass_with_entries(MockConfigEntry(options={CONF_TELEMETRY_ENABLED: False}))
    assert telemetry.is_telemetry_enabled(hass) is False


def test_missing_choice_is_recorded_as_disabled():
    # So the options form shows the real (off) state instead of the
    # setup form's default, and saving options can't silently opt in.
    entry = MockConfigEntry(options={"demo_mode": True})
    hass = _hass_with_entries(entry)

    telemetry.async_ensure_telemetry_choice(hass, entry)

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, options={"demo_mode": True, CONF_TELEMETRY_ENABLED: False}
    )


def test_existing_choice_is_left_alone():
    entry = MockConfigEntry(options={CONF_TELEMETRY_ENABLED: True})
    hass = _hass_with_entries(entry)

    telemetry.async_ensure_telemetry_choice(hass, entry)

    hass.config_entries.async_update_entry.assert_not_called()
