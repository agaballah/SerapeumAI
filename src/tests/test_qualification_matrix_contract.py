"""Qualification uses the existing source/restore runner, not a new acceptance master."""
import ast,copy,json,hashlib
from pathlib import Path
from datetime import datetime,timezone
import pytest
from tools.run_successor_operation import score_required_items,qualification_batch_inputs

ROOT=Path(__file__).resolve().parents[2]
SCORE=ROOT/"benchmark/manifests/PUBLIC_CORPUS_ACCURACY_SCORECARD.json"


def matrix():
    return json.loads(SCORE.read_bytes())["general_qualification"]["qualification_matrix_v2"]


def test_all_existing_routes_and_source_evidence_classes_preserved():
    raw=json.loads(SCORE.read_bytes());m=matrix()
    registry=next(ast.literal_eval(n.value) for n in ast.walk(ast.parse((ROOT/"src/application/jobs/ingest_file_job.py").read_text())) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="extractor_map" for t in n.targets))
    assert {r["extension"]:r["production_route"] for r in m["routes"]}==registry
    assert {r["extension"] for r in m["routes"] if r["historical_31"]}=={r["extension"] for r in raw["extensions"]}
    assert set(registry)-{r["extension"] for r in raw["extensions"]}=={".rfa"}
    suites={s["id"]:s for s in m["source_suites"]};assert len(suites)==16
    for r in m["routes"]:
        assert r["source_suites"]
        assert r["final_qualification"]==("OPEN_A16_SCHEDULE_SUBTYPE" if r["extension"]==".xml" else "OPEN")
        assert all(r["extension"] in suites[s]["routes"] for s in r["source_suites"])
        assert r["distinct_restored_suffix_sha_receipts"]>0
        for f in r["latest_scoped_evidence"]["receipts"]:assert (SCORE.parent/f).is_file()
    assert len({(r["extension"],r["sha256"]) for r in m["inventory"]["prior_receipt_index"]})==m["inventory"]["distinct_restored_suffix_sha_receipts"]
    for s in suites.values():
        assert s["required_A"] and s["final_holdout_slots"] and s["independent_oracle"]
        for receipt in s["development_receipts"]:assert (SCORE.parent/receipt).is_file()


def test_strict_metric_wrong_missing_extra_duplicate_and_critical():
    source=[{"id":str(i),"value":i,"critical":i==0} for i in range(100)]
    observed=copy.deepcopy(source);observed[1]["value"]=99;observed.pop(2);observed.extend([{"id":"3","value":3},{"id":"extra","value":7}])
    r=score_required_items(source,observed,held_ids=["2"])
    assert (r["correct"],r["wrong"],r["missing"],r["unexpected"],r["held"])==(98,1,1,2,1)
    assert r["recall_pct"]==98 and r["precision_pct"]<98 and r["passed"]
    observed[0]["value"]=999
    r=score_required_items(source,observed,held_ids=["2"])
    assert not r["passed"] and r["critical_failures"]==["0"]
    with pytest.raises(ValueError):score_required_items(source,observed,held_ids=["3"])
    assert not score_required_items([],[])["passed"]
    assert score_required_items([],[],negative_control=True)["passed"]
    assert not score_required_items([],observed[:1],negative_control=True)["passed"]
    assert not score_required_items([{"id":"1","value":1}], [{"id":"1","value":"1"}])["passed"]


def test_freeze_rejects_changed_source_oracle_and_previously_seen_holdout(tmp_path):
    source=tmp_path/"source.txt";source.write_text("test")
    oracle=tmp_path/"truth.json";oracle.write_text('{"expected":["test"]}')
    h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    entry={"file":source.name,"sha256":h(source),"bytes":source.stat().st_size,"source_url":"https://example.org/source.txt",
        "publisher":"Test publisher","source_family":"synthetic-test-only","producer_version":"1","language":"en","complexity":"control","class_id":"A01","slot":1,
        "oracle_file":oracle.name,"oracle_sha256":h(oracle),"oracle_scope":"all lines","independence_audit":"synthetic test fixture; not actual acceptance"}
    batch={"schema":"serapeum.qualification.batch/v1","purpose":"development","frozen_at_utc":datetime.now(timezone.utc).isoformat(),"inputs":[entry]}
    m=matrix();assert qualification_batch_inputs(batch,tmp_path,m)==[entry]
    oracle.write_text("changed")
    with pytest.raises(ValueError,match="oracle mismatch"):qualification_batch_inputs(batch,tmp_path,m)
    oracle.write_text('{"expected":["test"]}')
    batch["purpose"]="holdout";m["inventory"]["prior_observed_source_sha_exclusion"].append(h(source))
    with pytest.raises(ValueError,match="previously inspected"):qualification_batch_inputs(batch,tmp_path,m)
    batch["purpose"]="development";source.write_text("changed")
    with pytest.raises(ValueError,match="source bytes mismatch"):qualification_batch_inputs(batch,tmp_path,m)


def test_literal_region_metric_distinguishes_unscored_words_and_geometry():
    from tools.run_successor_operation import score_literal_regions
    anchors=[{"id":1,"literal":'25"',"bbox_px":[0,0,10,10],"critical":True},{"id":2,"literal":"B","bbox_px":[20,0,30,10]}]
    words=[{"text":"25”","bbox_px":[0,0,5,5]},{"text":"B","bbox_px":[22,0,25,5]},{"text":"false","bbox_px":[40,0,45,5]}]
    r=score_literal_regions(anchors,words,(1,1),typography_quotes=True)
    assert r["correct"]==2 and r["outside_word_count"]==1 and not r["qualification_eligible"]
    r=score_literal_regions(anchors,words,(1,1),typography_quotes=True,complete_scope=True)
    assert r["correct"]==2 and r["unexpected"]==1 and not r["passed"]
    r=score_literal_regions(anchors,words,(1,1),typography_quotes=False)
    assert r["critical_failures"]==["1"]


def test_no_text_region_false_positive_is_not_positive_recall():
    from tools.run_successor_operation import score_literal_regions
    oracle=[{"id":1,"literal":"7","bbox_px":[0,0,10,10]},{"id":2,"literal":"","bbox_px":[20,0,30,10]}]
    words=[{"text":"7","bbox_px":[1,1,5,5]},{"text":"false","bbox_px":[21,1,25,5]}]
    r=score_literal_regions(oracle,words,(1,1))
    assert r["expected"]==1 and r["correct"]==1 and r["unexpected"]==1 and r["negative_false_positive_regions"]==1
    assert not r["passed"]
    r=score_literal_regions([oracle[1]],[],(1,1),complete_scope=True,negative_control=True)
    assert r["negative_regions"]==1 and r["expected"]==0 and r["passed"]


def test_persisted_ocr_lanes_remain_independent_and_candidate_only():
    from tools.run_successor_operation import score_persisted_ocr_lanes
    a=[{"id":"a","literal":"A","bbox_px":[0,0,10,10]},
       {"id":"b","literal":"B","bbox_px":[20,0,30,10]}]
    w1={"text":"A","bbox_px":[1,1,5,5]}
    w2={"text":"B","bbox_px":[21,1,25,5]}
    frame={"width":40,"height":20,"coordinate_space":"original_image_pixels_top_left"}
    p=dict(frame,status="OCR_UNVERIFIED",words=[w1])
    m={"ocr_regions":p,"ocr_candidates":dict(frame,passes=[
        {"status":"UNVERIFIED","words":[w2]},
        {"status":"UNVERIFIED","words":[w1,w2]},
        {"status":"UNVERIFIED","words":[{"text":"B","bbox_px":[30,1,45,5]}]},
        {"status":"UNAVAILABLE","reason":"MODEL_NOT_AVAILABLE","words":[]}])}
    r=score_persisted_ocr_lanes(a,m,(40,20),complete_scope=True)
    assert [x["score"]["correct"] if x["score"] else None for x in r]==[1,1,2,None,None]
    assert r[2]["score"]["passed"] and not r[2]["qualification_eligible"]
    assert r[3]["reason"]=="INVALID_SOURCE_WORD_GEOMETRY"
    assert r[4]["reason"]=="MODEL_NOT_AVAILABLE"
    assert not score_persisted_ocr_lanes(a,m,(40,20))[0]["qualification_eligible"]
