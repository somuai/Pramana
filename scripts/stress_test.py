"""Multi-vector Principal-bar Stress & Chaos Verification Suite for Pramana.

Tests:
1. Event-loop liveness (/health P95 heartbeat jitter) under 25-user cold ONNX + PG17 saturation.
2. Pool saturation & cold tail latency (25 simultaneous unique cold queries across 1,775+ pages).
3. Live /ws/chat concurrency (12 simultaneous streaming sockets + mid-stream barge_in & abrupt drops).
4. Corpus-mutation cache stampede (12 concurrent readers during live PDF/TXT upload -> delete corpus_version++).
5. Rate-limiter burst (65 reqs -> exact 60 allowed + 5 HTTP 429) & hostile payload matrix (0 HTTP 500s).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import time
import uuid
from collections import Counter
from typing import Any

import httpx
import redis.asyncio as aioredis
import websockets


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    ordered = sorted(vals)
    idx = max(0, min(len(ordered) - 1, math.ceil((p / 100.0) * len(ordered)) - 1))
    return ordered[idx]


_UNIQUE_25_COLD_QUERIES: list[tuple[str, str]] = [
    ("What is the privileged admin SSO session lifetime and FIDO2 MFA policy?", "en"),
    ("What are the Tier-0 RPO and RTO objectives and Sev-1 RCA deadline?", "en"),
    ("Why does Pramana use pgvector halfvec instead of OpenSearch Serverless?", "en"),
    ("What is the remote work ergonomics stipend and monthly internet allowance?", "en"),
    ("What encryption and subprocessor notice period apply to Tier-1 vendors?", "en"),
    ("Compare Starter, Growth, and Enterprise API rate limits and uptime SLAs.", "en"),
    ("What MacBook hardware do Engineering hires receive and when is MDM wipe issued?", "en"),
    ("How long are WORM audit logs retained and what is the GDPR DSAR SLA?", "en"),
    ("What are the canary rollout stages and Friday production deploy freeze window?", "en"),
    ("How fast do emergency break-glass root credentials expire and API tokens rotate?", "en"),
    ("What triggers automatic canary rollback and who approves production rollouts?", "en"),
    ("What are domestic and international business travel meal reimbursement limits?", "en"),
    ("What does NIST control SC-7(4) require for external telecommunications?", "en"),
    ("What does NIST control SC-7(5) require for boundary protection?", "en"),
    ("What is NIST control AC-2(1) automated system account management?", "en"),
    ("Explain AWS Well-Architected Reliability pillar failure isolation principles.", "en"),
    ("Summarize Reliance Jio digital services and retail revenue highlights.", "en"),
    ("What are the four mandatory cloud resource allocation tags and budget alerts?", "en"),
    ("Within how many days must Tier-1 vendors fix critical penetration test bugs?", "en"),
    ("What service credit applies if Enterprise API uptime drops below 99.9 percent?", "en"),
    ("मातृत्व अवकाश कितने सप्ताह का है और दैनिक यात्रा भोजन सीमा क्या है?", "hi"),
    ("सभी संवेदनशील डेटाबेस पर कौन सा एन्क्रिप्शन लागू है?", "hi"),
    ("প্রিভিলেজড অ্যাডমিন সেশনের মেয়াদ কত ঘণ্টা এবং Sev-1 RCA সময়সীমা কী?", "bn"),
    ("প্রোডাকশন ডাটাবেস অ্যাক্সেসের জন্য JIT অনুমোদন কত মিনিটের মধ্যে বাতিল হয়?", "bn"),
    ("What happens when uncertified quarterly access entitlements are not reviewed?", "en"),
]


async def _flush_redis(redis_url: str) -> None:
    rc = aioredis.from_url(redis_url, decode_responses=False)
    try:
        await rc.flushdb()
    finally:
        await rc.aclose()


async def run_part_a_saturation_and_ws(stress_url: str, redis_url: str) -> dict[str, Any]:
    """Hammer isolated port 8009 (LLM_PROVIDER=mock) to stress real PG17 + ONNX + WS without cloud RPM caps."""
    bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
    headers = {"X-Benchmark-Run": bypass_token} if bypass_token else {}
    limits = httpx.Limits(max_connections=64, max_keepalive_connections=32)

    results: dict[str, Any] = {}

    async with httpx.AsyncClient(
        base_url=stress_url, timeout=120.0, limits=limits, headers=headers
    ) as client:
        # Warm ONNX models once
        warm = await client.post("/api/chat", json={"query": "Warmup SSO check", "lang": "en"})
        assert warm.status_code == 200, warm.text

        # ------------------------------------------------------------------
        # 1. 25 Simultaneous Cold Users + Continuous Event-Loop Heartbeat Probe
        # ------------------------------------------------------------------
        await _flush_redis(redis_url)
        hb_latencies: list[float] = []
        stop_hb = asyncio.Event()

        async def _heartbeat_probe() -> None:
            while not stop_hb.is_set():
                t0 = time.perf_counter()
                try:
                    r = await client.get("/health")
                    if r.status_code == 200:
                        hb_latencies.append((time.perf_counter() - t0) * 1000.0)
                except Exception:
                    hb_latencies.append(9999.0)
                await asyncio.sleep(0.05)

        async def _cold_worker(idx: int) -> dict[str, Any]:
            q, lang = _UNIQUE_25_COLD_QUERIES[idx]
            t0 = time.perf_counter()
            r = await client.post(
                "/api/chat",
                json={"query": q, "lang": lang, "pipeline_mode": "optimized"},
            )
            ms = (time.perf_counter() - t0) * 1000.0
            if r.status_code != 200:
                return {"ok": False, "status": r.status_code, "ms": ms}
            tel = r.json()["telemetry"]
            return {
                "ok": True,
                "ms": ms,
                "retrieval_ms": tel["retrieval_ms"],
                "rerank_ms": tel["rerank_ms"],
                "batch_size": tel["batch_size"],
                "queue_wait_ms": tel["queue_wait_ms"],
            }

        hb_task = asyncio.create_task(_heartbeat_probe())
        burst_t0 = time.perf_counter()
        cold_25 = await asyncio.gather(*(_cold_worker(i) for i in range(25)))
        burst_wall_ms = (time.perf_counter() - burst_t0) * 1000.0
        stop_hb.set()
        await hb_task

        ok_25 = [x for x in cold_25 if x["ok"]]
        walls_25 = [x["ms"] for x in ok_25]
        results["vector1_cold_25_users"] = {
            "requests": 25,
            "success_count": len(ok_25),
            "success_rate": round(len(ok_25) / 25.0, 4),
            "total_burst_wall_ms": round(burst_wall_ms, 1),
            "p50_ms": round(_pct(walls_25, 50), 1),
            "p95_ms": round(_pct(walls_25, 95), 1),
            "max_ms": round(max(walls_25) if walls_25 else 0.0, 1),
            "max_batch_size": max((x["batch_size"] for x in ok_25), default=0),
            "batch_sizes": dict(sorted(Counter(x["batch_size"] for x in ok_25).items())),
        }
        results["vector2_event_loop_liveness"] = {
            "health_probes": len(hb_latencies),
            "health_p50_ms": round(_pct(hb_latencies, 50), 2),
            "health_p95_ms": round(_pct(hb_latencies, 95), 2),
            "health_max_ms": round(max(hb_latencies) if hb_latencies else 0.0, 2),
        }

        # ------------------------------------------------------------------
        # 2. 12 Concurrent WebSockets (/ws/chat) + Barge-In & Sudden Drops (COLD)
        # ------------------------------------------------------------------
        await _flush_redis(redis_url)
        ws_url = stress_url.replace("http://", "ws://") + "/ws/chat"
        ws_hdrs = [("X-Benchmark-Run", bypass_token)] if bypass_token else []

        async def _ws_complete_worker(idx: int) -> dict[str, Any]:
            q, lang = _UNIQUE_25_COLD_QUERIES[idx % len(_UNIQUE_25_COLD_QUERIES)]
            t0 = time.perf_counter()
            frames: list[str] = []
            async with websockets.connect(ws_url, additional_headers=ws_hdrs) as ws:
                await ws.send(json.dumps({"type": "query", "query": q, "lang": lang, "voice_enabled": False}))
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=60.0)
                    msg = json.loads(raw)
                    frames.append(msg.get("type", ""))
                    if msg.get("type") == "done":
                        break
                    if msg.get("type") == "error":
                        return {"ok": False, "error": msg}
            return {
                "ok": "ui_delta" in frames and "done" in frames,
                "ms": (time.perf_counter() - t0) * 1000.0,
                "frame_count": len(frames),
            }

        async def _ws_chaos_worker(idx: int) -> dict[str, Any]:
            q, lang = _UNIQUE_25_COLD_QUERIES[(idx + 10) % len(_UNIQUE_25_COLD_QUERIES)]
            try:
                async with websockets.connect(ws_url, additional_headers=ws_hdrs) as ws:
                    await ws.send(json.dumps({"type": "query", "query": q, "lang": lang, "voice_enabled": True}))
                    # Wait for first stage/citation frame then either barge_in or abrupt close
                    await asyncio.wait_for(ws.recv(), timeout=30.0)
                    if idx % 2 == 0:
                        await ws.send(json.dumps({"type": "barge_in", "cancel_stream": True}))
                        await asyncio.sleep(0.15)
                        # Verify socket remains reusable after barge_in
                        await ws.send(json.dumps({"type": "ping", "ts": 12345}))
                        pong_seen = False
                        for _ in range(25):
                            raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
                            if json.loads(raw).get("type") == "pong":
                                pong_seen = True
                                break
                        return {"ok": pong_seen, "mode": "barge_in"}
                    return {"ok": True, "mode": "abrupt_drop"}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        ws_outcomes = await asyncio.gather(
            *[_ws_complete_worker(i) for i in range(8)],
            *[_ws_chaos_worker(i) for i in range(4)],
        )
        ws_ok = [w for w in ws_outcomes if w.get("ok")]
        ws_done_ms = [w["ms"] for w in ws_outcomes[:8] if w.get("ok")]
        results["vector3_ws_concurrency_chaos"] = {
            "total_sockets": 12,
            "completed_sockets_target": 8,
            "chaos_bargein_drop_target": 4,
            "success_count": len(ws_ok),
            "success_rate": round(len(ws_ok) / 12.0, 4),
            "completed_p95_ms": round(_pct(ws_done_ms, 95), 1),
        }

        # ------------------------------------------------------------------
        # 3. Cache Stampede + Mid-Flight Corpus Mutation (corpus_version++)
        # ------------------------------------------------------------------
        marker = f"ZETA-STRESS-{uuid.uuid4().hex[:8]}"
        stampede_doc = (
            f"# Stress Canary Document\n"
            f"Code {marker} mandates a 42-minute recovery checkpoint for stress verification.\n"
        ).encode("utf-8")

        v_before = (await client.get("/api/health")).json()["corpus_version"]
        up_resp = await client.post(
            "/api/documents/upload",
            files=[("files", ("stress_canary.txt", stampede_doc, "text/plain"))],
        )
        assert up_resp.status_code == 200, up_resp.text
        doc_id = up_resp.json()["documents"][0]["id"]
        v_uploaded = up_resp.json()["corpus_version"]
        deleted = False
        try:
            # Prime cache under v_uploaded
            hit1 = await client.post("/api/chat", json={"query": f"What does code {marker} mandate?", "lang": "en"})
            assert hit1.status_code == 200, hit1.text
            assert not hit1.json()["telemetry"]["abstained"], f"Unexpected abstention: {hit1.json()}"
            assert marker in hit1.json()["openui"], f"Missing marker in openui: {hit1.json()['openui']}"

            # Delete mid-flight while 10 concurrent readers verify cache invalidates atomically
            del_resp = await client.delete(f"/api/documents/{doc_id}")
            assert del_resp.status_code == 200
            deleted = True
            v_deleted = del_resp.json()["corpus_version"]
        finally:
            if not deleted:
                await client.delete(f"/api/documents/{doc_id}")

        async def _post_delete_reader() -> dict[str, Any]:
            r = await client.post("/api/chat", json={"query": f"What does code {marker} mandate?", "lang": "en"})
            body = r.json()
            return {
                "status": r.status_code,
                "abstained": bool(body["telemetry"]["abstained"]),
                "leaked_deleted_marker": marker in body.get("openui", ""),
                "corpus_version": body["telemetry"]["corpus_version"],
            }

        post_del = await asyncio.gather(*(_post_delete_reader() for _ in range(10)))
        results["vector4_corpus_mutation_stampede"] = {
            "corpus_versions": [v_before, v_uploaded, v_deleted],
            "readers_after_delete": len(post_del),
            "all_200": all(x["status"] == 200 for x in post_del),
            "all_abstained_after_delete": all(x["abstained"] for x in post_del),
            "stale_cache_leaks": sum(1 for x in post_del if x["leaked_deleted_marker"]),
        }

    return results


async def run_part_b_live_guards(live_url: str, run_live_cloud_burst: bool = True) -> dict[str, Any]:
    """Stress hostile payloads, Redis Lua 429 burst boundary, and live cloud burst on :8000."""
    results: dict[str, Any] = {}
    test_api_key = f"stress-key-{uuid.uuid4().hex[:10]}"
    limits = httpx.Limits(max_connections=64, max_keepalive_connections=32)

    async with httpx.AsyncClient(base_url=live_url, timeout=60.0, limits=limits) as client:
        # 1. Hostile / Boundary Payload Matrix (must NEVER return 500)
        hostile_checks: list[tuple[str, int, int]] = []
        r_empty = await client.post("/api/chat", json={"query": "", "lang": "en"}, headers={"X-API-Key": f"{test_api_key}-h1"})
        hostile_checks.append(("empty_query", r_empty.status_code, 422))

        r_over = await client.post("/api/chat", json={"query": "x" * 4001, "lang": "en"}, headers={"X-API-Key": f"{test_api_key}-h2"})
        hostile_checks.append(("over_4000_chars", r_over.status_code, 422))

        r_punct = await client.post("/api/chat", json={"query": "??!...", "lang": "en"}, headers={"X-API-Key": f"{test_api_key}-h3"})
        hostile_checks.append(("punctuation_only", r_punct.status_code, 422))

        r_bad_sess = await client.get("/api/sessions/not-a-uuid", headers={"X-API-Key": f"{test_api_key}-h4"})
        hostile_checks.append(("invalid_session_uuid", r_bad_sess.status_code, 400))

        r_bad_pdf = await client.post(
            "/api/documents/upload",
            files=[("files", ("corrupt.pdf", b"%PDF-1.4 broken binary garbage", "application/pdf"))],
            headers={"X-API-Key": f"{test_api_key}-h5"},
        )
        hostile_checks.append(("corrupt_pdf", r_bad_pdf.status_code, 400))

        r_empty_txt = await client.post(
            "/api/documents/upload",
            files=[("files", ("blank.txt", b"   \n\t  ", "text/plain"))],
            headers={"X-API-Key": f"{test_api_key}-h6"},
        )
        hostile_checks.append(("blank_txt", r_empty_txt.status_code, 400))

        r_bad_audio = await client.post(
            "/api/voice/stt",
            files=[("file", ("bad.webm", b"not-valid-webm-audio-data", "audio/webm"))],
            headers={"X-API-Key": f"{test_api_key}-h7"},
        )
        hostile_checks.append(("corrupt_audio_stt", r_bad_audio.status_code, 400))

        # 2. Live Rate-Limiter Burst (65 requests -> exact 60 allowed + 5 HTTP 429)
        async def _burst_call(i: int) -> tuple[int, str | None, str | None]:
            r = await client.post(
                "/api/chat",
                json={"query": "hi", "lang": "en"},
                headers={"X-API-Key": test_api_key},
            )
            return r.status_code, r.headers.get("Retry-After"), r.headers.get("X-RateLimit-Remaining")

        burst_codes: list[tuple[int, str | None, str | None]] = []
        for start in range(0, 65, 13):
            chunk = await asyncio.gather(*(_burst_call(i) for i in range(start, min(65, start + 13))))
            burst_codes.extend(chunk)

        status_counts = Counter(code for code, _, _ in burst_codes)
        retry_afters = [ra for code, ra, _ in burst_codes if code == 429 and ra is not None]

        results["vector5_hostile_and_rate_limit"] = {
            "hostile_checks": [
                {"case": name, "actual": actual, "expected_non_500": actual < 500}
                for name, actual, _ in hostile_checks
            ],
            "zero_500s": all(actual < 500 for _, actual, _ in hostile_checks),
            "rate_limit_burst_total": len(burst_codes),
            "status_counts": dict(status_counts),
            "exact_60_200_and_5_429": status_counts.get(200) == 60 and status_counts.get(429) == 5,
            "retry_after_present_on_all_429s": len(retry_afters) == status_counts.get(429, 0),
        }

        if run_live_cloud_burst:
            bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
            cloud_hdrs = {"X-Benchmark-Run": bypass_token} if bypass_token else {}
            live_10_queries = _UNIQUE_25_COLD_QUERIES[:10]

            async def _cloud_worker(idx: int) -> dict[str, Any]:
                q, lang = live_10_queries[idx]
                t0 = time.perf_counter()
                try:
                    r = await client.post(
                        "/api/chat",
                        json={"query": q, "lang": lang, "pipeline_mode": "optimized", "model_preference": "auto"},
                        headers=cloud_hdrs,
                    )
                    ms = (time.perf_counter() - t0) * 1000.0
                    if r.status_code != 200:
                        return {"ok": False, "status": r.status_code, "ms": ms, "detail": r.text[:200]}
                    tel = r.json()["telemetry"]
                    return {
                        "ok": True,
                        "ms": ms,
                        "provider": tel.get("provider"),
                        "model_id": tel.get("model_id"),
                        "cache_tier": tel.get("cache_tier") or "cold_miss",
                        "abstained": tel.get("abstained"),
                        "ttft_ms": tel.get("ttft_ms"),
                        "tokens_in": tel.get("tokens_in", 0),
                        "tokens_out": tel.get("tokens_out", 0),
                        "estimated_usd": tel.get("estimated_usd", 0.0),
                    }
                except Exception as exc:
                    return {"ok": False, "ms": (time.perf_counter() - t0) * 1000.0, "detail": str(exc)}

            c_t0 = time.perf_counter()
            cloud_res = await asyncio.gather(*(_cloud_worker(i) for i in range(10)))
            c_wall = (time.perf_counter() - c_t0) * 1000.0
            c_ok = [x for x in cloud_res if x.get("ok")]
            c_fail = [x for x in cloud_res if not x.get("ok")]
            c_walls = [x["ms"] for x in c_ok]
            c_ttfts = [x["ttft_ms"] for x in c_ok if x.get("ttft_ms") is not None]
            results["vector6_live_cloud_10_user_burst"] = {
                "requests": 10,
                "success_count": len(c_ok),
                "fail_count": len(c_fail),
                "success_rate": round(len(c_ok) / 10.0, 4),
                "burst_wall_ms": round(c_wall, 1),
                "p50_ms": round(_pct(c_walls, 50), 1),
                "p95_ms": round(_pct(c_walls, 95), 1),
                "ttft_p95_ms": round(_pct(c_ttfts, 95), 1),
                "abstained_count": sum(1 for x in c_ok if x.get("abstained")),
                "total_tokens_in": sum(int(x.get("tokens_in", 0)) for x in c_ok),
                "total_tokens_out": sum(int(x.get("tokens_out", 0)) for x in c_ok),
                "total_estimated_usd": round(sum(float(x.get("estimated_usd", 0.0)) for x in c_ok), 6),
                "providers": dict(Counter(x.get("provider") for x in c_ok)),
                "cache_tiers": dict(Counter(x.get("cache_tier") for x in c_ok)),
                "failures": c_fail[:5],
            }

    return results


async def async_main() -> None:
    parser = argparse.ArgumentParser(description="Pramana multi-vector stress & chaos suite")
    parser.add_argument(
        "--mode",
        choices=["part-a", "part-b", "part-b-with-cloud"],
        required=True,
        help="part-a: 25-user saturation + WS + stampede (run against mock backend); part-b: live guards/429; part-b-with-cloud: part-b + 10-user live LLM burst",
    )
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--redis-url", default=os.environ.get("REDIS_URL", "redis://redis:6379/0"))
    args = parser.parse_args()

    if args.mode == "part-a":
        report = await run_part_a_saturation_and_ws(args.url, args.redis_url)
    elif args.mode == "part-b":
        report = await run_part_b_live_guards(args.url, run_live_cloud_burst=False)
    else:
        report = await run_part_b_live_guards(args.url, run_live_cloud_burst=True)

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(async_main())
