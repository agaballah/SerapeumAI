"""Pinned ASCII DXF entity/vertex comparison independent of ezdxf's parser."""
import argparse
import hashlib
import json
import math
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.engine.extractors.dxf_extractor import DXFExtractor


def source_entities(path):
    lines = path.read_text(encoding="ascii").splitlines()
    if len(lines) % 2:
        raise ValueError("Unpaired DXF group codes")
    tags = [(int(lines[i].strip()), lines[i+1].strip()) for i in range(0, len(lines), 2)]
    section = ""
    entries = []
    record = None
    for code, text in tags:
        if code == 0:
            if record is not None:
                entries.append(record)
            record = [text, []] if section == "ENTITIES" and text != "ENDSEC" else None
            if text == "ENDSEC":
                section = ""
        elif code == 2 and text == "ENTITIES" and not section:
            section = text
        elif record is not None:
            record[1].append((code, text))
    if not entries:
        raise ValueError("Missing ENTITIES source section")
    return entries


def source_blocks(path):
    """Independent ASCII BLOCKS source identities and defining entity types."""
    lines=path.read_text(encoding="ascii").splitlines()
    tags=[(int(lines[i].strip()),lines[i+1]) for i in range(0,len(lines),2)]
    in_blocks=False;current=None;entity=None;out={}
    def flush():
        if current is not None and entity is not None:
            typ,fields=entity
            if typ=="BLOCK":
                name=next(v.strip() for c,v in fields if c==2)
                current["name"]=name
                current["base_point"]=[float(next((v for c,v in fields if c==k),"0")) for k in (10,20,30)]
                current["handle"]=next(v.strip() for c,v in fields if c==5)
            else:
                handle=next((v.strip() for c,v in fields if c==5),None)
                if handle:
                    current["entities"].append([handle,typ])
                    if typ in ("SOLID","TRACE"):
                        tags=dict(fields)
                        current.setdefault("solid_source_fields",{})[handle]=[
                            [float(tags.get(c,0)) for c in (10+i,20+i,30+i)] for i in range(4)]
    for code,value in tags:
        if code==2 and value.strip()=="BLOCKS":in_blocks=True;continue
        if not in_blocks:continue
        if code==0:
            flush()
            kind=value.strip()
            if kind=="BLOCK":current={"entities":[]};entity=[kind,[]]
            elif kind=="ENDBLK":
                if current and current.get("name") and not current["name"].casefold().startswith(("*model_space","*paper_space")):
                    out[current["name"]]=current
                current=None;entity=None
            elif kind=="ENDSEC":break
            elif current is not None:entity=[kind,[]]
        elif entity is not None:entity[1].append((code,value))
    return out


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


def compare(path):
    entries = source_entities(path)
    expected = {next(v for c, v in values if c == 5): typ for typ, values in entries}
    r = DXFExtractor().extract(str(path))
    actual = {data["handle"]: data for record in r.records
              if (data := record.get("data", {})).get("handle")}
    identities = sum(actual.get(h, {}).get("entity_type") == typ for h, typ in expected.items())
    vertices = exact = curves = exact_curves = polylines = 0
    for typ, values in entries:
        if typ != "LWPOLYLINE":
            continue
        polylines += 1
        handle = next(v for c, v in values if c == 5)
        raw = {c: float(v) for c, v in values if c in (38, 43, 70, 90, 210, 220, 230)}
        points = []
        for code, value in values:
            if code == 10:
                points.append({"x": float(value), "y": 0.0, "z": raw.get(38, 0.0),
                               "start_width": 0.0, "end_width": 0.0, "bulge": 0.0})
            elif code in (20, 40, 41, 42) and points:
                field = {20: "y", 40: "start_width", 41: "end_width", 42: "bulge"}[code]
                points[-1][field] = float(value)
        got = actual[handle]
        assert len(points) == int(raw[90]) == len(got["vertices"])
        assert got["coordinate_frame"] == "DXF_OCS"
        assert close(got["elevation"], raw.get(38, 0.0))
        assert close(got["constant_width"], raw.get(43, 0.0))
        assert got["extrusion"] == [raw.get(210, 0.0), raw.get(220, 0.0), raw.get(230, 1.0)]
        assert got["closed"] == bool(int(raw.get(70, 0)) & 1)
        vertices += len(points)
        curves += sum(bool(v["bulge"]) for v in points)
        for ev, av in zip(points, got["vertices"]):
            exact += all(close(ev[k], av[k]) for k in ev)
            if ev["bulge"]:
                exact_curves += close(ev["bulge"], av["bulge"])
    dimensions = []
    for typ, values in entries:
        if typ != "DIMENSION":
            continue
        tags = dict(values)
        handle = tags[5]
        got = actual[handle]
        expected_value = float(tags[42])
        expected_kind = int(tags[70]) & 15
        assert got["dimension_kind_code"] == expected_kind
        assert close(got["source_recorded_measurement"], expected_value)
        assert close(got["geometry_derived_measurement"], expected_value)
        assert got["measurement_status"] == "SOURCE_AND_GEOMETRY_AGREE"
        assert close(got["measurement"], expected_value)
        for code, field in ((10,"defpoint"),(13,"defpoint2"),(14,"defpoint3"),(15,"defpoint4"),(16,"defpoint5"),(11,"text_midpoint")):
            if code in tags:
                assert all(close(a,float(tags.get(c,0))) for a,c in zip(got["definition_points"][field],(code,code+10,code+20)))
        assert got["text_override"] == tags.get(1)
        dimensions.append({"handle":handle,"expected_group42":expected_value,"dimension_kind_code":expected_kind,
                           "status":got["measurement_status"],"text_override":got["text_override"]})
    hatches=[]
    for typ,values in entries:
        if typ!="HATCH":continue
        tags=dict(values)
        handle=tags[5];got=actual[handle]
        # Pinned public bracket contains one closed polyline path and one pattern
        # line per hatch. Check directly from source groups, not ezdxf.
        assert int(tags[91])==1 and int(tags[92])&2 and int(tags[78])==1
        offset=next(i for i,(c,v) in enumerate(values) if c==93)
        points=[]
        for c,v in values[offset+1:]:
            if c==97:break
            if c==10:points.append([float(v),0.,0.])
            elif c in (20,42):points[-1][{20:1,42:2}[c]]=float(v)
        assert len(points)==int(tags[93])
        path_record=got["boundary_paths"][0]
        assert path_record["vertices"]==points and path_record["closed"]==bool(int(tags[73]))
        assert path_record["path_type_flags"]==int(tags[92])
        assert got["pattern_name"]==tags[2] and got["solid_fill"]==bool(int(tags[70]))
        assert got["pattern_lines"]==[[float(tags[53]),[float(tags[43]),float(tags[44])],
                                       [float(tags[45]),float(tags[46])],[]]]
        hatches.append({"handle":handle,"pattern_name":tags[2],"vertices":points,
                        "pattern_line":got["pattern_lines"][0],"boundary_path_flags":int(tags[92])})
    blocks=source_blocks(path)
    decoded={rec["data"]["block_name"]:rec["data"] for rec in r.records if rec.get("type")=="dxf_block"}
    assert set(decoded)==set(blocks)
    for name,exp in blocks.items():
        obs=decoded[name]
        assert obs["block_handle"]==exp["handle"] and obs["base_point"]==exp["base_point"]
        assert [[x["handle"],x["entity_type"]] for x in obs["definition_entities"]]==exp["entities"]
        for ent in obs["definition_entities"]:
            if ent["handle"] in exp.get("solid_source_fields",{}):
                assert [[p[k] for k in ("x","y","z")] for p in ent["points"]]==exp["solid_source_fields"][ent["handle"]]
    notes=[]
    for typ,values in entries:
        if typ!="MTEXT":continue
        tags=dict(values);got=actual[tags[5]]
        raw="".join(v for c,v in values if c in (3,1))
        assert got["raw_text"]==raw and got["text"]==raw
        assert got["height"]==float(tags[40]) and got["width"]==float(tags[41])
        assert got["attachment_point"]==int(tags[71])
        if "%%c" in raw:assert "Ø" in got["plain_text"]
        notes.append({"handle":tags[5],"raw_text":raw,"plain_text":got["plain_text"],"char_height":got["height"],"width":got["width"],"attachment":got["attachment_point"]})
    assert r.success and identities == len(expected) and exact == vertices and exact_curves == curves
    return {"file": path.name, "expected_entity_identities": len(expected), "matching_entity_identities": identities,
            "lwpolyline_entities": polylines, "expected_vertices": vertices, "exact_vertices": exact,
            "expected_nonzero_bulges": curves, "exact_nonzero_bulges": exact_curves,
            "raw_ocs_only": True, "dimension_group42_matches":dimensions, "hatch_native_matches":hatches,"block_source_matches":blocks,"mtext_source_matches":notes, "coverage_holds": r.metadata.get("coverage_holds")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--restore-verify", action="store_true")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    rows = {r["file"]: r for r in json.loads(
        (ROOT / "benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text()
    )["artifacts"]}
    out = []
    for name in ("sample-bracket.dxf", "sample-floorplan.dxf"):
        row = rows[name]
        path = args.directory / name
        if args.fetch and not path.exists():
            with urllib.request.urlopen(row["source_url"], timeout=60) as response:
                payload = response.read(1024 * 1024 + 1)
            if len(payload) > 1024 * 1024 or hashlib.sha256(payload).hexdigest() != row["sha256"]:
                raise ValueError("Pinned DXF source changed")
            path.write_bytes(payload)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == row["sha256"], name
        result = compare(path)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        result["source_sha256"] = digest
        if args.restore_verify:
            import sqlite3
            from tools.run_successor_operation import one
            work=args.directory/"operation"
            work.mkdir(exist_ok=True)
            operation=one(row,args.directory,work)
            assert operation["independent_restore_exact"],operation
            root=next(q for q in work.glob("project_"+digest[:12]+"_dxf_*") if not q.name.endswith("__original"))
            db=next(root.rglob("*.sqlite3"))
            with sqlite3.connect(db) as conn:
                records={r[0]:(r[1],json.loads(r[2])) for r in conn.execute("SELECT handle,measurement,raw_json FROM cad_dimensions")}
                for dim in result["dimension_group42_matches"]:
                    value,raw=records[dim["handle"]]
                    assert close(value,dim["expected_group42"]) and raw["measurement_status"]=="SOURCE_AND_GEOMETRY_AGREE"
                    assert raw["source_recorded_measurement"]==dim["expected_group42"]
                for hatch in result["hatch_native_matches"]:
                    raw=json.loads(conn.execute("SELECT raw_json FROM cad_entities WHERE handle=? AND entity_type='HATCH'",(hatch["handle"],)).fetchone()[0])
                    assert raw["boundary_paths"][0]["vertices"]==hatch["vertices"]
                    assert raw["pattern_name"]==hatch["pattern_name"] and raw["pattern_lines"][0]==hatch["pattern_line"]
                for name,block in result["block_source_matches"].items():
                    raw=json.loads(conn.execute("SELECT raw_json FROM cad_blocks WHERE block_name=?",(name,)).fetchone()[0])
                    assert [[x["handle"],x["entity_type"]] for x in raw["definition_entities"]]==block["entities"]
                    for ent in raw["definition_entities"]:
                        if ent["handle"] in block.get("solid_source_fields",{}):
                            assert [[p[k] for k in ("x","y","z")] for p in ent["points"]]==block["solid_source_fields"][ent["handle"]]
                for note in result["mtext_source_matches"]:
                    raw=json.loads(conn.execute("SELECT raw_json FROM cad_text_annotations WHERE handle=?",(note["handle"],)).fetchone()[0])
                    assert raw["raw_text"]==note["raw_text"] and raw["plain_text"]==note["plain_text"]

            result["independent_restore_exact"]=True
        out.append(result)
    print(json.dumps({"scope":"ENTITIES identity, native LWPOLYLINE, DIMENSION and HATCH source fields; not quantities or all CAD semantics",
                      "results":out}, indent=2))
