from tvd_smb_ui_locale import native_text, LABELS
def test_labels():
    for text, (en, ja) in LABELS.items():
        assert native_text(text, "zh-CN") == text
        assert native_text(text, "en") == en
        assert native_text(text, "ja") == ja
        assert native_text(text, "invalid") == text
    assert native_text("user supplied account/name", "en") == "user supplied account/name"


def test_plain_smb_copy_is_localized_and_keeps_actionable_failures():
    from tvd_smb_ui_locale import PLAIN_SMB_LABELS, plain_smb_text, native_text
    assert len(PLAIN_SMB_LABELS) >= 12
    for key, row in PLAIN_SMB_LABELS.items():
        assert all(row)
        assert key in __import__("tvd_smb_ui_locale").LABELS
        for lang, expected in zip(("zh-CN", "en", "ja"), row):
            assert plain_smb_text(key, lang) == expected
            assert "SHA-256" not in expected
    assert "SMB" in plain_smb_text("登录会话未提供 SMB 加密，未写入测试文件。", "zh-CN")
    assert plain_smb_text("任意自定义内容", "zh-CN") == native_text("任意自定义内容", "zh-CN")
