"""Unit tests for registry/ProprietaryRegistry loading.

The bundled JSON must be read off the event loop (blocking file I/O), and
only once.
"""

import asyncio
import threading

import pytest

from custom_components.matter_binding_helper.registry import ProprietaryRegistry


class FakeHass:
    """Records executor jobs and runs them in a real thread, like HA.

    When ``gate`` is set, jobs block until it is released so tests can overlap
    concurrent callers with an in-flight load.
    """

    def __init__(self, gate=None):
        self.executor_jobs = []
        self.gate = gate

    def async_add_executor_job(self, target, *args):
        self.executor_jobs.append(target)

        def run():
            if self.gate is not None:
                self.gate.wait(timeout=5)
            return target(*args)

        return asyncio.get_running_loop().run_in_executor(None, run)


@pytest.fixture(autouse=True)
def reset_registry():
    """Reset the singleton's shared state around each test."""

    def _reset():
        ProprietaryRegistry._instance = None
        ProprietaryRegistry._loaded = False
        ProprietaryRegistry._load_future = None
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


@pytest.mark.asyncio
async def test_concurrent_first_calls_load_once():
    gate = threading.Event()
    hass = FakeHass(gate)

    callers = [
        asyncio.ensure_future(ProprietaryRegistry.async_get(hass)) for _ in range(3)
    ]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*callers)

    assert len(hass.executor_jobs) == 1
    assert all(r is results[0] for r in results)
    ids = [d.id for d in results[0].all_devices]
    assert ids and len(ids) == len(set(ids)), "devices must not be duplicated"


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_abandon_load():
    gate = threading.Event()
    hass = FakeHass(gate)

    first = asyncio.ensure_future(ProprietaryRegistry.async_get(hass))
    await asyncio.sleep(0)
    second = asyncio.ensure_future(ProprietaryRegistry.async_get(hass))
    await asyncio.sleep(0)
    first.cancel()
    gate.set()

    registry = await second
    with pytest.raises(asyncio.CancelledError):
        await first

    assert len(hass.executor_jobs) == 1
    assert registry.all_clusters
