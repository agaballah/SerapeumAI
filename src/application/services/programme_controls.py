"""Exact source-only programme controls review from the existing verified native records.

No scheduling calculation, date inference, contractual authority or calendar
inheritance is implied. Source ordinals and literals are retained.
"""
import hashlib,re
import xml.etree.ElementTree as ET
from collections import Counter

MS_PROJECT=("StatusDate","CurrentDate","StartDate","FinishDate","CalendarUID","MinutesPerDay","MinutesPerWeek","DaysPerMonth","ScheduleFromStart")
XER_PROJECT=("proj_id","clndr_id","last_recalc_date","sum_data_date","next_data_date","plan_start_date","plan_end_date","scd_end_date","last_tasksum_date","critical_drtn_hr_cnt","def_rollup_dates_flag")
MS_TASK=("ConstraintType","ConstraintDate","Deadline","Summary","Milestone","Type","PercentComplete","ActualStart","ActualFinish","RemainingDuration","CalendarUID","IgnoreResourceCalendar")
XER_TASK=("task_type","status_code","cstr_type","cstr_date","cstr_type2","cstr_date2","expect_end_date","suspend_date","resume_date","act_start_date","act_end_date","remain_drtn_hr_cnt","clndr_id","driving_path_flag")
XER_OPTIONS=("sched_calendar_on_relationship_lag","sched_lag_early_start_flag","sched_float_type","sched_open_critical_flag","sched_use_expect_end_flag","level_keep_sched_date_flag","sched_retained_logic","sched_progress_override")
NS="{http://schemas.microsoft.com/project}"
MS_CONSTRAINTS={"0":"AS_SOON_AS_POSSIBLE","1":"AS_LATE_AS_POSSIBLE","2":"MUST_START_ON","3":"MUST_FINISH_ON","4":"START_NO_EARLIER_THAN","5":"START_NO_LATER_THAN","6":"FINISH_NO_EARLIER_THAN","7":"FINISH_NO_LATER_THAN"}
SCHEMA_REFERENCE="https://learn.microsoft.com/en-us/office-project/xml-data-interchange/constrainttype-element?view=project-client-2016"


def _scalar(node):return {c.tag.split('}')[-1]:(c.text or "") for c in node if not len(c)}
def _fields(data,names):return {k:data.get(k) for k in names}


def _calendar_tree(raw):
    # Native P6 CalendarData is a bounded parenthesized author record. Only
    # exact recognised hierarchy is qualified; unrecognised content is held.
    if not isinstance(raw,str) or len(raw)>1024*1024:raise ValueError("Calendar source exceeds bounded text budget")
    s=raw.replace('\x7f',' ');i=0;count=0
    def ws():
        nonlocal i
        while i<len(s) and s[i].isspace():i+=1
    def node(depth=0):
        nonlocal i,count
        ws();count+=1
        if depth>8 or count>20000:raise ValueError("Calendar structure exceeds bounded scope")
        m=re.match(r'\(0\|\|([^()]*)\(([^()]*)\)\(',s[i:])
        if not m:raise ValueError("Unrecognized authored calendar structure")
        label,payload=m.groups();i+=m.end();children=[];ws()
        while i<len(s) and s[i]=='(':
            children.append(node(depth+1));ws()
        if s[i:i+2]!=')(': # expected two closing parentheses, never skip content
            if s[i:i+2]!='))':raise ValueError("Unrecognized calendar source closing boundary")
        if s[i:i+2]!='))':raise ValueError("Unexpected calendar structure")
        i+=2;return (label,payload,children)
    result=node();ws()
    if i!=len(s):raise ValueError("Unconsumed calendar source")
    if result[:2]!=("CalendarData",""):raise ValueError("Unknown authored calendar root")
    return result


def _xer_calendar(raw):
    tree=_calendar_tree(raw);groups={}
    for k,p,c in tree[2]:
        if k in groups or k not in ("DaysOfWeek","Exceptions","VIEW"):raise ValueError("Unqualified calendar branch")
        groups[k]=(p,c)
    if not all(k in groups and not groups[k][0] for k in ("DaysOfWeek","Exceptions")):raise ValueError("Calendar day/exception branch unavailable")
    output=[]
    for group in ("DaysOfWeek","Exceptions"):
        seen=set()
        for label,payload,children in groups[group][1]:
            if not label.isdigit() or label in seen:raise ValueError("Nonunique calendar ordinal")
            seen.add(label);times=[]
            if group=="DaysOfWeek" and (payload or label not in set('1234567')):raise ValueError("Unqualified base day code")
            if group=="Exceptions" and not re.fullmatch(r'd\|[0-9]+',payload):raise ValueError("Unqualified native date code")
            for idx,(key,val,child) in enumerate(children):
                m=re.fullmatch(r's\|(\d\d:\d\d)\|f\|(\d\d:\d\d)',val)
                if child or key!=str(idx) or not m:raise ValueError("Unqualified authored work interval")
                times.append(list(m.groups()))
            output.append((group,label,payload,times))
        if group=="DaysOfWeek" and seen!=set('1234567'):raise ValueError("Authored base week coverage incomplete")
    return output


def controls(source):
    kind=source[4];project=[];options=[];tasks=[];links=[];calendars=[];days=[];intervals=[];holds=[]
    def day(cid,loc,scope,code,date_code,start,end,working,times):
        days.append(dict(calendar_id=cid,location=loc,scope=scope,day_code=code,raw_date_code=date_code,from_date=start,to_date=end,day_working=working,interval_count=len(times)))
        for i,(a,b) in enumerate(times,1):intervals.append(dict(calendar_id=cid,location=f"{loc} / interval {i}",scope=scope,start=a,finish=b))
    if kind=="MSPDI_SOURCE":
        head=source[5]["project_fields"]
        project=[dict(location=f"MSPDI Project/{key}",field=key,value=head.get(key)) for key in MS_PROJECT]
        for uid,t in source[1].items():
            raw=t["raw_fields"];code=raw.get("ConstraintType");dt=raw.get("ConstraintDate")
            state="CONSTRAINT_DATE_RECORDED" if code in MS_CONSTRAINTS and code not in ('0','1') and dt else "NO_DATE_REQUIRED_BY_SCHEMA" if code in ('0','1') else "CONSTRAINT_UNRESOLVED"
            tasks.append(dict(uid=uid,location=f"MSPDI Task UID {uid}",**_fields(raw,MS_TASK),constraint_schema_label=MS_CONSTRAINTS.get(code),constraint_disposition=state,calendar_status="RECORDED_REFERENCE_ONLY" if raw.get("CalendarUID") in source[3] else "UNRESOLVED_OR_NOT_RECORDED"))
        ordinals=Counter()
        for t in source[2]:
            ordinals[t["successor_uid"]]+=1
            links.append(dict(location=f"MSPDI Task UID {t['successor_uid']} / PredecessorLink occurrence {ordinals[t['successor_uid']]}",successor_uid=t['successor_uid'],predecessor_uid=t['predecessor_uid'],lag_raw=t['raw_fields'].get('LinkLag'),lag_format=t['raw_fields'].get('LagFormat'),relationship_type=t['raw_fields'].get('Type'),calendar_basis=None))
        if not head.get("StatusDate"):holds.append("MSPDI Project/StatusDate not authored; do not substitute project start or current date.")
        for uid,c in source[3].items():
            raw=c["raw_xml"];tree=ET.fromstring(raw)
            calendars.append(dict(calendar_id=uid,location=f"MSPDI Calendar UID {uid}",name=c['fields'].get('Name'),base_calendar=c['fields'].get('BaseCalendarUID'),calendar_fields=c["fields"],raw_sha256=hashlib.sha256(raw.encode()).hexdigest(),raw_status="NATIVE_XML_RECORDED"))
            for i,d in enumerate(tree.findall(NS+'WeekDays/'+NS+'WeekDay'),1):
                f=_scalar(d);tp=d.find(NS+'TimePeriod');tf=_scalar(tp) if tp is not None else {};tt=[_scalar(x) for x in d.findall(NS+'WorkingTimes/'+NS+'WorkingTime')];loc=f"MSPDI Calendar UID {uid}/WeekDays/WeekDay[{i}]"
                day(uid,loc,"DATED_TIME_PERIOD" if tp is not None else "BASE_WEEKDAY",f.get("DayType"),None,tf.get("FromDate"),tf.get("ToDate"),f.get("DayWorking"),[(v.get('FromTime'),v.get('ToTime')) for v in tt])
            if tree.find(NS+'Exceptions') is not None or tree.find(NS+'WorkWeeks') is not None:holds.append(f"MSPDI Calendar UID {uid}: additional nested exception/workweek records retained in raw source, applicability unqualified.")
        holds.append("MSPDI calendar inheritance, effective task calendar, time-period overlap and status-date logic not established. Constraint schema label is format semantics, not approval or applicability.")
    elif kind=="XER":
        m=source[7];head=m['control_project'];opt=m['control_options']
        project=[dict(location=f"XER PROJECT source line {m['control_project_line']}",field=k,value=head.get(k)) for k in XER_PROJECT]
        options=[dict(location=f"XER SCHEDOPTIONS source line {m['control_options_line']}",field=k,value=opt.get(k)) for k in XER_OPTIONS]
        for uid,t in source[1].items():
            raw=m['task_raw_fields'][uid];tasks.append(dict(uid=uid,location=f"XER TASK source line {m['task_lines'][uid]}",**_fields(raw,XER_TASK),constraint_disposition="RECORDED_TYPE_REVIEW" if raw.get('cstr_type') or raw.get('cstr_type2') else "NO_AUTHORED_CONSTRAINT_TYPE",calendar_status="RECORDED_REFERENCE_ONLY" if raw.get("clndr_id") in source[3] else "UNRESOLVED_OR_NOT_RECORDED"))
        for i,t in enumerate(m["control_relation_fields"]):links.append(dict(location=f"XER TASKPRED source line {m['relation_lines'][i]}",successor_uid=t.get('task_id'),predecessor_uid=t.get('pred_task_id'),lag_raw=t.get('lag_hr_cnt'),lag_format="AUTHORED_HOURS",relationship_type=t.get('pred_type'),calendar_basis=opt.get('sched_calendar_on_relationship_lag')))
        if not head.get('sum_data_date') and not head.get('next_data_date'):holds.append("XER sum_data_date and next_data_date blank/absent; last_recalc_date separately recorded, not silently substituted as contractual status/data date.")
        for uid,c in m["control_calendar_fields"].items():
            raw=c.get('clndr_data');loc=f"XER CALENDAR source line {m['control_calendar_lines'][uid]}"
            try:decoded=_xer_calendar(raw);state="AUTHORED_PATTERN_PARSED"
            except ValueError as exc:decoded=[];state="HELD_PATTERN";holds.append(f"{loc}: {exc}")
            calendars.append(dict(calendar_id=uid,location=loc,name=c.get('clndr_name'),base_calendar=c.get('base_clndr_id'),calendar_fields={k:v for k,v in c.items() if k!="clndr_data"},raw_sha256=hashlib.sha256((raw or '').encode()).hexdigest(),raw_status=state))
            for group,code,date,times in decoded:day(uid,f"{loc}/{group}/{code}","RAW_DATE_CODE_EXCEPTION" if group=='Exceptions' else "BASE_DAY_CODE",code,date or None,None,None,None,times)
        holds.append("XER date serial/weekday code mapping, effective assigned/inherited calendar and lag application not computed; raw exception codes and recorded lag convention preserved.")
    else:raise ValueError("Native controls review supports original MSPDI XML or XER only")
    n=Counter(d['scope'] for d in days);holds.append("No independently qualified progress/status-date, applicable calendar/constraint/lag rules and governing scheduling method; no CPM, delay, baseline or critical-path computation.")
    return dict(source_kind=kind,project_controls=project,schedule_options=options,task_controls=tasks,relationship_controls=links,calendar_headers=calendars,calendar_days=days,calendar_intervals=intervals,counts=dict(calendar_days=dict(n),calendar_intervals=len(intervals),task_controls=len(tasks),relationships=len(links)),schema_reference=SCHEMA_REFERENCE if kind=='MSPDI_SOURCE' else None,holds=holds,critical_path_computed=False,can_govern_truth=False)
