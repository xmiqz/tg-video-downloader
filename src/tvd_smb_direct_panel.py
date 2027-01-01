"""Native confirmation and credentials for ordinary SMB 3.1.1 on port 445."""

import tkinter as tk
from tvd_smb_ui_locale import plain_smb_text
from tkinter import ttk

from tvd_smb_add_panel import VerifyResult
from tvd_smb_profile_panel import ERRORS
from tvd_smb_profiles import CleanupWarning, Profile


def native_direct_session(target):
    """Resolve the transport only after the native target confirmation click."""
    from tvd_smb_supervised import DirectNativeProbeSession
    return DirectNativeProbeSession(target)


def qualify_account(domain, username):
    domain, username = domain.strip(), username.strip()
    if not username or any(ord(char) < 32 for char in domain + username):
        raise ValueError("account")
    if domain:
        if any(char in domain for char in "\\\\/@") or "\\" in username or "@" in username:
            raise ValueError("domain")
        return domain + "\\" + username
    return username


class DirectCredentialsPanel(ttk.Frame):
    """The web address is untrusted until this native window confirms the exact UNC."""

    def __init__(self, parent, store, target, *, factory=native_direct_session, language="zh-CN"):
        self._text = lambda value: plain_smb_text(value, language)
        self._errors = {key: self._text(value) for key, value in ERRORS.items()}
        super().__init__(parent, padding="20p")
        if not isinstance(target.unc, str):
            raise TypeError("SMB target required")
        self.store = store
        self.target = target
        self.factory = factory
        self.profile = Profile.direct(target.unc)
        self.old = self.interim = self.secret = None
        self.session = self.pending = self.timer = None
        self.sending = False
        self.confirmed = False
        self.closed = False

        def local(zh, en, ja):
            return {"zh-CN": zh, "ja": ja}.get(language, en)
        self.columnconfigure(1, weight=1)
        ttk.Label(
            self, text=local("连接 SMB 共享", "Connect to an SMB share", "SMB 共有に接続"),
            style="TVD.Heading.TLabel",
        ).grid(row=0, columnspan=2, sticky="w")
        ttk.Label(self, text=self._text("确定要连接的准确共享地址")).grid(
            row=1, column=0, sticky="nw", padx=(0, 12), pady=(7, 2),
        )
        self.target_text = tk.StringVar(self, value=target.unc)
        ttk.Label(
            self, textvariable=self.target_text, wraplength=self.winfo_fpixels("360p"),
            justify="left",
        ).grid(row=1, column=1, sticky="ew", pady=(7, 2))
        # Explicit native trust remains required before any negotiation, even
        # though the confirmation is presented inline rather than as a large button.
        trust = ttk.Frame(self)
        trust.grid(row=2, columnspan=2, sticky="ew", pady=(0, 8))
        title = {"zh-CN": "确认这是受信任的共享",
                 "en": "I trust this share",
                 "ja": "この共有先を信頼します"}.get(language, "I trust this share")
        self.trust_checked = tk.BooleanVar(self, False)
        self.confirm = ttk.Checkbutton(
            trust, text=title, variable=self.trust_checked,
            style="TVD.Trust.TCheckbutton", takefocus=True,
            command=self.confirm_target,
        )
        self.confirm.pack(anchor="w", fill="x")
        self.ready_hint = local(
            "请在一分钟内提交，超时后重新勾选。",
            "Sign in within one minute. Tick again if the connection expires.",
            "1 分以内に送信してください。期限切れの場合は再度チェックしてください。",
        )
        self.saved_hint = local(
            "连接已保存，可在下载时选择此共享。",
            "Saved. You can select this share for downloads.",
            "保存しました。ダウンロード先にこの共有を選べます。",
        )
        self.ended_hint = local(
            "请核对下方提示，关闭窗口后重新连接。",
            "Check the message below, then close this window.",
            "下のメッセージを確認してから、この画面を閉じてください。",
        )
        self.saving_hint = local("正在验证共享…", "Checking the share…", "共有を確認中…")
        self.done_text = local("完成", "Done", "完了")
        self.close_text = local("关闭", "Close", "閉じる")
        self.retry_hint = local(
            "请重新勾选以重试，或取消并修改共享地址。",
            "Tick again to retry, or cancel to change the address.",
            "再度チェックして再試行するか、キャンセルして接続先を変更してください。",
        )
        self.guidance = ttk.Label(
            trust, style="TVD.Note.TLabel", wraplength=self.winfo_fpixels("350p"),
            text=local("核对地址并勾选上方选项。连接成功后即可输入账号。",
                       "Check the address and tick the box above to enable sign-in.",
                       "接続先を確認し、上の項目にチェックを入れると入力できます。"),
        )
        self.guidance.pack(anchor="w", pady=(0, 6))

        try:
            prior = store.profiles()
            self.old = next(
                (
                    profile
                    for profile in prior.values()
                    if profile.is_direct and profile.unc == self.profile.unc
                ),
                None,
            )
        except (OSError, ValueError, RuntimeError):
            prior = None
        self.alias_text = tk.StringVar(
            self, value=self.old.alias if self.old is not None else self.profile.alias
        )
        self.domain = ttk.Entry(self, width=34, exportselection=False)
        self.account = ttk.Entry(self, width=34, exportselection=False)
        self.password = ttk.Entry(
            self, width=34, show="*", exportselection=False
        )
        self.alias = ttk.Entry(
            self, width=34, textvariable=self.alias_text, exportselection=False
        )
        for row, (label, field) in enumerate(
            (
                (self._text("认证域（可选）"), self.domain),
                (self._text("用户名"), self.account),
                (self._text("密码"), self.password),
                (self._text("连接名称"), self.alias),
            ),
            start=3,
        ):
            ttk.Label(self, text=label).grid(
                row=(row+1 if field is self.alias else row), column=0, sticky="w", padx=(0, 12), pady=5
            )
            field.grid(row=(row+1 if field is self.alias else row), column=1, sticky="ew", pady=5)

        self.status = tk.StringVar(
            self, value=local("确认前不会连接。验证写入时会创建并删除一个测试文件。",
                              "No connection before approval. The write test creates and removes a file.",
                              "確認後に接続します。書き込み確認用のファイルは作成後に削除します。")
        )
        ttk.Label(
            self, textvariable=self.status, wraplength=self.winfo_fpixels("360p"),
            justify="left",
        ).grid(row=8, columnspan=2, sticky="ew", pady=7)

        buttons = ttk.Frame(self)
        buttons.grid(row=9, columnspan=2, sticky="ew", pady=(7, 0))
        cancel = {"zh-CN": "取消", "en": "Cancel", "ja": "キャンセル"}.get(language, "Cancel")
        self.close_button = ttk.Button(buttons, text=cancel, command=parent.quit)
        self.connect = ttk.Button(
            buttons, style="TVD.Primary.TButton", text=self._text("连接并验证写入"), command=self.submit
        )
        self.connect.pack(side="right")
        self.close_button.pack(side="right", padx=(0, 8))

        # Preserve the reference dialog's anonymous field without weakening
        # the signed, encrypted SMB3.1.1 transport; guest is unavailable here.
        self.anonymous = tk.BooleanVar(self, False)
        label = {"zh-CN": "匿名（加密连接不支持）",
                 "en": "Anonymous (unavailable with encryption)",
                 "ja": "匿名（暗号化接続では利用不可）"}.get(language, "Anonymous (unavailable with encryption)")
        self.anonymous_control = ttk.Checkbutton(
            self, text=label, variable=self.anonymous, state="disabled",
            style="TVD.Inactive.TCheckbutton", takefocus=False,
        )
        self.anonymous_control.grid(row=6, column=1, sticky="w", pady=4)
        self._enabled(False)
        self.connect.configure(state="disabled")
        if prior is None:
            self.status.set(self._text(ERRORS["storage_error"]))
            self.confirm.configure(state="disabled")

    def primary_focus(self):
        return self.confirm if self.confirm.instate(["!disabled"]) else self.close_button

    def _enabled(self, allow):
        state = "normal" if allow else "disabled"
        for control in (self.domain, self.account, self.password, self.alias):
            control.configure(state=state)
        self.connect.configure(
            state="normal" if allow and not self.sending else "disabled"
        )

    def confirm_target(self):
        if self.closed or self.confirmed:
            return
        self.confirmed = True
        self.guidance.configure(text="SMB 3.1.1   ·   TCP 445")
        self.confirm.configure(state="disabled")
        try:
            alias = self.alias_text.get().strip()
            candidate = Profile.direct(self.target.unc, alias or None)
            existing = self.old
            if existing is None:
                existing = self.store.profiles().get(candidate.alias)
                if existing is not None:
                    raise ValueError("alias_used")
            self.interim = self.store.save(
                existing or candidate, "saved", expected=existing
            )
        except ValueError as exc:
            self.status.set(self._errors.get(str(exc), self._text(ERRORS["address"])))
            return
        except OSError:
            self.status.set(self._text(ERRORS["storage_error"]))
            return
        try:
            self.session = self.factory(self.target)
            self.pending = self.session.verify_peer(self.session.approval)
        except (ImportError, OSError, RuntimeError):
            self._finish("protocol")
            return
        except ValueError:
            self._finish("unavailable")
            return
        self.status.set(
            self._text("已确认目标，正在协商 SMB 3.1.1、签名和加密能力；尚未发送凭据。")
        )
        self._poll()

    def submit(self):
        self.check_live()
        if (
            self.closed
            or self.sending
            or self.session is None
            or self.pending is not None
            or not self.session.live()
        ):
            return
        password = self.password.get()
        try:
            account = qualify_account(self.domain.get(), self.account.get())
        except ValueError as exc:
            self.status.set(
                self._text("认证域留空，或只填写域；不要同时在用户名里加域。")
                if str(exc) == "domain"
                else self._text("请输入用户名。")
            )
            return
        if not password:
            self.status.set(self._text("请输入用户名和密码。"))
            return
        try:
            alias = self.alias_text.get().strip()
            desired = Profile.direct(self.target.unc, alias or None)
            if desired.alias != self.interim.alias:
                self.interim = self.store.rename_direct(self.interim, desired.alias)
            self.interim = self.store.save(
                self.interim, "interrupted", expected=self.interim
            )
            self.pending = self.session.connect_and_verify(
                self.session.approval, account, password
            )
        except ValueError as exc:
            self.password.delete(0, "end")
            self.account.delete(0, "end")
            code = str(exc)
            if code in {"alias", "alias_used", "changed"}:
                self.status.set(self._text(ERRORS[code]))
                return
            self._finish("unavailable")
            return
        except OSError:
            self.password.delete(0, "end")
            self.account.delete(0, "end")
            self.status.set(self._text(ERRORS["storage_error"]))
            return
        except RuntimeError:
            self.password.delete(0, "end")
            self.account.delete(0, "end")
            self._finish("unavailable")
            return
        self.secret = (account, password)
        self.sending = True
        self.guidance.configure(text=self.saving_hint)
        self.domain.delete(0, "end")
        self.password.delete(0, "end")
        self.account.delete(0, "end")
        self._enabled(False)
        self.status.set(self._text("正在验证写入、回读 SHA-256 和清理…"))
        self._poll()
        del password

    def _finish(self, status):
        pending, self.pending = self.pending, None
        if pending is not None and not pending.done():
            pending.cancel()
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if isinstance(status, VerifyResult):
            status = status.value
        # Ordinary SMB has no TLS identity pin. Do not claim that a
        # certificate changed, and do not offer an in-place retry here.
        identity_warning = status == "trust_changed"
        if identity_warning:
            status = "protocol"
        if status not in {
            "verified", "permission", "path", "timeout", "mismatch", "cleanup",
            "protocol", "auth_failed", "write_failed", "create_failed",
            "flush_failed", "read_failed", "dfs_unsupported",
            "encryption_failed", "unavailable",
        }:
            status = "unavailable"
        cleanup_warning = False
        credentials = self.secret if status == "verified" else None
        try:
            self.interim = self.store.save(
                self.interim,
                status,
                credentials,
                expected=self.interim,
            )
        except CleanupWarning:
            cleanup_warning = True
            self.interim = self.store.profiles().get(self.interim.alias, self.interim)
        except (OSError, ValueError):
            status = "storage_error"
        finally:
            self.secret = None
            self.sending = False
            self.password.delete(0, "end")
            self.account.delete(0, "end")
            self.domain.delete(0, "end")
            self._enabled(False)
            session, self.session = self.session, None
            if session is not None:
                try:
                    session.close()
                except (OSError, RuntimeError):
                    pass
        self.status.set(
            self._text(ERRORS["cleanup_warning"])
            if cleanup_warning
            else self._errors.get(status, self._text(ERRORS["unavailable"]))
        )

        if (not self.closed and not cleanup_warning and not identity_warning and status in
                {"unavailable", "timeout", "auth_failed", "path", "permission", "protocol"}):
            # A retry needs fresh native approval and a fresh transport. Keep
            # the compare-and-swap guard if another window changed the profile.
            self.old = self.interim
            self.confirmed = False
            self.trust_checked.set(False)
            self.confirm.configure(state="normal")
            self.guidance.configure(text=self.retry_hint)
            self.confirm.focus_set()
        elif not self.closed:
            saved = status == "verified" and not cleanup_warning
            self.guidance.configure(text=self.saved_hint if saved else self.ended_hint)
            self.connect.pack_forget()
            self.close_button.configure(
                text=self.done_text if saved else self.close_text,
                style="TVD.Primary.TButton" if saved else "TButton",
            )
            self.close_button.pack_configure(padx=0)
            self.close_button.focus_set()

    def _poll(self):
        self.timer = None
        pending = self.pending
        if self.closed or pending is None:
            return
        if not pending.done():
            self.timer = self.after(80, self._poll)
            return
        self.pending = None
        try:
            result = pending.result()
        except Exception:
            result = None
        if self.sending:
            self._finish(result)
            return
        if result is True and self.session is not None and self.session.live():
            self._enabled(True)
            self.guidance.configure(text=self.ready_hint)
            self.account.focus_set()
            self.status.set(
                self._text("已按你确认的目标完成 SMB 3.1.1 协商。普通 SMB 不能替代证书式的独立验身，"
                "请继续确认该共享可信，再输入凭据。")
            )
            return
        reason = getattr(self.session, "failure", "unavailable")
        self._finish(reason if reason in ERRORS else "unavailable")

    def check_live(self):
        if self.closed or self.session is None or self.sending:
            return
        pending = self.pending
        if pending is not None:
            if not pending.done():
                return
            self._poll()
            return
        if not self.session.live():
            self._finish("unavailable")

    def destroy(self):
        self.closed = True
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        pending, self.pending = self.pending, None
        if pending is not None:
            pending.cancel()
        session, self.session = self.session, None
        self.secret = None
        self.password.delete(0, "end")
        self.account.delete(0, "end")
        self.domain.delete(0, "end")
        self._enabled(False)
        if session is not None:
            try:
                session.close()
            except (OSError, RuntimeError):
                pass
        super().destroy()
