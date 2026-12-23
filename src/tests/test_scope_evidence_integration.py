"""Real mounted scope retrieval: late native clauses, bilingual records and draft conflict."""
from types import SimpleNamespace
from reportlab.pdfgen import canvas
from docx import Document
from src.tests.test_real_legacy_office import run_ingest
from src.tests.test_mounted_current_evidence import Recorder
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.rag_service import RAGService
from src.infra.persistence.original_archive import sha256_file


def test_scope_overview_late_native_clauses_and_conflicting_draft(tmp_path):
    root=tmp_path/"project";root.mkdir()
    pdf=root/"Scope drawing notes.pdf"
    c=canvas.Canvas(str(pdf))
    for text in ("Scope cover","Scope index","Scope title","Supply and install wall panels with penetration firestop."):
        c.drawString(30,70,text);c.showPage()
    c.save()
    arabic=root/"نطاق العمل.docx"
    d=Document()
    for text in ("غلاف المشروع","فهرس الوثائق","بيانات المستند",
                 "توريد وتركيب ألواح تبطين وموانع حريق عند الاختراقات."):
        d.add_paragraph(text)
    d.save(arabic)
    draft=root/"Draft Addendum.txt"
    draft.write_text("Draft only: exclude penetration firestop from the works.",encoding="utf-8")
    db=run_ingest(root,[pdf,arabic,draft],deferred_count=1)
    try:
        # Prove raw extraction before evaluating the retrieval path.
        assert any("penetration firestop" in r["text"] and r["page_index"]==3
                   for r in db.search_current_evidence("penetration",project_id="offline")
                   if r["file_version_id"]==sha256_file(pdf))
        assert any("موانع حريق" in row[0] for row in db.execute(
            "SELECT text_content FROM pdf_pages WHERE file_version_id=?", (sha256_file(arabic),)).fetchall())
        # Arabic conjunction و is attached to the noun; query a separate token.
        assert any("موانع حريق" in r["text"] for r in db.search_current_evidence("حريق",project_id="offline"))
        model=Recorder()
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=model,rag=RAGService(db)),job_manager=None)
        result=run_mounted_chat_query(ctl,"What is the scope of this project?")
        assert result["mode"]=="answered"
        assert "Completeness and governing document status are not established" in result["answer"]
        assert result["answer_presentation"]["summary_block"]["text"]==result["answer"]
        assert "penetration firestop" in model.prompts[0]
        assert "موانع حريق" in model.prompts[0]
        assert "Draft only: exclude" in model.prompts[0]
        citations=result["citations"]
        assert any(c.get("file_version_id")==sha256_file(pdf) and "PDF page 4" in c["location"] for c in citations)
        assert {sha256_file(pdf),sha256_file(arabic),sha256_file(draft)} <= {c.get("file_version_id") for c in citations}
        assert all(c.get("authority")=="support_only" for c in citations if c.get("file_version_id"))
        # Scope report uses the existing exact-current native scope search,
        # but not unconstrained model text. It saves through normal dossier.
        from src.application.services.engineering_context import set_engineering_context
        from src.application.services.engineering_scope_workflow import review_scope_workflow
        from src.application.services.engineering_review_state import saved_review_currentness
        from src.application.services.engineering_dossier import export_engineering_dossier
        from src.tests.test_fact_source_review import intake
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic scope")
        before=len(model.prompts)
        report=run_mounted_chat_query(ctl,"Please give me a Word and Excel report on the scope of work.")
        work=report["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert work["request_envelope"]["task_interpretation"]["route"]=="SCOPE"
        assert len(model.prompts)==before and not work["can_govern_truth"]
        assert {r["source_sha256"] for r in work["inputs"]}=={sha256_file(pdf),sha256_file(arabic),sha256_file(draft)}
        assert any(r["classification"]=="POSSIBLE_EXCLUSION_OR_DRAFT" for r in work["inputs"])
        assert report["artifact_receipt"]["relative_path"].startswith("Working/")
        path=root/report["artifact_receipt"]["relative_path"]
        assert (path/"review.docx").is_file() and (path/"review.xlsx").is_file()
        assert saved_review_currentness(db,None,"offline",work["run_id"])["can_approve"]
        assert review_scope_workflow(db,None,"offline",work["run_id"],"APPROVE","Preliminary scope report only")["decision"]=="APPROVE"
        assert export_engineering_dossier(db,None,"offline",work["run_id"],project_output="Deliverables")["relative_path"].startswith("Deliverables/")
        email=run_mounted_chat_query(ctl,"Draft an email for latest engineering review.")
        assert email["artifact_receipt"]["status"]=="DRAFT_EMAIL_NOT_SENT"
        email_folder=root/email["artifact_receipt"]["relative_path"]
        assert email["artifact_receipt"]["relative_path"].startswith("Working/")
        text=(email_folder/"email_draft.txt").read_text(encoding="utf-8")
        assert "To: [engineer to complete]" in text and "NOT SENT" in text and "Scope drawing notes.pdf" in text
        assert [p.text for p in Document(email_folder/"email_draft.docx").paragraphs]==text.splitlines()
        # A translated latest-review command must not silently discard an explicit
        # source restriction and export a different document's saved work.
        ctl.project_root=str(root)
        for request in ("صدّر آخر مراجعة في Word من Missing.docx", "مسودة إيميل لآخر مراجعة من Missing.docx",
                        "صدّر آخر مراجعة في Word من Scope drawing notes.pdf", "صدّر آخر مراجعة من ملف محدد في Word"):
            held=run_mounted_chat_query(ctl,request)
            assert held["mode"]=="refused" and "artifact_receipt" not in held,held
        assert run_mounted_chat_query(ctl,"مسودة إيميل لآخر مراجعة")["artifact_receipt"]==email["artifact_receipt"]
        from src.tests.review_decision_contract import assert_decisions
        assert_decisions(db,None,work["run_id"],lambda:run_mounted_chat_query(ctl,"Create project scope report as Word and Excel.")["engineering_work_run"],
             lambda rid,decision,note:review_scope_workflow(db,None,"offline",rid,decision,note))
        assert len(model.prompts)==before
        # A new scope source invalidates even the approved draft, rather
        # than silently reusing the old selected evidence.
        another=root/"Scope supplement.txt"
        another.write_text("Supply and install acoustic wall panels.",encoding="utf-8")
        intake(db,another)
        assert saved_review_currentness(db,None,"offline",work["run_id"])["state"]=="REVIEW_REQUIRED"
    finally:
        db.close_all_connections()
