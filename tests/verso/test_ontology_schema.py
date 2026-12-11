"""Schema & hygiene tests for Verso's expanded LinkML provenance ontology."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_YAML = ROOT / "deployment" / "provenance" / "schemas" / "verso_kb.yaml"
LINKS_YAML = ROOT / "deployment" / "provenance" / "schemas" / "bridges" / "verso_kb_links.yaml"


def test_verso_kb_ontology_defines_all_canonical_domain_subtypes() -> None:
    schema = yaml.safe_load(SCHEMA_YAML.read_text(encoding="utf-8"))
    classes = schema["classes"]
    expected = {
        "Person",
        "Organization",
        "Collection",
        "SaleEvent",
        "ArchivalUnit",
        "ProvenanceWork",
        "ProvenanceRecord",
        "ProvenancePlace",
        "ProvenanceStop",
        "EventClaim",
        "AuthorityEntity",
        "LegalFramework",
        "LegalPassage",
        "ConcordFinding",
        "ProvenanceActor",
    }
    assert expected.issubset(classes.keys())
    assert classes["Person"]["annotations"]["archetype"] == "agent"
    assert classes["Organization"]["annotations"]["archetype"] == "agent"
    assert classes["Collection"]["annotations"]["archetype"] == "resource"
    assert classes["SaleEvent"]["annotations"]["archetype"] == "event"
    assert classes["ArchivalUnit"]["annotations"]["archetype"] == "artifact"

    # Tier-0 epistemic guard: Person & Organization never define flat accusation attributes
    for cname in ("Person", "Organization", "ProvenanceActor"):
        attr_names = set((classes[cname].get("attributes") or {}).keys())
        for forbidden in ("is_perpetrator", "is_looter", "is_victim", "accusation", "guilt"):
            assert forbidden not in attr_names


def test_verso_kb_links_authorizes_structural_agent_authority_and_cross_record_edges() -> None:
    links = yaml.safe_load(LINKS_YAML.read_text(encoding="utf-8"))
    edge_cls = links["classes"]["EdgeNarrowings"]
    rel_kinds = edge_cls["annotations"]["okg_relation_kind"]
    attrs = edge_cls["attributes"]

    required_edges = {
        "lot_in_sale",
        "record_in_unit",
        "part_of_unit",
        "part_of_place",
        "in_collection",
        "attributed_to",
        "held_by",
        "conducted_by",
        "owned_by",
        "affiliated_with",
        "associated_with",
        "located_at",
        "occurred_at",
        "claim_in_sale",
        "actor_participates_in",
        "linked_to_authority",
        "classified_as",
        "cites_framework",
        "applies_to_place",
        "same_goupil_object",
        "same_lostart_id",
        "same_jdp_number",
        "same_accession_number",
    }
    assert required_edges.issubset(rel_kinds.keys())

    # Every declared edge narrowing references valid classes from verso_kb.yaml
    valid_classes = set(yaml.safe_load(SCHEMA_YAML.read_text(encoding="utf-8"))["classes"].keys())
    for edge_name, spec in attrs.items():
        ann = spec["annotations"]
        assert ann["edge_archetype"] in rel_kinds, f"{edge_name} missing from okg_relation_kind"
        for side in ("src_subtypes", "dst_subtypes"):
            target = ann[side]
            assert target in valid_classes, f"{edge_name}.{side}={target!r} not in verso_kb.yaml"
