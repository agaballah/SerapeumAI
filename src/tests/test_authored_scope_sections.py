"""Exact authored scope review, independent of whole-file readiness."""
from pathlib import Path
from types import SimpleNamespace
from src.application.services.scope_evidence import _section_spans,is_scope_overview
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.engineering_review_state import saved_review_currentness

def test_heading_boundaries_and_no_reference_list_false_scope():
    assert not list(_section_spans("Experience:\n3) Description of work\n4) Contract price\nProvide references and supporting information for all candidates."))
    assert not list(_section_spans("Scope of Work .............. 4\nOther headings."))
    t="Scope of Work: The contractor shall install the entrance assemblies and complete hardware.\nDocument Pickup: Vendor details."
    assert list(_section_spans(t))==[("Scope of Work: The contractor shall install the entrance assemblies and complete hardware.","NEXT_RECOGNIZED_HEADING")]
    assert not list(_section_spans("SCOPE OF WORK:\nThe contractor shall provide all materials for the building and"))
    assert is_scope_overview("What is the scope of this project?")
    assert not is_scope_overview("What is the scope of this project? Approve it.")

def test_mixed_native_scope_sources_do_not_resolve_conflicting_scope(tmp_path):
    from docx import Document
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.engineering_context import set_engineering_context
    a=tmp_path/"Works.txt"
    a.write_text("SCOPE OF WORK:\nThe contractor shall supply and install all entrance doors and hardware.\nPAYMENT:\nUnit rates.\n")
    b=tmp_path/"Draft addendum.docx"
    d=Document();d.add_paragraph("SCOPE OF WORK");d.add_paragraph("The contractor shall exclude all entrance doors from this scope of work.");d.add_paragraph("PAYMENT");d.add_paragraph("Separate package.");d.save(b)
    db=run_ingest(tmp_path,[a,b])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Draft review",reason="Synthetic scope control")
        ctl=SimpleNamespace(db=db,active_project_id="offline",global_db=None,project_root=str(tmp_path),workspace_chat_mode="READY",
            orchestrator=SimpleNamespace(answer_question=lambda **kw:(_ for _ in ()).throw(AssertionError("No model inference"))))
        r=run_mounted_chat_query(ctl,"What is the scope of this project?")
        assert r["mode"]=="answered",r
        result=r["scope_review"];assert result["selected_statement_count"]==2 and not result["can_govern_truth"]
        assert "install all entrance doors" in r["answer"] and "exclude all entrance doors" in r["answer"]
        assert "Conflicting requirements" in r["answer"]
        report=run_mounted_chat_query(ctl,"Please give me a Word and Excel report on the scope of work.")
        work=report["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert report["artifact_receipt"]["relative_path"].startswith("Working/")
        status=saved_review_currentness(db,None,"offline",work["run_id"])
        assert status["can_export"] and not status["can_approve"]
        # Changed live originals cannot provide old scope: retain only the
        # other exact excerpt and make the changed source's hold visible.
        a.write_text("Changed original.")
        after=run_mounted_chat_query(ctl,"What is the scope of this project?")
        assert "install all entrance doors" not in after["answer"]
        assert "LIVE_SOURCE_CHANGED_OR_UNAVAILABLE" in after["answer"]
        assert saved_review_currentness(db,None,"offline",work["run_id"])["state"]=="REVIEW_REQUIRED"
    finally:db.close_all_connections()


def test_scope_evidence_source_button_stays_bound_to_mount(monkeypatch):
    from src.ui.pages import chat_page
    buttons=[]
    class Widget:
        def __init__(self,*a,**kw):self.kw=kw;buttons.append(self)
        def pack(self,*a,**kw):pass
    monkeypatch.setattr(chat_page.ctk,"CTkFrame",Widget)
    monkeypatch.setattr(chat_page.ctk,"CTkLabel",Widget)
    monkeypatch.setattr(chat_page.ctk,"CTkButton",Widget)
    db=object();opened=[]
    page=SimpleNamespace(controller=SimpleNamespace(db=db,active_project_id="same"),
         _chat_session_token=1,_make_chip=lambda *a,**kw:Widget(),
         _is_current_chat_request=lambda token,project:token==1 and project=="same",
         _open_saved_review_source=lambda src,**kw:opened.append((src,kw)),
         _bind_copy_context=lambda *a:None)
    source={"source_path":"sample.pdf","file_version_id":"v","source_sha256":"h"}
    chat_page.ChatPage._render_section_item(page,None,{"source":source,"page_no":3,"text":"Exact source"})
    action=next(w.kw["command"] for w in buttons if w.kw.get("text")=="Open archived source")
    action();assert opened==[(source,{"page_no":3})]
    page.controller.db=object();action();assert len(opened)==1
