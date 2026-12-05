"""Binding read failures are logged once per streak, not every poll (#396)."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.matter_binding_helper.matter import bindings


@pytest.fixture(autouse=True)
def _reset_failures():
    bindings._failed_binding_reads.clear()
    yield
    bindings._failed_binding_reads.clear()


def _client(read_attribute):
    client = MagicMock()
    client.get_nodes.return_value = []  # nothing cached -> read_attribute path
    client.read_attribute = read_attribute
    return client


async def _read(client):
    with (
        patch.object(bindings, "is_demo_mode", return_value=False),
        patch.object(bindings, "get_client", return_value=client),
    ):
        return await bindings.get_bindings(MagicMock(), 84, 1)


@pytest.mark.asyncio
async def test_repeated_failures_warn_once_then_debug(caplog):
    client = _client(
        AsyncMock(side_effect=RuntimeError("Failed to read attribute: no values"))
    )
    caplog.set_level(logging.DEBUG, logger=bindings.__name__)

    assert await _read(client) == []
    assert await _read(client) == []
    assert await _read(client) == []

    records = [r for r in caplog.records if "bindings for node 84" in r.message]
    warnings = [r for r in records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].exc_info is None  # no traceback spam
    assert sum("Still unable" in r.message for r in records) == 2


@pytest.mark.asyncio
async def test_success_resets_failure_streak(caplog):
    read = AsyncMock(side_effect=RuntimeError("boom"))
    client = _client(read)
    caplog.set_level(logging.WARNING, logger=bindings.__name__)

    await _read(client)
    read.side_effect = None
    read.return_value = []
    await _read(client)
    assert (84, 1) not in bindings._failed_binding_reads

    read.side_effect = RuntimeError("boom again")
    await _read(client)
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 2
