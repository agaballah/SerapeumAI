"""Acquire exact accepted public substitutes for historical support-contract tests.

Fixture identity is independently pinned in the existing public corpus manifest.
The private historical originals are neither required nor claimed to be rerun.
No source is vendored or redistributed.
"""
import argparse,concurrent.futures,hashlib,io,json,urllib.error,urllib.request,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
NAMES=("FP-24.docx","survey-design.pptx","OpenBSE_Std140_HE_Output.xls",
       "wsdot-qtabs.xlsx","Duplex_A_20110907_optimized.ifc","00007v.jpg",
       "annual_end_use_comparison.png","Std501-1.pdf","PredecessorCalendar.xer",
       "solver_notes.txt","project-readme.md","results.json","calendar-calendars.xml",
       "project.yaml","run.log","design_loads.csv","sample-floorplan.dwg",
       "sample-floorplan.dxf","2024_Core_Interior.rvt")

class SourceUnavailable(RuntimeError):
    pass

def rows_by_name():
    return {r["file"]:r for r in json.loads((ROOT/"benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text())["artifacts"]}

def choices(name,rows):
    preferred=rows[name]
    alternatives={
        "FP-24.docx":{"file":"cequal-w2-case-study.docx","source_url":"https://raw.githubusercontent.com/EcohydrologyTeam/CE-QUAL-W2-Workshop-2024/5234748499d8dcc53cb0de409793ce4bd3bf6b85/Case%20Studies/2.02_2.04_Case%20Study%20Walk%20Through%20Docs.docx","sha256":"8bcbc9c9c282cb7467935f8095d4ec1bde5a26e7eb46569dd6f4b7f8edabc121","bytes":126911,"kind":"public USACE engineering workshop case-study document; routing only, not FP-24 specification"},
        "Std501-1.pdf":rows["Duplex_A_20110907_optimized.pdf"],
        "00007v.jpg":{**rows["Comparison_of_Simlated_and_Measured.jpeg"],"file":"energyplus-comparison-alias.jpg","kind":"exact JPEG bytes under .jpg suffix; routing only"}
    }
    return [preferred]+([alternatives[name]] if name in alternatives else [])

def selected_specimen(directory,logical):
    rows=rows_by_name()
    report=json.loads((directory/"support-corpus-selection.json").read_text())
    chosen=report["selected"][logical]
    for row in choices(logical,rows):
        if row["file"]==chosen["file"] and row["sha256"]==chosen["sha256"] and verify(directory/row["file"],row):
            return directory/row["file"]
    raise ValueError("No verified public specimen for "+logical)

def verify(path,row):
    return path.is_file() and path.stat().st_size==row["bytes"] and hashlib.sha256(path.read_bytes()).hexdigest()==row["sha256"]

def acquire(directory,name,row):
    path=directory/name
    if not verify(path,row):
        try:
            with urllib.request.urlopen(row["source_url"],timeout=60) as response:
                cap=128*1024*1024
                payload=response.read(cap+1)
        except (urllib.error.URLError,TimeoutError) as exc:
            raise SourceUnavailable(f"Public specimen unavailable: {name} ({row['source_url']}): {exc}") from exc
        if len(payload)>cap:raise ValueError("Source acquisition budget exceeded: "+name)
        if row.get("archive_member"):
            with zipfile.ZipFile(io.BytesIO(payload)) as z:
                member=row["archive_member"]
                if z.getinfo(member).file_size!=row["bytes"]:raise ValueError(name+" archive member size changed")
                payload=z.read(member)
        if len(payload)!=row["bytes"] or hashlib.sha256(payload).hexdigest()!=row["sha256"]:
            raise ValueError("Public source changed: "+name)
        path.write_bytes(payload)
    return name

def acquire_choice(directory,logical,rows,prefer_alternate=False):
    candidates=choices(logical,rows)
    if prefer_alternate and len(candidates)>1:candidates=candidates[1:]
    denied=[]
    for row in candidates:
        try:
            acquire(directory,row["file"],row)
            return {"file":row["file"],"sha256":row["sha256"],"source_url":row["source_url"],
                    "prior_unavailable":denied,"alternative":row["file"]!=logical}
        except SourceUnavailable as exc:
            denied.append(str(exc))
    raise SourceUnavailable("; ".join(denied))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path);parser.add_argument("--verify-alternatives",action="store_true");args=parser.parse_args()
    args.directory.mkdir(parents=True,exist_ok=True)
    rows=rows_by_name()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        pending={pool.submit(acquire_choice,args.directory,name,rows,args.verify_alternatives):name for name in NAMES}
        failures=[];selected={}
        for job in concurrent.futures.as_completed(pending):
            try:
                receipt=job.result();selected[pending[job]]=receipt
                print("Verified",pending[job],receipt["file"],"alternate",receipt["alternative"],flush=True)
                for error in receipt["prior_unavailable"]:print("PRIMARY_UNAVAILABLE",error,flush=True)
            except Exception as exc:
                failures.append((pending[job],str(exc)))
                print("SOURCE_UNAVAILABLE",pending[job],str(exc),flush=True)
        (args.directory/"support-corpus-selection.json").write_text(json.dumps({"selected":selected,"failures":failures},indent=2),encoding="utf-8")
        if failures:raise SystemExit(f"Public acquisition incomplete ({len(failures)}/{len(NAMES)}); no tests waived")
if __name__=="__main__":main()
