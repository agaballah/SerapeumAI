"""Actual mounted intake: candidate facts and conflicts spanning independent files."""
from unittest.mock import patch

from src.tests.test_fact_source_review import pdf, docx, intake
from src.application.services.fact_source_review import (
    ASSERTION_TYPE, current_numeric_assertion_group,
)
from src.infra.persistence.database_manager import DatabaseManager

LABEL="Door D-01 clear width"
LINE=LABEL+": shall be 900 mm."
DIFFERENT=LABEL+": shall be 1000 mm."


def test_automatic_current_project_assertions(tmp_path):
    root=tmp_path/"project";root.mkdir()
    drawing=root/"Drawing.pdf";spec=root/"Spec.docx";other=root/"Other.pdf"
    a=pdf(drawing,[LINE],[LINE]);b=docx(spec,LINE)
    pdf(other,["Door D-02 clear width: shall be 1000 mm."])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Project",root=str(root))
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(root/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            intake(db,drawing);intake(db,spec);intake(db,other)
            group=current_numeric_assertion_group(db,"offline",LABEL,"mm")
            assert len(group)==2 and {x["value"] for x in group}=={"900"}
            assert sorted(len(x["inputs"][0]["location"]["occurrences"]) for x in group)==[1,2]
            assert not [x for x in db.get_open_conflicts("offline") if x["fact_type"]==ASSERTION_TYPE]
            change=root/"Change.pdf";c=pdf(change,[DIFFERENT]);intake(db,change)
            group=current_numeric_assertion_group(db,"offline",LABEL,"mm")
            assert len(group)==3 and {x["value"] for x in group}=={"900","1000"}
            conflicts=[x for x in db.get_open_conflicts("offline") if x["fact_type"]==ASSERTION_TYPE]
            assert len(conflicts)==1 and conflicts[0]["source_count"]==3
            values=conflicts[0]["values_parsed"]
            assert {x["status"] for x in values}=={"CANDIDATE"}
            assert {i["file_version_id"] for x in values for i in x["inputs"]}=={a,b,c}
            cid=conflicts[0]["conflict_id"]
            from src.domain.facts.repository import FactRepository
            repo=FactRepository(db)
            accepted=next(x["fact_id"] for x in group if x["value"]=="900")
            assert not repo.certify_fact(accepted)
            # Pending revision immediately removes the old value from the
            # comparison population, without deleting its evidence or receipt.
            pdf(change,[LINE]);intake(db,change,extract=False)
            assert {x["value"] for x in current_numeric_assertion_group(db,"offline",LABEL,"mm")}=={"900"}
            assert not db.resolve_conflict(cid,group[0]["fact_id"],"engineer")
            assert db.get_conflict_by_id(cid)["resolution"]=="UNRESOLVED"
            assert not [x for x in db.get_open_conflicts("offline") if x["fact_type"]==ASSERTION_TYPE]
            assert db.execute("SELECT COUNT(*) FROM facts WHERE fact_type=? AND status='HUMAN_CERTIFIED'",(ASSERTION_TYPE,)).fetchone()[0]==0
            # A newly introduced difference opens a new exact receipt.
            d=pdf(change,[LABEL+": shall be 1100 mm."]);intake(db,change)
            current=current_numeric_assertion_group(db,"offline",LABEL,"mm")
            new=next(x for x in db.get_open_conflicts("offline") if x["fact_type"]==ASSERTION_TYPE)
            assert new["conflict_id"]!=cid and new["current_evidence"]
            picked=next(x["fact_id"] for x in current if x["value"]=="900")
            assert db.resolve_conflict(new["conflict_id"],picked,"engineer")
            assert len(current_numeric_assertion_group(db,"offline",LABEL,"mm"))==2
            # Rebuilding the resolved source cannot resurrect the rejected value.
            from src.application.jobs.build_facts_job import BuildFactsJob
            BuildFactsJob("rebuild","offline","source_assertion",d).run({"db":db})
            assert len(current_numeric_assertion_group(db,"offline",LABEL,"mm"))==2
            assert repo.certify_fact(picked)
            assert db.get_conflict_by_id(new["conflict_id"])["resolution"]=="RESOLVED"
            # A later contradictory source must hold even an earlier
            # certified assertion in retrieval, without silently revoking it.
            from src.application.api.fact_api import FactQueryAPI
            api=FactQueryAPI(db)
            assert api.fact_list(ASSERTION_TYPE,"offline")["count"]==1
            later=root/"Later.pdf";pdf(later,[LABEL+": shall be 1200 mm."]);intake(db,later)
            assert api.fact_list(ASSERTION_TYPE,"offline")["count"]==0
            assert db.execute("SELECT status FROM facts WHERE fact_id=?",(picked,)).fetchone()[0]=="HUMAN_CERTIFIED"
    finally:
        db.close_all_connections()


def test_existing_project_builds_assertions_without_reimport(tmp_path):
    from src.tests.test_project_intake import mount
    from src.tests.test_model_independent_sync import until, completed, statuses
    from src.application.jobs.build_facts_job import BuildFactsJob
    root=tmp_path/"existing";root.mkdir()
    a=root/"A.pdf";b=root/"B.docx"
    pdf(a,[LINE]);docx(b,DIFFERENT)
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
        db,m,scanner=mount(root)
        try:
            with patch.object(BuildFactsJob,"_build_source_assertions",return_value={}):
                assert scanner.scan()["queued"]==2
                until(lambda:completed(db,1))
            before=sum(x[0]=="EXTRACT" for x in statuses(db))
            assert before==2
            assert not db.execute("SELECT 1 FROM facts WHERE fact_type=?",(ASSERTION_TYPE,)).fetchone()
            # Opening an existing project queues fact-only jobs from persisted
            # extraction rows. Repeated scan does not enqueue more.
            result=scanner.scan(manual=True)
            assert result["queued"]==0 and result["fact_builds_queued"]==2
            until(lambda:completed(db,1))
            assert sum(x[0]=="EXTRACT" for x in statuses(db))==before
            assert len([x for x in db.get_open_conflicts(root.name) if x["fact_type"]==ASSERTION_TYPE])==1
            assert scanner.scan()["fact_builds_queued"]==0
            assert not any(x[1]=="FAILED" for x in statuses(db))
        finally:
            scanner.close();m.stop();db.close_all_connections()


def test_chat_holds_current_contradictions_and_pending_revision(tmp_path):
    from types import SimpleNamespace
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.services.rag_service import RAGService
    from src.tests.test_mounted_current_evidence import Recorder
    from src.infra.persistence.original_archive import resolve_archive
    root=tmp_path/"project";root.mkdir()
    drawing=root/"Drawing.pdf";spec=root/"Spec.docx";other=root/"Other.pdf"
    a=pdf(drawing,[LINE],[LINE]);b=docx(spec,DIFFERENT);c=pdf(other,["Door D-02 clear width: shall be 1200 mm."])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Project",root=str(root))
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(root/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            for path in (drawing,spec,other):intake(db,path)
            model=Recorder()
            ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=model,rag=RAGService(db)),job_manager=None)
            query="What is the clear width of Door D-01?"
            answer=run_mounted_chat_query(ctl,query)
            assert answer["mode"]=="refused" and answer["compliance_status"]=="PROJECT_ASSERTION_CONFLICT"
            assert "900 mm" in answer["answer"] and "1000 mm" in answer["answer"] and "1200 mm" not in answer["answer"]
            assert {x["file_version_id"] for x in answer["citations"]}=={a,b}
            assert all(x["authority"]=="support_only" for x in answer["citations"])
            assert not model.prompts
            cad_worded=run_mounted_chat_query(ctl,"What is Door D-01 clear width dimension?")
            assert cad_worded["compliance_status"]=="PROJECT_ASSERTION_CONFLICT"
            assert "1000 mm" in run_mounted_chat_query(ctl,"List current project conflicts")["answer"]
            unrelated=run_mounted_chat_query(ctl,"What is Door D-02 clear width?")
            assert unrelated["mode"]=="answered" and "1200 mm" in unrelated["answer"] and "900 mm" not in unrelated["answer"]
            assert {x["file_version_id"] for x in unrelated["citations"]}=={c}
            path=resolve_archive(db.root_dir,b,db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(b,)).fetchone()[0])
            original=path.read_bytes();path.write_bytes(b"corrupted")
            held=run_mounted_chat_query(ctl,query)
            assert held["mode"]=="refused" and "failed verification" in held["answer"]
            path.write_bytes(original)
            revised=docx(spec,LINE);intake(db,spec,extract=False)
            pending=run_mounted_chat_query(ctl,query)
            assert pending["mode"]=="refused" and "awaiting fact verification" in pending["answer"] and "1000 mm" not in pending["answer"]
            # Complete the already registered version through the existing
            # extraction and assertion worker, not a fresh ingestion.
            from src.application.jobs.extract_job import ExtractJob
            from src.application.jobs.build_facts_job import BuildFactsJob
            from src.application.jobs.ingest_file_job import IngestFileJob
            jobs=[]
            manager=SimpleNamespace(submit=jobs.append)
            IngestFileJob("retry","offline",str(spec),force=True).run({"db":db,"manager":manager})
            for job in jobs:
                if isinstance(job,(ExtractJob,BuildFactsJob)):job.run({"db":db,"manager":manager})
            answer=run_mounted_chat_query(ctl,query)
            assert answer["mode"]=="answered" and "900 mm" in answer["answer"] and "1000 mm" not in answer["answer"]
            assert {x["file_version_id"] for x in answer["citations"]}=={a,revised}
            assert not model.prompts
    finally:db.close_all_connections()
