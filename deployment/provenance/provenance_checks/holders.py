"""Do two named owners hold a painting at once, by a clear span of years? Only firm spans
count: both ends stated, not marked uncertain, and not a date such as "by 1920"."""
from .values import words

FIRM = ("exact", "text", "range", "span", "between", None)


def _span(event):
    a, b = event.get("a_start_year"), event.get("a_end_year")
    if a is None or b is None or a >= b or event.get("a_uncertain"):
        return None
    if event.get("a_party_role") != "owner" or not event.get("a_party_name"):
        return None
    if event.get("a_date_qualifier") not in FIRM:
        return None
    return a, b


def _same_party(a, b):
    """Two names that share a word may be one family or one firm."""
    skip = {"de", "van", "von", "the", "and", "of", "la", "le", "der", "den", "mr", "mrs", "sir"}
    return bool((set(words(a)) - skip) & (set(words(b)) - skip))


def holders(*, subject, groups, settings):
    del subject
    min_years = int(settings["min_years"])
    spans = [(e, s) for e in groups["events"] if (s := _span(e))]
    spans.sort(key=lambda p: (p[0].get("a_sequence") or 0, p[0]["id"]))
    for i, (first, (a1, b1)) in enumerate(spans):
        for second, (a2, b2) in spans[i + 1:]:
            if min(b1, b2) - max(a1, a2) >= min_years \
                    and not _same_party(first["a_party_name"], second["a_party_name"]):
                return {"outputs": {"holders": "overlap",
                                    "detail": f"{first['a_party_name']} {a1}-{b1}; "
                                              f"{second['a_party_name']} {a2}-{b2}"},
                        "depends_on": [first["id"], second["id"]]}
    return {"outputs": {"holders": "clear", "detail": None}, "depends_on": []}
