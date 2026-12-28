"""Source-only actual managed selected model, never assemble an app installer."""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import re
import socket
import pytest

@pytest.mark.skipif(not os.environ.get("SERAPEUM_SELECTED_RUNTIME_ROOT") and os.environ.get("SERAPEUM_REQUIRE_LIVE_COORDINATOR")!="1",reason="Actual verified selected model payload not staged")
def test_real_selected_managed_cpu_runtime(tmp_path,monkeypatch):
    required_live=os.environ.get("SERAPEUM_REQUIRE_LIVE_COORDINATOR")=="1"
    assert os.environ.get("SERAPEUM_SELECTED_RUNTIME_ROOT"), "Strict live coordinator acceptance requires exact app-owned selected runtime."
    import psutil
    from src.infra.services import managed_runtime as managed
    from src.infra.config.configuration_manager import get_config
    from src.infra.adapters.llm_service import LLMService
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    root=Path(os.environ["SERAPEUM_SELECTED_RUNTIME_ROOT"])
    exe,model=managed.verify_payload(root/managed.RUNTIME_DIR)
    assert model.name==managed.SELECTED_MODEL_NAME
    assert managed.model_profile(model.name)["context"]==8192
    holder=managed.ManagedRuntime(root)
    monkeypatch.setattr(managed,"_SESSION",holder)
    before=psutil.virtual_memory().available/1024**3
    print("Selected profile pre-start available GiB",round(before,2),flush=True)
    # Source-host validation uses the release PDFium and exact staged OCR
    # runtime, but does not change the packaged worker's AppContainer policy.
    # A source-only subprocess PATH addition is confined to this witness and
    # admitted only after every actual pinned OCR native/language byte matches.
    from src.infra.services.document_reader_runtime import OCR_PINS
    from src.infra.services import document_reader_process as reader_process
    staged_ocr=os.environ.get("SERAPEUM_SELECTED_OCR_ROOT")
    if required_live:assert staged_ocr, "Strict live engineering witness requires the exact staged OCR runtime."
    ocr_root=Path(staged_ocr).resolve() if staged_ocr else None
    if ocr_root:
        for relative,digest in OCR_PINS.items():
            member=ocr_root/relative
            assert member.is_file() and not member.is_symlink() and member.resolve().is_relative_to(ocr_root)
            assert managed._sha(member)==digest, relative
        monkeypatch.setenv("TESSDATA_PREFIX",str(ocr_root/"tessdata"))
    original_reader_env=reader_process.reader_environment
    def exact_source_reader_env(executable,workspace):
        env=original_reader_env(executable,workspace)
        if ocr_root:
            env["PATH"]=str(ocr_root)+os.pathsep+env["PATH"]
        return env
    original=socket.socket.connect
    def local_only(sock,addr):
        assert addr[0]=="127.0.0.1", "Outbound connection forbidden"
        return original(sock,addr)
    try:
        with patch.object(socket.socket,"connect",local_only), \
             patch.object(reader_process,"reader_environment",side_effect=exact_source_reader_env), \
             patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"), \
             patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
            holder.start(timeout=120)
            if not holder.ready and "Not enough available RAM" in holder.reason:
                assert not holder.process and not holder.token
                assert managed.apply_config({})["runtime"]["selected_provider"]=="local_review_only"
                if required_live:pytest.fail("Required live coordinator did not execute: "+holder.reason)
                pytest.skip("SELECTED_PROFILE_RESOURCE_HOLD_ONLY: "+holder.reason)
            assert holder.is_live(),holder.reason
            assert holder.context_tokens==8192
            cfg=get_config();cfg._dirty=True
            assert cfg.get("runtime.selected_provider")=="lm_studio"
            assert cfg.get("models.n_ctx")==8192
            source=tmp_path/"WaterModelCase.docx"
            source.write_bytes(Path(os.environ["SERAPEUM_PUBLIC_MODEL_DOCX"]).read_bytes())
            digest=hashlib.sha256(source.read_bytes()).hexdigest()
            assert digest=="8bcbc9c9c282cb7467935f8095d4ec1bde5a26e7eb46569dd6f4b7f8edabc121"
            db=run_ingest(tmp_path,[source])
            try:
                llm=LLMService(db=db,use_gpu=False)
                ctl=SimpleNamespace(active_project_id="offline",project_root=str(tmp_path),db=db,
                    orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db)),global_db=None,job_manager=None)
                answer=run_mounted_chat_query(ctl,"What wind height was used in the HEAT EXCHANGE Card?")
                assert answer["mode"]=="answered" and answer["supporting_only"],answer
                assert re.search(r"(?<![\d.])10\s*(?:m\b|met(?:er|re)s?\b)",answer["answer"],re.I),answer
                assert any(c.get("file_version_id")==digest and c.get("location")=="Paragraph 31" for c in answer["citations"])
                assert answer["source_lanes"]["ai_generated_synthesis"]
                print("SELECTED_PROFILE_ACTUAL_MANAGED_INFERENCE_PASS",flush=True)
            finally:db.close_all_connections()
            pptx=os.environ.get("SERAPEUM_LIVE_RECOVERY_PPTX")
            if required_live:assert pptx, "Strict live recovery acceptance requires authorized exact public native presentation original."
            if pptx:
                _real_recovery(tmp_path,pptx,LLMService,run_mounted_chat_query)
            brushy=os.environ.get("SERAPEUM_LIVE_BRUSHY_DIR");oracle=os.environ.get("SERAPEUM_LIVE_BRUSHY_ORACLE")
            if required_live:assert brushy and oracle,"Strict live engineering acceptance requires exact native drawing/proposal originals and independent frozen oracle."
            if brushy and oracle:
                _real_engineering(tmp_path,brushy,oracle,LLMService,run_mounted_chat_query)
    finally:
        holder.stop()
        assert not holder.is_live() and holder.process is None and holder.token is None
        assert holder._private_temp is None

def _real_recovery(tmp_path,source_path,LLMService,run_mounted_chat_query):
    """Actual approved source gap selector on real original, controlled legacy metadata only.

    The original primary reader runs protected with appender disabled to model
    a legitimate older source version, not fabricated facts. Both source
    reinspection and model are real; no model or reader response fixture.
    """
    import json,shutil,time
    from src.tests.test_project_intake import mount
    from src.infra.services.document_reader_process import execute_reader
    from src.application.services.source_recovery import _source,OFFICE_PICTURE_CUSTODY,assess
    from src.application.services.office_picture_source_review import old_receipts
    root=tmp_path/"LiveRecovery";root.mkdir()
    p=root/"MARAD-original.pptx";shutil.copyfile(source_path,p)
    vid=hashlib.sha256(p.read_bytes()).hexdigest()
    assert vid=="e967f6cf367f2f41c762555abd65f5bf5da6e0bce73d135425bddd4f096311b1", "Original public recovery witness differs"
    def controlled_legacy(route,source,context,**kw):
        if route=="pptx":kw["include_appenders"]=False
        return execute_reader(route,source,context,**kw)
    original_chat_json=LLMService.chat_json
    with patch("src.infra.services.document_reader_process.execute_reader",side_effect=controlled_legacy), \
         patch.object(LLMService,"chat_json",autospec=True,side_effect=original_chat_json) as actual_automatic_selector:
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            end=time.monotonic()+120
            while time.monotonic()<end:
                jobs=[tuple(r) for r in db.execute("SELECT type_name,status,error_text FROM job_queue")]
                if len(jobs)>=3 and db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]==1 and not any(r[1] in ("PENDING","RUNNING") for r in jobs):break
                time.sleep(.2)
            else:pytest.fail("Actual protected legacy source intake did not finish")
            assert not any(r[1]=="FAILED" for r in jobs),jobs
            assert any(c.kwargs.get("enforce_transport_schema") and OFFICE_PICTURE_CUSTODY in c.kwargs.get("schema",{}).get("properties",{}).get("skill",{}).get("enum",[]) for c in actual_automatic_selector.call_args_list),"No actual automatic approved source selection"
            ident,_,_=_source(db,vid);receipt,records,rid=old_receipts(db,ident)
            assert rid and receipt["counts"]=={"MEDIA":8,"PICTURE":40,"UNMAPPED_RELATIONSHIP":0}
            assert any(r[0]=="ANALYZE_DOC" and r[1]=="COMPLETED" for r in jobs),jobs
            llm=LLMService(db=db,use_gpu=False);llm.verify_runtime_ready(task_type="analysis")
            ctl=SimpleNamespace(active_project_id=root.name,db=db,global_db=None,project_root=str(root),
                                workspace_chat_mode="REVIEW_ONLY",job_manager=manager,orchestrator=SimpleNamespace(llm=llm))
            with patch.object(llm,"chat_json",wraps=llm.chat_json) as actual_selector:
                positive=run_mounted_chat_query(ctl,"Review original embedded picture custody.",selected_paths=[str(p)])
                assert positive["mode"]=="answered",positive
                assert actual_selector.call_count==0,"Already-qualified automatic source must not repeat model selection"
                assert positive["can_govern_truth"] is False
                ident,_,_=_source(db,vid);receipt,records,rid=old_receipts(db,ident)
                assert receipt["counts"]=={"MEDIA":8,"PICTURE":40,"UNMAPPED_RELATIONSHIP":0}
                raw_count=len(records);before=actual_selector.call_count
                repeated=run_mounted_chat_query(ctl,"Review original embedded picture custody.",selected_paths=[str(p)])
                assert repeated["mode"]=="answered" and actual_selector.call_count==before
                negative=run_mounted_chat_query(ctl,"Approve quantities inferred from the embedded image.",selected_paths=[str(p)])
                assert negative["mode"]=="refused",negative
                assert len(old_receipts(db,ident)[1])==raw_count and old_receipts(db,ident)[2]==rid
                print("SELECTED_PROFILE_ACTUAL_RECOVERY_SELECTION_AND_REFUSAL_PASS",flush=True)
        finally:scanner.close();manager.stop(cancel_incomplete=False);db.close_all_connections()

def _real_engineering(tmp_path,source_dir,oracle_path,LLMService,run_mounted_chat_query):
    """Actual approved partial project engineering workflow, with independent source oracle.

    Source-only live model acceptance witness; it does not replace the five
    independent real engineer tasks on the installed product.
    """
    import json,shutil,time
    from src.tests.test_project_intake import mount
    from src.application.services.engineering_context import set_engineering_context
    from src.application.services.project_readiness import read_intake_readiness,workspace_chat_mode
    from src.application.services.partial_tender_review import KIND,ROLES,SCENARIO
    oracle_bytes=Path(oracle_path).read_bytes()
    assert hashlib.sha256(oracle_bytes).hexdigest()=="7254754305177e53b92c1ea525ddd8f3482248637d41832b223622e7297dd8d9"
    o=json.loads(oracle_bytes);p=tmp_path/"LiveEngineering";p.mkdir()
    expected={"brushy-plans.pdf":"c6cf7d49ce1adbdb90a6e7b4d03e0ffc52b13d2a02077c8521b8d084a09e8647",
              "brushy-spec.pdf":"2c7a1220399663f7614cc2b190c527de3fda8c985fe718e1901137cfe97117a5"}
    for n,h in expected.items():
        shutil.copyfile(Path(source_dir)/n,p/n)
        assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h
    inv={str(p/n):h for n,h in expected.items()}
    d,m,scanner=mount(p)
    try:
        assert scanner.scan()["queued"]==2
        end=time.monotonic()+900
        while time.monotonic()<end:
            jobs=[tuple(r) for r in d.execute("SELECT type_name,status,error_text FROM job_queue")]
            runs=d.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]
            if runs==2 and not any(r[1] in ("PENDING","RUNNING") for r in jobs):break
            time.sleep(.5)
        else:pytest.fail("Genuine engineering fixture source intake did not complete")
        assert not any(r[1]=="FAILED" for r in jobs),jobs
        set_engineering_context(d,p.name,role="Contractor",discipline="Civil / Infrastructure",stage="TENDER",substage="Issuer schedule and partial drawing source reconciliation",reason="Actual public source review fixture; no approval.")
        llm=LLMService(db=d,use_gpu=False);llm.verify_runtime_ready(task_type="analysis")
        readiness=read_intake_readiness(d,p.name,inv,enumerated=True)
        ctl=SimpleNamespace(active_project_id=p.name,db=d,global_db=None,project_root=str(p),workspace_chat_mode=workspace_chat_mode(readiness),intake_inventory=inv,intake_enumerated=True,initially_chat_ready=True,job_manager=m,orchestrator=SimpleNamespace(llm=llm))
        selection={"kind":KIND,"table":{"file_version_id":o["drawings_sha256"],"page":4,"region_user_points":o["selected_table_region"],"language":"eng"},"column_roles":list(ROLES),"proposal":{"file_version_id":o["specification_sha256"],"pages":[7,8]},"method_page":{"file_version_id":o["specification_sha256"],"page":71},"project_identity_literal":"Watershed BMPS, Brushy Creek Beach, Webster County"}
        q='Prepare partial tender schedule reconciliation from "brushy-plans.pdf" and "brushy-spec.pdf".'
        with patch.object(llm,"chat_json",wraps=llm.chat_json) as observed_selector:
            answer=run_mounted_chat_query(ctl,q,drawing_inputs=selection)
            assert answer["mode"]=="answered",answer
            assert any(c.kwargs.get("enforce_transport_schema") and SCENARIO["scenario_id"] in c.kwargs.get("schema",{}).get("properties",{}).get("scenario",{}).get("enum",[]) for c in observed_selector.call_args_list),"No actual strict engineering scenario selection"
        w=answer["engineering_work_run"];result=w["result"]
        assert w["state"]=="PROPOSED" and result["approval_allowed"] is False and result["can_govern_truth"] is False
        rows=result["rows"];assert len(rows)==22 and len(o["issuer_rows"])==22
        for row,issuer in zip(rows,o["issuer_rows"]):
            assert int(row["item"])==issuer["item"]
            assert row["issuer"]["description"]==issuer["description"] and row["issuer"]["quantity_literal"]==issuer["quantity_literal"] and row["issuer"]["unit"]==issuer["unit_literal"] and row["issuer"]["source"]["page_no"]==issuer["page"]
            assert row["payable_quantity"] is None and not row["approval_allowed"]
        assert d.execute("SELECT COUNT(*) FROM facts WHERE status='VALIDATED' AND fact_type='document.requirement'").fetchone()[0]==0
        for n,h in expected.items():assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h
        print("SELECTED_PROFILE_ACTUAL_ENGINEERING_SCENARIO_REVIEW_22_ISSUER_ROWS_PASS",flush=True)
    finally:scanner.close();m.stop(cancel_incomplete=False);d.close_all_connections()
