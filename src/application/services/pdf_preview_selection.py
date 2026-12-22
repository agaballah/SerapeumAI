"""Coordinate and hit-selection helpers for the exact archived PDF preview."""
import math

from src.engine.extractors.pdf_written_anchor import (
    FRAMES, _box, _contains, _native_line, Hold,
)


class PageSelection:
    def __init__(self, metadata, image_size, *, preview_frame=None):
        if preview_frame is not None:
            self.w,self.h=preview_frame["page_box"][2:]
            self.rotation=preview_frame["rotation_degrees"]
            self.resize(image_size)
            self.labels=[]
            self.views=None
            self.vector={}
            self.coordinate_frame=None
            return
        frame = metadata.get("pdf_written_anchor_evidence") or {}
        self.vector = metadata.get("native_vector_evidence") or {}
        if (frame.get("status") != "CAPTURED" or not frame.get("labels")
                or self.vector.get("status") != "CAPTURED"
                or frame.get("coordinate_frame") not in FRAMES[1:]
                or self.vector.get("coordinate_frame") != frame.get("coordinate_frame")):
            raise Hold("No usable native dimension and vector lines on this archived page.")
        self.coordinate_frame=frame["coordinate_frame"]
        self.w, self.h = frame["page_box"][2:]
        self.rotation = frame["rotation_degrees"]
        self.resize(image_size)
        self.labels = frame["labels"]
        self.views = None
        raw = metadata.get("pdf_viewport_evidence")
        if raw is not None:
            if raw["status"] != "REVIEW_REQUIRED" or raw["coordinate_frame"] != FRAMES[0]:
                raise Hold("The archived view boundaries are incomplete.")
            tx,ty = frame["pdf_to_unrotated"][4:]
            self.views = []
            for row in raw["viewports"]:
                if "bbox" not in row:
                    raise Hold("The archived view boundaries are incomplete.")
                x0,y0,x1,y1 = row["bbox"]
                self.views.append((row,_box((x0+tx,ty-y0,x1+tx,ty-y1))))

    def resize(self, image_size):
        dw, dh = (self.h,self.w) if self.rotation in (90,270) else (self.w,self.h)
        self.sx, self.sy = image_size[0]/dw, image_size[1]/dh

    def centered_scroll(self, center, display_size, image_size):
        """Tk scroll fractions keeping the same page point under the viewport center."""
        point = self.screen(center)
        return tuple(max(0,min(max(0,extent-visible),p-visible/2))/extent
                     for p,visible,extent in zip(point,display_size,image_size))

    def screen(self, point):
        x,y = point
        x,y = {0:(x,y),90:(self.h-y,x),180:(self.w-x,self.h-y),270:(y,self.w-x)}[self.rotation]
        return x*self.sx,y*self.sy

    def page(self, point):
        x,y = point[0]/self.sx,point[1]/self.sy
        return {0:(x,y),90:(y,self.h-x),180:(self.w-x,self.h-y),270:(self.w-y,x)}[self.rotation]

    def view_hit(self, point):
        picks=[(v,b) for v,b in self.views or () if _contains(b,point)]
        if len(picks)!=1 or picks[0][0]["status"]!="DECLARED_UNVERIFIED":
            raise Hold("Click one measurable drawing view, not an overlapping or NTS area.")
        return picks[0]

    def label_hit(self, point, bounds):
        if not _contains(bounds,point):
            raise Hold("Click a written dimension inside the selected view.")
        in_view=[i for i in self.labels
                 if all(_contains(bounds,corner) for corner in (i["bbox"][:2],i["bbox"][2:]))]
        matches=[i for i in in_view if _contains(i["bbox"],point)]
        # A PDFium glyph box is often only 3–4 display pixels high at fit.
        # Permit a small screen-space hit margin only if there is one
        # unambiguous label, never outside the selected view or between two.
        if not matches and getattr(self,"coordinate_frame",None)==FRAMES[2]:
            pixel=self.screen(point)
            def nearby(label):
                a,b=self.screen(label["bbox"][:2]),self.screen(label["bbox"][2:])
                return (min(a[0],b[0])-3<=pixel[0]<=max(a[0],b[0])+3
                        and min(a[1],b[1])-3<=pixel[1]<=max(a[1],b[1])+3)
            matches=[i for i in in_view if nearby(i)]
        if len(matches)!=1:
            raise Hold("Click one written dimension with an explicit metric unit.")
        return matches[0]

    def line_hit(self, pixel, bounds):
        candidates=[]
        for path in self.vector["paths"]:
            if path.get("kind") not in ("s","fs"):
                continue
            for number, item in enumerate(path["items"],1):
                if item[0]!="l":
                    continue
                a,b=item[1:]
                p,q=self.screen(a),self.screen(b)
                dx,dy=q[0]-p[0],q[1]-p[1]
                length2=dx*dx+dy*dy
                if length2<0.01:
                    continue
                t=max(0,min(1,((pixel[0]-p[0])*dx+(pixel[1]-p[1])*dy)/length2))
                distance=math.hypot(pixel[0]-p[0]-t*dx,pixel[1]-p[1]-t*dy)
                if distance<=5:
                    candidates.append((distance,(path["path_order"],number)))
        candidates.sort()
        if not candidates or (len(candidates)>1 and candidates[1][0]-candidates[0][0]<2):
            raise Hold("Click one unambiguous straight stroke, away from intersections.")
        selector=candidates[0][1]
        points=_native_line(self.vector,selector)
        if not all(_contains(bounds,p) for p in points):
            raise Hold("The selected stroke crosses the view boundary.")
        return selector,points
