"""Prepare/verify a non-distributable, isolated IFC comparison build."""
import argparse
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from check_ifc_sidecar_candidate import ROOT, digest, download

VERSION = "0.0.0"  # Reported by this staging archive; not its provenance.
REV = "e1c61d7"
ZIP_SHA = "a44d55818d1cb1234815a03454a7d94e71e6b49cae161f4b4f77391dea597e88"
STAGING = ROOT / "ifc-full-schema-staging-win.zip"
SOURCE_REV = "e1c61d7328bcc5b98282c68d2b0492b5fa415ac1"
NOTICES = {"COPYING":"1b3782ccad7b8614100cda30d3faf42fc39f2e97932908c543005053b654ca68","COPYING.LESSER":"e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118"}
EXCLUDE = ["ifcopenshell_geometry_kernel_cgal.dll","ifcopenshell_geometry_kernel_cgalsimple.dll","ifcopenshell_geometry_svgfill.dll"]
SCHEMAS = "ifc2x3 ifc4 ifc4x1 ifc4x2 ifc4x3 ifc4x3_add1 ifc4x3_add2 ifc4x3_tc1".split()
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
    download(
        f"https://s3.amazonaws.com/ifcopenshell-builds/ifcopenshell-python-312-v0.9.1-{REV}-win64.zip",
        STAGING, ZIP_SHA,
    )
    for name, sha in NOTICES.items():
        download(f"https://raw.githubusercontent.com/IfcOpenShell/IfcOpenShell/{SOURCE_REV}/{name}",
                 ROOT / f"ifc-upstream-{name}", sha)
    replace_once(build, b"import shutil", b"import shutil\nfrom zipfile import ZipFile")
    replace_once(build, b'"ifcopenshell==0.8.5"],check=True)',
        b'"numpy==2.2.6","isodate==0.7.2","python-dateutil==2.9.0.post0",'
        b'"typing-extensions==4.13.2","lark==1.2.2","shapely==2.1.1"],check=True)\n'
        b'    with ZipFile(root / "ifc-full-schema-staging-win.zip") as z:\n'
        + ("        members = z.namelist()\n"
           f"        exclude = {EXCLUDE!r}\n"
           "        if {Path(m).name for m in members if Path(m).name in exclude} != set(exclude):\n"
           "            raise RuntimeError('Unexpected optional plugin set')\n"
           "        z.extractall(dest / 'packages', members=[m for m in members if Path(m).name not in exclude])\n"
           "    notices = dest / 'packages' / 'ifc-candidate-notices'\n"
           "    notices.mkdir()\n"
           f"    for name in {list(NOTICES)!r}:\n"
           "        shutil.copy2(root / ('ifc-upstream-' + name), notices / name)").encode())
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
    import hashlib

    assert digest(STAGING) == ZIP_SHA
    with ZipFile(archive) as pkg, ZipFile(STAGING) as upstream:
        names = pkg.namelist()
        assert len(names) == len(set(names))
        assert not any("/_internal/ifcopenshell/" in x for x in names)
        assert not any("ifcopenshell-0.8.5.dist-info" in x.lower() for x in names)
        assert not any(Path(x).name.lower() in EXCLUDE for x in names)
        native = [x for x in upstream.namelist() if x.lower().endswith((".dll", ".pyd"))]
        assert len(native) == 89
        assert {f"ifcopenshell/ifcopenshell_parse_schema_{s}.dll" for s in SCHEMAS} <= set(native)
        wrapper = "ifcopenshell/ifcopenshell_wrapper.py"
        matched = {}
        for x in native + [wrapper]:
            if Path(x).name in EXCLUDE:
                continue
            data = upstream.read(x)
            assert pkg.read(NATIVE_DIR + x) == data, x
            matched[x] = hashlib.sha256(data).hexdigest()
        assert len(matched) == 87
        for name, sha in NOTICES.items():
            assert hashlib.sha256(pkg.read(NATIVE_DIR + "ifc-candidate-notices/" + name)).hexdigest() == sha
        data = {"scope": "GUI test package only; not a distribution artifact",
                "upstream_indexed_revision": REV, "reported_module_version": VERSION,
                "candidate_zip_sha256": ZIP_SHA, "archive_sha256": digest(archive),
                "matched_native_and_wrapper_files": matched,
                "omitted_optional_plugins": EXCLUDE, "verified_core_notice_sha256": NOTICES,
                "exe_sha256": hashlib.sha256(pkg.read("SerapeumAI_Portable/SerapeumAI.exe")).hexdigest()}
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
