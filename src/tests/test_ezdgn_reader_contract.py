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
    assert r['decoded_record_count']==1374
    assert len({x['identifier'] for x in r['decoded_records']})==1374
    assert sum(x['type']=='dgn_native_unknown' for x in r['decoded_records'])==956
    ellipse=next(x for x in r['decoded_records'] if x['type']=='dgn_native_entity' and x['raw']['data']['kind']=='ELLIPSE')
    assert ellipse['raw']['data']['center']['master'] and ellipse['raw']['data']['primary_axis_master'] is not None
    assert ellipse['raw']['common']['element_id'] and ellipse['raw']['linkages']
    result=DGNExtractor().extract(str(path),{'run_id':'fixture'})
    assert result.metadata['partial'] and result.metadata['review_only']
    assert len(result.records)==1374 and result.records[0]['data']['derivative_sha256']==digest
    assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
