"""45-case multilingual evaluation runner asserting all 4 accuracy/recall/citation/rejection gates."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import statistics
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_BN_HI_DIGIT_MAP = str.maketrans("০১২৩৪৫৬৭৮৯०१२३४५६७८९", "01234567890123456789")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def _normalize_eval_text(text: str) -> str:
    norm = unicodedata.normalize("NFC", text).translate(_BN_HI_DIGIT_MAP).lower()
    # Canonicalize unit spacing like "24GB" <-> "24 gb" and remove thin commas inside numbers
    norm = re.sub(r"(\d)\s+([a-z%])", r"\1\2", norm)
    return norm


async def _judge_with_gemini(
    query: str,
    expected_facts: list[str],
    generated_openui: str,
) -> bool | None:
    """Optional semantic rubric judge via Gemini 4 Hydrogen when GEMINI_API_KEY is present."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    from app.core.config import get_settings
    from app.generation.llm_gateway import GeminiProvider

    settings = get_settings()
    provider = GeminiProvider(
        api_key=api_key,
        model_id=settings.gemini_model,
        judge_model_id=settings.gemini_judge_model,
    )
    prompt = (
        "Evaluate if the assistant response accurately captures ALL required facts without hallucination.\n"
        f"Query: {query}\n"
        f"Required Facts: {expected_facts}\n"
        f"Generated Response: {generated_openui}\n"
        "Respond with strictly JSON: {\"pass\": true} or {\"pass\": false}."
    )
    raw = await provider.judge_answer(prompt)
    return '"pass": true' in raw.lower() or '"pass":true' in raw.lower()


async def run_evals(
    dataset_path: Path,
    base_url: str,
    provider: str,
    use_judge: bool,
    verbose: bool,
    output_json: Path | None = None,
    no_assert: bool = False,
) -> dict[str, Any]:
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert len(cases) == 45, f"Expected 45 eval cases, found {len(cases)}"

    answerable_cases = [c for c in cases if c["answerable"]]
    unanswerable_cases = [c for c in cases if not c["answerable"]]

    recall_hits = 0
    citation_hits = 0
    answer_hits = 0
    rejection_hits = 0

    lang_totals: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}
    lang_recall_hits: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}
    lang_cite_hits: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}
    lang_answer_hits: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}
    lang_unans_totals: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}
    lang_unans_rejected: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}

    ans_top_scores: list[float] = []
    unans_top_scores: list[float] = []
    stage1_rejections = 0
    stage2_rejections = 0
    case_records: list[dict[str, Any]] = []
    all_total_ms: list[float] = []
    all_retrieval_ms: list[float] = []
    all_rerank_ms: list[float] = []
    all_ttft_ms: list[float] = []
    total_tokens_in = 0
    total_tokens_out = 0
    total_cost_usd = 0.0

    # Ensure evals measure live retrieval + primary LLM rather than prior burst/benchmark cache artifacts
    redis_url = os.environ.get("REDIS_URL", "").strip()
    if redis_url:
        try:
            import redis.asyncio as aioredis

            rc = aioredis.from_url(redis_url, decode_responses=False)
            await rc.flushdb()
            await rc.aclose()
        except Exception:
            pass

    bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
    headers = {"X-Benchmark-Run": bypass_token} if bypass_token else {}
    async with httpx.AsyncClient(base_url=base_url, timeout=90.0, headers=headers) as client:
        health = (await client.get("/api/health")).json()
        active_provider = health.get("active_llm_provider", "unknown")
        active_model = health.get("active_llm_model", "unknown")
        corpus_version = health.get("corpus_version")
        document_count = health.get("document_count")
        if provider != "auto" and provider != active_provider:
            print(
                f"[eval] Note: server active_llm_provider={active_provider} "
                f"(requested --provider={provider}; running against live server)"
            )

        for case in cases:
            t0 = time.perf_counter()
            http_retries = 0
            resp = None
            last_err = ""
            for attempt in range(1, 5):
                try:
                    r = await client.post(
                        "/api/chat",
                        json={
                            "query": case["query"],
                            "lang": case["lang"],
                            "pipeline_mode": "optimized",
                        },
                    )
                    if r.status_code == 503 and attempt < 4:
                        http_retries += 1
                        retry_after = float(r.headers.get("Retry-After", "2") or "2")
                        await asyncio.sleep(min(8.0, retry_after * attempt))
                        continue
                    resp = r
                    break
                except (httpx.ReadTimeout, httpx.ConnectError) as exc:
                    last_err = str(exc)
                    if attempt < 4:
                        http_retries += 1
                        await asyncio.sleep(2.0 * attempt)
                        continue
                    break
            wall_ms = (time.perf_counter() - t0) * 1000.0
            if resp is None or resp.status_code >= 400:
                status = resp.status_code if resp is not None else 0
                detail = resp.text[:300] if resp is not None else last_err
                print(f"[{case['id']}] ERROR status={status} retries={http_retries} detail={detail[:120]}")
                case_records.append(
                    {
                        "id": case["id"],
                        "lang": case["lang"],
                        "answerable": case["answerable"],
                        "query": case["query"],
                        "error_status": status,
                        "error_detail": detail,
                        "http_retries": http_retries,
                        "total_ms": round(wall_ms, 2),
                    }
                )
                if case["answerable"]:
                    lang_totals[case["lang"]] += 1
                else:
                    lang_unans_totals[case["lang"]] += 1
                all_total_ms.append(wall_ms)
                continue
            data = resp.json()
            tel = data["telemetry"]
            citations = data["citations"]
            verified_citations = data["verified_citations"]
            stripped_citations = data["stripped_citations"]
            openui = data["openui"]
            abstained = bool(tel["abstained"])
            top_score = max((c["rerank_score"] for c in citations), default=0.0)

            lat_total = float(tel.get("total_ms") or wall_ms)
            lat_ret = float(tel.get("retrieval_ms") or 0.0)
            lat_rr = float(tel.get("rerank_ms") or 0.0)
            lat_ttft = float(tel.get("ttft_ms") or 0.0)
            tok_in = int(tel.get("tokens_in") or 0)
            tok_out = int(tel.get("tokens_out") or 0)
            est_usd = float(tel.get("estimated_usd") or 0.0)

            all_total_ms.append(lat_total)
            all_retrieval_ms.append(lat_ret)
            all_rerank_ms.append(lat_rr)
            all_ttft_ms.append(lat_ttft)
            total_tokens_in += tok_in
            total_tokens_out += tok_out
            total_cost_usd += est_usd

            if case["answerable"]:
                lang = case["lang"]
                lang_totals[lang] += 1
                ans_top_scores.append(top_score)

                exp_doc = case["expected_doc"]
                exp_page = case["expected_page"]
                retrieved_match = any(
                    c["doc_name"] == exp_doc and int(c["page_number"]) == int(exp_page)
                    for c in citations[:5]
                )
                if retrieved_match:
                    recall_hits += 1
                    lang_recall_hits[lang] += 1

                # Citation accuracy: verified inline citation exists matching expected doc+page and zero fabricated leaks
                cite_match = (
                    not abstained
                    and len(stripped_citations) == 0
                    and any(
                        vc["doc_name"] == exp_doc and int(vc["page_number"]) == int(exp_page)
                        for vc in verified_citations
                    )
                )
                if cite_match:
                    citation_hits += 1
                    lang_cite_hits[lang] += 1

                norm_out = _normalize_eval_text(openui)
                missing_facts = [
                    fact for fact in case["required_facts"] if _normalize_eval_text(fact) not in norm_out
                ]
                facts_ok = not abstained and len(missing_facts) == 0
                judge_override = False
                if use_judge and not facts_ok and not abstained:
                    judged = await _judge_with_gemini(
                        case["query"], case["required_facts"], openui
                    )
                    if judged is True:
                        facts_ok = True
                        judge_override = True

                if facts_ok:
                    answer_hits += 1
                    lang_answer_hits[lang] += 1

                record: dict[str, Any] = {
                    "id": case["id"],
                    "lang": lang,
                    "answerable": True,
                    "query": case["query"],
                    "expected_doc": exp_doc,
                    "expected_page": exp_page,
                    "required_facts": case["required_facts"],
                    "recall_at_5": retrieved_match,
                    "citation_correct": cite_match,
                    "answer_correct": facts_ok,
                    "judge_override": judge_override,
                    "abstained": abstained,
                    "missing_facts": missing_facts,
                    "top_score": round(top_score, 4),
                    "verified_citations": verified_citations,
                    "stripped_citations": stripped_citations,
                    "top_citations": [
                        {
                            "doc_name": c["doc_name"],
                            "page_number": int(c["page_number"]),
                            "rerank_score": round(float(c["rerank_score"]), 4),
                            "rrf_score": round(float(c.get("rrf_score", 0.0)), 4),
                        }
                        for c in citations[:5]
                    ],
                    "cache_tier": tel.get("cache_tier"),
                    "total_ms": round(lat_total, 2),
                    "retrieval_ms": round(lat_ret, 2),
                    "rerank_ms": round(lat_rr, 2),
                    "ttft_ms": round(lat_ttft, 2),
                    "tokens_in": tok_in,
                    "tokens_out": tok_out,
                    "estimated_usd": round(est_usd, 8),
                }
                if not (retrieved_match and cite_match and facts_ok):
                    record["openui_output"] = openui
                case_records.append(record)

                if verbose or not (retrieved_match and cite_match and facts_ok):
                    print(
                        f"[{case['id']}] ans={facts_ok} recall={retrieved_match} "
                        f"cite={cite_match} abstained={abstained} top_score={top_score:.3f} "
                        f"ms={lat_total:.0f} cost=${est_usd:.5f}"
                    )
            else:
                lang = case["lang"]
                lang_unans_totals[lang] += 1
                unans_top_scores.append(top_score)
                stage = "leaked"
                if abstained:
                    rejection_hits += 1
                    lang_unans_rejected[lang] += 1
                    if float(tel["estimated_usd"]) == 0.0 and int(tel["tokens_in"]) == 0:
                        stage1_rejections += 1
                        stage = "stage1"
                    else:
                        stage2_rejections += 1
                        stage = "stage2"
                u_record: dict[str, Any] = {
                    "id": case["id"],
                    "lang": lang,
                    "answerable": False,
                    "query": case["query"],
                    "rejected": abstained,
                    "rejection_stage": stage,
                    "top_score": round(top_score, 4),
                    "top_citations": [
                        {
                            "doc_name": c["doc_name"],
                            "page_number": int(c["page_number"]),
                            "rerank_score": round(float(c["rerank_score"]), 4),
                        }
                        for c in citations[:3]
                    ],
                    "cache_tier": tel.get("cache_tier"),
                    "total_ms": round(lat_total, 2),
                    "retrieval_ms": round(lat_ret, 2),
                    "rerank_ms": round(lat_rr, 2),
                    "ttft_ms": round(lat_ttft, 2),
                    "tokens_in": tok_in,
                    "tokens_out": tok_out,
                    "estimated_usd": round(est_usd, 8),
                }
                if not abstained:
                    u_record["openui_output"] = openui
                case_records.append(u_record)
                if verbose or not abstained:
                    print(
                        f"[{case['id']}] rejected={abstained} stage={stage} top_score={top_score:.3f} "
                        f"ms={lat_total:.0f} cost=${est_usd:.5f}"
                    )

    recall_rate = recall_hits / len(answerable_cases)
    citation_rate = citation_hits / len(answerable_cases)
    answer_rate = answer_hits / len(answerable_cases)
    rejection_rate = rejection_hits / len(unanswerable_cases)

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "active_provider": active_provider,
        "active_model": active_model,
        "corpus_version": corpus_version,
        "document_count": document_count,
        "total_cases": len(cases),
        "answerable_cases": len(answerable_cases),
        "unanswerable_cases": len(unanswerable_cases),
        "retrieval_recall_at_5": round(recall_rate, 4),
        "source_citation_accuracy": round(citation_rate, 4),
        "answer_accuracy": round(answer_rate, 4),
        "answer_accuracy_by_lang": {
            lang: round(lang_answer_hits[lang] / max(1, lang_totals[lang]), 4)
            for lang in ("en", "hi", "bn")
        },
        "metrics_by_lang": {
            lang: {
                "answerable_n": lang_totals[lang],
                "recall_hits": lang_recall_hits[lang],
                "recall_at_5": round(lang_recall_hits[lang] / max(1, lang_totals[lang]), 4),
                "answer_hits": lang_answer_hits[lang],
                "answer_accuracy": round(lang_answer_hits[lang] / max(1, lang_totals[lang]), 4),
                "citation_hits": lang_cite_hits[lang],
                "citation_accuracy": round(lang_cite_hits[lang] / max(1, lang_totals[lang]), 4),
                "unanswerable_n": lang_unans_totals[lang],
                "unanswerable_rejected": lang_unans_rejected[lang],
                "rejection_rate": round(lang_unans_rejected[lang] / max(1, lang_unans_totals[lang]), 4),
            }
            for lang in ("en", "hi", "bn")
        },
        "unanswerable_rejection_rate": round(rejection_rate, 4),
        "stage1_rejections": stage1_rejections,
        "stage2_rejections": stage2_rejections,
        "answerable_score_stats": {
            "min": round(min(ans_top_scores), 4),
            "median": round(statistics.median(ans_top_scores), 4),
            "max": round(max(ans_top_scores), 4),
        },
        "unanswerable_score_stats": {
            "min": round(min(unans_top_scores), 4),
            "median": round(statistics.median(unans_top_scores), 4),
            "max": round(max(unans_top_scores), 4),
        },
        "latency_ms": {
            "total_p50": round(_percentile(all_total_ms, 50), 2),
            "total_p95": round(_percentile(all_total_ms, 95), 2),
            "retrieval_p50": round(_percentile(all_retrieval_ms, 50), 2),
            "retrieval_p95": round(_percentile(all_retrieval_ms, 95), 2),
            "rerank_p50": round(_percentile(all_rerank_ms, 50), 2),
            "rerank_p95": round(_percentile(all_rerank_ms, 95), 2),
            "ttft_p50": round(_percentile(all_ttft_ms, 50), 2),
            "ttft_p95": round(_percentile(all_ttft_ms, 95), 2),
        },
        "cost": {
            "total_tokens_in": total_tokens_in,
            "total_tokens_out": total_tokens_out,
            "total_estimated_usd": round(total_cost_usd, 6),
            "cost_per_1k_queries_usd": round((total_cost_usd / max(1, len(cases))) * 1000.0, 4),
        },
    }
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(
            json.dumps({"summary": summary, "cases": case_records}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    print("\n=== PRAMANA EVAL SUMMARY ===")
    print(json.dumps(summary, indent=2))

    if not no_assert:
        assert recall_rate >= 0.85, f"Retrieval Recall@5 {recall_rate:.2%} < 85%"
        assert answer_rate >= 0.85, f"Answer Accuracy {answer_rate:.2%} < 85%"
        assert citation_rate >= 0.90, f"Citation Accuracy {citation_rate:.2%} < 90%"
        assert rejection_rate >= 0.90, f"Unanswerable Rejection {rejection_rate:.2%} < 90%"
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 45-case multilingual RAG evals.")
    parser.add_argument("--dataset", type=Path, default=Path("evals/eval_dataset.json"))
    parser.add_argument("--base-url", type=str, default="http://127.0.0.1:8000")
    parser.add_argument("--provider", type=str, default="auto", choices=["auto", "bedrock", "gemini", "mock"])
    parser.add_argument("--judge", action="store_true", help="Enable Gemini 4 Hydrogen judge fallback.")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--output-json", type=Path, default=None, help="Persist full per-case diagnostics JSON.")
    parser.add_argument("--no-assert", action="store_true", help="Write summary/JSON without exiting on gate failure.")
    args = parser.parse_args()

    asyncio.run(
        run_evals(
            dataset_path=args.dataset,
            base_url=args.base_url,
            provider=args.provider,
            use_judge=args.judge,
            verbose=args.verbose,
            output_json=args.output_json,
            no_assert=args.no_assert,
        )
    )


if __name__ == "__main__":
    main()
