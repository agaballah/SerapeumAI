"""Inspect original image pixels and check a written dimension chain."""
import math
import tkinter as tk
import customtkinter as ctk
from PIL import ImageTk
from src.application.services.raster_dimension_review import (
    KIND,VALUE,read_raster_frame,region_evidence,save_visual_review,
)

class RasterDimensionPanel(ctk.CTkToplevel):
    def __init__(self,parent,db,version,page,controller,*,visual_text=False):
        super().__init__(parent)
        self.visual_text=visual_text
        self.title("Review visible drawing text" if visual_text else "Check written dimension chain")
        self.geometry(f"{min(1250,self.winfo_screenwidth()-60)}x{min(850,self.winfo_screenheight()-100)}")
        self.db=db;self.version=version;self.page=page;self.controller=controller
        self.image,self.row,self.meta,_=read_raster_frame(db,version["file_version_id"],page,current=True)
        self.picks=[];self.pending=None;self.start=None;self.scale=.25;self.rotation=0
        self.protocol("WM_DELETE_WINDOW",self._close)
        bar=ctk.CTkFrame(self);bar.pack(fill="x",padx=8,pady=5)
        ctk.CTkLabel(bar,text="Select a visible label or note. Transcribe only what you can read." if visual_text else "Select overall label first, then each segment in source order.").pack(side="left",padx=5)
        self.axis=ctk.CTkOptionMenu(bar,values=["horizontal","vertical"])
        if not visual_text:self.axis.pack(side="left",padx=5)
        ctk.CTkButton(bar,text="Zoom −",width=70,command=lambda:self._zoom(.75)).pack(side="left",padx=4)
        ctk.CTkButton(bar,text="Zoom +",width=70,command=lambda:self._zoom(1.4)).pack(side="left",padx=4)
        body=ctk.CTkFrame(self);body.pack(fill="both",expand=True,padx=8)
        body.grid_columnconfigure(0,weight=1);body.grid_rowconfigure(0,weight=1)
        frame=tk.Frame(body);frame.grid(row=0,column=0,sticky="nsew")
        frame.grid_columnconfigure(0,weight=1);frame.grid_rowconfigure(0,weight=1)
        self.canvas=tk.Canvas(frame,background="#333333",highlightthickness=0)
        self.canvas.grid(row=0,column=0,sticky="nsew")
        vs=tk.Scrollbar(frame,orient="vertical",command=self.canvas.yview);vs.grid(row=0,column=1,sticky="ns")
        hs=tk.Scrollbar(frame,orient="horizontal",command=self.canvas.xview);hs.grid(row=1,column=0,sticky="ew")
        self.canvas.configure(yscrollcommand=vs.set,xscrollcommand=hs.set)
        self.canvas.bind("<ButtonPress-1>",self._down);self.canvas.bind("<B1-Motion>",self._drag);self.canvas.bind("<ButtonRelease-1>",self._up)
        side=ctk.CTkFrame(body,width=330);side.grid(row=0,column=1,sticky="ns",padx=8)
        ctk.CTkLabel(side,text="Exact label crop").pack(pady=4)
        self.crop_label=ctk.CTkLabel(side,text="Drag around visible text" if visual_text else "Drag around one written number");self.crop_label.pack(pady=5)
        ctk.CTkButton(side,text="Rotate crop (display only)",command=self._rotate).pack(pady=4)
        self.ocr=ctk.CTkLabel(side,text="OCR observations (not approved)",wraplength=310,justify="left");self.ocr.pack(padx=6,pady=4)
        self.entry=ctk.CTkEntry(side,placeholder_text="Transcribe exact visible text" if visual_text else "Transcribe visible number");self.entry.pack(fill="x",padx=8,pady=5)
        self.add=ctk.CTkButton(side,text="Save source observation" if visual_text else "Keep selected label",command=self._keep,state="disabled");self.add.pack(fill="x",padx=8,pady=3)
        if not visual_text:ctk.CTkButton(side,text="Undo last label",command=self._undo).pack(fill="x",padx=8,pady=3)
        self.selected=ctk.CTkTextbox(side,height=170,width=310);self.selected.pack(fill="both",expand=True,padx=8,pady=5)
        self.confirm=ctk.CTkCheckBox(side,text="I confirm chain spans the same extent")
        if not visual_text:
            self.confirm.pack(pady=5,padx=5)
            ctk.CTkButton(side,text="Check arithmetic and save draft",command=self._run).pack(fill="x",padx=8,pady=6)
        self.status=ctk.CTkLabel(self,text="Saved observations are review-only, not approved facts." if visual_text else "Drawing units are not inferred; read the original. No measured quantities.",wraplength=1000,justify="left")
        self.status.pack(fill="x",padx=10,pady=8)
        self._redraw()

    def _close(self):
        self.image.close()
        if self.pending:self.pending[0].close()
        self.destroy()

    def _zoom(self,factor):
        self.scale=max(.1,min(1.,self.scale*factor));self._redraw()

    def _redraw(self):
        size=tuple(max(1,round(v*self.scale)) for v in self.image.size)
        self.sx=size[0]/self.image.width;self.sy=size[1]/self.image.height
        self.preview=ImageTk.PhotoImage(self.image.resize(size))
        self.canvas.delete("all");self.canvas.create_image(0,0,image=self.preview,anchor="nw")
        self.canvas.configure(scrollregion=(0,0,*size))
        for p in self.picks:self._mark(p["bbox_px"],"#65cf75")
        if self.pending:self._mark(self.pending[1]["bbox_px"],"#f3bd42")

    def _mark(self,box,color):
        self.canvas.create_rectangle(box[0]*self.sx,box[1]*self.sy,box[2]*self.sx,box[3]*self.sy,outline=color,width=2)

    def _point(self,e):return self.canvas.canvasx(e.x),self.canvas.canvasy(e.y)
    def _down(self,e):
        self.start=self._point(e);self.canvas.delete("drag")
    def _drag(self,e):
        if self.start:
            self.canvas.delete("drag");self.canvas.create_rectangle(*self.start,*self._point(e),outline="#f3bd42",width=2,tags="drag")
    def _up(self,e):
        if self.start is None:return
        x,y=self.start;X,Y=self._point(e);self.start=None
        box=[max(0,math.floor(min(x,X)/self.sx)),max(0,math.floor(min(y,Y)/self.sy)),
             min(self.image.width,math.ceil(max(x,X)/self.sx)),min(self.image.height,math.ceil(max(y,Y)/self.sy))]
        if self.pending:self.pending[0].close();self.pending=None
        self.add.configure(state="disabled");self.entry.delete(0,"end")
        try:
            self.pending=region_evidence(self.image,self.row,self.meta,self.page,box)
            self.rotation=0;self._show_crop()
            observations=self.pending[1]["ocr_readings"]
            primary=next((r["text"] for r in observations if r["pass"]=="PRIMARY"),"")
            readings=["PRIMARY: "+(primary or "No reading")]
            readings.extend(f"{r['pass']}: {r['text']}" for r in observations if r["pass"]!="PRIMARY" and r["text"])
            if len(readings)>8:readings=readings[:8]+["Additional unverified passes retained in source evidence."]
            self.ocr.configure(text="OCR review only:\n"+"\n".join(readings))
            self.add.configure(state="normal")
            self.status.configure(text="Read the exact crop. If illegible, leave unresolved.")
        except (ValueError,RuntimeError,OSError,KeyError) as exc:self.status.configure(text=str(exc))
        self._redraw()

    def _show_crop(self):
        if not self.pending:return
        im=self.pending[0].rotate(self.rotation,expand=True)
        factor=min(3,300/im.width,200/im.height);im=im.resize(tuple(max(1,round(v*factor)) for v in im.size))
        self.preview_crop=ctk.CTkImage(light_image=im,dark_image=im,size=im.size)
        self.crop_label.configure(image=self.preview_crop,text="")
    def _rotate(self):
        if self.pending:self.rotation=(self.rotation+90)%360;self._show_crop()

    def _keep(self):
        value=self.entry.get().strip()
        if self.visual_text:
            if getattr(self.controller,"db",None) is not self.db or getattr(self.controller,"active_project_id",None)!=self.version["registry_project_id"]:
                self.status.configure(text="Active project changed or unavailable. Reopen drawing from Project Files.");return
            if not self.pending or not value:
                self.status.configure(text="Select a crop and enter exact visible wording.");return
            try:
                receipt=self.pending[1]
                fid=save_visual_review(self.db,receipt,value)
                self.picks.append({"bbox_px":receipt["bbox_px"],"literal":value,"fact_id":fid})
                self.pending[0].close();self.pending=None;self.add.configure(state="disabled")
                self.selected.insert("end",value+" | saved for review\n")
                self.status.configure(text="Source observation saved for review in Project Facts. No governing conclusion.")
                self._redraw()
            except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:self.status.configure(text=str(exc))
            return
        if not self.pending or not VALUE.fullmatch(value):
            self.status.configure(text="Enter only the visible positive written number.");return
        receipt=self.pending[1];box=receipt["bbox_px"]
        if any(min(box[2],p["bbox_px"][2])>max(box[0],p["bbox_px"][0]) and min(box[3],p["bbox_px"][3])>max(box[1],p["bbox_px"][1]) for p in self.picks):
            self.status.configure(text="This crop overlaps a kept label. Reselect or undo.");return
        if len(self.picks)>=33:self.status.configure(text="Dimension chain review limit reached.");return
        self.picks.append({"bbox_px":box,"literal":value,"crop_rgb_sha256":receipt["crop_rgb_sha256"]})
        self.pending[0].close();self.pending=None;self.add.configure(state="disabled");self.confirm.deselect()
        self._list();self._redraw()

    def _undo(self):
        if self.picks:self.picks.pop()
        self.confirm.deselect();self._list();self._redraw()

    def _list(self):
        self.selected.delete("1.0","end")
        for i,p in enumerate(self.picks):self.selected.insert("end",("Overall" if i==0 else f"Segment {i}")+": "+p["literal"]+"\n")

    def _run(self):
        if len(self.picks)<3 or not self.confirm.get():
            self.status.configure(text="Select one overall and at least two segment labels, then confirm the same extent.");return
        if getattr(self.controller,"db",None) is not self.db or getattr(self.controller,"active_project_id",None)!=self.version["registry_project_id"]:
            self.status.configure(text="Active project controller unavailable or changed. Reopen drawing from Project Files.");return
        from src.application.services.mounted_chat_runtime import run_mounted_chat_query
        selection={"kind":KIND,"file_version_id":self.version["file_version_id"],"page_no":self.page,"axis":self.axis.get(),
                   "overall":self.picks[0],"segments":self.picks[1:],"same_extent_confirmed":True}
        try:
            response=run_mounted_chat_query(self.controller,"Check written dimension chain on selected raster drawing.",drawing_inputs=selection)
            message=response["answer"]
            if response.get("artifact_receipt"):message+=" Saved in "+response["artifact_receipt"]["relative_path"]
            self.status.configure(text=message)
        except (ValueError,RuntimeError,OSError,KeyError) as exc:self.status.configure(text=str(exc))
