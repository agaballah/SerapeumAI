"""Exact-version text retrieval index for source-native literal readers.

DatabaseManager intentionally strips outer whitespace from index blocks.
Calculate citation boundaries *after* that same trimming, without modifying
archived originals, raw pages or structured native records.
"""
import codecs
import hashlib
import json
import re
from bisect import bisect_right

INDEX_VERSION = 2
TEXT_LINE_INDEX_VERSION = 1
_LINE_END=re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_NON_LF_END=re.compile(r"\r(?!\n)|[\v\f\x1c-\x1e\x85\u2028\u2029]")
LITERAL_EXTENSIONS = frozenset((".txt",".md",".log",".csv",".tsv",".json",".xml",".yaml",".yml"))


def make_blocks(raw,doc_id,source_type,page_index=0,record_index=0):
    ends=[m.end() for m in _LINE_END.finditer(raw)]
    blocks=[]
    for offset in range(0,len(raw),900):
        end=min(len(raw),offset+1000)
        span=raw[offset:end]
        text=span.strip()
        if text:
            first=offset+len(span)-len(span.lstrip())
            stop=end-(len(span)-len(span.rstrip()))
            assert raw[first:stop]==text
            # Exact source line grammar, CRLF as a single break.
            first_line=bisect_right(ends,first)+1
            last_line=bisect_right(ends,stop-1)+1
            blocks.append({"block_id":f"{doc_id}_native_{record_index}_{offset}","page_index":page_index,
                           "heading_title":f"Lines {first_line}-{last_line}, chars {first+1}-{stop}",
                           "source_type":source_type,"text":text})
        if end==len(raw):break
    return blocks


def source_bytes_match(raw,manifest,digest):
    prefixes={("utf-8",3):codecs.BOM_UTF8,("utf-16-le",2):codecs.BOM_UTF16_LE,
              ("utf-16-be",2):codecs.BOM_UTF16_BE,("utf-32-le",4):codecs.BOM_UTF32_LE,
              ("utf-32-be",4):codecs.BOM_UTF32_BE}
    try:
        encoding=manifest["encoding"]
        n=manifest["bom_bytes"]
        prefix=b"" if n==0 else prefixes[(encoding,n)]
        return hashlib.sha256(prefix+raw.encode(encoding)).hexdigest()==digest
    except (KeyError,TypeError,UnicodeError,LookupError):
        return False


def needs_text_line_index_backfill(db,version_id):
    prior=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version_id,)).fetchone()
    if not prior or prior[0] not in ('SUCCESS','PARTIAL'):return False
    info=json.loads(prior[1] or '{}')
    if info.get('literal_line_index_version')==TEXT_LINE_INDEX_VERSION:return False
    page=db.execute('SELECT text_content FROM pdf_pages WHERE file_version_id=? AND page_no=1',(version_id,)).fetchone()
    return bool(page and isinstance(page[0],str) and _NON_LF_END.search(page[0]))


def refresh_literal_index(db,doc_id,version_id,digest,info,extension):
    """Reindex only a current, exact saved source page; no re-extraction.

    The caller already verifies the archived source and registered version.
    Refuse stale/corrupt saved content and leave it for normal source ingestion.
    """
    if extension not in LITERAL_EXTENSIONS or info.get("schedule_format"):return False
    manifest=info.get("structured_literal_source") or {}
    if manifest.get("status")!="SOURCE_RECORDS_RETAINED" or manifest.get("source_sha256")!=digest:return False
    page=db.execute("SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(version_id,)).fetchall()
    if len(page)!=1 or page[0]["page_no"]!=1:return False
    raw=page[0]["text_content"]
    if not isinstance(raw,str) or not source_bytes_match(raw,manifest,digest):return False
    meta=json.loads(page[0]["metadata_json"] or "{}")
    blocks=make_blocks(raw,doc_id,meta.get("source_type",extension[1:]))
    db.insert_doc_blocks(doc_id,blocks,source_type=meta.get("source_type",extension[1:]),file_version_id=version_id)
    # Idempotent if interrupted before the separate version marker commits.
    info=dict(info);info["structured_index_version"]=INDEX_VERSION
    if extension in (".txt",".md",".log"):info["literal_line_index_version"]=TEXT_LINE_INDEX_VERSION
    db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=(SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1)",
               (json.dumps(info,ensure_ascii=False,default=str),version_id))
    db.commit()
    return True
