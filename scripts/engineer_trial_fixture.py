"""Generate fresh disposable first-engineer trial inputs. Never use as real standards.

Run from the repo with PYTHONPATH=. and the existing test environment:
    python scripts/engineer_trial_fixture.py /path/to/new-empty-trial
Keep Project, Revisions and Reference_samples separate during intake. The
facilitator supplies only Project, Reference_samples and timed instructions;
the independent oracle is for review, not an answer prompt.
"""
from pathlib import Path
from decimal import Decimal
import hashlib
import json
import sys

from src.tests.test_fact_source_review import pdf, docx, LINE, DIFFERENT
from src.tests.test_engineering_boq_workflow import write_plan, write_boq
from src.tests.test_p6_relation_fidelity import XER_WITH_PARALLEL_RELATIONS


def build(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    project = root / "Project"
    revision = root / "Revisions"
    references = root / "Reference_samples"
    for directory in (project, revision, references):
        directory.mkdir()
    pdf(project / "Door schedule.pdf", [LINE])
    docx(project / "Specification.docx", LINE)
    docx(revision / "Specification.docx", DIFFERENT)
    (project / "Scope.txt").write_text("Clause 1: Keep access.\nClause 2: Area 45 m2.\nClause 3: Old method.", encoding="utf-8")
    (revision / "Scope.txt").write_text("Clause 1: Keep access.\nClause 2: Area 125 m2.\nClause 4: New method.", encoding="utf-8")
    (project / "plant_room.txt").write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.", encoding="utf-8")
    (revision / "plant_room.txt").write_text("Plant room length: 4 m. width: 3000 mm.", encoding="utf-8")
    handle = write_plan(project / "Plan.dxf")
    write_boq(project / "Issued.xlsx")
    (project / "Spec.txt").write_text("ITEM A1: Ceramic tile finish\n", encoding="utf-8")
    write_boq(revision / "Issued.xlsx", quantity=18, unit="UNKNOWN")
    calendar = "%T\tCALENDAR\n%F\tclndr_id\tclndr_name\n%R\tCAL1\tFive day\n"
    initial = XER_WITH_PARALLEL_RELATIONS + calendar
    updated = initial.replace("2026-01-10", "2026-01-20").replace("TK_Active\t8", "TK_Active\t").replace("\tA1\tSS\t16", "\tUNKNOWN\tSS\t16").replace("Five day", "Six day")
    (project / "Programme.xer").write_text(initial, encoding="latin-1")
    (revision / "Programme.xer").write_text(updated, encoding="latin-1")
    alternate = revision / "Unrelated programme"
    alternate.mkdir()
    (alternate / "Programme.xer").write_text(updated.replace("\tP1\t", "\tP2\t"), encoding="latin-1")
    refs = [
        ("door.txt", "SYNTH-DOOR", "CODE", LINE),
        ("governing.txt", "SYNTH-GOV", "TECHNIQUE", "Synthetic governing requirement for the project item."),
        ("review.txt", "SYNTH-U01", "TECHNIQUE", "Compare exact units and record source conflicts. Synthetic requirement review method."),
        ("method.txt", "SYNTH-U03", "PRACTICE", "Room volume = length times width times height. Synthetic U03 method fixture."),
        ("ethics.txt", "SYNTH-ETHICS", "ETHICS", "Disposable ethics policy fixture. Disclose assumptions and never certify without review."),
    ]
    for filename, code, kind, content in refs:
        (references / filename).write_text(content, encoding="utf-8")
    tasks = {
        "U01": {"request": "Find applicable requirement in the project and selected code: Door D-01 clear width",
                "before": "PROPOSED: both exact 900 mm statements; PDF page 1 and DOCX paragraph 1",
                "after": "HOLD: 900 vs 1000 mm; unissued clarification in Working; old review stale"},
        "U02": {"request": "Compare latest and prior revisions of Scope.txt.",
                "before": "HOLD: prior unavailable", "after": "PROPOSED: literal 45 to 125 m2, clauses 2/3/4; not approved scope"},
        "U03": {"request": "Tender calculate room volume for plant room.",
                "before": str(Decimal("4")*(Decimal("3000")/1000)*Decimal("2.5")) + " m3; 3 conversions and 1 formula; exact source; review only",
                "after": "HOLD: missing height; no approved quantity"},
        "U04": {"request": f'Compare BOQ item "A1" in "Issued.xlsx" sheet "BOQ" against "Plan.dxf" handle {handle} and specification "Spec.txt".',
                "before": "PROPOSED: 20 m2 measured (5 x 4), 18 m2 issued BOQ row 2, +2 m2; no change to original",
                "after": "HOLD: unsupported BOQ unit; no fabricated conversion"},
        "U05": {"request": "Compare latest and prior revisions of Programme.xer.",
                "before": "HOLD: prior unavailable",
                "after": "PROPOSED: A2 target end 2026-01-10 to 2026-01-20; unknown float, unresolved predecessor and changed calendar; no CPM",
                "negative": "HOLD if unrelated programme identity replaces same file"},
    }
    manifest = {"synthetic_only": True, "context": {"role": "Contractor", "discipline": "Arch", "stage": "TENDER", "substage": "Concept estimate"},
                "references": [{"file": f, "code": c, "type": k, "edition": "fixture-2026", "publisher": "Synthetic test authority", "region": "Test"} for f,c,k,_ in refs],
                "tasks": tasks,
                "files": {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}}
    (root / "FACILITATOR_ORACLE.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (root / "RUN_ORDER.txt").write_text(
        "SYNTHETIC TRAINING EXERCISE ONLY. No customer data or real standards.\n"
        "Open Project only (never the parent), wait for completed intake. Select Contractor / Arch / TENDER / Concept estimate.\n"
        "Import Reference_samples individually to the general library as test references with manifest metadata; select SYNTH-DOOR and SYNTH-GOV as the respective governing references; adopt SYNTH-ETHICS for ethics, SYNTH-U03 for PRACTICE and U03, and SYNTH-U01 for U01.\n"
        "Run U01-U05 in initial state. Save each review. U02/U05 will HOLD since no previous revision exists. Then copy each Revisions file into Project using the same filename, one at a time; wait for intake each time, recheck affected review, repeat its request. Only use the unrelated Programme.xer as the final identity negative control. Do not index Revisions or Reference_samples inside Project.\n"
        "Use the bilingual engineer quickstart. Record manual and assisted time including verification and corrections. Facilitator keeps the oracle separate from the engineer during timed work.\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(build(sys.argv[1]), indent=2))
