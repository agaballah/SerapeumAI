from types import SimpleNamespace as S
import struct
from src.document_processing.ezdgn_reader import _v8_text_source_layout

def raw(data,t):
    return S(element_type=t,primary_bytes=bytes(data),stream_path="/test",inflated_offset=0,index=1)
def test_text_payload_and_node_fields_exact_no_glyph_inference():
    b=bytearray(174);struct.pack_into("<IHHddd",b,104,1024,2,4,20.,30.,123.5)
    b[170:174]=b"test"
    e=S(raw=raw(b,17),data=S(font_id=1024,justification=2,width_multiplier_raw=20.,height_multiplier_raw=30.,text_bytes=b"test",encoding="v8-escaped-windows-1252"))
    f={1024:[{"record_id":"font:1","font_name":"Test font"}]}
    r=_v8_text_source_layout(e,S(dimension=2),f)
    assert r["status"]=="SOURCE_TEXT_LAYOUT_REVIEW_ONLY"
    assert r["text_payload"]["raw_hex"]==b"test".hex()
    assert r["fields"]["stored_baseline_length_raw"]["value"]==123.5
    assert r["font_binding"]["status"]=="UNIQUE_DECLARATION_ONLY"
    assert not r["glyph_mapping_authority"]
    e.data.text_bytes=b"another"
    assert _v8_text_source_layout(e,S(dimension=2),f)["status"]=="SOURCE_TEXT_LAYOUT_HELD"
    n=bytearray(200);struct.pack_into("<III",n,104,3,7,1024)
    struct.pack_into("<Hddd",n,118,2,42.,20.,30.)
    e=S(raw=raw(n,7),data=S(child_count=3,node_number=7))
    r=_v8_text_source_layout(e,S(dimension=3),f)
    assert r["status"]=="SOURCE_TEXT_LAYOUT_REVIEW_ONLY"
    assert r["fields"]["font_id"]["value"]==1024 and r["fields"]["line_spacing_raw"]["value"]==42.
    assert r["rotation_source"]["byte_span"]==[144,176]
    assert _v8_text_source_layout(e,S(dimension=3),{1024:[f[1024][0],f[1024][0]]})["font_binding"]["status"]=="UNRESOLVED_OR_AMBIGUOUS"
