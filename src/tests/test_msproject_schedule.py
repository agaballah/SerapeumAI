"""Independent version-scoped Microsoft Project schedule evidence acceptance."""
import json,os,shutil,re
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
import pytest
from src.engine.extractors.mpxj_wrapper import decode_schedule
from src.application.services.msproject_evidence import query_msproject,schedule_inspector
from src.tests.test_real_legacy_office import run_ingest
from src.infra.persistence.original_archive import sha256_file
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.project_backup import create_backup,restore_backup
from src.tests.test_model_independent_sync import until

def test_source_mspdi_unknown_float_and_missing_reader(tmp_path):
    path=tmp_path/"schedule.xml"
    path.write_text('<Project xmlns="http://schemas.microsoft.com/project"><Tasks><Task><UID>10</UID><Name>Demo</Name><WBS>1.1</WBS><Duration>PT8H0M0S</Duration><PredecessorLink><PredecessorUID>7</PredecessorUID><Type>1</Type></PredecessorLink></Task></Tasks></Project>')
    mpp=tmp_path/"unavailable.mpp"
    mpp.write_bytes(b"fake binary")
    with patch("src.engine.extractors.mpxj_wrapper.helper_paths",return_value=None):
        db=run_ingest(tmp_path,[path,mpp])
    try:
        rows=query_msproject(db)
        assert len(rows)==1
        task=json.loads(rows[0]["raw_json"])
        assert task["float_status"]=="UNKNOWN" and task["total_slack_tenths_minute"] is None
        assert task["duration_iso"]=="PT8H0M0S" and task["wbs"]=="1.1"
        rel=json.loads(query_msproject(db,record_kind="relation")[0]["raw_json"])
        assert rel["predecessor_uid"]=="7" and rel["lag_status"]=="UNKNOWN"
        assert "not computed" in schedule_inspector(db,rows[0]["file_version_id"])["consolidated_review"].lower()
        from src.tools.schedule_query_tool import ScheduleQueryTool
        assert "Microsoft Project" in ScheduleQueryTool(db).execute()
        assert "filter unavailable" in ScheduleQueryTool(db).execute(is_critical=True)
        row=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.file_ext='.mpp'").fetchone()
        assert row[0]=="PARTIAL" and json.loads(row[1])["mpp_reader_pending"]
        assert not db.execute("SELECT 1 FROM p6_activities").fetchone()
    finally:
        db.close_all_connections()

def test_mspdi_xml_rejects_dtd(tmp_path):
    path=tmp_path/"unsafe.xml"
    path.write_text('<!DOCTYPE Project [<!ENTITY v "unsafe">]><Project xmlns="http://schemas.microsoft.com/project"><Name>&v;</Name></Project>')
    with pytest.raises(ValueError,match="DTD"):
        decode_schedule(path,"MSPDI_SOURCE")

@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Real pinned MPP/MSPDI fixtures")
def test_real_mpp_and_paired_source_mspdi(tmp_path):
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    root=tmp_path/"project"
    root.mkdir()
    parent=tmp_path/"backups"
    parent.mkdir()
    inputs=[]
    for base in ("task-links","calendar-calendars","task-durations"):
        for ext in (".mpp",".xml"):
            p=root/(base+ext)
            shutil.copy2(fixtures/p.name,p)
            inputs.append(p)
    db=run_ingest(root,inputs)
    try:
        def records(path,kind):
            vid=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=?",(str(path),)).fetchone()[0]
            detail=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()[0])
            assert detail["schedule_status"]=="REVIEW_ONLY",detail
            rows=query_msproject(db,vid,kind,200)
            exact=db.execute("SELECT COUNT(*) FROM mspdi_records WHERE file_version_id=? AND record_kind=?",(vid,kind)).fetchone()[0]
            assert len(rows)==exact,("fixture exceeds review query budget",kind,exact)
            return vid,detail,[json.loads(x["raw_json"]) for x in rows]
        for base in ("task-links","calendar-calendars","task-durations"):
            mpp=root/(base+".mpp")
            xml=root/(base+".xml")
            vid,info,tasks=records(mpp,"task")
            _,_,expected=records(xml,"task")
            assert sha256_file(mpp)==sha256_file(fixtures/mpp.name)==info["original_sha256"]
            assert sha256_file(Path(db.root_dir)/info["derivative_archive_relpath"])==info["derivative_sha256"]
            t={r["uid"]:r for r in tasks if r["uid"]!="0"}
            e={r["uid"]:r for r in expected if r["uid"]!="0"}
            assert set(t)==set(e),(base,len(t),len(e))
            def duration_seconds(v):
                if v is None:
                    return None
                match=re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?",v)
                if not match:
                    return v
                h,m,sec=match.groups()
                return Decimal(h or "0")*3600+Decimal(m or "0")*60+Decimal(sec or "0")
            fields=("name","wbs","outline_level","start","finish","duration_iso","duration_format_code","total_slack_tenths_minute","free_slack_tenths_minute")
            def value(r,key):
                return duration_seconds(r[key]) if key=="duration_iso" else r[key]
            differences={key:[(uid,value(t[uid],key),value(e[uid],key)) for uid in t if value(t[uid],key)!=value(e[uid],key)] for key in fields}
            print("MPP_PAIRED_FIELDS",base,"tasks",len(t),"differences",differences)
            assert not any(differences[key] for key in ("name","wbs","outline_level","start","finish","duration_iso")), differences
            # Format and slack are recorded derivative-only, not certified. Report all differences.
            assert all(r["float_status"] in ("UNKNOWN","DERIVATIVE_REVIEW_ONLY") for r in tasks)
            if base=="task-links":
                _,_,relations=records(mpp,"relation")
                _,_,expected_rel=records(xml,"relation")
                def signatures(rows):
                    return sorted((r["successor_uid"],r["predecessor_uid"],str(r["type_code"]),str(r["lag_raw"]),str(r["lag_format_code"])) for r in rows)
                assert signatures(relations)==signatures(expected_rel)
                print("MPP_PAIRED_RELATIONS",len(relations))
            if base=="calendar-calendars":
                _,_,cal=records(mpp,"calendar")
                _,_,expected_cal=records(xml,"calendar")
                assert cal and expected_cal
                actual_names={r["fields"].get("Name") for r in cal}
                expected_names={r["fields"].get("Name") for r in expected_cal}
                # MPXJ emits an additional unnamed-resource calendar not in the
                # independent Microsoft XML. Never treat it as a verified source calendar.
                assert expected_names <= actual_names
                assert actual_names-expected_names=={"Unnamed Resource"}
                assert info["schedule_diagnostics"]["unnamed_resource_calendar_count"]==1
                actual_by_name={r["fields"].get("Name"):r for r in cal}
                expected_by_name={r["fields"].get("Name"):r for r in expected_cal}
                def hours(r):
                    return sorted((d.get("DayType"),d.get("DayWorking"),
                        sorted((w.get("FromTime"),w.get("ToTime")) for w in d["working_times"])) for d in r["weekdays"])
                for name,r in expected_by_name.items():
                    a=actual_by_name[name]
                    if r["fields"].get("IsBaseCalendar")=="1":
                        assert hours(a)==hours(r),(name,hours(a),hours(r))
                    else:
                        assert a["fields"].get("BaseCalendarUID")==r["fields"].get("BaseCalendarUID"),(name,a["fields"],r["fields"])
                print("MPP_PAIRED_CALENDARS",len(expected_names),"source names matched; extra unnamed resource held")
        saved=[(r["file_version_id"],r["source_uid"],r["raw_json"]) for r in query_msproject(db,limit=200)]
        assert saved and not db.execute("SELECT 1 FROM p6_activities").fetchone()
        db_path=db.db_path
        db.close_all_connections()
        backup=create_backup(root,db_path,parent)
        def displace():
            try:
                root.rename(tmp_path/"displaced")
                return True
            except PermissionError:
                return False
        until(displace,20)
        restore_backup(backup,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            assert [(r["file_version_id"],r["source_uid"],r["raw_json"]) for r in query_msproject(restored,limit=200)]==saved
            for kind in ("task","relation","calendar","project"):
                all_rows=restored.execute("SELECT raw_json FROM mspdi_records WHERE record_kind=?",(kind,)).fetchall()
                assert all_rows
            print("MPP_SOURCE_DERIVATIVE_RESTORED",len(saved),"review-only records")
        finally:
            restored.close_all_connections()
    finally:
        db.close_all_connections()

@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Real pinned MPP/MSPDI fixtures")
def test_real_mpp_same_path_revisions_and_corruption(tmp_path):
    from src.tests.test_model_independent_sync import create_manager,completed
    from src.application.jobs.ingest_file_job import IngestFileJob
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    path=tmp_path/"schedule.mpp"
    shutil.copy2(fixtures/"task-links.mpp",path)
    old=sha256_file(path)
    db=run_ingest(tmp_path,[path])
    manager=create_manager(db)
    try:
        prior=query_msproject(db,old,limit=200)
        assert prior and {r["file_version_id"] for r in query_msproject(db,limit=200)}=={old}
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            def changed(source,job):
                if source:
                    shutil.copyfile(source,path)
                else:
                    path.write_bytes(b"invalid MPP")
                digest=sha256_file(path)
                manager.submit(IngestFileJob(job,"offline",str(path)))
                until(lambda:completed(db,0) if db.execute("SELECT 1 FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone() else None,120)
                return digest
            new=changed(fixtures/"task-durations.mpp","revision")
            assert new!=old and query_msproject(db,old,limit=200)==prior
            assert {r["file_version_id"] for r in query_msproject(db,limit=200)}=={new}
            corrupt=changed(None,"corrupt")
            assert not query_msproject(db,limit=200)
            assert query_msproject(db,old,limit=200)==prior
            status,detail=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(corrupt,)).fetchone()
            assert status=="PARTIAL" and json.loads(detail)["schedule_status"]=="ARCHIVE_ONLY"
            for digest in (old,new,corrupt):
                rel=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(digest,)).fetchone()[0]
                assert sha256_file(Path(db.root_dir)/rel)==digest
            print("MPP_SAME_PATH_REVISIONS",old,new,corrupt,"current corruption held, prior exact retained")
    finally:
        manager.stop()
        db.close_all_connections()

@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Pinned public binary MPP variant pair")
def test_mounted_two_binary_mpp_versions_and_derivative_integrity(tmp_path):
    from types import SimpleNamespace
    from src.application.services.engineering_schedule_workflow import _read,review_schedule_workflow
    from src.application.services.file_inspector_presentation import resolve_inspector_version
    from src.application.services.engineering_context import set_engineering_context
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.jobs.extract_job import ExtractJob
    from uuid import uuid4
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    source=tmp_path/"Programme.mpp"
    a=fixtures/"task-links-modern-variant.mpp";b=fixtures/"task-links.mpp"
    shutil.copyfile(a,source);old=sha256_file(source)
    db=run_ingest(tmp_path,[source])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Public binary format variants")
        shutil.copyfile(b,source);new=sha256_file(source)
        assert old!=new
        jobs=[];manager=SimpleNamespace(submit=jobs.append)
        IngestFileJob(uuid4().hex,"offline",str(source)).run({"db":db,"manager":manager})
        for job in list(jobs):
            if isinstance(job,ExtractJob):job.run({"db":db,"manager":manager})
        def read(digest):
            return _read(db,resolve_inspector_version(db,file_version_id=digest))
        p,q=read(old),read(new)
        expected,_=decode_schedule(fixtures/"task-links.xml","MSPDI_SOURCE")
        assert set(p[1])==set(q[1])=={uid for kind,uid,data in expected if kind=="task"}
        def signatures(rows):
            keys=("predecessor_uid","successor_uid","type_code","lag_raw","lag_format_code")
            return sorted(tuple(str(row[k]) for k in keys) for row in rows)
        assert signatures(p[2])==signatures(q[2])==signatures([v for k,_,v in expected if k=="relation"])
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        query="Compare latest and prior revisions of Programme.mpp."
        work=run_mounted_chat_query(c,query)["engineering_work_run"]
        if p[0]==q[0]:
            assert work["state"]=="PROPOSED" and work["result"]["comparison_scope"]=="SAME_LOGICAL_MPP_DERIVATIVE_REVISIONS",work
            assert [x["source_sha256"] for x in work["inputs"]]==[old,new]
            assert not work["result"]["critical_path_computed"] and not work["can_govern_truth"]
            assert review_schedule_workflow(db,"offline",work["run_id"],"APPROVE","Reviewed binary variants only")["decision"]=="APPROVE"
        else:
            assert work["state"]=="HOLD" and "identity changed" in work["reason"],work
        print("MPP_BINARY_PAIR",work["state"],"same_native_identity",p[0]==q[0],"tasks",len(q[1]),"dependency_links",len(q[2]))
        meta=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(new,)).fetchone()[0])
        derivative=Path(db.root_dir)/meta["derivative_archive_relpath"]
        derivative.write_bytes(b"synthetic corrupt derivative")
        corrupt=run_mounted_chat_query(c,query)["engineering_work_run"]
        assert corrupt["state"]=="HOLD" and "derivative archive" in corrupt["reason"],corrupt
        assert sha256_file(source)==new
    finally:db.close_all_connections()


def test_mspdi_raw_source_preserves_unprojected_information(tmp_path):
    from xml.etree import ElementTree as ET
    path=tmp_path/"raw.xml"
    path.write_text('<Project xmlns="http://schemas.microsoft.com/project"><Name>Raw</Name>'
        '<Tasks><Task><UID>1</UID><ExtendedAttribute><FieldID>42</FieldID><Value>XX</Value></ExtendedAttribute></Task></Tasks>'
        '<Resources><Resource><UID>8</UID><Name>Engineer</Name></Resource></Resources>'
        '<Assignments><Assignment><TaskUID>1</TaskUID><ResourceUID>8</ResourceUID><TimephasedData><Value>PT2H</Value></TimephasedData></Assignment></Assignments></Project>')
    db=run_ingest(tmp_path,[path])
    try:
        records=query_msproject(db,record_kind="raw_xml_section")
        assert len(records)==4
        actual=[json.loads(r["raw_json"]) for r in records]
        def structure(el): return (el.tag, dict(el.attrib), el.text, [structure(c) for c in el])
        assert [structure(ET.fromstring(x["xml"])) for x in actual]==[structure(c) for c in ET.parse(path).getroot()]
        assert len(query_msproject(db,record_kind="task"))==1
        assert query_msproject(db,record_kind="raw_xml_root")
    finally:
        db.close_all_connections()

@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Pinned public MPP reader-cache qualification")
def test_mpp_pre_writer_cache_preserves_explicit_zero_and_unknown(tmp_path):
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    path=tmp_path/"task-durations.mpp"
    import shutil
    shutil.copy2(fixtures/"task-durations.mpp",path)
    db=run_ingest(tmp_path,[path])
    try:
        row=db.execute("SELECT diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()
        info=json.loads(row[0])
        assert info["mpp_cached_observations_status"]=="REVIEW_ONLY"
        assert info["mpp_cached_observations_count"]==111
        assert sha256_file(Path(db.root_dir)/info["mpp_cached_observations_archive_relpath"])==info["mpp_cached_observations_sha256"]
        records=query_msproject(db,record_kind="mpp_cached_field",limit=200)
        assert len(records)==111
        for record in records:
            fields=json.loads(record["raw_json"])["fields"]
            assert fields["free_slack"]=={"value":0.0,"units":"DAYS"}
            assert fields["total_slack"] is None
        assert "reader observations" in schedule_inspector(db,records[0]["file_version_id"])["consolidated_review"]
    finally:
        db.close_all_connections()


def test_windows_mpp_isolation_failure_preserves_source_no_unrestricted_fallback(tmp_path):
    from src.engine.extractors.mpxj_wrapper import MPXJWrapper
    source=tmp_path/"source.mpp"
    helper=tmp_path/"java.exe"
    source.write_bytes(b"MPP source")
    helper.write_bytes(b"trusted helper")
    with patch("src.engine.extractors.mpxj_wrapper.helper_paths",return_value=(helper,tmp_path,tmp_path)), \
         patch("src.engine.extractors.mpxj_wrapper._windows_mpp_isolation_required",return_value=True), \
         patch("src.infra.services.windows_dwg_isolation.run_mpp",side_effect=RuntimeError("isolation unavailable")) as isolated, \
         patch("subprocess.run") as unrestricted:
        result=MPXJWrapper().extract(str(source))
        assert isolated.call_count==1
        unrestricted.assert_not_called()
    assert result.metadata["schedule_status"]=="ARCHIVE_ONLY"
    assert result.metadata["mpp_reader_pending"] and not result.records
    assert "no unrestricted fallback" in result.metadata["coverage_holds"][0]
    assert source.read_bytes()==b"MPP source"


@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Pinned native MPP fixed field qualification")
def test_mpp_native_fixed_fields_source_and_unknown_total(tmp_path):
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    path=tmp_path/"task-durations.mpp"
    import shutil
    shutil.copy2(fixtures/"task-durations.mpp",path)
    db=run_ingest(tmp_path,[path])
    try:
        info=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0])
        assert info["mpp_native_fixed_status"]=="REVIEW_ONLY"
        assert info["mpp_native_fixed_summary"]["total_slack_map_status"]=="NOT_DECLARED_IN_CAPTURED_TASK_MAPS"
        rows=query_msproject(db,record_kind="mpp_native_fixed_field",limit=200)
        assert len(rows)==111
        for raw in rows:
            row=json.loads(raw["raw_json"])
            assert row["fields"]["total_slack"] is None
            assert row["fields"]["free_slack"]["value"]==0
            assert row["fields"]["actual_duration_units_code"]["value"]==53
            assert row["fields"]["actual_duration_units_code"]["bytes_hex"]=="3500"
            assert row["native_uid"]["value"]==int(row["uid"])
        review=schedule_inspector(db,rows[0]["file_version_id"])
        assert "NOT_DECLARED_IN_CAPTURED_TASK_MAPS" in review["consolidated_review"]
        assert "mpp_native_fixed_field" in review["raw_deterministic_extraction"]
    finally:db.close_all_connections()


def test_derivative_identity_reuses_bounded_xml_gate():
    from src.engine.extractors.mpxj_wrapper import derivative_identity_inventory,NS
    from src.engine.extractors.document_preflight import DocumentHold
    xml='<Resources xmlns="http://schemas.microsoft.com/project"><Resource><UID>7</UID></Resource></Resources>'
    def rows(text):
        return [{"data":{"record_kind":"raw_xml_section","source_kind":"MPP_DERIVATIVE","raw":{"tag":NS+"Resources","xml":text}}}]
    assert derivative_identity_inventory(rows(xml))["resources"]["counts"]=={"7":1}
    for malformed in ('<!DOCTYPE Resources [<!ENTITY x "arbitrary">]>'+xml.replace("7","&x;"),
                      xml.replace("<UID>7</UID>","<A>"*129+"7"+"</A>"*129)):
        with pytest.raises(DocumentHold):
            derivative_identity_inventory(rows(malformed))
