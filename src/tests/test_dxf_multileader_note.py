from types import SimpleNamespace
from src.engine.extractors.dxf_extractor import DXFExtractor

def receipt(tags, content):
    data={"decoded_tags":tags}
    entity=SimpleNamespace(context=SimpleNamespace(mtext=SimpleNamespace(default_content=content)))
    DXFExtractor._retain_multileader_note(entity,data)
    return data

def test_note_without_geometry_authority():
    raw=r"\A1;CURB\PAND GUTTER"
    tags=[[300,"CONTEXT_DATA{"],[290,1],[304,raw],[302,"LEADER{"],[290,1],[304,"LEADER_LINE{"],[305,"}"],[303,"}"],[301,"}"]]
    answer=receipt(tags,raw)
    assert answer["multileader_note_status"]=="LITERAL_TEXT_REVIEW_ONLY"
    assert answer["multileader_note"]["raw_text"]==raw
    assert answer["multileader_note"]["plain_text"]=="CURB\nAND GUTTER"
    assert answer["multileader_note"]["engineering_authority"]=="REVIEW_ONLY"
    assert answer["decoded_tags"]==tags

def test_note_holds_ambiguous_or_diverging_context():
    cases=[
        ([[300,"CONTEXT_DATA{"],[290,1],[304,"A"],[304,"B"],[301,"}"]],"A"),
        ([[300,"CONTEXT_DATA{"],[290,0],[304,"A"],[301,"}"]],"A"),
        ([[300,"CONTEXT_DATA{"],[290,1],[304,"A"],[301,"}"]],"B"),
        ([[300,"CONTEXT_DATA{"],[290,1],[302,"LEADER{"],[304,"LEADER_LINE{"],[301,"}"]],"LEADER_LINE{"),
        ([[300,"CONTEXT_DATA{"],[290,1],[304,"A"]],"A"),
    ]
    for tags,raw in cases:
        result=receipt(tags,raw)
        assert result["multileader_note_status"]=="SOURCE_NOTE_HELD"
        assert "multileader_note" not in result
