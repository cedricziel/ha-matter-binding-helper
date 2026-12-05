"""Unit tests for the options flow base class (no deprecated base)."""

import pytest

from custom_components.matter_binding_helper.config_flow import (
    MatterBindingHelperConfigFlow,
    MatterBindingHelperOptionsFlow,
)
from custom_components.matter_binding_helper.const import CONF_TELEMETRY_ENABLED
from tests.unit.conftest import MockConfigEntry, MockOptionsFlowWithConfigEntry


def test_options_flow_does_not_use_deprecated_base():
    # OptionsFlowWithConfigEntry is being phased out by Home Assistant.
    assert not issubclass(
        MatterBindingHelperOptionsFlow, MockOptionsFlowWithConfigEntry
    )


@pytest.mark.asyncio
async def test_options_flow_reads_config_entry_set_by_flow_manager():
    entry = MockConfigEntry(options={CONF_TELEMETRY_ENABLED: False, "keep": 1})
    flow = MatterBindingHelperConfigFlow.async_get_options_flow(entry)
    # HA's options flow manager provides config_entry; the flow must not
    # take it as a constructor argument.
    flow.config_entry = entry

    result = await flow.async_step_init({CONF_TELEMETRY_ENABLED: True})

    assert result["data"] == {CONF_TELEMETRY_ENABLED: True, "keep": 1}
