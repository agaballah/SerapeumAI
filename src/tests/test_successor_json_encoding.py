"""Locale-independent repository-owned JSON; no fabricated native source proof."""
import ast
import json
from pathlib import Path
import sys
import importlib.util
import types

from tools import run_successor_operation

def test_successor_cli_preserves_unicode_operation_and_benchmark_json(tmp_path, monkeypatch):
    # Contract fixture: simulate independent completed operation rows, without
    # opening native sources or claiming extraction/engineering acceptance.
    names = ["مضخة-étage.mpp", "برنامج-Å.mpp", "جدول-café.mpp", "مبنى-Łódź.mpp"]
    root = tmp_path / "repo"
    manifests = root / "benchmark/manifests"
    manifests.mkdir(parents=True)
    (manifests / "PUBLIC_CORPUS_ACQUISITIONS.json").write_text(
        json.dumps({"artifacts": [{"file": n, "kind": "native"} for n in names]},
                   ensure_ascii=False), encoding="utf-8")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    work = tmp_path / "work"
    monkeypatch.setattr(run_successor_operation, "ROOT", root)
    monkeypatch.setattr(run_successor_operation, "one", lambda source, *_: {
        "file": source["file"], "extension": ".mpp", "operation": "READ_REVIEW_OR_PARTIAL",
        "source_label": "قطعة أصلية – façade"})
    monkeypatch.setattr(sys, "argv", ["successor", "--corpus", str(corpus), "--work", str(work),
                                    "--extension", ".mpp"])
    run_successor_operation.main()
    raw = (work / "operation-results.json").read_bytes()
    assert "قطعة أصلية – façade".encode("utf-8") in raw
    rows = json.loads(raw.decode("utf-8"))
    assert [x["file"] for x in rows] == names
    # The MPP-only JSON boundary deliberately never calls IFC. Source hosts
    # lacking the optional IFC package can load this isolated test module
    # with an import placeholder; the real Windows native tests are separate.
    source = Path(__file__).resolve().parents[2] / "tools/benchmark_successor_native.py"
    spec = importlib.util.spec_from_file_location("_successor_json_contract", source)
    benchmark_successor_native = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as isolated:
        if importlib.util.find_spec("ifcopenshell") is None:
            isolated.setitem(sys.modules, "ifcopenshell", types.ModuleType("ifcopenshell"))
        spec.loader.exec_module(benchmark_successor_native)
    monkeypatch.setattr(benchmark_successor_native, "ROOT", root)
    monkeypatch.setattr(benchmark_successor_native, "db_data", lambda *_: (None, None, None, None))
    monkeypatch.setattr(benchmark_successor_native, "mpp", lambda case, *_: {
        "file": case["file"], "source_label": case["source_label"]})
    out = tmp_path / "benchmark.json"
    monkeypatch.setattr(sys, "argv", ["benchmark", "--corpus", str(corpus), "--work", str(work),
                                    "--output", str(out), "--mpp-only"])
    benchmark_successor_native.main()
    assert [x["file"] for x in json.loads(out.read_bytes())["results"]] == names
    assert all(x["source_label"] == "قطعة أصلية – façade"
               for x in json.loads(out.read_bytes())["results"])

def test_active_successor_json_text_access_declares_encoding():
    root = Path(__file__).resolve().parents[2]
    files = ["run_successor_operation.py", "benchmark_mpp_cached_source.py",
             "benchmark_rvt_material_source.py", "benchmark_successor_native.py",
             "verify_public_rvt_family_metadata.py", "materialize_successor_native.py"]
    for name in files:
        tree = ast.parse((root / "tools" / name).read_text(encoding="utf-8"))
        for call in ast.walk(tree):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"read_text", "write_text"}):
                # Existing explicitly classified Latin-1 native source reading
                # remains untouched, not forced to UTF-8.
                assert any(k.arg == "encoding" for k in call.keywords), (name, call.lineno)
