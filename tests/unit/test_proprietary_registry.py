"""Unit tests for registry/ProprietaryRegistry loading.

The bundled JSON must be read off the event loop (blocking file I/O), and
only once.
"""

import pytest

from custom_components.matter_binding_helper.registry import ProprietaryRegistry


class FakeHass:
    """Records executor jobs and runs them synchronously."""

    def __init__(self):
        self.executor_jobs = []

    async def async_add_executor_job(self, target, *args):
        self.executor_jobs.append(target)
        return target(*args)


@pytest.fixture(autouse=True)
def reset_registry():
    """Reset the singleton's shared state around each test."""

    def _reset():
        ProprietaryRegistry._instance = None
        ProprietaryRegistry._loaded = False
        ProprietaryRegistry._clusters.clear()
        ProprietaryRegistry._devices.clear()

    _reset()
    yield
    _reset()


@pytest.mark.asyncio
async def test_async_get_loads_in_executor():
    hass = FakeHass()

    registry = await ProprietaryRegistry.async_get(hass)

    assert len(hass.executor_jobs) == 1
    assert registry.all_clusters, "bundled registry should define clusters"


@pytest.mark.asyncio
async def test_async_get_loads_only_once():
    hass = FakeHass()

    first = await ProprietaryRegistry.async_get(hass)
    devices = len(first.all_devices)
    second = await ProprietaryRegistry.async_get(hass)

    assert first is second
    assert len(hass.executor_jobs) == 1
    assert len(second.all_devices) == devices
