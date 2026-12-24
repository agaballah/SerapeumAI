import copy
import struct
import pytest
from src.engine.extractors.mpp_native_resource_calendar import FIELDS,HASHES,validate_resource_calendar

def source(version=16):
    fields={};offset=0
    for name,(fid,width,cat) in FIELDS.items():
        if width==8:
            b=struct.pack("<d",10000.0 if name=="max_units" else 123.0 if name=="cost_per_use_raw" else 0.0)
        else:b=int(1 if name in ("uid","id") else 2).to_bytes(width,"little")
        m=bytearray(28);struct.pack_into("<H",m,4,offset);struct.pack_into("<i",m,12,205520896+fid);struct.pack_into("<HH",m,20,cat,width)
        fm={"map_offset":len(fields)*28,"field_id":205520896+fid,"category":cat,"size_bytes":width,"data_offset":offset,"block":0,"map_record_hex":m.hex()}
        fields[name]={"offset":offset,"bytes_hex":b.hex(),"field_map":fm,"secondary_field_map":copy.deepcopy(fm)}
        offset+=width
    r={"uid":"1","fixed_meta_offset":16,"fixed_meta_hex":bytes(37).hex(),"fixed_data_start":0,"fixed_data_end":offset,
       "var_meta_offset":24,"var_meta_hex":struct.pack("<iii",1,0,0).hex(),"fields":fields}
    cal={"uid":"3","base_uid":1,"resource_uid":1,"fixed_meta_offset":16,"fixed_meta_hex":bytes(10).hex(),
         "fixed_data_start":0,"fixed_data_end":12,"offset":0,"bytes_hex":struct.pack("<iii",*( (3,1,1) if version==14 else (1,1,3))).hex()}
    app=f"Microsoft.Project {version}.0";b=app.encode("ascii")+b"\0"
    return {"status":"MPP14_NATIVE_RESOURCE_CALENDAR_REVIEW_ONLY","application_source":app,"project_storage":"   114",
            "compobj_version_record_hex":(struct.pack("<i",len(b))+b).hex(),
            **{k:"a"*64 for k in HASHES+("compobj_sha256","calendar_meta_sha256","calendar_data_sha256")},
            "map_props_offset":28,"secondary_map_props_offset":4096,
            "row_count":1,"inactive_count":0,"held_count":0,"resources":[r],"calendar_meta_rows":1,"calendar_inactive_rows":0,"calendars":[cal]}

@pytest.mark.parametrize("version",[14,16])
def test_resource_raw_value_and_native_calendar_link(version):
    rows,cals=validate_resource_calendar(source(version))
    assert rows[0]["fields"]["max_units"]["decoded_source_observation"]["value"]=="1.0"
    assert rows[0]["fields"]["cost_per_use_raw"]["decoded_source_observation"]=={"status":"NATIVE_RAW_DOUBLE_REVIEW_ONLY","value":"123.0","unit":"unresolved_source_encoding"}
    assert cals[0]["resource_uid"]==1 and cals[0]["uid"]=="3"

@pytest.mark.parametrize("fault",["version","map","resource_uid","calendar_uid","calendar_offsets","missing_calendar","duplicate_calendar"])
def test_native_resource_calendar_fail_closed(fault):
    s=source()
    if fault=="version":s["application_source"]="Microsoft.Project 17.0"
    elif fault=="map":s["resources"][0]["fields"]["max_units"]["secondary_field_map"]["category"]=101
    elif fault=="resource_uid":s["resources"][0]["var_meta_hex"]=struct.pack("<iii",2,0,0).hex()
    elif fault=="calendar_uid":s["calendars"][0]["uid"]="4"
    elif fault=="calendar_offsets":s["calendars"][0]["fixed_data_end"]=24
    elif fault=="missing_calendar":s["calendars"]=[]
    elif fault=="duplicate_calendar":s["calendars"].append(copy.deepcopy(s["calendars"][0]))
    with pytest.raises(ValueError):validate_resource_calendar(s)
