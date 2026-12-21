"""Interactive, review-only straight-line measurement from the archived page."""
import tkinter as tk

import customtkinter as ctk
from PIL import ImageTk

from src.application.services.file_inspector_presentation import measure_archived_pdf_line
from src.application.services.pdf_preview_selection import PageSelection, Hold


class PdfMeasurementPanel(ctk.CTkToplevel):
    def __init__(self, owner, database, version, page_no, image, metadata):
        selector = PageSelection(metadata,image.size)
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
        self.canvas=tk.Canvas(self,width=image.width,height=image.height,highlightthickness=0,borderwidth=0,cursor="crosshair")
        self.canvas.pack(padx=10)
        self.image=ImageTk.PhotoImage(image,master=self.canvas)
        self.canvas.create_image(0,0,image=self.image,anchor="nw")
        self.canvas.bind("<Button-1>",self._pick)
        ctk.CTkButton(self,text="Start over",command=self.reset).pack(pady=8)
        self.reset()
        self.after(60,self.lift)

    def reset(self):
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

    def _rectangle(self,box,color):
        a=self.selector.screen(box[:2]); b=self.selector.screen(box[2:])
        self.canvas.create_rectangle(*a,*b,outline=color,width=2,tags="selection")

    def _line(self,points,color):
        a,b=(self.selector.screen(pt) for pt in points)
        self.canvas.create_line(*a,*b,fill=color,width=3,tags="selection")

    def _pick(self,event):
        if self.done:
            return
        point=self.selector.page((event.x,event.y))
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
            selected,points=self.selector.line_hit((event.x,event.y),self.bounds)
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
