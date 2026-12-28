"""Bounded original DWG packet review; unit controls are synthetic, not accuracy proof."""
import copy,json
from pathlib import Path
import pytest
from src.engine.extractors.dwg_native_source import REVISION,CONTRACT,helper_capability,parse_source_packet

def fixture():
    return {'schema':1,'revision':REVISION,'status':'REVIEW_ONLY','dwg_version':'AC1032','mapped_handles':3,'type_prefix_held':0,'object_type_counts':{'18':1,'51':1,'42':1},'eligible_native_rows':1,'held_native_rows':0,'layer_refs_held':0,'layers':[{'handle':'10','native_type_code':51,'object_offset':10,'raw_merged_hex':'aabb','handle_bits':3,'name':'0'}],'rows':[{'handle':'ABC','native_type_code':18,'entity_kind':'CIRCLE','object_offset':40,'offset_basis':'DECOMPRESSED_ACDB_OBJECTS','raw_merged_hex':'aabbcc','handle_bits':10,'layer_handle':'10','owner_handle':'0','entity_mode':2,'invisible':False,'linetype_scale':1.0,'fields':{'center':[1,2,0],'radius':3,'normal':[0,0,1],'thickness':0}}]}

@pytest.mark.parametrize('fault',[None,'wrong_count','bad_hex','bad_handle','bad_basis','layer_name_missing','duplicate_offset','bad_field','wrong_revision','unqualified'])
def test_direct_source_packet_envelope(tmp_path,fault):
    x=fixture();row=x['rows'][0]
    if fault=='wrong_count':x['mapped_handles']=4
    elif fault=='bad_hex':row['raw_merged_hex']='abc'
    elif fault=='bad_handle':row['handle']='bogus'
    elif fault=='bad_basis':row['offset_basis']='FILE_BYTE'
    elif fault=='layer_name_missing':x['layers'][0].pop('name')
    elif fault=='duplicate_offset':x['layers'][0]['object_offset']=40
    elif fault=='bad_field':row['fields']['radius']=True
    elif fault=='wrong_revision':x['revision']='other'
    elif fault=='unqualified':x['dwg_version']='AC1015'
    p=tmp_path/'packet.json';p.write_text(json.dumps(x))
    if fault is None:assert parse_source_packet(p)==x
    else:
        with pytest.raises(ValueError):parse_source_packet(p)

def test_native_helper_capability_requires_exact_hash(tmp_path):
    helper=tmp_path/'serapeum-dwg-probe';helper.write_bytes(b'example');assert not helper_capability(helper,'a'*64)
    marker=tmp_path/'dwg-native-source-contract.json';marker.write_text(json.dumps({'schema':1,'revision':REVISION,'contract':CONTRACT,'helper_sha256':'a'*64}));assert helper_capability(helper,'a'*64);assert not helper_capability(helper,'b'*64)

def test_explicit_hold_packet_no_native_promotion(tmp_path):
    p=tmp_path/'packet.json';x={'schema':1,'revision':REVISION,'status':'HOLD','reason':'SOURCE_VERSION_OR_SECURITY_UNQUALIFIED','rows':[]};p.write_text(json.dumps(x));assert parse_source_packet(p)==x;x['rows']=[{'invalid':'data'}];p.write_text(json.dumps(x));
    with pytest.raises(ValueError):parse_source_packet(p)
