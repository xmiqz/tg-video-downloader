"""Trusted desktop editor. No form field is supplied by the WebView."""
import tkinter as tk
from tvd_smb_ui_locale import native_text
from tkinter import messagebox, ttk

from tvd_smb import parse_smb_target
from tvd_smb_add_panel import VerifyResult
from tvd_smb_profiles import CleanupWarning, DIRECT_SMB_MODE, Profile
from tvd_smb_supervised import NativeProbeSession
from tvd_smb_tls_probe import check_directory


ERRORS = {
    "alias": "请输入不超过 40 个字符的连接名称，不要包含账号或密码。",
    "alias_used": "名称已用于另一连接。请使用新名称，避免覆盖已保存的身份。",
    "address": "服务器或路径无效。请分开填写主机名、共享名和子目录。",
    "share": "请单独填写共享名，不要附加目录或路径分隔符。",
    "directory": "请选择已获授权的共享子目录，不能在共享根目录测试。",
    "port": "请输入 1 到 65535 之间的专用 TLS 端口。",
    "fingerprint": "请输入管理员独立提供的 64 位 SHA-256 证书指纹。",
    "identity": "无法确认服务器身份。请通过独立渠道核对证书指纹及 TLS 端口。",
    "protocol": "无法建立加密的 SMB 3.1.1 连接。请核对服务配置。",
    "auth_failed": "账号或密码未通过验证。请重新核验身份后重试。",
    "path": "找不到共享或目录。请检查名称及目录是否存在。",
    "permission": "没有所需权限。请检查共享和子目录的读写及删除权限。",
    "timeout": "连接超时。若已开始写入，请检查临时目录是否有残留。",
    "cleanup": "未能确认测试文件已删除，请检查临时目录。",
    "mismatch": "回读 SHA-256 不匹配，连接未通过验证。",
    "write_failed": "测试文件未写完整。请检查共享空间及目录权限。",
    "create_failed": "无法创建测试文件。请核对共享目录的写入与删除权限。",
    "flush_failed": "测试文件已写入，但服务器未确认刷新。",
    "read_failed": "测试文件无法读回。连接未通过验证。",
    "dfs_unsupported": "此共享需要 DFS 重定向；当前探测不跟随重定向。",
    "encryption_failed": "登录会话未提供 SMB 加密，未写入测试文件。",
    "unavailable": "连接中断或服务不可用。若已写入，请核查清理结果。",
    "trust_changed": "服务器身份已变化。已清空凭据，请重新核验。",
    "storage_error": "Windows 本地加密存储不可用，未能保存验证结果。",
    "saved": "已保存连接配置，尚未验证。不会在后台自动连接。",
    "verified": "已验证并保存。写入、回读 SHA-256 及删除确认均通过。",
    "interrupted": "上次验证未完成，请检查临时目录后重新验证。",
    "cleanup_warning": "验证结果已保存，但旧凭据未能删除。请由管理员核查本机 SMB 加密存储目录。",
}


class ProfilePanel(ttk.Frame):
    def __init__(self, parent, store, factory=NativeProbeSession, language="zh-CN"):
        self._text = lambda value: native_text(value, language)
        self._errors = {key: self._text(value) for key, value in ERRORS.items()}
        super().__init__(parent, padding="20p")
        self.store, self.factory = store, factory
        self.session = self.pending = self.timer = self.profile = self.secret = None
        self.submitted = None
        self.busy = False
        self.pack(fill="both", expand=True)
        self.columnconfigure(1, weight=1)
        self.status = tk.StringVar(self, self._text("请使用获授权的临时共享。仅在核验身份后才能输入凭据。"))
        ttk.Label(self, text=self._text("SMB 连接"), style="TVD.Heading.TLabel").grid(
            row=0, columnspan=2, sticky="w", pady=(0, 8))
        self.selector = ttk.Combobox(self, state="readonly", width=32)
        self.selector.grid(row=1, column=1, sticky="ew")
        ttk.Label(self, text=self._text("已保存")).grid(row=1, column=0, sticky="w")
        self.selector.bind("<<ComboboxSelected>>", self.choose)
        self.inputs = []
        self.labels = []
        for row, title in enumerate((self._text("连接名称"), self._text("服务器"), self._text("共享名"), self._text("授权子目录"), self._text("TLS 端口"), self._text("证书 SHA-256")), 2):
            label = ttk.Label(self, text=title)
            label.grid(row=row, column=0, sticky="w", padx=(0, 12))
            self.labels.append(label)
            var = tk.StringVar(self)
            entry = ttk.Entry(self, textvariable=var, width=40, exportselection=False)
            entry.grid(row=row, column=1, sticky="ew", pady=5)
            self.inputs.append((var, entry))
            var.trace_add("write", self.changed)
        self.address = self.inputs[1][1]
        self.share = self.inputs[2][1]
        self.directory = self.inputs[3][1]
        self.help = ttk.Label(
            self,
            text=self._text("服务器只填主机名或 IP。共享名示例：temporary。子目录示例：test。\n"
                 "证书指纹需由管理员独立提供，普通 SMB 端口不能代替 TLS 端点。"),
            wraplength=self.winfo_fpixels("310p"),
        )
        self.help.grid(row=8, columnspan=2, sticky="w", pady=5)
        actions = ttk.Frame(self)
        actions.grid(row=9, columnspan=2, sticky="ew", pady=5)
        self.actions = []
        for title, fn in ((self._text("保存配置"), self.save), (self._text("验证服务器身份"), self.verify), (self._text("移除连接"), self.forget)):
            button = ttk.Button(actions, text=title, command=fn)
            button.pack(side="left", padx=(0, 5))
            self.actions.append(button)
        for row, label in [(10, self._text("账号")), (11, self._text("密码"))]:
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w")
            field = ttk.Entry(self, exportselection=False, show="*" if row == 11 else "")
            field.grid(row=row, column=1, sticky="ew", pady=5)
            if row == 10:
                self.account = field
            else:
                self.password = field
        self.saved = tk.BooleanVar(self, False)
        self.reuse = ttk.Checkbutton(self, text=self._text("使用此连接的 Windows 加密凭据"), variable=self.saved,
                                     command=self.toggle_saved)
        self.reuse.grid(row=12, columnspan=2, sticky="w", pady=4)
        ttk.Label(self, text=self._text("连接验证会在上述目录写入一个 16 字节临时文件，回读校验后删除。\n成功后凭据仅由当前 Windows 用户加密保管。"),
                  wraplength=self.winfo_fpixels("310p")).grid(row=13, columnspan=2, sticky="w")
        self.connect = ttk.Button(self, style="TVD.Primary.TButton", text=self._text("连接、验证并保存"), command=self.submit)
        self.connect.grid(row=14, column=1, sticky="e", pady=5)
        ttk.Label(self, textvariable=self.status, wraplength=self.winfo_fpixels("310p"),
                  justify="left").grid(row=15, columnspan=2, sticky="ew")
        self._dfs_fixed = tk.BooleanVar(self, True)
        ttk.Checkbutton(self, text=self._text("不跟随 DFS（固定安全策略）"), variable=self._dfs_fixed, state="disabled").grid(row=16, columnspan=2, sticky="w", pady=4)
        self.clear_fields()
        self.refresh()

    def refresh(self, selected=None):
        try:
            self.rows = self.store.profiles()
        except Exception:
            self.rows = {}
            self.status.set(self._text(ERRORS["storage_error"]))
        self.selector["values"] = [self._text("＋ 新建连接"), *self.rows]
        self.selector.current(list(self.rows).index(selected)+1 if selected in self.rows else 0)
        self.actions[2].configure(state="normal" if selected in self.rows else "disabled")

    def choose(self, event=None):
        self.reset()
        old = self.rows.get(self.selector.get()) if self.selector.current() > 0 else None
        values = [""] * len(self.inputs)
        if old:
            target = parse_smb_target(old.unc)
            values = [old.alias, target.host, target.share, "/".join(target.directories),
                      str(old.port),
                      self._text("普通 SMB3 直连（无证书指纹）") if old.pin == DIRECT_SMB_MODE else old.pin]
        for (var, _), value in zip(self.inputs, values):
            var.set(value)
        if old and old.pin == DIRECT_SMB_MODE:
            self.labels[4].configure(text=self._text("SMB 端口"))
            self.labels[5].configure(text=self._text("连接模式"))
            self.inputs[4][1].configure(state="disabled")
            self.inputs[5][1].configure(state="disabled")
            self.actions[0].configure(state="disabled")
            self.actions[1].configure(state="disabled")
            self.connect.configure(state="disabled")
            self.reuse.configure(state="disabled")
            self.help.configure(
                text=self._text("普通 SMB3 直连使用 TCP 445，不读取或使用 TLS 证书字段。\n"
                     "重新核验必须从设置中的共享地址重新打开原生目标确认窗口。")
            )
        else:
            self.labels[4].configure(text=self._text("TLS 端口"))
            self.labels[5].configure(text=self._text("证书 SHA-256"))
            self.help.configure(
                text=self._text("服务器只填主机名或 IP。共享名示例：temporary。子目录示例：test。\n"
                     "证书指纹需由管理员独立提供，普通 SMB 端口不能代替 TLS 端点。")
            )
        self.actions[2].configure(state="normal" if old else "disabled")
        self.status.set(
            (
                self._text("普通 SMB3 直连（无证书指纹） · 上次结果 · ")
                if old and old.pin == DIRECT_SMB_MODE
                else self._text("上次结果 · ")
            )
            + self._errors.get(old.state, self._text(ERRORS["interrupted"]))
            if old
            else self._text("请输入新连接配置。")
        )

    def changed(self, *_):
        self.reset()
        self.actions[2].configure(state="disabled")
        self.status.set(self._text("配置已更改。请先验证服务器身份。"))

    def read_profile(self):
        alias, host, share, directory, port, pin = [v.get().strip() for v, _ in self.inputs]
        if pin == self._text("普通 SMB3 直连（无证书指纹）"):
            raise ValueError("direct_requires_confirmation")
        if not host or "/" in host or "\\" in host:
            raise ValueError("address")
        if not share or "/" in share or chr(92) in share:
            raise ValueError("share")
        if not directory:
            raise ValueError("directory")
        path = share + "/" + directory
        unc = "\\\\" + host + "\\" + path.replace("/", "\\")
        p = Profile.from_input(alias, unc, port, pin)
        old = self.rows.get(p.alias)
        if old and (old.unc, old.port, old.pin) != (p.unc, p.port, p.pin):
            raise ValueError("alias_used")
        return old or p

    def clear_fields(self):
        self.saved.set(False)
        self.reuse.configure(state="disabled")
        self.connect.configure(state="disabled")
        for item in (self.account, self.password):
            item.configure(state="normal")
            item.delete(0, "end")
            item.configure(state="disabled")

    def toggle_saved(self):
        if self.busy or self.pending or not self.session or not self.session.live():
            self.clear_fields()
            return
        for item in (self.account, self.password):
            item.configure(state="normal")
            item.delete(0, "end")
            if self.saved.get():
                item.configure(state="disabled")

    def reset(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if self.busy:
            self.busy = False
            self.selector.configure(state="readonly")
            for control in [*self.actions, *(e for _, e in self.inputs)]:
                control.configure(state="normal")
        pending = self.pending
        self.pending = None
        self.submitted = None
        self.clear_fields()
        self.secret = None
        if pending:
            pending.cancel()
        if self.session:
            self.session.close()
            self.session = None
        self.profile = None

    def save(self):
        self.reset()
        try:
            p = self.read_profile()
            if p.alias not in self.rows:
                self.store.save(p)
            self.refresh(p.alias)
            saved = self.rows[p.alias]
            self.status.set(self._errors.get(saved.state, self._text(ERRORS["storage_error"])))
        except ValueError as exc:
            self.status.set(self._errors.get(str(exc), self._text(ERRORS["storage_error"])))
        except Exception:
            self.status.set(self._text(ERRORS["storage_error"]))

    def forget(self):
        profile = self.rows.get(self.selector.get())
        if not profile or not messagebox.askyesno(self._text("移除连接"), self._text("移除本机配置和加密凭据？共享文件不会更改。"), parent=self):
            return
        self.reset()
        try:
            self.store.forget(profile)
            self.refresh()
            self.choose()
        except Exception:
            self.status.set(self._text(ERRORS["storage_error"]))

    def verify(self):
        self.reset()
        old = self.rows.get(self.selector.get())
        if old and old.pin == DIRECT_SMB_MODE:
            self.status.set(self._text("普通 SMB3 直连不能在此 TLS 管理窗口发起验证。请从设置中的共享地址重新确认目标。"))
            return
        try:
            self.profile = p = self.read_profile()
            self.session = self.factory(parse_smb_target(p.unc), p.port, p.pin, check_directory)
            self.pending = self.session.verify_peer(self.session.approval)
        except ValueError as exc:
            self.status.set(self._errors.get(str(exc), self._text(ERRORS["address"])))
            return
        except Exception:
            self.reset()
            self.status.set(self._text(ERRORS["unavailable"]))
            return
        self.status.set(self._text("正在核验证书和加密连接，尚未发送凭据…"))
        self.poll()

    def check_live(self):
        if self.busy or self.pending or not self.session:
            return
        if not self.session.live():
            self.reset()
            self.status.set(self._text("已验证的连接失效，请重新核验身份。"))

    def submit(self):
        self.check_live()
        if (not self.session or self.busy or self.pending or not self.session.live()
                or self.connect.instate(["disabled"])):
            return
        try:
            current = self.read_profile()
            if current != self.profile:
                self.reset()
                self.status.set(self._text(ERRORS["trust_changed"]))
                return
            stored = self.store.profiles().get(self.profile.alias)
            if self.profile.alias in self.rows and stored != self.profile:
                self.reset()
                self.refresh()
                self.status.set(self._text(ERRORS["trust_changed"]))
                return
            if self.saved.get() and self.profile.state == "verified" and self.profile.key:
                try:
                    credentials = self.store.vault.load(self.profile.binding)
                except (OSError, ValueError):
                    self.reset()
                    self.status.set(self._text(ERRORS["storage_error"]))
                    return
            else:
                credentials = self.account.get().strip(), self.password.get()
            if not credentials or not all(credentials):
                self.status.set(self._text("请输入账号和密码，或取消使用已保存的凭据。"))
                return
            # A crash or cancellation must not leave an old success displayed.
            present = self.profile.alias in self.rows
            expected = self.profile if present else None
            self.profile = self.store.save(
                self.profile, "interrupted", expected=expected)
            self.refresh(self.profile.alias)
            self.pending = self.session.connect_and_verify(self.session.approval, *credentials)
            self.secret = credentials
            self.submitted = self.profile
            self.busy = True
            self.clear_fields()
            self.selector.configure(state="disabled")
            for control in [*self.actions, *(e for _, e in self.inputs)]:
                control.configure(state="disabled")
            self.status.set(self._text("正在验证临时目录的写入、回读和清理…"))
            self.poll()
        except ValueError:
            self.reset()
            self.status.set(self._text(ERRORS["trust_changed"]))
        except Exception:
            self.reset()
            self.status.set(self._text(ERRORS["unavailable"]))

    def finish(self, status):
        p = self.submitted or self.profile
        self.submitted = None
        try:
            if p is not None:
                try:
                    present = p.alias in self.rows
                    expected = p if present else None
                    self.store.save(
                        p, status, self.secret if status == "verified" else None,
                        expected=expected,
                    )
                except ValueError as exc:
                    if str(exc) != "changed":
                        raise
                    self.status.set(self._text(ERRORS["trust_changed"]))
                except CleanupWarning:
                    self.refresh(p.alias)
                    self.status.set(self._text(ERRORS["cleanup_warning"]))
                    return
                else:
                    self.refresh(p.alias)
                    self.status.set(self._errors.get(status, self._text(ERRORS["unavailable"])))
            else:
                self.status.set(self._errors.get(status, self._text(ERRORS["unavailable"])))
        except Exception:
            self.status.set(self._text(ERRORS["storage_error"]))
        finally:
            self.reset()

    def poll(self):
        self.timer = None
        if not self.pending.done():
            self.timer = self.after(80, self.poll)
            return
        try:
            result = self.pending.result()
        except Exception:
            result = None
        self.pending = None
        if not self.busy:
            if result is not True or not self.session.live():
                self.submitted = self.profile
                self.finish(getattr(self.session, "failure", "identity"))
                return
            self.submitted = None
            self.toggle_saved()
            self.connect.configure(state="normal")
            if self.profile.state == "verified" and self.profile.key:
                self.reuse.configure(state="normal")
            self.status.set(self._text("已确认服务器身份及 SMB 3.1.1。请在此窗口输入凭据。"))
            return
        self.busy = False
        self.selector.configure(state="readonly")
        for control in [*self.actions, *(e for _, e in self.inputs)]:
            control.configure(state="normal")
        self.finish(result.value if type(result) is VerifyResult else "unavailable")

    def destroy(self):
        self.reset()
        super().destroy()
