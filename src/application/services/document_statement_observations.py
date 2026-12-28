"""Exact native source layout groups with lexical markers; no inferred obligation.

Reuse existing protected PDF native character manifests; preserve text, native
source indices, repeated occurrences and line breaks. Geometry grouping is a
source presentation boundary only, never a proven semantic clause.
"""
import hashlib,json,re,math
from collections import Counter
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.application.services.source_quantity_observations import _source,_lines,_clean_glyph
from src.application.services.pdfium_raw_text_review import read_page,read_fact_native_page
from src.infra.services.document_reader_process import execute_document_review
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.application.services.engineering_boq_workflow import _identity

FACT_TYPE="project.observation.native_statement"
METHOD="native_layout_statement_observation.v1"
WORD_METHOD="native_word_statement_observation.v1"
MAX_GROUP_CHARS=8192
MAX_FACTS=5000
# Literal cue labels are not semantic classification or applicability.
CUES=[
 ("NEGATION_OR_PROHIBITION_WORDING",r"\b(?:shall\s+not|must\s+not|do\s+not|may\s+not|no\s+(?![.\d])|not\b)"),
 ("CONDITIONAL_OR_EXCEPTION_WORDING",r"\b(?:if|unless|except|without|subject\s+to|provided\s+that|as\s+directed)\b"),
 ("MODAL_OR_REQUIREMENT_WORDING",r"\b(?:shall|must|may|will|should|can|required|requirement[s]?|are\s+to\s+be)\b"),
 ("INSTRUCTION_OR_SCOPE_WORDING",r"\b(?:maintain|please|insert|apply|dilute|minimum|maximum|limit[s]?|responsibility|scope|include[s]?|detailed\s+design|complete|completed|failure|access|notice)\b"),
 ("ISSUE_OR_REFERENCE_WORDING",r"\b(?:modify|modified|changed|updated|added|revised|see|refer(?:ence)?|series|specification[s]?|addendum|proposal)\b"),
 ("AUTHORED_DATE_WORDING",r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
]
PATS=[(k,re.compile(v,re.I)) for k,v in CUES]
LIST=re.compile(r"^\s*(?:[•●▪]|(?:o\s+)?(?:[A-Za-z]|\d{1,3})[.)]\s+|[A-Z]\s+(?=[A-Z][a-z]))")
def _hash(x):return hashlib.sha256(canonical(x).encode()).hexdigest()

def _line(line):
    text="".join(c.get("text") or "" for c in line)
    boxes=[c.get("bbox_user_points") for c in line if (c.get("text") or "").strip()]
    if not text.strip() or not boxes or any(not isinstance(b,list) or len(b)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in b) for b in boxes):return None
    rect=[min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]
    if rect[3]<=rect[1]:return None
    return {"chars":line,"text":text,"bbox":rect,"clean":all(_clean_glyph(c) for c in line)}

def _groups(chars):
    current=[];held=0
    for raw in _lines(chars):
        line=_line(raw)
        if line is None or not line["clean"]:
            if current:yield current;current=[]
            if raw and any((c.get("text") or "").strip() for c in raw):yield None
            continue
        if current:
            prev=current[-1];a,b=prev["bbox"],line["bbox"];gap=a[1]-b[1];h=max(a[3]-a[1],b[3]-b[1])
            # Native reading sequence only. Nonvertical or large gaps and
            # explicitly authored list labels break a source-display group.
            if gap<=0 or gap>max(12.,2*h) or LIST.match(line["text"]) or line["text"].strip().isupper():
                yield current;current=[]
        current.append(line)
    if current:yield current

def native_groups(receipt,quality):
    from src.engine.extractors.pdfium_text_evidence import mode_scope
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED" or quality!="NATIVE" or mode_scope(receipt.get("manifest") or {}):
        return [],{"status":"HOLD","reason":"QUALIFIED_NATIVE_TEXT_SCOPE_REQUIRED","held_groups":0}
    chars=receipt["characters"];pos={x["char_index"]:i for i,x in enumerate(chars)}
    if len(pos)!=len(chars):return [],{"status":"HOLD","reason":"NATIVE_CHARACTER_IDENTITY_HOLD","held_groups":0}
    observed=[];held=0;noncue=0
    for group in _groups(chars):
        if group is None:held+=1;continue
        first=group[0]["chars"][0]["char_index"];last=group[-1]["chars"][-1]["char_index"];a,b=pos[first],pos[last]+1
        if b<=a:held+=1;continue
        seq=chars[a:b];text="".join(x.get("text") or "" for x in seq)
        if len(text)>MAX_GROUP_CHARS:held+=1;continue
        index=[]
        for c in seq:index.extend([c["char_index"]]*len(c.get("text") or ""))
        markers=[]
        for kind,pat in PATS:
            for m in pat.finditer(text):
                markers.append({"kind":kind,"literal":m.group(),"text_char_span":[m.start(),m.end()],
                     "native_char_range":[index[m.start()],index[m.end()-1]+1]})
        if not markers:noncue+=1;continue
        boxes=[z["bbox"] for z in group];rect=[min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes)]
        markers.sort(key=lambda x:(x["text_char_span"],x["kind"]))
        observed.append({"quote":text,"native_char_range":[first,last+1],"bbox":rect,"line_ranges":[[x["chars"][0]["char_index"],x["chars"][-1]["char_index"]+1] for x in group],
                     "markers":markers,"source_group_kind":"NATIVE_GEOMETRIC_READING_ORDER_GROUP_NOT_SEMANTIC_CLAUSE",
                     "authority":"SOURCE_OBSERVATION_REVIEW_ONLY","modality_state":"LITERAL_WORDING_ONLY_APPLICABLE_OBLIGATION_HELD"})
    return observed,{"status":"NATIVE_LAYOUT_GROUPS_SCANNED_SCOPE_ONLY","held_groups":held,"no_marker_groups":noncue,
                      "unresolved_native_characters":receipt["manifest"].get("unresolved_native_characters",0),"quality":quality}

def _fact(db,row,page,manifest,q,recovery=None):
    e={**_identity(row,"authored source statement group",f"Physical page {page} | native chars {q['native_char_range'][0]}–{q['native_char_range'][1]} (exclusive)",q["quote"]),
       "classification":"NATIVE_STATEMENT_REVIEW_ONLY","page_no":page,"native_quote":{"manifest_sha256":manifest,"source_char_range":q["native_char_range"],"bbox":q["bbox"]},
       "source_group_kind":q["source_group_kind"]}
    loc={"source_file":row["source_path"],"source_type":row["file_ext"],"page":page,"source_receipt":e,
         "source_char_range":q["native_char_range"],"bbox":q["bbox"],"manifest_sha256":manifest,"extraction_run_id":row["run_id"]}
    if recovery:
        e["native_recovery"]=recovery;loc["native_recovery"]=recovery
    ident=[db.project_id,row["file_version_id"],page,manifest,q["native_char_range"],q]
    if recovery:ident.append(recovery)
    fid="fact_native_layout_statement_"+_hash(ident)
    return Fact(fid,db.project_id,FACT_TYPE,"authored_statement",fid,{"file_version_id":row["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,q,None,FactStatus.CANDIDATE,None,METHOD,[FactInput(row["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def _word_facts(db,row,source):
    from src.application.services.logical_source_review import evidence
    facts=[];coverage=Counter();word_pats=PATS+[("REPLACEMENT_OR_EXCLUSION_WORDING",re.compile(r"\b(?:add|delete|substitute|replace|remove|exclude|include)\b",re.I))]
    for record in source:
        q=record["original_literal"];scope=record.get("word_source")
        if not isinstance(scope,dict):coverage["LOCATION_HOLD"]+=1;continue
        if scope.get("scope_hold"):coverage["NATIVE_SCOPE_HOLD"]+=1;continue
        if not q.strip():coverage["EMPTY_NATIVE_RECORD"]+=1;continue
        if len(q)>MAX_GROUP_CHARS or len(facts)>=MAX_FACTS:coverage["OBSERVATION_BUDGET_HOLD"]+=1;continue
        markers=[{"kind":kind,"literal":m.group(),"text_char_span":[m.start(),m.end()]} for kind,pat in word_pats for m in pat.finditer(q)]
        if not markers:coverage["LITERAL_ONLY_NO_MARKER"]+=1;continue
        markers.sort(key=lambda x:(x["text_char_span"],x["kind"]))
        e={**evidence(row,record,(0,len(q))),"classification":"NATIVE_WORD_STATEMENT_REVIEW_ONLY","word_source":scope}
        # The source is a logical group, not a complete contractual obligation.
        # A sibling paragraph/row or style may provide applicability; retain
        # source locations and do not guess a scope or generated list marker.
        v={"quote":q,"markers":markers,"word_source":scope,
           "source_group_kind":"NATIVE_LOGICAL_WORD_RECORD_NOT_SEMANTIC_CLAUSE",
           "authority":"SOURCE_OBSERVATION_REVIEW_ONLY","modality_state":"LITERAL_WORDING_ONLY_APPLICABLE_OBLIGATION_HELD"}
        loc={"source_file":row["source_path"],"source_type":row["file_ext"],"page":record["record_index"],"source_receipt":e,"extraction_run_id":row["run_id"]}
        fid="fact_native_word_statement_"+_hash([db.project_id,row["file_version_id"],e,v])
        facts.append(Fact(fid,db.project_id,FACT_TYPE,"authored_statement",fid,{"file_version_id":row["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,v,None,FactStatus.CANDIDATE,None,WORD_METHOD,[FactInput(row["file_version_id"],loc,"deterministic")],db._ts(),db._ts()))
        coverage["EXACT_MARKER_GROUP_REVIEW_ONLY"]+=1
    return facts,dict(coverage)

def word_facts_from_original(db,vid):
    from src.application.services.logical_source_review import records
    row,source=records(db,vid)
    if row["file_ext"].lower()!=".docx":raise ValueError("Original native DOCX required.")
    from src.application.services.source_recovery import fact_stage
    if fact_stage(db,vid).get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":raise ValueError("Current source disposition required.")
    facts,coverage=_word_facts(db,row,source)
    live,_=_source(db,vid)
    if live["run_id"]!=row["run_id"] or live["sha256"]!=row["sha256"]:raise ValueError("Original native Word changed.")
    return row,source,facts,coverage

def verify_word_saved(db,fact,expected=None):
    if fact["status"]!="CANDIDATE" or fact["method_id"]!=WORD_METHOD:raise ValueError("Current Word candidate required.")
    inp=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
    if len(inp)!=1 or inp[0][2]!="deterministic":raise ValueError("Exact Word source receipt required.")
    vid=inp[0][0];loc=json.loads(inp[0][1]);row,source,facts,_=word_facts_from_original(db,vid) if expected is None else expected
    live,_=_source(db,vid)
    if row["file_version_id"]!=vid or live["run_id"]!=row["run_id"] or live["sha256"]!=row["sha256"]:raise ValueError("Source mismatch.")
    f=next((f for f in facts if f.fact_id==fact["fact_id"]),None)
    if not f or canonical(f.value)!=canonical(json.loads(fact["value_json"])) or canonical(f.inputs[0].location)!=canonical(loc):raise ValueError("Stored exact Word statement source changed.")
    return row,loc["source_receipt"]

def build(db,pid,vid):
    if db.project_id!=pid:raise ValueError("Project mismatch")
    row,_=_source(db,vid)
    ext=row["file_ext"].lower()
    if ext not in (".pdf",".docx"):return [],{"status":"OUTSIDE_NATIVE_DOCUMENT_STATEMENT_SCOPE","source_run_id":row["run_id"],"pages":[]}
    from src.application.services.source_recovery import fact_stage
    stage=fact_stage(db,vid)
    if stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":return [],{"status":"SOURCE_DISPOSITION_REQUIRED_HOLD","source_run_id":row["run_id"],"pages":[]}
    if ext==".docx":
        row,source,facts,coverage=word_facts_from_original(db,vid)
        return facts,{"status":"EXACT_NATIVE_WORD_GROUP_OBSERVATIONS_REVIEW_ONLY","source_run_id":row["run_id"],"source_stage":stage,"record_dispositions":coverage,"record_count":len(source),"count":len(facts),"can_govern_truth":False,"extraction_status":row["status"],"generated_numbering_semantics":"HOLD"}
    facts=[];coverage=[]
    for pg,raw in db.execute("SELECT page_no,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(vid,)):
        if len(facts)>=MAX_FACTS:coverage.append({"page":pg,"status":"HOLD","reason":"OBSERVATION_BUDGET"});continue
        r=read_fact_native_page(db,vid,pg);obs,report=native_groups(r,json.loads(raw or "{}").get("evidence_quality"))
        if len(facts)+len(obs)>MAX_FACTS:coverage.append({"page":pg,"status":"HOLD","reason":"OBSERVATION_BUDGET"});continue
        if obs:facts.extend(_fact(db,row,pg,r["manifest"]["chunk_set_sha256"],q,r.get("native_recovery")) for q in obs)
        coverage.append({"page":pg,"count":len(obs),**report,**({"native_recovery":r["native_recovery"]} if r.get("native_recovery") else {})})
    fresh,_=_source(db,vid)
    if fresh["run_id"]!=row["run_id"] or fresh["status"]!=row["status"]:raise ValueError("Source changed.")
    return facts,{"status":"EXACT_NATIVE_SOURCE_GROUP_OBSERVATIONS_REVIEW_ONLY","source_run_id":row["run_id"],"source_stage":stage,"pages":coverage,"count":len(facts),"can_govern_truth":False}

def verified_page(db,vid,page):
    row,archive=_source(db,vid);receipt=read_fact_native_page(db,vid,page)
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Native statement receipt unavailable.")
    kind="pdf_render_command_manifest" if receipt.get("native_recovery") else "pdf_source_manifests"
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":kind,"page":page})
    stable=lambda m:{k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
    if stable(receipt["manifest"])!=stable(fresh["manifest"] if receipt.get("native_recovery") else fresh["text_manifest"]):raise ValueError("Exact native source changed.")
    meta=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()[0])
    obs,_=native_groups(receipt,meta.get("evidence_quality"))
    return row,{f.fact_id:f for f in [_fact(db,row,page,receipt["manifest"]["chunk_set_sha256"],q,receipt.get("native_recovery")) for q in obs]}

def verify_saved(db,fact,*,page_cache=None):
    if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Current candidate required.")
    inp=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
    if len(inp)!=1 or inp[0][2]!="deterministic":raise ValueError("Exact source receipt required.")
    vid=inp[0][0];loc=json.loads(inp[0][1]);key=(vid,loc["page"])
    if page_cache is not None and key in page_cache:
        row,expected=page_cache[key]
        live,_=_source(db,vid)
        raw=read_fact_native_page(db,vid,loc["page"])
        if live["run_id"]!=row["run_id"] or live["sha256"]!=row["sha256"] or raw.get("status")!="NATIVE_TEXT_CAPTURED" or raw["manifest"]["chunk_set_sha256"]!=loc["manifest_sha256"] or raw.get("native_recovery")!=loc.get("native_recovery"):
            raise ValueError("Source changed inside exact statement review.")
    else:
        row,expected=verified_page(db,*key)
        if page_cache is not None:page_cache[key]=(row,expected)
    f=expected.get(fact["fact_id"])
    if not f or canonical(f.value)!=canonical(json.loads(fact["value_json"])) or canonical(f.inputs[0].location)!=canonical(loc):raise ValueError("Stored exact statement source or observation changed.")
    return row,loc["source_receipt"]

def review_fact(db,fact,result):
    try:
        row,e=verify_word_saved(db,fact) if fact["method_id"]==WORD_METHOD else verify_saved(db,fact)
        result.update(status="REVIEW_ONLY",reason="EXACT_NATIVE_WORD_STATEMENT_NOT_GOVERNING" if fact["method_id"]==WORD_METHOD else "EXACT_NATIVE_LAYOUT_STATEMENT_NOT_GOVERNING",unique_matching_hashes=1,matches=[{"relation":"NATIVE_STATEMENT","file_version_id":row["file_version_id"],"source_path":row["source_path"],"page_no":e["page_no"],"location_label":e["location"],"literal":e["quote"]}])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,AttributeError):result["reason"]="NATIVE_LAYOUT_STATEMENT_CHANGED_OR_UNAVAILABLE"
    return result
