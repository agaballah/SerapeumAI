import copy
import struct
import pytest
from src.engine.extractors.mpp_native_assignments import FIELDS,HASHES,validate_assignments

def receipt():
    fields={};offset=0
    for name,(fid,width,cat) in FIELDS.items():
        value=struct.pack('<d',0.0 if name!='work' else 60000.0) if width==8 else struct.pack('<i',4 if name=='uid' else 1)
        m=bytearray(28);struct.pack_into('<H',m,4,offset);struct.pack_into('<i',m,12,255852544+fid);struct.pack_into('<HH',m,20,cat,width)
        record={"map_offset":28*len(fields),"field_id":255852544+fid,"category":cat,"size_bytes":width,"data_offset":offset,"block":0,"map_record_hex":m.hex()}
        fields[name]={"offset":offset,"bytes_hex":value.hex(),"field_map":record,"secondary_field_map":copy.deepcopy(record)}
        offset+=width
    assert offset<=110
    vm=struct.pack('<iii',4,0,0)
    row={"uid":"4","fixed_meta_offset":16,"fixed_meta_hex":bytes(34).hex(),"fixed_data_start":0,
         "var_meta_offset":24,"var_meta_hex":vm.hex(),"fields":fields}
    return {"status":"MPP14_NATIVE_ASSIGNMENTS_REVIEW_ONLY","project_storage":"   114",
            **{k:'a'*64 for k in HASHES},"map_props_offset":28,"secondary_map_props_offset":4096,
            "row_count":1,"inactive_count":0,"held_count":0,"assignments":[row]}

def test_explicit_zero_not_missing_and_raw_units():
    r=validate_assignments(receipt())[0]["fields"]
    assert r["actual_work"]["decoded_source_observation"]["value"]=="0.0"
    assert r["work"]["decoded_source_observation"]["value"]=="60.0"
    assert r["actual_cost"]["decoded_source_observation"]["value"]=="0.0"
    assert r["uid"]["decoded_source_observation"]["value"]==4
    assert r["start"]["decoded_source_observation"]["value"] is None

@pytest.mark.parametrize('defect',["wrong_count","duplicate","offset","map","uid","inactive","variable_uid"])
def test_assignment_evidence_fails_closed(defect):
    r=receipt();row=r["assignments"][0]
    if defect=="wrong_count":r["held_count"]=1
    elif defect=="duplicate":r["row_count"]=2;r["assignments"].append(copy.deepcopy(row))
    elif defect=="offset":row["fields"]["work"]["offset"]=100
    elif defect=="map":row["fields"]["work"]["secondary_field_map"]["category"]=103
    elif defect=="uid":row["fields"]["uid"]["bytes_hex"]=struct.pack('<i',7).hex()
    elif defect=="inactive":row["fixed_meta_hex"]="01"+"00"*33
    elif defect=="variable_uid":row["var_meta_hex"]=struct.pack('<iii',9,0,0).hex()
    with pytest.raises(ValueError):validate_assignments(r)

def test_zero_assignments_and_no_false_rows():
    r=receipt();r["assignments"]=[];r["row_count"]=0
    assert validate_assignments(r)==[]

def test_metadata_points_to_later_fixed_slot_and_preserves_spare_bytes():
    r=receipt();row=r["assignments"][0]
    row["fixed_data_start"]=110
    m=bytearray(34);struct.pack_into("<i",m,4,110);row["fixed_meta_hex"]=m.hex()
    for obs in row["fields"].values():obs["offset"]+=110
    r.update(data_slot_count=2,metadata_data_offsets=[110],unreferenced_data_slots=[{"offset":0,"bytes_hex":"ff"*110}])
    assert validate_assignments(r)[0]["uid"]=="4"
    assert len(r["unreferenced_data_slots"])==1

@pytest.mark.parametrize("defect",["missing","duplicate","wrong_location","wrong_size","incomplete_contract","wrong_index"])
def test_spare_slot_inventory_fails_closed(defect):
    r=receipt();r.update(data_slot_count=2,metadata_data_offsets=[0],unreferenced_data_slots=[{"offset":110,"bytes_hex":"00"*110}])
    if defect=="missing":r["unreferenced_data_slots"]=[]
    elif defect=="duplicate":r["unreferenced_data_slots"]*=2
    elif defect=="wrong_location":r["unreferenced_data_slots"][0]["offset"]=0
    elif defect=="wrong_size":r["unreferenced_data_slots"][0]["bytes_hex"]="00"
    elif defect=="incomplete_contract":del r["metadata_data_offsets"]
    elif defect=="wrong_index":
        r["metadata_data_offsets"]=[110];r["unreferenced_data_slots"][0]["offset"]=0
    with pytest.raises(ValueError):validate_assignments(r)

def test_only_specific_layout_holds_are_upgraded_once(monkeypatch):
    from src.engine.extractors import mpxj_wrapper as wrap
    monkeypatch.setattr(wrap,"helper_paths",lambda:("java","classes","lib"))
    old={"coverage_holds":["Native assignment fields unavailable: IllegalArgumentException: Assignment stream layout unresolved"]}
    assert wrap.retry_mpp(old)
    assert not wrap.retry_mpp(dict(old,mpp_source_layout_contract=2))
    assert wrap.retry_mpp({"coverage_holds":["Native relation fields unavailable: IllegalArgumentException: Duplicate active relation offset"]})
    assert not wrap.retry_mpp({"coverage_holds":["Native assignment fields unavailable: IllegalArgumentException: MPP14 assignment layout required"]})
    assert not wrap.retry_mpp({})
    monkeypatch.setattr(wrap,"helper_paths",lambda:None)
    assert not wrap.retry_mpp(old)
