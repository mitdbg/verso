"""Connector for Heidelberg University Library *German Sales* digitized auction catalogs.

Source: https://digi.ub.uni-heidelberg.de/germansales/

Indexes catalog metadata and remote IIIF Presentation manifest / canvas pointers without
mirroring bulky catalog page scans locally. Includes deterministic catalog matching against
Getty Provenance Index D-sales (`sales_descriptions.csv`).
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

try:
    from okg.substrate.library.sources.document_versions import DocumentBlock, DocumentValue, DocumentVersion
except ImportError:  # pragma: no cover - allows standalone IIIF parsing without akmon installed
    DocumentBlock = DocumentValue = DocumentVersion = Any  # type: ignore[assignment,misc]

HEIDELBERG_BASE = "https://digi.ub.uni-heidelberg.de/diglit/"
HEIDELBERG_TERMS = (
    "Heidelberg University Library — German Sales (1901-1945). Metadata and remote IIIF pointers "
    "only; page images remain hosted by UB Heidelberg under each catalog's stated licence."
)

_LUGT_RE = re.compile(r"\bLugt\s*(?:Nr\.?|No\.?)?\s*(\d+[a-z]?)\b", re.I)
_YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2})\b")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _norm_text(raw: Any) -> str:
    return _NON_ALNUM.sub(" ", str(raw or "").lower()).strip()


def normalize_lugt(raw: Any) -> Optional[str]:
    if not raw:
        return None
    text = str(raw).strip()
    m = _LUGT_RE.search(text)
    if m:
        return m.group(1).lower()
    m2 = re.fullmatch(r"0*(\d+[a-z]?)", text, re.I)
    return m2.group(1).lower() if m2 else None


def parse_iiif_manifest(manifest: Mapping[str, Any], *, catalog_id: str) -> dict[str, Any]:
    """Extract structured catalog metadata and remote page image pointers from a Heidelberg IIIF manifest."""
    raw_meta = manifest.get("metadata") or []
    meta_map: dict[str, list[str]] = collections.defaultdict(list)
    for entry in raw_meta:
        label = entry.get("label")
        val = entry.get("value")
        if isinstance(label, dict):
            label = next(iter(label.values()), [""])[0]
        if isinstance(val, dict):
            val = next(iter(val.values()), [""])[0]
        if isinstance(val, list):
            val = "; ".join(str(x) for x in val)
        if label and val:
            meta_map[str(label).strip().lower()].append(str(val).strip())

    def first(*keys: str) -> Optional[str]:
        for k in keys:
            if k in meta_map and meta_map[k]:
                return meta_map[k][0]
        return None

    title = manifest.get("label")
    if isinstance(title, dict):
        title = next(iter(title.values()), [""])[0]
    title_str = str(title or first("titel", "title") or catalog_id).strip()

    date_verbatim = first("date", "datum", "erscheinungsdatum", "versteigerungsdatum", "sale date")
    year_match = _YEAR_RE.search(date_verbatim or title_str)
    year = int(year_match.group(1)) if year_match else None

    lugt_raw = first("lugt", "lugt-nr.", "lugt no.", "reference") or title_str
    lugt_norm = normalize_lugt(lugt_raw)

    # Extract remote IIIF page image URIs (supports IIIF v2 sequences and v3 items)
    canvases: list[dict[str, Any]] = []
    raw_canvases = []
    if manifest.get("sequences"):
        raw_canvases = (manifest["sequences"][0] or {}).get("canvases") or []
    elif manifest.get("items"):
        raw_canvases = manifest["items"]

    for idx, canvas in enumerate(raw_canvases, start=1):
        c_label = canvas.get("label")
        if isinstance(c_label, dict):
            c_label = next(iter(c_label.values()), [""])[0]
        image_url = None
        if canvas.get("images"):
            res = (canvas["images"][0] or {}).get("resource") or {}
            image_url = res.get("@id") or res.get("id")
        elif canvas.get("items"):
            ann_page = (canvas["items"][0] or {}).get("items") or []
            if ann_page:
                body = (ann_page[0] or {}).get("body") or {}
                image_url = body.get("id")
        canvases.append({
            "page_no": idx,
            "label": str(c_label or idx),
            "canvas_id": canvas.get("@id") or canvas.get("id"),
            "image_url": image_url,
        })

    manifest_url = str(manifest.get("@id") or manifest.get("id") or f"{HEIDELBERG_BASE}iiif/{catalog_id}/manifest.json")
    return {
        "catalog_id": catalog_id,
        "title_verbatim": title_str,
        "auction_house_verbatim": first("auction house", "auktionshaus", "creator", "versteigerer"),
        "city_verbatim": first("place", "ort", "versteigerungsort", "city"),
        "date_verbatim": date_verbatim,
        "year": year,
        "lugt_verbatim": first("lugt", "lugt-nr.", "lugt no."),
        "lugt_norm": lugt_norm,
        "license": str(manifest.get("license") or manifest.get("rights") or ""),
        "manifest_url": manifest_url,
        "catalog_url": f"{HEIDELBERG_BASE}{catalog_id}",
        "page_count": len(canvases),
        "pages": canvases,
        "terms": HEIDELBERG_TERMS,
    }


def match_getty_sales(
    heidelberg_catalogs: Iterable[Mapping[str, Any]],
    getty_sales: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Link Heidelberg German Sales catalogs to Getty Provenance Index D-sales.

    Priority:
    1. Exact normalized Lugt number (`lugt_exact`)
    2. Exact (normalized auction house, city, year) (`house_city_year`)
    Returns explicit match records; multiple candidates on the same key are marked `ambiguous`.
    """
    by_lugt: dict[str, list[Mapping[str, Any]]] = collections.defaultdict(list)
    by_key: dict[tuple[str, str, int], list[Mapping[str, Any]]] = collections.defaultdict(list)

    for sale in getty_sales:
        lugt = normalize_lugt(sale.get("lugt_number") or sale.get("lugt"))
        if lugt:
            by_lugt[lugt].append(sale)
        house = _norm_text(sale.get("auction_house") or sale.get("house"))
        city = _norm_text(sale.get("city") or sale.get("place"))
        year = sale.get("year")
        if not year and sale.get("date"):
            m = _YEAR_RE.search(str(sale["date"]))
            year = int(m.group(1)) if m else None
        if house and city and year:
            by_key[(house, city, int(year))].append(sale)

    matches: list[dict[str, Any]] = []
    for cat in heidelberg_catalogs:
        cid = str(cat["catalog_id"])
        lugt = cat.get("lugt_norm") or normalize_lugt(cat.get("lugt_verbatim"))
        cands: list[Mapping[str, Any]] = []
        basis = ""
        if lugt and lugt in by_lugt:
            cands = by_lugt[lugt]
            basis = "lugt_exact"
        else:
            house = _norm_text(cat.get("auction_house_verbatim"))
            city = _norm_text(cat.get("city_verbatim"))
            year = cat.get("year")
            if house and city and year and (house, city, int(year)) in by_key:
                cands = by_key[(house, city, int(year))]
                basis = "house_city_year"
        if not cands:
            continue
        status = "matched" if len(cands) == 1 else "ambiguous"
        matches.append({
            "heidelberg_catalog_id": cid,
            "getty_sale_ids": [str(s.get("sale_id") or s.get("catalog_number")) for s in cands],
            "basis": basis,
            "status": status,
            "manifest_url": cat.get("manifest_url"),
        })
    return matches


def load_heidelberg_versions(
    manifests_dir: Path,
    *,
    issued_at: str = "2026-01-01T00:00:00Z",
    counts: Optional[collections.Counter] = None,
) -> Iterator[DocumentVersion]:
    """Read saved Heidelberg IIIF manifest JSON files into AKMON DocumentVersions."""
    counter = counts if counts is not None else collections.Counter()
    if not manifests_dir.is_dir():
        counter["heidelberg_dir_missing"] += 1
        return
    for path in sorted(manifests_dir.glob("*.json")):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        manifest = json.loads(raw.decode("utf-8"))
        cid = path.stem
        parsed = parse_iiif_manifest(manifest, catalog_id=cid)
        counter["heidelberg_catalogs"] += 1
        counter["heidelberg_pages"] += parsed["page_count"]
        yield DocumentVersion(
            entity=f"heidelberg-sale:{cid}",
            family="heidelberg_sales",
            version=digest[:16],
            issued_at=issued_at,
            doc_kind="heidelberg_sale_catalog",
            title=parsed["title_verbatim"],
            raw_sha256=digest,
            blocks=(DocumentBlock(key="manifest_summary", kind="json", text=json.dumps(parsed, sort_keys=True, ensure_ascii=False)),),
            values=(DocumentValue(key="catalog", name="heidelberg_sale_catalog", payload=parsed),),
        )
