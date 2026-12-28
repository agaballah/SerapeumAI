"""Recovery of exact source-linked candidate relationships and draft review.
No semantic subject equivalence, precedence, quantity entitlement or certification.
Use existing source records, protected recapture, Fact/Link repositories and U02.
"""
import hashlib,json,re
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from src.application.services.source_quantity_observations import _source,tokens
from src.application.services.pdfium_raw_text_review import read_page
from src.application.services.requirement_limit_review import source_snapshot
from src.infra.services.document_reader_process import execute_document_review
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType,Link,LinkStatus
from src.domain.facts.repository import FactRepository
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_context import get_engineering_context,validate_current_context

FACT_TYPE="project.observation.native_statement"
METHOD="native_statement_review.v1"
LOGICAL_METHOD="logical_statement_review.v1"
LINK_METHOD="related_evidence_candidate.v1"
KIND="LINKED_EVIDENCE_REVIEW"
SCOPE="SELECTED_LINKED_EVIDENCE_REVIEW_V1"
QUERY=re.compile(r"^\s*(?:(review|compare|find|show)\s+related evidence|(?:create|draft)\s+(?:a\s+)?related evidence (?:draft|report))\s+(?:for|about|on)\s+(.+?)[?.!]?\s*$",re.I)
def intent(q):return isinstance(q,str) and bool(QUERY.fullmatch(q))
def norm(x):return " ".join(str(x).split())
def _id(prefix,value):return prefix+hashlib.sha256(canonical(value).encode()).hexdigest()
def _topic(t):
    t=norm(t)
    if not 2<=len(t)<=100:raise ValueError("Choose one bounded evidence topic.")
    return t
def statement_windows(text,topic):
    """Exact literal line or bounded adjacent continuation; no semantic joining."""
    pattern=re.compile(r"(?<!\w)"+re.escape(topic)+r"(?!\w)",re.I)
    lines=[norm(t) for t in re.split(r"[\r\n]+",text) if norm(t)]
    results=[]
    for i,line in enumerate(lines):
        if not pattern.search(line):continue
        if len(line)>400:continue
        # Keep explicit owner qualifier and wrapped operative sentences, but
        # never merge unrelated uppercase detail or another source.
        x=line
        for next_line in lines[i+1:i+4]:
            if len(x)+len(next_line)+1>400:break
            if x.endswith((".","?","!")):break
            if next_line.startswith("(") and len(next_line)<80:
                x+=" "+next_line;break
            if x.isupper() or next_line.isupper():break
            if not re.search(r"\b(?:shall|must|provide|install|incorrect|removed|replaces|contractor)\b",x,re.I):break
            x+=" "+next_line
        if x not in results:results.append(x)
    # Remove only exact nested copies, not copied occurrence provenance.
    return [x for x in results if not any(x!=y and x in y for y in results)]

def _verify_native(db,pid,vid,page,quote):
    row,archive=_source(db,vid)
    receipt=read_page(db,vid,page)
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Exact positioned source unavailable.")
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
    stable=lambda m:{k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
    if stable(receipt["manifest"])!=stable(fresh["text_manifest"]):raise ValueError("Original native glyph receipt changed.")
    e=source_snapshot(db,pid,{"file":row["source_path"],"kind":"page","index":page,"project_quote":norm(quote)})
    if e["file_version_id"]!=vid:raise ValueError("Current exact source changed.")
    return row,{**e,"classification":"NATIVE_STATEMENT_REVIEW_ONLY","page_no":page}

def _fact(db,row,e):
    v={"quote":e["quote"],"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"}
    loc={"source_file":row["source_path"],"source_type":row["file_ext"],"page":e["page_no"],"source_receipt":e}
    fid=_id("fact_native_statement_",[db.project_id,row["file_version_id"],e["page_no"],e["native_quote"],v])
    return Fact(fid,db.project_id,FACT_TYPE,"authored_statement",fid,{"file_version_id":row["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,v,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(row["file_version_id"],loc,"deterministic")],db._ts(),db._ts())
def _logical_fact(db,row,e):
    v={"quote":e["quote"],"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"}
    loc={"source_file":row["source_path"],"source_type":row["file_ext"],"page":e["page_no"],"source_receipt":e}
    fid=_id("fact_logical_statement_",[db.project_id,e,v])
    return Fact(fid,db.project_id,FACT_TYPE,"authored_statement",fid,{"file_version_id":row["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,v,None,FactStatus.CANDIDATE,1.0,LOGICAL_METHOD,[FactInput(row["file_version_id"],loc,"deterministic")],db._ts(),db._ts())
def review_fact(db,fact,result):
    from src.application.services.document_statement_observations import METHOD as LAYOUT_METHOD,WORD_METHOD,review_fact as review_layout
    if fact["method_id"] in (LAYOUT_METHOD,WORD_METHOD):return review_layout(db,fact,result)
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"] not in (METHOD,LOGICAL_METHOD):raise ValueError("Current candidate required.")
        fi=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(fi)!=1 or fi[0][2]!="deterministic":raise ValueError("Exact source required.")
        loc=json.loads(fi[0][1])
        if fact["method_id"]==LOGICAL_METHOD:
            from src.application.services.logical_source_review import verify
            row,e=verify(db,fi[0][0],loc["source_receipt"]);expected=_logical_fact(db,row,e)
        else:
            row,e=_verify_native(db,db.project_id,fi[0][0],loc["page"],loc["source_receipt"]["quote"]);expected=_fact(db,row,e)
        if expected.fact_id!=fact["fact_id"] or canonical(expected.value)!=canonical(json.loads(fact["value_json"])) or canonical(expected.inputs[0].location)!=canonical(loc):raise ValueError("Source receipt changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_LOGICAL_STATEMENT" if fact["method_id"]==LOGICAL_METHOD else "EXACT_NATIVE_STATEMENT",unique_matching_hashes=1,matches=[{"relation":"NATIVE_STATEMENT","file_version_id":row["file_version_id"],"source_path":row["source_path"],"page_no":e["page_no"],"location_label":e["location"],"literal":e["quote"]}])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,AttributeError):result["reason"]="NATIVE_STATEMENT_CHANGED_OR_UNAVAILABLE"
    return result

def classify_pair(a,b,topic):
    if a["file_version_id"]==b["file_version_id"] or a["source_sha256"]==b["source_sha256"]:return None
    x,y=a["quote"],b["quote"]
    if norm(x).casefold()==norm(y).casefold():return "REPEATED_SOURCE_WORDING"
    if re.search(r"\b(?:incorrect|shall be removed|replaces|supersedes|correction)\b",x+" "+y,re.I):return "EXPLICIT_CORRECTION_WORDING_REVIEW"
    from src.application.services.fact_source_review import _NUMERIC
    a_num,b_num=_NUMERIC.fullmatch(norm(x)),_NUMERIC.fullmatch(norm(y))
    if (a_num and b_num and norm(a_num['label']).casefold()==norm(b_num['label']).casefold()
            and a_num['unit']==b_num['unit'] and Decimal(a_num['number'])!=Decimal(b_num['number'])):
        return "POSSIBLE_DIFFERING_WRITTEN_VALUE"
    nx={(q["number"],q["unit"]) for q in tokens(x)};ny={(q["number"],q["unit"]) for q in tokens(y)}
    if nx&ny:return "SAME_WRITTEN_NUMBER_DIFFERENT_CONTEXT"
    # Do not declare unrelated numeric cross-matches, common subject or conflict.
    return None
def proposed_pairs(db,pid,rows,topic,persist=True):
    out=[];links=[]
    for a,b in combinations(rows,2):
        typ=classify_pair(a,b,topic)
        if not typ:continue
        af,bf=sorted([a["fact_id"],b["fact_id"]]);lid=_id("link_related_",[pid,typ,af,bf])
        old=db.execute("SELECT status,project_id,method_id,from_id,to_id FROM links WHERE link_id=?",(lid,)).fetchone()
        if old and (old["status"]!="CANDIDATE" or old["project_id"]!=pid or old["method_id"]!=LINK_METHOD or (old["from_id"],old["to_id"])!=(af,bf)):continue
        if not old:
            if not persist:raise ValueError("Saved candidate relationship missing.")
            links.append(Link(lid,pid,typ,"FACT",af,"FACT",bf,LinkStatus.CANDIDATE,.5,"CANDIDATE",LINK_METHOD,db._ts()))
        out.append({"link_id":lid,"type":typ,"left":af,"right":bf,"status":"CANDIDATE","authority":"NO_SUBJECT_EQUIVALENCE_OR_GOVERNING_PRECEDENCE"})
    if links:FactRepository(db).save_links(links)
    return out

def _from_fact(db,pid,fid):
    from src.application.services.fact_source_review import fact_source_review
    r=fact_source_review(db,fid);f=r.get("fact") or {}
    if r["status"]!="REVIEW_ONLY" or f.get("fact_type") not in (FACT_TYPE,"project.observation.written_quantity_occurrence","project.observation.pdf_visual_region","project.observation.raster_visual_region") or len(r["sources"])!=1 or len(r["matches"])!=1:raise ValueError("Current exact source observation unavailable.")
    s=r["sources"][0];m=r["matches"][0]
    if not s["is_current"] or not s["verified_archive"]:raise ValueError("Selected fact source changed.")
    row=db.execute("SELECT * FROM file_versions WHERE file_version_id=?",(s["file_version_id"],)).fetchone()
    if not row:raise ValueError("Original source unavailable.")
    if f["fact_type"]==FACT_TYPE:e=s["location"]["source_receipt"]
    else:
        from src.application.services.engineering_boq_workflow import _identity
        e={**_identity(dict(row),"selected original observation",m["location_label"],m["literal"]),"page_no":m["page_no"],"classification":"ENGINEER_SELECTED_VISUAL_REVIEW_ONLY" if f["fact_type"].endswith("visual_region") else "NATIVE_WRITTEN_OCCURRENCE_REVIEW_ONLY","source_observation_receipt":s["location"]}
    return {**e,"fact_id":fid}

def indexed_coverage_holds(db,pid):
    """Use the canonical intake quality state, not reader completion alone."""
    from src.application.services.project_readiness import read_intake_readiness
    inventory={str(Path(p)):digest for p,digest in db.execute(
        "SELECT abs_path,file_hash FROM documents WHERE project_id=?",(pid,))}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_queue'").fetchone():
        return ["Current intake job state unavailable; indexed coverage not established."]
    states=read_intake_readiness(db,pid,inventory,enumerated=False).sources
    return [f"{Path(s.path).name}: {s.state} indexed source; coverage incomplete."
            for s in states if s.state!="extracted"]

def retrieve(db,pid,topic,*,source_ids=None):
    if db.project_id!=pid:raise ValueError("Project mismatch.")
    pat=re.compile(r"(?<!\w)"+re.escape(topic)+r"(?!\w)",re.I)
    rows=[];holds=[];facts=[]
    source_ids=tuple(source_ids or ())
    if source_ids and (len(source_ids)>12 or len(set(source_ids))!=len(source_ids)):raise ValueError("Exact selected source scope required.")
    scope=" AND fv.file_version_id IN ("+",".join("?" for _ in source_ids)+")" if source_ids else ""
    pages=db.execute(f"""SELECT p.page_no,p.text_content,fv.file_version_id,fv.source_path,er.status FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id) WHERE fr.project_id=? AND lower(fv.file_ext)='.pdf' AND (instr(lower(p.text_content),lower(?))>0 OR EXISTS(SELECT 1 FROM facts nf JOIN fact_inputs ni ON ni.fact_id=nf.fact_id WHERE nf.project_id=fr.project_id AND ni.file_version_id=fv.file_version_id AND nf.fact_type='project.observation.native_statement' AND nf.method_id='native_layout_statement_observation.v1' AND nf.status='CANDIDATE' AND json_extract(ni.location_json,'$.page')=p.page_no AND instr(lower(nf.value_json),lower(?))>0)){scope} ORDER BY fv.source_path,p.page_no LIMIT 31""",(pid,topic,topic,*source_ids)).fetchall()
    if len(pages)>30:holds.append("Native candidate page budget reached.")
    from src.application.services.document_statement_observations import METHOD as LAYOUT_METHOD,verify_saved
    page_cache={}
    for p in pages[:30]:
        if len(rows)>=16:holds.append("Evidence candidate limit reached.");break
        present=db.execute("""SELECT f.*,i.location_json FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id
          WHERE f.project_id=? AND f.fact_type=? AND f.method_id=? AND f.status='CANDIDATE' AND i.file_version_id=?
          AND json_extract(i.location_json,'$.page')=? ORDER BY json_extract(i.location_json,'$.source_char_range[0]') LIMIT 1000""",
          (pid,FACT_TYPE,LAYOUT_METHOD,p["file_version_id"],p["page_no"])).fetchall()
        use_layout=False
        for x in present:
            try:
                v=json.loads(x["value_json"])
                if not pat.search(norm(v["quote"])):continue
                use_layout=True
                if len(rows)>=16:holds.append("Evidence candidate limit reached.");break
                row,e=verify_saved(db,x,page_cache=page_cache);rows.append({**e,"fact_id":x["fact_id"]})
            except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:holds.append(f"{Path(p['source_path']).name} p{p['page_no']}: {str(exc)[:150]}")
        if use_layout:continue
        for quote in statement_windows(p["text_content"],topic):
            if len(rows)>=16:break
            try:
                row,e=_verify_native(db,pid,p["file_version_id"],p["page_no"],quote)
                f=_fact(db,row,e)
                old=db.execute("SELECT status FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()
                if old and old[0]!="CANDIDATE":continue
                facts.append(f);rows.append({**e,"fact_id":f.fact_id})
            except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:holds.append(f"{Path(p['source_path']).name} p{p['page_no']}: {str(exc)[:150]}")
    # Existing exact logical readers share the same candidate/review path.
    # Search prefilter is not evidence; recapture each original once, then
    # verify exact native locations and persisted records before saving.
    from src.application.services.logical_source_review import ROUTES,candidates
    placeholders=','.join('?' for _ in ROUTES)
    logical=db.execute(f"""SELECT DISTINCT fv.file_version_id,fv.source_path FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 WHERE fr.project_id=? AND lower(fv.file_ext) IN ({placeholders}) AND instr(lower(p.text_content),lower(?))>0{scope} ORDER BY fv.source_path LIMIT 13""",(pid,*ROUTES,topic,*source_ids)).fetchall()
    cad=db.execute(f"""SELECT DISTINCT fv.file_version_id,fv.source_path FROM cad_text_annotations a JOIN file_versions fv ON fv.file_version_id=a.file_version_id JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 WHERE fr.project_id=? AND lower(fv.file_ext)='.dxf' AND instr(lower(a.text_content),lower(?))>0{scope} ORDER BY fv.source_path LIMIT 13""",(pid,topic,*source_ids)).fetchall()
    # CAD notes have native handle/position records, not pdf_pages. Combine
    # current sources without losing their distinct source identity.
    logical=sorted({r['file_version_id']:r for r in [*logical,*cad]}.values(),key=lambda r:r['source_path'])
    if len(logical)>12:holds.append("Logical source search budget reached.")
    for item in logical[:12]:
        if len(rows)>=20:holds.append("Logical evidence candidate limit reached.");break
        try:
            from src.application.services.document_statement_observations import WORD_METHOD,word_facts_from_original,verify_word_saved
            saved=db.execute("""SELECT f.* FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id WHERE f.project_id=? AND f.method_id=? AND f.status='CANDIDATE' AND i.file_version_id=? ORDER BY f.fact_id LIMIT 5001""",(pid,WORD_METHOD,item["file_version_id"])).fetchall()
            matched=[f for f in saved if pat.search(norm(json.loads(f["value_json"])["quote"]))]
            if saved:
                from src.application.services.logical_source_review import evidence
                if len(saved)>5000:raise ValueError("Word source candidate budget exceeded.")
                expected=word_facts_from_original(db,item["file_version_id"]);seen=set()
                expected_matches={f.fact_id for f in expected[2] if pat.search(norm(f.value["quote"]))}
                if expected_matches!={f["fact_id"] for f in matched}:raise ValueError("Exact Word source candidate inventory differs.")
                for f in matched:
                    if len(rows)>=20:holds.append("Logical evidence candidate limit reached.");break
                    row,e=verify_word_saved(db,f,expected);rows.append({**e,"fact_id":f["fact_id"]});seen.add((e["page_no"],canonical(e["selector"])))
                # Literal-only records remain queryable by physical location;
                # no marker-free source is silently treated as an obligation.
                for record in expected[1]:
                    q=record["original_literal"]
                    if not pat.search(norm(q)) or (record["record_index"],canonical(record["selector"])) in seen:continue
                    if (record.get("word_source") or {}).get("scope_hold"):holds.append("Word native group has unqualified nested, visual or revision scope.");continue
                    if len(rows)>=20:holds.append("Logical evidence candidate limit reached.");break
                    if len(q)>8192:holds.append("Bounded logical observations incomplete.");continue
                    e=evidence(expected[0],record,(0,len(q)));f=_logical_fact(db,expected[0],e)
                    old=db.execute("SELECT status FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()
                    if old and old[0]!="CANDIDATE":continue
                    facts.append(f);rows.append({**e,"fact_id":f.fact_id})
                continue
            row,observations,limited=candidates(db,item["file_version_id"],topic)
            if limited:holds.append(f"{Path(item['source_path']).name}: bounded logical observations incomplete.")
            for e in observations:
                if len(rows)>=20:holds.append("Logical evidence candidate limit reached.");break
                f=_logical_fact(db,row,e)
                old=db.execute("SELECT status FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()
                if old and old[0]!="CANDIDATE":continue
                facts.append(f);rows.append({**e,"fact_id":f.fact_id})
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:holds.append(f"{Path(item['source_path']).name}: {str(exc)[:150]}")
    FactRepository(db).save_facts(facts)
    # Existing engineer-selected visual observations may be relevant when the
    # native text is incomplete, but remain in their separate source lane.
    visual_scope=" AND EXISTS(SELECT 1 FROM fact_inputs fi WHERE fi.fact_id=facts.fact_id AND fi.file_version_id IN ("+",".join("?" for _ in source_ids)+"))" if source_ids else ""
    for r in db.execute("SELECT fact_id,value_json FROM facts WHERE project_id=? AND fact_type IN ('project.observation.pdf_visual_region','project.observation.raster_visual_region') AND status='CANDIDATE'"+visual_scope+" ORDER BY fact_id LIMIT 2000",(pid,*source_ids)):
        try:literal=json.loads(r[1]).get("engineer_selected_literal","")
        except (TypeError,ValueError,AttributeError):continue
        if not isinstance(literal,str) or not pat.search(literal):continue
        if len(rows)>=20:holds.append("Visual candidate limit reached.");break
        try:rows.append(_from_fact(db,pid,r[0]))
        except (ValueError,OSError,KeyError,TypeError) as exc:holds.append(str(exc)[:150])
    holds.append("Bounded literal review only: PDF native text, selected visual observations, Word logical paragraphs/physical table cells, current presentation text/table cells, native DXF positioned authored text, and plain/structured source text or delimited cells. Other source content, semantics and governing scope are not resolved by this search.")
    if source_ids:
        if any(r["file_version_id"] not in source_ids for r in rows):raise ValueError("Source evidence escaped exact selection.")
        names={r[0]:Path(r[1]).name for r in db.execute("SELECT file_version_id,source_path FROM file_versions") if r[0] in source_ids}
        holds.extend(h for h in indexed_coverage_holds(db,pid) if any(h.startswith(n+":") for n in names.values()))
        holds.append("Only explicitly selected originals searched; no complete project scope or governing precedence inferred.")
        for vid in source_ids:
            if not any(r["file_version_id"]==vid for r in rows):holds.append(names.get(vid,vid)+": no verified topic observation in selected source; all-source agreement not established.")
    else:holds.extend(indexed_coverage_holds(db,pid))
    return rows,proposed_pairs(db,pid,rows,topic),list(dict.fromkeys(holds))

def answer(db,pid,q,global_db=None,*,source_ids=None):
    m=QUERY.fullmatch(q)
    if not m:raise ValueError("Choose one related evidence topic.")
    topic=_topic(m[2]);rows,links,holds=retrieve(db,pid,topic,source_ids=source_ids)
    if m[1] is None:
        if len({r["file_version_id"] for r in rows})<2:return {"answer":"Draft held: at least two exact current source documents required.","mode":"refused","citations":[]}
        # The existing linked review supports up to 24 observations in
        # groups of eight. Previously rows[:8] silently discarded a drawing
        # whenever a dense schedule or JSON appeared first in sort order.
        if len(rows)>24:return {"answer":"Draft held: select a narrower evidence topic; the source register exceeds the review budget.","mode":"refused","citations":[]}
        groups=[{"topic":topic,"question":"Review related source statements", "sources":[{"fact_id":r["fact_id"]} for r in rows[i:i+8]]} for i in range(0,len(rows),8)]
        selection={"kind":KIND,"selection":{"title":topic,"groups":groups,"checks":[],"comparisons":[],"candidate_review":{"topic":topic,"relationship_ids":[l["link_id"] for l in links],"holds":holds}}}
        from src.application.services.linked_evidence_review import run_review
        return run_review(db,global_db,pid,q,selection)
    lines=[f"{len(rows)} source-linked observations and {len(links)} candidate relationships for {topic}. No governing conclusion."]
    lines.extend(f'- {x["quote"]} ({Path(x["source_path"]).name}, {x["location"]}'+("; engineer-selected visible text, verify crop" if x.get("classification")=="ENGINEER_SELECTED_VISUAL_REVIEW_ONLY" else "; native source observation")+")" for x in rows)
    lines.extend("- "+x["type"].replace("_"," ").lower()+"; engineer to confirm common scope." for x in links)
    if holds:lines.append(f"{len(holds)} source/coverage holds; review originals before use.")
    return {"answer":"\n".join(lines),"mode":"answered" if rows else "refused","supporting_only":True,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"]} for x in rows],"related_evidence_review":{"evidence":rows,"relationships":links,"holds":holds,"can_govern_truth":False}}
