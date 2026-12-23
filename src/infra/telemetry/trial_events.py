"""Persist bounded, content-free diagnostic events on the existing project database.

Separate short-lived connections avoid committing or rolling back engineering
transactions. A failed diagnostic write is observable and cannot invalidate a
successful engineering result. No network, no command output, no raw text.
"""
from __future__ import annotations
import logging
import math
import sqlite3
import time
import uuid
from pathlib import Path

logger=logging.getLogger(__name__)
SESSION_ID=uuid.uuid4().hex
OUTCOMES={"started","answered","refused","error","informational","other","helpful","needs_work","sample"}
METRICS={"agent_layout_latency","agent_compliance_latency","agent_meta_latency",
         "vision_stage1_latency","vision_stage2_latency","llm_tokens_total",
         "llm_latency","llm_stream_latency","other_metric","request_duration",
         "app_tree_rss_bytes","system_memory_percent","app_tree_cpu_seconds","app_tree_read_bytes","app_tree_write_bytes","app_tree_process_count"}
CATEGORIES={"chat","feedback",*METRICS}
UNITS={"seconds","count","ratio","bytes","percent"}


def project_db_path(db, project_id):
    if not db or not project_id or getattr(db,"project_id",None)!=project_id:
        raise ValueError("No matching project database")
    path=Path(db.db_path)
    if not path.is_file() or path.name.casefold()=="global.sqlite3":
        raise ValueError("No persisted project database")
    return path


def normalize_metric(name):
    if name in METRICS:
        return name
    if str(name).startswith("llm_stream_") and str(name).endswith("_latency"):
        return "llm_stream_latency"
    if str(name).startswith("llm_") and str(name).endswith("_latency"):
        return "llm_latency"
    return "other_metric"


def record_event(db,project_id,category,outcome,*,request_id=None,value=None,unit=None,event_id=None,created_at=None):
    if category not in CATEGORIES or outcome not in OUTCOMES:
        raise ValueError("Unrecognized diagnostic event")
    if request_id is not None:
        request_id=uuid.UUID(str(request_id)).hex
    if category=="feedback" and (request_id is None or outcome not in {"helpful","needs_work"}):
        raise ValueError("Feedback must refer to a request")
    if value is not None:
        value=float(value)
        if not math.isfinite(value) or unit not in UNITS:
            raise ValueError("Invalid metric")
    elif unit is not None:
        raise ValueError("Unit without metric")
    path=project_db_path(db,project_id)
    # Bound lock wait to keep diagnostics out of the user-critical path.
    conn=sqlite3.connect(str(path),timeout=0.25)
    try:
        if category=="feedback" and not conn.execute(
             "SELECT 1 FROM trial_diagnostic_events WHERE project_id=? AND request_id=? AND category='chat' AND outcome!='started'",
            (project_id,request_id)).fetchone():
            raise ValueError("No completed request in this project")
        cursor=conn.execute("""INSERT OR IGNORE INTO trial_diagnostic_events
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (event_id or uuid.uuid4().hex,project_id,SESSION_ID,request_id,category,outcome,value,unit,
             time.time() if created_at is None else created_at))
        conn.commit()
        return cursor.rowcount==1
    finally:
        conn.close()


def try_record_event(*args,**kwargs):
    try:
        return record_event(*args,**kwargs)
    except Exception as exc:
        # Error text can contain project paths; only log the exception type.
        logger.warning("Diagnostic event not persisted: %s", type(exc).__name__)
        return False

def sample_resources(db,project_id):
    """Sample the current process tree, not unrelated processes or filenames."""
    try:
        import psutil
        parent=psutil.Process()
        processes=[parent,*parent.children(recursive=True)]
        totals={"app_tree_rss_bytes":0,"app_tree_cpu_seconds":0,
                "app_tree_read_bytes":0,"app_tree_write_bytes":0,"app_tree_process_count":0}
        complete_io=True
        for process in processes:
            try:
                with process.oneshot():
                    rss=process.memory_info().rss
                    cpu=process.cpu_times()
                    try:io=process.io_counters()
                    except (psutil.Error,NotImplementedError,AttributeError):io=None
                totals["app_tree_rss_bytes"]+=rss
                totals["app_tree_cpu_seconds"]+=cpu.user+cpu.system
                totals["app_tree_process_count"]+=1
                if io is None:
                    complete_io=False
                else:
                    totals["app_tree_read_bytes"]+=io.read_bytes
                    totals["app_tree_write_bytes"]+=io.write_bytes
            except psutil.Error:
                complete_io=False
                continue
        if not complete_io:
            totals.pop("app_tree_read_bytes",None)
            totals.pop("app_tree_write_bytes",None)
        totals["system_memory_percent"]=psutil.virtual_memory().percent
        units={"app_tree_rss_bytes":"bytes","app_tree_cpu_seconds":"seconds",
               "app_tree_read_bytes":"bytes","app_tree_write_bytes":"bytes",
               "app_tree_process_count":"count","system_memory_percent":"percent"}
        for name,value in totals.items():
            try_record_event(db,project_id,name,"sample",value=value,unit=units[name])
    except Exception as exc:
        logger.warning("Resource sample unavailable: %s",type(exc).__name__)
