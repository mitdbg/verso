"""Fetch the two small Wikidata lookups the reader needs, one request at a time.

    python -m provenance_sources.wikidata_fetch labels <data root> <out.json>
    python -m provenance_sources.wikidata_fetch units <data root> <out.json>

labels: for each creator of an item with a Munich number, its English, German and multilingual
labels. units: for each such item with a size, every height and width that is not deprecated,
with its unit, because the rows hold the bare number. Both files carry the count of items asked. Writes `asked`, `items` and `failed_batches`.
"""
from __future__ import annotations

import gzip
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Mapping

ENDPOINT = "https://query.wikidata.org/sparql"
AGENT = "okg-provenance-deployment/1.0 (+https://github.com/mitdbg/okg)"
PAUSE_SECONDS = 6
TRIES = 4


def rows(data_root: Path) -> Iterable[Mapping[str, Any]]:
    with gzip.open(data_root / "records" / "wikidata_rows.jsonl.gz", "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("munich"):
                yield row


def creators(data_root: Path) -> list[str]:
    found = {row["creator"].rsplit("/", 1)[-1] for row in rows(data_root) if row.get("creator")}
    return sorted(q for q in found if q.startswith("Q"))


def sized_items(data_root: Path) -> list[str]:
    return sorted({row["item"].rsplit("/", 1)[-1] for row in rows(data_root)
                   if row.get("height") or row.get("width")})


def labels_query(ids: list[str]) -> str:
    values = " ".join("wd:" + i for i in ids)
    return ("SELECT ?c ?l WHERE { VALUES ?c {%s} ?c rdfs:label ?l. "
            'FILTER(LANG(?l) IN ("en","de","mul")) }' % values)


def units_query(ids: list[str]) -> str:
    values = " ".join("wd:" + i for i in ids)
    return ("SELECT ?i ?p ?a ?u WHERE { VALUES ?i {%s} "
            'VALUES (?p ?s ?v) {("height" p:P2048 psv:P2048) ("width" p:P2049 psv:P2049)} '
            "?i ?s ?st. ?st ?v ?n; wikibase:rank ?r. FILTER(?r != wikibase:DeprecatedRank) "
            "?n wikibase:quantityAmount ?a; wikibase:quantityUnit ?u }" % values)


def add_units(out: dict[str, Any], bindings: Iterable[Mapping[str, Any]]) -> None:
    for b in bindings:
        item = b["i"]["value"].rsplit("/", 1)[-1]
        out.setdefault(item, {}).setdefault(b["p"]["value"], []).append(
            [b["a"]["value"], b["u"]["value"].rsplit("/", 1)[-1]])


def add_labels(out: dict[str, Any], bindings: Iterable[Mapping[str, Any]]) -> None:
    for b in bindings:
        names = out.setdefault(b["c"]["value"].rsplit("/", 1)[-1], [])
        if b["l"]["value"] not in names:
            names.append(b["l"]["value"])


def ask(query: str) -> Any:
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": query})
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)["results"]["bindings"]


def fetch(ids: list[str], make_query: Any, add: Any, size: int) -> tuple[dict[str, Any], int]:
    out: dict[str, Any] = {}
    failed = 0
    for start in range(0, len(ids), size):
        for attempt in range(TRIES):
            try:
                add(out, ask(make_query(ids[start:start + size])))
                break
            except OSError:
                time.sleep(30 * (attempt + 1))
        else:
            failed += 1
        time.sleep(PAUSE_SECONDS)
    return out, failed


def main(kind: str, data_root: str, target: str) -> int:
    root = Path(data_root)
    if kind == "labels":
        ids = creators(root)
        found, failed = fetch(ids, labels_query, add_labels, 150)
        body: Any = {"items": {k: sorted(v) for k, v in found.items()}, "asked": len(ids), "failed_batches": failed}
    else:
        ids = sized_items(root)
        found, failed = fetch(ids, units_query, add_units, 250)
        body = {"items": found, "asked": len(ids), "failed_batches": failed}
    Path(target).write_text(json.dumps(body), encoding="utf-8")
    print(json.dumps({"kind": kind, "asked": len(ids), "answered": len(found), "failed_batches": failed}))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
