import customtkinter as ctk
import logging
import os
import hashlib

from src.application.services.cad_evidence_presentation import (
    build_cad_evidence_view,
    render_cad_evidence_text,
)
from src.application.services.file_inspector_presentation import (
    ArchivedPdfPageUnavailable, build_file_inspector_payload, build_native_reader_payload,
    render_archived_pdf_page, resolve_inspector_version, verified_inspector_archive,
)
from src.ui.styles.theme import Theme
from src.application.services.msproject_evidence import schedule_inspector

logger = logging.getLogger(__name__)


class FileDetailPanel(ctk.CTkToplevel):
    def __init__(self, parent, db, file_id=None, file_path=None, project_id=None, page_no=None, file_version_id=None, *, pdf_preview_backend=None):
        super().__init__(parent, fg_color=Theme.BG_DARKEST)

        self.db = db
        self.quantity_controller = getattr(parent,"controller",None)
        self.file_path = file_path
        self.file_id = file_id
        self.file_version_id = file_version_id
        self.page_no = page_no
        if pdf_preview_backend is None:
            from src.infra.config.pdf_backend import application_pdf_backend
            pdf_preview_backend=application_pdf_backend()
        self._pdf_preview_backend = pdf_preview_backend
        # Project id may be supplied explicitly; otherwise fall back to the
        # parent controller (if it exposes one). This preserves backward
        # compatibility with callers that do not pass project_id.
        if project_id is not None:
            self.project_id = project_id
        else:
            controller = getattr(parent, "controller", None)
            self.project_id = getattr(controller, "active_project_id", None) if controller is not None else None

        self.title("File Inspector")
        # Keep the inspector above its own project window and within the display.
        self.transient(parent.winfo_toplevel())
        width=min(980,max(620,self.winfo_screenwidth()-80))
        height=min(760,max(460,self.winfo_screenheight()-100))
        x=max(0,(self.winfo_screenwidth()-width)//2)
        y=max(0,(self.winfo_screenheight()-height)//2)
        self.geometry(f"{width}x{height}+{x}+{y}")

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        filename = os.path.basename(file_path) if file_path else "Unknown"
        page_context = f" — page {page_no}" if page_no else ""
        self.lbl_title = ctk.CTkLabel(
            self,
            text=f"File Inspector — {filename}{page_context}",
            font=Theme.FONT_H2,
            text_color=Theme.TEXT_MAIN,
            fg_color=Theme.BG_DARKEST,
        )
        self.lbl_title.grid(row=0, column=0, pady=(20, 0), padx=30, sticky="w")

        # Citation banner when navigated from a specific page
        if page_no:
            self.lbl_citation = ctk.CTkLabel(
                self,
                text=f"Cited record {page_no} of {filename} (exact-version location in review)",
                font=Theme.FONT_BODY,
                text_color=Theme.WARNING,
                fg_color=Theme.BG_DARKER,
                corner_radius=6,
            )
            self.lbl_citation.grid(row=0, column=0, pady=(55, 0), padx=30, sticky="w")

        self.tabview = ctk.CTkTabview(self)
        self.tabview.grid(row=1, column=0, sticky="nsew", padx=20, pady=10)

        self.tab_review = self.tabview.add("Consolidated Review")
        self.tab_meta = self.tabview.add("Full Metadata")
        self.tab_raw = self.tabview.add("Raw Deterministic Extraction")
        self.tab_ai = self.tabview.add("AI Output Only")
        self.tab_cad = self.tabview.add("CAD Evidence")
        self.tab_original = self.tabview.add("Original Source")
        self.tabview.set("Consolidated Review")

        self.txt_review = self._make_textbox(self.tab_review)
        self.txt_meta = self._make_textbox(self.tab_meta)
        self.dwg_lookup_bar = ctk.CTkFrame(self.tab_raw)
        self.dwg_handle_entry = ctk.CTkEntry(self.dwg_lookup_bar, placeholder_text="Original DWG hex handle")
        self.dwg_handle_entry.pack(side="left", padx=4)
        ctk.CTkButton(self.dwg_lookup_bar,text="Read native source object",command=self._lookup_dwg_native_source).pack(side="left",padx=4)
        self.rvt_lookup_bar = ctk.CTkFrame(self.tab_raw)
        self.rvt_element_entry = ctk.CTkEntry(self.rvt_lookup_bar, placeholder_text="Native Revit element ID")
        self.rvt_element_entry.pack(side="left", padx=4)
        ctk.CTkButton(self.rvt_lookup_bar, text="Read saved parameters", command=self._lookup_rvt_parameters).pack(side="left", padx=4)
        ctk.CTkButton(self.rvt_lookup_bar, text="Back to preview", command=self._load_data).pack(side="left", padx=4)
        self.txt_raw = self._make_textbox(self.tab_raw)
        self.txt_ai = self._make_textbox(self.tab_ai)
        self.txt_cad = self._make_textbox(self.tab_cad)
        self.original_status=ctk.CTkLabel(self.tab_original,text="Exact original source pending",wraplength=800)
        self.original_status.pack(pady=8)
        buttons=ctk.CTkFrame(self.tab_original)
        buttons.pack()
        self.previous_page_button=ctk.CTkButton(buttons,text="Previous page",state="disabled",command=lambda:self._render_original(-1))
        self.previous_page_button.pack(side="left",padx=4)
        self.next_page_button=ctk.CTkButton(buttons,text="Next page",state="disabled",command=lambda:self._render_original(1))
        self.next_page_button.pack(side="left",padx=4)
        self.retry_preview_button=ctk.CTkButton(buttons,text="Retry preview",command=lambda:self._render_original(0),state="disabled")
        self.retry_preview_button.pack(side="left",padx=4)
        self.measure_pdf_button=ctk.CTkButton(buttons,text="Measure",command=self._measure_pdf)
        self.written_pdf_button=ctk.CTkButton(buttons,text="Written size",command=self._read_pdf_size)
        self.source_region_button=ctk.CTkButton(buttons,text="Drawing evidence",command=self._review_drawing_region)
        self.sheet_caption_button=ctk.CTkButton(self.tab_original,text="Review sheet captions",command=self._review_sheet_captions)
        self.view_review_button=ctk.CTkButton(self.tab_original,text="Review full drawing view",command=self._open_view_review)
        self.table_review_button=ctk.CTkButton(self.tab_original,text="Read selected table",command=self._open_table_review)
        self.sheet_visual_bar=ctk.CTkFrame(self.tab_original)
        from src.engine.extractors.local_ocr import requested_languages
        self.sheet_visual_language=ctk.CTkEntry(self.sheet_visual_bar,width=92)
        self.sheet_visual_language.insert(0,requested_languages())
        self.sheet_visual_language.pack(side="left",padx=4)
        self.sheet_visual_button=ctk.CTkButton(self.sheet_visual_bar,text="Find visual captions",command=self._find_visual_captions,width=120)
        self.sheet_visual_button.pack(side="left",padx=4)
        self.recovered_text_button=ctk.CTkButton(self.sheet_visual_bar,text="Review recovered text",command=self._load_recovered_visual_text,width=132)
        self.recovered_text_button.pack(side="left",padx=4)
        self.sheet_candidate_menu=ctk.CTkOptionMenu(self.sheet_visual_bar,values=["No candidate"],width=180,state="disabled")
        self.sheet_candidate_menu.pack(side="left",padx=4)
        self.sheet_candidate_open=ctk.CTkButton(self.sheet_visual_bar,text="Inspect original",command=self._open_visual_caption,width=120,state="disabled")
        self.sheet_candidate_open.pack(side="left",padx=4)
        self._sheet_navigation=None
        self._sheet_navigation_busy=False
        self.visual_region_button=ctk.CTkButton(buttons,text="Read visible text",command=self._review_visual_region)
        self.raster_chain_button=ctk.CTkButton(buttons,text="Check written dimension chain",command=self._raster_chain)
        self.raster_visual_button=ctk.CTkButton(buttons,text="Review visible text",command=self._raster_visual)
        self.original_image=ctk.CTkLabel(self.tab_original,text="")
        self.original_image.pack(fill="both",expand=True)
        self._source_version=None
        self._preview_page=max(1,page_no or 1)
        self._preview_total=None
        self._preview_busy=False
        self._preview_ready=False
        self._preview_generation=0
        self._preview_identity=None
        self._preview_after_id=None
        self._preview_cancel_event=None
        self.bind("<Destroy>", self._cancel_preview, add="+")

        self._load_data()
        self.after(80,self._focus_inspector)

    def _focus_inspector(self):
        if self.winfo_exists():
            self.lift()
            self.focus_force()

    def _make_textbox(self, parent):
        txt = ctk.CTkTextbox(
            parent,
            font=Theme.FONT_MONO,
            text_color=Theme.TEXT_MAIN,
            fg_color=Theme.BG_DARKER,
            border_width=1,
            border_color=Theme.BG_DARK,
            wrap="word",
        )
        txt.pack(fill="both", expand=True, padx=5, pady=5)
        return txt

    def _load_data(self):
        try:
            version=resolve_inspector_version(self.db,file_version_id=self.file_version_id,file_id=self.file_id,file_path=self.file_path)
            self._source_version=version
            self.file_version_id=version["file_version_id"]
            self.file_path=version["source_path"]
            ext=str(version.get("file_ext") or "").lower()
            native=ext in ('.dwg','.rvt','.rfa')
            if ext in ('.rvt','.rfa'):
                if not self.rvt_lookup_bar.winfo_manager():
                    self.rvt_lookup_bar.pack(fill="x", before=self.txt_raw, padx=5, pady=4)
            else:
                self.rvt_lookup_bar.pack_forget()
            if ext==".dwg":
                if not self.dwg_lookup_bar.winfo_manager():self.dwg_lookup_bar.pack(fill="x",before=self.txt_raw,padx=5,pady=4)
            else:self.dwg_lookup_bar.pack_forget()
            import json
            row=self.db.execute('SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1',(self.file_version_id,)).fetchone()
            dgn_meta=json.loads(row[0] or '{}') if row and ext=='.dgn' else None
            if dgn_meta is not None:
                native_payload=dgn_meta.get('native_ezdgn', {})
                payload=build_file_inspector_payload(self.db,file_version_id=self.file_version_id,page_no=self.page_no)
                try:
                    archive=verified_inspector_archive(self.db, version)
                    matched=version.get('sha256') == native_payload.get('source_sha256')
                except Exception as exc:
                    archive=None; matched=False; hold_reason=str(exc)
                if archive is not None:
                    self.file_path=str(archive)
                suffix=("\nDGN native reader — REVIEW ONLY; no certified quantities or fact promotion.\n" + json.dumps({k:native_payload.get(k) for k in ('reader','reader_version','status','format','entity_count','units','source_sha256')}, ensure_ascii=False, indent=2)) if matched else "\nDGN evidence HOLD: " + (hold_reason if 'hold_reason' in locals() else 'source hash does not match persisted evidence.')
                payload['consolidated_review'] += suffix
                payload['raw_deterministic_extraction'] += ("\nNative ezdgn diagnostics (version-bound; no FTS):\n" + json.dumps(native_payload, ensure_ascii=False, indent=2)) if matched else suffix
                self._render_original(0)
                self.lbl_title.configure(text=payload.get('title', f"File Inspector — {os.path.basename(self.file_path)}"))
                self._set_text(self.txt_review, payload.get('consolidated_review', ''))
                self._set_text(self.txt_meta, payload.get('full_metadata', ''))
                self._set_text(self.txt_raw, payload.get('raw_deterministic_extraction', ''))
                self._set_text(self.txt_ai, "No AI output available.")
                self._set_text(self.txt_cad, "DGN evidence is review-only; ODA conversion and quantities are not used." if matched else "DGN evidence HOLD; source mismatch.")
                return
            schedule=bool(row and json.loads(row[0] or '{}').get('schedule_format'))
            if schedule:
                payload=schedule_inspector(self.db,self.file_version_id)
            elif native:
                payload=build_native_reader_payload(self.db,self.file_version_id)
            else:
                payload=build_file_inspector_payload(self.db,file_version_id=self.file_version_id,page_no=self.page_no)
            self._render_original(0)
            self.lbl_title.configure(text=f"File Inspector — {payload.get('title', 'Unknown file')}")
            self._set_text(self.txt_review, payload.get("consolidated_review", "No consolidated review available."))
            self._set_text(self.txt_meta, payload.get("full_metadata", "No metadata available."))
            self._set_text(self.txt_raw, payload.get("raw_deterministic_extraction", "No deterministic extraction available."))
            self._set_text(self.txt_ai, payload.get("ai_output_only", "No AI output available."))
            if schedule:
                self._set_text(self.txt_cad,"Microsoft Project schedule evidence is review-only, not CAD/BIM.")
                return
            if native:
                self._set_text(self.txt_cad,"Native derivative is review-only; no certified CAD/BIM quantities.")
                return
            cad_view = build_cad_evidence_view(
                self.db,
                file_id=self.file_id,
                file_path=self.file_path,
                project_id=version["registry_project_id"],
                file_version_id=self.file_version_id,
            )
            self._set_text(self.txt_cad, render_cad_evidence_text(cad_view))
        except Exception as e:
            logger.error(f"Error loading file inspector details: {e}", exc_info=True)
            msg = f"File Inspector failed to load details:\n{e}"
            for widget in (self.txt_review, self.txt_meta, self.txt_raw, self.txt_ai, self.txt_cad):
                self._set_text(widget, msg)

    def _lookup_dwg_native_source(self):
        import json
        from src.application.services.file_inspector_presentation import build_dwg_native_source_payload
        try:
            payload=build_dwg_native_source_payload(self.db,self.file_version_id,self.dwg_handle_entry.get().strip())
            self._set_text(self.txt_raw,json.dumps(payload,ensure_ascii=False,indent=2))
        except (ValueError,OSError) as exc:
            self._set_text(self.txt_raw,"Original DWG source review HOLD: "+str(exc))

    def _lookup_rvt_parameters(self):
        import json
        from src.application.services.file_inspector_presentation import build_rvt_element_parameter_payload
        try:
            payload = build_rvt_element_parameter_payload(
                self.db, self.file_version_id, self.rvt_element_entry.get().strip())
            self._set_text(self.txt_raw, json.dumps(payload, ensure_ascii=False, indent=2))
        except (ValueError, OSError) as exc:
            self._set_text(self.txt_raw, "Saved parameter review HOLD: " + str(exc))

    def _cancel_preview(self,event=None):
        if event is not None and event.widget is not self:return
        self._preview_generation+=1
        event=getattr(self,"_preview_cancel_event",None)
        if event is not None:event.set()
        callback=self._preview_after_id
        self._preview_after_id=None
        if callback:
            try:self.after_cancel(callback)
            except Exception:pass

    def _preview_controls(self):
        busy=self._preview_busy
        ready=self._preview_ready
        total=self._preview_total
        self.previous_page_button.configure(state="normal" if not busy and total is not None and self._preview_page>1 else "disabled")
        self.next_page_button.configure(state="normal" if not busy and total is not None and self._preview_page<total else "disabled")
        self.retry_preview_button.configure(state="disabled" if busy or ready else "normal")
        # A stale image must never remain actionable while a different page
        # is being read or when the original cannot be verified.
        for name in ("measure_pdf_button","written_pdf_button","source_region_button",
                     "sheet_caption_button","view_review_button","table_review_button",
                     "sheet_visual_button","recovered_text_button","visual_region_button",
                     "raster_chain_button","raster_visual_button"):
            widget=getattr(self,name,None)
            if widget is not None:widget.configure(state="normal" if ready and not busy and not (name=="sheet_visual_button" and self._sheet_navigation_busy) else "disabled")

    def _render_original(self,delta):
        """Submit exactly one immutable-source preview; never wait on the UI thread."""
        from queue import SimpleQueue,Empty
        from threading import Thread,Event
        from src.application.services.raster_dimension_review import EXTENSIONS,read_raster_frame
        if not self._source_version:return
        identity=(id(self.db),self._source_version["file_version_id"],self._source_version["sha256"])
        if identity!=self._preview_identity:
            # Reject late results from a prior source. The old worker may finish
            # its read-only operation, but cannot access widgets or publish it.
            self._cancel_preview()
            self._preview_identity=identity
            self._preview_total=None
            self._preview_busy=False
            self._preview_ready=False
            self._preview_page=max(1,self.page_no or 1)
        if self._preview_busy:return
        target=self._preview_page+delta
        if target<1 or (self._preview_total is not None and target>self._preview_total):
            self._preview_controls();return
        ext=str(self._source_version.get("file_ext") or "").lower()
        if delta and ext not in EXTENSIONS and ext!=".pdf":return
        self._preview_generation+=1
        generation=self._preview_generation
        self._preview_busy=True;self._preview_ready=False
        cancel=Event();self._preview_cancel_event=cancel
        self._preview_controls()
        self.original_image.configure(image=None,text="")
        self._source_image=None
        self._sheet_navigation=None
        self.sheet_candidate_open.configure(state="disabled")
        self.sheet_candidate_menu.configure(state="disabled",values=["No candidate"])
        self.sheet_candidate_menu.set("No candidate")
        self.original_status.configure(text=f"Reading exact original page/frame {target}; background intake may be using the protected reader. You can continue using the application.")
        snapshot=dict(self._source_version);db=self.db
        backend=self._pdf_preview_backend
        result=SimpleQueue()

        def run():
            try:
                if ext in EXTENSIONS:
                    img,_,_,total=read_raster_frame(db,snapshot["file_version_id"],target,cancel=cancel)
                    img.thumbnail((820,500));result.put(("raster",img,total,None))
                elif ext==".pdf":
                    img,total=render_archived_pdf_page(db,snapshot,target,backend=backend,cancel=cancel)
                    result.put(("pdf",img,total,None))
                else:
                    archive=verified_inspector_archive(db,snapshot)
                    result.put(("archive",None,None,str(archive)))
            except Exception as exc:
                result.put(("error",None,None,str(exc)))
            finally:
                # Only this worker's thread-local connection; no UI connection
                # or active project's database is closed by this read-only job.
                close=getattr(db,"close_connection",None)
                if callable(close):close()

        def poll():
            self._preview_after_id=None
            try:
                if not self.winfo_exists():return
            except Exception:return
            if generation!=self._preview_generation or identity!=self._preview_identity:return
            try:kind,img,total,detail=result.get_nowait()
            except Empty:
                self._preview_after_id=self.after(100,poll);return
            self._preview_busy=False
            self._apply_original_preview(kind,img,total,detail,target,snapshot,backend)
            self._preview_controls()

        Thread(target=run,daemon=True,name="serapeum-original-preview").start()
        self._preview_after_id=self.after(100,poll)

    def _apply_original_preview(self,kind,img,total,detail,target,snapshot,backend):
        filename=os.path.basename(snapshot["source_path"])
        if kind=="error":
            self.original_status.configure(text="Original source unavailable: "+detail)
            return
        if kind=="archive":
            self.original_status.configure(text=f"Verified original: {filename}\nSHA-256: {snapshot['sha256']}\nArchive: {detail}\nUse raw extraction for source-specific logical locations; native rendering not supported here.")
            self._preview_ready=True
            return
        if type(total) is not int or target<1 or target>total:
            self.original_status.configure(text="Original page/frame count does not match the requested location; review held.")
            return
        self._preview_page=target;self._preview_total=total;self._preview_ready=True
        self._source_image=ctk.CTkImage(light_image=img,dark_image=img,size=img.size)
        self.original_image.configure(image=self._source_image,text="")
        if kind=="raster":
            if not self.raster_chain_button.winfo_manager():self.raster_chain_button.pack(side="left",padx=4)
            if not self.raster_visual_button.winfo_manager():self.raster_visual_button.pack(side="left",padx=4)
            self.original_status.configure(text=f"Verified archived image — {filename} — Frame {target}/{total}\nOriginal source pixels; drawing scale not inferred.")
            return
        if not self.measure_pdf_button.winfo_manager():self.measure_pdf_button.pack(side="left",padx=4)
        if not self.written_pdf_button.winfo_manager():self.written_pdf_button.pack(side="left",padx=4)
        if backend=="pdfium":
            if not self.source_region_button.winfo_manager():self.source_region_button.pack(side="left",padx=4)
            for widget in (self.sheet_caption_button,self.view_review_button,self.table_review_button,self.sheet_visual_bar):
                if not widget.winfo_manager():widget.pack(pady=4,before=self.original_image)
        if not self.visual_region_button.winfo_manager():self.visual_region_button.pack(side="left",padx=4)
        self.original_status.configure(text=f"Verified archived PDF — {filename} — Page {target}/{total}\nVersion {snapshot['file_version_id'][:12]}")

    def _raster_visual(self):
        from src.ui.panels.raster_dimension_panel import RasterDimensionPanel
        try:RasterDimensionPanel(self,self.db,self._source_version,self._preview_page,self.quantity_controller,visual_text=True)
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:self.original_status.configure(text=str(exc))

    def _raster_chain(self):
        from src.ui.panels.raster_dimension_panel import RasterDimensionPanel
        try:RasterDimensionPanel(self,self.db,self._source_version,self._preview_page,self.quantity_controller)
        except (ValueError,OSError,RuntimeError,KeyError) as exc:self.original_status.configure(text=str(exc))

    def _review_visual_region(self):
        from src.application.services.pdf_visual_region_review import preview_frame
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        try:
            row,frame,image=preview_frame(self.db,self.file_version_id,self._preview_page)
            PdfMeasurementPanel(self,self.db,row,self._preview_page,image,{},source_region_frame=frame,source_visual=True)
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            self.original_status.configure(text="Visual text review unavailable: "+str(exc))

    def _find_visual_captions(self):
        from queue import SimpleQueue,Empty
        from threading import Thread
        from time import monotonic
        from src.application.services.drawing_note_review import _current
        from src.infra.services.document_reader_process import execute_document_review
        from src.engine.extractors.local_ocr import validate_languages
        if self._sheet_navigation_busy:return
        vid,page=self.file_version_id,self._preview_page
        try:
            language=validate_languages(self.sheet_visual_language.get().strip())
            row,_,archive=_current(self.db,vid,{".pdf"})
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
            self.original_status.configure(text="Visual caption review held: "+str(exc));return
        items=SimpleQueue();self._sheet_navigation_busy=True;deadline=monotonic()+55
        self.sheet_visual_button.configure(state="disabled")
        self.sheet_candidate_open.configure(state="disabled");self._sheet_navigation=None
        self.original_status.configure(text=f"Finding possible captions on page {page}; native text is unchanged.")
        def run():
            try:
                result,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_sheet_ocr","page":page,"language":language},timeout=45)
                items.put((result,None))
            except Exception as exc:items.put((None,str(exc)))
        def poll():
            if not self.winfo_exists():return
            try:visual,error=items.get_nowait()
            except Empty:
                if monotonic()>deadline:
                    self._sheet_navigation_busy=False;self.sheet_visual_button.configure(state="normal")
                    self.original_status.configure(text="Visual caption review timed out; native and saved evidence retained.")
                else:self.after(150,poll)
                return
            self._sheet_navigation_busy=False;self.sheet_visual_button.configure(state="normal")
            if self.file_version_id!=vid or self._preview_page!=page:return
            if error:self.original_status.configure(text="Visual caption review held: "+error);return
            try:
                from src.application.services.drawing_sheet_review import review_sheet_navigation
                report=review_sheet_navigation(self.db,vid,page,language,_worker_receipt=visual)
                self._show_sheet_navigation(report)
            except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
                self.original_status.configure(text="Visual caption review held: "+str(exc))
        Thread(target=run,daemon=True).start();self.after(150,poll)

    def _load_recovered_visual_text(self):
        # Read persisted immutable candidates without repeating full-page OCR.
        from src.application.services.source_recovery_review import current_page_review
        try:
            report=current_page_review(self.db,self.file_version_id,self._preview_page)
            self._sheet_navigation=report
            candidates=report["ocr_candidates"]
            options=[f"{i+1}. {a['literal'][:48]} | {a['review_state']}" for i,a in enumerate(candidates)] or ["No candidate"]
            self.sheet_candidate_menu.configure(values=options,state="normal" if candidates else "disabled")
            self.sheet_candidate_menu.set(options[0])
            self.sheet_candidate_open.configure(state="normal" if candidates else "disabled")
            self.original_status.configure(text=f"{len(candidates)} saved unverified source readings. Select one to open its original crop.")
            self._set_text(self.txt_review,"Recovered raw source candidates (not facts):\n"+"\n".join(f"{i+1}. {a['literal']} | {a['bbox_user_points']} | {a['review_state']}" for i,a in enumerate(candidates)))
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
            self.original_status.configure(text=str(exc))

    def _show_sheet_navigation(self,report):
        self._sheet_navigation=report
        native=(report.get("native") or {}).get("candidate_labels",[])
        candidates=report["ocr_candidates"];saved=report["saved_visual_observations"]
        options=[f"{i+1}. {a['literal'][:65]}" for i,a in enumerate(candidates)] or ["No candidate"]
        self.sheet_candidate_menu.configure(values=options,state="normal" if candidates else "disabled")
        self.sheet_candidate_menu.set(options[0])
        self.sheet_candidate_open.configure(state="normal" if candidates else "disabled")
        message=f"Page {report['page']} | {len(native)} native | {len(candidates)} unverified OCR | {len(saved)} saved visual observations."
        if report["ocr_hold"]:message+=" OCR held: "+report["ocr_hold"]
        self.original_status.configure(text=message+" Choose a candidate and inspect its original crop.")
        lines=[message,report["limitations"],"Native captions:"]
        lines.extend(f"{a['literal']} | {a['bbox_user_points']}" for a in native)
        lines.append("Unverified OCR navigation:")
        lines.extend(f"{i+1}. {a['literal']} | {a['native_relation']} | {a['bbox_user_points']}" for i,a in enumerate(candidates))
        lines.append("Saved engineer-entered visual observations:")
        lines.extend(f"{a['literal']} | {a['bbox_user_points']} | {a['fact_id']}" for a in saved)
        lines.extend("Held visual observation: "+a["fact_id"]+" | "+a["reason"] for a in report["held_visual_observations"])
        self._set_text(self.txt_review,"\n".join(lines))

    def _open_visual_caption(self):
        from src.application.services.drawing_sheet_review import candidate_region
        from src.application.services.pdf_visual_region_review import preview_frame
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        try:
            report=self._sheet_navigation
            if not report or report["file_version_id"]!=self.file_version_id or report["page"]!=self._preview_page:
                raise ValueError("Select a current page candidate.")
            index=int(self.sheet_candidate_menu.get().split(".",1)[0])-1
            link=None
            if report.get("recovery_receipt_id"):
                from src.application.services.source_recovery_review import select_candidate
                link=select_candidate(self.db,self.file_version_id,report["recovery_receipt_id"],report["ocr_candidates"][index]["raw_line_index"])
                rectangle=link["region_user_points"]
            else:rectangle=candidate_region(report,index)
            row,frame,image=preview_frame(self.db,self.file_version_id,self._preview_page)
            panel=PdfMeasurementPanel(self,self.db,row,self._preview_page,image,{},source_region_frame=frame,source_visual=True,source_recovery_link=link)
            panel.visual_language.delete(0,"end");panel.visual_language.insert(0,report["ocr_language"])
            crop=frame["crop_pdf_space"]
            panel._pick_source_region((rectangle[0]-crop[0],crop[3]-rectangle[3]))
            panel._pick_source_region((rectangle[2]-crop[0],crop[3]-rectangle[1]))
        except (ValueError,OSError,RuntimeError,KeyError,TypeError,ImportError) as exc:
            self.original_status.configure(text="Original crop review held: "+str(exc))

    def _review_sheet_captions(self):
        from src.application.tools.drawing_inspection_tool import inspect_sheet_captions
        from src.application.services.drawing_sheet_review import save_review
        try:
            receipt=inspect_sheet_captions(self.db,self.file_version_id,self._preview_page)["findings"][0]
            labels=receipt["candidate_labels"]
            message=f"Page {receipt['page']} — {len(labels)} native caption candidates.\n"+receipt["limitations"]
            if labels:
                fid=save_review(self.db,receipt)
                message+="\nSaved review: "+fid+"\n\n"+"\n".join(f"{a['kind']}: {a['literal']} | source points {a['bbox_user_points']}" for a in labels)
            else:
                message+="\nNo native captions found; absence is not established. Use Read visible text."
            self._set_text(self.txt_review,message)
            self.tabview.set("Consolidated Review")
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            self.original_status.configure(text="Sheet caption review unavailable: "+str(exc))

    def _open_table_review(self):
        from src.application.services.pdf_visual_region_review import preview_frame
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        try:
            row,frame,image=preview_frame(self.db,self.file_version_id,self._preview_page)
            PdfMeasurementPanel(self,self.db,row,self._preview_page,image,{},source_region_frame=frame,
                source_table_review=True,quantity_controller=getattr(self,"quantity_controller",None))
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            self.original_status.configure(text="Table review unavailable: "+str(exc))

    def _open_view_review(self):
        from src.application.services.pdf_visual_region_review import preview_frame
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        try:
            row,frame,image=preview_frame(self.db,self.file_version_id,self._preview_page)
            PdfMeasurementPanel(self,self.db,row,self._preview_page,image,{},source_region_frame=frame,
                source_view_review=True,quantity_controller=getattr(self,"quantity_controller",None))
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            self.original_status.configure(text="Drawing view review unavailable: "+str(exc))

    def _review_drawing_region(self):
        from src.application.services.pdf_drawing_source_review import source_frame
        from src.application.services.pdfium_measurement_evidence import render_review_image
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        try:
            row,vector,_=source_frame(self.db,self.file_version_id,self._preview_page)
            crop=vector["page_frame"]["box"];rotation=vector["page_frame"]["rotation"]
            frame={"page_box":[0,0,crop[2]-crop[0],crop[3]-crop[1]],"rotation_degrees":rotation,"crop_pdf_space":crop}
            archive=verified_inspector_archive(self.db,row);image=render_review_image(archive,self._preview_page)
            PdfMeasurementPanel(self,self.db,row,self._preview_page,image,{},source_region_frame=frame,quantity_controller=getattr(self,"quantity_controller",None))
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            self.original_status.configure(text="Drawing evidence unavailable: "+str(exc))

    def _read_pdf_size(self):
        from src.infra.services.document_reader_process import execute_document_review
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        try:
            version=self._source_version
            project=getattr(self.db,"project_id",None)
            if not project or version["registry_project_id"]!=project:
                raise ValueError("Written sizes require the active project archive.")
            archive=verified_inspector_archive(self.db,version)
            if getattr(self,"_pdf_preview_backend","pymupdf")=="pdfium":
                from src.application.services.pdfium_measurement_evidence import render_review_image
                written,_,_=execute_document_review(archive,version["sha256"],{"kind":"pdf_written","page":self._preview_page,"backend":"pdfium"})
                from src.application.services.pdfium_dimension_relationships import attach_dimension_relationships
                written=attach_dimension_relationships(self.db,self.file_version_id,self._preview_page,written)
                image=render_review_image(archive,self._preview_page)
                PdfMeasurementPanel(self,self.db,version,self._preview_page,image,{},written_source=written,quantity_controller=getattr(self,"quantity_controller",None))
                return
            written,_,_=execute_document_review(archive,version["sha256"],{"kind":"pdf_written","page":self._preview_page,"backend":"pymupdf"})
            image,_,frame=render_archived_pdf_page(self.db,version,self._preview_page,
                                                   backend="pymupdf",zoom=3,with_frame=True)
            if written["page_frame"]!=frame:
                raise ValueError("Written text does not match this archive preview.")
            PdfMeasurementPanel(self,self.db,version,self._preview_page,image,{},written_source=written)
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            self.original_status.configure(text=f"Written size unavailable: {exc}")

    def _measure_pdf(self):
        import json
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        from src.engine.extractors.pdf_stroke_region import can_recover_region
        try:
            row=self.db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                                (self.file_version_id,self._preview_page)).fetchone()
            if not row:
                raise ValueError("No extracted geometry for this archived page.")
            metadata=json.loads(row[0])
            if metadata.get("pdfium_raw_vector_manifest") is not None:
                from src.application.services.pdfium_measurement_evidence import build_review_metadata, render_review_image
                metadata=build_review_metadata(self.db,self.file_version_id,self._preview_page)
                archive=verified_inspector_archive(self.db,self._source_version)
                image=render_review_image(archive,self._preview_page)
                PdfMeasurementPanel(self,self.db,self._source_version,self._preview_page,image,metadata,
                                    quantity_controller=getattr(self,"quantity_controller",None))
                return
            regional=can_recover_region(metadata)
            if not regional and not metadata.get("pdf_written_anchor_evidence",{}).get("labels"):
                raise ValueError("No native written dimensions on this page. Scans and bare numbers are not measured.")
            # Match the measurement image to the coordinate frame used by extraction.
            if regional:
                if self._source_version["registry_project_id"]!=getattr(self.db,"project_id",None):
                    raise ValueError("Regional measurement requires the active project archive.")
                archive=verified_inspector_archive(self.db,self._source_version)
                image,_,frame=render_archived_pdf_page(self.db,self._source_version,self._preview_page,
                                                      backend="pymupdf",zoom=3,with_frame=True)
                PdfMeasurementPanel(self,self.db,self._source_version,self._preview_page,image,metadata,
                                    region_source=(str(archive),frame))
            else:
                image,_=render_archived_pdf_page(self.db,self._source_version,self._preview_page,backend="pymupdf",zoom=3)
                PdfMeasurementPanel(self,self.db,self._source_version,self._preview_page,image,metadata)
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            evidence=getattr(exc,"evidence",{})
            if evidence.get("source_restriction_page"):
                self.original_status.configure(text=f"Measurement not permitted: {evidence['source_restriction_literal']} — source page {evidence['source_restriction_page']}. Use written sizes.")
            else:
                self.original_status.configure(text=f"Measurement unavailable: {exc}")

    @staticmethod
    def _set_text(widget, value: str) -> None:
        widget.delete("0.0", "end")
        widget.insert("0.0", value or "")
