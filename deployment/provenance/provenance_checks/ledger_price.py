"""Does a dollar price in the museum's dealer steps fit a dollar price in the ledger?"""
import re

from .values import number

_DOLLARS = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")


def _dollars(text):
    return [float(m.replace(",", "")) for m in _DOLLARS.findall(text or "")]


def ledger_price(*, subject, groups, settings):
    max_ratio = float(settings["max_ratio"])
    sides = ((subject.get("a_price_amount"), subject.get("a_price_currency")),
             (subject.get("a_purchase_amount"), subject.get("a_purchase_currency")))
    ledger = [number(amount) for amount, currency in sides if str(currency or "").casefold() == "dollars"]
    ledger = [p for p in ledger if p]
    steps = [(e, _dollars(e.get("a_text_verbatim"))) for e in groups["events"] if e.get("a_names_dealer")]
    steps = [(e, p) for e, p in steps if p]
    if not ledger or not steps:
        return None
    for event, prices in steps:
        for price in prices:
            if any(max(price, p) / min(price, p) <= max_ratio for p in ledger):
                return {"outputs": {"price": "fits", "detail": None}, "depends_on": [event["id"]]}
    told = ", ".join(f"{p:g}" for _, ps in steps for p in ps)
    return {"outputs": {"price": "differs",
                        "detail": f"museum {told}; ledger " + ", ".join(f"{p:g}" for p in ledger)},
            "depends_on": [e["id"] for e, _ in steps]}
