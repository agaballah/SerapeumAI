from pathlib import Path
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
