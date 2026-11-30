# -*- coding: utf-8 -*-
"""Telegram 登录流程的公共实现。

v2.6 把登录状态、二维码会话和渠道提示集中在这里，GUI 与无头服务通过
``gui.Api`` 的薄封装调用。本模块不写业务数据，不输出验证码、二维码 token
或任何 Telegram 身份信息到日志。
"""
from __future__ import annotations

import dataclasses
import io
import threading
import time
import typing
import asyncio
import contextlib


@dataclasses.dataclass
class QRLoginSession:
    client: typing.Any
    qr: typing.Any
    url: str
    expires: float
    generation: int
    cancelled: threading.Event = dataclasses.field(default_factory=threading.Event)
    task: typing.Any = None
    result: typing.Optional[dict] = None


def qr_svg(url: str) -> str:
    """把 Telegram ``tg://login`` URL 渲染成 SVG，不返回原始 token。"""
    import segno

    qr = segno.make(url, error="m")
    out = io.BytesIO()
    qr.save(out, kind="svg", scale=6, border=2, light="#ffffff", dark="#111111")
    svg = out.getvalue().decode("utf-8")
    if "viewBox=" not in svg:
        matrix_size = len(qr.matrix)
        scale = 6
        border = 2
        total = (matrix_size + border * 2) * scale
        svg = svg.replace(
            "<svg ",
            f'<svg viewBox="0 0 {total} {total}" preserveAspectRatio="xMidYMid meet" ',
            1,
        )
    return svg


class QRLoginManager:
    """主账号二维码登录会话管理。

    会话只存在内存中；同一时刻只允许一个二维码。新会话会取消旧会话，
    成功或失败后自动清理，避免 token 被复用。
    """

    def __init__(self, logger=None):
        self._lock = threading.Lock()
        self._session: QRLoginSession | None = None
        self._generation = 0
        self._log = logger
        self._password_error = None

    @staticmethod
    def _expires_at(qr: typing.Any) -> float:
        expires = getattr(qr, "expires", None)
        if expires is None:
            return time.time() + 60.0
        try:
            return float(expires.timestamp())
        except Exception:
            return time.time() + 60.0

    def state(self) -> dict:
        with self._lock:
            session = self._session
            if session is None:
                return {"active": False}
            remaining = max(0.0, session.expires - time.time())
            if session.result is not None:
                return {"active": False}
            return {
                "active": True,
                "expires_in": int(remaining),
            }

    def cancel(self) -> None:
        with self._lock:
            session = self._session
            self._session = None
            self._generation += 1
        if session is not None:
            session.cancelled.set()

    def start(self, *, lease_client, client_factory, engine,
              password_error=None) -> dict:
        """创建并返回二维码登录材料，后台异步等待扫码结果。"""
        self.cancel()
        self._password_error = password_error
        client = client_factory()
        session_id = self._generation

        async def _create():
            await client.connect()
            return await client.qr_login()

        try:
            qr = engine.submit(_create())
            url = qr.url
            svg = qr_svg(url)
        except Exception as exc:
            if self._log:
                self._log.info("二维码登录创建失败：%s", type(exc).__name__)
            with contextlib.suppress(Exception):
                engine.submit(client.disconnect())
            return {"ok": False, "error": self._map_error(exc)}

        session = QRLoginSession(
            client=client,
            qr=qr,
            url=url,
            expires=self._expires_at(qr),
            generation=session_id,
        )
        with self._lock:
            self._session = session

        async def _wait():
            try:
                user = await qr.wait()
                result = {"ok": True, "stage": "qr_ready", "user": user}
            except Exception as exc:
                ename = type(exc).__name__
                password_name = (
                    self._password_error.__name__
                    if self._password_error else "SessionPasswordNeededError"
                )
                if ename == password_name:
                    result = {"ok": True, "stage": "need_password", "user": None}
                elif session.cancelled.is_set():
                    result = None
                else:
                    if self._log:
                        self._log.info("二维码登录等待失败：%s", ename)
                    result = {"ok": False, "error": self._map_error(exc), "user": None}
            with self._lock:
                if self._session is session:
                    session.result = result
            return result

        try:
            future = asyncio.run_coroutine_threadsafe(_wait(), engine.loop)
            session.task = future
        except Exception as exc:
            self.cancel()
            with contextlib.suppress(Exception):
                engine.submit(client.disconnect())
            return {"ok": False, "error": self._map_error(exc)}

        lease_client(client)
        return {
            "ok": True,
            "stage": "qr",
            "svg": svg,
            "expires_in": max(0, int(session.expires - time.time())),
        }

    @staticmethod
    def _map_error(exc: BaseException) -> str:
        name = type(exc).__name__
        if name in ("TimeoutError", "asyncio.TimeoutError"):
            return "二维码已过期，请重新获取"
        if name == "AuthKeyDuplicatedError":
            return "登录会话被其它程序占用，请先关闭另一个实例后重试"
        if "Cancelled" in name or "Invalid" in name:
            return "二维码已取消或失效，请重新获取"
        return f"二维码登录失败（{name}）"


def is_net_exc(e):
    """网络族异常判定（Timeout/Connection/OSError 族）。按异常类名匹配
    （不新增 telethon import 依赖），_map_send_code_exc/_map_verify_exc
    与 _submit_net_retry 共用同一口径。"""
    ename = type(e).__name__
    return (ename in ("TimeoutError", "ConnectionError", "OSError")
            or "Timeout" in ename or "Connection" in ename
            or isinstance(e, (asyncio.TimeoutError, TimeoutError,
                              ConnectionError, OSError)))


def submit_net_retry(coro_fn, *, retry=True, submit, is_net_exc):
    """engine.submit 网络族异常恰重试一次（环境网络瞬时劫持自愈）；
    非网络族异常或重试仍失败原样上抛，由调用方映射。
    retry=False 用于可能产生外部投递副作用的发码请求。"""
    try:
        return submit(coro_fn())
    except Exception as e:
        if not retry or not is_net_exc(e):
            raise
        return submit(coro_fn())


def map_send_code_exc(e, *, is_net_exc):
    """T58 2.4：send_code/account_add_start 共用的异常→返回形状映射。

    纯映射，不做任何状态清理；AuthKeyDuplicated 由调用方单独处理，
    不进本辅助。按异常类名匹配（不新增 telethon import 依赖）。"""
    ename = type(e).__name__
    if ename == "SendCodeUnavailableError":
        # 首次 SendCodeRequest 已成功，失败的只是升级重发；
        # 不能据此推断首次使用的投递渠道。
        return {"__soft__": True}
    if ename == "FloodWaitError":
        secs = getattr(e, "seconds", None)
        if secs is None:
            err = "发送验证码过于频繁，请稍后再试"
        else:
            err = f"发送验证码过于频繁，请等待 {int(secs)}s 后再试"
        return {"ok": False, "code": "flood_wait",
                "retry_after": (int(secs) if secs is not None else None),
                "error": err}
    if ename == "PhoneNumberInvalidError":
        return {"ok": False, "code": "bad_phone",
                "error": "手机号格式不正确，请检查国家区号与号码"}
    if ename == "PhoneNumberBannedError":
        return {"ok": False, "code": "banned",
                "error": "该手机号已被 Telegram 封禁，无法登录"}
    if ename in ("ApiIdInvalidError", "ApiIdPublishedFloodError"):
        return {"ok": False, "code": "api_invalid",
                "error": "内置 API 凭证失效，请更换凭证后重试"}
    if is_net_exc(e):
        return {"ok": False, "recoverable": True,
                "error": "网络异常，验证码可能已发送到你的 Telegram；"
                         "如已收到可直接点下方入口输入"}
    # 其余未知异常：同样可恢复（附带原始 type:message；phone_code_hash
    # 不在时 verify 只会返回 invalid code，无害）
    return {"ok": False, "recoverable": True,
            "error": "网络异常，验证码可能已发送到你的 Telegram；"
                     "如已收到可直接点下方入口输入"
                     f"（{ename}: {e}）"}


def map_verify_exc(e, *, is_net_exc):
    """verify_code/verify_password 共用的异常→返回形状映射（D1 加固）。
    网络族→可恢复；PhoneCodeHash 缺失（从其他渠道直验无 hash）→引导
    重新发码且不可恢复；未知→可恢复附原始 type:message。"""
    ename = type(e).__name__
    if is_net_exc(e):
        return {"ok": False, "recoverable": True,
                "error": "网络异常，请稍后重试"}
    if "PhoneCodeHash" in ename:
        return {"ok": False,
                "error": "验证码会话已失效，请重新点击「发送验证码」获取新验证码后输入"}
    return {"ok": False, "recoverable": True,
            "error": f"登录异常，请稍后重试（{ename}: {e}）"}


async def probe_authorization(client, *, timeout=20.0):
    """Connect and check authorization without sending any login code."""
    async def connect_and_check():
        await client.connect()
        if await client.is_user_authorized():
            return "ok"
        return "need_phone"

    return await asyncio.wait_for(connect_and_check(), timeout=timeout)
