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
