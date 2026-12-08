"""Readers for Munich collecting-point property cards (NARA M1946).

Three readers, each giving, per card side, the field's ORIGINAL text as read
and a confidence:

``tesseract-layout-1``
    Free local OCR (Tesseract) with word positions. The printed form is the
    same on every Munich card, so each field is a fixed box on a template;
    the template is moved onto the scan by matching the form's printed
    labels ("Classification", "Author:", ...). Words whose centre falls in a
    field's box make up its text; printed label words are dropped.
    Confidence is Tesseract's mean word confidence over those words (0..1).

``nara-extracted-text``
    NARA's own machine-read text of each image (``extractedText`` in the
    catalogue record). It has no field structure, so it is measured only as
    "does the text contain the value"; it is not split into fields here.

``vision-llm-1``
    A vision-capable language model through OpenRouter, asked for the same
    fields as JSON. It runs only with a key already in the local environment
    (``OPENROUTER_API_KEY`` or the file named by ``OPENROUTER_KEY_FILE``).
    Before every call the ledger reserves the call's worst-case cost (from
    the model's published price, the image count and ``max_tokens``) and
    refuses if the 15 USD cap could be passed; afterwards it settles the
    reservation with the provider's cost. Timeouts and replies without a
    cost are recorded and keep their reservation.

Normalisation (dates, measurements, numbers) is not done here; see
``nara_ccp``.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import statistics
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

TESSERACT_RULE = "tesseract-layout-1"

Rect = tuple[int, int, int, int]

# Template coordinates are pixels on the reference scans (front: roll 174
# frame 1134, 2435 px wide; back: frame 1135, 2457 px wide).
FRONT_WIDTH = 2435
BACK_WIDTH = 2457

FRONT_ANCHORS: dict[str, tuple[int, int]] = {
    "classification": (74, 308), "author:": (70, 437), "measurements:": (70, 571),
    "weight:": (68, 716), "possessor:": (162, 774), "identifying": (68, 968),
    "bibliography:": (71, 1638), "subject:": (837, 374), "material:": (835, 564),
    "description": (832, 962), "presumed": (1617, 427), "claim": (1614, 1388),
    "movements:": (1617, 1698), "photo": (2044, 992), "arrival": (832, 763),
    "neg.": (1651, 1534), "file": (1618, 1615), "inv.": (1615, 655),
}
BACK_ANCHORS: dict[str, tuple[int, int]] = {
    "forwarded:": (93, 346), "history": (92, 402), "ownership:": (314, 406),
    "condition": (93, 961), "repair": (350, 963), "location:": (95, 1496),
    "house:": (95, 1559), "floor:": (96, 1622), "room:": (96, 1686), "exit": (1117, 263),
}

# Each field's box is relative to the top-left of its own printed label
# (in reference-scan pixels), because the Munich form exists in more than one
# printing: on the Linz-series cards the values sit below the labels and the
# rows are spaced differently than on the accession cards. When OCR misses a
# label, the label's position comes from the whole-card registration.
FieldBoxes = tuple[str, list[Rect]]
FRONT_FIELDS: dict[str, FieldBoxes] = {
    "classification": ("classification", [(-20, -45, 740, 112)]),
    "card_number": ("presumed", [(-30, -160, 830, -25)]),
    "author": ("author:", [(-20, -12, 740, 112)]),
    "measurements": ("measurements:", [(-20, -12, 740, 178)]),
    "subject": ("subject:", [(-30, -15, 760, 168)]),
    "material": ("material:", [(-30, -12, 760, 160)]),
    "presumed_owner": ("presumed", [(-30, -10, 830, 222)]),
    "inv_no": ("inv.", [(90, -18, 830, 38)]),
    "cat_no": ("inv.", [(90, 38, 830, 96)]),
    "depot_possessor": ("possessor:", [(-110, -15, 650, 120)]),
    "depot_cat": ("possessor:", [(-110, 120, 650, 175)]),
    "arrival_condition": ("arrival", [(-30, -10, 990, 160)]),
    "identifying_marks": ("identifying", [(-20, -10, 740, 650)]),
    "description": ("description", [(-30, -10, 990, 330), (-30, 330, 760, 660)]),
    "bibliography": ("bibliography:", [(-20, -12, 1520, 205)]),
    "claim_no": ("claim", [(-10, -15, 820, 55)]),
    "neg_no": ("neg.", [(-40, -15, 780, 55)]),
    "file_no": ("file", [(-10, -15, 820, 55)]),
    "movements": ("movements:", [(-10, -15, 820, 145)]),
}
BACK_FIELDS: dict[str, FieldBoxes] = {
    "copies_forwarded": ("exit", [(-1060, -80, -400, 120)]),
    "arrival_date": ("exit", [(-400, -80, -30, 120)]),
    "exit": ("exit", [(-30, -80, 1360, 120)]),
    "history_ownership": ("history", [(-10, 25, 2370, 555)]),
    "condition_repair": ("condition", [(-10, 25, 2370, 530), (420, 530, 2370, 800)]),
    "location": ("location:", [(-10, -30, 470, 260)]),
}


# Printed label words inside each field's box; dropped from the value.
# Words in TOP_BAND_ONLY are dropped only near the box's top edge, because
# they also occur in values ("View of London").
FIELD_LABELS: dict[str, set[str]] = {
    "classification": {"classification"},
    "card_number": {"mun.", "mun"},
    "author": {"author:", "author"},
    "measurements": {"measurements:", "l", "w", "h", "weight:", "weight", "weighe"},
    "subject": {"subject:"},
    "material": {"material:"},
    "presumed_owner": {"presumed", "owner:"},
    "inv_no": {"inv.", "iny.", "no."},
    "cat_no": {"cat.", "no."},
    "depot_possessor": {"depot", "possessor:", "cat."},
    "depot_cat": {"depot", "cat.", "cat"},
    "arrival_condition": {"arrival", "condition"},
    "identifying_marks": {"identifying", "marks:"},
    "description": {"description", "photo"},
    "bibliography": {"bibliography:"},
    "claim_no": {"claim", "no.", "other", "photos:", "yes,", "yes", "no"},
    "neg_no": {"neg.", "no."},
    "file_no": {"file", "no."},
    "movements": {"movements:"},
    "copies_forwarded": {"copies", "of", "cards", "caras", "forwarded:", "194"},
    "arrival_date": {"arrival", "date", "ival"},
    "exit": {"exit"},
    "history_ownership": {"history", "and", "ownership:"},
    "condition_repair": {"condition", "and", "repair", "record:"},
    "location": {"location:", "house:", "floor:", "room:"},
}
TOP_BAND_ONLY = {"and", "of", "no", "yes"}


def _key(text: str) -> str:
    """Label comparison key: lower case, letters and digits only ("Owner:" -> "owner")."""
    return re.sub(r"[^\w]", "", text.lower())
TOP_BAND_PX = 80


@dataclass
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float
    line: tuple[int, int, int]

    @property
    def cx(self) -> float:
        return self.left + self.width / 2

    @property
    def cy(self) -> float:
        return self.top + self.height / 2


def parse_tsv(tsv: str) -> list[Word]:
    words: list[Word] = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip()
        try:
            conf = float(row.get("conf") or -1)
        except ValueError:
            conf = -1
        if not text or conf < 0:
            continue
        words.append(Word(text, int(row["left"]), int(row["top"]), int(row["width"]), int(row["height"]),
                          conf, (int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))))
    return words


def run_tesseract(image: Path, *, psm: int = 3, binary: str = "tesseract") -> str:
    proc = subprocess.run([binary, str(image), "-", "--psm", str(psm), "-l", "eng", "tsv"],
                          capture_output=True, text=True, check=True)
    return proc.stdout


def image_width(tsv: str) -> int:
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") == "1":
            return int(row["width"])
    raise ValueError("TSV has no page row")


@dataclass
class Registration:
    """Template-to-scan mapping per axis: scan = scale * template + offset."""

    side: str
    sx: float
    dx: float
    sy: float
    dy: float
    anchors: int
    method: str


def _fit(pairs: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(pairs)
    mt = sum(t for t, _ in pairs) / n
    mo = sum(o for _, o in pairs) / n
    var = sum((t - mt) ** 2 for t, _ in pairs)
    s = sum((t - mt) * (o - mo) for t, o in pairs) / var
    return s, mo - s * mt


def _fit_axis(pairs: list[tuple[float, float]], fallback_scale: float) -> tuple[float, float, str]:
    """Least squares with one round of outlier removal; a narrow spread keeps the width scale."""
    ts = [t for t, _ in pairs]
    if max(ts) - min(ts) < 500:
        d = statistics.median(o - t * fallback_scale for t, o in pairs)
        return fallback_scale, d, "offset"
    s, d = _fit(pairs)
    kept = [(t, o) for t, o in pairs if abs(o - (s * t + d)) <= 40]
    if len(kept) >= 3 and len(kept) < len(pairs) and max(t for t, _ in kept) - min(t for t, _ in kept) >= 500:
        s, d = _fit(kept)
    if not 0.8 * fallback_scale <= s <= 1.2 * fallback_scale:
        d = statistics.median(o - t * fallback_scale for t, o in pairs)
        return fallback_scale, d, "offset"
    return s, d, "fit"


def register(words: list[Word], width: int) -> Registration | None:
    """Find which side the scan shows and where the template lies on it.

    The printed labels found by OCR are anchors. Scans differ in offset and
    in vertical scale (the card's photographed height varies), so each axis
    gets its own scale and offset by least squares.
    """
    best: Registration | None = None
    for side, anchors, ref_width in (("front", FRONT_ANCHORS, FRONT_WIDTH), ("back", BACK_ANCHORS, BACK_WIDTH)):
        scale = width / ref_width
        found: dict[str, Word] = {}
        for w in words:
            key = w.text.lower()
            if key in anchors and w.conf >= 50 and key not in found:
                found[key] = w
        if len(found) < 3:
            continue
        xs = [(anchors[k][0], w.left) for k, w in found.items()]
        ys = [(anchors[k][1], w.top) for k, w in found.items()]
        sx, dx, mx = _fit_axis(xs, scale)
        sy, dy, my = _fit_axis(ys, scale)
        reg = Registration(side, sx, dx, sy, dy, len(found), f"x:{mx} y:{my}")
        if best is None or reg.anchors > best.anchors:
            best = reg
    return best


def _is_noise(w: Word, key: str) -> bool:
    """Speckle, ruled lines and card edges read as text."""
    if w.conf < 20:
        return True
    if not re.search(r"\w", w.text):
        # "/" and "+" can belong to a number ("4345 / Aussee"); other lone marks cannot
        return not (w.text in {"/", "&", "+", "(?)", "?"} and w.conf >= 60)
    if len(key) <= 2 and not key.isdigit() and w.conf < 70:
        return True
    return False


# --------------------------------------------------------------------------
# Fusion with NARA's own image text

FUSION_RULE = "tesseract-nara-fusion-1"


def fuse_with_nara_text(fields: dict[str, dict[str, Any]], nara_text: str | None,
                        *, min_ratio: float = 0.6) -> dict[str, dict[str, Any]]:
    """Replace each OCR line by the most similar line of NARA's text for the same side.

    NARA's text (``extractedText``) reads the typing better but has no field
    structure; the layout reader knows where a field is but reads worse. A
    line is replaced only when the two agree closely enough (difflib ratio
    >= ``min_ratio``); otherwise the OCR line stays. The result keeps both:
    ``original`` is the fused text, ``ocr_original`` the layout reader's.
    """
    import difflib

    nara_lines = [ln.strip() for ln in (nara_text or "").splitlines() if re.search(r"\w", ln)]
    out: dict[str, dict[str, Any]] = {}
    for name, f in fields.items():
        text = f.get("original")
        if not text or not nara_lines:
            out[name] = dict(f, ocr_original=text, fused_lines=0)
            continue
        new_lines, fused = [], 0
        for line in text.splitlines():
            best, score = None, 0.0
            for cand in nara_lines:
                r = difflib.SequenceMatcher(None, line.lower(), cand.lower()).ratio()
                if r > score:
                    best, score = cand, r
            if best is not None and score >= min_ratio:
                new_lines.append(best)
                fused += 1
            else:
                new_lines.append(line)
        out[name] = dict(f, original="\n".join(new_lines), ocr_original=text, fused_lines=fused)
    return out


def _lines(words: list[Word]) -> str:
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w.cy):
        if rows and abs(rows[-1][-1].cy - w.cy) < max(14, w.height * 0.6):
            rows[-1].append(w)
        else:
            rows.append([w])
    return "\n".join(" ".join(x.text for x in sorted(r, key=lambda w: w.left)) for r in rows)


def _overlaps(a: Word, b: Word) -> bool:
    ix = min(a.left + a.width, b.left + b.width) - max(a.left, b.left)
    iy = min(a.top + a.height, b.top + b.height) - max(a.top, b.top)
    return ix > 0 and iy > 0 and ix * iy > 0.3 * min(a.width * a.height, b.width * b.height)


def merge_words(primary: list[Word], extra: list[Word]) -> list[Word]:
    """Primary words plus every extra word that overlaps none of them."""
    out = list(primary)
    for w in extra:
        if not any(_overlaps(w, p) for p in primary):
            out.append(w)
    return out


def read_side(tsv: str, *extra_tsvs: str) -> dict[str, Any]:
    """Fields of one scanned side from Tesseract TSV (more passes fill gaps)."""
    words = parse_tsv(tsv)
    for extra in extra_tsvs:
        words = merge_words(words, parse_tsv(extra))
    width = image_width(tsv)
    reg = register(words, width)
    if reg is None:
        return {"reader": TESSERACT_RULE, "side": None, "registration": "failed", "fields": {},
                "full_text": _lines(words)}
    fields_def = FRONT_FIELDS if reg.side == "front" else BACK_FIELDS
    anchors = FRONT_ANCHORS if reg.side == "front" else BACK_ANCHORS
    seen: dict[str, Word] = {}
    for w in words:
        key = w.text.lower()
        if key in anchors and w.conf >= 50 and key not in seen:
            expect_x = reg.sx * anchors[key][0] + reg.dx
            expect_y = reg.sy * anchors[key][1] + reg.dy
            if abs(w.left - expect_x) < 150 and abs(w.top - expect_y) < 150:
                seen[key] = w
    fields: dict[str, dict[str, Any]] = {}
    for name, (anchor, rel_rects) in fields_def.items():
        stop = {_key(x) for x in FIELD_LABELS.get(name, set())}
        if anchor in seen:
            ax, ay = seen[anchor].left, seen[anchor].top
        else:
            ax = reg.sx * anchors[anchor][0] + reg.dx
            ay = reg.sy * anchors[anchor][1] + reg.dy
        rects = [(ax + x0 * reg.sx, ay + y0 * reg.sy, ax + x1 * reg.sx, ay + y1 * reg.sy)
                 for x0, y0, x1, y1 in rel_rects]
        top = min(r[1] for r in rects)
        picked = []
        for w in words:
            tx, ty = w.cx, w.cy
            if not any(x0 <= tx < x1 and y0 <= ty < y1 for x0, y0, x1, y1 in rects):
                continue
            key = _key(w.text)
            if key in stop and (key not in TOP_BAND_ONLY or ty - top < TOP_BAND_PX * reg.sy):
                continue
            if _is_noise(w, key):
                continue  # speckle and ruled lines read as punctuation
            picked.append(w)
        text = _lines(picked)
        fields[name] = {
            "original": text or None,
            "confidence": round(sum(w.conf for w in picked) / len(picked) / 100, 3) if picked else 0.0,
        }
    return {"reader": TESSERACT_RULE, "side": reg.side, "registration": f"{reg.anchors} anchors, {reg.method}",
            "fields": fields, "full_text": _lines(words)}


# --------------------------------------------------------------------------
# Language-model reader with a hard spend cap

FIELD_NAMES = list(FRONT_FIELDS) + list(BACK_FIELDS)

LLM_PROMPT = (
    "These are the two sides of one US Army Munich Central Collecting Point property card (1945-1952). "
    "Transcribe each field exactly as written, keeping spelling, abbreviations and line breaks; "
    "do not correct or translate. Use null for an empty field. Mark handwritten text by wrapping it in "
    "[hw]...[/hw]. Struck-through text goes in [del]...[/del]. Return only JSON with keys: "
    + ", ".join(FIELD_NAMES)
    + ", and for each key an object {\"text\": string|null, \"confidence\": number 0..1}."
)


class SpendCapExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelPrice:
    """USD prices as OpenRouter publishes them (``/api/v1/models``, ``pricing``)."""

    prompt_per_token: float
    completion_per_token: float
    per_image: float = 0.0
    per_request: float = 0.0

    @classmethod
    def from_openrouter(cls, pricing: dict[str, Any]) -> "ModelPrice":
        def num(key: str) -> float:
            v = pricing.get(key)
            return float(v) if v not in (None, "") else 0.0
        return cls(num("prompt"), num("completion"), num("image"), num("request"))


# Upper bound on prompt tokens for one card scan, used only for the worst
# case: a 2,400 x 1,850 JPEG is at most a few thousand tokens on current
# vision models; 6,000 per image leaves a wide margin.
IMAGE_TOKEN_BOUND = 6000


def worst_case_usd(price: ModelPrice, *, prompt_chars: int, n_images: int, max_tokens: int,
                   image_token_bound: int = IMAGE_TOKEN_BOUND) -> float:
    """Most a single call can cost: every image at the token bound, the
    prompt at one token per character, and ``max_tokens`` of output."""
    prompt_tokens = prompt_chars + n_images * image_token_bound
    return (prompt_tokens * price.prompt_per_token + max_tokens * price.completion_per_token
            + n_images * price.per_image + price.per_request)


@dataclass
class SpendLedger:
    """Hard cap on model spend, with reservations.

    Before each call a ``reserve`` row is written at the call's worst-case
    cost; afterwards a ``settle`` row records the provider's actual cost.
    A call that fails, times out or returns no cost is settled with
    ``cost_usd: null`` and its reservation keeps counting as spent, so a
    crash or an unpriced call can never let the total pass the cap. The
    ledger file is append-only and is re-read on start, so the cap holds
    across runs.
    """

    cap_usd: float
    log_path: Path
    rows: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.log_path.exists():
            for line in self.log_path.read_text().splitlines():
                if line.strip():
                    self.rows.append(json.loads(line))

    def _append(self, row: dict[str, Any]) -> None:
        self.rows.append(row)
        with self.log_path.open("a") as f:
            f.write(json.dumps(row) + "\n")

    @property
    def spent_usd(self) -> float:
        reserved: dict[str, float] = {}
        actual: dict[str, float | None] = {}
        for r in self.rows:
            if r.get("kind") == "reserve":
                reserved[r["call_id"]] = float(r["reserved_usd"])
            elif r.get("kind") == "settle":
                actual[r["call_id"]] = r.get("cost_usd")
        total = 0.0
        for cid, res in reserved.items():
            cost = actual.get(cid)
            total += float(cost) if cost is not None else res
        return total

    def reserve(self, call_id: str, worst_usd: float, **info: Any) -> None:
        if self.spent_usd + worst_usd > self.cap_usd:
            raise SpendCapExceeded(
                f"spend cap {self.cap_usd:.2f} USD: committed {self.spent_usd:.4f}, next call could cost {worst_usd:.4f}")
        self._append({"kind": "reserve", "call_id": call_id, "reserved_usd": worst_usd,
                      "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **info})

    def settle(self, call_id: str, cost_usd: float | None, **info: Any) -> None:
        self._append({"kind": "settle", "call_id": call_id, "cost_usd": cost_usd,
                      "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **info})

    def by_model_purpose(self) -> dict[tuple[str, str], dict[str, float]]:
        reserves = {r["call_id"]: r for r in self.rows if r.get("kind") == "reserve"}
        settles = {r["call_id"]: r for r in self.rows if r.get("kind") == "settle"}
        out: dict[tuple[str, str], dict[str, float]] = {}
        for cid, res in reserves.items():
            st = settles.get(cid, {})
            k = (res.get("model", "?"), res.get("purpose", "?"))
            agg = out.setdefault(k, {"calls": 0, "failed_or_unpriced": 0, "prompt_tokens": 0,
                                     "completion_tokens": 0, "cost_usd": 0.0})
            agg["calls"] += 1
            agg["prompt_tokens"] += st.get("prompt_tokens") or 0
            agg["completion_tokens"] += st.get("completion_tokens") or 0
            if st.get("cost_usd") is None:
                agg["failed_or_unpriced"] += 1
                agg["cost_usd"] += float(res["reserved_usd"])
            else:
                agg["cost_usd"] += float(st["cost_usd"])
        return out


def openrouter_key() -> str | None:
    """The key, only if already configured locally. Never fetched from elsewhere."""
    path = os.environ.get("OPENROUTER_KEY_FILE", "").strip()
    if path and Path(path).is_file():
        return Path(path).read_text().strip() or None
    return os.environ.get("OPENROUTER_API_KEY", "").strip() or None


Transport = Callable[[dict[str, Any], str], dict[str, Any]]


def openrouter_transport(payload: dict[str, Any], key: str) -> dict[str, Any]:
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "X-Title": "Almagest Mosaic NARA pilot"},
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read())


def openrouter_price(model: str) -> ModelPrice:
    """The model's published price from OpenRouter's public model list (no key needed)."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/models", headers={"User-Agent": "Almagest research"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read())
    for m in data.get("data", []):
        if m.get("id") == model:
            return ModelPrice.from_openrouter(m.get("pricing") or {})
    raise ValueError(f"model {model!r} not in OpenRouter's model list; refusing to guess a price")


def llm_read_card(images: list[bytes], *, model: str, ledger: SpendLedger, key: str, price: ModelPrice,
                  transport: Transport = openrouter_transport, card_id: str = "",
                  purpose: str = "card-extraction", max_tokens: int = 2500) -> dict[str, Any]:
    """Ask the model for the card's fields.

    Reserves the worst case first (refusing if the cap could be passed),
    then settles with the provider's reported cost. Errors and replies
    without a cost are settled as unpriced and re-raised.
    """
    worst = worst_case_usd(price, prompt_chars=len(LLM_PROMPT), n_images=len(images), max_tokens=max_tokens)
    call_id = f"{card_id or 'card'}-{time.time_ns()}"
    ledger.reserve(call_id, worst, model=model, purpose=purpose, card=card_id, images=len(images),
                   max_tokens=max_tokens)
    content: list[dict[str, Any]] = [{"type": "text", "text": LLM_PROMPT}]
    for img in images:
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(img).decode()}})
    payload = {"model": model, "messages": [{"role": "user", "content": content}],
               "max_tokens": max_tokens, "temperature": 0, "usage": {"include": True},
               "response_format": {"type": "json_object"}}
    started = time.time()
    try:
        resp = transport(payload, key)
    except Exception as exc:  # timeouts, HTTP errors: the reservation stands
        ledger.settle(call_id, None, error=f"{type(exc).__name__}: {exc}", seconds=round(time.time() - started, 2))
        raise
    usage = resp.get("usage") or {}
    cost = usage.get("cost")
    ledger.settle(call_id, float(cost) if cost is not None else None,
                  prompt_tokens=usage.get("prompt_tokens"), completion_tokens=usage.get("completion_tokens"),
                  seconds=round(time.time() - started, 2), error=None if cost is not None else "no cost reported")
    if cost is None:
        raise RuntimeError("provider returned no cost; refusing to continue without a spend figure")
    text = resp["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model reply has no JSON object")
    raw = json.loads(m.group(0))
    fields = {}
    for name in FIELD_NAMES:
        v = raw.get(name)
        if isinstance(v, dict):
            fields[name] = {"original": v.get("text"), "confidence": v.get("confidence")}
        else:
            fields[name] = {"original": v, "confidence": None}
    return {"reader": "vision-llm-1", "model": model, "fields": fields}
