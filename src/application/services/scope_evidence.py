"""Rank bounded current-source scope excerpts; never infer governing authority."""
from __future__ import annotations

OPERATIVE = (
    "shall", "must", "supply", "install", "provide", "include", "exclude",
    "obligation", "responsible", "توريد", "تركيب", "تنفيذ", "يلتزم",
    "يشمل", "تشمل", "استبعاد", "لا يشمل", "غير مشمول",
)
SUBJECT = ("scope", "works", "particulars", "addendum", "نطاق", "مجال", "الأعمال", "ملحق")

def _score(row):
    text = str(row.get("text") or "").casefold()
    # Cover/title-only text should not crowd out operative language.
    operative = sum(term in text for term in OPERATIVE)
    subject = sum(term in text for term in SUBJECT)
    return (operative, min(subject, 3), min(len(text.strip()), 200))

def rank_scope_candidates(*groups, limit=6, max_limit=6):
    """Select across distinct current sources; preserve evidence exactly as read.

    All inputs were checked by search_current_evidence. The selected set
    remains bounded support, not a determination of the contractual hierarchy.
    """
    unique = {}
    for group in groups:
        for row in group:
            unique.setdefault((row["file_version_id"], row["block_id"]), row)
    ranked = sorted(unique.values(), key=_score, reverse=True)
    chosen, sources, keys = [], set(), set()
    maximum=max(0,min(int(limit),int(max_limit),60))
    # Retain diverse operative excerpts (including disagreeing sources);
    # ignore zero-signal front matter in this first pass.
    for row in ranked:
        if len(chosen)>=maximum or len(sources)>=min(maximum,3):
            break
        source=row.get("source_path")
        if source in sources or _score(row)[0]==0:
            continue
        chosen.append(row);sources.add(source);keys.add((row["file_version_id"],row["block_id"]))
    for row in ranked:
        if len(chosen)>=maximum:
            break
        key=(row["file_version_id"],row["block_id"])
        if key not in keys:
            chosen.append(row);keys.add(key)
    return chosen


def retrieve_scope_candidates(db,project_id,query="project scope",*,limit=6,native_only=False,report=False):
    """Shared bilingual current-source retrieval for chat and scope drafts."""
    named=db.search_current_evidence(query,project_id=project_id,limit=120 if report else 24,
                                     scope_documents=True,native_only=native_only)
    english=db.search_current_evidence(
        "scope works shall supply install include exclude addendum particulars obligations",
        project_id=project_id,limit=60 if report else 12,native_only=native_only)
    arabic=db.search_current_evidence(
        "نطاق الأعمال مجال توريد تركيب تنفيذ يلتزم يشمل استبعاد ملحق",
        project_id=project_id,limit=60 if report else 12,native_only=native_only)
    return rank_scope_candidates(named,english,arabic,limit=limit,max_limit=60 if report else 6)


# Explicit document headings, not filename guesses or generic 'shall' clauses.
# The boundary is one source record/page; continuation is always unverified.
import re
_SCOPE_HEADING=re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?(?:scope of (?:work|services?|service)|project scope|نطاق (?:العمل|الأعمال|المشروع))\s*(?::[ \t]*.*|\.?)\s*$",re.I)
_NEXT_HEADING=re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]\s+)?[A-Z][A-Z0-9 &/()'–-]{3,95}(?:\s*[:.]\s*(?:\([A-Z ]+\))?)?\s*$")
_FORM_FIELD=re.compile(r"^\s*[A-Z][A-Za-z0-9-]*(?: [A-Z][A-Za-z0-9-]*){0,5}:")
_HEADING_TERMS=("scope of work","scope of service","project scope","نطاق العمل","نطاق الأعمال","نطاق المشروع")


def is_scope_overview(query):
    q=" ".join(re.findall(r"[^\W_]+",(query or "").casefold()))
    if q in {"scope","project scope","scope of work","scope summary","summarize scope","نطاق العمل","نطاق الأعمال","نطاق المشروع","ما هو نطاق المشروع","ما هو نطاق العمل","ما نطاق المشروع","ايه نطاق المشروع","إيه نطاق المشروع"}:return True
    return bool(re.fullmatch(r"(?:what is|what s|summarize|describe|explain|tell me about|give me) (?:the )?(?:scope(?: of (?:work|(?:this |the )?project))?|(?:this |the )?project(?: s)? scope(?: summary)?)",q))


def _section_spans(text):
    """A literal bounded section on one page or continuous native record set.

    A next recognized heading stops selection; at end of page/record set
    coverage remains open. Never join independent source regions or invent
    a continuation. TOC/dotted leaders and fragment-only excerpts are held.
    """
    lines=list(re.finditer(r"[^\r\n]+",text))
    for i,line in enumerate(lines):
        if not _SCOPE_HEADING.fullmatch(line.group()):continue
        end=len(text);boundary="SOURCE_RECORD_END_CONTINUATION_NOT_CHECKED"
        for after in lines[i+1:]:
            v=after.group().strip()
            if _SCOPE_HEADING.fullmatch(v) or _NEXT_HEADING.fullmatch(v) or _FORM_FIELD.match(v):
                end=after.start();boundary="NEXT_RECOGNIZED_HEADING";break
        content=text[line.start():end].strip()
        if not content or len(content)>2800 or len(content.split())<12 or re.search(r"\.{4,}|…{2,}",content):
            continue
        # Avoid quoting a trailing broken sentence as a complete requirement.
        if content[-1] not in ".?!؟":continue
        yield text[line.start():end].rstrip(),boundary


def authored_scope_sections(db,project_id):
    """Re-read selected authored scope sections from exact archived sources.

    Search projections only select candidates. PDFium positioned native
    receipts and protected source recapture prove the literal independent of
    unrelated page/file holds. DOCX/TXT use existing native revision reader.
    No OCR, full-scope or cross-document contractual precedence is inferred.
    """
    from src.application.services.drawing_note_review import _current
    from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
    from src.application.services.engineering_document_workflow import _read
    from src.infra.services.document_reader_process import execute_document_review
    from pathlib import Path
    if getattr(db,"project_id",None)!=project_id:return [],[]
    terms=" OR ".join("instr(lower(p.text_content),?)>0" for _ in _HEADING_TERMS)
    rows=db.execute(f"""SELECT DISTINCT fv.file_version_id,fv.source_path,fv.file_ext,p.page_no
      FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id
      JOIN file_registry fr ON fr.file_id=fv.file_id
      JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
      WHERE fr.project_id=? AND lower(fv.file_ext) IN ('.pdf','.docx','.txt') AND ({terms})
      ORDER BY fv.source_path,p.page_no LIMIT 25""",(project_id,*_HEADING_TERMS)).fetchall()
    evidence=[];holds=[];seen=set()
    if len(rows)>24:holds.append({"reason":"Candidate page budget reached; other scope sections not checked."})
    for candidate in rows[:24]:
        vid,path,ext,page=candidate
        ext=ext.lower()
        key=(vid,page if ext==".pdf" else None)
        if key in seen:continue
        seen.add(key)
        try:
            row,run,archive=_current(db,vid,{ext})
            base={"field":"authored scope section","doc_id":None,"block_id":None,"source_path":row["source_path"],
                  "file_version_id":vid,"source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],
                  "extraction_status":run["status"]}
            def classify(literal):
                return "POSSIBLE_EXCLUSION_OR_DRAFT" if re.search(r"\b(?:draft|exclude[ds]?|exclusion|not included|not part of|no guaranteed|prohibited|unless directed)\b|استبعاد|غير مشمول|لا يشمل|مسودة",Path(path).name+" "+literal,re.I) else "AUTHORED_SCOPE_SECTION_REVIEW_ONLY"
            if ext==".pdf":
                stored=read_page(db,vid,page)
                if stored.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Exact positioned native page receipt unavailable.")
                text="".join(c["text"] for c in stored["characters"])
                spans=list(_section_spans(text))
                if not spans:continue
                fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
                stable=lambda m:{k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
                if stable(stored["manifest"])!=stable(fresh["text_manifest"]):raise ValueError("Archived source manifest differs.")
                for literal,boundary in spans:
                    locator=locate_native_quote(stored,literal)
                    if locator.get("status")!="EXACT_NATIVE_QUOTE":raise ValueError("Authored scope excerpt is not uniquely positioned.")
                    a,b=locator["char_start"],locator["char_end_exclusive"]
                    actual="".join(c["text"] for c in stored["characters"][a:b])
                    evidence.append({**base,"location":f"Physical PDF page {page} | native chars {a}-{b}","quote":actual,
                      "classification":classify(actual),"source_locator":locator,"section_boundary":boundary})
            else:
                # The existing protected Word reader verifies full native
                # record sequence against persisted evidence; TXT reads the
                # verified original directly, not a mutable search result.
                records=_read(db,row,explicit_native=True)
                text="\n".join(r["text"] for r in records)
                for literal,boundary in _section_spans(text):
                    if text.count(literal)!=1:raise ValueError("Repeated logical scope section; exact source ambiguous.")
                    start=text.index(literal);end=start+len(literal)
                    offsets=[];at=0
                    for r in records:
                        offsets.append((at,at+len(r["text"]),r["location"]));at+=len(r["text"])+1
                    loc=[label for a,b,label in offsets if a<end and b>start]
                    evidence.append({**base,"location":loc[0]+" through "+loc[-1],"quote":literal,
                      "classification":classify(literal),"section_boundary":boundary})
        except (ValueError,OSError,KeyError,RuntimeError) as exc:
            holds.append({"source":Path(path).name,"page_or_record":page,"reason":str(exc)})
    return evidence[:24],holds
