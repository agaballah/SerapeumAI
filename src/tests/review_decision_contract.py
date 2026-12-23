"""Shared acceptance assertions exercised on actual proposals from each route."""
import pytest
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_dossier import export_engineering_dossier


def assert_decisions(db,global_db,approved_run,propose,review):
    # Approved stage result cannot be silently overwritten with another
    # decision; a rejected/revision-requested result cannot be resurrected.
    with pytest.raises(ValueError,match="already recorded"):
        review(approved_run,"APPROVE","Duplicate stage approval")
    with pytest.raises(ValueError,match="already recorded"):
        review(approved_run,"REJECT","Do not overwrite prior review")
    for decision in ("REJECT","REVISE"):
        work=propose()
        assert work["state"]=="PROPOSED" and work["can_govern_truth"] is False
        run=work["run_id"]
        assert run!=approved_run
        with pytest.raises(ValueError,match="decision and reason"):
            review(run,decision," ")
        assert db.execute("SELECT COUNT(*) FROM engineering_work_reviews WHERE run_id=?",(run,)).fetchone()[0]==0
        saved=review(run,decision,"Engineer stage-only decision")
        assert saved["decision"]==decision and not saved["can_govern_truth"]
        state=saved_review_currentness(db,global_db,"offline",run)
        assert state["state"]=="HISTORICAL" and state["historical_decision"]==decision
        assert not state["can_approve"] and not state["can_export"]
        with pytest.raises(ValueError,match="new engineering request"):
            review(run,"APPROVE","Do not resurrect the result")
        with pytest.raises(ValueError,match="new engineering request"):
            review(run,"REVISE","Do not rewrite the decision")
        with pytest.raises(ValueError,match="Rejected or revision-requested"):
            export_engineering_dossier(db,global_db,"offline",run)
        assert [tuple(r) for r in db.execute("SELECT decision,note FROM engineering_work_reviews WHERE run_id=?",(run,)).fetchall()]==[(decision,"Engineer stage-only decision")]
