"""Exercise saved-review UI controller on an actual restored project (no display).

Pass the existing benchmark-restored root and shared reference DB; records
are not modified. Recording widgets exercise actual page callbacks, not a
rendered desktop. The protected reader independently renders the cited page.
"""
import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import ExitStack
import time

from src.infra.persistence.database_manager import DatabaseManager
from src.ui.pages import chat_page, base_page
from src.application.services.file_inspector_presentation import resolve_inspector_version,render_archived_pdf_page


def check(root,global_root,expected_path,other_root,result):
    expected=json.loads(expected_path.read_text())
    project="offline"
    db=DatabaseManager(str(root/".serapeum"),project_id=project)
    g=DatabaseManager(str(global_root),db_name="global.sqlite3")
    other=DatabaseManager(str(other_root/".serapeum"),project_id=project)
    pending=[];widgets=[];opened=[];popups=[]
    class Node:
        def __init__(self,parent=None,**kw):
            self.parent=parent;self.children=[];self.state=dict(kw);self.alive=True;self.bindings={}
            self.lifts=0;widgets.append(self)
            if parent is not None:parent.children.append(self)
        def pack(self,*a,**kw):pass
        def configure(self,**kw):self.state.update(kw)
        def title(self,*a):pass
        def geometry(self,*a):pass
        def transient(self,*a):pass
        def winfo_screenwidth(self):return 1366
        def winfo_screenheight(self):return 768
        def winfo_exists(self):return self.alive
        def winfo_children(self):return [c for c in self.children if c.alive]
        def winfo_toplevel(self):return self
        def lift(self):self.lifts+=1
        def focus_set(self):pass
        def bind(self,event,callback,**kw):self.bindings[event]=callback
        def after(self,delay,callback):pending.append((self,callback))
        def destroy(self):
            if not self.alive:return
            for child in self.winfo_children():child.destroy()
            self.alive=False
            if "<Destroy>" in self.bindings:self.bindings["<Destroy>"](SimpleNamespace(widget=self))
    class Window(Node):pass
    class Page(Node):
        show_saved_engineering_reviews=chat_page.ChatPage.show_saved_engineering_reviews
        _open_saved_review_source=chat_page.ChatPage._open_saved_review_source
        close_project_windows=base_page.BasePage.close_project_windows
        def _export_engineering_dossier(self,*a,**kw):raise AssertionError("Stale review export invoked")
        def _review_engineering_run(self,*a,**kw):raise AssertionError("Stale review action invoked")
    page=Page();page.controller=SimpleNamespace(db=db,global_db=g,active_project_id=project)
    def inspector(parent,mount,**kw):
        row=resolve_inspector_version(mount,file_path=kw["file_path"],file_version_id=kw["file_version_id"])
        image,total=render_archived_pdf_page(mount,row,kw["page_no"],backend="pdfium")
        opened.append({"path":Path(kw["file_path"]).name,"version":kw["file_version_id"],"page":kw["page_no"],
                       "page_count":total,"preview_size":list(image.size),"preview_sha256":hashlib.sha256(image.tobytes()).hexdigest()})
        node=Window(parent);node.tabview=SimpleNamespace(set=lambda name:node.configure(tab=name));return node
    try:
        with ExitStack() as stack:
            for name,cls in (("CTkToplevel",Window),("CTkFrame",Node),("CTkScrollableFrame",Node),("CTkLabel",Node),("CTkButton",Node)):
                stack.enter_context(patch.object(chat_page.ctk,name,cls))
            stack.enter_context(patch.object(base_page.tk,"Toplevel",Window))
            stack.enter_context(patch("src.ui.panels.file_detail_panel.FileDetailPanel",inspector))
            stack.enter_context(patch.object(chat_page.messagebox,"showwarning",lambda *a,**kw:popups.append(a)))
            page.show_saved_engineering_reviews()
            first=page._saved_reviews_window
            page.show_saved_engineering_reviews()
            assert page._saved_reviews_window is first and first.lifts==1
            buttons=[w for w in widgets if w.state.get("text","").startswith("Open archived source: DH00133.pdf — page 18")]
            assert len(buttons)>=2
            prior_button=buttons[0];prior_button.state["command"]()
            assert len(opened)==1 and opened[0]["page"]==18 and opened[0]["page_count"]==75
            assert opened[0]["version"]==expected["results"][0]["source_sha256"]
            # Actual source cards use the restored runs; wait for currentness
            # worker to see their existing records and enable draft export only.
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                callbacks=pending[:];pending.clear()
                for window,callback in callbacks:
                    if window.alive:callback()
                exports=[w for w in widgets if w.state.get("text")=="Save draft to Working" and w.state.get("state")=="normal"]
                if len(exports)>=2:break
                time.sleep(.1)
            assert len(exports)>=2, len(exports)
            assert not any(w.state.get("text")=="Save to Deliverables" and w.state.get("state")=="normal" for w in widgets)
            # Simulate the actual controller closing the old mount. Same
            # basename/project ID does not authorize retained callbacks.
            page.close_project_windows();assert not first.alive
            page.controller.db=other
            prior_button.state["command"]();exports[0].state["command"]()
            assert len(opened)==1 and not popups
            page.show_saved_engineering_reviews()
            assert any(w.alive and w.state.get("text","").startswith("No saved reviews yet") for w in widgets)
            page.close_project_windows()
            page.controller.db=db;page.show_saved_engineering_reviews()
            buttons=[w for w in widgets if w.alive and w.state.get("text","").startswith("Open archived source: DH00133.pdf — page 18")]
            assert len(buttons)>=2
            buttons[0].state["command"]();assert opened[0]==opened[1]
            page.close_project_windows()
            assert len([w for w in widgets if isinstance(w,Window) and w.alive])==0
            assert not popups
        for item in expected["results"]:
            for name,digest in item["artifact"]["sha256"].items():
                assert hashlib.sha256((root/item["artifact"]["relative_path"]/name).read_bytes()).hexdigest()==digest
        result.write_text(json.dumps({"scope":"Actual EV352 restored source and saved engineering records; recording widgets, no rendered GUI",
            "sources":opened,"saved_runs":[x["run_id"] for x in expected["results"]],"same_project_id_switch":"A → empty B → A; old callbacks refused; exact archived page reopened",
            "duplicate_window_prevented":True,"draft_enabled_and_deliverables_held":True,"artifacts_unchanged":True,"background_popups":len(popups)},indent=2)+"\n")
        print("Saved review navigation verified",flush=True)
    finally:
        db.close_all_connections();other.close_all_connections();g.close_all_connections()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("root","global_root","expected","other_root","result"):p.add_argument(name,type=Path)
    a=p.parse_args();check(a.root,a.global_root,a.expected,a.other_root,a.result)
