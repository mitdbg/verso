"""Does any of the item's own cards fit any size the item states? Sides are compared in either
order, because the cards do not say which side they give first."""
import json

from .values import number, numbers, own_cards


def _fits(a, b, tolerance_cm, tolerance_share):
    allowed = max(tolerance_cm, tolerance_share * max(a, b))
    return abs(a - b) <= allowed


def _both_sides_stated(subject) -> bool:
    stated = json.loads(subject.get("a_sizes_verbatim") or "{}")
    return bool(stated.get("height")) and bool(stated.get("width"))


def size_fit(*, subject, groups, settings):
    tolerance_cm = float(settings["tolerance_cm"])
    tolerance_share = float(settings["tolerance_share"])
    items = [sorted((h, w)) for h in numbers(subject.get("a_heights_cm"))
             for w in numbers(subject.get("a_widths_cm"))]
    if not items:
        if _both_sides_stated(subject):  # stated, and refused by unit or as too small
            return {"outputs": {"size_fit": "refused", "detail": None}, "depends_on": []}
        return None
    cards = []
    for card in own_cards(subject, groups["cards"]):
        sides = sorted(filter(None, (number(card.get("a_height_cm")), number(card.get("a_width_cm")))))
        if len(sides) == 2:
            cards.append((card, sides))
    if not cards:
        return None
    fit = [c for c, s in cards if any(all(_fits(x, y, tolerance_cm, tolerance_share) for x, y in zip(item, s))
                                      for item in items)]
    if fit:
        return {"outputs": {"size_fit": "fits", "detail": None}, "depends_on": [c["id"] for c in fit]}
    stated = "; ".join(f"{i[0]:g} x {i[1]:g}" for i in items)
    seen = "; ".join(f"{s[0]:g} x {s[1]:g}" for _, s in cards)
    return {"outputs": {"size_fit": "differs", "detail": f"item {stated} cm; cards {seen}"},
            "depends_on": [c["id"] for c, _ in cards]}
