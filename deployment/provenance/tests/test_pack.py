"""The pack compiles, its checks need no model, and its generated module is current."""
from pathlib import Path

import yaml

from tests import _paths

from okg.substrate.concord.packs import generate_modules, parse_pack  # noqa: E402
from okg.substrate.concord.packs.compile import ConcordGeneralCompiler, validate_checks  # noqa: E402

ROOT = _paths.ROOT



def pack():
    return parse_pack(yaml.safe_load((ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))


def options():
    return yaml.safe_load((ROOT / "deployment.yaml").read_text(encoding="utf-8"))["concord"]["options"]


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
