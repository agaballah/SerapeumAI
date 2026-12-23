"""Acquire exact accepted public substitutes for historical support-contract tests.

Fixture identity is independently pinned in the existing public corpus manifest.
The private historical originals are neither required nor claimed to be rerun.
No source is vendored or redistributed.
"""
import argparse,concurrent.futures,hashlib,io,json,urllib.request,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
NAMES=("FP-24.docx","survey-design.pptx","OpenBSE_Std140_HE_Output.xls",
       "wsdot-qtabs.xlsx","Duplex_A_20110907_optimized.ifc","00007v.jpg",
       "annual_end_use_comparison.png","Std501-1.pdf","PredecessorCalendar.xer",
       "solver_notes.txt","project-readme.md","results.json","calendar-calendars.xml",
       "project.yaml","run.log","design_loads.csv","sample-floorplan.dwg",
       "sample-floorplan.dxf","2024_Core_Interior.rvt")

def verify(path,row):
    return path.is_file() and path.stat().st_size==row["bytes"] and hashlib.sha256(path.read_bytes()).hexdigest()==row["sha256"]

def acquire(directory,name,row):
    path=directory/name
    if not verify(path,row):
        with urllib.request.urlopen(urllib.request.Request(row["source_url"],headers={"User-Agent":"SerapeumAI-public-benchmark/1.0"}),timeout=60) as response:
            cap=128*1024*1024
            payload=response.read(cap+1)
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

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path);args=parser.parse_args()
    args.directory.mkdir(parents=True,exist_ok=True)
    rows={r["file"]:r for r in json.loads((ROOT/"benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text())["artifacts"]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for name in pool.map(lambda name:acquire(args.directory,name,rows[name]),NAMES):print("Verified",name,flush=True)
if __name__=="__main__":main()
