"""Unit tests for manifest.json."""

import json
from pathlib import Path

MANIFEST = (
    Path(__file__).parents[2]
    / "custom_components"
    / "matter_binding_helper"
    / "manifest.json"
)


def test_dependencies_cover_components_used_at_setup():
    """Components the integration calls into during setup must be loaded first.

    __init__.py registers a custom panel (panel_custom, frontend), static paths
    (http) and WebSocket commands (websocket_api), and requires matter.
    """
    deps = set(json.loads(MANIFEST.read_text())["dependencies"])
    assert {"matter", "http", "websocket_api", "frontend", "panel_custom"} <= deps
