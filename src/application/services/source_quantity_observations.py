"""Recovery implementation: exact current native authored quantity occurrences.
Source text/units and location are stored, never inferred project subjects or
physical measurement. A new run is independently verified before review.
"""
import hashlib,json,math,re,unicodedata
from decimal import Decimal
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.engine.extractors.pdf_written_observation import IMPERIAL_DIMENSION,_imperial_value
from src.application.services.pdfium_raw_text_review import read_page,read_fact_native_page
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.infra.persistence.original_archive import current_mounted_source_matches
from src.infra.services.document_reader_process import execute_document_review
FACT_TYPE="project.observation.written_quantity_occurrence"
METHOD="source_written_quantity_occurrence.v1"
MAX_OBSERVATIONS=5000
MAX_CONTEXT=400
UNITS=r"(?:cubic yards?|cubic feet|square feet|square metres?|square meters?|millimet(?:res?|ers?)|centimet(?:res?|ers?)|kilograms?|met(?:res?|ers?)|tonnes?|hours?|days?|weeks?|lit(?:res?|ers?)|m[²³23]|cm[²³23]|mm[²³23]|ft[²³23]|in[²³23]|yd[²³23]|mm|cm|km|m|kg|mg|g|kPa|MPa|Pa|kN|N|kW|MW|W|kV|V|mA|A|Hz|L/s|L|m/s|CY|CF|SF|SY|LF|EA|ft|yd|%|°C|°F)"
NUMBER=re.compile(r"(?<![\w.,/\-+'′’])(?P<number>[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,12})(?:\.\d{1,8})?)[ \t]*(?P<unit>"+UNITS+r")(?![\w²³/]|\.[0-9])")
QUERY=re.compile(r"^\s*(?:please\s+)?(?:show|list|find|review|what (?:are|is))\s+(?:the\s+)?(?:written|authored|stated)\s+(?:quantities|values|dimensions|measurements)\s+(?:for|about|of)\s+(.+?)[?.!]?\s*$",re.I)
def intent(q):return isinstance(q,str) and bool(QUERY.fullmatch(q))
def tokens(text):
    found=[]
    for m in IMPERIAL_DIMENSION.finditer(text):
        n=_imperial_value(m)
        if n and not re.search(r"#\s*$",text[:m.start()]):found.append({"start":m.start(),"end":m.end(),"literal":m.group(),"number":n[0],"unit":"in","numeric_basis":"EXACT_IMPERIAL_LITERAL_IN_INCHES","rational":n[1]})
    for m in NUMBER.finditer(text):
        if any(m.start()<q["end"] and m.end()>q["start"] for q in found):continue
        if re.search(r"(?:#|\d\s*[-–—/:])\s*$",text[max(0,m.start()-20):m.start()]):continue
        try:n=Decimal(m["number"].replace(",",""))
        except ArithmeticError:continue
        if n.is_finite():found.append({"start":m.start(),"end":m.end(),"literal":m.group(),"number":format(n,"f"),"unit":m["unit"],"numeric_basis":"AS_WRITTEN_NO_CONVERSION"})
    return sorted(found,key=lambda q:(q["start"],q["end"]))
def _clean_glyph(c):
    t=c.get("text") or ""
    if t and all(x in " \t" or unicodedata.category(x)=="Zs" for x in t):return True
    b=c.get("bbox_user_points")
    return bool(t and c.get("pdfium_generated_flag")==0 and c.get("unicode_map_error_flag")==0 and isinstance(b,list) and len(b)==4 and all(type(x) in (int,float) and math.isfinite(x) for x in b) and b[0]<=b[2] and b[1]<=b[3] and all(unicodedata.category(x)[0]!="C" and x!="�" for x in t))
def _lines(chars):
    line=[]
    for c in chars:
        if "\r" in (c.get("text") or "") or "\n" in (c.get("text") or ""):
            if line:yield line
            line=[]
        else:line.append(c)
    if line:yield line
def native_occurrences(receipt,quality):
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED":return [],{"status":"HOLD","reason":receipt.get("reason","NO_NATIVE_RECEIPT"),"held_lines":0}
    if quality=="NATIVE_FONT_MAPPING_UNVERIFIED":return [],{"status":"HOLD","reason":"NATIVE_FONT_MAPPING_UNVERIFIED","held_lines":0}
    from src.engine.extractors.pdfium_text_evidence import mode_evidence,PAINT_MODES,GENERATED_MODE
    try:mode=mode_evidence(receipt.get("manifest") or {},receipt["characters"])
    except ValueError:return [],{"status":"HOLD","reason":"NATIVE_RENDER_MODE_RECEIPT_INVALID","held_lines":0}
    if mode.get("status")!="RENDER_COMMAND_SCOPE_CAPTURED":
        return [],{"status":"HOLD","reason":"NATIVE_RENDER_MODE_REINSPECTION_REQUIRED","held_lines":0}
    nonpaint={i for a,b,m,obj in mode["spans"] if m not in PAINT_MODES and m!=GENERATED_MODE for i in range(a,b)}
    rows=[];held=0;m=receipt["manifest"]
    for line in _lines(receipt["characters"]):
        text="".join(c.get("text") or "" for c in line)
        if not text.strip():continue
        if any(c["char_index"] in nonpaint for c in line):held+=1;continue
        if len(text)>MAX_CONTEXT or not all(_clean_glyph(c) for c in line):held+=1;continue
        idx=[]
        for c in line:idx.extend([c["char_index"]]*len(c.get("text") or ""))
        for q in tokens(text):
            a,b=idx[q["start"]],idx[q["end"]-1]+1
            boxes=[c["bbox_user_points"] for c in line if a<=c["char_index"]<b and (c.get("text") or "").strip()]
            if not boxes:held+=1;continue
            rows.append({**q,"context":text,"context_kind":"NATIVE_READING_ORDER_LINE_NOT_SUBJECT","context_char_range":[line[0]["char_index"],line[-1]["char_index"]+1],"source_char_range":[a,b],"bbox":[min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes)]})
    return rows,{"status":"PARTIAL" if held or m.get("unresolved_native_characters") or quality!="NATIVE" else "NATIVE_LINES_SCANNED","held_lines":held,"unresolved_native_characters":m.get("unresolved_native_characters",0),"quality":quality}
def _source(db,vid):
    row=db.execute("""SELECT fv.*,er.status,er.run_id,er.diagnostics_json FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id) WHERE fv.file_version_id=? AND fr.project_id=?""",(vid,db.project_id)).fetchone()
    if not row or row["status"] not in ("SUCCESS","PARTIAL"):raise ValueError("Exact current extraction required.")
    row=dict(row);archive=verified_inspector_archive(db,row)
    if not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):raise ValueError("Current source changed.")
    return row,archive
def _fact(db,row,page,manifest,q,recovery=None):
    data={k:q[k] for k in ("literal","number","unit","numeric_basis","context","context_kind")}
    if "rational" in q:data["rational"]=q["rational"]
    data.update(authority="SOURCE_OBSERVATION_REVIEW_ONLY",extraction_status=row["status"])
    loc={"source_file":row["source_path"],"source_type":row["file_ext"],"page":page,"bbox":q["bbox"],"context_char_range":q["context_char_range"],"source_char_range":q["source_char_range"],"manifest_sha256":manifest,"context":q["context"],"literal":q["literal"]}
    if recovery:loc["native_recovery"]=recovery
    ident=[db.project_id,row["file_version_id"],page,manifest,q["source_char_range"],data]
    if recovery:ident.append(recovery)
    fid="fact_written_quantity_"+hashlib.sha256(canonical(ident).encode()).hexdigest()
    return Fact(fid,db.project_id,FACT_TYPE,"authored_quantity_occurrence",fid,{"file_version_id":row["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY","no_subject_inference":True},ValueType.JSON,data,q["unit"],FactStatus.CANDIDATE,1.0,METHOD,[FactInput(row["file_version_id"],loc,"deterministic")],db._ts(),db._ts())
def build(db,project_id,vid):
    if db.project_id!=project_id:raise ValueError("Project mismatch")
    row,_=_source(db,vid)
    if row["file_ext"].lower()!=".pdf":return [],{"status":"OUTSIDE_NATIVE_PDF_SCOPE","source_run_id":row["run_id"],"pages":[],"count":0}
    facts=[];coverage=[]
    for pg,raw in db.execute("SELECT page_no,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(vid,)):
        if len(facts)>=MAX_OBSERVATIONS:coverage.append({"page":pg,"status":"HOLD","reason":"OBSERVATION_BUDGET"});continue
        receipt=read_fact_native_page(db,vid,pg);obs,report=native_occurrences(receipt,json.loads(raw or "{}").get("evidence_quality"))
        if len(facts)+len(obs)>MAX_OBSERVATIONS:coverage.append({"page":pg,"status":"HOLD","reason":"OBSERVATION_BUDGET"});continue
        if obs:facts.extend(_fact(db,row,pg,receipt["manifest"]["chunk_set_sha256"],q,receipt.get("native_recovery")) for q in obs)
        coverage.append({"page":pg,"count":len(obs),**report,**({"native_recovery":receipt["native_recovery"]} if receipt.get("native_recovery") else {})})
    fresh,_=_source(db,vid)
    if fresh["run_id"]!=row["run_id"] or fresh["status"]!=row["status"]:raise ValueError("Source extraction changed.")
    return facts,{"status":"SOURCE_OBSERVATIONS_REVIEW_ONLY","extraction_status":row["status"],"source_run_id":row["run_id"],"pages":coverage,"count":len(facts),"authority":"NO_SUBJECT_OR_ENGINEERING_ADOPTION"}
def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Current review candidate required.")
        fi=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(fi)!=1 or fi[0][2]!="deterministic":raise ValueError("Exact source occurrence required.")
        vid=fi[0][0];loc=json.loads(fi[0][1]);row,archive=_source(db,vid);page=loc["page"];receipt=read_fact_native_page(db,vid,page)
        if receipt.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Native receipt unavailable.")
        kind="pdf_render_command_manifest" if receipt.get("native_recovery") else "pdf_source_manifests"
        fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":kind,"page":page})
        stable=lambda m:{k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
        if stable(receipt["manifest"])!=stable(fresh["manifest"] if receipt.get("native_recovery") else fresh["text_manifest"]):raise ValueError("Independent original native receipt differs.")
        meta=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()[0])
        candidates,_=native_occurrences(receipt,meta.get("evidence_quality"));q=[q for q in candidates if q["source_char_range"]==loc["source_char_range"]]
        if len(q)!=1:raise ValueError("Native authored occurrence unavailable.")
        expected=_fact(db,row,page,receipt["manifest"]["chunk_set_sha256"],q[0],receipt.get("native_recovery"))
        if expected.fact_id!=fact["fact_id"] or canonical(expected.value)!=canonical(json.loads(fact["value_json"])) or canonical(expected.inputs[0].location)!=canonical(loc):raise ValueError("Source observation changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_NATIVE_QUANTITY_OCCURRENCE",unique_matching_hashes=1,matches=[{"relation":"NATIVE_WRITTEN_OCCURRENCE","file_version_id":vid,"source_path":row["source_path"],"page_no":page,"location_label":f"Page {page} | native chars {loc['source_char_range']}","literal":q[0]["context"],"bbox":q[0]["bbox"],"context_char_range":q[0]["context_char_range"]}])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ArithmeticError,AttributeError,IndexError):result["reason"]="WRITTEN_QUANTITY_SOURCE_OR_CANDIDATE_CHANGED"
    return result
def answer(db,pid,q):
    from src.application.services.fact_source_review import fact_source_review
    m=QUERY.fullmatch(q)
    if db.project_id!=pid or not m:return {"answer":"Exact current project and written quantity topic required.","mode":"refused","citations":[]}
    topic=" ".join(m[1].split())
    if not 2<=len(topic)<=100:return {"answer":"Choose a bounded topic.","mode":"refused","citations":[]}
    pattern=re.compile(r"(?<!\w)"+re.escape(topic)+r"(?!\w)",re.I)
    results=[];held=0
    for r in db.execute("SELECT fact_id,value_json FROM facts WHERE project_id=? AND fact_type=? AND status='CANDIDATE' ORDER BY fact_id LIMIT 20000",(pid,FACT_TYPE)):
        try:v=json.loads(r[1])
        except (ValueError,TypeError):continue
        if not pattern.search(v.get("context","")):continue
        if len(results)>=20:held+=1;continue
        review=fact_source_review(db,r[0])
        if review["status"]!="REVIEW_ONLY":held+=1;continue
        s=review["sources"][0];match=review["matches"][0]
        results.append({"fact_id":r[0],"literal":v["literal"],"context":v["context"],"source_path":s["source_path"],"file_version_id":s["file_version_id"],"source_sha256":s["sha256"],"page":match["page_no"],"location":match["location_label"],"classification":"SOURCE_OBSERVATION_REVIEW_ONLY"})
    for r in db.execute("SELECT fact_id,value_json FROM facts WHERE project_id=? AND fact_type='project.observation.pdf_visual_region' AND status='CANDIDATE' ORDER BY fact_id LIMIT 2000",(pid,)):
        try:v=json.loads(r[1]);literal=v.get("engineer_selected_literal","")
        except (ValueError,TypeError,AttributeError):continue
        if not pattern.search(literal):continue
        candidate_tokens=tokens(literal)
        if not candidate_tokens:continue
        if len(results)>=20:held+=1;continue
        review=fact_source_review(db,r[0])
        if review["status"]!="REVIEW_ONLY":held+=1;continue
        src=review["sources"][0];match=review["matches"][0]
        for t in candidate_tokens:
            if len(results)>=20:held+=1;break
            results.append({"fact_id":r[0],"literal":t["literal"],"context":literal,"source_path":src["source_path"],"file_version_id":src["file_version_id"],"source_sha256":src["sha256"],"page":match["page_no"],"location":match["location_label"],"classification":"ENGINEER_SELECTED_VISUAL_REVIEW_ONLY"})
    from pathlib import Path
    lines=[f"{len(results)} written quantity observations for {topic}. These are not measured quantities or confirmed subjects."]
    lines.extend(f"- {x['context']} ({Path(x['source_path']).name} p{x['page']}; {'selected visual' if x['classification'].startswith('ENGINEER') else 'native written'})" for x in results)
    if held:lines.append(f"{held} additional matches held or beyond the review limit.")
    lines.append("Document coverage and unseen/ambiguous text remain subject to review.")
    return {"answer":"\n".join(lines),"mode":"answered" if results else "refused","supporting_only":True,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"]} for x in results],"written_quantity_observations":results,"can_govern_truth":False}
