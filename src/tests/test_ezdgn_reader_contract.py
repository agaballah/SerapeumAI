from pathlib import Path
import os
import pytest

def test_native_reader_is_optional_and_source_is_immutable(tmp_path):
    source = tmp_path / "drawing.dgn"
    source.write_bytes(b"fixture")
    before = source.read_bytes()
    from src.document_processing import dgn_processor
    result = dgn_processor.process(str(source), str(tmp_path))
    assert result["meta"]["source"] in {"ezdgn", "dgn_processor"}
    assert source.read_bytes() == before

def test_ezdgn_reader_rejects_oversized_input(tmp_path):
    from src.document_processing.ezdgn_reader import read_dgn
    source = tmp_path / "large.dgn"
    source.write_bytes(b"1234")
    result = read_dgn(str(source), max_file_size=3)
    assert result["status"] == "hold"
    assert "size limit" in result["reason"]

def test_ezdgn_reader_reports_seed_format_and_units():
    ezdgn = pytest.importorskip("ezdgn")
    from src.document_processing.ezdgn_reader import read_dgn
    path = Path(ezdgn.__file__).parent / "_data" / "seed_2d.dgn"
    result = read_dgn(str(path))
    assert result["status"] == "read_only"
    assert result["reader_version"] == "0.3.2"
    assert result["source_sha256"] and result["units"]


@pytest.mark.parametrize("env_name, expected", [
    ("SERAPEUM_DGN_V7_FIXTURE", {"kind": "V7", "count": 4}),
    ("SERAPEUM_DGN_V8_FIXTURE", {"kind": "V8", "count": 34}),
])
def test_pinned_public_fixtures_report_versioned_evidence(env_name, expected):
    path = os.environ.get(env_name)
    if not path:
        pytest.skip(f"{env_name} not provided")
    from src.document_processing.ezdgn_reader import read_dgn
    result = read_dgn(path)
    assert result["status"] == "read_only"
    assert result["format"]["kind"] == expected["kind"]
    assert result["entity_count"] == expected["count"]
    assert result["source_sha256"]
    if expected["kind"] == "V7":
        assert result["units"] == "mu"
        assert "Demo Text" in result["text"]
    else:
        assert result["units"] == [{"master": "m", "sub": "mm"}]
        assert "myTéxt" in result["text"]
        assert result["models"][0]["global_origin_uor"] == (0.0, 0.0, 0.0)
        assert "global_origin_master" not in result["models"][0]
        assert result["geometry"][2]["vertices_master"] == [(0.0, 1.0, 2.0), (3.0, 4.0, 5.0)]

def test_decoded_native_binary_data_and_exact_metadata():
    from dataclasses import dataclass
    from src.document_processing.ezdgn_reader import _json_native
    @dataclass
    class Native:
        center: tuple
        data: memoryview
    assert _json_native(Native((1.,2.),memoryview(b'\x00\xff')))=={
        'center':[1.,2.],'data':{'encoding':'hex','data':'00ff'}}

def test_public_dgn_preserves_ellipse_model_and_original(tmp_path):
    import hashlib,shutil,json
    from src.document_processing.ezdgn_reader import read_dgn
    from src.engine.extractors.dgn_extractor import DGNExtractor
    source=os.environ.get("SERAPEUM_DGN_PUBLIC_FIXTURE")
    if not source:pytest.skip("Public pinned native FHWA file not supplied")
    original=Path(source)
    path=tmp_path/'sheet.dgn';shutil.copyfile(original,path)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest=='45fb1dd2aa878354776a3eb9e892c4f4352e095dd2c64242e15b0189cd1462b9'
    r=read_dgn(str(path),include_records=True)
    assert r['entity_count']==345 and r['all_decoded_entity_count']==414 and r['unsupported_count']==956
    assert r['native_inventory_version']==3 and r['decoded_record_count']==3467
    assert len({x['identifier'] for x in r['decoded_records']})==3467
    assert sum(x['type']=='dgn_native_unknown' for x in r['decoded_records'])==956
    assert r['complete_graphical_inventory_count']==1430 and r['structural_graphical_count']==60
    assert r['raw_object_count']==2282 and r['raw_control_object_count']==287 and r['raw_named_object_count']==565 and r['raw_auxiliary_record_count']==1180
    assert r['dimension_source_count']==41 and r['dimension_marker_observation_count']==20
    assert r['dimension_note_leader_count']==29
    leads=[d for d in r['dimension_source_observations'] if d.get('note_point_status')=='SOURCE_NOTE_POINTS_REVIEW_ONLY']
    assert all(d['can_govern_measurement'] is False and len(d['note_points_uor'])==len(d['note_point_byte_offsets']) for d in leads)
    assert sum(d.get('dimension_subtype_byte')==1 for d in r['dimension_source_observations'])==12
    assert r['raw_reference_attachment_record_count']==8 and r['raw_reference_override_record_count']==16
    assert len(r['all_native_text_observations'])==139 and len(r['text'])==128
    assert all(g['model_index'] is not None and g['native_record_id'] for g in r['geometry'])
    marker=next(m for d in r['dimension_source_observations'] for m in d['escaped_marker_observations'] if m['literal_ascii']=='* clear')
    assert marker['literal_hex']=='2a20636c656172' and marker['status']=='RAW_ESCAPED_TEXT_OBSERVATION_ONLY'
    assert all(d['native_display_value_status']=='NOT_DECODED_REVIEW_ONLY' for d in r['dimension_source_observations'])
    ellipse=next(x for x in r['decoded_records'] if x['type']=='dgn_native_entity' and x['raw']['data']['kind']=='ELLIPSE')
    assert ellipse['raw']['data']['center']['master'] and ellipse['raw']['data']['primary_axis_master'] is not None
    assert ellipse['raw']['common']['element_id'] and ellipse['raw']['linkages']
    result=DGNExtractor().extract(str(path),{'run_id':'fixture'})
    assert result.metadata['partial'] and result.metadata['review_only']
    assert result.metadata['xref_decode_status']=='RAW_ATTACHMENTS_PRESENT_UNRESOLVED'
    held=DGNExtractor().extract(str(path),{'run_id':'fixture','source_sha256':'0'*64})
    assert held.metadata['dgn_status']=='hold' and not held.records
    assert len(result.records)==3467 and result.records[0]['data']['derivative_sha256']==digest
    assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
