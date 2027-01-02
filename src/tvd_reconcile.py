"""Local task reconciliation and generation-bound resume artifact repair."""
from tvd_models import Task, SessionSnapshot, transition_item

import glob
import hashlib
import os
import pathlib

import taskport


def reconcile_artifacts(folder, ti, *, finished_ok, task=None, part_size,
                        default_source, resume_identity, read_resume_json,
                        manifest_matches, marker_payload):
    """Repair only this item's strictly named resume artifacts.

    A .dl file is resumable only with a matching generation manifest. Each
    .partN.done record must also match that manifest, media identity, size,
    part layout, and exact byte range. Legacy markers are invalid. Symlinks
    and Windows reparse points are unlinked as links only; their targets are
    never read, followed, or deleted.
    """
    folder = pathlib.Path(folder)
    name = ti["name"]
    size = ti.get("size") or 0
    work = folder / (name + ".dl")
    meta = folder / (name + ".dl.meta")
    prefix = name + ".dl.part"
    found = sorted(folder.glob(glob.escape(name) + ".dl.part*.done"))
    purged = trimmed = kept = work_removed = 0

    def _safe_remove(p):
        assert p.parent == folder, f"对账工件越界: {p}"
        try:
            os.remove(p)
            return True
        except OSError:
            # Windows directory junctions are reparse points but require
            # rmdir to unlink the junction itself (never the target).
            try:
                if taskport.is_reparse_point(p) and p.is_dir():
                    os.rmdir(p)
                    return True
            except OSError:
                pass
            return False

    work_link = taskport.is_reparse_point(work)
    meta_link = taskport.is_reparse_point(meta)
    if finished_ok:
        for p in found:
            if _safe_remove(p):
                purged += 1
        if (work.exists() or work_link) and _safe_remove(work):
            work_removed += 1
        if (meta.exists() or meta_link) and _safe_remove(meta):
            work_removed += 1
        return purged, trimmed, kept, work_removed
    if size == 0:
        return purged, trimmed, kept, work_removed

    if work_link:
        if _safe_remove(work):
            work_removed += 1
        work_ok = False
    else:
        try:
            work_ok = work.is_file() and work.stat().st_size == size
        except OSError:
            work_ok = False
    if not work_ok:
        for p in found:
            if _safe_remove(p):
                purged += 1
        if (meta.exists() or meta_link) and _safe_remove(meta):
            work_removed += 1
        return purged, trimmed, kept, work_removed

    identity = resume_identity(
        task, ti["msg"], ti.get("src", default_source), name)
    manifest = None if meta_link else read_resume_json(meta)
    actual_identity = manifest.get("identity") if isinstance(manifest, dict) else None
    # Small files use a distinct range size and tag the Telegram document ID.
    # The saved task JSON has no document ID; reconciliation only validates
    # local provenance. The live transfer still verifies the current remote
    # document ID matches before it can reuse these blocks.
    small_verified = (
        isinstance(actual_identity, dict)
        and actual_identity.get("method") == "small-verified-v1"
        and 512 * 1024 < size <= 4 * 1024 * 1024
        and type(actual_identity.get("document_id")) is int
        and actual_identity["document_id"] > 0
    )
    if small_verified:
        part_size = 512 * 1024
        identity.update(method="small-verified-v1",
                        document_id=actual_identity["document_id"])
    nparts = -(-size // part_size)
    if not manifest_matches(
            manifest, identity, size, part_size, nparts):
        # Missing/corrupt/foreign manifests invalidate every completion marker.
        for p in found:
            if _safe_remove(p):
                purged += 1
        if (meta.exists() or meta_link) and _safe_remove(meta):
            work_removed += 1
        return purged, trimmed, kept, work_removed

    for p in found:
        if taskport.is_reparse_point(p):
            if _safe_remove(p):
                trimmed += 1
            continue
        token = p.name[len(prefix):-len(".done")]
        if (not token.isdigit() or str(int(token)) != token
                or int(token) >= nparts):
            if _safe_remove(p):
                trimmed += 1
            continue
        idx = int(token)
        off = idx * part_size
        ln = min(part_size, size - off)
        expected = marker_payload(manifest, idx, off, ln)
        if small_verified:
            try:
                if taskport.is_reparse_point(work):
                    raise OSError("unsafe download work file")
                with work.open("rb") as handle:
                    handle.seek(off)
                    block = handle.read(ln)
                if len(block) == ln:
                    expected["sha256"] = hashlib.sha256(block).hexdigest()
            except OSError:
                pass
        if (not small_verified or "sha256" in expected) and read_resume_json(p) == expected:
            kept += 1
        elif _safe_remove(p):
            trimmed += 1
    return purged, trimmed, kept, work_removed

def reconcile_task(task, *, part_size, done_statuses, active_statuses,
                   promotable_statuses, reconcile_artifacts):
    """启动对账（T23 重写，FR-10/AC-7）：按磁盘事实全量重建——成品/
    .dl/.meta/.partN.done 的代次、身份、范围和大小核对；崩溃活动态
    （downloading 残留）回 pending；反向补登（成品在且大小匹配的未终态
    →exists）；残留分片工件修复（孤儿 purge / 越界畸形 trim / stale 清理）。
    纯磁盘、零网络、幂等（无实际变更时 changed=0，异常路径仍输出诊断）；skipped 是用户
    意图终态永不自动改。机读日志前缀 [reconcile]（仅任务 id/msg id/
    状态名/字节数，禁文件名与敏感信息）。返回计数 dict：
    {"changed": 变更条目数, "reset": 重置 pending 条数,
     "promote": 补登 exists 条数, "markers": purge+trim 删除标记数,
     "stale_work": 成品匹配清理的 work+markers 文件数}。"""
    folder = pathlib.Path(task["folder"])
    taskport.check_download_root(folder)
    tid = task.get("id", "?")
    stats = {"changed": 0, "reset": 0, "promote": 0,
             "markers": 0, "stale_work": 0}
    touched = set()

    def _ev(kind, ti, from_st=None, to_st=None, detail=None, *, changed=True):
        line = f"[reconcile] task={tid} item={ti.get('msg')} kind={kind}"
        if from_st is not None:
            line += f" from={from_st}"
        if to_st is not None:
            line += f" to={to_st}"
        if detail is not None:
            line += f" detail={detail}"
        print(line)
        if changed:
            touched.add(ti.get("msg"))

    for ti in task["items"]:
        try:
            name = taskport.validate_media_name(ti.get("name"))
        except ValueError as exc:
            if ti.get("status") not in ("failed", "skipped"):
                transition_item(ti, "failed", cause="reconcile")
                ti["error"] = f"文件名不安全，已拒绝访问：{exc}"
                _ev("reject_name", ti, detail=type(exc).__name__)
            continue
        # Explicitly retired media is a historical completion, not an
        # interrupted transfer. Do not queue it or purge related artifacts.
        if (ti.get("history_only") is True and ti.get("status") in done_statuses
                and "smb_destination" not in task):
            continue
        raw_target = folder / name
        target_unsafe = False
        try:
            target = taskport.resolve_item_path(folder, name)
        except ValueError as exc:
            # Do not stat/open a symlink, reparse point, or escaped target.
            target = raw_target
            target_unsafe = True
            _ev("reject_target", ti, detail=type(exc).__name__, changed=False)
        size = ti.get("size") or 0
        try:
            finished = (not target_unsafe and target.exists() and (
                size == 0 or target.stat().st_size == size))
        except OSError:
            finished = False
        st = ti["status"]
        # ---- 状态判定（判定表；skipped 永不自动改） ----
        if target_unsafe:
            if st not in ("pending", "skipped"):
                transition_item(ti, "pending", cause="reconcile")
                ti.pop("error", None)
                _ev("reset_unsafe_target", ti, from_st=st,
                    to_st="pending")
                stats["reset"] += 1
        elif finished:
            if st in promotable_statuses:       # done/exists/skipped 不动
                transition_item(ti, "exists", cause="reconcile")
                ti.pop("error", None)
                _ev("promote_exists", ti, from_st=st, to_st="exists")
                stats["promote"] += 1
        elif target.exists():                    # 成品在但大小不符
            if st not in ("pending", "skipped"):
                try:
                    got = target.stat().st_size
                except OSError:
                    got = -1
                transition_item(ti, "pending", cause="reconcile")
                ti.pop("error", None)
                _ev("reset_size", ti, from_st=st, to_st="pending",
                    detail=f"{got}/{size}")
                stats["reset"] += 1
        else:                                    # 成品缺失
            if st in done_statuses:
                transition_item(ti, "pending", cause="reconcile")
                ti.pop("error", None)
                _ev("reset_missing", ti, from_st=st, to_st="pending")
                stats["reset"] += 1
            elif st in active_statuses:         # 崩溃活动态回 pending
                transition_item(ti, "pending", cause="reconcile")
                ti.pop("error", None)
                _ev("active_reset", ti, from_st=st, to_st="pending")
                stats["reset"] += 1
        # ---- 工件修复（与 status 无关，凡无匹配成品时执行；
        #      成品匹配时清 replace 后清理窗口残留） ----
        try:
            purged, trimmed, kept, work_removed = reconcile_artifacts(
                folder, ti, finished_ok=finished, task=task)
        except OSError:
            purged = trimmed = kept = work_removed = 0
        if finished:
            if purged or work_removed:
                _ev("stale_work", ti, detail=f"{purged}/{work_removed}")
                stats["stale_work"] += purged + work_removed
        else:
            if purged or work_removed:
                _ev("markers_purge", ti,
                    detail=f"{purged}/{-(-size // part_size)} meta={work_removed}")
                stats["markers"] += purged + work_removed
            if trimmed:
                _ev("markers_trim", ti, detail=f"{trimmed}/{kept}")
                stats["markers"] += trimmed

    stats["changed"] = len(touched)
    if touched:
        print(f"[reconcile] task={tid} changed={stats['changed']} "
              f"reset={stats['reset']} promote={stats['promote']} "
              f"markers={stats['markers']} "
              f"stale_work={stats['stale_work']}")
    return stats
