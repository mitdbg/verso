"""From a provenance graph id to the id the record pages use.

The graph names a document ``docver:provenance:<entity>:<family>`` and a typed record made from one
``compliance:provenance:item:<pack>:<term>:<entity>:<family>:<digest>``, with the colons inside an
entity or a family written ``%3A``. The public records (``records.sqlite``) are named by the record
itself: ``card:<number>``, ``notice:<reference>``, ``museum:<museum>:<object>``, ``wikidata:<item>``,
``ledger:<entry>``, and the document kinds by their entity.

No rule says which part of a graph id is the record's id, so this module only lists the candidates,
most specific first; the caller keeps the first one the public records hold. A graph id with no
candidate the records hold gets no page.

Three things keep a link honest:

* a typed record's id must be whole (it ends in a 64-digit digest), so a shortened or made-up id
  links to nothing;
* what a check concluded (a loss match, a loss candidate, a photo link) is not a statement of the
  record it looked at, so it gets no page: the record's page does not say it;
* ``term_of`` names what kind of typed record was cited, so the page can say "a name found in an
  ownership text, in this property card" and not present it as the card itself.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

#: Prefixes the checks put before the entity of the record they looked at.
_WRAPPERS = ("ownership:", "loss-check:", "museum:")
#: A Wikidata family or entity: the item, then (in a family) the number the item states.
_WIKIDATA = re.compile(r"^wikidata:(Q\d+)(?::.*)?$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
#: Typed records that are a check's conclusion about a record, not something the record states.
CONCLUSIONS = frozenset({"loss_match_record", "loss_candidate", "photo_link"})
#: Typed records that are the record itself, read into fields. Any other term is a part of a record
#: (a step, a number, a name found in its text) and is cited as that part.
WHOLE = frozenset({"property_card", "french_notice", "museum_painting", "stated_number", "ledger_entry", "portal_record",
                   "loss_entry"})


def term_of(node_id: str) -> str | None:
    """The kind of typed record a graph id names ("dealer_mention"), or ``None`` for a document or any other id."""
    pieces = node_id.split(":")
    if node_id.startswith("compliance:provenance:item:") and len(pieces) == 8 and _DIGEST.match(pieces[7]):
        return pieces[4]
    return None


def _parts(node_id: str) -> tuple[str, str] | None:
    """The entity and the family of a graph id, still percent-encoded; ``None`` for any other id."""
    pieces = node_id.split(":")
    if node_id.startswith("docver:provenance:") and len(pieces) == 4:
        return pieces[2], pieces[3]
    if node_id.startswith("docval:provenance:") and len(pieces) == 5:
        return pieces[2], pieces[3]
    term = term_of(node_id)
    if term is not None and term not in CONCLUSIONS:
        return pieces[5], pieces[6]
    return None


def file_candidates(node_id: str) -> list[str]:
    """Record ids a cited id may stand for, most specific first. The id itself is always the first."""
    out: dict[str, None] = {node_id: None}
    # Canonical Akmon verso_kb node IDs: provrec:<record_id>, provwork:<work_id>
    for prefix in ("provrec:", "provwork:"):
        if node_id.startswith(prefix) and len(node_id) > len(prefix):
            out.setdefault(node_id[len(prefix):], None)
            return list(out)
    parts = _parts(node_id)
    if parts is None:
        return list(out)
    raw_entity, raw_family = parts
    entity, family = unquote(raw_entity), unquote(raw_family)

    def add(candidate: str) -> None:
        if candidate:
            out.setdefault(candidate, None)

    for value in (family, entity):
        # "card:167446489" and "ledger:K-32166" are record ids as they stand; a Wikidata family
        # ("wikidata:Q111648001:10029") names the item and then the number it states.
        found = _WIKIDATA.match(value)
        if found:
            add(f"wikidata:{found.group(1)}")
        add(value)
        for wrapper in _WRAPPERS:
            if value.startswith(wrapper):
                add(value[len(wrapper):])
    # Records made from one document of several (a registry entry of a Wikidata item) join the two.
    add(f"{entity}~{family}")
    # Some record ids keep the graph's own escaping ("na_snk:I%2F1").
    add(raw_entity)
    add(f"{raw_entity}~{raw_family}")
    return list(out)
