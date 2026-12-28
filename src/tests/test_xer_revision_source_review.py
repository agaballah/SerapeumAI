"""Exact literal revision field scope (fixture controls, not public case acceptance)."""
from src.application.services.xer_revision_source_review import register

def native(v,relation=None):
    m={'control_project_line':11,'control_project':{'proj_id':'P'},'control_options_line':13,'control_options':v,
       'task_lines':{'T':15},'task_raw_fields':{'T':{'task_id':'T','total_float_hr_cnt':''}},
       'control_calendar_lines':{'C':17},'control_calendar_fields':{'C':{'clndr_id':'C'}},
       'relation_lines':[19] if relation is not None else [],'control_relation_fields':[relation] if relation is not None else []}
    return ('P',{},[],{},'XER',None,'G',m)

def test_blank_absent_distinct_and_no_inferred_effect():
    r=register(native({'proj_id':'P','field':''}),native({'proj_id':'P'}))
    assert r['changed_field_count']==1
    x=r['changed_fields'][0];assert x['before']=={'state':'PRESENT_EMPTY','literal':''} and x['after']=={'state':'ABSENT','literal':None}
    assert x['table']=='SCHEDOPTIONS' and x['prior_line']==x['current_line']==13
    assert 'No calculated float' in r['effect']

def test_relation_without_unique_source_occurrence_key_held():
    r=register(native({'proj_id':'P'},{'pred_task_id':'A','task_id':'B'}),native({'proj_id':'P'},{'pred_task_id':'A','task_id':'C'}))
    assert r['scope_tables']['TASKPRED']['pairing']=='HELD_NO_UNIQUE_RELATION_OCCURRENCE_ID'
    assert {x['state'] for x in r['rows'] if x['table']=='TASKPRED'}=={'HOLD_UNPAIRED_PRIOR','HOLD_UNPAIRED_CURRENT'}
