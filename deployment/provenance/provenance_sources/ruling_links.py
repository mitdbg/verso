"""Promote held restitution commission rulings and archival reports (UK SAP, Dutch RC,
Austrian Beirat, German Advisory Commission, ALIU, Bührle, Dutch SNK, NEPIP, Russian LostArt)
into structured ``commission_ruling`` document versions with cited wartime reference numbers
(Munich CCP, NK, MNR, inventory numbers) and researcher-searchable name mentions.

Every promoted ruling is strictly a researcher lead — never an automated determination.
No database and no network.
"""
from __future__ import annotations

import collections
import hashlib
import json
from typing import Any, Iterable, Iterator, Mapping

from okg.substrate.library.sources.document_versions import (
    DocumentBlock,
    DocumentValue,
    DocumentVersion,
)

# Entity prefixes produced by document_sources.py that represent rulings, reports, or archival inventories.
RULING_BODIES: dict[str, str] = {
    "uk_sap": "UK Spoliation Advisory Panel",
    "nl_rc": "Dutch Restitutions Committee",
    "at_beirat": "Austrian Art Restitution Advisory Board",
    "de_bk": "German Advisory Commission",
    "aliu": "US OSS Art Looting Investigation Unit (ALIU)",
    "buehrle": "Bührle Provenance Report",
    "na_snk": "Dutch SNK Archive Inventory (2.08.42)",
    "nepip": "Nazi-Era Provenance Internet Portal (NEPIP)",
    "ru_lostart": "Russian LostArt Catalogue",
}

EXCERPT_LIMIT = 4000


def _body_code(entity: str) -> str | None:
    prefix = entity.split(":", 1)[0]
    return prefix if prefix in RULING_BODIES else None


def _version_id(entity: str, family: str, payload: Mapping[str, Any]) -> str:
    body = json.dumps({"entity": entity, "family": family, "payload": payload}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def promote_ruling_versions(
    doc_versions: Iterable[DocumentVersion],
    counts: collections.Counter,
) -> Iterator[DocumentVersion]:
    """Build ``commission_ruling`` versions from held ``document_sources`` versions."""
    for dv in doc_versions:
        code = _body_code(dv.entity)
        if code is None:
            continue
        counts["ruling_source_docs_read"] += 1

        meta: dict[str, Any] = {}
        cited: list[dict[str, Any]] = []
        for val in dv.values:
            if val.name == "ruling_number":
                cited.append({
                    "kind": val.payload.get("kind"),
                    "number": val.payload.get("number"),
                    "context": val.payload.get("context"),
                })
            elif not meta and isinstance(val.payload, Mapping):
                meta = dict(val.payload)

        text = "\n\n".join(b.text for b in dv.blocks if b.text).strip()
        excerpt = text[:EXCERPT_LIMIT] or None
        ruling_id = f"{dv.entity}:{dv.family}"
        payload = {
            "ruling_id": ruling_id,
            "body_code": code,
            "body_name": RULING_BODIES[code],
            "source_entity": dv.entity,
            "title": dv.title or dv.entity,
            "language": dv.family if dv.family in ("en", "de", "nl", "fr", "ru") else None,
            "cited_numbers": json.dumps(cited, ensure_ascii=False) if cited else None,
            "cited_number_count": len(cited),
            "source_url": meta.get("url") or meta.get("source_url"),
            "licence_note": meta.get("licence_note"),
            "excerpt_verbatim": excerpt,
        }
        counts["commission_ruling"] += 1
        counts[f"commission_ruling_{code}"] += 1
        if cited:
            counts["commission_ruling_with_cited_numbers"] += 1

        entity = f"ruling:{dv.entity}"
        family = f"ruling:{dv.family}"
        yield DocumentVersion(
            entity=entity,
            family=family,
            version=_version_id(entity, family, payload),
            issued_at=dv.issued_at,
            doc_kind="commission_ruling",
            title=str(payload["title"]),
            blocks=[DocumentBlock("excerpt", "text", excerpt or "", {"body_code": code})],
            values=[DocumentValue(key="ruling", name="commission_ruling", payload=payload)],
        )
