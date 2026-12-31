"""Telegram account lifecycle, client views, health and rate-limit state."""
import asyncio
import os
import pathlib
import threading
import time
from dataclasses import dataclass
from typing import Callable

from telethon.errors import FloodPremiumWaitError

from tvd_tui_locale import text as _tr


ACCT_MAIN = "main"
ACCT_ALT = "alt1"
ACCT_IDS = ("main", "alt1")
ACCT_MARK = {"main": "[主]", "alt1": "[小]"}


@dataclass(frozen=True)
class AccountDependencies:
    """Application-owned configuration, storage, console and client hooks."""
    load_policy: Callable
    alt_configured: Callable
    session_path: Callable
    load_config: Callable
    telegram_client: Callable
    ask: Callable
    sent_code_delivery: Callable
    sent_code_hint: Callable
    paint: Callable
    prompt_manual_api: Callable
    validate_phone: Callable
    save_add_alt: Callable
    save_remove_alt: Callable
    any_active: Callable
    alt_session_files: Callable
    warm_sleep: Callable
    warm_log: Callable
    classify_error: Callable
    human_speed: Callable
    client_factory: Callable
    builtin_api_id: Callable
    builtin_api_hash: Callable
    yellow: Callable
    main_session_path: Callable
    hint_min_interval: Callable
    cooldown_max: Callable
    warm_poll_sec: Callable
    warm_hard_fail_max: Callable
    warm_unhealthy_backoff: Callable
    warm_transient_backoff: Callable
    warm_transient_backoff_max: Callable


class AccountUnavailable(Exception):
    """池内账号不可用（懒连接失败/未授权）：选号器据此跳过，
    worker 捕获后回退 main，不向上炸穿会话。"""


class AccountBusy(Exception):
    """池内忙拒绝（有活动下载/添加中）：调用方转 {"ok":False,"busy":True}。"""


class AccountDenied(BaseException):
    """池内信号：alt 对当前频道无权限（PRIVATE_ERROR_NAMES 命中），
    worker 捕获后仅一次回退 main。继承 BaseException 的依据：
    download_one 的通用分支是 `except Exception as e:`（3/6/12s 退避），
    Exception 子类会被吞进退避循环、到不了 worker 的回退分支；与
    CancelledError（同为 BaseException）"控制类信号穿透重试"的既有
    先例一致。抛出点仅 _ClientView（且仅 alt 启用 deny 转换），
    捕获点仅 worker，无裸 except 吞没风险。"""


class _ClientView:
    """池提供的客户端视图包装器：__getattr__ 透传，仅包
    iter_download/download_media/get_messages 三个方法。
    - FloodWaitError：note_flood 后原样 re-raise（download_one 现有
      except 链逐字保留，当前条目仍原号严格等待——FR-9 不变）；
    - PRIVATE_ERROR_NAMES 命中：deny_convert=True（alt）时转抛
      AccountDenied；main（deny_convert=False）保持现状原样上抛。
    """

    def __init__(self, client, pool, acct, deny_convert=False, *,
                 flood_error, private_names):
        self._flood_error = flood_error
        self._private_names = private_names
        self._client = client
        self._pool = pool
        self._acct = acct
        self._deny = deny_convert

    def __getattr__(self, name):
        return getattr(self._client, name)

    def _raise_maybe_deny(self, e):
        if self._deny and type(e).__name__ in self._private_names():
            raise AccountDenied(f"{self._acct} 无权限访问该频道") from e
        raise e

    def iter_download(self, media, *a, **kw):
        inner = self._client.iter_download(media, *a, **kw)

        async def _gen():
            it = inner.__aiter__()
            while True:
                try:
                    chunk = await it.__anext__()
                except StopAsyncIteration:
                    return
                except (self._flood_error(), FloodPremiumWaitError) as e:
                    self._pool.note_flood(self._acct, e.seconds)
                    raise
                except Exception as e:  # noqa: BLE001 - 分类后原样上抛
                    self._raise_maybe_deny(e)
                yield chunk

        return _gen()

    async def download_media(self, msg, *a, **kw):
        try:
            return await self._client.download_media(msg, *a, **kw)
        except (self._flood_error(), FloodPremiumWaitError) as e:
            self._pool.note_flood(self._acct, e.seconds)
            raise
        except Exception as e:  # noqa: BLE001 - 分类后原样上抛
            self._raise_maybe_deny(e)

    async def get_messages(self, ent, ids=None):
        try:
            return await self._client.get_messages(ent, ids=ids)
        except (self._flood_error(), FloodPremiumWaitError) as e:
            self._pool.note_flood(self._acct, e.seconds)
            raise
        except Exception as e:  # noqa: BLE001 - 分类后原样上抛
            self._raise_maybe_deny(e)


class AccountPool:
    """多 client 懒连接/健康状态/拆除 + 条目选号（T51）。
    单账号（无 accounts 键/无 alt session）是其退化态：所有条目恒
    main，行为与现状一致（feeder 主号、download_one 主号）。
    选号/采样只在 asyncio 循环内发生；snapshot() 供 RPC 线程轮询。"""

    def __init__(self, event_cb=None, client_factory=None, policy=None, *, deps):
        self._deps = deps
        # 事件出口（{"type":"acct_hint","task_id","data"} payload）：
        # None=no-op；异常只吞不炸
        self.event_cb = event_cb
        self.client_factory = client_factory     # None 用 self._deps.client_factory()/真工厂
        self.policy = policy or self._deps.load_policy()
        # 每号运行态（内存，不持久化）
        self.clients = {ACCT_MAIN: None, ACCT_ALT: None}
        self.state = {}                          # acct -> ready|has_session|logged_out|adding|error
        self.busy = {ACCT_MAIN: 0, ACCT_ALT: 0}  # 该号正在下载条目数
        self.flood_until = {}                    # acct -> monotonic 期限
        self.slow_since = {}                     # 连续低速起点
        self.slow_marked = {}                    # 是否被标记低速
        self.slow_strikes = {}                   # 连续判慢次数（冷却翻倍）
        self.cooldown_until = {}                 # 慢速冷却期限
        self.canary = {}                         # 探针恢复期中
        self.canary_ok_since = {}                # 探针连续达标起点
        self.denied_channels = {}                # 本进程内该号无权限频道集合
        self.me_cache = {}                       # acct -> {"name","username","phone"}|None
        self._adding = {}                        # acct -> {"client","phone"}（半成品）
        self._alt_cfg = self._deps.alt_configured()         # cfg accounts 含 alt1（缓存）
        self._alt_phone = ""                     # 添加流程内存值
        self._lock = threading.Lock()
        self._seq = 0                            # 选号决策日志序号（从 1 连续）
        self._last_hint = {}                     # (task_id, reason) -> monotonic 去抖
        self._sampler = None                     # 慢速采样任务
        # T59 巡检状态（§2.1 有界后台巡检）：acct -> {probe_due, until,
        # hard_fail, tries, mode}；mode ∈ idle|flood_wait|backoff|
        # unhealthy。线程安全口径与 slow_*/flood_until 等既有状态字典
        # 一致：asyncio 循环线程单写（tick/_warm_fail/_warm_recover），
        # snapshot() 在 _lock 内读。
        self.warm_state = {}
        self._health_task = None                 # 巡检 asyncio task（自持）
        self._health_stop = False                # 停止旗（stop_health_loop）
        self._warm_inflight = False              # 单次探测进行中（防重入）

    # ---------- 事件出口 ----------
    def emit(self, name, payload):
        cb = self.event_cb
        if cb is None:
            return
        try:
            cb(name, payload)
        except Exception:
            pass

    def acct_hint(self, task, reason, from_acct, to_acct, item_msg=None,
                  has_alt=None):
        """acct_hint 事件（复用 T45 通道，唯一事件出口，不新增事件名）。
        payload=params[0]= {"task_id", "data":{reason,from_acct,to_acct,
        item_msg,has_alt,hint}}。去抖：同 task+reason 最小间隔 30s，
        channel_private 不受限。"""
        try:
            tid = (task or {}).get("id") or ""
        except Exception:
            tid = ""
        if reason in ("flood_wait", "slow"):
            now = time.monotonic()
            key = (tid, reason)
            if now - self._last_hint.get(key, 0.0) < self._deps.hint_min_interval():
                return
            self._last_hint[key] = now
        if has_alt is None:
            has_alt = self._alt_ready()
        data = {
            "reason": reason, "from_acct": from_acct, "to_acct": to_acct,
            "item_msg": item_msg, "has_alt": bool(has_alt),
            "hint": "当前账号下载较慢（服务器限速），登录小号可自动分流提速",
            # seq 纯增 1 键：与 [acct] 决策日志同源序号，TUI 行展示与
            # 日志可对齐（六钉死键零改动；bridge 原样转发 params[0]）
            "seq": self._seq,
        }
        self.emit("acct_hint", {"task_id": tid, "data": data})

    # ---------- 工厂 ----------
    def _raw_client(self, acct, cfg=None):
        """构造（不连接）指定账号的 client：client_factory（池）/模块级
        self._deps.client_factory()（测试缝）优先，生产路径走真 Telethon 工厂。
        工厂签名 (session_path, api_id, api_hash) -> client。"""
        path = self._deps.session_path(acct)
        _cfg = cfg or self._deps.load_config()
        factory = self.client_factory or self._deps.client_factory()
        if factory is not None:
            return factory(path, _cfg.get("api_id"), _cfg.get("api_hash"))
        return self._deps.telegram_client(
            path, _cfg.get("api_id", self._deps.builtin_api_id()),
            _cfg.get("api_hash", self._deps.builtin_api_hash()),
            flood_sleep_threshold=120,
            raise_last_call_error=True,
        )

    # ---------- 主号接入 ----------
    def adopt_main(self, client):
        """GUI 把现成 self.client 交池托管（幂等）；池绝不断开主号。"""
        if client is not None:
            self.clients[ACCT_MAIN] = client
            self.state[ACCT_MAIN] = "ready"

    async def login_main_tui(self, cfg):
        """TUI 主号登录：封装原 run() 内联流程（TelegramClient 构造、
        connect、已有 session 授权直通、未授权发码并记录投递渠道、
        client.start(phone)、内置凭证失效换用户凭证重试一次、get_me）；
        成功后托管进池并返回 client。"""
        client = self._raw_client(ACCT_MAIN, cfg)
        print("\n" + _tr("正在登录 Telegram …（首次需输入 Telegram 返回的登录验证码）"))

        def ask_code():
            return self._deps.ask(_tr("收到的 Telegram 登录验证码"))

        async def send_code(target_client):
            info = self._deps.sent_code_delivery(
                await target_client.send_code_request(cfg["phone"]))
            print(self._deps.paint(f" {self._deps.sent_code_hint(info)}", self._deps.yellow()))

        await client.connect()
        if await client.is_user_authorized():
            me = await client.get_me()
            print(_tr("已登录：{0} @{1}", me.first_name or "", me.username or ""))
            self.clients[ACCT_MAIN] = client
            self.state[ACCT_MAIN] = "ready"
            self.me_cache[ACCT_MAIN] = {
                "name": me.first_name or "", "username": me.username or "",
                "phone": me.phone or ""}
            return client
        # The authenticated-session branch above always wins, even if the
        # companion GUI omitted the phone from its portable config.
        if not cfg.get("phone"):
            try:
                phone = self._deps.ask(_tr("手机号（含国家区号）")).strip()
                reason = self._deps.validate_phone(phone)
                if reason:
                    raise ValueError(_tr("手机号不合法，请核对国家区号和号码"))
                cfg["phone"] = phone
            except BaseException:
                await client.disconnect()
                raise
        try:
            await send_code(client)
            await client.start(phone=lambda: cfg["phone"],
                               code_callback=ask_code)
        except Exception as e:
            if cfg.get("builtin_api") and type(e).__name__ in (
                "ApiIdInvalidError", "ApiIdPublishedFloodError",
                "PhoneNumberBannedError"
            ):
                await client.disconnect()
                self._deps.prompt_manual_api(cfg)
                client = self._raw_client(ACCT_MAIN, cfg)
                await send_code(client)
                await client.start(phone=lambda: cfg["phone"],
                                   code_callback=ask_code)
            else:
                raise
        me = await client.get_me()
        print(_tr("已登录：{0} @{1}", me.first_name or "", me.username or ""))
        self.clients[ACCT_MAIN] = client
        self.state[ACCT_MAIN] = "ready"
        self.me_cache[ACCT_MAIN] = {
            "name": me.first_name or "", "username": me.username or "",
            "phone": me.phone or ""}
        return client

    # ---------- 小号登录（参数化；gui RPC 与 TUI 菜单同一套协程） ----------
    async def add_start(self, account_id, phone):
        """alt1 添加第 1 步：构造+connect+(已授权即 ready)否则发码。
        返回 {"stage": "need_code", "delivery_info": ...}|"ready"；
        异常原样上抛由调用方映射（gui
        connect/send_code 同款语义）。
        T58：connect/授权阶段异常维持 _cleanup_add 后 re-raise（码绝无
        发出）；send_code_request 阶段异常保留 _adding 与 client 原样
        上抛（码可能已在途，add_verify_code 仍可续走），由 gui 层
        _map_send_code_exc 统一分类。
        T59 §2.2：入参 phone 头部守卫——先过 validate_phone，非法立即
        ValueError（错误文案含原因词；gui 层按既有未知异常形状映射），
        不触网、不创建 client、不进 _adding/state。"""
        reason = self._deps.validate_phone(phone)
        if reason:
            raise ValueError(f"小号手机号不合法：{reason}")
        if account_id != ACCT_ALT:
            raise ValueError(f"不支持添加账号：{account_id!r}（仅 alt1）")
        if self._adding.get(ACCT_ALT) is not None:
            raise RuntimeError("小号正在添加中")
        if (self.clients.get(ACCT_ALT) is not None
                or self._alt_cfg):
            raise RuntimeError("小号已存在")
        client = self._raw_client(ACCT_ALT)
        self._adding[ACCT_ALT] = {"client": client, "phone": phone or ""}
        self.state[ACCT_ALT] = "adding"
        try:
            await client.connect()
            if await client.is_user_authorized():
                await self._finish_add()
                return "ready"
        except Exception:
            await self._cleanup_add()   # 断开半成品；不删可能已授权的 session
            raise
        # T58 发码阶段分流：异常保留 _adding 与 client 原样上抛（不
        # disconnect、不 pop）；半成品回收只靠三处既有路径（verify 成功
        # _finish_add / gui 重入 _cleanup_add / shutdown_alts 等拆除）。
        sent_code = await client.send_code_request(phone)
        return {"stage": "need_code",
                "delivery_info": self._deps.sent_code_delivery(sent_code)}

    async def add_verify_code(self, account_id, code):
        """alt1 添加第 2 步：sign_in(phone, code)；2FA 返回
        "need_password"，成功即 ready（此刻首次落盘 accounts 键）。"""
        from telethon.errors import SessionPasswordNeededError  # noqa: PLC0415
        if account_id != ACCT_ALT or self._adding.get(ACCT_ALT) is None:
            raise RuntimeError("小号不在添加流程中（请先发送验证码）")
        ent = self._adding[ACCT_ALT]
        try:
            await ent["client"].sign_in(phone=ent.get("phone") or None,
                                        code=code)
        except SessionPasswordNeededError:
            return "need_password"
        await self._finish_add()
        return "ready"

    async def add_verify_password(self, account_id, password):
        """alt1 添加第 3 步：sign_in(password=…)；成功即 ready
        （accounts 键唯一常规落盘时机在此刻，§2.2）。"""
        if account_id != ACCT_ALT or self._adding.get(ACCT_ALT) is None:
            raise RuntimeError("小号不在添加流程中（请先校验验证码）")
        ent = self._adding[ACCT_ALT]
        await ent["client"].sign_in(password=password)
        await self._finish_add()
        return "ready"

    async def _finish_add(self):
        """添加成功收口：get_me 缓存 -> 首次写 accounts 键 -> ready。"""
        ent = self._adding.pop(ACCT_ALT, None)
        if ent is None:
            return
        client = ent["client"]
        me = None
        try:
            me = await client.get_me()
            self.me_cache[ACCT_ALT] = {
                "name": me.first_name or "", "username": me.username or "",
                "phone": me.phone or ""}
        except Exception:
            self.me_cache[ACCT_ALT] = None
        self._alt_phone = ent.get("phone") or ""
        self.clients[ACCT_ALT] = client
        self.state[ACCT_ALT] = "ready"
        self._alt_cfg = True
        self._deps.save_add_alt()

    async def _cleanup_add(self):
        """添加失败收口：断开半成品 client（失败吞掉），不删可能已授权
        的 session 文件（与主号现状同策略）。"""
        ent = self._adding.pop(ACCT_ALT, None)
        if ent is None:
            return
        client = ent.get("client")
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        self._alt_phone = ""
        self.state[ACCT_ALT] = (
            "has_session"
            if pathlib.Path(self._deps.session_path(ACCT_ALT) + ".session").exists()
            else "logged_out")

    # ---------- 拆除 ----------
    async def remove_account(self, account_id):
        """移除小号：main 拒绝（主号退出走 logout 既有语义）；有任何
        活动下载（any_active / alt busy / adding 中）抛 AccountBusy。
        顺序：停选号资格 -> disconnect（吞）-> 逐后缀删 4 文件 ->
        pop accounts 键一次 save -> 清状态。"""
        if account_id != ACCT_ALT:
            raise ValueError("仅支持移除小号；主号请使用退出登录")
        if self._deps.any_active() or self.busy.get(ACCT_ALT, 0) > 0 \
                or self._adding.get(ACCT_ALT) is not None:
            raise AccountBusy()
        client = self.clients.pop(ACCT_ALT, None)
        self.state.pop(ACCT_ALT, None)
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        for f in self._deps.alt_session_files():
            try:
                os.remove(f)
            except OSError:
                pass
        self._deps.save_remove_alt()
        self._alt_cfg = False
        self._alt_phone = ""
        self.me_cache.pop(ACCT_ALT, None)
        self.denied_channels.pop(ACCT_ALT, None)
        self.flood_until.pop(ACCT_ALT, None)
        self.busy[ACCT_ALT] = 0
        self.slow_since.pop(ACCT_ALT, None)
        self.slow_marked.pop(ACCT_ALT, None)
        self.slow_strikes.pop(ACCT_ALT, None)
        self.cooldown_until.pop(ACCT_ALT, None)
        self.canary.pop(ACCT_ALT, None)
        self.canary_ok_since.pop(ACCT_ALT, None)

    async def shutdown_alts(self):
        """主号 logout 时调用：断开 alt 连接、清运行态；
        不删 alt 文件/配置（下次连接可复用授权）。
        T59：先停有界巡检循环（拆除点，§2.1）。"""
        self.stop_health_loop()
        self._adding.pop(ACCT_ALT, None)
        client = self.clients.pop(ACCT_ALT, None)
        self.state.pop(ACCT_ALT, None)
        self.denied_channels.pop(ACCT_ALT, None)
        self.flood_until.pop(ACCT_ALT, None)
        self.busy[ACCT_ALT] = 0
        for k in (self.slow_since, self.slow_marked, self.slow_strikes,
                  self.cooldown_until, self.canary, self.canary_ok_since):
            k.pop(ACCT_ALT, None)
        self._alt_phone = ""
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass

    def shutdown_main_state(self):
        """T55 登出主号：清池内主号运行态（连接由调用方在登出语义内
        负责断开——log_out/disconnect 已含在 logout 流程）。对称
        shutdown_alts；小号侧（连接/文件/配置）不受影响。"""
        self.clients[ACCT_MAIN] = None
        self.state.pop(ACCT_MAIN, None)
        self.me_cache.pop(ACCT_MAIN, None)

    def reset_alt_runtime(self):
        """T56 Bug5：小号提升为主号后清 alt 全部运行态（对称
        remove_account 的状态清理段）。文件/cfg/连接不在本方法职责
        （编排方已断开连接并完成文件改名/配置改写）；提升后的新主号
        经既有 adopt_main()+me 缓存回收入池。"""
        self._adding.pop(ACCT_ALT, None)
        self.clients.pop(ACCT_ALT, None)
        self.state.pop(ACCT_ALT, None)
        self._alt_cfg = False
        self._alt_phone = ""
        self.me_cache.pop(ACCT_ALT, None)
        self.denied_channels.pop(ACCT_ALT, None)
        self.flood_until.pop(ACCT_ALT, None)
        self.busy[ACCT_ALT] = 0
        for k in (self.slow_since, self.slow_marked, self.slow_strikes,
                  self.cooldown_until, self.canary, self.canary_ok_since):
            k.pop(ACCT_ALT, None)

    # ---------- 懒连接 ----------
    async def aclient(self, account_id):
        """取已连接 client；alt 缺失则按 session 路径构造+connect+
        is_user_authorized；未授权/文件缺失置 error 并抛
        AccountUnavailable（worker 据此回退 main）。"""
        c = self.clients.get(account_id)
        if c is not None:
            return c
        if account_id == ACCT_MAIN:
            raise AccountUnavailable("主号未接入账号池")
        if self.state.get(ACCT_ALT) in ("adding",):
            raise AccountUnavailable("小号正在添加中")
        if not pathlib.Path(self._deps.session_path(ACCT_ALT)
                            + ".session").exists():
            self.state[ACCT_ALT] = "logged_out"
            raise AccountUnavailable("小号无会话文件")
        client = self._raw_client(ACCT_ALT)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise AccountUnavailable("小号未授权（请移除后重新登录）")
        except AccountUnavailable:
            self.state[ACCT_ALT] = "error"
            raise
        except Exception as e:
            try:
                await client.disconnect()
            except Exception:
                pass
            self.state[ACCT_ALT] = "error"
            raise AccountUnavailable(
                f"小号连接失败：{type(e).__name__}") from e
        self.clients[ACCT_ALT] = client
        self.state[ACCT_ALT] = "ready"
        return client

    async def _warm_once(self):
        """T59：单次预热尝试（自 warm_alt 连接块提炼；warm_alt 外部
        签名/调用点零改）。返回 (ok, exc)：
          ok=True → 成功（ready/缓存 me/回填 _alt_phone 在此完成）；
          ok=False, exc=None → 前置不满足（不可懒连接/phone_invalid/
            已连接/adding/探测重入），零动作零触网；
          ok=False, exc 非 None → 连接/授权失败（已 disconnect 吞掉，
            状态回落 has_session 绝不置 error；异常原样带回调用方
            分类——warm_alt 打印后吞掉保 T56 语义，巡检 tick 走 T22
            分类）。打印一律留在调用方（tick 巡检轮只出 [wacct] 行，
            每轮恰一行）。"""
        if self._warm_inflight:
            return False, None            # 单次探测重入守卫（有界）
        if not self._alt_lazy_ok():
            return False, None
        if self._phone_invalid_of(ACCT_ALT):
            return False, None            # T59 §2.2：脏 phone 不进巡检
        if self.clients.get(ACCT_ALT) is not None:
            return False, None
        if self._adding.get(ACCT_ALT) is not None:
            return False, None
        client = self._raw_client(ACCT_ALT)
        self._warm_inflight = True
        try:
            try:
                await asyncio.wait_for(client.connect(), timeout=20.0)
                if not await client.is_user_authorized():
                    raise RuntimeError("小号未授权")
            except Exception as e:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                return False, e
            self.clients[ACCT_ALT] = client
            self.state[ACCT_ALT] = "ready"
            try:
                me = await client.get_me()
                self.me_cache[ACCT_ALT] = {
                    "name": me.first_name or "", "username": me.username or "",
                    "phone": me.phone or ""}
                if me.phone:
                    self._alt_phone = me.phone
            except Exception:
                self.me_cache[ACCT_ALT] = None
            return True, None
        finally:
            self._warm_inflight = False

    async def warm_alt(self):
        """T56 Bug3：主号就绪后静默预热小号（fire-and-forget 提交，
        绝不阻塞登录返回）。仅当可懒连接（已配置+session 文件在）且
        无 client、非 adding/error 时动作；construct→connect（限时
        20s）→is_user_authorized→成功置 ready+缓存 me（含回填
        _alt_phone）；任何失败 disconnect 吞掉、绝不置 error——状态
        回落 has_session，保住下次选号资格（离线不能永久打掉 alt）。
        T59：连接块提炼为 _warm_once()（语义等价：返回值/[acct] 行/
        状态效果逐一不变）；首次调用同时启动有界后台巡检
        （start_health_loop，§2.1）。"""
        self.start_health_loop()
        ok, exc = await self._warm_once()
        if ok:
            print("[acct] 小号预热成功（连接已就绪）")
            return True
        if exc is not None:
            print(f"[acct] 小号预热失败（{type(exc).__name__}），保持待连接")
        return False

    # ---------- T59 有界后台巡检（§2.1 health loop；零新事件/零新 RPC） ----------
    def _phone_invalid_of(self, acct):
        """T59 §2.2：读 cfg accounts 条目的 phone_invalid 标记（只读；
        标记由 reconcile_phones 启动对账幂等维护；运行期 add_start 只
        放行合法号、remove_account 弹除整键，标记与账号态自洽）。
        load_config 现读（小文件、低频调用点：选号决策/巡检 tick/
        snapshot）；异常/缺键一律 False 保守放行。"""
        try:
            accts = self._deps.load_config().get("accounts")
        except Exception:
            return False
        if not isinstance(accts, list):
            return False
        for a in accts:
            if isinstance(a, dict) and a.get("id") == acct:
                return bool(a.get("phone_invalid"))
        return False

    @staticmethod
    def _warm_st0():
        """T59 巡检状态初值（mode=idle）。"""
        return {"probe_due": 0.0, "until": 0.0, "hard_fail": 0,
                "tries": 0, "mode": "idle"}

    def start_health_loop(self):
        """T59 §2.1：启动有界后台巡检（幂等；fire-and-forget——立即
        返回，绝不阻塞调用方）。warm_alt 首次调用自动触发；循环自持，
        随 shutdown_alts 停止；测试可显式 stop_health_loop。"""
        if self._health_task is not None and not self._health_task.done():
            return
        self._health_stop = False
        self._health_task = asyncio.ensure_future(self._health_loop())

    def stop_health_loop(self):
        """T59 测试缝/拆除：停巡检（幂等；cancel 即时打断排程等待，
        循环 finally 打印退出行）。"""
        self._health_stop = True
        t = self._health_task
        self._health_task = None
        if t is not None and not t.done():
            t.cancel()

    async def _health_loop(self):
        """T59 §2.1 巡检循环：轮询间隔 policy.warm_poll_sec（默认
        60s）；每轮至多一次预热尝试（_warm_tick）；任何异常吞掉不炸
        循环（CancelledError 照常穿透拆除）；退出前打印一行机读日志
        （[wacct] loop=exit——生命周期行，无探测结果语义故不带
        event=，字段另行稳定）。"""
        pol = float(self.policy.get("warm_poll_sec", self._deps.warm_poll_sec()))
        ticks = 0
        try:
            while not self._health_stop:
                await self._deps.warm_sleep(pol)
                if self._health_stop:
                    break
                try:
                    await self._warm_tick()
                except Exception:
                    pass           # 巡检轮异常吞掉：循环必须有界不炸
                ticks += 1
        finally:
            self._deps.warm_log(f"loop=exit id={ACCT_ALT} ticks={ticks}")

    async def _warm_tick(self):
        """T59 §2.1 一轮巡检（有界）：仅小号、仅"待连接"态动作；
        phone_invalid 号零触碰（§2.2）；排程（flood/退避/unhealthy）
        未到期零动作零日志。单轮至多一次预热尝试。"""
        if self._adding.get(ACCT_ALT) is not None:
            return
        if self.clients.get(ACCT_ALT) is not None:
            return
        if not self._alt_lazy_ok():
            return
        if self._phone_invalid_of(ACCT_ALT):
            return
        st = self.warm_state.get(ACCT_ALT) or {}
        if time.monotonic() < float(st.get("probe_due", 0.0)):
            return
        ok, exc = await self._warm_once()
        if ok:
            self._warm_recover()
        elif exc is not None:
            self._warm_fail(exc)
        # exc 为 None：前置竞态（探测重入/adding 刚开始等）——零动作

    def _warm_classify(self, e):
        """T59 §2.1：复用 T22 classify_download_error 取分类（不复制
        实现）：flood→"flood"；deterministic→"deterministic"；其余
        （transient/reference/control/未知兜底）一律按 transient 保守
        再探（connect/get_me 链路不产 control；reference 不可达）。"""
        kind = self._deps.classify_error(e)
        if kind == "flood":
            return "flood"
        if kind == "deterministic":
            return "deterministic"
        return "transient"

    def _warm_backoff_delay(self, tries):
        """T59 §2.1 瞬时退避序列（任务书钉死 30/60/120/300/300…）：
        前 3 次指数 2 倍（base/2base/4base，逐项封顶），第 4 次起一律
        self._deps.warm_transient_backoff_max()；base 可经 policy
        warm_transient_backoff_sec 覆盖。"""
        base = float(self.policy.get("warm_transient_backoff_sec",
                                     self._deps.warm_transient_backoff()))
        if tries <= 3:
            return min(base * (2 ** (tries - 1)),
                       self._deps.warm_transient_backoff_max())
        return self._deps.warm_transient_backoff_max()

    def _warm_fail(self, e):
        """T59 §2.1 一次巡检探测失败（[wacct] 恰一行）：
        - flood：不计失败次、不进退避，按 wait 排程下轮（到期再探）；
        - deterministic：hard_fail+=1；达 policy.warm_hard_fail_max →
          标 unhealthy、退避 policy.warm_unhealthy_backoff_sec 后允许
          一轮再探（再探成功→_warm_recover 复位；再探硬错→hard_fail
          仍≥上限→重新标 unhealthy）；未达上限→下轮轮询再探；
        - transient：不计硬错，指数退避再探（探测成功即复位）。
        计数口径：flood/transient 不改 hard_fail、deterministic 不改
        tries；仅 _warm_recover 复位二者（任务书未定义跨类清零）。"""
        st = self.warm_state.setdefault(ACCT_ALT, self._warm_st0())
        now = time.monotonic()
        kind = self._warm_classify(e)
        if kind == "flood":
            wait = int(getattr(e, "seconds", 0) or 0)
            if wait < 1:
                wait = 1
            st["mode"] = "flood_wait"
            st["probe_due"] = now + wait
            st["until"] = st["probe_due"]
            self._deps.warm_log(f"id={ACCT_ALT} event=flood wait={wait}")
            return
        if kind == "deterministic":
            st["hard_fail"] = int(st.get("hard_fail", 0)) + 1
            mx = int(self.policy.get("warm_hard_fail_max",
                                     self._deps.warm_hard_fail_max()))
            if st["hard_fail"] >= mx:
                bo = float(self.policy.get(
                    "warm_unhealthy_backoff_sec", self._deps.warm_unhealthy_backoff()))
                st["mode"] = "unhealthy"
                st["probe_due"] = now + bo
                st["until"] = st["probe_due"]
                self._deps.warm_log(f"id={ACCT_ALT} event=unhealthy "
                           f"hard_fail={st['hard_fail']} backoff={int(bo)}")
            else:
                pol = float(self.policy.get("warm_poll_sec",
                                            self._deps.warm_poll_sec()))
                st["mode"] = "backoff"
                st["probe_due"] = now + pol
                st["until"] = st["probe_due"]
                self._deps.warm_log(f"id={ACCT_ALT} event=probe outcome=fail "
                           f"kind=deterministic hard_fail={st['hard_fail']}")
            return
        st["tries"] = int(st.get("tries", 0)) + 1
        delay = self._warm_backoff_delay(st["tries"])
        st["mode"] = "backoff"
        st["probe_due"] = now + delay
        st["until"] = st["probe_due"]
        self._deps.warm_log(f"id={ACCT_ALT} event=backoff delay={int(delay)} "
                   f"tries={st['tries']}")

    def _warm_recover(self):
        """T59 §2.1 探测成功：ready/me/_alt_phone 已由 _warm_once 置好
        → 自动回可调度池（_alt_lazy_ok 本就为真，无需额外动作）；复位
        计数/模式（[wacct] 恰一行）。恢复边沿零 acct_hint（reason 词表
        钉死），经 TUI 打印 + snapshot 可见。"""
        st = self.warm_state.setdefault(ACCT_ALT, self._warm_st0())
        prev = st.get("mode", "idle")
        st["mode"] = "idle"
        st["probe_due"] = 0.0
        st["until"] = 0.0
        st["hard_fail"] = 0
        st["tries"] = 0
        self._deps.warm_log(f"id={ACCT_ALT} event=recover from={prev}")

    # ---------- 状态标注（下载侧经客户端视图回调） ----------
    def note_flood(self, acct, seconds, channel=None, item_msg=None):
        """该号条目捕获 FloodWaitError：置 flood_until=now+seconds。
        当前条目仍原号按 enter_flood 严格等待（FR-9 不变）；
        后续新条目改派（flood 到期自动恢复，无需 canary）。"""
        now = time.monotonic()
        until = now + float(seconds)
        if until > self.flood_until.get(acct, 0.0):
            self.flood_until[acct] = until
        print(f"[acct] {ACCT_MARK.get(acct, acct)} 触发服务器限速 "
              f"FloodWait {int(seconds)}s，新条目改派（本条仍原号等待）")

    def note_deny(self, acct, channel, item_msg=None):
        """alt 对该频道无权限（AccountDenied 已被 worker 捕获）：
        denied_channels 记频道（本进程），后续同频道条目不再派该号。"""
        if channel:
            self.denied_channels.setdefault(acct, set()).add(channel)
        print(f"[acct] {ACCT_MARK.get(acct, acct)} 无该频道权限"
              f"（{channel}，#{item_msg if item_msg is not None else '—'}），"
              f"后续同频道改派")

    # ---------- 慢速状态机（1s 采样喂入；随 run_download_session 启停） ----------
    def _strike(self, acct, now):
        """判慢一次：标记 + 冷却（重复翻倍、封顶 self._deps.cooldown_max()）。"""
        pol = self.policy
        self.slow_strikes[acct] = self.slow_strikes.get(acct, 0) + 1
        cd = min(pol["cooldown_sec"]
                 * (2 ** (self.slow_strikes[acct] - 1)), self._deps.cooldown_max())
        self.cooldown_until[acct] = now + cd
        self.slow_marked[acct] = True
        self.slow_since.pop(acct, None)
        self.canary.pop(acct, None)
        self.canary_ok_since.pop(acct, None)
        print(f"[acct] {ACCT_MARK.get(acct, acct)} 持续低速"
              f"（阈值 {self._deps.human_speed(pol['slow_bps'])} 已满 "
              f"{int(pol['slow_win_sec'])}s），标记低速并冷却 {int(cd)}s"
              f"（第 {self.slow_strikes[acct]} 次）")
        return cd

    def _recover(self, acct, now):
        """探针连续达标：清标记/冷却/次数，重新参与正常调度。"""
        self.slow_strikes.pop(acct, None)
        self.slow_marked.pop(acct, None)
        self.cooldown_until.pop(acct, None)
        self.canary.pop(acct, None)
        self.canary_ok_since.pop(acct, None)
        print(f"[acct] {ACCT_MARK.get(acct, acct)} 速度已恢复，"
              f"重新参与调度")
        # 说明：恢复边沿不产生新 acct_hint（reason 枚举钉死 3 值且
        # 禁新增事件名）；TUI 打印本行即可观测，GUI 经 account_list
        # 轮询 flag 感知（T52 已论证无新事件必要）。

    def _slow_feed(self, acct, speed, cover, now):
        """1s 采样输入：低速累计 + 边沿（标记/再冷却/恢复）。"""
        pol = self.policy
        win = pol["slow_win_sec"]
        if cover < win * 0.8:
            # 样本覆盖不足（条目刚启动爬坡）：不足以判慢；高速则清累计
            if speed >= pol["slow_bps"]:
                self.slow_since.pop(acct, None)
                self.canary_ok_since.pop(acct, None)
            return
        if speed >= pol["slow_bps"]:
            self.slow_since.pop(acct, None)
            if self.canary.get(acct):
                ok_since = self.canary_ok_since.get(acct)
                if ok_since is None:
                    self.canary_ok_since[acct] = now
                elif now - ok_since >= win:
                    self._recover(acct, now)
            return
        # 本秒低速
        self.canary_ok_since.pop(acct, None)
        if self.canary.get(acct):
            self._strike(acct, now)          # 探针失败：立即再冷却翻倍
            return
        if (self.slow_marked.get(acct)
                and now < self.cooldown_until.get(acct, 0.0)):
            return       # 已标记且冷却中：不再累计（canary 探针期除外）
        since = self.slow_since.setdefault(acct, now)
        if now - since >= win:
            self._strike(acct, now)

    def start_sampler(self, sess):
        """慢速采样任务（open 后启动、run 收尾 finally 取消，与
        phase_heartbeat 同生命周期范式）：每 1s 从 Monitor 条目取
        "分配给本号"条目的 done 增量之和喂 _slow_feed。

        逐条目增量求和（而非"下载中条目 done 之和"）：后者随条目
        完成离开窗口而下降，会造出假低速（负 delta）。完成条目
        的尾帧增量同样计入；seed 续传字节的单峰跳变只会高估速度，
        不会误判低速。该号本秒无任何增量且无新"下载中"条目时
        cover 断档重置（覆盖不足不判慢）。"""
        async def _sample():
            mon = sess.mon
            prev_done = {}     # entry key -> 上次 done
            cover = {}
            interval = 1.0
            while True:
                await asyncio.sleep(interval)
                now = time.monotonic()
                for a in ACCT_IDS:
                    delta = 0
                    active = False
                    for e in mon.entries:
                        if e.get("acct", ACCT_MAIN) != a:
                            continue
                        k = e["key"]
                        cur = e["done"]
                        prev = prev_done.get(k)
                        prev_done[k] = cur
                        if prev is None:
                            # 条目首帧：只记账不计速（起始爬坡）
                            if e.get("status") == "下载中":
                                active = True
                            continue
                        d = cur - prev
                        if d > 0:
                            delta += d
                            active = True
                    if not active:
                        cover.pop(a, None)
                        continue
                    cover[a] = cover.get(a, 0.0) + interval
                    self._slow_feed(a, delta / interval, cover[a], now)

        self._sampler = asyncio.ensure_future(_sample())
        return self._sampler

    def stop_sampler(self):
        t = self._sampler
        self._sampler = None
        if t is not None:
            t.cancel()

    # ---------- 条目选号（纯同步决策，确定性，决策日志逐行可 grep） ----------
    def _alt_lazy_ok(self):
        """alt 是否可懒连接（select 侧内存+文件 stat 判定，不触网）：
        有 ready client；或已配置+session 文件在且不在 error/adding。"""
        if self.clients.get(ACCT_ALT) is not None:
            return self.state.get(ACCT_ALT) != "error"
        if self.state.get(ACCT_ALT) in ("adding", "error"):
            return False
        return self._alt_cfg and pathlib.Path(
            self._deps.session_path(ACCT_ALT) + ".session").exists()

    def _alt_ready(self):
        """alt 当下可用（供 acct_hint 的 has_alt）。"""
        return self._alt_lazy_ok()

    def _eligible(self, acct, channel):
        """该号当下是否可派新条目（返回 (ok, 过滤原因)）。
        过滤原因字符串：flood:<s> / slow:cooldown<s> / denied / invalid
        / ""（空=合格；main 永远不在 denied 集——note_deny 仅 alt 触发）。
        T59 §2.2 头部守卫：cfg 标 phone_invalid 的小号不进调度；过滤
        原因经 select 决策日志 reason=invalid 落盘（pref=alt1/auto/
        sticky 落到该号时可见）。主号不受本守卫影响（唯一回退号）。"""
        if acct == ACCT_ALT and self._phone_invalid_of(ACCT_ALT):
            return False, "invalid"
        now = time.monotonic()
        fu = self.flood_until.get(acct, 0.0)
        if now < fu:
            return False, f"flood:{int(fu - now) + 1}"
        if self.slow_marked.get(acct) and now < self.cooldown_until.get(
                acct, 0.0):
            return False, f"slow:cooldown{int(self.cooldown_until[acct] - now) + 1}"
        if acct == ACCT_ALT:
            if channel and channel in self.denied_channels.get(acct, ()):
                return False, "denied"
        return True, ""

    def select(self, task, item_key, sticky_acct=None):
        """条目选号（唯一调度决策实现，TUI/GUI 共用；禁止分叉）。
        输入：task（sess.task 同一 dict，偏好实时读）、item_key=(src,mid)、
        sticky_acct=条目持久 acct（缺失=main）。
        决策日志逐次打印：[acct] seq=n item=#mid pref=… select=… reason=…
        busy main=a alt1=b。"""
        pref = ((task.get("params") or {}).get("acct_pref")
                or "auto")
        if pref not in ("main", "alt1", "auto"):
            pref = "auto"
        mid = item_key[1] if isinstance(item_key, tuple) else item_key
        channel = (task or {}).get("channel")
        now = time.monotonic()
        self._seq += 1

        # main 侧过滤（flood/slow 冷却）
        m_ok, m_rsn = self._eligible(ACCT_MAIN, channel)
        a_ok = False
        a_rsn = ""
        has_alt = self._alt_lazy_ok()
        if has_alt:
            a_ok, a_rsn = self._eligible(ACCT_ALT, channel)

        sel, reason = ACCT_MAIN, "only"
        if pref == "main":
            sel, reason = ACCT_MAIN, "only"
        elif pref == "alt1":
            if a_ok:
                sel, reason = ACCT_ALT, "only"
            else:
                sel, reason = ACCT_MAIN, (a_rsn or "only")
        else:                                   # auto
            if not has_alt:
                sel, reason = ACCT_MAIN, "only"     # 退化态：恒 main
            elif sticky_acct == ACCT_ALT and a_ok:
                sel, reason = ACCT_ALT, "sticky"    # .dl 亲和
            elif not a_ok:
                sel, reason = ACCT_MAIN, (a_rsn or "busy")
            elif not m_ok:
                # main 被 flood/slow 过滤 -> 改派 alt（reason=过滤原因）
                sel, reason = ACCT_ALT, m_rsn
            else:
                # canary 优先：被标记号的冷却已到期且探针尚未在期 ->
                # 本条无条件作为探针（无论 busy 大小）
                cand = None
                if (self.slow_marked.get(ACCT_MAIN)
                        and not self.canary.get(ACCT_MAIN)
                        and now >= self.cooldown_until.get(ACCT_MAIN, 0.0)):
                    cand = ACCT_MAIN
                elif (self.slow_marked.get(ACCT_ALT)
                        and not self.canary.get(ACCT_ALT)
                        and now >= self.cooldown_until.get(ACCT_ALT, 0.0)
                        and a_ok):
                    cand = ACCT_ALT
                if cand is not None:
                    sel, reason = cand, "canary"
                    self.canary[cand] = True
                else:
                    mb, ab = self.busy[ACCT_MAIN], self.busy.get(ACCT_ALT, 0)
                    if ab < mb:
                        sel, reason = ACCT_ALT, "busy"
                    else:
                        sel, reason = ACCT_MAIN, "busy"  # tie -> main 优先

        # acct_hint（改派/提示；reason 词表映射 flood_wait/slow）。
        # 触发依据是 main 是否被 flood/slow 过滤（而非 reason 字面——
        # 无 alt 退化态 reason=only 也要发提示）：
        #  - 改派 alt：from=main to=alt1 has_alt=true
        #  - 无可用 alt（或偏好钉死 main）：from=main to=null
        #    has_alt=false（T52 无小号 CTA 场景）
        # 同 task+reason 去抖 30s（acct_hint 内部）。
        if not m_ok:
            ev = "flood_wait" if m_rsn.startswith("flood") else "slow"
            if sel == ACCT_ALT:
                self.acct_hint(task, ev, ACCT_MAIN, ACCT_ALT,
                               item_msg=mid, has_alt=True)
            else:
                self.acct_hint(task, ev, ACCT_MAIN, None,
                               item_msg=mid, has_alt=False)
        print(f"[acct] seq={self._seq} item=#{mid} pref={pref} "
              f"select={sel} reason={reason} "
              f"busy main={self.busy[ACCT_MAIN]} "
              f"alt1={self.busy.get(ACCT_ALT, 0)}")
        return sel

    # ---------- 快照（RPC 线程轮询；与 asyncio 侧一把锁） ----------
    def _flag_of(self, acct, now):
        if now < self.flood_until.get(acct, 0.0):
            return "flood"
        if (self.slow_marked.get(acct) or self.canary.get(acct)):
            return "slow"
        if self.denied_channels.get(acct):
            return "denied"
        return "ok"

    def _state_of(self, acct):
        if acct == ACCT_MAIN:
            if self.clients.get(ACCT_MAIN) is not None:
                return "ready"
            return ("has_session"
                    if pathlib.Path(self._deps.main_session_path() + ".session").exists()
                    else "logged_out")
        if self._adding.get(ACCT_ALT) is not None:
            return "adding"
        if self.clients.get(ACCT_ALT) is not None:
            return self.state.get(ACCT_ALT, "ready")
        return self.state.get(ACCT_ALT) or (
            "has_session"
            if pathlib.Path(self._deps.session_path(ACCT_ALT)
                            + ".session").exists()
            else "logged_out")

    def snapshot(self):
        """线程安全账号状态列表（account_list RPC 消费）：
        main 恒在列；alt1 仅在已配置（或半成品文件在）或 adding 中时
        在列。me 不触网（仅登录成功缓存的 get_me）。
        T59 §2.3：账号条目加可选键——phone_invalid:true（cfg 标记脏
        phone 时）/ health:"unhealthy"（巡检标 unhealthy 时），仅异常
        时出现、缺省省略（旧前端零感知）。"""
        now = time.monotonic()
        def _flood_rem(acct):
            rem = self.flood_until.get(acct, 0.0) - now
            return max(0, int(rem + 0.999)) if rem > 0 else 0

        with self._lock:
            main_row = {
                "id": ACCT_MAIN, "label": "",
                "state": self._state_of(ACCT_MAIN),
                "phone": "", "me": self.me_cache.get(ACCT_MAIN),
                "busy": self.busy.get(ACCT_MAIN, 0),
                "flag": self._flag_of(ACCT_MAIN, now),
                "flood_remain": _flood_rem(ACCT_MAIN),
            }
            out = [self._snapshot_account_row(ACCT_MAIN, main_row)]
            alt_on = (self._alt_lazy_ok()
                      or self._adding.get(ACCT_ALT) is not None)
            if alt_on:
                alt_row = {
                    "id": ACCT_ALT, "label": "",
                    "state": self._state_of(ACCT_ALT),
                    "phone": self._alt_phone,
                    "me": self.me_cache.get(ACCT_ALT),
                    "busy": self.busy.get(ACCT_ALT, 0),
                    "flag": self._flag_of(ACCT_ALT, now),
                    "flood_remain": _flood_rem(ACCT_ALT),
                }
                out.append(self._snapshot_account_row(ACCT_ALT, alt_row))
            return out

    def _snapshot_account_row(self, acct, row):
        # This is the ready client's session DC, not the file DC or actual endpoint.
        if row["state"] == "ready":
            session = getattr(self.clients.get(acct), "session", None)
            dc = getattr(session, "dc_id", None)
            if type(dc) is int and dc > 0:
                row["session_dc"] = dc
        return self._t59_marks(acct, row)

    def _t59_marks(self, acct, row):
        """T59 §2.3 snapshot 可选键（就地加；仅异常时出现）。
        warm_state 读口与 snapshot 同锁（本方法仅在 _lock 内调用）；
        phone_invalid 现读 cfg 标记（reconcile_phones 维护）。"""
        if self._phone_invalid_of(acct):
            row["phone_invalid"] = True
        st = self.warm_state.get(acct)
        if isinstance(st, dict) and st.get("mode") == "unhealthy":
            row["health"] = "unhealthy"
        return row

    def busy_snapshot(self):
        """线程安全 busy 快照（remove 等闸门用）。"""
        with self._lock:
            return dict(self.busy)

    def alt_adding(self):
        return self._adding.get(ACCT_ALT) is not None

    def alt_ready_or_adding(self):
        """set_guest 拒绝条件：池内有 alt 就绪/adding。"""
        return (self.clients.get(ACCT_ALT) is not None
                or self._alt_lazy_ok()
                or self._adding.get(ACCT_ALT) is not None)

    # ---------- busy 记账（worker 调；asyncio 循环内） ----------
    def busy_add(self, acct):
        self.busy[acct] = self.busy.get(acct, 0) + 1

    def busy_sub(self, acct):
        self.busy[acct] = max(0, self.busy.get(acct, 0) - 1)
