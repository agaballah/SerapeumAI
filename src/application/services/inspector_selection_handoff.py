"""One-use Inspector selection envelope for ordinary engineer chat.
Exact source input, not authority. Existing native receipts and approved
skills supply locations and values, never model-generated geometry.
"""
from pathlib import Path
import hashlib,json,re
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.application.services.selected_source_workflow import resolve
from src.application.services.drawing_view_review import KIND as VIEW_KIND
from src.application.services.drawing_schedule_review import KIND as SCHEDULE_KIND
from src.application.services.drawing_quantity_inputs import WRITTEN_STATUSES
from src.application.services.task_interpretation import _clarify,POLITE
MODE='INSPECTOR_CURRENT_SOURCE_SELECTION_V1'
def _identify(inputs):
    if not isinstance(inputs,dict):raise ValueError('Select exact displayed drawing evidence.')
    if inputs.get('kind')==VIEW_KIND and set(inputs)=={'kind','view','displayed_register_sha256'}:
        s=inputs['view'];token='CHAIN';vid=s['file_version_id'];page=s['page']
    elif inputs.get('kind')==SCHEDULE_KIND and set(inputs)=={'kind','selection','displayed_register_sha256'}:
        s=inputs['selection'];token='SCHEDULE';vid=s['file_version_id'];page=s['page']
    elif set(inputs)=={'length','width'} and all(isinstance(x,dict) and x.get('status') in WRITTEN_STATUSES for x in inputs.values()):
        a,b=inputs['length'],inputs['width'];token='RECTANGLE';vid=a['file_version_id'];page=a['page_no']
        if (vid,page)!=(b['file_version_id'],b['page_no']):raise ValueError('Select two written sides from the same current drawing page.')
    else:raise ValueError('Select a complete view, schedule/plan, or two exact written sides. Other measurement and multi-page workgroup selections require their own procedure.')
    if type(page) is not int or page<1:raise ValueError('Select exact physical page.')
    if token!='RECTANGLE' and not re.fullmatch('[a-f0-9]{64}',inputs['displayed_register_sha256']):raise ValueError('Displayed native review receipt missing.')
    return token,vid,page

def capture(db,pid,root,inputs):
    token,vid,page=_identify(inputs);row=db.execute('SELECT source_path FROM file_versions WHERE file_version_id=?',(vid,)).fetchone()
    if row is None:raise ValueError('Selected original is unavailable.')
    source=resolve(db,pid,root,[row[0]])[0]
    if source['file_version_id']!=vid or source['file_ext'].casefold()!='.pdf':raise ValueError('Selected exact current PDF archive changed.')
    copied=json.loads(canonical(inputs))
    return {'basis':MODE,'project_id':pid,'source':source,'page':page,'scenario_id':token,'drawing_inputs':copied,'selection_sha256':hashlib.sha256(canonical(copied).encode()).hexdigest()}

def verify(db,pid,root,envelope,*,recapture=False):
    if not isinstance(envelope,dict) or envelope.get('basis')!=MODE or envelope.get('project_id')!=pid:raise ValueError('Inspector selection belongs to a different or closed project.')
    inputs=envelope['drawing_inputs'];fresh=capture(db,pid,root,inputs)
    if canonical(fresh)!=canonical(envelope):raise ValueError('Inspector selection or original version changed. Reopen Inspector and select again.')
    if recapture:
        token=envelope['scenario_id']
        if token=='CHAIN':
            from src.application.services.drawing_view_review import snapshot
            snapshot(db,inputs['view'],inputs['displayed_register_sha256'])
        elif token=='SCHEDULE':
            from src.application.services.drawing_schedule_review import snapshot
            snapshot(db,inputs['selection'],inputs['displayed_register_sha256'])
        else:
            from src.application.services.drawing_quantity_inputs import bind_receipt
            for k,v in inputs.items():bind_receipt(db,pid,k,v)
    return fresh

_PATTERNS={
 'CHAIN':re.compile(r'(?:check|compare|review|verify|inspect|prepare|produce)\s+(?:the\s+)?(?:selected\s+)?(?:view\s+|drawing\s+)?(?:written\s+)?(?:dimension\s+chains?|dimensions|overall and segment dimensions)(?:\s+(?:in|on|for)\s+(?:the\s+)?(?:selected\s+)?(?:view|drawing|inconsistencies|differences|arithmetic))?(?:\s+and\s+(?:prepare|create|give me)\s+(?:a\s+)?(?:review\s+)?report)?[.?!]?$',re.I),
 'SCHEDULE':re.compile(r'(?:check|compare|review|reconcile|verify|prepare|produce)\s+(?:the\s+)?(?:selected\s+)?(?:drawing\s+)?schedule(?:\s+rows)?\s+(?:with|against|and)\s+(?:the\s+)?(?:selected\s+)?(?:plan\s+)?tags(?:\s+and\s+(?:prepare|create|give me)\s+(?:a\s+)?(?:review\s+)?report)?[.?!]?$',re.I),
 'RECTANGLE':re.compile(r'(?:calculate|compute|prepare|review|what is)\s+(?:the\s+)?(?:gross\s+)?(?:rectangular envelope|rectangle area|rectangular area)(?:\s+(?:from|using|of)\s+(?:the\s+)?(?:selected\s+)?(?:written\s+)?(?:sides|dimensions|drawing dimensions))?(?:\s+and\s+(?:prepare|create|give me)\s+(?:a\s+)?(?:review\s+)?report)?[.?!]?$',re.I)}

def select(db,pid,root,q,llm,envelope):
    def hold(reason):return _clarify(q,reason,reason)
    try:
        e=verify(db,pid,root,envelope,recapture=False)
        if not _PATTERNS[e['scenario_id']].fullmatch(POLITE.sub('',q).strip()):return hold('The selected Inspector evidence does not establish the requested outcome. Ask for its written chain check, schedule/tag reconciliation or gross rectangle only, or select the applicable source and method. No source inference or additional action.')
        verify(db,pid,root,e,recapture=True)
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,ArithmeticError) as exc:return hold(str(exc))
    from src.application.services.task_interpretation import select_drawing_scenario
    r=select_drawing_scenario(db,pid,q,llm,e['drawing_inputs'],inspector_bound=True)
    if r and r['status']=='RESOLVED':r['inspector_selection']=e
    return r or hold('Approved selected drawing method not available.')

def validate_saved(db,pid,receipt,work):
    e=(receipt or {}).get('inspector_selection')
    if not e:return
    verify(db,pid,Path(db.root_dir).parent,e)
    if receipt.get('basis')!='MODEL_SELECTED_APPROVED_DRAWING_SCENARIO' or receipt.get('scenario_id')!=e['scenario_id']:raise ValueError('Saved Inspector use-case selection changed.')
    s=receipt.get('selection',{})
    if s.get('file_version_id')!=e['source']['file_version_id'] or s.get('page')!=e['page']:raise ValueError('Saved Inspector source/page changed.')
    if any(i.get('file_version_id')!=s['file_version_id'] for i in work['inputs']):raise ValueError('Saved work contains source outside selected Inspector original.')
    x=e['drawing_inputs'];token=e['scenario_id']
    if token=='CHAIN' and canonical(work.get('view_chain_selection'))!=canonical(x):raise ValueError('Saved view selection changed.')
    if token=='SCHEDULE' and canonical(work.get('schedule_selection'))!=canonical(x):raise ValueError('Saved schedule selection changed.')
    if token=='RECTANGLE':
        actual={i['field']:i['receipt'] for i in work['inputs'] if i.get('input_kind')=='DRAWING_MEASUREMENT'}
        if canonical(actual)!=canonical(x):raise ValueError('Saved written side selection changed.')
