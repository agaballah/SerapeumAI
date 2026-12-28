"""Current required fact scope is distinct from raw extraction and authority."""
from src.application.services.project_readiness import expected_fact_builder,fact_job_disposition

def test_declared_automatic_builder_contract_is_not_generic_semantics():
    cases={'a.pdf':'document','a.docx':'source_assertion','a.txt':'source_assertion','a.md':'source_assertion','a.log':'source_assertion','a.ifc':'bim','a.xer':'schedule','a.xlsx':'register','a.xlsm':'register'}
    for path,kind in cases.items():assert expected_fact_builder(path,{})==kind
    for ext in ('csv','tsv','json','yaml','yml','xml','dwg','dxf','dgn','rvt','rfa','mpp','doc','xls','ppt','pptx','png','jpg','jpeg','bmp','tif','tiff','webp'):
        assert expected_fact_builder('a.'+ext,{}) is None
    assert expected_fact_builder('a.xml',{'schedule_format':'MSPDI','source_kind':'MSPDI_SOURCE','schedule_status':'REVIEW_ONLY'})=='schedule'
    assert expected_fact_builder('a.xml',{'schedule_format':'MSPDI','source_kind':'DERIVATIVE_REVIEW_ONLY','schedule_status':'REVIEW_ONLY'}) is None

def test_all_current_stage_states_keep_stale_and_terminal_hold_distinct():
    for kind in ('document','source_assertion','bim','schedule','register'):
        payload={'source_run_id':'new'};result={'count':3,'source_recovery_stage':{'status':'SOURCE_RECOVERY_DISPOSITION_RECORDED','receipt_ids':['assessment']},'fact_stage_binding':{'file_version_id':'v','extraction_run_id':'new','builder_type':kind}}
        jobs=[(kind,'COMPLETED',payload,result,10)]
        fn=lambda q:fact_job_disposition(kind,q,'v','new','assessment',9,'PARTIAL')
        assert fn(jobs)==('TERMINAL_SCOPED_CANDIDATES_WITH_HOLDS',3)
        for state in ('PENDING','RUNNING','DEFERRED','FAILED','CANCELLED'):
            assert fn(jobs+[(kind,state,payload,{},11)])==(state,None)
            assert fn(jobs+[(kind,state,{'source_run_id':'old'}, {},11)])==fn(jobs)
        assert fn([(kind,'COMPLETED',{'source_run_id':'old'},result,10)])==('MISSING_OR_STALE',None)
        assert fn(jobs+[(kind,'COMPLETED',payload,{'_receipt_state':'HOLD_INVALID_OR_OVERSIZE'},11)])==('TERMINAL_EXPLICIT_HOLD',None)
        assert fact_job_disposition(kind,jobs,'v','new','different_assessment',9,'PARTIAL')==('MISSING_OR_STALE',None)

def test_source_receipt_page_hold_not_erased_by_completed_document():
    result={'count':5,'source_assertion_count':0,'source_recovery_stage':{'status':'SOURCE_RECOVERY_DISPOSITION_RECORDED','receipt_ids':['a']},'document_statement_coverage':{'count':0,'pages':[{'status':'HOLD'}]}}
    assert fact_job_disposition('document',[('document','COMPLETED',{},result,10)],'v','new','a',9,'SUCCESS')==('TERMINAL_EXPLICIT_HOLD',0)
