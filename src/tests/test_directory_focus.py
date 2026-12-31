from pathlib import Path
from types import SimpleNamespace
import pytest

from src.application.services.directory_focus import capture_focus,directory_entries,FocusMode
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.tests.test_engineering_document_workflow import run_ingest
from src.application.services.project_intake import authorized_source
from src.infra.persistence.original_archive import sha256_file

def test_real_mounted_focus_preserves_identity_and_authority(tmp_path):
    arch=tmp_path/"Architecture";arch.mkdir()
    struct=tmp_path/"Structure";struct.mkdir()
    first=arch/"Door.txt";first.write_text("Door D01 fire 60 minutes.")
    second=struct/"Door.txt";second.write_text("Door D02 fire 30 minutes.")
    spec=tmp_path/"Specification.txt";spec.write_text("Door D01 acoustic STC45.")
    db=run_ingest(tmp_path,[first,second,spec])
    try:
        controller=SimpleNamespace(active_project_id="offline",db=db,project_root=str(tmp_path),workspace_chat_mode="READY")
        focus=capture_focus(db,"offline",tmp_path,arch,[first])
        answer=run_mounted_chat_query(controller,"find evidence for Door",focus=focus)
        assert answer["compliance_status"]=="FOCUS_CANDIDATE_DISCOVERY_ONLY",answer
        evidence=answer["focus_evidence"]
        assert {r["source_path"] for r in evidence["selected"]}=={str(first)}
        assert str(spec) in {r["source_path"] for r in evidence["related_candidates"]}
        assert not evidence["complete"] and not answer["can_govern_truth"]
        strict=capture_focus(db,"offline",tmp_path,arch,[first],FocusMode.SELECTED_ONLY)
        answer=run_mounted_chat_query(controller,"find evidence for Door",focus=strict)
        assert answer["focus_evidence"]["related_candidates"]==[]
        assert answer["focus_evidence"]["pinned_reference_candidates"]==[]
        assert run_mounted_chat_query(controller,"Export a door RFQ",focus=focus)["compliance_status"]=="FOCUS_WORKFLOW_UNQUALIFIED"
        assert run_mounted_chat_query(controller,"find evidence for Door",focus=focus,selected_paths=[str(first)])["compliance_status"]=="FOCUS_CONFLICT"
        controller.workspace_chat_mode="WAITING"
        assert run_mounted_chat_query(controller,"find evidence for Door",focus=focus)["compliance_status"]=="PROJECT_INTAKE_WAITING"
        controller.workspace_chat_mode="READY"
        inventory={str(p):sha256_file(p) for p in (first,second,spec)}
        entries=directory_entries(db,"offline",tmp_path,tmp_path,inventory)
        assert ".serapeum" not in {e.name for e in entries}
        pending=arch/"New.txt";pending.write_text("new")
        entries=directory_entries(db,"offline",tmp_path,arch,inventory)
        assert next(e for e in entries if e.name=="New.txt").status=="NOT_YET_OBSERVED"
        first.write_text("Door D01 changed.")
        assert run_mounted_chat_query(controller,"find evidence for Door",focus=focus)["compliance_status"]=="FOCUS_NOT_CURRENT"
    finally:db.close_all_connections()

def test_output_and_scope_are_not_source_authority(tmp_path):
    p=tmp_path/"Working";p.mkdir()
    f=p/"Draft.txt";f.write_text("draft")
    with pytest.raises(ValueError):authorized_source(tmp_path,f)
