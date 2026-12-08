"""Does the museum date its dealer inside the ledger entry's years? A date such as "by 1920" or
"before 1920" only bounds the step from above, and "after 1920" only from below, so each counts
as outside only when it cannot reach the entry."""

UPPER_BOUND = ("by", "before")


def ledger_dates(*, subject, groups, settings):
    slack = int(settings["slack_years"])
    entered, sold = subject.get("a_entry_year"), subject.get("a_sale_year")
    if entered is None and sold is None:
        return None
    # With no entry year the ledger says only when it left the stock.
    low = entered - slack if entered is not None else None
    high = (sold if sold is not None else entered) + slack
    steps = [e for e in groups["events"] if e.get("a_names_dealer")
             and (e.get("a_start_year") is not None or e.get("a_end_year") is not None)]
    if not steps:
        return None
    outside = []
    for step in steps:
        start = step.get("a_start_year") if step.get("a_start_year") is not None else step["a_end_year"]
        end = step.get("a_end_year") if step.get("a_end_year") is not None else step["a_start_year"]
        qualifier = step.get("a_date_qualifier")
        if qualifier in UPPER_BOUND:
            fits = low is None or end >= low
        elif qualifier == "after":
            fits = start <= high
        else:
            fits = start <= high and (low is None or end >= low)
        if fits:
            return {"outputs": {"dates": "inside", "detail": None}, "depends_on": [step["id"]]}
        outside.append((step, start, end))
    told = "; ".join(f"{a}-{b}" for _, a, b in outside)
    return {"outputs": {"dates": "outside", "detail": f"ledger {entered}-{sold}; museum {told}"},
            "depends_on": [s["id"] for s, _, _ in outside]}
