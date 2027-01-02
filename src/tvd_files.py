"""Media file naming and task directory movement, independent of the application."""
import os
import pathlib
import stat
import tempfile
import time

import taskport


def rename_on_disk(folder, cur, want, *, split_name_stem, max_len, max_total):
    """folder 内把 cur 改名为 want（重名自动 ' (N)' 后缀）。
    返回 (最终名, 错误串)；错误时最终名为 None。want 需已含扩展名。"""
    try:
        cur = taskport.validate_media_name(cur)
        want = taskport.validate_media_name(want)
        src_path = taskport.resolve_item_path(folder, cur)
    except ValueError as exc:
        return None, f"文件路径不安全：{exc}"
    stem, ext = split_name_stem(want)
    if not stem:
        return None, "新名为空"
    if len(stem) > max_len:
        stem = stem[:max_len]
    n = 1
    while True:
        suffix = f" ({n})" if n > 1 else ""
        cut = max_total - len(ext) - len(suffix)
        cand = stem[:cut] + suffix + ext
        try:
            cand = taskport.validate_media_name(cand)
            dst_path = taskport.resolve_item_path(folder, cand)
        except ValueError as exc:
            return None, f"新文件路径不安全：{exc}"
        if cand == cur:
            return cur, ""
        if not dst_path.exists():
            try:
                os.rename(src_path, dst_path)
            except OSError as e:
                return None, f"{type(e).__name__}: {e}"
            return cand, ""
        n += 1


def apply_item_rename(task, ti, new_name=None, *, safe_name, split_name_stem,
                      done_statuses, rename_on_disk):
    """执行单条目改名（新建任务下载完成命名 / 任务库确认改名共用）。

    - 文件已落盘：os.rename（重名 ' (N)' 后缀），orig_name 记首次
      原名（还原目标），name/rename 同步为最终名；
    - 文件未落盘（未下载）：只登记 ti["rename"]（拟用新名），待下载
      完成由 apply_pending_rename 收口。
    返回 {"ok","renamed","name","error"}（不 print，P5）。"""
    if ti.get("history_only") is True:
        return {"ok": False, "renamed": False, "name": ti["name"],
                "error": "原文件不存在，无法改名"}
    want = (new_name if new_name is not None else ti.get("rename", "")) or ""
    want = safe_name(str(want).strip(), "").strip()
    if not want:
        return {"ok": False, "renamed": False, "name": ti["name"],
                "error": "新名为空"}
    cur = ti["name"]
    try:
        cur = taskport.validate_media_name(cur)
        _ws, wext = split_name_stem(want)
        if not wext:
            _os, oext = split_name_stem(cur)
            want = want + oext
        want = taskport.validate_media_name(want)
        cur_path = taskport.resolve_item_path(task["folder"], cur)
    except ValueError as exc:
        return {"ok": False, "renamed": False, "name": cur,
                "error": f"文件路径不安全：{exc}"}
    folder = pathlib.Path(task["folder"])
    if not cur_path.exists():
        if ti.get("status") in done_statuses:
            return {"ok": False, "renamed": False, "name": cur,
                    "error": "原文件不存在，无法改名"}
        ti["rename"] = want
        return {"ok": True, "renamed": False, "name": cur, "error": ""}
    final, err = rename_on_disk(folder, cur, want)
    if err:
        return {"ok": False, "renamed": False, "name": cur, "error": err}
    if final != cur:
        ti.setdefault("orig_name", cur)   # 只记首次原名（还原目标）
        ti["name"] = final
        ti.pop("interpolation", None)
    ti["rename"] = final
    return {"ok": True, "renamed": final != cur, "name": final, "error": ""}


def apply_pending_rename(task, ti, *, apply_item_rename):
    """下载完成收口：登记过拟用新名且与现名不同 → 落盘改名。
    返回是否实际改名；失败静默保留现名（P5：不 print）。"""
    want = ti.get("rename") or ""
    if not want or want == ti["name"]:
        return False
    return apply_item_rename(task, ti)["renamed"]


def restore_item_names(task, keys, *, find_item, rename_on_disk):
    """还原命名（支持多选）：取消待下载命名，已改名条目回到 orig_name（重名自动
    ' (N)' 后缀；文件缺失时仅复位 name 记录）。返回
    {"ok","restored","skipped","errors"}（不 print，P5）。"""
    folder = pathlib.Path(task["folder"])
    out = {"ok": True, "restored": 0, "skipped": 0, "errors": []}
    for key in keys:
        ti = find_item(task, (key[0], key[1]))
        if ti is None or ti.get("history_only") is True:
            out["skipped"] += 1
            continue
        if not ti.get("orig_name"):
            # A queued rename has not touched the file or recorded orig_name yet.
            if ti.get("rename") and ti["rename"] != ti.get("name"):
                ti.pop("rename")
                out["restored"] += 1
            else:
                out["skipped"] += 1
            continue
        cur, orig = ti["name"], ti["orig_name"]
        try:
            cur = taskport.validate_media_name(cur)
            orig = taskport.validate_media_name(orig)
            cur_path = taskport.resolve_item_path(folder, cur)
        except ValueError as exc:
            out["errors"].append(f"#{ti['msg']} 文件路径不安全：{exc}")
            continue
        if cur_path.exists():
            final, err = rename_on_disk(folder, cur, orig)
            if err:
                out["errors"].append(f"#{ti['msg']} {err}")
                continue
            ti["name"] = final
        else:
            ti["name"] = orig
        if ti["name"] != cur:
            ti.pop("interpolation", None)
        ti.pop("orig_name", None)
        ti.pop("rename", None)
        out["restored"] += 1
    return out


def _norm_dir(p):
    """目录路径规范化（T50）：expanduser + abspath（normpath 语义，
    折叠分隔符/相对段，不改动盘符大小写）。"""
    return os.path.abspath(os.path.expanduser(str(p).strip()))


def plan_move_files(task, new_path, *, norm_dir):
    """T50 搬运规划（单一来源，GUI 首帧估算与 change_folder 共用）：
    对每个 item 枚举成品 / .dl / .dl.meta / .dl.partN.done 四类候选，按判定表定
    处置。媒体大文件只做 stat；小型 resume sidecar 逐字节比较，避免同大小
    的不同代次被误判为同一工件。不做任何搬运动作——"动手前一次性规划，
    禁边搬边 glob"即本函数。

    返回 (plan, total_bytes)：
      plan 条目 {"name", "src", "dst", "size", "action"}，按处理顺序：
        move     src 在、dst 不在 → 执行搬运（同卷 rename/跨卷分块拷贝）
        skip     src 不在、dst 在且同大小（上次已完成）→ 自动跳过
        clean    src/dst 同在且同大小（上次跨卷拷贝完成但漏删 src）→
                 删 src，计入 moved
        conflict src/dst 同在但大小不同 → 确定性失败，立即停（两文件不动）
      两边都不存在的候选不进 plan、不计 total。
      size 一律取"目标尺寸"（dst 存在用 dst，否则 src）；
      total_bytes 为全部入 plan 候选的目标尺寸之和（skipped 按其大小
      计入，保证重跑时百分比连续）。

    分片标记 glob 用真实写出名 {name}.dl.part*.done（T50 修正：旧实现
    模式 {name}.part*.done 与下载管线实际写出的 {name}.dl.part{idx}.done
    前缀不符，永远匹配不到，跨目录移动从不搬续传标记）。"""
    taskport.check_download_root(pathlib.Path(task["folder"]))
    taskport.check_download_root(pathlib.Path(new_path))
    old = norm_dir(task["folder"])
    new = norm_dir(new_path)
    plan, total_bytes = [], 0
    for ti in task["items"]:
        if ti.get("history_only") is True:
            continue
        name = taskport.validate_media_name(ti["name"])
        cands = [name, name + ".dl", name + ".dl.meta"]
        marker_prefix = name + ".dl.part"
        try:
            with os.scandir(old) as entries:
                cands += sorted(
                    entry.name for entry in entries
                    if entry.name.startswith(marker_prefix)
                    and entry.name.endswith(".done")
                )
        except OSError:
            pass
        for fn in cands:
            src = os.path.join(old, fn)
            dst = os.path.join(new, fn)
            try:
                if (taskport.is_reparse_point(src)
                        or taskport.is_reparse_point(dst)):
                    plan.append({"name": fn, "src": src, "dst": dst,
                                 "size": 0, "action": "conflict"})
                    continue
            except ValueError:
                plan.append({"name": fn, "src": src, "dst": dst,
                             "size": 0, "action": "conflict"})
                continue
            s_ok, d_ok = os.path.exists(src), os.path.exists(dst)
            if not s_ok and not d_ok:
                continue                       # 两边都不在：不属于本批
            if not s_ok:
                action, size = "skip", os.path.getsize(dst)
            else:
                ssize = os.path.getsize(src)
                size = os.path.getsize(dst) if d_ok else ssize
                if d_ok:
                    if fn.endswith((".meta", ".done")):
                        try:
                            same = (
                                pathlib.Path(src).read_bytes()
                                == pathlib.Path(dst).read_bytes()
                            )
                        except OSError:
                            same = False
                    else:
                        same = size == ssize
                    action = "clean" if same else "conflict"
                else:
                    action = "move"
            plan.append({"name": fn, "src": src, "dst": dst,
                         "size": size, "action": action})
            total_bytes += size
    return plan, total_bytes


def copy_file_chunked(src, dst_tmp, on_bytes, *, chunk_size):
    """跨卷分块拷贝（T50）：以 chunk_size 循环读 src 写到 dst_tmp，
    每块 flush（不要求 fsync），每块回调 on_bytes(本文件已拷字节)。
    读到 EOF 结束。测试缝：TR harness 可包本函数注入慢盘节拍/计数器。"""
    got = 0
    with open(src, "rb") as f, open(dst_tmp, "wb") as g:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            g.write(block)
            g.flush()
            got += len(block)
            on_bytes(got)
    return got


def _move_identity(path):
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or taskport.is_reparse_point(path):
        raise OSError("文件类型已变化，已停止移动")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _require_move_identity(path, expected):
    if _move_identity(path) != expected:
        raise OSError("移动期间文件已变化，已保留源文件，请核对后重试")


def _move_same_volume(src, dst):
    """Allow a Windows reader to release a sharing lock without resubmitting the job."""
    if os.name != "nt":
        # A POSIX rename could replace a file created since planning.
        # Publish without replacement or fail with the source intact.
        os.link(src, dst)
        os.unlink(src)
        return

    original = _move_identity(src)
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8):
        try:
            os.rename(src, dst)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) != 32:
                raise
            time.sleep(delay)
            if _move_identity(src) != original:
                raise
    # On Windows rename refuses to replace a destination created during the wait.
    os.rename(src, dst)


def _verify_existing_copy(src, dst):
    # Only ambiguous retries read both files. A size match is not proof of ownership.
    with open(src, "rb") as left, open(dst, "rb") as right:
        while True:
            block = left.read(1024 * 1024)
            if block != right.read(1024 * 1024):
                raise FileExistsError("目标文件内容不同，已保留两份文件")
            if not block:
                return


def destination_conflict(folder, items, *, allow_missing=False):
    """Check the whole batch before associating any existing path with an item."""
    try:
        path = pathlib.Path(folder)
        taskport.check_download_root(path)
        if not path.is_absolute() or path.resolve() != path:
            raise ValueError("non-canonical folder")
        names = {taskport.validate_media_name(item["name"]).casefold() for item in items}
        try:
            entries = os.scandir(path)
        except FileNotFoundError:
            if not allow_missing:
                raise
            # A cleaned channel directory may be absent. Do not recreate it
            # or accept a broken link or a missing grant as an empty folder.
            parent = path
            while not parent.exists():
                if taskport.is_reparse_point(parent) or parent == parent.parent:
                    raise ValueError("invalid folder")
                parent = parent.parent
            taskport.check_download_root(parent)
            if not parent.is_dir() or not os.access(parent, os.R_OK | os.W_OK | os.X_OK):
                raise PermissionError("unavailable parent")
            return None
        with entries:
            for entry in entries:
                key = entry.name.casefold()
                if (key in names or key.removesuffix(".dl") in names
                        or key.removesuffix(".dl.meta") in names
                        or (key.endswith(".done") and ".dl.part" in key
                            and key.rsplit(".dl.part", 1)[0] in names)):
                    return "目标目录已有同名文件或下载分片，请选择其他目录。"
    except (KeyError, TypeError, ValueError, OSError, RuntimeError):
        return "无法核对目标目录，请检查目录授权。"
    return None


def history_conflict(task, keys, default_source):
    selected = set(keys)
    retired = [item for item in task.get("items", []) if item.get("history_only") is True
               and (item.get("src", default_source), item.get("msg")) in selected]
    return destination_conflict(task.get("folder"), retired, allow_missing=True) if retired else None


def change_folder(task, new_path, move_files=False, progress=None, *,
                  norm_dir, save_task, move_lock, moving_tasks,
                  plan_move_files, copy_file_chunked):
    """修改任务保存目录（T50 重写，清除 P0-1 半截指向）。

    返回 dict（不再返回元组；两个调用点 gui.edit_task / TUI task_edit_flow
    均按此契约使用）：
      成功/无变化：{"ok": True, "unchanged": bool, "moved": [名...],
                    "skipped": [名...], "pending": [], "error": ""}
      失败（单文件失败即停）：{"ok": False, "unchanged": False,
                    "moved": [...], "skipped": [...], "pending": [...],
                    "error": "文件名: ErrorType: msg"}
    清单元素一律用 basename（ti 文件名本身，含 .dl/.partN.done 后缀）。

    P0-1 语义：task["folder"] 仅在全部文件确认到目标后一次性更新落盘；
    单文件失败即停、不再动后续文件，folder 仍指旧路径——可再次发起，
    仅目标存在时跳过。同名同大小且源文件仍存在时，先逐块比对内容。

    progress：可调用 progress(done, total, bytes_done, bytes_total, name)。
    帧序：开工一次 (0, n, 0, total_bytes, "")；每文件开始
    (i-1, n, 累计, total_bytes, name) 与搬完 (i, n, 累计, total_bytes,
    name)（skipped/clean 同样两帧、无 IO）；跨卷分块期间每块追加
    (i-1, n, 此前累计+本文件已拷, total_bytes, name)。done/bytes_done
    全程非递减，末帧即 (n, n, total_bytes, total_bytes)（最后文件的
    完成帧）。name 为 basename、超长截断 80 字符；回调异常 try 吞掉。"""
    # SMB folder is the delivery spool, including any partial downloads.
    # Reject even malformed metadata before touching the requested path.
    if "smb_destination" in task:
        return {"ok": False, "unchanged": True, "moved": [], "skipped": [],
                "pending": [], "error": "SMB 任务的本地暂存目录和目标不能通过任务编辑修改。"}
    try:
        taskport.check_download_root(pathlib.Path(new_path))
        if move_files:
            taskport.check_download_root(pathlib.Path(task["folder"]))
    except (OSError, RuntimeError):
        return {"ok": False, "unchanged": True, "moved": [], "skipped": [],
                "pending": [], "error": "下载目录授权已失效，请重新授权或只修改保存位置。"}
    new_path = norm_dir(new_path)
    os.makedirs(new_path, exist_ok=True)
    old = norm_dir(task["folder"])
    # Case aliases, short names and mount aliases can refer to the same
    # directory. Never schedule duplicate cleanup against that directory.
    same_dir = new_path == old
    if not same_dir and (move_files or not taskport.nas_scope_active()):
        try:
            same_dir = os.path.samefile(old, new_path)
        except OSError:
            if move_files:
                return {"ok": False, "unchanged": True, "moved": [], "skipped": [],
                        "pending": [], "error": "无法确认目录位置，未移动文件"}
    if same_dir:
        return {"ok": True, "unchanged": True, "moved": [], "skipped": [],
                "pending": [], "error": ""}

    def _emit(done, total, bd, bt, name):
        if progress is None:
            return
        try:
            progress(done, total, bd, bt, name)
        except Exception:
            pass

    retire_completed = False
    if not move_files and taskport.nas_scope_active():
        # A new grant permits access to a directory, not adoption of existing
        # media or resume markers based on a basename alone.
        error = destination_conflict(new_path, task["items"])
        if error:
            return {"ok": False, "unchanged": True, "moved": [], "skipped": [],
                    "pending": [], "error": error}
        try:
            taskport.check_download_root(pathlib.Path(old))
        except (OSError, RuntimeError):
            retire_completed = True

    def persist_folder():
        updated = dict(task, folder=new_path)
        updated["items"] = [dict(item) for item in task.get("items", [])]
        for item in updated["items"]:
            item.pop("interpolation", None)
            if retire_completed and item.get("status") in ("done", "exists"):
                item["history_only"] = True
        if save_task(updated, force=True) is False:
            return False
        task["folder"] = new_path
        for item, persisted in zip(task.get("items", []), updated["items"]):
            item.pop("interpolation", None)
            if persisted.get("history_only") is True:
                item["history_only"] = True
        return True

    if not move_files:
        if not persist_folder():
            return {"ok": False, "unchanged": True, "moved": [], "skipped": [],
                    "pending": [], "error": "任务清单保存失败，原目录未变，请检查写入权限和可用空间"}
        return {"ok": True, "unchanged": False, "moved": [], "skipped": [],
                "pending": [], "error": ""}

    # ---- 搬运：进入进程级移动表（防同任务并发两个搬运，TUI/GUI 共用）----
    tid = task["id"]
    with move_lock:
        if tid in moving_tasks:
            return {"ok": False, "unchanged": False, "moved": [],
                    "skipped": [], "pending": [],
                    "error": "目录正在移动中，请勿重复提交"}
        moving_tasks.add(tid)
    try:
        plan, total_bytes = plan_move_files(task, new_path)
        conflicts = [c for c in plan if c["action"] == "conflict"]
        if conflicts:
            # 大小冲突：确定性失败，立即停（两文件都不动，不写盘）
            c = conflicts[0]
            ssize = os.path.getsize(c["src"])
            return {"ok": False, "unchanged": False, "moved": [],
                    "skipped": [p["name"] for p in plan
                                if p["action"] == "skip"],
                    "pending": [p["name"] for p in plan
                                if p["action"] != "skip"],
                    "error": (f"{c['name']}: 目标已存在但大小不一致"
                              f"（src {ssize} 字节/dst {c['size']} 字节），"
                              f"为避免覆盖已停止")}
        # 同卷判定（测试缝：TG_T50_FORCE_COPY=1 强制走分块拷贝分支，
        # 供单卷机器覆盖真实跨卷代码；生产禁设）
        force_copy = os.environ.get("TG_T50_FORCE_COPY") == "1"
        same_volume = (not force_copy
                       and os.stat(old).st_dev == os.stat(new_path).st_dev)
        # 测试缝：TG_T50_FAIL_AT=k 时第 k 个（1-based）实际搬运动作
        # （同卷 rename / 跨卷拷贝）开始处抛 OSError，供半截故障注入；
        # 生产禁设。skip/clean 不计动作序号。
        fail_at = None
        if (os.environ.get("TG_T50_FAIL_AT", "").strip().lstrip("-")
                .isdigit()):
            fail_at = int(os.environ["TG_T50_FAIL_AT"])
        n = len(plan)
        moved, skipped, action_no = [], [], 0
        done = 0
        bytes_done = 0
        _emit(0, n, 0, total_bytes, "")
        for idx, ent in enumerate(plan):
            fn, act, size = ent["name"], ent["action"], ent["size"]
            disp = fn[:80]
            _emit(done, n, bytes_done, total_bytes, disp)   # 文件开始帧
            try:
                taskport.check_download_root(pathlib.Path(task["folder"]))
                taskport.check_download_root(pathlib.Path(new_path))
                if act == "skip":
                    skipped.append(fn)
                elif act == "clean":
                    # 上次拷贝已完成但漏删 src：删 src 即完成，计入 moved
                    if os.path.samefile(old, new_path):
                        raise OSError("源目录和目标目录相同，已停止移动")
                    original = _move_identity(ent["src"])
                    existing = _move_identity(ent["dst"])
                    _verify_existing_copy(ent["src"], ent["dst"])
                    _require_move_identity(ent["dst"], existing)
                    _require_move_identity(ent["src"], original)
                    os.remove(ent["src"])
                    moved.append(fn)
                else:                                      # move
                    action_no += 1
                    if fail_at is not None and action_no == fail_at:
                        raise OSError("[T50 fault injection]")
                    if same_volume:
                        _move_same_volume(ent["src"], ent["dst"])
                    else:
                        original = _move_identity(ent["src"])
                        fd, tmp = tempfile.mkstemp(dir=new_path, suffix=".t50tmp")
                        try:
                            os.close(fd)
                            base = bytes_done
                            copy_file_chunked(
                                ent["src"], tmp,
                                lambda got, _b=base, _d=done, _nm=disp:
                                    _emit(_d, n, _b + got, total_bytes, _nm))
                            copied = _move_identity(tmp)
                            if copied[2] != original[2]:
                                raise OSError("副本大小与源文件不符，已保留源文件")
                            _require_move_identity(ent["src"], original)
                            _move_same_volume(tmp, ent["dst"])
                        except Exception:
                            try:
                                os.remove(tmp)
                            except OSError:
                                pass
                            raise
                        # Publication may have waited on a Windows sharing lock.
                        # Recheck both paths before removing the original.
                        _require_move_identity(ent["dst"], copied)
                        _require_move_identity(ent["src"], original)
                        os.remove(ent["src"])
                    moved.append(fn)
            except Exception as e:
                msg = str(e)[:200]
                pending = [fn] + [p["name"] for p in plan[idx + 1:]
                                  if p["action"] != "skip"]
                return {"ok": False, "unchanged": False, "moved": moved,
                        "skipped": skipped, "pending": pending,
                        "error": f"{fn}: {type(e).__name__}: {msg}"}
            done += 1
            bytes_done += size
            _emit(done, n, bytes_done, total_bytes, disp)  # 文件完成帧
        # 全部确认到目标：folder 一次性更新落盘（仍在 moving_tasks 内）
        if not persist_folder():
            return {"ok": False, "unchanged": False, "moved": moved,
                    "skipped": skipped, "pending": [],
                    "error": f"文件已在 {new_path}，任务清单保存失败。请检查写入权限和可用空间后重新选择该目录保存。"}
        return {"ok": True, "unchanged": False, "moved": moved,
                "skipped": skipped, "pending": [], "error": ""}
    finally:
        with move_lock:
            moving_tasks.discard(tid)


def remove_task_media(task, keys, *, item_key, remove_items):
    """Best-effort local media and resume-artifact removal, then update task."""
    for ti in task["items"]:
        if item_key(ti) in keys and ti.get("history_only") is not True:
            try:
                target = taskport.resolve_item_path(
                    task["folder"], ti["name"])
            except ValueError:
                continue
            artifacts = [
                target,
                pathlib.Path(str(target) + ".dl"),
                pathlib.Path(str(target) + ".dl.meta"),
            ]
            marker_prefix = target.name + ".dl.part"
            try:
                with os.scandir(target.parent) as entries:
                    artifacts.extend(
                        pathlib.Path(entry.path) for entry in entries
                        if entry.name.startswith(marker_prefix)
                        and entry.name.endswith(".done")
                    )
            except OSError:
                pass
            for artifact in artifacts:
                try:
                    if taskport.is_reparse_point(artifact):
                        if os.name == "nt" and artifact.is_dir():
                            os.rmdir(artifact)
                        else:
                            os.remove(artifact)
                    elif artifact.is_file():
                        os.remove(artifact)
                except OSError:
                    pass
    return remove_items(task, keys)
