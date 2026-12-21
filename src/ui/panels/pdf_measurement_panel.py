"""Interactive, review-only straight-line measurement from the archived page."""
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageTk
from math import ceil

from src.application.services.file_inspector_presentation import measure_archived_pdf_line
from src.application.services.pdf_preview_selection import PageSelection, Hold


class PdfMeasurementPanel(ctk.CTkToplevel):
    def __init__(self, owner, database, version, page_no, image, metadata):
        self.fit_size = tuple(ceil(n/3) for n in image.size)
        selector = PageSelection(metadata,self.fit_size)
        super().__init__(owner)
        self.selector=selector
        self.database=database
        self.version_id=version["file_version_id"]
        self.page_no=page_no
        self.title("Measure archived PDF")
        self.transient(owner)
        self.resizable(False,False)
        ctk.CTkLabel(self,text=f"Page {page_no} · exact revision {self.version_id[:12]} · review only").pack(pady=(8,4))
        self.status=ctk.CTkLabel(self,text="",wraplength=520)
        self.status.pack(pady=(0,8))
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
        toolbar=ctk.CTkFrame(self)
        toolbar.pack(pady=8,padx=10,fill="x")
        for name,action in (("Fit page",lambda:self._set_zoom(0)),("Zoom out",lambda:self._set_zoom(self.zoom-1)),
                            ("Zoom in",lambda:self._set_zoom(self.zoom+1)),("Start over",self.reset)):
            ctk.CTkButton(toolbar,text=name,width=72,command=action).pack(side="left",padx=3)
        self.zoom_status=ctk.CTkLabel(toolbar,text="",width=42)
        self.zoom_status.pack(side="left")
        self.zoom=0
        self.marks=[]
        self._set_zoom(0)
        self.reset()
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
        x,y=self.selector.centered_scroll(center,self.fit_size,image_size)
        self.canvas.xview_moveto(x)
        self.canvas.yview_moveto(y)
        self.zoom=index
        self.zoom_status.configure(text=f"{levels[index]*100:.0f}%")
        self._redraw_marks()

    def reset(self):
        self.marks.clear()
        self.canvas.delete("selection")
        self.view=None
        self.bounds=None
        self.corner=None
        self.label=None
        self.anchor=None
        self.done=False
        self._prompt("Click inside the drawing view." if self.selector.views is not None else
                     "Mark the view: click its first corner, then the opposite corner.")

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

    def _pick(self,event):
        if self.done:
            return
        pixel=(self.canvas.canvasx(event.x),self.canvas.canvasy(event.y))
        point=self.selector.page(pixel)
        try:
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
            result=measure_archived_pdf_line(self.database,file_version_id=self.version_id,
                page_no=self.page_no,viewport_index=self.view,label_index=self.label["label_index"],
                anchor_line=self.anchor,measured_line=selected,manual_box=self.bounds if self.view is None else None,
                manual_view_note="Engineer marked one preview view" if self.view is None else "")
            if result["status"]!="REVIEW_ONLY":
                reason=result["reason"].replace("_"," ").lower()
                self._prompt(f"Not measured: {reason}. Start over to change the selected evidence.")
            else:
                self._line(points,"#168046")
                self._prompt(f"{result['length_mm']:,.2f} mm · review only · written anchor {self.label['literal']}")
            self.done=True
        except Hold as exc:
            message=str(exc)
            self._prompt(message if " " in message else "Cannot use that stroke: "+message.replace("_"," ").lower())
