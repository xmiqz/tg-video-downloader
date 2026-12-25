"""Directory chooser tests use only synthetic profile/transport fixtures."""
from dataclasses import replace
from threading import RLock
from types import SimpleNamespace
import pytest
from tvd_smb_directory_browser import browse_saved_directory, _directory_rows
from tvd_smb_profiles import Profile
from smbprotocol.open import DirectoryAccessMask, CreateDisposition, CreateOptions, FileAttributes, ShareAccess

class Vault:
    def __init__(self):
        self.calls=[]
    def load(self,binding):
        self.calls.append(binding)
        return ("fixture-user","fixture-secret")

class Store:
    def __init__(self):
        self.lock=RLock()
        self.vault=Vault()
        self.profile=replace(Profile.direct(r"\\fixture.invalid\share\authorized"),
                             state="verified", checked="now", key="a"*32)
    def profiles(self):
        return {"row":self.profile} if self.profile is not None else {}

def test_root_and_children_are_profile_relative_no_credentials_in_response():
    store=Store()
    def browser(target,relative,credentials,still_current):
        assert target.directories==("authorized",)
        assert credentials==("fixture-user","fixture-secret")
        assert still_current()
        return {"dirs":[{"name":"Folder","path":"/".join(filter(None,(relative,"Folder")))}],"truncated":False}
    root=browse_saved_directory(store,store.profile.target_id,"",browser=browser)
    assert root["ok"] and root["path"]=="" and root["parent"] is None
    assert root["dirs"]==[{"name":"Folder","path":"Folder"}]
    assert set(root)=={"ok","id","path","parent","dirs","selectable","truncated"}
    nested=browse_saved_directory(store,store.profile.target_id,"Folder",browser=browser)
    assert nested["parent"]=="" and nested["dirs"][0]["path"]=="Folder/Folder"

@pytest.mark.parametrize("path",["../outside",r"\\other\share","/absolute","A:/dir","folder/..","bad//name","a"*241])
def test_invalid_paths_refused_before_credentials_or_transport(path):
    store=Store()
    assert not browse_saved_directory(store,store.profile.target_id,path,
        browser=lambda *a:pytest.fail("transport called"))["ok"]
    assert not store.vault.calls

def test_profile_replaced_during_browse_drops_result():
    store=Store()
    def browser(target,relative,credentials,still_current):
        store.profile=replace(store.profile,key="b"*32)
        assert not still_current()
        return {"dirs":[]}
    assert not browse_saved_directory(store,store.profile.target_id,"",browser=browser)["ok"]

def test_unverified_or_raw_target_refused_before_vault():
    store=Store()
    assert not browse_saved_directory(store,r"\\fixture.invalid\share","")["ok"]
    pid=store.profile.target_id
    store.profile=replace(store.profile,state="saved")
    assert not browse_saved_directory(store,pid,"")["ok"]
    assert not store.vault.calls

def test_worker_cannot_return_escaped_or_wrong_child():
    store=Store()
    assert not browse_saved_directory(store,store.profile.target_id,"inside",browser=lambda *a: {
        "dirs":[{"name":"x","path":"outside/x"}]})["ok"]

class Field:
    def __init__(self,v):self.v=v
    def get_value(self):return self.v
def row(name,attr):
    return {"file_name":Field(name.encode("utf-16-le")),"file_attributes":Field(attr)}
D=FileAttributes.FILE_ATTRIBUTE_DIRECTORY
R=FileAttributes.FILE_ATTRIBUTE_REPARSE_POINT

def test_only_directory_handles_are_opened_and_reparse_files_hidden():
    ops=[]
    active=[]
    class Handle:
        def __init__(self,tree,path):
            self.path=path;self.file_attributes=D;self.page=0
        def create(self,imp,access,attrs,sharing,disposition,options):
            assert disposition==CreateDisposition.FILE_OPEN
            assert options==(CreateOptions.FILE_DIRECTORY_FILE|CreateOptions.FILE_OPEN_REPARSE_POINT)
            assert access & DirectoryAccessMask.FILE_ADD_FILE==0
            assert not sharing & ShareAccess.FILE_SHARE_DELETE
            ops.append(("open",self.path));active.append(self.path)
        def query_directory(self,*args,**kwargs):
            assert active==["","authorized","authorized\\sub"]
            self.page+=1
            return [row(".",D),row("..",D),row("A",D),row("file.mp4",0),row("link",D|R),row("bad/name",D)] if self.page==1 else []
        def close(self):
            assert active.pop()==self.path;ops.append(("close",self.path))
    rows,truncated=_directory_rows(SimpleNamespace(is_dfs_share=False),("authorized","sub"),"sub",open_factory=Handle)
    assert rows==[{"name":"A","path":"sub/A"}] and not truncated
    assert not active
    assert ops[-3:]==[("close","authorized\\sub"),("close","authorized"),("close","")]

def test_dfs_and_ancestor_reparse_are_refused_without_listing():
    with pytest.raises(ValueError):
        _directory_rows(SimpleNamespace(is_dfs_share=True),(),"",open_factory=lambda *a:pytest.fail("opened DFS"))
    closed=[]
    class Handle:
        def __init__(self,tree,path): self.path=path;self.file_attributes=D|R
        def create(self,*a):pass
        def query_directory(self,*a):pytest.fail("listed unsafe directory")
        def close(self):closed.append(self.path)
    with pytest.raises(ValueError):
        _directory_rows(SimpleNamespace(is_dfs_share=False),("authorized",),"",open_factory=Handle)
    assert closed==[""]

def test_web_headless_not_exposed():
    import gui,server_app
    api=object.__new__(gui.Api);api.runtime_mode="headless";api._desktop_smb_profiles=Store()
    assert not api.browse_smb_folders(api._desktop_smb_profiles.profile.target_id)["ok"]

def test_actual_rpc_requires_desktop_loopback_token_and_same_origin(tmp_path, monkeypatch):
    from _v1_support import make_desktop_app, FakeApi, make_web_tree
    from fastapi.testclient import TestClient
    from server_config import RuntimeConfig
    import server_app
    calls=[]
    api=FakeApi()
    api.browse_smb_folders=lambda target_id,subdir: calls.append((target_id,subdir)) or {"ok":True}
    app=make_desktop_app(tmp_path,monkeypatch,api=api)
    body={"method":"browse_smb_folders","params":["fixture",""]}
    auth={"Authorization":"Bearer desk-token"}
    with TestClient(app,base_url="http://127.0.0.1",client=("127.0.0.1",50000)) as client:
        assert client.post("/rpc",json=body).status_code==401
        assert client.post("/rpc",json=body,headers={**auth,"Origin":"http://other.invalid"}).status_code==401
        assert client.post("/rpc",json={**body,"params":["fixture"]},headers=auth).status_code==400
        assert client.post("/rpc",json=body,headers=auth).json()=={"ok":True}
    assert calls==[("fixture","")]
    with TestClient(app,base_url="http://127.0.0.1",client=("192.0.2.12",50000)) as client:
        assert client.post("/rpc",json=body,headers=auth).status_code==401
    headless=server_app.create_app(RuntimeConfig(data_dir=tmp_path/"headless",host="127.0.0.1",port=0),
        engine=object(),api=api,token="desk-token")
    with TestClient(headless,base_url="http://127.0.0.1",client=("127.0.0.1",50000)) as client:
        assert client.post("/rpc",json=body,headers=auth).status_code==400
    assert calls==[("fixture","")]

def test_capability_advertised_is_not_referral_and_same_tree_qualification():
    from smbprotocol.exceptions import PathNotCovered
    seen=[]
    class Handle:
        def __init__(self,tree,path):self.path=path;self.file_attributes=D;seen.append(path)
        def create(self,*args):pass
        def query_directory(self,*args,**kwargs):return []
        def close(self):pass
    tree=SimpleNamespace(is_dfs_share=True)
    rows,truncated=_directory_rows(tree,("authorized",),"",share_prefix=("fixture.invalid","share"),open_factory=Handle)
    assert rows==[] and not truncated
    assert seen==[chr(92).join(("fixture.invalid","share")),chr(92).join(("fixture.invalid","share","authorized"))]
    class Referral(Handle):
        def create(self,*a):raise PathNotCovered()
    seen.clear()
    with pytest.raises(PathNotCovered):
        _directory_rows(tree,("authorized",),"",share_prefix=("fixture.invalid","share"),open_factory=Referral)
    assert len(seen)==1

def test_create_explicit_one_child_uses_exclusive_no_overwrite():
    from tvd_smb_directory_browser import create_saved_folder
    store=Store();calls=[]
    def worker(target,relative,credentials,still_current,name):
        assert target.directories==("authorized",)
        assert relative=="sub" and name=="Channel"
        assert still_current()
        calls.append(name)
        return {"created":"sub/Channel"}
    result=create_saved_folder(store,store.profile.target_id,"sub","Channel",browser=worker)
    assert result=={"ok":True,"id":store.profile.target_id,"path":"sub/Channel"} and calls==["Channel"]
    for name in ("../outside","other/share","other"+chr(92)+"share","", "CON","a"*241):
        assert not create_saved_folder(store,store.profile.target_id,"sub",name,browser=lambda *a:pytest.fail("unsafe creation"))["ok"]
    ops=[]
    class Handle:
        def __init__(self,tree,path):self.path=path;self.file_attributes=D
        def create(self,imp,access,attrs,sharing,disposition,options):
            assert not options & CreateOptions.FILE_DELETE_ON_CLOSE
            ops.append((self.path,disposition))
        def close(self):pass
    result,_=_directory_rows(SimpleNamespace(is_dfs_share=False),("authorized","sub"),"sub",
                             open_factory=Handle,create_name="Channel")
    assert result=="sub/Channel"
    assert ops[-1]==(chr(92).join(("authorized","sub","Channel")),CreateDisposition.FILE_OPEN_IF)
    assert all(o[1]==CreateDisposition.FILE_OPEN for o in ops[:-1])

def test_existing_name_and_uncertain_results_are_not_retried():
    from tvd_smb_directory_browser import create_saved_folder
    store=Store()
    for reason in ("exists","referral","permission","unconfirmed"):
        calls=[]
        def worker(*args):
            calls.append(True);return {"reason":reason}
        assert create_saved_folder(store,store.profile.target_id,"","Channel",browser=worker)["reason"]==reason
        assert len(calls)==1

def test_no_separate_folder_creation_rpc_and_headless_denied(tmp_path,monkeypatch):
    from _v1_support import make_desktop_app, FakeApi
    from fastapi.testclient import TestClient
    import gui
    a=object.__new__(gui.Api);a.runtime_mode="headless";a._desktop_smb_profiles=Store()
    assert not a._ensure_smb_download_folder(a._desktop_smb_profiles.profile.target_id,"","Channel")["ok"]
    app=make_desktop_app(tmp_path,monkeypatch,api=FakeApi())
    auth={"Authorization":"Bearer desk-token"}
    with TestClient(app,base_url="http://127.0.0.1",client=("127.0.0.1",50000)) as client:
        for method in ("create_smb_folder","_ensure_smb_download_folder"):
            assert client.post("/rpc",json={"method":method,"params":["fixture","","Channel"]},headers=auth).status_code==400
