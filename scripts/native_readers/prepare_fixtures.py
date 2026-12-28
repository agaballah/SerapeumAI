"""Fetch only licensed public fixtures with pinned source digest for CI."""
import sys
from pathlib import Path
from urllib.parse import quote
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"reader_qualification"))
from probe import CAD_COMMIT,CAD_HASHES,RVT_COMMIT,RVT_HASH,IFC_HASH,download

kind=sys.argv[1]
root=Path(sys.argv[2])
if kind not in {"dwg","rvt"} or sys.argv[3:] not in ([],["--delivery-minimum"]):
    raise ValueError("Unsupported native fixture scope")
delivery_minimum="--delivery-minimum" in sys.argv[3:]
root.mkdir(parents=True,exist_ok=True)
if kind=="dwg":
    for name,digest in CAD_HASHES.items():
        download(f"https://raw.githubusercontent.com/storytold/cadcraft-corpus/{CAD_COMMIT}/cadcraft/{name}",root/name,digest)
else:
    base=f"https://media.githubusercontent.com/media/magnetar-io/revit-test-datasets/{RVT_COMMIT}/"
    download(base+"Revit/2024_Core_Interior.rvt",root/"2024_Core_Interior.rvt",RVT_HASH)
    download(base+quote("IFC Exports/2024_Core_Interior_slim.ifc",safe="/"),root/"reference.ifc",IFC_HASH)


# Independent AutoCAD property dumps accompanying LibreDWG's test fixtures.
# Their Git blob hashes are pinned; source is used in CI only, never bundled.
if kind=="dwg":
    import urllib.request,hashlib
    pins={
        "Line.dwg":"c3e803b5a9ef407676a8b303572c0407133dd0c4",
        "Line.txt":"4131df6ecadf90c51eb84d6d4954aef5189f8e31",
        "Arc.dwg":"e64efaa4e799286470b1309d01d8fb9d4579a3d8",
        "Arc.txt":"aef7fd1e8e03b653d87c8206ec77fac1dcc6c481",
        "Text.dwg":"44741dbfda7c12d9acf61bd0b743b9d7d06c6845",
        "Text.txt":"eff9653b8910eaef6137cdcf4bdde1932ee04e73"}
    for name,blob in pins.items():
        url="https://raw.githubusercontent.com/LibreDWG/libredwg/a0e6ad86fddcec9429010f6c04707945d4341ae4/test/test-data/2018/"+name
        payload=urllib.request.urlopen(url,timeout=120).read()
        assert hashlib.sha1(("blob "+str(len(payload))+"\0").encode()+payload).hexdigest()==blob
        (root/name).write_bytes(payload)
else:
    download(base+quote("Revit/Families/Columns/Column_Sqaure.rfa",safe="/"),root/"Column_Sqaure.rfa","0660610efb4b6c8dd8717be4c4c1b6f74f044643c7d427590e6c122a02720bf9")
    download(base+quote("Revit/Families/Doors/I_Single-Flush.rfa",safe="/"),root/"I_Single-Flush.rfa","66ae731f85416ba0544038d9e442aaf399ff99ae8e1f4388be980b6636549d1f")
    if not delivery_minimum:
        download(base+"Revit/Revit_IFC5_Einhoven.rvt",root/"Revit_IFC5_Einhoven.rvt","d3a0c6d37d3f47a1726bc5aa7fe3880ed3c13bbe819b5e64680f6710b15aa948")
