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

def test_scaled_insert_attributes_and_legacy_polyline_raw_fields(tmp_path):
    path=tmp_path/"insert.dxf"
    doc=ezdxf.new()
    block=doc.blocks.new("DOOR",base_point=(1,2,0))
    block.add_line((0,0),(1,0))
    block.add_attdef("MARK",(0,0),text="DEFAULT")
    ins=doc.modelspace().add_blockref("DOOR",(12,20),dxfattribs={"xscale":2.5,"yscale":0.5,"zscale":1,"rotation":30,"row_count":2,"row_spacing":3})
    attr=ins.add_attrib("MARK","D-12",(12,20))
    poly=doc.modelspace().add_polyline2d([(0,0),(2,0),(2,3)],close=True)
    poly.vertices[1].dxf.bulge=0.5
    doc.saveas(path)
    db=run_ingest(tmp_path,[path])
    try:
        data=json.loads(db.execute("SELECT raw_json FROM cad_entities WHERE entity_type='INSERT'").fetchone()[0])
        assert data["xscale"]==2.5 and data["yscale"]==.5 and data["row_count"]==2 and data["row_spacing"]==3
        assert data["attributes"][0]["handle"]==attr.dxf.handle and data["attributes"][0]["value"]=="D-12"
        b=json.loads(db.execute("SELECT raw_json FROM cad_blocks WHERE block_name='DOOR'").fetchone()[0])
        assert b["base_point"]==[1,2,0] and b["entity_count"]==2 and len(b["definition_entities"])==2
        assert next(e for e in b["definition_entities"] if e["entity_type"]=="ATTDEF")["value"]=="DEFAULT"
        p=json.loads(db.execute("SELECT raw_json FROM cad_entities WHERE entity_type='POLYLINE'").fetchone()[0])
        assert p["vertex_count"]==3 and p["vertices"][1]["bulge"]==0.5 and p["closed"]
    finally:db.close_all_connections()

def test_optional_mtext_width_preserves_authored_dimension_display(tmp_path):
    from src.engine.extractors.dxf_extractor import DXFExtractor
    path=tmp_path/"display.dxf"
    doc=ezdxf.new();doc.header["$INSUNITS"]=4
    dim=doc.modelspace().add_linear_dim(base=(5,2),p1=(0,0),p2=(10,0))
    dim.render()
    d=dim.dimension
    label=next(iter(doc.blocks.get(d.dxf.geometry).query("MTEXT")))
    label.dxf.discard("width")
    doc.saveas(path)
    result=DXFExtractor().extract(str(path))
    assert result.success
    row=next(r["data"] for r in result.records if r["data"].get("handle")==d.dxf.handle)
    assert row["source_display_status"]=="SINGLE_SOURCE_BLOCK_TEXT_REVIEW_ONLY"
    obs=row["source_display_observations"][0]
    assert obs["literal"]==label.text and obs["text_handle"]==label.dxf.handle and obs["dimension_handle"]==d.dxf.handle
    assert obs["engineering_authority"]=="REVIEW_ONLY" and obs["coordinate_frame"]=="DXF_BLOCK_LOCAL"
    block=next(r["data"] for r in result.records if r["data"].get("block_name")==d.dxf.geometry and r["type"]=="dxf_block")
    text=next(e for e in block["definition_entities"] if e.get("handle")==label.dxf.handle)
    assert text["width"] is None and text["width_status"]=="NOT_SPECIFIED" and not text.get("error")


def test_named_cad_dimension_review_not_latest_drawing(tmp_path):
    paths=[]
    for name,amount in (("first.dxf",125),("second.dxf",250)):
        p=tmp_path/name;doc=ezdxf.new();doc.header["$INSUNITS"]=4
        dim=doc.modelspace().add_linear_dim(base=(5,2),p1=(0,0),p2=(amount,0))
        dim.render();doc.saveas(p);paths.append(p)
    db=run_ingest(tmp_path,paths)
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=None,job_manager=None,project_root=tmp_path)
        response=run_mounted_chat_query(ctl,'What dimensions are shown in "first.dxf"?')
        assert response["mode"]=="answered" and response["supporting_only"],response
        assert "Dimensions in first.dxf" in response["answer"]
        rows=response["answer_presentation"]["sections"][0]["rows"]
        assert len(rows)==1 and rows[0]["geometry_derived_measurement"]==125
        assert len(rows[0]["source_display_observations"])==1
        assert rows[0]["source_display_observations"][0]["engineering_authority"]=="REVIEW_ONLY"
        assert "second.dxf" not in response["answer"]
    finally:db.close_all_connections()


def test_ambiguous_anonymous_block_is_not_a_single_display_value():
    from src.engine.extractors.dxf_extractor import DXFExtractor
    a={"handle":"1","entity_type":"DIMENSION","geometry_block":"*D1","dimension_flags":{"anonymous_geometry_block":True}}
    b={**a,"handle":"2"}
    block={"block_name":"*D1","block_handle":"B","flags":1,"entity_count":1,"definition_entities":[{"handle":"T","entity_type":"TEXT","text":"125"}]}
    DXFExtractor._link_dimension_display_text([{"type":"dxf_entity","data":a},{"type":"dxf_entity","data":b},{"type":"dxf_block","data":block}])
    assert a["source_display_status"]==b["source_display_status"]=="SOURCE_DISPLAY_UNQUALIFIED"
    assert not a["source_display_observations"] and not b["source_display_observations"]
