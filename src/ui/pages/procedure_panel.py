"""Engineer-facing source selection and method catalog, no hidden adoption."""
import customtkinter as ctk
import tkinter as tk
from tkinter import messagebox
from src.application.services.engineering_context import get_engineering_context
from src.application.services.procedure_catalog import (
    TARGETS,POLICY_TARGETS,PROCEDURES,selected_sources,resolve_clause,status,adopt)


def open_procedure_panel(parent,controller):
    db=controller.db
    global_db=controller.global_db
    project=controller.active_project_id
    if not db or not project or not global_db:
        messagebox.showwarning("Project required","Open a project and reference library first.",parent=parent)
        return
    dlg=ctk.CTkToplevel(parent)
    dlg.title("Engineering methods and ethics")
    dlg.geometry("900x650")
    dlg.transient(parent.winfo_toplevel())
    dlg.lift()
    dlg.focus_force()
    ctk.CTkLabel(dlg,text="Engineering methods and ethics",font=ctk.CTkFont(size=20,weight="bold")).pack(pady=(10,2))
    ctk.CTkLabel(dlg,text="Internal procedure templates are not professional standards. Choose an exact external source.",wraplength=820).pack(pady=(0,8))
    form=ctk.CTkFrame(dlg)
    form.pack(fill="x",padx=12,pady=4)
    form.grid_columnconfigure(1,weight=1)
    targets={"Ethics":"ETHICS","Practice":"PRACTICE","Requirement":"U01","Revision":"U02","Quantities":"U03","BOQ":"U04","Programme":"U05","Inspection request":"U06","Method statement":"U07"}
    target=ctk.CTkComboBox(form,values=list(targets),state="readonly")
    source_frame=ctk.CTkFrame(form)
    source=tk.Listbox(source_frame,height=3,exportselection=False,bg="#232323",fg="white",selectmode="browse")
    source.pack(side="left",fill="both",expand=True)
    scrollbar=tk.Scrollbar(source_frame,orient="vertical",command=source.yview)
    scrollbar.pack(side="right",fill="y")
    source.configure(yscrollcommand=scrollbar.set)
    locator=ctk.CTkComboBox(form,values=[""],width=480)
    reason=ctk.CTkEntry(form,placeholder_text="Why this source applies to this project",width=480)
    for n,(label,widget) in enumerate((("Procedure / policy",target),("Selected reference",source_frame),("Exact clause / locator",locator),("Selection reason",reason))):
        ctk.CTkLabel(form,text=label).grid(row=n,column=0,sticky="w",padx=10,pady=5)
        widget.grid(row=n,column=1,sticky="ew",padx=10,pady=5)
    actions=ctk.CTkFrame(dlg)
    actions.pack(fill="x",padx=12,pady=4)
    view=ctk.CTkTextbox(dlg,wrap="word")
    view.pack(fill="both",expand=True,padx=12,pady=6)
    choices={}
    previewed=None
    def active():
        if controller.db is not db or controller.active_project_id!=project:
            raise ValueError("Project changed. Reopen the method catalog.")
    def write(text):
        view.configure(state="normal")
        view.delete("1.0","end")
        view.insert("1.0",text)
        view.configure(state="disabled")
    def source_choice():
        index=source.curselection()
        return choices.get(source.get(index[0])) if index else None
    def show_status():
        active()
        out=status(db,global_db,project,targets[target.get()])
        spec=out["contract"]
        lines=[out["target"]+" | "+out["state"],spec.get("title",""),spec.get("purpose",""),
               "Internal workflow version: "+spec.get("version",""),"Authority: "+spec.get("authority","")]
        if out["binding"]:
            b=out["binding"]; ref=b["source"]
            lines.append(f"Selected by engineer: {ref['code']} | {ref['edition']} | {ref['publisher']} | {ref['locator']} | revision {b['revision']}")
            lines.append("Source SHA-256: "+ref["source_sha256"])
        lines.extend("HOLD: "+h for h in out["holds"])
        for key in ("inputs","allowed_assumptions","tools","outputs","checks","holds"):
            if spec.get(key): lines.append(key.title().replace("_"," ")+": "+"; ".join(spec[key]))
        lines.append("Professional approval remains with the human engineer.")
        write("\n".join(lines))
    def source_changed(_=None):
        nonlocal previewed
        previewed=None
        item=source_choice()
        locs=[] if not item else [r[0] for r in global_db.execute("SELECT DISTINCT path FROM clauses WHERE standard_id=? ORDER BY path LIMIT 200",(item["standard_id"],)).fetchall()]
        locator.configure(values=locs or [""])
        locator.set(locs[0] if locs else "")
        show_status()
    def target_changed(_=None):
        nonlocal choices
        active()
        options=selected_sources(db,global_db,project,targets[target.get()])
        choices={f"{i['code']} | {i['edition']} | {i['region']} | {i['publisher']}":i for i in options}
        reason.delete(0,"end")
        source.delete(0,"end")
        for label in choices:
            source.insert("end",label)
        if not choices:
            source.insert("end","No selected reference")
        elif len(choices)==1:
            source.selection_set(0)
        else:
            prior=status(db,global_db,project,targets[target.get()]).get("binding")
            if prior:
                for idx,item in enumerate(choices.values()):
                    if item["standard_id"]==prior["source"]["standard_id"]:
                        source.selection_set(idx)
                        source.see(idx)
                        break
        source_changed()
    def preview():
        nonlocal previewed
        try:
            active()
            item=source_choice()
            if not item: raise ValueError("Select a matching project reference before continuing")
            t=targets[target.get()]
            data=resolve_clause(db,global_db,project,t,item["standard_id"],locator.get())
            previewed=(t,data,get_engineering_context(db,project))
            write(f"PREVIEW ONLY: {data['code']} | Edition {data['edition']} | {data['publisher']} | {data['region']}\nClause: {data['locator']}\nSource SHA-256: {data['source_sha256']}\n\n{data['excerpt']}\n\nThe engineer must explicitly confirm applicability.")
        except Exception as exc:
            previewed=None
            messagebox.showwarning("Source held",str(exc),parent=dlg)
    def save():
        try:
            active()
            item=source_choice()
            if not item or not previewed: raise ValueError("Preview the exact selected source before adopting it")
            t=targets[target.get()]
            data=resolve_clause(db,global_db,project,t,item["standard_id"],locator.get())
            if previewed!=(t,data,get_engineering_context(db,project)): raise ValueError("Source changed. Preview again.")
            if not reason.get().strip(): raise ValueError("Enter the applicability reason")
            if not messagebox.askyesno("Confirm method source",f"Confirm this exact {t} source for this project?\n{data['code']} | {data['edition']} | {data['locator']}\nThis records selection, not professional certification.",parent=dlg): return
            active()
            if previewed!=(t,resolve_clause(db,global_db,project,t,item["standard_id"],locator.get()),get_engineering_context(db,project)):
                raise ValueError("Context or source changed during confirmation. Preview again.")
            adopt(db,global_db,project,t,item["standard_id"],locator.get(),reason=reason.get(),confirmed=True)
            show_status()
            messagebox.showinfo("Method source recorded","Selection retained with source and context version. No engineering work was approved.",parent=dlg)
        except Exception as exc:
            messagebox.showwarning("Source held",str(exc),parent=dlg)
    ctk.CTkButton(actions,text="Preview clause",command=preview).pack(side="left",padx=6,pady=5)
    ctk.CTkButton(actions,text="Adopt source",command=save).pack(side="left",padx=6,pady=5)
    ctk.CTkButton(actions,text="Check status",command=show_status).pack(side="left",padx=6,pady=5)
    from src.application.services.investigation_foundation import review_text
    ctk.CTkButton(actions,text="Investigation foundation",command=lambda:write(review_text())).pack(side="left",padx=6,pady=5)
    target.configure(command=target_changed)
    source.bind("<<ListboxSelect>>",source_changed)
    target.set(next(iter(targets)))
    target_changed()
