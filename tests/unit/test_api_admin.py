"""Every WebSocket command must be restricted to admin users.

The panel is registered with ``require_admin=True``, but the WebSocket API is
reachable by any authenticated user, so each command must enforce admin itself.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import websocket_api

from custom_components.matter_binding_helper import api


def _registered_handlers():
    """Collect every handler registered by api.async_setup."""
    with patch.object(websocket_api, "async_register_command") as register:
        asyncio.run(api.async_setup(MagicMock()))
    return [c.args[1] for c in register.call_args_list]


HANDLERS = _registered_handlers()


def test_handlers_registered():
    """Sanity check that collection found the commands."""
    assert len(HANDLERS) >= 30


@pytest.mark.parametrize("handler", HANDLERS, ids=lambda h: h.__name__)
@pytest.mark.parametrize("user", [None, MagicMock(is_admin=False)])
def test_non_admin_is_rejected(handler, user):
    """Non-admin (or anonymous) connections get Unauthorized before any work."""
    connection = MagicMock()
    connection.user = user
    hass = MagicMock()
    with patch.object(api, "matter_client") as client:
        client.get_nodes = AsyncMock()
        with pytest.raises(websocket_api.Unauthorized):
            handler(hass, connection, {"id": 1})
        assert client.mock_calls == []
    connection.send_result.assert_not_called()


@pytest.mark.parametrize("handler", HANDLERS, ids=lambda h: h.__name__)
def test_admin_is_allowed_through(handler):
    """Admin connections reach the wrapped handler (returns its coroutine)."""
    connection = MagicMock()
    connection.user = MagicMock(is_admin=True)
    result = handler(MagicMock(), connection, {"id": 1})
    # Mocked async_response is identity, so the inner coroutine is returned.
    if hasattr(result, "close"):
        result.close()
