from types import SimpleNamespace
import pytest
from src.application.services import drawing_note_review as review
from src.workers.document_review_operations import validate_operation

def test_exact_literal_compared_without_inferred_semantics(monkeypatch):
    p={"literal":"10 mm", "file_version_id":"pdf"}
    c={"plain_text":"10\nmm","file_version_id":"cad"}
    monkeypatch.setattr(review,"_pdf_note",lambda db,s:p)
    monkeypatch.setattr(review,"_cad_note",lambda db,v,h:c)
    r=review.compare_selected(None,{},"cad","A")
    assert r["relation"]=="MATCHING_LITERAL_REVIEW_ONLY"
    assert r["status"]=="REVIEW_ONLY" and not r["shared_element_verified"] and not r["quantity_approved"]
    c["plain_text"]="100 mm"
    assert review.compare_selected(None,{},"cad","A")["relation"]=="DIFFERENT_LITERALS_SCOPE_UNRESOLVED"

def test_fixed_cad_note_operation_requires_exact_handle():
    validate_operation("cad_operation",{"kind":"cad_note","handle":"ABC01"})
    for op in ({"kind":"cad_note","handle":"../../x"},{"kind":"cad_note","handle":"A","path":"a.dxf"},{"kind":"cad_note","handle":123}):
        with pytest.raises(ValueError):validate_operation("cad_operation",op)

def test_note_source_receipt_keeps_raw_and_visible_text(tmp_path):
    import ezdxf
    doc=ezdxf.new("R2018");ent=doc.modelspace().add_mtext(r"\A1;TEST\PNOTE")
    fn=tmp_path/"source.dxf";doc.saveas(fn)
    result=review.read_cad_note_source(fn,ent.dxf.handle)
    assert result["raw_text"]==r"\A1;TEST\PNOTE" and result["plain_text"]=="TEST\nNOTE"
    with pytest.raises(ValueError):review.read_cad_note_source(fn,"FFFFFF")

def test_declared_rotated_note_grouping_returns_original_boxes():
    def ch(i,t,b):return {"char_index":i,"text":t,"bbox_user_points":b,"pdfium_generated_flag":0,"unicode_map_error_flag":0}
    chars=[ch(0,"A",[4,9,6,10]),ch(1,"B",[4,7,6,8])]
    out=review._oriented_labels(chars,[3,6,7,11],270)
    assert out==[{"literal":"AB","source_char_range":[0,2],"bbox_user_points":[4,7,6,10]}]
