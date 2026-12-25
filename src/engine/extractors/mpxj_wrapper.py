"""Microsoft Project read-only schedule extraction, independent of vendor authoring tools.

Source MSPDI XML is parsed directly. Binary MPP is converted by a pinned
optional app-local MPXJ helper, whose XML is separate review-only evidence.
No critical-path computation or source value replacement is performed.
"""
from pathlib import Path
from collections import Counter
import os
import json
import hashlib
import sys
import subprocess
import tempfile
import shutil
import xml.etree.ElementTree as ET

from src.engine.extractors.base import BaseExtractor, ExtractionResult
from src.infra.persistence.original_archive import capture_original,sha256_file

NS="{http://schemas.microsoft.com/project}"
MAX_BYTES=64*1024*1024
MAX_RECORDS=100_000
VERSION="16.11.0"

def _root(path):
    if Path(path).stat().st_size>MAX_BYTES:
        raise ValueError("Schedule XML exceeds reader budget")
    from src.engine.extractors.document_preflight import validate_xml_source
    validate_xml_source(path)
    data=Path(path).read_bytes()
    root=ET.fromstring(data)
    if root.tag!=NS+"Project":
        raise ValueError("Not a Microsoft Project MSPDI document")
    return root

def looks_like_mspdi(path):
    with open(path,"rb") as f:
        head=f.read(65536).replace(b"\x00",b"")
    return b"http://schemas.microsoft.com/project" in head

def _scalar(node):
    return {child.tag.split("}")[-1]:child.text if child.text is not None else ""
            for child in node if len(child)==0}

def _value(d,key):
    value=d.get(key)
    return value if value not in ("",None) else None

def _integer(d,key):
    try:
        return int(d[key])
    except (KeyError,TypeError,ValueError):
        return None

def decode_schedule(path,source_kind):
    root=_root(path)
    records=[]
    fields=_scalar(root)
    records.append(("project",fields.get("GUID",""),{"fields":fields,"minutes_per_day":_integer(fields,"MinutesPerDay"),
       "minutes_per_week":_integer(fields,"MinutesPerWeek"),"default_calendar_uid":_value(fields,"CalendarUID")}))
    tasks=root.findall(NS+"Tasks/"+NS+"Task")
    calendars=root.findall(NS+"Calendars/"+NS+"Calendar")
    if len(tasks)+len(calendars)+1>MAX_RECORDS:
        raise ValueError("Schedule exceeds record budget")
    seen=set()
    relation_count=0
    missing_ids=0
    for task in tasks:
        raw=_scalar(task)
        uid=_value(raw,"UID")
        if uid is None or uid in seen:
            missing_ids+=1
            continue
        seen.add(uid)
        total=_integer(raw,"TotalSlack")
        free=_integer(raw,"FreeSlack")
        data={"uid":uid,"id":_value(raw,"ID"),"name":_value(raw,"Name"),"wbs":_value(raw,"WBS"),
              "outline_number":_value(raw,"OutlineNumber"),"outline_level":_integer(raw,"OutlineLevel"),
              "summary":_value(raw,"Summary"),"start":_value(raw,"Start"),"finish":_value(raw,"Finish"),
              "duration_iso":_value(raw,"Duration"),"duration_format_code":_integer(raw,"DurationFormat"),
              "calendar_uid":_value(raw,"CalendarUID"),"total_slack_tenths_minute":total,
              "free_slack_tenths_minute":free,"float_status":"UNKNOWN" if total is None else
                 ("DERIVATIVE_REVIEW_ONLY" if source_kind=="MPP_DERIVATIVE" else "RECORDED_SOURCE_ONLY"),
              "critical_raw":_value(raw,"Critical"),"raw_fields":raw}
        records.append(("task",uid,data))
        for predecessor in task.findall(NS+"PredecessorLink"):
            rawlink=_scalar(predecessor)
            pred=_value(rawlink,"PredecessorUID")
            typecode=_integer(rawlink,"Type")
            lag=_integer(rawlink,"LinkLag")
            lagformat=_integer(rawlink,"LagFormat")
            records.append(("relation",uid,{"successor_uid":uid,"predecessor_uid":pred,
                "type_code":typecode,"lag_raw":lag,"lag_format_code":lagformat,
                "lag_status":"UNKNOWN" if lag is None or lagformat is None else "RECORDED_RAW_FORMAT",
                "cross_project":_value(rawlink,"CrossProject"),"raw_fields":rawlink}))
            relation_count+=1
            if len(records)>MAX_RECORDS:
                raise ValueError("Schedule relations exceed record budget")
    for cal in calendars:
        raw=_scalar(cal)
        weekdays=[]
        for day in cal.findall(NS+"WeekDays/"+NS+"WeekDay"):
            daydata=_scalar(day)
            daydata["working_times"]=[_scalar(t) for t in day.findall(NS+"WorkingTimes/"+NS+"WorkingTime")]
            weekdays.append(daydata)
        records.append(("calendar",raw.get("UID",""),{"fields":raw,"weekdays":weekdays,
             "raw_xml":ET.tostring(cal,encoding="unicode")}))
    # Retain complete source XML data, including resources, assignments,
    # extended attributes and nested task fields that the typed projection
    # intentionally does not interpret. Keep exact top-level order and namespace.
    # Original/derivative bytes remain separately archived.
    for index, child in enumerate(root):
        records.append(("raw_xml_section",str(index),{
            "section_index":index,"tag":child.tag,
            "xml":ET.tostring(child,encoding="unicode")}))
    records.append(("raw_xml_root","root",{"tag":root.tag,"attributes":dict(root.attrib),
                    "text":root.text}))
    if len(records)>MAX_RECORDS:
        raise ValueError("Schedule exceeds total record budget")
    diagnostics={"unnamed_resource_calendar_count":sum(r[0]=="calendar" and r[2]["fields"].get("Name")=="Unnamed Resource" for r in records),
                 "task_count":len(seen),"relation_count":relation_count,"calendar_count":len(calendars),
                 "missing_or_duplicate_task_uids":missing_ids,
                 "unresolved_predecessor_count":sum(r[0]=="relation" and r[2]["predecessor_uid"] not in seen for r in records),
                 "raw_xml_sections":len(root),
                 "unknown_float_count":sum(r[0]=="task" and r[2]["total_slack_tenths_minute"] is None for r in records)}
    return records,diagnostics

_IDENTITY_SECTIONS={"assignments":("Assignments","Assignment"),"resources":("Resources","Resource"),"calendars":("Calendars","Calendar")}

def derivative_identity_inventory(records):
    """Read bounded serialized source XML sections inside the reader worker."""
    result={}
    for label,(section,element) in _IDENTITY_SECTIONS.items():
        rows=[r["data"]["raw"]["xml"] for r in records if r["data"]["record_kind"]=="raw_xml_section" and
              r["data"]["source_kind"]=="MPP_DERIVATIVE" and r["data"]["raw"].get("tag")==NS+section]
        counts=Counter();hashes=[]
        for xml in rows:
            data=xml.encode("utf-8")
            if len(data)>MAX_BYTES:raise ValueError("Derivative identity XML budget exceeded")
            hashes.append(hashlib.sha256(data).hexdigest())
            from src.engine.extractors.document_preflight import validate_xml_bytes
            validate_xml_bytes(data)
            root=ET.fromstring(data)
            for row in root.findall(NS+element):counts[row.findtext(NS+"UID") or ""]+=1
        if sum(counts.values())>MAX_RECORDS:raise ValueError("Derived identity budget exceeded")
        result[label]={"counts":dict(counts),"raw_section_sha256":hashes}
    return result

def compare_native_derivative_identities(records, metadata):
    """Separate validated native identities from exported MSPDI observations.

    Neither source is rewritten. An export-only ID is not proof of a native
    element; an omitted native ID is not evidence the element is absent.
    Keep duplicates/blank identities visible instead of choosing a row.
    """
    contract={
        "assignments":("Assignments","Assignment","mpp_native_assignment_field","mpp_native_assignments_status"),
        "resources":("Resources","Resource","mpp_native_resource_field","mpp_native_resource_calendar_status"),
        "calendars":("Calendars","Calendar","mpp_native_calendar_link","mpp_native_resource_calendar_status")}
    out={}
    for label,(section,element,native_kind,status) in contract.items():
        if metadata.get(status)!="REVIEW_ONLY":
            out[label]={"status":"NATIVE_IDENTITY_UNAVAILABLE"}
            continue
        native=Counter()
        derivative=Counter()
        # Mounted source work always supplies the worker's bounded inventory.
        # Direct fixture callers may use the original source-only function.
        inventory=metadata.get("mpp_derivative_identity_inventory")
        if inventory is None:
            inventory=derivative_identity_inventory(records)
        entry=inventory.get(label) if isinstance(inventory,dict) else None
        if not isinstance(entry,dict) or not isinstance(entry.get("counts"),dict) or any(not isinstance(k,str) or type(v) is not int or not 1<=v<=MAX_RECORDS for k,v in entry["counts"].items()):
            raise ValueError("Invalid derivative identity inventory")
        source_hashes=[]
        for record in records:
            data=record["data"]
            if data["record_kind"]==native_kind:
                native[str(data["source_uid"])]+=1
            elif (data["record_kind"]=="raw_xml_section" and
                  data["source_kind"]=="MPP_DERIVATIVE" and
                  data["raw"].get("tag")==NS+section):
                source_hashes.append(hashlib.sha256(data["raw"]["xml"].encode("utf-8")).hexdigest())
        if source_hashes!=entry.get("raw_section_sha256"):
            raise ValueError("Derivative identity source receipt mismatch")
        derivative.update(entry["counts"])
        if "" in native or any(n!=1 for n in native.values()):
            raise ValueError("Validated native "+label+" identities are ambiguous")
        if sum(derivative.values())>MAX_RECORDS:
            raise ValueError("Derived "+label+" identity budget exceeded")
        unique={u for u,n in derivative.items() if u and n==1}
        nids=set(native)
        duplicates=sorted(u for u,n in derivative.items() if u and n>1)
        out[label]={"status":"SOURCE_AND_DERIVATIVE_REVIEW_ONLY",
            "native_count":len(nids),"derivative_count":sum(derivative.values()),
            "matched_unique_id_count":len(nids&unique),
            "native_only_ids":sorted(nids-set(derivative)),
            "derivative_only_ids":sorted(unique-nids),
            "ambiguous_derivative_ids":duplicates,
            "missing_derivative_uid_count":derivative.get("",0)}
    return out

def helper_paths():
    app=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(os.environ.get("SERAPEUM_APP_ROOT") or Path(__file__).resolve().parents[3])
    base=app/"native_readers"/"mpp"
    java=base/"runtime"/"bin"/("java.exe" if os.name=="nt" else "java")
    classes=base/"classes"
    lib=base/"lib"
    if not java.is_file() or not (classes/"MppReader.class").is_file() or not (lib/("mpxj-"+VERSION+".jar")).is_file():
        return None
    if not java.resolve().is_relative_to(base.resolve()):
        return None
    return java,classes,lib

def _windows_mpp_isolation_required():
    return os.name=='nt'

def _safe_regular_output(path):
    return path.is_file() and path.lstat().st_nlink==1 and not path.is_symlink() and not (getattr(path.lstat(),'st_file_attributes',0)&0x400)

def retry_mpp(diagnostics):
    # Once-only upgrade of existing, specifically affected extraction runs.
    # Do not automatically reread other previously accepted schedules.
    contract=diagnostics.get("mpp_source_layout_contract",0)
    corrected_layout=(type(contract)!=int or contract<2) and any(
        h in ("Native assignment fields unavailable: IllegalArgumentException: Assignment stream layout unresolved",
              "Native relation fields unavailable: IllegalArgumentException: Native relation stream layout",
              "Native relation fields unavailable: IllegalArgumentException: Duplicate active relation offset",
              "Native relation fields unavailable: IllegalArgumentException: Native relation row bounds")
        for h in diagnostics.get("coverage_holds",[]))
    return helper_paths() is not None and bool(diagnostics.get("mpp_reader_pending") or diagnostics.get("unsupported_format")==".mpp" or corrected_layout)

def hold(reason,pending=False):
    return ExtractionResult(metadata={"partial":True,"schedule_format":"MPP","schedule_status":"ARCHIVE_ONLY",
        "mpp_reader_pending":pending,"coverage_holds":[reason],"critical_path_status":"NOT_COMPUTED"})

def _result(path,context,source_kind,meta):
    records,diagnostics=decode_schedule(path,source_kind)
    out=[{"type":"mspdi_record","data":{"ordinal":i,"run_id":context["run_id"],"record_kind":kind,
             "source_uid":uid,"source_kind":source_kind,"raw":data}} for i,(kind,uid,data) in enumerate(records)]
    return ExtractionResult(records=out,metadata={**meta,"partial":True,"schedule_status":"REVIEW_ONLY",
          "schedule_format":"MSPDI" if source_kind=="MSPDI_SOURCE" else "MPP","source_kind":source_kind,
          "schedule_diagnostics":diagnostics,"critical_path_status":"NOT_COMPUTED",
          "coverage_holds":["Recorded schedule values only; no independently computed critical path.",
            "Converted MPP fields, slack and calendars remain review-only; companion XML may omit native resource calendars, so exact native records govern source identity." if source_kind=="MPP_DERIVATIVE" else "Absent fields are unknown; raw calendar exceptions retained."]})

class MSPDIExtractor(BaseExtractor):
    maturity="REVIEW_ONLY"
    @property
    def id(self): return "mspdi-source-review"
    @property
    def version(self): return "1.0.0"
    @property
    def supported_extensions(self): return [".xml"]
    def extract(self,file_path,context=None):
        try:
            return _result(file_path,context or {},"MSPDI_SOURCE",{"original_sha256":sha256_file(file_path)})
        except Exception as exc:
            return ExtractionResult(metadata={"partial":True,"schedule_format":"MSPDI","schedule_status":"ARCHIVE_ONLY",
                 "coverage_holds":["MSPDI parser hold: "+str(exc)[:240]],"critical_path_status":"NOT_COMPUTED"})

class MPXJWrapper(BaseExtractor):
    maturity="REVIEW_ONLY"
    @property
    def id(self): return "mpp-mpxj-review"
    @property
    def version(self): return VERSION
    @property
    def supported_extensions(self): return [".mpp"]
    def extract(self,file_path,context=None):
        context=context or {}
        src=Path(file_path)
        if src.suffix.lower()!=".mpp" or src.stat().st_size>MAX_BYTES:
            return hold("MPP exceeds input budget or unsupported extension")
        helpers=helper_paths()
        if not helpers:
            return hold("Optional independent local MPXJ reader not installed",True)
        java,classes,lib=helpers
        digest=sha256_file(src)
        try:
            with tempfile.TemporaryDirectory(prefix="mpp-read-") as temp:
                base=Path(temp)/"work";base.mkdir()
                isolated=_windows_mpp_isolation_required()
                output=base/"schedule.xml"
                local_input=base/"source.mpp"
                shutil.copyfile(src,local_input)
                if sha256_file(local_input)!=digest:
                    return hold("MPP disposable source changed during staging",True)
                # Windows must never run the reader unrestricted on failure.
                if isolated:
                    from src.infra.services.windows_dwg_isolation import run_mpp
                    try:
                        run_mpp(java,classes,lib,local_input,output,sha256_file(java))
                    except Exception as exc:
                        return hold("Windows isolated MPP reader failed; no unrestricted fallback: "+type(exc).__name__+" "+str(exc)[:160],True)
                    if not _safe_regular_output(local_input) or sha256_file(local_input)!=digest:
                        return hold("MPP disposable source changed during isolated read")
                else:
                    cp=os.pathsep.join((str(classes),str(lib/"*")))
                    from src.infra.services.reader_process_environment import reader_environment
                    subprocess.run([str(java),"-Xmx512m","-cp",cp,"MppReader",str(local_input),str(output)],
                        cwd=base,env=reader_environment(java,base),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0) if os.name=="nt" else 0,
                        timeout=120,check=True)
                if not _safe_regular_output(output) or output.stat().st_size>MAX_BYTES or sha256_file(src)!=digest or not _safe_regular_output(local_input) or sha256_file(local_input)!=digest:
                    return hold("MPP derivative unavailable, over budget, or original changed")
                from src.infra.services.document_reader_process import execute_reader
                derivative_sha=sha256_file(output)
                result=execute_reader("mpp_derivative",output,{"doc_id":context.get("doc_id","mpp-derivative"),"file_version_id":context.get("file_version_id",digest),"run_id":context["run_id"],"source_sha256":derivative_sha},include_appenders=False)
                if not result.success:return hold("MPP derivative protected reader unavailable: "+"; ".join(result.diagnostics)[:160])
                result.metadata.update({"original_sha256":digest,"reader":"MPXJ","reader_version":VERSION,
                    "process_isolation":"WINDOWS_APPCONTAINER" if isolated else "MINIMAL_ENVIRONMENT_ONLY",
                    "derivative_reader_boundary":result.metadata.get("document_reader_process_boundary")})
                sha,rel,_,_=capture_original(str(output),context["db_root"],expected_sha=derivative_sha)
                result.metadata.update({"derivative_sha256":sha,"derivative_archive_relpath":rel,
                    "derivative_format":".xml","mpp_reader_pending":False,"mpp_source_layout_contract":2})
                # MSPDIWriter omits zero-valued slack and can invoke lazy
                # calculated getters. Preserve pre-writer cache observations
                # separately without replacing the raw derivative or claiming
                # that the reader cache proves the stored native field.
                cached=base/"schedule.cached.json"
                result.metadata["mpp_cached_observations_status"]="UNAVAILABLE"
                if _safe_regular_output(cached) and cached.stat().st_size<=MAX_BYTES:
                    try:
                        from src.workers.document_reader_worker import strict_json
                        receipt=strict_json(cached.read_bytes())
                        if receipt.get("schema")!=1 or receipt.get("source_sha256")!=digest or receipt.get("status")!="MPXJ_CACHED_READER_OBSERVATIONS_NOT_NATIVE_CERTIFIED":
                            raise ValueError("Cached observation source receipt mismatch")
                        tasks=receipt["tasks"]
                        if not isinstance(tasks,list) or len(tasks)+len(result.records)>MAX_RECORDS:
                            raise ValueError("Cached observation record budget exceeded")
                        uids=[t["uid"] for t in tasks]
                        if len(uids)!=len(set(uids)) or any(not isinstance(u,str) or not u for u in uids):
                            raise ValueError("Cached observation task identity unavailable or duplicate")
                        cached_sha,cached_rel,_,_=capture_original(str(cached),context["db_root"])
                        fields=("duration","scheduled_duration","estimated","total_slack","free_slack","start_slack","finish_slack")
                        offset=len(result.records)
                        for i,t in enumerate(tasks):
                            result.records.append({"type":"mspdi_record","data":{
                                "ordinal":offset+i,"run_id":context["run_id"],"record_kind":"mpp_cached_field",
                                "source_uid":t["uid"],"source_kind":"MPP_READER_CACHE","raw":{
                                    "status":receipt["status"],"cache_sha256":cached_sha,
                                    "minutes_per_day":receipt.get("minutes_per_day"),
                                    "minutes_per_week":receipt.get("minutes_per_week"),
                                    "fields":{field:t.get(field) for field in fields}}}})
                        result.metadata.update({"mpp_cached_observations_status":"REVIEW_ONLY",
                            "mpp_cached_observations_count":len(tasks),"mpp_cached_observations_sha256":cached_sha,
                            "mpp_cached_observations_archive_relpath":cached_rel})
                    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError) as exc:
                        result.metadata["coverage_holds"].append("MPXJ cache observations unavailable: "+str(exc)[:200])
                result.metadata["mpp_native_fixed_status"]="UNAVAILABLE"
                if result.metadata["mpp_cached_observations_status"]=="REVIEW_ONLY":
                    try:
                        native=receipt.get("native_fixed")
                        if native is None:
                            raise ValueError(receipt.get("native_fixed_hold","Installed helper did not capture native fixed fields"))
                        if native.get("status")!="MPP_NATIVE_FIXED_SOURCE_REVIEW_ONLY":
                            raise ValueError("Invalid native fixed receipt status")
                        rows=native["tasks"]
                        if not isinstance(rows,list) or len(result.records)+len(rows)>MAX_RECORDS:
                            raise ValueError("Native fixed field record budget")
                        native_uids=[row["uid"] for row in rows]
                        if len(native_uids)!=len(set(native_uids)) or not set(native_uids)<=set(uids):
                            raise ValueError("Native field task identities mismatch")
                        held=native["held_uids"]
                        if not isinstance(held,list) or set(held)&set(native_uids) or set(held)|set(native_uids)!=set(uids):
                            raise ValueError("Native field task hold accounting mismatch")
                        hashes=("props_sha256","fixed_meta_sha256","fixed_data_sha256","field_map_sha256")
                        if any(not isinstance(native.get(k),str) or len(native[k])!=64 or any(c not in "0123456789abcdef" for c in native[k]) for k in hashes):
                            raise ValueError("Invalid native fixed stream digest")
                        from src.engine.extractors.mpp_native_values import LEGACY_FIELDS,FIELDS_V2,decode_source_observation,total_slack_source_disposition
                        contract=native.get("field_contract",1)
                        if contract not in (1,2):raise ValueError("Unrecognized native fixed field contract")
                        expected_fields=FIELDS_V2 if contract==2 else LEGACY_FIELDS
                        for row in rows:
                            if set(row["fields"])!=set(expected_fields):
                                raise ValueError("Native fixed field names mismatch")
                            for name,ob in {**row["fields"],"native_uid":row["native_uid"],"native_id":row["native_id"]}.items():
                                if ob is None:
                                    if name in ("native_uid","native_id"):raise ValueError("Missing native identity evidence")
                                    continue
                                field_id,width,category={"native_uid":(86,4,3),"native_id":(23,4,3)}.get(name,expected_fields.get(name))
                                if ob["stream"]!=native["project_storage"]+"/TBkndTask/FixedData" or ob["size_bytes"]!=width:
                                    raise ValueError("Native field stream or size mismatch")
                                b=bytes.fromhex(ob["bytes_hex"])
                                m=ob["field_map"]
                                mb=bytes.fromhex(m["map_record_hex"])
                                if len(b)!=width or len(mb)!=28 or m["field_id"]!=188743680+field_id or m["block"]!=0 or m["category"]!=category or int.from_bytes(mb[20:22],"little")!=category or m["size_bytes"]!=width or int.from_bytes(mb[12:16],"little")!=m["field_id"] or int.from_bytes(mb[4:6],"little")!=m["data_offset"] or int.from_bytes(mb[22:24],"little")!=width:
                                    raise ValueError("Native field map identity mismatch")
                                if ob["value"]!=int.from_bytes(b,"little",signed=width==4) or ob["offset"]!=row["fixed_data_start"]+m["data_offset"] or not row["fixed_data_start"]<=ob["offset"]<=row["fixed_data_end"]-width:
                                    raise ValueError("Native fixed value or offset mismatch")
                                if contract==2 and name in expected_fields:
                                    ob["decoded_source_observation"]=decode_source_observation(name,ob)
                            if str(row["native_uid"]["value"])!=row["uid"] or row["native_id"]["value"]!=row["id"]:
                                raise ValueError("Native UID/ID value mismatch")
                        summary={k:v for k,v in native.items() if k!="tasks"}
                        summary["total_slack_source_disposition"]=total_slack_source_disposition(native["total_slack_map_status"],rows,held)
                        offset=len(result.records)
                        for i,row in enumerate(rows):
                            result.records.append({"type":"mspdi_record","data":{
                                "ordinal":offset+i,"run_id":context["run_id"],"record_kind":"mpp_native_fixed_field",
                                "source_uid":row["uid"],"source_kind":"MPP_NATIVE_FIXED",
                                "raw":{"status":native["status"],"cache_sha256":cached_sha,
                                       **{k:native[k] for k in hashes}, "field_map_props_offset":native["field_map_props_offset"],
                                       "total_slack_map_status":native["total_slack_map_status"],**row}}})
                        result.metadata.update({"mpp_native_fixed_status":"REVIEW_ONLY","mpp_native_fixed_count":len(rows),
                                                "mpp_native_fixed_summary":summary})
                        if native["total_slack_map_status"]=="NOT_DECLARED_IN_CAPTURED_TASK_MAPS":
                            result.metadata["coverage_holds"].append("Total slack is calculated, not declared in these captured task maps; outside literal extraction for these maps. Converted/calculated values remain review-only.")
                        elif summary["total_slack_source_disposition"]["literal_extraction_disposition"]=="OPEN_EXTRACTION_HOLD":
                            result.metadata["coverage_holds"].append("Total slack is declared in a native map, but some source values remain unread; literal extraction hold.")
                    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError) as exc:
                        result.metadata["coverage_holds"].append("Native fixed field evidence unavailable: "+str(exc)[:200])
                result.metadata["mpp_native_manual_status"]="UNAVAILABLE"
                if result.metadata["mpp_native_fixed_status"]=="REVIEW_ONLY":
                    try:
                        manual=receipt.get("native_manual")
                        if manual is None:
                            raise ValueError(receipt.get("native_manual_hold","Native MPP14 manual lane not available"))
                        from src.engine.extractors.mpp_native_manual import validate_manual_receipt
                        manual_rows=validate_manual_receipt(manual,rows,native["project_storage"])
                        if len(result.records)+len(manual_rows)>MAX_RECORDS:raise ValueError("Native manual record budget")
                        offset=len(result.records)
                        for i,row in enumerate(manual_rows):
                            result.records.append({"type":"mspdi_record","data":{
                                "ordinal":offset+i,"run_id":context["run_id"],"record_kind":"mpp_native_manual_field",
                                "source_uid":row["uid"],"source_kind":"MPP_NATIVE_MANUAL",
                                "raw":{"status":manual["status"],"cache_sha256":cached_sha,**row}}})
                        result.metadata.update({"mpp_native_manual_status":"REVIEW_ONLY","mpp_native_manual_count":len(manual_rows),
                                                "mpp_native_manual_summary":{k:v for k,v in manual.items() if k!="tasks"}})
                    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError,UnicodeError) as exc:
                        result.metadata["coverage_holds"].append("Native manual fields unavailable: "+str(exc)[:200])
                result.metadata["mpp_native_assignments_status"]="UNAVAILABLE"
                if result.metadata["mpp_cached_observations_status"]=="REVIEW_ONLY":
                    try:
                        from src.engine.extractors.mpp_native_assignments import validate_assignments
                        assignments=receipt.get("native_assignments")
                        if assignments is None:
                            raise ValueError(receipt.get("native_assignments_hold","Installed helper did not capture native assignments"))
                        assignment_rows=validate_assignments(assignments)
                        if len(result.records)+len(assignment_rows)>MAX_RECORDS:raise ValueError("Native assignment record budget")
                        offset=len(result.records)
                        for i,row in enumerate(assignment_rows):
                            result.records.append({"type":"mspdi_record","data":{
                                "ordinal":offset+i,"run_id":context["run_id"],"record_kind":"mpp_native_assignment_field",
                                "source_uid":row["uid"],"source_kind":"MPP_NATIVE_ASSIGNMENT",
                                "raw":{"status":assignments["status"],"cache_sha256":cached_sha,**row}}})
                        result.metadata.update({"mpp_native_assignments_status":"REVIEW_ONLY","mpp_native_assignments_count":len(assignment_rows),
                           "mpp_native_assignments_summary":{k:v for k,v in assignments.items() if k!="assignments"}})
                        if assignments["held_count"]:
                            result.metadata["coverage_holds"].append("Some active native assignment rows lack validated variable identity.")
                        if assignments.get("unreferenced_data_slots"):
                            result.metadata["coverage_holds"].append("Unreferenced assignment fixed slots retained as raw source only; no active identity inferred.")
                    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError) as exc:
                        result.metadata["coverage_holds"].append("Native assignment fields unavailable: "+str(exc)[:200])
                result.metadata["mpp_native_resource_calendar_status"]="UNAVAILABLE"
                if result.metadata["mpp_cached_observations_status"]=="REVIEW_ONLY":
                    try:
                        from src.engine.extractors.mpp_native_resource_calendar import validate_resource_calendar
                        resource_calendar=receipt.get("native_resource_calendar")
                        if resource_calendar is None:
                            raise ValueError(receipt.get("native_resource_calendar_hold","Installed helper did not capture native resources/calendars"))
                        resources,calendars=validate_resource_calendar(resource_calendar)
                        if len(result.records)+len(resources)+len(calendars)>MAX_RECORDS:raise ValueError("Resource/calendar record budget")
                        for kind,lane,items in (("mpp_native_resource_field","MPP_NATIVE_RESOURCE",resources),("mpp_native_calendar_link","MPP_NATIVE_CALENDAR",calendars)):
                            offset=len(result.records)
                            for i,row in enumerate(items):
                                result.records.append({"type":"mspdi_record","data":{
                                    "ordinal":offset+i,"run_id":context["run_id"],"record_kind":kind,"source_uid":row["uid"],"source_kind":lane,
                                    "raw":{"status":resource_calendar["status"],"cache_sha256":cached_sha,**row}}})
                        result.metadata.update({"mpp_native_resource_calendar_status":"REVIEW_ONLY","mpp_native_resource_count":len(resources),
                            "mpp_native_calendar_count":len(calendars),"mpp_native_resource_calendar_summary":{k:v for k,v in resource_calendar.items() if k not in ("resources","calendars")}})
                        if resource_calendar["held_count"]:
                            result.metadata["coverage_holds"].append("Some active native resource identities are unresolved.")
                    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError,UnicodeError) as exc:
                        result.metadata["coverage_holds"].append("Native resource/calendar fields unavailable: "+str(exc)[:200])
                result.metadata["mpp_native_relations_status"]="UNAVAILABLE"
                if result.metadata["mpp_cached_observations_status"]=="REVIEW_ONLY":
                    try:
                        from src.engine.extractors.mpp_native_relations import validate_relations
                        relations=receipt.get("native_relations")
                        if relations is None:
                            raise ValueError(receipt.get("native_relations_hold","Installed helper did not capture native relations"))
                        if relations.get("status")=="MPP_NATIVE_RELATION_RAW_LAYOUT_HOLD":
                            from src.engine.extractors.mpp_native_relations import validate_raw_relation_layout
                            chunks=validate_raw_relation_layout(relations)
                            if len(result.records)+len(chunks)>MAX_RECORDS:raise ValueError("Raw relation record budget")
                            offset=len(result.records)
                            for i,chunk in enumerate(chunks):
                                result.records.append({"type":"mspdi_record","data":{
                                    "ordinal":offset+i,"run_id":context["run_id"],"record_kind":"mpp_native_relation_raw_stream",
                                    "source_uid":chunk["stream"]+":"+str(chunk["offset"]),"source_kind":"MPP_NATIVE_RELATION_RAW",
                                    "raw":{"status":relations["status"],"cache_sha256":cached_sha,**chunk}}})
                            result.metadata.update({"mpp_native_relations_status":"RAW_LAYOUT_HOLD","mpp_native_relations_count":0,
                                "mpp_native_active_relations_count":0,"mpp_native_relations_summary":{k:v for k,v in relations.items() if k!="chunks"}})
                            result.metadata["coverage_holds"].append("Native dependency layout held: "+relations["reason"]+"; exact raw bytes retained, no active relations inferred.")
                        else:
                            rows=validate_relations(relations)
                            if len(result.records)+len(rows)>MAX_RECORDS:raise ValueError("Native relation record budget")
                            offset=len(result.records)
                            for i,row in enumerate(rows):
                                result.records.append({"type":"mspdi_record","data":{
                                    "ordinal":offset+i,"run_id":context["run_id"],"record_kind":"mpp_native_relation",
                                    "source_uid":row["uid"],"source_kind":"MPP_NATIVE_RELATION",
                                    "raw":{"status":relations["status"],"cache_sha256":cached_sha,**row}}})
                            active=sum(row["deleted_flag_raw"]==0 for row in rows)
                            result.metadata.update({"mpp_native_relations_status":"REVIEW_ONLY",
                                "mpp_native_relations_count":len(rows),"mpp_native_active_relations_count":active,
                                "mpp_native_relations_summary":{k:v for k,v in relations.items() if k!="rows"}})
                            if len({row["data_offset"] for row in rows})!=relations["data_count"]:
                                result.metadata["coverage_holds"].append("Native relation data contain unreferenced fixed rows; no identity inferred.")
                    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError) as exc:
                        result.metadata["coverage_holds"].append("Native relation fields unavailable: "+str(exc)[:200])
                if result.metadata["mpp_cached_observations_status"]!="REVIEW_ONLY":
                    result.metadata["coverage_holds"].append("Pre-writer MPXJ cached fields not retained; derivative-only result.")
                try:
                    identities=compare_native_derivative_identities(result.records,result.metadata)
                    result.metadata["mpp_native_derivative_identity_review"]=identities
                    for label,summary in identities.items():
                        if summary.get("status")!="SOURCE_AND_DERIVATIVE_REVIEW_ONLY":
                            continue
                        native_only=len(summary["native_only_ids"])
                        derivative_only=len(summary["derivative_only_ids"])
                        ambiguous=len(summary["ambiguous_derivative_ids"])+summary["missing_derivative_uid_count"]
                        if native_only or derivative_only or ambiguous:
                            result.metadata["coverage_holds"].append(
                                f"MPP {label}: {native_only} native-only, {derivative_only} derivative-only, "
                                f"{ambiguous} ambiguous/blank derivative identities; no source equivalence or inferred identity.")
                except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,ET.ParseError) as exc:
                    result.metadata["coverage_holds"].append("Native/derivative identity comparison unavailable: "+str(exc)[:200])
                return result
        except Exception as exc:
            return hold("MPXJ read failed: "+type(exc).__name__+" "+str(exc)[:200])
