"""Mounted source task: type × layer, exact modelspace handles and stale/altered evidence holds."""
from types import SimpleNamespace
import ezdxf
from src.tests.test_engineering_document_workflow import run_ingest
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService

def test_count_intersection_across_native_tables_and_modelspace(tmp_path):
    p=tmp_path/"Plan.dxf"
    d=ezdxf.new("R2010")
    for name in ("WALL","OTHER","DIM"):
        d.layers.new(name)
    m=d.modelspace()
    def line(container,layer):
        return container.add_line((0,0),(1,1),dxfattribs={"layer":layer})
    a=line(m,"WALL");b=line(m,"OTHER");line(m,"WALL")
    tx=m.add_text("Wall note",dxfattribs={"layer":"WALL"})
    dim=m.add_linear_dim(base=(0,3),p1=(0,0),p2=(1,0),angle=0,dxfattribs={"layer":"DIM"})
    dim.render()
    # Paper-space source is not modelspace; never inflate the count.
    line(d.layout(),"WALL")
    d.saveas(p)
    db=run_ingest(tmp_path,[p])
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,
            orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        def ask(kind,layer):
            return run_mounted_chat_query(ctl,f'How many {kind} entities are on layer {layer} in "Plan.dxf"?')
        for kind,layer,count,total in (("LINE","WALL",2,3),("TEXT","WALL",1,3),("DIMENSION","DIM",1,1),("LINE","OTHER",1,1),("LINE","ABSENT",0,0)):
            r=ask(kind,layer)
            assert r["mode"]=="answered",r
            f=r["support_facts"][0]
            assert f["count"]==count and f["layer_entity_count"]==total and len(f["source_handles"])==count
            assert r["citations"][0]["handles"]==f["source_handles"]
        r=ask("LINE","WALL")
        assert a.dxf.handle in r["support_facts"][0]["source_handles"] and b.dxf.handle not in r["support_facts"][0]["source_handles"]
        # Remove one exact source handle from the stored extraction; count must hold.
        db.execute("DELETE FROM cad_entities WHERE handle=?",(a.dxf.handle,));db.commit()
        assert ask("LINE","WALL")["mode"]=="refused"
    finally:db.close_all_connections()
