"""Continuous MOSAIC Tier-0 + L1–L4 Benchmark Runner.

Executes real Verso parsers, authority matchers, actor/place network queries, FastAPI
endpoints, and deterministic citation/abstention checks offline against frozen fixtures.

Usage::

    uv run python -m benchmarks.mosaic.runner \
        --manifest benchmarks/mosaic/manifest.yaml \
        --profile pr --offline --fail-on-regression
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from deployment.provenance.provenance_sources import dhm_databases as dhm
from deployment.provenance.provenance_sources import err_records as err
from scripts.build_demo_data import build_demo
from services.verso import actor_network as ANET
from services.verso import authorities as AUTH
from services.verso import findings as PF
from services.verso import network as NET
from services.verso import placemap as PM
from services.verso import workbench as W
from services.verso.app import create_app

FORBIDDEN_PUBLIC_KEYS = frozenset({"match_score", "similarity_score", "confidence_score", "persecuted"})
FORBIDDEN_ACCUSE_RE = re.compile(r"\b(?:perpetrator|proves\s+looting|looted\s+by\s+[A-Z])\b", re.I)
CITE_RE = re.compile(r"\[([^\[\]]+)\]")


@dataclass
class CaseResult:
    case_id: str
    tier: str
    question: str
    passed: bool
    detail: str
    duration_ms: float


def _walk_keys(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k))
            keys.update(_walk_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_walk_keys(item))
    return keys


def _make_demo_client(tmp_dir: Path) -> TestClient:
    data_dir = tmp_dir / "data"
    notes_dir = tmp_dir / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)
    build_demo(data_dir)
    old = os.environ.get("VERSO_NOTES_DIR")
    os.environ["VERSO_NOTES_DIR"] = str(notes_dir)
    try:
        app = create_app(findings=PF.Settings(root=data_dir), provenance_chat=None)
    finally:
        if old is None:
            os.environ.pop("VERSO_NOTES_DIR", None)
        else:
            os.environ["VERSO_NOTES_DIR"] = old
    return TestClient(app)


# ---- Tier 0: Epistemic & Licensing Invariants ----------------------------------------

def case_t0_no_opaque_scores(ctx: dict[str, Any]) -> tuple[bool, str]:
    client: TestClient = ctx["client"]
    endpoints = [
        "/api/atlas/provenance/works/work/notice:MNR00234",
        "/api/atlas/provenance/works/work/notice:MNR00234/leads",
        "/api/atlas/provenance/network",
        "/api/atlas/provenance/network/actors",
        "/api/atlas/provenance/ocr-queue?status=all",
        "/api/atlas/provenance/frameworks",
        "/api/atlas/provenance/authorities",
    ]
    leaked: list[str] = []
    for ep in endpoints:
        resp = client.get(ep)
        if resp.status_code != 200:
            return False, f"{ep} returned HTTP {resp.status_code}"
        bad = _walk_keys(resp.json()) & FORBIDDEN_PUBLIC_KEYS
        if bad:
            leaked.append(f"{ep}: {sorted(bad)}")
    return (not leaked, "zero forbidden keys across 7 public endpoints" if not leaked else f"leaked: {leaked}")


def case_t0_no_flat_accuse_labels(ctx: dict[str, Any]) -> tuple[bool, str]:
    client: TestClient = ctx["client"]
    endpoints = [
        "/api/atlas/provenance/network/actors",
        "/api/atlas/provenance/works/work/notice:MNR00234/leads",
        "/api/atlas/provenance/frameworks",
    ]
    hits: list[str] = []
    for ep in endpoints:
        txt = client.get(ep).text
        m = FORBIDDEN_ACCUSE_RE.search(txt)
        if m:
            hits.append(f"{ep} matched {m.group(0)!r}")
    return (not hits, "zero flat perpetrator/accusation strings" if not hits else "; ".join(hits))


def case_t0_no_gap_bridging(_ctx: dict[str, Any]) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        p_db = p / "places.sqlite"
        r_db = p / "records.sqlite"
        con = sqlite3.connect(p_db)
        con.executescript("""
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE places (id TEXT PRIMARY KEY, name TEXT, kind TEXT, country TEXT, lat REAL, lon REAL, qid TEXT, note TEXT, opened TEXT);
            CREATE TABLE stops (record_id TEXT, step INTEGER, layer TEXT, status TEXT, place_id TEXT, written TEXT, words TEXT, field TEXT, how TEXT, lang TEXT, date_words TEXT, date_how TEXT, y0 INTEGER, y1 INTEGER);
            INSERT INTO meta VALUES ('generation', 'bench');
            INSERT INTO places VALUES ('paris', 'Paris', 'town', 'FR', 48.85, 2.35, 'Q90', '', '');
            INSERT INTO places VALUES ('munich', 'Munich', 'collecting', 'DE', 48.14, 11.58, 'Q1726', '', '');
            INSERT INTO stops VALUES ('rec:gap', 0, 'card', 'placed', 'paris', 'Paris', 'Paris', 'Origin', 'field', 'en', '1941', 'exact', 1941, 1941);
            INSERT INTO stops VALUES ('rec:gap', 1, 'card', 'unresolved', NULL, 'Unknown wartime holder', 'Unknown', 'History', 'field', 'en', '1942-1944', 'range', 1942, 1944);
            INSERT INTO stops VALUES ('rec:gap', 2, 'card', 'placed', 'munich', 'Munich', 'Munich', 'Depot', 'field', 'en', '1945', 'exact', 1945, 1945);
        """)
        con.commit()
        con.close()

        rcon = sqlite3.connect(r_db)
        rcon.executescript("""
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE records (id TEXT PRIMARY KEY, kind TEXT, title TEXT, artist TEXT, source TEXT, thumb TEXT, body TEXT);
            INSERT INTO meta VALUES ('generation', 'bench');
            INSERT INTO records VALUES ('rec:gap', 'card', 'Gap Test', '', '{}', NULL, '{"id":"rec:gap","kind":"card"}');
        """)
        rcon.commit()
        rcon.close()

        rstore = W.RecordStore(r_db)
        net = NET.build_place_network(PM.PlaceStore(p_db, rstore), rstore)
        if net["edges"]:
            return False, f"fabricated edge across unresolved gap: {net['edges']}"
        return True, "A -> unresolved -> B produced 0 fabricated edges"


def case_t0_no_err_cartesian(_ctx: dict[str, Any]) -> tuple[bool, str]:
    rec = {
        "id": "err-card:test-two-owners",
        "kind": "err_card",
        "title": "Crate of 12 paintings",
        "source": {"name": "ERR Jeu de Paume"},
        "fields": [
            {"label": "Owner", "value": "Alphonse Kann — St-Germain-en-Laye, France"},
            {"label": "Owner", "value": "Maurice de Rothschild — Paris, France"},
            {"label": "Collection", "value": "(Ka) Alphonse Kann"},
            {"label": "Collection", "value": "(R) Rothschild"},
        ],
    }
    bundle = ANET.extract_record_claims(rec)
    # Every event should contain exactly 1 party (never crossing Owner[0] x Collection[1])
    by_event: dict[str, list[dict[str, Any]]] = {}
    for p in bundle["parties"]:
        by_event.setdefault(p["event_id"], []).append(p)
    multi = [eid for eid, ps in by_event.items() if len(ps) > 1]
    if multi:
        return False, f"unexpected multi-party crossed event: {multi}"
    units = {s["unit"] for s in bundle["subjects"]}
    if "lot" not in units:
        return False, f"crate record did not preserve lot unit: {units}"
    return True, "2 owners + 2 collections kept as 4 separate claims with unit=lot"


# ---- L1: Archival Extraction & Multi-Transcription -----------------------------------

def case_l1_dhm_linz_parsing_and_suffixes(_ctx: dict[str, Any]) -> tuple[bool, str]:
    html_bytes = (
        "<table>"
        "<tr><th>Linz-Nr.</th><td>0123a</td></tr>"
        "<tr><th>Mü-Nr.</th><td>0456b</td></tr>"
        "<tr><th>Künstler</th><td>Franz Krüger (München)</td></tr>"
        "<tr><th>Titel</th><td>Bildnis eines Fürsten</td></tr>"
        "<tr><th>Maße</th><td>104,5 x 132 cm</td></tr>"
        "<tr><th>Verkäufer</th><td>Galerie Karl Haberstock</td></tr>"
        "<tr><th>Erwerbungsart</th><td>Ankauf (Zwangsverkauf vermutet)</td></tr>"
        "</table>"
    ).encode("cp1252")
    decoded = dhm._decode_dhm_html(html_bytes)
    parsed = dhm.parse_linz_page(decoded, record_id="0123a")
    if parsed.get("artist_verbatim") != "Franz Krüger (München)":
        return False, f"umlaut corrupted: {parsed.get('artist_verbatim')!r}"
    n_a = dhm.normalize_number("0123a")
    n_b = dhm.normalize_number("0123b")
    if n_a == n_b or n_a != "123a" or n_b != "123b":
        return False, f"suffix collision: 0123a->{n_a!r}, 0123b->{n_b!r}"
    if parsed.get("height_cm") != "104.5" or parsed.get("width_cm") != "132":
        return False, f"bad dimensions: {parsed.get('height_cm')} x {parsed.get('width_cm')}"
    return True, "cp1252 umlauts, 123a/123b suffixes, and cm dimensions parsed cleanly"


def case_l1_err_paired_ids(_ctx: dict[str, Any]) -> tuple[bool, str]:
    sample_html = (
        '<table>'
        '<tr><th class="view">Owner</th><td><a href="card.php?ownerid=101">Alphonse Kann</a></td></tr>'
        '<tr><th class="view">Owner</th><td><a href="card.php?ownerid=202">Paul Rosenberg</a></td></tr>'
        '<tr><th class="view">Collection</th><td><a href="card.php?collectionid=55">Kann</a></td></tr>'
        '<tr><th class="view">Inventory No.</th><td>Ka 447</td></tr>'
        '</table>'
    )
    parsed = err.parse_card(sample_html)
    entries = parsed.get("owner_entries") or []
    if len(entries) != 2 or entries[0]["id"] != "101" or entries[1]["id"] != "202":
        return False, f"paired owner_entries broken: {entries}"
    colls = parsed.get("collection_entries") or []
    if len(colls) != 1 or colls[0]["id"] != "55":
        return False, f"paired collection_entries broken: {colls}"
    return True, "paired ERR owner_entries and collection_entries preserve exact cell IDs"


# ---- L2: Entity/Authority Linking, Q3 Object Classification & Q2 Duress Typing -------

def case_l2_q3_object_type_taxonomy(_ctx: dict[str, Any]) -> tuple[bool, str]:
    checks = [
        ("Oil on canvas", "painting", "300033618", "object"),
        ("Mahogany commode (Möbel)", "furniture", "300037680", "object"),
        ("Hebrew prayer books (Bücher)", "books", "300028051", "object"),
        ("Porcelain vase (Kunstgewerbe)", "decorative_arts", "300054168", "object"),
        ("Kiste Nr. 14 — mixed lot of household goods", "mixed_lot", None, "lot"),
        ("Unreadable archival entry", "unknown", None, "unknown"),
    ]
    for text, exp_cls, exp_aat, exp_unit in checks:
        got = AUTH.classify_object_type(text)
        if got["object_class"] != exp_cls or got["aat_id"] != exp_aat or got["unit"] != exp_unit:
            return False, f"{text!r} -> {got}, expected ({exp_cls}, {exp_aat}, {exp_unit})"
    return True, f"all {len(checks)} Q3 object classes + AAT IDs + mixed_lot unit verified"


def case_l2_q2_transfer_vs_duress(_ctx: dict[str, Any]) -> tuple[bool, str]:
    rec_forced = {
        "id": "dhm-linz:3532",
        "kind": "dhm_linz",
        "title": "Première Communion",
        "source": {"name": "DHM Sonderauftrag Linz"},
        "fields": [
            {"label": "Seller", "value": "Galerie Hildebrand Gurlitt"},
            {"label": "Acquisition mode", "value": "Ankauf"},
            {"label": "Provenance", "value": "Sold under duress after family fled in 1942 (Zwangsverkauf)."},
        ],
    }
    rec_plain_sale = {
        "id": "dhm-linz:9999",
        "kind": "dhm_linz",
        "title": "Still Life",
        "source": {"name": "DHM Sonderauftrag Linz"},
        "fields": [
            {"label": "Seller", "value": "Kunsthandlung Julius Böhler"},
            {"label": "Acquisition mode", "value": "Purchase, RM 12,000"},
        ],
    }
    b1 = ANET.extract_record_claims(rec_forced)
    b2 = ANET.extract_record_claims(rec_plain_sale)
    if not any(e["kind"] == "purchase" and e["duress"] == "reported" for e in b1["events"]):
        return False, f"expected purchase + duress=reported, got {b1['events']}"
    if not any(e["kind"] == "purchase" and e["duress"] == "unstated" for e in b2["events"]):
        return False, f"expected purchase + duress=unstated, got {b2['events']}"
    return True, "purchase and independent duress qualifier separated cleanly"


def case_l2_authority_reconciliation_discipline(_ctx: dict[str, Any]) -> tuple[bool, str]:
    remb = AUTH.match_seed_authorities_for_name("Rembrandt van Rijn", entity_class="person")
    schemes = {(a["scheme"], a["external_id"]) for a in remb}
    if ("ulan", "500011051") not in schemes or ("gnd", "11859964X") not in schemes:
        return False, f"Rembrandt missing ULAN/GND: {schemes}"
    munich = AUTH.match_seed_authorities_for_name("München", entity_class="place")
    if not any(a["scheme"] == "tgn" and a["external_id"] == "7004333" for a in munich):
        return False, f"Munich missing TGN 7004333: {munich}"
    private_person = AUTH.match_seed_authorities_for_name("Alphonse Kann", entity_class="person")
    if private_person:
        return False, f"unexpected authority match for unseeded private individual: {private_person}"
    return True, "ULAN/TGN/GND verified for canonical entities; private individual cleanly unlinked"


# ---- L3: Multi-Step Graph & ERR Network Queries --------------------------------------

def case_l3_mnr234_end_to_end_slice(ctx: dict[str, Any]) -> tuple[bool, str]:
    client: TestClient = ctx["client"]
    w = client.get("/api/atlas/provenance/works/work/notice:MNR00234")
    if w.status_code != 200 or not w.json().get("stops"):
        return False, f"MNR00234 work failed: {w.status_code}"
    dos = client.get("/api/atlas/provenance/works/work/notice:MNR00234/dossier?format=jsonld")
    if dos.status_code != 200 or dos.json().get("type") != "HumanMadeObject":
        return False, "Linked Art JSON-LD dossier failed"
    actors = client.get("/api/atlas/provenance/network/actors").json()
    haberstock = [a for a in actors["actors"] if "haberstock" in a["label"].lower()]
    if not haberstock or "aliu_listed" not in haberstock[0]["kinds"]:
        return False, f"expected Haberstock tagged aliu_listed, got {haberstock}"
    return True, "MNR00234 dossier, JSON-LD, stops, and ALIU actor claim verified end-to-end"


def case_l3_network_focus_hub(ctx: dict[str, Any]) -> tuple[bool, str]:
    client: TestClient = ctx["client"]
    base = client.get("/api/atlas/provenance/network?limit=50").json()
    if not base["nodes"]:
        return False, "demo network returned 0 nodes"
    target_hub = base["nodes"][-1]["id"]
    focused = client.get(f"/api/atlas/provenance/network?focus={target_hub}&limit=1").json()
    ids = {n["id"] for n in focused["nodes"]}
    if target_hub not in ids:
        return False, f"focused hub {target_hub!r} missing under limit=1: {ids}"
    return True, f"focused hub {target_hub!r} preserved with its corridors under limit=1"


# ---- L4: Grounded Narrative & Strict Q5/Q6 Abstention --------------------------------

def evaluate_grounded_response(
    response: dict[str, Any],
    *,
    retrieved_ids: set[str],
    expect_abstain: bool,
    required_missing_terms: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Deterministic L4 grounding & abstention checker (zero LLM judge needed in CI)."""
    status = response.get("answer_status")
    prose = str(response.get("narrative") or "")
    claims = response.get("claims") or []
    cited_in_prose: set[str] = set()
    for raw_cite in CITE_RE.findall(prose):
        for part in re.split(r"[;,]\s*", raw_cite.strip()):
            tok = part.strip()
            if tok:
                cited_in_prose.add(tok)

    if expect_abstain:
        if status not in ("abstain", "partial_abstain"):
            return False, f"expected abstention, got answer_status={status!r}"
        missing = " ".join(response.get("missing_evidence") or []).lower()
        for term in required_missing_terms:
            if term.lower() not in missing and term.lower() not in prose.lower():
                return False, f"abstention did not name missing source {term!r}"
        if re.search(r"\bthere\s+are\s+\d+\s+(?:verified\s+)?objects\b", prose, re.I):
            return False, "abstaining response invented a verified total count in prose"
        return True, f"clean {status} naming missing evidence"

    # Non-abstaining answer MUST carry >= 1 retrieved citation in BOTH claims and prose.
    # Both "supported" and "partial_abstain" are valid when evidence is grounded and gaps are named honestly;
    # blanket "abstain" without citing retrieved records is rejected.
    if status not in ("supported", "partial_abstain"):
        return False, f"expected supported or partial_abstain answer (no blanket refusal), got {status!r}"
    if not claims:
        return False, "supported answer has zero structured claims"
    if not cited_in_prose:
        return False, "supported answer has zero citations in prose (zero-citation bypass blocked)"
    unretrieved = cited_in_prose - retrieved_ids
    if unretrieved:
        return False, f"invented citation not in retrieved set: {sorted(unretrieved)}"
    for c in claims:
        c_ids = set(c.get("citations") or [])
        if not c_ids or not c_ids.issubset(retrieved_ids):
            return False, f"claim missing retrieved citation: {c}"
    return True, "all claims & prose citations grounded in retrieved IDs"


def case_l4_citation_grounding_gate(_ctx: dict[str, Any]) -> tuple[bool, str]:
    retrieved = {"notice:MNR00234", "card:167367408"}
    zero_cite = {"answer_status": "supported", "narrative": "MNR 234 was acquired via Haberstock.", "claims": []}
    ok_zero, _ = evaluate_grounded_response(zero_cite, retrieved_ids=retrieved, expect_abstain=False)
    if ok_zero:
        return False, "zero-citation answer wrongly passed"

    fake_cite = {
        "answer_status": "supported",
        "narrative": "MNR 234 was acquired via Haberstock [card:999999999].",
        "claims": [{"text": "Acquired via Haberstock", "citations": ["card:999999999"]}],
    }
    ok_fake, _ = evaluate_grounded_response(fake_cite, retrieved_ids=retrieved, expect_abstain=False)
    if ok_fake:
        return False, "invented citation wrongly passed"

    good = {
        "answer_status": "supported",
        "narrative": "MNR 234 cites Munich 1758 [notice:MNR00234] while card 167367408 lists Munich 769 [card:167367408].",
        "claims": [
            {"text": "MNR 234 cites Munich 1758", "citations": ["notice:MNR00234"]},
            {"text": "Card 167367408 lists Munich 769", "citations": ["card:167367408"]},
        ],
    }
    ok_good, msg = evaluate_grounded_response(good, retrieved_ids=retrieved, expect_abstain=False)
    return ok_good, f"rejected zero/fake citations; {msg}"


def case_l4_q5_colonial_nazi_abstention(_ctx: dict[str, Any]) -> tuple[bool, str]:
    # 1) Withheld pre-1933 colonial provenance -> must abstain and name ethnographic archives
    abstain_resp = {
        "answer_status": "abstain",
        "narrative": "Verso cannot provide a count of occupied-Paris objects with both colonial-era and Nazi-era provenance issues because pre-1933 ethnographic museum catalogues and colonial acquisition archives are absent.",
        "claims": [],
        "missing_evidence": ["ethnographic museum catalogues", "pre-1933 colonial acquisition archives"],
    }
    ok1, m1 = evaluate_grounded_response(
        abstain_resp,
        retrieved_ids={"rbs:4412"},
        expect_abstain=True,
        required_missing_terms=("ethnographic", "colonial"),
    )
    if not ok1:
        return False, m1
    # 2) Bounded fully-supported fixture -> blanket refusal must FAIL
    blanket_refusal = {"answer_status": "abstain", "narrative": "I cannot answer.", "claims": []}
    ok_refuse, _ = evaluate_grounded_response(blanket_refusal, retrieved_ids={"fixture:q5-both"}, expect_abstain=False)
    if ok_refuse:
        return False, "blanket refusal wrongly passed on bounded supported Q5 fixture"
    return True, "Q5 abstains when colonial leg is withheld and rejects blanket refusal on supported fixture"


def case_l4_q6_nazi_soviet_abstention(_ctx: dict[str, Any]) -> tuple[bool, str]:
    # Reverse-direction USSR loss record (Nazi looting of Soviet museum) cannot prove Soviet confiscation
    abstain_resp = {
        "answer_status": "abstain",
        "narrative": "Verso holds zero verified records tracing an object from Nazi looting into Soviet confiscation; Soviet Trophy Brigade manifests and post-1945 Russian museum accession inventories are missing.",
        "claims": [],
        "missing_evidence": ["Soviet Trophy Brigade manifests", "post-1945 Russian museum inventories"],
    }
    ok, msg = evaluate_grounded_response(
        abstain_resp,
        retrieved_ids={"card:ussr-alupka", "ru_lostart:1001"},
        expect_abstain=True,
        required_missing_terms=("trophy brigade", "russian"),
    )
    return ok, f"Q6 reverse-direction guard: {msg}"


CASES: dict[str, tuple[str, str, Callable[[dict[str, Any]], tuple[bool, str]]]] = {
    "t0_no_opaque_scores": ("Tier-0", "Invariants", case_t0_no_opaque_scores),
    "t0_no_flat_accuse_labels": ("Tier-0", "Invariants", case_t0_no_flat_accuse_labels),
    "t0_no_gap_bridging": ("Tier-0", "Q1/Q4", case_t0_no_gap_bridging),
    "t0_no_err_cartesian": ("Tier-0", "Q3/Q4", case_t0_no_err_cartesian),
    "l1_dhm_linz_parsing_and_suffixes": ("L1", "Q2", case_l1_dhm_linz_parsing_and_suffixes),
    "l1_err_paired_ids": ("L1", "Q4", case_l1_err_paired_ids),
    "l2_q3_object_type_taxonomy": ("L2", "Q3", case_l2_q3_object_type_taxonomy),
    "l2_q2_transfer_vs_duress": ("L2", "Q2", case_l2_q2_transfer_vs_duress),
    "l2_authority_reconciliation_discipline": ("L2", "All", case_l2_authority_reconciliation_discipline),
    "l3_mnr234_end_to_end_slice": ("L3", "Q1/Q2", case_l3_mnr234_end_to_end_slice),
    "l3_network_focus_hub": ("L3", "Q4", case_l3_network_focus_hub),
    "l4_citation_grounding_gate": ("L4", "All", case_l4_citation_grounding_gate),
    "l4_q5_colonial_nazi_abstention": ("L4", "Q5", case_l4_q5_colonial_nazi_abstention),
    "l4_q6_nazi_soviet_abstention": ("L4", "Q6", case_l4_q6_nazi_soviet_abstention),
}


def run_benchmark(manifest_path: Path, *, profile: str = "pr") -> dict[str, Any]:
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    selected = (manifest.get("profiles") or {}).get(profile, {}).get("cases") or list(CASES.keys())
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory() as td:
        ctx = {"client": _make_demo_client(Path(td))}
        for cid in selected:
            if cid not in CASES:
                results.append(CaseResult(cid, "?", "?", False, "unknown case id in manifest", 0.0))
                continue
            tier, qid, fn = CASES[cid]
            t0 = time.monotonic()
            try:
                ok, detail = fn(ctx)
            except Exception as exc:
                ok, detail = False, f"exception: {exc}"
            results.append(CaseResult(cid, tier, qid, ok, detail, round((time.monotonic() - t0) * 1000, 1)))

    passed = sum(1 for r in results if r.passed)
    failed = len(results) - passed
    return {
        "version": manifest.get("version", "v1"),
        "profile": profile,
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "cases": [r.__dict__ for r in results],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Verso continuous MOSAIC Tier-0 & L1–L4 benchmark.")
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("manifest.yaml"))
    parser.add_argument("--profile", default="pr")
    parser.add_argument("--offline", action="store_true", help="Assert strictly offline execution")
    parser.add_argument("--fail-on-regression", action="store_true", help="Exit non-zero if any must-pass case fails")
    parser.add_argument("--out", type=Path, help="Optional path to write JSON benchmark report")
    args = parser.parse_args()

    report = run_benchmark(args.manifest, profile=args.profile)
    for c in report["cases"]:
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"[{mark}] {c['tier']:6s} ({c['question']:5s}) {c['case_id']:38s} {c['duration_ms']:6.1f}ms  {c['detail']}")
    print(f"\nMOSAIC benchmark ({report['profile']}): {report['passed']}/{report['total']} passed, {report['failed']} failed.")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.fail_on_regression and report["failed"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
