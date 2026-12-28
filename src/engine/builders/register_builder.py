"""Literal, source-bound register candidates, only on explicitly recognized headers.

Physical worksheet rows remain immutable extraction evidence. This builder is a
separate fact stage; no formula evaluation, missing status inference or global
identity claim. Unknown/ambiguous tables are not promoted into a register.
"""
import hashlib,json,re
from collections import Counter,defaultdict
from src.domain.facts.models import Fact,FactStatus,FactInput,ValueType

VERSION="register_builder_v2"
FACT_TYPE="project.observation.authored_register_row"
LINK_TYPE="project.observation.register_activity_reference"
MAX_ROWS=200000
MAX_ROW_BYTES=256*1024
MAX_TOTAL_BYTES=64*1024*1024
MAX_HEADER_SCAN=50
MAX_REGISTER_ROWS=10000

def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False,default=str)
def digest(x):return hashlib.sha256(canonical(x).encode("utf-8")).hexdigest()
def normalize(x):return " ".join(x.casefold().replace(".","").replace("_"," ").split()) if isinstance(x,str) else ""
def cell(column,row):
    n=column;letters=""
    while n:
        n,r=divmod(n-1,26);letters=chr(65+r)+letters
    return f"{letters}{row}"
def literal(v):return v if type(v) in (str,int,float,bool) else None
def source_id(v):return str(v) if type(v) in (int,str) and str(v).strip() else None

PROFILES={
 "RISK_REGISTER":{
  "ID":("id no","risk id","risk no","risk number"),"TITLE":("risk event","risk event (free text)"),
  "CATEGORY":("category","category (pull down category)"),
  "DESCRIPTION":("detailed description of risk event","detailed description of risk event (free text)"),
  "PHASE":("project phase","project phase (pull down)"),"PROBABILITY":("probability (p)",),"IMPACT":("impact (i)",),
  "SEVERITY":("severity (p*i)",),"OWNER":("risk owner","risk owner (pull down)"),
  "MITIGATION":("mitigation strategy",),"PLAN":("mitigation plan (risks > severity of 6)",),"COMMENTS":("comments",)},
 "RFI_REGISTER":{"ID":("rfi no","rfi id","rfi number"),"TITLE":("title","description","subject","rfi description"),"ACTIVITY_ID":("activity id","activity code","p6 activity","schedule id"),"STATUS":("status","current status","review status")},
 "SUBMITTAL_REGISTER":{"ID":("submittal no","submittal id","submittal number"),"TITLE":("title","description","subject","submittal description"),"ACTIVITY_ID":("activity id","activity code","p6 activity","schedule id"),"STATUS":("status","current status","review status")}
}
def row_digest(records):
    """Stable protected-reader row output fingerprint. No file mutation."""
    return digest(sorted((r["sheet_name"],r["row_index"],r["content"]) for r in records))

def stored_rows(db,vid):
    shape=db.execute("""SELECT COUNT(*),COALESCE(MAX(length(CAST(raw_data_json AS BLOB))),0),
        COALESCE(SUM(length(CAST(raw_data_json AS BLOB))),0) FROM register_rows WHERE file_version_id=?""",(vid,)).fetchone()
    if shape[0]>MAX_ROWS or shape[1]>MAX_ROW_BYTES or shape[2]>MAX_TOTAL_BYTES:raise ValueError("REGISTER_SOURCE_RESOURCE_HOLD")
    out=[]
    for r in db.execute("SELECT row_id,sheet_name,row_index,raw_data_json FROM register_rows WHERE file_version_id=? ORDER BY sheet_name,row_index",(vid,)):
        raw=json.loads(r["raw_data_json"]);n=r["row_index"]
        if type(n) is not int or not 1<=n<=1048576 or not isinstance(raw,dict) or any(not isinstance(k,str) or not re.fullmatch(r"col_[1-9][0-9]{0,4}",k) or int(k[4:])>16384 for k in raw):raise ValueError("REGISTER_PHYSICAL_SOURCE_SHAPE_HOLD")
        out.append({"row_id":r["row_id"],"sheet_name":r["sheet_name"],"row_index":n,"content":raw})
    return out

def matching_profile(sheet,row):
    """No fuzzy/generic ID+description heuristic."""
    for name,roles in PROFILES.items():
        if name=="RISK_REGISTER" and normalize(sheet) not in ("risk register","risk log","risks"):continue
        mapped={role:[int(k[4:]) for k,v in row["content"].items() if normalize(v) in names] for role,names in roles.items()}
        required={"ID","TITLE"}|({"CATEGORY","DESCRIPTION"} if name=="RISK_REGISTER" else set())
        if not all(mapped[k] for k in required):continue
        if any(len(v)>1 for v in mapped.values()):
            yield name,None
        else:yield name,{k:v[0] for k,v in mapped.items() if v}

class RegisterBuilder:
    def __init__(self,db):self.db=db;self.last_report=None

    def inspect(self,project_id,snapshot_id,*,verify_legacy=False):
        from src.application.services.source_recovery import _source,fact_stage
        ident,archive,meta=_source(self.db,snapshot_id)
        if ident["project_id"]!=project_id or ident["file_ext"] not in (".xlsx",".xlsm"):raise ValueError("REGISTER_NATIVE_OOXML_ONLY_HOLD")
        stage=fact_stage(self.db,snapshot_id)
        if stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":raise ValueError("REGISTER_SOURCE_DISPOSITION_REQUIRED")
        rows=stored_rows(self.db,snapshot_id);raw_sha=row_digest(rows)
        if meta.get("row_count")!=len(rows):raise ValueError("REGISTER_SOURCE_ROW_COUNT_HOLD")
        sheets=defaultdict(list)
        for r in rows:sheets[r["sheet_name"]].append(r)
        eligible=[];holds=[]
        for sheet,group in sheets.items():
            found=[(r,name,cols) for r in group if r["row_index"]<=MAX_HEADER_SCAN for name,cols in matching_profile(sheet,r)]
            if not found:continue
            if len(found)!=1 or found[0][2] is None:
                holds.append({"sheet":sheet,"state":"AMBIGUOUS_REGISTER_HEADER_HOLD","header_rows":[f[0]["row_index"] for f in found]});continue
            eligible.append((sheet,group,*found[0]))
        report={"scope":"AUTHORED_REGISTER_SOURCE_CANDIDATES_ONLY","version":VERSION,"source":ident,"source_stage":stage,
                "row_source_sha256":raw_sha,"sheets":[],"holds":holds,"can_govern_truth":False}
        # A new protected reader result has an exact fingerprint. A legacy
        # eligible register without the fingerprint requires one protected
        # readback comparison, never a new extraction run.
        expected=meta.get("register_rows_sha256")
        if expected is not None and expected!=raw_sha:raise ValueError("REGISTER_SOURCE_FINGERPRINT_HOLD")
        if eligible and expected is None and verify_legacy:
            from pathlib import Path
            import tempfile,shutil
            from src.infra.services.document_reader_process import execute_reader
            with tempfile.TemporaryDirectory(prefix="register-source-proof-") as tmp:
                p=Path(tmp)/("source"+ident["file_ext"]);shutil.copyfile(archive,p)
                rr=execute_reader("excel",p,{"doc_id":"register-readback","file_version_id":snapshot_id,"source_sha256":ident["source_sha256"],"run_id":ident["extraction_run_id"]},include_appenders=False)
            if not rr.success or row_digest([r["data"] for r in rr.records if r["type"]=="register_row"])!=raw_sha:
                raise ValueError("REGISTER_LEGACY_ORIGINAL_READBACK_MISMATCH_HOLD")
            report["source_binding"]="EXACT_PROTECTED_LEGACY_READBACK"
        else:report["source_binding"]="PROTECTED_INTAKE_FINGERPRINT" if expected is not None else "LEGACY_RECEIPT_RECHECK_REQUIRED"
        for sheet,group,header,name,cols in eligible:
            body=[r for r in group if r["row_index"]>header["row_index"]]
            if len(body)>MAX_REGISTER_ROWS:holds.append({"sheet":sheet,"state":"REGISTER_ROW_BUDGET_HOLD"});continue
            header_cells={k:{"column":v,"cell":cell(v,header["row_index"]),"literal":header["content"].get(f"col_{v}")} for k,v in cols.items()}
            ids=Counter(source_id(r["content"].get(f"col_{cols['ID']}")) for r in body)
            dispositions=[]
            for r in body:
                n=r["row_index"];raw=r["content"];rid=source_id(raw.get(f"col_{cols['ID']}"));title=literal(raw.get(f"col_{cols['TITLE']}"))
                fields={k:{"cell":cell(v,n),"raw_cell":raw.get(f"col_{v}"),"state":"FORMULA_OR_CACHE_HELD" if isinstance(raw.get(f"col_{v}"),dict) else "AUTHORED_LITERAL" if f"col_{v}" in raw else "NO_STORED_VALUE"} for k,v in cols.items()}
                if name=="RISK_REGISTER":
                    other=any(k not in (f"col_{cols['ID']}",f"col_{cols.get('SEVERITY',0)}") for k in raw)
                else:other=any(k!=f"col_{cols['ID']}" for k in raw)
                if not isinstance(title,str) or not title.strip():
                    state="MISSING_EVENT_OR_TITLE_HOLD" if other else "TEMPLATE_SLOT_NO_FACT"
                elif rid is None:state="MISSING_LITERAL_ID_HOLD"
                elif ids[rid]!=1:state="DUPLICATE_LITERAL_ID_HOLD"
                else:state="AUTHORED_ROW_CANDIDATE"
                dispositions.append({"row":n,"row_id":r["row_id"],"row_sha256":digest(raw),"state":state,"source_id":rid,
                                     "fields":fields if state!="TEMPLATE_SLOT_NO_FACT" else {"ID":fields["ID"],**({"SEVERITY":fields["SEVERITY"]} if "SEVERITY" in fields else {})}})
            report["sheets"].append({"sheet":sheet,"profile":name,"header_row":header["row_index"],"header_row_id":header["row_id"],
              "header_sha256":digest(header["content"]),"header_fields":header_cells,"dispositions":dispositions,"counts":dict(Counter(r["state"] for r in dispositions))})
        if len(canonical(report).encode("utf-8"))>6*1024*1024:raise ValueError("REGISTER_REVIEW_RECEIPT_BUDGET_HOLD")
        return report

    def facts_from_report(self,project_id,report):
        if report["source_binding"]=="LEGACY_RECEIPT_RECHECK_REQUIRED" and report["sheets"]:raise ValueError("REGISTER_LEGACY_SOURCE_BINDING_MISSING")
        facts=[];now=self.db._ts();ident=report["source"];vid=ident["file_version_id"]
        for s in report["sheets"]:
            for r in s["dispositions"]:
                if r["state"]!="AUTHORED_ROW_CANDIDATE":continue
                scope=digest([ident["source_path"],s["sheet"],s["profile"]])
                subj=scope+":"+r["source_id"]
                base={"sheet_or_section":s["sheet"],"row_or_paragraph":r["row"],"source_type":ident["file_ext"][1:],
                      "source_file":ident["source_path"],"source_sha256":ident["source_sha256"],"extraction_run_id":ident["extraction_run_id"],
                      "row_id":r["row_id"],"row_sha256":r["row_sha256"],"header_row":s["header_row"],"header_row_id":s["header_row_id"],"header_sha256":s["header_sha256"],
                      "source_profile":s["profile"],"cells":{k:v["cell"] for k,v in r["fields"].items()},"header_cells":{k:v["cell"] for k,v in s["header_fields"].items()}}
                f=Fact(fact_id="register_"+digest([vid,r["row_id"],s["profile"]]),project_id=project_id,fact_type=FACT_TYPE,subject_kind="register_item",subject_id=subj,
                       as_of={"file_version_id":vid},value_type=ValueType.JSON,value={"profile":s["profile"],"source_id":r["source_id"],"fields":r["fields"],"authority":"AUTHORED_SOURCE_CANDIDATE_ONLY"},status=FactStatus.CANDIDATE,method_id=VERSION,created_at=now,updated_at=now,inputs=[FactInput(file_version_id=vid,location=base)])
                facts.append(f)
                act=r["fields"].get("ACTIVITY_ID",{}).get("raw_cell")
                if source_id(act):
                    facts.append(Fact(fact_id="register_activity_"+digest([vid,r["row_id"]]),project_id=project_id,fact_type=LINK_TYPE,subject_kind="register_item",subject_id=subj,
                      as_of={"file_version_id":vid},value_type=ValueType.TEXT,value=source_id(act),status=FactStatus.CANDIDATE,method_id=VERSION,created_at=now,updated_at=now,
                      inputs=[FactInput(file_version_id=vid,location={**base,"cell":r["fields"]["ACTIVITY_ID"]["cell"]})]))
        return facts

    def build(self,project_id,snapshot_id):
        self.last_report=self.inspect(project_id,snapshot_id,verify_legacy=True)
        return self.facts_from_report(project_id,self.last_report)
