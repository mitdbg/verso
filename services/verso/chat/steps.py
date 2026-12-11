"""Terse, factual labels for the agent's graph tool calls ("Listed property cards where entity is munich:10030")."""
from __future__ import annotations

from typing import Any

SUBTYPE_NAMES = {
    "source_dataset": "sources",
    "wprov_property_card": "property cards",
    "wprov_stated_number": "stated numbers",
    "wprov_french_notice": "French notices",
    "wprov_notice_number": "notice numbers",
    "wprov_mnr_statement": "MNR statements",
    "wprov_museum_painting": "museum records",
    "wprov_ownership_event": "ownership steps",
    "wprov_ownership_record": "ownership texts",
    "wprov_ledger_entry": "ledger entries",
    "wprov_dealer_mention": "names in ownership texts",
    "wprov_loss_entry": "loss entries",
    "wprov_loss_match_record": "loss checks",
    "wprov_loss_candidate": "loss candidates",
    "wprov_portal_record": "Dutch portal records",
    "wprov_portal_step": "Dutch portal steps",
    "wprov_photo_link": "photo links",
    "document_version": "documents",
    "document_value": "document fields",
}


def _short(value: Any, n: int = 60) -> str:
    text = str(value).strip().replace("\n", " ")
    return text if len(text) <= n else text[: n - 1] + "…"


def _subtype(args: dict[str, Any]) -> str | None:
    inp = args.get("input")
    sub = inp.get("subtype") if isinstance(inp, dict) else None
    sub = sub or args.get("subtype") or args.get("target_subtype")
    where = args.get("where")
    if not sub and isinstance(where, dict):
        for clause in [where, *(where.get("clauses") or [])]:
            if isinstance(clause, dict) and clause.get("field") in ("type", "subtype") and isinstance(clause.get("value"), str):
                sub = clause["value"]
    if not sub and isinstance(where, dict):
        # The graph server also takes a condition as {"type": "<type>", "attrs.<key>": value}.
        if isinstance(where.get("type"), str):
            sub = where["type"]
        elif isinstance(where.get("subtype"), str):
            sub = where["subtype"]
    return SUBTYPE_NAMES.get(sub, sub) if sub else None


def _condition(args: dict[str, Any]) -> str:
    """The first test of a condition on a field, in words: 'listed name has "Haberstock"', 'entity is munich:10030'."""
    where = args.get("where")
    # A condition written as one clause ({"field", "op", "value"}) or a list of them has no field names for keys.
    if not isinstance(where, dict) or {"field", "op", "clauses", "value"} & set(where):
        return ""
    for key, value in where.items():
        if key in ("type", "subtype", "clauses") or not isinstance(key, str):
            continue
        name = key.removeprefix("attrs.").replace("_verbatim", "").replace("_", " ")
        if isinstance(value, dict):
            said = _short(value.get("value"), 40)
            return f'{name} has "{said}"' if value.get("op") in ("like", "contains", "matches") else f"{name} {value.get('op', 'is')} {said}"
        return f"{name} is {_short(value, 40)}"
    return ""


def _node(args: dict[str, Any]) -> str | None:
    inp = args.get("input")
    if isinstance(inp, str):
        return inp
    if isinstance(inp, dict):
        return inp.get("node_id") or inp.get("id")
    target = args.get("target")
    if isinstance(target, dict):
        return target.get("node_id")
    return None


def label(tool: str, args: dict[str, Any]) -> str:
    sub = _subtype(args)
    if tool == "search":
        what = sub or "records"
        if args.get("query"):
            return f"Searched {what}: {_short(args['query'])}"
        return f"Looked up {what} by attribute"
    if tool == "inspect":
        target = args.get("target") if isinstance(args.get("target"), dict) else {}
        kind = target.get("kind")
        node = _node(args)
        if args.get("next"):
            return "Read the next page"
        if kind == "text" and node:
            return f"Read text of {node}"
        if node:
            return f"Read {node}"
        return {"graph": "Read the graph overview", "session_start": "Checked the session",
                "coverage": "Checked source coverage", "schema": "Read the schema"}.get(kind, f"Inspected {kind or 'graph'}")
    if tool == "expand":
        node = _node(args)
        edge = args.get("edge_type") or ("/".join(args["path"]) if isinstance(args.get("path"), list) else None)
        if args.get("next"):
            return "Read the next page of links"
        return f"Followed {edge or 'links'} from {node or 'a record'}"
    if tool == "filter":
        test = _condition(args)
        return f"Listed {sub or 'records'}" + (f" where {test}" if test else "")
    if tool == "aggregate":
        by = args.get("by")
        by_text = ", ".join(str(b).removeprefix("attrs.") for b in by) if isinstance(by, list) else None
        node = _node(args)
        what = sub or (node if node else "records")
        return f"Counted {what}" + (f" by {by_text}" if by_text else "")
    if tool == "map":
        return f"Listed {sub or 'records'}"
    if tool == "trace_work_gaps":
        wid = args.get("work_id") or args.get("record_id") or "work"
        return f"Traced provenance gaps & leads for {_short(wid, 45)}"
    if tool == "visual_leads_for_record":
        rid = args.get("record_id") or "record"
        return f"Checked multi-vector visual leads for {_short(rid, 45)}"
    return f"Called {tool}"
