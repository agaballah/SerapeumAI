"""Source-level UI and mounted authority regressions; no display or model."""
from types import SimpleNamespace
import threading
from pathlib import Path
from src.application.services.project_readiness import ProjectIntakeReadiness, SourceIntakeState,workspace_chat_mode
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.ui.pages.chat_page import ChatPage
from src.ui.main_window import MainApp

def test_review_only_and_updating_modes_never_imply_complete_intake():
    p=lambda state:SourceIntakeState("p",state)
    partial=ProjectIntakeReadiness(True,(p("partial"),))
    assert partial.review_ready and not partial.chat_ready
    assert workspace_chat_mode(partial)=="REVIEW_ONLY"
    mixed=ProjectIntakeReadiness(True,(p("extracted"),p("queued")))
    assert workspace_chat_mode(mixed)=="WAITING" and workspace_chat_mode(mixed,True)=="UPDATING"
    assert workspace_chat_mode(ProjectIntakeReadiness(True,(p("queued"),)),True)=="WAITING"
    assert workspace_chat_mode(ProjectIntakeReadiness(True,(p("unsupported"),)))=="WAITING"

def test_same_basename_cancellation_invalidates_old_requests_before_close():
    cancel=threading.Event()
    chat=SimpleNamespace(_engineering_cancel=cancel,_chat_session_token=7,controller=SimpleNamespace(active_project_id="Same"))
    chat._clear_engineering_control=lambda:setattr(chat,"_engineering_cancel",None)
    ChatPage.invalidate_project_session(chat)
    assert cancel.is_set() and not ChatPage._is_current_chat_request(chat,7,"Same")

def test_close_does_not_involuntarily_open_folder_dialog():
    calls=[]
    shell=SimpleNamespace(_reset_shell_state=lambda:calls.append("close"),
                          _open_project_dialog=lambda:calls.append("open"))
    MainApp._close_project(shell)
    assert calls==["close"]

def test_background_runtime_failure_uses_existing_nonmodal_work_status(monkeypatch):
    from src.ui import main_window
    monkeypatch.setattr(main_window.messagebox,"showerror",lambda *a,**kw:(_ for _ in ()).throw(AssertionError("Popup forbidden")))
    captured=[]
    db=SimpleNamespace(execute=lambda *args:SimpleNamespace(fetchone=lambda:("ts","Local runtime unavailable")))
    label=SimpleNamespace(configure=lambda **kw:captured.append(kw["text"]))
    shell=SimpleNamespace(db=db,active_project_id="A",lbl_runtime=label,lbl_work_status=label,
                          _last_runtime_alert_key=None,_safe_after=lambda *a:None)
    MainApp._poll_runtime_alerts(shell);MainApp._poll_runtime_alerts(shell)
    assert captured==["Runtime: action required","Work Status — review needed"]

def test_review_only_mode_refuses_general_query_before_orchestrator(tmp_path):
    import sqlite3
    # Minimal empty mounted project proves runtime protection without a model.
    db=sqlite3.connect(":memory:")
    db.execute("create table documents(abs_path text,project_id text)")
    class DB:
        def execute(self,*a):return db.execute(*a)
    # Suppress telemetry because this is a source-gate unit fixture.
    s=SimpleNamespace(db=DB(),project_root=str(tmp_path),active_project_id="A",workspace_chat_mode="REVIEW_ONLY",
        orchestrator=SimpleNamespace(answer_question=lambda **kw:(_ for _ in ()).throw(AssertionError("Model must not run"))))
    from src.application.services.mounted_chat_runtime import _run_mounted_chat_query
    result=_run_mounted_chat_query(s,"Summarize scope")
    assert result["compliance_status"]=="PROJECT_REVIEW_ONLY"
    db.close()


def test_two_mounted_drawings_require_exact_selection_and_live_revision(tmp_path):
    import ezdxf
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.services.cad_chat_service import answer_cad_question
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    for name,layer in (("One.dxf","A-WALL"),("Two.dxf","B-WALL")):
        d=ezdxf.new("R2010");d.layers.new(layer);d.modelspace().add_line((0,0),(1,1),dxfattribs={"layer":layer});d.saveas(tmp_path/name)
    db=run_ingest(tmp_path,[tmp_path/"One.dxf",tmp_path/"Two.dxf"])
    try:
        assert Path(db.root_dir).name==".serapeum"
        assert answer_cad_question(db,"offline","Which layers exist?")["mode"]=="refused"
        one=tmp_path/"One.dxf"
        r=answer_cad_question(db,"offline","Which layers exist?",source_paths=[str(one)])
        assert r["mode"]=="answered" and "A-WALL" in r["answer"] and "B-WALL" not in r["answer"]
        one.write_text("changed")
        assert answer_cad_question(db,"offline","Which layers exist?",source_paths=[str(one)])["mode"]=="refused"
    finally:db.close_all_connections()


def test_review_only_does_not_invoke_model_intent_interpretation(monkeypatch,tmp_path):
    import sqlite3
    from src.application.services import task_interpretation
    monkeypatch.setattr(task_interpretation,"interpret_request",lambda *a:(_ for _ in ()).throw(AssertionError("Must guard before interpretation")))
    con=sqlite3.connect(":memory:");con.execute("create table documents(abs_path text,project_id text)")
    class DB:
        def execute(self,*a):return con.execute(*a)
    s=SimpleNamespace(db=DB(),project_root=str(tmp_path),active_project_id="A",workspace_chat_mode="REVIEW_ONLY")
    try:assert run_mounted_chat_query(s,"Summarize scope")["compliance_status"]=="PROJECT_REVIEW_ONLY"
    finally:con.close()


def test_switch_destroys_nested_project_windows_before_db_teardown(monkeypatch):
    from src.ui.pages import base_page
    order=[]
    class Node:
        def __init__(self,children=()): self.children=children
        def winfo_children(self): return self.children
    class Popup(Node):
        def destroy(self): order.append("window closed")
    monkeypatch.setattr(base_page.tk,"Toplevel",Popup)
    page=Node([Node([Popup()]),Popup([Popup()])])
    page.close_project_windows=lambda:base_page.BasePage.close_project_windows(page)
    # Actual main shell invokes page-window cleanup before DB teardown.
    class Idle:
        def __getattr__(self,key):return lambda *a,**kw:None
    shell=SimpleNamespace(pages={"documents":page},inspector=None,
        _intake_files_dialog=None,_auto_after=None,_intake=None,_intake_thread=None,
        _intake_progress_after=None,job_manager=None,switch_auto=Idle(),
        intake_progress=Idle(),lbl_intake=Idle(),config=Idle(),
        db=SimpleNamespace(close_all_connections=lambda:order.append("db closed")),
        runtime_dialog=None)
    MainApp._reset_shell_state(shell,for_shutdown=True)
    assert order==["window closed","window closed","db closed"]
    assert shell.db is None


def test_unmounted_chat_cannot_send_and_explains_why():
    shell=SimpleNamespace(project_root=None,_shell_arabic=False)
    assert MainApp.project_chat_block_reason(shell)=="Open a project folder first."


def test_project_switch_while_review_reason_dialog_open_cannot_review_new_mount(monkeypatch):
    from src.ui.pages import chat_page
    old_db=object()
    chat=SimpleNamespace(controller=SimpleNamespace(active_project_id="Same",db=old_db),
                         _chat_session_token=1)
    chat._is_current_chat_request=lambda *args:True
    def switch_projects(*args,**kwargs):
        chat.controller.db=object()
        return "Reason entered for prior project"
    monkeypatch.setattr(chat_page.simpledialog,"askstring",switch_projects)
    monkeypatch.setattr(chat_page.messagebox,"showerror",lambda *a,**kw:(_ for _ in ()).throw(AssertionError("Unexpected popup")))
    from src.application.services import engineering_site_draft_workflow
    monkeypatch.setattr(engineering_site_draft_workflow,"review_site_draft",lambda *a,**kw:(_ for _ in ()).throw(AssertionError("Wrong mount invoked")))
    ChatPage._review_engineering_run(chat,{"project_id":"Same","run_id":"old","request_envelope":{"journey":"U06"}},"REJECT")


def test_real_mainapp_capture_blocks_inspector_calculation_until_intake():
    from src.application.services.mounted_chat_runtime import capture_mounted_controller
    shell=SimpleNamespace(project_root="/project",active_project_id="offline",db=None,
         _last_intake_result={"inventory":{"/project/one.pdf":"pending"}},
         _initial_chat_ready=False,_intake_readiness=ProjectIntakeReadiness(True,(SourceIntakeState("/project/one.pdf","queued"),)))
    shell.project_chat_mode=lambda:MainApp.project_chat_mode(shell)
    capture=capture_mounted_controller(shell)
    assert capture.workspace_chat_mode=="WAITING" and capture.intake_observed_paths==("/project/one.pdf",)
    assert run_mounted_chat_query(shell,"Calculate rectangle area from the selected paired written drawing sizes.",
         drawing_inputs={"length":{},"width":{}})["compliance_status"]=="PROJECT_INTAKE_WAITING"
    shell._intake_readiness=ProjectIntakeReadiness(True,(SourceIntakeState("/project/one.pdf","partial"),))
    assert capture_mounted_controller(shell).workspace_chat_mode=="REVIEW_ONLY"
    assert capture.workspace_chat_mode=="WAITING" # an earlier captured request is not unlocked retrospectively


def test_exact_selected_site_intent_not_blanket_partial_permission():
    from src.application.services.engineering_site_draft_workflow import selected_native_site_draft_intent
    q='Draft inspection request for "Curb" at "Area A" from "One.pdf" page 2 note "Inspect curb before placing concrete."'
    assert selected_native_site_draft_intent(q)
    assert not selected_native_site_draft_intent(q.replace("Draft","Issue"))
    assert not selected_native_site_draft_intent(q.replace(' page 2 note "Inspect curb before placing concrete."',""))
    assert not selected_native_site_draft_intent(q.replace("One.pdf","One.docx"))
    assert not selected_native_site_draft_intent(q+" and approve it")
