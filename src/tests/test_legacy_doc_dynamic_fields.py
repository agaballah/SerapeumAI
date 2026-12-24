import zipfile
from src.engine.extractors.word_extractor import WordExtractor

def test_converted_doc_index_and_dynamic_date_retention(tmp_path):
    path=tmp_path/'converted.odt'
    xml='''<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
      <office:body><office:text>
      <text:p>Date: <text:date text:date-value="2026-12-23">December 23, 2026</text:date></text:p>
      <text:table-of-content><text:index-body><text:index-title><text:p>Contents</text:p></text:index-title><text:p>Scope 1</text:p></text:index-body></text:table-of-content>
      <text:section><text:p>Nested clause</text:p></text:section>
      <text:p>Fixed <text:date text:fixed="true">2010</text:date></text:p>
      </office:text></office:body></office:document-content>'''
    with zipfile.ZipFile(path,'w') as z:z.writestr('content.xml',xml)
    result=WordExtractor().extract(str(path))
    assert result.success and result.metadata['partial']
    data=[x['data'] for x in result.records]
    assert [x['text_content'] for x in data]==['Date: ','Contents','Scope 1','Nested clause','Fixed 2010']
    assert data[0]['metadata']['converted_dynamic_field_observations'][0]['converted_display']=='December 23, 2026'
    assert 'review original' in ' '.join(result.metadata['coverage_holds'])


def test_original_cache_ambiguous_paragraph_never_promoted(monkeypatch):
    from src.engine.extractors.base import ExtractionResult
    from src.engine.extractors.legacy_doc_fields import append_source_fields
    digest="a"*64
    row={"story":"main","field_type":"DATE","cached_display":"historical date",
         "simple_paragraph_without_field":"Date:","begin":{"story_cp":1}}
    receipt={"status":"NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY","source_sha256":digest,
        "table_stream":"1Table","table_sha256":"b"*64,"word_document_sha256":"c"*64,"fields":[row]}
    monkeypatch.setattr("src.engine.extractors.legacy_doc_fields.source_fields",lambda *_:receipt)
    pages=[{"type":"pdf_page","data":{"page_no":i,"text_content":"Date:",
       "metadata":{"converted_dynamic_field_observations":[{"field":"date","converted_display":"refreshed"}]}}} for i in (1,2)]
    result=ExtractionResult(records=pages,metadata={})
    append_source_fields(result,"ignored",{"source_sha256":digest,"run_id":"one"})
    assert result.metadata["native_doc_field_count"]==1
    assert result.metadata["native_doc_field_text_recovered_count"]==0
    assert len([r for r in result.records if r["type"]=="pdf_page"])==2
    assert len([r for r in result.records if r["type"]=="native_reader_record"])==1


def test_doc_saved_field_original_hash_gate(tmp_path):
    import pytest
    from src.engine.extractors.legacy_doc_fields import source_fields
    p=tmp_path/"file.doc";p.write_bytes(b"not the expected original")
    with pytest.raises(ValueError,match="identity mismatch"):
        source_fields(p,"0"*64)


def test_actual_legacy_word_native_fields_and_inspector(tmp_path):
    import os,pytest,hashlib,json,shutil
    from pathlib import Path
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.file_inspector_presentation import build_file_inspector_payload
    root=os.environ.get("SERAPEUM_DOC_FIELD_FIXTURES")
    if not root:pytest.skip("Optional exact public legacy DOC date fields")
    source=Path(root)/"InputOutputReference.doc"
    p=tmp_path/source.name;shutil.copy2(source,p)
    digest=hashlib.sha256(p.read_bytes()).hexdigest()
    assert digest=="73bf09e56b312e13d4f88207f952ba2d87b2f56d78dd9615f32f180ada2aac45"
    db=run_ingest(tmp_path,[p])
    try:
        fields=[json.loads(r[0]) for r in db.execute("select raw_json from native_reader_records where record_type='legacy_doc_field_cache' order by ordinal")]
        assert len(fields)==4
        assert [(r["story"],r["cached_display"],r["can_govern_date"]) for r in fields]==[
            ("main","September 24, 2010",False),("header","9/24/10",False),
            ("header","9/24/10",False),("header","9/24/10",False)]
        assert fields[0]["begin"]["story_cp"]==128
        assert fields[0]["recovered_in_text_view"]
        assert db.execute("select count(*) from pdf_pages where text_content='September 24, 2010'").fetchone()[0]==1
        payload=build_file_inspector_payload(db,file_version_id=digest)
        assert "Original DOC field cache" in payload["consolidated_review"]
        assert "9/24/10" in payload["raw_deterministic_extraction"]
        assert "historical cache only" in payload["raw_deterministic_extraction"]
        assert digest==hashlib.sha256(p.read_bytes()).hexdigest()
    finally:db.close_all_connections()
