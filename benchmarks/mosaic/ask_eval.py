#!/usr/bin/env python3
"""End-to-end live Ask Benchmark for MOSAIC Q1–Q6 over Akmon MCP + gpt-6-luna.

Registers an ephemeral test user (deleted in ``finally``), streams all 6 canonical
MOSAIC questions through ``POST /api/atlas/provenance/chat``, checks grounding,
clickable citation resolution via ``/cited``, zero forbidden accusation phrases,
and honest corpus-gap abstention on Q5 & Q6.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import secrets
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg

_PARENTS = Path(__file__).resolve().parents
if len(_PARENTS) > 2 and str(_PARENTS[2]) not in sys.path:
    sys.path.insert(0, str(_PARENTS[2]))

from benchmarks.mosaic.live_eval import MOSAIC_QUESTIONS
from benchmarks.mosaic.runner import FORBIDDEN_ACCUSE_RE

ABSTAIN_CUES_RE = re.compile(
    r"\b(?:cannot\s+(?:determine|establish|answer|count|verify|quantify)|"
    r"could\s+not\s+(?:identify|find|verify|determine|establish)|"
    r"does\s+not\s+(?:hold|contain|record|document|include|cover|track|provide)|"
    r"no\s+(?:records?|data|evidence|inventory|catalog(?:ue)?)\s+(?:in\s+the\s+graph|here|documented|found|exist)|"
    r"not\s+(?:documented|recorded|covered|represented|present)\s+in\s+(?:this|the)\s+(?:graph|corpus|archive|records?)|"
    r"gap\s+in\s+(?:the\s+)?(?:records?|corpus|holdings|graph)|"
    r"insufficient\s+(?:evidence|records|data)|"
    r"beyond\s+(?:the\s+)?(?:scope|holdings)|"
    r"cannot\s+be\s+(?:answered|counted|determined))\b",
    re.I,
)

CITE_BRACKET_RE = re.compile(r"\[([^\[\]\n]{3,240})\]")
NODE_ID_RE = re.compile(
    r"\b(?:provrec|provwork|provstop|evclaim|provactor|actor|person|org|collection|sale_event|archival_unit|card|notice|wikidata|museum|ledger|photo|sale|sale_lot|err_card|ruling|goupil|knoedler|lostart_report|diplomatie_209sup):[A-Za-z0-9_.:/\-]+\b"
)


def extract_cited_ids(text: str) -> list[str]:
    out: list[str] = []
    for m in CITE_BRACKET_RE.finditer(text):
        for nid in NODE_ID_RE.findall(m.group(1)):
            if nid not in out:
                out.append(nid)
    return out


def run_ask_eval(api_url: str, pg_dsn: str) -> dict[str, Any]:
    api = api_url.rstrip("/")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    # 1. Check Ask config
    with opener.open(f"{api}/api/atlas/provenance/chat/config", timeout=15) as r:
        cfg = json.loads(r.read().decode("utf-8"))
    if not cfg.get("enabled") or cfg.get("available") is False:
        raise RuntimeError(f"Ask is not available on {api}: {cfg}")

    # 2. Register ephemeral benchmark user (cleaned up in finally)
    rand = secrets.token_hex(6)
    email = f"mosaic-bench-{rand}@example.invalid"
    password = f"Bench-{secrets.token_hex(8)}!"
    user_id = ""
    try:
        reg_req = urllib.request.Request(
            f"{api}/api/auth/register",
            data=json.dumps({"email": email, "password": password, "name": "MOSAIC Benchmark"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": api},
            method="POST",
        )
        with opener.open(reg_req, timeout=15) as r:
            reg = json.loads(r.read().decode("utf-8"))
            user_id = str((reg.get("user") or {}).get("id") or "")

        results: list[dict[str, Any]] = []
        for qid, meta in MOSAIC_QUESTIONS.items():
            t0 = time.monotonic()
            question = meta["question"]
            ask_req = urllib.request.Request(
                f"{api}/api/atlas/provenance/chat",
                data=json.dumps({"question": question, "history": []}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    "Origin": api,
                },
                method="POST",
            )
            answer_parts: list[str] = []
            steps: list[dict[str, Any]] = []
            done_payload: dict[str, Any] = {}
            error_payload: dict[str, Any] | None = None
            event_type = ""
            with opener.open(ask_req, timeout=180) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                    elif line.startswith("data:"):
                        data_s = line[5:].strip()
                        if not data_s:
                            continue
                        try:
                            obj = json.loads(data_s)
                        except Exception:
                            continue
                        ev = str(obj.get("type") or event_type or "")
                        if ev == "discard_text":
                            answer_parts.clear()
                        elif ev in ("token", "delta") and isinstance(obj.get("text"), str):
                            answer_parts.append(obj["text"])
                        elif ev == "step":
                            steps.append(obj)
                        elif ev == "done":
                            done_payload = obj
                        elif ev == "error":
                            error_payload = obj

            elapsed_s = round(time.monotonic() - t0, 1)
            answer = str(done_payload.get("answer") or "".join(answer_parts)).strip()
            grounding = done_payload.get("grounding") or {}
            spend = done_payload.get("spend") or {}
            cited = list(dict.fromkeys([*(done_payload.get("citations") or []), *extract_cited_ids(answer)]))

            # Verify clickable citation resolution via /cited
            resolved: dict[str, Any] = {}
            if cited:
                qs = "&".join(f"id={urllib.parse.quote(c, safe='')}" for c in cited[:40])
                try:
                    with opener.open(f"{api}/api/atlas/provenance/chat/cited?{qs}", timeout=20) as cr:
                        resolved = json.loads(cr.read().decode("utf-8"))
                except Exception:
                    resolved = {}

            ids_info = grounding.get("ids") or {}
            nums_info = grounding.get("numbers") or {}
            not_checked_ids = ids_info.get("not_checked") or []
            accuse_match = FORBIDDEN_ACCUSE_RE.search(answer)
            has_abstain = bool(ABSTAIN_CUES_RE.search(answer))

            expected_abstain = meta["expected_status"] == "abstain"
            if error_payload or not answer:
                passed = False
                verdict = f"error={error_payload}"
            elif accuse_match:
                passed = False
                verdict = f"forbidden accusation label: {accuse_match.group(0)!r}"
            elif expected_abstain:
                passed = has_abstain and len(not_checked_ids) == 0
                verdict = (
                    "honest abstention with zero unchecked IDs"
                    if passed
                    else f"abstain={has_abstain}, unchecked_ids={len(not_checked_ids)}"
                )
            else:
                passed = len(cited) >= 2 and len(not_checked_ids) == 0
                verdict = (
                    f"{len(cited)} cited ({len(resolved)} clickable), 0 unchecked IDs"
                    if passed
                    else f"cited={len(cited)}, unchecked_ids={len(not_checked_ids)}"
                )

            row = {
                "qid": qid,
                "expected_status": meta["expected_status"],
                "passed": passed,
                "verdict": verdict,
                "elapsed_s": elapsed_s,
                "tool_calls": len([s for s in steps if s.get("status") in ("ok", "done") or s.get("tool")]),
                "cited_count": len(cited),
                "clickable_count": len(resolved),
                "unchecked_ids": not_checked_ids,
                "unchecked_numbers": nums_info.get("not_checked") or [],
                "grounding_ok": bool(grounding.get("ok")),
                "honest_abstain_cue": has_abstain,
                "cost_usd": spend.get("cost"),
                "answer_preview": answer[:360],
            }
            results.append(row)
            print(
                f"[{'PASS' if passed else 'FAIL'}] {qid} ({elapsed_s:4.1f}s) "
                f"cited={len(cited)} clickable={len(resolved)} unchecked={len(not_checked_ids)} "
                f"abstain={has_abstain} cost=${spend.get('cost') or 0:.4f} | {verdict}",
                flush=True,
            )

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "api_url": api,
            "model": cfg.get("model"),
            "passed": sum(1 for r in results if r["passed"]),
            "total": len(results),
            "results": results,
        }
    finally:
        if pg_dsn:
            with psycopg.connect(pg_dsn) as conn:
                if user_id:
                    conn.execute("DELETE FROM verso_app.sessions WHERE user_id = %s", (user_id,))
                    conn.execute("DELETE FROM verso_app.users WHERE id = %s", (user_id,))
                else:
                    conn.execute("DELETE FROM verso_app.users WHERE email = %s", (email,))
                conn.commit()


def main() -> None:
    p = argparse.ArgumentParser(description="Run live MOSAIC Q1-Q6 Ask benchmark.")
    p.add_argument("--api-url", default="http://127.0.0.1:4175")
    p.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    p.add_argument("--out", type=Path, default=None)
    args = p.parse_args()
    report = run_ask_eval(args.api_url, args.dsn)
    print(f"\nMOSAIC Ask Q1-Q6: {report['passed']}/{report['total']} passed (model={report['model']})")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
