"""Local CLI and terminal dashboard. No credential prompts or network client."""
from __future__ import annotations

import argparse
import tvd_agent_jobs
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from tvd_config import application_directory, portable_data_directory, portable_data_language
from tvd_control import ControlError, ControlPlane, ITEM_STATUSES


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Never reflect unknown arguments or untrusted values to logs.
        raise ControlError("invalid_arguments")


def _parser():
    p = Parser(prog="tvd --agent", allow_abbrev=False,
               description="Local task control. Each command returns a JSON object except tui.")
    p.add_argument("--data-dir", help="Same local directory as the running TVD service")
    commands = p.add_subparsers(dest="operation", required=True)
    for name, help_text in (
            ("capabilities", "Inspect local schema and service availability"),
            ("sync", "Reconcile the local index with validated task files"),
            ("rebuild", "Rebuild the index and invalidate old cursors"),
    ):
        commands.add_parser(name, help=help_text)
    tasks = commands.add_parser("list", help="Read a page of local task counts")
    tasks.add_argument("--after", default="")
    tasks.add_argument("--cursor")
    tasks.add_argument("--limit", default=50, type=int)
    commands.add_parser("show", help="Read one task and its revision").add_argument("task_id")
    items = commands.add_parser("items", allow_abbrev=False,
                                help="Read item positions, statuses and sizes for one task revision")
    items.add_argument("task_id")
    items.add_argument("--if-revision", required=True, help="Revision from show or list")
    items.add_argument("--status", choices=ITEM_STATUSES)
    items.add_argument("--after", type=int, default=0, help="Previous page's last manifest position")
    items.add_argument("--limit", type=int, default=50)
    changes = commands.add_parser("changes", help="Replay journal entries after a cursor")
    changes.add_argument("cursor")
    changes.add_argument("--limit", default=50, type=int)
    policy = commands.add_parser("policy", help="Read or update the next-session parallelism limit")
    policy.add_argument("--max-parallel", type=int, choices=range(1, 9))
    policy.add_argument("--adaptive", choices=("on", "off"))
    policy.add_argument("--if-revision")
    resume = commands.add_parser("resume", help="Queue one revision-checked resume in the active service")
    resume.add_argument("task_id")
    resume.add_argument("--if-revision", required=True)
    resume.add_argument("--failed-only", action="store_true")
    resume.add_argument("--request-id", help="Caller-generated lowercase UUID hex (32 digits)")
    request = commands.add_parser("request", help="Read a resume receipt")
    pending = commands.add_parser("pending", help="Find queued, dispatching and uncertain requests")
    pending.add_argument("--task-id")
    pending.add_argument("--limit", type=int, default=50)
    for cmd in (resume, request):
        cmd.add_argument("--wait", type=int, default=0, metavar="SEC",
                         help="Wait up to 60s for the service decision")
    request.add_argument("request_id")
    commands.add_parser("cancel", help="Cancel a queued resume").add_argument("request_id")
    commands.add_parser("acknowledge", help="Acknowledge an uncertain outcome after checking the task"
                       ).add_argument("request_id")
    commands.add_parser("update", help="Local check, stage, apply and rollback. See --agent update --help")
    tui = commands.add_parser("tui", help="Open the local interactive task dashboard")
    tui.add_argument("--language", choices=("zh", "ja", "en"))
    tvd_agent_jobs.register(commands)
    return p


def _data_dir(value):
    explicit = value or os.environ.get("TGDL_DATA_DIR")
    if explicit:
        return Path(explicit).expanduser().resolve()
    parent = application_directory()
    data_dir, ambiguous = portable_data_directory(parent)
    if ambiguous:
        raise ControlError("data_dir_required")
    return data_dir


def _wait(plane, receipt, seconds):
    deadline = time.monotonic() + seconds
    while receipt["state"] in ("queued", "dispatching"):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(left, .25))
        try:
            receipt = plane.request(receipt["request_id"])
        except sqlite3.OperationalError as exc:
            # The write was already committed. Poll only that receipt and
            # preserve its ID on timeout; never resubmit a download.
            code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
    return receipt


def execute(plane, options):
    cmd = options.operation
    if cmd in tvd_agent_jobs.COMMANDS:
        return tvd_agent_jobs.execute(plane, options)
    if cmd == "capabilities":
        return plane.capabilities()
    if cmd in ("sync", "rebuild"):
        return plane.sync(rebuild=cmd == "rebuild")
    if cmd == "list":
        return plane.snapshot(after=options.after, cursor=options.cursor, limit=options.limit)
    if cmd == "show":
        return plane.show(options.task_id)
    if cmd == "items":
        return plane.items(options.task_id, options.if_revision, status=options.status,
                           after=options.after, limit=options.limit)
    if cmd == "changes":
        return plane.changes(options.cursor, limit=options.limit)
    if cmd == "pending":
        return plane.pending(task_id=options.task_id, limit=options.limit)
    if cmd == "policy":
        adaptive = None if options.adaptive is None else options.adaptive == "on"
        return plane.policy(max_parallel=options.max_parallel, adaptive=adaptive,
                            expected=options.if_revision)
    if cmd in ("request", "resume"):
        if not 0 <= options.wait <= 60:
            raise ControlError("invalid_wait")
        if cmd == "resume":
            receipt = plane.enqueue(options.task_id, options.if_revision,
                                    failed_only=options.failed_only, request_id=options.request_id)
        else:
            receipt = plane.request(options.request_id)
        return _wait(plane, receipt, options.wait)
    return plane.request(options.request_id, action=cmd)


def _item_pages(plane, task, tr, status):
    filters = [None, *status]
    labels = [tr("全部", "All", "すべて"), *status.values()]
    selected = 0
    pages = [0]
    while True:
        page = plane.items(task["id"], task["revision"], status=filters[selected],
                           after=pages[-1], limit=9)
        print(task["id"], "·", tr("条目", "Items", "項目"), "·", labels[selected])
        if not page["items"]:
            print(tr("没有符合条件的条目", "No matching items", "該当する項目はありません"))
        for row in page["items"]:
            print(f'#{row["position"]}', status[row["status"]], f'{row["size"]:,} B')
        for start in (0, 4):
            print("  ".join(f"{n} {labels[n]}" for n in range(start, start + 4)))
        raw = input(tr("数字筛选  n 下一页  p 上一页  q 返回 > ",
                       "Filter by number  n Next  p Previous  q Back > ",
                       "番号で絞り込み  n 次へ  p 前へ  q 戻る > ")).strip().lower()
        if raw in ("q", ""):
            return
        if raw == "n" and page["after"] is not None:
            pages.append(page["after"])
        elif raw == "p" and len(pages) > 1:
            pages.pop()
        elif len(raw) == 1 and raw.isascii() and raw.isdigit() and int(raw) < len(labels):
            selected = int(raw)
            pages = [0]
        else:
            print(tr("没有可切换的页面或筛选项", "No such page or filter", "そのページまたは条件はありません"))


def dashboard(plane, *, language=None):
    language = language or portable_data_language()

    def tr(zh, en, ja):
        return {"zh": zh, "en": en, "ja": ja}[language]

    status = {
        "done": tr("已完成", "Completed", "完了"),
        "exists": tr("已存在", "Already present", "既存"),
        "failed": tr("失败", "Failed", "失敗"),
        "pending": tr("待下载", "Pending", "待機中"),
        "skipped": tr("已跳过", "Skipped", "スキップ済み"),
        "downloading": tr("下载中", "Downloading", "ダウンロード中"),
        "cancelled": tr("已取消", "Cancelled", "キャンセル済み"),
    }
    states = {
        "queued": tr("已排队", "Queued", "待機中"),
        "dispatching": tr("正在派发", "Dispatching", "送信中"),
        "accepted": tr("服务已接收", "Request accepted", "受付済み"),
        "rejected": tr("服务已拒绝", "Request rejected", "拒否されました"),
        "expired": tr("请求已过期", "Request expired", "期限切れ"),
        "cancelled": status["cancelled"],
        "unknown": tr("结果待核实，请勿重复提交", "Check outcome before retrying", "再試行前に結果を確認してください"),
        "acknowledged": tr("结果已核实", "Outcome acknowledged", "確認済み"),
    }
    reasons = {
        "revision_conflict": tr("内容已变更，请刷新", "Data changed. Refresh first.", "更新してからやり直してください"),
        "task_not_found": tr("任务不存在", "Task not found", "タスクが見つかりません"),
        "snapshot_required": tr("请先刷新清单", "Refresh the task list", "一覧を更新してください"),
        "unsafe_path": tr("无法安全访问任务", "Cannot safely read task", "タスクを安全に読み込めません"),
        "parse_error": tr("无法读取清单", "Cannot read manifest", "一覧を読み込めません"),
        "invalid_shape": tr("清单格式错误", "Invalid manifest format", "一覧の形式が無効です"),
        "id_mismatch": tr("任务编号不匹配", "Task ID mismatch", "タスク ID が一致しません"),
        "invalid_version": tr("版本无效", "Invalid version", "バージョンが無効です"),
        "future_version": tr("需要更高版本", "Newer version required", "新しいバージョンが必要です"),
        "incompatible_version": tr("版本不兼容", "Incompatible version", "互換性のないバージョンです"),
        "invalid_header": tr("任务信息无效", "Invalid task metadata", "タスク情報が無効です"),
        "invalid_item": tr("条目无效", "Invalid item", "項目が無効です"),
        "unsafe_entry": tr("无法安全访问任务", "Cannot safely read task", "タスクを安全に読み込めません"),
        "invalid_task": tr("任务无效", "Invalid task", "無効なタスク"),
        "need_login": tr("请先登录", "Sign in first", "ログインが必要です"),
        "service_refused": tr("服务未接受请求", "Service refused the request", "サービスが要求を拒否しました"),
        "service_restarted": tr("服务已重启", "Service restarted", "サービスが再起動しました"),
        "service_stopped": tr("服务已停止", "Service stopped", "サービスが停止しました"),
        "queue_expired": tr("排队超时", "Queue timed out", "待機時間を超えました"),
        "claim_expired": tr("派发超时", "Dispatch timed out", "送信がタイムアウトしました"),
        "outcome_uncertain": tr("未收到确认", "No confirmation", "応答がありません"),
        "service_unavailable": tr("服务不可用", "Service unavailable", "サービスを利用できません"),
        "queue_full": tr("队列已满", "Queue full", "キューがいっぱいです"),
        "dispatch_pending": tr("已有未决请求", "Request already pending", "処理中の要求があります"),
        "task_not_found": tr("找不到任务", "Task not found", "タスクが見つかりません"),
    }
    fallback = tr("请刷新后核实任务状态", "Refresh and check task status", "更新してタスクの状態を確認してください")
    after, cursor = "", None
    while True:
        try:
            page = plane.snapshot(limit=9, after=after, cursor=cursor)
        except ControlError as exc:
            if str(exc) != "snapshot_changed":
                raise
            after, cursor = "", None
            print(tr("清单已更新，返回第一页", "Tasks changed. Back to page one.",
                     "タスクが更新されたため先頭に戻ります"))
            continue
        policy = plane.policy()
        online = plane.capabilities()["service_available"]
        print("\nTVD ·", tr("本地任务", "Local tasks", "ローカルタスク"),
              "·", tr("服务在线", "Service online", "サービス接続済み") if online
              else tr("服务离线", "Service offline", "サービス未接続"))
        print(tr("并发上限", "Parallel limit", "同時実行上限"), policy["max_parallel"],
              "·", tr("自适应", "Adaptive", "自動調整"),
              tr("开", "ON", "オン") if policy["adaptive"] else tr("关", "OFF", "オフ"))
        if not page["tasks"]:
            print(tr("暂无任务", "No tasks", "タスクなし"))
        for n, task in enumerate(page["tasks"], 1):
            if not task["valid"]:
                print(f'[{n}] {task["id"]}', reasons.get(task["reason"], reasons["invalid_task"]))
                continue
            print(f'[{n}] {task["id"]}  {task["completed"]}/{task["total"]}',
                  tr("失败", "Failed", "失敗"), task["counts"].get("failed", 0),
                  "·", "SMB" if task["destination"] == "smb" else tr("本地", "Local", "ローカル"))
        if page["tasks"]:
            print(tr("输入 i 加编号查看条目，如 i1", "Type i plus a number for items, e.g. i1",
                     "i と番号で項目を表示（例 i1）"))
        raw = input(tr("编号  n 下一页  r 刷新  p 设置  q 退出 > ",
                       "Number  n Next  r Refresh  p Settings  q Quit > ",
                       "番号  n 次へ  r 更新  p 設定  q 終了 > ")).strip().lower()
        if raw in ("q", "0"):
            return
        if raw == "n" and page["after"]:
            after, cursor = page["after"], page["cursor"]
            continue
        if len(raw) == 2 and raw[0] == "i" and raw[1] in "123456789":
            index = int(raw[1]) - 1
            if index < len(page["tasks"]) and page["tasks"][index]["valid"]:
                try:
                    _item_pages(plane, page["tasks"][index], tr, status)
                except ControlError as exc:
                    print(tr("无法显示条目", "Cannot show items", "項目を表示できません"),
                          reasons.get(str(exc), fallback))
                    after, cursor = "", None
            else:
                print(tr("请选择有效任务", "Choose a valid task", "有効なタスクを選択してください"))
            continue
        after, cursor = "", None
        try:
            if raw == "p":
                text = input(tr("并发上限 1–8，回车取消 > ", "Limit 1–8, Enter to cancel > ",
                                "上限 1–8、Enter でキャンセル > ")).strip()
                if text in tuple("12345678"):
                    plane.policy(max_parallel=int(text), expected=policy["revision"])
                elif text:
                    print(tr("请输入 1–8 的整数，原设置未变", "Enter 1–8. The limit was not changed.",
                             "1～8 の整数を入力してください。設定は変更されていません"))
                continue
            if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= len(page["tasks"]):
                continue
            task = page["tasks"][int(raw)-1]
            if not task["valid"]:
                continue
            print(task["id"], tr("修订", "Revision", "リビジョン"), task["revision"])
            for key, label in status.items():
                if key in task["counts"]:
                    print(" ", label, task["counts"][key])
            if not online:
                continue
            action = input(tr("c 继续  f 仅重试失败项  回车返回 > ",
                              "c Resume  f Retry failed  Enter to return > ",
                              "c 再開  f 失敗のみ再試行  Enter で戻る > ")).strip().lower()
            if action in ("c", "f"):
                receipt = plane.enqueue(task["id"], task["revision"], failed_only=action == "f")
                receipt = _wait(plane, receipt, 3)
                print(tr("请求编号", "Request ID", "リクエスト ID"), receipt["request_id"])
                print(states.get(receipt["state"], fallback))
                if receipt["reason"]:
                    print(reasons.get(receipt["reason"], fallback))
        except ControlError as exc:
            print(tr("操作未执行", "Action declined", "操作できません"), reasons.get(str(exc), fallback))


def main(argv=None):
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args[:1] == ["update"]:
            from tvd_update import main as update_main
            return update_main(args[1:])
        options = _parser().parse_args(args)
        if options.operation == "update":
            raise ControlError("update_must_follow_agent")
        plane = ControlPlane(_data_dir(options.data_dir))
        if options.operation == "tui":
            dashboard(plane, language=options.language)
            return 0
        result = execute(plane, options)
        print(json.dumps({"ok": True, "result": result}, separators=(",", ":")))
        return 0
    except (KeyboardInterrupt, EOFError):
        return 130
    except ControlError as exc:
        error = str(exc)
        if error in ("revision_conflict", "request_id_conflict", "dispatch_pending",
                     "request_state_conflict", "snapshot_required", "snapshot_changed"):
            code = 3
        elif error in ("service_unavailable", "queue_full", "unsafe_path", "unsupported_index"):
            code = 4
        else:
            code = 2
    except (sqlite3.Error, OSError, ValueError, RecursionError):
        error, code = "control_unavailable", 4
    print(json.dumps({"ok": False, "error": error}, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
