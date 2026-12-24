"""Measured 2024 native site source framing and explicit fail-closed projection."""
import gzip
import hashlib
import math
import struct
import zlib
import numpy as np
import pytest
from scripts.native_readers.rvt_site_source import (USE,MATRIX_MARKS,SITE_ANGLE_MARK,SITE_LAYOUTS,read_site_record_groups,decode_active_site)
from src.engine.extractors.rvt_site_review import project_rvt_review_points


def record(id_,body):
    return struct.pack("<QII",id_,0,len(body))+body+struct.pack("<I",len(body))


def fixture(version=2024,angle_prefix=None):
    angle=math.radians(40.);c=math.cos(angle);s=math.sin(angle)
    ids={1:"ActiveGeoLocationTrackingElement",2:"GeoLocation",3:"GeoSite"}
    seg,check,tags,mtag,atag,_=SITE_LAYOUTS[version]
    t=bytearray(121);struct.pack_into("<H",t,0,tags[ids[1]]);struct.pack_into("<Q",t,38,1);struct.pack_into("<QQ",t,105,2,2)
    l=bytearray(300);struct.pack_into("<H",l,0,tags[ids[2]]);struct.pack_into("<Q",l,40,2);mark=bytes.fromhex("01000000ffffffff")+struct.pack("<H",mtag);l[150:150+len(mark)]=mark
    struct.pack_into("<12dQ",l,150+len(mark),c,s,0,-s,c,0,0,0,1,3,4,5,3)
    g=bytearray(180);struct.pack_into("<H",g,0,tags[ids[3]]);struct.pack_into("<Q",g,38,3)
    marker=b"\xff"*4+struct.pack("<H",atag)+b"\xff"*16
    if version==2027:marker+=angle_prefix if angle_prefix is not None else b"\xff"*4+b"\x57\x06"
    g[105:105+len(marker)]=marker
    struct.pack_into("<dd",g,105+len(marker),0.5,0.2)
    data=b"".join(record(i,b) for i,b in zip(ids,(t,l,g)))
    comp=gzip.compress(data);size=len(comp)+8
    raw=struct.pack("<HIIIIQ",seg,4,3,size,len(t)+len(l)+len(g),102)+comp+struct.pack("<HI",check,size)
    return raw,ids


def test_source_site_records_and_nonzero_shared_translation():
    raw,ids=fixture();rows,r=read_site_record_groups(raw,"Partitions/1",ids);assert len(rows)==3 and r["crc_verified_members"]==1
    site=decode_active_site(rows,ids)
    assert site["active_geo_location_id"]==2 and site["geo_site_id"]==3
    assert site["internal_x_axis_turn_degrees"]==pytest.approx(40)
    assert site["can_govern_absolute_placement"] is False
    assert site["source_fields"]["tracker_ids"]["body_offset"]==105
    point=project_rvt_review_points([[0,0,0]],site,{"rotation":np.eye(3).tolist(),"origin_m":[0,0,0]})
    assert point[0]==pytest.approx(np.array(site["internal_origin_in_shared_feet"])*.3048)
    with pytest.raises(ValueError,match="identity"):project_rvt_review_points([[0,0,0]],site,{"rotation":site["shared_to_internal_matrix"],"origin_m":[0,0,0]})
    altered=dict(site,shared_to_internal_origin_feet=[0,0,0])
    with pytest.raises(ValueError,match="differ"):project_rvt_review_points([[0,0,0]],altered,{"rotation":np.eye(3).tolist(),"origin_m":[0,0,0]})


def test_source_site_crc_and_conflicting_copy_held():
    raw,ids=fixture();bad=bytearray(raw);bad[-14]^=1
    with pytest.raises((ValueError,zlib.error)):read_site_record_groups(bytes(bad),"Partitions/1",ids)
    rows,_=read_site_record_groups(raw,"Partitions/1",ids)
    with pytest.raises(ValueError,match="copies disagree"):decode_active_site(rows+[dict(rows[1],body_sha256="different")],ids)
    with pytest.raises(ValueError,match="coverage incomplete"):decode_active_site(rows[:2],ids)


@pytest.mark.parametrize("version,prefix",[(2025,None),(2026,None),(2027,b"\0"*4),(2027,b"\xff"*4+b"\x57\x06")])
def test_release_specific_source_frame_and_site_prefix(version,prefix):
    raw,ids=fixture(version,prefix)
    rows,_=read_site_record_groups(raw,"Partitions/0",ids,version)
    site=decode_active_site(rows,ids,version)
    assert site["source_layout_revit_year"]==version and site["latitude_radians"]==.5 and site["longitude_radians"]==.2
    assert site["shared_to_internal_origin_feet"]==[3.,4.,5.]
    assert site["internal_x_axis_turn_degrees"]==pytest.approx(40)
    assert not site["can_govern_absolute_placement"]
    with pytest.raises(ValueError):read_site_record_groups(raw,"Partitions/0",ids,2024)


def test_2027_unknown_optional_object_prefix_holds():
    raw,ids=fixture(2027,b"\xff"*4+b"\x58\x06")
    rows,_=read_site_record_groups(raw,"Partitions/0",ids,2027)
    with pytest.raises(ValueError,match="prefix"):decode_active_site(rows,ids,2027)
