"""Optional independent native readers. Derived evidence is never governing truth."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter

from src.engine.extractors.base import BaseExtractor, ExtractionResult
from src.infra.persistence.original_archive import capture_original, sha256_file

MAX_SOURCE_BYTES=256*1024*1024
MAX_OUTPUT_BYTES=256*1024*1024
MAX_RECORDS=50_000
TIMEOUT_SECONDS=120
# Reviewed exact reader releases only. The production package remains pinned
# to its own approved distribution receipt; never auto-update an installer.
SUPPORTED_RVT_REVISIONS=frozenset(("0.29.0","0.30.0","0.31.0"))

def helper_for(extension):
    root=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(os.environ.get("SERAPEUM_APP_ROOT") or Path(__file__).resolve().parents[3])
    native=root/"native_readers"
    suffix=".exe" if os.name=="nt" else ""
    rel=("serapeum-dwg-probe"+suffix if extension==".dwg" else
         "serapeum-rvt-reader/serapeum-rvt-reader"+suffix if extension in (".rvt",".rfa") else None)
    if rel is None:
        return None
    candidate=native/rel
    # App-owned helpers only. Never search project folders, project settings or PATH.
    if not candidate.is_file() or not candidate.resolve().is_relative_to(native.resolve()):
        return None
    return candidate.resolve()

def _dwg_isolation_required(kind):
    return kind=="dwg" and os.name=="nt"

def _rvt_isolation_required(kind):
    return kind=="rvt" and os.name=="nt"

def available(extension):
    return helper_for(extension) is not None

def retry_needed(extension, diagnostics):
    return extension in (".dwg",".rvt",".rfa") and available(extension) and bool(
        diagnostics.get("native_reader_pending") or diagnostics.get("unsupported_format"))

def _hold(extension, reason, pending=False):
    return ExtractionResult(metadata={"partial":True,"native_reader_pending":pending,
        "native_reader_status":"ARCHIVE_ONLY","original_format":extension,
        "coverage_holds":[reason],"quantity_status":"NO_CERTIFIED_TAKEOFF"})

class NativeReaderExtractor(BaseExtractor):
    maturity="REVIEW_ONLY"
    kind=""
    @property
    def id(self):
        return "native-"+self.kind+"-review"
    @property
    def version(self):
        return "1.2.0"
    @property
    def supported_extensions(self):
        return [".dwg"] if self.kind=="dwg" else [".rvt",".rfa"]

    def extract(self,file_path,context=None):
        context=context or {}
        source=Path(file_path)
        ext=source.suffix.lower()
        if ext not in self.supported_extensions:
            return _hold(ext,"Unsupported native reader input")
        if source.stat().st_size > MAX_SOURCE_BYTES:
            return _hold(ext,"Native input exceeds current 256 MiB reader budget")
        helper=helper_for(ext)
        if not helper:
            return _hold(ext,"Optional local native reader not installed",pending=True)
        isolated_native=_dwg_isolation_required(self.kind) or _rvt_isolation_required(self.kind)
        source_digest=sha256_file(source)
        helper_digest=sha256_file(helper)
        try:
            with tempfile.TemporaryDirectory(prefix="native-read-") as folder:
                base=Path(folder)
                if isolated_native:
                    base=base/"work"
                    base.mkdir()
                # Normalize suffix for the bounded native helper; this is
                # already a verified disposable copy, never the project original.
                ext_out=".dxf" if self.kind=="dwg" else ".ifc"
                output=base/("derived"+ext_out)
                raw=base/"decoded.json"
                local_input=base/("source"+ext)
                import shutil
                shutil.copyfile(source,local_input)
                local_input.chmod(0o444)
                argv=[str(helper),str(local_input),str(output)]
                dwg_native=False
                if self.kind=="dwg":
                    from src.engine.extractors.dwg_native_source import helper_capability
                    dwg_native=helper_capability(helper,helper_digest)
                if self.kind=="rvt" or dwg_native:
                    argv.append(str(raw))
                try:
                    if isolated_native:
                        from src.infra.services.windows_dwg_isolation import run_dwg,run_rvt
                        try:
                            if self.kind=="dwg":
                                if dwg_native:run_dwg(helper,local_input,output,helper_digest,TIMEOUT_SECONDS,raw=raw)
                                else:run_dwg(helper,local_input,output,helper_digest,TIMEOUT_SECONDS)
                            else:
                                run_rvt(helper,local_input,output,raw,helper_digest,TIMEOUT_SECONDS)
                        except Exception as exc:
                            return _hold(ext,"Windows isolated "+self.kind.upper()+" reader failed; no unrestricted fallback: "+type(exc).__name__+" "+str(exc)[:160],pending=True)
                    else:
                        flags=getattr(subprocess,"CREATE_NO_WINDOW",0) if os.name=="nt" else 0
                        from src.infra.services.reader_process_environment import reader_environment
                        subprocess.run(argv,cwd=str(base),env=reader_environment(helper,base),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL,check=True,timeout=TIMEOUT_SECONDS,creationflags=flags)
                    # Never adopt a reparse-point output from an untrusted parser.
                    if not output.is_file() or output.is_symlink() or output.lstat().st_nlink!=1 or (getattr(output.lstat(),"st_file_attributes",0)&0x400) or output.stat().st_size>MAX_OUTPUT_BYTES:
                        return _hold(ext,"Native reader did not produce a bounded derivative")
                    if not local_input.is_file() or local_input.is_symlink() or (getattr(local_input.lstat(),"st_file_attributes",0)&0x400) or sha256_file(local_input)!=source_digest or sha256_file(source)!=source_digest:
                        return _hold(ext,"Reader unexpectedly modified its disposable input")
                    data=[]
                    derivative_sha=sha256_file(output)
                    if self.kind=="dwg":
                        from src.infra.services.document_reader_process import execute_reader
                        parsed=execute_reader("dxf",output,{"doc_id":context.get("doc_id","dwg-derivative"),"file_version_id":context.get("file_version_id",source_digest),
                            "run_id":context.get("run_id","dwg-derivative"),"source_sha256":derivative_sha},include_appenders=False)
                        if not parsed.success:return _hold(ext,"Independent derived DXF protected parser failed")
                        drawing_records=[r["data"] for r in parsed.records if r["type"]=="dxf_drawing"]
                        if len(drawing_records)!=1:return _hold(ext,"Derived DXF drawing identity unavailable")
                        drawing=drawing_records[0];counts=drawing.get("modelspace_entity_counts")
                        if not isinstance(counts,dict) or any(not isinstance(k,str) or type(v) is not int or v<0 for k,v in counts.items()) or sum(counts.values())!=drawing.get("modelspace_entity_count"):
                            return _hold(ext,"Derived DXF native inventory receipt mismatch")
                        # Native original-object packet is separately addressed and precedes any DXF review rows.
                        native_diagnostics={"dwg_native_source_status":"HOLD","dwg_native_source_hold":"Exact source-packet capable local helper unavailable; derivative only."}
                        if dwg_native:
                            try:
                                from src.engine.extractors.dwg_native_source import parse_source_packet
                                packet=parse_source_packet(raw)
                                initial_packet_sha=sha256_file(raw)
                                packet_sha,packet_rel,_,_=capture_original(str(raw),context["db_root"],expected_sha=initial_packet_sha)
                                native_diagnostics.update({"dwg_native_source_packet_sha256":packet_sha,"dwg_native_source_packet_archive_relpath":packet_rel,"dwg_native_source_status":packet["status"]})
                                if packet["status"]=="REVIEW_ONLY":
                                    summary={k:v for k,v in packet.items() if k not in ("rows","layers")}
                                    summary.update({"source_sha256":source_digest,"packet_sha256":packet_sha,"source_identity_kind":"ORIGINAL_DWG_HANDLE","can_govern_quantity":False})
                                    native_diagnostics["dwg_native_source_summary"]=summary
                                    candidate=[("DWG_NATIVE_SOURCE","dwg_native_source_summary",summary)]
                                    for row in packet["rows"]:
                                        candidate.append((row["handle"],"dwg_native_"+row["entity_kind"].lower(),{**row,"source_sha256":source_digest,"packet_sha256":packet_sha,"can_govern_quantity":False}))
                                    for row in packet["layers"]:
                                        candidate.append((row["handle"],"dwg_native_layer",{**row,"source_sha256":source_digest,"packet_sha256":packet_sha,"can_govern_quantity":False}))
                                    if len(candidate)>MAX_RECORDS:
                                        native_diagnostics["dwg_native_source_status"]="HOLD";native_diagnostics["dwg_native_source_hold"]="Original source packet exceeds persisted record budget. Exact packet retained."
                                    else:
                                        data.extend(candidate)
                                        native_diagnostics["dwg_native_source_hold"]="Only explicitly qualified AC1032 circle/polyline and referenced layer fields; other object types and drawing completeness held."
                                else:native_diagnostics["dwg_native_source_hold"]=packet["reason"]
                            except (ValueError,TypeError,KeyError,AttributeError,OSError,UnicodeError,OverflowError,RuntimeError) as exc:
                                native_diagnostics["dwg_native_source_hold"]="Original source packet failed validation: "+str(exc)[:160]
                        remaining=MAX_RECORDS-len(data)
                        for rec in parsed.records[:remaining]:
                            record=dict(rec["data"])
                            record.pop("source_file",None)
                            record.pop("file_name",None)
                            # DWG converter handles are derivative handles;
                            # original DWG handle equivalence is not asserted.
                            data.append((str(record.get("handle","")),rec["type"],record))
                        diagnostics={"modelspace_entity_counts":counts,"units_insunits":drawing["insunits"],
                            "process_isolation":"WINDOWS_APPCONTAINER" if isolated_native else "MINIMAL_ENVIRONMENT_ONLY",
                            "derived_reader_boundary":parsed.metadata.get("document_reader_process_boundary"),"derived_records_decoded":len(parsed.records),"derived_parser_diagnostics":parsed.diagnostics[:50],
                            "record_cap_reached":len(parsed.records)>remaining,**native_diagnostics}
                        reader="acadrust"
                        revision="efa49d8054bc5de81ad7d025b8f2bba7351def23"
                    else:
                        if not raw.is_file() or raw.is_symlink() or raw.lstat().st_nlink!=1 or (getattr(raw.lstat(),"st_file_attributes",0)&0x400) or raw.stat().st_size>MAX_OUTPUT_BYTES:
                            return _hold(ext,"RVT reader diagnostics unavailable or exceed budget")
                        from src.workers.document_reader_worker import strict_json
                        decoded=strict_json(raw.read_bytes())
                        elements=decoded.pop("elements")
                        if not isinstance(elements,list):
                            return _hold(ext,"RVT reader did not return typed element records")
                        for el in elements[:MAX_RECORDS]:
                            data.append((str(el.get("id","")),str(el.get("class_name","UNKNOWN")),el))
                        metadata=decoded.pop("native_source_metadata",{})
                        inventory=metadata.get("element_inventory")
                        family=metadata.get("family_catalogue")
                        if isinstance(inventory,dict):
                            raw_rows=inventory.pop("record_rows")
                            declared=inventory.pop("declared_ids")
                            if len(raw_rows)!=inventory["row_count"] or len(declared)!=inventory["declared_id_count"]:
                                raise ValueError("Native source inventory count mismatch")
                            # Distinct, bounded raw records keep the actual
                            # decoded element records and table observations
                            # separate. A declared ID is not a physical element.
                            chunks=[]
                            for start in range(0,len(raw_rows),500):
                                chunks.append((f"element-table:{start//500}","rvt_native_element_table_chunk",
                                               {"use":"NATIVE_ELEMENT_TABLE_INVENTORY_REVIEW_ONLY",
                                                "stream_sha256":inventory["stream_sha256"],"first_ordinal":start,
                                                "rows":raw_rows[start:start+500]}))
                            for start in range(0,len(declared),1000):
                                chunks.append((f"declared-id:{start//1000}","rvt_native_declared_ids_chunk",
                                               {"use":"NATIVE_ELEMENT_TABLE_INVENTORY_REVIEW_ONLY",
                                                "stream_sha256":inventory["stream_sha256"],"first_ordinal":start,
                                                "declared_ids":declared[start:start+1000]}))
                            if len(data)+len(chunks)+1<=MAX_RECORDS:
                                data.append(("element-table","rvt_native_element_table_summary",inventory))
                                data.extend(chunks)
                                decoded["element_inventory_summary"]=inventory
                            else:decoded["element_inventory_hold"]="Raw record budget exceeded"
                        saved=metadata.get("saved_element_inventory")
                        if isinstance(saved,dict):
                            rows=saved.pop("record_rows")
                            if not isinstance(rows,list) or len(rows)!=saved.get("row_count") or len(rows)>200000:
                                raise ValueError("Native saved element inventory count mismatch")
                            chunks=[(f"saved-element:{start//500}","rvt_native_saved_element_chunk",
                                       {"use":"NATIVE_SAVED_ELEMENT_REVIEW_ONLY","first_ordinal":start,
                                        "rows":rows[start:start+500]}) for start in range(0,len(rows),500)]
                            if len(data)+len(chunks)+1<=MAX_RECORDS:
                                data.append(("saved-element-inventory","rvt_native_saved_element_summary",saved))
                                data.extend(chunks)
                                decoded["saved_element_inventory_summary"]=saved
                            else:decoded["saved_element_inventory_hold"]="Raw record budget exceeded"
                        compound=metadata.get("compound_layer_inventory")
                        if isinstance(compound,dict):
                            types=compound.pop("types")
                            links=compound.pop("links")
                            cats=compound.pop("categories",[])
                            if (len(types)!=compound.get("recovered_types") or len(links)!=compound.get("recovered_host_links",compound.get("recovered_wall_links")) or len(cats)!=compound.get("category_record_count",0)):
                                raise ValueError("Native compound layer counts mismatch")
                            if len(data)+1+len(types)+len(links)+len(cats)<=MAX_RECORDS:
                                data.append(("compound-layer-inventory","rvt_native_compound_layer_summary",compound))
                                data.extend((f"compound-type:{row['type_id']}","rvt_native_compound_layer_type",row) for row in types)
                                data.extend((f"compound-element:{row['element_id']}","rvt_native_compound_layer_link",row) for row in links)
                                data.extend((f"compound-category:{row['category_id']}","rvt_native_compound_layer_category",row) for row in cats)
                                decoded["compound_layer_inventory_summary"]=compound
                            else:decoded["compound_layer_hold"]="Raw record budget exceeded"
                        frames=metadata.get("wall_frame_inventory")
                        if isinstance(frames,dict):
                            rows=frames.pop("records",[])
                            if len(rows)!=frames.get("record_count",0):raise ValueError("Native wall frame record count mismatch")
                            if len(data)+1+len(rows)<=MAX_RECORDS:
                                data.append(("native-wall-frame-inventory","rvt_native_wall_frame_summary",frames))
                                data.extend((f"wall-frame:{row['element_id']}","rvt_native_wall_frame",row) for row in rows)
                                decoded["wall_frame_inventory_summary"]=frames
                            else:decoded["wall_frame_hold"]="Native wall frame record budget exceeded"
                        site=metadata.get("native_site_inventory")
                        if isinstance(site,dict):
                            rows=site.pop("records",[])
                            if len(rows)!=site.get("record_count",0):raise ValueError("Native site record count mismatch")
                            if len(data)+1+len(rows)<=MAX_RECORDS:
                                data.append(("native-site-inventory","rvt_native_site_summary",site))
                                data.extend((f"site:{row['element_id']}:{row['inflated_record_offset']}","rvt_native_site_record",row) for row in rows)
                                decoded["native_site_inventory_summary"]=site
                            else:decoded["native_site_hold"]="Native site record budget exceeded"
                        if isinstance(family,dict) and len(data)<MAX_RECORDS:
                            data.append(("PartAtom","rvt_native_family_catalogue",family))
                            decoded["family_catalogue_summary"]={k:family[k] for k in (
                                "family_title","declared_variation_count","categories","stream_sha256")}
                        for kind,record_type,count_key in (
                                ("basic_file_info","rvt_native_basic_file_info","property_count"),
                                ("project_information","rvt_native_project_information","node_count")):
                            info=metadata.get(kind)
                            if isinstance(info,dict) and len(data)<MAX_RECORDS:
                                rows=info["properties"] if kind=="basic_file_info" else info["nodes"]
                                if len(rows)!=info[count_key]:raise ValueError("Native project metadata count mismatch")
                                info["source_sha256"]=source_digest
                                data.append((info["stream_name"],record_type,info))
                                decoded[kind+"_summary"]={k:info[k] for k in ("stream_name","stream_sha256",count_key)}
                                if kind=="basic_file_info" and info.get("reader_comparison")=="READER_DIVERGENCE_HELD":
                                    decoded[kind+"_hold"]="Native saved property comparison diverged"
                            elif isinstance(info,dict):decoded[kind+"_hold"]="Native project metadata record budget exceeded"
                        for k in ("element_inventory_hold","family_catalogue_hold","saved_element_inventory_hold","compound_layer_hold","native_site_hold","wall_frame_hold","basic_file_info_hold","project_information_hold"):
                            if k in metadata:decoded[k]=metadata[k]
                        diagnostics=decoded
                        diagnostics['process_isolation']='WINDOWS_APPCONTAINER' if isolated_native else 'MINIMAL_ENVIRONMENT_ONLY'
                        diagnostics["record_cap_reached"]=len(elements)>MAX_RECORDS or bool(decoded.get("record_cap_reached"))
                        reader="rvt-rs"
                        revision=str(decoded.get("reader_version"))
                        if revision not in SUPPORTED_RVT_REVISIONS:
                            return _hold(ext,"Unexpected native reader version")
                        # The archived scaffold already contains material relations
                        # not included in decoded_elements (e.g. wall layer sets).
                        # Persist them separately as derivative observations only.
                        try:
                            from src.engine.extractors.rvt_derivative_material_evidence import capture_associations_protected
                            derived_materials=capture_associations_protected(output,{str(el.get("id","")) for el in elements[:MAX_RECORDS]},MAX_RECORDS-len(data))
                            data.extend(derived_materials)
                            diagnostics["derivative_material_association_count"]=len(derived_materials)
                            diagnostics["derivative_material_association_status"]="REVIEW_ONLY"
                        except (ValueError,TypeError,AttributeError,RuntimeError,ImportError,OSError,OverflowError) as exc:
                            diagnostics["derivative_material_association_status"]="HOLD"
                            diagnostics["derivative_material_association_hold"]=str(exc)[:200]
                    if not data:
                        return _hold(ext,"No raw review records decoded; derivative not adopted")
                    # Captured derivative is immutable, separately addressed and
                    # never registered as an original source or indexed as fact.
                    digest,relpath,_,_=capture_original(str(output),context["db_root"],expected_sha=derivative_sha)
                    results=[{"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":i,
                        "native_or_derivative_id":identity,"record_type":kind,"raw":rec,"derivative_sha256":digest}}
                        for i,(identity,kind,rec) in enumerate(data)]
                    holds=["Derived representation is review-only; not qualified for measurements, material completeness or source equivalence."]
                    if ext==".dwg":
                        holds.append("DWG direct native source: "+diagnostics.get("dwg_native_source_hold","explicit scope held"))
                    if ext!=".dwg":
                        holds.append("RVT scaffold geometry/material coverage is partial; compare to issued model and independent IFC.")
                        holds.append("RVT scaffold site/project coordinate frame is unverified; do not use it for cross-model placement or measurement.")
                        for key in ("basic_file_info_hold","project_information_hold"):
                            if diagnostics.get(key):holds.append("RVT source metadata: "+diagnostics[key])
                        if diagnostics.get("wall_frame_hold"):
                            holds.append("RVT native wall axis/box coverage: "+diagnostics["wall_frame_hold"])
                        if diagnostics.get("native_site_hold"):
                            holds.append("RVT native active site coverage: "+diagnostics["native_site_hold"])
                        if diagnostics.get("compound_layer_hold"):
                            holds.append("RVT native compound layer coverage: "+diagnostics["compound_layer_hold"])
                        if diagnostics.get("derivative_material_association_status")=="HOLD":
                            holds.append("RVT derivative material association unavailable: "+diagnostics.get("derivative_material_association_hold","unknown"))
                    return ExtractionResult(records=results,metadata={"partial":True,"native_reader_pending":False,
                        "native_reader_status":"DERIVATIVE_REVIEW_ONLY","original_format":ext,"reader":reader,"reader_revision":revision,
                        "helper_sha256":helper_digest,"original_sha256":source_digest,"derivative_sha256":digest,
                        "derivative_archive_relpath":relpath,"derivative_format":ext_out,"raw_record_count":len(results),
                        "identity_kind":"DERIVATIVE_HANDLE" if self.kind=="dwg" else "REVIT_ELEMENT_ID",
                        "reader_diagnostics":diagnostics,"coverage_holds":holds,"quantity_status":"NO_CERTIFIED_TAKEOFF"})
                finally:
                    if local_input.is_file() and not local_input.is_symlink() and not (getattr(local_input.lstat(),"st_file_attributes",0)&0x400):
                        local_input.chmod(0o644)
        except subprocess.TimeoutExpired:
            return _hold(ext,"Native reader timed out at 120 seconds")
        except Exception as exc:
            return _hold(ext,"Native reader could not decode: "+type(exc).__name__+" "+str(exc)[:240])

class NativeDwgExtractor(NativeReaderExtractor):
    kind="dwg"

class NativeRvtExtractor(NativeReaderExtractor):
    kind="rvt"
