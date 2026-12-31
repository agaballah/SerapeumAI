import os
import customtkinter as ctk

def governing_clause_from_results(rows, selected_index=None):
    """Use only a result the engineer explicitly chose from the current search."""
    if type(selected_index) is not int or not 0 <= selected_index < len(rows):
        return None
    row = rows[selected_index]
    if not row.get("standard_id") or not row.get("path"):
        return None
    return {"standard_id": row["standard_id"], "path": row["path"],
            "title": row.get("standard_title", ""), "edition": row.get("edition", "")}
import tkinter as tk
from tkinter import simpledialog, messagebox, filedialog
from src.ui.pages.base_page import BasePage
from src.ui.styles.theme import Theme
from src.ui.widgets.smart_import_wizard import SmartImportWizard
from src.application.jobs.ingest_file_job import IngestFileJob

from src.ui.panels.file_detail_panel import FileDetailPanel
from src.infra.dependency_status import DependencyHealthChecker
from src.infra.persistence.windows_paths import io_path

class DocumentsPage(BasePage):
    def __init__(self, parent, controller):
        super().__init__(parent, controller)
        
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        
        self.scroll_body = ctk.CTkScrollableFrame(self, fg_color=Theme.BG_DARKEST, bg_color=Theme.BG_DARKEST)
        self.scroll_body.grid(row=2, column=0, sticky="nsew")
        # Keep file/version lookup above the scrolling inventory. Every archived
        # version must remain reachable even beyond the 200 recent-row view.
        filter_bar=ctk.CTkFrame(self, fg_color=Theme.BG_DARKER)
        filter_bar.grid(row=0,column=0,sticky="ew",padx=12,pady=(8,0))
        self.version_filter=ctk.CTkEntry(filter_bar,placeholder_text="Filter file or version",width=180)
        self.version_filter.pack(side="left",padx=8,pady=5,expand=True,fill="x")
        self.version_filter.bind("<Return>",lambda _event:self.refresh_list())
        ctk.CTkButton(filter_bar,text="Find version",width=110,command=self.refresh_list).pack(side="left",padx=8)
        ctk.CTkButton(filter_bar,text="Clear filter",width=100,command=self._clear_filter).pack(side="left",padx=8)
        self.scroll_body.grid_columnconfigure(0, weight=1)
        reference_bar=ctk.CTkFrame(self,fg_color=Theme.BG_DARKER)
        reference_bar.grid(row=1,column=0,sticky="ew",padx=12,pady=4)
        reference_top=ctk.CTkFrame(reference_bar,fg_color="transparent")
        reference_top.pack(fill="x")
        # A grid shares space and wraps on compact project windows instead of
        # pushing the reference picker beyond the viewport.
        compact = getattr(controller, "_compact_ui", False)
        columns = 2 if compact else 4
        for col in range(columns):
            reference_top.grid_columnconfigure(col, weight=1, uniform="reference_actions")
        actions = (("Project documents",lambda:self._switch_scope("Project Scope")),
                   ("Reference library",lambda:self._switch_scope("Global Standards")),
                   ("Add reference",self._add_reference),
                   ("Selected references",self._selected_references))
        for index, (label, command) in enumerate(actions):
            ctk.CTkButton(reference_top,text=label,width=105,height=26,command=command,
                          fg_color=Theme.PRIMARY if index == 0 else Theme.SURFACE,
                          hover_color=Theme.ACCENT).grid(row=index//columns,column=index%columns,
                                                       sticky="ew",padx=4,pady=2)
        method_row=ctk.CTkFrame(reference_bar,fg_color="transparent")
        method_row.pack(fill="x")
        ctk.CTkButton(method_row,text="Methods & ethics",width=140,command=self._open_procedures).pack(side="left",padx=6,pady=(0,5))
        ctk.CTkButton(method_row,text="Discover references",width=150,command=self._open_discovery).pack(side="left",padx=6,pady=(0,5))
        ctk.CTkButton(method_row,text="Private reuse",width=125,command=self._open_private_reuse).pack(side="left",padx=6,pady=(0,5))
        
        # Header Section
        self.frame_header = ctk.CTkFrame(self.scroll_body, fg_color=Theme.BG_DARKEST)
        self.frame_header.grid(row=0, column=0, pady=(40, 20), padx=40, sticky="ew")
        
        self.lbl_title = tk.Label(self.frame_header, text="Project Document Center", 
                                  font=Theme.FONT_H1, fg=Theme.TEXT_MAIN, bg=Theme.BG_DARKEST)
        self.lbl_title.pack(side="left")
        
        # Toolbar
        self.frame_tools = ctk.CTkFrame(self.scroll_body, fg_color=Theme.BG_DARKER, border_width=1, border_color=Theme.BG_DARK)
        self.frame_tools.grid(row=1, column=0, sticky="ew", padx=40, pady=10)
        self.frame_tools.grid_columnconfigure(0, weight=0) # Import button
        self.frame_tools.grid_columnconfigure(1, weight=0) # Refresh button
        self.frame_tools.grid_columnconfigure(2, weight=1) # Empty space to push buttons left
        
        self.btn_import = ctk.CTkButton(self.frame_tools, text="Import Documents", 
                                      fg_color=Theme.PRIMARY, hover_color=Theme.ACCENT,
                                      bg_color=Theme.BG_DARKER,
                                      command=self.open_wizard)
        self.btn_import.grid(row=0, column=0, padx=20, pady=15)
        
        self.btn_refresh = ctk.CTkButton(self.frame_tools, text="Refresh", command=self.refresh_list)
        self.btn_refresh.grid(row=0, column=1, padx=10, pady=15)

        self.lbl_scope = tk.Label(self.frame_tools, text="View Scope:", 
                                  font=Theme.FONT_BODY, fg=Theme.TEXT_MUTED, bg=Theme.BG_DARKER)
        self.lbl_scope.grid(row=0, column=2, padx=(20, 5), pady=15)
        
        self.combo_scope = ctk.CTkComboBox(self.frame_tools, values=["Project Scope", "Global Standards"], 
                                         width=180, fg_color=Theme.BG_DARKEST, border_color=Theme.BG_DARK,
                                         command=self._on_scope_change)
        self.combo_scope.set("Project Scope")
        self.combo_scope.grid(row=0, column=3, padx=10, pady=15)
        
        self.lbl_scope_hint = tk.Label(
            self.frame_tools,
            text="Project Scope shows active project files. Global Standards shows the canonical global standards library.",
            font=Theme.FONT_BODY, fg=Theme.TEXT_MUTED, bg=Theme.BG_DARKER, justify="left", wraplength=520
        )
        self.lbl_scope_hint.grid(row=1, column=0, columnspan=4, padx=20, pady=(0, 15), sticky="w")
        
        # Main Grid / Table Area
        self.frame_main = ctk.CTkFrame(self.scroll_body, fg_color="transparent")
        self.frame_main.grid(row=2, column=0, sticky="nsew", padx=40, pady=20)
        self.frame_main.grid_columnconfigure(0, weight=1)
        
        # File List Area
        self.file_list_frame = ctk.CTkFrame(self.frame_main, fg_color=Theme.BG_DARKER)
        self.file_list_frame.grid(row=0, column=0, sticky="nsew")
        self.file_list_frame.grid_columnconfigure(0, weight=1) # Ensure content expands
        
        self.scroll_files = self.file_list_frame # Reuse name to avoid deep changes
        self._update_scope_context()
        self._listing_generation=0
        self._listing_offset=0
        self._listing_total=0
        self._document_status_rows=[]
        paging=ctk.CTkFrame(self.frame_tools,fg_color="transparent")
        paging.grid(row=2,column=0,columnspan=4,sticky="ew",padx=20,pady=(0,8))
        self.prev_versions=ctk.CTkButton(paging,text="Previous 200",width=110,state="disabled",command=lambda:self._change_page(-1));self.prev_versions.pack(side="left",padx=4)
        self.next_versions=ctk.CTkButton(paging,text="Next 200",width=110,state="disabled",command=lambda:self._change_page(1));self.next_versions.pack(side="left",padx=4)
        self.version_count=ctk.CTkLabel(paging,text="",wraplength=350);self.version_count.pack(side="left",padx=8)

    def _clear_filter(self):
        self.version_filter.delete(0,"end")
        self.refresh_list()

    def on_show(self):
        self.refresh_list()

    def reset_view(self):
        self._listing_generation+=1
        self._listing_offset=0
        self._document_status_rows=[]
        for widget in self.scroll_files.winfo_children():
            widget.destroy()
        self.version_filter.delete(0,'end')
        self.combo_scope.set('Project Scope')
        self._update_scope_context()

    def _current_scope_is_global(self) -> bool:
        return self.combo_scope.get() == "Global Standards"

    def _update_scope_context(self):
        if self._current_scope_is_global():
            self.lbl_title.configure(text="Global Standards Library")
            self.lbl_scope_hint.configure(text="Browse standards documents from the canonical global library. This route is reference/import scope, not project truth by itself.")
        else:
            self.lbl_title.configure(text="Project Document Center")
            self.lbl_scope_hint.configure(text="Browse all registered versions in pages, or filter by filename/version ID. For every inventoried file, including not yet registered, open Project file intake.")

    def _on_scope_change(self, _value=None):
        self.version_filter.delete(0,"end")
        self._update_scope_context()
        self.refresh_list()

    def _switch_scope(self,scope):
        self.combo_scope.set(scope)
        self._on_scope_change()

    def _reference_metadata(self,path):
        from src.reference_service.reference_authority import classify_scope
        suggested=classify_scope(os.path.basename(path))
        if not messagebox.askyesno("Cross-project reference permission",
                f"Suggested scope: {suggested}. Copy this source into your local general reference library for selection across projects? Do not include confidential or project-only documents. No automatic adoption.",parent=self):
            return None
        metadata={"share_confirmed":True}
        for field,label in (
            ("code","Reference code/title"),("edition","Exact edition/year (UNKNOWN if unverified)"),
            ("region","Jurisdiction or region"),("publisher","Issuing body / publisher"),
            ("source_type","Source type: CODE, STANDARD, MANUAL, PRACTICE, ETHICS, TECHNIQUE, OTHER")):
            value=simpledialog.askstring("Reference identity",label,parent=self)
            if not value or not value.strip(): return None
            metadata[field]=value.strip()
        if os.path.splitext(path)[1].lower()==".pdf":
            pages=simpledialog.askstring("Reference source scope","Optional: exact physical PDF page numbers, comma-separated (e.g. 48,49). Leave blank for full import. Selected pages retain the full archived original and are review-only.",parent=self)
            if pages is None:return None
            if pages.strip():
                try:
                    from src.reference_service.native_reference_pages import selected_pages
                    metadata["selected_native_pages"]=selected_pages([int(x.strip()) for x in pages.split(",")])
                except (ValueError,TypeError):
                    messagebox.showwarning("Invalid physical pages","Choose 1–20 distinct positive page numbers, separated by commas.",parent=self);return None
        return metadata

    def _submit_import(self,path,is_global,manager,project):
        import uuid
        if not manager or self.controller.job_manager is not manager:
            messagebox.showwarning("Project changed","Open the intended project before importing.",parent=self)
            return
        metadata=self._reference_metadata(path) if is_global else {}
        if metadata is None or self.controller.job_manager is not manager or self.controller.active_project_id!=project:
            return
        manager.submit(IngestFileJob(job_id=f"ingest_{uuid.uuid4().hex[:6]}",project_id=project,
                     file_path=path,is_global=is_global,reference_meta=metadata))

    def _add_reference(self):
        manager=self.controller.job_manager
        project=self.controller.active_project_id
        if not manager or not project:
            messagebox.showwarning("Open a project","Open the intended project before adding references.",parent=self)
            return
        path=filedialog.askopenfilename(title="Choose local reference source",
                filetypes=[("Reference documents","*.pdf *.docx *.txt *.md *.json"),("All files","*.*")],parent=self)
        if path:
            self._submit_import(path,True,manager,project)
            self._switch_scope("Global Standards")

    def _open_private_reuse(self):
        from src.ui.pages.private_reuse_panel import open_private_reuse_panel
        open_private_reuse_panel(self,self.controller)

    def _open_discovery(self):
        from src.ui.pages.online_reference_panel import open_online_reference_panel
        open_online_reference_panel(self,self.controller)

    def _open_procedures(self):
        from src.ui.pages.procedure_panel import open_procedure_panel
        open_procedure_panel(self,self.controller)

    def _selected_references(self):
        from src.reference_service.reference_manager import ReferenceManager
        if not self.controller.db or not self.controller.active_project_id:
            return
        mounted=self.controller.db
        project=self.controller.active_project_id
        manager=ReferenceManager(mounted)
        dlg=ctk.CTkToplevel(self)
        dlg.title("Project selected references")
        dlg.geometry("840x620")
        dlg.transient(self.winfo_toplevel())
        dlg.lift()
        dlg.focus_force()
        active=manager.get_active(project) or {}
        choices=ctk.CTkTextbox(dlg,height=140,wrap="word")
        choices.pack(fill="x",padx=12,pady=8)
        items=[i for i in active.get("items",[]) if i.get("type")=="standard"]
        choices.insert("1.0","\n".join(f"{i.get('status')}: {i.get('code')} | {i.get('edition')} | {i.get('issuer',i.get('publisher','unknown'))} | {i.get('region')}\nSource SHA: {i.get('source_sha256')}" for i in items) or "No selected reference. Select an edition in the reference library.")
        field=ctk.CTkEntry(dlg,placeholder_text="Search selected references",width=420)
        field.pack(padx=12,pady=6)
        result=ctk.CTkTextbox(dlg,wrap="word")
        role=ctk.CTkLabel(dlg,text="Governing clause selection (explicit, project-scoped; does not adopt a method)")
        role.pack(padx=12,pady=(4,2),anchor="w")
        state=ctk.CTkLabel(dlg,text="")
        state.pack(padx=12,pady=2,anchor="w")
        result_rows=[]
        def same_project():
            return self.controller.db is mounted and self.controller.active_project_id == project

        def clear_governing():
            if not same_project():
                state.configure(text="Project changed. Reopen selected references.")
                return
            manager.clear_governing_reference(project)
            picker.pack_forget()
            state.configure(text="Governing clause cleared.")

        def use_result(index):
            if not same_project():
                state.configure(text="Project changed. Reopen selected references.")
                return
            selected=governing_clause_from_results(result_rows,index)
            if selected is None:
                state.configure(text="Choose a source-bound result first.")
                return
            try:
                reason=simpledialog.askstring("Governing reference applicability","Why does this exact edition and clause govern the current project role, discipline and stage? Consultative guidance is not a governing requirement.",parent=dlg)
                if not reason or not same_project():return
                manager.set_governing_reference(project,selected["standard_id"],selected["path"],global_db=self.controller.global_db,reason=reason,confirmed=True)
                picker.pack_forget()
                state.configure(text=f"Governing clause selected: {selected['title']} | Edition {selected['edition']} | {selected['path']}")
            except (ValueError, KeyError, OSError) as exc:
                state.configure(text=f"Governing clause not selected: {exc}")

        btns=ctk.CTkFrame(dlg); btns.pack(padx=12,pady=2,anchor="w")
        ctk.CTkButton(btns,text="Clear governing clause",command=clear_governing).pack(side="left",padx=3)
        picker=ctk.CTkScrollableFrame(dlg,height=115)
        def open_governing_choices():
            if not same_project():
                state.configure(text="Project changed. Reopen selected references.")
            elif not picker.winfo_children():
                state.configure(text="Search selected references before choosing a clause.")
            else:
                picker.pack(fill="x",padx=12,pady=3,before=result)

        def search():
            picker.pack_forget()
            result_rows.clear()
            for child in picker.winfo_children():
                child.destroy()
            result.delete("1.0","end")
            if not same_project():
                result.insert("1.0","Project changed. Reopen the reference search.")
                return
            rows=manager.retrieve_pinned_references(project,self.controller.global_db,field.get())
            result_rows.extend(rows)
            for index,row in enumerate(rows):
                choice=governing_clause_from_results(result_rows,index)
                if choice is None:
                    continue
                line=ctk.CTkFrame(picker,fg_color="transparent")
                line.pack(fill="x",padx=4,pady=2)
                ctk.CTkButton(line,text=f"Choose {choice['title']}",anchor="w",
                              command=lambda i=index:use_result(i)).pack(side="left",padx=(0,8))
                ctk.CTkLabel(line,text=f"Edition {choice['edition']} | {choice['path']}",anchor="w").pack(side="left")
            text="\n\n".join(f"{r['standard_title']} | Edition {r['edition']} | {r['publisher']} | {r['region']}\n"
                f"{r['path']} | {r['quality']} | {r['reference_status']}\nSHA-256: {r['source_sha256']}\n{r['text']}" for r in rows)
            result.insert("1.0",text or "No source-bound selected reference result. Missing, unselected or unverified sources are held.")
        ctk.CTkButton(btns,text="Search references",command=search).pack(side="left",padx=3)
        ctk.CTkButton(btns,text="Choose governing clause",command=open_governing_choices).pack(side="left",padx=3)
        field.bind("<Return>",lambda _event:search())
        result.pack(fill="both",expand=True,padx=12,pady=8)

    def open_wizard(self):
        if not self.controller.job_manager:
            return
        initial=self._current_scope_is_global()
        manager=self.controller.job_manager
        project=self.controller.active_project_id
        def on_import(path,header_row=0,is_global=initial):
            self._submit_import(path,is_global,manager,project)
        wizard=SmartImportWizard(self,on_import)
        if initial:
            wizard.check_global.select()
        else:
            wizard.check_global.deselect()

    def on_app_close(self):
        super().on_app_close()

    def _change_page(self,direction):
        target=self._listing_offset+direction*200
        if 0<=target<self._listing_total:
            self._listing_offset=target;self.refresh_list(reset_page=False)

    def refresh_list(self,reset_page=True):
        """Bounded local SQL read in a worker; widget batches stay on the UI thread."""
        if reset_page:self._listing_offset=0
        self._document_status_rows=[]
        self.prev_versions.configure(state="disabled");self.next_versions.configure(state="disabled")
        self.version_count.configure(text="Reading document inventory…")
        self._listing_generation += 1
        generation=self._listing_generation
        # Clear
        for widget in self.scroll_files.winfo_children():
            widget.destroy()
            
        if not (self.controller.global_db if self._current_scope_is_global() else self.controller.db):
             return
             
        self.lbl_title.configure(text=("Global Standards Library (Loading...)" if self._current_scope_is_global() else "Project Document Center (Loading...)"))
        is_global_scope = self._current_scope_is_global()
        self._query_files(is_global_scope,generation)

    def _query_files(self, is_global_scope=False,generation=None):
        from queue import SimpleQueue,Empty
        from threading import Thread
        target_db = self.controller.global_db if is_global_scope else self.controller.db
        if target_db is None:return
        query=self.version_filter.get().strip().lower()
        offset=self._listing_offset
        params=(query,query,query)
        result=SimpleQueue()
        def run():
            try:
                where="WHERE (?='' OR instr(lower(fv.source_path),?)>0 OR instr(lower(fv.file_version_id),?)>0)"
                total=target_db.execute("SELECT COUNT(*) FROM file_versions fv "+where,params).fetchone()[0]
                # Keep the mounted route honest: global scope uses only the
                # canonical global DB. Distinguish run status and exact revision.
                if is_global_scope:
                    sql="""SELECT fv.source_path,fv.file_id,fv.file_ext,er.status,er.diagnostics_json,fv.file_version_id FROM file_versions fv LEFT JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id) """+where+" ORDER BY fv.imported_at DESC,fv.file_version_id LIMIT 200 OFFSET ?"
                else:
                    sql="""SELECT fv.source_path, fv.file_id, fv.file_ext, er.status, er.diagnostics_json, fv.file_version_id,
                             EXISTS(SELECT 1 FROM documents d JOIN file_registry fr ON fr.file_id=fv.file_id
                                    WHERE d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256) AS is_current,fv.sha256
                         FROM file_versions fv LEFT JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id) """+where+" ORDER BY fv.imported_at DESC,fv.file_version_id LIMIT 200 OFFSET ?"
                # Project only status fields; enormous source diagnostics are
                # kept in the database and inspectable in the exact-version view.
                scalar_keys=("schedule_format","schedule_status","native_reader_status","scope_suggestion","standard_id","authority_status")
                args=[]
                for key in scalar_keys:args.extend((f"'{key}'",f"substr(json_extract(er.diagnostics_json,'$.{key}'),1,256)"))
                for key in ("unsupported_format","ocr_unverified_pages","clause_spans"):
                    args.extend((f"'{key}'",f"CASE WHEN json_extract(er.diagnostics_json,'$.{key}') IS NOT NULL AND json_extract(er.diagnostics_json,'$.{key}') NOT IN (0,'','[]','{{}}') THEN 1 ELSE 0 END"))
                projection="CASE WHEN json_valid(er.diagnostics_json) THEN json_object("+','.join(args)+") ELSE '{}' END"
                sql=sql.replace("er.status,er.diagnostics_json,","er.status,"+projection+",").replace("er.status, er.diagnostics_json,","er.status,"+projection+",")
                rows=target_db.execute(sql,(*params,offset)).fetchall()
                result.put((rows,total,None))
            except Exception as e:result.put(([],0,str(e)))
            finally:
                close=getattr(target_db,"close_connection",None)
                if callable(close):close()
        def poll():
            active=self.controller.global_db if is_global_scope else self.controller.db
            if generation!=self._listing_generation or active is not target_db:return
            try:rows,total,error=result.get_nowait()
            except Empty:self.safe_ui_after(100,poll);return
            if error:
                self.lbl_title.configure(text="Document inventory unavailable - refresh to retry")
                self.version_count.configure(text="Inventory held: "+error[:150]);return
            self._listing_total=total
            self.prev_versions.configure(state="normal" if offset>0 else "disabled")
            self.next_versions.configure(state="normal" if offset+len(rows)<total else "disabled")
            self.version_count.configure(text=f"Versions {offset+1 if rows else 0}–{offset+len(rows)} of {total}")
            self.scroll_body._parent_canvas.yview_moveto(0)
            self._build_document_rows(rows,is_global_scope=is_global_scope,generation=generation,target_db=target_db)
        Thread(target=run,daemon=True,name="serapeum-document-list").start()
        self.safe_ui_after(100,poll)

    @staticmethod
    def _intake_status(source):
        # All labels describe observed workflow state, never accuracy.
        labels={"queued":("Queued - not yet read",Theme.WARNING),"extracting":("Processing source",Theme.WARNING),
                "building_facts":("Building scoped fact candidates",Theme.WARNING),
                "failed":("Reading failed/interrupted - review or Sync",Theme.DANGER_RED),
                "fact_review_required":("Fact scope held - review required",Theme.WARNING),
                "partial":("Partial - review required",Theme.WARNING),"needs_visual":("Visual review required",Theme.WARNING),
                "review_required":("Source review required",Theme.WARNING),"unsupported":("Unsupported - original retained",Theme.WARNING),
                "extracted":("Source read - verify scope",Theme.SUCCESS)}
        if getattr(source,"pdf_visit",None) and source.state in ("extracting","failed"):
            page,visited,total=source.pdf_visit
            prefix="Failed: last page" if source.state=="failed" else "PDF page"
            return f"{prefix} {page}/{total}; {visited} visited, not saved",Theme.DANGER_RED if source.state=="failed" else Theme.WARNING
        return labels.get(source.state)

    def refresh_intake_labels(self,readiness):
        """Refresh existing current-version rows without rebuilding the list."""
        if self._current_scope_is_global() or not readiness:return
        from pathlib import Path
        observed={str(Path(s.path)):s for s in readiness.sources}
        inventory=(getattr(self.controller,"_last_intake_result",None) or {}).get("inventory",{})
        for widget,row,base in self._document_status_rows:
            text,color=base
            path,vid,digest=row
            source=observed.get(str(Path(path)))
            if source is not None and inventory.get(source.path)==digest:
                binding=source.source_binding
                if binding is None or binding[0]==vid:
                    # Preserve precise native/schedule labels when read is
                    # terminal; live processing/holds must supersede stale SQL.
                    if source.state!="extracted" or not text.startswith(("Source read","Native derivative","Schedule - review only")):
                        text,color=self._intake_status(source) or base
            widget.configure(text=text,text_color=color)

    def _build_document_rows(self, rows, batch_size=20, start_idx=0, is_global_scope=False,generation=None,target_db=None):
        active=self.controller.global_db if is_global_scope else self.controller.db
        if generation!=self._listing_generation or active is not target_db:
            return
        if not rows:
            self.lbl_title.configure(text="No matching document versions" if self.version_filter.get().strip() else ("Global Standards Library" if is_global_scope else "Project Document Center"))
            return

        end_idx = min(start_idx + batch_size, len(rows))
        current_batch = rows[start_idx:end_idx]

        for r in current_batch:
            path = r[0]
            fname = os.path.basename(path.replace("\\",os.sep))
            fid = r[1]
            version_id = r[5] if len(r)>5 else None
            file_ext = (r[2] or "").lower() if len(r) > 2 else ""

            row = ctk.CTkFrame(self.scroll_files, cursor="hand2", fg_color=Theme.SURFACE, corner_radius=8, border_width=1, border_color=Theme.BORDER_DIM)
            row.pack(fill="x", pady=4, padx=10)

            # Click Handler
            def open_inspector(event, p=path, f=fid, v=version_id):
                active=self.controller.global_db if is_global_scope else self.controller.db
                if active is not target_db or generation!=self._listing_generation:
                    return
                FileDetailPanel(self, target_db, file_id=f, file_path=p,file_version_id=v)

            row.bind("<Button-1>", open_inspector)

            native = file_ext in ('.dwg','.rvt','.rfa','.mpp') and version_id
            if file_ext=='.xml' and version_id:
                import json
                try: native=bool(json.loads(r[4] or '{}').get('schedule_format'))
                except (ValueError,TypeError): native=False
            lbl = ctk.CTkLabel(row, text=(fname+' ['+str(version_id)[:8]+']' if version_id else fname), text_color=Theme.TEXT_OFFWHITE, font=("Arial", 13))
            lbl.pack(side="left", padx=15, pady=10)
            lbl.bind("<Button-1>", open_inspector)

            # Status label with dependency-aware classification
            if not is_global_scope:
                import json
                state = r[3]
                try:
                    details = json.loads(r[4] or "{}")
                except (ValueError, TypeError):
                    details = {}
                if not os.path.isfile(io_path(path)):
                    status_text = "Source missing - archive retained"
                    status_fg = Theme.WARNING
                elif details.get("schedule_status")=="REVIEW_ONLY":
                    status_text = "Schedule - review only"
                    status_fg = Theme.WARNING
                elif details.get("schedule_status")=="ARCHIVE_ONLY":
                    status_text = "Archived only - schedule reader hold"
                    status_fg = Theme.WARNING
                elif details.get("native_reader_status") == "NATIVE_GLTF_REVIEW_ONLY":
                    status_text = "Original 3D scene - review only"
                    status_fg = Theme.WARNING
                elif details.get("native_reader_status") == "DERIVATIVE_REVIEW_ONLY":
                    status_text = "Native derivative - review only"
                    status_fg = Theme.WARNING
                elif details.get("native_reader_status") == "ARCHIVE_ONLY":
                    status_text = "Archived only - native reader hold"
                    status_fg = Theme.WARNING
                elif state == "PARTIAL" and details.get("unsupported_format"):
                    status_text = "Archived only - unsupported format"
                    status_fg = Theme.WARNING
                elif state == "PARTIAL":
                    status_text = "Partial - review required"
                    status_fg = Theme.WARNING
                elif state in ("FAILED","CANCELLED"):
                    status_text = "Extraction failed/interrupted - review or Sync"
                    status_fg = Theme.DANGER_RED
                elif state == "SUCCESS" and details.get("ocr_unverified_pages"):
                    status_text = "OCR - review required"
                    status_fg = Theme.WARNING
                elif state == "SUCCESS":
                    status_text = "Source read - verify scope"
                    status_fg = Theme.SUCCESS
                elif isinstance(state,str) and state.startswith("RUNNING"):
                    status_text = "Processing source - check current intake"
                    status_fg = Theme.WARNING
                else:
                    status_text = "Extraction pending"
                    status_fg = Theme.WARNING
                suggestion=details.get("scope_suggestion")
                if suggestion in ("USER_PRIVATE_REUSABLE","GENERAL_REFERENCE"):
                    status_text += " | Scope review suggested"
                from src.reference_service.approved_reference_catalog import known_name
                if len(r)>6 and r[6] and known_name(fname) and suggestion=="GENERAL_REFERENCE":
                    def admit(path=path,version=version_id,owner=target_db):
                        from src.reference_service.approved_reference_catalog import PROVENANCE
                        import uuid
                        project=self.controller.active_project_id;manager=self.controller.job_manager
                        if not project or not manager or self.controller.db is not owner:return
                        if not messagebox.askyesno("Admit selected official reference",PROVENANCE["rights_scope"]+"\n\n"+PROVENANCE["applicability"]+"\nCopy exact current original privately and index only authorized physical pages 24–25?",parent=self):return
                        if self.controller.db is not owner or self.controller.active_project_id!=project:return
                        manager.submit(IngestFileJob(job_id=f"ingest_{uuid.uuid4().hex[:6]}",project_id=project,file_path=path,is_global=True,reference_meta={"project_source_version":version,"share_confirmed":True}))
                    ctk.CTkButton(row,text="Admit reference",command=admit,width=110).pack(side="left",padx=8)
                if len(r)>6 and not r[6]:
                    status_text="Historical — "+status_text
                    status_fg=Theme.WARNING
            else:
                import json
                details=json.loads(r[4] or "{}")
                sid=details.get("standard_id")
                status_text=("Indexed reference - review required" if r[3]=="SUCCESS" else "Reference coverage or identity incomplete") if sid else "Reference not qualified"
                status_fg=Theme.WARNING
                if sid and details.get("clause_spans") and details.get("authority_status")=="IDENTITY_DECLARED" and self.controller.active_project_id:
                    def pin(standard_id=sid):
                        from src.reference_service.reference_manager import ReferenceManager
                        from tkinter import messagebox
                        project_id=self.controller.active_project_id
                        if not project_id:
                            return
                        ref=self.controller.global_db.get_standard(standard_id)
                        metadata=json.loads(ref["meta"] or "{}")
                        if not messagebox.askyesno("Select reference edition",
                            f"Select {metadata.get('code')} edition {metadata.get('edition')}, {metadata.get('publisher')}, {metadata.get('region')} for {project_id}? Selecting a reference is not approval of its extracted wording.",parent=self):
                            return
                        try:
                            manager=ReferenceManager(self.controller.db)
                            active=manager.get_active(project_id)
                            if not active:
                                active=manager.create_set("Project reference editions",meta={"project_id":project_id})
                            manager.pin_standard(project_id,active["id"],self.controller.global_db,standard_id)
                            messagebox.showinfo("Reference selected","Exact edition selected for this project; extracted wording remains review-only.",parent=self)
                        except Exception as exc:
                            messagebox.showerror("Reference selection failed",str(exc),parent=self)
                    ctk.CTkButton(row,text="Select edition",command=pin,width=110).pack(side="left",padx=8)
            status = ctk.CTkLabel(row, text=status_text, text_color=status_fg, font=("Arial", 11, "bold"))
            status.pack(side="right", padx=15)
            status.bind("<Button-1>", open_inspector)
            if not is_global_scope and len(r)>7 and r[6]:
                self._document_status_rows.append((status,(path,version_id,r[7]),(status_text,status_fg)))

        self.refresh_intake_labels(getattr(self.controller,"_intake_readiness",None))
        if end_idx < len(rows):
            # Schedule next batch to avoid blocking the UI thread
            self.safe_ui_after(10, lambda: self._build_document_rows(rows, batch_size, end_idx, is_global_scope=is_global_scope,generation=generation,target_db=target_db))
        else:
            self.lbl_title.configure(text=("Global Standards Library" if is_global_scope else "Project Document Center"))
