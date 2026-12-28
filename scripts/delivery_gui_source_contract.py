"""Source-stage expectations for existing installed GUI witness fixtures.

No GUI automation or model inference here. Verify exact current source
observations separately from engineering authority and no duplicate intake.
"""
from collections import Counter
import json


def verify_written_scope(conn, digest, backend):
    retired=conn.execute("""SELECT f.status FROM facts f JOIN fact_inputs i
                ON i.fact_id=f.fact_id WHERE f.fact_type='document.area_approx'
                AND i.file_version_id=?""",(digest,)).fetchall()
    assert not retired, "Historical automatic engineering area must not return"
    candidates=conn.execute("""SELECT f.status,f.value_json,i.location_json
               FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id
               WHERE f.fact_type='project.observation.written_quantity_occurrence'
               AND i.file_version_id=?""",(digest,)).fetchall()
    if backend=="pdfium":
        assert len(candidates)==1,candidates
        status,value,loc=candidates[0];value=json.loads(value);loc=json.loads(loc)
        assert status=="CANDIDATE" and value["number"]=="45" and value["unit"]=="square meters"
        assert value["literal"]=="45 square meters" and value["authority"]=="SOURCE_OBSERVATION_REVIEW_ONLY"
        assert value["context"]=="Scope includes generator room. Area is 45 square meters approx."
        assert loc["page"]==1 and loc["source_char_range"] and loc["manifest_sha256"]
        statements=conn.execute("""SELECT f.status,f.value_json FROM facts f JOIN fact_inputs i ON f.fact_id=i.fact_id
                WHERE f.fact_type='project.observation.native_statement' AND i.file_version_id=?""",(digest,)).fetchall()
        assert len(statements)==2 and all(s=="CANDIDATE" for s,_ in statements)
        assert {json.loads(v)["quote"] for _,v in statements}=={
                "Scope includes generator room. Area is 45 square meters approx.",
                "Contractor shall consider approved vendor requirements as per Vendor Manual."}
    else:
        assert not candidates, "Unqualified legacy native text must remain held"
        jobs=conn.execute("SELECT result_json FROM job_queue WHERE type_name='BUILD_FACTS' AND json_extract(payload_json,'$.snapshot_id')=? AND status='COMPLETED'",(digest,)).fetchall()
        assert len(jobs)==1
        coverage=json.loads(jobs[0][0])["source_written_quantity_coverage"]
        assert coverage["pages"][0]["status"]=="HOLD"


def verify_schedule_source_candidates(conn, vid, source_kind, all_rows):
    facts=conn.execute("""SELECT f.fact_type,f.status,f.value_json,i.location_json
            FROM facts f JOIN fact_inputs i ON f.fact_id=i.fact_id WHERE i.file_version_id=?""",(vid,)).fetchall()
    if source_kind=="MPP_DERIVATIVE":
        assert not facts
        return 0
    assert source_kind=="MSPDI_SOURCE"
    typed=[(kind,str(uid)) for kind,uid,_ in all_rows if kind in ("task","relation","project","calendar")]
    assert Counter(k for k,_ in typed)=={"task":17,"relation":8,"project":1,"calendar":1}
    got=[]
    for name,status,raw,location in facts:
        v=json.loads(raw);loc=json.loads(location);kind=v["record_kind"]
        assert name=="project.observation.mspdi_"+kind and status=="CANDIDATE"
        assert v["authority"]=="AUTHORED_SOURCE_OBSERVATION_ONLY" and v["source_kind"]=="MSPDI_SOURCE"
        assert loc["source_sha256"]==vid and loc["xml_locator"] and loc["typed_record_sha256"]
        got.append((kind,str(v["source_uid"])))
    assert len(got)==27 and Counter(got)==Counter(typed)
    return len(got)


def expected_fixed_jobs(native_count, schedule_suffixes, mixed):
    # Six base versions: 18 ingest/extract/link, four eligible fact builders,
    # one deferred document analysis. Two extra TXT versions from automatic
    # intake each add four jobs; one deliberately interrupted ingest remains.
    assert all(x in (".mpp",".xml") for x in schedule_suffixes)
    return 18+4+1+2*4+1+3*native_count+sum(4 if x==".xml" else 3 for x in schedule_suffixes)+(5 if mixed else 0)


def verify_fixed_job_population(conn, expected_sources, interrupted=True):
    """Verify exact historical/current synthetic source versions and queue identity.

    Each ext in the test has an independently declared applicable fact stage.
    FILE_LINKER is file-scoped (not version-scoped); revisions must each link,
    but never duplicate extract, ingest, or fact stage for a source version.
    """
    from pathlib import Path
    expected_versions=Counter(expected_sources)
    versions=conn.execute("SELECT file_version_id,file_id,source_path FROM file_versions").fetchall()
    assert Counter(Path(p).name for _,_,p in versions)==expected_versions
    by_version={v:(file_id,Path(path).name) for v,file_id,path in versions}
    expected_base=Counter(("FILE_LINKER",file_id) for _,file_id,_ in versions)
    expected_base.update(("INGEST_FILE",v) for v,_,_ in versions)
    expected_base.update(("EXTRACT",v) for v,_,_ in versions)
    builders={".txt":"source_assertion",".docx":"source_assertion",".xlsx":"register",
              ".pdf":"document",".xml":"schedule"}
    for v,_,name in versions:
        ext=Path(name).suffix.lower()
        if ext in builders:expected_base[("BUILD_FACTS",v,builders[ext])]+=1
        if ext==".pdf":expected_base[("ANALYZE_DOC",v)]+=1
    actual=Counter();crashes=0
    for job_id,typ,status,payload,result in conn.execute("SELECT job_id,type_name,status,payload_json,result_json FROM job_queue"):
        p=json.loads(payload or "{}");r=json.loads(result or "{}")
        if job_id=="synthetic-interrupted":
            assert typ=="INGEST_FILE" and status=="CANCELLED";crashes+=1;continue
        if typ=="INGEST_FILE":assert status=="COMPLETED";key=(typ,r["version_id"])
        elif typ=="EXTRACT":assert status=="COMPLETED";key=(typ,p["file_version_id"])
        elif typ=="FILE_LINKER":assert status=="COMPLETED";key=(typ,p["target_file_id"])
        elif typ=="BUILD_FACTS":
            assert status=="COMPLETED"
            v=p["snapshot_id"];key=(typ,v,p["builder_type"])
            assert r["fact_stage_binding"]=={"file_version_id":v,"extraction_run_id":p["source_run_id"],"builder_type":p["builder_type"]}
            assert conn.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=? AND run_id=?",(v,p["source_run_id"])).fetchone()[0]==1
        elif typ=="ANALYZE_DOC":assert status=="DEFERRED";key=(typ,p["file_version_id"])
        else:raise AssertionError("Unexpected duplicate/unregistered job type "+typ)
        actual[key]+=1
    assert actual==expected_base and crashes==int(interrupted),(actual-expected_base,expected_base-actual,crashes)
    return sum(actual.values())+crashes
