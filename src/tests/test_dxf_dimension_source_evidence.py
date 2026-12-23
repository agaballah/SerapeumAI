"""Dimension records must preserve written, stored and computed evidence separately."""
import json
from pathlib import Path
from types import SimpleNamespace
import ezdxf
from src.tests.test_real_legacy_office import run_ingest
from src.domain.facts.repository import FactRepository
from src.application.services.mounted_chat_runtime import run_mounted_chat_query

def test_explicit_dimension_source_and_geometry_conflict(tmp_path):
    path=tmp_path/"dims.dxf"
    doc=ezdxf.new()
    doc.header["$INSUNITS"]=4
    m=doc.modelspace()
    a=m.add_linear_dim(base=(5,2),p1=(0,0),p2=(10,0)).dimension
    a.dxf.actual_measurement=10
    a.dxf.text="4X <>"
    b=m.add_linear_dim(base=(5,4),p1=(0,0),p2=(10,0)).dimension
    b.dxf.actual_measurement=999
    doc.saveas(path)
    db=run_ingest(tmp_path,[path])
    try:
        version=db.execute("SELECT file_version_id FROM file_versions").fetchone()[0]
        rows={r["handle"]:r for r in FactRepository(db).list_cad_dimensions("offline",version)}
        assert rows[a.dxf.handle]["measurement"]==10
        assert rows[a.dxf.handle]["text_override"]=="4X <>"
        assert rows[a.dxf.handle]["measurement_unit"]=="DXF_INSUNITS_4"
        conflict=rows[b.dxf.handle]
        assert conflict["measurement"] is None and conflict["measurement_status"]=="SOURCE_GEOMETRY_CONFLICT_HOLD"
        assert conflict["source_recorded_measurement"]==999 and conflict["geometry_derived_measurement"]==10
        db.execute("UPDATE cad_dimensions SET raw_json=?,measurement=? WHERE handle=?", (json.dumps({"measurement":1234}),1234,a.dxf.handle))
        assert next(r for r in FactRepository(db).list_cad_dimensions("offline",version) if r["handle"]==a.dxf.handle)["measurement"] is None
    finally:db.close_all_connections()

def test_layer_flags_and_hatch_source_boundary(tmp_path):
    path=tmp_path/"fill.dxf"
    doc=ezdxf.new()
    l=doc.layers.new("HIDDEN")
    l.off();l.freeze();l.lock()
    hatch=doc.modelspace().add_hatch(dxfattribs={"layer":"HIDDEN"})
    hatch.set_pattern_fill("ANSI31")
    hatch.paths.add_polyline_path([(0,0,0),(4,0,0.5),(4,3,0),(0,3,0)],is_closed=True)
    doc.saveas(path)
    db=run_ingest(tmp_path,[path])
    try:
        v=db.execute("SELECT file_version_id FROM file_versions").fetchone()[0]
        rows={r["layer_name"]:r for r in FactRepository(db).query_cad_layers("offline",v)}
        assert rows["HIDDEN"]["locked"]==1 and rows["HIDDEN"]["frozen"]==1 and rows["HIDDEN"]["on_flag"]==0
        raw=json.loads(db.execute("SELECT raw_json FROM cad_entities WHERE entity_type='HATCH'").fetchone()[0])
        assert raw["boundary_paths"][0]["vertices"][1]==[4,0,0.5]
        assert raw["pattern_name"]=="ANSI31" and raw["engineering_authority"]=="REVIEW_ONLY"
    finally: db.close_all_connections()
