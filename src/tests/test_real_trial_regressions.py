"""Regression coverage derived from failure classes, not private trial data."""
import json
import os
from pathlib import Path

import pytest

from src.infra.persistence.windows_paths import windows_io_path, io_path


def test_windows_path_prefix_preserves_drive_unc_and_existing_prefix():
    assert windows_io_path(r'C:\project\nested\drawing.pdf') == r'\\?\C:\project\nested\drawing.pdf'
    assert windows_io_path(r'\\server\share\drawing.pdf') == r'\\?\UNC\server\share\drawing.pdf'
    assert windows_io_path(r'\\?\C:\project\drawing.pdf') == r'\\?\C:\project\drawing.pdf'


def test_pdfium_does_not_decode_content_through_pypdf(tmp_path, monkeypatch):
    fitz = pytest.importorskip('fitz')
    pytest.importorskip('pypdfium2')
    from pypdf import PageObject
    from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
    from src.engine.extractors import local_ocr
    path = tmp_path/'drawing.pdf'
    with fitz.open() as source:
        p = source.new_page()
        p.insert_text((30,40), 'DIMENSION 4000 mm')
        p.draw_line((30,55),(130,55))
        source.save(path)
    def fails(*args, **kwargs):
        raise RuntimeError('Reached maximum number of tokens per stream.')
    monkeypatch.setattr(PageObject,'extract_text',fails)
    monkeypatch.setattr(PageObject,'images',property(fails))
    monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
    result = UniversalPdfExtractor(page_backend='pdfium').extract(str(path))
    assert result.success, result.diagnostics
    page = next(r['data'] for r in result.records if r['type']=='pdf_page')
    assert 'DIMENSION 4000 mm' in page['text_content']
    assert json.loads(page['metadata'])['method'] == 'pdfium_vector'
    assert result.metadata['image_count']==0


@pytest.mark.skipif(os.name!='nt',reason='Windows long-path integration only')
def test_deep_windows_original_is_readable_without_renaming(tmp_path):
    from src.application.services.project_intake import authorized_source
    from src.infra.persistence.original_archive import sha256_file, capture_original
    root = tmp_path/'project'
    root.mkdir()
    source = root.joinpath(*(['nested-long-directory-name']*11), 'drawing.pdf')
    assert len(str(source)) > 260
    Path(io_path(source.parent)).mkdir(parents=True)
    Path(io_path(source)).write_bytes(b'synthetic original')
    assert authorized_source(root,source) == source
    digest = sha256_file(source)
    capture = capture_original(source, root/'.serapeum')
    assert capture[0] == digest
    assert Path(io_path(source)).read_bytes() == b'synthetic original'


def test_failed_extraction_retried_only_on_manual_sync(tmp_path, monkeypatch):
    from src.tests.test_project_intake import mount, until
    from src.engine.extractors.text_extractor import TextExtractor
    from src.engine.extractors.base import ExtractionResult
    root = tmp_path/'project'
    root.mkdir()
    (root/'notes.txt').write_text('Synthetic test observation.')
    real = TextExtractor.extract
    monkeypatch.setattr(TextExtractor,'extract',lambda *a, **k: ExtractionResult(success=False, diagnostics=['controlled failure']))
    db,manager,scanner = mount(root)
    try:
        assert scanner.scan()['queued']==1
        until(lambda: db.execute("SELECT 1 FROM job_queue WHERE type_name='EXTRACT' AND status='FAILED'").fetchone())
        assert scanner.scan()['queued']==0
        monkeypatch.setattr(TextExtractor,'extract',real)
        assert scanner.scan(manual=True)['queued']==1
        until(lambda: db.execute("SELECT 1 FROM job_queue WHERE type_name='EXTRACT' AND status='COMPLETED'").fetchone())
        assert scanner.scan(manual=True)['queued']==0
        assert db.execute("SELECT COUNT(*) FROM job_queue WHERE type_name='EXTRACT'").fetchone()[0]==2
    finally:
        scanner.close()
        manager.stop()
        db.close_all_connections()


def test_ocr_text_and_word_regions_share_one_invocation(monkeypatch,tmp_path):
    from PIL import Image
    from src.engine.extractors import local_ocr
    monkeypatch.setattr(local_ocr,'require_languages',lambda lang:None)
    # This is a mocked invocation contract, not an installed OCR test.
    # Supply a fixed harmless runtime fixture; production path resolution is unchanged.
    helper=tmp_path/'tesseract.exe'
    helper.touch()
    monkeypatch.setattr(local_ocr,'_ocr_runtime',lambda:(helper,None))
    calls=[]
    def recognize(args, **kwargs):
        calls.append((args,kwargs))
        output=Path(args[2])
        output.with_suffix('.txt').write_text('Door 900 mm\n',encoding='utf-8')
        output.with_suffix('.tsv').write_text('level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t10\t10\t12\t10\t96.5\tDoor\n',encoding='utf-8')
    monkeypatch.setattr(local_ocr.subprocess,'run',recognize)
    text, regions=local_ocr.recognize_evidence(Image.new('RGB',(80,80)),'eng+ara')
    assert text=='Door 900 mm' and regions['words'][0]['bbox_px']==[10,10,22,20]
    assert len(calls)==1
    assert calls[0][0][3:]==['-l','eng+ara','-c','tessedit_create_txt=1','-c','tessedit_create_tsv=1']
    assert calls[0][1]['timeout']==60 and calls[0][1]['check'] is True


def test_greeting_is_guidance_not_failed_source_query():
    from types import SimpleNamespace
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    answer=run_mounted_chat_query(SimpleNamespace(active_project_id='trial'),'Hi')
    assert answer['mode']=='informational' and 'What would you like' in answer['answer']
    assert not answer['citations']


@pytest.mark.parametrize("limit, message", [("stream_parsing_work_maximum_count", "maximum number of tokens per stream"), ("array_based_stream_maximum_output_length", "Array-based stream has at least")])
def test_actual_pypdf_work_limit_does_not_block_pdfium(tmp_path, monkeypatch, limit, message):
    fitz=pytest.importorskip('fitz')
    pytest.importorskip('pypdfium2')
    from pypdf import PdfReader
    from pypdf._configuration import CURRENT_CONFIGURATION,get_configuration
    from pypdf.errors import LimitReachedError
    from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
    from src.engine.extractors import local_ocr
    path=tmp_path/'many-paths.pdf'
    with fitz.open() as doc:
        page=doc.new_page()
        page.insert_text((20,30),'NATIVE NOTE 4000 mm')
        for i in range(100):
            page.draw_line((10,50+i),(100,50+i))
        doc.save(path)
    token=CURRENT_CONFIGURATION.set(get_configuration().with_overwrites(**{limit:50}))
    try:
        with pytest.raises(LimitReachedError, match=message):
            PdfReader(path).pages[0].extract_text()
        monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
        result=UniversalPdfExtractor(page_backend='pdfium').extract(str(path))
        assert result.success,result.diagnostics
        page=next(r['data'] for r in result.records if r['type']=='pdf_page')
        assert 'NATIVE NOTE 4000 mm' in page['text_content']
        assert json.loads(page['metadata'])['pdfium_raw_vector_manifest']['counts']['paths']==100
    finally:
        CURRENT_CONFIGURATION.reset(token)


def test_scope_question_in_english_uses_current_arabic_scope_source(tmp_path):
    from types import SimpleNamespace
    from src.tests.test_real_legacy_office import run_ingest
    from src.tests.test_mounted_current_evidence import Recorder
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.services.rag_service import RAGService
    from src.infra.persistence.original_archive import sha256_file
    root=tmp_path/'project'
    root.mkdir()
    scope=root/'نطاق العمل.txt'
    scope.write_text('توريد وتركيب ألواح تشطيب داخلية. تشمل الأعمال التثبيت والتشطيبات.',encoding='utf-8')
    db=run_ingest(root,[scope])
    try:
        model=Recorder()
        controller=SimpleNamespace(active_project_id='offline',db=db,orchestrator=AgentOrchestrator(db=db,llm=model,rag=RAGService(db)),job_manager=None)
        answer=run_mounted_chat_query(controller,'What is the scope of this project?')
        assert answer['mode']=='answered'
        assert answer['citations'] and {c['file_version_id'] for c in answer['citations']}=={sha256_file(scope)}
        assert model.prompts and 'ألواح تشطيب داخلية' in model.prompts[0]
        assert all(c['authority']=='support_only' for c in answer['citations'])
        # Same exact current-source integrity control for name-based retrieval.
        from src.infra.persistence.original_archive import resolve_archive
        digest=sha256_file(scope)
        rel=db.execute('SELECT archive_relpath FROM file_versions WHERE sha256=?',(digest,)).fetchone()[0]
        resolve_archive(db.root_dir,digest,rel).unlink()
        assert not db.search_current_evidence('scope',scope_documents=True)
    finally:
        db.close_all_connections()


def test_project_context_same_save_does_not_create_repeated_revisions(tmp_path):
    from src.infra.persistence.database_manager import DatabaseManager
    from src.application.services.engineering_context import get_engineering_context,set_engineering_context
    root=tmp_path/'project'
    root.mkdir()
    db=DatabaseManager(str(root/'.serapeum'),project_id='trial')
    db.upsert_project(project_id='trial',name='Trial',root=str(root))
    try:
        params=dict(role='Contractor',discipline='Arch',stage='TENDER',substage='Tender review',reason='Initial test')
        first=set_engineering_context(db,'trial',**params)
        assert get_engineering_context(db,'trial')==first
        assert set_engineering_context(db,'trial',**params)==first
        assert db.execute('SELECT count(*) FROM engineering_project_contexts').fetchone()[0]==1
    finally:
        db.close_all_connections()
