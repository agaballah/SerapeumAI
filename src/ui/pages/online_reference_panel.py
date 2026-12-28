"""Local-first reference discovery, explicitly opted in by the engineer."""
import customtkinter as ctk
from tkinter import messagebox
from src.application.services.online_reference_discovery import discover,history

def open_online_reference_panel(parent,controller):
    db=controller.db
    global_db=controller.global_db
    project=controller.active_project_id
    if not db or not project or not global_db:
        messagebox.showwarning("Project required","Open a project and reference library first.",parent=parent)
        return
    dlg=ctk.CTkToplevel(parent)
    dlg.title("Public reference discovery")
    dlg.geometry("850x620")
    dlg.transient(parent.winfo_toplevel());dlg.lift();dlg.focus_force()
    ctk.CTkLabel(dlg,text="Public reference discovery",font=ctk.CTkFont(size=20,weight="bold")).pack(pady=8)
    ctk.CTkLabel(dlg,text="Local references first. Online discovery is off unless you confirm this public query. Do not enter project names, private content or personal data.",wraplength=770).pack(padx=12,pady=6)
    row=ctk.CTkFrame(dlg)
    row.pack(fill="x",padx=12,pady=6)
    ctk.CTkLabel(row,text="Public title, code or DOI:").pack(side="left",padx=6)
    query=ctk.CTkEntry(row,width=500)
    query.pack(side="left",fill="x",expand=True,padx=6,pady=6)
    actions=ctk.CTkFrame(dlg);actions.pack(fill="x",padx=12,pady=4)
    result=ctk.CTkTextbox(dlg,wrap="word");result.pack(fill="both",expand=True,padx=12,pady=8)
    def active():
        if controller.db is not db or controller.active_project_id!=project:
            raise ValueError("Project changed. Reopen discovery.")
    def display(out):
        lines=[out["state"],out.get("message","")]
        if out.get("fetched_at"):
            lines.extend([out["provider"],"Retrieved UTC: "+out["fetched_at"],"Receipt: "+out["receipt_id"],
                          "Response SHA-256: "+str(out["response_sha256"] or "Unavailable")])
        for r in out.get("local",[]):
            lines += [f"{r['standard_title']} | Edition {r['edition']} | {r['publisher']}",r["path"],r["text"]]
        for c in out.get("candidates",[]):
            lines += ["",c["title"],f"{c['publisher']} | {c['type']} | Published: {c['published_date']} | Edition: {c['edition']}",
                      c["origin"],"Deposited license: "+", ".join(c["licensing"]),"PROPOSED ONLY - not selected; verify original and permission."]
        result.configure(state="normal");result.delete("1.0","end");result.insert("1.0","\n".join(lines));result.configure(state="disabled")
    def search(online=False):
        try:
            active()
            q=query.get().strip()
            out=discover(db,global_db,project,q)
            if online and out["state"]=="HOLD_OFFLINE":
                if not messagebox.askyesno("Send public query",
                    f"Send only this exact public search text to Crossref?\n\n{q}\n\nNo project files or context will be sent. Do not proceed with confidential text. Metadata will not be adopted automatically.",parent=dlg):
                    display(out);return
                active()
                out=discover(db,global_db,project,q,confirmed_public=True)
            display(out)
        except Exception as exc:
            messagebox.showwarning("Discovery held",str(exc),parent=dlg)
    def acquire():
        from src.reference_service.approved_reference_catalog import acquire_official,DOI,PROVENANCE
        try:
            active();q=query.get().strip()
            out=acquire_official(db,global_db,project,q)
            if out["state"]=="HOLD_OFFLINE" and messagebox.askyesno("Retrieve authorized official source",f"Retrieve only public DOI {DOI} from NIST? No project content sent.\n\n"+PROVENANCE["rights_scope"]+"\n\n"+PROVENANCE["applicability"],parent=dlg):
                active();out=acquire_official(db,global_db,project,q,confirmed_online=True,confirmed_share=True)
            display(out)
        except Exception as exc: messagebox.showwarning("Official source held",str(exc),parent=dlg)
    def previous():
        try:
            active()
            rows=history(db,project)
            if rows: display(rows[0])
            else: display({"state":"NO_SAVED_DISCOVERY","message":"No online discovery has been run for this project."})
        except ValueError as exc:
            messagebox.showwarning("Discovery held",str(exc),parent=dlg)
    ctk.CTkButton(actions,text="Search local only",command=search).pack(side="left",padx=6,pady=5)
    ctk.CTkButton(actions,text="Discover online",command=lambda:search(True)).pack(side="left",padx=6,pady=5)
    ctk.CTkButton(actions,text="Get approved official DOI",command=acquire).pack(side="left",padx=6,pady=5)
    ctk.CTkButton(actions,text="Last discovery",command=previous).pack(side="left",padx=6,pady=5)
    display({"state":"OFFLINE DEFAULT","message":"Search selected local references, or explicitly confirm a public query. Approved exact official DOI sources may be imported only after separate confirmation."})
