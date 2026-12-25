"""Literal native dependency layout tests, independent of XML exports."""
import copy
import struct
import pytest
from src.engine.extractors.mpp_native_relations import validate_relations


def receipt(version=16, flag=0):
    meta=struct.pack("<H2xiH",flag,0,221)
    prefix=struct.pack("<iiiH",12,4,6,1)
    data=prefix+(struct.pack("<Hi",7,-14400) if version==14 else struct.pack("<iH",-14400,7))
    row=dict(uid="12",meta_offset=16,meta_hex=meta.hex(),data_offset=0,data_hex=data.hex(),
             deleted_flag_raw=flag,predecessor_uid=4,successor_uid=6,relation_type_code=1,
             lag_raw=-14400,lag_unit_code=7)
    return dict(status="MPP_NATIVE_RELATION_SOURCE_REVIEW_ONLY",application_version=version,
                compobj_sha256="a"*64,meta_sha256="b"*64,data_sha256="c"*64,
                meta_count=1,data_count=1,rows=[row])


@pytest.mark.parametrize("version",[14,15,16])
def test_native_version_and_signed_lag(version):
    r=receipt(version)
    assert validate_relations(r)==r["rows"]


def test_deleted_source_is_not_silently_removed():
    r=receipt(flag=2)
    assert validate_relations(r)[0]["deleted_flag_raw"]==2


@pytest.mark.parametrize("field,value",[("lag_raw",14400),("predecessor_uid",7),("data_offset",20),("meta_offset",17),("uid","13")])
def test_native_value_or_location_corruption(field,value):
    r=receipt();r["rows"][0][field]=value
    with pytest.raises(ValueError):validate_relations(r)


def test_duplicate_active_row_and_unknown_version_rejected():
    r=receipt();row=copy.deepcopy(r["rows"][0]);row["meta_offset"]=26;r["rows"].append(row);r["meta_count"]=2
    with pytest.raises(ValueError):validate_relations(r)
    with pytest.raises(ValueError):validate_relations(receipt(12))
