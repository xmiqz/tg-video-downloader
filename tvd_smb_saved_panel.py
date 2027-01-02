"""Native saved SMB connection manager, shared TVD material style.
Only manages the authorized local encrypted profile store; never touches remote files.
"""
import tkinter as tk
from tkinter import ttk
from tvd_smb_profile_panel import ERRORS
from tvd_smb_ui_locale import plain_smb_text
from tvd_smb_ui_style import install_native_style, palette

_LOCAL = {
    "已验证": ("Verified", "検証済み"),
    "已连接": ("Connected", "接続済み"),
    "已停用": ("Disabled", "無効"),
    "尚未验证": ("Not verified", "未検証"),
    "确认移除": ("Remove connection", "接続を削除"),
    "取消": ("Cancel", "キャンセル"),
    "请确认移除该连接的本机配置和加密凭据。共享文件不会更改。":
        ("Remove this local configuration and encrypted credentials? Shared files will not change.",
         "この端末の設定と暗号化された認証情報を削除しますか？共有ファイルは変更されません。"),
    "仅移除此设备的连接，不会更改共享文件。":
        ("Manage connections on this device only. Shared files will not change.",
         "この端末の接続のみを管理します。共有ファイルは変更されません。"),
    "连接已改变，请重新选择。": ("Connection changed. Select it again.", "接続が変更されました。再選択してください。"),
}
def _local(value, language):
    if value in _LOCAL and language in ("en","ja"):
        return _LOCAL[value][language=="ja"]
    return plain_smb_text(value, language)

def _font(language):
    return "Microsoft YaHei UI" if language=="zh-CN" else ("Yu Gothic UI" if language=="ja" else "Segoe UI")

def _configure_manager(parent, language):
    if not getattr(parent,"_tvd_smb_style_images",None):
        install_native_style(parent,getattr(parent,"_tvd_smb_theme","dark"))
    p=palette(parent._tvd_smb_theme)
    st=ttk.Style(parent);family=_font(language)
    for name,fg,size,weight in (
        ("TVD.ManagerTitle.TLabel",p["ink"],15,"bold"),
        ("TVD.ManagerNote.TLabel",p["dim"],10,"normal"),
        ("TVD.ManagerField.TLabel",p["ink"],10,"bold"),
        ("TVD.ManagerValue.TLabel",p["ink"],11,"normal"),
        ("TVD.ManagerStatus.TLabel",p["dim"],10,"normal"),
        ("TVD.ManagerVerified.TLabel","#147b5e" if parent._tvd_smb_theme=="light" else "#60e1b0",10,"bold"),
        ("TVD.ManagerWarning.TLabel","#a52236" if parent._tvd_smb_theme=="light" else "#ffc2ca",10,"normal"),
    ):
        st.configure(name,background=p["panel"],foreground=fg,font=(family,size,weight),anchor="w")
    # Reuse the same rounded nine-slice surfaces as native TVD input/buttons,
    # not a separate custom image plate (which previously produced white corners).
    for name,base,color in (("TVD.ManagerClose.TButton","TVD.Primary.TButton","#ffffff"),
                             ("TVD.ManagerRemove.TButton","TButton","#a52236" if parent._tvd_smb_theme=="light" else "#ffc2ca"),
                             ("TVD.ManagerCancel.TButton","TButton",p["ink"])):
        st.layout(name,st.layout(base))
        st.configure(name,background=p["panel"],foreground=color,font=(family,10,"bold"),
                     padding=(14,8),anchor="center")
        st.map(name,foreground=[("disabled",p["dim"])])
    return p

class SavedConnectionsPanel(ttk.Frame):
    def __init__(self,parent,store,language="zh-CN"):
        self._t=lambda value:_local(value,language)
        self._errors={key:self._t(value) for key,value in ERRORS.items()}
        self.colors=_configure_manager(parent,language)
        self.family=_font(language)
        edge=tk.Frame(parent,background=self.colors["border"],bd=0)
        edge.pack(fill="both",expand=True)
        super().__init__(edge,padding="16p")
        self.pack(fill="both",expand=True,padx=1,pady=1)
        self.parent=parent
        self.store=store
        self.rows={}
        self.cards={}
        self.pending_remove=None
        self.selected=tk.StringVar(self)
        self.status=tk.StringVar(self)
        self.warning=tk.StringVar(self)
        self.columnconfigure(0,weight=1)
        ttk.Label(self,text=self._t("已保存的 SMB 连接"),style="TVD.ManagerTitle.TLabel").grid(row=0,column=0,sticky="w")
        ttk.Label(self,text=self._t("仅移除此设备的连接，不会更改共享文件。"),style="TVD.ManagerNote.TLabel",
                  wraplength=self.winfo_fpixels("280p"),justify="left").grid(row=1,column=0,sticky="ew",pady=(5,12))
        self.list_frame=ttk.Frame(self)
        self.list_frame.grid(row=2,column=0,sticky="ew")
        self.list_frame.columnconfigure(0,weight=1)
        self.canvas=tk.Canvas(self.list_frame,width=round(self.winfo_fpixels("285p")),height=1,
                              background=self.colors["panel"],bd=0,highlightthickness=0,takefocus=False)
        self.canvas.grid(row=0,column=0,sticky="ew")
        self.scroll=ttk.Scrollbar(self.list_frame,orient="vertical",command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.card_list=tk.Frame(self.canvas,background=self.colors["panel"],bd=0)
        self.card_window=self.canvas.create_window((0,0),window=self.card_list,anchor="nw")
        self.canvas.bind("<Configure>",self._size_cards)
        self.card_list.bind("<Configure>",lambda e:self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        ttk.Label(self,textvariable=self.status,style="TVD.ManagerStatus.TLabel",
                  wraplength=self.winfo_fpixels("280p"),justify="left").grid(row=3,column=0,sticky="ew",pady=(8,0))
        self.warning_label=ttk.Label(self,textvariable=self.warning,style="TVD.ManagerWarning.TLabel",
                  wraplength=self.winfo_fpixels("280p"),justify="left")
        self.warning_label.grid(row=4,column=0,sticky="ew",pady=(8,0))
        self.warning_label.grid_remove()
        self.rowconfigure(4,minsize=round(self.winfo_fpixels("25p")))
        ttk.Separator(self,orient="horizontal").grid(row=5,column=0,sticky="ew",pady=(12,10))
        actions=ttk.Frame(self);actions.grid(row=6,column=0,sticky="ew")
        self.remove=ttk.Button(actions,text=self._t("移除连接"),command=self.forget,style="TVD.ManagerRemove.TButton")
        self.close_button=ttk.Button(actions,text=self._t("关闭"),command=parent.quit,style="TVD.ManagerClose.TButton")
        self.close_button.pack(side="right",padx=(8,0))
        self.refresh()
        self._fit_window()

    def _size_cards(self,event):
        self.canvas.itemconfigure(self.card_window,width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _wheel(self,event):
        if self.scroll.winfo_manager():
            step=-1 if getattr(event,"num",None)==4 or getattr(event,"delta",0)>0 else 1
            self.canvas.yview_scroll(step,"units")
            return "break"

    def _ensure_visible(self,alias):
        row=self.cards.get(alias)
        if not row:return
        self.parent.update_idletasks()
        region=self.canvas.bbox("all")
        if not region:return
        total=max(1,region[3]-region[1])
        height=self.canvas.winfo_height()
        top=self.canvas.canvasy(0)
        y=row["frame"].winfo_y()
        end=y+row["frame"].winfo_height()
        if y<top:self.canvas.yview_moveto(y/total)
        elif end>top+height:self.canvas.yview_moveto(max(0,end-height)/total)

    def _select_card(self,alias,focus=False):
        if self.pending_remove is not None or alias not in self.rows:return
        self.selected.set(alias)
        self.choose()
        if focus:
            self.cards[alias]["radio"].focus_set()
            self._ensure_visible(alias)

    def _move(self,alias,step):
        if self.pending_remove is not None:return "break"
        aliases=list(self.rows)
        if alias in aliases:
            self._select_card(aliases[max(0,min(len(aliases)-1,aliases.index(alias)+step))],True)
        return "break"

    def _create_cards(self):
        # The radio buttons provide a familiar, visible selection indicator
        # while the entire address/status card can also be clicked.
        for child in self.card_list.winfo_children():child.destroy()
        self.cards={}
        p=self.colors
        width=round(self.winfo_fpixels("250p"))
        for alias,record in self.rows.items():
            frame=tk.Frame(self.card_list,bd=0,highlightthickness=1,
                           highlightbackground=p["border"],background=p["field"],padx=10,pady=8)
            frame.pack(fill="x",pady=(0,7))
            frame.columnconfigure(0,weight=1)
            radio=tk.Radiobutton(frame,text=alias,value=alias,variable=self.selected,
                         command=lambda a=alias:self._select_card(a),font=(self.family,11,"bold"),
                         anchor="w",justify="left",wraplength=width,bd=0,highlightthickness=1,
                         selectcolor=p["field"],foreground=p["ink"],background=p["field"],
                         activebackground=p["hover"],activeforeground=p["ink"],takefocus=True)
            radio.grid(row=0,column=0,sticky="ew")
            address=tk.Label(frame,text=record.unc if record.is_direct else "",font=(self.family,10),
                             anchor="w",justify="left",wraplength=width,foreground=p["dim"],background=p["field"])
            address.grid(row=1,column=0,sticky="ew",padx=(22,0),pady=(0,4))
            verified=record.is_direct and record.state=="verified"
            badge=tk.Label(frame,text=self._t("已连接") if verified else self._t("尚未验证") if record.is_direct else self._t("已停用"),
                           anchor="w",font=(self.family,10,"bold"),foreground=("#147b5e" if self.parent._tvd_smb_theme=="light" else "#60e1b0") if verified else p["dim"],background=p["field"])
            badge.grid(row=2,column=0,sticky="ew",padx=(22,0))
            self.cards[alias]={"frame":frame,"radio":radio,"address":address,"badge":badge}
            for w in (frame,address,badge):
                w.bind("<Button-1>",lambda e,a=alias:self._select_card(a,True))
            radio.bind("<Up>",lambda e,a=alias:self._move(a,-1))
            radio.bind("<Down>",lambda e,a=alias:self._move(a,1))
            radio.bind("<FocusIn>",lambda e,a=alias:self._ensure_visible(a))
            for w in (frame,radio,address,badge):
                for event in ("<MouseWheel>","<Button-4>","<Button-5>"):
                    w.bind(event,self._wheel)
        for w in (self.canvas,self.card_list):
            for event in ("<MouseWheel>","<Button-4>","<Button-5>"):
                w.bind(event,self._wheel)
        self.parent.update_idletasks()
        height=self.card_list.winfo_reqheight()
        limit=round(self.winfo_fpixels("190p"))
        self.canvas.configure(height=min(max(1,height),limit),scrollregion=self.canvas.bbox("all"),yscrollincrement=18)
        if height>limit:self.scroll.grid(row=0,column=1,sticky="ns",padx=(5,0))
        else:self.scroll.grid_remove()
        self.canvas.yview_moveto(0)

    def _fit_window(self):
        # Measure all selected status strings plus the warning to prevent a
        # Win32 rounded-window region from clipping later changes.
        self.parent.update_idletasks()
        width,height=self.winfo_reqwidth(),self.winfo_reqheight()
        selected=self.selected.get()
        for alias in self.rows:
            self._select_card(alias)
            self.parent.update_idletasks()
            width=max(width,self.winfo_reqwidth())
            height=max(height,self.winfo_reqheight())
            self.warning.set(self._t("请确认移除该连接的本机配置和加密凭据。共享文件不会更改。"))
            self.warning_label.grid()
            self.remove.configure(text=self._t("确认移除"))
            self.close_button.configure(text=self._t("取消"))
            self.parent.update_idletasks()
            width=max(width,self.winfo_reqwidth())
            height=max(height,self.winfo_reqheight())
            self._reset_remove()
        if selected:self._select_card(selected)
        width=max(420,width+10)
        height=height+10
        self._fixed_dialog_size=(width,height)
        self.parent.geometry(f"{width}x{height}")

    def primary_focus(self):
        row=self.cards.get(self.selected.get())
        return row["radio"] if row else self.close_button

    def _lock_cards(self,locked):
        for row in self.cards.values():
            row["radio"].configure(state="disabled" if locked else "normal")

    def _reset_remove(self):
        self.pending_remove=None
        self.warning.set("");self.warning_label.grid_remove()
        self.remove.configure(text=self._t("移除连接"),command=self.forget)
        self.close_button.configure(text=self._t("关闭"),command=self.parent.quit,style="TVD.ManagerClose.TButton")
        self._lock_cards(False)

    def refresh(self):
        selected=self.selected.get()
        self._reset_remove()
        try:self.rows=self.store.profiles()
        except Exception:
            self.rows={};self.selected.set("");self._create_cards()
            self.list_frame.grid_remove();self.remove.pack_forget()
            self.status.set(self._errors["storage_error"]);return
        self.selected.set(selected if selected in self.rows else next(iter(self.rows),""))
        self._create_cards()
        if self.rows:
            self.list_frame.grid()
            if not self.remove.winfo_manager():self.remove.pack(side="right")
        else:
            self.list_frame.grid_remove()
            self.remove.pack_forget()
        self.choose()

    def choose(self):
        if self.pending_remove is not None:return
        p=self.colors
        selected=self.selected.get()
        for alias,row in self.cards.items():
            active=alias==selected
            bg=p["hover"] if active else p["field"]
            row["frame"].configure(background=bg,highlightbackground=p["focus"] if active else p["border"])
            for name in ("radio","address","badge"):
                row[name].configure(background=bg)
            row["radio"].configure(selectcolor=bg,highlightbackground=bg,highlightcolor=p["focus"])
        record=self.rows.get(selected)
        self.remove.configure(state="normal" if record else "disabled")
        if not record:self.status.set(self._t("还没有保存的连接。\n回到设置，填写共享地址后添加。"))
        elif record.is_direct and record.state=="verified":self.status.set("")
        elif record.is_direct:self.status.set(self._errors.get(record.state,self._errors["interrupted"]))
        else:self.status.set(self._t("此旧连接已停用，不会自动改为直连。可从设置重新添加普通 SMB。"))

    def forget(self):
        record=self.rows.get(self.selected.get())
        if not record or self.pending_remove is not None:return
        self.pending_remove=record
        self._lock_cards(True)
        self.warning.set(self._t("请确认移除该连接的本机配置和加密凭据。共享文件不会更改。"))
        self.warning_label.grid()
        self.remove.configure(text=self._t("确认移除"),command=self.confirm_forget)
        self.close_button.configure(text=self._t("取消"),command=self.cancel_forget,style="TVD.ManagerCancel.TButton")
        self.close_button.focus_set()

    def cancel_forget(self):
        self._reset_remove()
        self.choose()

    def confirm_forget(self):
        record=self.pending_remove
        if record is None:return
        self._reset_remove()
        try:
            now=self.store.profiles()
            if now.get(record.alias)!=record:
                self.refresh();self.status.set(self._t("连接已改变，请重新选择。"));return
            self.store.forget(record)
        except Exception:
            self.refresh();self.status.set(self._errors["storage_error"]);return
        self.refresh()
