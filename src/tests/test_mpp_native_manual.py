"""Native manual source observations: literal text, version masks, row integrity."""
import json
import os
from pathlib import Path
import shutil
import pytest

from src.engine.extractors.mpp_native_manual import decode_text,flag_layout,validate_manual_receipt
from src.application.services.msproject_evidence import query_msproject,schedule_inspector
from src.tests.test_msproject_schedule import run_ingest


def test_native_manual_literal_empty_and_nonempty():
    raw="AAA\x00".encode("utf-16-le")
    assert decode_text(len(raw).to_bytes(4,"little")+raw)["value"]=="AAA"
    assert decode_text(b"\x02\x00\x00\x00\x00\x00")["status"]=="SOURCE_EXPLICIT_EMPTY_TEXT"
    assert decode_text(b"\x02\x00\x00\x00\x00\xd8")["status"]=="SOURCE_TEXT_ENCODING_HOLD"
    with pytest.raises(ValueError):decode_text(b"\x04\x00\x00\x00\x00\x00")
    assert flag_layout(14)["manual"]==(8,8) and flag_layout(16)["manual"]==(8,128)
    with pytest.raises(ValueError):flag_layout(13)


@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Pinned manual native MPP14 fixture")
def test_mpp_manual_native_literal_text_and_source_flags(tmp_path):
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    src=tmp_path/"task-textvalues.mpp"
    shutil.copy2(fixtures/src.name,src)
    db=run_ingest(tmp_path,[src])
    try:
        info=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0])
        assert info["mpp_native_manual_status"]=="REVIEW_ONLY"
        rows=query_msproject(db,record_kind="mpp_native_manual_field",limit=200)
        by_uid={row["source_uid"]:json.loads(row["raw_json"]) for row in rows}
        assert len(by_uid)==4
        for uid,key,value in (("1","start_text","AAA"),("2","finish_text","BBB"),("3","duration_text","CCC")):
            row=by_uid[uid]
            assert row["flags"]["manual"]["value"] is True
            assert row["texts"][key]["decoded_source_observation"]["value"]==value
            assert row["fields"]["displayed_start"]["decoded_source_observation"]["value_iso"]=="2018-10-18T08:00:00"
        review=schedule_inspector(db,rows[0]["file_version_id"])
        assert "mpp_native_manual_field" in review["raw_deterministic_extraction"]
        assert "Native manual fields: REVIEW_ONLY" in review["consolidated_review"]
    finally:db.close_all_connections()
