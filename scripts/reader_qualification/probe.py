"""Read-only feasibility tests. No Autodesk runtime; no vendor-native output.
Public open-license fixtures only; compare independently read DXF/IFC oracles.
These are candidate checks, not acceptance of engineering quantities.
"""
import collections,hashlib,json,os,pathlib,re,subprocess,sys,tempfile,urllib.request,warnings

BASE=pathlib.Path(__file__).resolve().parent
CAD_COMMIT="d62336b8a369851e8a7c39465ae99afb9d23ca86"
RVT_COMMIT="fd755e18cec40ed016d06b082f420d796571fef1"
RVT_HASH="c805df445d613b408e37337765572021265e3f5dfdc7d1fa53b22ba1600b8014"
IFC_HASH="bfdf36ffb0bb768f3409d818403990e64d4c262c6780603be87f8077387ad86d"
CAD_HASHES={
"sample-bracket.dwg":"fb2656000fbb1e62b416d3fe872e716241bd2ff4ee71bdb788672b9fcbd8b04a",
"sample-bracket.dxf":"c8c97a604c84f0be1c114b41c180abe0ace641db6187060e6cb8335cdf37b734",
"sample-floorplan.dwg":"6b893bbc67ada5ed4b4375da46bd5a7682f154b0a3023e5e169af05b9d58380a",
"sample-floorplan.dxf":"3cc14ef2bcfbb77d7a9c311f3d8ecea71c39267202fd7cfb051c0ace9f944cf0",
}
def digest(path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()
def download(url,path,expected):
    with urllib.request.urlopen(url,timeout=120) as r,path.open("wb") as out:
        while chunk:=r.read(1024*1024): out.write(chunk)
    assert digest(path)==expected, f"Source hash mismatch: {path.name}"
    return path
def emit(**data):
    print("READER_QUALIFICATION "+json.dumps(data,sort_keys=True),flush=True)

def dxf_fingerprint(doc):
    # Independent ezdxf parser. Only exact comparable, supported fields.
    def num(x): return round(float(x),6)
    def vector(v): return tuple(num(x) for x in v)
    counts=collections.Counter()
    geom=collections.Counter()
    for e in doc.modelspace():
        t=e.dxftype()
        layer=str(e.dxf.layer).casefold()
        counts[(t,layer)]+=1
        detail=None
        if t=="LINE": detail=(vector(e.dxf.start),vector(e.dxf.end))
        elif t=="CIRCLE": detail=(vector(e.dxf.center),num(e.dxf.radius))
        elif t=="ARC": detail=(vector(e.dxf.center),num(e.dxf.radius),num(e.dxf.start_angle),num(e.dxf.end_angle))
        elif t=="LWPOLYLINE": detail=(bool(e.closed),tuple(vector(p) for p in e.get_points("xyseb")))
        elif t=="TEXT": detail=(str(e.dxf.text),vector(e.dxf.insert),num(e.dxf.height),num(e.dxf.rotation))
        elif t=="MTEXT": detail=(str(e.text),vector(e.dxf.insert),num(e.dxf.char_height))
        elif t=="INSERT": detail=(str(e.dxf.name).casefold(),vector(e.dxf.insert),num(e.dxf.xscale),num(e.dxf.yscale),num(e.dxf.zscale),num(e.dxf.rotation))
        if detail is not None: geom[(t,layer,detail)]+=1
    return counts,geom,int(doc.header.get("$INSUNITS",0))
def print_counts(c): return {str(k):v for k,v in sorted(c.items(),key=lambda x:str(x[0]))}
def test_dwg(root):
    import ezdxf
    manifest=BASE/"dwg_probe"/"Cargo.toml"
    exe=BASE/"dwg_probe"/"target"/"debug"/("serapeum-dwg-probe.exe" if os.name=="nt" else "serapeum-dwg-probe")
    subprocess.run(["cargo","build","--manifest-path",str(manifest)],check=True,timeout=900)
    for stem in ("sample-bracket","sample-floorplan"):
        src=root/(stem+".dwg"); oracle=root/(stem+".dxf"); output=root/(stem+"-derived.dxf")
        for path in (src,oracle):
            download(f"https://raw.githubusercontent.com/storytold/cadcraft-corpus/{CAD_COMMIT}/cadcraft/{path.name}",path,CAD_HASHES[path.name])
        src.chmod(0o444)
        subprocess.run([str(exe),str(src),str(output)],check=True,timeout=120)
        actual=dxf_fingerprint(ezdxf.readfile(output)); expected=dxf_fingerprint(ezdxf.readfile(oracle))
        missing=expected[0]-actual[0];extra=actual[0]-expected[0]
        geom_missing=sum((expected[1]-actual[1]).values());geom_extra=sum((actual[1]-expected[1]).values())
        assert digest(src)==CAD_HASHES[src.name] and digest(oracle)==CAD_HASHES[oracle.name]
        emit(reader="acadrust",revision="efa49d8054bc5de81ad7d025b8f2bba7351def23",fixture=stem,source_sha256=digest(src),native_unchanged=True,
            status="MATCH" if actual==expected else "PARTIAL",reference_entity_count=sum(expected[0].values()),decoded_entity_count=sum(actual[0].values()),
            missing_types_layers=print_counts(missing),extra_types_layers=print_counts(extra),geometry_records_expected=sum(expected[1].values()),
            geometry_records_decoded=sum(actual[1].values()),geometry_missing=geom_missing,geometry_extra=geom_extra,
            reference_units=expected[2],decoded_units=actual[2],limitations="CADCraft-generated paired sample, not independent AutoCAD export or all DWG entities; candidate geometry only")
        src.chmod(0o644)

def test_rvt(root):
    import ifcopenshell,rvt
    from urllib.parse import quote
    base=f"https://media.githubusercontent.com/media/magnetar-io/revit-test-datasets/{RVT_COMMIT}/"
    src=download(base+"Revit/2024_Core_Interior.rvt",root/"2024_Core_Interior.rvt",RVT_HASH)
    ref=download(base+quote("IFC Exports/2024_Core_Interior_slim.ifc",safe="/"),root/"reference.ifc",IFC_HASH)
    src.chmod(0o444)
    f=rvt.RevitFile(str(src))
    assert f.version==2024
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always")
        derived=f.write_ifc(mode="scaffold",allow_partial=False)
        diag=json.loads(f.export_diagnostics_json())
    model=ifcopenshell.file.from_string(derived)
    reference=ifcopenshell.open(str(ref))
    cats=["IfcBuildingStorey","IfcWall","IfcSlab","IfcDoor","IfcWindow","IfcColumn","IfcBeam","IfcRoof","IfcSpace","IfcMaterial","IfcUnitAssignment"]
    counts={name:{"reference":len(reference.by_type(name,include_subtypes=False)),"decoded":len(model.by_type(name,include_subtypes=False))} for name in cats}
    assert digest(src)==RVT_HASH and digest(ref)==IFC_HASH
    emit(reader="rvt",version=rvt.__version__,fixture="2024_Core_Interior",source_sha256=digest(src),native_unchanged=True,year=f.version,
        status="MATCH" if all(v["reference"]==v["decoded"] for v in counts.values()) else "PARTIAL",counts=counts,
        confidence=diag.get("confidence"),exported=diag.get("exported"),warning_count=len(observed),unread_streams_count=len(f.unread_streams()),
        limitations="One open-license native 2024 project vs paired IFC export, category counts only; no quantities or geometry certified.")
    src.chmod(0o644)

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="serapeum-reader-") as folder:
        {"dwg":test_dwg,"rvt":test_rvt}[sys.argv[1]](pathlib.Path(folder))
