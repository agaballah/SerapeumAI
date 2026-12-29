"""Acquire only the native-format operation cases from the accepted public manifest."""
import argparse,hashlib,json,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser();parser.add_argument("output",type=Path);parser.add_argument("--mpp-only",action="store_true");parser.add_argument("--rvt-only",action="store_true");parser.add_argument("--dwg-only",action="store_true");args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    manifest=json.loads((ROOT/"benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text(encoding="utf-8"))
    references={"Arc.txt","Line.txt","Text.txt","sample-bracket.dxf","sample-floorplan.dxf",
                "reference.ifc","calendar-calendars.xml","task-durations.xml","task-links.xml"}
    selected=[x for x in manifest["artifacts"] if Path(x["file"]).suffix.lower() in {".dwg",".rvt",".mpp"} or x["file"] in references]
    if args.mpp_only:
        selected=[x for x in selected if x["file"].endswith((".mpp",".xml"))]
    if args.dwg_only:
        selected=[x for x in selected if x["file"].endswith(".dwg") or x["file"] in {"Arc.txt","Line.txt","Text.txt","sample-bracket.dxf","sample-floorplan.dxf"}]
    if args.rvt_only:
        selected=[x for x in selected if x["file"] in ("2024_Core_Interior.rvt","reference.ifc")]
    for x in selected:
        # These inputs are exact committed public URLs, not user or project content.
        assert x["source_url"].startswith(("https://raw.githubusercontent.com/","https://media.githubusercontent.com/")) and not x.get("archive_member")
        req=urllib.request.Request(x["source_url"],headers={"User-Agent":"SerapeumAI-public-corpus-verification"})
        with urllib.request.urlopen(req,timeout=90) as response: data=response.read()
        assert len(data)==x["bytes"] and hashlib.sha256(data).hexdigest()==x["sha256"],x["file"]
        (args.output/x["file"]).write_bytes(data);print(x["file"],"verified",flush=True)
    assert len(selected)==(10 if args.dwg_only else 2 if args.rvt_only else 7 if args.mpp_only else 19)
if __name__=="__main__":main()
