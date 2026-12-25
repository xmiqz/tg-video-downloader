import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import gui
import pytest

from server_app import create_app
from server_config import RuntimeConfig
from tvd_smb import parse_smb_target
from tvd_smb_task_selection import ApprovedChoice,SmbTaskSelections

ID="smb-"+"1"*32
BASE="http://127.0.0.1:8787"
ROUTE="/storage/smb/task-target/local-qa"
TOKEN="loopback-fixture-token"

def invoke(app, method="GET", payload=None, *, auth=True, origin=BASE):
    async def run():
        raw=json.dumps(payload).encode() if payload is not None else b""
        headers=[(b"host",b"127.0.0.1:8787")]
        if auth: headers.append((b"authorization",f"Bearer {TOKEN}".encode()))
        if origin: headers.append((b"origin",origin.encode()))
        if method=="POST": headers.append((b"content-length",str(len(raw)).encode()))
        scope={"type":"http","http_version":"1.1","scheme":"http","method":method,
               "path":ROUTE,"raw_path":ROUTE.encode(),"query_string":b"","headers":headers,
               "client":("127.0.0.1",34000),"server":("127.0.0.1",8787),"root_path":""}
        events=[]
        first=True
        async def receive():
            nonlocal first
            if first:
                first=False
                return {"type":"http.request","body":raw,"more_body":False}
            # Stay connected until middleware flushes response bytes.
            await asyncio.Event().wait()
        async def send(m): events.append(m)
        await asyncio.wait_for(app(scope,receive,send),5)
        h=events[0]; b=b"".join(x.get("body",b"") for x in events[1:])
        return h["status"],dict(h["headers"]),json.loads(b)
    return asyncio.run(run())

def test_scope_persistence_and_target_replacement(tmp_path):
    state={"target":r"\\approved.test\fixture","identity":"test-policy","busy":False}
    record={"id":"local-qa","items":[{"status":"pending"}]}
    deliver=Mock(return_value=True)
    factory=Mock(return_value=deliver)
    def policy():
        return [ApprovedChoice(ID,"QA share",parse_smb_target(state["target"]),state["identity"])]
    def setup():
        s=SmbTaskSelections(private_dir=tmp_path,verify_private=lambda root: root==tmp_path,
            list_approved=policy,build_delivery=factory,load_task=lambda tid:record if tid=="local-qa" else None,
            is_active=lambda tid:state["busy"],is_moving=lambda tid:False)
        api=gui.Api(SimpleNamespace(),smb_selections=s)
        config=RuntimeConfig(data_dir=tmp_path,host="127.0.0.1",port=8787,desktop_mode=True)
        return s,api,create_app(config,engine=object(),api=api,token=TOKEN)
    s,api,app=setup()
    assert invoke(app,auth=False)[0]==401
    assert invoke(app,"POST",{"id":ID},origin=None)[0]==401
    assert invoke(app,"POST",{"id":ID},origin="https://unrelated.test")[0]==401
    state["busy"]=True
    assert invoke(app,"POST",{"id":ID})[0]==409
    state["busy"]=False
    assert invoke(app,"POST",{"id":ID,"unc":state["target"]})[0]==400
    assert invoke(app,"POST",{"id":ID})[0]==200
    s,api,app=setup()
    status,headers,body=invoke(app)
    assert status==200 and headers[b"cache-control"]==b"no-store"
    assert body=={"selected":ID,"state":"selected","choices":[{"id":ID,"label":"QA share"}]}
    assert state["target"] not in repr(body)
    route=api._delivery_resolver("local-qa")
    assert route("media",{},None) is True
    factory.assert_called_once()
    deliver.assert_called_once()
    factory.reset_mock()
    state["identity"]="different-approved-identity"
    assert invoke(app)[2]["state"]=="unavailable"
    with pytest.raises(ValueError): route("media",{},None)
    with pytest.raises(ValueError): api._delivery_resolver("local-qa")
    factory.assert_not_called()
