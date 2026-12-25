"""Local desktop widget for Add SMB. No HTTP, WebView input or credential store."""
from concurrent.futures import Future
from enum import Enum
import tkinter as tk
from tkinter import ttk

from tvd_smb_native_add import NativeAddStatus, native_smb_approval
from tvd_smb_window_qa import start_window_trace

class VerifyResult(str,Enum):
    VERIFIED = "verified"
    PERMISSION = "permission"
    PATH = "path"
    TIMEOUT = "timeout"
    MISMATCH = "mismatch"
    CLEANUP = "cleanup"
    PROTOCOL = "protocol"
    AUTH_FAILED = "auth_failed"
    WRITE_FAILED = "write_failed"
    CREATE_FAILED = "create_failed"
    FLUSH_FAILED = "flush_failed"
    READ_FAILED = "read_failed"
    DFS_UNSUPPORTED = "dfs_unsupported"
    ENCRYPTION_FAILED = "encryption_failed"
    TRUST_CHANGED = "trust_changed"
    UNAVAILABLE = "unavailable"

_MESSAGES={
    VerifyResult.PERMISSION: "Permission denied. Check share and directory permissions.",
    VerifyResult.PATH: "Share or directory not found. Check the path.",
    VerifyResult.TIMEOUT: "Connection timed out. Cleanup is unconfirmed.",
    VerifyResult.MISMATCH: "Read-back did not match. Check the temporary share.",
    VerifyResult.CLEANUP: "Deletion could not be confirmed. Check the temporary directory.",
    VerifyResult.PROTOCOL: "SMB 3.1.1 or encrypted transport unavailable.",
    VerifyResult.VERIFIED: "Connection verified: write, read-back and cleanup passed.",
    VerifyResult.AUTH_FAILED: "Sign-in failed. Check the account and password.",
    VerifyResult.WRITE_FAILED: "Could not verify write access. Check the share permissions.",
    VerifyResult.CREATE_FAILED: "Could not create the temporary file.",
    VerifyResult.FLUSH_FAILED: "The server did not confirm the temporary file was flushed.",
    VerifyResult.READ_FAILED: "Could not read back the temporary file.",
    VerifyResult.DFS_UNSUPPORTED: "This probe does not follow DFS referrals.",
    VerifyResult.ENCRYPTION_FAILED: "The authenticated session did not support SMB encryption.",
    VerifyResult.TRUST_CHANGED: "Share identity changed. Recheck the address.",
    VerifyResult.UNAVAILABLE: "Could not connect. Check the address and network.",
}

class SmbAddPanel(ttk.Frame):
    """Wiring requires a trusted host; submit must verify the peer before sending credentials.

    approved_for is a local nonblocking lookup; verify_peer is a credential-free
    supervised identity check returning Future[bool]. connect_and_verify returns a
    Future[VerifyResult] issued by the supervised exact-target connector.
    The widget never saves credentials or creates a connection itself.
    """
    def __init__(self, parent, *, approved_for, connect_and_verify, verify_peer=None, cancel_peer=None):
        super().__init__(parent,padding=16)
        if not callable(approved_for) or not callable(connect_and_verify):
            raise TypeError("SMB panel requires a trusted native host")
        self._approved_for=approved_for
        self._verify=connect_and_verify
        self._abort=cancel_peer
        self._verify_peer=verify_peer
        self._expire_id=None
        self._peer_pending=None
        self._peer_poll_id=None
        self._grant=None
        self._pending=None
        self._submitted=None
        self._closed=False
        self._poll_id=None
        self._timer=None
        self.host_text=tk.StringVar(self)
        self.status=tk.StringVar(self,value="Enter an approved SMB share address.")
        ttk.Label(self,text="Add SMB",font=("Segoe UI",14,"bold")).grid(row=0,column=0,columnspan=2,sticky="w",pady=(0,10))
        ttk.Label(self,text="Share address").grid(row=1,column=0,sticky="w",padx=(0,14),pady=4)
        self.address=ttk.Entry(self,textvariable=self.host_text,width=43)
        self.address.grid(row=1,column=1,sticky="ew",pady=4)
        ttk.Label(self,text="Account").grid(row=2,column=0,sticky="w",padx=(0,14),pady=4)
        self.account=ttk.Entry(self,exportselection=False)
        self.account.grid(row=2,column=1,sticky="ew",pady=4)
        ttk.Label(self,text="Password").grid(row=3,column=0,sticky="w",padx=(0,14),pady=4)
        self.password=ttk.Entry(self,show="*",exportselection=False)
        self.password.grid(row=3,column=1,sticky="ew",pady=4)
        self.connect=ttk.Button(self,text="Connect and verify",command=self.submit)
        self.connect.grid(row=4,column=1,sticky="e",pady=(10,6))
        self.status_label = ttk.Label(
            self, textvariable=self.status, wraplength=self.winfo_fpixels("320p"),
            justify="left", anchor="w", padding=(0, 8),
        )
        self.status_label.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.address.bind("<Return>", lambda _: self.evaluate_address())
        self.columnconfigure(1,weight=1)
        self._trace=self.host_text.trace_add("write",self._address_changed)
        self._fields(False)

    def _fields(self,enabled):
        for widget in (self.account,self.password,self.connect):
            widget.configure(state="normal" if enabled else "disabled")

    def _clear(self):
        for item in (self.account,self.password):
            item.configure(state="normal")
            item.delete(0,"end")
        self._fields(False)

    def _expire(self):
        if self._grant is not None:
            self._cancel_peer()
            self._grant=None
            self._clear()
            self.status.set("Identity check expired. Re-enter the address.")

    def _cancel_peer(self):
        if self._expire_id is not None:
            self.after_cancel(self._expire_id)
            self._expire_id=None
        if self._peer_poll_id is not None:
            self.after_cancel(self._peer_poll_id)
            self._peer_poll_id=None
        previous,self._peer_pending=self._peer_pending,None
        if previous is not None:
            previous.cancel()
        if self._abort is not None:
            self._abort()

    def _address_changed(self,*_):
        self._cancel_peer()
        self._grant=None
        self._clear()
        if self._timer is not None: self.after_cancel(self._timer)
        self._timer=self.after(250,self.evaluate_address)

    def evaluate_address(self):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer=None
        if self._closed or self._pending is not None: return
        self._clear()
        value=self.host_text.get()
        verdict,approval=native_smb_approval(value,approved_for=self._approved_for)
        self._grant=None
        self._fields(False)
        if approval is not None:
            self._cancel_peer()
            if not callable(self._verify_peer):
                self.status.set("This share does not have a trusted connection.")
                return
            try:
                pending=self._verify_peer(approval)
            except (OSError, ValueError, RuntimeError):
                pending=None
            if not isinstance(pending,Future):
                self.status.set("Could not confirm this server's identity.")
                return
            self._peer_pending=pending
            self.status.set("Checking server identity...")
            self._poll_peer(pending,value,approval)
        elif not value:
            self.status.set("Enter an approved SMB share address.")
        elif verdict is NativeAddStatus.INVALID_ADDRESS:
            self.status.set("Enter a valid SMB share address.")
        else:
            self.status.set("This share does not have a trusted connection.")

    def _poll_peer(self,pending,address,approval):
        if self._closed or self._peer_pending is not pending:
            return
        self._peer_poll_id=None
        if not pending.done():
            self._peer_poll_id=self.after(60,lambda:self._poll_peer(pending,address,approval))
            return
        self._peer_pending=None
        try:
            verified=pending.result() is True
        except Exception:
            verified=False
        if (not verified or self.host_text.get()!=address or
            native_smb_approval(address,approved_for=self._approved_for)[1]!=approval):
            self.status.set("Could not confirm this server's identity.")
            return
        self._expire_id=self.after(60000,self._expire)
        self._grant=approval
        self._fields(True)
        self.status.set("Server identity verified. Connecting will write, check and delete one 16-byte test file.")

    def submit(self):
        if self._closed or self._pending is not None or self._grant is None: return
        value=self.host_text.get()
        _,current=native_smb_approval(value,approved_for=self._approved_for)
        if current!=self._grant:
            self._grant=None
            self._clear()
            self.status.set(_MESSAGES[VerifyResult.TRUST_CHANGED])
            return
        account=self.account.get().strip()
        password=self.password.get()
        if not account or not password:
            self.status.set("Enter both the account and password.")
            return
        self._clear()
        self.address.configure(state="disabled")
        self.status.set("Verifying share access...")
        try:
            pending=self._verify(current,account,password)
            if not isinstance(pending,Future):
                raise TypeError("Invalid SMB verification handle")
        except Exception:
            self.address.configure(state="normal")
            self._grant=None
            self._fields(False)
            self.status.set(_MESSAGES[VerifyResult.UNAVAILABLE])
            return
        finally:
            del account,password
        self._grant=None
        self._submitted=(value,current)
        self._pending=pending
        self._poll()

    def _poll(self):
        self._poll_id=None
        if self._closed or self._pending is None: return
        if not self._pending.done():
            self._poll_id=self.after(60,self._poll)
            return
        try:
            result=self._pending.result()
        except Exception:
            result=VerifyResult.UNAVAILABLE
        self._pending=None
        submitted,self._submitted=self._submitted,None
        self.address.configure(state="normal")
        address=self.host_text.get()
        if submitted!=(address,native_smb_approval(address,approved_for=self._approved_for)[1]):
            result=VerifyResult.TRUST_CHANGED
        if type(result) is not VerifyResult: result=VerifyResult.UNAVAILABLE
        if result is VerifyResult.VERIFIED or result is VerifyResult.TRUST_CHANGED:
            self._grant=None
            self._fields(False)
        else:
            self._fields(self._grant is not None)
        self.status.set(_MESSAGES[result])

    def destroy(self):
        self._closed=True
        self._cancel_peer()
        self.host_text.trace_remove("write",self._trace)
        for timer in (self._timer,self._poll_id):
            if timer is not None: self.after_cancel(timer)
        if self._pending is not None: self._pending.cancel()
        self._pending=None
        self._grant=None
        self._clear()
        super().destroy()


def show_native_panel(hwnd, provider, direct_target=None, language="zh-CN", theme="dark"):
    """Only the desktop composition root may supply a supervised session."""
    import ctypes
    from ctypes import wintypes
    user = ctypes.windll.user32
    trace = start_window_trace()
    trace("tk_create_begin")
    root = tk.Tk()
    trace("tk_create_end")
    root.withdraw()
    from tvd_smb_ui_style import install_native_style
    install_native_style(root, theme)
    session = None
    saved_manager = False
    try:
        root.title({"zh-CN":"TVD · 添加 SMB","en":"TVD · Add SMB","ja":"TVD · SMB 接続を追加"}.get(language,"TVD · 添加 SMB"))
        root.resizable(False, False)
        if provider is not None:
            trace("provider_begin")
            session = provider()
            trace("provider_end")
        from tvd_smb_profiles import ProfileStore
        if direct_target is not None:
            if not isinstance(session, ProfileStore):
                return
            from tvd_smb_direct_panel import DirectCredentialsPanel
            store, session = session, None
            root.title({"zh-CN":"TVD · 确认 SMB 目标","en":"TVD · Confirm SMB target","ja":"TVD · SMB 接続先の確認"}.get(language,"TVD · 确认 SMB 目标"))
            panel = DirectCredentialsPanel(root, store, direct_target, language=language)
            saved_manager = True
            panel.pack(fill="both", expand=True)
        elif isinstance(session, ProfileStore):
            from tvd_smb_saved_panel import SavedConnectionsPanel
            store, session = session, None
            trace("profile_panel_begin")
            panel = SavedConnectionsPanel(root, store, language=language)
            saved_manager = True
            trace("profile_panel_end")
        else:
            panel = SmbAddPanel(
                root,
                approved_for=session.approved_for if session else lambda target: None,
                verify_peer=session.verify_peer if session else None,
                cancel_peer=session.cancel if session else None,
                connect_and_verify=session.connect_and_verify if session else lambda *_: None,
            )
            panel.pack(fill="both", expand=True)
            if session is not None:
                panel.status.set("Temporary share only. Connect will create, verify and delete one 16-byte file.")
            if session is None:
                panel.address.configure(state="disabled")
                panel.status.set("No trusted SMB connection configured. Sign-in is disabled.")
        trace("tk_geometry_begin")
        root.update_idletasks()
        trace("tk_geometry_end")
        # Assign an owner without disabling the WebView message pump.
        owner = wintypes.HWND(hwnd)
        user.GetParent.restype = wintypes.HWND
        trace("win32_owner_begin")
        wrapper = user.GetParent(wintypes.HWND(root.winfo_id()))
        if wrapper:
            set_owner = getattr(user, 'SetWindowLongPtrW', user.SetWindowLongW)
            set_owner.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
            set_owner.restype = ctypes.c_ssize_t
            set_owner(wintypes.HWND(wrapper), -8, int(hwnd))
            # Defer the optional chrome change until Tk has painted.  SetWindowRgn
            # generates window-position/configure messages: never call it from a
            # Configure callback (the window here is deliberately non-resizable).
            def apply_chrome_once():
                if not saved_manager or not user.IsWindow(wintypes.HWND(wrapper)):
                    return
                get_long = getattr(user, "GetWindowLongPtrW", user.GetWindowLongW)
                get_long.argtypes = (wintypes.HWND, ctypes.c_int)
                get_long.restype = ctypes.c_ssize_t
                old_style = get_long(wintypes.HWND(wrapper), -16)
                if not old_style:
                    return
                set_owner(wintypes.HWND(wrapper), -16, old_style & ~0x00C40000)
                user.SetWindowPos(wintypes.HWND(wrapper), None, 0, 0, 0, 0, 0x37)
                visual = wintypes.RECT()
                if not user.GetWindowRect(wintypes.HWND(wrapper), ctypes.byref(visual)):
                    return
                width, height = visual.right - visual.left, visual.bottom - visual.top
                if min(width,height) < 80:
                    return
                gdi = ctypes.windll.gdi32
                gdi.CreateRoundRectRgn.argtypes = (ctypes.c_int,)*6
                gdi.CreateRoundRectRgn.restype = wintypes.HRGN
                user.SetWindowRgn.argtypes = (wintypes.HWND, wintypes.HRGN, wintypes.BOOL)
                user.SetWindowRgn.restype = ctypes.c_int
                gdi.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
                radius = max(12, round(root.winfo_fpixels("17p")))
                region = gdi.CreateRoundRectRgn(0,0,width+1,height+1,radius*2,radius*2)
                if region and not user.SetWindowRgn(wintypes.HWND(wrapper),region,True):
                    gdi.DeleteObject(region)
            if saved_manager:
                root.after(120, apply_chrome_once)
            bounds = wintypes.RECT()
            if user.GetWindowRect(owner, ctypes.byref(bounds)):
                x = (bounds.left + bounds.right - root.winfo_reqwidth()) // 2
                y = (bounds.top + bounds.bottom - root.winfo_reqheight()) // 2
                # SetWindowPos accepts negative coordinates on secondary displays.
                user.SetWindowPos(wintypes.HWND(wrapper), None, x, y, 0, 0, 0x15)
        trace("win32_owner_end")
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.bind("<Escape>", lambda event: root.quit())
        def watch_owner():
            if not user.IsWindow(owner):
                root.quit()
            else:
                if hasattr(panel, "check_live"):
                    panel.check_live()
                elif session and panel._grant is not None and not session.live():
                    panel._expire()
                root.after(150, watch_owner)
        watch_owner()
        trace("tk_show_begin")
        root.deiconify()
        trace("tk_show_end")
        root.after_idle(lambda: trace("tk_first_idle"))
        primary = getattr(panel, "primary_focus", None)
        focus = primary() if callable(primary) else getattr(panel, "address", root)
        focus.focus_set()
        trace("tk_mainloop_begin")
        root.mainloop()
        trace("tk_mainloop_end")
    finally:
        try:
            root.destroy()
        finally:
            if session is not None:
                session.close()
