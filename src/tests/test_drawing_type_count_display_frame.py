"""Exact reversible page-display transform; no source-coordinate mutation."""
import pytest
from src.application.services.drawing_type_count_review import DisplayFrame

@pytest.mark.parametrize("rotation,expected",[
    (0,(20,30)),(90,(30,80)),(180,(80,170)),(270,(170,20)),
])
def test_display_frame_all_declared_rotations_nonzero_origin(rotation,expected):
    # PDF user origin need not be zero. Width100, height200.
    p=(-10,40,90,240);point=(10,70)
    vector={"page_frame":{"box":list(p),"rotation":rotation,"size":[100,200]},"paths":[{"points":[[0,2,*point,False],[1,0,20,80,False]],"source_occurrence":"5"}]}
    text={"characters":[{"bbox_user_points":[10,70,20,80],"char_index":1,"text":"A"}]}
    f=DisplayFrame(vector,text)
    assert f.display_point(*point)==list(expected)
    assert f.source_point(*expected)==list(point)
    assert f.source_box(f.display_box(text["characters"][0]["bbox_user_points"]))==text["characters"][0]["bbox_user_points"]
    assert f.vector["paths"][0]["source_occurrence"]=="5"
    assert vector["paths"][0]["points"][0][2:4]==list(point)
    assert text["characters"][0]["bbox_user_points"]==[10,70,20,80]
