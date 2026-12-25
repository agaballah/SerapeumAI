"""Position-based printed programme regression; actual publisher proof EV334."""
import pytest
from src.application.services.schedule_print_review import printed_rows

def receipt(rotation=0,*,missing_label=False):
    # Deliberately separate number and description streams and add unrelated
    # chart labels. Test both portrait and rotated user-coordinate frames.
    chars=[]
    def textline(s,x,y):
        for i,ch in enumerate(s):
            u,v=x+i*4,y
            box=[u,800-v-6,u+3,800-v] if rotation==0 else [v,u,v+6,u+3]
            chars.append({"text":ch,"char_index":len(chars),"bbox_user_points":box,"pdfium_generated_flag":0})
        chars.append({"text":"\n","char_index":len(chars),"bbox_user_points":None,"pdfium_generated_flag":1})
    for i in range(1,5):textline(str(i),15,60+i*20)
    for i,s in enumerate(("Foundation","Wall","Finish","Handover"),1):
        if i!=2 or not missing_label:textline(s,32,60+i*20)
        textline("Chart mark",210,60+i*20)
    return {"status":"NATIVE_TEXT_CAPTURED","manifest":{"unresolved_native_characters":0,"rotation":rotation,"page_bbox":[0,0,600,800]},"characters":chars}

@pytest.mark.parametrize("rotation",[0,90])
def test_same_row_numbers_and_label_columns(rotation):
    rows,_=printed_rows(receipt(rotation))
    assert [(n,label["text"]) for n,_,label in rows]==[(1,"Foundation"),(2,"Wall"),(3,"Finish"),(4,"Handover")]
    assert all(label["char_end_exclusive"]>label["char_start"] for _,_,label in rows)

def test_missing_label_cannot_be_filled_from_gantt_chart():
    with pytest.raises(ValueError,match="description column"):
        printed_rows(receipt(missing_label=True))
