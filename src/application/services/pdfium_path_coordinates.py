"""Exact-run projection of raw PDFium path points into PDF default user space.

Projection records source coordinates, not visible ink, semantic CAD objects,
drawing scale or measured engineering quantities. Object-local raw evidence
remains authoritative; parent form matrices are composed, clipping stays explicit.
"""
from __future__ import annotations
import math

from src.application.services.pdfium_raw_vector_review import read_page
from src.engine.extractors.pdfium_vector_evidence import MAX_PAGE_OBJECTS, MAX_PAGE_SEGMENTS

SCHEMA="pdfium-path-coordinates/v1"
IDENTITY=(1.,0.,0.,1.,0.,0.)


def affine(value):
    if not isinstance(value,(list,tuple)) or len(value)!=6 or any(type(v) not in (int,float) or not math.isfinite(v) for v in value):
        raise ValueError("INVALID_OBJECT_MATRIX")
    return tuple(float(v) for v in value)


def compose(parent,child):
    """Column-vector parent-after-child composition."""
    a,b,c,d,e,f=affine(parent);A,B,C,D,E,F=affine(child)
    return affine((a*A+c*B,b*A+d*B,a*C+c*D,b*C+d*D,a*E+c*F+e,b*E+d*F+f))


def transform(matrix,x,y):
    a,b,c,d,e,f=matrix
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in (x,y)):raise ValueError("INVALID_PATH_COORDINATE")
    pt=(a*x+c*y+e,b*x+d*y+f)
    if not all(math.isfinite(v) for v in pt):raise ValueError("NONFINITE_PROJECTED_POINT")
    return list(pt)


def project_verified_page(review):
    """Project every path occurrence from a complete, verified raw page.

    Caller must provide the exact read_page() output (or test fixture). Do not
    substitute normalized points for the version-bound raw chunks.
    """
    base={"schema":SCHEMA,"use":"SOURCE_REVIEW_ONLY","coordinate_frame":"pdf_default_user_space_unrotated","visibility":"NOT_CERTIFIED","calibration":"UNVERIFIED"}
    if review.get("status")!="RAW_VECTOR_CAPTURED":return {**base,"status":"HOLD","reason":review.get("reason","RAW_SOURCE_NOT_COMPLETE")}
    try:
        m=review["manifest"];paths={};forms={};parts={};frame=None;total=0
        for ch in review["chunks"]:
            for row in ch["records"]:
                kind=row["kind"];loc=row["occurrence"]
                if kind=="page_frame":
                    if frame is not None:raise ValueError("DUPLICATE_PAGE_FRAME")
                    frame=row
                elif kind in ("path","form"):
                    if not isinstance(loc,str) or len(loc)>1024 or not all(v.isdecimal() for v in loc.split("/")) or loc in paths or loc in forms:
                        raise ValueError("INVALID_OR_DUPLICATE_OCCURRENCE")
                    (paths if kind=="path" else forms)[loc]=row
                    if len(paths)+len(forms)>MAX_PAGE_OBJECTS:raise ValueError("OBJECT_BUDGET")
                elif kind=="path_segments":
                    seq=parts.setdefault(loc,[])
                    if row["start"]!=len(seq):raise ValueError("NONCONTIGUOUS_PATH_SEGMENTS")
                    seg=row["segments"]
                    if not isinstance(seg,list) or not seg:raise ValueError("EMPTY_PATH_SEGMENTS")
                    total+=len(seg)
                    if total>MAX_PAGE_SEGMENTS:raise ValueError("SEGMENT_BUDGET")
                    seq.extend(seg)
        if frame is None or len(paths)!=m["counts"]["paths"] or len(forms)!=m["counts"]["forms"] or total!=m["counts"]["path_segments"] or not set(parts).issubset(paths) or any(loc not in parts and path.get("segment_count")!=0 for loc,path in paths.items()):
            raise ValueError("INCOMPLETE_PATH_INVENTORY")
        cached={}
        def form_matrix(loc):
            if loc in cached:return cached[loc]
            row=forms.get(loc)
            if not row:raise ValueError("MISSING_PARENT_FORM")
            parent=loc.rpartition("/")[0]
            mat=compose(form_matrix(parent),row["matrix"]) if parent else affine(row["matrix"])
            cached[loc]=mat;return mat
        out=[]
        for loc,path in paths.items():
            parent=loc.rpartition("/")[0]
            mat=compose(form_matrix(parent),path["matrix"]) if parent else affine(path["matrix"])
            seq=parts.get(loc,[])
            if len(seq)!=path["segment_count"]:raise ValueError("PATH_SEGMENT_COUNT_MISMATCH")
            source_clip=path.get("clip_paths")
            if type(source_clip) is not int:raise ValueError("INVALID_CLIP_STATUS")
            ancestor_clips=[];anc=parent
            while anc:
                n=forms[anc].get("clip_paths")
                if type(n) is not int:raise ValueError("INVALID_ANCESTOR_CLIP_STATUS")
                ancestor_clips.append({"occurrence":anc,"exposed_clip_paths":n});anc=anc.rpartition("/")[0]
            points=[];bezier_count=0
            for i,entry in enumerate(seq):
                if not isinstance(entry,list) or len(entry)!=5:raise ValueError("INVALID_PATH_SEGMENT")
                idx,kind,x,y,close=entry
                if type(idx) is not int or idx!=i or type(kind) is not int or kind not in (0,1,2) or type(close) is not bool:raise ValueError("INVALID_PATH_SEGMENT")
                if i==0 and kind!=2:raise ValueError("PATH_START_NOT_MOVE")
                if kind==1:bezier_count+=1
                else:
                    if bezier_count%3:raise ValueError("INCOMPLETE_CUBIC")
                    bezier_count=0
                if close and kind==1 and bezier_count%3:raise ValueError("INCOMPLETE_CLOSED_CUBIC")
                points.append([idx,kind,*transform(mat,x,y),close])
            if bezier_count%3:raise ValueError("INCOMPLETE_CUBIC")
            out.append({"source_occurrence":loc,"object_matrix_in_pdf_space":list(mat),"points":points,
                        "stroke":path["stroke"],"fill_mode":path["fill_mode"],"local_stroke_width":path.get("width"),
                        "local_dash":path.get("dash"),"local_dash_phase":path.get("dash_phase"),
                        "exposed_clip_paths":source_clip,"ancestor_form_clip_counts":ancestor_clips,
                        "visibility":"EXPLICIT_CLIP_REVIEW_REQUIRED" if source_clip>0 or any(c["exposed_clip_paths"]>0 for c in ancestor_clips) else "CLIPPING_NOT_CERTIFIED"})
        return {**base,"status":"PROJECTED_SOURCE_PATHS","source_sha256":m["source_sha256"],"page_no":m["page_no"],
                "chunk_set_sha256":m["chunk_set_sha256"],"page_frame":{k:frame[k] for k in ("box","rotation","size")},
                "path_count":len(out),"segment_count":total,"paths":out}
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError) as exc:
        return {**base,"status":"HOLD","reason":str(exc)[:200]}


def read_projected_page(db,file_version_id,page_no):
    """Read exact restored raw evidence; project source points on demand."""
    return project_verified_page(read_page(db,file_version_id,page_no))
