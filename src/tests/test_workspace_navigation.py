from src.ui.workspace_navigation import BY_KEY, KEY_ROUTES, ROUTES, inspector_bounds, shell_copy


def test_navigation_is_one_to_one_and_localized():
    assert len(BY_KEY) == len(ROUTES)
    assert list(KEY_ROUTES.values()) == ["dashboard", "documents", "chat", "facts", "schedule", "truth_map"]
    for key in BY_KEY:
        en, en_guide, none_en = shell_copy(key, False)
        ar, ar_guide, none_ar = shell_copy(key, True)
        assert en and en_guide and ar and ar_guide
        assert (en, en_guide, none_en) != (ar, ar_guide, none_ar)


def test_project_caption_does_not_smuggle_multiline_content():
    project = "West\n Site\r\t R03"
    assert shell_copy("documents", False, project)[2] == "West Site R03"
    assert shell_copy("documents", True, "م" * 50)[2] == "م" * 42 + "…"

def test_inspector_fits_client_area_independently_of_page_width():
    for width,height,toolbar,scale in (
        (1280,720,70,1), (1024,630,90,1.25), (800,480,112,1.5), (640,460,110,2),
    ):
        x,y,w,h=inspector_bounds(width,height,toolbar,scale)
        assert x >= 0 and y > toolbar and x+w < width and y+h < height
        assert w >= 260 and h >= 200


def test_managed_assistant_status_visible_and_bilingual_no_model_settings(monkeypatch):
    from types import SimpleNamespace
    from src.ui.workspace_navigation import managed_assistant_caption
    from src.ui.main_window import MainApp
    from src.infra.services import managed_runtime
    class Label:
        def __init__(self): self.values={}
        def configure(self,**kw):self.values.update(kw)
    h=SimpleNamespace(_selected_page="chat",_shell_arabic=False,active_project_id="Test project",
                      workspace_title=Label(),workspace_guide=Label(),workspace_caption=Label(),workspace_language=Label())
    low="Not enough available RAM for the local assistant (5.0 GiB available; 11 GiB startup minimum)."
    holder=SimpleNamespace(is_live=lambda:False,reason=low)
    monkeypatch.setattr(managed_runtime,"_SESSION",holder)
    MainApp._refresh_workspace_bar(h)
    assert h.workspace_caption.values["text"]=="Test project\nReview mode: free RAM and restart"
    assert h.workspace_guide.values["text"]==shell_copy("chat",False,"Test project")[1]
    h._shell_arabic=True
    MainApp._refresh_workspace_bar(h)
    assert "حرّر الذاكرة وأعد التشغيل" in h.workspace_caption.values["text"]
    holder.is_live=lambda:True
    h._shell_arabic=False
    MainApp._refresh_workspace_bar(h)
    assert h.workspace_caption.values["text"]=="Test project\nLocal assistant ready"
    assert managed_assistant_caption(False,"Offline asset missing.")=="Review mode: see Inspector"
    monkeypatch.setattr(managed_runtime,"_SESSION",None)
    MainApp._refresh_workspace_bar(h)
    assert h.workspace_caption.values["text"]=="Test project"
