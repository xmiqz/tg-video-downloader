"""Single-item download orchestration with explicit application dependencies."""
import asyncio
import glob
import os
from dataclasses import dataclass
from typing import Callable

from telethon.errors import FileReferenceExpiredError, FloodPremiumWaitError, FloodWaitError
import taskport
from tvd_download_errors import DeterministicDownloadError
from tvd_io import run_blocking
from tvd_smb_delivery import SmbPublishReviewRequired


@dataclass(frozen=True)
class DownloadPolicy:
    default_source: str
    refresh_max: int
    flood_spare: int
    backoff: tuple[float, ...]
    backoff_cap: float


@dataclass(frozen=True)
class DownloadHooks:
    validate_target: Callable
    metadata_paths: Callable
    existing_matches: Callable
    exec_cap: Callable
    resolve_retries: Callable
    parallel_download: Callable
    simple_download: Callable
    identity: Callable
    hash_file: Callable
    write_metadata: Callable
    retry_log: Callable
    describe_exception: Callable
    refresh_record: Callable
    classify_error: Callable
    retry_sleep: Callable
    control: Callable
    pause_error: type[Exception]
    remove_error: type[Exception]
    skip_error: type[Exception]
    flood_error: type[Exception] = FloodWaitError
    reference_error: type[Exception] = FileReferenceExpiredError
    deliver_verified: Callable | None = None


def _remove_download_artifacts(target):
    for path in glob.glob(glob.escape(target) + ".dl*"):
        try:
            os.remove(path)
        except OSError:
            pass


def _finalize_download(target, item, state, hooks):
    """Commit target identity only after the completed file is published."""
    target = hooks.validate_target(target, item, state)
    identity = hooks.identity(item, state, target)
    digest = hooks.hash_file(target)
    if not hooks.write_metadata(target, identity, digest):
        raise OSError("已有身份记录与本次下载不匹配")
    return True


async def _deliver_verified_download(target, item, state, hooks):
    # Bound delivery comes only from a trusted startup route. The source here
    # must already have the verified local task identity and content receipt.
    try:
        if await run_blocking(hooks.deliver_verified, target, item, state,
                             return_on_cancel_if=lambda verified: verified is True) is True:
            return "ok"
    except SmbPublishReviewRequired:
        return "fail", "SMB publish needs read-back before retry; verified local spool was kept."
    except (OSError, ValueError, TypeError, DeterministicDownloadError):
        pass
    return "fail", "SMB delivery did not complete; verified local spool was kept."


async def download_one(client, item, target, ctl, state=None, *, policy, hooks):
    """返回 ok / skipped / skip-exists / paused / removed / ('fail', reason)

    T22 重试分类（§2 行为契约，入口/返回词表与现状一致）：
      - flood：严格等待（UI 走 mon.enter_flood；无 mon 时句柄 sleep
        seconds+1），不消耗任何重试预算，等待后原 attempt 重新执行；
      - reference：独立刷新预算（单条上限 policy.refresh_max=3），成功
        刷新后重下且不占瞬时次数；第 4 次过期=确定性失败；刷新动作
        异常按分类落入 deterministic（立即失败）/transient（占一次
        瞬时预算并按退避）口径；
      - deterministic：立即 fail（零 sleep）；
      - transient：policy.backoff 3/6/12 封顶 12s，总尝试次数=有效
        retries（默认 RETRIES=3；params.retries 0..8 任务级可配，
        cfg['retries'] 全局可选），上限即 failed（不自动重入队）。
    机读日志前缀 [retry]（一行一条，仅 msg id/异常类名/秒数）。"""
    size = item["size"]
    mon = state["monitor"] if state else None
    try:
        target = await run_blocking(hooks.validate_target, target, item, state)
    except DeterministicDownloadError as exc:
        return "fail", str(exc)
    key = (item.get("src", policy.default_source), item["msg"].id)
    mid = item["msg"].id
    sess = (state or {}).get("session")
    cfg = (state or {}).get("cfg") if state else None

    meta_dir, meta_path = hooks.metadata_paths(target)
    if await run_blocking(os.path.lexists, target):
        if await hooks.existing_matches(target, item, state):
            if hooks.deliver_verified is not None:
                return await _deliver_verified_download(target, item, state, hooks)
            return "skip-exists"
        return (
            "fail",
            "目标文件已存在，但无法验证它属于当前 Telegram 媒体；"
            "为保护原文件，本次未覆盖或删除。请先重命名/移走原文件后重试。",
        )
    meta_dir_reparse, meta_path_reparse, meta_exists, meta_dir_exists, meta_dir_is_dir = await asyncio.gather(
        run_blocking(taskport.is_reparse_point, meta_dir),
        run_blocking(taskport.is_reparse_point, meta_path),
        run_blocking(meta_path.exists),
        run_blocking(meta_dir.exists),
        run_blocking(meta_dir.is_dir))
    if (meta_dir_reparse or meta_path_reparse or meta_exists
            or (meta_dir_exists and not meta_dir_is_dir)):
        return (
            "fail",
            "下载身份元数据路径异常或存在孤立记录；为避免覆盖，"
            "请检查下载目录中的 .tgvd-meta 后重试。",
        )

    def _task_for_retries():
        return getattr(sess, "task", None) if sess is not None else None

    async def _fail(info):
        """统一失败出口：默认界面只见友好文案，technical 仅存字段。"""
        info = dict(info)
        if (info.get("retryable")
                and "已自动重试" not in info["message"]
                and "已自动重置" not in info["message"]):
            info["message"] += (
                "；已自动重试 " + str(exec_cap) + " 次；已下载进度保留")
        if mon:
            await mon.error(
                key, info["message"], code=info["code"],
                retryable=info["retryable"], action=info["action"],
                retry_after=info["retry_after"],
                attempt=transient_attempt, max_attempts=exec_cap,
                technical=info["technical"])
        return "fail", info["message"], info

    async def _wait_for_flood(e):
        # The wait has its own safety cap and does not consume a normal retry.
        hooks.retry_log(f"kind=flood id={mid} seconds={e.seconds}")
        if not mon:
            await hooks.retry_sleep(e.seconds + 1)
            return None
        await mon.error(key, f"\u9650\u901f\u7b49\u5f85 {e.seconds}s")
        try:
            await mon.enter_flood(
                e.seconds, "downloading",
                probe=lambda: hooks.control(ctl, state))
        except hooks.pause_error:
            # A target published by another task must not be deleted.
            return "paused"
        except (hooks.remove_error, hooks.skip_error) as ce:
            await run_blocking(_remove_download_artifacts, target)
            return "removed" if isinstance(ce, hooks.remove_error) else "skipped"
        return None

    # The overall loop is finite even when upstream reports repeated waits.
    transient_attempt = 0
    ref_refresh = 0
    base_tries = hooks.exec_cap(hooks.resolve_retries(_task_for_retries(), cfg))
    for _round in range(base_tries + policy.refresh_max + policy.flood_spare):
        # 每 attempt 头重取有效 retries（正在下载的条目改
        # params.retries/cfg 后下次重试即生效——edit_task live 同步依
        # 赖此行为）。0=不重试即仅 1 次尝试在此兑现（见 hooks.exec_cap）。
        tries = hooks.resolve_retries(_task_for_retries(), cfg)
        exec_cap = hooks.exec_cap(tries)
        # 新一轮尝试开始即清掉上一轮的“限速等待/Ns 后重试”提示：
        # 否则本次成功后旧报错仍残留在卡片上。
        if mon:
            await mon.error(key, "")
        try:
            # Each retry revalidates the final target, not just the import-time
            # name, so a changed symlink/reparse point cannot be followed.
            target = await run_blocking(hooks.validate_target, target, item, state)
            if size > 4 * 1024 * 1024:
                await hooks.parallel_download(client, item, target, ctl, state)
            else:
                await hooks.simple_download(client, item, target, ctl, state)
            # Once publication begins, finish the hash + identity sidecar as
            # one commit. If cancellation races this commit, drain it and only
            # suppress cancellation when the metadata record is durable.
            try:
                await run_blocking(
                    _finalize_download, target, item, state, hooks,
                    return_on_cancel_if=lambda committed: committed is True)
            except DeterministicDownloadError:
                raise
            except (OSError, ValueError, TypeError) as exc:
                return (
                    "fail",
                    "文件已下载并保留，但身份校验记录写入失败；"
                    f"请检查下载目录权限和磁盘空间（{type(exc).__name__}）。",
                )
            if hooks.deliver_verified is not None:
                return await _deliver_verified_download(target, item, state, hooks)
            return "ok"
        except hooks.pause_error:
            # Downloads publish only completed staging files with no-replace.
            # A final target may have appeared after preflight; never delete it.
            return "paused"
        except hooks.remove_error:
            # 移除：清理 .dl 临时文件与标记，条目随后从清单删除（成品保留）
            await run_blocking(_remove_download_artifacts, target)
            return "removed"
        except hooks.skip_error:
            # 用户主动跳过：清理 .dl 临时文件与完成标记，不保留
            await run_blocking(_remove_download_artifacts, target)
            return "skipped"
        except hooks.reference_error:
            # 文件引用过期（T49 刷新 + T22 独立预算）：成功刷新→重下
            # 不占任何预算；上限后→确定性失败（reason 含刷新上限）；
            # 刷新异常按分类落入 deterministic（立即失败）/transient
            # （占一次瞬时预算并退避）口径（消息文本透传）。
            if ref_refresh >= policy.refresh_max:
                hooks.retry_log(f"giveup id={mid} reason=refresh_cap")
                return await _fail(hooks.describe_exception(
                    RuntimeError("文件引用刷新已达上限"),
                    attempt=transient_attempt, max_attempts=exec_cap))
            hooks.retry_log(f"kind=reference id={mid} "
                       f"refresh={ref_refresh + 1}/{policy.refresh_max}")
            if mon:
                await mon.set_phase("refreshing", f"#{mid}")
            try:
                if sess is None:
                    raise RuntimeError("会话缺失，无法刷新文件引用")
                await hooks.refresh_record(client, sess, item)
            except (hooks.flood_error, FloodPremiumWaitError) as e:
                stopped = await _wait_for_flood(e)
                if stopped is not None:
                    return stopped
                continue
            except Exception as rexc:
                if mon:
                    # The refresh phase is over; its failure belongs to this item.
                    await mon.set_phase("downloading")
                rkind = hooks.classify_error(rexc)
                if rkind == "deterministic":
                    hooks.retry_log(f"kind=deterministic id={mid} fail_fast=1 "
                               f"exc={type(rexc).__name__}")
                    hooks.retry_log(f"giveup id={mid} reason=deterministic")
                    return await _fail(hooks.describe_exception(
                        rexc, attempt=transient_attempt,
                        max_attempts=exec_cap))
                # transient（及同名怪例→旧通用退化口径）：
                # 第 k=ta+1 个瞬时错误；k==exec_cap 即本尝试为第
                # exec_cap 次（总尝试上限）的失败——直接 giveup。
                if transient_attempt + 1 >= exec_cap:
                    hooks.retry_log(f"giveup id={mid} reason=exhausted")
                    return await _fail(hooks.describe_exception(
                        rexc, attempt=transient_attempt + 1,
                        max_attempts=exec_cap))
                wait = (policy.backoff[transient_attempt]
                        if transient_attempt < len(policy.backoff)
                        else policy.backoff_cap)
                transient_attempt += 1
                hooks.retry_log(f"kind=transient id={mid} "
                           f"attempt={transient_attempt}/{tries} "
                           f"wait={wait:g} exc={type(rexc).__name__}")
                info = hooks.describe_exception(
                    rexc, attempt=transient_attempt, max_attempts=tries,
                    retry_after=wait)
                if mon:
                    await mon.error(
                        key, f"{info['message']}；约 {wait:g} 秒后自动重试"
                             f"（{transient_attempt}/{tries}）",
                        code=info["code"], retryable=info["retryable"],
                        action=info["action"], retry_after=wait,
                        attempt=transient_attempt, max_attempts=tries,
                        technical=info["technical"])
                await hooks.retry_sleep(wait)
                continue
            ref_refresh += 1
            if mon:
                await mon.set_phase("downloading", "引用已刷新")
            # 刷新成功：重下不占任何预算
        except (hooks.flood_error, FloodPremiumWaitError) as e:
            stopped = await _wait_for_flood(e)
            if stopped is not None:
                return stopped
        except Exception as e:
            # T22：先分类。deterministic→零 sleep 快失败；control 真类
            # （hooks.pause_error 等）有专属 except 前置、BaseException 天然穿透——
            # 到不了此分支；同名怪例（名字判定为 control/flood 但类型
            # 不匹配者）按现状旧通用语义退避（分类器不截留，TR-22.8）。
            kind = hooks.classify_error(e)
            if kind == "deterministic":
                hooks.retry_log(f"kind=deterministic id={mid} fail_fast=1 "
                           f"exc={type(e).__name__}")
                hooks.retry_log(f"giveup id={mid} reason=deterministic")
                return await _fail(hooks.describe_exception(
                    e, attempt=transient_attempt, max_attempts=exec_cap))
            # transient：第 k=ta+1 个瞬时错误；k==exec_cap 即本尝试为
            # 第 exec_cap 次（总尝试上限）的失败——到达上限即 fail。
            if transient_attempt + 1 >= exec_cap:
                hooks.retry_log(f"giveup id={mid} reason=exhausted")
                return await _fail(hooks.describe_exception(
                    e, attempt=transient_attempt + 1,
                    max_attempts=exec_cap))
            wait = (policy.backoff[transient_attempt]
                    if transient_attempt < len(policy.backoff)
                    else policy.backoff_cap)
            transient_attempt += 1
            hooks.retry_log(f"kind=transient id={mid} "
                       f"attempt={transient_attempt}/{tries} "
                       f"wait={wait:g} exc={type(e).__name__}")
            info = hooks.describe_exception(
                e, attempt=transient_attempt, max_attempts=tries,
                retry_after=wait)
            if mon:
                # Concurrent items can still transfer. Do not leave this
                # item's backoff message in the task-wide phase.
                await mon.error(
                    key, f"{info['message']}；约 {wait:g} 秒后自动重试"
                         f"（{transient_attempt}/{tries}）",
                    code=info["code"], retryable=info["retryable"],
                    action=info["action"], retry_after=wait,
                    attempt=transient_attempt, max_attempts=tries,
                    technical=info["technical"])
            await hooks.retry_sleep(wait)
    return await _fail(hooks.describe_exception(
        RuntimeError("重试次数用完"), attempt=exec_cap,
        max_attempts=exec_cap))
