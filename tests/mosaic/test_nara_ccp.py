"""NARA collecting-point property cards: catalogue index, readers, records.

No network: fixtures are trimmed NARA catalogue records (public domain) and
Tesseract output saved from one card (Munich no. 4345, roll 174 frames
1134-1135).
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deployment" / "mosaic"))

from mosaic_sources import nara_catalog, nara_ccp, nara_images, nara_pilot, nara_read  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "nara"


def _tsv(name: str) -> str:
    # gzipped: Tesseract TSV ends rows with an empty column (trailing tabs)
    return gzip.decompress((FIX / f"{name}.tsv.gz").read_bytes()).decode()


def _cards() -> dict[int, dict]:
    with (FIX / "rg260-sample.jsonl").open() as f:
        return {c["naid"]: c for c in nara_catalog.iter_cards(f)}


# ------------------------------------------------------------ catalogue

def test_index_rows_cover_each_series():
    cards = _cards()
    assert {c["series"] for c in cards.values()} == {
        "munich_accessions", "munich_transfers", "munich_linz", "munich_restitutions",
        "wiesbaden_accessions", "marburg_1", "err_card_file"}
    linz = cards[167637150]
    assert linz["series"] == "munich_linz"
    assert (linz["munich_no"], linz["depot_name"], linz["depot_no"]) == ("11369", "Aussee", "6583")
    assert linz["classification_verbatim"] == "Painting" and linz["classification_key"] == "painting"
    assert linz["subject_verbatim"] == "Female Nude In Landscape"
    assert linz["associated_name_verbatim"] == "V Zumbusch, L"
    assert [(i["publication"], i["roll"], i["frame"]) for i in linz["images"]] == [("M1946", 264, 339), ("M1946", 264, 340)]
    assert linz["images"][1]["extracted_text"].startswith("\nDeclassified")
    # the storage bucket refuses anonymous reads; the catalogue serves the same path
    assert linz["images"][0]["url"].startswith("https://s3.amazonaws.com/NARAprodstorage/lz/microfilm-publications/M1946")
    assert linz["images"][0]["download_url"].startswith("https://catalog.archives.gov/medialz/microfilm-publications/M1946")
    assert nara_catalog.public_image_url("https://example.org/x.jpg") == "https://example.org/x.jpg"
    marburg = cards[91198039]
    assert marburg["other_no"] == "Mar 153" and marburg["classification_key"] == "painting"
    wies = cards[74156473]
    assert wies["other_no"].startswith("WIE 4451/4A")
    assert cards[72496012]["other_no"] == "Bal 179a u b"


def test_restitution_title_without_munich_number_is_kept_verbatim_not_guessed():
    row = _cards()[167356959]
    assert row["munich_no"] is None
    assert row["card_number_verbatim"] == "Berchtesgaden 7053 2003/17"
    assert row["card_number_rule"].endswith(":unparsed")


def test_non_card_records_are_skipped():
    series_level = {"naId": 3725279, "levelOfDescription": "series", "ancestors": []}
    other_series = {"naId": 1, "levelOfDescription": "fileUnit", "title": "x",
                    "ancestors": [{"naId": 2990221, "levelOfDescription": "series"}]}
    assert nara_catalog.card_row(series_level) is None
    assert nara_catalog.card_row(other_series) is None


@pytest.mark.parametrize("text,mun,depot,depot_no", [
    ("4345 / Aussee 2994", "4345", "Aussee", "2994"),
    ("26310/Hoglw 1700/5", "26310", "Hoglw", "1700/5"),
    ("41369 Mu Jagdmuseum 56", "41369", "Mu Jagdmuseum", "56"),
    ("3129/3/Hohenfurth 709", "3129/3", "Hohenfurth", "709"),
    ("5974/B'gaden 926", "5974", "B'gaden", "926"),
    ("12345", "12345", None, None),
])
def test_munich_number(text, mun, depot, depot_no):
    p = nara_catalog.parse_munich_number(text)
    assert (p["munich_no"], p["depot_name"], p["depot_no"]) == (mun, depot, depot_no)
    assert p["card_number_rule"] == "munich-number-1"


def test_munich_number_unrecognised():
    p = nara_catalog.parse_munich_number("Berchtesgaden 7053")
    assert p["munich_no"] is None and p["card_number_rule"].endswith(":unparsed")


# -------------------------------------------------------------- readers

def test_tesseract_layout_reader_front_and_back():
    front = nara_read.read_side(_tsv("front-4345.psm3"), _tsv("front-4345.psm11"))
    back = nara_read.read_side(_tsv("back-4345.psm3"), _tsv("back-4345.psm11"))
    assert front["side"] == "front" and back["side"] == "back"
    f = {k: v["original"] for k, v in front["fields"].items()}
    assert f["classification"] == "Paintings"
    assert f["card_number"] == "4345 / Aussee 2994"
    assert f["subject"] == "View of London"
    assert f["measurements"] == "118 x 236 cm"
    assert f["presumed_owner"].startswith("Czechoslovakia\nPrince Lobkowicz")
    assert f["identifying_marks"] == "2125 (Hitler)"
    assert 0 < front["fields"]["subject"]["confidence"] <= 1
    b = {k: v["original"] for k, v in back["fields"].items()}
    assert "15.7.45" in b["arrival_date"]
    assert "Posse, Dresden 1941 for Hitler" in b["history_ownership"]


def test_fusion_takes_close_nara_lines_and_keeps_the_rest():
    fields = {"subject": {"original": "Vlew of Londen", "confidence": 0.5},
              "author": {"original": "Qwxz", "confidence": 0.2},
              "material": {"original": None, "confidence": 0.0}}
    nara = "Declassified per Executive Order\nView of London\nAntonio Canaletto\n"
    out = nara_read.fuse_with_nara_text(fields, nara)
    assert out["subject"]["original"] == "View of London" and out["subject"]["ocr_original"] == "Vlew of Londen"
    assert out["author"]["original"] == "Qwxz" and out["author"]["fused_lines"] == 0
    assert out["material"]["original"] is None
    assert nara_read.fuse_with_nara_text(fields, None)["subject"]["original"] == "Vlew of Londen"


def test_tesseract_layout_reader_refuses_unregistered_scan():
    tsv = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
           "1\t1\t0\t0\t0\t0\t0\t0\t2400\t1800\t-1\t\n"
           "5\t1\t1\t1\t1\t1\t100\t100\t80\t30\t95\tHello\n")
    r = nara_read.read_side(tsv)
    assert r["registration"] == "failed" and r["fields"] == {} and r["side"] is None


# -------------------------------------------------------- normalisation

def test_dates():
    d = nara_ccp.parse_date("15.7.45")
    assert (d["earliest"], d["latest"], d["qualifier"]) == ("1945-07-15", "1945-07-15", "exact")
    m = nara_ccp.parse_date("arrived 7.45")
    assert (m["earliest"], m["latest"], m["qualifier"]) == ("1945-07-01", "1945-07-31", "between")
    y = nara_ccp.parse_date("Dresden 1941 for Hitler")
    assert (y["earliest"], y["latest"]) == ("1941-01-01", "1941-12-31")


@pytest.mark.parametrize("text", ["31.2.46", "874.46 to Prague", "", None])
def test_dates_refused(text):
    assert nara_ccp.parse_date(text) is None


def test_dimensions():
    d = nara_ccp.parse_dimensions("118 x 236 cm")
    assert (d["dim_1_cm"], d["dim_2_cm"], d["basis"]) == (118.0, 236.0, "order as written")
    mm = nara_ccp.parse_dimensions("500 x 400 x 30 mm")
    assert (mm["dim_1_cm"], mm["dim_2_cm"], mm["dim_3_cm"]) == (50.0, 40.0, 3.0)
    bare = nara_ccp.parse_dimensions("about 35 X 26")
    assert bare["basis"].endswith("cm assumed")
    assert nara_ccp.parse_dimensions("unknown") is None


def test_exit_kinds():
    r = nara_ccp.parse_exit("8.4.46 to Prague", "munich_accessions")
    assert (r["event_type"], r["country"], r["destination"]) == ("restitution", "Czechoslovakia", "Prague")
    assert r["date"]["earliest"] == "1946-04-08"
    g = nara_ccp.parse_exit("10.6.49 Ministerpräsident", "munich_linz")
    assert g["event_type"] == "collecting_point_release" and g["country"] is None
    t = nara_ccp.parse_exit("3.5.47 to Wiesbaden", "munich_transfers")
    assert t["event_type"] == "transfer"


def _card_4345() -> dict:
    row = nara_catalog.card_row(json.loads(json.dumps({
        "naId": 167403121, "levelOfDescription": "fileUnit",
        "title": "Paintings: View of London, Property Card Number 4345 / Aussee 2994",
        "ancestors": [{"naId": 3725277, "levelOfDescription": "series"}],
        "digitalObjects": [
            {"objectId": "1", "objectFilename": "m1946-roll-174-1134.jpg", "objectUrl": "https://example.invalid/1134.jpg",
             "objectDescription": "Associated name: Canaletto, Antonio. Image provided by Fold3."},
            {"objectId": "2", "objectFilename": "m1946-roll-174-1135.jpg", "objectUrl": "https://example.invalid/1135.jpg",
             "objectDescription": "Image provided by Fold3."}]})))
    f = lambda t: {"original": t, "confidence": 0.9}  # noqa: E731
    row.update({
        "reader": "hand",
        "front": {"classification": f("Paintings"), "card_number": f("4345 / Aussee 2994"), "author": f("Antonio Canaletto"),
                  "subject": f("View of London"), "measurements": f("118 x 236 cm"), "material": f("Oil on canvas"),
                  "presumed_owner": f("Czechoslovakia\nPrince Lobkowicz, Castle of Roudnice"),
                  "depot_possessor": f("Hitler"), "identifying_marks": f("2125 (Hitler)")},
        "back": {"arrival_date": f("15.7.45"), "exit": f("9.8.46 to Prague"),
                 "history_ownership": f("confiscated by Posse, Dresden 1941 for Hitler"), "location": f("Mun 1 1 132")},
    })
    return row


def test_card_records_shapes():
    records, edges = nara_ccp.card_records(_card_4345())
    by = {}
    for r in records:
        by.setdefault(r["subtype"], []).append(r)
    assert sorted(by) == ["artwork", "person", "property_card", "provenance_event", "source_document"]
    card = by["property_card"][0]["attributes"]
    assert card["munich_no"]["value"] == "4345" and card["munich_no_on_card"]["value"] == "4345"
    assert card["transcription_basis"] == "machine"
    for name in ("subject", "measurements", "arrival_date", "exit", "presumed_owner"):
        assert {"original", "value", "rule", "confidence", "source"} <= set(card[name])
    art = by["artwork"][0]
    assert art["id"] == "mosaic:nara:artwork:munich-4345-aussee-2994"
    assert (art["attributes"]["dim_1_cm"], art["attributes"]["dim_2_cm"]) == (118.0, 236.0)
    roles = {(e[3].get("role"), e[2].split(":")[2]) for e in edges if e[1] == "involves_party"}
    assert ("artist", "person") in roles
    assert ("presumed_owner", "person") in roles  # "Prince Lobkowicz, Castle of Roudnice"
    assert card["owner_country"] == "Czechoslovakia"
    assert card["presumed_owner"]["value"] == "Prince Lobkowicz, Castle of Roudnice"
    assert card["hitler_no"]["value"] == "2125"
    assert ("depot_possessor", "person") in roles
    assert ("associated_name_nara_index", "person") in roles
    events = sorted((e["attributes"]["event_type"], e["attributes"]["earliest_start"], e["attributes"]["latest_end"])
                    for e in by["provenance_event"])
    assert events == [("collecting_point_intake", "1945-07-15", "1945-07-15"),
                      ("restitution", "1946-08-09", "1946-08-09"),
                      ("seizure", "1941-01-01", "1941-12-31")]
    seizure = next(e for e in by["provenance_event"] if e["attributes"]["event_type"] == "seizure")
    assert seizure["attributes"]["party_name"] == "Posse" and seizure["attributes"]["uncertain"] is True
    assert len(by["source_document"]) == 2


def test_card_records_without_back_reading_have_no_events():
    card = _card_4345()
    card["back"] = {}
    records, _ = nara_ccp.card_records(card)
    assert not [r for r in records if r["subtype"] == "provenance_event"]


# ------------------------------------------------------------ spend cap

def _fake_reply(cost):
    return {"choices": [{"message": {"content": json.dumps({"subject": {"text": "View of London", "confidence": 0.9}})}}],
            "usage": {"prompt_tokens": 3000, "completion_tokens": 400, "cost": cost}}


PRICE = nara_read.ModelPrice(prompt_per_token=1e-6, completion_per_token=4e-6, per_image=0.001)


def test_worst_case_comes_from_price_tokens_and_images():
    w = nara_read.worst_case_usd(PRICE, prompt_chars=1000, n_images=2, max_tokens=2500)
    expected = (1000 + 2 * nara_read.IMAGE_TOKEN_BOUND) * 1e-6 + 2500 * 4e-6 + 2 * 0.001
    assert w == pytest.approx(expected)
    assert nara_read.ModelPrice.from_openrouter({"prompt": "0.000001", "completion": "0.000004", "image": "0.001"}) == PRICE


def test_spend_cap_reserves_before_calling_and_reconciles(tmp_path):
    ledger = nara_read.SpendLedger(cap_usd=0.05, log_path=tmp_path / "calls.jsonl")
    calls = []

    def transport(payload, key):
        calls.append(payload["model"])
        assert ledger.rows[-1]["kind"] == "reserve"  # written before the call
        return _fake_reply(0.003)

    r = nara_read.llm_read_card([b"jpg"], model="m", ledger=ledger, key="k", price=PRICE, transport=transport)
    assert r["fields"]["subject"]["original"] == "View of London"
    assert ledger.spent_usd == pytest.approx(0.003)  # reconciled to the actual cost
    worst = nara_read.worst_case_usd(PRICE, prompt_chars=len(nara_read.LLM_PROMPT), n_images=1, max_tokens=2500)
    tight = nara_read.SpendLedger(cap_usd=0.003 + worst * 0.5, log_path=tmp_path / "calls.jsonl")
    with pytest.raises(nara_read.SpendCapExceeded):
        nara_read.llm_read_card([b"jpg"], model="m", ledger=tight, key="k", price=PRICE, transport=transport)
    assert calls == ["m"]
    again = nara_read.SpendLedger(cap_usd=0.05, log_path=tmp_path / "calls.jsonl")
    assert again.spent_usd == pytest.approx(0.003)
    assert again.by_model_purpose()[("m", "card-extraction")]["calls"] == 1


def test_timeouts_and_unpriced_calls_keep_their_reservation(tmp_path):
    ledger = nara_read.SpendLedger(cap_usd=1, log_path=tmp_path / "calls.jsonl")

    def timeout(payload, key):
        raise TimeoutError("read timed out")

    with pytest.raises(TimeoutError):
        nara_read.llm_read_card([b"x"], model="m", ledger=ledger, key="k", price=PRICE, transport=timeout)
    with pytest.raises(RuntimeError, match="no cost"):
        nara_read.llm_read_card([b"x"], model="m", ledger=ledger, key="k", price=PRICE,
                                transport=lambda p, k: {"choices": [], "usage": {}})
    worst = nara_read.worst_case_usd(PRICE, prompt_chars=len(nara_read.LLM_PROMPT), n_images=1, max_tokens=2500)
    assert ledger.spent_usd == pytest.approx(2 * worst)
    settles = [r for r in ledger.rows if r["kind"] == "settle"]
    assert [r["cost_usd"] for r in settles] == [None, None]
    assert "TimeoutError" in settles[0]["error"] and settles[1]["error"] == "no cost reported"
    assert ledger.by_model_purpose()[("m", "card-extraction")]["failed_or_unpriced"] == 2


def test_a_reservation_without_settlement_counts_in_full(tmp_path):
    log = tmp_path / "calls.jsonl"
    log.write_text(json.dumps({"kind": "reserve", "call_id": "c1", "reserved_usd": 0.2}) + "\n")
    assert nara_read.SpendLedger(cap_usd=1, log_path=log).spent_usd == pytest.approx(0.2)


# ------------------------------------------------------------ downloads

JPEG = b"\xff\xd8\xff" + b"x" * 7


class _Resp:
    def __init__(self, status, body=b"", ctype="image/jpeg"):
        self.status, self._body, self._ctype = status, body, ctype

    def read(self):
        return self._body

    def getheader(self, name):
        return self._ctype if name == "Content-Type" else None


class _Conn:
    def __init__(self, script):
        self.script, self.headers = script, []

    def request(self, method, path, headers):
        self.headers.append(headers)

    def getresponse(self):
        return self.script.pop(0)

    def close(self):
        pass


def _fetcher(script, sleeps=None):
    conn = _Conn(script)
    f = nara_images.PoliteFetcher(pause_s=1.0, sleep=(sleeps.append if sleeps is not None else lambda s: None),
                                  connect=lambda host, t: conn)
    return f, conn


def test_polite_fetcher_retries_then_refuses():
    sleeps = []
    f, conn = _fetcher([_Resp(503), _Resp(200, JPEG), _Resp(404)], sleeps)
    got = f.get("https://h.example/a.jpg")
    assert got.body == JPEG and got.content_type == "image/jpeg"
    assert conn.headers[0]["User-Agent"] == "Verso research (https://github.com/mitdbg/verso)"
    with pytest.raises(RuntimeError, match="HTTP 404"):
        f.get("https://h.example/b.jpg")
    assert any(s >= 8 for s in sleeps)  # backed off after the 503


def test_403_and_repeated_429_stop_the_run():
    f, _ = _fetcher([_Resp(403)])
    with pytest.raises(nara_images.StopHarvest, match="403"):
        f.get("https://h.example/a.jpg")
    f, _ = _fetcher([_Resp(429), _Resp(429), _Resp(429)])
    with pytest.raises(nara_images.StopHarvest, match="429"):
        f.get("https://h.example/a.jpg")


class _Fake:
    def __init__(self, bodies=None, ctype="image/jpeg"):
        self.n, self.bodies, self.ctype = 0, bodies or {}, ctype

    def get(self, url):
        self.n += 1
        return nara_images.Fetched(self.bodies.get(url, JPEG), self.ctype)


def _dl_cards():
    return [{"naid": 1, "series": "munich_linz", "roll": 264,
             "images": [{"url": "u0", "filename": "a.jpg", "roll": 264, "bytes": len(JPEG)},
                        {"url": "u1", "filename": "b.jpg", "roll": 264, "bytes": len(JPEG)}]}]


def test_download_layout_manifest_and_resume_without_rehash(tmp_path):
    f = _Fake()
    first = nara_images.download_cards(_dl_cards(), tmp_path, f, min_free_bytes=0, log=lambda s: None)
    assert first["fetched"] == 2 and first["stopped"] is None
    assert (tmp_path / "munich_linz" / "roll-264" / "1-0-a.jpg").read_bytes() == JPEG
    rows = [json.loads(x) for x in (tmp_path / "munich_linz" / "images.jsonl").read_text().splitlines()]
    assert [r["path"] for r in rows] == ["munich_linz/roll-264/1-0-a.jpg", "munich_linz/roll-264/1-1-b.jpg"]
    second = nara_images.download_cards(_dl_cards(), tmp_path, f, min_free_bytes=0, log=lambda s: None)
    assert (second["fetched"], second["skipped"], f.n) == (0, 2, 2)
    # same size, different bytes: skipped without re-hashing; caught with verify=True
    (tmp_path / "munich_linz" / "roll-264" / "1-1-b.jpg").write_bytes(b"\xff\xd8\xff" + b"y" * 7)
    assert nara_images.download_cards(_dl_cards(), tmp_path, f, min_free_bytes=0, log=lambda s: None)["fetched"] == 0
    assert nara_images.download_cards(_dl_cards(), tmp_path, f, min_free_bytes=0, verify=True,
                                      log=lambda s: None)["fetched"] == 1


def test_download_refuses_wrong_size_or_type(tmp_path):
    logs = []
    short = _Fake({"u0": JPEG[:5]})
    c = nara_images.download_cards(_dl_cards(), tmp_path, short, min_free_bytes=0, log=logs.append)
    assert c["failed"] == 1 and c["fetched"] == 1 and "NARA lists" in logs[0]
    assert not (tmp_path / "munich_linz" / "roll-264" / "1-0-a.jpg").exists()
    html = _Fake(ctype="text/html")
    c = nara_images.download_cards(_dl_cards(), tmp_path / "h", html, min_free_bytes=0, log=logs.append)
    assert c["failed"] == 2 and c["fetched"] == 0


def test_download_stops_when_disk_runs_low(tmp_path):
    f = _Fake()
    c = nara_images.download_cards(_dl_cards(), tmp_path, f, disk_free=lambda p: 10 * 1024**3, log=lambda s: None)
    assert c["fetched"] == 0 and "free disk" in c["stopped"] and f.n == 0


def test_download_stops_on_403_and_keeps_what_it_has(tmp_path):
    class Refuse(_Fake):
        def get(self, url):
            if url == "u1":
                raise nara_images.StopHarvest("HTTP 403 for u1")
            return super().get(url)

    c = nara_images.download_cards(_dl_cards(), tmp_path, Refuse(), min_free_bytes=0, log=lambda s: None)
    assert c["fetched"] == 1 and "403" in c["stopped"]


# ------------------------------------------------------------ harvest

class _Stream:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body

    def __iter__(self):
        return iter(self.body.splitlines(keepends=True))


def test_harvest_keeps_target_series_and_resumes(tmp_path):
    keep = json.dumps({"record": {"naId": 5, "levelOfDescription": "fileUnit",
                                  "ancestors": [{"naId": 3725279, "levelOfDescription": "series"}]}},
                      separators=(",", ":"))
    drop = json.dumps({"record": {"naId": 6, "levelOfDescription": "fileUnit",
                                  "ancestors": [{"naId": 2990221, "levelOfDescription": "series"}]}},
                      separators=(",", ":"))
    listing = ("<ListBucketResult><IsTruncated>false</IsTruncated><Contents><Key>descriptions/record-groups/rg_260/rg_260-1.jsonl"
               "</Key><LastModified>2026-04-09</LastModified><ETag>&quot;e&quot;</ETag><Size>10</Size></Contents>"
               "</ListBucketResult>")
    opened = []

    def opener(url):
        opened.append(url)
        if "list-type" in url:
            return _Stream(listing.encode())
        return _Stream((keep + "\n" + drop + "\n").encode())

    c = nara_catalog.harvest(tmp_path, opener=opener, sleep=lambda s: None)
    assert (c["streamed"], c["lines"], c["kept"]) == (1, 2, 1)
    assert json.loads((tmp_path / "by_file" / "rg_260-1.jsonl").read_text())["record"]["naId"] == 5
    again = nara_catalog.harvest(tmp_path, opener=opener, sleep=lambda s: None)
    assert (again["skipped"], again["streamed"]) == (1, 0)
    with pytest.raises(RuntimeError, match="truncated"):
        nara_catalog.list_rg260(lambda url: _Stream(b"<IsTruncated>true</IsTruncated>"))


def test_pilot_sample_is_stratified_and_deterministic():
    cards = [{"naid": i, "series": "munich_linz", "roll": i % 5, "images": [{}], "classification_key": "painting"}
             for i in range(100)]
    a = nara_images.pilot_sample(cards, series="munich_linz", n=20, seed=7)
    b = nara_images.pilot_sample(cards, series="munich_linz", n=20, seed=7)
    assert [c["naid"] for c in a] == [c["naid"] for c in b]
    rolls = [c["roll"] for c in a]
    assert all(rolls.count(r) == 4 for r in range(5))


# -------------------------------------------------------------- scoring

def test_score_and_interval():
    read = {1: {"front": {"subject": {"original": "View of  London."}}, "back": {}, "images": [{}, {}]}}
    labels = [{"naid": 1, "fields": {"subject": {"text": "View of London", "hand": "typed"},
                                     "exit": {"text": "9.8.46 to Prague", "hand": "mixed"}}}]
    labels[0]["fields"]["exit"]["typed"] = "9.8.46"
    s = nara_pilot.score(labels, read)
    assert s["by_field"]["subject"]["exact_rate"] == 1.0
    assert s["by_field"]["exit"]["exact_rate"] == 0.0 and s["by_field"]["exit"]["n"] == 1
    assert s["by_hand"]["mixed"]["n"] == 1
    assert s["by_hand"]["typed_part_of_mixed"]["n"] == 1
    near = nara_pilot.score([{"naid": 1, "fields": {"subject": {"text": "View of Londen", "hand": "typed"}}}], read)
    assert near["by_field"]["subject"]["exact"] == 0 and near["by_field"]["subject"]["near"] == 1
    lo, hi = nara_pilot.wilson(45, 50)
    assert 0.78 < lo < 0.8 and 0.95 < hi < 0.97


def test_parse_dhm_blocks():
    page = ("<p>Treffer insgesamt: 2</p><h3>Karteikarte -  Restitutionskartei</h3>"
            "<td>Münchener Nr.:</td><td>4345</td><td>Objekt:</td><td>view of London</td>"
            "<td>Datierung:</td><td>1945.07.15 (Eingang/Receipt)</td>"
            "<h3>Abbildung -  Objektfotografien</h3><td>Münchener Nr.:</td><td>4345</td>")
    d = nara_pilot.parse_dhm(page)
    assert d["hits"] == 2
    assert [b["kind"] for b in d["blocks"]] == ["Karteikarte -  Restitutionskartei", "Abbildung -  Objektfotografien"]
    assert d["blocks"][0]["fields"]["Objekt"] == ["view of London"]


# ------------------------------------------------------- review fixes

CARD_167639682_FUSED_OWNER = "Berlin\nart-dealer Hans W Lange\nGermany"
CARD_167639682_HAND_OWNER = "Berlin art-dealer Hans W.Lange\nGermany\nMinisterpr\u00e4sident"


def test_owner_box_keeps_every_owner_line_and_drops_disposition_stamps():
    hand = nara_ccp.parse_owner_box("Berlin\nart-dealer Hans W.Lange\nGermany\nMinisterpr\u00e4sident")
    assert hand["owner"] == "Berlin art-dealer Hans W.Lange"
    assert hand["disposition"] == "Germany Ministerpr\u00e4sident" and hand["country"] is None
    fused = nara_ccp.parse_owner_box(CARD_167639682_FUSED_OWNER)  # the fusion reader's text for card 167639682
    assert fused["owner"] == "Berlin art-dealer Hans W Lange"
    only_stamp = nara_ccp.parse_owner_box("Germany\nMinisterpr\u00e4sident")
    assert only_stamp["owner"] is None and only_stamp["disposition"] == "Germany Ministerpr\u00e4sident"
    stamp2 = nara_ccp.parse_owner_box("Ministerpr\u00e4sident\n\u00fcbernommen")
    assert stamp2["owner"] is None
    err = nara_ccp.parse_owner_box("France\nSeligmann, Paris\nid.acc.to ERR-records")
    assert (err["country"], err["owner"], err["basis"]) == ("France", "Seligmann, Paris", "id.acc.to ERR-records")
    usfa = nara_ccp.parse_owner_box("Austria\nUnder custody of USFA\nProperty of the artist\nid.acc.to lists of\nHaus der Kunst")
    assert usfa["custody"] == "Under custody of USFA" and usfa["basis"] == "id.acc.to lists of Haus der Kunst"
    assert usfa["owner"] == "Property of the artist"


def test_card_167639682_owner_is_a_party_and_stamp_is_not():
    card = _card_4345()
    card["naid"] = 167639682
    card["front"]["presumed_owner"] = {"original": "Berlin\nart-dealer Hans W.Lange\nGermany\nMinisterpr\u00e4sident",
                                       "confidence": 0.8}
    card["front"]["identifying_marks"] = {"original": "Hitler 2345", "confidence": 0.9}
    card["back"]["history_ownership"] = {"original": "Verst.Lange Berlin, 12/13.5.42 Kat. No. 249 Tafel 28\n"
                                         "Transfer to Ministerpresident decided by MFA & A Off.E. Breitenbach June 49\n"
                                         "\u00fcbernommen", "confidence": 0.7}
    records, edges = nara_ccp.card_records(card)
    parties = {e[3]["role"]: e[3]["name_verbatim"] for e in edges if e[1] == "involves_party"}
    assert parties["presumed_owner"] == "Berlin art-dealer Hans W.Lange"
    assert all("Minister" not in v for v in parties.values())
    attrs = next(r for r in records if r["subtype"] == "property_card")["attributes"]
    assert attrs["disposition_stamp"] == "Germany Ministerpr\u00e4sident"
    assert attrs["hitler_no"]["value"] == "2345"
    auction = [r["attributes"] for r in records if r["subtype"] == "provenance_event"
               and r["attributes"]["event_type"] == "auction_offer"]
    assert len(auction) == 1 and auction[0]["party_name"] == "Lange Berlin"
    assert (auction[0]["earliest_start"], auction[0]["latest_end"]) == ("1942-05-12", "1942-05-13")


def test_identifiers_from_identifying_marks():
    ids = nara_ccp.parse_identifiers("9485 Aussee 4705", "Linz 694 K 598 Zettel: Verkauf durch Wimmer")
    assert {(i["kind"], i["value"]) for i in ids} == {("linz_no", "694"), ("k_no", "598")}
    got = {(i["kind"], i["value"]) for i in nara_ccp.parse_identifiers("511 Hitler K 1218")}
    assert got == {("hitler_no", "511"), ("k_no", "1218")}
    assert ("hitler_no", "3731") in {(i["kind"], i["value"]) for i in nara_ccp.parse_identifiers("2069 Hitler 3731")}
    assert ("linz_no", "3168") in {(i["kind"], i["value"]) for i in nara_ccp.parse_identifiers("3168 Linz Zettel")}
    assert ("linz_no", "1741") in {(i["kind"], i["value"]) for i in nara_ccp.parse_identifiers("Linz Nr. 1741")}
    assert ("err_code", "SEL 151") in {(i["kind"], i["value"]) for i in nara_ccp.parse_identifiers("SEL 151")}
    assert nara_ccp.parse_identifiers("good - undamaged") == []


@pytest.mark.parametrize("text,earliest,latest,rule", [
    ("15.X.45", "1945-10-15", "1945-10-15", "ccp-date-1"),
    ("25. IV. 1946", "1946-04-25", "1946-04-25", "ccp-date-1"),
    ("10. Juni 1949 Ministerpr\u00e4sident", "1949-06-10", "1949-06-10", "ccp-date-1"),
    ("10 JUNI 1949", "1949-06-10", "1949-06-10", "ccp-date-1"),
    ("12/13.5.42", "1942-05-12", "1942-05-13", "ccp-date-1:day-range"),
    ("6/25/47", "1947-06-25", "1947-06-25", "ccp-date-1:us-md"),
    ("25/6/47", "1947-06-25", "1947-06-25", "ccp-date-1:slash-dm"),
    ("6/10/47", "1947-06-10", "1947-10-06", "ccp-date-1:ambiguous-dm-md"),
])
def test_dates_named_roman_ranges_and_us_style(text, earliest, latest, rule):
    d = nara_ccp.parse_date(text)
    assert (d["earliest"], d["latest"], d["rule"]) == (earliest, latest, rule)


def test_us_date_that_is_impossible_is_refused():
    assert nara_ccp.parse_date("13/13/47") is None


def test_einbringer_and_auction_events():
    ev = nara_ccp.parse_history_events("10.2.44 f\u00fcr RM 1 200.- von Gal. CT.Neumann, Wien",
                                       "Einbringer Otto Elsner, Maler, Perchtoldsdorf, Freier Verkauf")
    cons = [e for e in ev if e["event_type"] == "consignment"]
    assert len(cons) == 1 and cons[0]["party_name"].startswith("Otto Elsner")
    ev = nara_ccp.parse_history_events("Mai 1943 Verst. Weinm\u00fcller No 762 a,b. (Almas)", None)
    assert [e["party_name"] for e in ev if e["event_type"] == "auction_offer"] == ["Weinm\u00fcller"]


def test_exit_to_linz_is_not_a_restitution():
    r = nara_ccp.parse_exit("29.6.49 to Linz", "munich_accessions")
    assert r["event_type"] == "collecting_point_release" and r["country"] is None and "Linz" in r["rule"]
    assert nara_ccp.parse_exit("30.7.46 to Salzburg", "munich_accessions")["event_type"] == "restitution"


def test_group_cards_without_depot_number_are_keyed_by_naid():
    a = {"naid": 1, "munich_no": "13990", "depot_name": "Hoechstaedt", "depot_no": "48/5"}
    b = {"naid": 2, "munich_no": "13990", "depot_name": None, "depot_no": None}
    c = {"naid": 3, "munich_no": "13990", "depot_name": None, "depot_no": None}
    assert nara_ccp.artwork_key(a) == "mosaic:nara:artwork:munich-13990-hoechstaedt-48-5"
    assert nara_ccp.artwork_key(b) != nara_ccp.artwork_key(c)
    assert nara_ccp.artwork_key(b) == "mosaic:nara:artwork:naid-2"
    rep = nara_pilot.artwork_key_collisions([dict(x, series="munich_accessions") for x in (a, b, c)]
                                            + [dict(a, naid=4, series="munich_linz")])
    assert rep["index_key"]["keys_shared_by_several_cards"] == 1
    assert rep["index_key"]["shared_keys_by_series_mix"] == {"across series": 1}
    # the same key twice within one series is not an object key: both fall back to NARA ids
    dup = [dict(a, series="munich_accessions"), dict(a, naid=9, series="munich_accessions")]
    keys = nara_ccp.artwork_keys(dup)
    assert keys == {1: "mosaic:nara:artwork:naid-1", 9: "mosaic:nara:artwork:naid-9"}
    assert nara_pilot.artwork_key_collisions(dup)["per_card_key"]["shared_keys_by_series_mix"] == {"within one series": 1}


def test_score_counts_empty_fields_as_their_own_class():
    read = {1: {"front": {"subject": {"original": "View of London"}, "author": {"original": "junk"}},
                "back": {}, "images": [{}, {}]}}
    labels = [{"naid": 1, "fields": {"subject": {"text": "View of London", "hand": "typed"},
                                     "author": {"text": None, "hand": "typed"},
                                     "material": {"text": None, "hand": "typed"}}}]
    s = nara_pilot.score(labels, read)
    assert set(s["by_field"]) == {"subject"}
    assert s["by_hand"]["typed"]["n"] == 1
    assert s["by_hand"]["empty"]["n"] == 2 and s["by_hand"]["empty"]["exact"] == 1
