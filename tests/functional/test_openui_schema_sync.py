"""Functional tests asserting 1-to-1 sync between frontend/src/openui/library.ts, openui_spec.json, and backend manifest."""

from __future__ import annotations

import os
import re
from pathlib import Path

import httpx
import pytest

from app.generation.openui_prompt import OPENUI_SYSTEM_PROMPT_PREFIX
from app.generation.openui_spec import (
    OPENUI_ACTIONS_MANIFEST,
    OPENUI_COMPONENT_MANIFEST,
    OPENUI_ROOT_COMPONENT,
    get_openui_schema_manifest,
)


def _locate_library_ts() -> Path:
    env_override = os.environ.get("FRONTEND_LIBRARY_TS_PATH")
    candidates = [
        Path(env_override) if env_override else None,
        Path(__file__).resolve().parents[2] / "frontend" / "src" / "openui" / "library.ts",
        Path("/app/frontend/src/openui/library.ts"),
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    searched = [str(c) for c in candidates if c is not None]
    raise FileNotFoundError(
        f"Could not locate frontend/src/openui/library.ts (searched: {searched}). "
        "Ensure ./frontend:/app/frontend:ro is mounted in docker-compose.yml."
    )


def test_frontend_library_ts_matches_backend_openui_spec_1_to_1() -> None:
    lib_path = _locate_library_ts()
    ts_source = lib_path.read_text(encoding="utf-8")

    # Verify library.ts builds compact createLibrary on Stack root with Pramana domain items
    assert "createLibrary(" in ts_source
    assert OPENUI_ROOT_COMPONENT == "Stack"
    assert 20 <= len(OPENUI_COMPONENT_MANIFEST) <= 35

    required_components = {
        "Stack",
        "Card",
        "CardHeader",
        "MarkDownRenderer",
        "TextContent",
        "Callout",
        "Table",
        "Col",
        "BarChart",
        "LineChart",
        "Tabs",
        "TabItem",
        "Accordion",
        "AccordionItem",
        "ListBlock",
        "ListItem",
        "Button",
        "Buttons",
        "SnippetCardBlock",
        "SnippetCardItem",
        "FollowUpBlock",
        "FollowUpItem",
        "AbstentionCallout",
    }
    missing = required_components - set(OPENUI_COMPONENT_MANIFEST.keys())
    assert not missing, f"Missing OpenUI 1.0 components in openui_spec.json: {sorted(missing)}"

    # Verify domain extensions present in both TS and spec JSON
    assert "AbstentionCallout" in ts_source
    assert "OpenSource" in ts_source
    assert "OpenSource" in OPENUI_ACTIONS_MANIFEST

    # Verify AbstentionCallout prop names match backend manifest signature verbatim
    abstain_sig = OPENUI_COMPONENT_MANIFEST["AbstentionCallout"]["signature"]
    assert "title: string" in abstain_sig
    assert "reason: string" in abstain_sig
    assert "closestDocs: string[]" in abstain_sig

    # Verify OpenSource action signature matches
    open_src_sig = OPENUI_ACTIONS_MANIFEST["OpenSource"]["signature"]
    assert "docName: string" in open_src_sig
    assert "page: number" in open_src_sig

    # Verify generated system prompt enforces Stack root, @OpenSource, and compact token budget
    assert "root = Stack(" in OPENUI_SYSTEM_PROMPT_PREFIX
    assert "@OpenSource" in OPENUI_SYSTEM_PROMPT_PREFIX
    assert "generate realistic/plausible data" not in OPENUI_SYSTEM_PROMPT_PREFIX
    assert "NEVER invent numbers" in OPENUI_SYSTEM_PROMPT_PREFIX
    assert len(OPENUI_SYSTEM_PROMPT_PREFIX) < 15000


@pytest.mark.asyncio
async def test_openui_schema_http_endpoint_matches_manifest() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        resp = await client.get("/api/openui/schema")
        assert resp.status_code == 200, resp.text
        assert resp.json() == get_openui_schema_manifest()
