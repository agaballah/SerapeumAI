"""Source-native compound layer observations; no derived/quantity authority."""
import gzip
import random
import struct
import pytest
from scripts.native_readers.rvt_compound_source import (
    HEADER,TAG,U64_MAX,capture_windows,parse_type,capture_compound_layers)

def fixture(typ=42,mat=7):
    return HEADER+struct.pack("<Q",typ)+b"\x11"*30+TAG+struct.pack("<I",2)+struct.pack("<dQQI",.5,mat,U64_MAX,1)+b"\x00"*9+struct.pack("<dQQI",0.,U64_MAX,U64_MAX,100)+b"\x00"*9

def frame(b):
    return b"".join(b[i:i+64896]+(b"x"*353 if len(b[i:i+64896])==64896 else b"") for i in range(0,len(b),64896))

def test_checked_partition_windows_across_member_boundary():
    source=random.Random(42).randbytes(65500)+fixture()
    offset=65500
    raw=frame(gzip.compress(source[:offset+35])+gzip.compress(source[offset+35:]))
    windows,receipt=capture_windows(raw,[offset])
    assert bytes(windows[offset])==source[offset:]
    assert receipt["crc_verified_members"]==2
    x=parse_type(windows[offset],42,offset,{7:"Glass"},{42,7})
    assert [r["material_element_id"] for r in x["rows"]]==[7,None]
    assert x["rows"][1]["material_resolution"]=="BY_CATEGORY_UNRESOLVED"
    assert x["rows"][0]["width_feet"]==.5
    corrupted=bytearray(raw);corrupted[-8]^=1
    with pytest.raises((ValueError,struct.error),match="CRC|size"):capture_windows(bytes(corrupted),[offset])

def test_source_type_mismatch_and_unknown_material_held():
    b=fixture()
    with pytest.raises(ValueError,match="identity"):parse_type(b,43,0,{7:"Glass"},{42,7})
    with pytest.raises(ValueError,match="absent"):parse_type(b,42,0,{8:"Glass"},{42,8})
    with pytest.raises(ValueError,match="ambiguous"):parse_type(b+TAG+b[54:],42,0,{7:"Glass"},{42,7})

def test_native_type_links_require_confirmation_and_matching_count():
    def wall(id_,confirmed,n):
        return {"id":id_,"class_name":"Wall","fields":[{"name":"m_type_id","id":42},{"name":"m_wall_layers","len":n},{"name":"m_wall_type_confirmed","value":confirmed}]}
    class Reader:
        version=2024
        def read_stream(self,stream):return gzip.compress(fixture())
    elements=[{"id":7,"class_name":"Material","typed":{"name":"Glass"}},wall(1,True,2),wall(2,True,2),wall(3,False,2),wall(4,True,1)]
    pr={"1":{"value_sources":[{"reader":"wall_type_layers","rule":"agreeing","parts":[{"element_id":42,"stream":"Partitions/1","offset":0}]}]}}
    x=capture_compound_layers(Reader(),elements,pr,[1,2,3,4,7,42])
    assert x["recovered_types"]==1 and x["eligible_walls"]==3
    assert [v["element_id"] for v in x["links"]]==[1,2]
    assert [v["link_evidence"] for v in x["links"]]==["READER_VALUE_SOURCE","CONFIRMED_NATIVE_TYPE_ID_AND_LAYER_COUNT"]
    assert x["types"][0]["use"]=="NATIVE_COMPOUND_LAYER_REVIEW_ONLY"

def test_category_discovery_and_copy_conflict_no_guess():
    from scripts.native_readers.rvt_compound_source import CATEGORY_FRAME,discover_type_and_category_frames
    cat=-2000011
    frame_bytes=struct.pack("<q",cat)+CATEGORY_FRAME+struct.pack("<Q",7)
    raw=gzip.compress(frame_bytes[:17])+gzip.compress(frame_bytes[17:]+fixture())
    wins,rows,receipt=discover_type_and_category_frames(raw,{42},{cat})
    assert rows[0]["bytes_hex"]==frame_bytes.hex() and rows[0]["material_id_raw"]==7
    assert list(wins)==[36]
    class Reader:
        version=2024
        def stream_names(self):return ["Partitions/1","Partitions/2"]
        def read_stream(self,stream):
            return gzip.compress(fixture()+frame_bytes if stream.endswith("1") else struct.pack("<q",cat)+CATEGORY_FRAME+struct.pack("<Q",U64_MAX))
    wall={"id":1,"class_name":"Wall","fields":[{"name":"m_builtinCategory","value":cat},{"name":"m_type_id","id":42},{"name":"m_wall_layers","len":2},{"name":"m_wall_type_confirmed","value":True}]}
    x=capture_compound_layers(Reader(),[wall,{"id":7,"class_name":"Material","typed":{"name":"Glass"}}],{},[1,7,42],[{"id":42,"class_name":"BasicWallType"}])
    assert x["recovered_wall_links"]==1
    assert x["categories"][0]["status"]=="UNRESOLVED"
    assert x["links"][0]["category_material"] is None
    assert len(x["categories"][0]["source_copies"])==2


def test_zero_width_native_rows_retained_only_for_exact_host_provenance():
    class Reader:
        version=2024
        def read_stream(self,stream):return gzip.compress(fixture())
    def wall(id_):
        return {"id":id_,"class_name":"Wall","fields":[{"name":"m_type_id","id":42},{"name":"m_wall_layers","len":1},{"name":"m_wall_type_confirmed","value":True}]}
    elements=[{"id":7,"class_name":"Material","typed":{"name":"Glass"}},wall(1),wall(2)]
    pr={"1":{"value_sources":[{"reader":"wall_type_layers","rule":"agreeing","parts":[{"element_id":42,"stream":"Partitions/1","offset":0}]}]}}
    x=capture_compound_layers(Reader(),elements,pr,[1,2,7,42])
    link,=x["links"]
    assert link["element_id"]==1 and link["layer_count"]==2
    assert link["reader_geometry_layer_count"]==1 and link["zero_width_source_rows"]==1
    assert link["count_bridge"]=="READER_GEOMETRY_EXCLUDES_ZERO_WIDTH"
    assert x["types"][0]["rows"][1]["width_feet"]==0


@pytest.mark.parametrize("version",[2022,2024,2025,2026,2027])
def test_exact_release_tag_and_stride(version):
    from scripts.native_readers.rvt_compound_source import layout_for
    h,tag,stride,wide=layout_for(version)
    ident=struct.pack("<Q",42) if wide else struct.pack("<II",42,99)
    def row(width,material,fn):
        a=bytearray(stride)
        if wide:
            struct.pack_into("<dQQI",a,0,width,material,U64_MAX,fn)
            if stride==41:struct.pack_into("<I",a,28,fn)
        else:
            struct.pack_into("<dI",a,0,width,fn)
            struct.pack_into("<II",a,16,material,2**32-1)
        return bytes(a)
    b=h+ident+b"\x11"*30+tag+struct.pack("<I",2)+row(.5,7,1)+row(0,7,100)
    v=parse_type(b,42,0,{7:"Glass"},{42,7},version)
    assert v["record_stride_bytes"]==stride
    assert v["revit_year"]==version and v["element_id_width_bytes"]==(8 if wide else 4)
    assert [x["width_feet"] for x in v["rows"]]==[.5,0]
    if version!=2024:
        with pytest.raises(ValueError):parse_type(b,42,0,{7:"Glass"},{42,7},2024)
    if stride==41:
        broken=bytearray(b);struct.pack_into("<I",broken,len(b)-2*stride+28,3)
        with pytest.raises(ValueError):parse_type(broken,42,0,{7:"Glass"},{42,7},version)


def test_2026_and_2027_zero_width_secondary_field_999_retained():
    from scripts.native_readers.rvt_compound_source import layout_for
    for version in (2026,2027):
        h,tag,stride,wide=layout_for(version)
        a=bytearray(stride)
        struct.pack_into("<dQQII",a,0,0.,7,U64_MAX,100,999)
        b=h+struct.pack("<Q",42)+b"\x11"*30+tag+struct.pack("<I",1)+a
        v=parse_type(b,42,0,{7:"Membrane"},{42,7},version)
        assert v["rows"][0]["function_code"]==100 and v["rows"][0]["secondary_function_raw"]==999
