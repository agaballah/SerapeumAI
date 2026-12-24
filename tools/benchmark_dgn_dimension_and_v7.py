"""Independent publisher screenshot and GDAL line geometry; source review only."""
import collections, hashlib, json, math, sqlite3, struct, sys
from pathlib import Path

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def records(work,op):
    project=next(p for p in work.glob("project_*_"+Path(op["file"]).stem) if not p.name.endswith("__original"))
    with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("select count(*) from facts").fetchone()[0]==0
        rel,=db.execute("select archive_relpath from file_versions").fetchone()
        assert sha(project/".serapeum"/rel)==op["expected_sha256"]
        meta=json.loads(db.execute("select diagnostics_json from extraction_runs").fetchone()[0])["native_ezdgn"]
        rows={i:json.loads(raw) for i,raw in db.execute("select native_or_derivative_id,raw_json from native_reader_records where record_type != 'dgn_native_design_settings'")}
    assert op["archive_exact"] and op["independent_restore_exact"]
    return rows,meta,project/".serapeum"/rel

def run(root):
    w=root/"mounted-ev239-final";ops=json.loads((w/"operation-results.json").read_text())
    rows,meta,_=records(w,ops[0])
    expected={20640:48.,20641:10.,20642:270.}
    observed={};spans=0
    for row in rows.values():
        if "dimension_source_observation" not in row:continue
        item=row["dimension_source_observation"]
        eid=row["common"]["element_id"]
        if eid not in expected:continue
        o=item.get("angular_geometry_observation") or item["linear_geometry_observation"]
        raw=bytes.fromhex(row["raw"]["raw_bytes"]["data"])
        for off,pt in zip(o["point_byte_offsets"],o["points_uor"]):
            assert list(struct.unpack_from("<3d",raw,off))==pt;spans+=1
        value=o.get("candidate_sweep_degrees")
        if value is None:value=o["scaled_projected_master_candidate"][0]
        assert math.isclose(value,expected[eid],abs_tol=1e-8)
        assert not o["can_govern_measurement"]
        observed[eid]=value
    assert observed==expected and sha(root/"corpus/safe-dimensions.png")=="8cf7f45c10f784733da68cb772f37e784faf0233fee2aa87e92105600247891c"
    for op in ops[1:]:assert op["archive_exact"] and op["independent_restore_exact"]
    w7=root/"v7-mounted-ev239-accepted";op=json.loads((w7/"operation-results.json").read_text())[0]
    rows7,meta7,archive=records(w7,op);data=archive.read_bytes()
    def key(a):return tuple(tuple(round(v,8) for v in pt) for pt in a)
    oracle=json.loads((root/"v7-tag-id.json").read_text())
    ex=collections.Counter(key(f["geometry"]["coordinates"]) for f in oracle["features"] if f["properties"]["Type"]==3 and f["geometry"]["type"]=="LineString")
    actual=collections.Counter();deleted=0;raw_spans=0;dims=[];framing_holds=[]
    for g in meta7["geometry"]:
        row=rows7[g["native_record_id"]];record=row["record"]
        assert record["index"]==g["index"] and record["deleted"]==g["deleted"]
        if g["kind"]=="Line":
            if g["deleted"]:deleted+=1
            else:actual[key(g["vertices_master"])]+=1
    for row in rows7.values():
        if "record" not in row:continue
        record=row["record"];start=record["offset"];size=(record["words_to_follow"]+2)*2
        payload=bytes.fromhex(record["_raw_view"]["data"])
        assert data[start:start+len(payload)]==payload;raw_spans+=1
        if len(payload)!=size:framing_holds.append({"index":record["index"],"declared_bytes":size,"preserved_bytes":len(payload)})
        if record["element_type"]==33:dims.append({"index":record["index"],"offset":start,"size_bytes":size,"status":"RAW_ONLY"})
    assert ex==actual and len(dims)==2 and raw_spans==1098
    return {"checkpoint":"EV239","status":"OPEN","scope":"Native V8 angular review candidate; V7 previously omitted geometry projection restored, deleted lines explicitly distinct. No authored display/quantity certification.",
      "v8":{"source_url":"https://support.safe.com/hc/en-us/article_attachments/25435870937741",
       "publisher_reference":"https://support.safe.com/hc/en-us/articles/25407715284621-Handling-MicroStation-DGN-Dimensions","screenshot_url":"https://support.safe.com/hc/article_attachments/37361156821389","screenshot_sha256":sha(root/"corpus/safe-dimensions.png"),"source_sha256":ops[0]["expected_sha256"],"independent_visible_anchors":expected,"observed":observed,"exact_point_source_spans":spans,"other_linear_records_not_scored":3,"operation":ops[0],"regression_operations":ops[1:]},
      "v7":{"source_url":"https://raw.githubusercontent.com/omni360/dgnlib/master/dgn/tag.dgn","source_sha256":op["expected_sha256"],"reference":"GDAL 3.10.3 ogr2ogr -preserve_fid -f GeoJSON; coordinate multiset, not independent native ID mapping","oracle_sha256":sha(root/"v7-tag-id.json"),"active_lines_expected":sum(ex.values()),"active_lines_matched":sum((ex&actual).values()),"deleted_lines_preserved":deleted,"raw_source_spans":raw_spans,"native_dimension_records_raw_only":dims,"declared_framing_holds":framing_holds,"operation":op},
      "remaining":"V7 type33 published ISFF excludes binary layout per Bentley KB0055168; type33 V8 display rounding/styles/overrides and other extensions remain open. Type106 is generic extended graphics, not a dimension type. Cadkit main currently only decodes note type33. Do not infer unsupported native object semantics or takeoff."}

if __name__=="__main__":
    r=run(Path(sys.argv[1]));Path(sys.argv[2]).write_text(json.dumps(r,indent=2)+"\n")
    print(r["v8"]["observed"],r["v7"]["active_lines_matched"],r["v7"]["raw_source_spans"])
