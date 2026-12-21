import pytest

from src.application.services.pdf_preview_selection import Hold, PageSelection
from src.tests.test_pdf_written_anchor import sample


@pytest.mark.parametrize("rotation",[0,90,180,270])
def test_archived_clicks_select_exact_label_and_lines(tmp_path,rotation):
    _,meta=sample(tmp_path,rotation=rotation)
    size=(240,300) if rotation in (90,270) else (300,240)
    ui=PageSelection(meta,size)
    def click(p):
        return ui.page(ui.screen(p))
    view,box=ui.view_hit(click((35,35)))
    assert view["viewport_index"]==1
    assert ui.label_hit(click((72,52)),box)["literal"]=="70.56 mm"
    assert ui.line_hit(ui.screen((80,60)),box)[0]==(2,1)
    assert ui.line_hit(ui.screen((45,100)),box)[0]==(3,1)


def test_snap_holds_ambiguous_intersection_and_other_view(tmp_path):
    _,meta=sample(tmp_path)
    path=meta["native_vector_evidence"]["paths"][2]
    path["items"].append(["l",[45,80],[45,120]])
    ui=PageSelection(meta,(300,240))
    _,box=ui.view_hit((35,35))
    with pytest.raises(Hold,match="unambiguous"):
        ui.line_hit((45,100),box)
    with pytest.raises(Hold,match="inside"):
        ui.label_hit((250,80),box)


def test_no_pdf_view_does_not_create_page_wide_default(tmp_path):
    _,meta=sample(tmp_path,"absent")
    ui=PageSelection(meta,(300,240))
    assert ui.views is None
    with pytest.raises(Hold,match="inside"):
        ui.label_hit((72,52),(110,30,250,200))


@pytest.mark.parametrize("rotation",[0,90,180,270])
def test_300_percent_panned_clicks_retain_original_evidence(tmp_path,rotation):
    _,meta=sample(tmp_path,rotation=rotation)
    visible=(240,300) if rotation in (90,270) else (300,240)
    zoomed=tuple(3*n for n in visible)
    ui=PageSelection(meta,visible)
    expected=(45,100)
    _,box=ui.view_hit((35,35))
    ui.resize(zoomed)
    fractions=ui.centered_scroll(expected,visible,zoomed)
    origin=tuple(f*n for f,n in zip(fractions,zoomed))
    fixed=ui.screen(expected)
    visible_click=tuple(v-o for v,o in zip(fixed,origin))
    assert all(0<=x<=b for x,b in zip(visible_click,visible))
    raw=tuple(x+o for x,o in zip(visible_click,origin))
    assert ui.page(raw)==pytest.approx(expected)
    assert ui.line_hit(raw,box)[0]==(3,1)
    assert ui.centered_scroll((0,0),visible,visible)==(0,0)
