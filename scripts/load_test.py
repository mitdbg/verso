#!/usr/bin/env python3
"""Concurrent multi-user load & scale test for Verso.

Simulates N concurrent researchers hitting realistic mixed traffic across Explore,
Record Dossiers, Leads, Movement Network, Actor Dossiers, OCR Queue, Lookup, and
KB Stats, reporting throughput, error count, and p50/p95/p99 latencies.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import math
import statistics
import time
import urllib.error
import urllib.request

SCENARIOS = [
    ("config", "/api/atlas/provenance/works/config"),
    ("filter_default", "/api/atlas/provenance/works/filter?limit=50"),
    ("filter_search", "/api/atlas/provenance/works/filter?q=Rembrandt&limit=50"),
    ("filter_map", "/api/atlas/provenance/works/filter?from=1933&to=1945&limit=50"),
    ("lookup", "/api/atlas/provenance/works/lookup?q=Haberstock"),
    ("work_mnr380", "/api/atlas/provenance/works/work/notice:MNR00380"),
    ("work_mnr234", "/api/atlas/provenance/works/work/notice:MNR00234"),
    ("work_err", "/api/atlas/provenance/works/work/err-card:67991"),
    ("work_cma", "/api/atlas/provenance/works/work/cma_open:100001"),
    ("leads_mnr380", "/api/atlas/provenance/works/work/notice:MNR00380/leads?limit=12"),
    ("network_33_45", "/api/atlas/provenance/network?y0=1933&y1=1945&limit=80"),
    ("actor_net", "/api/atlas/provenance/network/actors?source=err_card&limit=60"),
    ("actor_dossier", "/api/atlas/provenance/actors/actor%3Aaliu%3Ahaberstock-karl"),
    ("ocr_queue", "/api/atlas/provenance/ocr-queue?limit=25"),
    ("kb_stats", "/api/atlas/provenance/kb-stats"),
]


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    k = min(len(s) - 1, max(0, int(math.ceil(len(s) * p)) - 1))
    return s[k]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:4176")
    ap.add_argument("--concurrency", type=int, default=40)
    ap.add_argument("--requests", type=int, default=200)
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    jobs = [SCENARIOS[i % len(SCENARIOS)] for i in range(args.requests)]

    def run_one(item: tuple[str, str]) -> tuple[str, int, float]:
        name, path = item
        t0 = time.perf_counter()
        req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                resp.read()
                return name, resp.status, (time.perf_counter() - t0) * 1000.0
        except urllib.error.HTTPError as e:
            return name, e.code, (time.perf_counter() - t0) * 1000.0
        except Exception:
            return name, 0, (time.perf_counter() - t0) * 1000.0

    t_start = time.perf_counter()
    by_name: dict[str, list[float]] = collections.defaultdict(list)
    all_ms: list[float] = []
    statuses: collections.Counter[int] = collections.Counter()

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        for name, st, ms in pool.map(run_one, jobs):
            statuses[st] += 1
            all_ms.append(ms)
            by_name[name].append(ms)

    elapsed = time.perf_counter() - t_start
    rps = len(all_ms) / max(elapsed, 1e-6)
    ok_n = statuses[200]
    err_n = len(all_ms) - ok_n
    print(
        f"Load test ({args.concurrency} concurrent users, {args.requests} requests in {elapsed:.2f}s): "
        f"{rps:.1f} req/s | 200={ok_n} err={err_n} | "
        f"p50={statistics.median(all_ms):.1f}ms p95={_pct(all_ms, 0.95):.1f}ms p99={_pct(all_ms, 0.99):.1f}ms"
    )
    for name, _path in SCENARIOS:
        vs = by_name[name]
        if vs:
            print(f"  {name:16s} n={len(vs):2d}  p50={statistics.median(vs):6.1f}ms  p95={_pct(vs, 0.95):6.1f}ms  max={max(vs):6.1f}ms")
    return 0 if err_n == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
