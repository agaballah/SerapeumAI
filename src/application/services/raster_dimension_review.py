"""Engineer-selected written dimensions on archived raster drawings.

OCR is an optional reading, never authority. No inferred scale, measured
length, unit conversion or quantity certification from image pixels.
"""
from __future__ import annotations
import hashlib,json,re
from decimal import Decimal
from pathlib import Path
from PIL import Image
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.application.services.raster_observation_review import _words,_observed_at,_reviewable_image_pass
from src.infra.persistence.original_archive import sha256_file
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository

KIND="RASTER_DIMENSION_CHAIN"
FACT_TYPE="project.observation.raster_dimension"
METHOD="engineer_selected_raster_dimension.v1"
EXTENSIONS={".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"}
MAX_PIXELS=32_000_000
MAX_CROP_PIXELS=1_000_000
VALUE=re.compile(r"(?:\d{1,9}(?:\.\d{1,5})?|\.\d{1,5})")
INTENT=re.compile(r"\b(?:check|review|compare|reconcile)\b.*\bdimension\s+chains?\b",re.I)

def dimension_chain_intent(query):
    return bool(INTENT.search(query) and re.search(r"\b(?:scan(?:ned)?|raster|image)\b|\.(?:png|jpe?g|bmp|tiff?|webp)\b",query,re.I))

def _current(db,row):
    if not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(db.project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Current raster source changed; finish intake before review.")
    status=db.execute("SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(row["file_version_id"],)).fetchone()
    if not status or status[0] not in ("SUCCESS","PARTIAL"):
        raise ValueError("Raster source extraction is not available for review.")
    from src.application.services.project_intake import authorized_source
    live=authorized_source(Path(db.root_dir).parent,row["source_path"])
    if not Path(live).is_file() or sha256_file(live)!=row["sha256"]:
        raise ValueError("Current raster source bytes changed; finish intake before review.")

def read_raster_frame(db,version_id,page,*,current=False,cancel=None):
    """Replay the existing exact original source-coordinate receipt."""
    if type(page)!=int or page<1:raise ValueError("Select one exact image frame.")
    row=resolve_inspector_version(db,file_version_id=version_id)
    if row["file_ext"].lower() not in EXTENSIONS:raise ValueError("Select a supported original raster image.")
    if current:_current(db,row)
    archive=verified_inspector_archive(db,row)
    rec=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(version_id,page)).fetchone()
    if not rec:raise ValueError("No stored source frame.")
    meta=json.loads(rec[0]);expected=meta.get("raster_source_receipt") or {}
    if expected.get("status")!="DECODED_SOURCE_COORDINATE_RECEIPT":
        raise ValueError("Exact decoded frame not available; use original file review.")
    from src.infra.services.document_reader_process import execute_document_review
    payload,pixels,raw=execute_document_review(archive,row["sha256"],{"kind":"raster_frame","page":page},suffix=row["file_ext"].lower(),cancel=cancel)
    receipt=payload["raster_source_receipt"]
    if receipt!=expected:raise ValueError("Original decoded source frame receipt differs from stored extraction.")
    if payload["ocr_canvas_receipt"]!=meta.get("ocr_canvas_receipt"):raise ValueError("Raster source preview canvas differs from stored extraction.")
    canvas=meta.get("ocr_canvas_receipt") or {}
    expected_rgb=canvas.get("rgb_pixel_sha256") or (expected.get("decoded_pixel_sha256") if expected.get("decoded_mode")=="RGB" else None)
    if expected_rgb is not None and pixels["sha256"]!=expected_rgb:raise ValueError("Raster preview pixel digest differs from stored evidence.")
    w,h=receipt["authored_size_px"]
    if (pixels["width"],pixels["height"])!=(w,h) or (meta.get("width"),meta.get("height"))!=(w,h):raise ValueError("Source-coordinate identity mismatch.")
    return Image.frombytes("RGB",(w,h),raw),row,meta,payload["count"]


def region_evidence(image,row,meta,page,box):
    w,h=image.size
    if (not isinstance(box,list) or len(box)!=4 or any(type(x)!=int for x in box)
        or not (0<=box[0]<box[2]<=w and 0<=box[1]<box[3]<=h)
        or (box[2]-box[0])*(box[3]-box[1])>MAX_CROP_PIXELS):
        raise ValueError("Select a bounded original-pixel label region.")
    result=[];primary=meta.get("ocr_regions") or {}
    passes=[]
    if primary.get("words"):
        if (primary.get("width"),primary.get("height"))!=(w,h) or primary.get("coordinate_space") not in ("original_image_pixels_top_left","rendered_image_pixels_top_left"):
            raise ValueError("Primary OCR source coordinate mismatch.")
        passes.append(("PRIMARY",primary))
    cand=meta.get("ocr_candidates") or {}
    if cand.get("status")=="OCR_CANDIDATES_UNVERIFIED":
        if (cand.get("width"),cand.get("height"))!=(w,h) or cand.get("coordinate_space")!="original_image_pixels_top_left":
            raise ValueError("Supplemental OCR source coordinate mismatch.")
        if len(cand.get("passes",[]))>20:raise ValueError("OCR review pass budget.")
        rgb_sha=hashlib.sha256(image.tobytes()).hexdigest()
        for i,p in enumerate(cand.get("passes",[])):
            if _reviewable_image_pass(p,w,h,rgb_sha):passes.append((f"{p.get('strategy','CANDIDATE')} {i+1}",p))
    for name,p in passes:
        words=_observed_at(_words(p,w,h),box)
        if len(words)>50:raise ValueError("Select one written label, not a full schedule.")
        result.append({"pass":name,"text":" ".join(x["text"] for x in words),"words":[{"text":x["text"],"bbox_px":x["bbox_px"]} for x in words]})
    cropped=image.crop(tuple(box))
    return cropped,{"source_sha256":row["sha256"],"file_version_id":row["file_version_id"],"page_no":page,
                    "coordinate_space":"original_image_pixels_top_left","bbox_px":box,"frame_size_px":[w,h],
                    "frame_decoded_sha256":meta["raster_source_receipt"]["decoded_pixel_sha256"],
                    "crop_rgb_sha256":hashlib.sha256(cropped.tobytes()).hexdigest(),"ocr_readings":result,
                    "authority":"SOURCE_PIXELS_AND_UNVERIFIED_OCR_ONLY"}

def get_region(db,version_id,page,box,*,current=False):
    image,row,meta,_=read_raster_frame(db,version_id,page,current=current)
    try:return region_evidence(image,row,meta,page,box)
    finally:image.close()

VISUAL_FACT_TYPE="project.observation.raster_visual_region"
VISUAL_METHOD="engineer_selected_raster_literal.v1"


def _visual_fact(db,row,receipt,literal):
    if not isinstance(literal,str) or not literal.strip() or len(literal)>4096 or any(ord(c)<32 and c not in "\n\r\t" for c in literal):
        raise ValueError("Enter the exact visible text; leave an illegible region unresolved.")
    loc={"source_file":row["source_path"],"source_type":row["file_ext"],"page_or_slide":receipt["page_no"],
         "location_label":f"Image frame {receipt['page_no']} original pixels {receipt['bbox_px']}",
         "snippet":literal,"raster_region_receipt":receipt}
    value={"engineer_selected_literal":literal,"ocr_reading":" | ".join(r["text"] for r in receipt["ocr_readings"] if r["text"]),"authority":"SOURCE_REVIEW_ONLY"}
    fid="fact_raster_visual_"+_digest([db.project_id,loc,value])
    return Fact(fid,db.project_id,VISUAL_FACT_TYPE,"raster_visual_region",fid,
                {"file_version_id":receipt["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},
                ValueType.JSON,value,None,FactStatus.CANDIDATE,1.0,VISUAL_METHOD,
                [FactInput(receipt["file_version_id"],loc,"deterministic")],db._ts(),db._ts())


def save_visual_review(db,receipt,literal):
    """Persist an explicitly transcribed original region, never the OCR guess."""
    try:
        vid,page,box=receipt["file_version_id"],receipt["page_no"],receipt["bbox_px"]
    except (KeyError,TypeError):raise ValueError("Select an exact source crop first.")
    crop,actual=get_region(db,vid,page,box,current=True)
    crop.close()
    if actual!=receipt:raise ValueError("Original crop or OCR receipt changed; select again.")
    row=resolve_inspector_version(db,file_version_id=vid)
    fact=_visual_fact(db,row,actual,literal)
    FactRepository(db).save_facts([fact])
    return fact.fact_id


def review_visual_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=VISUAL_METHOD or len(result["sources"])!=1:
            raise ValueError("Current candidate required.")
        source=result["sources"][0];loc=source["location"];receipt=loc["raster_region_receipt"]
        if not source["verified_archive"] or not source["is_current"]:raise ValueError("Source is not current.")
        crop,actual=get_region(db,source["file_version_id"],source["page_no"],receipt["bbox_px"],current=True)
        crop.close()
        row=resolve_inspector_version(db,file_version_id=source["file_version_id"])
        expected=_visual_fact(db,row,actual,loc["snippet"])
        if actual!=receipt or expected.fact_id!=fact["fact_id"] or expected.value!=json.loads(fact["value_json"]) or expected.inputs[0].location!=loc:
            raise ValueError("Saved visual transcription changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_RASTER_VISUAL_OBSERVATION",unique_matching_hashes=1,
                      matches=[{"relation":"SELECTED_RASTER_PIXELS","source_path":source["source_path"],
                                "file_version_id":source["file_version_id"],"page_no":source["page_no"],
                                "location_label":loc["location_label"],"literal":loc["snippet"]}])
    except (ValueError,KeyError,TypeError,OSError,RuntimeError,ImportError):
        result["reason"]="RASTER_VISUAL_SOURCE_OR_TRANSCRIPTION_CHANGED"
    return result


def _parse(selection):
    if not isinstance(selection,dict) or set(selection)!={"kind","file_version_id","page_no","axis","overall","segments","same_extent_confirmed"} or selection["kind"]!=KIND:
        raise ValueError("Select one exact raster dimension chain.")
    if selection["axis"] not in ("horizontal","vertical") or selection["same_extent_confirmed"] is not True:
        raise ValueError("Confirm selected segments and overall dimension cover the same chain.")
    if not isinstance(selection["segments"],list) or not 2<=len(selection["segments"])<=32:
        raise ValueError("Select 2–32 distinct written segment labels.")
    for pick in [selection["overall"],*selection["segments"]]:
        if not isinstance(pick,dict) or set(pick)!={"bbox_px","literal","crop_rgb_sha256"}:
            raise ValueError("Each label requires an exact crop and engineer transcription.")
        if not isinstance(pick["literal"],str) or not VALUE.fullmatch(pick["literal"]) or Decimal(pick["literal"])<=0:
            raise ValueError("Transcribe the positive written number exactly; do not invent unreadable labels.")
    return selection

def snapshot(db,selection):
    s=_parse(selection)
    image,row,meta,_=read_raster_frame(db,s["file_version_id"],s["page_no"],current=True)
    inputs=[];boxes=[]
    try:
        for n,pick in enumerate([s["overall"],*s["segments"]]):
            cropped,receipt=region_evidence(image,row,meta,s["page_no"],pick["bbox_px"])
            cropped.close()
            if receipt["crop_rgb_sha256"]!=pick["crop_rgb_sha256"]:raise ValueError("Original label crop changed. Reselect the label.")
            box=receipt["bbox_px"]
            if any(min(box[2],b[2])>max(box[0],b[0]) and min(box[3],b[3])>max(box[1],b[1]) for b in boxes):
                raise ValueError("Written dimension label regions cannot overlap or be counted twice.")
            boxes.append(box)
            inputs.append({"field":"Overall written dimension" if n==0 else f"Segment {n}",
                           "source_path":row["source_path"],"file_version_id":row["file_version_id"],
                           "source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],
                           "location":f"Image frame {s['page_no']} original pixels {box}","quote":pick["literal"],
                           "region_receipt":receipt,"classification":"ENGINEER_TRANSCRIPTION_REVIEW_ONLY"})
    finally:image.close()
    axis=0 if s["axis"]=="horizontal" else 1
    if not all(a[axis+2]<=b[axis] for a,b in zip(boxes[1:],boxes[2:])):
        raise ValueError("Select distinct chain labels in source order, left-to-right or top-to-bottom.")
    # The engineer confirms relationship; source pixels alone cannot certify it.
    values=[Decimal(i["quote"]) for i in inputs]
    total=sum(values[1:],Decimal(0));diff=total-values[0]
    fmt=lambda x:format(x.normalize(),"f")
    result={"summary":"Written dimension chain arithmetic — engineer-selected source observations, not measured geometry.",
            "axis":s["axis"],"overall_literal":inputs[0]["quote"],"segment_literals":[x["quote"] for x in inputs[1:]],
            "segment_sum":fmt(total),"difference":fmt(diff),"arithmetic_matches":diff==0,
            "unit":"as written; physical unit not established","scale_applied":False,
            "holds":["Engineer must verify every selected written label and that the selected chain spans the same extent.",
                     "Drawing unit, physical scale and actual construction quantity are not established by this check."]}
    if diff:result["holds"].append("Selected written dimensions disagree. Review the source and clarify the discrepancy; do not infer a replacement dimension.")
    return inputs,result

def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def _fact(db,project_id,inp):
    r=inp["region_receipt"]
    loc={"source_file":inp["source_path"],"source_type":Path(inp["source_path"]).suffix.lower(),
         "page_or_slide":r["page_no"],"location_label":inp["location"],"snippet":inp["quote"],"raster_region_receipt":r}
    fid="fact_raster_dim_"+_digest([project_id,r["file_version_id"],r["page_no"],r["bbox_px"],r["crop_rgb_sha256"],inp["quote"]])
    return Fact(fid,project_id,FACT_TYPE,"raster_label",f"Image frame {r['page_no']} written label {r['bbox_px']}",
                {"file_version_id":r["file_version_id"]},{"authority":"ENGINEER_TRANSCRIPTION_REVIEW_ONLY"},
                ValueType.TEXT,inp["quote"],None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(r["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def _matches_fact(stored,expected):
    return (stored and stored["fact_id"]==expected.fact_id and stored["project_id"]==expected.project_id
            and stored["fact_type"]==expected.fact_type and stored["subject_kind"]==expected.subject_kind
            and stored["subject_id"]==expected.subject_id and stored["value_type"]==expected.value_type.value
            and stored["value_json"]==expected.value and stored["method_id"]==expected.method_id
            and stored["unit"]==expected.unit and stored["status"]=="CANDIDATE"
            and json.loads(stored["as_of_json"])==expected.as_of and json.loads(stored["scope_json"])==expected.scope)

def review_raster_dimension_fact(db,fact,result):
    try:
        inputs=result["sources"]
        if len(inputs)!=1 or fact["status"]!="CANDIDATE":raise ValueError("Candidate source is no longer eligible.")
        s=inputs[0];loc=s["location"];receipt=loc["raster_region_receipt"];literal=loc["snippet"]
        cropped,actual=get_region(db,s["file_version_id"],s["page_no"],receipt["bbox_px"],current=True);cropped.close()
        if actual!=receipt:raise ValueError("Original crop or OCR receipt changed.")
        expected=_fact(db,fact["project_id"],{"region_receipt":receipt,"source_path":s["source_path"],"location":loc["location_label"],"quote":literal})
        if not _matches_fact(fact,expected) or expected.inputs[0].location!=loc:
            raise ValueError("Recorded transcription changed.")
        result.update(status="REVIEW_ONLY",reason="ENGINEER_TRANSCRIPTION_NOT_GOVERNING_FACT",unique_matching_hashes=1,
                      matches=[],coverage_holds=[])
    except (ValueError,KeyError,TypeError,OSError,RuntimeError,ImportError):
        result["reason"]="RASTER_SOURCE_OR_TRANSCRIPTION_CHANGED"
    return result

def run_review(db,global_db,project_id,query,selection):
    from src.application.services.engineering_context import get_engineering_context,validate_current_context
    from src.application.services.engineering_request import EngineeringRequest
    task=EngineeringRequest(db,project_id,query,journey="U03",intent=KIND,global_db=global_db,
            deliverable="Source-linked written dimension chain arithmetic check",allowed_tools=("calculator.local",),max_calls=2)
    ctx=get_engineering_context(db,project_id);inputs=[];result=None;tools=[]
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"state":state,"reason":reason,
              "inputs":inputs,"result":result if state=="PROPOSED" else None,"references":[],"tool_results":tools,
              "raster_dimension_selection":selection,"can_govern_truth":False}
        task.finish(state,work,classification="RASTER_WRITTEN_DIMENSION_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=result["holds"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":work,
            "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"],"authority":"support_only"} for i in inputs]}
        if state=="PROPOSED":
            response["answer"]+=f" Sum {result['segment_sum']}; overall {result['overall_literal']}; difference {result['difference']}. "+("Arithmetic matches." if result["arithmetic_matches"] else "Possible discrepancy — clarify.")+" Unit not established; no physical quantity approved."
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError,ImportError) as exc:response["answer"]+=" Draft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set the current engineering role, discipline and stage first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U03","algorithm":"Same-extent written dimension chain arithmetic; selection confirmed by engineer"})
    try:
        inputs,result=snapshot(db,selection)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY",authority_holds=result["holds"])
        task.advance("EXECUTING")
        for op,values,expected in (("sum",result["segment_literals"],result["segment_sum"]),
                                    ("subtract",[result["segment_sum"],result["overall_literal"]],result["difference"])):
            tool=task.execute("calculator.local",{"operation":op,"inputs":values});tools.append(tool)
            if Decimal(tool["tool_response"]["result"]["computed_result"])!=Decimal(expected):raise ValueError("Independent arithmetic disagreement.")
        if snapshot(db,selection)!=(inputs,result) or get_engineering_context(db,project_id)!=ctx:raise ValueError("Current selection changed.")
        FactRepository(db).save_facts([_fact(db,project_id,i) for i in inputs])
        task.advance("CHECKED",checks=[{"check":"Exact archived raster crops and current source","status":"PASS"},
            {"check":"Deterministic arithmetic","status":"PASS"},{"check":"Source transcription and physical unit","status":"ENGINEER_REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ImportError,ArithmeticError) as exc:return finish("HOLD",str(exc))

def validate_saved_review(db,project_id,work):
    inputs,result=snapshot(db,work["raster_dimension_selection"])
    if (inputs,result)!=(work["inputs"],work["result"]):raise ValueError("Raster dimension selection or source changed. Regenerate.")
    # Require the exact candidate transcription record and source crop, not a
    # different value silently edited in the fact register.
    for inp in inputs:
        fact=_fact(db,project_id,inp)
        stored=db.execute("SELECT * FROM facts WHERE fact_id=? AND project_id=?",(fact.fact_id,project_id)).fetchone()
        locs=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact.fact_id,)).fetchall()
        if not _matches_fact(stored,fact) or len(locs)!=1 or locs[0][0]!=fact.inputs[0].file_version_id or json.loads(locs[0][1])!=fact.inputs[0].location or locs[0][2]!=fact.inputs[0].input_kind:
            raise ValueError("Raster source candidate no longer matches the saved review.")
