"""Microsoft Project read-only schedule extraction, independent of vendor authoring tools.

Source MSPDI XML is parsed directly. Binary MPP is converted by a pinned
optional app-local MPXJ helper, whose XML is separate review-only evidence.
No critical-path computation or source value replacement is performed.
"""
from pathlib import Path
from collections import Counter
import os
import sys
import subprocess
import tempfile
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
    data=Path(path).read_bytes()
    # Reject DTD/entities in known Unicode encodings before parsing.
    cleaned=data.replace(b"\x00",b"").upper()
    if b"<!DOCTYPE" in cleaned or b"<!ENTITY" in cleaned:
        raise ValueError("External entities/DTD are not allowed")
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

def helper_paths():
    app=Path(os.environ.get("SERAPEUM_APP_ROOT") or (Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[3]))
    base=app/"native_readers"/"mpp"
    java=base/"runtime"/"bin"/("java.exe" if os.name=="nt" else "java")
    classes=base/"classes"
    lib=base/"lib"
    if not java.is_file() or not (classes/"MppReader.class").is_file() or not (lib/("mpxj-"+VERSION+".jar")).is_file():
        return None
    if not java.resolve().is_relative_to(base.resolve()):
        return None
    return java,classes,lib

def retry_mpp(diagnostics):
    return helper_paths() is not None and bool(diagnostics.get("mpp_reader_pending") or diagnostics.get("unsupported_format")==".mpp")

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
            "Converted MPP fields, slack and calendars remain review-only; converter may emit additional resource calendars not independently present in source XML." if source_kind=="MPP_DERIVATIVE" else "Absent fields are unknown; raw calendar exceptions retained."]})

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
                base=Path(temp)
                output=base/"schedule.xml"
                # Java reads the verified disposable original copy only.
                cp=os.pathsep.join((str(classes),str(lib/"*")))
                subprocess.run([str(java),"-Xmx512m","-cp",cp,"MppReader",str(src.resolve()),str(output)],
                    cwd=temp,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0) if os.name=="nt" else 0,
                    timeout=120,check=True)
                if not output.is_file() or output.stat().st_size>MAX_BYTES or sha256_file(src)!=digest:
                    return hold("MPP derivative unavailable, over budget, or original changed")
                result=_result(output,context,"MPP_DERIVATIVE",{"original_sha256":digest,"reader":"MPXJ","reader_version":VERSION})
                sha,rel,_,_=capture_original(str(output),context["db_root"])
                result.metadata.update({"derivative_sha256":sha,"derivative_archive_relpath":rel,
                    "derivative_format":".xml","mpp_reader_pending":False})
                return result
        except Exception as exc:
            return hold("MPXJ read failed: "+type(exc).__name__+" "+str(exc)[:200])
