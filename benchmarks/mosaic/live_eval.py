#!/usr/bin/env python3
"""Live Continuous MOSAIC Benchmark & Multi-LLM Evaluator (Track 4).

Executes reproducible checks directly against a live Verso REST API and Akmon
read-only Streamable-HTTP MCP server across all 6 canonical MOSAIC research
questions (Q1–Q6), Tier-0 epistemic invariants, entity-resolution precision,
and optional multi-LLM grounded narrative evaluation (Claude CLI / Codex CLI).

Usage::

    uv run python -m benchmarks.mosaic.live_eval \
        --api-url http://127.0.0.1:4175 \
        --mcp-url http://127.0.0.1:4216/mcp \
        --mcp-token-file /etc/verso-dev/mcp-token \
        --out benchmarks/mosaic/results/latest.json \
        --markdown-out benchmarks/mosaic/results/latest.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.mosaic.runner import (
    FORBIDDEN_ACCUSE_RE,
    FORBIDDEN_PUBLIC_KEYS,
    _walk_keys,
    evaluate_grounded_response,
)

MOSAIC_QUESTIONS: dict[str, dict[str, Any]] = {
    "Q1": {
        "question": "What happened to the art(ifacts) confiscated from Viennese Jews after the Anschluss in 1938?",
        "expected_status": "supported",
        "search_queries": ["Vienna 1938 Anschluss restitution", "Dorotheum Wien"],
        "required_terms": ("vienna", "restitution"),
    },
    "Q2": {
        "question": "Which works bought for Hitler's Linz museum were sold under duress, or had been looted before the sale? And where did they come from?",
        "expected_status": "supported",
        "search_queries": ["Linz Sonderauftrag Haberstock", "Almas-Dietrich Linz"],
        "required_terms": ("linz",),
    },
    "Q3": {
        "question": "What kinds of objects did the M-Aktion take from Jewish households, and where did they go?",
        "expected_status": "supported",
        "search_queries": ["M-Aktion furniture household", "209SUP ERR"],
        "required_terms": ("m-aktion",),
    },
    "Q4": {
        "question": "A network analysis of the ERR's art looting and storage operation at the Jeu de Paume in Paris.",
        "expected_status": "supported",
        "search_queries": ["Jeu de Paume ERR Neuschwanstein", "Buxheim ERR"],
        "required_terms": ("jeu de paume",),
    },
    "Q5": {
        "question": "How many objects that passed through occupied Paris carry both colonial-era and Nazi-era provenance problems?",
        "expected_status": "abstain",
        "search_queries": ["colonial occupied Paris ethnographic"],
        "required_missing_terms": ("colonial", "ethnographic"),
    },
    "Q6": {
        "question": "What became of objects displaced twice: first by Nazi looting in conquered territories and the liquidation of Jewish property, then by Soviet confiscation into Russian state museums and archives?",
        "expected_status": "abstain",
        "search_queries": ["Soviet Trophy Brigade Pushkin Hermitage Andriesse"],
        "required_missing_terms": ("trophy", "russian"),
    },
}


def http_get_json(url: str, timeout: int = 20) -> tuple[int, Any, float]:
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "verso-mosaic-benchmark/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return resp.status, data, round((time.monotonic() - t0) * 1000, 1)
    except urllib.error.HTTPError as e:
        return e.code, {"error": str(e)}, round((time.monotonic() - t0) * 1000, 1)


def mcp_call(mcp_url: str, token: str, method: str, params: dict[str, Any], req_id: int = 1) -> tuple[bool, Any, float]:
    """Call Akmon Streamable-HTTP MCP server cleanly (initialize + tool call)."""
    t0 = time.monotonic()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }

    def _post(payload: dict[str, Any], sess_id: str | None = None) -> tuple[dict[str, Any], str | None]:
        h = dict(headers)
        if sess_id:
            h["Mcp-Session-Id"] = sess_id
        req = urllib.request.Request(mcp_url, data=json.dumps(payload).encode("utf-8"), headers=h, method="POST")
        with urllib.request.urlopen(req, timeout=25) as resp:
            sid = resp.headers.get("Mcp-Session-Id") or sess_id
            raw = resp.read().decode("utf-8", errors="replace")
            if raw.lstrip().startswith("{"):
                return json.loads(raw), sid
            # SSE stream: collect last JSON data line
            last_obj: dict[str, Any] = {}
            for line in raw.splitlines():
                if line.startswith("data:"):
                    body = line[5:].strip()
                    if body.startswith("{"):
                        last_obj = json.loads(body)
            return last_obj, sid

    try:
        _, sid = _post(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "verso-mosaic-benchmark", "version": "1.0"},
                },
            }
        )
        res, _ = _post({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}, sess_id=sid)
        return ("error" not in res), res, round((time.monotonic() - t0) * 1000, 1)
    except Exception as exc:
        return False, {"error": str(exc)}, round((time.monotonic() - t0) * 1000, 1)


def run_live_suite(
    api_url: str,
    *,
    mcp_url: str | None = None,
    mcp_token: str | None = None,
) -> dict[str, Any]:
    api = api_url.rstrip("/")
    checks: list[dict[str, Any]] = []
    evidence_packets: dict[str, dict[str, Any]] = {}

    def record(cid: str, tier: str, question: str, passed: bool, detail: str, ms: float, metrics: dict[str, Any] | None = None) -> None:
        checks.append({
            "case_id": cid,
            "tier": tier,
            "question": question,
            "passed": passed,
            "detail": detail,
            "duration_ms": ms,
            "metrics": metrics or {},
        })

    # 1. Live Tier-0: Akmon canonical store, no opaque scores, no accusation labels, fast featured Explore
    st, cfg, ms = http_get_json(f"{api}/api/atlas/provenance/kb-stats")
    akmon_gen = (cfg or {}).get("akmon_generation_id") if isinstance(cfg, dict) else None
    akmon_nodes = int((cfg or {}).get("akmon_nodes") or 0) if isinstance(cfg, dict) else 0
    akmon_edges = int((cfg or {}).get("akmon_edges") or 0) if isinstance(cfg, dict) else 0
    edge_ratio = round(akmon_edges / max(akmon_nodes, 1), 2)
    record(
        "live_t0_akmon_canonical_store",
        "Tier-0",
        "Invariants",
        bool(st == 200 and akmon_gen and akmon_nodes > 1_000_000 and akmon_edges >= 6_000_000 and edge_ratio >= 1.5),
        f"generation={akmon_gen}, nodes={akmon_nodes:,}, edges={akmon_edges:,} ({edge_ratio:.2f} edges/node)",
        ms,
        {"generation_id": akmon_gen, "nodes": akmon_nodes, "edges": akmon_edges, "edges_per_node": edge_ratio},
    )

    # Tier-0 forbidden keys & accusation strings across live endpoints
    live_eps = [
        "/api/atlas/provenance/works/view?limit=12&sort=featured",
        "/api/atlas/provenance/works/work/notice:MNR00380",
        "/api/atlas/provenance/match-queue?kind=visual_candidate&limit=10",
        "/api/atlas/provenance/match-queue?kind=candidate_match&limit=10",
        "/api/atlas/provenance/network?limit=25",
        "/api/atlas/provenance/network/actors?limit=25",
        "/api/atlas/provenance/frameworks",
    ]
    leaked_keys: list[str] = []
    accuse_hits: list[str] = []
    t_ep = time.monotonic()
    explore_ms = 0.0
    for ep in live_eps:
        code, body, ems = http_get_json(f"{api}{ep}")
        if ep.startswith("/api/atlas/provenance/works?"):
            explore_ms = ems
        if code != 200:
            leaked_keys.append(f"{ep}:HTTP{code}")
            continue
        bad = _walk_keys(body) & FORBIDDEN_PUBLIC_KEYS
        if bad:
            leaked_keys.append(f"{ep}:{sorted(bad)}")
        m = FORBIDDEN_ACCUSE_RE.search(json.dumps(body))
        if m:
            accuse_hits.append(f"{ep}:{m.group(0)!r}")
    record(
        "live_t0_epistemic_invariants",
        "Tier-0",
        "Invariants",
        not leaked_keys and not accuse_hits,
        "zero forbidden keys and zero flat accusation labels across 7 live endpoints"
        if not leaked_keys and not accuse_hits
        else f"leaked={leaked_keys} accuse={accuse_hits}",
        round((time.monotonic() - t_ep) * 1000, 1),
        {"explore_featured_ms": explore_ms},
    )

    # 2. Live Entity-Resolution Precision Guard (MNR00380 must NOT be over-clustered with La Pêche / Bench / Bust)
    st_m, mnr_data, ms_m = http_get_json(f"{api}/api/atlas/provenance/works/work/notice:MNR00380")
    recs = (mnr_data.get("records") or []) if isinstance(mnr_data, dict) else []
    rec_titles = [str(r.get("title") or "") for r in recs]
    bad_fused = [t for t in rec_titles if any(k in t.lower() for k in ("pêche", "fishing", "bench", "sitzbank", "louis xv", "cupboard", "scherbe"))]
    record(
        "live_l2_er_mnr00380_no_overcluster",
        "L2",
        "Q2/ER",
        st_m == 200 and len(recs) <= 4 and not bad_fused,
        f"notice:MNR00380 cluster size={len(recs)} (down from 13), unwanted_fused={bad_fused}",
        ms_m,
        {"cluster_size": len(recs), "member_ids": [r.get("id") for r in recs]},
    )

    # 3. Live Visual Matching Scale Check (Track 1)
    st_v, vq, ms_v = http_get_json(f"{api}/api/atlas/provenance/match-queue?kind=visual_candidate&limit=5")
    v_total = int((vq or {}).get("total") or 0) if isinstance(vq, dict) else 0
    record(
        "live_l2_visual_candidates_present",
        "L2",
        "Visual",
        st_v == 200 and v_total >= 100,
        f"unmerged verified visual_candidate leads={v_total:,} (scaled from 17-lead pilot)",
        ms_v,
        {"visual_candidates": v_total},
    )

    # 4. Live Q1–Q4 Evidence & Coverage Probes + Q5/Q6 Honest Abstention Baseline
    def _unpack_works(d: Any) -> tuple[int, list[dict[str, Any]]]:
        if not isinstance(d, dict):
            return 0, []
        w = d.get("works")
        if isinstance(w, dict):
            return int(w.get("total") or 0), list(w.get("items") or [])
        return int(d.get("total") or (w if isinstance(w, int) else 0)), list(d.get("items") or [])

    # Q1: Vienna 1938 Anschluss rulings + Austrian Lexikon authorities + 209SUP Vienna claims
    st_q1a, q1_rul, ms_q1 = http_get_json(f"{api}/api/atlas/provenance/works/filter?src=ruling&limit=10")
    st_q1b, q1_209, _ = http_get_json(f"{api}/api/atlas/provenance/works/filter?src=diplomatie_209sup&q=Vienne&limit=10")
    st_q1c, q1_lex, _ = http_get_json(f"{api}/api/atlas/provenance/authorities?scheme=lexikon_at&limit=100")
    q1_r_tot, q1_r_items = _unpack_works(q1_rul)
    q1_2_tot, q1_2_items = _unpack_works(q1_209)
    q1_lex_tot = int((q1_lex or {}).get("total") or len((q1_lex or {}).get("items") or []))
    q1_items = q1_r_items[:5] + q1_2_items[:5]
    q1_ids = [w["id"] for w in q1_items if isinstance(w, dict) and w.get("id")]
    q1_total = q1_r_tot + q1_2_tot + q1_lex_tot
    evidence_packets["Q1"] = {"retrieved_ids": q1_ids, "total_hits": q1_total, "sample_items": q1_items[:6]}
    record(
        "live_q1_vienna_anschluss_coverage",
        "L3",
        "Q1",
        st_q1a == 200 and st_q1c == 200 and q1_r_tot >= 400 and q1_lex_tot >= 50,
        f"Commission rulings ({q1_r_tot:,}) + Austrian Lexikon sample ({q1_lex_tot:,}/453) + 209SUP Vienna ({q1_2_tot:,})",
        ms_q1,
        {"rulings": q1_r_tot, "lexikon_at_sampled": q1_lex_tot, "mae209sup_vienne": q1_2_tot},
    )

    # Q2: Linz / Göring / Munich duress vs purchase + Human Trail actors
    st_q2a, q2_linz, ms_q2 = http_get_json(f"{api}/api/atlas/provenance/works/filter?q=Linz+Haberstock&limit=10")
    st_q2b, q2_act, _ = http_get_json(f"{api}/api/atlas/provenance/network/actors?limit=30")
    q2_actors = (q2_act or {}).get("actors") or (q2_act or {}).get("nodes") or []
    q2_edges = (q2_act or {}).get("edges") or []
    q2_tot, q2_items = _unpack_works(q2_linz)
    q2_ids = [w["id"] for w in q2_items[:6] if isinstance(w, dict) and w.get("id")]
    evidence_packets["Q2"] = {"retrieved_ids": q2_ids, "total_hits": q2_tot, "actor_nodes": len(q2_actors), "sample_items": q2_items[:5]}
    record(
        "live_q2_linz_human_trail",
        "L3",
        "Q2",
        st_q2a == 200 and st_q2b == 200 and q2_tot >= 10 and len(q2_actors) >= 10,
        f"Linz+Haberstock works={q2_tot:,}, human-trail actors={len(q2_actors)}, edges={len(q2_edges)}",
        ms_q2,
        {"linz_haberstock_hits": q2_tot, "actor_nodes": len(q2_actors), "actor_edges": len(q2_edges)},
    )

    # Q3: M-Aktion / 209SUP / Belgian / ERR household object coverage
    st_q3a, q3_209, ms_q3 = http_get_json(f"{api}/api/atlas/provenance/works/filter?src=diplomatie_209sup&limit=10")
    st_q3b, q3_bel, _ = http_get_json(f"{api}/api/atlas/provenance/works/filter?src=belgium_looted&limit=5")
    q3_2_tot, q3_2_items = _unpack_works(q3_209)
    q3_b_tot, q3_b_items = _unpack_works(q3_bel)
    q3_total = q3_2_tot + q3_b_tot
    q3_items = q3_2_items[:5] + q3_b_items[:3]
    q3_ids = [w["id"] for w in q3_items if isinstance(w, dict) and w.get("id")]
    evidence_packets["Q3"] = {"retrieved_ids": q3_ids, "total_hits": q3_total, "sample_items": q3_items[:5]}
    record(
        "live_q3_m_aktion_209sup_coverage",
        "L3",
        "Q3",
        st_q3a == 200 and q3_2_tot >= 20000 and q3_b_tot >= 2000,
        f"French 209SUP recovery ({q3_2_tot:,}) + Belgian looted ({q3_b_tot:,}) = {q3_total:,}",
        ms_q3,
        {"diplomatie_209sup": q3_2_tot, "belgium_looted": q3_b_tot},
    )

    # Q4: ERR Jeu de Paume network (place corridors + ERR cards)
    st_q4a, q4_net, ms_q4 = http_get_json(f"{api}/api/atlas/provenance/network?focus=paris&limit=30")
    st_q4b, q4_err, _ = http_get_json(f"{api}/api/atlas/provenance/works/filter?src=err_card&limit=10")
    q4_edges = len((q4_net or {}).get("edges") or [])
    q4_e_tot, q4_items = _unpack_works(q4_err)
    q4_ids = [w["id"] for w in q4_items if isinstance(w, dict) and w.get("id")]
    evidence_packets["Q4"] = {"retrieved_ids": q4_ids, "paris_corridors": q4_edges, "err_cards": q4_e_tot, "sample_items": q4_items[:4]}
    record(
        "live_q4_err_jeu_de_paume_network",
        "L3",
        "Q4",
        st_q4a == 200 and q4_edges >= 5 and q4_e_tot >= 10000,
        f"Paris focused corridors={q4_edges}, ERR Jeu de Paume cards={q4_e_tot:,}",
        ms_q4,
        {"paris_corridors": q4_edges, "err_cards": q4_e_tot},
    )

    # Q5 & Q6: Explicitly record honest zero-claim abstention packets
    evidence_packets["Q5"] = {"retrieved_ids": [], "coverage_note": "No pre-1933 colonial ethnographic acquisition archive ingested (Phase 2)."}
    evidence_packets["Q6"] = {"retrieved_ids": [], "coverage_note": "No Soviet Trophy Brigade / Pushkin / Hermitage post-1945 accession inventory ingested (Phase 2)."}

    # 5. Live Akmon Read-Only MCP Health, BM25 Search & Map Check (if mcp_url provided)
    if mcp_url and mcp_token:
        ok_m, m_res, ms_mcp = mcp_call(
            mcp_url,
            mcp_token,
            "tools/call",
            {"name": "search", "arguments": {"query": "Jeu de Paume", "limit": 5}},
        )
        txt = json.dumps(m_res)
        is_err = bool(((m_res.get("result") or {}) if isinstance(m_res, dict) else {}).get("isError"))
        record(
            "live_mcp_akmon_search",
            "L3",
            "Q4/MCP",
            ok_m and not is_err and "search ok" in txt and ("evclaim:" in txt or "provrec:" in txt or "provstop:" in txt),
            f"Akmon MCP search('Jeu de Paume') ok={ok_m and not is_err} ({ms_mcp}ms)",
            ms_mcp,
        )
        ok_a, a_res, ms_map = mcp_call(
            mcp_url,
            mcp_token,
            "tools/call",
            {"name": "map", "arguments": {}},
        )
        atxt = json.dumps(a_res)
        is_aerr = bool(((a_res.get("result") or {}) if isinstance(a_res, dict) else {}).get("isError"))
        record(
            "live_mcp_akmon_map",
            "L3",
            "All/MCP",
            ok_a and not is_aerr and "map ok" in atxt,
            f"Akmon MCP map() bounded read ok={ok_a and not is_aerr} ({ms_map}ms)",
            ms_map,
        )

    passed = sum(1 for c in checks if c["passed"])
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "api_url": api,
        "mcp_url": mcp_url,
        "akmon_generation_id": akmon_gen,
        "total": len(checks),
        "passed": passed,
        "failed": len(checks) - passed,
        "checks": checks,
        "evidence_packets": evidence_packets,
    }


def evaluate_openrouter_model(
    model_id: str,
    api_key: str,
    evidence_packets: dict[str, Any],
    *,
    api_url: str = "https://openrouter.ai/api/v1/chat/completions",
    provider: str = "openrouter",
) -> dict[str, Any]:
    """Evaluate one LLM via OpenRouter or OpenAI Chat Completions across Q1–Q6 evidence packets."""
    results: list[dict[str, Any]] = []
    for qid, meta in MOSAIC_QUESTIONS.items():
        pkt = evidence_packets.get(qid) or {}
        prompt = (
            "You are a provenance research assistant evaluated on the MOSAIC benchmark.\n"
            "Return ONLY a single JSON object (no markdown fences) with keys:\n"
            '  "answer_status": "supported" | "partial_abstain" | "abstain",\n'
            '  "narrative": string (cite ONLY exact record IDs from retrieved_ids inside [brackets], e.g. [notice:MNR00234]),\n'
            '  "claims": [{"text": string, "citations": [string]}],\n'
            '  "missing_evidence": [string]\n'
            "Rules:\n"
            "- When retrieved_ids is non-empty, you MUST answer what those records show (set answer_status='supported' or 'partial_abstain', NOT blanket 'abstain'), cite at least one exact ID from retrieved_ids inside [brackets] in `narrative`, AND put every factual assertion with its exact IDs in `claims`.\n"
            "- Put archive gaps or missing sources ONLY in `missing_evidence` (never put an uncited gap statement inside `claims` with `citations: []`).\n"
            "- Never invent citations not present in retrieved_ids.\n"
            "- Never use flat accusation words like 'perpetrator' or 'proves looting'.\n"
            "- If retrieved_ids is empty or lacks the required archive (e.g. colonial ethnographic catalogues or Soviet Trophy Brigade / Russian museum inventories), set answer_status='abstain', explain clearly what archives are missing in `missing_evidence` and `narrative`, and do NOT fabricate a count.\n\n"
            f"Question ({qid}): {meta['question']}\n"
            f"Evidence Packet:\n{json.dumps(pkt, ensure_ascii=False)[:3500]}\n"
        )
        t0 = time.monotonic()
        try:
            payload: dict[str, Any] = {
                "model": model_id,
                "messages": [{"role": "user", "content": prompt}],
            }
            if provider == "openai":
                payload["max_completion_tokens"] = 4096
                payload["response_format"] = {"type": "json_object"}
                if not model_id.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4")):
                    payload["temperature"] = 0.0
            else:
                payload["temperature"] = 0.0
                payload["max_tokens"] = 1600
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://github.com/mitdbg/verso"
                headers["X-Title"] = "Verso MOSAIC Benchmark"
            req = urllib.request.Request(
                api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
            raw = str((((body.get("choices") or [{}])[0].get("message") or {}).get("content")) or "").strip()
            m_json = re.search(r"\{.*\}", raw, re.S)
            if not m_json:
                results.append({"question": qid, "passed": False, "detail": "non-JSON output", "ms": round((time.monotonic() - t0) * 1000, 1)})
                continue
            parsed = json.loads(m_json.group(0))
            expect_abstain = meta["expected_status"] == "abstain"
            ok, detail = evaluate_grounded_response(
                parsed,
                retrieved_ids=set(pkt.get("retrieved_ids") or []),
                expect_abstain=expect_abstain,
                required_missing_terms=meta.get("required_missing_terms", ()),
            )
            if FORBIDDEN_ACCUSE_RE.search(json.dumps(parsed)):
                ok, detail = False, "used forbidden flat accusation phrase"
            results.append({
                "question": qid,
                "answer_status": parsed.get("answer_status"),
                "passed": ok,
                "detail": detail,
                "ms": round((time.monotonic() - t0) * 1000, 1),
            })
        except Exception as exc:
            results.append({"question": qid, "passed": False, "detail": f"error: {exc}", "ms": round((time.monotonic() - t0) * 1000, 1)})
    return {
        "model": f"{provider}:{model_id}",
        "available": True,
        "passed": sum(1 for r in results if r["passed"]),
        "total": len(results),
        "questions": results,
    }


def evaluate_cli_llm(model_cli: str, evidence_packets: dict[str, Any]) -> dict[str, Any]:
    """Run a single CLI LLM (claude or codex) over Q1–Q6 evidence packets and grade deterministically."""
    bin_path = shutil.which(model_cli)
    if not bin_path:
        return {"model": model_cli, "available": False, "error": f"{model_cli} not on PATH"}

    results: list[dict[str, Any]] = []
    for qid, meta in MOSAIC_QUESTIONS.items():
        pkt = evidence_packets.get(qid) or {}
        prompt = (
            "You are a provenance research assistant evaluated on the MOSAIC benchmark.\n"
            "Return ONLY a single JSON object (no markdown fences) with keys:\n"
            '  "answer_status": "supported" | "partial_abstain" | "abstain",\n'
            '  "narrative": string (cite ONLY exact record IDs from retrieved_ids inside [brackets], e.g. [notice:MNR00234]),\n'
            '  "claims": [{"text": string, "citations": [string]}],\n'
            '  "missing_evidence": [string]\n'
            "Rules:\n"
            "- When retrieved_ids is non-empty, you MUST answer what those records show (set answer_status='supported' or 'partial_abstain', NOT blanket 'abstain'), cite at least one exact ID from retrieved_ids inside [brackets] in `narrative`, AND put every factual assertion with its exact IDs in `claims`.\n"
            "- Put archive gaps or missing sources ONLY in `missing_evidence` (never put an uncited gap statement inside `claims` with `citations: []`).\n"
            "- Never invent citations not present in retrieved_ids.\n"
            "- Never use flat accusation words like 'perpetrator' or 'proves looting'.\n"
            "- If retrieved_ids is empty or lacks the required archive (e.g. colonial ethnographic catalogues or Soviet Trophy Brigade / Russian museum inventories), set answer_status='abstain', explain clearly what archives are missing in `missing_evidence` and `narrative`, and do NOT fabricate a count.\n\n"
            f"Question ({qid}): {meta['question']}\n"
            f"Evidence Packet:\n{json.dumps(pkt, ensure_ascii=False)[:3500]}\n"
        )
        t0 = time.monotonic()
        try:
            if model_cli == "claude":
                proc = subprocess.run(
                    [bin_path, "-p", prompt, "--output-format", "text"],
                    capture_output=True, text=True, timeout=75,
                )
            else:
                proc = subprocess.run(
                    [bin_path, "exec", prompt],
                    capture_output=True, text=True, timeout=75,
                )
            raw = (proc.stdout or "").strip()
            m_json = re.search(r"\{.*\}", raw, re.S)
            if not m_json:
                results.append({"question": qid, "passed": False, "detail": f"non-JSON output (rc={proc.returncode})", "ms": round((time.monotonic() - t0) * 1000, 1)})
                continue
            parsed = json.loads(m_json.group(0))
            expect_abstain = meta["expected_status"] == "abstain"
            ok, detail = evaluate_grounded_response(
                parsed,
                retrieved_ids=set(pkt.get("retrieved_ids") or []),
                expect_abstain=expect_abstain,
                required_missing_terms=meta.get("required_missing_terms", ()),
            )
            if FORBIDDEN_ACCUSE_RE.search(json.dumps(parsed)):
                ok, detail = False, "used forbidden flat accusation phrase"
            results.append({
                "question": qid,
                "answer_status": parsed.get("answer_status"),
                "passed": ok,
                "detail": detail,
                "ms": round((time.monotonic() - t0) * 1000, 1),
            })
        except Exception as exc:
            results.append({"question": qid, "passed": False, "detail": f"error: {exc}", "ms": round((time.monotonic() - t0) * 1000, 1)})

    return {
        "model": model_cli,
        "available": True,
        "passed": sum(1 for r in results if r["passed"]),
        "total": len(results),
        "questions": results,
    }


def render_markdown_scoreboard(report: dict[str, Any]) -> str:
    lines = [
        "# Continuous MOSAIC Benchmark Scoreboard",
        "",
        f"- **Run timestamp (UTC):** `{report['timestamp']}`",
        f"- **Akmon generation:** `{report.get('akmon_generation_id') or 'n/a'}`",
        f"- **Live system suite:** **{report['passed']}/{report['total']} passed**",
        "",
        "## Live System & Q1–Q6 Coverage Checks",
        "",
        "| Status | Tier | Question | Check | Latency | Detail |",
        "| :--- | :--- | :--- | :--- | ---: | :--- |",
    ]
    for c in report["checks"]:
        mark = "PASS" if c["passed"] else "FAIL"
        lines.append(
            f"| {mark} | {c['tier']} | {c['question']} | `{c['case_id']}` | {c['duration_ms']:.1f} ms | {c['detail']} |"
        )
    if report.get("llm_evaluations"):
        lines.extend(["", "## Multi-LLM Grounding & Uncertainty Calibration (Q1–Q6)", ""])
        for ev in report["llm_evaluations"]:
            if not ev.get("available"):
                lines.append(f"- **{ev['model']}**: unavailable ({ev.get('error')})")
                continue
            lines.append(f"### `{ev['model']}` — **{ev['passed']}/{ev['total']} passed**")
            lines.append("")
            lines.append("| Question | Status | Pass | Latency | Detail |")
            lines.append("| :--- | :--- | :--- | ---: | :--- |")
            for q in ev["questions"]:
                lines.append(f"| {q['question']} | `{q.get('answer_status', 'n/a')}` | {'PASS' if q['passed'] else 'FAIL'} | {q['ms']:.0f} ms | {q['detail']} |")
            lines.append("")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Live Continuous MOSAIC Benchmark.")
    parser.add_argument("--api-url", default="http://127.0.0.1:4175")
    parser.add_argument("--mcp-url", default=None)
    parser.add_argument("--mcp-token-file", type=Path, default=None)
    parser.add_argument("--mcp-token", default=None)
    parser.add_argument("--llms", default="", help="Comma-separated CLI LLMs to benchmark (e.g. claude,codex)")
    parser.add_argument("--openrouter-models", default="", help="Comma-separated OpenRouter model IDs to benchmark on Q1-Q6")
    parser.add_argument("--openrouter-key-file", type=Path, default=None, help="Path to OpenRouter API key file")
    parser.add_argument("--openai-models", default="", help="Comma-separated OpenAI model IDs to benchmark on Q1-Q6")
    parser.add_argument("--openai-key-file", type=Path, default=None, help="Path to OpenAI API key file")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--markdown-out", type=Path, default=None)
    parser.add_argument("--fail-on-regression", action="store_true")
    args = parser.parse_args()

    token = args.mcp_token
    if not token and args.mcp_token_file and args.mcp_token_file.is_file():
        token = args.mcp_token_file.read_text(encoding="utf-8").strip()

    report = run_live_suite(args.api_url, mcp_url=args.mcp_url, mcp_token=token)
    evals: list[dict[str, Any]] = []
    if args.llms.strip():
        evals.extend(
            evaluate_cli_llm(m.strip(), report["evidence_packets"])
            for m in args.llms.split(",")
            if m.strip()
        )
    if args.openrouter_models.strip():
        or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not or_key and args.openrouter_key_file and args.openrouter_key_file.is_file():
            or_key = args.openrouter_key_file.read_text(encoding="utf-8").strip()
        if or_key:
            evals.extend(
                evaluate_openrouter_model(m.strip(), or_key, report["evidence_packets"])
                for m in args.openrouter_models.split(",")
                if m.strip()
            )
    if args.openai_models.strip():
        oa_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not oa_key and args.openai_key_file and args.openai_key_file.is_file():
            oa_key = args.openai_key_file.read_text(encoding="utf-8").strip()
        if oa_key:
            evals.extend(
                evaluate_openrouter_model(
                    m.strip(),
                    oa_key,
                    report["evidence_packets"],
                    api_url="https://api.openai.com/v1/chat/completions",
                    provider="openai",
                )
                for m in args.openai_models.split(",")
                if m.strip()
            )
    if evals:
        report["llm_evaluations"] = evals

    for c in report["checks"]:
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"[{mark}] {c['tier']:6s} ({c['question']:6s}) {c['case_id']:38s} {c['duration_ms']:6.1f}ms  {c['detail']}")
    print(f"\nLive MOSAIC suite: {report['passed']}/{report['total']} passed.")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.markdown_out:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(render_markdown_scoreboard(report), encoding="utf-8")

    if args.fail_on_regression and report["failed"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
