"""Distinct visual identity defaults; source theme proof, not Windows screenshot."""
from pathlib import Path
from src.ui.styles.theme import Theme

def contrast(a,b):
    def lum(c):
        def lin(v):return v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4
        r,g,b=[lin(int(c[i:i+2],16)/255) for i in (1,3,5)]
        return .2126*r+.7152*g+.0722*b
    values=sorted((lum(a),lum(b)))
    return (values[1]+.05)/(values[0]+.05)

def test_brand_text_and_control_contrast():
    for fg,bg in ((Theme.TEXT_MAIN,Theme.BG_DARKER),(Theme.TEXT_MUTED,Theme.BG_DARKEST),
                  (Theme.TEXT_MAIN,Theme.PRIMARY),(Theme.TEXT_MAIN,Theme.ACCENT),
                  (Theme.BRAND,Theme.BG_DARKER),(Theme.BRAND,Theme.SURFACE)):
        assert contrast(fg,bg)>=4.5,(fg,bg,contrast(fg,bg))
    assert contrast(Theme.BRAND,Theme.SURFACE)>=3

def test_dark_default_controls_share_signature_without_replacing_light_palette():
    import customtkinter as ctk
    ctk.set_default_color_theme("blue")
    before=ctk.ThemeManager.theme["CTkButton"]["fg_color"][0]
    Theme.apply_to_all()
    assert ctk.get_appearance_mode()=="Dark"
    assert ctk.ThemeManager.theme["CTkButton"]["fg_color"]==[before,Theme.PRIMARY]
    assert ctk.ThemeManager.theme["CTkProgressBar"]["progress_color"][1]==Theme.BRAND
    assert ctk.ThemeManager.theme["CTkEntry"]["fg_color"][1]==Theme.BG_DARKEST
    assert ctk.ThemeManager.theme["CTkButton"]["corner_radius"]==Theme.CORNER

def test_brand_mark_native_and_language_switch_visible_source():
    root=Path(__file__).resolve().parents[2]
    s=(root/"src/ui/main_window.py").read_text(encoding="utf-8")
    assert "mark.create_line" in s and "ENGINEERING WORKSPACE" in s and "مساحة العمل الهندسية" in s
    assert "border_color=Theme.BRAND if key == page_name" in s

def test_installed_gui_probe_tracks_current_window_title():
    root=Path(__file__).resolve().parents[2]
    s=(root/"src/ui/main_window.py").read_text(encoding="utf-8")
    probe=(root/"scripts/startup_candidate_gui_test.py").read_text(encoding="utf-8")
    assert 'self.title("SerapeumAI | Engineering Workspace")' in s
    assert probe.count("SerapeumAI | Engineering Workspace")==7
    assert "Serapeum AI | Engineering Truth Engine" not in probe


def test_build_only_gui_lane_explicit_non_model_and_payload_hold():
    root=Path(__file__).resolve().parents[2]
    s=(root/"scripts/startup_candidate_gui_test.py").read_text(encoding="utf-8")
    assert 'installed_model_held_gui=os.environ.get("SERAPEUM_HOSTED_MODEL_NOT_RUN")=="1"' in s
    assert 'assert not (managed_gui and installed_model_held_gui)' in s
    assert 'or installed_model_held_gui' in s
    assert 'MODEL_NOT_RUN_HOSTED_RESOURCE_LIMIT' in s
    assert 'assert managed_held_model.exists() and not managed_model.exists()' in s
