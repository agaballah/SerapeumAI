"""Audit source-native site frames after real mount and restore, independent IFC review."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import ifcopenshell
import ifcopenshell.geom
import numpy as np
import olefile

from scripts.native_readers.rvt_compound_source import capture_windows
from src.engine.extractors.rvt_site_review import project_rvt_review_points
from tools.benchmark_rvt_site_frame import frame
from tools.benchmark_rvt_independent import sha,shape_values


def audit(work,oracle_path,reference,cli_observation):
    oracle=json.loads(oracle_path.read_text());assert sha(reference)==oracle["reference_sha256"]
    op=json.loads((work/"operation-results.json").read_text())[0]
    assert op["archive_exact"] and op["independent_restore_exact"]
    root=next(p for p in work.glob("project_*") if not p.name.endswith("__original"))
    original=next(root.glob("*.rvt"));assert sha(original)==oracle["source_sha256"]==op["expected_sha256"]
    db=next(root.rglob("*.sqlite3"))
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as c:
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
        q="select record_type,raw_json from native_reader_records where record_type like 'rvt_native_site_%' order by ordinal"
        rows=c.execute(q).fetchall()
        old=work/(root.name+"__original")/db.relative_to(root)
        with sqlite3.connect(old.resolve().as_uri()+"?mode=ro",uri=True) as d:assert rows==d.execute(q).fetchall()
        meta=json.loads(c.execute("select diagnostics_json from extraction_runs").fetchone()[0])
    summary,=[json.loads(x) for k,x in rows if k=="rvt_native_site_summary"]
    records=[json.loads(x) for k,x in rows if k=="rvt_native_site_record"]
    assert summary["status"]=="NATIVE_SOURCE_FRAME_REVIEW_ONLY" and len(records)==summary["record_count"]
    site=summary["site"];by_stream={}
    for r in records:by_stream.setdefault(r["stream"],[]).append(r)
    checked=0;field_spans=0
    with olefile.OleFileIO(str(original)) as f:
        for stream,rs in by_stream.items():
            offsets=[r["inflated_record_offset"] for r in rs]
            fields=[v for v in site["source_fields"].values() if v["stream"]==stream]
            offsets.extend(v["inflated_offset"] for v in fields)
            windows,receipt=capture_windows(f.openstream(stream).read(),offsets)
            for r in rs:
                b=bytes.fromhex(r["record_bytes_hex"]);w=bytes(windows[r["inflated_record_offset"]][:len(b)])
                assert w==b and hashlib.sha256(w).hexdigest()==r["record_sha256"] and receipt["stored_stream_sha256"]==r["stored_stream_sha256"]
                checked+=1
            for v in fields:
                b=bytes.fromhex(v["bytes_hex"]);assert windows[v["inflated_offset"]][:len(b)]==b
                assert hashlib.sha256(b).hexdigest()==v["sha256"];field_spans+=1
    direct=json.loads(cli_observation.read_text())["site"]
    for key in ("latitude_degrees","longitude_degrees","internal_x_axis_turn_degrees"):
        assert math.isclose(site[key],direct[key],abs_tol=1e-9,rel_tol=0)
    assert np.allclose(site["internal_origin_in_shared_feet"],direct["internal_origin_in_shared_feet"],rtol=0,atol=1e-9)
    ref=ifcopenshell.open(str(reference));derived_path=db.parent/meta["derivative_archive_relpath"]
    assert sha(derived_path)==op["observations"]["derivative_sha256"]
    derived=ifcopenshell.open(str(derived_path));f,g=frame(ref),frame(derived)
    assert f["guid"]==g["guid"]
    native_rotation=np.asarray(site["shared_to_internal_matrix"]).T
    native_origin=np.asarray(site["internal_origin_in_shared_feet"])*.3048
    matches_ref=bool(np.allclose(native_rotation,f["rotation"],atol=1e-8,rtol=0) and np.allclose(native_origin,f["origin_m"],atol=.005,rtol=0))
    def dms(v):return sum(x/y for x,y in zip(v,(1,60,3600,3600*1e6))) if v else None
    rs=ref.by_type("IfcSite")[0];rlat,rlon=dms(rs.RefLatitude),dms(rs.RefLongitude)
    assert rlat is not None and rlon is not None and abs(rlat-site["latitude_degrees"])<1e-7 and abs(rlon-site["longitude_degrees"])<1e-7
    settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
    def lookup(model):
        out={}
        for e in model.by_type("IfcElement"):
            k=str(getattr(e,"Tag",None))
            if k in oracle["elements"] and e.is_a(oracle["elements"][k]["category"]):out.setdefault(k,[]).append(e)
        return out
    p,d=lookup(ref),lookup(derived);checks=[];expected=emitted=correct=vol_correct=centers=0
    for k,v in oracle["elements"].items():
        ex=v.get("geometry")
        if not ex or "hold" in ex:continue
        expected+=1
        if len(p.get(k,[]))!=1 or len(d.get(k,[]))!=1:checks.append({"id":k,"hold":"Missing/ambiguous entity"});continue
        try:
            a=ifcopenshell.geom.create_shape(settings,p[k][0]);b=ifcopenshell.geom.create_shape(settings,d[k][0])
            va=np.asarray(a.geometry.verts).reshape(-1,3);vb=np.asarray(b.geometry.verts).reshape(-1,3)
            vc=project_rvt_review_points(vb,site,g)
            ext=np.ptp(vc,axis=0);ref_extent=np.ptp(va,axis=0)
            assert np.allclose(ref_extent,ex["bbox_axis_extents_m"],atol=1e-6,rtol=1e-6)
            center=((vc.max(axis=0)+vc.min(axis=0))-(va.max(axis=0)+va.min(axis=0)))/2
            center_error=float(np.linalg.norm(center));centers+=center_error<=.005
            match=all(abs(x-y)<=max(.005,.01*abs(x)) for x,y in zip(ex["bbox_axis_extents_m"],ext));correct+=match
            obs=shape_values(d[k][0],settings);volume=obs.get("volume_m3");vm=volume is not None and abs(volume-ex["volume_m3"])<=max(.001,.02*abs(ex["volume_m3"]))
            vol_correct+=vm;emitted+=1
            checks.append({"id":k,"projected_bbox_extent_m":ext.tolist(),"expected_bbox_extent_m":ex["bbox_axis_extents_m"],"bbox_match":match,"volume_match":vm,"bbox_center_error_m":center_error})
        except (ValueError,RuntimeError) as e:checks.append({"id":k,"hold":str(e)[:160]})
    return {"scope":"Actual restored native source record and projected derivative geometry review; no fit. Site datum common to these explicit publisher IFC site frames only; box-center checks not surveying control or absolute authority.","source_sha256":sha(original),"oracle_sha256":sha(oracle_path),"reference_sha256":sha(reference),"operation":op,
            "source_site_records_byte_verified":checked,"source_fields_byte_verified":field_spans,"native_site":site,"restored_records_identical":True,
            "native_matches_official_source_reader":True,"native_matches_publisher_explicit_site_frame":matches_ref,
            "publisher_frame":f,"original_derivative_frame":g,"world_review_bbox_expected":expected,"world_review_bbox_emitted":emitted,
            "world_review_bbox_correct":correct,"volume_correct":vol_correct,"bbox_center_matches_5mm":centers,
            "checks":checks,"absolute_coordinate_authority":False,"quantity_authority":False}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("work","oracle","reference","cli_observation","output"):p.add_argument(name,type=Path)
    a=p.parse_args();r=audit(a.work,a.oracle,a.reference,a.cli_observation);a.output.write_text(json.dumps(r,indent=2)+"\n")
    print({k:v for k,v in r.items() if k in ("source_site_records_byte_verified","source_fields_byte_verified","native_matches_publisher_explicit_site_frame","world_review_bbox_expected","world_review_bbox_correct","volume_correct","bbox_center_matches_5mm")})
