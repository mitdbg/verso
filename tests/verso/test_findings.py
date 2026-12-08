"""Provenance findings: a read-only folder served beside the graph, and off unless named."""
import json

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from services.verso import findings as PF
from services.verso.app import create_app
from services.verso.edge import EdgeSettings

IMAGE = "ab" * 12 + ".jpg"
CHECK = {"key": "number-size", "slug": "size", "name": "Size", "question": "q", "compares": [], "caution": "c", "coverage": False,
         "counts": {"finding": 1, "pass": 2, "could_not_check": 3, "out_of_scope": 0}, "asked": 6, "decided": 3, "could_not_check": []}
PICTURE = {"file": IMAGE, "rights": "Public domain", "source": "Wikimedia Commons", "caption": "c"}
FINDING = {"id": "size-Q1-769", "check": "number-size", "artifact": "Q1", "title": "Titanensturz", "artist": "Feuerbach", "summary": "Wikidata gives 117 × 90 cm.",
           "note": None, "sides": [{"label": "Wikidata", "images": [PICTURE]}]}
ARTIFACT = {"id": "Q1", "title": "Titanensturz", "findings": ["size-Q1-769"], "checks": [{"check": "number-size", "outcome": "finding", "reason": "r"}], "photo_links": []}
BUNDLE = {"format": 1, "generation": "g", "exported_at": "2026-11-06T00:00:00Z", "lead": "A finding is a lead", "hand_read": "h", "machine_reading": "m",
          "photo_link_label": "agrees with one blind model reader, no person checked", "records": [], "checks": [CHECK],
          "findings": [FINDING], "artifacts": [ARTIFACT], "photo_links": [{"id": "Q1-769"}]}


def test_a_list_row_never_uses_an_image_that_needs_a_credit():
    credited = {**PICTURE, "rights": "CC BY 3.0", "credit": "Sailko"}
    assert PF.first_image({"sides": [{"images": [credited]}, {"images": [PICTURE]}]}) == PICTURE
    assert PF.first_image({"sides": [{"images": [credited]}]}) is None


def make(tmp_path, bundle=BUNDLE):
    (tmp_path / "images").mkdir(exist_ok=True)
    (tmp_path / "images" / IMAGE).write_bytes(b"\xff\xd8\xff")
    (tmp_path / "findings.json").write_text(json.dumps(bundle), encoding="utf-8")
    return PF.Settings(tmp_path)


def client(findings):
    return TestClient(create_app(edge=EdgeSettings(), findings=findings, provenance_chat=APIRouter()))


@pytest.fixture()
def c(tmp_path):
    with client(make(tmp_path)) as test_client:
        yield test_client


def test_off_unless_a_folder_is_named():
    assert PF.Settings.from_env({}) is None
    assert PF.Settings.from_env({"ATLAS_FINDINGS_DIR": "  "}) is None
    with client(None) as off:
        assert off.get("/api/atlas/provenance/summary").status_code == 404
        assert off.get("/api/atlas/provenance/summary").json()["detail"] == "Provenance findings are not loaded on this server."
        assert off.get("/api/atlas/config").json()["provenance_findings"] is False


def test_the_summary_counts_every_outcome(c):
    body = c.get("/api/atlas/provenance/summary").json()
    assert body["checks"][0]["counts"] == CHECK["counts"]
    assert body["findings"] == 1 and body["photo_links"] == 1 and body["lead"] == "A finding is a lead"
    assert c.get("/api/atlas/config").json()["provenance_findings"] is True


def test_the_list_filters_and_carries_no_sides(c):
    page = c.get("/api/atlas/provenance/findings", params={"check": "size", "q": "feuerbach TITANEN"}).json()
    assert page["total"] == 1 and "sides" not in page["items"][0] and page["items"][0]["image"]["file"] == IMAGE
    assert c.get("/api/atlas/provenance/findings", params={"q": "nothing"}).json()["total"] == 0
    # The words alone are counted per check, whichever check is chosen, so the page's tabs can say what each holds.
    assert page["matched"] >= page["total"] and sum(page["by_check"].values()) == page["matched"]
    everything = c.get("/api/atlas/provenance/findings").json()
    assert everything["matched"] == everything["total"] and sum(everything["by_check"].values()) == everything["total"]
    assert c.get("/api/atlas/provenance/findings", params={"check": "nope"}).status_code == 422


def test_a_finding_and_an_artifact_answer_or_404(c):
    body = c.get("/api/atlas/provenance/findings/size-Q1-769").json()
    assert body["check_info"]["slug"] == "size" and body["lead"] == "A finding is a lead"
    assert c.get("/api/atlas/provenance/findings/none").status_code == 404
    artifact = c.get("/api/atlas/provenance/artifacts/Q1").json()
    assert artifact["checks"][0]["name"] == "Size" and artifact["finding_summaries"]["size-Q1-769"].startswith("Wikidata")
    assert c.get("/api/atlas/provenance/artifacts/none").status_code == 404


def test_only_a_content_hash_name_opens_a_file(c, tmp_path):
    (tmp_path / "findings.json.jpg").write_bytes(b"x")
    ok = c.get(f"/api/atlas/provenance/images/{IMAGE}")
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg" and "immutable" in ok.headers["cache-control"]
    for name in ("findings.json", "findings.json.jpg", "..%2Ffindings.json", "cd" * 12 + ".jpg", "ab.svg"):
        assert c.get(f"/api/atlas/provenance/images/{name}").status_code == 404


def test_the_pages_shell_carries_no_map_picture_and_no_graph_data(tmp_path):
    index = ('<html><head><title>Almagest Atlas</title><meta name="description" content="Places" />'
             '<link rel="preconnect" href="https://tiles.example" /><style>html{}</style></head><body>'
             '<div id="root"><div class="boot"><h1>Almagest Atlas</h1><div>Records of the ancient Greek world</div></div></div>\n'
             '<script>window.__first=1</script><script type="module" src="/assets/index-a.js"></script></body></html>')
    (tmp_path / "index.html").write_text(index, encoding="utf-8")
    (tmp_path / "assets").mkdir()
    with TestClient(create_app(static_root=str(tmp_path), edge=EdgeSettings(), findings=None, provenance_chat=APIRouter())) as c:
        page = c.get("/provenance/finding/x")
        assert page.status_code == 200
        for gone in ("Almagest", "ancient Greek", "__first", "__atlasBoot", "tiles.example"):
            assert gone not in page.text
        assert '<div id="root"></div>' in page.text and "/assets/index-a.js" in page.text
        assert "Verso" in page.text
    assert PF.is_page("provenance") and PF.is_page("provenance/findings") and not PF.is_page("provenances")


def test_an_incomplete_file_is_a_stated_error_on_every_route(tmp_path):
    bundle = {k: v for k, v in BUNDLE.items() if k != "checks"}
    with client(make(tmp_path, bundle)) as broken:
        for path in ("summary", "findings", "findings/size-Q1-769", "artifacts/Q1", "photo-links"):
            answer = broken.get(f"/api/atlas/provenance/{path}")
            assert answer.status_code == 500 and "incomplete" in answer.json()["detail"]


def test_a_file_whose_parts_do_not_join_is_a_stated_error(tmp_path):
    no_caution = {**CHECK}
    del no_caution["caution"]
    stray = {**FINDING, "check": "number-other"}
    orphan = {**ARTIFACT, "findings": ["none"]}
    for bundle in ({**BUNDLE, "checks": [no_caution]}, {**BUNDLE, "findings": [stray]}, {**BUNDLE, "artifacts": [orphan]}):
        with client(make(tmp_path, bundle)) as broken:
            answer = broken.get("/api/atlas/provenance/artifacts/Q1")
            assert answer.status_code == 500 and "incomplete" in answer.json()["detail"]


def test_a_broken_file_is_an_error_not_an_empty_page(tmp_path):
    settings = make(tmp_path)
    (tmp_path / "findings.json").write_text("not json", encoding="utf-8")
    with client(settings) as broken:
        answer = broken.get("/api/atlas/provenance/summary")
        assert answer.status_code == 500 and "could not be read" in answer.json()["detail"]
    make(tmp_path, {**BUNDLE, "format": 2})
    with client(settings) as wrong:
        assert wrong.get("/api/atlas/provenance/summary").status_code == 500
