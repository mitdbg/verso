"""Open-source PaddleOCR and PaddleOCR-VL readers for NARA RG 260 property cards.

Provides two local, Apache-2.0 readers that match ``nara_read.py``'s output shape:

1. ``paddleocr-layout-1`` (PP-OCRv5 / PaddleOCR v3):
   Converts PaddleOCR line/word polygons into ``nara_read.Word`` tokens, registers
   the card against the Munich template, extracts per-field boxes, and optionally
   fuses with NARA ``extractedText``.

2. ``paddleocr-vl-1`` (PaddleOCR-VL 0.9B / fine-tuned LoRA VLM):
   Runs structured field extraction via either local HuggingFace ``transformers``
   (+ optional PEFT LoRA adapter) or a local OpenAI-compatible vLLM endpoint.

Heavy ML libraries (``paddleocr``, ``torch``, ``transformers``) are imported lazily
so all parsing, geometry, and evaluation code runs cleanly in CPU-only environments.
"""
from __future__ import annotations

import base64
import json
import re
import statistics
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from . import nara_read as NR

PADDLE_LAYOUT_RULE = "paddleocr-layout-1"
PADDLE_VL_RULE = "paddleocr-vl-1"

DEFAULT_VL_MODEL = "PaddlePaddle/PaddleOCR-VL"

CARD_FIELD_PROMPT = (
    "Transcribe this WWII Munich Central Collecting Point property card into strict JSON. "
    "Copy text verbatim (including abbreviations, dates, and measurements); use null for blank "
    "or illegible fields. Do not infer or translate. Keys: side ('front' or 'back'), card_number, "
    "classification, author, subject, measurements, material, presumed_owner, inv_no, cat_no, "
    "depot_possessor, depot_cat, arrival_condition, identifying_marks, description, bibliography, "
    "claim_no, neg_no, file_no, movements, copies_forwarded, arrival_date, exit, history_ownership, "
    "condition_repair, location."
)

CARD_FIELDS = (
    "card_number", "classification", "author", "subject", "measurements", "material",
    "presumed_owner", "inv_no", "cat_no", "depot_possessor", "depot_cat", "arrival_condition",
    "identifying_marks", "description", "bibliography", "claim_no", "neg_no", "file_no",
    "movements", "copies_forwarded", "arrival_date", "exit", "history_ownership",
    "condition_repair", "location",
)


def _polygon_to_bbox(poly: Sequence[Sequence[float]]) -> tuple[int, int, int, int]:
    xs = [float(pt[0]) for pt in poly]
    ys = [float(pt[1]) for pt in poly]
    left, right = int(round(min(xs))), int(round(max(xs)))
    top, bottom = int(round(min(ys))), int(round(max(ys)))
    return left, top, max(1, right - left), max(1, bottom - top)


def detections_to_words(detections: Iterable[Mapping[str, Any]]) -> list[NR.Word]:
    """Convert PaddleOCR line detections into ``nara_read.Word`` tokens.

    Each detection mapping accepts ``{"polygon": [[x,y],...], "text": "...", "score": 0.98}``
    (or ``"bbox": [left, top, width, height]``). Multi-word line detections are split
    proportionally by character span so ``nara_read.register`` can match printed form
    anchor labels ("Author:", "Subject:", "Measurements:", etc.).
    """
    words: list[NR.Word] = []
    for line_idx, det in enumerate(detections, start=1):
        text = str(det.get("text") or "").strip()
        if not text:
            continue
        score = float(det.get("score", 1.0))
        conf = score * 100.0 if 0.0 <= score <= 1.0 else score
        if "polygon" in det and det["polygon"]:
            left, top, width, height = _polygon_to_bbox(det["polygon"])
        elif "bbox" in det and det["bbox"]:
            b = det["bbox"]
            left, top, width, height = int(b[0]), int(b[1]), max(1, int(b[2])), max(1, int(b[3]))
        else:
            continue

        tokens = text.split()
        if len(tokens) == 1:
            words.append(NR.Word(tokens[0], left, top, width, height, conf, (1, 1, line_idx)))
            continue

        total_chars = max(1, sum(len(t) for t in tokens) + (len(tokens) - 1))
        cursor = 0
        for tok in tokens:
            frac_start = cursor / total_chars
            frac_len = len(tok) / total_chars
            w_left = left + int(round(frac_start * width))
            w_width = max(1, int(round(frac_len * width)))
            words.append(NR.Word(tok, w_left, top, w_width, height, conf, (1, 1, line_idx)))
            cursor += len(tok) + 1
    return words


def _extract_fields_from_words(words: list[NR.Word], width: int, *, reader: str) -> dict[str, Any]:
    reg = NR.register(words, width)
    if reg is None:
        return {
            "reader": reader,
            "side": None,
            "registration": "failed",
            "fields": {},
            "full_text": NR._lines(words),
        }

    fields_def = NR.FRONT_FIELDS if reg.side == "front" else NR.BACK_FIELDS
    anchors = NR.FRONT_ANCHORS if reg.side == "front" else NR.BACK_ANCHORS
    seen: dict[str, NR.Word] = {}
    for w in words:
        key = w.text.lower()
        if key in anchors and w.conf >= 50 and key not in seen:
            expect_x = reg.sx * anchors[key][0] + reg.dx
            expect_y = reg.sy * anchors[key][1] + reg.dy
            if abs(w.left - expect_x) < 150 and abs(w.top - expect_y) < 150:
                seen[key] = w

    fields: dict[str, dict[str, Any]] = {}
    for name, (anchor, rel_rects) in fields_def.items():
        stop = {NR._key(x) for x in NR.FIELD_LABELS.get(name, set())}
        top_stop = {NR._key(x) for x in NR.TOP_BAND_ONLY}
        if anchor in seen:
            ax, ay = float(seen[anchor].left), float(seen[anchor].top)
        else:
            ax = reg.sx * anchors[anchor][0] + reg.dx
            ay = reg.sy * anchors[anchor][1] + reg.dy

        picked: list[NR.Word] = []
        for x0, y0, x1, y1 in rel_rects:
            rx0, rx1 = ax + reg.sx * x0, ax + reg.sx * x1
            ry0, ry1 = ay + reg.sy * y0, ay + reg.sy * y1
            top_band = ry0 + (ry1 - ry0) * 0.35
            for w in words:
                if rx0 <= w.cx <= rx1 and ry0 <= w.cy <= ry1:
                    k = NR._key(w.text)
                    if k in stop and (k not in top_stop or w.cy <= top_band):
                        continue
                    picked.append(w)

        text = NR._lines(picked).strip() if picked else None
        conf = round(statistics.mean(w.conf for w in picked) / 100.0, 4) if picked else None
        fields[name] = {"original": text or None, "confidence": conf, "words": len(picked)}

    return {
        "reader": reader,
        "side": reg.side,
        "registration": {
            "method": reg.method,
            "anchors": reg.anchors,
            "sx": round(reg.sx, 4),
            "sy": round(reg.sy, 4),
            "dx": round(reg.dx, 1),
            "dy": round(reg.dy, 1),
        },
        "fields": fields,
        "full_text": NR._lines(words),
    }


def read_side_paddle(
    detections: Iterable[Mapping[str, Any]],
    image_width: int,
    *,
    nara_text: Optional[str] = None,
) -> dict[str, Any]:
    """Extract structured card fields from PaddleOCR detections using the Munich template."""
    words = detections_to_words(detections)
    result = _extract_fields_from_words(words, image_width, reader=PADDLE_LAYOUT_RULE)
    if nara_text and result["fields"]:
        result["fields"] = NR.fuse_with_nara(result["fields"], nara_text)
    return result


def run_paddleocr_image(image_path: Path, *, lang: str = "en", use_gpu: bool = True) -> tuple[list[dict[str, Any]], int]:
    """Run local PaddleOCR (PP-OCRv5 / v3) on one scan and return ``(detections, image_width)``."""
    from PIL import Image
    from paddleocr import PaddleOCR

    with Image.open(image_path) as im:
        width = im.width

    ocr = PaddleOCR(lang=lang, use_textline_orientation=True, device="gpu" if use_gpu else "cpu")
    raw = ocr.predict(str(image_path))
    detections: list[dict[str, Any]] = []
    for page in raw:
        polys = page.get("dt_polys") or page.get("rec_polys") or []
        texts = page.get("rec_texts") or []
        scores = page.get("rec_scores") or []
        for poly, txt, sc in zip(polys, texts, scores):
            detections.append({
                "polygon": [[float(p[0]), float(p[1])] for p in poly],
                "text": str(txt),
                "score": float(sc),
            })
    return detections, width


_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


def parse_vl_response(raw_text: str, *, model: str = DEFAULT_VL_MODEL, adapter: Optional[str] = None) -> dict[str, Any]:
    """Parse a PaddleOCR-VL / VLM JSON response into ``nara_read``'s card-side shape."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S).strip()
    m = _JSON_BLOCK.search(cleaned)
    if not m:
        raise ValueError(f"VLM reply contained no JSON object: {raw_text[:200]!r}")
    payload = json.loads(m.group(0))
    if not isinstance(payload, dict):
        raise ValueError("VLM reply JSON must be an object")

    side = payload.get("side")
    if side not in ("front", "back", None):
        side = None
    fields: dict[str, dict[str, Any]] = {}
    for name in CARD_FIELDS:
        val = payload.get(name)
        if val is not None:
            val = str(val).strip() or None
        fields[name] = {"original": val, "confidence": None}
    return {
        "reader": PADDLE_VL_RULE,
        "model": model,
        "adapter": adapter,
        "side": side,
        "fields": fields,
        "raw_response": raw_text,
    }


def read_side_vl_openai_compat(
    image_path: Path,
    *,
    endpoint: str = "http://127.0.0.1:8000/v1/chat/completions",
    model: str = DEFAULT_VL_MODEL,
    adapter: Optional[str] = None,
    prompt: str = CARD_FIELD_PROMPT,
    timeout_s: int = 120,
    opener: Optional[Callable[[urllib.request.Request], Any]] = None,
) -> dict[str, Any]:
    """Query a local OpenAI-compatible vLLM / PaddleOCR-VL server (e.g., on submit75)."""
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    mime = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
    body = {
        "model": adapter or model,
        "temperature": 0.0,
        "max_tokens": 1024,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    open_fn = opener or (lambda r: urllib.request.urlopen(r, timeout=timeout_s))
    with open_fn(req) as resp:
        reply = json.loads(resp.read().decode("utf-8"))
    content = reply["choices"][0]["message"]["content"]
    return parse_vl_response(content, model=model, adapter=adapter)
