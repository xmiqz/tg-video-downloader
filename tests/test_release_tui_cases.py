"""Offline TUI scenarios using scripted terminal input."""

import asyncio
import io
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import tg_video_dl as core


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    core.configure_data_dir(tmp_path)
    monkeypatch.setattr(core, "clear_screen", lambda: None)
    monkeypatch.setattr(core, "term_size", lambda: (100, 10))
    monkeypatch.delenv("TG_TUI_FORCE_INTERACTIVE", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO())

    def script(*answers):
        replies = iter(answers)

        def respond(prompt):
            answer = next(replies, None)
            if answer is None:
                pytest.fail(f"Unexpected prompt: {prompt}")
            return answer

        monkeypatch.setattr("builtins.input", respond)

    return script


@pytest.fixture
def task(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "save_task", Mock())
    return {
        "id": "demo", "channel_title": "Sample", "folder": str(tmp_path),
        "params": {"parallel": 2},
        "items": [
            dict(msg=1, name="one.mp4", size=100, status="done"),
            dict(msg=2, name="two.mp4", size=200, status="pending"),
            dict(msg=1, name="three.mp4", size=300, status="failed",
                 src=core.SRC_COMMENT, duration=65, error="sample error"),
        ],
    }


@pytest.mark.parametrize("tty", [False, True])
def test_search_retry_and_pipe_answer_alignment(terminal, monkeypatch, tty, capsys):
    monkeypatch.setattr(core.sys.stdin, "isatty", lambda: tty)
    terminal(" clip,-skip ", "ANY", "bad", "0", "8", "1.5", "bad",
             "2025-02-29", "2024-02-29", "", "BOTH", "SIZE", "yes", "next")
    assert core.gather_search_params() == {
        "query": "clip,-skip", "mode": "any", "limit": 8, "min_mb": 1.5,
        "max_mb": 0.0, "date_from": "2024-02-29", "date_to": "",
        "scope": "both", "sort": "size", "deep_scan": int(tty),
    }
    assert core.ask("following") == ("next" if tty else "yes")
    out = capsys.readouterr().out
    assert out.count("请输入有效数字") == 2
    assert "日期格式" in out


def test_paging_clamps_edges_and_keeps_global_numbers(terminal, capsys):
    terminal("n", "P", "p", "n", "q")
    core.paged_view("Samples", ["alpha", "beta", "gamma", "delta"], "demo")
    out = capsys.readouterr().out
    assert out.count("demo 第1/2页") == 3
    assert out.count("demo 第2/2页") == 2
    assert out.count("4 delta") == 2
    assert out.count("1 alpha") == 3
    assert out.count("n=上一页") == 2
    assert out.count("p=下一页") == 3


def test_detail_filters_and_empty_page(terminal, task, capsys):
    terminal("4", "q", "5", "0")
    core.show_task_detail(task)
    out = capsys.readouterr().out
    assert "失败（1）" in out and "没有条目" in out
    assert "three.mp4" in out and "sample error" in out and "1:05" in out
    assert "one.mp4" not in out and "two.mp4" not in out


@pytest.mark.parametrize("action,status", [("1", "pending"), ("2", "skipped")])
def test_filtered_number_selects_comment_not_same_channel_id(terminal, task, action, status):
    terminal("2", "", "2", action, "")
    asyncio.run(core.item_manage_flow(None, task))
    assert [i["status"] for i in task["items"]] == ["done", "pending", status]
    assert "error" not in task["items"][2]
    core.save_task.assert_called_once_with(task, force=True)


@pytest.mark.parametrize("answers", [
    ("0",), ("5",), ("1", "", ""), ("1", "", "bad"),
    ("1", "", "1", "0"), ("1", "", "1", "4", "", ""),
])
def test_item_cancellation_never_removes_media(terminal, task, answers, monkeypatch):
    remove = Mock()
    monkeypatch.setattr(core.file_service, "remove_task_media", remove)
    terminal(*answers)
    asyncio.run(core.item_manage_flow(None, task))
    remove.assert_not_called()
    core.save_task.assert_not_called()
    assert len(task["items"]) == 3


def test_open_only_selected_existing_safe_paths(terminal, task, tmp_path, monkeypatch, capsys):
    opened = Mock(return_value=True)
    monkeypatch.setattr(core, "_open_path", opened)
    (tmp_path / "one.mp4").touch()
    task["items"][2]["name"] = "../unsafe.mp4"
    terminal("1", "", "1-3", "5", "")
    asyncio.run(core.item_manage_flow(None, task))
    opened.assert_called_once_with(str(tmp_path / "one.mp4"))
    assert "已尝试打开 1 个文件" in capsys.readouterr().out


def test_edit_retries_parallel_and_refreshes_menu(terminal, task, capsys):
    terminal("1", "  New  ", "", "2", "9", "-1", "6", "", "0")
    asyncio.run(core.task_edit_flow(None, task))
    assert task["channel_title"] == "New" and task["params"]["parallel"] == 6
    assert core.save_task.call_count == 2
    out = capsys.readouterr().out
    assert "修改显示名称：New" in out and "修改默认并行：6 路" in out


def test_active_task_cannot_change_directory(terminal, task, monkeypatch, capsys):
    monkeypatch.setattr(core, "ACTIVE_SESSIONS", {"demo": object()})
    change = Mock()
    monkeypatch.setattr(core, "change_folder", change)
    terminal("3", "", "n", "", "0")
    asyncio.run(core.task_edit_flow(None, task))
    change.assert_not_called()
    assert "无法移动目录" in capsys.readouterr().out


@pytest.mark.parametrize("move,result,messages", [
    ("n", dict(ok=True, unchanged=True), ["目录未变化"]),
    ("", dict(ok=True, skipped=["a"]), ["1 个文件已在目标目录", "已修改"]),
    ("y", dict(ok=False, error="full", moved=["a"], pending=["b"]),
     ["移动失败：full", "已搬 1 个：a", "未搬：b", "可再次执行", "未修改"]),
    ("n", ValueError("invalid"), ["修改失败：ValueError: invalid", "未修改"]),
])
def test_folder_edit_outcomes(terminal, task, tmp_path, monkeypatch, capsys, move, result, messages):
    change = Mock(side_effect=[result])
    monkeypatch.setattr(core, "change_folder", change)
    dest = str(tmp_path / "new")
    terminal("3", dest, move, "", "0")
    asyncio.run(core.task_edit_flow(None, task))
    assert change.call_args.args == (task, dest, move != "n")
    assert callable(change.call_args.kwargs.get("progress")) == (move != "n")
    out = capsys.readouterr().out
    for message in messages:
        assert message in out


def test_move_progress_throttles_per_file(monkeypatch, capsys):
    monkeypatch.setattr(core, "time", SimpleNamespace(monotonic=Mock(side_effect=[1, 1.1, 1.3, 1.31])))
    update = core._tui_move_progress()
    update(0, 2, 0, 2048, "")
    update(0, 2, 0, 2048, "a")
    update(0, 2, 512, 2048, "a")
    update(0, 2, 1024, 2048, "a")
    update(1, 2, 0, 100, "b")
    assert capsys.readouterr().out.splitlines() == [
        "[1/2] a", "[1/2] a  1.0KB/2.0KB", "[2/2] b",
    ]


def record(number, name):
    msg = SimpleNamespace(id=number, date=datetime(2025, 1, number))
    return dict(msg=msg, name=name, size=1024, match_in="reply")


@pytest.fixture
def preview(terminal, monkeypatch):
    watch = Mock()
    monkeypatch.setattr(core, "_SearchWatch", Mock(return_value=watch))

    def run(records, *, end="done", meta=None, auto=True, **params):
        async def stream(client, entity, options, *, cancel):
            for scanned in (1, 2, 501):
                yield dict(kind="progress", phase="sample", scanned=scanned,
                           matched=0, earliest="2025-01-01")
            yield dict(kind="items", items=records)
            yield dict(kind="items", items=records[:1])
            if end == "error":
                raise ValueError("offline sample")
            if end == "cancel":
                cancel.set()
                return
            yield dict(kind="done", records=records, meta=meta or {})

        monkeypatch.setattr(core, "search_videos_stream", stream)
        monkeypatch.setattr(core, "time", SimpleNamespace(time=lambda: 10))
        result = asyncio.run(core.preview_records(None, None, "Demo", {"limit": 10, **params}, auto))
        watch.stop_listen.assert_called_once()
        return result

    return run


def test_pipe_preview_dedup_before_exclusion(preview, terminal, capsys):
    records = [record(1, "a"), record(2, "b"), record(3, "a")]
    terminal("", "2")
    assert preview(records, auto=False) == [records[2]]
    out = capsys.readouterr().out
    assert out.count("搜索中") == 2 and "已扫描 501" in out
    assert "3 → 2" in out and out.count("#1 ") == 1
    assert "[引用]" in out
    core._SearchWatch.return_value.start_pipe.assert_not_called()


@pytest.mark.parametrize("end", ["error", "cancel"])
def test_partial_hits_retained_only_on_error(preview, terminal, monkeypatch, capsys, end):
    monkeypatch.setenv("TG_TUI_FORCE_INTERACTIVE", "1")
    terminal("q")
    hits = [record(1, "sample")]
    assert preview(hits, end=end) == (hits if end == "error" else [])
    core._SearchWatch.return_value.start_pipe.assert_called_once()
    out = capsys.readouterr().out
    assert out.count("搜索中") == 1
    assert ("已保留已找到的 1 条" if end == "error" else "已收到 1 条") in out


@pytest.mark.parametrize("query,hint", [("", "可改用关键词"), ("clip", "已走服务端搜索")])
def test_empty_capped_search_guidance(preview, query, hint, capsys):
    assert preview([], query=query, meta=dict(capped=True, scan_cap=500)) == []
    out = capsys.readouterr().out
    assert "最近 500 条" in out and hint in out


def test_reference_only_deep_scan_warns_about_budget(preview, terminal, capsys):
    terminal("")
    hits = [record(1, "sample")]
    meta = dict(capped=True, scan_cap=9000, ref_matched=1, truncated=True,
                enrich_batches=2, enrich_fetched=5, enrich_cache_hits=3)
    assert preview(hits, deep_scan="yes", meta=meta) == hits
    out = capsys.readouterr().out
    assert "9000 条安全上限" in out and "命中均为外部文本" in out
    assert "补抓 2 批取回 5 条，缓存命中 3" in out and "批次预算上限" in out
