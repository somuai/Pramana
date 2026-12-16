"""Functional tests for the Pramana terminal CLI (`app.cli`)."""

from __future__ import annotations

from unittest.mock import patch

from app.cli import PRAMANA_VERSION, format_banner, main


def test_cli_version_flag(capsys) -> None:
    rc = main(["--version"])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"Pramana {PRAMANA_VERSION}" in out


def test_cli_default_banner_renders_triad_mark(capsys) -> None:
    rc = main(["--plain"])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"Pramana {PRAMANA_VERSION}" in out
    assert "◥▀▀▀▀▀◤" in out
    assert "●" in out
    assert "▼" in out
    assert format_banner(color=False).startswith(" ◥▀▀▀▀▀◤")


def test_cli_health_command(capsys) -> None:
    sample = {
        "status": "healthy",
        "db": True,
        "redis": True,
        "active_llm_provider": "bedrock",
        "active_llm_model": "us.amazon.nova-2-lite-v1:0",
        "embedding_model": "intfloat/multilingual-e5-small",
        "embedding_dim": 384,
        "rerank_model": "jinaai/jina-reranker-v2-base-multilingual",
        "corpus_version": 223,
        "document_count": 17,
    }
    with patch("app.cli._request_json", return_value=sample) as mock_req:
        rc = main(["--plain", "health"])
    out = capsys.readouterr().out
    assert rc == 0
    mock_req.assert_called_once()
    assert "bedrock (us.amazon.nova-2-lite-v1:0)" in out
    assert "17 docs indexed (v223)" in out
    assert "postgres=ok · redis=ok" in out


def test_cli_docs_command(capsys) -> None:
    sample = {
        "documents": [
            {
                "filename": "NIST.SP.800-53r5.pdf",
                "language": "en",
                "page_count": 492,
                "status": "indexed",
            }
        ],
        "total": 1,
        "corpus_version": 223,
    }
    with patch("app.cli._request_json", return_value=sample):
        rc = main(["--plain", "docs"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "NIST.SP.800-53r5.pdf" in out
    assert "492p" in out


def test_cli_search_command(capsys) -> None:
    sample = {
        "openui": "root = Stack([])",
        "spoken_clauses": [
            "Tier-0 services require a 5-minute RPO and 15-minute RTO."
        ],
        "citations": [
            {
                "doc_name": "02_dr_runbook.pdf",
                "page_number": 1,
                "rerank_score": 0.912,
                "rrf_score": 0.0328,
            }
        ],
        "telemetry": {
            "provider": "bedrock",
            "cache_tier": "tier1_exact",
            "total_ms": 4.2,
            "ttft_ms": 0.0,
            "tokens_in": 0,
            "tokens_out": 0,
            "estimated_usd": 0.0,
            "abstained": False,
        },
    }
    with patch("app.cli._request_json", return_value=sample):
        rc = main(["--plain", "search", "Tier-0 RPO"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Tier-0 services require a 5-minute RPO and 15-minute RTO." in out
    assert "[1] 02_dr_runbook.pdf, p. 1" in out
    assert "provider=bedrock · cache=tier1_exact" in out
