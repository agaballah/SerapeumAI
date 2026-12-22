"""Validate the *actual generated* engineer trial as a single mounted project.

The planner is synthetic and deliberately only selects from supplied exact
tokens. This is not model, Windows, or engineer acceptance.
"""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import shutil

from scripts.engineer_trial_fixture import build
from src.tests.test_engineering_document_workflow import run_ingest
from src.tests.test_engineering_boq_workflow import reingest
from src.tests.test_engineering_quantity_workflow import Planner
from src.tests.test_fact_source_review import LINE
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.engineering_context import set_engineering_context
from src.application.services.procedure_catalog import adopt
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.compliance.standards_db import StandardsDatabase
from src.reference_service.reference_manager import ReferenceManager


class FixturePlanner(Planner):
    def chat_json(self, *, user, **kwargs):
        data = json.loads(user)
        if "project_choices" in data:
            key = next(k for k, v in data["project_choices"].items() if LINE in v["text"])
            return {"project_token": key, "reference_token": next(iter(data["selected_reference_choices"]))}
        return super().chat_json(user=user, **kwargs)


def test_generated_trial_native_intake_and_five_real_routes(tmp_path):
    root = tmp_path / "trial"
    manifest = build(root)
    project = root / "Project"
    revision = root / "Revisions"
    db = run_ingest(project, sorted(project.iterdir()))
    global_db = DatabaseManager(str(root / "global"), db_name="global.sqlite3")
    try:
        set_engineering_context(db, "offline", **manifest["context"], reason="Synthetic fixture")
        refs = ReferenceManager(db)
        chosen = refs.create_set("References", meta={"project_id": "offline"})
        bindings = {}
        for item in manifest["references"]:
            path = root / "Reference_samples" / item["file"]
            rid = StandardsDatabase(global_db.db_path).import_reference_document(
                str(path), code=item["code"], edition=item["edition"], region=item["region"],
                publisher=item["publisher"], source_type=item["type"], share_confirmed=True)["standard_id"]
            refs.pin_standard("offline", chosen["id"], global_db, rid)
            locator = global_db.execute("SELECT path FROM clauses WHERE standard_id=?", (rid,)).fetchone()[0]
            bindings[item["code"]] = {"standard_id": rid, "path": locator}
        for target, code in (("ETHICS", "SYNTH-ETHICS"), ("PRACTICE", "SYNTH-U03"), ("U03", "SYNTH-U03"), ("U01", "SYNTH-U01")):
            b = bindings[code]
            adopt(db, global_db, "offline", target, b["standard_id"], b["path"], reason="Synthetic trial only", confirmed=True)
        controller = SimpleNamespace(active_project_id="offline", db=db,
            orchestrator=AgentOrchestrator(db=db, llm=FixturePlanner(), rag=RAGService(db, global_db), global_db=global_db), job_manager=None)
        def ask(task, binding=None):
            result = run_mounted_chat_query(controller, manifest["tasks"][task]["request"], governing_reference=bindings.get(binding))
            assert "engineering_work_run" in result, result
            return result["engineering_work_run"]
        def change(filename, source=revision):
            shutil.copyfile(source / filename, project / filename)
            reingest(db, project / filename)
        start = ask("U01", "SYNTH-DOOR")
        assert start["state"] == "PROPOSED", start.get("reason")
        assert {x["location_label"] for x in start["project_source_review"]["assertions"][0]["matches"]} == {"Page 1", "Paragraph 1"}
        assert ask("U02")["state"] == "HOLD"
        quantity = ask("U03", "SYNTH-GOV")
        assert quantity["state"] == "PROPOSED" and quantity["result"]["computed_result"] == "30", quantity
        assert len(quantity["tool_results"]) == 4
        boq = ask("U04")
        assert boq["state"] == "PROPOSED", boq
        assert [boq["result"][x] for x in ("measured_m2", "issued_m2", "difference_m2")] == ["20", "18", "2"]
        assert ask("U05")["state"] == "HOLD"
        for path, sha in manifest["files"].items():
            assert hashlib.sha256((root/path).read_bytes()).hexdigest() == sha, path
        change("Specification.docx")
        held = ask("U01", "SYNTH-DOOR")
        assert held["state"] == "HOLD" and "900 mm" in json.dumps(held) and "1000 mm" in json.dumps(held)
        change("Scope.txt")
        compare = ask("U02")
        assert compare["state"] == "PROPOSED" and "45 m2" in json.dumps(compare) and "125 m2" in json.dumps(compare)
        change("plant_room.txt")
        assert ask("U03", "SYNTH-GOV")["state"] == "HOLD"
        change("Issued.xlsx")
        assert ask("U04")["state"] == "HOLD"
        change("Programme.xer")
        schedule = ask("U05")
        assert schedule["state"] == "PROPOSED", schedule
        issues = schedule["result"]["issues"]
        update = next(i for i in issues if i["kind"] == "ACTIVITY_CHANGED")
        assert update["location"] == "TASK A2" and update["after"]["target_end_date"] == "2026-01-20"
        assert update["before"]["target_end_date"] == "2026-01-10"
        assert {"FLOAT_UNKNOWN", "RELATION_UNRESOLVED", "CALENDAR_RECORD_CHANGED"} <= {i["kind"] for i in issues}
        change("Programme.xer", revision / "Unrelated programme")
        assert ask("U05")["state"] == "HOLD"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = db.execute("SELECT source_path FROM file_versions").fetchall()
        assert all(Path(r[0]).parent == project for r in rows), rows
    finally:
        db.close_all_connections()
        global_db.close_all_connections()
