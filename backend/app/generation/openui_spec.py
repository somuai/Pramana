"""Canonical OpenUI component specifications synced 1-to-1 with frontend/src/openui/library.ts."""

from __future__ import annotations

from app.generation.openui_schema import (
    OPENUI_ACTIONS_MANIFEST,
    OPENUI_COMPONENT_MANIFEST,
    OPENUI_ROOT_COMPONENT,
    get_openui_schema_manifest,
)

__all__ = [
    "OPENUI_ACTIONS_MANIFEST",
    "OPENUI_COMPONENT_MANIFEST",
    "OPENUI_ROOT_COMPONENT",
    "get_openui_schema_manifest",
]
