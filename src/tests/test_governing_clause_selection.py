"""A search shows options; only an explicit row selection supplies authority."""
import ast
from pathlib import Path


def test_governing_clause_requires_explicit_row_in_multi_result_search():
    source = Path(__file__).resolve().parents[1] / "ui/pages/documents_page.py"
    fn = next(node for node in ast.parse(source.read_text()).body
              if isinstance(node, ast.FunctionDef) and node.name == "governing_clause_from_results")
    namespace = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), "exec"), namespace)
    choose = namespace[fn.name]
    method = {"standard_id": 14, "path": "PDF page 2", "standard_title": "Method", "edition": "2024"}
    practice = {"standard_id": 23, "path": "PDF page 5", "standard_title": "Practice", "edition": "2026"}
    assert choose([method, practice]) is None
    assert choose([practice]) is None
    assert choose([method, practice], 1) == {
        "standard_id": 23, "path": "PDF page 5", "title": "Practice", "edition": "2026"
    }
    assert choose([method, practice], 0)["standard_id"] == 14
    assert choose([method, practice], -1) is None
    assert choose([method, practice], 2) is None
    assert choose([{"standard_id": 23}], 0) is None
    assert choose([], 0) is None
