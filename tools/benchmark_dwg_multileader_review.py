"""Check preserved explicit notes against frozen independent derivative group-304 tags.

A published PDF unique-word scope is a separate corroboration, not a native
DWG accuracy denominator. Run only after existing project intake/restore
has mounted the input files; no new reader or app build required.
"""
import argparse, collections, hashlib, json, re, sqlite3
from pathlib import Path
from types import SimpleNamespace
from src.application.services.file_inspector_presentation import build_native_reader_payload

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def words(s):return set(re.findall(r"[A-Z]{3,}(?:-[A-Z]{3,})?",s.upper()))
def explicit_records(records):
    for r in records:
        yield r
        for child in r.get("definition_entities",[]):
            yield from explicit_records([child])
        for child in r.get("attributes",[]):
            yield from explicit_records([child])
def note_map(records):
    return {r["handle"]:r["multileader_note"]["raw_text"] for r in explicit_records(records)
            if r.get("multileader_note_status")=="LITERAL_TEXT_REVIEW_ONLY"}
def text_words(records):
    out=set()
    for r in explicit_records(records):
        for k in ("plain_text","raw_text","text","value","text_override"):
            if isinstance(r.get(k),str):out.update(words(r[k]))
        if r.get("multileader_note_status")=="LITERAL_TEXT_REVIEW_ONLY":
            out.update(words(r["multileader_note"]["plain_text"]))
    return out
def db_path(work,sha256,ext):
    root,=[p for p in work.glob("project_"+sha256[:12]+"_"+ext+"_*") if not p.name.endswith("__original")]
    return next(root.glob(".serapeum/*.sqlite3"))
def check_native(work,ref,pdf_words=None):
    path=db_path(work,ref["source_sha256"],"dwg")
    with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as c:
        c.row_factory=sqlite3.Row
        db=SimpleNamespace(execute=c.execute,root_dir=str(path.parent))
        run=c.execute("select file_version_id,diagnostics_json from extraction_runs").fetchone()
        vid,info=run[0],json.loads(run[1])
        assert info["original_sha256"]==ref["source_sha256"]
        assert info["derivative_sha256"]==ref["derivative_sha256"]
        records=[json.loads(r[0]) for r in c.execute("select raw_json from native_reader_records")]
        actual=note_map(records);expected={q["handle"]:q["value"] for q in ref["notes"]}
        inspector=build_native_reader_payload(db,vid)["consolidated_review"]
        for h in actual:
            # Top-level notes should be directly reviewable in inspector,
            # independent of the initial 200-record native raw preview.
            if any(r.get("handle")==h for r in records):
                assert h in inspector
        assert actual==expected
        assert c.execute("select count(*) from facts").fetchone()[0]==0
        return {"name":ref["name"],"expected_notes":len(expected),"matching_notes":len(actual),
                "native_raw_review_only":True,"fact_rows":0,"visible_words_matched":len(text_words(records)&pdf_words) if pdf_words is not None else None}
def main():
    p=argparse.ArgumentParser()
    for n in ("note_oracle","pdf_oracle","before","after","result"):p.add_argument(n,type=Path)
    a=p.parse_args();notes=json.loads(a.note_oracle.read_text());pdfs=json.loads(a.pdf_oracle.read_text())
    pdf_words={r["name"]:set(r["visible_word_tokens"]) for r in pdfs["sources"]}
    results=[]
    for ref in notes["sources"]:
        if ref["name"] not in ("portland216","floor","trench"):continue
        r=check_native(a.after,ref,pdf_words.get(ref["name"]))
        try:
            path=db_path(a.before,ref["source_sha256"],"dwg")
            with sqlite3.connect(path) as c:
                before=[json.loads(q[0]) for q in c.execute("select raw_json from native_reader_records")]
                r["pre_fix_explicit_note_count"]=len(note_map(before))
                if ref["name"] in pdf_words:r["pre_fix_visible_words_matched"]=len(text_words(before)&pdf_words[ref["name"]])
        except ValueError:pass
        results.append(r)
    port=next(x for x in notes["sources"] if x["name"]=="portland216")
    path=db_path(a.after,port["derivative_sha256"],"dxf")
    with sqlite3.connect(path) as c:
        actual=note_map([json.loads(row[0]) for row in c.execute("select raw_json from cad_entities")])
        assert actual=={r["handle"]:r["value"] for r in port["notes"]}
    result={"scope":"Matching explicit literal notes in pinned-reader derivative; no native geometry/leader targets approval.","native":results,"direct_dxf_exact_notes":len(actual)}
    a.result.write_text(json.dumps(result,indent=2)+"\n");print(json.dumps(result,indent=2))
if __name__=="__main__":main()
