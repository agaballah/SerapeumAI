"""Fetch only licensed public fixtures with pinned source digest for CI."""
import sys
from pathlib import Path
from urllib.parse import quote
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"reader_qualification"))
from probe import CAD_COMMIT,CAD_HASHES,RVT_COMMIT,RVT_HASH,IFC_HASH,download

kind=sys.argv[1]
root=Path(sys.argv[2])
root.mkdir(parents=True,exist_ok=True)
if kind=="dwg":
    for name,digest in CAD_HASHES.items():
        download(f"https://raw.githubusercontent.com/storytold/cadcraft-corpus/{CAD_COMMIT}/cadcraft/{name}",root/name,digest)
else:
    base=f"https://media.githubusercontent.com/media/magnetar-io/revit-test-datasets/{RVT_COMMIT}/"
    download(base+"Revit/2024_Core_Interior.rvt",root/"2024_Core_Interior.rvt",RVT_HASH)
    download(base+quote("IFC Exports/2024_Core_Interior_slim.ifc",safe="/"),root/"reference.ifc",IFC_HASH)
