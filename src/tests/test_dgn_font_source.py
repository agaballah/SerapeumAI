from types import SimpleNamespace as S
import struct
from src.document_processing.ezdgn_reader import _v8_font_entry,_v8_text_font_binding,_glyph_mapping_status

def entry(name="Arial",font=1024,table=2):
    data=name.encode("utf-16le")
    b=bytearray(46+len(data))
    struct.pack_into("<I",b,12,table);struct.pack_into("<IH",b,40,font,len(data))
    b[46:]=data
    return S(element_type=95,primary_bytes=bytes(b))

def test_literal_font_table_entry_and_text_binding():
    f=_v8_font_entry(entry())
    assert f["font_name"]=="Arial" and f["font_number"]==1024
    assert not f["can_govern_glyph_mapping"]
    t=bytearray(108);struct.pack_into("<I",t,104,1024)
    e=S(raw=S(element_type=17,primary_bytes=t),data=S(font_id=1024))
    f["record_id"]="named:1"
    o=_v8_text_font_binding(e,{1024:[f]})
    assert o["status"]=="SOURCE_FONT_BINDING_REVIEW_ONLY" and o["font_record_id"]=="named:1"
    assert not o["can_govern_glyph_mapping"]
    assert _v8_text_font_binding(e,{1024:[f,f]})["status"]=="SOURCE_FONT_BINDING_HELD"
    assert _v8_text_font_binding(e,{})["status"]=="SOURCE_FONT_BINDING_HELD"
    e.data.font_id=1025
    assert _v8_text_font_binding(e,{1024:[f]})["reason"]=="FONT_NUMBER_READER_SOURCE_MISMATCH"

def test_invalid_length_or_wrong_table_held():
    assert _v8_font_entry(entry(table=1)) is None
    r=entry();b=bytearray(r.primary_bytes);struct.pack_into("<H",b,44,999);r.primary_bytes=bytes(b)
    assert _v8_font_entry(r)["status"]=="SOURCE_FONT_ENTRY_HELD"

def test_actual_escaped_legacy_encoding_is_not_verified_font_map():
    assert _glyph_mapping_status("0° skew","v8-escaped-windows-1252")=="LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED"
    assert _glyph_mapping_status("0° skew","windows-1252")=="LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED"
    assert _glyph_mapping_status("0° skew","utf-16le")=="DECODED_SOURCE_TEXT_REVIEW_ONLY"
    assert _glyph_mapping_status("TEXT","v8-escaped-windows-1252")=="DECODED_SOURCE_TEXT_REVIEW_ONLY"
