import sys,struct
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts/native_readers'))
from rvt_wall_frame_source import decode_frames,LAYOUT,LINE
from rvt_compound_source import layout_for


def frames(year):
    width,cat,placement,cls,marker,magic,box,refs,hdr,sizeoff,ncls=LAYOUT[year]
    p=bytearray(256);n=bytearray(512);fmt='<I' if width==4 else '<Q';sformat='<i' if width==4 else '<q'
    struct.pack_into(fmt,p,0,900);struct.pack_into(sformat,p,cat,-2000011);struct.pack_into('<I',p,placement,0xffffef7f);struct.pack_into('<H',p,cls,777);p[marker:marker+8]=magic
    struct.pack_into('<6d',p,box,0,-.5,0,10,.5,9);struct.pack_into('<I',p,refs,2);struct.pack_into(fmt,p,refs+4,900);struct.pack_into(fmt,p,refs+4+width,901)
    struct.pack_into(fmt,n,0,900);struct.pack_into('<I',n,sizeoff,400);struct.pack_into('<H',n,ncls,777);header=layout_for(year)[0];n[hdr:hdr+len(header)]=header;struct.pack_into(fmt,n,hdr+len(header),900)
    n[180:184]=LINE;struct.pack_into('<8d',n,184,0,10,0,0,0,1,0,0)
    return p,n

@pytest.mark.parametrize('year',[2022,2024])
def test_source_frame_exact_layout_and_distinct_body_authority(year):
    p,n=frames(year);r=decode_frames(year,900,777,p,n)
    assert r['bbox_feet']==[0,-.5,0,10,.5,9] and r['source_reference_ids']==[900,901]
    assert r['source_line_endpoints_feet']==[[0,0,0],[10,0,0]] and r['line_source_span']==[180,248]
    assert not r['can_govern_quantity'] and r['body_status']=='JOINED_BODY_NOT_RECONSTRUCTED'
    assert bytes(n[180:248]).hex()==r['line_source_hex']
    n[270:338]=n[180:248]
    with pytest.raises(ValueError,match='Unique'):decode_frames(year,900,777,p,n)


def test_wrong_native_frame_identity_is_held():
    p,n=frames(2022);struct.pack_into('<I',n,0,901)
    with pytest.raises(ValueError,match='header hold'):decode_frames(2022,900,777,p,n)
