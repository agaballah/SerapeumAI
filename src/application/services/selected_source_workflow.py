"""Exact engineer-selected sources and approved existing review skills.

Files selected in chat constrain the task; they do not establish authority.
No outside file, invented location, model-supplied quantity or broad fallback.
"""
from pathlib import Path
import re,json
from src.application.services.project_intake import authorized_source,SOURCE_EXTENSIONS
from src.infra.persistence.original_archive import current_mounted_source_matches
from src.application.services.file_inspector_presentation import verified_inspector_archive,resolve_inspector_version
from src.application.services.task_interpretation import _sources,_clarify,_mapped,SCENARIO_SYSTEM,POLITE
MODE='ENGINEER_SELECTED_CURRENT_PROJECT_FILES_V1'
NATIVE_REINSPECTION='SELECTED_NATIVE_REINSPECTION';RELATED='SELECTED_RELATED_EVIDENCE';SHEET='SELECTED_DRAWING_SHEET';RECOVERED_SHEET='SELECTED_SOURCE_RECOVERY'
COMPONENT_TYPE="SELECTED_COBIE_COMPONENT_TYPE"
DISTRIBUTION="SELECTED_IFC_DISTRIBUTION_REGISTER"
MATERIAL_ASSIGNMENT="SELECTED_IFC_MATERIAL_ASSIGNMENT_REGISTER"
XER_INVENTORY="SELECTED_XER_AUTHORED_SOURCE_INVENTORY"
XER_INVENTORY_RULE=re.compile(r"(?:prepare|create|review|show)\s+(?:the\s+|a\s+)?(?:complete\s+|whole\s+)?(?:native\s+)?XER source (?:inventory|register)(?:\s+from\s+(?:the\s+)?(?:selected|attached)\s+(?:file|programme|schedule))?[.?!]?$",re.I)
MATERIAL_RULE=re.compile(r"(?:prepare|create|review)\s+(?:an?\s+|the\s+)?(?:complete\s+|whole\s+)?(?:authored\s+)?(?:IFC\s+)?material assignment register(?:\s+from\s+(?:the\s+)?(?:attached|selected)\s+(?:IFC model|model|file))?[.?!]?$",re.I)
SPACE_TAKEOFF="SELECTED_IFC_SPACE_PROFILE_TAKEOFF"
SPACE_RULE=re.compile(r"(?:prepare|create|review)\s+(?:an?\s+)?(?:complete|whole)\s+(?:IFC\s+)?space\s+(?:profile\s+)?area\s+takeoff\s+(?:from|in)\s+(?:the\s+)?(?:selected|attached)\s+files[.?!]?$",re.I)
DISTRIBUTION_RULE=re.compile(r"(?:prepare|create|review)\s+(?:an?\s+)?(?:HVAC|distribution)\s+(?:equipment and relationship register|equipment schedule)(?:\s+from\s+(?:the\s+)?(?:attached|selected)\s+(?:IFC model|model|file))?[.?!]?$",re.I)
SHX_SOURCE="SELECTED_PRIMARY_SHX_SOURCE"
PICTURE_CUSTODY_REVIEW="SELECTED_OFFICE_PICTURE_CUSTODY"
PICTURE_CUSTODY_RULE=re.compile(r"(?:review|show|list)\s+(?:the\s+)?(?:original\s+)?embedded picture custody[.?!]?$",re.I)
WORKBOOK_DEFINITION_REVIEW="SELECTED_WORKBOOK_DEFINITION_SOURCE"
WORKBOOK_DEFINITION_RULE=re.compile(r"(?:review|show|list)\s+(?:the\s+)?workbook definition source[.?!]?$",re.I)
WORKBOOK_FORMULA_RULE=re.compile(r'(?:review|show)\s+(?:the\s+)?workbook formula source on sheet "([^"\r\n]{1,128})" cell ([A-Z]{1,3}[1-9][0-9]{0,6})[.?!]?$',re.I)
RENDER_COMMAND_REVIEW="SELECTED_PDF_RENDER_COMMAND_REVIEW"
RENDER_COMMAND_RULE=re.compile(r"(?:review|show|recheck)\s+(?:the\s+)?native text render(?:ing)? (?:commands|modes)\s+on\s+(?:physical\s+)?page\s+(\d{1,4})[.?!]?$",re.I)
EMBEDDED_RASTER_REVIEW="SELECTED_EMBEDDED_RASTER_PRIMARY_OCR"
EMBEDDED_RASTER_RULE=re.compile(r"(?:review|recheck)\s+(?:the\s+)?embedded\s+(?:image|picture)\s+(P[0-9a-f]{20})\s+with\s+(?:primary\s+)?OCR[.?!]?$",re.I)
RASTER_REVIEW="SELECTED_INDEPENDENT_RASTER_REVIEW"
RASTER_REVIEW_RULE=re.compile(r"(?:review|recheck)\s+(?:the\s+)?(?:attached|selected)\s+(?:image|drawing)\s+(?:frame|page)\s+(\d{1,4})\s+with\s+independent\s+OCR[.?!]?$",re.I)
SHX_RULE=re.compile(r'(?:read|show|list|review)\s+(?:the\s+)?(?:authored\s+)?(?:AutoCAD\s+)?SHX\s+(?:text|labels|annotations)(?:\s+on\s+(?:physical\s+)?page\s+(\d{1,4}))?(?:\s+(?:in|from|of)\s+(?:the\s+)?(?:selected|attached)\s+(?:file|drawing|pdf))?[.?!]?$',re.I)
COMPONENT_TYPE_RULE=re.compile(r"(?:compare|review|check)\s+(?:the\s+)?COBie components of class (Ifc[A-Z][A-Za-z0-9]{1,79})(?:\s+in\s+(?:the\s+)?(?:selected|attached)\s+files)?[.?!]?$",re.I)
RELATED_RULE=re.compile(r'(?:compare|review|prepare|create|draft)\s+(?:a\s+)?related (?:evidence|source statements)(?:\s+(?:draft|report|review))?\s+(?:for|about|on)\s+(.+?)(?:\s+in\s+(?:the\s+)?(?:attached|selected)\s+files)?[.?!]?$',re.I)
PROGRAMME_RULE=re.compile(r'(?:check|review|inspect|prepare|create|produce)\s+(?:a\s+|the\s+)?(?:current\s+|recorded\s+|selected\s+|attached\s+)?(?:programme|schedule)(?:\s+logic)?(?:\s+review)?(?:\s+for\s+(?:recorded\s+)?(?:issues|problems|missing dependencies|logic issues))?(?:\s+(?:in|from)\s+(?:the\s+)?(?:selected|attached)\s+file)?(?:\s+and\s+(?:prepare|create|produce)\s+(?:a\s+)?(?:review\s+)?report)?[.?!]?$',re.I)
NATIVE_REINSPECTION_RULE=re.compile(r'(?:recheck|verify|review|show|read)\s+(?:the\s+)?(?:exact\s+)?(?:original|native)\s+(?:source\s+)?(?:text|statement|clause)\s+(?:for|about|on)\s+(.+?)(?:\s+in\s+(?:the\s+)?(?:attached|selected)\s+file)?[.?!]?$',re.I)
DGN_MARKER_RULE=re.compile(r'(?:recover|recheck|review|verify)\s+(?:the\s+)?(?:native\s+)?dimension source (?:text|markers)(?:\s+(?:in|from)\s+(?:the\s+)?(?:attached|selected)\s+file)?[.?!]?$',re.I)
RAW_TEXT_RULE=re.compile(r'(?:recover|recheck|verify|review)\s+(?:the\s+)?(?:missing\s+)?(?:literal\s+)?source text\s+(?:on|for|from)\s+(?:physical\s+)?page\s+(\d{1,4})(?:\s+of\s+(?:the\s+)?(?:attached|selected)\s+(?:file|drawing|pdf))?[.?!]?$',re.I)
SHEET_RULE=re.compile(r'(?:show|list|review|check)\s+(?:the\s+)?(?:drawing\s+)?sheet\s+(?:captions|labels|navigation)(?:\s+on|\s+for|\s+from)?\s+(?:physical\s+)?page\s+(\d{1,4})(?:\s+of\s+(?:the\s+)?(?:attached|selected)\s+(?:file|drawing|pdf))?[.?!]?$',re.I)
ISSUES_RULE=re.compile(r'(?:prepare|produce|create|review|check)\s+(?:a\s+)?BOQ\s+issue\s+review\s+for\s+items?\s+(\d+(?:(?:\s*,\s*|\s+and\s+)\d+)*)(?:\s+(?:in|from)\s+(?:the\s+)?(?:selected|attached)\s+files)?[.]?$',re.I)
FORBIDDEN=re.compile(r'\b(?:approve|certify|certification|send|delete|edit|overwrite|price|payment|payable|critical path|reschedule|delay|net volume|net deduction|do not|don.t|never|instead of|then|and also)\b',re.I)
def resolve(db,pid,root,paths):
    if not isinstance(paths,(list,tuple)) or not 1<=len(paths)<=12 or not root or not db or db.project_id!=pid:raise ValueError('Choose 1–12 files inside the active project.')
    root=Path(root).resolve(strict=True);rows=_sources(db,pid,{x[1:] for x in SOURCE_EXTENSIONS});out=[];seen=set()
    for p in paths:
        if not isinstance(p,(str,Path)) or not Path(p).is_absolute():raise ValueError('Select a file through the active project file picker.')
        exact=authorized_source(root,p);matches=[x for x in rows if Path(x['source_path'])==exact]
        if len(matches)!=1:raise ValueError('Selected file is not indexed as a unique current project source; complete intake first.')
        x=matches[0];vid=x['file_version_id']
        if vid in seen:raise ValueError('Select distinct original project files.')
        if sum(r['name'].casefold()==x['name'].casefold() for r in rows)!=1:raise ValueError('Several project files have this name. Current bounded skills require a unique exact source name.')
        r=resolve_inspector_version(db,file_version_id=vid)
        if r['registry_project_id']!=pid or not db.execute('SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?',(pid,x['source_path'],x['sha256'])).fetchone() or not current_mounted_source_matches(db.root_dir,x['source_path'],x['sha256']):raise ValueError('Selected source changed or is not current; refresh intake.')
        run=db.execute('SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1',(vid,)).fetchone()
        if not run or run[0] not in ('SUCCESS','PARTIAL'):raise ValueError('Selected source has no completed native extraction to review.')
        verified_inspector_archive(db,r)
        # A selected source cannot bypass a pending or failed current fact
        # stage; an explicitly terminal review hold still permits an approved
        # exact raw-source review for its bounded scope.
        from src.application.services.project_readiness import read_intake_readiness
        stage=read_intake_readiness(db,pid,{str(exact):x['sha256']},enumerated=True).sources[0]
        if stage.fact_stage_status in {"PENDING","RUNNING","DEFERRED","FAILED","CANCELLED","MISSING_OR_STALE","SOURCE_DISPOSITION_HOLD","SOURCE_RECOVERY_PENDING"}:raise ValueError("Current selected source fact stage is pending or needs review; refresh intake.")
        seen.add(vid)
        out.append({k:x[k] for k in ('name','file_version_id','source_path','sha256','file_ext')}|{'intake_status':run[0]})
    return out

def _selection(receipt,rows):
    receipt['engineer_selected_sources']={'basis':MODE,'files':rows};return receipt

def _model(llm,q,token,description,rows,extra=None):
    if llm is None or not hasattr(llm,'chat_json'):return False
    schema={'type':'object','properties':{'scenario':{'type':'string','enum':[token,'CLARIFY']},'source':{'type':'string','enum':['S1','NONE']}},'required':['scenario','source'],'additionalProperties':False}
    supplied={'request':q,'scenario_choices':{token:description},'source_choices':{'S1':[{'name':x['name'],'intake_status':x['intake_status']} for x in rows]},'authority':'REVIEW_ONLY'}
    if extra:supplied['verified_eligibility']=extra
    try:a=llm.chat_json(system=SCENARIO_SYSTEM,user=json.dumps(supplied,ensure_ascii=False),schema=schema,enforce_transport_schema=True,task_type='universal',temperature=0,max_tokens=80)
    except Exception:return False
    return a=={'scenario':token,'source':'S1'}

def select(db,g,pid,root,q,paths,llm):
    def hold(reason,rows=None):
        r=_clarify(q,reason,reason);return _selection(r,rows) if rows else r
    try:rows=resolve(db,pid,root,paths)
    except (ValueError,OSError,TypeError,KeyError,RuntimeError) as e:return hold(str(e))
    plain=POLITE.sub('',q).strip()
    if FORBIDDEN.search(plain):return hold('Selected-file skills support bounded source review only. Approval, payment, editing, pricing, CPM/delay and extra actions are not authorized.',rows)
    extensions='|'.join(sorted(re.escape(x[1:]) for x in SOURCE_EXTENSIONS))
    if re.search(r'\.(?:'+extensions+r')\b',plain,re.I):return hold('With selected files, describe the review and topic without adding other file names. The exact selected originals are already bound.',rows)
    m=re.fullmatch(r'(?:review|show|list)\s+(?:the\s+)?(?:(risk|RFI|submittal|authored)\s+)?register(?:\s+(?:in|from)\s+(?:the\s+)?(?:selected|attached)\s+file)?[.?!]?$',plain,re.I)
    if m:
        if len(rows)!=1 or rows[0]["file_ext"].lower() not in (".xlsx",".xlsm"):return hold("Select exactly one current native workbook register.",rows)
        # Exact bound literal-fact read, not a model-selected engineering interpretation.
        kind=(m[1]+" ") if m[1] else ""
        source=rows[0]["source_path"]
        if '"' in source or "\n" in source or "\r" in source:return hold("Workbook source name cannot be safely represented in the exact register request.",rows)
        cmd=f'Review the {kind}register in "{source}".'
        r=_mapped(q,cmd,"AUTHORED_REGISTER_CANDIDATE_LOOKUP",{"file_version_id":rows[0]["file_version_id"]})
        r.update(basis="EXACT_ENGINEER_SELECTED_AUTHORED_REGISTER",scenario_id="SELECTED_AUTHORED_REGISTER")
        return _selection(r,rows)
    if XER_INVENTORY_RULE.fullmatch(plain):
        if len(rows)!=1 or rows[0]['file_ext'].lower()!='.xer':return hold('Select one exact native XER original.',rows)
        from src.application.services.xer_source_inventory import eligibility
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        if not validate_current_context(get_engineering_context(db,pid)):return hold('Current engineering context required.',rows)
        try:_,_,meta=eligibility(db,rows[0]['file_version_id'])
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        if not _model(llm,q,XER_INVENTORY,'Whole current original XER literal fields, tables and source locations; review-only, no cost/rate adoption, CPM or codepage guessing.',rows,{'primary_row_count':meta['raw_xer_row_count']}):return hold('Coordinator did not select approved native XER source inventory.',rows)
        r=_mapped(q,q,'XER_AUTHORED_SOURCE_INVENTORY',{'file_version_id':rows[0]['file_version_id']});r.update(basis='MODEL_SELECTED_APPROVED_XER_SOURCE_INVENTORY',scenario_id=XER_INVENTORY,model_selection={'scenario':XER_INVENTORY,'source':'S1'});return _selection(r,rows)
    m=PROGRAMME_RULE.fullmatch(plain)
    if m:
        if len(rows)!=1 or rows[0]['file_ext'].lower() not in ('.xml','.xer'):return hold('Select one native XML or XER programme. Other formats or multiple versions require explicit review selection.',rows)
        from src.application.services.task_interpretation import select_programme_scenario
        return _selection(select_programme_scenario(db,g,pid,f'Prepare a programme logic review from "{rows[0]["name"]}".',llm,request_text=q),rows)
    m=ISSUES_RULE.fullmatch(plain)
    if m:
        if not 2<=len(rows)<=6 or any(x['file_ext'].lower()!='.pdf' for x in rows):return hold('Select the original bid and all consecutive issuer PDF replacements.',rows)
        from src.application.services.task_interpretation import select_bid_chain_scenario
        names=[f'"{x["name"]}"' for x in rows];cmd='Prepare a BOQ issue review for items '+m[1]+' from '+', '.join(names[:-1])+' and '+names[-1]+'.'
        return _selection(select_bid_chain_scenario(db,pid,cmd,llm,request_text=q),rows)
    if SPACE_RULE.fullmatch(plain):
        if len(rows)!=2 or {x['file_ext'].lower() for x in rows}!={'.ifc','.xlsx'}:return hold("Select the exact current IFC and COBie workbook.",rows)
        from src.application.services.ifc_space_takeoff_review import eligibility
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        if not validate_current_context(get_engineering_context(db,pid)):return hold("Current engineering context required.",rows)
        i=next(x for x in rows if x['file_ext'].lower()=='.ifc');w=next(x for x in rows if x['file_ext'].lower()=='.xlsx')
        try:_,_,_,_,sp,wr=eligibility(db,i['file_version_id'],w['file_version_id'])
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        if not _model(llm,q,SPACE_TAKEOFF,"Whole selected IFC2X3 authored vertical swept space footprint area, and separate exact GUID COBie Space literal review; no net/gross equivalence, billing or approval.",rows,{"primary_space_count":len(sp),"primary_cobie_rows":len(wr)-1}):return hold("Coordinator did not select approved complete space source scope.",rows)
        r=_mapped(q,q,"BOUNDED_IFC_SPACE_PROFILE_TAKEOFF",{"ifc_version":i["file_version_id"],"workbook_version":w["file_version_id"]})
        r.update(basis="MODEL_SELECTED_APPROVED_IFC_SPACE_PROFILE_TAKEOFF",scenario_id=SPACE_TAKEOFF,model_selection={"scenario":SPACE_TAKEOFF,"source":"S1"})
        return _selection(r,rows)
    if MATERIAL_RULE.fullmatch(plain):
        if len(rows)!=1 or rows[0]["file_ext"].lower()!=".ifc":return hold("Select one exact current IFC model.",rows)
        from src.application.services.ifc_material_review import eligibility
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        if not validate_current_context(get_engineering_context(db,pid)):return hold("Current engineering context required.",rows)
        try:_,entry,_,_=eligibility(db,rows[0]["file_version_id"])
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        if not _model(llm,q,MATERIAL_ASSIGNMENT,"Whole current authored IFC material assignments, distinct occurrence/type relations and explicit source absence, exact layer/constituent/unit fields; no effective material, property, quantities or professional approval.",rows,{"primary_product_count":entry["primary_count"]}):return hold("Coordinator did not select approved material source register scope.",rows)
        r=_mapped(q,q,"BOUNDED_IFC_MATERIAL_ASSIGNMENT_REVIEW",{"file_version_id":rows[0]["file_version_id"]})
        r.update(basis="MODEL_SELECTED_APPROVED_IFC_MATERIAL_ASSIGNMENT_REVIEW",scenario_id=MATERIAL_ASSIGNMENT,model_selection={"scenario":MATERIAL_ASSIGNMENT,"source":"S1"})
        return _selection(r,rows)
    if DISTRIBUTION_RULE.fullmatch(plain):
        if len(rows)!=1 or rows[0]["file_ext"].lower()!=".ifc":return hold("Select one exact current IFC model.",rows)
        from src.application.services.ifc_distribution_review import _input
        try:_,entry,_,_=_input(db,rows[0]["file_version_id"])
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        if not _model(llm,q,DISTRIBUTION,"Prepare whole selected authored IFC2X3 distribution equipment and direct relationship review, source labels only, no formal system or operating/design approval.",rows,{"primary_distribution_occurrences":entry["primary_count"]}):return hold("Coordinator did not select approved distribution register scope.",rows)
        r=_mapped(q,q,"BOUNDED_IFC_DISTRIBUTION_REVIEW",{"file_version_id":rows[0]["file_version_id"]})
        r.update(basis="MODEL_SELECTED_APPROVED_IFC_DISTRIBUTION_REVIEW",scenario_id=DISTRIBUTION,model_selection={"scenario":DISTRIBUTION,"source":"S1"})
        return _selection(r,rows)
    component=COMPONENT_TYPE_RULE.fullmatch(plain)
    if component:
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        if len(rows)!=2 or {r["file_ext"].lower() for r in rows}!={".xlsx",".ifc"}:return hold("Select one exact COBie workbook and one current IFC model.",rows)
        if not validate_current_context(get_engineering_context(db,pid)):return hold("Configure current engineering role, discipline and stage first.",rows)
        wb=next(r for r in rows if r["file_ext"].lower()==".xlsx");model=next(r for r in rows if r["file_ext"].lower()==".ifc");cls=component[1]
        if not db.execute("SELECT 1 FROM ifc_elements WHERE file_version_id=? AND entity_type=?",(model["file_version_id"],cls)).fetchone():return hold("Exact selected native IFC class missing; no class or element inference.",rows)
        if not _model(llm,q,COMPONENT_TYPE,"Compare exact same component GUID/direct type references across selected COBie and native IFC; no asset or governing approval.",rows,{"entity_class":cls}):return hold("Coordinator did not select the eligible exact component type review.",rows)
        canonical=f'Review COBie components of class {cls} in "{wb["name"]}" against IFC "{model["name"]}".'
        r=_mapped(q,canonical,"BOUNDED_COBIE_RECONCILIATION",{"entity_class":cls,"file_version_ids":[wb["file_version_id"],model["file_version_id"]]})
        r.update(basis="MODEL_SELECTED_APPROVED_COMPONENT_TYPE_REVIEW",scenario_id=COMPONENT_TYPE,model_selection={"scenario":COMPONENT_TYPE,"source":"S1"})
        return _selection(r,rows)
    m=RELATED_RULE.fullmatch(plain)
    if m:
        from src.application.services.logical_source_review import ROUTES
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        if len(rows)<2 or any(x['file_ext'].lower() not in ('.pdf',*ROUTES,'.dxf') for x in rows):return hold('Select at least two supported native evidence sources. Other selected content is not silently dropped.',rows)
        if not validate_current_context(get_engineering_context(db,pid)):return hold('Configure current engineering role, discipline and stage first.',rows)
        topic=' '.join(m[1].strip('"').split())
        if not 2<=len(topic)<=100:return hold('Choose one exact short evidence topic or phrase.',rows)
        if not _model(llm,q,RELATED,'Review exact selected original statements on the engineer-supplied literal topic, candidate source relationships and draft report; no governing precedence or professional determination.',rows,{'topic':topic}):return hold('The coordinator did not select the eligible source evidence skill. Confirm the review topic.',rows)
        r=_mapped(q,'Create related evidence report for '+topic+'.','U02',{'topic':topic,'file_version_ids':[x['file_version_id'] for x in rows]});r.update(basis='MODEL_SELECTED_APPROVED_ATTACHED_EVIDENCE',scenario_id=RELATED,model_selection={'scenario':RELATED,'source':'S1'});return _selection(r,rows)
    m=NATIVE_REINSPECTION_RULE.fullmatch(plain)
    if m:
        from src.application.services.logical_source_review import ROUTES
        from src.application.services.source_recovery import query_native_reinspection
        if len(rows)!=1 or rows[0]['file_ext'].lower() not in ROUTES:return hold('Select one current native logical source for exact original text reinspection.',rows)
        topic=' '.join(m[1].strip('"').split())
        if not 2<=len(topic)<=100:return hold('Choose one exact short source phrase.',rows)
        try:rr=query_native_reinspection(db,rows[0]['file_version_id'],topic,llm,q)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold('Current native original reinspection held: '+str(e),rows)
        r=_mapped(q,q,'RAW_SOURCE_REINSPECTION',{'file_version_id':rows[0]['file_version_id'],'receipt_id':rr['receipt_id']})
        r.update(basis='APPROVED_NATIVE_LITERAL_REINSPECTION',scenario_id=NATIVE_REINSPECTION,model_selection={'skill':rr['selected_skill'],'source':'S1' if rr['selected_skill'] else 'NONE'})
        return _selection(r,rows)
    if DGN_MARKER_RULE.fullmatch(plain):
        if len(rows)!=1 or rows[0]["file_ext"].lower()!=".dgn":return hold("Select one exact native DGN source.",rows)
        from src.application.services.source_recovery import query_recovery
        try:rr=query_recovery(db,rows[0]["file_version_id"],0,llm,q)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold("Native DGN source review held: "+str(e),rows)
        if not rr.get("receipt_id"):return hold("No qualified native source marker recovery; displayed values and missing content remain unverified.",rows)
        r=_mapped(q,q,"RAW_SOURCE_RECOVERY",{"file_version_id":rows[0]["file_version_id"],"page":0,"raw_text_request":True,"receipt_id":rr["receipt_id"],"new_receipt":rr.get("new_receipt",False)})
        r.update(basis="APPROVED_SOURCE_RECOVERY_DISPOSITION",scenario_id=RECOVERED_SHEET,model_selection={"skill":rr.get("selected_skill"),"source":"S1" if rr.get("selected_skill") else "NONE"})
        return _selection(r,rows)
    if PICTURE_CUSTODY_RULE.fullmatch(plain):
        if len(rows)!=1 or rows[0]["file_ext"].lower() not in (".docx",".pptx",".xlsx",".xlsm"):return hold("Select one current native Office source.",rows)
        from src.application.services.source_recovery import assess,query_recovery,OFFICE_PICTURE_CUSTODY
        vid=rows[0]["file_version_id"]
        try:
            plan,_=assess(db,vid);eligible=any(OFFICE_PICTURE_CUSTODY in e["eligible_skills"] for e in plan["entries"])
            rr=query_recovery(db,vid,1,llm,q) if eligible else None
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        if rr and rr["status"]!="RAW_RECOVERY_REVIEW_ONLY":return hold("Native Office picture recovery held: "+rr["status"],rows)
        r=_mapped(q,q,"RAW_SOURCE_REVIEW",{"file_version_id":vid,"recovery_receipt_id":rr.get("receipt_id") if rr else None,"new_receipt":rr.get("new_receipt",False) if rr else False})
        r.update(basis="APPROVED_OFFICE_PICTURE_CUSTODY",scenario_id=PICTURE_CUSTODY_REVIEW,model_selection={"skill":rr.get("selected_skill") if rr else None,"source":"S1"})
        return _selection(r,rows)
    fm=WORKBOOK_FORMULA_RULE.fullmatch(plain)
    if fm or WORKBOOK_DEFINITION_RULE.fullmatch(plain):
        if len(rows)!=1 or rows[0]["file_ext"].lower() not in (".xlsx",".xlsm"):return hold("Select one exact current original native workbook.",rows)
        vid=rows[0]["file_version_id"];sheet=fm[1] if fm else None;cell=fm[2].upper() if fm else None
        from src.application.services.source_recovery import assess,query_recovery,WORKBOOK_NATIVE_DEFINITIONS
        try:plan,_=assess(db,vid,0)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        if WORKBOOK_NATIVE_DEFINITIONS in plan["entries"][0]["eligible_skills"]:
            # The same approved literal gap recovery used at intake. A
            # completed immutable disposition is reused; no second model
            # selector or duplicate protected reader for a selected view.
            try:rr=query_recovery(db,vid,0,llm,q)
            except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
            r=_mapped(q,q,"RAW_SOURCE_REVIEW",{"file_version_id":vid,"sheet":sheet,"cell":cell,
                "recovery_receipt_id":rr.get("receipt_id"),"recovery_status":rr["status"],"new_receipt":rr.get("new_receipt",False)})
            r.update(basis="APPROVED_WORKBOOK_SOURCE_RECOVERY_DISPOSITION",scenario_id=WORKBOOK_DEFINITION_REVIEW,
                     model_selection={"skill":rr.get("selected_skill"),"source":"S1" if rr.get("selected_skill") else "NONE"})
            return _selection(r,rows)
        if not _model(llm,q,WORKBOOK_DEFINITION_REVIEW,"Review exact authored workbook names, validation declarations or selected original formula descriptor and raw saved cache; no calculation.",rows,{"sheet":sheet,"cell":cell}):return hold("Coordinator did not select approved native workbook definition source review.",rows)
        r=_mapped(q,q,"RAW_SOURCE_REVIEW",{"file_version_id":vid,"sheet":sheet,"cell":cell})
        r.update(basis="MODEL_SELECTED_APPROVED_WORKBOOK_DEFINITION_SOURCE",scenario_id=WORKBOOK_DEFINITION_REVIEW,model_selection={"scenario":WORKBOOK_DEFINITION_REVIEW,"source":"S1"})
        return _selection(r,rows)
    mode=RENDER_COMMAND_RULE.fullmatch(plain)
    if mode:
        if len(rows)!=1 or rows[0]["file_ext"].lower()!=".pdf":return hold("Select one exact current PDF physical page.",rows)
        page=int(mode[1])
        from src.application.services.pdfium_raw_text_review import read_page
        vid=rows[0]["file_version_id"];raw=read_page(db,vid,page)
        if raw.get("status")!="NATIVE_TEXT_CAPTURED":return hold("Exact native character source custody unavailable.",rows)
        if not _model(llm,q,RENDER_COMMAND_REVIEW,"Review exact native character render commands and local text-object identity; hidden or clip-only source is not visibly confirmed.",rows,{"page":page}):return hold("Coordinator did not select the eligible render-command source review.",rows)
        r=_mapped(q,q,"RAW_SOURCE_REVIEW",{"file_version_id":vid,"page":page})
        r.update(basis="MODEL_SELECTED_APPROVED_RENDER_COMMAND_SOURCE_REVIEW",scenario_id=RENDER_COMMAND_REVIEW,model_selection={"scenario":RENDER_COMMAND_REVIEW,"source":"S1"})
        return _selection(r,rows)
    embedded=EMBEDDED_RASTER_RULE.fullmatch(plain)
    if embedded:
        if len(rows)!=1 or rows[0]["file_ext"].lower() not in (".xlsx",".xlsm",".docx",".pptx"):return hold("Select one exact native Office source with its Inspector picture key.",rows)
        from src.application.services.embedded_raster_review import eligibility,review
        key=embedded[1]
        try:e=eligibility(db,rows[0]["file_version_id"],key)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:return hold(str(exc),rows)
        if not _model(llm,q,EMBEDDED_RASTER_REVIEW,"Review the exact selected original embedded raster using primary OCR, unverified literal source words only; no semantic interpretation.",rows,{"picture_key":e["picture_key"],"media_sha256":e["media"]["sha256"],"language":e["language"]}):return hold("Coordinator did not select the eligible embedded raster source review.",rows)
        try:rr=review(db,rows[0]["file_version_id"],key)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:return hold(str(exc),rows)
        receipt=_mapped(q,q,"RAW_SOURCE_REVIEW",{"file_version_id":rows[0]["file_version_id"],"receipt_id":rr["receipt_id"]})
        receipt.update(basis="MODEL_SELECTED_APPROVED_EMBEDDED_RASTER_REVIEW",scenario_id=EMBEDDED_RASTER_REVIEW,model_selection={"scenario":EMBEDDED_RASTER_REVIEW,"source":"S1"})
        return _selection(receipt,rows)
    raster=RASTER_REVIEW_RULE.fullmatch(plain)
    if raster:
        from src.workers.document_review_operations import RASTER_EXTENSIONS
        if len(rows)!=1 or rows[0]["file_ext"].lower() not in RASTER_EXTENSIONS:return hold("Select one exact current raster image source.",rows)
        from src.application.services.source_recovery import query_independent_raster_review
        try:rr=query_independent_raster_review(db,rows[0]["file_version_id"],int(raster[1]))
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        receipt=_mapped(q,q,"RAW_SOURCE_REVIEW",{"file_version_id":rows[0]["file_version_id"],"receipt_id":rr["receipt_id"]})
        receipt.update(basis="EXPLICIT_ENGINEER_OPTIONAL_SOURCE_REVIEW",scenario_id=RASTER_REVIEW)
        return _selection(receipt,rows)
    shx=SHX_RULE.fullmatch(plain)
    if shx:
        if len(rows)!=1 or rows[0]["file_ext"].lower()!=".pdf":return hold("Select one current PDF drawing.",rows)
        from src.application.services.pdf_shx_source_lookup import read_current
        from src.engine.extractors.pdfium_vector_evidence import digest
        page=int(shx[1]) if shx[1] else None
        try:r=read_current(db,rows[0]["file_version_id"],page)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold(str(e),rows)
        receipt=_mapped(q,q,"RAW_PRIMARY_SOURCE_LOOKUP",{"file_version_id":rows[0]["file_version_id"],"page":page,"primary_lookup_sha256":digest(r)})
        receipt.update(basis="EXPLICIT_STORED_SOURCE_LOOKUP",scenario_id=SHX_SOURCE)
        return _selection(receipt,rows)
    raw_request=RAW_TEXT_RULE.fullmatch(plain)
    m=SHEET_RULE.fullmatch(plain) or raw_request
    if m:
        if len(rows)!=1 or rows[0]['file_ext'].casefold()!='.pdf' or not 1<=int(m[1])<=10000:return hold('Select one exact PDF drawing and physical page.',rows)
        from src.application.services.drawing_sheet_review import review_sheet
        from src.application.services.source_recovery import query_recovery
        try:
            recovery=query_recovery(db,rows[0]['file_version_id'],int(m[1]),llm,q)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold('Current source recovery held: '+str(e),rows)
        # A source-text request, or known literal gap in a navigation
        # request, uses the exact same protected source recovery contract.
        # No missing/absence inference from zero native caption hits.
        if recovery.get("receipt_id"):
            r=_mapped(q,q,'RAW_SOURCE_RECOVERY',{'file_version_id':rows[0]['file_version_id'],'page':int(m[1]),'raw_text_request':bool(raw_request),'receipt_id':recovery["receipt_id"],'new_receipt':recovery.get("new_receipt",False)})
            r.update(basis='APPROVED_SOURCE_RECOVERY_DISPOSITION',scenario_id=RECOVERED_SHEET,model_selection={'skill':recovery.get("selected_skill"),'source':'S1' if recovery.get("selected_skill") else 'NONE'})
            return _selection(r,rows)
        if raw_request:
            return hold('No explicit recoverable literal-text gap on this exact current page. This does not prove complete content or absent clauses. Use native source review.',rows)
        try:sheet=review_sheet(db,rows[0]['file_version_id'],int(m[1]))
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:return hold('Exact native sheet captions unavailable. Open File Inspector and Read visible text on the original selected page; do not infer captions. '+str(e),rows)
        if not sheet["candidate_labels"]:return hold("No exact native caption/scale candidates on this physical page. Open File Inspector and use Read visible text or select the original view region; no model or quantity invoked.",rows)
        if not _model(llm,q,SHEET,'Show exact native caption and scale label candidates on the engineer-selected physical page, navigation only. No inferred view boundaries, scale or quantity.',rows,{'page':int(m[1]),'native_candidate_count':len(sheet['candidate_labels'])}):return hold('Coordinator did not select source navigation.',rows)
        r=_mapped(q,q,'SOURCE_NAVIGATION',{'file_version_id':rows[0]['file_version_id'],'page':int(m[1])});r.update(basis='MODEL_SELECTED_APPROVED_ATTACHED_SHEET',scenario_id=SHEET,model_selection={'scenario':SHEET,'source':'S1'});return _selection(r,rows)
    if re.search(r'\b(?:drawing|schedule|takeoff|quantity|reconcil|measure|door|dimension)',plain,re.I):return hold('These selected files alone do not establish drawing geometry, an item mapping or contractual scope. Use File Inspector to select the exact physical page, view/table or written dimensions; for a multi-document tender review select exact original/revised table regions, proposal pages and issuer notes. I will not invent the missing selection.',rows)
    return hold('Choose one bounded selected-file review: programme logic, BOQ issue review with item numbers, related evidence report with an exact topic, exact original source text about a literal phrase, or drawing sheet captions on a physical PDF page. Unselected files are not used.',rows)

def validate_saved_selection(db,project,receipt,work):
    selected=(receipt or {}).get('engineer_selected_sources')
    if not selected:return
    if set(selected)!={'basis','files'} or selected['basis']!=MODE:raise ValueError('Saved engineer selection changed.')
    rows=resolve(db,project,Path(db.root_dir).parent,[x['source_path'] for x in selected['files']])
    if rows!=selected['files']:raise ValueError('Current selected original/version changed.')
    vids={x['file_version_id'] for x in rows}
    if not {v['file_version_id'] for v in work['inputs'] if v.get('file_version_id')}<=vids:raise ValueError('Saved work contains source outside exact engineer selection.')
    if receipt.get('basis')=='MODEL_SELECTED_APPROVED_ATTACHED_EVIDENCE':
        if receipt.get('scenario_id')!=RELATED or receipt.get('model_selection')!={'scenario':RELATED,'source':'S1'} or set(receipt.get('selection',{}).get('file_version_ids',[]))!=vids:raise ValueError('Saved evidence selection approval changed.')

    if receipt.get("basis")=="MODEL_SELECTED_APPROVED_IFC_SPACE_PROFILE_TAKEOFF":
        expected={x["file_ext"].lower():x["file_version_id"] for x in rows}
        if receipt.get("scenario_id")!=SPACE_TAKEOFF or receipt.get("model_selection")!={"scenario":SPACE_TAKEOFF,"source":"S1"} or set(expected)!={".ifc",".xlsx"} or receipt.get("selection")!={"ifc_version":expected[".ifc"],"workbook_version":expected[".xlsx"]}:raise ValueError("Saved whole space source selection approval changed.")

    if receipt.get('basis')=='MODEL_SELECTED_APPROVED_XER_SOURCE_INVENTORY':
        if len(rows)!=1 or rows[0]['file_ext'].lower()!='.xer' or receipt.get('scenario_id')!=XER_INVENTORY or receipt.get('model_selection')!={'scenario':XER_INVENTORY,'source':'S1'} or receipt.get('selection')!={'file_version_id':rows[0]['file_version_id']}:raise ValueError('Saved native XER inventory selection changed.')

    if receipt.get("basis")=="MODEL_SELECTED_APPROVED_IFC_MATERIAL_ASSIGNMENT_REVIEW":
        if len(rows)!=1 or rows[0]["file_ext"].lower()!=".ifc" or receipt.get("scenario_id")!=MATERIAL_ASSIGNMENT or receipt.get("model_selection")!={"scenario":MATERIAL_ASSIGNMENT,"source":"S1"} or receipt.get("selection")!={"file_version_id":rows[0]["file_version_id"]}:raise ValueError("Saved material source selection approval changed.")
