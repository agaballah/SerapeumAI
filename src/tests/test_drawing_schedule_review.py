import pytest
from src.application.services.drawing_schedule_review import _grid,_closed_enclosures,reconcile

def grid():
    return [(str(i),p) for i,p in enumerate([[(x,0),(x,20)] for x in (0,20,40)]+[[(0,y),(40,y)] for y in (0,10,20)])]

def test_snap_complete_native_grid():
    x,y=_grid(grid(),[-1,-1,41,21])
    assert [q[0] for q in x]==[0,20,40]
    assert [q[0] for q in y]==[0,10,20]

def test_merged_partial_rule_held():
    with pytest.raises(ValueError,match="Partial internal"):
        _grid(grid()+[("partial",[(30,0),(30,10)])],[0,0,40,20])

def test_missing_grid_outer_held():
    with pytest.raises(ValueError):
        _grid(grid()[1:],[0,0,40,20])

def test_closed_polygon_and_multiple_strokes_not_count():
    label={"bbox_user_points":[3,2,7,4]}
    edges=[("0",[(1,1),(9,1)]),("1",[(9,1),(9,5)]),("2",[(9,5),(1,5)]),("3",[(1,5),(1,1)])]
    assert len(_closed_enclosures(edges,label))==1
    assert not _closed_enclosures(edges[:-1],label)
    assert not _closed_enclosures([("fill",[(1,1),(9,1),(9,5)])],label)
    assert not _closed_enclosures(edges,{"bbox_user_points":[25,25,28,28]})

def test_actual_register_holds_missing_duplicate_and_unenclosed(monkeypatch):
    from src.application.services import drawing_schedule_review as target
    import itertools
    def path(i,p):
        return {"source_occurrence":str(i),"points":[[j,2 if j==0 else 0,*q,False] for j,q in enumerate(p)],"stroke":True,"fill_mode":0,"visibility":"CLIPPING_NOT_CERTIFIED"}
    paths=[path(i,p) for i,(_,p) in enumerate(grid())]
    # Three independent view labels: one closed, one bare, one duplicate.
    paths += [path(10,[(49,49),(61,49),(61,55),(49,55),(49,49)])]
    entries=[("D1",[3,12,7,14]),("ONE",[23,12,27,14]),("D2",[3,2,7,4]),("TWO",[23,2,27,4]),("ID",[3,23,7,25]),("D1",[52,50,58,53]),("D2",[66,50,72,53])]
    chars=[]
    for value,b in entries:
        for j,c in enumerate(value):
            chars.append({"char_index":len(chars),"text":c,"bbox_user_points":[b[0]+j*(b[2]-b[0])/len(value),b[1],b[0]+(j+1)*(b[2]-b[0])/len(value),b[3]],"pdfium_generated_flag":0,"unicode_map_error_flag":0})
        chars.append({"char_index":len(chars),"text":"\n","bbox_user_points":None,"pdfium_generated_flag":1,"unicode_map_error_flag":0})
    vector={"page_frame":{"box":[0,0,100,100],"rotation":0},"paths":paths,"chunk_set_sha256":"v"}
    text={"characters":chars,"manifest":{"chunk_set_sha256":"t"}}
    monkeypatch.setattr(target,"source_frame",lambda *a:({"source_path":"x.pdf","sha256":"s"},vector,text))
    s={"file_version_id":"v","page":1,"table_body_bbox":[0,80,40,100],"header_bbox":[0,73,40,79],"view_bbox":[45,40,80,60],"id_column":0}
    r=reconcile(None,s)
    assert [q["status"] for q in r["rows"]]==["MATCHED_ID_AND_ENCLOSURE_REVIEW_ONLY","HOLD_LITERAL_WITHOUT_NATIVE_ENCLOSURE"]
    assert not r["quantity_approved"]
    # Only one selected tag falls in reduced view: the other is missing, not zero.
    r=reconcile(None,{**s,"view_bbox":[45,40,64,60]})
    assert r["rows"][1]["status"]=="HOLD_TAG_NOT_FOUND_IN_SELECTED_VIEW"
    # A different native row with same ID holds both, instead of silently collapsing.
    for c in chars:
        if c["text"]=="2" and c.get("bbox_user_points") and c["bbox_user_points"][1]==2:c["text"]="1"
    r=reconcile(None,s)
    assert [q["status"] for q in r["rows"]]==["HOLD_DUPLICATE_SCHEDULE_ID"]*2
