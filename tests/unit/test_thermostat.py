"""Unit tests for thermostat schedule setpoint conversion and validation."""

import sys
import types
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.matter_binding_helper.matter import thermostat

NODE = 5
EP = 1


@pytest.mark.parametrize(
    ("celsius", "expected"),
    [(16.4, 1640), (18.9, 1890), (20.4, 2040), (20.0, 2000), (-0.5, -50)],
)
def test_to_matter_temperature_rounds(celsius, expected):
    # int(16.4 * 100) == 1639: truncation loses a hundredth of a degree.
    assert thermostat.to_matter_temperature(celsius) == expected


@dataclass
class _Transition:
    transitionTime: int = 0
    heatSetpoint: int | None = None
    coolSetpoint: int | None = None


@dataclass
class _SetWeeklySchedule:
    numberOfTransitionsForSequence: int = 0
    dayOfWeekForSequence: int = 0
    modeForSequence: int = 0
    transitions: list | None = None


@pytest.fixture
def _fake_chip(monkeypatch):
    objects = SimpleNamespace(
        Thermostat=SimpleNamespace(
            Structs=SimpleNamespace(WeeklyScheduleTransitionStruct=_Transition),
            Commands=SimpleNamespace(SetWeeklySchedule=_SetWeeklySchedule),
        )
    )
    chip = types.ModuleType("chip")
    clusters = types.ModuleType("chip.clusters")
    clusters.Objects = objects
    chip.clusters = clusters
    monkeypatch.setitem(sys.modules, "chip", chip)
    monkeypatch.setitem(sys.modules, "chip.clusters", clusters)


@pytest.mark.asyncio
async def test_set_schedule_sends_rounded_setpoints(_fake_chip):
    client = MagicMock()
    client.send_device_command = AsyncMock()
    transitions = [
        {"transition_time": 360, "heat_setpoint": 16.4, "cool_setpoint": None},
        {"transition_time": 480, "heat_setpoint": 18.9},
        {"transition_time": 1020, "heat_setpoint": 20.4, "cool_setpoint": 24.1},
    ]
    with (
        patch.object(thermostat, "is_demo_mode", return_value=False),
        patch.object(thermostat, "get_client", return_value=client),
    ):
        ok = await thermostat.set_thermostat_schedule(
            MagicMock(), NODE, EP, ["monday"], transitions
        )

    assert ok is True
    command = client.send_device_command.await_args.kwargs["command"]
    assert [t.heatSetpoint for t in command.transitions] == [1640, 1890, 2040]
    assert [t.coolSetpoint for t in command.transitions] == [None, None, 2410]
    assert all(isinstance(t.heatSetpoint, int) for t in command.transitions)


def _client_with_attrs(attrs):
    node = SimpleNamespace(
        node_id=NODE,
        attributes={f"{EP}/{0x0201}/{k}": v for k, v in attrs.items()},
    )
    client = MagicMock()
    client.get_nodes.return_value = [node]
    return client


def _validate(transitions, client):
    with patch.object(thermostat, "get_client", return_value=client):
        return thermostat.validate_schedule_setpoints(
            MagicMock(), NODE, EP, transitions
        )


def test_validate_accepts_setpoints_within_device_limits():
    client = _client_with_attrs({0x0015: 500, 0x0016: 3500})
    assert (
        _validate(
            [{"heat_setpoint": 5.0, "cool_setpoint": None}, {"heat_setpoint": 35.0}],
            client,
        )
        is None
    )


def test_validate_rejects_heat_setpoint_above_device_max():
    client = _client_with_attrs({0x0015: 500, 0x0016: 3000})
    error = _validate([{"heat_setpoint": 30.5}], client)
    assert error is not None and "30.5" in error


def test_validate_falls_back_to_abs_limits_then_spec_defaults():
    # AbsMax heat 32.00 °C reported, no Min/MaxHeatSetpointLimit.
    client = _client_with_attrs({0x0004: 3200})
    assert _validate([{"heat_setpoint": 31.5}], client) is None
    assert _validate([{"heat_setpoint": 32.5}], client) is not None
    # Nothing reported: Matter spec defaults (heat 7-30 °C).
    client = _client_with_attrs({})
    assert _validate([{"heat_setpoint": 6.5}], client) is not None
    assert _validate([{"heat_setpoint": 7.0}], client) is None


def test_validate_checks_cool_limits():
    client = _client_with_attrs({0x0017: 1600, 0x0018: 3200})
    assert _validate([{"cool_setpoint": 15.0}], client) is not None
    assert _validate([{"cool_setpoint": 26.0}], client) is None


def test_validate_rejects_unrepresentable_values_without_device_data():
    # Node unknown (e.g. demo mode): only the int16 range is enforced.
    client = MagicMock()
    client.get_nodes.return_value = []
    assert _validate([{"heat_setpoint": 21.0}], client) is None
    assert _validate([{"heat_setpoint": 400.0}], client) is not None
    assert _validate([{"heat_setpoint": -300.0}], client) is not None
