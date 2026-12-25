from tvd_config import portable_data_directory, PORTABLE_DATA_NAMES


def test_new_portable_root_follows_language_without_creating_directory(tmp_path):
    for lang, key in [("zh_CN","zh"),("en-US","en"),("ja_JP","ja"),("Japanese_Japan","ja")]:
        path, ambiguous = portable_data_directory(tmp_path,lang)
        assert path.name == PORTABLE_DATA_NAMES[key]
        assert not path.exists() and not ambiguous


def test_existing_legacy_root_is_kept_when_language_switches(tmp_path):
    legacy = tmp_path / PORTABLE_DATA_NAMES["zh"]
    legacy.mkdir()
    (legacy / "tg_config.json").write_text("{}")
    assert portable_data_directory(tmp_path,"en-US") == (legacy,False)
    assert portable_data_directory(tmp_path,"ja-JP") == (legacy,False)


def test_existing_english_root_wins_over_empty_legacy(tmp_path):
    legacy = tmp_path / PORTABLE_DATA_NAMES["zh"]
    legacy.mkdir()
    english = tmp_path / PORTABLE_DATA_NAMES["en"]
    english.mkdir()
    (english / "tasks").mkdir()
    assert portable_data_directory(tmp_path,"zh") == (english,False)
    assert portable_data_directory(tmp_path,"ja") == (english,False)


def test_multiple_populated_roots_do_not_merge_or_switch(tmp_path):
    paths = [tmp_path / PORTABLE_DATA_NAMES[k] for k in ("zh","en","ja")]
    for p in paths:
        p.mkdir()
        (p / "tasks").mkdir()
    for lang in ("en","ja","zh"):
        assert portable_data_directory(tmp_path,lang) == (paths[0],True)
    assert all((p / "tasks").is_dir() for p in paths)
