"""Bounded source-level A → B → A check; does not claim desktop UI acceptance."""
import tempfile
import unittest
from pathlib import Path

from src.application.services.engineering_context import get_engineering_context, set_engineering_context, quantity_use_basis
from src.compliance.standards_db import StandardsDatabase
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager


class SharedReferenceProjectSwitchTest(unittest.TestCase):
    def test_engineering_request_basis_changes_with_project_role_and_stage(self):
        from src.application.services.engineering_quantity_workflow import run_quantity_workflow

        class NeverPlan:
            def chat_json(self, **kwargs):
                raise AssertionError("No model should run without the applicable source/method")

        with tempfile.TemporaryDirectory() as working:
            root=Path(working)
            db=DatabaseManager(str(root/"project"),project_id="P")
            shared=DatabaseManager(str(root/"installation"),db_name="global.sqlite3")
            try:
                db.upsert_project(project_id="P",name="P",root=str(root/"project"))
                for role,stage,expected in (
                    ("Contractor","TENDER","CONTRACTOR_TENDER_ESTIMATE_REVIEW"),
                    ("Technical Consultant","DESIGN","CONSULTANT_DESIGN_QUANTITY_REVIEW"),
                    ("Contractor","CONSTRUCTION","CONSTRUCTION_QUANTITY_REVIEW"),
                    ("Facility Operator","OPERATIONS_MAINTENANCE","OPERATIONS_MAINTENANCE_QUANTITY_REVIEW"),
                ):
                    ctx=set_engineering_context(db,"P",role=role,discipline="Arch",stage=stage,
                                                substage="Fixture",reason="Test context")
                    self.assertEqual(quantity_use_basis(ctx)[0],expected)
                    out=run_quantity_workflow(db,shared,NeverPlan(),"P","Calculate room volume.")
                    line=out["engineering_work_run"]
                    self.assertEqual(line["quantity_use_basis"],expected)
                    self.assertEqual(line["state"],"HOLD")
                    self.assertEqual(line["tool_results"],[])
                    self.assertIn(("adopted measurement method" if stage in ("CONSTRUCTION","OPERATIONS_MAINTENANCE")
                                   else "No matching project-selected reference"),line["reason"])
            finally:
                db.close_all_connections()
                shared.close_all_connections()

    def test_same_library_two_project_dbs_and_independent_pins(self):
        with tempfile.TemporaryDirectory() as working:
            base = Path(working)
            shared = DatabaseManager(str(base/"installation"/".serapeum"), db_name="global.sqlite3")
            self.addCleanup(shared.close_all_connections)
            standards = StandardsDatabase(shared.db_path)
            shared_file = Path(shared.db_path).resolve()
            fingerprint = (shared_file.stat().st_dev,shared_file.stat().st_ino)
            roots = {project: base/project for project in ("A","B","C")}
            contexts={
                "A":dict(role="Contractor", discipline="Arch", stage="TENDER", substage="Concept estimate", reason="Tender basis"),
                "B":dict(role="Technical Consultant", discipline="Str", stage="DESIGN", substage="Design development", reason="Design review"),
                "C":dict(role="Facility Operator", discipline="Facilities / O&M", stage="OPERATIONS_MAINTENANCE", substage="Asset condition review", reason="O&M review"),
            }
            references={}
            for year in ("2024","2026"):
                source=base/f"synthetic-code-{year}.txt"
                source.write_text(f"Fixture bearing clause for code edition {year}.",encoding="utf-8")
                receipt=standards.import_reference_document(source,code="Fixture shared code",edition=year,
                    region="Test jurisdiction",publisher="Fixture issuer",source_type="CODE",share_confirmed=True)
                self.assertEqual(receipt["status"],"SUCCESS",receipt)
                references[year]=receipt["standard_id"]
            source=base/"shared-manual.txt"
            source.write_text("Fixture handover workflow in the shared manual.",encoding="utf-8")
            manual=standards.import_reference_document(source,code="Fixture handover manual",edition="2025",
                region="Test jurisdiction",publisher="Fixture issuer",source_type="MANUAL",share_confirmed=True)
            self.assertEqual(manual["status"],"SUCCESS",manual)

            for project,year in (("A","2024"),("B","2026"),("C","2024")):
                db=DatabaseManager(str(roots[project]/".serapeum"),project_id=project)
                try:
                    db.upsert_project(project_id=project,name=project,root=str(roots[project]))
                    self.assertIsNone(get_engineering_context(db,project))
                    set_engineering_context(db,project,**contexts[project])
                    manager=ReferenceManager(db)
                    refset=manager.create_set(f"Project {project} references",meta={"project_id":project})
                    manager.pin_standard(project,refset["id"],shared,references[year])
                    manager.pin_standard(project,refset["id"],shared,manual["standard_id"])
                finally:
                    db.close_all_connections()

            seen_paths={}
            for project,year in (("A","2024"),("B","2026"),("C","2024"),("A","2024")):
                db=DatabaseManager(str(roots[project]/".serapeum"),project_id=project)
                try:
                    seen_paths[project]=Path(db.db_path).resolve()
                    self.assertNotEqual(seen_paths[project],shared_file)
                    record=get_engineering_context(db,project)
                    self.assertTrue(all(record[k]==v for k,v in contexts[project].items()))
                    manager=ReferenceManager(db)
                    code=manager.retrieve_pinned_references(project,shared,"bearing")
                    self.assertEqual({item["standard_id"] for item in code},{references[year]})
                    self.assertEqual({item["edition"] for item in code},{year})
                    lookup=manager.retrieve_pinned_references(project,shared,"handover")
                    self.assertEqual({item["standard_id"] for item in lookup},{manual["standard_id"]})
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0],0)
                    self.assertEqual((shared_file.stat().st_dev,shared_file.stat().st_ino),fingerprint)
                finally:
                    db.close_all_connections()
            self.assertEqual(len(set(seen_paths.values())),3)
            self.assertEqual(shared.execute("SELECT COUNT(*) FROM standards").fetchone()[0],3)
            shared.close_all_connections()
