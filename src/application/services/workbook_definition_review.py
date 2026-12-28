"""Current exact native workbook definitions; archived source only.
Legacy selected source inventory is separate immutable recovery, not overwrite.
"""
from __future__ import annotations
import json,re
from src.engine.extractors.workbook_native_definitions import validate,FAMILIES,RECORD_TYPE,MAX_RECORD,MAX_RECORDS,MAX_TOTAL,SCHEMA
from src.engine.extractors.pdfium_vector_evidence import canonical,digest
from src.application.services.source_recovery import _source,_rows,_append
from src.engine.extractors.excel_note_source import _cell
PACKET="WORKBOOK_RAW_DEFINITION_PACKET"
MANIFEST="WORKBOOK_RAW_DEFINITION_MANIFEST"
def _original(archive,ident):
    from src.infra.services.document_reader_process import execute_document_review
    p,*_=execute_document_review(archive,ident["source_sha256"],{"kind":"workbook_native_definition_inventory"},suffix=".xlsx",timeout=90)
    validate(p["receipt"],p["records"],ident["source_sha256"])
    return p["receipt"],p["records"]
def _persisted(db,ident,meta):
    m=meta.get("workbook_native_definitions")
    if not isinstance(m,dict):return None
    if m.get("status")=="SOURCE_DEFINITIONS_HELD":raise ValueError("Original workbook definition intake held.")
    raw=db.execute("""SELECT native_or_derivative_id,CASE WHEN length(CAST(raw_json AS BLOB))<=? THEN raw_json END,derivative_sha256
      FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT ?""",
      (MAX_RECORD,ident["file_version_id"],ident["extraction_run_id"],RECORD_TYPE,MAX_RECORDS+1)).fetchall()
    rows=[]
    for key,b,h in raw:
        if b is None or h!=ident["source_sha256"]:raise ValueError("Native workbook source record custody mismatch")
        rec=json.loads(b)
        if rec.get("id")!=key:raise ValueError("Native workbook source record identity mismatch")
        rows.append(rec)
    validate(m,rows,ident["source_sha256"]);return m,rows
def _old_receipts(db,ident):
    rows=_rows(db,ident)
    manifests=[r for r in rows if r["status"]==MANIFEST]
    if len(manifests)>1:raise ValueError("Ambiguous original workbook review manifest")
    if not manifests:return None
    mr=manifests[0];body=mr["payload"]["body"];m=body["receipt"];ids=body["packet_ids"]
    if not isinstance(ids,list) or len(ids)>16 or len(ids)!=len(set(ids)):raise ValueError("Invalid workbook review packet identities")
    records=[];byid={r["receipt_id"]:r for r in rows if r["status"]==PACKET}
    for i,rid in enumerate(ids):
        r=byid.get(rid)
        if not r or r["payload"]["body"].get("packet_index")!=i or r["payload"]["body"].get("record_set_sha256")!=m["record_set_sha256"]:raise ValueError("Missing or stale workbook review packet")
        records.extend(r["payload"]["body"]["records"])
    validate(m,records,ident["source_sha256"])
    return m,records,mr["receipt_id"]
def read_current(db,vid):
    ident,archive,meta=_source(db,vid)
    if ident["file_ext"] not in (".xlsx",".xlsm"):raise ValueError("Select one current original native XLSX/XLSM workbook.")
    stored=_persisted(db,ident,meta)
    if stored:
        m,rows=stored
        fresh=_original(archive,ident)
        if fresh!=(m,rows):raise ValueError("Current protected original workbook source evidence differs.")
        return {"source":ident,"receipt":m,"records":rows,"reinspection_receipt_id":None,"can_govern_truth":False}
    old=_old_receipts(db,ident)
    if old:
        m,rows,rid=old
        return {"source":ident,"receipt":m,"records":rows,"reinspection_receipt_id":rid,"can_govern_truth":False}
    m,rows=_original(archive,ident)
    plan={"source":ident,"assessment_sha256":digest([ident,SCHEMA])}
    batches=[];batch=[];size=0
    for r in rows:
        n=len(canonical(r).encode())+1
        if batch and size+n>2*1024*1024:batches.append(batch);batch=[];size=0
        batch.append(r);size+=n
    if batch:batches.append(batch)
    if len(batches)>16:raise ValueError("Bounded workbook definition receipt packet limit")
    ids=[]
    # Each packet has a fixed deterministic identity; no completed manifest
    # until every exact packet exists. Interrupted replay deduplicates by hash.
    for i,b in enumerate(batches):
        body={"packet_index":i,"record_set_sha256":m["record_set_sha256"],"records":b}
        ids.append(_append(db,plan,"DISPOSITION",PACKET,0,body,digest([ident,SCHEMA,"packet",i,m["record_set_sha256"]])))
    body={"receipt":m,"packet_ids":ids}
    rid=_append(db,plan,"DISPOSITION",MANIFEST,0,body,digest([ident,SCHEMA,"manifest",m["record_set_sha256"]]))
    saved=_old_receipts(db,ident)
    if saved!=(m,rows,rid):raise ValueError("Immutable workbook reinspection receipt differs.")
    return {"source":ident,"receipt":m,"records":rows,"reinspection_receipt_id":rid,"can_govern_truth":False}
def view(db,vid,sheet=None,cell=None):
    v=read_current(db,vid);rows=v.pop("records");families={k:[x for r in rows if r["kind"]==k for x in r["rows"]] for k in FAMILIES}
    if sheet is None and cell is None:
        return {**v,"names":families["names"],"sheets":families["sheets"],"validation":families["validation"],"relationship_declarations":families["relations"],"formula_descriptor_count":len(families["formulas"])}
    if not isinstance(sheet,str) or not _cell(cell):raise ValueError("Select exact authored worksheet name and cell coordinate.")
    ss=[s for s in families["sheets"] if s["attributes"].get("name")==sheet]
    if len(ss)!=1:raise ValueError("Exact native worksheet not available.")
    ff=[f for f in families["formulas"] if f["sheet_ordinal"]==ss[0]["ordinal"] and f["cell_attributes"].get("r")==cell]
    if len(ff)!=1:raise ValueError("No unique authored formula descriptor at selected cell.")
    f=ff[0];at=f["formula_attributes"];master=None
    if at.get("t")=="shared" and f["formula_text"] is None:
        hits=[x for x in families["formulas"] if x["sheet_ordinal"]==f["sheet_ordinal"] and x["formula_attributes"].get("t")=="shared" and x["formula_attributes"].get("si")==at.get("si") and x["formula_text"] is not None]
        if len(hits)==1:master=hits[0]
    letters=re.match(r"[A-Z]+",cell)[0];column=0
    for ch in letters:column=26*column+ord(ch)-64
    row_no=int(cell[len(letters):]);rr=db.execute("SELECT raw_data_json FROM register_rows WHERE file_version_id=? AND sheet_name=? AND row_index=? AND length(CAST(raw_data_json AS BLOB))<=4194304",(vid,sheet,row_no)).fetchall()
    primary=json.loads(rr[0][0]).get(f"col_{column}") if len(rr)==1 else None
    return {**v,"sheet":sheet,"cell":cell,"exact_formula_descriptor":f,"authored_shared_group_master":master,
      "primary_cached_or_expanded_projection":primary,"projection_authority":"READER_DERIVED_UNVERIFIED_NOT_ORIGINAL_FORMULA_TEXT",
      "calculation_verified":False}
