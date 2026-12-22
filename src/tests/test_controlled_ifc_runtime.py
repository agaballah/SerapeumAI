from pathlib import Path
import pytest
from scripts.stage_controlled_ifc_runtime import stage, IFC_DLLS, BOOST_DLLS, IFC_BOOST_COPIES


def prepare(tmp_path):
    i,b,p=(tmp_path/n for n in ("ifc","boost","package"))
    for root in (i,b,p): root.mkdir()
    for name in IFC_DLLS|IFC_BOOST_COPIES: (i/name).write_bytes(name.encode())
    for name in BOOST_DLLS: (b/name).write_bytes(name.encode())
    (p/"_ifcopenshell_wrapper.cp312-win_amd64.pyd").write_bytes(b"fixture")
    return i,b,p


def test_stage_exact_source_runtime(tmp_path):
    i,b,p=prepare(tmp_path)
    result=stage(i,b,p)
    assert result["count"]==34 and result["status"]=="STAGED_NOT_QUALIFIED"
    assert {f.name for f in p.glob("*.dll")}==IFC_DLLS|BOOST_DLLS


@pytest.mark.parametrize("defect",["changed","missing","unexpected"])
def test_source_runtime_rejects_before_copy(tmp_path,defect):
    i,b,p=prepare(tmp_path)
    if defect=="changed": (i/next(iter(IFC_BOOST_COPIES))).write_bytes(b"altered")
    elif defect=="missing": (i/next(iter(IFC_DLLS))).unlink()
    else: (b/"unrelated.dll").write_bytes(b"unrelated")
    with pytest.raises(ValueError):stage(i,b,p)
    assert not list(p.glob("*.dll"))
