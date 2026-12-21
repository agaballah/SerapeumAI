"""Prepare/verify a non-distributable, isolated IFC comparison build."""
import argparse
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from check_ifc_sidecar_candidate import (
    ROOT, WHEELS, digest, download, plugin_name, PLUGINS,
)

VERSION = "0.9.0.post1"
NATIVE_DIR = "SerapeumAI_Portable/native_readers/ifc/packages/"

def replace_once(path, old, new):
    data = path.read_bytes()
    assert data.count(old) == 1, (path, old)
    path.write_bytes(data.replace(old, new, 1))

def prepare():
    # All modifications are confined to the disposable CI checkout; the default
    # build recipe and application source in Git remain byte-identical.
    build = ROOT / "scripts/build_ifc_reader.py"
    engine = ROOT / "src/engine/extractors/ifc_extractor.py"
    gui = ROOT / "scripts/startup_candidate_gui_test.py"
    prefix, wheel_hash = WHEELS[VERSION]
    wheel = ROOT / f"ifcopenshell-{VERSION}-py312-none-win_amd64.whl"
    download(f"https://files.pythonhosted.org/packages/{prefix}/{wheel.name}", wheel, wheel_hash)
    replace_once(build, b"import shutil", b"import shutil\nfrom scripts.check_ifc_sidecar_candidate import remove_candidate_plugins")
    replace_once(build,
                 b'"ifcopenshell==0.8.5"],check=True)',
                 ('str(root / "' + wheel.name + '")],check=True)\n'
                  '    held = remove_candidate_plugins(dest / "packages", root / "ifc-held-plugins")\n'
                  '    print("ISOLATED_IFC_CANDIDATE_REMOVED", held)').encode())
    replace_once(build, b"version == '0.8.5'", f"version == '{VERSION}'".encode())
    replace_once(engine, b'get("ifc_reader_version") != "0.8.5"', f'get("ifc_reader_version") != "{VERSION}"'.encode())
    anchor = b'                    assert len(rows)==94 and (project/name).read_bytes()==Path(public_ifc_source).read_bytes()'
    replace_once(gui, anchor, anchor + (f'\n                    meta=json.loads(row[2])'
        f'\n                    assert meta["ifc_reader_version"]=="{VERSION}",meta'
        '\n                    assert meta["ifc_execution"]=="ISOLATED_CPYTHON",meta'
        '\n                    assert meta["quantity_status"]=="RAW_SOURCE_NOT_VALIDATED",meta'
        '\n                    assert meta["original_sha256"]==digest,meta'
        '\n                    assert conn.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]==1'
        '\n                    record("candidate-ifc-version-and-source",cycle=cycle,reader=meta["ifc_reader_version"],sha256=digest)').encode())
    for file in [build, engine, gui]:
        compile(file.read_bytes(), str(file), "exec")
        print(file.relative_to(ROOT), digest(file))

def verify(archive, report):
    wheel = ROOT / f"ifcopenshell-{VERSION}-py312-none-win_amd64.whl"
    assert digest(wheel)==WHEELS[VERSION][1]
    with ZipFile(archive) as pkg, ZipFile(wheel) as upstream:
        names = pkg.namelist()
        assert len(names) == len(set(names))
        assert not any(plugin_name(Path(x)) in PLUGINS for x in names)
        assert not any("/_internal/ifcopenshell/" in x for x in names)
        assert not any("ifcopenshell-0.8.5.dist-info" in x.lower() for x in names)
        assert NATIVE_DIR + f"ifcopenshell-{VERSION}.dist-info/METADATA" in names
        wrappers=[x for x in upstream.namelist() if "ifcopenshell_wrapper" in Path(x).name and x.endswith((".pyd",".py"))]
        assert len(wrappers)==2
        import hashlib
        matched={}
        for x in wrappers:
            assert pkg.read(NATIVE_DIR+x)==upstream.read(x)
            matched[x]=hashlib.sha256(upstream.read(x)).hexdigest()
        data={"scope":"GUI test package only; not a distribution artifact",
              "version":VERSION,"archive_sha256":digest(archive),
              "wheel_sha256":digest(wheel),"matched_wrappers":matched,
              "exe_sha256":hashlib.sha256(pkg.read("SerapeumAI_Portable/SerapeumAI.exe")).hexdigest(),
              "not_in_package":sorted(PLUGINS)}
    report.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data, indent=2))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare","verify"])
    parser.add_argument("archive", type=Path, nargs="?")
    parser.add_argument("report", type=Path, nargs="?")
    args=parser.parse_args()
    if args.stage=="prepare":
        prepare()
    else:
        verify(args.archive, args.report)
