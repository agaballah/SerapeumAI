"""Interactive, review-only straight-line measurement from the archived page."""
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageTk
from math import ceil
from threading import Thread
from queue import SimpleQueue,Empty
from time import monotonic

from src.application.services.file_inspector_presentation import measure_archived_pdf_line, verified_inspector_archive
from src.engine.extractors.pdf_stroke_region import measure_region
from src.engine.extractors.pdf_written_observation import select_written_text
from src.application.services.pdf_preview_selection import PageSelection, Hold


class PdfMeasurementPanel(ctk.CTkToplevel):
    def __init__(self, owner, database, version, page_no, image, metadata, *, region_source=None,written_source=None,quantity_controller=None,source_region_frame=None,source_visual=False,source_view_review=False,source_table_review=False,source_recovery_link=None):
        native_fit=tuple(ceil(n/3) for n in image.size)
        area_controls=bool(quantity_controller and (metadata.get("native_vector_evidence",{}).get("source_manifest_sha256") or (written_source or {}).get("source_dimension_relationships",{}).get("status")=="SOURCE_RELATIONSHIPS_CAPTURED"))
        available_height=max(160,owner.winfo_screenheight()-(325 if source_visual or source_view_review or source_table_review else 245 if area_controls else 205))
        available_width=max(260,owner.winfo_screenwidth()-100)
        fit_ratio=min(1,available_width/native_fit[0],available_height/native_fit[1])
        self.fit_size=tuple(max(1,round(n*fit_ratio)) for n in native_fit)
        self.source_recovery_link=source_recovery_link
        self.source_visual=source_visual
        self.source_view_review=source_view_review
        self.source_table_review=source_table_review
        self.table_controller=quantity_controller if source_table_review else None
        self.view_controller=quantity_controller if source_view_review else None
        self.source_region_frame=source_region_frame
        self.source_region_receipt=None
        self.region_source=region_source
        self.written_source=written_source
        self.quantity_controller=quantity_controller if area_controls else None
        self.paired_quantity_controller=quantity_controller if source_region_frame and not source_visual and not source_view_review and not source_table_review else None
        self.area_first=None
        self.measurement_result=None
        self.source=version
        self.region_job=None
        self._region_thread=None
        self.region_result=None
        self.image_size=self.fit_size
        frame = source_region_frame or (written_source["page_frame"] if written_source else region_source[1] if region_source else None)
        selector = PageSelection(metadata,self.fit_size,preview_frame=frame)
        super().__init__(owner)
        self.selector=selector
        self.database=database
        self.version_id=version["file_version_id"]
        self.page_no=page_no
        self.title("Read selected ruled table" if source_table_review else "Review complete drawing view" if source_view_review else "Read visible PDF text" if source_visual else "Review drawing evidence" if source_region_frame else "Read written size" if written_source else "Measure archived PDF")
        self.transient(owner)
        self.resizable(False,False)
        self.bind("<Destroy>",self._shutdown_when_destroyed,add="+")
        ctk.CTkLabel(self,text=f"Page {page_no} · exact revision {self.version_id[:12]} · review only").pack(pady=(8,4))
        self.status=ctk.CTkLabel(self,text="",wraplength=min(520,self.fit_size[0]+18) if written_source else 520)
        self.status.pack(pady=(0,8))
        toolbar=ctk.CTkFrame(self)
        toolbar.pack(pady=8,padx=10,fill="x")
        for name,action in (("Fit page",lambda:self._set_zoom(0)),("Zoom out",lambda:self._set_zoom(self.zoom-1)),
                            ("Zoom in",lambda:self._set_zoom(self.zoom+1)),("Start over",self.reset)):
            ctk.CTkButton(toolbar,text=name,width=72,command=action).pack(side="left",padx=3)
        self.zoom_status=ctk.CTkLabel(toolbar,text="",width=42)
        self.zoom_status.pack(side="left")
        if self.quantity_controller:
            area_bar=ctk.CTkFrame(self)
            area_bar.pack(padx=10,pady=(0,3),fill="x")
            self.area_length_button=ctk.CTkButton(area_bar,text="Keep as length",width=115,command=self._keep_length,state="disabled")
            self.area_length_button.pack(side="left",padx=4)
            self.area_calculate_button=ctk.CTkButton(area_bar,text="Area using width",width=130,command=self._calculate_area,state="disabled")
            self.area_calculate_button.pack(side="left",padx=4)
            if self.written_source:
                self.area_scenario_button=ctk.CTkButton(area_bar,text="Ask in chat",width=115,command=lambda:self._calculate_area(scenario=True),state="disabled")
                self.area_scenario_button.pack(side="left",padx=4)
            ctk.CTkButton(area_bar,text="Clear area",width=80,command=self._clear_area).pack(side="left",padx=4)
            self.edge_button=ctk.CTkButton(area_bar,text="Find parallel edges",width=145,command=self._find_edges,state="disabled")
            self.edge_button.pack(side="left",padx=4)
        if self.source_region_frame:
            self.source_region_save=ctk.CTkButton(toolbar,text="Save observation",width=130,command=self._save_source_region,state="disabled")
            self.source_region_save.pack(side="left",padx=4)
            if self.source_view_review:
                self.view_check_button=ctk.CTkButton(toolbar,text="Check candidate chains",width=150,command=self._check_view_chains,state="disabled")
                self.view_check_button.pack(side="left",padx=4)
                self.view_scenario_button=ctk.CTkButton(toolbar,text="Ask in chat",width=115,command=lambda:self._check_view_chains(scenario=True),state="disabled")
                self.view_scenario_button.pack(side="left",padx=4)
                self.schedule_button=ctk.CTkButton(toolbar,text="Check schedule",width=120,command=self._start_schedule,state="disabled")
                self.schedule_button.pack(side="left",padx=4)
                self.schedule_scenario_button=ctk.CTkButton(toolbar,text="Schedule in chat",width=130,command=lambda:self._start_schedule(scenario=True),state="disabled")
                self.schedule_scenario_button.pack(side="left",padx=4)
            elif not self.source_visual and not self.source_table_review:
                self.source_note_pair=ctk.CTkButton(toolbar,text="Compare CAD note",width=126,command=self._compare_cad_note,state="disabled")
                self.source_note_pair.pack(side="left",padx=4)
                if self.paired_quantity_controller:
                    self.paired_area_button=ctk.CTkButton(toolbar,text="Area from written sizes",width=142,command=self._calculate_paired_area,state="disabled")
                    self.paired_area_button.pack(side="left",padx=4)
        if self.source_table_review:
            from src.engine.extractors.local_ocr import requested_languages
            table_bar=ctk.CTkFrame(self);table_bar.pack(padx=10,pady=(0,4),fill="x")
            ctk.CTkLabel(table_bar,text="OCR language if needed:").pack(side="left",padx=4)
            self.table_language=ctk.CTkEntry(table_bar,width=100)
            self.table_language.insert(0,requested_languages());self.table_language.pack(side="left",padx=4)
            self.table_register_text=ctk.CTkTextbox(self,height=140,wrap="word",state="disabled")
            self.table_register_text.pack(padx=10,pady=(0,4),fill="x")
        if self.source_view_review:
            self.view_register_text=ctk.CTkTextbox(self,height=90,wrap="word")
            self.view_register_text.pack(padx=10,pady=(0,4),fill="x")
        if self.source_visual:
            visual_bar=ctk.CTkFrame(self);visual_bar.pack(padx=10,pady=(0,4),fill="x")
            self.visual_rotation=ctk.CTkOptionMenu(visual_bar,values=["0","90","180","270"],width=80)
            self.visual_rotation.pack(side="left",padx=4)
            self.visual_layout=ctk.CTkOptionMenu(visual_bar,values=["Line","Block"],width=85)
            self.visual_layout.pack(side="left",padx=4)
            from src.engine.extractors.local_ocr import requested_languages
            self.visual_language=ctk.CTkEntry(visual_bar,width=100)
            self.visual_language.insert(0,requested_languages());self.visual_language.pack(side="left",padx=4)
            self.visual_literal=ctk.CTkTextbox(self,height=56,wrap="word")
            self.visual_literal.pack(padx=10,pady=(0,4),fill="x")
        viewport=tk.Frame(self)
        viewport.pack(padx=10)
        w,h=self.fit_size
        self.canvas=tk.Canvas(viewport,width=w,height=h,highlightthickness=0,borderwidth=0,cursor="crosshair")
        self.canvas.grid(row=0,column=0)
        ybar=tk.Scrollbar(viewport,orient="vertical",command=self.canvas.yview)
        xbar=tk.Scrollbar(viewport,orient="horizontal",command=self.canvas.xview)
        ybar.grid(row=0,column=1,sticky="ns")
        xbar.grid(row=1,column=0,sticky="we")
        self.canvas.configure(xscrollcommand=xbar.set,yscrollcommand=ybar.set)
        self.full_image=image
        self.image_item=self.canvas.create_image(0,0,anchor="nw")
        self.canvas.bind("<Button-1>",self._pick)
        self.canvas.bind("<ButtonPress-2>",lambda ev:self.canvas.scan_mark(ev.x,ev.y))
        self.canvas.bind("<B2-Motion>",lambda ev:self.canvas.scan_dragto(ev.x,ev.y,gain=1))
        self.canvas.bind("<MouseWheel>",lambda ev:self.canvas.yview_scroll(-1 if ev.delta>0 else 1,"units"))
        self.zoom=0
        self.marks=[]
        self._set_zoom(0)
        self.reset()
        self.update_idletasks()
        w,h=self.winfo_reqwidth(),self.winfo_reqheight()
        x=max(8,min(owner.winfo_rootx()+(owner.winfo_width()-w)//2,self.winfo_screenwidth()-w-12))
        y=max(8,min(owner.winfo_rooty()+(owner.winfo_height()-h)//2,self.winfo_screenheight()-h-68))
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.after(60,self.lift)

    def _set_zoom(self, index):
        levels=(1,1.5,2,3)
        index=max(0,min(len(levels)-1,index))
        w,h=self.fit_size
        center=self.selector.page((self.canvas.canvasx(w/2),self.canvas.canvasy(h/2)))
        image_size=self.fit_size if index==0 else tuple(min(cap,round(n*levels[index]))
                        for n,cap in zip(self.fit_size,self.full_image.size))
        image=self.full_image.resize(image_size,Image.Resampling.LANCZOS)
        self.preview=ImageTk.PhotoImage(image,master=self.canvas)
        self.canvas.itemconfigure(self.image_item,image=self.preview)
        self.canvas.configure(scrollregion=(0,0,*image_size))
        self.selector.resize(image_size)
        self.image_size=image_size
        x,y=self.selector.centered_scroll(center,self.fit_size,image_size)
        self.canvas.xview_moveto(x)
        self.canvas.yview_moveto(y)
        self.zoom=index
        self.zoom_status.configure(text=f"{levels[index]*100:.0f}%")
        self._redraw_marks()

    def reset(self):
        if self.region_job:
            return
        self.region_result=None
        self.measurement_result=None
        self._sync_area_buttons()
        if self.region_source:
            self.selector=PageSelection({},self.image_size,preview_frame=self.region_source[1])
        self.marks.clear()
        self.canvas.delete("selection")
        self.view=None
        self.bounds=None
        self.corner=None
        self.label=None
        self.anchor=None
        self.done=False
        self.written_point=None
        self.written_result=None
        if self.source_region_frame:
            self.source_region_receipt=None
            self.source_region_save.configure(state="disabled")
            if self.source_view_review:
                self.view_check_button.configure(state="disabled")
                if getattr(self,"view_scenario_button",None):self.view_scenario_button.configure(state="disabled")
                self.schedule_button.configure(state="disabled")
                if getattr(self,"schedule_scenario_button",None):self.schedule_scenario_button.configure(state="disabled")
                self.schedule_selection=None
                self.view_register_text.delete("1.0","end")
            elif not self.source_visual and not getattr(self,"source_table_review",False):
                self.source_note_pair.configure(state="disabled")
                if getattr(self,"paired_area_button",None):self.paired_area_button.configure(state="disabled")
            if getattr(self,"source_table_review",False):
                self._table_display("")
                self._prompt("Select two corners around the complete ruled table, including outer rules and a small margin. No quantities or headers inferred.")
            elif self.source_visual:
                self.visual_literal.delete("1.0","end")
                self._prompt("Mark two corners around a visible text region. Choose reading rotation and language; verify OCR or enter visible text.")
            elif self.source_view_review:self._prompt("Select two corners encompassing the complete drawing view and its written dimensions. No scale used.")
            else:self._prompt("Select two corners around a small label or possible paired edges. No drawing scale is used.")
        elif self.written_source:
            if self.quantity_controller and self.area_first:
                self.bounds=tuple(self.area_first["view_bbox"]);self._rectangle(self.bounds,"#1182b5")
            self._prompt("Mark one detail using two corners, then select a written dimension." if self.quantity_controller and not self.bounds else "Click the written dimension, not a drawing tag. No drawing scale is used.")
        elif self.region_source:
            self._prompt("Full sheet incomplete. Click two corners around one small region.")
        else:
            self._prompt("Click inside the drawing view." if self.selector.views is not None else
                         "Mark the view: click its first corner, then the opposite corner.")

    def _sync_area_buttons(self):
        if self.quantity_controller:
            ready=self.measurement_result is not None
            self.area_length_button.configure(state="normal" if ready else "disabled")
            self.area_calculate_button.configure(state="normal" if ready and self.area_first else "disabled")
            if getattr(self,"area_scenario_button",None):self.area_scenario_button.configure(state="normal" if ready and self.area_first else "disabled")
            if hasattr(self,"edge_button"):
                self.edge_button.configure(state="normal" if ready and not getattr(self,"written_source",None) else "disabled")

    def _find_edges(self):
        if not self.measurement_result:
            return
        from src.application.services.drawing_quantity_inputs import find_parallel_edges
        try:
            result=find_parallel_edges(self.database,self.source["registry_project_id"],self.measurement_result)
        except (ValueError,RuntimeError,OSError,KeyError) as exc:
            self._prompt("Edge review unavailable: "+str(exc))
            return
        rows=result["candidates"]
        if not rows:
            self._prompt("No parallel edge within 500 mm in the selected view.")
            return
        # Draw candidate edges without asserting any element identity. Show
        # the first five nearest; the exact source occurrence remains visible.
        for row in rows[:5]:
            self._line(row["points"],"#b366ab")
        detail="; ".join(f"{r['separation_mm']:.1f} mm over {r['overlap_mm']:.1f} mm (stroke {r['source_occurrence']})" for r in rows[:5])
        self._prompt(f"{len(rows)} geometric edge candidate(s), showing {min(5,len(rows))}: {detail}. Not confirmed elements.")

    def _keep_length(self):
        if self.measurement_result is None:
            return
        self.area_first=self.measurement_result
        self.reset()
        self._prompt("Length kept. Select the orthogonal written width in the same detail; calculate gross rectangle envelope only." if self.written_source else "Length kept. Select the adjacent width using the same view and written anchor.")

    def _clear_area(self):
        self.area_first=None
        self.reset()

    def _handoff_to_chat(self,controller,inputs,suggested_request):
        if getattr(controller,"db",None) is not self.database or getattr(controller,"active_project_id",None)!=self.source["registry_project_id"]:
            self._prompt("Active project changed. Reopen the drawing.");return False
        chat=getattr(controller,"pages",{}).get("chat")
        if not chat or not hasattr(chat,"offer_inspector_selection"):
            self._prompt("Project chat is unavailable. Keep the selection and retry.");return False
        try:
            chat.offer_inspector_selection(self.database,inputs,suggested_request)
            controller.show_page("chat")
            self.destroy()
            return True
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
            self._prompt("Selection held: "+str(exc));return False

    def _calculate_area(self,scenario=False):
        if not self.area_first or not self.measurement_result:
            return
        controller=self.quantity_controller
        if (getattr(controller,"db",None) is not self.database or
                getattr(controller,"active_project_id",None)!=self.source["registry_project_id"]):
            self._prompt("Active project changed. Reopen the current drawing.")
            return
        if scenario:
            self._handoff_to_chat(controller,{"length":self.area_first,"width":self.measurement_result},"Calculate the gross rectangle area from the selected written dimensions.")
            return
        from src.ui.pages.chat_page import capture_governing_reference
        from src.application.services.mounted_chat_runtime import run_mounted_chat_query
        try:
            response=run_mounted_chat_query(controller,"Prepare a gross rectangle takeoff from the selected written drawing dimensions." if scenario else "Calculate rectangle area from the selected drawing sides.",
                drawing_inputs={"length":self.area_first,"width":self.measurement_result},
                governing_reference=capture_governing_reference(controller,self.source["registry_project_id"],True))
            work=response.get("engineering_work_run") or {}
            if work.get("state")=="PROPOSED":
                value=(work.get("result") or {})["computed_result"]
                self._prompt(f"Gross rectangle: {value} m² · review only. Saved in engineering reviews.")
                self.area_first=None
                self.measurement_result=None
                self._sync_area_buttons()
            else:
                self._prompt(work.get("reason") or response.get("answer") or "No area calculated.")
        except (ValueError,RuntimeError,OSError,KeyError) as exc:
            self._prompt("Area unavailable: "+str(exc))

    def _prompt(self,message):
        self.status.configure(text=message)

    def _redraw_marks(self):
        self.canvas.delete("selection")
        for kind,points,color in self.marks:
            a,b=(self.selector.screen(pt) for pt in points)
            if kind=="box":
                self.canvas.create_rectangle(*a,*b,outline=color,width=2,tags="selection")
            else:
                self.canvas.create_line(*a,*b,fill=color,width=3,tags="selection")

    def _rectangle(self,box,color):
        self.marks.append(("box",(box[:2],box[2:]),color))
        self._redraw_marks()

    def _line(self,points,color):
        self.marks.append(("line",points,color))
        self._redraw_marks()

    def _shutdown_when_destroyed(self,event):
        if event.widget is self:
            self._close_worker()

    def _close_worker(self):
        # Abandon a cancelled UI selection. The isolated child is still
        # time-bounded and never writes to the project. Do not start another
        # while it finishes; no native parser or pickled IPC in the GUI.
        self.region_job=None

    def _start_region(self,bounds):
        if self._region_thread is not None and self._region_thread.is_alive():
            self._prompt("Previous regional review is finishing. Try again shortly.")
            return
        self._rectangle(bounds,"#1182b5")
        self._prompt("Reading native strokes in the selected region...")
        from src.infra.services.document_reader_process import execute_document_review
        queue=SimpleQueue()
        source,sha,page=self.region_source[0],self.source["sha256"],self.page_no
        def run():
            try:
                result,_,_=execute_document_review(source,sha,{"kind":"pdf_region","page":page,"rectangle":list(bounds)},timeout=25)
            except (OSError,ValueError,RuntimeError,TypeError,KeyError):
                result={"status":"HOLD","reason":"REGION_READER_STOPPED"}
            queue.put(result)
        self._region_thread=Thread(target=run,daemon=True)
        self.region_job=(queue,monotonic()+30)
        self._region_thread.start()
        self.after(75,self._poll_region)

    def _poll_region(self):
        if not self.region_job:return
        queue,deadline=self.region_job
        try:result=queue.get_nowait()
        except Empty:
            if monotonic()>deadline or not self._region_thread.is_alive():
                result={"status":"HOLD","reason":"REGION_READER_STOPPED"}
            else:
                self.after(75,self._poll_region)
                return
        self._close_worker()
        if result.get("status")!="REGION_STROKES_CAPTURED":
            self.done=True
            self._prompt("Region not measured: "+result["reason"].replace("_"," ").lower()+". Start over to retry.")
            return
        records=result["metadata"]["native_vector_evidence"]["paths"]
        labels=result["metadata"]["pdf_written_anchor_evidence"]["labels"]
        self.region_result=result
        if not labels:
            self.done=True
            self._prompt(f"Region recovered ({len(records)} path records), but no explicit native metric dimension was found.")
            return
        try:
            self.selector=PageSelection(result["metadata"],self.image_size)
        except Hold as exc:
            self.done=True
            self._prompt(str(exc))
            return
        if self.selector.views is None:
            self.bounds=result["region"]
            self._prompt("Region recovered. Click the written dimension with its unit.")
        else:
            self._prompt("Region recovered. Click inside its drawing view.")

    def _pick_written(self,point):
        if self.source["registry_project_id"]!=getattr(self.database,"project_id",None):
            raise Hold("The active project changed. Reopen this archived drawing.")
        try:
            verified_inspector_archive(self.database,self.source)
        except (ValueError,OSError) as exc:
            raise Hold("The exact archived drawing is no longer verified.") from exc
        if self.quantity_controller and self.bounds is None:
            if self.corner is None:
                self.corner=point;self._prompt("Click the opposite corner of this one drawing detail.")
                return
            from src.engine.extractors.pdf_written_anchor import _box
            self.bounds=_box((*self.corner,*point));self._rectangle(self.bounds,"#1182b5")
            self._prompt("Click a written dimension inside this detail.")
            return
        result=select_written_text(self.written_source,self.written_point or point,
                                   point if self.written_point is not None else None)
        if self.written_point is None:
            self._rectangle(result["number"]["bbox"],"#1182b5")
        if result["status"]=="SELECT_UNIT_NOTE":
            self.written_point=point
            self._prompt("Click the note that explicitly states the dimension unit.")
            return
        if result["unit_note"]:
            self._rectangle(result["unit_note"]["bbox"],"#498326")
        self.written_result=result
        self.done=True
        if self.quantity_controller:
            from src.application.services.drawing_quantity_inputs import selected_written_receipt
            try:
                self.measurement_result=selected_written_receipt(self.database,self.source["registry_project_id"],self.version_id,self.page_no,self.written_point or point,point if self.written_point else None,self.bounds)
            except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError) as exc:
                self._prompt(f"Written: {result['value']} {result['unit']}. Area input held: {exc}")
                return
            self._sync_area_buttons()
        context=result.get("source_dimension_context",{})
        count=sum(r.get("status")=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for r in context.get("relationships",[]))
        suffix="\nSource arrow/extension context found; not a measured quantity." if count==1 else ""
        if context.get("status")=="SOURCE_CANDIDATE_FOUND" and count!=1:
            suffix="\nSource dimension relationship needs review."
        self._prompt(f"Written: {result['value']} {result['unit']}\nReview only, not measured.{suffix}"+("\nUse Keep as length or Area using width for gross rectangle envelope only." if getattr(self,"measurement_result",None) else ""))

    def _pick_source_region(self,point):
        if self.corner is None:
            self.corner=point
            self._prompt("Click the opposite corner of the region.")
            return
        x,y=self.corner;crop=self.source_region_frame["crop_pdf_space"]
        bounds=(min(x,point[0]),min(y,point[1]),max(x,point[0]),max(y,point[1]))
        if getattr(self,"source_view_review",False):
            if self.schedule_selection is not None:
                self._pick_schedule_bounds(bounds)
            else:self._review_complete_view(bounds)
            return
        def native(p):return (p[0]+crop[0],crop[3]-p[1])
        a,b=native(bounds[:2]),native(bounds[2:])
        if getattr(self,"source_table_review",False):
            self._start_table_review(bounds,[a[0],b[1],b[0],a[1]])
            return
        if self.source_visual:
            from src.application.tools.drawing_inspection_tool import inspect_selected_visual_region
            image,packet=inspect_selected_visual_region(self.database,{"file_version_id":self.version_id,"page":self.page_no,"region_user_points":[a[0],b[1],b[0],a[1]],"language":self.visual_language.get().strip(),"rotation":int(self.visual_rotation.get()),"psm":7 if self.visual_layout.get()=="Line" else 6})
            result=packet["findings"][0];self.source_region_receipt=result
            image.close();self._rectangle(bounds,"#1182b5");self.done=True
            self.visual_literal.delete("1.0","end")
            if self.source_recovery_link is None:self.visual_literal.insert("1.0",result.get("text",""))
            self.source_region_save.configure(state="normal")
            if self.source_recovery_link is not None:
                self._prompt("Recovered candidate: "+self.source_recovery_link["raw_candidate"][:100]+" | Inspect the original crop; type the exact visible text yourself. Leave blank and close if uncertain. Save observation does not certify a project fact.")
                return
            self._prompt("Review the selected original. Correct the suggested reading or enter the visible text; then Save observation. OCR is not certified." if result["ocr_status"]=="UNVERIFIED" else "OCR unavailable. Enter only the visible source text if readable. No measurement.")
            return
        from src.application.tools.drawing_inspection_tool import inspect_selected_native_region
        result=inspect_selected_native_region(self.database,{"file_version_id":self.version_id,"page":self.page_no,"region_user_points":[a[0],b[1],b[0],a[1]]})["findings"][0]
        self.source_region_receipt=result
        self._rectangle(bounds,"#1182b5")
        def preview(p):return (p[0]-crop[0],crop[3]-p[1])
        for label in result["labels"]:
            box=label["bbox_user_points"];a,b=preview(box[:2]),preview(box[2:])
            self._rectangle((a[0],b[1],b[0],a[1]),"#498326")
        for pair in result["parallel_stroke_candidates"][:10]:
            for edge in pair["edges"]:self._line([preview(p) for p in edge["points"]],"#b366ab")
        self.done=True
        if result["labels"] or result["parallel_stroke_candidates"]:self.source_region_save.configure(state="normal")
        if result["labels"]:
            self.source_note_pair.configure(state="normal")
            if getattr(self,"paired_area_button",None):self.paired_area_button.configure(state="normal")
        self._prompt(f"{len(result['labels'])} native text region(s), {len(result['parallel_stroke_candidates'])} geometric pairs (first 10 highlighted). No wall identity or physical measurement. Text: "+"; ".join(x["literal"] for x in result["labels"])[:250])

    def _table_project_current(self):
        controller=getattr(self,"table_controller",None)
        return (self.database.project_id==self.source["registry_project_id"] and
                (controller is None or (getattr(controller,"db",None) is self.database and
                 getattr(controller,"active_project_id",None)==self.database.project_id)))

    def _table_display(self,text):
        self.table_register_text.configure(state="normal")
        self.table_register_text.delete("1.0","end")
        self.table_register_text.insert("1.0",text)
        self.table_register_text.configure(state="disabled")

    def _start_table_review(self,bounds,region):
        if not self._table_project_current():
            raise ValueError("Active project changed. Reopen the table.")
        if self._region_thread is not None and self._region_thread.is_alive():
            raise ValueError("Previous table review is finishing. Try again shortly.")
        from src.application.tools.drawing_inspection_tool import inspect_selected_ruled_table
        selection={"file_version_id":self.version_id,"page":self.page_no,
                   "region_user_points":region,"language":self.table_language.get().strip()}
        queue=SimpleQueue()
        def run():
            try:queue.put((inspect_selected_ruled_table(self.database,selection)["findings"][0],None))
            except (ValueError,OSError,RuntimeError,KeyError,TypeError,ImportError) as exc:queue.put((None,str(exc)))
        self._rectangle(bounds,"#1182b5")
        self._prompt("Reading selected original table in the protected reader...")
        self._region_thread=Thread(target=run,daemon=True)
        self.region_job=(queue,monotonic()+70)
        self._region_thread.start()
        self.after(75,self._poll_table_review)

    def _poll_table_review(self):
        if not self.region_job:return
        queue,deadline=self.region_job
        try:receipt,error=queue.get_nowait()
        except Empty:
            if monotonic()>deadline or not self._region_thread.is_alive():
                receipt,error=None,"Protected table review stopped."
            else:
                self.after(75,self._poll_table_review)
                return
        self._close_worker()
        self.done=True
        if not receipt or not self._table_project_current():
            self._prompt("Table held: "+(error or "Active project changed.")+" Start over to retry.")
            return
        self.source_region_receipt=receipt
        t=receipt["table"]
        # The UI presents independent source lanes, not a chosen/corrected value.
        # Exact source cells and coordinate spans remain in the persisted receipt.
        lines=[f"{t['status']} | Page {self.page_no} | {receipt['source_native_binding']}",
               "Source only. Blank, held, and uncertain cells remain distinct. No item or quantity meaning inferred."]
        for label,lane in (("Grid geometry",t.get("grid")),("Native source",t.get("native")),("OCR candidates (not verified)",t.get("ocr"))):
            if lane is None:continue
            lines.append(label)
            if lane.get("unconfirmed_projected_columns"):
                lines.append("Unconfirmed projected columns: "+str(lane["unconfirmed_projected_columns"]))
            for r in lane["rows"]:
                if not r["cells"]:
                    lines.append(f"Row {r['row']+1}: {r['status']} (held/no cells)")
                else:
                    values=[]
                    for c in r["cells"]:
                        span=f"C{c['column']+1} span {c['column_span']}"
                        if label=="Native source":
                            item=repr(c["native_literal"])+" | "+c["native_reading_status"]
                            if c.get("native_holds"):item+=" | "+str(c["native_holds"])
                        elif label.startswith("OCR"):
                            item=repr(c["reading_candidates"])+" | "+c["reading_status"]
                        else:item=str(c["bbox"])
                        values.append(span+": "+item)
                    lines.append(f"Row {r['row']+1}: "+" ; ".join(values))
        independent=t.get("independent_cell_review")
        if independent is not None:
            lines.append("Independent OCR consultant (not verified): "+independent["status"])
            if independent["status"]=="UNAVAILABLE":
                lines.append(independent["reason"])
            else:
                for cell in independent["rows"]:
                    lines.append(f"Row {cell['row']+1} C{cell['column']+1}: whole {cell['whole_cell']['literal']!r}; joined {cell['joined_literal']!r}")
        self._table_display("\n".join(lines))
        self.source_region_save.configure(state="normal")
        self._prompt("Review original and independent cell readings above. Save observation to Project Facts; this is not verified engineering truth.")

    def _review_complete_view(self,bounds):
        from src.application.tools.drawing_inspection_tool import inspect_selected_view
        receipt=inspect_selected_view(self.database,{"file_version_id":self.version_id,"page":self.page_no,"view_bbox":list(bounds)})["findings"][0]
        self.source_region_receipt=receipt
        self._rectangle(bounds,"#1182b5");self.done=True
        rows=receipt["dimensions"];chains=receipt["chains"]
        possible=[c for c in chains if c["status"]=="SAME_EXTENT_CANDIDATE_REVIEW_ONLY"]
        for q in rows:
            if q.get("shaft_points"):self._line(q["shaft_points"],"#498326")
        self.view_register_text.delete("1.0","end")
        by_span={tuple(q["span"]):q for q in rows}
        lines=[f"{len(receipt['native_labels'])} native text groups; {len(rows)} numeric candidates; {len(possible)} complete written-chain candidates.", "Scale not used. Review original scope and all holds."]
        for i,c in enumerate(chains,1):
            parts=[by_span[tuple(s)]["literal"] for s in c["segment_spans"]]
            lines.append(f"Chain {i}: {by_span[tuple(c['overall_span'])]['literal']} vs {' + '.join(parts)} | {c['status']}")
        lines.extend(f"{q['literal']} | {q['status']} | native {q['span']}" for q in rows)
        self.view_register_text.insert("1.0","\n".join(lines))
        self.source_region_save.configure(state="normal")
        self.view_check_button.configure(state="normal" if possible and self.view_controller else "disabled")
        if getattr(self,"view_scenario_button",None):self.view_scenario_button.configure(state="normal" if self.view_controller else "disabled")
        self.schedule_button.configure(state="normal" if self.view_controller else "disabled")
        if getattr(self,"schedule_scenario_button",None):self.schedule_scenario_button.configure(state="normal" if self.view_controller else "disabled")
        self._prompt("Selected view ready. Check candidate chains for written arithmetic, or save the review. No scope or physical quantity approved.")

    def _start_schedule(self,scenario=False):
        if not self.source_region_receipt:return
        self.schedule_selection={**self.source_region_receipt["selection"]}
        self.schedule_via_scenario=scenario
        self.source_region_save.configure(state="disabled")
        self.view_check_button.configure(state="disabled")
        if getattr(self,"view_scenario_button",None):self.view_scenario_button.configure(state="disabled")
        self.schedule_button.configure(state="disabled")
        if getattr(self,"schedule_scenario_button",None):self.schedule_scenario_button.configure(state="disabled")
        self.corner=None;self.done=False
        self._prompt("Select two corners of the schedule header, excluding body rows.")

    def _pick_schedule_bounds(self,bounds):
        selection=self.schedule_selection
        self.corner=None
        if "header_bbox" not in selection:
            selection["header_bbox"]=list(bounds);self._rectangle(bounds,"#b366ab")
            self._prompt("Select two corners on the outer lines of all schedule DATA rows, excluding headers and notes. Zoom in for precise selection.")
            return
        selection["table_body_bbox"]=list(bounds)
        self._rectangle(bounds,"#b366ab")
        dialog=ctk.CTkInputDialog(text="Enter the identity column number, starting at 1 from the left.",title="Schedule identity column")
        value=dialog.get_input()
        if not value or not value.isdecimal():
            self._prompt("Identity column required. Start over to retry.");self.done=True;return
        selection["id_column"]=int(value)-1;self.done=True
        controller=self.view_controller
        if not controller or getattr(controller,"db",None) is not self.database or controller.active_project_id!=self.source["registry_project_id"]:
            self._prompt("Active project changed. Reopen drawing.");return
        try:
            from src.application.tools.drawing_inspection_tool import inspect_selected_schedule
            from src.application.services.drawing_schedule_review import KIND
            from src.application.services.mounted_chat_runtime import run_mounted_chat_query
            from src.engine.extractors.pdfium_vector_evidence import canonical
            import hashlib
            receipt=inspect_selected_schedule(self.database,selection)["findings"][0]
            inputs={"kind":KIND,"selection":selection,"displayed_register_sha256":hashlib.sha256(canonical(receipt).encode()).hexdigest()}
            if getattr(self,"schedule_via_scenario",False):
                self._handoff_to_chat(controller,inputs,"Compare the selected drawing schedule against the plan tags and prepare a report.")
                return
            response=run_mounted_chat_query(controller,"Reconcile the selected drawing schedule and plan tags.",drawing_inputs=inputs)
            self.view_register_text.delete("1.0","end")
            self.view_register_text.insert("1.0","\n".join(q["id"]+" | "+q["status"]+" | "+" | ".join(c["literal"] for c in q["cells"]) for q in receipt["rows"]))
            self._prompt(response.get("answer","Schedule review held.")+(" Draft saved in Working." if response.get("artifact_receipt") else ""))
        except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:
            self._prompt("Schedule review held: "+str(exc)+" Start over to retry.")

    def _check_view_chains(self,scenario=False):
        controller=self.view_controller
        if not controller or controller.active_project_id!=self.source["registry_project_id"] or getattr(controller,"db",None) is not self.database:
            self._prompt("Active project changed. Reopen the drawing.");return
        from src.application.services.drawing_view_review import KIND
        from src.application.services.mounted_chat_runtime import run_mounted_chat_query
        from src.engine.extractors.pdfium_vector_evidence import canonical
        import hashlib
        receipt=self.source_region_receipt
        try:
            selection={"kind":KIND,"view":receipt["selection"],"displayed_register_sha256":hashlib.sha256(canonical(receipt).encode()).hexdigest()}
            if scenario:
                self._handoff_to_chat(controller,selection,"Check the selected written dimension chains for inconsistencies and prepare a report.")
                return
            response=run_mounted_chat_query(controller,"Check the selected drawing view written dimension chains.",drawing_inputs=selection)
            self._prompt(response.get("answer","View chain review held.")+(" Draft saved in Working." if response.get("artifact_receipt") else ""))
        except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:self._prompt("View chain check held: "+str(exc))

    def _calculate_paired_area(self):
        controller=self.paired_quantity_controller
        if not controller or controller.active_project_id!=self.source["registry_project_id"] or getattr(controller,"db",None) is not self.database:
            self._prompt("Active project changed. Reopen the drawing.")
            return
        try:
            from src.application.services.drawing_quantity_inputs import selected_written_pair
            from src.application.services.mounted_chat_runtime import run_mounted_chat_query
            from src.ui.pages.chat_page import capture_governing_reference
            selection={k:self.source_region_receipt[k] for k in ("file_version_id","page","region_user_points")}
            pairs=selected_written_pair(self.database,controller.active_project_id,selection)
            response=run_mounted_chat_query(controller,"Calculate rectangle area from the selected paired written drawing sizes.",
                drawing_inputs=pairs,governing_reference=capture_governing_reference(controller,controller.active_project_id,True))
            work=response.get("engineering_work_run") or {}
            if work.get("state")=="PROPOSED":
                value=work["result"]["computed_result"]
                self._prompt(f"Written-size rectangle envelope: {value} m². Room shape/net area unverified. Saved for engineering review.")
            else:self._prompt(work.get("reason") or response.get("answer") or "Area held.")
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
            self._prompt("Written-size area held: "+str(exc))

    def _compare_cad_note(self):
        try:
            from src.application.tools.drawing_inspection_tool import inspect_selected_note_pair
            from src.application.services.drawing_note_review import resolve_selected_cad,save_review,export_review
            name=ctk.CTkInputDialog(text="Enter the exact CAD filename in this project (including extension).",title="Compare selected drawing note").get_input()
            if not name:return
            vid=resolve_selected_cad(self.database,name)
            handle=ctk.CTkInputDialog(text="Enter the note handle from the CAD inspector. DWG handles identify the review derivative.",title="CAD note handle").get_input()
            if not handle:return
            receipt=self.source_region_receipt
            selection={k:receipt[k] for k in ("file_version_id","page","region_user_points")}
            result=inspect_selected_note_pair(self.database,selection,vid,handle.strip())["findings"][0]
            fid=save_review(self.database,result)
            path=export_review(self.database,[fid])
            self._prompt(("Literal wording matches." if result["relation"]=="MATCHING_LITERAL_REVIEW_ONLY" else "Selected wording differs; scope not reconciled.")+" Saved source-linked review in Project Facts. "+("Word draft saved in Working." if path else "Draft could not be saved."))
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
            self._prompt("CAD note comparison held: "+str(exc))

    def _save_source_region(self):
        try:
            if getattr(self,"source_table_review",False):
                if not self._table_project_current() or not self.source_region_receipt:
                    raise ValueError("Active project or selected table changed.")
                from src.application.services.ruled_table_source_review import save_table_review
                fid=save_table_review(self.database,self.source_region_receipt)
                self.source_region_save.configure(state="disabled")
                self._prompt("Table source observation saved in Project Facts: "+fid+". No engineering certification.")
                return
            if getattr(self,"source_view_review",False):
                from src.application.services.drawing_view_review import save_review
                fid=save_review(self.database,self.source_region_receipt)
            elif self.source_visual:
                from src.application.services.pdf_visual_region_review import save_review
                fid=save_review(self.database,self.source_region_receipt,self.visual_literal.get("1.0","end").strip(),recovery_link=self.source_recovery_link)
            else:
                from src.application.services.pdf_drawing_source_review import save_review
                fid=save_review(self.database,self.source_region_receipt)
            self.source_region_save.configure(state="disabled")
            self._prompt("Source observation saved for engineer review in Project Facts. No measurement or certification.")
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:self._prompt("Source observation not saved: "+str(exc))

    def _pick(self,event):
        if self.done or self.region_job:
            return
        pixel=(self.canvas.canvasx(event.x),self.canvas.canvasy(event.y))
        point=self.selector.page(pixel)
        try:
            if self.source_region_frame:
                try:self._pick_source_region(point)
                except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
                    self.corner=None;self._prompt("Drawing evidence unavailable: "+str(exc))
                return
            if self.written_source:
                self._pick_written(point)
                return
            if self.region_source and self.region_result is None:
                if self.corner is None:
                    self.corner=point
                    self._prompt("Click the opposite corner of the region.")
                    return
                x,y=self.corner
                self._start_region((min(x,point[0]),min(y,point[1]),max(x,point[0]),max(y,point[1])))
                return
            if self.bounds is None:
                if self.selector.views is None:
                    if self.corner is None:
                        self.corner=point
                        self._prompt("Click the opposite corner of this one drawing view.")
                        return
                    x,y=self.corner
                    self.bounds=(min(x,point[0]),min(y,point[1]),max(x,point[0]),max(y,point[1]))
                else:
                    row,self.bounds=self.selector.view_hit(point)
                    if self.region_result:
                        rx0,ry0,rx1,ry1=self.region_result["region"]
                        bx0,by0,bx1,by1=self.bounds
                        if not (rx0<point[0]<rx1 and ry0<point[1]<ry1):
                            self.bounds=None
                            raise Hold("Click the drawing view inside the recovered region.")
                        self.bounds=(max(rx0,bx0),max(ry0,by0),min(rx1,bx1),min(ry1,by1))
                    self.view=row["viewport_index"]
                self._rectangle(self.bounds,"#1182b5")
                self._prompt("Click the written dimension with its unit.")
                return
            if self.label is None:
                self.label=self.selector.label_hit(point,self.bounds)
                self._rectangle(self.label["bbox"],"#b1620c")
                self._prompt(f"Written dimension: {self.label['literal']}. Click its matching dimension line.")
                return
            selected,points=self.selector.line_hit(pixel,self.bounds)
            if self.anchor is None:
                self.anchor=selected
                self._line(points,"#b1620c")
                self._prompt("Click the separate line you want to measure.")
                return
            if selected==self.anchor:
                raise Hold("Click a separate line for measurement.")
            choices=dict(viewport_index=self.view,label_index=self.label["label_index"],
                         anchor_line=self.anchor,measured_line=selected,
                         manual_box=self.bounds if self.view is None else None,
                         manual_view_note="Engineer marked one preview view" if self.view is None else "")
            if self.selector.vector.get("source_manifest_sha256"):
                choices["expected_vector_manifest"]=self.selector.vector["source_manifest_sha256"]
            if self.region_result:
                try:
                    if self.source["registry_project_id"]!=getattr(self.database,"project_id",None):
                        raise ValueError("Different project")
                    verified_inspector_archive(self.database,self.source)
                except (ValueError, OSError):
                    raise Hold("Archived source is not available in this project.")
                result=measure_region(self.region_result,**choices)
            else:
                result=measure_archived_pdf_line(self.database,file_version_id=self.version_id,
                                                page_no=self.page_no,**choices)
            if result["status"]!="REVIEW_ONLY":
                reason=result["reason"].replace("_"," ").lower()
                self._prompt(f"Not measured: {reason}. Start over to change the selected evidence.")
            else:
                self._line(points,"#168046")
                if self.quantity_controller and result.get("source_manifest_sha256"):
                    self.measurement_result=result
                    self._sync_area_buttons()
                self._prompt(f"{result['length_mm']:,.2f} mm · review only · written anchor {self.label['literal']}")
            self.done=True
        except Hold as exc:
            message=str(exc)
            self._prompt(message if " " in message else "Cannot use that stroke: "+message.replace("_"," ").lower())
