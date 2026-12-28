"""Controlled profile and refusal tests; authentic publisher proof separate EV539."""
import json,time,hashlib
from unittest.mock import patch
from pathlib import Path
import openpyxl
from src.tests.test_project_intake import mount
from src.engine.builders.register_builder import FACT_TYPE,LINK_TYPE
from src.domain.facts.repository import FactRepository

def test_register_profile_only_exact_physical_headers_duplicate_holds(tmp_path):
    p=tmp_path/"RegisterProject";p.mkdir();source=p/"registered.xlsx";w=openpyxl.Workbook()
    a=w.active;a.title="Submittals";a.append(["Submittal No","Title","Activity ID","Status"]);a.append(["S-1","Door samples","A200","Open"]);a.append(["S-2","Glazing samples",None,"Held"]);a.append(["S-2","Glazing revision",None,"Open"])
    b=w.create_sheet("Generic");b.append(["ID","Description"]);b.append(["X","not a recognized register"])
    c=w.create_sheet("RFI");c.append(["RFI No","Title","Subject"]);c.append(["R-1","Conflicting header","Two title columns"])
    w.save(source);w.close()
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Offline only")):
        db,m,scan=mount(p)
        try:
            assert scan.scan()["queued"]==1
            for _ in range(200):
                j=db.execute("""SELECT result_json,status FROM job_queue WHERE type_name='BUILD_FACTS' AND json_extract(payload_json,'$.builder_type')='register'""").fetchone()
                if j and j[1] in ("COMPLETED","FAILED"):break
                time.sleep(.1)
            assert j and j[1]=="COMPLETED"
            r=json.loads(j[0])["register_source_review"];assert len(r["sheets"])==1 and r["sheets"][0]["counts"]=={"AUTHORED_ROW_CANDIDATE":1,"DUPLICATE_LITERAL_ID_HOLD":2}
            assert r["holds"]==[{"sheet":"RFI","state":"AMBIGUOUS_REGISTER_HEADER_HOLD","header_rows":[1]}]
            fs=db.execute("SELECT fact_id,fact_type,status FROM facts WHERE fact_type IN (?,?)",(FACT_TYPE,LINK_TYPE)).fetchall();assert len(fs)==2
            for f in fs:
                inp=db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(f["fact_id"],)).fetchone();a=json.loads(inp[0])
                assert a["source_type"]=="xlsx" and a["sheet_or_section"]=="Submittals" and a["row_or_paragraph"]==2 and a["cells"]["ID"]=="A2"
                assert not FactRepository(db).certify_fact(f["fact_id"])
            assert scan.scan()["fact_builds_queued"]==0
        finally:scan.close();m.stop();db.close_all_connections()
