"""Export an immutable, review-only dossier from a saved engineering work record."""
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile

from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.file_inspector_presentation import verified_inspector_archive,resolve_inspector_version

def _dump(v):
    return json.dumps(v,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+"\n"

def _current(db,global_db,project_id,query,work):
    ctx=work["engineering_context"]
    if not validate_current_context(ctx) or get_engineering_context(db,project_id)!=ctx:
        raise ValueError("Engineering context changed. Run the task again before export.")
    journey=work["request_envelope"]["journey"]
    inputs=work["inputs"]
    if journey in ("U01","U03"):
        from src.application.services.engineering_quantity_workflow import _validate_bound_inputs
        if not work["references"]:raise ValueError("Exact selected reference is missing.")
        _validate_bound_inputs(db,global_db,project_id,ctx,inputs,work["references"][0],target=journey)
    elif journey=="U02":
        from src.application.services.engineering_document_workflow import _versions,_identity,_compare,_read
        prior,current=_versions(db,project_id,query)
        if [_identity(prior,"previous"),_identity(current,"current")]!=inputs or _compare(_read(db,prior),_read(db,current))!=work["result"]["issues"]:
            raise ValueError("Revision evidence changed. Compare again before export.")
    elif journey=="U04":
        from src.application.services.engineering_boq_workflow import _current_check
        from src.infra.persistence.original_archive import sha256_file
        _current_check(db,project_id,ctx,inputs)
        root=Path(db.root_dir).resolve();p=root/work["result"]["workbook"]["relative_path"]
        if not p.resolve().is_relative_to(root) or not p.is_file() or sha256_file(p)!=work["result"]["workbook"]["sha256"]:
            raise ValueError("Separate verified BOQ workbook is missing or changed.")
    elif journey=="U05":
        from src.application.services.engineering_schedule_workflow import _verify
        _verify(db,project_id,query,ctx,inputs)
    else:raise ValueError("This saved route is not qualified for dossier export.")
    for item in inputs:
        v=resolve_inspector_version(db,file_version_id=item["file_version_id"])
        if (v["sha256"],v["source_path"])!=(item["source_sha256"],item["source_path"]):
            raise ValueError("Saved source identity changed.")
        verified_inspector_archive(db,v)

def _literal(v):
    x=v if isinstance(v,str) else json.dumps(v,ensure_ascii=False,sort_keys=True,allow_nan=False)
    # CSV can be opened as a spreadsheet; never emit an active formula.
    if x.lstrip().startswith(("=","+","-","@","\t","\r")) or x.startswith(("\t","\r","\n")):return "'"+x
    return x

def _rows(packet):
    rows=[["Section","Field","Value"],["Authority","Status",packet["status"]],["Authority","Can certify","false"]]
    for section in ("context","method","result","review"):
        v=packet[section]
        for k,val in (v.items() if isinstance(v,dict) else [("value",v)]):rows.append([section,k,_literal(val)])
    for section in ("revision_of","continuation_of"):
        if packet.get(section):
            for k,val in packet[section].items():rows.append([section,k,_literal(val)])
    for section in ("sources","references","checks","holds"):
        for idx,value in enumerate(packet[section],1):rows.append([section,str(idx),_literal(value)])
    return rows

def export_engineering_dossier(db,global_db,project_id,run_id,*,project_output=None):
    if not isinstance(run_id,str) or not re.fullmatch(r"[a-f0-9]{32}",run_id) or db.project_id!=project_id:
        raise ValueError("Exact mounted project and saved run required.")
    row=db.execute("SELECT state,query,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
    if not row or row[0]!="PROPOSED":raise ValueError("Only complete proposed work can be exported.")
    review=db.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",(project_id,run_id)).fetchone()
    if review and review[0]!="APPROVE":raise ValueError("Rejected or revision-requested work cannot be exported as current.")
    work=json.loads(row[2]);envelope=work["request_envelope"]
    _current(db,global_db,project_id,row[1],work)
    packet={"format":"serapeum-engineering-dossier-v1","run_id":run_id,"project_id":project_id,
        "status":"STAGE_REVIEW_RECORDED_NOT_CERTIFIED" if review else "PROPOSED_REVIEW_ONLY","can_govern_truth":False,
        "journey":envelope["journey"],"context":work["engineering_context"],"method":envelope.get("method"),
        "sources":work["inputs"],"references":work["references"],"checks":envelope.get("checks",[]),
        "holds":envelope.get("holds",[]),"result":work["result"],
        "review":dict(zip(("decision","reason","timestamp"),review)) if review else None}
    for lineage in ("revision_of","continuation_of"):
        if envelope.get(lineage):packet[lineage]=envelope[lineage]
    raw=_dump(packet);digest=hashlib.sha256(raw.encode("utf-8")).hexdigest()
    rows=_rows(packet);buf=io.StringIO(newline="");csv.writer(buf,lineterminator="\r\n").writerows(rows)
    state_root=Path(db.root_dir).resolve()
    from src.application.services.project_intake import is_link,project_output_folders
    if project_output is not None:
        destination="Deliverables" if review else "Working"
        if project_output != destination:
            raise ValueError("Review status changed. Reopen the saved result before exporting.")
        if state_root.name != ".serapeum":
            raise ValueError("A mounted project output folder is required.")
        root=state_root.parent
        folder=project_output_folders(root)[destination]
    else:
        root=state_root
        folder=root/"engineering_work_products"
        folder.mkdir(exist_ok=True)
    if is_link(folder) or folder.resolve().parent!=root:raise ValueError("Unsafe work-product folder.")
    dest=folder/(run_id+"-"+digest[:16])
    def check(path):
        if not path.is_dir() or is_link(path) or path.resolve().parent!=folder.resolve():
            raise ValueError("Unsafe dossier destination.")
        j=path/"dossier.json";c=path/"dossier.csv"
        if not j.is_file() or not c.is_file() or is_link(j) or is_link(c):
            raise ValueError("Dossier incomplete or unsafe.")
        if j.read_bytes()!=raw.encode("utf-8"):raise ValueError("JSON dossier differs from saved record.")
        with c.open("r",encoding="utf-8-sig",newline="") as f:
            if list(csv.reader(f))!=rows:raise ValueError("CSV dossier differs from saved record.")
        return {"relative_path":path.relative_to(root).as_posix(),"status":packet["status"],
            "sha256":{"dossier.json":digest,"dossier.csv":hashlib.sha256(c.read_bytes()).hexdigest()}}
    if dest.exists() or dest.is_symlink():return check(dest)
    temp=Path(tempfile.mkdtemp(prefix=".dossier-",dir=folder))
    try:
        (temp/"dossier.json").write_bytes(raw.encode("utf-8"))
        (temp/"dossier.csv").write_bytes(buf.getvalue().encode("utf-8-sig"))
        check(temp)
        _current(db,global_db,project_id,row[1],work)
        newer=db.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",(project_id,run_id)).fetchone()
        if (tuple(newer) if newer else None)!=(tuple(review) if review else None):
            raise ValueError("Review changed during export; retry.")
        if dest.exists() or dest.is_symlink():return check(dest)
        temp.rename(dest)
        return check(dest)
    finally:
        if temp.is_dir():shutil.rmtree(temp)
