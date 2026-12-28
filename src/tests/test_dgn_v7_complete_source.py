"""Original V7 raw-source inventory and native 3D vertices, no interpretation."""
import struct
from types import SimpleNamespace
import pytest
from src.document_processing.ezdgn_reader import _v7_complete_inventory,_v7_source_vertices

def record(index,typ,data):
    return SimpleNamespace(index=index,element_type=typ,raw_bytes=data,words_to_follow=len(data)//2-2)

def word_swap(v):
    v &= 0xffffffff
    return struct.pack("<HH",v>>16,v&0xffff)

def test_raw_scan_partition_preserves_filtered_children_and_control():
    line,child,control=record(0,3,b"line"),record(1,21,b"pole"),record(2,5,b"control")
    drawing=SimpleNamespace(raw_scan=SimpleNamespace(records=[line,child,control]))
    omitted,count=_v7_complete_inventory(drawing,[SimpleNamespace(record=line)],[])
    assert count==3 and omitted==[child,control]
    with pytest.raises(ValueError):
        _v7_complete_inventory(drawing,[SimpleNamespace(record=line)],[SimpleNamespace(record=line)])
    with pytest.raises(ValueError):
        _v7_complete_inventory(drawing,[SimpleNamespace(record=record(0,3,b"changed"))],[])

def test_native_line_source_3d_signed_coordinate_bytes():
    values=[-123,456,-789,1234,-5678,9012]
    b=bytes(36)+b"".join(map(word_swap,values))
    result=_v7_source_vertices(record(10,3,b),3)
    assert result["vertices_uor"]==[values[:3],values[3:]]
    assert result["source_byte_span"]==[36,60]
    assert bytes.fromhex(result["source_geometry_hex"])==b[36:]
    assert result["status"]=="SOURCE_V7_VERTICES_REVIEW_ONLY" and not result["can_govern_measurement"]
    assert _v7_source_vertices(record(10,3,b[:-4]),3)["status"]=="SOURCE_V7_VERTEX_LAYOUT_HELD"

def test_native_multipoint_pole_count_and_dimension_are_bounded():
    b=bytes(36)+struct.pack("<H",2)+b"".join(map(word_swap,[10,20,30,40,50,60]))
    result=_v7_source_vertices(record(11,21,b),3)
    assert result["vertices_uor"]==[[10,20,30],[40,50,60]]
    assert _v7_source_vertices(record(11,21,b),None)["status"]=="SOURCE_V7_VERTEX_LAYOUT_HELD"
    assert _v7_source_vertices(record(12,28,b),3) is None

@pytest.mark.parametrize("missing_attachment_capture",[False,True])
def test_v7_inventory_upgrade_requeues_once_without_source_change(tmp_path,missing_attachment_capture):
    import json,shutil
    from pathlib import Path
    from unittest.mock import patch
    import ezdgn
    from src.tests.test_project_intake import mount
    from src.tests.test_model_independent_sync import until
    root=tmp_path/"v7";root.mkdir()
    original=Path(ezdgn.__file__).parent/"_data"/"seed_2d.dgn"
    target=root/"drawing.dgn";shutil.copyfile(original,target)
    def wait_receipt(db, expected):
        return until(lambda: db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]>=expected)
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            wait_receipt(db,1)
            run_id,raw=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()
            v=json.loads(raw);assert v["native_inventory_version"]==3
            if missing_attachment_capture:
                v.pop("v7_reference_source_status_counts")
            else:
                v["native_inventory_version"]=2
            db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(v),run_id));db.commit()
        finally:
            scanner.close();manager.stop();db.close_all_connections()
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            wait_receipt(db,2)
            receipt=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0])
            assert receipt["native_inventory_version"]==3
            assert "v7_reference_source_status_counts" in receipt
            assert scanner.scan(manual=True)["queued"]==0
            assert target.read_bytes()==original.read_bytes()
        finally:
            scanner.close();manager.stop();db.close_all_connections()
