"""Unit tests for MOSAIC Tracks 1–4:
- Track 1: Multi-object / wall / catalog artwork crop detection
- Track 2: Entity-resolution collision splitting & typed Human Trail extraction
- Track 3: Diplomatie 209SUP privacy/taxonomy, Lexikon factual authorities
- Track 4: Live benchmark grading helpers
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
for p in (REPO_ROOT, REPO_ROOT / "deployment" / "provenance", REPO_ROOT / "akmon" / "src"):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from deployment.provenance import akmon_entity_resolution_fix as er
from deployment.provenance import akmon_human_trail as ht
from deployment.provenance.provenance_sources import extended_open_sources as eos
from deployment.provenance.provenance_sources import mosaic_gap_sources as mgs


def test_detect_artwork_crops_finds_two_framed_paintings_on_wall() -> None:
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from scripts import visual_match_full as vmf
    # Synthetic archival gallery wall (640x480 light wall with two textured dark-framed paintings)
    rng = np.random.default_rng(42)
    wall = np.full((480, 640), 235, dtype=np.uint8)
    # Top microfilm stamp (should be ignored)
    cv2.rectangle(wall, (180, 10), (460, 42), 30, -1)
    # Left framed painting
    cv2.rectangle(wall, (40, 120), (260, 380), 25, 6)
    wall[130:370, 50:250] = rng.integers(50, 210, size=(240, 200), dtype=np.uint8)
    # Right framed painting
    cv2.rectangle(wall, (350, 110), (590, 390), 25, 6)
    wall[120:380, 360:580] = rng.integers(40, 200, size=(260, 220), dtype=np.uint8)

    ok, buf = cv2.imencode(".jpg", wall)
    assert ok
    boxes = vmf.detect_artwork_crops(buf.tobytes(), max_crops=3)
    assert len(boxes) >= 2, f"Expected >=2 detected framed paintings, got {boxes}"
    # None of the boxes should be just the top microfilm strip
    for x1, y1, x2, y2 in boxes:
        assert (y2 - y1) >= 100


def test_er_fix_catches_mnr00380_collisions_and_keeps_valid_variants() -> None:
    # 1. Space-split Munich 10 from Card 10 690
    card_natoire = {
        "artist": "Natoire, C I",
        "title": "Der Fischzug",
        "caption": "Card 10 690 Aussee 5904, image 1 of 2",
        "numbers": [{"kind": "munich", "norm": "10"}, {"kind": "munich", "norm": "10690"}],
        "obj_cat": er.classify_object_category("Der Fischzug"),
    }
    card_cupboard = {
        "artist": "",
        "title": "one panel from a cupboard",
        "caption": "Card 10 No 2920, image 1 of 2",
        "numbers": [{"kind": "munich", "norm": "10"}],
        "obj_cat": er.classify_object_category("one panel from a cupboard"),
    }
    reason1 = er.evaluate_edge_collision("same_munich_number", "10", card_natoire, card_cupboard)
    assert reason1 and "split-digit" in reason1

    # 2. Distinct artists (Natoire vs Lemoyne)
    card_lemoyne = {
        "artist": "Lemoyne, J B",
        "title": "Bust of Louis XV",
        "caption": "Card 10 Aussee 10",
        "numbers": [{"kind": "munich", "norm": "10"}],
        "obj_cat": er.classify_object_category("Bust of Louis XV"),
    }
    reason2 = er.evaluate_edge_collision("same_munich_number", "10", card_natoire, card_lemoyne)
    assert reason2 is not None

    # 3. Incompatible object categories (Painting vs Bench/Sitzbank)
    notice_adoration = {
        "artist": "Anonyme",
        "title": "L'Adoration des Mages",
        "caption": "",
        "numbers": [{"kind": "munich", "norm": "6264"}],
        "obj_cat": er.classify_object_category("L'Adoration des Mages"),
    }
    goering_bench = {
        "artist": "Italienisch (17. Jhrdt)",
        "title": "Sitzbank, Zusammensetzung: in drei Abteilungen",
        "caption": "",
        "numbers": [{"kind": "munich", "norm": "6264"}],
        "obj_cat": er.classify_object_category("Sitzbank, Zusammensetzung: in drei Abteilungen"),
    }
    reason3 = er.evaluate_edge_collision("same_munich_number", "6264", notice_adoration, goering_bench)
    assert reason3 and "incompatible object categories" in reason3

    # 3b. Distinct French MNR catalog IDs (MNR 380 vs MNR 897 sharing Linz 2898)
    notice_380 = {"id": "notice:MNR00380", "artist": "Anonyme", "title": "L'Adoration des Mages", "numbers": [], "obj_cat": "painting"}
    notice_897 = {"id": "notice:MNR00897", "artist": "NATOIRE Charles-Joseph", "title": "La Pêche", "numbers": [], "obj_cat": "painting"}
    reason3b = er.evaluate_edge_collision("same_linz_number", "2898", notice_380, notice_897)
    assert reason3b and "MNR catalog IDs" in reason3b

    # 4. Legitimate spelling variants MUST NOT conflict
    rec_n1 = {
        "artist": "NATOIRE Charles-Joseph",
        "title": "La Pêche",
        "caption": "",
        "numbers": [{"kind": "munich", "norm": "10690"}],
        "obj_cat": er.classify_object_category("La Pêche"),
    }
    rec_n2 = {
        "artist": "Natoire, Charles Joseph C",
        "title": "Girls Fishing",
        "caption": "Card 10690 Aussee 5904",
        "numbers": [{"kind": "munich", "norm": "10690"}],
        "obj_cat": er.classify_object_category("Girls Fishing"),
    }
    assert er.evaluate_edge_collision("same_munich_number", "10690", rec_n1, rec_n2) is None
    assert not er.artists_conflict("Lucas Cranach the Elder", "Kranach, Lukas")


def test_mosaic_gap_sources_privacy_and_taxonomy(tmp_path: Path) -> None:
    # Address stripping keeps city/country, strips street address
    assert "Reinerstrasse" not in mgs._strip_street_address("40 Reinerstrasse Vienne")
    assert "Vienne" in mgs._strip_street_address("40 Reinerstrasse Vienne")
    assert "Paris" in mgs._strip_street_address("53, rue St Dominique - Paris c/o Mme RHEIMS, 1, rue Noisiel - Paris")
    assert "Dominique" not in mgs._strip_street_address("53, rue St Dominique - Paris c/o Mme RHEIMS")

    # Excel serial date conversion (14001 = 1938-05-01)
    assert mgs._excel_date_to_str("14001") == "1938-05-01"
    assert mgs._excel_date_to_str("1940 - 44") == "1940 - 44"

    # Q3 Object Taxonomy
    assert mgs.classify_object_type("PEINTURE huile sur toile")[0] == "painting"
    assert mgs.classify_object_type("Fauteuil Louis XV mobilier")[0] == "furniture"
    assert mgs.classify_object_type("Argenterie candélabre en argent")[0] == "decorative_metal_silver"
    assert mgs.classify_object_type("Torah Menorah Judaica")[0] == "judaica_ritual"
    assert mgs.classify_object_type("Tapisserie Gobelin")[0] == "textile_tapestry"

    # Lexikon factual-only extraction (zero prose republished)
    art_dir = tmp_path / "lexikon_provenienzforschung" / "article"
    art_dir.mkdir(parents=True)
    (art_dir / "altaussee.html").write_text(
        "<html><head><title>Altaussee, Salzbergwerk | Lexikon Provenienzforschung</title></head>"
        "<body><p>Private copyright prose that must never appear in node attributes.</p></body></html>",
        encoding="utf-8",
    )
    run = mgs.LexikonAuthoritySource(raw_root=tmp_path).run("test-run")
    assert len(run.facts) == 1
    fact = run.facts[0]
    assert fact.node_id == "authority:lexikon_at:altaussee"
    assert fact.attrs["preferred_label"] == "Altaussee, Salzbergwerk"
    assert "copyright prose" not in json.dumps(fact.attrs)


def test_human_trail_extractor_tier0_compliance() -> None:
    rec_body = {
        "source": {"name": "French Ministry of Foreign Affairs (Archives diplomatiques 209SUP)"},
        "object_category": "painting",
        "fields": [
            {"label": "Object category", "value": "painting"},
            {"label": "Claimant / owner", "value": "Succession L-L. DREYFUS"},
            {"label": "Loss locality", "value": "Paris"},
            {"label": "Loss date", "value": "1940 - 44"},
            {"label": "Circumstances of loss", "value": "Spoliation ERR / M-Aktion"},
            {"label": "Discovery depot", "value": "Neuschwanstein"},
            {"label": "Restituted", "value": "OUI"},
            {"label": "Restitution date", "value": "1947"},
        ],
    }
    ext = ht.extract_human_trail_for_record("mae209sup:209SUP_738:00001", "diplomatie_209sup", "La Bergère", rec_body)
    assert len(ext["events"]) == 2
    kinds = {e["kind"] for e in ext["events"]}
    assert kinds == {"seizure", "restitution"}
    seiz = [e for e in ext["events"] if e["kind"] == "seizure"][0]
    assert seiz["duress"] == "reported"
    blob = json.dumps(ext).lower()
    assert "perpetrator" not in blob
    assert "proves looting" not in blob


def test_extended_open_sources_rijksmuseum_and_smithsonian() -> None:
    import xml.etree.ElementTree as ET

    lido_xml = """
    <lido:lido xmlns:lido="http://www.lido-schema.org">
      <lido:lidoRecID>NL-AsdRM/lido/12345</lido:lidoRecID>
      <lido:objectPublishedID>http://hdl.handle.net/10934/RM0001.COLLECT.12345</lido:objectPublishedID>
      <lido:descriptiveMetadata xml:lang="en">
        <lido:objectClassificationWrap>
          <lido:objectWorkTypeWrap><lido:objectWorkType><lido:term>painting</lido:term></lido:objectWorkType></lido:objectWorkTypeWrap>
        </lido:objectClassificationWrap>
        <lido:objectIdentificationWrap>
          <lido:titleWrap><lido:titleSet><lido:appellationValue xml:lang="en">Still Life</lido:appellationValue></lido:titleSet></lido:titleWrap>
          <lido:repositoryWrap><lido:repositorySet><lido:workID>SK-A-4999</lido:workID></lido:repositorySet></lido:repositoryWrap>
        </lido:objectIdentificationWrap>
        <lido:eventWrap>
          <lido:eventSet><lido:event>
            <lido:eventType><lido:term>Production</lido:term></lido:eventType>
            <lido:eventActor><lido:actorInRole><lido:actor><lido:nameActorSet><lido:appellationValue>Willem Claesz Heda</lido:appellationValue></lido:nameActorSet></lido:actor></lido:actorInRole></lido:eventActor>
            <lido:eventDate><lido:displayDate>1634</lido:displayDate></lido:eventDate>
          </lido:event></lido:eventSet>
          <lido:eventSet><lido:event>
            <lido:eventType><lido:term>Acquisition</lido:term></lido:eventType>
            <lido:eventDate><lido:displayDate>1948</lido:displayDate></lido:eventDate>
            <lido:eventDescriptionSet><lido:descriptiveNoteValue>On loan from SNK (NK 1842, ex-Goudstikker)</lido:descriptiveNoteValue></lido:eventDescriptionSet>
          </lido:event></lido:eventSet>
        </lido:eventWrap>
      </lido:descriptiveMetadata>
    </lido:lido>
    """
    rec = eos.parse_rijksmuseum_lido_element(ET.fromstring(lido_xml))
    assert rec is not None
    assert rec["record_id"] == "rijks:SK-A-4999"
    assert rec["artist"] == "Willem Claesz Heda"
    assert any(n["kind"] == "nk" and n["norm"] == "1842" for n in rec["numbers"])

    # Smithsonian: CC0 + dealer keyword passes; non-CC0 rejected; unrelated resume rejected
    si_ok = eos.parse_smithsonian_edan_line(
        {
            "id": "aaa_knoedler_01",
            "title": "Knoedler Gallery correspondence, 1938-1945",
            "content": {
                "metadata_usage": {"access": "CC0"},
                "freetext": {"setName": [{"content": "Jacques Seligmann & Co. records"}]},
            },
        },
        unit="aaa",
    )
    assert si_ok is not None and si_ok["record_id"] == "smithsonian:aaa:aaa_knoedler_01"
    assert eos.parse_smithsonian_edan_line({"id": "x", "title": "Resume", "content": {"metadata_usage": {"access": "CC0"}}}, unit="aaa") is None
    assert eos.parse_smithsonian_edan_line({"id": "y", "title": "Knoedler", "content": {"metadata_usage": {"access": "Restricted"}}}, unit="aaa") is None


def test_chat_config_provenance_openrouter_provider(monkeypatch) -> None:
    from services.verso.chat.config import ChatConfig
    from services.verso.chat.prompt import provenance_prompt

    rendered = provenance_prompt("okg:provenance:gen:test", "server info")
    assert "okg:provenance:gen:test" in rendered
    assert "provenance_record" in rendered

    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_PROVIDER", "openrouter")
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_MODEL", "anthropic/claude-sonnet-4.5")
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_OPERATORS_ONLY", "0")
    cfg = ChatConfig.provenance_from_env()
    assert cfg.provider == "openrouter"
    assert cfg.model == "anthropic/claude-sonnet-4.5"
    assert cfg.key_vars == ("OPENROUTER_KEY_FILE", "OPENROUTER_API_KEY")
    assert cfg.operators_only is False
    assert cfg.forbidden_tools == ("query",)


def test_search_folding_highlighting_and_visual_search_status() -> None:
    from services.verso.pg_store import _build_work_match, _fold_text, _highlight_snippet, _parse_tsquery
    from services.verso.visual_search import VisualSearchEngine

    assert _fold_text("Albrecht Dürer — München / Göring / Straßburg") == "albrecht durer — munchen / goring / strassburg"
    assert _parse_tsquery("Dürer") == _parse_tsquery("Durer") == "durer:*"
    snip = _highlight_snippet("Acquired via Galerie Karl Haberstock, Berlin, 1941.", ["karl", "haberstock"])
    assert "\u0002Karl\u0003" in snip and "\u0002Haberstock\u0003" in snip

    m = _build_work_match(
        {
            "id": "work:1",
            "title": "Portrait",
            "artist": "Unknown",
            "kind_label": "French notice",
            "search_actors": "Karl Haberstock ; Jacques Goudstikker",
            "search_numbers": "mnr 234 MNR00234",
            "search_provenance": "",
        },
        ["haberstock"],
    )
    assert m is not None and m["where"] == "Dealer / Actor" and "\u0002Haberstock\u0003" in m["snippet"]

    st = VisualSearchEngine(index_dir=Path("/nonexistent/visual-index")).status()
    assert st["available"] is False and st["reason"]
