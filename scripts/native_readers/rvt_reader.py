"""Isolated optional RVT decoder executable entrypoint (no original writes)."""
import json
import sys
import warnings
import struct
import zlib
import zipfile
from xml.parsers import expat
from pathlib import Path
import rvt
from rvt_compound_source import capture_compound_layers
from rvt_site_source import capture_site_source
from rvt_wall_frame_source import capture_wall_frames
from rvt_source_metadata import capture_family_catalogue,capture_element_inventory,capture_saved_element_inventory,capture_basic_file_info,capture_project_information

def main():
    if len(sys.argv)!=4:
        return 2
    source,output,raw=map(Path,sys.argv[1:])
    if source.suffix.lower() not in (".rvt",".rfa") or output.suffix!=".ifc" or output.exists() or raw.exists() or source.stat().st_size>256*1024*1024:
        return 3
    f=rvt.RevitFile(str(source))
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always")
        derivative=f.write_ifc(mode="scaffold",allow_partial=False)
        compound_supported=rvt.__version__=="0.31.0" and f.version in (2022,2024,2025,2026,2027)
        diagnostics=json.loads(f.export_diagnostics_json(element_provenance=True,export_decisions=True) if compound_supported else f.export_diagnostics_json())
        provenance=diagnostics.get("decoded",{}).pop("element_provenance",{}) if compound_supported else {}
        elements=f.decoded_elements()
    if len(derivative.encode("utf-8"))>256*1024*1024:
        return 4
    data={"reader_version":rvt.__version__,"revit_year":f.version,"element_counts":f.element_counts(),
          "unread_stream_count":len(f.unread_streams()),"warning_count":len(observed),
          "export_diagnostics":diagnostics,"record_cap_reached":len(elements)>50000,
          "elements":elements[:50000]}
    source_metadata={}
    streams=set(f.stream_names())
    try:
        if "Global/ElemTable" in streams:
            source_metadata["element_inventory"]=capture_element_inventory(
                f.read_stream("Global/ElemTable"),f.elem_table_header(),f.elem_table_records(),f.declared_element_ids(),f.version)
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError) as exc:
        source_metadata["element_inventory_hold"]=str(exc)[:200]
    try:
        if "PartAtom" in streams:
            source_metadata["family_catalogue"]=capture_family_catalogue(f.read_stream("PartAtom"))
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError) as exc:
        source_metadata["family_catalogue_hold"]=str(exc)[:200]
    try:
        if "BasicFileInfo" in streams:
            properties=json.loads(f.basic_file_info_json()).get("properties") if hasattr(f,"basic_file_info_json") else None
            source_metadata["basic_file_info"]=capture_basic_file_info(f.read_stream("BasicFileInfo"),properties)
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError) as exc:
        source_metadata["basic_file_info_hold"]=str(exc)[:200]
    try:
        if "ProjectInformation" in streams:
            source_metadata["project_information"]=capture_project_information(f.read_stream("ProjectInformation"))
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError,zipfile.BadZipFile,expat.ExpatError) as exc:
        source_metadata["project_information_hold"]=str(exc)[:200]
    saved=[]
    if hasattr(f,"saved_elements"):
        try:
            with warnings.catch_warnings(record=True) as saved_warnings:
                warnings.simplefilter("always")
                saved=f.saved_elements()
            inventory=capture_saved_element_inventory(saved,f.declared_element_ids())
            inventory["reader_warning_count"]=len(saved_warnings)
            source_metadata["saved_element_inventory"]=inventory
            if saved_warnings or inventory["saved_only_count"] or inventory["declared_only_count"] or inventory["unique_id_suffix_matches"]!=inventory["row_count"]:
                source_metadata["saved_element_inventory_hold"]="Native saved identity coverage or reader warnings require review"
        except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError) as exc:
            saved=[]
            source_metadata["saved_element_inventory_hold"]=str(exc)[:200]
    if compound_supported:
        try:
            compound=capture_compound_layers(f,elements[:50000],provenance.get("elements",{}),f.declared_element_ids(),saved)
            if compound is not None:
                source_metadata["compound_layer_inventory"]=compound
                if compound["recovered_host_links"]!=compound["eligible_hosts"] or compound["type_holds"] or compound["stream_holds"] or compound["category_holds"]:
                    source_metadata["compound_layer_hold"]="Some native compound wall types/links remain unqualified"
        except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError) as exc:
            source_metadata["compound_layer_hold"]=str(exc)[:200]
    if compound_supported and f.version in (2022,2024) and source.suffix.lower()==".rvt":
        try:
            geometry=capture_wall_frames(f,elements[:50000],provenance.get("elements",{}),f.declared_element_ids())
            if geometry is not None:
                source_metadata["wall_frame_inventory"]=geometry
                if geometry["holds"]:source_metadata["wall_frame_hold"]="Some source wall axis/box records remain unqualified"
        except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError,struct.error,zlib.error) as exc:
            source_metadata["wall_frame_hold"]=str(exc)[:200]
    if compound_supported and f.version in (2024,2025,2026,2027) and saved and source.suffix.lower()==".rvt":
        try:
            site=capture_site_source(f,saved)
            if site is not None:
                source_metadata["native_site_inventory"]=site
                if site.get("status")!="NATIVE_SOURCE_FRAME_REVIEW_ONLY":
                    source_metadata["native_site_hold"]=site.get("hold",site.get("status","Native site unsupported"))
        except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError,struct.error,zlib.error) as exc:
            source_metadata["native_site_hold"]=str(exc)[:200]
    data["native_source_metadata"]=source_metadata
    encoded=json.dumps(data,ensure_ascii=False,default=str)
    if len(encoded.encode("utf-8"))>256*1024*1024:
        return 5
    output.write_text(derivative,encoding="utf-8")
    raw.write_text(encoded,encoding="utf-8")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
