"""Unit test configuration and fixtures.

Mocks homeassistant modules to allow testing matter/ subpackage in isolation.
"""

import functools
import sys
from unittest.mock import MagicMock

# Create mock module for homeassistant with all submodules
# We need to add these BEFORE any imports happen


def _create_mock_module(name):
    """Create a mock module."""
    mock = MagicMock()
    mock.__name__ = name
    mock.__file__ = f"/mock/{name.replace('.', '/')}.py"
    mock.__loader__ = MagicMock()
    mock.__spec__ = MagicMock()
    return mock


# Build the module hierarchy
homeassistant = _create_mock_module("homeassistant")
homeassistant_core = _create_mock_module("homeassistant.core")
homeassistant_const = _create_mock_module("homeassistant.const")
homeassistant_config_entries = _create_mock_module("homeassistant.config_entries")
homeassistant_helpers = _create_mock_module("homeassistant.helpers")
homeassistant_helpers_event = _create_mock_module("homeassistant.helpers.event")
homeassistant_helpers_device_registry = _create_mock_module(
    "homeassistant.helpers.device_registry"
)
homeassistant_helpers_entity_registry = _create_mock_module(
    "homeassistant.helpers.entity_registry"
)
homeassistant_helpers_area_registry = _create_mock_module(
    "homeassistant.helpers.area_registry"
)
homeassistant_components = _create_mock_module("homeassistant.components")
homeassistant_components_frontend = _create_mock_module(
    "homeassistant.components.frontend"
)
homeassistant_components_panel_custom = _create_mock_module(
    "homeassistant.components.panel_custom"
)
homeassistant_components_matter = _create_mock_module("homeassistant.components.matter")
homeassistant_components_http = _create_mock_module("homeassistant.components.http")

# Create mock classes


class MockHomeAssistant:
    """Mock Home Assistant instance for testing."""

    def __init__(self):
        self.config_entries = MagicMock()
        self.data = {}
        self.config = MagicMock()
        self.http = MagicMock()
        self.services = MagicMock()

    def async_create_task(self, coro):
        pass


class MockConfigEntry:
    """Mock ConfigEntry for testing."""

    def __init__(self, **kwargs):
        self.entry_id = kwargs.get("entry_id", "test_entry")
        self.options = kwargs.get("options", {})
        self.data = kwargs.get("data", {})

    def async_on_unload(self, func):
        pass

    def add_update_listener(self, func):
        return MagicMock()


class MockFlowBase:
    """Minimal stand-in for HA's FlowHandler result helpers."""

    def async_show_form(self, **kwargs):
        return {"type": "form", **kwargs}

    def async_create_entry(self, **kwargs):
        return {"type": "create_entry", **kwargs}

    def async_abort(self, **kwargs):
        return {"type": "abort", **kwargs}


class MockConfigFlow(MockFlowBase):
    """Mock ConfigFlow accepting the ``domain=`` class keyword."""

    def __init_subclass__(cls, domain=None, **kwargs):
        super().__init_subclass__(**kwargs)
        cls.domain = domain


class MockOptionsFlow(MockFlowBase):
    """Mock OptionsFlow; HA's flow manager sets ``config_entry``."""

    config_entry = None


class MockOptionsFlowWithConfigEntry(MockOptionsFlow):
    """Mock of the legacy OptionsFlowWithConfigEntry base class."""

    def __init__(self, config_entry):
        self.config_entry = config_entry
        self._options = dict(config_entry.options)

    @property
    def options(self):
        return self._options


class MockPlatform:
    """Mock Platform enum."""

    SENSOR = "sensor"
    LIGHT = "light"
    SWITCH = "switch"


# Set up mock attributes
homeassistant_core.HomeAssistant = MockHomeAssistant
homeassistant_core.ServiceCall = MagicMock
homeassistant_core.ServiceResponse = dict
homeassistant_core.SupportsResponse = MagicMock()
homeassistant_core.SupportsResponse.OPTIONAL = "optional"
homeassistant_config_entries.ConfigEntry = MockConfigEntry
homeassistant_config_entries.ConfigFlow = MockConfigFlow
homeassistant_config_entries.OptionsFlow = MockOptionsFlow
homeassistant_config_entries.OptionsFlowWithConfigEntry = MockOptionsFlowWithConfigEntry
homeassistant_const.Platform = MockPlatform
homeassistant_components_matter.DOMAIN = "matter"
homeassistant_components_http.StaticPathConfig = MagicMock

# Link submodules to parent
homeassistant.core = homeassistant_core
homeassistant.const = homeassistant_const
homeassistant.config_entries = homeassistant_config_entries
homeassistant.helpers = homeassistant_helpers
homeassistant.helpers.event = homeassistant_helpers_event
homeassistant.helpers.device_registry = homeassistant_helpers_device_registry
homeassistant.helpers.entity_registry = homeassistant_helpers_entity_registry
homeassistant.helpers.area_registry = homeassistant_helpers_area_registry
homeassistant.components = homeassistant_components
homeassistant.components.frontend = homeassistant_components_frontend
homeassistant.components.panel_custom = homeassistant_components_panel_custom
homeassistant.components.matter = homeassistant_components_matter
homeassistant.components.http = homeassistant_components_http

# Install all mocks into sys.modules
sys.modules["homeassistant"] = homeassistant
sys.modules["homeassistant.core"] = homeassistant_core
sys.modules["homeassistant.const"] = homeassistant_const
sys.modules["homeassistant.config_entries"] = homeassistant_config_entries
sys.modules["homeassistant.helpers"] = homeassistant_helpers
sys.modules["homeassistant.helpers.event"] = homeassistant_helpers_event
sys.modules["homeassistant.helpers.device_registry"] = (
    homeassistant_helpers_device_registry
)
sys.modules["homeassistant.helpers.entity_registry"] = (
    homeassistant_helpers_entity_registry
)
sys.modules["homeassistant.helpers.area_registry"] = homeassistant_helpers_area_registry
sys.modules["homeassistant.components"] = homeassistant_components
sys.modules["homeassistant.components.frontend"] = homeassistant_components_frontend
sys.modules["homeassistant.components.panel_custom"] = (
    homeassistant_components_panel_custom
)
sys.modules["homeassistant.components.matter"] = homeassistant_components_matter
sys.modules["homeassistant.components.http"] = homeassistant_components_http

# Mock matter_server
matter_server = _create_mock_module("matter_server")
matter_server_client = _create_mock_module("matter_server.client")
matter_server_common = _create_mock_module("matter_server.common")
matter_server_common_errors = _create_mock_module("matter_server.common.errors")
matter_server_common_models = _create_mock_module("matter_server.common.models")
matter_server.client = matter_server_client
matter_server.common = matter_server_common
matter_server.common.errors = matter_server_common_errors
matter_server.common.models = matter_server_common_models
matter_server_common_errors.NodeNotExists = type("NodeNotExists", (Exception,), {})
matter_server_client.MatterClient = MagicMock

sys.modules["matter_server"] = matter_server
sys.modules["matter_server.client"] = matter_server_client
sys.modules["matter_server.common"] = matter_server_common
sys.modules["matter_server.common.errors"] = matter_server_common_errors
sys.modules["matter_server.common.models"] = matter_server_common_models

# Mock additional homeassistant modules needed for automation_generator
homeassistant_components_websocket_api = _create_mock_module(
    "homeassistant.components.websocket_api"
)
homeassistant_components_automation = _create_mock_module(
    "homeassistant.components.automation"
)
homeassistant_components_automation_config = _create_mock_module(
    "homeassistant.components.automation.config"
)
homeassistant_helpers_aiohttp_client = _create_mock_module(
    "homeassistant.helpers.aiohttp_client"
)
homeassistant_loader = _create_mock_module("homeassistant.loader")


def _mock_websocket_command(schema):
    """Mirror websocket_api.websocket_command: attach the schema to the handler."""

    def decorator(func):
        func._ws_schema = schema
        return func

    return decorator


# Set up websocket_api decorators
homeassistant_components_websocket_api.websocket_command = _mock_websocket_command
homeassistant_components_websocket_api.async_response = lambda f: f
homeassistant_components_websocket_api.async_register_command = MagicMock()


class MockUnauthorized(Exception):
    """Stand-in for homeassistant.exceptions.Unauthorized."""


def _mock_require_admin(func):
    """Mirror websocket_api.require_admin: reject non-admin connections."""

    @functools.wraps(func)
    def with_admin(hass, connection, msg):
        user = connection.user
        if user is None or not user.is_admin:
            raise MockUnauthorized
        return func(hass, connection, msg)

    return with_admin


homeassistant_components_websocket_api.Unauthorized = MockUnauthorized
homeassistant_components_websocket_api.require_admin = _mock_require_admin

homeassistant.components.websocket_api = homeassistant_components_websocket_api
homeassistant.components.automation = homeassistant_components_automation
homeassistant.components.automation.config = homeassistant_components_automation_config
homeassistant.helpers.aiohttp_client = homeassistant_helpers_aiohttp_client
homeassistant.loader = homeassistant_loader

sys.modules["homeassistant.components.websocket_api"] = (
    homeassistant_components_websocket_api
)
sys.modules["homeassistant.components.automation"] = homeassistant_components_automation
sys.modules["homeassistant.components.automation.config"] = (
    homeassistant_components_automation_config
)
sys.modules["homeassistant.helpers.aiohttp_client"] = (
    homeassistant_helpers_aiohttp_client
)
sys.modules["homeassistant.loader"] = homeassistant_loader
# aiohttp ships with Home Assistant but isn't a test dependency; telemetry.py
# imports it, so provide a minimal stand-in when it isn't installed.
try:
    import aiohttp  # noqa: F401
except ImportError:
    aiohttp_mock = _create_mock_module("aiohttp")
    aiohttp_mock.ClientError = type("ClientError", (Exception,), {})
    aiohttp_mock.ClientTimeout = MagicMock
    aiohttp_mock.ClientSession = MagicMock
    sys.modules["aiohttp"] = aiohttp_mock

# Minimal stand-ins for HA's YAML/file helpers used to write automations.yaml.
# Backed by PyYAML so tests exercise real file round-trips.
import os as _os
import tempfile as _tempfile
import types as _types

import yaml as _yaml

homeassistant_util = _types.ModuleType("homeassistant.util")
homeassistant_util_yaml = _types.ModuleType("homeassistant.util.yaml")
homeassistant_util_file = _types.ModuleType("homeassistant.util.file")


def _fake_load_yaml(fname, secrets=None):
    with open(fname, encoding="utf-8") as f:
        return _yaml.safe_load(f)


def _fake_dump(data):
    return _yaml.safe_dump(data, default_flow_style=False, allow_unicode=True)


def _fake_write_utf8_file_atomic(filename, utf8_data, private=False, mode="w"):
    fd, tmp = _tempfile.mkstemp(dir=_os.path.dirname(filename) or ".")
    with _os.fdopen(fd, mode, encoding="utf-8") as f:
        f.write(utf8_data)
    _os.replace(tmp, filename)


homeassistant_util_yaml.load_yaml = _fake_load_yaml
homeassistant_util_yaml.dump = _fake_dump
homeassistant_util_file.write_utf8_file_atomic = _fake_write_utf8_file_atomic
homeassistant_util.yaml = homeassistant_util_yaml
homeassistant_util.file = homeassistant_util_file
homeassistant.util = homeassistant_util
sys.modules["homeassistant.util"] = homeassistant_util
sys.modules["homeassistant.util.yaml"] = homeassistant_util_yaml
sys.modules["homeassistant.util.file"] = homeassistant_util_file
