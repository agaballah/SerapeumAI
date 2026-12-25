"""Version-bound selected PDF/CAD note reconciliation within drawing inspection.

Exact literal agreement is supporting evidence, never proof of shared scope,
revision precedence, leader targets, quantities, or engineering compliance.
"""
import hashlib,json,math,re
from pathlib import Path
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.infra.persistence.original_archive import current_mounted_source_matches,resolve_archive,sha256_file
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.infra.services.document_reader_process import execute_document_review
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository

FACT_TYPE="project.observation.drawing_note_reconciliation"
METHOD="SELECTED_PDF_CAD_LITERAL_NOTE_V1"

def _note_fields(raw):
    typ=raw.get("entity_type")
    if typ=="MULTILEADER":
        if raw.get("multileader_note_status")!="LITERAL_TEXT_REVIEW_ONLY":
            raise ValueError("Selected leader text remains held.")
        note=raw["multileader_note"]
        literal=note["raw_text"];text=note["plain_text"]
    elif typ in ("TEXT","MTEXT"):
        literal=raw.get("raw_text",raw.get("text"));text=raw.get("plain_text",literal)
    else:
        raise ValueError("Select a literal CAD text or multileader note.")
    if not isinstance(literal,str) or not literal.strip() or not isinstance(text,str) or not text.strip() or len(literal)>100000 or len(text)>100000:
        raise ValueError("Selected literal note unavailable.")
    return {k:str(raw[k]) for k in ("handle","entity_type","layer","layout")}|{"raw_text":literal,"plain_text":text}

def read_cad_note_source(path,handle):
    """Called only in fixed protected worker against a disposable source copy."""
    import ezdxf
    from src.engine.extractors.dxf_extractor import DXFExtractor
    doc=ezdxf.readfile(path)
    entity=doc.entitydb.get(handle.upper())
    if entity is None or not entity.is_alive or entity.dxftype() not in ("TEXT","MTEXT","MULTILEADER"):
        raise ValueError("Selected CAD note not found.")
    # Source note must belong to one actual layout, not an unplaced block.
    layouts=[layout for layout in doc.layouts if any(e.dxf.handle==handle.upper() for e in layout)]
    if len(layouts)!=1:raise ValueError("Selected note is not in a unique drawing layout.")
    data=DXFExtractor()._extract_entity(entity,str(path),doc,layouts[0].name)["data"]
    return _note_fields(data)

def _current(db,vid,extensions):
    row=resolve_inspector_version(db,file_version_id=vid)
    if row["registry_project_id"]!=db.project_id or row["file_ext"].lower() not in extensions or not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):
        raise ValueError("Select a current source in this project.")
    if not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(db.project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Current source is not registered.")
    run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
    if not run or run["status"] not in ("SUCCESS","PARTIAL"):raise ValueError("Source intake is incomplete.")
    return row,run,verified_inspector_archive(db,row)

def _oriented_labels(chars,box,rotation,**limits):
    """Use the declared page rotation for grouping; return original boxes."""
    from src.application.services.pdf_drawing_source_review import _labels
    if rotation not in (0,90,180,270):raise ValueError("Unknown PDF page rotation.")
    def turn(point,degrees):
        x,y=point
        return {0:(x,y),90:(y,-x),180:(-x,-y),270:(-y,x)}[degrees]
    def transform(b,degrees):
        points=[turn(p,degrees) for p in (b[:2],b[2:])]
        return [min(p[0] for p in points),min(p[1] for p in points),max(p[0] for p in points),max(p[1] for p in points)]
    oriented=[{**c,"bbox_user_points":transform(c["bbox_user_points"],rotation)} if c.get("bbox_user_points") else c for c in chars]
    labels=_labels(oriented,transform(box,rotation),**limits)
    return [{**r,"bbox_user_points":transform(r["bbox_user_points"],(-rotation)%360)} for r in labels]

def _pdf_note(db,selection):
    from src.application.services.pdfium_raw_text_review import read_page
    if not isinstance(selection,dict) or set(selection)!={"file_version_id","page","region_user_points"}:
        raise ValueError("Select exact PDF version, page and note region.")
    vid,page=selection["file_version_id"],selection["page"]
    row,run,archive=_current(db,vid,{".pdf"})
    stored=read_page(db,vid,page)
    if stored.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Complete native PDF text receipt required.")
    box=selection["region_user_points"]
    frame=stored["manifest"]["page_bbox"]
    if (not isinstance(box,list) or len(box)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) for x in box)
        or not(frame[0]<=box[0]<box[2]<=frame[2] and frame[1]<=box[1]<box[3]<=frame[3] and box[2]-box[0]<=300 and box[3]-box[1]<=300)):
        raise ValueError("Select a small exact note region.")
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
    def stable(m):return {k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
    if stable(stored["manifest"])!=stable(fresh["text_manifest"]):raise ValueError("Stored PDF native characters differ from source.")
    labels=_oriented_labels(stored["characters"],box,stored["manifest"]["rotation"])
    if not labels:raise ValueError("No source native text in selected region.")
    return {"file_version_id":vid,"source_path":row["source_path"],"source_sha256":row["sha256"],
            "page":page,"region_user_points":box,"labels":labels,
            "text_manifest":stored["manifest"]["chunk_set_sha256"],"literal":" ".join(r["literal"] for r in labels)}

def _cad_note(db,vid,handle):
    if not isinstance(handle,str) or not re.fullmatch(r"[0-9A-Fa-f]{1,32}",handle):
        raise ValueError("Exact CAD note handle required.")
    handle=handle.upper()
    row,run,source=_current(db,vid,{".dwg",".dxf"})
    derivative=row["file_ext"].lower()==".dwg"
    digest=row["sha256"]
    if derivative:
        meta=json.loads(run["diagnostics_json"] or "{}")
        if (meta.get("reader")!="acadrust" or meta.get("native_reader_status")!="DERIVATIVE_REVIEW_ONLY"
            or meta.get("original_sha256")!=row["sha256"] or meta.get("identity_kind")!="DERIVATIVE_HANDLE"):
            raise ValueError("Native drawing derivative not verified.")
        digest=meta["derivative_sha256"]
        source=resolve_archive(db.root_dir,digest,meta["derivative_archive_relpath"])
        if not source.is_file() or sha256_file(source)!=digest:raise ValueError("Derivative archive changed.")
        rows=db.execute("SELECT raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND native_or_derivative_id=? AND record_type IN ('dxf_text','dxf_mtext','dxf_multileader') LIMIT 3",(vid,run["run_id"],handle)).fetchall()
        if len(rows)!=1 or rows[0]["derivative_sha256"]!=digest:raise ValueError("Exact derivative note missing or ambiguous.")
    else:
        rows=db.execute("SELECT raw_json FROM cad_text_annotations WHERE file_version_id=? AND handle=? UNION ALL SELECT raw_json FROM cad_entities WHERE file_version_id=? AND handle=? AND entity_type='MULTILEADER'",(vid,handle,vid,handle)).fetchall()
        if len(rows)!=1:raise ValueError("Exact native note missing or ambiguous.")
    stored=_note_fields(json.loads(rows[0]["raw_json"]))
    fresh,_,_=execute_document_review(source,digest,{"kind":"cad_note","handle":handle},suffix=".dxf")
    if stored!=fresh:raise ValueError("Stored CAD note differs from exact source bytes.")
    return {**fresh,"file_version_id":vid,"source_path":row["source_path"],"source_sha256":row["sha256"],
            "read_source_sha256":digest,"identity_kind":"DERIVATIVE_HANDLE" if derivative else "NATIVE_DXF_HANDLE"}

def _normalize(text):return " ".join(text.split())

def resolve_selected_cad(db,name):
    """Resolve an explicitly named file in the active project; no fallback."""
    if not isinstance(name,str) or not name.strip():raise ValueError("Select a named CAD file.")
    selector=name.strip().replace("\\","/").casefold()
    paths=db.execute("SELECT fv.file_version_id,fv.source_path FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 WHERE fr.project_id=? AND lower(fv.file_ext) IN ('.dwg','.dxf')",(db.project_id,)).fetchall()
    matches={r[0] for r in paths if r[1].replace("\\","/").casefold()==selector or ("/" not in selector and r[1].replace("\\","/").rsplit("/",1)[-1].casefold()==selector)}
    if len(matches)!=1:raise ValueError("CAD filename missing or ambiguous in the current project.")
    return next(iter(matches))

def compare_selected(db,pdf_selection,cad_version,cad_handle):
    pdf=_pdf_note(db,pdf_selection);cad=_cad_note(db,cad_version,cad_handle)
    relation="MATCHING_LITERAL_REVIEW_ONLY" if _normalize(pdf["literal"])==_normalize(cad["plain_text"]) else "DIFFERENT_LITERALS_SCOPE_UNRESOLVED"
    return {"status":"REVIEW_ONLY","relation":relation,"pdf":pdf,"cad":cad,
            "shared_element_verified":False,"quantity_approved":False,
            "limitations":"Literal comparison only. Different text is a review hold, not proof of contradiction; matching text does not establish applicability or shared element."}

def _fact(db,r):
    p,c=r["pdf"],r["cad"]
    pl={"page":p["page"],"bbox":p["region_user_points"],"receipt":p}
    cl={"entity_handle":c["handle"],"identity_kind":c["identity_kind"],"receipt":c}
    fid="fact_draw_note_"+hashlib.sha256(canonical([db.project_id,r]).encode()).hexdigest()
    return Fact(fid,db.project_id,FACT_TYPE,"drawing_note",p["literal"],{"versions":[p["file_version_id"],c["file_version_id"]]},
        {"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,r,None,FactStatus.CANDIDATE,1.0,METHOD,
        [FactInput(p["file_version_id"],pl,"deterministic"),FactInput(c["file_version_id"],cl,"deterministic")],db._ts(),db._ts())

def _recompute(db,r):
    p,c=r["pdf"],r["cad"]
    fresh=compare_selected(db,{k:p[k] for k in ("file_version_id","page","region_user_points")},c["file_version_id"],c["handle"])
    if canonical(r)!=canonical(fresh):raise ValueError("Saved drawing-note comparison changed.")
    return fresh

def save_review(db,r):
    f=_fact(db,_recompute(db,r));FactRepository(db).save_facts([f]);return f.fact_id

def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Candidate unavailable.")
        r=_recompute(db,json.loads(fact["value_json"]));f=_fact(db,r)
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        actual={(x[0],canonical(json.loads(x[1])),x[2]) for x in rows}
        wanted={(i.file_version_id,canonical(i.location),i.input_kind) for i in f.inputs}
        if len(rows)!=2 or actual!=wanted or f.fact_id!=fact["fact_id"]:raise ValueError("Source linkage changed.")
        p,c=r["pdf"],r["cad"]
        result.update(status="REVIEW_ONLY",reason=r["relation"],unique_matching_hashes=len({p["source_sha256"],c["source_sha256"]}) if r["relation"]=="MATCHING_LITERAL_REVIEW_ONLY" else 0,
            matches=[{"relation":r["relation"],"file_version_id":p["file_version_id"],"source_path":p["source_path"],"page_no":p["page"],"location_label":f"Page {p['page']} | region {p['region_user_points']}","literal":p["literal"]},
                {"relation":r["relation"],"file_version_id":c["file_version_id"],"source_path":c["source_path"],"page_no":None,"location_label":c["identity_kind"]+" "+c["handle"],"literal":c["plain_text"]}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="DRAWING_NOTE_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def export_review(db,fact_ids):
    """Existing draft artifact service; no approval or sending."""
    from src.application.services.fact_source_review import fact_source_review
    from src.application.services.artifact_service import ArtifactService
    if not 1<=len(fact_ids)<=20 or len(set(fact_ids))!=len(fact_ids):raise ValueError("Select one or more distinct saved drawing reviews.")
    evidence=[]
    for fid in fact_ids:
        r=fact_source_review(db,fid)
        if r["status"]!="REVIEW_ONLY" or r["fact"]["fact_type"]!=FACT_TYPE:raise ValueError("Saved drawing review is stale or unavailable.")
        for m in r["matches"]:
            evidence.append({"source":f'{Path(m["source_path"]).name} | {m["file_version_id"]} | {m["location_label"]}',
                "text":m["literal"]+" | "+m["relation"]})
    directory=Path(db.root_dir).resolve().parent/"Working"
    if not directory.resolve().is_relative_to(Path(db.root_dir).resolve().parent):raise ValueError("Working folder outside project.")
    return ArtifactService(str(directory)).generate_docx_report("Drawing_note_review.docx","Drawing note reconciliation — review draft",
        {"summary":"Selected native PDF and CAD source notes, reverified. Matching text is not proof of common engineering scope; different text remains held for review.",
         "evidence":evidence,"compliance":"No geometry, engineering quantity, applicability or contradiction certified. Engineer must review and resolve."})
