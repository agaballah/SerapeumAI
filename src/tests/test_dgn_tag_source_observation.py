import struct
from types import SimpleNamespace as NS
from src.document_processing.ezdgn_reader import _v8_tag_value,_v8_tag_set


def source():
    def dep(app,kind,root):
        n=24 if kind==2 else 56
        p=bytearray(n)
        struct.pack_into("<HHH",p,0,(n//2-1)|0x1000,0x56d0,app)
        p[9]=kind;struct.pack_into("<H",p,10,1)
        struct.pack_into("<Q",p,12 if kind==2 else 20,root)
        return bytes(p)
    b=bytearray(324)
    struct.pack_into("<HH",b,0xd0,2,3)
    struct.pack_into("<I",b,0x138,4)
    struct.pack_into("<i",b,320,12)
    a,c=dep(0x2717,2,110),dep(0x2710,10,107)
    raw=NS(element_type=37,primary_bytes=bytes(b),raw_bytes=bytes(b)+a+c)
    ent=NS(raw=raw,common=NS(element_id=201),linkages=[NS(complete=True,offset=0,raw_bytes=a),NS(complete=True,offset=len(a),raw_bytes=c)])
    sets={110:[{"name":"Trees","record_id":"tagset:1","definitions":[{"tag_index":2,"type":3,"name":"Count"}]}]}
    return ent,sets


def test_tag_integer_value_and_exact_reference_spans():
    e,s=source();r=_v8_tag_value(e,s,{107:1})
    assert r["status"]=="SOURCE_TAG_VALUE_REVIEW_ONLY" and r["value"]==12 and r["tag_name"]=="Count"
    for name,n in (("set_id_source_span",110),("target_id_source_span",107)):
        a,b=r[name];assert struct.unpack("<Q",e.raw.raw_bytes[a:b])[0]==n
    assert not r["can_govern_quantity"]
    assert _v8_tag_value(e,s,{107:2})["status"]=="TAG_VALUE_HELD"
    assert _v8_tag_value(e,{}, {107:1})["status"]=="TAG_VALUE_HELD"
    e.linkages.append(e.linkages[0])
    assert _v8_tag_value(e,s,{107:1})["status"]=="TAG_VALUE_HELD"


def test_tag_value_length_and_non_tag_magic_hold():
    e,s=source();b=bytearray(e.raw.primary_bytes)
    struct.pack_into("<I",b,0x138,9999);e.raw.primary_bytes=bytes(b)
    assert _v8_tag_value(e,s,{107:1})["reason"]=="TAG_VALUE_LENGTH_INVALID"
    assert _v8_tag_set(NS(element_type=39,primary_bytes=b"0"*100)) is None


def test_tag_root9_sentinel_is_not_an_attached_target():
    e,s=source()
    q=bytearray(e.linkages[1].raw_bytes);q[9]=9
    struct.pack_into("<Q",q,20,2**64-1)
    e.linkages[1].raw_bytes=bytes(q)
    e.raw.raw_bytes=e.raw.primary_bytes+e.linkages[0].raw_bytes+bytes(q)
    r=_v8_tag_value(e,s,{})
    assert r["status"]=="SOURCE_TAG_VALUE_TARGET_SENTINEL_REVIEW_ONLY"
    assert r["target_element_id"] is None and r["source_tag_element_id"]==201
    assert r["target_root_raw"]==2**64-1


def test_disk_staging_failure_cannot_persist_partial_inventory():
    import pytest
    from pathlib import Path
    ezdgn=pytest.importorskip("ezdgn")
    from src.engine.extractors.dgn_extractor import DGNExtractor
    source=Path(ezdgn.__file__).parent/"_data"/"seed_2d.dgn"
    class FailingSpool(list):
        def append(self,row):
            if len(self)==1:raise ValueError("DGN test staging limit")
            super().append(row)
    spool=FailingSpool()
    result=DGNExtractor().extract(str(source),{"run_id":"test","dgn_record_spool":spool})
    assert len(spool)==1  # internal spool was partly filled, never published
    assert not result.records and result.metadata["partial"]
    assert "DGN test staging limit" in result.metadata["native_ezdgn"]["decoded_record_hold"]


def test_named_tag_set_escaped_ascii_explicit_length():
    definition=b"Count\0"+struct.pack("<H",2)+b"\0"+struct.pack("<H",3)+b"\0"*5+struct.pack("<i",0)
    primary=bytearray(60)+definition
    primary[40:44]=b"teSt";struct.pack_into("<I",primary,52,len(definition))
    name=b"\xff\xfe\x01\x00"+b"Tree"
    link=bytearray(24);struct.pack_into("<HHII",link,0,0x100b,0x56d2,1,len(name));link[12:12+len(name)]=name
    raw=NS(element_type=39,element_id=110,primary_bytes=bytes(primary),attribute_bytes=bytes(link))
    r=_v8_tag_set(raw);assert r["status"]=="SOURCE_TAG_SET_REVIEW_ONLY" and r["name"]=="Tree"
    a,b=r["name_source_span"];assert (raw.primary_bytes+raw.attribute_bytes)[a:b]==b"Tree"
    assert r["name_encoding"]=="ESCAPED_ASCII_MARKER"
