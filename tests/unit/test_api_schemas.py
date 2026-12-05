"""WebSocket command schemas must reject out-of-range Matter identifiers.

Bare ``vol.Coerce(int)`` let negative / oversized ids through to attribute
paths such as ``"-1/30/0"``. Every id-like field of every registered command
is checked here, so a new command cannot regress.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.components import websocket_api

from custom_components.matter_binding_helper import api

UINT64_MAX = 0xFFFF_FFFF_FFFF_FFFF
UINT32_MAX = 0xFFFF_FFFF

# kind -> (valid values, invalid values)
CASES = {
    "node": ([1, "42", UINT64_MAX], [0, -1, UINT64_MAX + 1]),
    "endpoint": ([0, 1, 0xFFFE], [-1, 0xFFFF]),
    "cluster": ([0, 6, 0xFC00, UINT32_MAX], [-1, UINT32_MAX + 1]),
    "group": ([1, 0xFEFF], [0, -1, 0xFF00, 0xFFFF]),
}


def _kind(field: str) -> str | None:
    if field.endswith("node_id"):
        return "node"
    if field.endswith("endpoint_id"):
        return "endpoint"
    if field.endswith("cluster_id") or field == "clusters":
        return "cluster"
    if field.endswith("group_id"):
        return "group"
    return None


def _id_fields():
    with patch.object(websocket_api, "async_register_command") as register:
        asyncio.run(api.async_setup(MagicMock()))
    fields = []
    for call in register.call_args_list:
        handler = call.args[1]
        for marker, validator in handler._ws_schema.items():
            name = str(marker)
            kind = _kind(name)
            if kind:
                fields.append(
                    pytest.param(name, kind, validator, id=f"{handler.__name__}.{name}")
                )
    return fields


ID_FIELDS = _id_fields()


def _check(name, validator, value):
    wrapped = [value] if name == "clusters" else value
    return vol.Schema(validator)(wrapped)


def test_id_fields_found():
    """Guard against the field classification silently matching nothing."""
    assert len(ID_FIELDS) >= 60


@pytest.mark.parametrize(("name", "kind", "validator"), ID_FIELDS)
def test_id_field_rejects_out_of_range(name, kind, validator):
    for value in CASES[kind][1]:
        with pytest.raises(vol.Invalid):
            _check(name, validator, value)


@pytest.mark.parametrize(("name", "kind", "validator"), ID_FIELDS)
def test_id_field_accepts_valid(name, kind, validator):
    for value in CASES[kind][0]:
        result = _check(name, validator, value)
        expected = int(value)
        assert result == ([expected] if name == "clusters" else expected)
