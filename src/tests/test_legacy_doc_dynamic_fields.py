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
