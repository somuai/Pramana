"""10-simultaneous-user concurrency & latency benchmark runner auto-writing docs/BENCHMARK_REPORT.md."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_BENCH_QUERIES: tuple[tuple[str, str], ...] = (
    ("What is the privileged admin SSO session lifetime and FIDO2 MFA policy?", "en"),
    ("What are the Tier-0 RPO and RTO targets and Sev-1 RCA deadline?", "en"),
    ("Why does Pramana use pgvector halfvec instead of OpenSearch Serverless?", "en"),
    ("What is the remote work ergonomics stipend and monthly internet allowance?", "en"),
    ("What encryption and subprocessor notice period apply to Tier-1 vendors?", "en"),
    ("Compare Starter, Growth, and Enterprise API rate limits and uptime SLAs.", "en"),
    ("What MacBook hardware do Engineering hires receive and when is MDM wipe issued?", "en"),
    ("How long are WORM audit logs retained and what is the GDPR DSAR SLA?", "en"),
    ("मातृत्व अवकाश कितने सप्ताह का है और दैनिक यात्रा भोजन सीमा क्या है?", "hi"),
    ("প্রিভিলেজড অ্যাডমিন সেশনের মেয়াদ কত ঘণ্টা এবং Sev-1 RCA সময়সীমা কী?", "bn"),
)

_PARAPHRASE_QUERIES: tuple[tuple[str, str], ...] = (
    ("Tell me the FIDO2 MFA rule and max SSO session hours for admins.", "en"),
    ("Give me Tier-0 RPO/RTO numbers and the Sev-1 post-incident review SLA.", "en"),
    ("Compare OpenSearch Serverless minimum monthly floor against pgvector halfvec savings.", "en"),
    ("How much is the remote home office stipend and monthly internet reimbursement?", "en"),
    ("What TLS/AES encryption and DPA subprocessor notice days apply to Tier-1 vendors?", "en"),
    ("Summarize Starter vs Growth vs Enterprise API rate limits and uptime targets.", "en"),
    ("Which MacBook do engineers get and how fast is offboarding remote wipe?", "en"),
    ("What is WORM audit log retention and the GDPR DSAR turnaround SLA?", "en"),
    ("कर्मचारियों के मातृत्व अवकाश सप्ताह और यात्रा भोजन दैनिक सीमा बताएं।", "hi"),
    ("অ্যাডমিন সেশনের সর্বোচ্চ ঘণ্টা এবং Sev-1 ঘটনার RCA সময় কত?", "bn"),
)

# 10 additional distinct cold queries (no semantic overlap with _BENCH_QUERIES) so
# 10-user x 2-round cold benchmarks measure 20/20 true cache misses.
_EXTRA_COLD_QUERIES: tuple[tuple[str, str], ...] = (
    ("How fast do emergency break-glass root credentials expire and how often do API keys rotate?", "en"),
    ("How often does SRE run regional failover drills and what triggers P1 remediation?", "en"),
    ("What are the four mandatory cloud tags and monthly budget throttling thresholds?", "en"),
    ("What are domestic and international business travel meal caps and Concur receipt rules?", "en"),
    ("Within how many days must Tier-1 vendors remediate critical and high pentest findings?", "en"),
    ("What Enterprise SLA service credit applies below 99.9% uptime and when are claims due?", "en"),
    ("What canary traffic stages, error rollback limits, and Friday deploy freeze hours apply?", "en"),
    ("How does Stage 1 abstention compare to Stage 2 INSUFFICIENT_EVIDENCE citation checks?", "en"),
    ("सभी संवेदनशील डेटाबेस पर कौन सा एन्क्रिप्शन लागू है और लॉगिन में कौन सा MFA अनिवार्य है?", "hi"),
    ("ক্যানারি রোলআউট ধাপ কত শতাংশ ট্রাফিকে হয় এবং সাবপ্রসেসরের নোটিশ সময় কত দিন?", "bn"),
)

_CONCURRENT_COLD_BANK: tuple[tuple[str, str], ...] = _BENCH_QUERIES + _EXTRA_COLD_QUERIES
_CONCURRENT_WARM_BANK: tuple[tuple[str, str], ...] = _BENCH_QUERIES + _PARAPHRASE_QUERIES


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


async def _flush_redis(redis_url: str) -> None:
    import redis.asyncio as aioredis

    client = aioredis.from_url(redis_url, decode_responses=False)
    try:
        await client.flushdb()
    finally:
        await client.aclose()


async def _run_concurrent_users(
    client: httpx.AsyncClient,
    users: int,
    rounds: int,
    mode: str,
    query_bank: tuple[tuple[str, str], ...],
) -> list[dict[str, Any]]:
    async def _worker(user_idx: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for r_idx in range(rounds):
            q_text, lang = query_bank[(user_idx * rounds + r_idx) % len(query_bank)]
            t0 = asyncio.get_running_loop().time()
            try:
                resp = await client.post(
                    "/api/chat",
                    json={"query": q_text, "lang": lang, "pipeline_mode": mode},
                )
                elapsed_ms = (asyncio.get_running_loop().time() - t0) * 1000.0
                if resp.status_code == 200:
                    data = resp.json()
                    tel = data["telemetry"]
                    rows.append(
                        {
                            "ok": True,
                            "wall_ms": elapsed_ms,
                            "pipeline_only_ms": float(tel["retrieval_ms"]) + float(tel["rerank_ms"]),
                            "retrieval_ms": float(tel["retrieval_ms"]),
                            "rerank_ms": float(tel["rerank_ms"]),
                            "ttft_ms": float(tel["ttft_ms"]),
                            "total_ms": float(tel["total_ms"]),
                            "batch_size": int(tel["batch_size"]),
                            "queue_wait_ms": float(tel["queue_wait_ms"]),
                            "cache_tier": tel["cache_tier"] or "miss",
                            "estimated_usd": float(tel["estimated_usd"]),
                            "tokens_in": int(tel["tokens_in"]),
                            "tokens_out": int(tel["tokens_out"]),
                        }
                    )
                else:
                    rows.append({"ok": False, "wall_ms": elapsed_ms, "error": resp.status_code})
            except Exception as exc:
                elapsed_ms = (asyncio.get_running_loop().time() - t0) * 1000.0
                rows.append({"ok": False, "wall_ms": elapsed_ms, "error": str(exc)})
        return rows

    nested = await asyncio.gather(*(_worker(u) for u in range(users)))
    return [item for sub in nested for item in sub]


async def _run_single_stream_cold(
    client: httpx.AsyncClient,
    mode: str,
    query_bank: tuple[tuple[str, str], ...],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for q_text, lang in query_bank:
        t0 = asyncio.get_running_loop().time()
        resp = await client.post(
            "/api/chat",
            json={"query": q_text, "lang": lang, "pipeline_mode": mode},
        )
        elapsed_ms = (asyncio.get_running_loop().time() - t0) * 1000.0
        resp.raise_for_status()
        tel = resp.json()["telemetry"]
        rows.append(
            {
                "ok": True,
                "wall_ms": elapsed_ms,
                "pipeline_only_ms": float(tel["retrieval_ms"]) + float(tel["rerank_ms"]),
                "retrieval_ms": float(tel["retrieval_ms"]),
                "rerank_ms": float(tel["rerank_ms"]),
                "ttft_ms": float(tel["ttft_ms"]),
                "total_ms": float(tel["total_ms"]),
                "batch_size": int(tel["batch_size"]),
                "queue_wait_ms": float(tel["queue_wait_ms"]),
                "cache_tier": tel["cache_tier"] or "miss",
                "estimated_usd": float(tel["estimated_usd"]),
            }
        )
    return rows


def _summarize(name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok_rows = [r for r in rows if r.get("ok")]
    walls = [r["wall_ms"] for r in ok_rows]
    pipes = [r["pipeline_only_ms"] for r in ok_rows]
    ttfts = [r["ttft_ms"] for r in ok_rows]
    batches = Counter(r["batch_size"] for r in ok_rows)
    tiers = Counter(r["cache_tier"] for r in ok_rows)
    avg_usd = statistics.mean(r["estimated_usd"] for r in ok_rows) if ok_rows else 0.0

    return {
        "phase": name,
        "requests": len(rows),
        "success_rate": len(ok_rows) / max(1, len(rows)),
        "p50_ms": round(_percentile(walls, 50), 2),
        "p95_ms": round(_percentile(walls, 95), 2),
        "p99_ms": round(_percentile(walls, 99), 2),
        "pipeline_only_p95_ms": round(_percentile(pipes, 95), 2),
        "ttft_p95_ms": round(_percentile(ttfts, 95), 2),
        "avg_queue_wait_ms": round(
            statistics.mean(r["queue_wait_ms"] for r in ok_rows) if ok_rows else 0.0, 2
        ),
        "batch_distribution": dict(sorted(batches.items())),
        "cache_tiers": dict(tiers),
        "cost_per_1k_usd": round(avg_usd * 1000.0, 4),
    }


def _render_markdown_report(
    *,
    health: dict[str, Any],
    users: int,
    single_base: dict[str, Any],
    single_opt: dict[str, Any],
    conc_base: dict[str, Any],
    conc_opt_cold: dict[str, Any],
    conc_opt_warm: dict[str, Any],
    cold_concurrent_pipeline_reduction: float,
    cold_single_pipeline_reduction: float,
    cold_e2e_reduction: float,
    warm_e2e_reduction: float,
) -> str:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    arch = f"{platform.machine()} / CPU ({os.cpu_count() or 'N/A'} cores)"

    return f"""# Pramana Performance & Concurrency Benchmark Report

**Generated:** {now_iso}  
**Environment:** CPU-only Docker Compose (`{arch}`)  
**Active LLM Provider:** `{health.get('active_llm_provider')}` (`{health.get('active_llm_model')}`)  
**Embedding / Rerank Models:** `{health.get('embedding_model')}` (`halfvec(384)`) + `{health.get('rerank_model')}`  
**Corpus Version:** `v{health.get('corpus_version')}` ({health.get('document_count')} EN/HI/BN documents)

---

## 1. End-to-End & Pipeline-Only Latency Summary ({users} Simultaneous Users)

| Benchmark Phase | Requests | Success Rate | Pipeline-Only P95 (Embed+Hybrid+Rerank) | End-to-End P50 | End-to-End P95 | End-to-End P99 | TTFT P95 | Cost / 1,000 Queries |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Single-Stream Cold)** | {single_base['requests']} | {single_base['success_rate']:.1%} | {single_base['pipeline_only_p95_ms']:.1f} ms | {single_base['p50_ms']:.1f} ms | {single_base['p95_ms']:.1f} ms | {single_base['p99_ms']:.1f} ms | {single_base['ttft_p95_ms']:.1f} ms | ${single_base['cost_per_1k_usd']:.4f} |
| **Optimized (Single-Stream Cold)** | {single_opt['requests']} | {single_opt['success_rate']:.1%} | {single_opt['pipeline_only_p95_ms']:.1f} ms | {single_opt['p50_ms']:.1f} ms | {single_opt['p95_ms']:.1f} ms | {single_opt['p99_ms']:.1f} ms | {single_opt['ttft_p95_ms']:.1f} ms | ${single_opt['cost_per_1k_usd']:.4f} |
| **Baseline ({users}-User Concurrent, Shared Baseline)** | {conc_base['requests']} | {conc_base['success_rate']:.1%} | {conc_base['pipeline_only_p95_ms']:.1f} ms | {conc_base['p50_ms']:.1f} ms | {conc_base['p95_ms']:.1f} ms | {conc_base['p99_ms']:.1f} ms | {conc_base['ttft_p95_ms']:.1f} ms | ${conc_base['cost_per_1k_usd']:.4f} |
| **Optimized Cold ({users}-User Concurrent)** | {conc_opt_cold['requests']} | {conc_opt_cold['success_rate']:.1%} | {conc_opt_cold['pipeline_only_p95_ms']:.1f} ms | {conc_opt_cold['p50_ms']:.1f} ms | {conc_opt_cold['p95_ms']:.1f} ms | {conc_opt_cold['p99_ms']:.1f} ms | {conc_opt_cold['ttft_p95_ms']:.1f} ms | ${conc_opt_cold['cost_per_1k_usd']:.4f} |
| **Optimized Warm ({users}-User Concurrent)** | {conc_opt_warm['requests']} | {conc_opt_warm['success_rate']:.1%} | {conc_opt_warm['pipeline_only_p95_ms']:.1f} ms | {conc_opt_warm['p50_ms']:.1f} ms | {conc_opt_warm['p95_ms']:.1f} ms | {conc_opt_warm['p99_ms']:.1f} ms | {conc_opt_warm['ttft_p95_ms']:.1f} ms | ${conc_opt_warm['cost_per_1k_usd']:.4f} |

---

## 2. Acceptance Gate Deltas (Compared Against Shared {users}-User Baseline P95 = `{conc_base['p95_ms']:.1f} ms`)

- **Cold-Cache Pipeline-Only P95 Reduction ({users} Concurrent Users):** **{cold_concurrent_pipeline_reduction:.1%}** (Single-Stream Isolated: **{cold_single_pipeline_reduction:.1%}**, Target: `≥ 20.0%`)
- **Cold-Cache End-to-End P95 Reduction ({users} Concurrent Users vs Shared Baseline):** **{cold_e2e_reduction:.1%}** (`{conc_opt_cold['p95_ms']:.1f} ms` vs `{conc_base['p95_ms']:.1f} ms`, Target: `≥ 20.0%`)
- **Warm-Cache End-to-End P95 Reduction ({users} Concurrent Users vs Shared Baseline):** **{warm_e2e_reduction:.1%}** (`{conc_opt_warm['p95_ms']:.1f} ms` vs `{conc_base['p95_ms']:.1f} ms`, Target: `≥ 20.0%`)
- **10-User Concurrency Success Rate:** **{min(conc_opt_cold['success_rate'], conc_opt_warm['success_rate']):.1%}** (Target: `≥ 99.0%`)

---

## 3. Micro-Batching (`AsyncDynamicBatcher`) & Cache Tier Distributions

| Phase | Batch Size Distribution (`batch_size: count`) | Avg Queue Wait | Cache Tier Hits |
| :--- | :--- | :---: | :--- |
| Baseline ({users}-User Concurrent) | `{conc_base['batch_distribution']}` | {conc_base['avg_queue_wait_ms']:.2f} ms | `{conc_base['cache_tiers']}` |
| Optimized Cold ({users}-User Concurrent) | `{conc_opt_cold['batch_distribution']}` | {conc_opt_cold['avg_queue_wait_ms']:.2f} ms | `{conc_opt_cold['cache_tiers']}` |
| Optimized Warm ({users}-User Concurrent) | `{conc_opt_warm['batch_distribution']}` | {conc_opt_warm['avg_queue_wait_ms']:.2f} ms | `{conc_opt_warm['cache_tiers']}` |
"""


async def run_benchmarks(
    base_url: str,
    redis_url: str,
    users: int,
    rounds: int,
    provider: str,
    report_path: Path,
) -> dict[str, Any]:
    limits = httpx.Limits(max_connections=max(32, users * 4), max_keepalive_connections=32)
    bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
    headers = {"X-Benchmark-Run": bypass_token} if bypass_token else {}
    async with httpx.AsyncClient(
        base_url=base_url, timeout=180.0, limits=limits, headers=headers
    ) as client:
        health = (await client.get("/api/health")).json()
        active_provider = str(health.get("active_llm_provider", "mock"))
        if provider != "auto" and provider != active_provider:
            print(
                f"[bench] Note: live server active_llm_provider={active_provider} "
                f"(requested --provider={provider})"
            )

        # Warm ONNX / PG / HTTP pools once
        await client.post(
            "/api/chat",
            json={"query": _BENCH_QUERIES[0][0], "lang": "en", "pipeline_mode": "baseline"},
        )

        # 1. Single-stream Cold-Cache comparison (Pipeline-Only + End-to-End Cold P95)
        await _flush_redis(redis_url)
        single_base_rows = await _run_single_stream_cold(client, "baseline", _BENCH_QUERIES)
        await _flush_redis(redis_url)
        single_opt_rows = await _run_single_stream_cold(client, "optimized", _BENCH_QUERIES)

        if active_provider != "mock":
            # Prevent preceding single-stream cloud RPM bursts from throttling 10-user baseline
            await asyncio.sleep(12.0)

        # 2. ONE Shared 10-Simultaneous-User Baseline vs Cold Optimized vs Warm Optimized
        await _flush_redis(redis_url)
        conc_base_rows = await _run_concurrent_users(
            client, users, rounds, "baseline", _CONCURRENT_COLD_BANK
        )

        if active_provider != "mock":
            # Refill cloud provider RPM/TPS bucket so concurrent cold isn't penalized by baseline's burst
            await asyncio.sleep(15.0)

        # True cold-cache run over the exact same 20 distinct queries -> 0% accidental repeats
        await _flush_redis(redis_url)
        conc_opt_cold_rows = await _run_concurrent_users(
            client, users, rounds, "optimized", _CONCURRENT_COLD_BANK
        )

        if active_provider != "mock":
            await asyncio.sleep(10.0)

        # Warm run over repeats + semantic paraphrases (Tier 1 + Tier 2 >= 0.96)
        conc_opt_warm_rows = await _run_concurrent_users(
            client, users, rounds, "optimized", _CONCURRENT_WARM_BANK
        )

    single_base = _summarize("baseline_single_cold", single_base_rows)
    single_opt = _summarize("optimized_single_cold", single_opt_rows)
    conc_base = _summarize("baseline_10u_shared", conc_base_rows)
    conc_opt_cold = _summarize("optimized_10u_cold", conc_opt_cold_rows)
    conc_opt_warm = _summarize("optimized_10u_warm", conc_opt_warm_rows)

    cold_conc_pipe_red = (
        conc_base["pipeline_only_p95_ms"] - conc_opt_cold["pipeline_only_p95_ms"]
    ) / max(1.0, conc_base["pipeline_only_p95_ms"])
    cold_single_pipe_red = (
        single_base["pipeline_only_p95_ms"] - single_opt["pipeline_only_p95_ms"]
    ) / max(1.0, single_base["pipeline_only_p95_ms"])
    cold_e2e_red = (conc_base["p95_ms"] - conc_opt_cold["p95_ms"]) / max(
        1.0, conc_base["p95_ms"]
    )
    warm_e2e_red = (conc_base["p95_ms"] - conc_opt_warm["p95_ms"]) / max(
        1.0, conc_base["p95_ms"]
    )

    md = _render_markdown_report(
        health=health,
        users=users,
        single_base=single_base,
        single_opt=single_opt,
        conc_base=conc_base,
        conc_opt_cold=conc_opt_cold,
        conc_opt_warm=conc_opt_warm,
        cold_concurrent_pipeline_reduction=cold_conc_pipe_red,
        cold_single_pipeline_reduction=cold_single_pipe_red,
        cold_e2e_reduction=cold_e2e_red,
        warm_e2e_reduction=warm_e2e_red,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(md, encoding="utf-8")

    summary = {
        "single_baseline": single_base,
        "single_optimized_cold": single_opt,
        "concurrent_baseline": conc_base,
        "concurrent_optimized_cold": conc_opt_cold,
        "concurrent_optimized_warm": conc_opt_warm,
        "cold_concurrent_pipeline_p95_reduction": round(cold_conc_pipe_red, 4),
        "cold_single_pipeline_p95_reduction": round(cold_single_pipe_red, 4),
        "cold_e2e_p95_reduction": round(cold_e2e_red, 4),
        "warm_e2e_p95_reduction": round(warm_e2e_red, 4),
        "report_path": str(report_path),
    }
    print(json.dumps(summary, indent=2))

    assert conc_opt_cold["success_rate"] >= 0.99, "Optimized cold concurrency success < 99%"
    assert conc_opt_warm["success_rate"] >= 0.99, "Optimized warm concurrency success < 99%"
    assert cold_e2e_red >= 0.20, f"Cold-cache P95 reduction {cold_e2e_red:.1%} < 20%"
    assert warm_e2e_red >= 0.20, f"Warm-cache P95 reduction {warm_e2e_red:.1%} < 20%"
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 10-user Pramana concurrency & latency benchmarks.")
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--base-url", type=str, default="http://127.0.0.1:8000")
    parser.add_argument("--redis-url", type=str, default=os.environ.get("REDIS_URL", "redis://redis:6379/0"))
    parser.add_argument("--provider", type=str, default="auto", choices=["auto", "bedrock", "gemini", "mock"])
    parser.add_argument("--report", type=Path, default=Path("docs/BENCHMARK_REPORT.md"))
    args = parser.parse_args()

    asyncio.run(
        run_benchmarks(
            base_url=args.base_url,
            redis_url=args.redis_url,
            users=args.users,
            rounds=args.rounds,
            provider=args.provider,
            report_path=args.report,
        )
    )


if __name__ == "__main__":
    main()
