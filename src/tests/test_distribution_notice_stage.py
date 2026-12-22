from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from scripts.stage_distribution_notices import stage


def make_dist(root,name,license_files,declared=()):
    meta=Message()
    meta["Name"]=name
    meta["Version"]="1.0"
    meta["License-Expression"]="MIT"
    for x in declared: meta["License-File"]=x
    paths=[Path(f"{name}/module.py"),Path(f"{name}-1.0.dist-info/METADATA")]
    for f in license_files:paths.append(Path(f"{name}-1.0.dist-info/licenses/{f}"))
    for path in paths:
        target=root/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(str(path),encoding="utf-8")
    return SimpleNamespace(metadata=meta,version="1.0",files=paths,locate_file=lambda p:root/p)


def test_notice_selection_uses_actual_toc_and_reports_missing(tmp_path):
    root=tmp_path/"site-packages";root.mkdir()
    observed=make_dist(root,"observed",["LICENSE","nested/NOTICE"],["LICENSE","nested/NOTICE"])
    omitted=make_dist(root,"builder-only",["LICENSE"])
    missing=make_dist(root,"sidecar",[],["LICENSE"])
    pyinstaller=make_dist(root,"pyinstaller",["COPYING.txt"])
    build=tmp_path/"build";build.mkdir()
    (build/"Analysis-00.toc").write_text(repr([
        ("observed.module",str(root/"observed/module.py"),"PYMODULE"),
        ("missing",str(root/"unknown.py"),"PYMODULE")]))
    (tmp_path/"LICENSE.txt").write_text("Python notice")
    doc=stage(build,tmp_path,tmp_path/"out",tmp_path/"receipt.json",
              builder=[observed,omitted,pyinstaller],sidecar=[missing],python_root=tmp_path)
    assert {x["name"] for x in doc["distributions"]}=={"observed","pyinstaller","sidecar"}
    assert len(doc["missing_notice_or_declaration"])==1
    assert doc["missing_notice_or_declaration"][0]["name"]=="sidecar"
    assert doc["unmapped_analysis_inputs"]==["unknown.py"]
    assert doc["python_notice"]
    assert (tmp_path/"out/frozen-app/observed-1.0/observed-1.0.dist-info/licenses/nested/NOTICE").is_file()


def test_ifc_core_notice_is_separate_and_hash_checked(tmp_path):
    import shutil
    from scripts.stage_distribution_notices import stage
    from pathlib import Path
    root=tmp_path/"site-packages"; root.mkdir()
    ifc=make_dist(root,"ifcopenshell",[])
    ifc.version="0.8.5"
    build=tmp_path/"build"; build.mkdir()
    (build/"Analysis-00.toc").write_text("[]")
    target=tmp_path/"third_party"/"IfcOpenShell-0.8.5"
    shutil.copytree(Path(__file__).resolve().parents[2]/"packaging"/"third_party"/"IfcOpenShell-0.8.5",target)
    result=stage(build,tmp_path,tmp_path/"out",tmp_path/"receipt.json",builder=[],sidecar=[ifc],python_root=tmp_path)
    assert not result["missing_notice_or_declaration"]
    assert len(result["distributions"][0]["verified_separate_core_notices"])==2
    assert result["distributions"][0]["corresponding_source_status"]=="OPEN"
    (target/"COPYING").write_text("changed")
    result=stage(build,tmp_path,tmp_path/"out2",tmp_path/"receipt2.json",builder=[],sidecar=[ifc],python_root=tmp_path)
    assert len(result["missing_notice_or_declaration"])==1
