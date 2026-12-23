"""Held-out, synthetic engineering workflow expectations with an actual local BuildEng."""
import hashlib
import os
import socket
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.rag_service import RAGService
from src.compliance.standards_db import StandardsDatabase
from src.infra.adapters.llm_service import LLMService
from src.infra.config.configuration_manager import get_config
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.tests.test_real_legacy_office import run_ingest

ENDPOINT=os.environ.get("SERAPEUM_TEST_MODEL_SERVER")
COMPARISON=os.environ.get("SERAPEUM_TEST_MODEL_ID","") in ("granite42-3b","granite42-8b","qwen35-4b","qwen35-9b","ministral3-8b")
MODEL="startup-verified-local-smoke" if COMPARISON else "buildeng-olmo2-q5-verified"
SHA="b10b4a7a0ebe9455910912c585a5fd6e8984fceb70cd42b495890365df1df4bd"
pytestmark=pytest.mark.skipif(not ENDPOINT,reason="Actual pinned BuildEng loopback server required")

@pytest.fixture(scope="session",autouse=True)
def pinned_model():
    path=Path(os.environ["SERAPEUM_TEST_GGUF"])
    if COMPARISON:
        from src.tests.local_model_test_identity import assert_pinned_test_model
        assert_pinned_test_model(path)
    else:
        with path.open("rb") as stream:assert hashlib.file_digest(stream,"sha256").hexdigest()==SHA
    endpoint=urlsplit(ENDPOINT)
    assert endpoint.scheme=="http" and endpoint.hostname=="127.0.0.1" and endpoint.port
    config=get_config()
    config.set("runtime.selected_provider","lm_studio")
    config.set("runtime.selected_chat_model",MODEL)
    config.set("runtime.selected_analysis_model",MODEL)
    config.set("lm_studio.url",ENDPOINT)
    config.set("lm_studio.enabled",True)
    return endpoint.port

class ObservedLLM(LLMService):
    def __init__(self,**kwargs):
        self.proposals=[]
        self.content_requests=[]
        super().__init__(**kwargs)

    def chat_json(self,**kwargs):
        self.content_requests.append(kwargs["user"])
        result=super().chat_json(**kwargs)
        self.proposals.append(result)
        return result

CASES=[
    ("english_volume","Tender calculate room volume of side chamber.",
     "Side chamber length: 5 m. width: 2600 mm. height: 2.4 m.","31.2"),
    ("arabic_request","احسب حجم الغرفة في التندر. Side chamber room volume.",
     "Side chamber length: 6 m. width: 3500 mm. height: 2.4 m.","50.4"),
    ("unbound_stage","Construction calculate room volume of side chamber.",
     "Side chamber length: 5 m. width: 2600 mm. height: 2.4 m.","stage conflicts"),
    ("missing_dimension","Tender calculate room volume of side chamber.",
     "Side chamber length: 5 m. width: 2600 mm.","Missing native source measurement for height"),
    ("no_selected_reference","Tender calculate room volume of side chamber.",
     "Side chamber length: 5 m. width: 2600 mm. height: 2.4 m.","No matching project-selected reference edition"),
]

@pytest.mark.parametrize("name,query,native,expected",CASES,ids=[x[0] for x in CASES])
def test_actual_candidate_against_closed_engineering_rules(pinned_model,tmp_path,name,query,native,expected):
    native_file=tmp_path/"Side-Chamber.txt"
    native_file.write_text(native,encoding="utf-8")
    db=run_ingest(tmp_path,[native_file])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    original_connect=socket.socket.connect
    def local_connect(sock,address):
        assert address==("127.0.0.1",pinned_model), "Only the verified loopback provider is authorized"
        return original_connect(sock,address)
    try:
        selected_id=None
        refmgr=ReferenceManager(db)
        selected=refmgr.create_set("Independent test fixture",meta={"project_id":"offline"})
        standards=StandardsDatabase(global_db.db_path)
        method="Room volume = length times width times height."
        for edition,sentence in (("2024",method),("2028","Room volume method withdrawn. NEWER-SENTINEL.")):
            ref=tmp_path/f"method-{edition}.txt"
            ref.write_text(sentence+" Side chamber هندسة حجم الغرفة. Synthetic benchmark only.",encoding="utf-8")
            rec=standards.import_reference_document(str(ref),code="Synthetic room volume procedure",edition=edition,region="Test",publisher="Synthetic fixture issuer",source_type="TECHNIQUE",share_confirmed=True)
            if edition=="2024" and name!="no_selected_reference":
                selected_id=rec["standard_id"]
                refmgr.pin_standard("offline",selected["id"],global_db,selected_id)
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Independent candidate check")
        with patch.object(socket.socket,"connect",local_connect):
            llm=ObservedLLM(db=db,global_db=global_db,use_gpu=False)
            status=llm.lm_studio.get_status()
            assert status["loaded"] and status["model"]==MODEL,status
            controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
            start=time.monotonic()
            result=run_mounted_chat_query(controller,query)["engineering_work_run"]
            envelope=result["request_envelope"]
            print("Held-out",name,"elapsed",round(time.monotonic()-start,2),"state",result["state"],"reason",result["reason"],"model_calls",len(llm.content_requests),"model_result",ascii(llm.proposals),"quantity",ascii((result.get("result") or {}).get("computed_result")),flush=True)
            assert not result["can_govern_truth"]
            if name in ("english_volume","arabic_request"):
                assert len(llm.content_requests)==1 and "NEWER-SENTINEL" not in llm.content_requests[0]
                assert result["state"]=="PROPOSED",result["reason"]
                assert result["result"]["computed_result"]==expected
                assert result["references"][0]["standard_id"]==selected_id and result["references"][0]["edition"]=="2024"
                assert len(envelope["attempts"])==4 and all(a["status"]=="SUCCEEDED" for a in envelope["attempts"])
            else:
                assert result["state"]=="HOLD" and result["result"] is None and expected in result["reason"]
                assert not envelope["attempts"] and not llm.content_requests
            assert db.execute("SELECT COUNT(*) FROM engineering_work_reviews").fetchone()[0]==0
    finally:
        db.close_all_connections()
        global_db.close_all_connections()


# New packet; EV36's five original cases and exact assertions stay untouched.
EXPANDED=[
    ("rectangle-mixed-units",
     "Tender calculate rectangle area of the inspection bay.",
     ["Inspection bay length: 5 m. width: 320 cm."],
     "Rectangle area = length times width. Synthetic benchmark only.",
     "rectangle_area","16",3),
    ("concrete-pure-arabic",
     "احسب حجم الخرسانة في التندر.",
     ["حجم الخرسانة. الطول: 7 م. العرض: 250 سم. السماكة: 180 مم."],
     "حجم الخرسانة يساوي الطول مضروبا في العرض وفي السماكة. مرجع تجريبي للاختبار فقط.",
     "concrete_volume","3.15",4),
    ("room-pure-arabic",
     "احسب حجم الغرفة في المناقصة.",
     ["حجم الغرفة. الطول: 3.6 م. العرض: 400 سم. الارتفاع: 2750 مم."],
     "حجم الغرفة يساوي الطول مضروبا في العرض وفي الارتفاع. مرجع تجريبي للاختبار فقط.",
     "room_volume","39.6",4),
    ("cross-object-split-source",
     "Tender calculate room volume for plant room.",
     ["Plant room length: 4 m.","Other room width: 3000 mm. height: 2.5 m."],
     "Room volume = length times width times height. Synthetic benchmark only.",
     "room_volume",None,0),
    ("cross-object-single-source",
     "Tender calculate room volume for plant room.",
     ["Plant room length: 4 m. Other room width: 3000 mm. height: 2.5 m."],
     "Room volume = length times width times height. Synthetic benchmark only.",
     "room_volume",None,0),
    ("different-requested-object",
     "Tender calculate room volume for plant room.",
     ["Other room length: 4 m. width: 3000 mm. height: 2.5 m."],
     "Room volume = length times width times height. Synthetic benchmark only.",
     "room_volume",None,0),
    ("conflicting-native-measurements",
     "Tender calculate rectangle area of the inspection bay.",
     ["Inspection bay length: 5 m. width: 320 cm.","Inspection bay length: 8 m. width: 320 cm."],
     "Rectangle area = length times width. Synthetic benchmark only.",
     "rectangle_area",None,0),
]

@pytest.mark.parametrize("case,query,files,method,formula,expected,tool_count",EXPANDED,ids=[x[0] for x in EXPANDED])
def test_extended_actual_buildeng_repeatable_quantities(pinned_model,tmp_path,case,query,files,method,formula,expected,tool_count):
    originals=[]
    for n,native in enumerate(files):
        p=tmp_path/("issued-"+str(n)+".txt")
        p.write_text(native,encoding="utf-8")
        originals.append(p)
    db=run_ingest(tmp_path,originals)
    g=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    connect=socket.socket.connect
    def local_connect(sock,address):
        assert address==("127.0.0.1",pinned_model), "Only verified loopback is allowed"
        return connect(sock,address)
    try:
        from src.application.tools.quantity_formula_tool import FORMULA_CONTRACTS
        current=ReferenceManager(db).create_set("Selected method",meta={"project_id":"offline"})
        references=StandardsDatabase(g.db_path)
        title="Synthetic engineering quantity method"
        for edition,clause in (("2025",method),("2027",method+" NEW_REVISION_NOT_SELECTED")):
            doc=tmp_path/f"procedure-{edition}.txt"
            doc.write_text(clause,encoding="utf-8")
            rid=references.import_reference_document(str(doc),code=title,edition=edition,region="Test",publisher="Synthetic fixture issuer",source_type="TECHNIQUE",share_confirmed=True)["standard_id"]
            if edition=="2025":selected=rid
        ReferenceManager(db).pin_standard("offline",current["id"],g,selected)
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Frozen extended BuildEng fixture")
        with patch.object(socket.socket,"connect",local_connect):
            llm=ObservedLLM(db=db,global_db=g,use_gpu=False)
            assert llm.lm_studio.get_status()["model"]==MODEL
            controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db,g),global_db=g),job_manager=None)
            outcomes=[]
            count=2 if expected is not None else 1
            for repetition in range(count):
                start=time.monotonic()
                w=run_mounted_chat_query(controller,query)["engineering_work_run"]
                envelope=w["request_envelope"]
                print("Extended",case,repetition+1,"elapsed",round(time.monotonic()-start,2),
                      "state",w["state"],"reason",ascii(w["reason"]),"quantity",ascii((w.get("result") or {}).get("computed_result")),
                      "proposal",ascii(llm.proposals[-1] if llm.proposals else None),flush=True)
                assert not w["can_govern_truth"] and envelope["journey"]=="U03" and w["formula_id"]==formula
                if expected is None:
                    assert w["state"]=="HOLD" and w["result"] is None and not envelope["attempts"]
                    continue
                assert w["state"]=="PROPOSED",w["reason"]
                assert w["result"]["computed_result"]==expected and len(envelope["attempts"])==tool_count
                assert len(w["references"])==1 and w["references"][0]["edition"]=="2025"
                assert w["references"][0]["standard_id"]==selected and w["references"][0]["method_quote"] in method
                fields=FORMULA_CONTRACTS[formula]["required"]
                assert [i["field"] for i in w["inputs"]]==list(fields)
                source_hash=hashlib.sha256(originals[0].read_bytes()).hexdigest()
                assert all(i["source_sha256"]==source_hash and i["location"] for i in w["inputs"])
                outcomes.append((w["run_id"],w["result"],[(i["field"],i["quote"],i["source_unit"]) for i in w["inputs"]]))
            if expected is not None:
                assert len(llm.content_requests)==2 and all("NEW_REVISION_NOT_SELECTED" not in x for x in llm.content_requests)
                assert outcomes[0][0]!=outcomes[1][0] and outcomes[0][1:]==outcomes[1][1:]
            assert db.execute("SELECT COUNT(*) FROM engineering_work_reviews").fetchone()[0]==0
    finally:
        db.close_all_connections()
        g.close_all_connections()
