"""Unit tests for the telemetry send path."""

from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.matter_binding_helper as integration
from custom_components.matter_binding_helper import telemetry
from tests.unit.conftest import MockHomeAssistant

SURVEY_DATA = {
    "installation_id": "id",
    "schema_version": 3,
    "devices": [{"vendor_id": 1}, {"vendor_id": 2}],
}


class FakeResponse:
    status = 200

    async def text(self):
        return "ok"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self):
        self.posts = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return FakeResponse()

    async def __aenter__(self):  # pragma: no cover - must not be used
        raise AssertionError("shared session must not be used as a context")

    async def __aexit__(self, *exc):  # pragma: no cover
        return False


@pytest.fixture
def send_env(monkeypatch):
    session = FakeSession()
    get_session = MagicMock(return_value=session)
    collect = AsyncMock(return_value=SURVEY_DATA)
    client_session = MagicMock(side_effect=AssertionError("raw ClientSession"))
    monkeypatch.setattr(telemetry, "async_get_clientsession", get_session)
    monkeypatch.setattr(telemetry, "collect_survey_data", collect)
    monkeypatch.setattr(telemetry, "is_telemetry_enabled", lambda hass: True)
    monkeypatch.setattr(telemetry.aiohttp, "ClientSession", client_session)
    return session, get_session, collect


@pytest.mark.asyncio
async def test_send_uses_shared_ha_client_session(send_env):
    session, get_session, _collect = send_env
    hass = MockHomeAssistant()

    assert await telemetry.send_telemetry(hass) is True

    get_session.assert_called_once_with(hass)
    assert len(session.posts) == 1
    assert session.posts[0][1]["json"] == SURVEY_DATA


@pytest.mark.asyncio
async def test_submit_survey_service_collects_data_once(send_env):
    session, _get_session, collect = send_env
    hass = MockHomeAssistant()

    await integration._async_register_services(hass)
    handler = hass.services.async_register.call_args.args[2]
    result = await handler(MagicMock())

    assert collect.await_count == 1
    assert len(session.posts) == 1
    assert result["success"] is True
    assert result["device_count"] == 2
