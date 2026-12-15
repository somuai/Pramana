"""Canonical OpenUI component schemas kept strictly synced with frontend/src/openui/library.ts."""

from __future__ import annotations

from typing import Any

OPENUI_ROOT_COMPONENT = "AnswerProse"

# Exact positional argument order MUST match Zod z.object({...}) key order in
# frontend/src/openui/library.ts.
OPENUI_COMPONENT_MANIFEST: dict[str, dict[str, Any]] = {
    "AnswerProse": {
        "description": "Root knowledge response container with optional title/proseMarkdown and child blocks.",
        "positional_args": [
            {"name": "title", "type": "string | null", "optional": True},
            {"name": "proseMarkdown", "type": "string | null", "optional": True},
            {
                "name": "blocks",
                "type": "Array<ComparisonTable | MetricGrid | PolicyChecklist | AbstentionCallout> | null",
                "optional": True,
            },
        ],
    },
    "ComparisonTable": {
        "description": "Structured multi-column comparison table grounded in source documents.",
        "positional_args": [
            {"name": "title", "type": "string", "optional": False},
            {"name": "columns", "type": "string[]", "optional": False},
            {"name": "rows", "type": "string[][]", "optional": False},
        ],
    },
    "MetricGrid": {
        "description": "Grid of quantitative metrics, SLAs, limits, or cost figures.",
        "positional_args": [
            {
                "name": "metrics",
                "type": "Array<{label: string, value: string, unit?: string, status?: 'ok'|'warn'|'info'}>",
                "optional": False,
            }
        ],
    },
    "PolicyChecklist": {
        "description": "Ordered procedural checklist or compliance action items with citations.",
        "positional_args": [
            {"name": "title", "type": "string", "optional": False},
            {
                "name": "items",
                "type": "Array<{step: string, owner?: string, citation?: string}>",
                "optional": False,
            },
        ],
    },
    "AbstentionCallout": {
        "description": "Stage-1 or Stage-2 refusal callout when evidence is insufficient.",
        "positional_args": [
            {"name": "title", "type": "string", "optional": False},
            {"name": "reason", "type": "string", "optional": False},
            {"name": "closestDocs", "type": "string[]", "optional": False},
        ],
    },
}


def get_openui_schema_manifest() -> dict[str, Any]:
    """Return serializable schema manifest for frontend/backend parity tests."""
    return {
        "root": OPENUI_ROOT_COMPONENT,
        "components": OPENUI_COMPONENT_MANIFEST,
    }
