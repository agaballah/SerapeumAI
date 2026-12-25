"""Actual publisher whole-sheet candidate evaluation, no scale/semantic approval.
Separate source-label and selected-edge witnesses from automatic room claims.
RoomGraph is an evaluation dependency only, never imported by the application.
"""
import json,re,hashlib,math,itertools
from pathlib import Path
from types import SimpleNamespace
from src.engine.extractors.pdfium_vector_evidence import capture_page,MAX_PAGE_BYTES
from src.engine.extractors.pdfium_text_evidence import capture_page_text,MAX_PAGE_BYTES as TEXT_BYTES
from src.application.services.pdfium_path_coordinates import project_verified_page
from src.analysis_engine.geometry_rules import parallel_edge_metrics

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def contains(ring,p):
    x,y=p;hit=False
    for (a,b),(c,d) in zip(ring,ring[1:]+ring[:1]):
        if (b>y)!=(d>y) and x<(c-a)*(y-b)/(d-b)+a:hit=not hit
    return hit
def point_segment_dist(p,a,b):
    d=math.dist(a,b)
    if not d:return math.dist(p,a)
    t=max(0,min(1,((p[0]-a[0])*(b[0]-a[0])+(p[1]-a[1])*(b[1]-a[1]))/d**2))
    return math.dist(p,(a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])))
def candidate_score(d,ref):
    mm=d["scale"]["mm_per_pt"];fac=.72*mm
    def point(x,y):return (x*fac,(792-y*.72)*mm)
    labels=[]
    for name,x,y in ref["labels"]:
        matches=[r["id"] for r in d["rooms"] if " ".join(str(r.get("name") or "").upper().split())==name and contains(r["polygon_mm"],point(x,y))]
        labels.append({"label":name,"match_ids":matches})
    doors=[];used=set()
    for name,x,y in ref["doors"]:
        matches=sorted((math.dist(point(x,y),o["centre_mm"])/mm,o["id"]) for o in d["openings"] if o["kind"]=="door" and o["centre_mm"] and o["id"] not in used)
        near=matches[0] if matches and matches[0][0]<=14.4 else None
        if near:used.add(near[1])
        doors.append({"manual_selected_door":name,"match":near})
    walls=[]
    for name,x,y in ref["walls"]:
        matches=[w["id"] for w in d["walls"] if point_segment_dist(point(x,y),w["start_mm"],w["end_mm"])/mm<2]
        walls.append({"manual_selected_pair_position":name,"candidate_count_near_position":len(matches)})
    return {"scale":d["scale"],"summary":d["summary"],"correct_located_room_labels":sum(bool(r["match_ids"]) for r in labels),"expected_named_zones":len(labels),
            "room_label_checks":labels,"selected_door_candidates_located":len(used),"selected_door_witnesses":len(doors),"door_checks":doors,"wall_centrelines_near_selected_positions":sum(bool(r["candidate_count_near_position"]) for r in walls),"wall_checks":walls,
            "warnings_count":len(d["warnings"]),"authority":"DIAGNOSTIC_ONLY_NO_MEASUREMENT"}
def baseline(page,ref,sha256):
    wrap=SimpleNamespace(_page=page,rotation=page.get_rotation())
    tm,records,_=capture_page_text(wrap,sha256,ref["page"],"fixture",0,TEXT_BYTES)
    assert tm["status"]=="NATIVE_TEXT_CAPTURED"
    chars=[c for r in records for c in r["data"]["raw"]["records"]];txt="".join(c["text"] or "\0" for c in chars)
    labels=[]
    for name,x,y in ref["labels"]:
        candidates=[]
        for m in re.finditer(r"(?<!\w)"+r"\s+".join(map(re.escape,name.split()))+r"(?!\w)",txt,re.I):
            cc=[c for c in chars[m.start():m.end()] if c["text"] and not c["text"].isspace()]
            if not cc or any(c["pdfium_generated_flag"]!=0 or c["unicode_map_error_flag"]!=0 or not c["bbox_user_points"] for c in cc):continue
            boxes=[c["bbox_user_points"] for c in cc];b=[min(t[0] for t in boxes),min(t[1] for t in boxes),max(t[2] for t in boxes),max(t[3] for t in boxes)]
            d=math.dist(((b[0]+b[2])/2,(b[1]+b[3])/2),(x*.72,792-y*.72))
            if d<8:candidates.append({"native_char_range":[m.start(),m.end()],"bbox_pdf_user_points":b,"distance_to_render_oracle_pt":d})
        labels.append({"label":name,"matches":candidates})
    vm,records,_=capture_page(wrap,sha256,ref["page"],"fixture",0,MAX_PAGE_BYTES);assert vm["status"]=="RAW_VECTOR_CAPTURED"
    projected=project_verified_page({"status":"RAW_VECTOR_CAPTURED","manifest":vm,"chunks":[r["data"]["raw"] for r in records]})
    assert projected["status"]=="PROJECTED_SOURCE_PATHS"
    # Diagnostic selected-position baseline, using existing source pairs in PDF
    # page points only. Unit factor 1 is coordinate-only; never emit mm.
    lines=[]
    for q in projected["paths"]:
        if not q["stroke"] or q["fill_mode"] or q["exposed_clip_paths"]>0:continue
        prev=None
        for i,k,x,y,c in q["points"]:
            pt=(x,792-y)
            if k==2:prev=pt
            elif k==0 and prev:
                if math.dist(prev,pt)>=15 and (abs(prev[0]-pt[0])<.02 or abs(prev[1]-pt[1])<.02):
                    lines.append({"occurrence":q["source_occurrence"],"segment":i,"points":[prev,pt]})
                prev=pt
            else:prev=None
    walls=[]
    for name,x,y in ref["walls"]:
        x*=.72;y*=.72;vertical="west" in name or "east" in name or "side" in name or "main/" in name
        opts=[]
        for line in lines:
            a,b=line["points"];axis=abs(a[0]-b[0])<.02;perp=a[0] if axis else a[1];along=y if axis else x
            if axis==vertical and abs(perp-(x if axis else y))<10 and min(a[1 if axis else 0],b[1 if axis else 0])<along<max(a[1 if axis else 0],b[1 if axis else 0]):opts.append(line)
        pairs=[]
        for a,b in itertools.combinations(opts,2):
            g=parallel_edge_metrics(*a["points"],*b["points"],1,15)
            if g and 2<=g["separation_mm"]<=15 and g["overlap_mm"]>=15:
                cen=(a["points"][0][0]+b["points"][0][0])/2 if vertical else (a["points"][0][1]+b["points"][0][1])/2
                d=abs(cen-(x if vertical else y))
                if d<2:pairs.append({"distance_to_selected_midpoint_pt":d,"separation_page_pt":g["separation_mm"],"overlap_page_pt":g["overlap_mm"],"source_edges":[a,b]})
        walls.append({"manual_selected_wall_position":name,"source_pair_candidates":sorted(pairs,key=lambda r:r["distance_to_selected_midpoint_pt"])[:3]})
    return {"located_exact_labels":sum(len(r["matches"])==1 for r in labels),"label_checks":labels,"selected_positions_with_source_pairs":sum(bool(r["source_pair_candidates"]) for r in walls),"wall_checks":walls,"source_path_count":vm["counts"]["paths"],"text_manifest_sha":tm["chunk_set_sha256"],"vector_manifest_sha":vm["chunk_set_sha256"],
            "authority":"UNSCALED_NATIVE_EVIDENCE_SELECTED_POSITIONS_ONLY_NOT_AUTOMATIC_WALLS"}
def main(root,oracle_path,out):
    import pypdfium2
    root=Path(root);oracle=json.loads(Path(oracle_path).read_text());f=root/"source"/"Farmhouse.pdf";assert sha(f)==oracle["source_sha256"]
    doc=pypdfium2.PdfDocument(str(f));results=[]
    try:
        for ref in oracle["pages"]:
            idx=ref["page"]-1;p=doc[idx]
            try:base=baseline(p,ref,oracle["source_sha256"])
            finally:p.close()
            cases={}
            for mode in ("default","nominal"):
                p=root/f"{mode}-{idx}"/"Farmhouse.json"
                cases[mode]=candidate_score(json.loads(p.read_text()),ref) if p.exists() else {"status":"NO_COMPLETED_OUTPUT"}
            results.append({"page":ref["page"],"source_baseline":base,"roomgraph":cases})
    finally:doc.close()
    Path(out).write_text(json.dumps({"oracle":str(Path(oracle_path).name),"source_sha256":oracle["source_sha256"],"pages":results},indent=2)+"\n")
if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("out",type=Path);a=p.parse_args();main(a.root,a.oracle,a.out)
