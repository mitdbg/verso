"""Is a card read for this number? A count of coverage: it can pass or say nothing, and never
fail. No card read is not a finding, because some Munich cards cannot be read for a number. A
range card covers a whole number only: it says nothing about a sub-number such as 909/4."""
from .values import own_cards


def card_found(*, subject, groups, settings):
    del settings
    own = own_cards(subject, groups["cards"])
    if own:
        return {"outputs": {"card": "found", "detail": None}, "depends_on": [c["id"] for c in own]}
    if "/" in str(subject.get("a_number_verbatim") or ""):
        return None
    ranged = [c for c in groups["cards"] if c.get("a_match_kind") == "range"]
    if ranged:
        return {"outputs": {"card": "in_a_range", "detail": None}, "depends_on": [c["id"] for c in ranged]}
    return None
