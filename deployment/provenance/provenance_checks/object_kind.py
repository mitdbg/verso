"""Is any of the item's own cards the kind of object the item says it is? The catalogue's
classification has errors, so a card whose own text says painting or oil counts as a painting."""
import re

from .values import fold, own_cards

#: Spellings of painting in the catalogue's classifications.
PAINTING = ("painting", "paintings", "paint", "ptg", "ptgs", "paiting", "paintng", "gemalde")
_ON_THE_CARD = re.compile(r"\bpainting|\bptgs?\b|\bgemalde\b|\boil\b|\bol auf\b")
#: How much of the card's text holds the classification and material.
_HEAD = 700


def _is_painting(card) -> bool:
    if fold(card["a_object_kind"]).strip(" .") in PAINTING:
        return True
    return bool(_ON_THE_CARD.search(fold((card.get("a_card_text") or "")[:_HEAD])))


def object_kind(*, subject, groups, settings):
    del settings
    item = subject.get("a_object_type")
    cards = [c for c in own_cards(subject, groups["cards"]) if c.get("a_object_kind")]
    if item != "painting" or not cards:
        return None
    fits = [c for c in cards if _is_painting(c)]
    if fits:
        return {"outputs": {"kind_fit": "fits", "detail": None}, "depends_on": [c["id"] for c in fits]}
    seen = sorted({c["a_object_kind"] for c in cards})
    return {"outputs": {"kind_fit": "differs", "detail": "item: painting; cards: " + ", ".join(seen)},
            "depends_on": [c["id"] for c in cards]}
