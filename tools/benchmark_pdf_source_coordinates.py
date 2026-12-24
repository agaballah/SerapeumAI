"""Independently compare transformed PDF path points, not engineering meanings.

The oracle decodes original PDF paint operands using pypdf, with an
independent homogeneous matrix arithmetic implementation. No PDFium
coordinates are used to establish expected source paths. Only pages without
forms are selected for this oracle. Explicit clip operations are inventoried separately; geometry is not visibility. Exact path order,
command type, closure and point coordinates are compared within 0.001 pt.
"""
from __future__ import annotations
import argparse,hashlib,json,sqlite3,math
from pathlib import Path
from types import SimpleNamespace
from pypdf import PdfReader
from src.application.services.pdfium_raw_vector_review import read_page
from src.application.services.pdfium_path_coordinates import project_verified_page

PAINT={b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*"}
TOL=.001

def original_paths(page,clip_oracle=None):
    import numpy as np
    matrix=np.eye(3);saved=[];sub=None;current=None;seq=[];expected=[]
    def pt(x,y):return (matrix@np.array([float(x),float(y),1.]))[:2].tolist()
    def append(kind,p,close=False):seq.append([len(seq),kind,*p,close])
    def close_path():
        nonlocal current
        if current is None or sub is None:raise ValueError("No source subpath")
        if current==sub:seq[-1][-1]=True
        else:append(0,sub,True)
        current=sub
    for vals,op in page.get_contents().operations:
        if op==b"q":saved.append(matrix.copy())
        elif op==b"Q":matrix=saved.pop()
        elif op==b"cm":
            a,b,c,d,e,f=map(float,vals)
            matrix=matrix@np.array([[a,c,e],[b,d,f],[0.,0.,1.]])
        elif op==b"m":
            current=pt(*vals);sub=current;append(2,current)
        elif op==b"l":
            current=pt(*vals);append(0,current)
        elif op in (b"c",b"v",b"y"):
            if current is None:raise ValueError("No source cubic start")
            if op==b"c":c1=pt(*vals[:2]);c2=pt(*vals[2:4]);end=pt(*vals[4:6])
            elif op==b"v":c1=current;c2=pt(*vals[:2]);end=pt(*vals[2:4])
            else:c1=pt(*vals[:2]);end=pt(*vals[2:4]);c2=end
            for p in (c1,c2,end):append(1,p)
            current=end
        elif op==b"re":
            x,y,w,h=map(float,vals)
            sub=pt(x,y);append(2,sub)
            for p in (pt(x+w,y),pt(x+w,y+h),pt(x,y+h)):append(0,p)
            current=pt(x,y+h);close_path()
        elif op==b"h":close_path()
        elif op in PAINT:
            if op in (b"s",b"b",b"b*"):close_path()
            expected.append({"paint":op.decode(),"stroke":op in (b"S",b"s",b"B",b"B*",b"b",b"b*"),
                "fill_mode":1 if op in (b"f*",b"B*",b"b*") else 2 if op in (b"f",b"F",b"B",b"b") else 0,
                "points":seq})
            seq=[];current=None;sub=None
        elif op==b"n":seq=[];current=None;sub=None
        elif op in (b"W",b"W*"):
            # Clip geometry is kept separately; no assumption about the
            # geometry that remains visible after clip application.
            if clip_oracle is not None:clip_oracle.append({"rule":op.decode(),"points":[list(p) for p in seq]})
        elif op in (b"Do",b"INLINE IMAGE"):raise ValueError("This independent oracle excludes form/image source content")
    if saved or seq:raise ValueError("Unbalanced native source")
    return expected


def compare(expected,observed):
    # PDFium occurrence path order must agree with original paint order for
    # this source lane. Do not union or count nearby unrelated points.
    rows=observed["paths"];issues=[];correct_paths=correct_points=0;max_error=0.;point_expected=sum(len(p["points"]) for p in expected)
    for i in range(max(len(rows),len(expected))):
        if i>=len(rows) or i>=len(expected):
            issues.append({"path_index":i,"issue":"UNMATCHED_PAINT"});continue
        exp=expected[i];obs=rows[i]
        a,b=exp["points"],obs["points"];ok=len(a)==len(b) and exp["stroke"]==obs["stroke"] and exp["fill_mode"]==obs["fill_mode"]
        misses=[]
        for j,(p,q) in enumerate(zip(a,b)):
            err=math.dist(p[2:4],q[2:4]);max_error=max(max_error,err)
            if p[:2]!=q[:2] or p[4]!=q[4] or err>TOL:
                ok=False;misses.append({"index":j,"expected":p,"observed":q,"error_pt":err})
            else:correct_points+=1
        if ok:correct_paths+=1
        else:issues.append({"path_index":i,"occurrence":obs["source_occurrence"],"expected_count":len(a),"observed_count":len(b),"expected_paint":exp["paint"],"observed_fill_mode":obs["fill_mode"],"point_mismatches":misses[:12]})
    return {"expected_paths":len(expected),"observed_paths":len(rows),"correct_paths":correct_paths,"path_recall_pct":100*correct_paths/len(expected),"path_precision_pct":100*correct_paths/len(rows),
            "expected_points":point_expected,"observed_points":sum(len(p["points"]) for p in rows),"correct_aligned_points":correct_points,"max_aligned_coordinate_error_pt":max_error,"tolerance_pt":TOL,"issues":issues}


def compare_root_clip_geometry(expected,raw):
    """Direct top-level clip points observed, no object visibility claim."""
    observed={}
    for chunk in raw["chunks"]:
        for row in chunk["records"]:
            if row["kind"]!="clip_segments":continue
            loc=row["occurrence"]
            if "/" in loc:raise ValueError("Nested form clip coordinate frame not qualified")
            parts=observed.setdefault(loc,[])
            if row["start"]!=len(parts):raise ValueError("Noncontiguous raw clip segments")
            parts.extend(row["segments"])
    # Clip shapes may be repeated by the reader; occurrence ordering is
    # compared as source-observed on this qualified source, not unioned.
    rows=list(observed.items());correct=0;max_error=0.;issues=[]
    for i,(a,(loc,b)) in enumerate(zip(expected,rows)):
        ps=a["points"]
        errors=[math.dist(x[2:4],y[2:4]) for x,y in zip(ps,b)]
        error=max(errors,default=0.);max_error=max(max_error,error)
        if len(ps)==len(b) and all(x[:2]==y[:2] and x[4]==y[4] for x,y in zip(ps,b)) and error<=TOL:
            correct+=1
        else:issues.append({"index":i,"occurrence":loc,"expected":a,"observed":b,"max_error_pt":error})
    return {"expected_clip_operators":len(expected),"observed_clip_occurrences":len(rows),"correct_aligned_clip_shapes":correct,
            "max_aligned_coordinate_error_pt":max_error,"issues":issues,"visibility_not_qualified":True,
            "missing_or_extra":abs(len(expected)-len(rows))}

def score(source,work):
    sha=hashlib.sha256(source.read_bytes()).hexdigest()
    op=next(o for o in json.loads((work/"operation-results.json").read_text()) if o["file"]==source.name)
    assert op["expected_sha256"]==sha and op["archive_exact"] and op["independent_restore_exact"] and op["observations"]["pdf_page_backend"]=="pdfium"
    project=next(p for p in work.glob("project_*_"+source.stem) if not p.name.endswith("__original"))
    dbpath=next(project.rglob("*.sqlite3"));con=sqlite3.connect(dbpath);con.row_factory=sqlite3.Row
    try:
        assert con.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not con.execute("pragma foreign_key_check").fetchall()
        db=SimpleNamespace(execute=con.execute,root_dir=str(dbpath.parent),project_id=project.name)
        vid=con.execute("select file_version_id from file_versions where sha256=?",(sha,)).fetchone()[0]
        reader=PdfReader(source);results=[]
        for n,page in enumerate(reader.pages,1):
            raw=read_page(db,vid,n)
            projected=project_verified_page(raw)
            assert projected["status"]=="PROJECTED_SOURCE_PATHS",projected.get("reason")
            clips=[];r=compare(original_paths(page,clips),projected)
            r["clip_geometry"]=compare_root_clip_geometry(clips,raw)
            results.append({"page":n,"source_frame":projected["page_frame"],"chunk_set_sha256":projected["chunk_set_sha256"],**r})
        return {"scope":"Exact independently restored raw PDFium paths projected to unrotated PDF default user space, original pypdf paint stream point-by-point. Source geometry only; no visible clipping or engineering measurement authority.","source_file":source.name,"source_sha256":sha,"operation":op,"pages":results}
    finally:con.close()

if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--source",type=Path,required=True);a.add_argument("--work",type=Path,required=True);a.add_argument("--output",type=Path,required=True);q=a.parse_args()
    r=score(q.source,q.work);q.output.write_text(json.dumps(r,indent=2)+"\n")
    print([(x["page"],x["correct_paths"],x["expected_paths"],x["correct_aligned_points"],x["expected_points"],x["max_aligned_coordinate_error_pt"]) for x in r["pages"]])
