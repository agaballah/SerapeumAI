"""User-private, explicitly authorized cross-project reuse. Never a governing reference or rate.

Only the local application can publish/revoke records. The private archive is
separate from the general standards archive; no default model retrieval uses it.
"""
from datetime import date,datetime,timezone
from decimal import Decimal,InvalidOperation
import hashlib,json,re,uuid
from pathlib import Path
from src.infra.persistence.original_archive import resolve_archive,sha256_file,capture_original
from src.application.services.engineering_context import get_engineering_context

_UNITS={"m2","m3","m","ea","kg","t","l","lot","hr","day"}
_FIELDS=("item","specification","scope","vendor","location","date","unit","currency","unit_price")
_NATIVE=("pdf","docx","pptx","excel","text","json","xml","yaml","csv","tsv")

def _check(global_db):
    if Path(global_db.db_path).name!="global.sqlite3" or global_db.project_id:
        raise ValueError("Canonical local user library required")

def _project(db,project):
    if not project or db.project_id!=project: raise ValueError("Active source project required")

def _reason(reason,confirmed):
    if confirmed is not True or not str(reason).strip():
        raise ValueError("Explicit private reuse permission and reason required")
    if len(str(reason))>1000: raise ValueError("Reason too long")
    return str(reason).strip()

def _field(value):
    if not isinstance(value,str) or not value.strip() or len(value)>400:
        raise ValueError("Required quote metadata missing or too long")
    return " ".join(value.split())

def normalize_quote(raw):
    if not isinstance(raw,dict) or set(raw)!=set(_FIELDS):
        raise ValueError("Provide item, specification, scope, vendor, location, date, unit, currency and unit price")
    data={k:_field(raw[k]) for k in _FIELDS}
    data["unit"]=data["unit"].casefold().replace("²","2").replace("³","3")
    if data["unit"] not in _UNITS: raise ValueError("Unsupported or ambiguous unit")
    data["currency"]=data["currency"].upper()
    if not re.fullmatch("[A-Z]{3}",data["currency"]): raise ValueError("Three-letter currency required")
    try:
        data["date"]=date.fromisoformat(data["date"]).isoformat()
        price=Decimal(data["unit_price"])
        if not price.is_finite() or price<=0 or price>Decimal("1000000000000"): raise ValueError("Invalid unit price")
        data["unit_price"]=format(price.normalize(),"f")
    except (InvalidOperation,ValueError,OverflowError):
        raise ValueError("Valid ISO date and positive decimal unit price required")
    data["confidence"]="USER_REVIEWED_TRANSCRIPTION"
    return data

def _current(db,project,version):
    row=db.execute("""SELECT fv.file_version_id,fv.sha256,fv.archive_relpath,fv.source_path,fr.project_id
                       FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
                       JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
                       WHERE fr.project_id=? AND fv.file_version_id=? AND fv.archive_relpath IS NOT NULL""",(project,version)).fetchone()
    if not row: raise ValueError("Source is missing, obsolete or outside this project")
    data=dict(row)
    archived=resolve_archive(db.root_dir,data["sha256"],data["archive_relpath"])
    if not archived.is_file() or sha256_file(archived)!=data["sha256"]:
        raise ValueError("Source archive failed verification")
    return data,archived

def _block(db,project,version,block_id):
    info,archived=_current(db,project,version)
    row=db.execute("""SELECT b.block_id,b.doc_id,b.page_index,b.heading_title AS location,b.text,b.source_type
                      FROM doc_blocks b JOIN documents d ON d.doc_id=b.doc_id
                      JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=b.file_version_id)
                      WHERE d.project_id=? AND b.file_version_id=? AND b.block_id=? AND er.status='SUCCESS'""",
                   (project,version,block_id)).fetchone()
    if not row or row["source_type"] not in _NATIVE or not row["text"]:
        raise ValueError("Choose exact native, successfully extracted quote evidence")
    block=dict(row)
    return info,archived,block

def _copy(global_db,info,path,detail):
    vault=Path(global_db.root_dir)/"private-reuse"
    digest,rel,_,_=capture_original(path,vault,expected_sha=info["sha256"])
    # Store no mutable source absolute path or project original file link.
    return {"source_project":info["project_id"],"source_version":info["file_version_id"],
            "source_sha256":digest,"private_archive_relpath":rel,
            "filename":Path(info["source_path"]).name,**detail}

def _latest(conn,record_id):
    return conn.execute("SELECT * FROM private_reuse_events WHERE record_id=? ORDER BY revision DESC LIMIT 1",(record_id,)).fetchone()

def _event(global_db,kind,payload,sources,reason,replace_id=None):
    _check(global_db)
    with global_db.transaction() as conn:
        if replace_id:
            prior=_latest(conn,replace_id)
            if not prior or prior["action"]!="PUBLISHED" or prior["kind"]!=kind:
                raise ValueError("Replacement requires an active record of the same kind")
            record_id=replace_id;revision=prior["revision"]+1
        else:
            # Exact duplicate should not create another active record.
            source_key=json.dumps(sources,ensure_ascii=False,sort_keys=True)
            payload_key=json.dumps(payload,ensure_ascii=False,sort_keys=True)
            record_id=hashlib.sha256((kind+"\n"+source_key+"\n"+payload_key).encode()).hexdigest()
            prior=_latest(conn,record_id)
            if prior:
                if prior["action"]=="PUBLISHED":
                    return dict(prior)
                raise ValueError("Record was revoked; preserve history and use an explicit different source or correction")
            revision=1
        event_id=uuid.uuid4().hex
        conn.execute("""INSERT INTO private_reuse_events(event_id,record_id,revision,kind,action,payload_json,sources_json,reason,created_at)
                     VALUES (?,?,?,?,?,?,?,?,?)""",(event_id,record_id,revision,kind,"PUBLISHED",json.dumps(payload,ensure_ascii=False,sort_keys=True),
                       json.dumps(sources,ensure_ascii=False,sort_keys=True),reason,datetime.now(timezone.utc).isoformat()))
        return dict(_latest(conn,record_id))

def publish_quote(db,global_db,project,version,block_id,raw,*,confirmed=False,reason="",replace_id=None):
    _project(db,project);_check(global_db);reason=_reason(reason,confirmed)
    payload=normalize_quote(raw)
    info,path,block=_block(db,project,version,block_id)
    # Require the transcribed price, currency and unit to appear in this bounded native block.
    # Semantic association and other metadata still require explicit human review.
    text=block["text"].casefold().replace("²","2").replace("³","3")
    numbers=set()
    for token in re.findall(r"(?<![\d.])[0-9]+(?:\.[0-9]+)?(?![\d.])",text):
        try: numbers.add(Decimal(token))
        except InvalidOperation: pass
    if Decimal(payload["unit_price"]) not in numbers or not all(re.search(r"(?<!\w)"+re.escape(payload[k].casefold())+r"(?!\w)",text) for k in ("currency","unit")):
        raise ValueError("Selected native source block does not contain the transcribed price, currency and unit")
    # Exact native text is retained, with user-reviewed metadata distinct from extracted facts.
    source=_copy(global_db,info,path,{"block_id":block["block_id"],"page_index":block["page_index"],
                                     "locator":block["location"],"excerpt":block["text"],
                                     "excerpt_sha256":hashlib.sha256(block["text"].encode()).hexdigest()})
    return _event(global_db,"QUOTE",payload,[source],reason,replace_id)

def publish_outcome(db,global_db,project,run_id,*,confirmed=False,reason="",replace_id=None):
    _project(db,project);_check(global_db);reason=_reason(reason,confirmed)
    row=db.execute("""SELECT w.payload_json,r.decision,r.note FROM engineering_work_runs w JOIN engineering_work_reviews r ON r.run_id=w.run_id
                      WHERE w.project_id=? AND r.project_id=? AND w.run_id=? AND w.state='PROPOSED'""",(project,project,run_id)).fetchone()
    if not row or row["decision"]!="APPROVE":
        raise ValueError("Select an explicitly reviewed and approved historical result")
    work=json.loads(row["payload_json"])
    if (work.get("request_envelope") or {}).get("journey","U03")!="U03":
        raise ValueError("Private reuse of this workflow result is not yet qualified; retain it in its project.")
    if get_engineering_context(db,project)!=work.get("engineering_context"):
        raise ValueError("Source project context changed; review outcome again")
    if not work.get("result") or not work.get("inputs") or not work.get("references"):
        raise ValueError("Incomplete historical result evidence")
    pending=[]
    for item in work["inputs"]:
        info,path=_current(db,project,item["file_version_id"])
        if item["source_sha256"]!=info["sha256"]: raise ValueError("Outcome source changed")
        pending.append((info,path,{"locator":item.get("location"),"quote":item["quote"],"field":item["field"]}))
    from src.reference_service.reference_manager import ReferenceManager
    selection=ReferenceManager(db).get_active(project) or {}
    selected={(x.get("standard_id"),x.get("source_sha256")) for x in selection.get("items",[]) if x.get("status")=="SELECTED"}
    refs=[]
    for ref in work["references"]:
        sid,digest=ref["standard_id"],ref["source_sha256"]
        if (sid,digest) not in selected: raise ValueError("Outcome reference changed")
        meta=json.loads(global_db.get_standard(sid)["meta"])
        archive=resolve_archive(global_db.root_dir,digest,meta["archive_relpath"])
        if not archive.is_file() or sha256_file(archive)!=digest: raise ValueError("Outcome reference archive invalid")
        refs.append({"standard_id":sid,"sha256":digest,"edition":ref["edition"],"locator":ref["path"]})
    sources=[_copy(global_db,info,path,detail) for info,path,detail in pending]
    payload={"run_id":run_id,"context":work["engineering_context"],"result":work["result"],
             "references":refs,"decision":"APPROVE","review_reason":row["note"],
             "confidence":"HISTORICAL_REVIEW_ONLY","can_govern_truth":False}
    return _event(global_db,"OUTCOME",payload,sources,reason,replace_id)

def revoke(global_db,record_id,*,confirmed=False,reason=""):
    _check(global_db);reason=_reason(reason,confirmed)
    with global_db.transaction() as conn:
        last=_latest(conn,record_id)
        if not last or last["action"]!="PUBLISHED": raise ValueError("No active private record")
        conn.execute("""INSERT INTO private_reuse_events(event_id,record_id,revision,kind,action,payload_json,sources_json,reason,created_at)
             VALUES (?,?,?,?,?,?,?,?,?)""",(uuid.uuid4().hex,record_id,last["revision"]+1,last["kind"],"REVOKED",last["payload_json"],
              last["sources_json"],reason,datetime.now(timezone.utc).isoformat()))
        return dict(_latest(conn,record_id))

def history(global_db,record_id=None):
    _check(global_db)
    where=" WHERE record_id=?" if record_id else ""
    params=(record_id,) if record_id else ()
    return [dict(r) for r in global_db.execute("SELECT * FROM private_reuse_events"+where+" ORDER BY record_id,revision",params).fetchall()]

def active_records(global_db,kind=None):
    _check(global_db)
    rows=global_db.execute("""SELECT e.* FROM private_reuse_events e WHERE e.action='PUBLISHED'
      AND e.revision=(SELECT MAX(revision) FROM private_reuse_events p WHERE p.record_id=e.record_id)
      ORDER BY e.created_at DESC""").fetchall()
    out=[]
    for row in rows:
        if kind and row["kind"]!=kind: continue
        record=dict(row)
        try:
            sources=json.loads(row["sources_json"])
            vault=Path(global_db.root_dir)/"private-reuse"
            for source in sources:
                path=resolve_archive(vault,source["source_sha256"],source["private_archive_relpath"])
                if not path.is_file() or sha256_file(path)!=source["source_sha256"]: raise ValueError("Source archive invalid")
                if "excerpt" in source and hashlib.sha256(source["excerpt"].encode()).hexdigest()!=source["excerpt_sha256"]:
                    raise ValueError("Stored excerpt invalid")
            record.update(payload=json.loads(row["payload_json"]),sources=sources,state="HISTORICAL_REVIEW_ONLY",can_govern_truth=False)
            if row["kind"]=="OUTCOME":
                for ref in record["payload"]["references"]:
                    meta=json.loads(global_db.get_standard(ref["standard_id"])["meta"])
                    path=resolve_archive(global_db.root_dir,ref["sha256"],meta["archive_relpath"])
                    if not path.is_file() or sha256_file(path)!=ref["sha256"]: raise ValueError("Historical reference invalid")
        except (ValueError,KeyError,TypeError,OSError):
            record.update(state="HOLD_ARCHIVE",can_govern_truth=False)
        out.append(record)
    return out

def compare_quotes(global_db,current):
    data=normalize_quote(current)
    basis=("item","specification","scope","location","unit","currency")
    comparable=[];excluded=[]
    for row in active_records(global_db,"QUOTE"):
        if row["state"]!="HISTORICAL_REVIEW_ONLY":
            excluded.append({"record_id":row["record_id"],"reason":"Source archive unavailable"})
            continue
        old=row["payload"]
        mismatch=[k for k in basis if old[k].casefold()!=data[k].casefold()]
        if old["date"]>data["date"]: mismatch.append("historical date")
        if mismatch:
            excluded.append({"record_id":row["record_id"],"reason":"Noncomparable: "+", ".join(mismatch)})
            continue
        difference=Decimal(data["unit_price"])-Decimal(old["unit_price"])
        comparable.append({"record_id":row["record_id"],"historical_quote":old,"source":row["sources"],
                           "difference":format(difference,"f"),"state":"REVIEW_PRICE_DIFFERENCE","can_adopt_price":False})
    return {"comparable":comparable,"excluded":excluded,"can_adopt_price":False}
