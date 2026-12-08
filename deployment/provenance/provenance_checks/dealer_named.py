"""Does an ownership record name a dealer or agent on the 1945-46 US Art Looting Investigation
Unit list?

The reader has already found the mentions, each with its sentence. A mention on a surname alone
is weak and decides nothing. Being named is a lead for a researcher, not evidence of wrongdoing or
looting, and the list also holds people and firms who were themselves persecuted, for whom the
detail points to the report's entry. Not being named does not clear a record. With no ownership text nothing can be said."""

_ORDER = {"1933-1945": 0, "unknown": 1, "after 1945": 2, "before 1933": 3}


def dealer_named(*, subject, groups, settings):
    del settings
    if not subject.get("a_has_text"):
        return None
    strong = [m for m in groups["mentions"] if m.get("a_basis") != "surname_only"]
    if not strong:
        weak = len(groups["mentions"])
        return {"outputs": {"dealer": "not_named", "detail": f"{weak} on a surname alone" if weak else None},
                "depends_on": []}
    strong.sort(key=lambda m: (_ORDER.get(m.get("a_period"), 1), m.get("a_name_id") or "", m["id"]))
    told = "; ".join(sorted({f"{m.get('a_matched_text')} ({m.get('a_period')}"
                             f"{", see what the report's entry records" if m.get('a_persecuted') else ''})" for m in strong}))
    return {"outputs": {"dealer": "named", "detail": told[:500]}, "depends_on": [m["id"] for m in strong]}
