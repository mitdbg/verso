"""Unit tests for PaddleOCR / PaddleOCR-VL readers and fine-tuning dataset preparation."""
import io
import json
from pathlib import Path

from deployment.mosaic.mosaic_sources import paddle_finetune as PF
from deployment.mosaic.mosaic_sources import paddle_ocr as PO


def test_paddle_detections_register_and_extract_munich_card_fields():
    # Reference-scale (2435 px wide) synthetic Munich front card detections
    detections = [
        {"polygon": [[74, 308], [260, 308], [260, 338], [74, 338]], "text": "Classification", "score": 0.99},
        {"polygon": [[280, 308], [460, 308], [460, 338], [280, 338]], "text": "Painting", "score": 0.97},
        {"polygon": [[70, 437], [210, 437], [210, 467], [70, 467]], "text": "Author:", "score": 0.98},
        {"polygon": [[230, 437], [520, 437], [520, 467], [230, 467]], "text": "Rembrandt van Rijn", "score": 0.95},
        {"polygon": [[70, 571], [290, 571], [290, 601], [70, 601]], "text": "Measurements:", "score": 0.99},
        {"polygon": [[310, 571], [520, 571], [520, 601], [310, 601]], "text": "60 x 80 cm", "score": 0.96},
        {"polygon": [[837, 374], [990, 374], [990, 404], [837, 404]], "text": "Subject:", "score": 0.98},
        {"polygon": [[1010, 374], [1380, 374], [1380, 404], [1010, 404]], "text": "Portrait of a Man", "score": 0.94},
        {"polygon": [[1617, 427], [1820, 427], [1820, 457], [1617, 457]], "text": "Presumed", "score": 0.97},
        {"polygon": [[1650, 310], [1850, 310], [1850, 345], [1650, 345]], "text": "Mun. 4833", "score": 0.98},
    ]
    res = PO.read_side_paddle(detections, image_width=2435)
    assert res["reader"] == PO.PADDLE_LAYOUT_RULE
    assert res["side"] == "front"
    assert res["fields"]["classification"]["original"] == "Painting"
    assert res["fields"]["author"]["original"] == "Rembrandt van Rijn"
    assert res["fields"]["measurements"]["original"] == "60 x 80 cm"
    assert res["fields"]["subject"]["original"] == "Portrait of a Man"
    assert res["fields"]["card_number"]["original"] == "4833"


def test_paddle_vl_response_parsing_and_openai_compat_client(tmp_path: Path):
    img = tmp_path / "card.jpg"
    img.write_bytes(b"\xff\xd8\xff\xd9")

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({
                "choices": [{
                    "message": {
                        "content": '```json\n{"side": "front", "card_number": "4833", "author": "Eugène Boudin", "measurements": "40 x 55 cm"}\n```'
                    }
                }]
            }).encode("utf-8")

    got = PO.read_side_vl_openai_compat(img, opener=lambda _req: _FakeResp())
    assert got["reader"] == PO.PADDLE_VL_RULE
    assert got["side"] == "front"
    assert got["fields"]["card_number"]["original"] == "4833"
    assert got["fields"]["author"]["original"] == "Eugène Boudin"
    assert got["fields"]["measurements"]["original"] == "40 x 55 cm"
    assert got["fields"]["exit"]["original"] is None


def test_finetune_dataset_export_is_deterministic_and_leak_free(tmp_path: Path):
    examples = [
        {"card_id": f"card:{i}", "image": f"/data/cards/{i}_front.jpg", "side": "front",
         "fields": {"card_number": str(i), "author": "Boudin"}}
        for i in range(20)
    ]
    # Add back side for card:0 — must land in the exact same split as front side!
    examples.append({"card_id": "card:0", "image": "/data/cards/0_back.jpg", "side": "back",
                     "fields": {"arrival_date": "19.7.45"}})

    sft_dir = tmp_path / "sft"
    counts = PF.export_vl_sft_jsonl(examples, sft_dir, val_fraction=0.25)
    assert counts["train"] + counts["val"] == 21
    train_ids = {json.loads(ln)["card_id"] for ln in (sft_dir / "train.jsonl").read_text().splitlines()}
    val_ids = {json.loads(ln)["card_id"] for ln in (sft_dir / "val.jsonl").read_text().splitlines()}
    assert not (train_ids & val_ids)

    rec_dir = tmp_path / "rec"
    rec_counts = PF.export_paddle_rec_labels(
        [{"card_id": "card:1", "crop_path": "crops/1_author.jpg", "text": "Eugène\tBoudin\n"}],
        rec_dir,
        val_fraction=0.0,
    )
    assert rec_counts == {"train": 1, "val": 0}
    assert (rec_dir / "rec_gt_train.txt").read_text() == "crops/1_author.jpg\tEugène Boudin\n"

    paired = PF.pair_nara_with_dhm_transcripts(
        [{"naid": 167412168, "munich_no": "04833", "images": [{"local_path": "nara/4833.jpg"}]}],
        {"4833": {"munich_no_verbatim": "4833", "artist": "Boudin, Eugène", "depot": "Alt Aussee"}},
    )
    assert len(paired) == 1
    assert paired[0]["fields"]["author"] == "Boudin, Eugène"
    assert paired[0]["fields"]["depot_possessor"] == "Alt Aussee"
