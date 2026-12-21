"""Apply isolated authored-fixture GUI checks after the candidate was built."""
from pathlib import Path

from prepare_ifc_full_schema_app import ROOT, replace_once

gui = ROOT / "scripts/startup_candidate_gui_test.py"
# Git checkout uses CRLF on Windows; the disposable harness may be mixed.
gui.write_bytes(gui.read_bytes().replace(b"\r\n", b"\n"))
replace_once(gui, b"public_ifc_expected={}", b"""public_ifc_expected={}
public_ifc_case=os.environ["SERAPEUM_PUBLIC_IFC_CASE"]
public_ifc_cases={
    "ifc4": ("IFC4", "8820193e625f693712be860d79291a0ee48eacd7", {
        "3ZYW59sxj8lei475l7EhLU": "ifcwall",
        "2bJiss68D6hvLKV8O1xmqJ": "ifcopeningelement",
        "0tA4DSHd50le6Ov9Yu0I9X": "ifcwindow",
    }),
    "ifc43": ("IFC4X3", "34d7a34c07d5d422c044536d01c0fef90c49968f", {
        "0qI6nq6055HgCBPMUsw303": "ifcalignment",
        "2VLcO34uj1ThLg3tnDQSDu": "ifcalignmentsegment",
    }),
}
public_ifc_schema,public_ifc_blob,public_ifc_expected=public_ifc_cases[public_ifc_case]
""")
start=b'        assert digest=="b347a2c8aa8fff6db896a4417a9c50c22ac0ccd7c5cfc22b99b8d29336c606ed"\n        name="Public-Duplex.ifc"'
replace_once(gui,start,b'''        header=f"blob {len(sample)}".encode("ascii")+bytes([0])
        assert hashlib.sha1(header+sample).hexdigest()==public_ifc_blob
        name="Public-IFC4.ifc" if public_ifc_case=="ifc4" else "Public-IFC4X3.ifc"''')
data=gui.read_bytes()
a=data.index(b"    if public_ifc_source:\n        entities=")
b=data.index(b"\nif reference_gui:",a)
gui.write_bytes(data[:a]+data[b+1:])
data=gui.read_bytes()
a=data.index(b'                if tag=="public_ifc":\n                    assert row[1]=="SUCCESS"')
b=data.index(b'                if tag in ("dgn_v7", "dgn_v8"):',a)
body=b'''                if tag=="public_ifc":
                    assert row[1]=="SUCCESS"
                    rows=conn.execute("SELECT element_id,lower(entity_type) FROM ifc_elements WHERE file_version_id=?",(digest,)).fetchall()
                    for guid,kind in public_ifc_expected.items():
                        assert rows.count((guid,kind))==1,(public_ifc_case,guid,kind)
                    meta=json.loads(row[2])
                    assert meta["ifc_reader_version"]=="0.0.0",meta
                    assert meta["ifc_execution"]=="ISOLATED_CPYTHON",meta
                    assert meta["ifc_schema"]==public_ifc_schema,meta
                    assert meta["quantity_status"]=="RAW_SOURCE_NOT_VALIDATED",meta
                    assert meta["original_sha256"]==digest,meta
                    assert (project/name).read_bytes()==Path(public_ifc_source).read_bytes()
                    assert conn.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]==1
                    assert conn.execute("PRAGMA foreign_key_check").fetchall()==[]
'''
gui.write_bytes(data[:a]+body+data[b:])
replace_once(gui,b'            record("public-ifc-storeys-verified",cycle=cycle,elements=94,storeys=4,version=digest,no_reimport=True)',
    b'            record("public-ifc4-case-verified",cycle=cycle,case=public_ifc_case,schema=public_ifc_schema,matched=len(public_ifc_expected),version=digest,no_reimport=True)')
compile(gui.read_bytes(),str(gui),"exec")
