"""Does the artist's surname appear in any of the item's own cards' text? The text is a machine
reading with errors, so a word counts when it is close enough. A card whose text is short says
nothing, and neither does a name that is not a person's: anonymous, or a Master of somewhere."""
from difflib import SequenceMatcher

from .values import names, own_cards, words

#: A card front with less text than this was not read.
MIN_TEXT = 200
#: Words of a name that are not a surname.
PARTICLES = {"van", "von", "der", "den", "de", "la", "le", "du", "di", "da", "del", "ter", "ten",
             "the", "younger", "elder", "of", "workshop", "school", "jungere", "altere"}
#: A name holding one of these names nobody in particular.
NO_PERSON = {"anonymous", "anonym", "anonimo", "anoniem", "unknown", "unbekannt", "master", "meister"}


def _surname(name: str) -> str:
    parts = words(name.split(",")[0] if "," in name else name)
    if NO_PERSON & set(words(name)):
        return ""
    parts = [w for w in parts if w not in PARTICLES]
    if not parts:
        return ""
    return parts[0] if "," in name else parts[-1]


def _seen(surname: str, text_words: set[str], min_ratio: float) -> bool:
    return any(abs(len(w) - len(surname)) <= 2
               and SequenceMatcher(None, surname, w).ratio() >= min_ratio for w in text_words)


def artist_seen(*, subject, groups, settings):
    min_ratio = float(settings["min_ratio"])
    surnames = sorted({s for n in names(subject.get("a_creator_name")) if len(s := _surname(n)) >= 4})
    cards = [c for c in own_cards(subject, groups["cards"]) if len(c.get("a_card_text") or "") >= MIN_TEXT]
    if not surnames or not cards:
        return None
    for card in cards:
        text_words = set(words(card["a_card_text"]))
        if any(_seen(s, text_words, min_ratio) for s in surnames):
            return {"outputs": {"artist": "seen", "detail": None}, "depends_on": [card["id"]]}
    return {"outputs": {"artist": "absent", "detail": "looked for: " + ", ".join(surnames)},
            "depends_on": [c["id"] for c in cards]}
