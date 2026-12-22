"""Stage source-built IFC Windows DLLs next to the Python extension.

All names are the exact CMake/Boost installation outputs observed in run
51068865457. No PATH search, external runtime DLL copying, or wheel fallback.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

SCHEMAS=("ifc2x3","ifc4","ifc4x1","ifc4x2","ifc4x3","ifc4x3_tc1","ifc4x3_add1","ifc4x3_add2")
IFC_DLLS={"ifcopenshell_"+name+".dll" for name in
          ("plugin","parse","geometry","geometry_kernel_passthrough",
           "geometry_ttl","geometry_obj","geometry_ifcview")}
IFC_DLLS |= {"ifcopenshell_"+family+"_"+schema+".dll"
             for family in ("parse_schema","geometry_mapping","document_xml") for schema in SCHEMAS}
BOOST_DLLS={"boost_"+name+"-vc143-mt-x64-1_92.dll" for name in ("container","program_options","regex")}
IFC_BOOST_COPIES=BOOST_DLLS-{"boost_regex-vc143-mt-x64-1_92.dll"}

def digest(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def files(root):
    if not root.is_dir() or root.is_symlink():raise ValueError(f"Missing native root: {root}")
    result={}
    for p in root.glob("*.dll"):
        if not p.is_file() or p.is_symlink() or p.name.casefold() in result:
            raise ValueError(f"Unsafe native output: {p}")
        result[p.name.casefold()]=p
    return result

def stage(ifc_bin,boost_bin,package):
    ifc=files(ifc_bin);boost=files(boost_bin)
    if set(ifc)!=IFC_DLLS|IFC_BOOST_COPIES or set(boost)!=BOOST_DLLS:
        raise ValueError(f"Unexpected source-produced DLL set: IFC {sorted(set(ifc)^(IFC_DLLS|IFC_BOOST_COPIES))}, Boost {sorted(set(boost)^BOOST_DLLS)}")
    if files(package):
        raise ValueError("Expected fresh source Python package without native dependency DLLs")
    wrapper=list(package.glob("_ifcopenshell_wrapper*.pyd"))
    if len(wrapper)!=1 or not wrapper[0].is_file() or wrapper[0].is_symlink():
        raise ValueError("Missing fresh source-built Python extension")
    for name in IFC_BOOST_COPIES:
        if digest(ifc[name])!=digest(boost[name]):raise ValueError(f"Different Boost copy: {name}")
    rows=[]
    for family,root,names in (("ifc",ifc,IFC_DLLS),("boost",boost,BOOST_DLLS)):
        for name in sorted(names):
            origin=root[name];dst=package/name
            if dst.exists():raise ValueError(f"Unexpected staging collision: {name}")
            shutil.copy2(origin,dst)
            h=digest(origin)
            if digest(dst)!=h or dst.stat().st_size!=origin.stat().st_size:
                raise ValueError(f"Copy mismatch: {name}")
            rows.append({"path":"ifcopenshell/"+name,"origin":family+"/bin/"+origin.name,
                         "sha256":h,"bytes":origin.stat().st_size})
    if set(files(package))!=IFC_DLLS|BOOST_DLLS:raise ValueError("Incomplete native stage")
    return {"status":"STAGED_NOT_QUALIFIED","count":len(rows),"libraries":rows,
            "scope":"Exact observed source-produced IFC and Boost DLLs; isolated import and all parity still required"}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("ifc_bin","boost_bin","package","receipt"):p.add_argument(name,type=Path)
    args=p.parse_args()
    result=stage(args.ifc_bin,args.boost_bin,args.package)
    args.receipt.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print("Staged source-produced native libraries:",result["count"])
