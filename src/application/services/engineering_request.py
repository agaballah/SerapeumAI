"""Shared, durable engineering request envelope.

The application, not the model, controls state transitions and allowed tool
calls. Interrupted records remain IN_PROGRESS and are never replayed here.
Domain workflows supply their own exact evidence and independent checks.
"""
import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from src.application.tools.tool_invocation_contract import ToolInvocationRequest
from src.application.tools.tool_execution_orchestrator import execute_tool_with_audit
from src.application.tools.tool_execution_audit_sink import InMemoryToolExecutionAuditSink

STAGES=("RECEIVED","CONTEXT_RESOLVED","METHOD_SELECTED","EVIDENCE_BOUND","EXECUTING","CHECKED")
TERMINAL=("PROPOSED","HOLD")
BOUND_JOURNEYS=frozenset({"U01","U02","U03","U04","U05","U06","U07","SCOPE"})
_CONTROL=ContextVar("engineering_request_control",default=None)

class EngineeringWorkCancelled(Exception):
    def __init__(self,payload):
        super().__init__(payload["reason"])
        self.payload=payload

class EngineeringWorkInvalidated(EngineeringWorkCancelled):
    """A selected context or authority changed; saved HOLD, no result."""


@contextmanager
def engineering_control(cancel=None,progress=None):
    token=_CONTROL.set((cancel,progress))
    try:
        yield
    finally:
        _CONTROL.reset(token)


class EngineeringRequest:
    def __init__(self,db,project_id,query,*,journey,intent,deliverable,allowed_tools,max_calls=8,revision_of=None,continuation_of=None,global_db=None):
        if db.project_id and db.project_id!=project_id:
            raise ValueError("Workflow project mismatch")
        self.db=db
        self.global_db=global_db
        self.project_id=project_id
        self.query=query
        self.run_id=uuid.uuid4().hex
        self.sink=InMemoryToolExecutionAuditSink()
        self.allowed_tools=frozenset(allowed_tools)
        self.max_calls=max_calls
        self.stage="RECEIVED"
        self.terminal=False
        self.control=_CONTROL.get()
        self.data={"contract_version":3,"journey":journey,"intent":intent,"deliverable":deliverable,
                   "context":None,"method":None,"evidence_plan":[],"attempts":[],"checks":[],
                   "transitions":[{"stage":self.stage,"at":db._ts()}],
                   "classification":"UNRESOLVED","can_govern_truth":False}
        from src.application.services.task_interpretation import current_interpretation
        interpretation=current_interpretation()
        if interpretation and interpretation.get("canonical_request")==query:
            self.data["task_interpretation"]=interpretation
        if revision_of is not None:
            self.data["revision_of"]=dict(revision_of)
        if continuation_of is not None:
            self.data["continuation_of"]=dict(continuation_of)
        args=(self.run_id,project_id,query,"IN_PROGRESS",json.dumps(self._partial(),ensure_ascii=False),db._ts())
        if continuation_of is None:
            db.execute("INSERT INTO engineering_work_runs(run_id,project_id,query,state,payload_json,created_at) VALUES (?,?,?,?,?,?)",args)
        else:
            # One statement claims each parent once, including other windows.
            claim=db.execute("""INSERT INTO engineering_work_runs(run_id,project_id,query,state,payload_json,created_at)
                SELECT ?,?,?,?,?,? WHERE NOT EXISTS(
                SELECT 1 FROM engineering_work_runs WHERE project_id=?
                  AND json_extract(payload_json,'$.request_envelope.continuation_of.run_id')=?)""",
                args+(project_id,continuation_of["run_id"]))
            if claim.rowcount!=1:
                db.commit()
                raise ValueError("This checkpoint already has a continuation. Open the saved result.")
        db.commit()
        self._notify()
        self._checkpoint()

    def _notify(self):
        if self.control and self.control[1]:
            self.control[1](self.run_id,self.stage)

    def _checkpoint(self):
        if not self.control or not self.control[0] or not self.control[0].is_set():
            return
        reason="Cancelled before completing the engineering request. No result was approved."
        if (self.data["journey"]=="U03" and self.data["intent"] not in ("IFC_AUTHORED_QUANTITY_REPORT","IFC_SOLID_VOLUME_REPORT") and any(a["status"]=="SUCCEEDED" for a in self.data["attempts"])
                and not any(i.get("input_kind")=="DRAWING_MEASUREMENT" for i in self.data["evidence_plan"])):
            reason+=" Check saved reviews for a safe continuation."
        else:
            reason+=" Start a new request to retry."
        payload=self._partial()
        payload.update(state="HOLD",reason=reason,result=None,engineering_context=self.data["context"],
                       inputs=self.data["evidence_plan"],references=[],tool_results=[])
        self._finish("HOLD",payload,classification="CANCELLED_BY_OPERATOR",holds=[reason])
        raise EngineeringWorkCancelled(payload)

    def _partial(self):
        return {"run_id":self.run_id,"project_id":self.project_id,"state":"IN_PROGRESS",
                "request_envelope":self.data,"audit_events":list(self.sink.events()),"can_govern_truth":False}

    def _save(self,state="IN_PROGRESS",payload=None):
        self.db.execute("UPDATE engineering_work_runs SET state=?,payload_json=? WHERE project_id=? AND run_id=?",
                        (state,json.dumps(payload if payload is not None else self._partial(),ensure_ascii=False),self.project_id,self.run_id))
        self.db.commit()

    def _invalidate(self,reason):
        # Same mounted refusal envelope as cancellation, but an authority
        # change is not an operator cancellation. Preserve attempted audit.
        payload=self._partial()
        payload.update(state="HOLD",reason=reason,result=None,engineering_context=self.data["context"],
                       inputs=self.data["evidence_plan"],references=[],tool_results=[])
        self._finish("HOLD",payload,classification="AUTHORITY_CHANGED",holds=[reason])
        raise EngineeringWorkInvalidated(payload)

    def _check_method_snapshot(self):
        if self.data["journey"] not in BOUND_JOURNEYS:return
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        from src.application.services.procedure_catalog import review_binding_snapshot,verify_review_bindings
        ctx=self.data.get("context")
        if not validate_current_context(ctx) or get_engineering_context(self.db,self.project_id)!=ctx:
            self._invalidate("Engineering context changed during the request; regenerate under the current project context.")
        snapshot=self.data.get("procedure_bindings")
        if snapshot is None or review_binding_snapshot(self.db,self.project_id,self.data["journey"])!=snapshot:
            self._invalidate("Review method or professional policy changed during the request; regenerate.")
        if self.data.get("method_authority")=="BOUND_REVIEW_ONLY":
            try:verify_review_bindings(self.db,self.global_db,self.project_id,self.data["journey"],snapshot)
            except (ValueError,OSError,KeyError,TypeError) as exc:self._invalidate(str(exc))

    def _verify_execution_basis(self):
        from src.application.services.method_execution_basis import verify
        try:verify(self.db,self.global_db,self.project_id,self.data)
        except (ValueError,OSError,KeyError,TypeError) as exc:self._invalidate(str(exc))

    def advance(self,stage,**values):
        self._checkpoint()
        if self.terminal or STAGES.index(stage)!=STAGES.index(self.stage)+1:
            raise ValueError("Invalid engineering task transition")
        if stage=="CONTEXT_RESOLVED" and self.data["journey"] in BOUND_JOURNEYS:
            from src.application.services.engineering_context import get_engineering_context,validate_current_context
            from src.application.services.procedure_catalog import review_binding_snapshot
            ctx=values.get("context")
            if not validate_current_context(ctx) or get_engineering_context(self.db,self.project_id)!=ctx:
                self._invalidate("Engineering context is missing or changed before method selection; regenerate.")
            # Freeze actual context and procedure/policy records BEFORE method
            # selection, not after a source reader/model has spent time planning.
            values["context"]=json.loads(json.dumps(ctx,ensure_ascii=False))
            values["procedure_bindings"]=review_binding_snapshot(self.db,self.project_id,self.data["journey"])
            from src.application.services.method_execution_basis import capture
            selected=capture(self.db,self.global_db,self.project_id,self.data["journey"],None,None)
            values["method_selection_authority"]={k:selected[k] for k in ("internal_template_sha256","selection_state","selected_sources")}
        if stage in ("METHOD_SELECTED","EVIDENCE_BOUND","EXECUTING","CHECKED"):
            self._check_method_snapshot()
        if stage=="METHOD_SELECTED":
            from src.application.services.procedure_catalog import executable_method
            try:contract=executable_method(self.data["journey"],self.data["intent"],values.get("method"),self.data["context"],self.allowed_tools,self.max_calls)
            except (ValueError,TypeError,KeyError) as exc:self._invalidate(str(exc))
            values["method_qualification"]="BOUNDED_EXECUTABLE_METHOD_REVIEW_ONLY" if contract is not None else "OTHER_SOURCE_REVIEW_NO_MINIMUM_METHOD_CLAIM"
            if contract is not None:values["executable_procedure"]=contract
        if stage=="EVIDENCE_BOUND":
            selection=(self.data.get("task_interpretation") or {}).get("selection",{})
            selected_version=selection.get("file_version_id")
            selected_versions=set(selection.get("file_version_ids") or ())
            if selected_version:selected_versions.add(selected_version)
            if not selected_versions.issubset({x.get("file_version_id") for x in values.get("evidence_plan",[])}):
                raise ValueError("Selected source revision changed during task interpretation; retry.")
        if stage=="EVIDENCE_BOUND" and self.data["journey"] in BOUND_JOURNEYS:
            from src.application.services.method_execution_basis import capture
            basis=capture(self.db,self.global_db,self.project_id,self.data["journey"],self.data.get("method"),values.get("method_authority"))
            selected={k:basis[k] for k in ("internal_template_sha256","selection_state","selected_sources")}
            if selected!=self.data.get("method_selection_authority"):
                self._invalidate("Selected method source or professional policy changed after context selection; regenerate.")
            if values.get("method_authority")=="BOUND_REVIEW_ONLY" and basis["selection_state"]!="EXACT_SOURCES_BOUND_REVIEW_ONLY":
                self._invalidate("Selected method or professional policy is not currently source-bound; regenerate.")
            # Recheck after the source reads that build the basis.
            self._check_method_snapshot()
            values["method_execution_basis"]=basis
        if stage=="CHECKED":self._verify_execution_basis()
        self.data.update(values)
        self.stage=stage
        self.data["transitions"].append({"stage":stage,"at":self.db._ts()})
        self._save()
        self._notify()

    def execute(self,tool_id,args):
        self._checkpoint()
        if self.terminal or self.stage!="EXECUTING":
            raise ValueError("Tool execution requires bound evidence and valid stage")
        self._check_method_snapshot()
        if len(self.data["attempts"])>=self.max_calls:
            raise ValueError("Engineering task tool call limit reached")
        req_id=uuid.uuid4().hex
        attempt={"request_id":req_id,"tool_id":tool_id,"arguments":args,"status":"REQUESTED"}
        self.data["attempts"].append(attempt)
        if tool_id not in self.allowed_tools:
            attempt["status"]="REJECTED_SCOPE"
            self._save()
            raise ValueError("Tool is outside the selected engineering method")
        from src.application.services.procedure_catalog import verify_executable_method
        try:verify_executable_method(self.data)
        except ValueError:
            attempt["status"]="REJECTED_SCOPE";self._save();raise
        self._save()
        request=ToolInvocationRequest(request_id=req_id,tool_id=tool_id,arguments=args,correlation_id=self.run_id,
                                      requested_by="engineering_request",consent_granted=False)
        try:
            result=execute_tool_with_audit(request,audit_sink=self.sink).to_dict()
            attempt["response"]=result
            if result["response_status"]!="success" or not result["audit_accepted"]:
                raise ValueError("Deterministic tool rejected the request: "+str(result["tool_response"].get("error")))
            attempt["status"]="SUCCEEDED"
            return result
        except Exception:
            attempt["status"]="FAILED"
            raise
        finally:
            self._save()

    def finish(self,state,payload,*,classification,holds):
        self._checkpoint()
        if state=="PROPOSED":
            self._check_method_snapshot()
            self._verify_execution_basis()
            from src.application.services.procedure_catalog import verify_executable_method
            try:verify_executable_method(self.data,terminal=True)
            except (ValueError,TypeError,KeyError) as exc:self._invalidate(str(exc))
        return self._finish(state,payload,classification=classification,holds=holds)

    def _finish(self,state,payload,*,classification,holds):
        if self.terminal or state not in TERMINAL:
            raise ValueError("Invalid terminal engineering state")
        if state=="PROPOSED" and (self.stage!="CHECKED" or not payload.get("result")):
            raise ValueError("Proposed result requires independent checks")
        self.data["classification"]=classification
        self.data["holds"]=list(holds)
        self.data["transitions"].append({"stage":state,"at":self.db._ts()})
        from src.application.services.engineering_output_classification import classify_output
        payload["output_classification"]=classify_output(payload,self.data,state,classification,holds)
        payload["request_envelope"]=self.data
        payload["audit_events"]=list(self.sink.events())
        self._save(state,payload)
        self.terminal=True
        return payload
