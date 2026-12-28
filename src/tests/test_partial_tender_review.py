from src.application.services.partial_tender_review import candidate_rows,qty,_validate_selection,KIND
import pytest

def cell(i,v,other=None):return {'column':i,'column_span':1,'bbox':[i*10,0,(i+1)*10,10],'reading_status':'AGREE_REVIEW_ONLY' if v else 'EMPTY_REVIEW_ONLY','reading_candidates':[v,v if other is None else other],'source_crop_sha256':'a'*64}
def row(i,values):return {'row':i,'status':'ROW_GEOMETRY_REVIEW_ONLY','cells':[cell(j,v) for j,v in enumerate(values)]}
def test_partial_drawing_rows_no_specification_fill_or_identity_repair():
    a=row(1,['1','SPEC','ITEM','EA','4','']);b=row(2,['','SPEC','ITEM','EA','7','']);c=row(3,['1','SPEC','ITEM','EA','8','']);d=row(4,['3','SPEC','OTHER','CY','12','']);d['cells'][4]=cell(4,'12','72');rec={'table':{'status':'TABLE_OCR_REVIEW_ONLY','ocr':{'rows':[a,b,c,d]}}}
    ids,held=candidate_rows(rec);assert set(ids)=={'1','3'} and len(ids['1'])==2 and len(held)==1;assert ids['3'][0]['cells'][4]['literal'] is None;assert ids['3'][0]['cells'][4]['reading_candidates']==['12','72'];assert ids['1'][0]['cells'][-1]['literal']=='';assert held[0]['cells'][0]['literal']=='';assert qty('1,300')==1300 and qty('12m') is None and qty('-1') is None

def test_partial_scope_requires_exact_distinct_documents_and_explicit_column_roles():
    s={'kind':KIND,'table':{'file_version_id':'d','page':4,'region_user_points':[1,2,3,4],'language':'eng'},'column_roles':['item','specification','description','unit','quantity','as_built'],'proposal':{'file_version_id':'p','pages':[7,8]},'method_page':{'file_version_id':'p','page':71},'project_identity_literal':'Actual project identity'};_validate_selection(s)
    s['column_roles'][3]='quantity'
    with pytest.raises(ValueError):_validate_selection(s)
