"""Faults from the owner trial: UI lease wait, stale status, inventory and row display."""
import hashlib
import json
import sqlite3
import time
from threading import Event
from types import SimpleNamespace

import pytest
from PIL import Image


class Widget:
    def __init__(self):self.values={};self.packed=False
    def configure(self,**kwargs):self.values.update(kwargs)
    def winfo_manager(self):return 'pack' if self.packed else ''
    def pack(self,**kwargs):self.packed=True
    def set(self,value):self.values['selection']=value


def test_preview_stays_responsive_and_rejects_invalid_next(monkeypatch):
    from src.ui.panels import file_detail_panel as mod
    entered=Event();release=Event();closed=Event();calls=[];callbacks=[]
    def reader(db,row,page,backend,cancel=None):
        calls.append((row['file_version_id'],page));entered.set()
        assert release.wait(3),'test did not release the simulated reader lease'
        return Image.new('RGB',(4,4)),1
    monkeypatch.setattr(mod,'render_archived_pdf_page',reader)
    monkeypatch.setattr(mod.ctk,'CTkImage',lambda **kw:kw['light_image'])
    cls=mod.FileDetailPanel
    p=SimpleNamespace(db=SimpleNamespace(close_connection=closed.set),
        _source_version={'file_version_id':'v1','sha256':'a'*64,'source_path':'one.pdf','file_ext':'.pdf'},
        page_no=1,_preview_page=1,_preview_generation=0,_preview_identity=None,_preview_after_id=None,
        _preview_total=None,_preview_busy=False,_preview_ready=False,_pdf_preview_backend='pdfium',
        _sheet_navigation_busy=False,winfo_exists=lambda:True,
        after=lambda delay,cb:callbacks.append(cb) or str(len(callbacks)),after_cancel=lambda aid:None)
    for name in ('previous_page_button','next_page_button','retry_preview_button','measure_pdf_button',
        'written_pdf_button','source_region_button','sheet_caption_button','view_review_button','table_review_button',
        'sheet_visual_button','recovered_text_button','visual_region_button','raster_chain_button','raster_visual_button',
        'original_image','original_status','sheet_candidate_open','sheet_candidate_menu','sheet_visual_bar'):
        setattr(p,name,Widget())
    for name in ('_render_original','_preview_controls','_apply_original_preview','_cancel_preview'):
        setattr(p,name,getattr(cls,name).__get__(p))
    p._render_original(0)
    assert entered.wait(2) and p._preview_busy and p.next_page_button.values['state']=='disabled'
    # No synchronous wait / another request while a protected reader is busy.
    p._render_original(1)
    assert calls==[('v1',1)] and callbacks
    callbacks.pop(0)(); assert p._preview_busy
    release.set();assert closed.wait(2)
    deadline=time.monotonic()+2
    while p._preview_busy and time.monotonic()<deadline:
        if callbacks:callbacks.pop(0)()
        time.sleep(.01)
    assert not p._preview_busy and p._preview_total==1 and p._preview_ready
    assert 'Page 1/1' in p.original_status.values['text']
    assert p.previous_page_button.values['state']==p.next_page_button.values['state']=='disabled'
    p._render_original(1);p._render_original(-1)
    assert calls==[('v1',1)]

    # Request then destroy/switch before its queued result is applied.
    entered.clear();release.clear();closed.clear();p._render_original(0)
    assert entered.wait(2);old_callbacks=list(callbacks);p._cancel_preview();assert p._preview_cancel_event.is_set()
    release.set();assert closed.wait(2)
    for cb in old_callbacks:cb()
    assert 'Reading exact original' in p.original_status.values['text']


def test_raw_database_preview_uses_named_columns_and_scalar_values():
    from src.ui.pages.project_explorer import read_table_preview
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE "test data" ("name", "huge", "bin", "n")')
    db.execute('INSERT INTO "test data" VALUES (?,?,?,?)',('literal','A'*5000,b'123',7))
    cols,rows=read_table_preview(db,'test data');assert cols==('name','huge','bin','n')
    assert rows[0][0]=='literal' and rows[0][1].endswith('[preview truncated]') and rows[0][2]=='[binary: 3 bytes]' and rows[0][3]==7
    assert db.execute('SELECT length(huge) FROM "test data"').fetchone()[0]==5000
    with pytest.raises(ValueError):read_table_preview(db,'test data; DROP TABLE "test data"')
    db.close()


def test_stale_running_stage_with_cancelled_job_is_terminal_not_spinning():
    from src.tests.test_project_intake_readiness import IntakeReadinessTest
    t=IntakeReadinessTest();t.setUp()
    try:
        v=t.add_document('interrupted.pdf','sha',status='RUNNING:ROUTING_EXTRACTION')
        t.db.execute('INSERT INTO job_queue VALUES(?,?,?,?)',('project','EXTRACT','RUNNING',json.dumps({'file_version_id':v})))
        assert t.state({'interrupted.pdf':'sha'}).sources[0].state=='extracting'
        t.db.execute("UPDATE job_queue SET status='CANCELLED'")
        result=t.state({'interrupted.pdf':'sha'})
        assert result.sources[0].state=='failed' and result.dispositioned==1 and not result.chat_ready
        t.db.execute('DELETE FROM job_queue')
        assert t.state({'interrupted.pdf':'sha'}).sources[0].state=='failed'
    finally:t.doCleanups()


def test_disk_failure_recovers_once_only_after_space_restored(tmp_path,monkeypatch):
    from src.application.services.project_intake import ProjectIntake
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.jobs.job_queue import SQLiteJobQueue
    from src.infra.persistence.database_manager import DatabaseManager
    from pypdf import PdfWriter
    root=tmp_path/'tender';root.mkdir();path=root/'scope.pdf'
    writer=PdfWriter();writer.add_blank_page(100,100);writer.write(path)
    db=DatabaseManager(str(root/'.serapeum'),project_id='tender')
    db.upsert_project(project_id='tender',name='Tender',root=str(root))
    q=SQLiteJobQueue(db);manager=SimpleNamespace(db_manager=db,submit=q.enqueue)
    result=IngestFileJob('initial','tender',str(path),authorized_root=str(root)).run({'db':db,'manager':manager})
    vid=result['version_id'];digest=hashlib.sha256(path.read_bytes()).hexdigest()
    db.execute("UPDATE job_queue SET status=CASE WHEN type_name='EXTRACT' THEN 'FAILED' ELSE 'COMPLETED' END")
    db.execute("INSERT INTO extraction_runs(run_id,file_version_id,extractor_id,extractor_version,started_at,ended_at,status,diagnostics_json) VALUES(?,?,?,?,?,?,?,?)",('failed-run',vid,'pdf','1',1,2,'FAILED',json.dumps({'error':'PDF temporary staging disk budget exceeded'})))
    db.commit();scanner=ProjectIntake(root,'tender',manager)
    space=SimpleNamespace(free=64*1024**2)
    monkeypatch.setattr('src.application.services.project_intake.shutil.disk_usage',lambda _:space)
    assert scanner.scan()['queued']==0
    space.free=2*1024**3
    assert scanner.scan()['queued']==1
    retry=db.execute("SELECT status,payload_json FROM job_queue WHERE job_id=?",('retry_disk_'+vid,)).fetchone()
    assert retry[0]=='PENDING' and json.loads(retry[1])['force'] is True
    assert scanner.scan()['queued']==0
    db.execute("UPDATE job_queue SET status='COMPLETED' WHERE job_id=?",('retry_disk_'+vid,));db.commit()
    scanner.close();scanner=ProjectIntake(root,'tender',manager)
    assert scanner.scan()['queued']==0
    assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
    scanner.close();db.close_all_connections()


def test_restart_terminalizes_only_project_orphan_extraction(tmp_path):
    from src.application.jobs.job_queue import SQLiteJobQueue
    from src.infra.persistence.database_manager import DatabaseManager
    from src.application.jobs.ingest_file_job import IngestFileJob
    root=tmp_path/'workspace';root.mkdir();path=root/'original.txt';path.write_text('literal source')
    db=DatabaseManager(str(root/'.serapeum'),project_id='workspace');db.upsert_project(project_id='workspace',name='Workspace',root=str(root))
    q=SQLiteJobQueue(db);manager=SimpleNamespace(db_manager=db,submit=q.enqueue)
    vid=IngestFileJob('initial','workspace',str(path),authorized_root=str(root)).run({'db':db,'manager':manager})['version_id']
    def insert(id,status):db.execute("INSERT INTO extraction_runs(run_id,file_version_id,extractor_id,extractor_version,started_at,status,diagnostics_json) VALUES(?,?,?,?,?,?,?)",(id,vid,'text','1',1,status,json.dumps({'message':'original stage'})))
    insert('accepted','SUCCESS');insert('orphan','RUNNING:ISOLATED_READING');db.execute("UPDATE job_queue SET status='RUNNING' WHERE type_name='EXTRACT'");db.commit()
    assert q.hold_interrupted_for_project('workspace')==1
    accepted=db.execute("SELECT status FROM extraction_runs WHERE run_id='accepted'").fetchone()[0]
    orphan=db.execute("SELECT status,ended_at,diagnostics_json FROM extraction_runs WHERE run_id='orphan'").fetchone()
    assert accepted=='SUCCESS' and orphan[0]=='CANCELLED' and orphan[1]
    d=json.loads(orphan[2]);assert d['message']=='original stage' and d['interrupted'] and d['interrupted_stage']=='RUNNING:ISOLATED_READING'
    assert path.read_text()=='literal source';db.close_all_connections()


def test_glb_and_gltf_originals_are_archived_and_native_jobs_queued(tmp_path):
    from src.infra.persistence.database_manager import DatabaseManager
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.services.project_intake import ProjectIntake
    from src.application.jobs.job_queue import SQLiteJobQueue
    root=tmp_path/'model';root.mkdir();g=root/'received.glb';g.write_bytes(b'glTFexample original bytes')
    t=root/'received.gltf';t.write_text('{"asset":{"version":"2.0"}}')
    db=DatabaseManager(str(root/'.serapeum'),project_id='model');db.upsert_project(project_id='model',name='Model',root=str(root))
    q=SQLiteJobQueue(db);manager=SimpleNamespace(db_manager=db,submit=q.enqueue)
    scanner=ProjectIntake(root,'model',manager);assert scanner.scan()['queued']==2
    for p in (g,t):
        out=IngestFileJob('ingest_'+p.suffix,'model',str(p),authorized_root=str(root)).run({'db':db,'manager':manager})
        arc=db.execute('SELECT archive_relpath FROM file_versions WHERE file_version_id=?',(out['version_id'],)).fetchone()[0]
        assert (root/'.serapeum'/arc).read_bytes()==p.read_bytes()
    assert db.execute("SELECT count(*) FROM job_queue WHERE type_name='EXTRACT'").fetchone()[0]==2
    scanner.close();db.close_all_connections()


def test_cancelled_preview_does_not_execute_reader(monkeypatch):
    from src.infra.services import document_reader_process as mod
    from src.infra.adapters.cancellation import CancellationError
    e=Event();e.set();calls=[]
    monkeypatch.setattr(mod,'_execute_reader',lambda *a,**k:calls.append((a,k)))
    with pytest.raises(CancellationError):mod.execute_reader('pdf_operation','x.pdf',{},cancel=e)
    assert not calls


def test_research_foundation_is_general_and_explicitly_unqualified():
    from src.application.services.investigation_foundation import STEPS,review_text
    assert len(STEPS)==5
    text=review_text()
    assert 'not a professional standard' in text and 'Runtime implementation and real engineer qualification remain incomplete' in text
    assert 'International guidance supplements local authority only' in text and 'Human engineer decides and approves' in text
