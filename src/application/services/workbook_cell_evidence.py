"""Reusable read-only source-cell contract for engineering workbook skills.

A selected bounded set of source cells is rechecked against the preserved
original and the project register. Partial workbook intake never becomes a
general readiness pass. Cached formulas are observations, not recalculation.
"""
import json,re
from decimal import Decimal
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from pathlib import Path

from src.application.services.engineering_boq_workflow import _source,_identity
from src.engine.extractors.document_preflight import validate_office_package

CELL=re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,5}")
NS="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

def _coordinates(addresses):
    from openpyxl.utils.cell import coordinate_to_tuple
    addresses=sorted(set(addresses),key=coordinate_to_tuple)
    if not addresses or len(addresses)>500 or any(not CELL.fullmatch(a) for a in addresses):
        raise ValueError("Select at most 500 exact source cells.")
    coords={a:coordinate_to_tuple(a) for a in addresses}
    if max(r for r,c in coords.values())>10000 or max(c for r,c in coords.values())>100:
        raise ValueError("Selected workbook range exceeds review limit.")
    return addresses,coords

def bind_selected_cells(db,project_id,source_name,sheet,addresses):
    addresses,coords=_coordinates(addresses)
    row,archive=_source(db,project_id,source_name,"xlsx",allow_partial_workbook_review=True)
    root=Path(db.root_dir).resolve()
    if root.name!=".serapeum":raise ValueError("A mounted project workbook is required.")
    from src.application.services.project_intake import authorized_source
    from src.infra.persistence.original_archive import sha256_file
    live=authorized_source(root.parent,row["source_path"])
    if sha256_file(live)!=row["sha256"]:raise ValueError("Workbook revision changed; wait for current intake before reviewing.")
    records={};need_rows=sorted({r for r,c in coords.values()})
    for index in need_rows:
        values=db.execute("SELECT row_id,raw_data_json FROM register_rows WHERE file_version_id=? AND sheet_name=? AND row_index=?",
                          (row["file_version_id"],sheet,index)).fetchall()
        if len(values)!=1:raise ValueError(f"Missing or ambiguous persisted workbook row {sheet}!{index}")
        records[index]=(values[0][0],json.loads(values[0][1]))
    from src.infra.services.document_reader_process import execute_document_review
    payload,_,_=execute_document_review(archive,row["sha256"],{"kind":"workbook_cells","sheet":sheet,"addresses":addresses},suffix=".xlsx")
    cells=payload["cells"];part=payload["part"]
    for pos,(r,c) in coords.items():
        rid,stored=records[r];got=stored.get(f"col_{c}");cell=cells[pos]
        formula,value,authored=cell["formula"],cell["value"],cell.pop("authored_value")
        if formula is not None:
            if not isinstance(got,dict) or got.get("formula")!=formula or got.get("cached_value")!=value or authored!=formula:
                raise ValueError("Saved register formula/cache differs from original: "+pos)
        elif got!=authored or value!=authored:
            raise ValueError("Saved register value differs from original: "+pos)
        if type(value) in (int,float):
            raw=cell["native_decimal"]
            if not isinstance(raw,str) or not Decimal(raw).is_finite() or float(Decimal(raw))!=float(value):
                raise ValueError("Native numeric value differs: "+pos)
        cell["register_row_id"]=rid
    identity=_identity(row,"selected_workbook_cells",f"{sheet}!{addresses[0]}:{addresses[-1]}",
                       f"{len(cells)} selected source cells verified against original workbook and project register")
    return {"identity":identity,"sheet":sheet,"part":part,"cells":cells,"scope":"SELECTED_CELLS_ONLY","can_govern_truth":False}


def read_selected_source_cells(archive,sheet,addresses):
    """Source-only independent formula/cache/XML inspection. No project DB."""
    from openpyxl import load_workbook
    addresses,coords=_coordinates(addresses)
    need_rows=sorted({r for r,c in coords.values()})
    external=validate_office_package(archive)
    if external["linked_content"]:raise ValueError("Workbook depends on external content; selected review held.")
    with archive.open("rb") as form_source,archive.open("rb") as cache_source:
        f=load_workbook(form_source,read_only=True,data_only=False,keep_links=False)
        v=load_workbook(cache_source,read_only=True,data_only=True,keep_links=False)
        try:
            if sheet not in f.sheetnames or sheet not in v.sheetnames:raise ValueError("Named source worksheet missing.")
            fw,vw=f[sheet],v[sheet]
            part=fw._worksheet_path
            with ZipFile(archive) as z:
                raw=ET.fromstring(z.read(part))
            native={}
            for node in raw.iter(NS+"c"):
                pos=node.get("r")
                if pos not in coords:continue
                if pos in native:raise ValueError("Duplicate native source cell.")
                native[pos]=node
            cells={}
            for fr,vr in zip(fw.iter_rows(min_row=min(need_rows),max_row=max(need_rows),max_col=max(c for r,c in coords.values())),
                             vw.iter_rows(min_row=min(need_rows),max_row=max(need_rows),max_col=max(c for r,c in coords.values()))):
                for fc,vc in zip(fr,vr):
                    pos=getattr(fc,"coordinate",None)
                    if pos not in coords:continue
                    node=native.get(pos)
                    if node is None or fc.value is None:raise ValueError("Missing native source cell "+pos)
                    formula=fc.value if fc.data_type=="f" else None
                    value=vc.value
                    if formula is None and value!=fc.value:
                        raise ValueError("Workbook literal value/cache differ: "+pos)
                    if type(value) not in (str,int,float,bool,type(None)) or type(fc.value) not in (str,int,float,bool,type(None)):
                        raise ValueError("Unsupported selected workbook cell type: "+pos)
                    raw_value=node.findtext(NS+"v")
                    if type(value) in (int,float):
                        if node.get("t","n")!="n" or raw_value is None:raise ValueError("Numeric literal lacks native encoding: "+pos)
                        dec=Decimal(raw_value)
                        if not dec.is_finite() or float(dec)!=float(value):raise ValueError("Native numeric value differs: "+pos)
                    else:raw_value=None
                    cells[pos]={"cell":pos,"value":value,"native_decimal":raw_value,"formula":formula,"authored_value":fc.value}
            if len(cells)!=len(addresses):raise ValueError("Not every selected source cell was confirmed.")
        finally:f.close();v.close()
    return {"part":part,"cells":cells}
