"""Lightweight pack parser, structured item extractor, AKMON fact emitter, and schema generator.

Runs natively on public AKMON (`mitdbg/akmon`).
"""
from __future__ import annotations

import hashlib
import json
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import yaml

from okg.substrate.library.sources.base import (
    EdgeFact,
    EdgeKey,
    NodeFact,
    RecordEmission,
    RecordNode,
    RecordSet,
    SourceRun,
)
from okg.substrate.library.sources.document_versions import (
    DocumentVersion,
    DocumentVersionFacts,
    canonical_json,
)

__all__ = [
    "Check",
    "ExtractResult",
    "ExtractedItem",
    "ExtractionSpec",
    "ItemFacts",
    "ItemSource",
    "Pack",
    "PackSource",
    "Rule",
    "Term",
    "TermAttr",
    "extract",
    "generate_modules",
    "parse_pack",
]


def _escape(part: str) -> str:
    return urllib.parse.quote(str(part), safe="")


def _sha256_json(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def _pascal(snake: str) -> str:
    return "".join(part.capitalize() for part in snake.split("_") if part)


@dataclass(frozen=True)
class TermAttr:
    name: str
    type: str = "string"
    required: bool = False
    description: str = ""


@dataclass(frozen=True)
class Term:
    name: str
    definition: str
    attributes: tuple[TermAttr, ...] = ()


@dataclass(frozen=True)
class Rule:
    key: str
    kind: str
    statement: str
    status: str = "draft"
    about: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExtractionSpec:
    term: str
    extractor: str
    identity_key: tuple[str, ...]
    version: str = "1"
    history_key: tuple[str, ...] = ()


@dataclass(frozen=True)
class Check:
    key: str
    version: str
    status: str
    tests: str
    subject: str
    spec: dict[str, Any]


@dataclass(frozen=True)
class Pack:
    name: str
    version: str
    type_prefix: str
    title: str
    rules: tuple[Rule, ...]
    terms: tuple[Term, ...]
    extraction_specs: tuple[ExtractionSpec, ...]
    checks: tuple[Check, ...]

    def term_by_name(self, name: str) -> Term:
        for t in self.terms:
            if t.name == name:
                return t
        raise KeyError(f"pack {self.name!r} has no term {name!r}")

    def subtype(self, term_name: str) -> str:
        return f"{self.type_prefix}_{term_name}"


@dataclass(frozen=True)
class ExtractedItem:
    pack: str
    term: str
    entity: str
    family: str
    version: str
    source_kind: str
    source_key: str
    values: dict[str, Any]
    identity_digest: str
    history_digest: str
    span_offset: int | None = None
    span_length: int | None = None


@dataclass(frozen=True)
class ExtractResult:
    items: tuple[ExtractedItem, ...]
    versions: tuple[DocumentVersion, ...]


def parse_pack(raw: Mapping[str, Any]) -> Pack:
    """Parse a pack YAML mapping into a typed `Pack`."""
    if not isinstance(raw, Mapping):
        raise ValueError("pack YAML must be a mapping")
    name = str(raw["pack"])
    version = str(raw["version"])
    type_prefix = str(raw["type_prefix"])
    title = str(raw.get("title", ""))

    rules = tuple(
        Rule(
            key=str(r["key"]),
            kind=str(r.get("kind", "consistency")),
            statement=str(r.get("statement", "")),
            status=str(r.get("status", "draft")),
            about=tuple(str(x) for x in (r.get("about") or ())),
        )
        for r in (raw.get("rules") or ())
    )
    terms = tuple(
        Term(
            name=str(t["name"]),
            definition=str(t.get("definition", "")),
            attributes=tuple(
                TermAttr(
                    name=str(a["name"]),
                    type=str(a.get("type", "string")),
                    required=bool(a.get("required", False)),
                    description=str(a.get("description", "")),
                )
                for a in (t.get("attributes") or ())
            ),
        )
        for t in (raw.get("terms") or ())
    )
    term_names = {t.name for t in terms}
    extraction_specs = tuple(
        ExtractionSpec(
            term=str(s["term"]),
            extractor=str(s.get("extractor", "structured")),
            identity_key=tuple(str(k) for k in (s.get("identity_key") or ())),
            version=str(s.get("version", "1")),
            history_key=tuple(str(k) for k in (s.get("history_key") or s.get("identity_key") or ())),
        )
        for s in (raw.get("extraction_specs") or ())
    )
    for spec in extraction_specs:
        if spec.term not in term_names:
            raise ValueError(f"extraction_spec names unknown term {spec.term!r}")

    checks = tuple(
        Check(
            key=str(c["key"]),
            version=str(c.get("version", "1")),
            status=str(c.get("status", "draft")),
            tests=str(c.get("tests", "")),
            subject=str(c["subject"]),
            spec=dict(c.get("spec") or {}),
        )
        for c in (raw.get("checks") or ())
    )
    return Pack(
        name=name,
        version=version,
        type_prefix=type_prefix,
        title=title,
        rules=rules,
        terms=terms,
        extraction_specs=extraction_specs,
        checks=checks,
    )


def _coerce_attr(attr: TermAttr, raw: Any, *, where: str) -> Any:
    if raw is None:
        return None
    if attr.type == "string":
        if isinstance(raw, (dict, list)):
            return json.dumps(raw, ensure_ascii=False, sort_keys=True)
        return str(raw)
    if attr.type == "integer":
        if isinstance(raw, bool):
            raise ValueError(f"{where}.{attr.name}: expected integer, got bool")
        return int(raw)
    if attr.type == "boolean":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            low = raw.strip().lower()
            if low in ("true", "1", "yes"):
                return True
            if low in ("false", "0", "no"):
                return False
        raise ValueError(f"{where}.{attr.name}: expected boolean, got {raw!r}")
    return raw


def extract(pack: Pack, versions: Sequence[DocumentVersion], options: Mapping[str, Any] | None = None) -> ExtractResult:
    """Extract structured pack items from `DocumentVersion.values`."""
    del options
    specs_by_term = {s.term: s for s in pack.extraction_specs if s.extractor == "structured"}
    terms_by_name = {t.name: t for t in pack.terms}
    items: list[ExtractedItem] = []

    for ver in versions:
        if not ver.admitted:
            continue
        for val in ver.values:
            spec = specs_by_term.get(val.name)
            if spec is None or not isinstance(val.payload, Mapping):
                continue
            term = terms_by_name[spec.term]
            values: dict[str, Any] = {}
            where = f"{ver.entity}/{ver.version}:{val.key}({term.name})"
            for attr in term.attributes:
                raw_val = val.payload.get(attr.name)
                if raw_val is None:
                    if attr.required:
                        raise ValueError(f"{where}: missing required attribute {attr.name!r}")
                    continue
                values[attr.name] = _coerce_attr(attr, raw_val, where=where)
            id_payload = {k: values.get(k) for k in spec.identity_key}
            hist_payload = {k: values.get(k) for k in (spec.history_key or spec.identity_key)}
            items.append(
                ExtractedItem(
                    pack=pack.name,
                    term=term.name,
                    entity=ver.entity,
                    family=ver.family,
                    version=ver.version,
                    source_kind="value",
                    source_key=val.key,
                    values=values,
                    identity_digest=_sha256_json(id_payload),
                    history_digest=_sha256_json(hist_payload),
                )
            )
    return ExtractResult(items=tuple(items), versions=tuple(versions))


class ItemFacts:
    """Emit AKMON `NodeFact` and `EdgeFact` streams for extracted pack items."""

    def __init__(
        self,
        deployment: str,
        pack: Pack,
        items: Sequence[ExtractedItem],
        versions: Sequence[DocumentVersion],
    ) -> None:
        self.deployment = deployment
        self.pack = pack
        self.items = list(items)
        self.versions: dict[tuple[str, str], DocumentVersion] = {
            (v.entity, v.version): v for v in versions
        }
        self._doc_helper = DocumentVersionFacts(deployment)

    def _family_order(self, entity: str, family: str) -> list[DocumentVersion]:
        refs = [v for v in self.versions.values() if v.entity == entity and v.family == family]
        refs.sort(key=lambda v: (v.issued_at, v.version))
        return refs

    def _previous_version(self, ver: DocumentVersion) -> DocumentVersion | None:
        order = self._family_order(ver.entity, ver.family)
        for idx, candidate in enumerate(order):
            if candidate.version == ver.version and candidate.entity == ver.entity:
                return order[idx - 1] if idx > 0 else None
        return None

    def _next_version(self, ver: DocumentVersion) -> DocumentVersion | None:
        order = self._family_order(ver.entity, ver.family)
        for idx, candidate in enumerate(order):
            if candidate.version == ver.version and candidate.entity == ver.entity:
                return order[idx + 1] if idx + 1 < len(order) else None
        return None

    def item_id(self, item: ExtractedItem) -> str:
        return ":".join(
            (
                "compliance",
                _escape(self.deployment),
                "item",
                _escape(self.pack.name),
                _escape(item.term),
                _escape(item.entity),
                _escape(item.version),
                item.identity_digest,
            )
        )

    def _build_emissions(self) -> tuple[list[NodeFact | EdgeFact], list[RecordEmission]]:
        by_ver_term: dict[tuple[str, str, str], list[ExtractedItem]] = {}
        for item in self.items:
            by_ver_term.setdefault((item.entity, item.version, item.term), []).append(item)

        sorted_items = sorted(
            self.items,
            key=lambda i: (i.term, i.entity, i.version, i.identity_digest, i.source_key),
        )
        all_facts: list[NodeFact | EdgeFact] = []
        records: dict[str, RecordEmission] = {}

        for item in sorted_items:
            ver = self.versions[(item.entity, item.version)]
            prev_ver = self._previous_version(ver)
            next_ver = self._next_version(ver)

            history_link = "new"
            prev_match: ExtractedItem | None = None
            if prev_ver is not None:
                prev_items = by_ver_term.get((prev_ver.entity, prev_ver.version, item.term), [])
                same_id = [p for p in prev_items if p.identity_digest == item.identity_digest]
                if len(same_id) == 1:
                    history_link = "identity"
                    prev_match = same_id[0]
                elif len(same_id) > 1:
                    history_link = "ambiguous"
                else:
                    same_hist = [p for p in prev_items if p.history_digest == item.history_digest]
                    if len(same_hist) == 1:
                        history_link = "history"
                        prev_match = same_hist[0]
                    elif len(same_hist) > 1:
                        history_link = "ambiguous"

            nid = self.item_id(item)
            subtype = self.pack.subtype(item.term)
            attrs: dict[str, Any] = {
                **item.values,
                "pack": self.pack.name,
                "term": item.term,
                "entity": item.entity,
                "family": item.family,
                "version": item.version,
                "valid_from": ver.issued_at,
                "valid_to": next_ver.issued_at if next_ver is not None else "",
                "source_kind": item.source_kind,
                "source_key": item.source_key,
                "identity_digest": item.identity_digest,
                "history_digest": item.history_digest,
                "history_link": history_link,
            }
            if item.span_offset is not None:
                attrs["span_offset"] = item.span_offset
            if item.span_length is not None:
                attrs["span_length"] = item.span_length

            src_rec = {"pack": self.pack.name, "term": item.term, "entity": item.entity, "version": item.version, "digest": item.identity_digest}
            src_rev = {"pack_version": self.pack.version, "version": item.version}
            node = NodeFact(
                node_id=nid,
                subtype=subtype,
                attrs=attrs,
                source_record_id=src_rec,
                source_revision=src_rev,
            )
            doc_id = self._doc_helper.version_id(item.entity, item.version)
            edges: list[EdgeFact] = [
                EdgeFact(
                    src=nid,
                    dst=doc_id,
                    edge_type="found_in",
                    source_record_id=src_rec,
                    source_revision=src_rev,
                )
            ]
            if prev_match is not None:
                prev_id = self.item_id(prev_match)
                edge_type = "same_item_as" if prev_match.values == item.values else "restates"
                edges.append(
                    EdgeFact(
                        src=nid,
                        dst=prev_id,
                        edge_type=edge_type,
                        source_record_id=src_rec,
                        source_revision=src_rev,
                    )
                )

            all_facts.append(node)
            all_facts.extend(edges)
            records[nid] = RecordEmission(
                primary=RecordNode(node_id=nid, subtype=subtype),
                edges=[EdgeKey(src=e.src, dst=e.dst, edge_type=e.edge_type) for e in edges],
            )
        return all_facts, records

    def facts(self) -> Iterator[NodeFact | EdgeFact]:
        all_facts, _ = self._build_emissions()
        return iter(all_facts)

    def record_set(self) -> RecordSet:
        _, records = self._build_emissions()
        return RecordSet(records=records)


class ItemSource:
    """Base metadata for a pack's extracted-items adapter."""

    profile = "discovery_crawl"


class PackSource:
    """Adapter emitting a pack's definition node after validating its checks."""

    profile = "discovery_crawl"
    probe_short_circuit_safe = True

    def __init__(self, deployment: str, pack: Pack, *, compiler: Any = None) -> None:
        self.deployment = deployment
        self.pack = pack
        self.compiler = compiler
        self.name = f"system:concord_pack_{pack.name}"

    def run(
        self,
        run_id: Any,
        *,
        mode: str = "cursor",
        cursor: Any = None,
        since_progress: Any = None,
        **_: Any,
    ) -> SourceRun:
        del run_id, cursor, since_progress
        if self.compiler is not None:
            from .compile import validate_checks

            validate_checks(self.pack, self.compiler, None)
        nid = f"compliance:{_escape(self.deployment)}:pack:{_escape(self.pack.name)}"
        src_rec = {"pack": self.pack.name}
        src_rev = {"version": self.pack.version}
        node = NodeFact(
            node_id=nid,
            subtype="compliance_pack",
            attrs={
                "pack": self.pack.name,
                "version": self.pack.version,
                "title": self.pack.title,
                "type_prefix": self.pack.type_prefix,
            },
            source_record_id=src_rec,
            source_revision=src_rev,
        )
        return SourceRun(
            facts=[node],
            completed_scope=True,
            next_cursor={},
            run_mode=mode,
            record_set=RecordSet(
                records={
                    nid: RecordEmission(
                        primary=RecordNode(node_id=nid, subtype="compliance_pack"),
                        edges=[],
                    ),
                }
            ),
        )


_BASE_ATTRS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("pack", {"description": "The pack whose term this item is an instance of.", "required": True}),
    ("term", {"description": "The term.", "required": True}),
    ("entity", {"description": "The entity of the document version the item was found in.", "required": True}),
    ("family", {"description": "The family of that document version.", "required": True}),
    ("version", {"description": "That document version.", "required": True}),
    ("valid_from", {"description": "When the item came into force: its document version's issue time (UTC).", "required": True}),
    ("valid_to", {"description": "When it stopped: the next version of the family's issue time; empty while current."}),
    ("source_kind", {"description": "block (read from a block of the version's text) or value (a named value the version states).", "required": True}),
    ("source_key", {"description": "The key of that block or value.", "required": True}),
    ("identity_digest", {"description": "SHA-256 of the item's identity-key values (canonical JSON).", "required": True}),
    ("history_digest", {"description": "SHA-256 of its history-key values, shared with the same item in other versions.", "required": True}),
    ("history_link", {"description": "How the item was linked to the previous version: identity (a repeat), history, new or ambiguous.", "required": True}),
    ("span_offset", {"description": "Where the item's text starts in the block (characters).", "range": "integer"}),
    ("span_length", {"description": "How long the item's text is (characters); 0 and the block length when the whole block.", "range": "integer"}),
)


def _edge_narrowings_for(pack: Pack) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    for term in pack.terms:
        sub = pack.subtype(term.name)
        cls = _pascal(sub)
        attrs[f"compliance_assessment_about_{sub}"] = {
            "description": f"An assessment is about the {term.name} it decided.",
            "annotations": {
                "edge_archetype": "about",
                "cardinality": "at_most_one_target",
                "src_subtypes": "ComplianceAssessment",
                "dst_subtypes": cls,
            },
        }
        attrs[f"compliance_assessment_read_{sub}"] = {
            "description": f"An assessment's decision read this {term.name}.",
            "annotations": {
                "edge_archetype": "read",
                "src_subtypes": "ComplianceAssessment",
                "dst_subtypes": cls,
            },
        }
        attrs[f"compliance_assessment_rests_on_{sub}"] = {
            "description": f"An assessment's outcome rests on this {term.name}.",
            "annotations": {
                "edge_archetype": "rests_on",
                "src_subtypes": "ComplianceAssessment",
                "dst_subtypes": cls,
            },
        }
        attrs[f"compliance_slice_read_{sub}"] = {
            "description": f"A slice a group plugin read holds this {term.name}.",
            "annotations": {
                "edge_archetype": "read",
                "src_subtypes": "ComplianceSlice",
                "dst_subtypes": cls,
            },
        }
        attrs[f"{sub}_found_in_document_version"] = {
            "description": f"A {term.name} is found in one document version.",
            "annotations": {
                "edge_archetype": "found_in",
                "optional_when_subtypes_missing": "true",
                "src_subtypes": cls,
                "dst_subtypes": "DocumentVersion",
            },
        }
        attrs[f"{sub}_same_item_as_{sub}"] = {
            "description": f"A {term.name} is the same item as one in the previous version.",
            "annotations": {
                "edge_archetype": "same_item_as",
                "cardinality": "at_most_one_target",
                "src_subtypes": cls,
                "dst_subtypes": cls,
            },
        }
        attrs[f"{sub}_restates_{sub}"] = {
            "description": f"A {term.name} repeats an item of the previous version with another value.",
            "annotations": {
                "edge_archetype": "restates",
                "cardinality": "at_most_one_target",
                "src_subtypes": cls,
                "dst_subtypes": cls,
            },
        }
    return {
        "description": f"The edges the {pack.name} pack's terms declare.",
        "annotations": {"okg_edge_narrowings": "true"},
        "attributes": attrs,
    }


def generate_modules(packs: Sequence[Pack], out_dir: Path) -> list[Path]:
    """Generate AKMON ontology modules (`module.yaml` + `schema.yaml`) for `packs`."""
    written: list[Path] = []
    for pack in packs:
        mod_dir = Path(out_dir) / pack.name
        mod_dir.mkdir(parents=True, exist_ok=True)

        module_doc = {
            "name": pack.name,
            "version": "1.1.0",
            "description": f"Item types of Concord pack {pack.name} version {pack.version}, generated.",
            "provides": {"subtypes_file": "schema.yaml"},
        }
        mod_path = mod_dir / "module.yaml"
        mod_path.write_text(yaml.safe_dump(module_doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        written.append(mod_path)

        classes: dict[str, Any] = {}
        for term in pack.terms:
            cls = _pascal(pack.subtype(term.name))
            tattrs: dict[str, Any] = {}
            first_req_string: str | None = None
            first_string: str | None = None
            for attr in term.attributes:
                entry: dict[str, Any] = {}
                if attr.description:
                    entry["description"] = attr.description
                if attr.required:
                    entry["required"] = True
                if attr.type != "string":
                    entry["range"] = attr.type
                else:
                    if first_string is None:
                        first_string = attr.name
                    if attr.required and first_req_string is None:
                        first_req_string = attr.name
                tattrs[attr.name] = entry
            for bname, bdef in _BASE_ATTRS:
                tattrs[bname] = dict(bdef)
            title_field = first_req_string or first_string or (term.attributes[0].name if term.attributes else "entity")
            classes[cls] = {
                "description": term.definition,
                "attributes": tattrs,
                "annotations": {
                    "archetype": "artifact",
                    "transient": "false",
                    "okg_title_from": title_field,
                    "okg_searchable_text_fields": title_field,
                },
            }
        classes["EdgeNarrowings"] = _edge_narrowings_for(pack)

        schema_doc = {
            "id": f"https://palimpzest.mit.edu/okg/packs/{pack.name}",
            "name": pack.name,
            "title": pack.title,
            "description": f"Generated by provenance_packs from pack {pack.name} version {pack.version}. Do not edit; edit the pack.",
            "prefixes": {"linkml": "https://w3id.org/linkml/"},
            "default_range": "string",
            "imports": ["linkml:types"],
            "classes": classes,
        }
        schema_path = mod_dir / "schema.yaml"
        schema_path.write_text(yaml.safe_dump(schema_doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        written.append(schema_path)
    return written
