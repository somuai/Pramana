"""45-case multilingual evaluation runner asserting all 4 accuracy/recall/citation/rejection gates."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import unicodedata
from pathlib import Path
from typing import Any

import httpx

_BN_HI_DIGIT_MAP = str.maketrans("০১২৩৪৫৬৭৮৯०१२३४५६७८९", "01234567890123456789")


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
    lang_answer_hits: dict[str, int] = {"en": 0, "hi": 0, "bn": 0}

    ans_top_scores: list[float] = []
    unans_top_scores: list[float] = []
    stage1_rejections = 0
    stage2_rejections = 0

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
    async with httpx.AsyncClient(base_url=base_url, timeout=60.0, headers=headers) as client:
        health = (await client.get("/api/health")).json()
        active_provider = health.get("active_llm_provider", "unknown")
        if provider != "auto" and provider != active_provider:
            print(
                f"[eval] Note: server active_llm_provider={active_provider} "
                f"(requested --provider={provider}; running against live server)"
            )

        for case in cases:
            resp = await client.post(
                "/api/chat",
                json={
                    "query": case["query"],
                    "lang": case["lang"],
                    "pipeline_mode": "optimized",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            tel = data["telemetry"]
            citations = data["citations"]
            verified_citations = data["verified_citations"]
            stripped_citations = data["stripped_citations"]
            openui = data["openui"]
            abstained = bool(tel["abstained"])
            top_score = max((c["rerank_score"] for c in citations), default=0.0)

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

                norm_out = _normalize_eval_text(openui)
                facts_ok = not abstained and all(
                    _normalize_eval_text(fact) in norm_out
                    for fact in case["required_facts"]
                )
                if use_judge and not facts_ok and not abstained:
                    judged = await _judge_with_gemini(
                        case["query"], case["required_facts"], openui
                    )
                    if judged is True:
                        facts_ok = True

                if facts_ok:
                    answer_hits += 1
                    lang_answer_hits[lang] += 1

                if verbose or not (retrieved_match and cite_match and facts_ok):
                    print(
                        f"[{case['id']}] ans={facts_ok} recall={retrieved_match} "
                        f"cite={cite_match} abstained={abstained} top_score={top_score:.3f}"
                    )
            else:
                unans_top_scores.append(top_score)
                if abstained:
                    rejection_hits += 1
                    if float(tel["estimated_usd"]) == 0.0 and int(tel["tokens_in"]) == 0:
                        stage1_rejections += 1
                    else:
                        stage2_rejections += 1
                if verbose or not abstained:
                    print(
                        f"[{case['id']}] rejected={abstained} top_score={top_score:.3f} "
                        f"cost=${tel['estimated_usd']:.4f}"
                    )

    recall_rate = recall_hits / len(answerable_cases)
    citation_rate = citation_hits / len(answerable_cases)
    answer_rate = answer_hits / len(answerable_cases)
    rejection_rate = rejection_hits / len(unanswerable_cases)

    summary = {
        "active_provider": active_provider,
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
    }
    print("\n=== PRAMANA EVAL SUMMARY ===")
    print(json.dumps(summary, indent=2))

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
    args = parser.parse_args()

    asyncio.run(
        run_evals(
            dataset_path=args.dataset,
            base_url=args.base_url,
            provider=args.provider,
            use_judge=args.judge,
            verbose=args.verbose,
        )
    )


if __name__ == "__main__":
    main()
