from types import SimpleNamespace as S
import struct
from src.document_processing.ezdgn_reader import _v8_level_entry, _v8_element_level_binding


def _link(field, payload):
    n=12+len(payload);n+=n%2
    b=bytearray(n)
    struct.pack_into("<HHII",b,0,n//2-1,0x56d2,field,len(payload))
    b[12:12+len(payload)]=payload
    return bytes(b)


def _entry(level_id=64, number=0, name="Default", name_payload=None, extra=b""):
    b=bytearray(240)
    struct.pack_into("<I",b,8,120)
    struct.pack_into("<I",b,12,1)
    struct.pack_into("<III",b,0x20,level_id,0xffffffff,0x026f0003)
    struct.pack_into("<iII",b,0x40,-3,2,1)
    struct.pack_into("<I",b,0x5c,number)
    payload=name.encode("ascii") if name_payload is None else name_payload
    full=bytes(b)+_link(1,payload)+extra
    raw=S(element_type=95,primary_bytes=bytes(b),raw_bytes=full)
    info=S(level_id=level_id,number=number,name=name,line_style=-3,line_weight=2,color_index=1)
    return raw,info


def _element(level, parsed=None):
    b=bytearray(16);struct.pack_into("<I",b,12,level)
    return S(raw=S(primary_bytes=bytes(b),level=level),common=S(level=level if parsed is None else parsed))


def test_level_id_number_distinct_and_description_and_raw_symbol_fields():
    raw,decoded=_entry(name="Default",extra=_link(2,b"\xff\xfe\x01\x00description"))
    row=_v8_level_entry(raw,decoded)
    assert row["status"]=="SOURCE_LEVEL_ENTRY_REVIEW_ONLY"
    assert row["level_id"]==64 and row["level_number"]==0
    assert row["parent_id_raw"]==0xffffffff and row["line_style_raw"]==-3
    assert row["description"]=="description" and row["level_name"]=="Default"
    assert bytes.fromhex(row["name_payload_hex"])==raw.raw_bytes[slice(*row["name_payload_span"])]
    assert bytes.fromhex(row["description_payload_hex"])==raw.raw_bytes[slice(*row["description_payload_span"])]
    assert not row["can_govern_visibility"] and not row["can_govern_measurement"]
    row["record_id"]="raw:1"
    assert _v8_element_level_binding(_element(64),{64:[row]})["level_record_id"]=="raw:1"
    assert _v8_element_level_binding(_element(0),{64:[row]})["status"]=="SOURCE_LEVEL_BINDING_HELD"
    assert _v8_element_level_binding(_element(64,parsed=0),{64:[row]})["reason"]=="LEVEL_REFERENCE_READER_SOURCE_MISMATCH"
    assert _v8_element_level_binding(_element(64),{64:[row,row]})["reason"]=="LEVEL_ENTRY_UNRESOLVED_OR_AMBIGUOUS"


def test_invalid_or_ambiguous_source_never_governs_level_binding():
    for raw,decoded in (_entry(extra=_link(1,b"Second")),_entry(name_payload=b"\xff\xfe\x02\x00test"),_entry(name_payload=b"\x81"),_entry(extra=b"\xff\x00"),_entry(name_payload=b"\xff\xfd\x31")):
        row=_v8_level_entry(raw,decoded)
        assert row["status"]=="SOURCE_LEVEL_ENTRY_HELD"
        assert row["level_id"]==64
        assert _v8_element_level_binding(_element(64),{64:[row]})["reason"]=="LEVEL_ENTRY_SOURCE_HELD"
    raw,decoded=_entry();decoded=S(**{**vars(decoded),"number":17})
    assert _v8_level_entry(raw,decoded)["reason"]=="LEVEL_READER_SOURCE_MISMATCH"
    raw,decoded=_entry(name="Arabic",name_payload=b"\xff\xfd"+"Arabic".encode("utf-16le"))
    assert _v8_level_entry(raw,decoded)["level_name"]=="Arabic"
    raw,decoded=_entry()
    raw.primary_bytes=raw.primary_bytes[:64]
    row=_v8_level_entry(raw,decoded)
    assert row["level_id"]==64 and row["status"]=="SOURCE_LEVEL_ENTRY_HELD"


def test_104_byte_level_identity_retained_but_symbology_held():
    raw,decoded=_entry()
    b=bytearray(raw.primary_bytes[:104]);struct.pack_into("<I",b,8,52)
    raw=S(element_type=95,primary_bytes=bytes(b),raw_bytes=bytes(b)+_link(1,b"\xff\xfd"+"Default".encode("utf-16le")))
    r=_v8_level_entry(raw,decoded)
    assert r["status"]=="SOURCE_LEVEL_ENTRY_REVIEW_ONLY" and r["level_id"]==64 and r["level_number"]==0
    assert r["symbology_status"]=="SOURCE_LEVEL_SYMBOLOGY_LAYOUT_HELD"
    assert "line_style_raw" not in r and "color_index_raw" not in r and "line_weight_raw" not in r
    r["record_id"]="raw:104"
    assert _v8_element_level_binding(_element(64),{64:[r]})["level_record_id"]=="raw:104"
