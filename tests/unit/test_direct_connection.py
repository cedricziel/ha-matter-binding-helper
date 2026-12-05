"""Unit tests for the optional direct Matter server connection (#61)."""

import asyncio
import sys
import types
from unittest.mock import MagicMock

import pytest

from custom_components.matter_binding_helper.const import DOMAIN
from custom_components.matter_binding_helper.matter.client import (
    _get_direct_client,
    get_raw_matter_client,
)


def _hass(data):
    hass = MagicMock()
    hass.data = data
    return hass


def test_direct_client_returned_when_connected():
    conn = MagicMock()
    conn.client = "SENTINEL"
    assert (
        _get_direct_client(_hass({DOMAIN: {"e1": {"connection": conn}}})) == "SENTINEL"
    )


def test_direct_client_none_when_not_ready():
    conn = MagicMock()
    conn.client = None
    assert _get_direct_client(_hass({DOMAIN: {"e1": {"connection": conn}}})) is None


def test_direct_client_none_when_absent():
    assert _get_direct_client(_hass({DOMAIN: {"e1": {}}})) is None
    assert _get_direct_client(_hass({})) is None


def test_get_raw_matter_client_prefers_direct():
    conn = MagicMock()
    conn.client = "DIRECT"
    # A configured direct client wins without touching HA's Matter integration.
    assert (
        get_raw_matter_client(_hass({DOMAIN: {"e1": {"connection": conn}}})) == "DIRECT"
    )


class _FakeMatterClient:
    def __init__(self, url, session):
        self.url = url
        self.connected = False
        self.listening = False

    async def connect(self):
        self.connected = True

    async def start_listening(self, init_ready):
        self.listening = True
        init_ready.set()
        await asyncio.Event().wait()  # block like the real read loop

    async def disconnect(self):
        self.connected = False


@pytest.fixture
def _fake_matter_server(monkeypatch):
    pkg = types.ModuleType("matter_server")
    client_mod = types.ModuleType("matter_server.client")
    client_mod.MatterClient = _FakeMatterClient
    pkg.client = client_mod
    monkeypatch.setitem(sys.modules, "matter_server", pkg)
    monkeypatch.setitem(sys.modules, "matter_server.client", client_mod)
    from custom_components.matter_binding_helper.matter import connection

    monkeypatch.setattr(connection, "async_get_clientsession", lambda hass: MagicMock())
    return connection


@pytest.mark.asyncio
async def test_connection_connects_and_disconnects(_fake_matter_server):
    connection = _fake_matter_server
    hass = MagicMock()
    hass.async_create_background_task = lambda coro, name: asyncio.ensure_future(coro)

    conn = connection.DirectMatterConnection(hass, "ws://localhost:5580/ws")
    assert conn.client is None  # not ready until connected

    await conn.async_connect()
    assert conn.client is not None
    assert conn.client.connected and conn.client.listening

    await conn.async_disconnect()
    assert conn.client is None


@pytest.mark.asyncio
async def test_connection_times_out_when_never_ready(_fake_matter_server):
    connection = _fake_matter_server
    connection.LISTEN_READY_TIMEOUT = 0.05  # don't wait 30s in the test

    class _NeverReady(_FakeMatterClient):
        async def start_listening(self, init_ready):
            await asyncio.Event().wait()  # never sets init_ready

    sys.modules["matter_server.client"].MatterClient = _NeverReady

    hass = MagicMock()
    hass.async_create_background_task = lambda coro, name: asyncio.ensure_future(coro)
    conn = connection.DirectMatterConnection(hass, "ws://localhost:5580/ws")

    with pytest.raises(TimeoutError):
        await conn.async_connect()
    assert conn.client is None  # cleaned up


class _DroppingClient(_FakeMatterClient):
    """Becomes ready, then the read loop dies (e.g. matter-server restarted)."""

    drop = None  # asyncio.Event set by the test to kill the listener

    async def start_listening(self, init_ready):
        self.listening = True
        init_ready.set()
        await type(self).drop.wait()
        raise ConnectionError("Connection closed")


def _reload_hass():
    hass = MagicMock()
    hass.async_create_background_task = lambda coro, name: asyncio.ensure_future(coro)
    return hass


@pytest.mark.asyncio
async def test_listener_death_clears_client_and_schedules_reload(_fake_matter_server):
    connection = _fake_matter_server
    _DroppingClient.drop = asyncio.Event()
    sys.modules["matter_server.client"].MatterClient = _DroppingClient
    hass = _reload_hass()

    conn = connection.DirectMatterConnection(hass, "ws://x/ws", entry_id="e1")
    await conn.async_connect()
    assert conn.client is not None

    _DroppingClient.drop.set()
    for _ in range(5):
        await asyncio.sleep(0)

    assert conn.client is None  # no stale client handed to callers
    hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_intentional_disconnect_does_not_schedule_reload(_fake_matter_server):
    connection = _fake_matter_server
    _DroppingClient.drop = asyncio.Event()
    sys.modules["matter_server.client"].MatterClient = _DroppingClient
    hass = _reload_hass()

    conn = connection.DirectMatterConnection(hass, "ws://x/ws", entry_id="e1")
    await conn.async_connect()
    await conn.async_disconnect()
    for _ in range(5):
        await asyncio.sleep(0)

    hass.config_entries.async_schedule_reload.assert_not_called()


class _GracefulCloseClient(_FakeMatterClient):
    """matterjs-server shutdown: ws.close(1001) -> start_listening returns.

    python-matter-server's client swallows ConnectionClosed inside
    start_listening, so a graceful server close ends the loop without raising.
    """

    drop = None

    async def start_listening(self, init_ready):
        init_ready.set()
        await type(self).drop.wait()


@pytest.mark.asyncio
async def test_graceful_server_close_schedules_reload(_fake_matter_server):
    connection = _fake_matter_server
    _GracefulCloseClient.drop = asyncio.Event()
    sys.modules["matter_server.client"].MatterClient = _GracefulCloseClient
    hass = _reload_hass()

    conn = connection.DirectMatterConnection(hass, "ws://x/ws", entry_id="e1")
    await conn.async_connect()
    _GracefulCloseClient.drop.set()
    for _ in range(5):
        await asyncio.sleep(0)

    assert conn.client is None
    hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_connect_fails_fast_when_server_closes_before_ready(_fake_matter_server):
    """matterjs-server closes new sockets with 1001 while shutting down."""
    connection = _fake_matter_server

    class _ClosedImmediately(_FakeMatterClient):
        async def start_listening(self, init_ready):
            return  # closed before sending the initial node dump

    sys.modules["matter_server.client"].MatterClient = _ClosedImmediately
    hass = _reload_hass()
    conn = connection.DirectMatterConnection(hass, "ws://x/ws", entry_id="e1")

    # Must not sit out LISTEN_READY_TIMEOUT (30s) before setup can retry.
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(conn.async_connect(), timeout=1)
    assert conn.client is None
    hass.config_entries.async_schedule_reload.assert_not_called()
