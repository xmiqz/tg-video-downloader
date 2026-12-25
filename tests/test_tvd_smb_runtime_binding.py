import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import gui
import tg_video_dl as core

def test_gui_resolves_only_exact_task_and_wires_verified_transfer(monkeypatch,tmp_path):
    received=[]
    selected=Mock(return_value=True)
    resolver=Mock(side_effect=lambda key: selected if key=="checked" else None)
    async def orchestration(client,item,target,ctl,state,*,policy,hooks):
        received.append(hooks.deliver_verified)
        if hooks.deliver_verified is not None:
            return await core.download_orchestration._deliver_verified_download(target,item,state,hooks)
        return "skip-exists"
    async def session(client,task,sess,*,gui,lazy_statuses,deps):
        target=tmp_path/"video.mp4"
        target.write_bytes(b"fixture")
        return await deps.download_one(client,{},str(target),None)
    monkeypatch.setattr(core.download_orchestration,"download_one",orchestration)
    monkeypatch.setattr(core.application_service,"run_download_session",session)
    api=gui.Api.__new__(gui.Api)
    api._delivery_resolver=resolver
    async def run():
        bound=api._job_dependencies().run_download_session
        assert await bound(None,{"id":"checked"},SimpleNamespace(task_id="checked"),gui={})=="ok"
        assert await bound(None,{"id":"other"},SimpleNamespace(task_id="other"),gui={})=="skip-exists"
    # The dependency builder requires the same initialized desktop Api fields as production.
    api=gui.Api(SimpleNamespace())
    api._delivery_resolver=resolver
    asyncio.run(run())
    assert received==[selected,None]
    assert selected.call_count==1
    assert Path(selected.call_args.args[0]).name=="video.mp4"

def test_missing_or_changed_binding_closes_registered_session_without_download(monkeypatch):
    close=AsyncMock()
    run=AsyncMock()
    monkeypatch.setattr(core,"_close_session",close)
    monkeypatch.setattr(core.application_service,"run_download_session",run)
    resolver=Mock(side_effect=ValueError("private destination configuration"))
    async def exercise():
        for task_id in ("selected","mismatch"):
            result=await core.run_download_session(None,{"id":task_id},SimpleNamespace(task_id="selected"),delivery_resolver=resolver)
            assert result["status"]=="error"
            assert "private" not in result["error"]
    asyncio.run(exercise())
    assert close.await_count==2
    resolver.assert_called_once_with("selected")
    run.assert_not_called()
