"""The pack compiles, its checks need no model, and its generated module is current."""
from pathlib import Path

import yaml

from tests import _paths

from provenance_packs import generate_modules, parse_pack  # noqa: E402
from provenance_packs.compile import ConcordGeneralCompiler, validate_checks  # noqa: E402

ROOT = _paths.ROOT



def pack():
    return parse_pack(yaml.safe_load((ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))


def options():
    raw = yaml.safe_load((ROOT / "deployment.yaml").read_text(encoding="utf-8"))
    return raw["concord"]["options"] if "concord" in raw else raw["modules_config"]["wartime_provenance"]["options"]


def test_approved_checks_compile():
    validate_checks(pack(), ConcordGeneralCompiler(options=options()), None)


def test_no_approved_check_asks_a_model():
    checks = pack().checks
    assert sum(c.status == "approved" for c in checks) == 9
    for check in checks:
        if check.status == "approved":
            assert not check.spec.get("questions"), check.key
    assert [c.key for c in checks if c.spec.get("questions")] == ["same-work-by-reading"]


def test_generated_module_is_current(tmp_path: Path):
    generate_modules([pack()], tmp_path)
    for path in sorted((tmp_path / "wartime_provenance").rglob("*")):
        if path.is_file():
            kept = ROOT / "pack_modules" / path.relative_to(tmp_path)
            assert kept.read_text(encoding="utf-8") == path.read_text(encoding="utf-8"), path.name


def test_every_attribute_a_plugin_reads_is_in_its_slice():
    """A plugin that reads an attribute its slice leaves out gets None and goes quietly wrong."""
    import importlib
    import re

    package = ROOT / "provenance_checks"
    shared = set(re.findall(r'"a_(\w+)"', (package / "values.py").read_text(encoding="utf-8")))
    for check in pack().checks:
        spec = check.spec
        if not spec.get("plugin"):
            continue
        name = spec["plugin"]["name"]
        code = (package / f"{name}.py").read_text(encoding="utf-8")
        wanted = set(re.findall(r'"a_(\w+)"', code))
        if "own_cards" in code:
            wanted |= shared
        given = set(spec["slice"].get("attrs", []))
        for group in spec["slice"].get("groups", []):
            given |= set(group.get("attrs", []))
        assert importlib.import_module(f"provenance_checks.{name}")
        assert wanted <= given, (check.key, sorted(wanted - given))


def test_run_pack_checks_evaluates_deterministic_plugins_end_to_end():
    from okg.substrate.library.sources.document_versions import DocumentValue, DocumentVersion
    from provenance_packs import ItemFacts, extract
    from provenance_packs.compile import run_pack_checks

    p = pack()
    versions = [
        DocumentVersion(
            entity="munich:100", family="wikidata:Q1:100", version="v1",
            issued_at="2026-01-01T00:00:00Z", doc_kind="stated_number", title="Q1",
            values=(DocumentValue(key="item", name="stated_number", payload={
                "qid": "Q1", "number_verbatim": "100", "object_type": "painting",
                "title": "Portrait", "creator_name": '["Rembrandt"]',
                "heights_cm": '["60"]', "widths_cm": '["80"]',
            }),),
        ),
        DocumentVersion(
            entity="munich:100", family="card:5", version="v1",
            issued_at="2026-01-01T00:00:00Z", doc_kind="property_card", title="Card 5",
            values=(DocumentValue(key="item", name="property_card", payload={
                "naid": "5", "series": "Munich accession cards", "match_kind": "exact",
                "object_kind": "sculpture", "height_cm": "150", "width_cm": "120",
                "card_text": "Author: Rembrandt " + "x" * 200,
            }),),
        ),
    ]
    found = extract(p, versions, {})
    helper = ItemFacts("provenance", p, found.items, found.versions)
    results = run_pack_checks(p, [(helper.item_id(i), i) for i in found.items], options=options())
    by_check = {r["check"]: r["outcome"] for r in results}
    assert by_check == {
        "number-has-card": "pass",
        "number-object-kind": "finding",
        "number-size": "finding",
        "number-artist": "pass",
    }
