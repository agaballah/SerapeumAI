from src.ui.workspace_navigation import BY_KEY, KEY_ROUTES, ROUTES, shell_copy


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
