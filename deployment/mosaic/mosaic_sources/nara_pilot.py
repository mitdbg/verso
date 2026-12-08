"""Command line for the NARA property-card pilot.

Every step reads and writes files under one working directory (``--work``),
normally ``~/.agent-scratch/almagest/sources-mosaic/nara``; nothing goes into
git or the database.

    python -m mosaic_sources.nara_pilot harvest  --work W   # NARA S3 export -> s3/by_file (target series only)
    python -m mosaic_sources.nara_pilot index    --work W   # s3/by_file/*.jsonl -> cards/cards.jsonl, counts
    python -m mosaic_sources.nara_pilot collisions --work W # artwork-key collisions over the whole index
    python -m mosaic_sources.nara_pilot sample   --work W   # 250 Linz + 250 accession paintings
    python -m mosaic_sources.nara_pilot download --work W   # pilot images, polite, resumable
    python -m mosaic_sources.nara_pilot ocr      --work W   # Tesseract layout reader (keeps the TSV)
    python -m mosaic_sources.nara_pilot reread   --work W   # re-apply the layout to saved TSV
    python -m mosaic_sources.nara_pilot llm      --work W --model M --cap-usd 15   # price from OpenRouter
    python -m mosaic_sources.nara_pilot dhm      --work W --n 50   # 3 s between requests
    python -m mosaic_sources.nara_pilot score    --work W   # needs pilot/labels.jsonl
    python -m mosaic_sources.nara_pilot records  --work W   # Mosaic records from the OCR reading

``harvest`` streams NARA's public bulk export (S3, no account) and keeps only
the target series; see ``nara_catalog.harvest``. The DHM probe reads
``dhm.de/datenbank/ccp/mu.php``, which the site's robots.txt (checked
2026-10-14) does not disallow, one request every 3 s.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import glob
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from mosaic_sources import nara_catalog, nara_ccp, nara_images, nara_read

PILOT_SEED = 20261013


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    os.replace(tmp, path)


# ------------------------------------------------------------------ index

def cmd_index(work: Path) -> None:
    rows: dict[int, dict[str, Any]] = {}
    for path in sorted(glob.glob(str(work / "s3" / "by_file" / "*.jsonl"))):
        with open(path) as f:
            for row in nara_catalog.iter_cards(f):
                rows[row["naid"]] = row  # a record may appear twice across files; keep one
    cards = sorted(rows.values(), key=lambda r: (r["series"], r["naid"]))
    _write_jsonl(work / "cards" / "cards.jsonl", cards)
    counts: dict[str, Any] = {}
    for code in sorted({c["series"] for c in cards}):
        cs = [c for c in cards if c["series"] == code]
        counts[code] = {
            "series_naid": cs[0]["series_naid"],
            "card_records": len(cs),
            "with_images": sum(1 for c in cs if c["images"]),
            "images": sum(len(c["images"]) for c in cs),
            "image_bytes": sum(sum(i.get("bytes") or 0 for i in c["images"]) for c in cs),
            "title_parsed": sum(1 for c in cs if not c["title_rule"].endswith(":unparsed")),
            "with_classification": sum(1 for c in cs if c.get("classification_verbatim")),
            "with_associated_name": sum(1 for c in cs if c.get("associated_name_verbatim")),
            "with_munich_no": sum(1 for c in cs if c.get("munich_no")),
            "with_depot_no": sum(1 for c in cs if c.get("depot_name") or c.get("depot_no")),
            "with_nara_text": sum(1 for c in cs if any(i.get("extracted_text") for i in c["images"])),
            "rolls": len({c["roll"] for c in cs if c["roll"] is not None}),
            "top_classifications": Counter(c.get("classification_key") for c in cs).most_common(12),
        }
    (work / "cards" / "counts.json").write_text(json.dumps(counts, indent=1, ensure_ascii=False))
    print(json.dumps({k: {x: v[x] for x in ("card_records", "images", "with_associated_name", "with_classification", "with_munich_no")}
                      for k, v in counts.items()}, indent=1))


# ----------------------------------------------------------------- sample

def cmd_sample(work: Path, n_linz: int, n_paint: int) -> None:
    cards = _jsonl(work / "cards" / "cards.jsonl")
    linz = nara_images.pilot_sample(cards, series="munich_linz", n=n_linz, seed=PILOT_SEED)
    paint = nara_images.pilot_sample(cards, series="munich_accessions", n=n_paint, seed=PILOT_SEED,
                                     classification_key="painting")
    pilot = linz + paint
    _write_jsonl(work / "pilot" / "pilot.jsonl", pilot)
    print(f"pilot: {len(linz)} Linz from {len({c['roll'] for c in linz})} rolls, "
          f"{len(paint)} accession paintings from {len({c['roll'] for c in paint})} rolls")


# --------------------------------------------------------------- download

def cmd_download(work: Path, pause: float, min_free_gib: float, verify: bool) -> None:
    pilot = _jsonl(work / "pilot" / "pilot.jsonl")
    fetcher = nara_images.PoliteFetcher(pause_s=pause)
    counts = nara_images.download_cards(pilot, work / "pilot" / "images", fetcher,
                                        min_free_bytes=int(min_free_gib * 1024**3), verify=verify)
    print(json.dumps(counts))


# ----------------------------------------------------------------- harvest

def cmd_harvest(work: Path, pause: float) -> None:
    """Stream NARA's RG 260 bulk export and keep only the target series (resumable)."""
    counts = nara_catalog.harvest(work / "s3", pause_s=pause)
    print(json.dumps(counts))


# -------------------------------------------------------------- collisions

MUNICH_CARDS = ("munich_accessions", "munich_transfers", "munich_linz", "munich_restitutions")


def artwork_key_collisions(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Artwork keys shared by several card records, over the whole Munich index (offline).

    Reported twice: for the per-card key (``nara_ccp.artwork_key``) and for
    the index-wide keys (``nara_ccp.artwork_keys``, which sends keys repeated
    within one series back to NARA ids).
    """
    munich = [c for c in cards if c["series"] in MUNICH_CARDS]

    def stats(key_of: dict[int, str]) -> dict[str, Any]:
        keys = Counter(key_of[c["naid"]] for c in munich)
        shared = {k: n for k, n in keys.items() if n > 1}
        series_of: dict[str, set[str]] = defaultdict(set)
        for c in munich:
            series_of[key_of[c["naid"]]].add(c["series"])
        mix = Counter("across series" if len(series_of[k]) > 1 else "within one series" for k in shared)
        return {"artwork_keys": len(keys),
                "keys_by_basis": dict(Counter("munich+depot" if k.startswith("mosaic:nara:artwork:munich-") else "naid"
                                              for k in keys)),
                "keys_shared_by_several_cards": len(shared), "cards_on_shared_keys": sum(shared.values()),
                "largest_share": max(shared.values()) if shared else 0, "shared_keys_by_series_mix": dict(mix),
                "examples": sorted(shared.items(), key=lambda kv: -kv[1])[:5]}

    return {"card_records": len(munich),
            "per_card_key": stats({c["naid"]: nara_ccp.artwork_key(c) for c in munich}),
            "index_key": stats(nara_ccp.artwork_keys(munich))}


def cmd_collisions(work: Path) -> None:
    report = artwork_key_collisions(_jsonl(work / "cards" / "cards.jsonl"))
    (work / "cards" / "artwork_key_collisions.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


# -------------------------------------------------------------------- ocr

def _preprocess(src: Path, dst: Path) -> None:
    # Local adaptive threshold: the typing is often faint grey on grey card.
    subprocess.run(["magick", str(src), "-colorspace", "gray", "-lat", "60x60-5%", str(dst)],
                   check=True, capture_output=True)


def _ocr_one(args: tuple[str, str, str]) -> tuple[str, dict[str, Any]]:
    image, out_path, tmpdir = args
    src = Path(image)
    tsv_dir = Path(out_path).parent.parent / "tsv"
    tsv_dir.mkdir(exist_ok=True)
    tsv_paths = [tsv_dir / f"{src.name}.{tag}.tsv" for tag in ("psm3", "psm11", "pre-psm3")]
    if all(t.exists() for t in tsv_paths):
        main, sparse, enhanced = (t.read_text() for t in tsv_paths)
    else:
        pre = Path(tmpdir) / (src.stem + ".pre.png")
        _preprocess(src, pre)
        try:
            main = nara_read.run_tesseract(src, psm=3)
            sparse = nara_read.run_tesseract(src, psm=11)
            enhanced = nara_read.run_tesseract(pre, psm=3)
        finally:
            pre.unlink(missing_ok=True)
        for t, text in zip(tsv_paths, (main, sparse, enhanced)):
            t.write_text(text)
    # The thresholded pass reads faint typing best, so its words win overlaps.
    result = nara_read.read_side(enhanced, main, sparse)
    Path(out_path).write_text(json.dumps(result, ensure_ascii=False))
    return out_path, result


def cmd_ocr(work: Path, jobs: int, reread: bool = False) -> None:
    images_dir = work / "pilot" / "images"
    out_dir = work / "pilot" / "ocr"
    tmp = work / "pilot" / "tmp"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(exist_ok=True)
    todo = []
    for row in nara_images.load_manifests(images_dir).values():
        out = out_dir / (row["file"] + ".json")
        if reread or not out.exists():
            todo.append((str(images_dir / row["path"]), str(out), str(tmp)))
    started = time.time()
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
        for i, _ in enumerate(pool.map(_ocr_one, todo), 1):
            if i % 50 == 0:
                print(f"ocr {i}/{len(todo)} {time.time() - started:.0f}s", flush=True)
    print(f"ocr done: {len(todo)} images in {time.time() - started:.0f}s")


def readings(work: Path, reader: str = "ocr") -> dict[int, dict[str, Any]]:
    """Per card: the catalogue row plus front/back fields from one reader."""
    pilot = _jsonl(work / "pilot" / "pilot.jsonl")
    out: dict[int, dict[str, Any]] = {}
    for card in pilot:
        merged = dict(card)
        merged["reader"] = {"ocr": nara_read.TESSERACT_RULE, "fused": nara_read.FUSION_RULE}.get(reader, "vision-llm-1")
        merged["front"], merged["back"] = {}, {}
        merged["sides"] = []
        if reader in ("ocr", "fused"):
            for side, image in enumerate(card["images"]):
                path = work / "pilot" / "ocr" / (nara_images.local_name(card["naid"], side, image) + ".json")
                if not path.exists():
                    continue
                r = json.loads(path.read_text())
                merged["sides"].append(r["side"])
                if r["side"] in ("front", "back") and not merged[r["side"]]:
                    fields = r["fields"]
                    if reader == "fused":
                        fields = nara_read.fuse_with_nara_text(fields, image.get("extracted_text"))
                    merged[r["side"]] = fields
        else:
            path = work / "pilot" / "llm" / f"{card['naid']}.json"
            if path.exists():
                fields = json.loads(path.read_text())["fields"]
                merged["front"] = {k: v for k, v in fields.items() if k in nara_read.FRONT_FIELDS}
                merged["back"] = {k: v for k, v in fields.items() if k in nara_read.BACK_FIELDS}
        out[card["naid"]] = merged
    return out


# -------------------------------------------------------------------- llm

def cmd_llm(work: Path, model: str, cap: float, limit: int) -> None:
    key = nara_read.openrouter_key()
    if not key:
        sys.exit("LLM reader not run: no OPENROUTER_API_KEY or OPENROUTER_KEY_FILE in the local environment.")
    price = nara_read.openrouter_price(model)
    out_dir = work / "pilot" / "llm"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = nara_read.SpendLedger(cap_usd=cap, log_path=out_dir / "calls.jsonl")
    pilot = _jsonl(work / "pilot" / "pilot.jsonl")
    images_dir = work / "pilot" / "images"
    done = 0
    for card in pilot[:limit]:
        out = out_dir / f"{card['naid']}.json"
        if out.exists():
            continue
        blobs = [(images_dir / nara_images.image_relpath(card, s, im)).read_bytes()
                 for s, im in enumerate(card["images"][:2])]
        try:
            result = nara_read.llm_read_card(blobs, model=model, ledger=ledger, key=key, price=price,
                                             card_id=str(card["naid"]))
        except nara_read.SpendCapExceeded as exc:
            print(f"stopped: {exc}")
            break
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"card {card['naid']} failed (logged, reservation kept): {exc}")
            continue
        out.write_text(json.dumps(result, ensure_ascii=False))
        done += 1
    print(f"llm: {done} cards, spent {ledger.spent_usd:.4f} USD")
    for (m, p), agg in ledger.by_model_purpose().items():
        print(m, p, agg)


# -------------------------------------------------------------------- dhm

DHM_URL = "https://www.dhm.de/datenbank/ccp/mu.php?no={n}"


def parse_dhm(page: str) -> dict[str, Any]:
    """Blocks of the DHM CCP result page: one per card file or photo."""
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "|", t))
    t = re.sub(r"\s*\|[\s|]*", "|", t)
    hits = re.search(r"Treffer insgesamt:\s*(\d+)", t)
    blocks = []
    for chunk in re.split(r"\|(?=(?:Karteikarte|Abbildung) -)", t)[1:]:
        parts = chunk.split("|")
        kind = parts[0].strip()
        fields: dict[str, list[str]] = defaultdict(list)
        for i, p in enumerate(parts[:-1]):
            if p.endswith(":") and not parts[i + 1].endswith(":"):
                fields[p[:-1].strip()].append(parts[i + 1].strip())
        blocks.append({"kind": kind, "fields": dict(fields)})
    return {"hits": int(hits.group(1)) if hits else 0, "blocks": blocks}


def cmd_dhm(work: Path, n: int, pause: float) -> None:
    pilot = _jsonl(work / "pilot" / "pilot.jsonl")
    out_dir = work / "dhm"
    out_dir.mkdir(parents=True, exist_ok=True)
    with_no = [c for c in pilot if c.get("munich_no") and re.fullmatch(r"\d+", c["munich_no"])]
    # half Linz, half paintings, in pilot order (which is already a seeded draw)
    chosen = [c for c in with_no if c["series"] == "munich_linz"][: n // 2]
    chosen += [c for c in with_no if c["series"] == "munich_accessions"][: n - len(chosen)]
    for c in chosen:
        path = out_dir / f"mu-{c['munich_no']}.html"
        if path.exists():
            continue
        # curl, not urllib: Python's bundled CA store rejects dhm.de's chain on this
        # machine (CERTIFICATE_VERIFY_FAILED); curl verifies against the system store.
        subprocess.run(["curl", "-sSfL", "--max-time", "60", "-A", nara_images.USER_AGENT,
                        "-o", str(path), DHM_URL.format(n=c["munich_no"])], check=True)
        time.sleep(pause)
    rows = []
    for c in chosen:
        page = (out_dir / f"mu-{c['munich_no']}.html").read_text(encoding="utf-8", errors="replace")
        parsed = parse_dhm(page)
        mine = [b for b in parsed["blocks"] if c["munich_no"] in b["fields"].get("Münchener Nr.", [])]
        rows.append({"naid": c["naid"], "series": c["series"], "munich_no": c["munich_no"],
                     "catalog_subject": c.get("subject_verbatim"), "catalog_associated_name": c.get("associated_name_verbatim"),
                     "dhm_hits": parsed["hits"], "dhm_blocks_exact": len(mine),
                     "dhm_kinds": sorted({b["kind"] for b in mine}),
                     "dhm_fields": [b["fields"] for b in mine]})
    _write_jsonl(out_dir / "probe.jsonl", rows)
    print(f"dhm: {len(rows)} numbers, {sum(1 for r in rows if r['dhm_blocks_exact'])} found")


# ------------------------------------------------------------------ score

SCORED_FIELDS = ["card_number", "classification", "author", "subject", "measurements", "material",
                 "presumed_owner", "depot_possessor", "arrival_condition", "identifying_marks",
                 "arrival_date", "exit", "history_ownership", "location"]


def norm_text(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"\[/?(hw|del)\]", "", s)
    s = s.casefold().replace("ß", "ss")
    s = re.sub(r"[^\w./]+", " ", s)
    return re.sub(r"\s+", " ", s).strip(" ./")


def cer(truth: str, got: str) -> float:
    a, b = norm_text(truth), norm_text(got)
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return min(1.0, prev[-1] / len(a))


NEAR_CER = 0.10  # "near": at most one character in ten wrong after normalisation


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0.0, c - h), 3), round(min(1.0, c + h), 3))


def score(labels: list[dict[str, Any]], read: dict[int, dict[str, Any]], *, nara_text: bool = False) -> dict[str, Any]:
    """Per-field accuracy on non-empty fields; empty fields are their own class.

    ``by_field`` and the typed / handwritten / mixed classes count only fields
    whose hand-checked value is non-empty. ``empty`` counts fields that are
    blank on the card and asks whether the reader also returned nothing.
    "Exact" is equality after normalisation; "near" is a character error rate
    of at most ``NEAR_CER``.

    A label is ``{"naid", "fields": {name: {"text": str|None, "hand": "typed"|"handwritten"|"mixed"}}}``.
    With ``nara_text`` the reader is NARA's own text, scored as "the side's text
    contains the value" (only for non-empty values).
    """
    per: dict[tuple[str, str], list[tuple[bool, float]]] = defaultdict(list)
    for lab in labels:
        card = read.get(lab["naid"])
        if card is None:
            continue
        for name, truth in lab["fields"].items():
            if name not in SCORED_FIELDS:
                continue
            hand = truth.get("hand") or "typed"
            t = truth.get("text")
            if not norm_text(t):
                if nara_text:
                    continue  # "contains" has no meaning for an empty value
                side = card["front"] if name in nara_read.FRONT_FIELDS else card["back"]
                got = (side.get(name) or {}).get("original")
                per[(name, "empty")].append((not norm_text(got), 0.0 if not norm_text(got) else 1.0))
                continue
            if nara_text:
                side = 0 if name in nara_read.FRONT_FIELDS else 1
                imgs = card.get("images") or []
                blob = norm_text(imgs[side].get("extracted_text") if side < len(imgs) else "")
                ok = norm_text(t) in blob
                per[(name, hand)].append((ok, 0.0 if ok else 1.0))
                continue
            side = card["front"] if name in nara_read.FRONT_FIELDS else card["back"]
            got = (side.get(name) or {}).get("original")
            ok = norm_text(t) == norm_text(got)
            per[(name, hand)].append((ok, cer(t or "", got or "")))
            if hand == "mixed" and "typed" in truth:
                # the same field scored against only its typed part: what a reader
                # that ignores handwriting could at best return
                tt = truth["typed"]
                per[(name, "typed_part_of_mixed")].append((norm_text(tt) == norm_text(got), cer(tt or "", got or "")))
    def agg(rows: list[tuple[bool, float]]) -> dict[str, Any]:
        k = sum(1 for ok, _ in rows if ok)
        near = sum(1 for _, c in rows if c <= NEAR_CER)
        return {"n": len(rows), "exact": k, "exact_rate": round(k / len(rows), 3), "exact_ci95": wilson(k, len(rows)),
                "near": near, "near_rate": round(near / len(rows), 3), "near_ci95": wilson(near, len(rows)),
                "mean_cer": round(sum(c for _, c in rows) / len(rows), 3)}

    out: dict[str, Any] = {"by_field": {}, "by_hand": {}}
    fields = sorted({f for f, _ in per}, key=SCORED_FIELDS.index)
    for f in fields:
        rows = [x for (ff, h), xs in per.items() if ff == f and h not in ("typed_part_of_mixed", "empty") for x in xs]
        if rows:
            out["by_field"][f] = agg(rows)
    for hand in ("typed", "handwritten", "mixed", "typed_part_of_mixed", "empty"):
        rows = [x for (_, h), xs in per.items() if h == hand for x in xs]
        if rows:
            out["by_hand"][hand] = agg(rows)
    return out


def cmd_score(work: Path) -> None:
    labels = _jsonl(work / "pilot" / "labels.jsonl")
    report = {"labelled_cards": len(labels), "tesseract": score(labels, readings(work, "ocr"))}
    report["nara_text_contains"] = score(labels, readings(work, "ocr"), nara_text=True)
    report["tesseract_nara_fusion"] = score(labels, readings(work, "fused"))
    if (work / "pilot" / "llm").exists() and any((work / "pilot" / "llm").glob("*.json")):
        report["vision_llm"] = score(labels, readings(work, "llm"))
    (work / "pilot" / "accuracy.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


# ---------------------------------------------------------------- records

def cmd_records(work: Path) -> None:
    out_records, out_edges = [], []
    keys = nara_ccp.artwork_keys(c for c in _jsonl(work / "cards" / "cards.jsonl") if c["series"] in MUNICH_CARDS)
    for card in readings(work, "fused").values():
        card["artwork_key"] = keys.get(card["naid"])
        recs, edges = nara_ccp.card_records(card)
        out_records.extend(recs)
        out_edges.extend({"source": s, "type": t, "target": d, "attributes": a} for s, t, d, a in edges)
    _write_jsonl(work / "pilot" / "records.jsonl", out_records)
    _write_jsonl(work / "pilot" / "edges.jsonl", out_edges)
    print(json.dumps(Counter(r["subtype"] for r in out_records)), len(out_edges), "edges")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="nara_pilot")
    ap.add_argument("command", choices=["harvest", "index", "collisions", "sample", "download", "ocr", "reread",
                                        "llm", "dhm", "score", "records"])
    ap.add_argument("--work", type=Path, default=Path.home() / ".agent-scratch/almagest/sources-mosaic/nara")
    ap.add_argument("--pause", type=float, default=None,
                    help="seconds between requests (default: 1 for NARA, 3 for DHM)")
    ap.add_argument("--min-free-gib", type=float, default=200.0)
    ap.add_argument("--verify", action="store_true", help="re-hash files already in the manifests")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--model", default="")
    ap.add_argument("--cap-usd", type=float, default=15.0)
    ap.add_argument("--limit", type=int, default=500)
    a = ap.parse_args(argv)
    if a.command == "harvest":
        cmd_harvest(a.work, a.pause if a.pause is not None else 0.5)
    elif a.command == "index":
        cmd_index(a.work)
    elif a.command == "collisions":
        cmd_collisions(a.work)
    elif a.command == "sample":
        cmd_sample(a.work, 250, 250)
    elif a.command == "download":
        cmd_download(a.work, a.pause if a.pause is not None else 1.0, a.min_free_gib, a.verify)
    elif a.command == "ocr":
        cmd_ocr(a.work, a.jobs)
    elif a.command == "reread":
        cmd_ocr(a.work, a.jobs, reread=True)
    elif a.command == "llm":
        cmd_llm(a.work, a.model, min(a.cap_usd, 15.0), a.limit)
    elif a.command == "dhm":
        cmd_dhm(a.work, a.n, max(a.pause if a.pause is not None else 3.0, 3.0))
    elif a.command == "score":
        cmd_score(a.work)
    elif a.command == "records":
        cmd_records(a.work)


if __name__ == "__main__":
    main()
