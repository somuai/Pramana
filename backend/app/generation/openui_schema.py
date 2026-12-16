"""Canonical OpenUI 1.0 component schemas synced from frontend/src/openui/library.ts via @openuidev/cli."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_SPEC_JSON_PATH = Path(__file__).with_name("openui_spec.json")
_LOADED_SPEC: dict[str, Any] = json.loads(_SPEC_JSON_PATH.read_text(encoding="utf-8"))

OPENUI_ROOT_COMPONENT: str = str(_LOADED_SPEC.get("root") or "Stack")

OPENUI_COMPONENT_MANIFEST: dict[str, dict[str, Any]] = dict(
    _LOADED_SPEC.get("components", {})
)

OPENUI_ACTIONS_MANIFEST: dict[str, dict[str, Any]] = dict(
    _LOADED_SPEC.get("actions", {})
)


def get_openui_schema_manifest() -> dict[str, Any]:
    """Return serializable OpenUI 1.0 schema manifest for frontend/backend parity tests."""
    return {
        "root": OPENUI_ROOT_COMPONENT,
        "components": OPENUI_COMPONENT_MANIFEST,
        "actions": OPENUI_ACTIONS_MANIFEST,
        "componentGroups": _LOADED_SPEC.get("componentGroups", []),
    }
