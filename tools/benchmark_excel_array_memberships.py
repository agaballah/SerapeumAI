"""Independent original XML array relationship and saved-cell comparison.

Expected source results are frozen before the actual intake/restore run.
The independent oracle scans original declarations and tests coordinate
containment; it does not use the production range expansion.
"""
import hashlib,json,re,sqlite3,sys
from pathlib import Path
import posixpath,zipfile,xml.etree.ElementTree as E
from tools.benchmark_new_office_corpus import N
from tools.benchmark_new_office_corpus import workbook,office_oracle,metrics,coord,col,eq,inv
from tools.run_successor_operation import one


def oracle(path):
    cells,epoch=workbook(path)
    with zipfile.ZipFile(path) as z:
        book=E.fromstring(z.read("xl/workbook.xml"))
        rels={r.attrib["Id"]:r.attrib["Target"] for r in E.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        parts={}
        for sh in book.findall("m:sheets/m:sheet",N):
            target=rels[sh.attrib["{"+N["r"]+"}id"]]
            parts[sh.attrib["name"]]=target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl",target))
    original,_=office_oracle(path)
    declarations=[]
    for (sheet,addr),(typ,value,formula,attrs) in cells.items():
        if attrs and attrs.get("t")=="array" and formula:
            limits=attrs["ref"].split(":")
            c1,r1=coord(limits[0]);c2,r2=coord(limits[-1])
            declarations.append((sheet,addr,attrs["ref"],c1,r1,c2,r2))
    expected={}
    for (sheet,addr),(typ,value,formula,attrs) in cells.items():
        c,r=coord(addr)
        hits=[(a,q) for sh,a,q,c1,r1,c2,r2 in declarations if sh==sheet and c1<=c<=c2 and r1<=r<=r2]
        assert len(hits)<=1
        if hits:
            a,q=hits[0]
            expected[sheet,addr]={"status":"ARRAY_FORMULA_ANCHOR" if a==addr else "ARRAY_FORMULA_FOLLOWER",
                                  "source_cell":addr,"source_formula_present":attrs is not None,
                                  "source_formula_attributes":attrs,"source_formula_text":formula,
                                  "anchor_cell":a,"declared_range":q,"source_part":parts[sheet]}
    return cells,epoch,original,expected


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir()
sources=[
    ("OSE-general-beam.xlsm","https://raw.githubusercontent.com/open-struct-engineer/Excel/9df59bb8b913ea0e430f07a82b38eaa956cc6883/01-General%20Analysis/01%20-%20General_Beam_Analysis_MR.xlsm","f7c482829dd2fb3aaffde4155a65556abb25b60c"),
    ("OSE-beam-moments.xlsx","https://raw.githubusercontent.com/open-struct-engineer/Excel/9df59bb8b913ea0e430f07a82b38eaa956cc6883/01-General%20Analysis/01%20-%203%20or%202%20Span%20Beam%20Moment%20Distribution.xlsx","db54fb9c345f37b1f8239d2f9418f44b1bfbdf9d"),
    ("LBNL-heat-pump-declarations.xlsx","https://raw.githubusercontent.com/lbl-srg/modelica-buildings/a81f60acc3fbf98909a3437970e68d2475cb419c/Buildings/Resources/Data/Fluid/HeatPumps/ModularReversible/BaseClasses/LargeScaleWaterToWaterDeclarations.xlsx","c609e812afbe575c6ffe4562a37b430b4830c510"),
    ("POI-MatrixFormulaEvalTestData.xlsx","https://raw.githubusercontent.com/apache/poi/fbc525241500155221aab68dbf33749f6874372c/test-data/spreadsheet/MatrixFormulaEvalTestData.xlsx","8145eceeb56085933b146718f0f467c8fa2d62fd"),
    ("POI-FormulaEvalTestData_Copy.xlsx","https://raw.githubusercontent.com/apache/poi/fbc525241500155221aab68dbf33749f6874372c/test-data/spreadsheet/FormulaEvalTestData_Copy.xlsx","d9dfac62b2c9c8f1426c5800189ed19e60f93edc"),
]
frozen=[]
for file,url,blob in sources:
    p=root/file;raw=p.read_bytes()
    assert hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()==blob
    cells,epoch,old,expected=oracle(p)
    frozen.append({"file":file,"source_url":url,"git_blob":blob,"sha256":sha(p),"bytes":len(raw),
                   "oracle":{**{k:inv(v) for k,v in old.items()},"array_source_memberships":inv(expected)},
                   "explicit_empty_followers":sum(v["status"]=="ARRAY_FORMULA_FOLLOWER" and v["source_formula_present"] for v in expected.values()),
                   "cache_only_followers":sum(v["status"]=="ARRAY_FORMULA_FOLLOWER" and not v["source_formula_present"] for v in expected.values())})
(out/"expected.json").write_text(json.dumps({"scope":"Original OOXML direct range containment and stored value/formula oracle, no execution.","sources":frozen},indent=2)+"\n")
work=out/"mounted";work.mkdir()
results=[]
for s in frozen:
    p=root/s["file"]; assert sha(p)==s["sha256"]
    cells,epoch,old,expected=oracle(p)
    assert {**{k:inv(v) for k,v in old.items()},"array_source_memberships":inv(expected)}==s["oracle"]
    op=one(s,root,work,"pdfium")
    assert op["archive_exact"] and op["independent_restore_exact"],op
    project=next(d for d in work.glob("project_"+s["sha256"][:12]+"_*") if not d.name.endswith("__original"))
    with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as con:
        assert con.execute("pragma integrity_check").fetchone()[0]=="ok"
        actual={}
        for sheet,r,raw in con.execute("select sheet_name,row_index,raw_data_json from register_rows"):
            for k,v in json.loads(raw).items():
                if re.fullmatch(r"col_\d+",k):actual[(sheet,col(int(k[4:]))+str(r))]=v
    matches={}
    for k,v in actual.items():
        if isinstance(v,dict) and "array_formula_membership" in v:
            m=dict(v["array_formula_membership"]);part=m["source_part"]
            assert part.startswith("xl/worksheets/") and part.endswith(".xml")
            if m["status"]=="ARRAY_FORMULA_FOLLOWER":
                assert v["formula"] is None and v["status"]=="CACHE_UNVERIFIED"
            matches[k]=m
    # Compare original scalar locations even where the value is now correctly
    # recognized as a cache-only follower; old raw values must remain exact.
    q=lambda a,b:eq(a[1],a[0],b,epoch)
    values={k:(v.get("cached_value") if isinstance(v,dict) and "array_formula_membership" in v else v)
            for k,v in actual.items() if k in old["saved_scalar_values"]}
    caches={k:v.get("cached_value") for k,v in actual.items() if k in old["formula_cache"] and isinstance(v,dict)}
    forms={k:v.get("formula") for k,v in actual.items() if k in old["formula_expression"] and isinstance(v,dict)}
    scores={"coordinates":metrics(old["coordinates"],{k:True for k in actual}),
            "source_saved_values":metrics(old["saved_scalar_values"],values,q),
            "source_formula_caches":metrics(old["formula_cache"],caches,q),
            "source_resolvable_formula_expressions":metrics(old["formula_expression"],forms),
            "source_array_memberships":metrics(expected,matches)}
    results.append({"source":s,"operation":op,"scores":scores})
    (out/"result.json").write_text(json.dumps({"frozen_sha256":sha(out/"expected.json"),"results":results,"scope":"Scoped source information only, not calculated values or workbook visual/semantic accuracy."},indent=2)+"\n")
    print(p.name,{k:(v["correct"],v["expected"],v["observed"]) for k,v in scores.items()},flush=True)
