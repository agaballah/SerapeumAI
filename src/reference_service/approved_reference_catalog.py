"""Small audited official reference catalogue; fixed source bytes, not model authority."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

DOI = "10.6028/NIST.SP.811e2008"
PDF_URL = "https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication811e2008.pdf"
SHA = "788dd8f0bcb0ec06e40c300690266742532a7e760a93be57764b77ed0ef3482f"
TITLE = "NIST SP 811"
EDITION = "2008, second printing November 2008"
PAGES = [24, 25]
MAX_BYTES = 4 * 1024 * 1024
PROVENANCE = {
    "doi": DOI, "official_source_url": PDF_URL,
    "publisher_record": "https://www.nist.gov/publications/guide-use-international-system-units-si?pub_id=200349",
    "rights_url": "https://www.nist.gov/open/license",
    "authors": ["Ambler Thompson", "Barry N. Taylor"],
    "attribution": "Republished courtesy of the National Institute of Standards and Technology.",
    "selected_physical_pages": PAGES, "printed_pages": [12, 13],
    "section_scope": "Section 6, 6.1 and beginning of 6.2 (6.2.1); physical pages 24–25 only",
    "rights_scope": "NIST-authored selected body pages only; Appendix B contains IEEE copyright material and is excluded from indexing/republication; complete original retained for private local source custody only, never distributed with application.",
    "applicability": "Consultative fixed 2008 SI writing guidance; not current SI edition or governing professional authority.",
    "whole_source_redistribution_permitted": False,
}
META = dict(code=TITLE, edition=EDITION, region="International SI guidance", publisher="NIST", source_type="MANUAL", share_confirmed=True, selected_native_pages=PAGES)


def known_name(name):
    import re
    return bool(re.search(r"\bnist[ _-]*(?:sp|special[ _-]*publication)[ _-]*811(?=[ _.-]|$)", str(name), re.I)) or str(name).casefold()=="nistspecialpublication811e2008.pdf"


def require_known_scope(digest, declared, pages):
    """A known mixed-rights original cannot be widened via a generic import."""
    if digest != SHA:
        if str(declared.get("code", "")).strip().casefold() == TITLE.casefold():
            raise ValueError("NIST SP 811 exact approved edition/source bytes required")
        return None
    if any(declared.get(k) != META[k] for k in ("code", "edition", "region", "publisher", "source_type")) or pages != PAGES:
        raise ValueError("NIST SP 811 authorized identity and physical pages 24–25 only; whole original redistribution prohibited")
    return json.loads(json.dumps(PROVENANCE))


def existing(global_db):
    from src.infra.persistence.original_archive import resolve_archive, sha256_file
    for row in global_db.execute("SELECT id,meta FROM standards").fetchall():
        meta=json.loads(row[1]);
        if meta.get("source_sha256") != SHA: continue
        if meta.get("reference_provenance") != PROVENANCE:
            raise ValueError("Existing official reference scope differs; explicit review required")
        original=resolve_archive(global_db.root_dir,SHA,meta["archive_relpath"])
        if not original.is_file() or sha256_file(original)!=SHA:
            raise ValueError("Existing official reference original missing/corrupt")
        clauses=global_db.execute("SELECT path,text,meta FROM clauses WHERE standard_id=?",(row[0],)).fetchall()
        if len(clauses)!=len(PAGES) or {json.loads(c[2]).get("page_no") for c in clauses}!=set(PAGES):
            raise ValueError("Existing official reference selected pages incomplete")
        from src.reference_service.native_reference_pages import verify_indexed_clause
        for c in clauses: verify_indexed_clause(original,meta["source_path"],c[0],c[1],json.loads(c[2]))
        return {"standard_id":row[0],"file_version_id":meta["file_version_id"],"source_sha256":SHA,"clause_spans":len(clauses),"unchanged":True}
    return None


def admit_project_candidate(db, global_db, project, version, *, confirmed_share=False):
    if confirmed_share is not True or db.project_id!=project:
        raise ValueError("Explicit active-project reference admission required")
    from src.infra.persistence.original_archive import current_mounted_source_matches, resolve_archive, sha256_file
    from src.compliance.standards_db import StandardsDatabase
    row=db.execute("""SELECT fv.source_path,fv.sha256,fv.archive_relpath FROM file_versions fv
         JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=?
         JOIN documents d ON d.abs_path=fv.source_path AND d.file_hash=fv.sha256 AND d.project_id=fr.project_id
         WHERE fv.file_version_id=?""",(project,version)).fetchone()
    if not row or row[1]!=SHA or not current_mounted_source_matches(db.root_dir,row[0],SHA):
        raise ValueError("Current exact approved NIST source version required")
    archived=resolve_archive(db.root_dir,SHA,row[2])
    if not archived.is_file() or sha256_file(archived)!=SHA:
        raise ValueError("Current project original archive unavailable")
    if previous:=existing(global_db): return previous
    return StandardsDatabase(global_db.db_path).import_reference_document(row[0],**META)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None


def _fetch(url):
    if url!=PDF_URL: raise ValueError("Unapproved reference source")
    req=Request(url,headers={"Accept":"application/pdf","User-Agent":"SerapeumAI/1.0 (official public reference retrieval)"},method="GET")
    with build_opener(ProxyHandler({}),_NoRedirect()).open(req,timeout=15) as response:
        if response.geturl()!=PDF_URL or response.headers.get_content_type()!="application/pdf":
            raise ValueError("Official source response identity/type differs")
        raw=response.read(MAX_BYTES+1)
    return raw


def acquire_official(db,global_db,project,doi,*,confirmed_online=False,confirmed_share=False,transport=None):
    """Fixed public DOI only. No project content, credentials, URLs or model input transmitted."""
    from src.compliance.standards_db import StandardsDatabase
    from src.application.services.online_reference_discovery import _validate
    from datetime import datetime,timezone
    import uuid
    doi=_validate(db,project,doi)
    if doi.casefold()!=DOI.casefold():
        return {"state":"HOLD_UNAPPROVED_SOURCE","can_govern_truth":False,"message":"No audited official source for this identifier."}
    if previous:=existing(global_db):
        return {**previous,"state":"LOCAL_AVAILABLE_NOT_SELECTED","can_govern_truth":False,"message":"Existing exact reference available for explicit edition selection."}
    if confirmed_online is not True or confirmed_share is not True:
        return {"state":"HOLD_OFFLINE","can_govern_truth":False,"message":"Explicit online and selected-source reuse confirmation required."}
    out={"receipt_id":uuid.uuid4().hex,"fetched_at":datetime.now(timezone.utc).isoformat(),"provider":"NIST official source", "query":DOI,"request_url":PDF_URL,"response_sha256":None,"state":"HOLD_ONLINE_UNAVAILABLE","can_govern_truth":False,"message":"Official original unavailable or changed; no reference adopted."}
    try:
        raw=(transport or _fetch)(PDF_URL)
        if not isinstance(raw,bytes) or len(raw)>MAX_BYTES or not raw.startswith(b"%PDF-"): raise ValueError("Bounded PDF required")
        out["response_sha256"]=hashlib.sha256(raw).hexdigest()
        if out["response_sha256"]!=SHA: raise ValueError("Official edition/source bytes differ")
        with TemporaryDirectory(prefix="official-reference-") as staging:
            path=Path(staging)/"NIST_SP_811_2008_Guide.pdf";path.write_bytes(raw)
            result=StandardsDatabase(global_db.db_path).import_reference_document(path,**META)
        if result["clause_spans"]!=len(PAGES):raise ValueError("Selected reference source pages incomplete")
        out.update(result,state="IMPORTED_NOT_SELECTED",message="Selected authorized NIST body pages indexed; fixed edition remains review-only. Explicit project edition selection required.")
    except (ValueError,OSError,RuntimeError): pass
    with db.transaction() as conn:
        conn.execute("INSERT INTO online_reference_discovery(receipt_id,project_id,query,fetched_at,result_json) VALUES (?,?,?,?,?)",(out["receipt_id"],project,DOI,out["fetched_at"],json.dumps(out,ensure_ascii=False,sort_keys=True)))
    return out
