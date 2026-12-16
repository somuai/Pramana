"""Pramana terminal CLI — branded Triad Aperture banner, health, docs, and search."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

PRAMANA_VERSION = "1.0.0"
DEFAULT_API_URL = os.environ.get("PRAMANA_API_URL", "http://127.0.0.1:8000").rstrip("/")


def _supports_color(plain: bool = False) -> bool:
    if plain or os.environ.get("NO_COLOR"):
        return False
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


def format_banner(
    *,
    subtitle: str = "Enterprise Evidence & Hybrid RAG",
    color: bool = True,
) -> str:
    """Render the compact Triad Aperture Unicode/ANSI mark beside Pramana branding."""
    if color:
        ink = "\033[1;38;2;244;244;245m"
        blade = "\033[38;2;228;228;231m"
        cobalt = "\033[1;38;2;96;165;250m"
        muted = "\033[38;2;161;161;170m"
        reset = "\033[0m"
        return (
            f" {blade}◥▀▀▀▀▀◤{reset}  {ink}Pramana{reset} {cobalt}{PRAMANA_VERSION}{reset}\n"
            f"  {blade}◥{reset} {cobalt}●{reset} {blade}◤{reset}   {muted}{subtitle}{reset}\n"
            f"    {blade}▼{reset}"
        )
    return (
        f" ◥▀▀▀▀▀◤  Pramana {PRAMANA_VERSION}\n"
        f"  ◥ ● ◤   {subtitle}\n"
        f"    ▼"
    )


def _request_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach Pramana API at {url} ({exc.reason}). "
            "Ensure `docker compose up -d` is running or pass `--url`."
        ) from exc


def _cmd_health(args: argparse.Namespace, color: bool) -> int:
    data = _request_json(f"{args.url.rstrip('/')}/api/health", timeout=15.0)
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    status = data.get("status", "unknown")
    provider = data.get("active_llm_provider", "unknown")
    model = data.get("active_llm_model", "")
    corpus_v = data.get("corpus_version", "?")
    docs = data.get("document_count", 0)
    dim = data.get("embedding_dim", 384)
    print(format_banner(subtitle=f"status={status} · corpus=v{corpus_v}", color=color))
    print(f"  Provider   : {provider} ({model})")
    print(f"  Corpus     : {docs} docs indexed (v{corpus_v})")
    print(f"  Embeddings : {data.get('embedding_model')} ({dim}d)")
    print(f"  Reranker   : {data.get('rerank_model')}")
    print(f"  Stores     : postgres={'ok' if data.get('db') else 'down'} · redis={'ok' if data.get('redis') else 'down'}")
    return 0 if status == "healthy" else 1


def _cmd_docs(args: argparse.Namespace, color: bool) -> int:
    data = _request_json(f"{args.url.rstrip('/')}/api/documents", timeout=15.0)
    docs = data.get("documents", [])
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    print(format_banner(subtitle=f"Indexed Knowledge Base ({len(docs)} files)", color=color))
    if not docs:
        print("  (empty corpus — upload PDF/TXT files via web UI or POST /api/documents/upload)")
        return 0
    for item in docs:
        name = item.get("filename", "unknown")
        lang = str(item.get("language", "en")).upper()
        pages = item.get("page_count", "?")
        status = item.get("status", "indexed")
        print(f"  • {name:<44} [{lang} · {pages}p · {status}]")
    return 0


def _cmd_search(args: argparse.Namespace, color: bool) -> int:
    query = " ".join(args.query).strip()
    if not query:
        print("error: search query cannot be empty", file=sys.stderr)
        return 2

    payload: dict[str, Any] = {
        "query": query,
        "lang": args.lang,
        "pipeline_mode": args.mode,
    }
    if args.provider:
        payload["model_preference"] = args.provider

    data = _request_json(
        f"{args.url.rstrip('/')}/api/chat",
        method="POST",
        payload=payload,
        timeout=90.0,
    )
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    telemetry = data.get("telemetry", {}) or {}
    provider = telemetry.get("llm_provider") or telemetry.get("provider") or "auto"
    cache_tier = telemetry.get("cache_tier") or "cold"
    total_ms = float(telemetry.get("total_ms") or 0.0)
    ttft_ms = float(telemetry.get("ttft_ms") or 0.0)
    cost = float(telemetry.get("estimated_usd") or 0.0)
    abstained = bool(telemetry.get("abstained"))

    print(format_banner(subtitle=f"mode={args.mode} · provider={provider} · cache={cache_tier}", color=color))
    print()

    if abstained:
        print("  [Stage-1 Abstention · $0.00] Insufficient grounded evidence in indexed documents.")
    else:
        clauses = data.get("spoken_clauses") or []
        if clauses:
            for clause in clauses:
                print(f"  {clause}")
        else:
            print(f"  {data.get('openui', '').strip()}")

    citations = data.get("citations") or []
    if citations:
        print("\nSources:")
        seen: set[tuple[str, int]] = set()
        for idx, c in enumerate(citations, 1):
            doc = str(c.get("doc_name", "unknown"))
            page = int(c.get("page_number", 1))
            if (doc, page) in seen:
                continue
            seen.add((doc, page))
            rerank = float(c.get("rerank_score") or 0.0)
            rrf = float(c.get("rrf_score") or 0.0)
            print(f"  [{idx}] {doc}, p. {page}  (rerank {rerank:.3f} · rrf {rrf:.4f})")

    print(
        f"\nTelemetry: total={total_ms:.1f}ms · ttft={ttft_ms:.1f}ms · "
        f"tokens={telemetry.get('tokens_in', 0)}/{telemetry.get('tokens_out', 0)} · "
        f"cost=${cost:.5f}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pramana",
        description="Pramana Enterprise Evidence & Multilingual Hybrid RAG CLI",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="store_true",
        help="Show Pramana CLI version and exit",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="Disable ANSI colour output",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_API_URL,
        help=f"Pramana backend base URL (default: {DEFAULT_API_URL})",
    )

    sub = parser.add_subparsers(dest="command")

    p_health = sub.add_parser("health", help="Inspect service health and active model provider")
    p_health.add_argument("--json", action="store_true", help="Emit raw JSON response")

    p_docs = sub.add_parser("docs", help="List indexed PDF/TXT sources in Knowledge Base")
    p_docs.add_argument("--json", action="store_true", help="Emit raw JSON response")

    p_search = sub.add_parser("search", help="Run a grounded Hybrid RAG query over REST")
    p_search.add_argument("query", nargs="+", help="Question to verify against indexed sources")
    p_search.add_argument("--mode", choices=["optimized", "baseline"], default="optimized")
    p_search.add_argument("--lang", choices=["auto", "en", "hi", "bn"], default="auto")
    p_search.add_argument("--provider", choices=["auto", "bedrock", "gemini", "mock"], default=None)
    p_search.add_argument("--json", action="store_true", help="Emit raw JSON response")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    color = _supports_color(args.plain)

    if args.version:
        print(f"Pramana {PRAMANA_VERSION}")
        return 0

    if not args.command:
        print(format_banner(color=color))
        print()
        parser.print_help()
        return 0

    try:
        if args.command == "health":
            return _cmd_health(args, color)
        if args.command == "docs":
            return _cmd_docs(args, color)
        if args.command == "search":
            return _cmd_search(args, color)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
