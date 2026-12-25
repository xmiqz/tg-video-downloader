from types import SimpleNamespace
from tvd_smb_saved_panel import SavedConnectionsPanel
from tvd_smb_ui_locale import native_text
import tkinter as tk

def test_saved_manager_uses_live_store_and_empty_state(monkeypatch, smb_desktop):
    from tvd_smb_profiles import Profile
    import tvd_smb_saved_panel as ui
    class Store:
        def __init__(self):self.rows={"QA fixture":Profile.direct(r"\\fixture.invalid\scratch","QA fixture")}
        def profiles(self):return dict(self.rows)
        def forget(self,record):self.rows.pop(record.alias)
    store=Store()
    root=smb_desktop
    try:
        panel=SavedConnectionsPanel(root,store,language="ja")
        root.update_idletasks()
        assert root.state()=="withdrawn"
        assert panel.rows and panel.cards["QA fixture"]["radio"].cget("state")=="normal"
        # The actual content must be a CHILD of its border frame, not
        # a sibling hidden under the border on Windows Tk.
        assert panel.master is not root
        assert panel.winfo_parent() == str(panel.master)
        assert panel.master.winfo_parent() == str(root)
        assert panel.winfo_manager() == "pack"

        panel.forget()
        assert store.rows and panel.pending_remove is not None
        assert panel.warning.get() and panel.cards["QA fixture"]["radio"].cget("state")=="disabled"
        root.update_idletasks()
        width,height=panel._fixed_dialog_size
        assert panel.winfo_reqwidth()+2<=width
        assert panel.winfo_reqheight()+2<=height
        panel.cancel_forget()
        assert store.rows and panel.pending_remove is None
        panel.forget()
        panel.confirm_forget()
        assert store.rows=={} and panel.rows=={}
        assert panel.primary_focus()==panel.close_button
        assert not panel.cards and not panel.list_frame.winfo_manager()
        assert panel.status.get()==native_text("还没有保存的连接。\n回到设置，填写共享地址后添加。","ja")
    finally:panel.master.destroy()

def test_saved_manager_never_removes_stale_confirmation(smb_desktop):
    from tvd_smb_profiles import Profile
    from tkinter import ttk
    class Store:
        def __init__(self):
            self.rows={"QA fixture":Profile.direct(chr(92)*2+"fixture.invalid"+chr(92)+"scratch","QA fixture")}
            self.removed=[]
        def profiles(self):return dict(self.rows)
        def forget(self,record):self.removed.append(record);self.rows.pop(record.alias)
    store=Store();root=smb_desktop
    panel=SavedConnectionsPanel(root,store,language="zh-CN")
    try:
        style=ttk.Style(root)
        assert style.layout("TVD.ManagerRemove.TButton")==style.layout("TButton")
        assert "Microsoft YaHei UI" in str(style.lookup("TVD.ManagerNote.TLabel","font"))
        panel.forget()
        assert not store.removed and panel.pending_remove is not None
        store.rows["QA fixture"]=Profile.direct(chr(92)*2+"replacement.invalid"+chr(92)+"scratch","QA fixture")
        panel.confirm_forget()
        assert store.rows and not store.removed and panel.pending_remove is None
    finally:panel.master.destroy()


def test_saved_manager_card_selection_multiple_and_locked_confirmation(smb_desktop):
    from tvd_smb_profiles import Profile
    from dataclasses import replace
    from tkinter import ttk
    import tkinter as tk
    class Store:
        def __init__(self):
            self.rows={str(i):Profile.direct(r"\\fixture.invalid\scratch",str(i)) for i in range(8)}
            self.rows["1"]=replace(self.rows["1"],state="verified")
            self.removed=[]
        def profiles(self):return dict(self.rows)
        def forget(self,record):self.removed.append(record.alias);self.rows.pop(record.alias)
    root=smb_desktop
    store=Store()
    panel=SavedConnectionsPanel(root,store,language="en")
    try:
        root.update_idletasks()
        assert set(panel.cards)==set(store.rows)
        assert panel.scroll.winfo_manager()=="grid"
        assert not any(isinstance(w,ttk.Combobox) for w in panel.card_list.winfo_children())
        assert panel.cards["1"]["badge"].cget("text")=="Connected"
        assert panel.cards["3"]["address"].cget("text")==store.rows["3"].unc
        panel.cards["3"]["radio"].invoke()
        assert panel.selected.get()=="3"
        assert panel.cards["3"]["frame"].cget("highlightbackground")==panel.colors["focus"]
        panel.forget()
        panel._select_card("4",True)
        assert panel.selected.get()=="3" and panel.pending_remove.alias=="3"
        assert all(c["radio"].cget("state")=="disabled" for c in panel.cards.values())
        panel.cancel_forget()
        assert not store.removed
        panel._move("3",1)
        assert panel.selected.get()=="4"
        panel.forget()
        panel.confirm_forget()
        assert store.removed==["4"] and len(panel.cards)==7
        assert not panel.pending_remove
        root.update_idletasks()
        w,h=panel._fixed_dialog_size
        assert panel.winfo_reqwidth()+2<=w
        assert panel.winfo_reqheight()+2<=h
    finally:panel.master.destroy()
