"""Explicitly authorized local private evidence reuse; never alters current rates."""
import json
from pathlib import Path
import customtkinter as ctk
from tkinter import messagebox,simpledialog
from src.application.services.private_reuse import (
    active_records,history,publish_quote,publish_outcome,revoke,compare_quotes)

_FIELDS=(("item","Item"),("specification","Specification"),("scope","Scope"),
         ("vendor","Vendor"),("location","Location"),("date","Quote date YYYY-MM-DD"),
         ("unit","Unit"),("currency","Currency"),("unit_price","Unit price"))

def open_private_reuse_panel(parent,controller):
    db=controller.db;g=controller.global_db;project=controller.active_project_id
    if not db or not g or not project:
        messagebox.showwarning("Project required","Open a project first.",parent=parent);return
    dlg=ctk.CTkToplevel(parent);dlg.title("Private reuse library");dlg.geometry("910x680")
    dlg.transient(parent.winfo_toplevel());dlg.lift();dlg.focus_force()
    ctk.CTkLabel(dlg,text="Private reuse library",font=ctk.CTkFont(size=20,weight="bold")).pack(pady=(8,2))
    ctk.CTkLabel(dlg,text="Local historical evidence only. Never automatically applies prices or approvals. Share only evidence you are authorized to reuse.",wraplength=860).pack(pady=3)
    tabs=ctk.CTkTabview(dlg);tabs.pack(fill="both",expand=True,padx=10,pady=6)
    q=tabs.add("Quotes");o=tabs.add("Reviewed outcomes");h=tabs.add("Records")
    def check():
        if controller.db is not db or controller.active_project_id!=project:
            raise ValueError("Project changed; reopen private reuse.")
    def show(view,text):
        view.configure(state="normal");view.delete("1.0","end");view.insert("1.0",text);view.configure(state="disabled")
    def error(exc):
        messagebox.showwarning("Private reuse held",str(exc),parent=dlg)
    def consent(reason,source):
        if not reason.strip():raise ValueError("Enter a reuse reason")
        return messagebox.askyesno("Private reuse permission",
            f"Copy this exact source evidence into your local private cross-project library? Original bytes will be archived locally.\n{source}\n\nConfirm you have permission to reuse it and have reviewed the displayed source and entered metadata. No general reference, price or engineering approval will be created.",parent=dlg)
    # Only exact current native blocks are selectable.
    top=ctk.CTkFrame(q);top.pack(fill="x",padx=4,pady=4)
    ctk.CTkLabel(top,text="Find native quote evidence").pack(side="left",padx=4)
    query=ctk.CTkEntry(top,width=290);query.pack(side="left",padx=4)
    options={}
    selected=ctk.CTkComboBox(q,values=["Select source evidence"],width=760,state="readonly")
    selected.pack(fill="x",padx=4,pady=3);selected.set("Select source evidence")
    preview=ctk.CTkTextbox(q,height=75,wrap="word");preview.pack(fill="x",padx=4,pady=3)
    def preview_choice(_=None):
        r=options.get(selected.get())
        if not r:show(preview,"Select exact source evidence.");return
        show(preview,f"{r['source_path']} | {r['location']} | SHA-256: {r['sha256']}\n{r['text']}")
    selected.configure(command=preview_choice)
    def find():
        try:
            check()
            rows=db.search_current_evidence(query.get(),project_id=project,limit=12,native_only=True)
            options.clear()
            for i,r in enumerate(rows,1):
                options[f"{i}. {Path(r['source_path']).name} | {r['location']} | {r['file_version_id'][:10]}"]=r
            selected.configure(values=list(options) or ["No native match"])
            selected.set("Select source evidence" if options else "No native match")
            preview_choice()
        except Exception as exc:error(exc)
    ctk.CTkButton(top,text="Find quote source",command=find).pack(side="left",padx=5)
    grid=ctk.CTkFrame(q);grid.pack(fill="x",padx=4,pady=2)
    grid.grid_columnconfigure(1,weight=1);grid.grid_columnconfigure(3,weight=1)
    fields={}
    for j,(key,label) in enumerate(_FIELDS):
        row,col=divmod(j,2);col*=2
        ctk.CTkLabel(grid,text=label).grid(row=row,column=col,sticky="w",padx=5,pady=3)
        entry=ctk.CTkEntry(grid,width=190);entry.grid(row=row,column=col+1,sticky="ew",padx=5,pady=3)
        fields[key]=entry
    reason=ctk.CTkEntry(q,placeholder_text="Reason for publication or correction");reason.pack(fill="x",padx=4,pady=3)
    replace=ctk.CTkComboBox(q,values=["New record"],width=760,state="readonly");replace.pack(fill="x",padx=4,pady=3);replace.set("New record")
    qtargets={}
    outcome_targets={}
    result=ctk.CTkTextbox(q,height=100,wrap="word")
    def read_fields():return {k:entry.get() for k,entry in fields.items()}
    def compare():
        try:
            check();out=compare_quotes(g,read_fields())
            lines=["Historical price comparison only; no price adoption."]
            for r in out["comparable"]:
                item=r["historical_quote"]
                lines.append(f"{item['vendor']} | {item['date']} | {item['unit_price']} {item['currency']}/{item['unit']} | Difference: {r['difference']} | {r['source'][0]['filename']}")
            lines.extend(r["reason"] for r in out["excluded"])
            show(result,"\n".join(lines) if out["comparable"] or out["excluded"] else lines[0]+"\nNo historical comparable record.")
        except Exception as exc:error(exc)
    def publish():
        try:
            check();row=options.get(selected.get())
            if not row:raise ValueError("Choose exact native evidence first")
            if not consent(reason.get(),row["source_path"]):return
            check()
            r=publish_quote(db,g,project,row["file_version_id"],row["block_id"],read_fields(),confirmed=True,reason=reason.get(),replace_id=qtargets.get(replace.get()))
            show(result,f"Saved private quote revision {r['revision']}. Not a current rate.")
            refresh()
        except Exception as exc:error(exc)
    act=ctk.CTkFrame(q);act.pack(fill="x",padx=4,pady=3)
    ctk.CTkButton(act,text="Compare historical",command=compare).pack(side="left",padx=4)
    ctk.CTkButton(act,text="Publish private quote",command=publish).pack(side="left",padx=4)
    result.pack(fill="both",expand=True,padx=4,pady=3)
    # Approved project results, selected explicitly; no new certification.
    ctk.CTkLabel(o,text="Select an approved work result from this project.").pack(pady=5)
    runs={}
    outcome=ctk.CTkComboBox(o,values=["No reviewed result"],width=760,state="readonly");outcome.pack(fill="x",padx=6,pady=5)
    o_replace=ctk.CTkComboBox(o,values=["New record"],width=760,state="readonly");o_replace.pack(fill="x",padx=6,pady=5);o_replace.set("New record")
    o_reason=ctk.CTkEntry(o,placeholder_text="Reason for reuse");o_reason.pack(fill="x",padx=6,pady=5)
    oview=ctk.CTkTextbox(o,wrap="word")
    def publish_review():
        try:
            check();run=runs.get(outcome.get())
            if not run:raise ValueError("Select a reviewed result")
            if not consent(o_reason.get(),outcome.get()):return
            check();r=publish_outcome(db,g,project,run,confirmed=True,reason=o_reason.get(),replace_id=outcome_targets.get(o_replace.get()))
            show(oview,f"Saved historical result revision {r['revision']}. Review only.")
            refresh()
        except Exception as exc:error(exc)
    ctk.CTkButton(o,text="Publish reviewed result",command=publish_review).pack(pady=5)
    oview.pack(fill="both",expand=True,padx=6,pady=5)
    # Private active records with immutable history/revocation.
    choices={}
    choose=ctk.CTkComboBox(h,values=["No private record"],width=760,state="readonly");choose.pack(fill="x",padx=6,pady=5)
    hview=ctk.CTkTextbox(h,wrap="word")
    def show_record(_=None):
        rid=choices.get(choose.get())
        if not rid:show(hview,"No selected record.");return
        rows=history(g,rid)
        show(hview,"\n\n".join(f"{r['kind']} | revision {r['revision']} | {r['action']} | {r['created_at']}\nReason: {r['reason']}\n{r['payload_json']}\nSources: {r['sources_json']}" for r in rows))
    choose.configure(command=show_record)
    def remove():
        try:
            check();rid=choices.get(choose.get())
            if not rid:raise ValueError("Select a private record")
            why=simpledialog.askstring("Revocation reason","Explain why this record should no longer be reusable.",parent=dlg)
            if not why:return
            if not messagebox.askyesno("Revoke private reuse","Remove from active comparisons, retaining the historical record?",parent=dlg):return
            check();revoke(g,rid,confirmed=True,reason=why);refresh()
        except Exception as exc:error(exc)
    buttons=ctk.CTkFrame(h);buttons.pack(fill="x",padx=6,pady=4)
    ctk.CTkButton(buttons,text="Revoke reuse",command=remove).pack(side="left",padx=5)
    hview.pack(fill="both",expand=True,padx=6,pady=5)
    def refresh():
        try:
            check();qtargets.clear();outcome_targets.clear();choices.clear();runs.clear()
            for r in active_records(g):
                label=f"{r['kind']} | {r.get('payload',{}).get('item',r.get('payload',{}).get('run_id','held'))} | rev {r['revision']} | {r['record_id'][:12]}"
                choices[label]=r["record_id"]
                if r["kind"]=="QUOTE":qtargets[label]=r["record_id"]
                else:outcome_targets[label]=r["record_id"]
            for r in history(g):
                if r["action"]=="REVOKED":
                    choices[f"{r['kind']} | Revoked | {r['record_id'][:12]}"]=r["record_id"]
            for r in db.execute("""SELECT w.run_id,w.query,w.payload_json FROM engineering_work_runs w JOIN engineering_work_reviews v ON v.run_id=w.run_id
                   WHERE w.project_id=? AND v.project_id=? AND v.decision='APPROVE' AND w.state='PROPOSED' ORDER BY w.created_at DESC LIMIT 50""",(project,project)).fetchall():
                if (json.loads(r["payload_json"]).get("request_envelope") or {}).get("journey","U03")=="U03":
                    runs[f"{r['query'][:80]} | {r['run_id'][:12]}"]=r["run_id"]
            for control,vals,initial in ((replace,qtargets,"New record"),(o_replace,outcome_targets,"New record"),
                                        (choose,choices,"Select private record"),(outcome,runs,"Select reviewed result")):
                control.configure(values=([initial]+list(vals)));control.set(initial)
            show_record()
        except Exception as exc:error(exc)
    ctk.CTkButton(buttons,text="Refresh records",command=refresh).pack(side="left",padx=5)
    refresh()
