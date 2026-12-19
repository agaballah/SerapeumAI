"""Optional publisher-metadata discovery. No model, project upload, or automatic adoption."""
from datetime import datetime, timezone
import hashlib
import json
import re
import uuid
from urllib.parse import urlencode, quote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from src.reference_service.reference_manager import ReferenceManager

PROVIDER="Crossref publisher-deposited metadata"
ENDPOINT="https://api.crossref.org/works"
MAX_BODY=512*1024
MAX_RESULTS=5
DOI_RE=re.compile(r"^10\.\d{4,9}/[^\s<>]+$",re.I)

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def _fetch(url):
    # The destination is constructed here, never taken from untrusted results.
    # Ignore ambient proxy settings and forbid all redirects.
    if not url.startswith(ENDPOINT+"?") and not url.startswith(ENDPOINT+"/10."):
        raise ValueError("Unexpected discovery endpoint")
    opener=build_opener(ProxyHandler({}),_NoRedirect())
    req=Request(url,headers={"Accept":"application/json","User-Agent":"SerapeumAI/1.0 (public reference metadata discovery)"},method="GET")
    with opener.open(req,timeout=8) as response:
        raw=response.read(MAX_BODY+1)
        if len(raw)>MAX_BODY:
            raise ValueError("Metadata response exceeds bounded size")
        return raw

def _text(value,limit=350):
    return " ".join(value.split())[:limit] if isinstance(value,str) else ""

def _first(value):
    return _text(value[0]) if isinstance(value,list) and value else ""

def _safe_url(value):
    string=_text(value,350)
    try:
        parsed=urlsplit(string)
        if parsed.scheme=="https" and parsed.hostname and not parsed.username and not parsed.password:
            return string
    except ValueError:
        pass
    return ""

def _candidate(item):
    if not isinstance(item,dict): return None
    doi=_text(item.get("DOI"))
    title=_first(item.get("title"))
    publisher=_text(item.get("publisher"))
    if not DOI_RE.fullmatch(doi) or not title or not publisher:
        return None
    published=item.get("published") or item.get("issued") or {}
    dates=published.get("date-parts",[]) if isinstance(published,dict) else []
    parts=dates[0] if isinstance(dates,list) and dates and isinstance(dates[0],list) else []
    published_date="-".join(str(i) for i in parts[:3]) if parts and all(type(i) is int for i in parts[:3]) else "UNKNOWN"
    raw_licenses=item.get("license")
    licenses=[]
    for entry in raw_licenses[:8] if isinstance(raw_licenses,list) else []:
        if isinstance(entry,dict):
            link=_safe_url(entry.get("URL"))
            if link: licenses.append(link)
    return {"title":title,"publisher":publisher,"doi":doi,
            "origin":"https://doi.org/"+quote(doi,safe="/"),"type":_text(item.get("type")) or "UNKNOWN",
            "published_date":published_date,"edition":_text(item.get("edition-number") or item.get("version")) or "UNKNOWN",
            "licensing":licenses or ["UNKNOWN"],"state":"PROPOSED_METADATA_ONLY",
            "authority":"PUBLISHER_DEPOSITED_METADATA_NOT_GOVERNING_TEXT","can_govern_truth":False}

def _validate(db,project,query):
    if not project or db.project_id!=project:
        raise ValueError("Active project required")
    if not isinstance(query,str) or not query.strip() or len(query)>160 or any(ord(c)<32 for c in query):
        raise ValueError("Enter a short public reference title, code or DOI")
    return query.strip()

def discover(db,global_db,project,query,*,confirmed_public=False,transport=None):
    """Search local selected references first; only a separate human confirmation permits a GET.

    No document bytes, history, project identity, model context or file paths are sent.
    Only user-entered public search text is encoded; all remote metadata is data.
    """
    query=_validate(db,project,query)
    local=ReferenceManager(db).retrieve_pinned_references(project,global_db,query)
    if local:
        return {"state":"LOCAL_SELECTED_REVIEW_ONLY","local":local,"candidates":[],"can_govern_truth":False}
    if confirmed_public is not True:
        return {"state":"HOLD_OFFLINE","candidates":[],"message":"No selected local reference. Online discovery requires explicit consent.","can_govern_truth":False}
    # Only a fixed publisher registry endpoint, no arbitrary URL, browser cookie or model input.
    if DOI_RE.fullmatch(query):
        url=ENDPOINT+"/"+quote(query,safe="/")
    else:
        url=ENDPOINT+"?"+urlencode({"query.bibliographic":query,"rows":MAX_RESULTS})
    at=datetime.now(timezone.utc).isoformat()
    out={"receipt_id":uuid.uuid4().hex,"state":"HOLD_ONLINE_UNAVAILABLE","provider":PROVIDER,
         "fetched_at":at,"query":query,"request_url":url,"response_sha256":None,
         "candidates":[],"can_govern_truth":False,"message":"Reference not available; affected work remains held."}
    try:
        raw=(transport or _fetch)(url)
        if not isinstance(raw,bytes) or len(raw)>MAX_BODY: raise ValueError("Invalid response")
        out["response_sha256"]=hashlib.sha256(raw).hexdigest()
        payload=json.loads(raw)
        if not isinstance(payload,dict) or payload.get("status")!="ok":
            raise ValueError("Invalid registry response")
        message=payload.get("message")
        if not isinstance(message,dict): raise ValueError("Invalid registry message")
        items=message.get("items",[message])
        if not isinstance(items,list): raise ValueError("Invalid registry items")
        candidates=[c for i in items[:MAX_RESULTS] if (c:=_candidate(i)) is not None]
        # Prefer records identified by depositors as standards; do not infer applicability.
        candidates.sort(key=lambda c:c["type"]!="standard")
        if candidates:
            out.update(state="PROPOSED_METADATA_ONLY",candidates=candidates,
                       message="Publisher metadata only. Obtain the authorized original, verify edition/licensing and select it locally before engineering use.")
        else:
            out.update(state="HOLD_NO_SOURCE",message="No identifiable publisher record. Obtain an authorized original manually.")
    except Exception:
        # No endpoint error body or untrusted instructions are displayed or executed.
        pass
    with db.transaction() as conn:
        conn.execute("INSERT INTO online_reference_discovery(receipt_id,project_id,query,fetched_at,result_json) VALUES (?,?,?,?,?)",
                     (out["receipt_id"],project,query,at,json.dumps(out,ensure_ascii=False,sort_keys=True)))
    return out

def history(db,project):
    if not project or db.project_id!=project:
        raise ValueError("Active project required")
    return [json.loads(r[0]) for r in db.execute(
        "SELECT result_json FROM online_reference_discovery WHERE project_id=? ORDER BY fetched_at DESC LIMIT 20",(project,)).fetchall()]
