"""Functional tests asserting 1-to-1 sync between frontend/src/openui/library.ts and openui_spec.py."""

from __future__ import annotations

import os
import re
from pathlib import Path

import httpx
import pytest

from app.generation.openui_spec import (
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


def _strip_ts_comments(source: str) -> str:
    """Remove // and /* */ comments while preserving string literals."""
    out: list[str] = []
    i = 0
    n = len(source)
    in_quote: str | None = None
    escaped = False

    while i < n:
        ch = source[i]
        if in_quote is not None:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ('"', "'", "`"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            while i < n and source[i] != "\n":
                i += 1
            continue

        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _extract_balanced_block(text: str, open_idx: int, open_ch: str = "{", close_ch: str = "}") -> tuple[str, int]:
    """Return content inside balanced delimiters starting at open_idx and the closing index."""
    depth = 0
    in_quote: str | None = None
    escaped = False

    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue

        if ch in ('"', "'", "`"):
            in_quote = ch
            continue

        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : idx], idx

    raise ValueError(f"Unbalanced '{open_ch}{close_ch}' starting at index {open_idx}")


def _split_top_level_entries(obj_body: str) -> list[str]:
    """Split a TypeScript object literal body on top-level commas."""
    entries: list[str] = []
    paren = 0
    bracket = 0
    brace = 0
    in_quote: str | None = None
    escaped = False
    start = 0

    for idx, ch in enumerate(obj_body):
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue

        if ch in ('"', "'", "`"):
            in_quote = ch
            continue

        if ch == "(":
            paren += 1
        elif ch == ")":
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace -= 1
        elif ch == "," and paren == 0 and bracket == 0 and brace == 0:
            chunk = obj_body[start:idx].strip()
            if chunk:
                entries.append(chunk)
            start = idx + 1

    tail = obj_body[start:].strip()
    if tail:
        entries.append(tail)
    return entries


def _parse_library_ts(ts_source: str) -> tuple[str | None, dict[str, list[dict[str, object]]], list[str]]:
    clean = _strip_ts_comments(ts_source)
    components: dict[str, list[dict[str, object]]] = {}

    for m in re.finditer(r"defineComponent\s*\(\s*\{", clean):
        brace_idx = clean.find("{", m.start())
        body, _ = _extract_balanced_block(clean, brace_idx, "{", "}")

        name_match = re.search(r"\bname\s*:\s*['\"]([A-Za-z_]\w*)['\"]", body)
        assert name_match is not None, f"defineComponent missing literal name: {body[:120]}"
        comp_name = name_match.group(1)

        props_match = re.search(r"\bprops\s*:\s*z\.object\s*\(\s*\{", body)
        assert props_match is not None, f"Component '{comp_name}' missing props: z.object({{...}})"
        props_brace = body.find("{", props_match.start())
        props_body, _ = _extract_balanced_block(body, props_brace, "{", "}")

        parsed_args: list[dict[str, object]] = []
        for entry in _split_top_level_entries(props_body):
            colon_idx = entry.find(":")
            assert colon_idx != -1, f"Malformed Zod prop entry in '{comp_name}': {entry}"
            arg_name = entry[:colon_idx].strip().strip("\"'")
            zod_expr = entry[colon_idx + 1 :].strip()
            is_optional = bool(
                re.search(
                    r"\.(?:optional|nullable|nullish)\s*\(\s*\)\s*(?:\.[A-Za-z_]\w*\s*\([^()]*\)\s*)*$",
                    zod_expr,
                )
            )
            parsed_args.append({"name": arg_name, "optional": is_optional, "zod": zod_expr})

        components[comp_name] = parsed_args

    lib_match = re.search(r"createLibrary\s*\(\s*\{", clean)
    assert lib_match is not None, "library.ts must export createLibrary({...})"
    lib_brace = clean.find("{", lib_match.start())
    lib_body, _ = _extract_balanced_block(clean, lib_brace, "{", "}")

    root_match = re.search(r"\broot\s*:\s*(?:['\"]([A-Za-z_]\w*)['\"]|([A-Za-z_]\w*))", lib_body)
    root_name = (root_match.group(1) or root_match.group(2)) if root_match else None

    comp_list_match = re.search(r"\bcomponents\s*:\s*\[", lib_body)
    registered: list[str] = []
    if comp_list_match:
        bracket_idx = lib_body.find("[", comp_list_match.start())
        comp_list_body, _ = _extract_balanced_block(lib_body, bracket_idx, "[", "]")
        for item in _split_top_level_entries(comp_list_body):
            item_name_m = re.search(r"\bname\s*:\s*['\"]([A-Za-z_]\w*)['\"]", item)
            if item_name_m:
                registered.append(item_name_m.group(1))
            else:
                ident = item.strip()
                if re.fullmatch(r"[A-Za-z_]\w*", ident):
                    registered.append(ident)

    return root_name, components, registered


def test_frontend_library_ts_matches_backend_openui_spec_1_to_1() -> None:
    lib_path = _locate_library_ts()
    ts_source = lib_path.read_text(encoding="utf-8")
    root_name, ts_components, registered = _parse_library_ts(ts_source)

    expected_names = list(OPENUI_COMPONENT_MANIFEST.keys())
    assert len(expected_names) == 5
    assert root_name == OPENUI_ROOT_COMPONENT == "AnswerProse"
    assert set(ts_components.keys()) == set(expected_names)
    if registered:
        assert set(registered) == set(expected_names)

    for comp_name, spec in OPENUI_COMPONENT_MANIFEST.items():
        expected_args = spec["positional_args"]
        actual_args = ts_components[comp_name]
        assert [a["name"] for a in actual_args] == [a["name"] for a in expected_args], (
            f"Positional argument order mismatch for {comp_name}: "
            f"ts={[a['name'] for a in actual_args]} vs backend={[a['name'] for a in expected_args]}"
        )
        for ts_arg, be_arg in zip(actual_args, expected_args, strict=True):
            assert bool(ts_arg["optional"]) == bool(be_arg["optional"]), (
                f"Optionality mismatch on {comp_name}.{be_arg['name']}: "
                f"ts_optional={ts_arg['optional']} vs backend_optional={be_arg['optional']}"
            )


@pytest.mark.asyncio
async def test_openui_schema_http_endpoint_matches_manifest() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        resp = await client.get("/api/openui/schema")
        assert resp.status_code == 200, resp.text
        assert resp.json() == get_openui_schema_manifest()
