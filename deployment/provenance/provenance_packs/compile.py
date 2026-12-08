"""Deterministic check plugin definitions, pack validation, and local evaluation."""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from . import Check, ExtractedItem, Pack

__all__ = [
    "CheckPlugin",
    "ConcordGeneralCompiler",
    "evaluate_check",
    "run_pack_checks",
    "validate_checks",
]

VALID_OUTCOMES = frozenset({"pass", "finding", "cannot_tell"})


@dataclass(frozen=True)
class CheckPlugin:
    """Descriptor for one deterministic check plugin."""

    name: str
    version: str
    kind: str
    fn: Callable[..., dict[str, Any] | None]
    outputs: Mapping[str, Sequence[str]]
    settings: Sequence[str] = ()
    no_result: str | None = None


def _load_plugins(ref: Any) -> dict[str, CheckPlugin]:
    if ref is None:
        return {}
    if isinstance(ref, Mapping):
        return dict(ref)
    if isinstance(ref, str) and ":" in ref:
        mod_name, attr = ref.split(":", 1)
        mod = importlib.import_module(mod_name)
        loaded = getattr(mod, attr)
        if not isinstance(loaded, Mapping):
            raise ValueError(f"check_plugins {ref!r} did not resolve to a mapping")
        return dict(loaded)
    raise ValueError(f"unsupported check_plugins reference: {ref!r}")


class ConcordGeneralCompiler:
    """Validates and executes deterministic pack checks against their declared plugins."""

    def __init__(self, *, options: Mapping[str, Any] | None = None) -> None:
        self.options = dict(options or {})
        self.plugins: dict[str, CheckPlugin] = _load_plugins(self.options.get("check_plugins"))

    def validate_check(self, pack: Pack, check: Check) -> None:
        rule_keys = {r.key for r in pack.rules}
        if check.tests and check.tests not in rule_keys:
            raise ValueError(f"check {check.key!r}: unknown rule {check.tests!r}")
        subject_term = pack.term_by_name(check.subject)
        subject_attrs = {a.name for a in subject_term.attributes}
        spec = check.spec

        # Validate subject filter, if any
        subj_where = (spec.get("subject") or {}).get("where") or {}
        for attr_name in subj_where:
            if attr_name not in subject_attrs:
                raise ValueError(f"check {check.key!r}: subject.where names unknown attr {attr_name!r}")

        # Validate slice attributes and groups
        sl = spec.get("slice") or {}
        for attr_name in sl.get("attrs") or ():
            if attr_name not in subject_attrs:
                raise ValueError(f"check {check.key!r}: slice.attrs names unknown attr {attr_name!r} on {check.subject!r}")
        for grp in sl.get("groups") or ():
            grp_term = pack.term_by_name(str(grp["term"]))
            grp_attrs = {a.name for a in grp_term.attributes}
            for attr_name in grp.get("attrs") or ():
                if attr_name not in grp_attrs:
                    raise ValueError(f"check {check.key!r}: group {grp['name']!r} names unknown attr {attr_name!r} on {grp_term.name!r}")

        # Validate plugin declaration (when present)
        plugin_decl = spec.get("plugin")
        plugin: CheckPlugin | None = None
        if plugin_decl:
            pname = str(plugin_decl["name"])
            if pname not in self.plugins:
                raise ValueError(f"check {check.key!r}: unknown plugin {pname!r}")
            plugin = self.plugins[pname]
            pver = str(plugin_decl.get("version", ""))
            if pver and pver != plugin.version:
                raise ValueError(
                    f"check {check.key!r}: plugin {pname!r} version {pver!r} != registered {plugin.version!r}"
                )
            given_settings = set((plugin_decl.get("settings") or {}).keys())
            expected_settings = set(plugin.settings)
            if given_settings != expected_settings:
                raise ValueError(
                    f"check {check.key!r}: plugin {pname!r} settings {sorted(given_settings)} != expected {sorted(expected_settings)}"
                )

        # Validate decide clauses
        decide = spec.get("decide") or []
        if not decide:
            raise ValueError(f"check {check.key!r}: missing decide clauses")
        for clause in decide:
            outcome = str(clause.get("outcome", ""))
            if outcome not in VALID_OUTCOMES:
                raise ValueError(f"check {check.key!r}: invalid outcome {outcome!r}")
            when = clause.get("when") or {}
            equals = when.get("equals") or {}
            for lhs, rhs in equals.items():
                if lhs.startswith("plugin."):
                    if plugin is None:
                        raise ValueError(f"check {check.key!r}: decide references {lhs!r} without a plugin")
                    out_name = lhs.split(".", 1)[1]
                    if out_name not in plugin.outputs:
                        raise ValueError(f"check {check.key!r}: plugin {plugin.name!r} has no output {out_name!r}")
                    allowed = plugin.outputs[out_name]
                    if allowed and rhs not in allowed:
                        raise ValueError(
                            f"check {check.key!r}: output {out_name!r} value {rhs!r} not in {tuple(allowed)}"
                        )


def validate_checks(pack: Pack, compiler: ConcordGeneralCompiler, store: Any = None) -> None:
    """Validate every approved check in `pack` using `compiler`."""
    del store
    for check in pack.checks:
        if check.status == "approved":
            compiler.validate_check(pack, check)


def _item_row(item: ExtractedItem, item_id: str, attrs: Sequence[str]) -> dict[str, Any]:
    return {"id": item_id, **{f"a_{a}": item.values.get(a) for a in attrs}}


def evaluate_check(
    check: Check,
    subject: ExtractedItem,
    subject_id: str,
    groups_by_term: Mapping[str, Sequence[tuple[str, ExtractedItem]]],
    plugins: Mapping[str, CheckPlugin],
) -> dict[str, Any]:
    """Run one deterministic plugin check against a single subject item."""
    spec = check.spec
    plugin_decl = spec.get("plugin")
    if not plugin_decl:
        raise ValueError(f"check {check.key!r} has no deterministic plugin")
    plugin = plugins[str(plugin_decl["name"])]
    sl = spec.get("slice") or {}
    subj_row = _item_row(subject, subject_id, sl.get("attrs") or ())
    groups: dict[str, list[dict[str, Any]]] = {}
    for grp in sl.get("groups") or ():
        gname = str(grp["name"])
        gterm = str(grp["term"])
        gattrs = grp.get("attrs") or ()
        groups[gname] = [_item_row(it, iid, gattrs) for iid, it in groups_by_term.get(gterm, ())]

    settings = {str(k): str(v) for k, v in (plugin_decl.get("settings") or {}).items()}
    result = plugin.fn(subject=subj_row, groups=groups, settings=settings)
    outputs = (result or {}).get("outputs") or {}
    depends_on = list((result or {}).get("depends_on") or [])

    for clause in spec.get("decide") or ():
        if clause.get("otherwise"):
            return {
                "check": check.key,
                "subject": subject_id,
                "entity": subject.entity,
                "outcome": clause["outcome"],
                "reason": clause.get("reason", ""),
                "detail": outputs.get("detail"),
                "outputs": outputs,
                "depends_on": depends_on,
            }
        equals = (clause.get("when") or {}).get("equals") or {}
        if equals and all(
            lhs.startswith("plugin.") and outputs.get(lhs.split(".", 1)[1]) == rhs
            for lhs, rhs in equals.items()
        ):
            return {
                "check": check.key,
                "subject": subject_id,
                "entity": subject.entity,
                "outcome": clause["outcome"],
                "reason": clause.get("reason", ""),
                "detail": outputs.get("detail"),
                "outputs": outputs,
                "depends_on": depends_on,
            }
    return {
        "check": check.key,
        "subject": subject_id,
        "entity": subject.entity,
        "outcome": "cannot_tell",
        "reason": plugin.no_result or "no result",
        "detail": outputs.get("detail"),
        "outputs": outputs,
        "depends_on": depends_on,
    }


def run_pack_checks(
    pack: Pack,
    items: Sequence[tuple[str, ExtractedItem]],
    *,
    options: Mapping[str, Any],
    include_draft: bool = False,
) -> list[dict[str, Any]]:
    """Evaluate all approved deterministic checks in `pack` over `(item_id, item)` pairs."""
    compiler = ConcordGeneralCompiler(options=options)
    validate_checks(pack, compiler, None)

    by_entity_term: dict[tuple[str, str], list[tuple[str, ExtractedItem]]] = {}
    for iid, item in items:
        by_entity_term.setdefault((item.entity, item.term), []).append((iid, item))

    findings: list[dict[str, Any]] = []
    for check in pack.checks:
        if check.status != "approved" and not include_draft:
            continue
        if not check.spec.get("plugin"):
            continue
        subj_where = (check.spec.get("subject") or {}).get("where") or {}
        for (entity, term), bucket in by_entity_term.items():
            if term != check.subject:
                continue
            entity_groups: dict[str, list[tuple[str, ExtractedItem]]] = {}
            for grp in (check.spec.get("slice") or {}).get("groups") or ():
                gterm = str(grp["term"])
                entity_groups[gterm] = by_entity_term.get((entity, gterm), [])
            for iid, subj in bucket:
                if any(subj.values.get(k) != v for k, v in subj_where.items()):
                    continue
                findings.append(evaluate_check(check, subj, iid, entity_groups, compiler.plugins))
    return findings
