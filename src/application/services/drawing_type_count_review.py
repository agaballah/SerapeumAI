"""Engineer-reviewed type+size schedule to distinct selected door occurrences.

Existing native grid and preview coordinate transform are reused. Display
coordinates are for selection only; all native source ranges and points are
retained in the receipt. A scheduled count is checked, not treated as proof of
physical count. No inferred unique element IDs or scaled geometry.
"""
from collections import Counter,defaultdict
from decimal import Decimal
import math,re
from src.application.services.pdf_preview_selection import PageSelection
from src.application.services.pdf_drawing_source_review import source_frame
from src.application.services.drawing_schedule_review import reconcile,_strokes,_box,_bbox,_contains
from src.application.services.drawing_note_review import _oriented_labels
from src.application.services.drawing_quantity_inputs import _explicit_dimension_mm

LAYOUT="DISPLAY_TYPE_COUNT_V1"

class DisplayFrame:
    def __init__(self,vector,text):
        p=vector["page_frame"];self.original=p;self.a,self.b,self.c,self.d=p["box"]
        w,h=self.c-self.a,self.d-self.b;rot=p["rotation"]
        if not w>0 or not h>0 or rot not in (0,90,180,270):raise ValueError("Exact declared page display frame required.")
        self.dw,self.dh=(h,w) if rot in (90,270) else (w,h)
        # Existing preview transform operates on unrotated top-down points.
        self.preview=PageSelection({},(self.dw,self.dh),preview_frame={"page_box":[0,0,w,h],"rotation_degrees":rot})
        self.box=[0,0,self.dw,self.dh]
        for xy in ((self.a,self.b),(self.a,self.d),(self.c,self.b),(self.c,self.d)):
            if math.dist(xy,self.source_point(*self.display_point(*xy)))>1e-8:raise ValueError("Page display transform roundtrip failed.")
        self.vector={**vector,"page_frame":{"box":self.box,"rotation":0,"size":[self.dw,self.dh]},"paths":[{**p,"points":[[i,k,*self.display_point(x,y),close] for i,k,x,y,close in p["points"]]} for p in vector["paths"]]}
        self.text={**text,"characters":[{**ch,"bbox_user_points":self.display_box(ch["bbox_user_points"])} if ch.get("bbox_user_points") else ch for ch in text["characters"]]}
    def display_point(self,x,y):
        u,z=self.preview.screen((x-self.a,self.d-y));return [u,self.dh-z]
    def source_point(self,x,y):
        u,z=self.preview.page((x,self.dh-y));return [self.a+u,self.d-z]
    def display_box(self,b):return _bbox([self.display_point(*b[:2]),self.display_point(*b[2:])])
    def source_box(self,b):return _bbox([self.source_point(*b[:2]),self.source_point(*b[2:])])
    def selected(self,b):return _box(b,self.box)
    def label(self,l):
        return {**l,"display_bbox_points":l["bbox_user_points"],"bbox_user_points":self.source_box(l["bbox_user_points"])}
    def edges(self,items):
        return [{**i,"display_points":i["points"],"points":[self.source_point(*q) for q in i["points"]]} for i in items]
    def receipt(self):return {"coordinate_frame":"PDF_ORIGINAL_USER_SPACE_AND_EXACT_DISPLAY_POINTS","source_page_frame":self.original,"display_frame":{"box":self.box,"rotation":0},"transform":"Existing PageSelection screen/page inverse; display values never calibrated."}

def _header(labels,word):
    if not labels or any(" ".join(l["literal"].upper().split())!=word for l in labels):return False
    a=labels[0]["bbox_user_points"]
    # Co-located repeat paints remain separate glyph spans, but do not
    # manufacture a second column. Different locations are ambiguous.
    return all(max(abs(x-y) for x,y in zip(a,l["bbox_user_points"]))<=1 for l in labels)

def _literal(frame,rect,expected):
    hits=[l for l in _oriented_labels(frame.text["characters"],rect,0,max_groups=10000,max_text=200000) if l["literal"].strip()==expected]
    if len(hits)!=1:raise ValueError("Exact unique selected title/legend label required.")
    return hits[0]

def _tag_inventory(frame,rect,keys):
    # All source literal type+size combinations in the reviewed region;
    # keep exact span, including repeated IDs at different positions.
    from src.application.services.door_workgroup_review import _all_ids
    return _all_ids(frame.text,rect,keys)

def snapshot(db,s):
    from src.application.services.door_workgroup_review import KIND,METHOD,_geometry,_overlaps,_adjacent,_value
    need={"kind","layout_class","schedule","schedule_title","schedule_title_bbox","elevation_page","elevation_views","column_map","reviewed_workgroup","selected_instances","notes"}
    if set(s)!=need or s["kind"]!=KIND or s["layout_class"]!=LAYOUT or s["reviewed_workgroup"]!="EXTERIOR_DOORS" or s["notes"]!=[]:
        raise ValueError("Select complete exterior type-count schedule, plan and four exterior views; this bounded skill does not interpret scope notes.")
    sel=s["schedule"];vid,page,ep=sel["file_version_id"],sel["page"],s["elevation_page"]
    row,pv,pt=source_frame(db,vid,page);pd=DisplayFrame(pv,pt)
    if page==ep:ev,et,ed=pv,pt,pd
    else:_,ev,et=source_frame(db,vid,ep);ed=DisplayFrame(ev,et)
    schedule=reconcile(db,sel,_validated_frame=(row,pd.vector,pd.text))
    cmap=s["column_map"];roles={"type":"OPERATION","size_code":"SIZE","width":"WIDTH","height":"HEIGHT","count":"COUNT"}
    # Selected type key heading can also be explicitly equivalent "TYPE",
    # but never infer width/height from the size code.
    heads=schedule["column_header_labels"]
    if not isinstance(cmap,dict) or set(cmap)!=set(roles) or len(set(cmap.values()))!=5 or any(type(x) is not int or not 0<=x<len(heads) for x in cmap.values()) or sel["id_column"]!=cmap["type"]:
        raise ValueError("Select all five authored type, size code, width, height and count columns.")
    for k,word in roles.items():
        if not _header(heads[cmap[k]],word) and not (k=="type" and _header(heads[cmap[k]],"TYPE")):raise ValueError("Selected exact heading incompatible with type-count procedure: "+k)
    title= s["schedule_title"];title_box=pd.selected(s["schedule_title_bbox"])
    if not isinstance(title,str) or "DOOR SCHEDULE" not in title.upper():raise ValueError("Exact authored door schedule title required.")
    title_loc=_literal(pd,title_box,title)
    header=pd.selected(sel["header_bbox"])
    if not _adjacent(header,title_box):raise ValueError("Title must be bound to selected schedule header.")
    plan_view=pd.selected(sel["view_bbox"]);viewboxes={};captions={}
    views=s["elevation_views"]
    if not isinstance(views,list) or len(views)!=4 or len({x["name"] for x in views})!=4:raise ValueError("Select all four exterior views.")
    for v in views:
        if set(v)!={"name","caption","bbox"} or not re.fullmatch(r"(NORTH|SOUTH|EAST|WEST) ELEVATION",v["name"],re.I) or "ELEVATION" not in v["caption"].upper() or v["name"].split()[0] not in v["caption"].upper():raise ValueError("Select literal cardinal view caption.")
        b=ed.selected(v["bbox"])
        if any(_overlaps(b,x) for x in viewboxes.values()) or (page==ep and any(_overlaps(b,pd.selected(sel[k])) for k in ("view_bbox","table_body_bbox","header_bbox"))):raise ValueError("Selected drawing view regions overlap.")
        viewboxes[v["name"]]=b;captions[v["name"]]=ed.label(_literal(ed,b,v["caption"]))
    register={};common={"source_path":row["source_path"],"file_version_id":vid,"source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],"classification":"SELECTED_DRAWING_TYPE_COUNT_REVIEW_ONLY"};inputs=[]
    def add(field,p,loc,quote):
        inputs.append({**common,"field":field,"location":f"Physical page {p} | {loc}","quote":quote})
    add("Schedule title",page,f"native chars {title_loc['source_char_range']} | original bbox {pd.source_box(title_loc['bbox_user_points'])}",title)
    for name,cap in captions.items():add("Exterior view "+name,ep,f"native chars {cap['source_char_range']} | original bbox {cap['bbox_user_points']}",cap["literal"])
    # All schedule cells and original source glyph ranges remain visible,
    # including unused notes/fields and overprinted header glyphs.
    for q in schedule["rows"]:
        literal=[c["literal"] for c in q["cells"]];typ=literal[cmap["type"]];size=literal[cmap["size_code"]]
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,30}",typ) or not re.fullmatch(r"[A-Za-z0-9._-]{1,30}",size):raise ValueError("Ambiguous authored type or size code.")
        key=typ+" "+size
        if key in register:raise ValueError("Duplicate schedule type and size key.")
        count=literal[cmap["count"]]
        if not re.fullmatch(r"[1-9][0-9]{0,2}",count):raise ValueError("Explicit positive authored count required.")
        width=_explicit_dimension_mm(literal[cmap["width"]]);height=_explicit_dimension_mm(literal[cmap["height"]])
        cells=[{**c,"display_bbox_points":c["bbox_user_points"],"bbox_user_points":pd.source_box(c["bbox_user_points"]),"labels":[pd.label(l) for l in c["labels"]]} for c in q["cells"]]
        register[key]={"type_code":typ,"size_code":size,"authored_count":int(count),"width_mm":_value(width),"height_mm":_value(height),"nominal_area_per_occurrence_m2":_value(width*height/Decimal(1000000)),"schedule_cells":cells,"qualified_count":0,"selected_count":0,"plan_tag_locations":[],"elevation_tag_locations":[],"status":"HOLD_OCCURRENCE_RECONCILIATION"}
        add("Schedule "+key,page,f"original cell boxes {[c['bbox_user_points'] for c in cells]} | chars {[[l['source_char_range'] for l in c['labels']] for c in cells]}"," | ".join(literal))
    if sum(z["authored_count"] for z in register.values())>100:raise ValueError("Select bounded complete workgroup (at most 100 authored occurrences).")
    plan_tags=defaultdict(list);elev_tags=defaultdict(list)
    for l in _tag_inventory(pd,plan_view,register):plan_tags[l["literal"].strip()].append(l)
    for name,b in viewboxes.items():
        for l in _tag_inventory(ed,b,register):elev_tags[l["literal"].strip()].append({**l,"view":name})
    ps=list(_strokes(pd.vector["paths"]));es=list(_strokes(ed.vector["paths"]))
    used_plan=set();used_elev=set();used_p=[];used_e=[];outputs=[];instances=s["selected_instances"]
    if not isinstance(instances,list) or len(instances)>100:raise ValueError("Select bounded explicit occurrences.")
    for n,ins in enumerate(instances):
        if not isinstance(ins,dict) or set(ins)!={"type_code","size_code","view","plan_bbox","plan_tag_bbox","plan_strokes","elevation_bbox","elevation_tag_bbox","elevation_strokes"}:raise ValueError("Explicit physical occurrence evidence required.")
        key=ins["type_code"]+" "+ins["size_code"]
        if key not in register:raise ValueError("Selected occurrence type+size not in current schedule.")
        source=register[key];source["selected_count"]+=1
        record={"id":f"{key} | selected occurrence {n+1}","source_review_index":n+1,"type":source["type_code"],"size_literal":source["size_code"],"count":None,"width_mm":None,"height_mm":None,"nominal_face_area_m2":None,"status":"HOLD_PHYSICAL_OCCURRENCE","hold":None,"geometry":None}
        try:
            pl=pd.selected(ins["plan_bbox"]);el=ed.selected(ins["elevation_bbox"]);ptag=pd.selected(ins["plan_tag_bbox"]);etag=ed.selected(ins["elevation_tag_bbox"]);view=ins["view"]
            if view not in viewboxes or not _contains(plan_view,pl,.15) or not _contains(viewboxes[view],el,.15) or not _contains(plan_view,ptag,.15) or not _contains(viewboxes[view],etag,.15) or any(_overlaps(pl,b) for b in used_p) or any(_overlaps(el,b) for b in used_e):raise ValueError("Selected physical or tag region is outside view or overlaps another occurrence.")
            a=[l for l in plan_tags[key] if _contains(ptag,l["bbox_user_points"],.15)];b=[l for l in elev_tags[key] if l["view"]==view and _contains(etag,l["bbox_user_points"],.15)]
            if len(a)!=1 or len(b)!=1:raise ValueError("Select one exact matching authored type+size tag per physical view.")
            a,b=a[0],b[0];ia=tuple(a["source_char_range"]);ib=tuple(b["source_char_range"])
            if ia in used_plan or ib in used_elev or not _adjacent(pl,a["bbox_user_points"]) or not _adjacent(el,b["bbox_user_points"]):raise ValueError("Repeated source tag selection or nonadjacent tag.")
            pg=_geometry(ps,ins["plan_strokes"]);eg=_geometry(es,ins["elevation_strokes"])
            if len(pg)<2 or len(eg)<4 or any(not _contains(pl,_bbox(z["points"]),.15) for z in pg) or any(not _contains(el,_bbox(z["points"]),.15) for z in eg) or sum(abs(z["points"][0][0]-z["points"][1][0])<=.15 for z in eg)<2 or sum(abs(z["points"][0][1]-z["points"][1][1])<=.15 for z in eg)<2:raise ValueError("Selected actual source geometry incomplete or outside reviewed region.")
            used_plan.add(ia);used_elev.add(ib);used_p.append(pl);used_e.append(el);source["qualified_count"]+=1
            record.update(count=1,width_mm=source["width_mm"],height_mm=source["height_mm"],nominal_face_area_m2=source["nominal_area_per_occurrence_m2"],status="SELECTED_TYPE_OCCURRENCE_NOMINAL_REVIEW_ONLY",
                geometry={"plan_bbox_user_points":pd.source_box(pl),"plan_display_bbox_points":pl,"plan_strokes":pd.edges(pg),"plan_tag":pd.label(a),"elevation_bbox_user_points":ed.source_box(el),"elevation_display_bbox_points":el,"elevation_sides":ed.edges(eg),"elevation_tag":ed.label(b),"elevation_page":ep,"elevation_view":view,"elevation_geometry_scope":"SELECTED_SOURCE_REGION_NOT_A_CLOSED_OR_MEASURED_BOUNDARY"})
            add("Selected plan "+record["id"],page,f"native chars {ia} | original region {pd.source_box(pl)} | source strokes {ins['plan_strokes']}",a["literal"])
            add("Selected elevation "+record["id"],ep,f"native chars {ib} | original region {ed.source_box(el)} | source strokes {ins['elevation_strokes']}",b["literal"])
        except (ValueError,TypeError,KeyError,ArithmeticError) as exc:record["hold"]=str(exc)
        outputs.append(record)
    for key,z in register.items():
        z["plan_tag_locations"]=[pd.label(l) for l in plan_tags[key]]
        z["elevation_tag_locations"]=[ed.label(l) for l in elev_tags[key]]
        if z["authored_count"]==len(z["plan_tag_locations"])==len(z["elevation_tag_locations"])==z["qualified_count"]==z["selected_count"]:z["status"]="AUTHORED_COUNT_AND_DISTINCT_SELECTED_OCCURRENCES_REVIEW_ONLY"
    complete=all(z["status"]=="AUTHORED_COUNT_AND_DISTINCT_SELECTED_OCCURRENCES_REVIEW_ONLY" for z in register.values())
    subtotal=sum((Decimal(x["nominal_face_area_m2"]) for x in outputs if x["count"]==1),Decimal(0));expected=sum(z["authored_count"] for z in register.values());qualified=sum(x["count"]==1 for x in outputs)
    return inputs,{"comparison_scope":METHOD,"layout_class":LAYOUT,"reviewed_workgroup":"EXTERIOR_DOORS","row_register":outputs,"type_schedule_register":list(register.values()),"reviewed_schedule_rows":len(register),"reviewed_exterior_scope_rows":expected,"qualified_selected_count":qualified,"complete_selected_workgroup_review":complete,"nominal_face_area_m2_subtotal":_value(subtotal),"whole_selected_nominal_face_area_m2":_value(subtotal) if complete else None,"scope_notes":[],"operator_review":[],"other_enclosed_plan_labels":[],"elevation_view_captions":captions,"schedule_title_source_locator":pd.label(title_loc),"header_source_locations":[[pd.label(l) for l in col] for col in heads],"source_manifests":{"plan_text":pt["manifest"]["chunk_set_sha256"],"plan_vector":pv["chunk_set_sha256"],"elevation_text":et["manifest"]["chunk_set_sha256"],"elevation_vector":ev["chunk_set_sha256"]},"source_display_frames":{"plan":pd.receipt(),"elevation":ed.receipt()},"holds":["Engineer-reviewed selected complete exterior workgroup only. Existing/unselected elements are not automatically classified or included. Type code is not a unique source element ID; selected review indices are not design IDs.","Nominal authored W×H and independently reviewed occurrences only; no scale, measured closed geometry, rough openings, cost, payment or approval.","All required type-count, plan tag, elevation tag and reviewed occurrence totals must match. Any mismatch holds the whole quantity; check exact source and engineering applicability."],"can_govern_truth":False}
