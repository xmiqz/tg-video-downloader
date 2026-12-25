import copy
from types import SimpleNamespace
from unittest.mock import Mock

import gui
import tvd_job_application as jobs

def preflight(resolver, tmp_path, status="pending", flags=None):
    (tmp_path / "demo.mp4").write_bytes(b"spool fixture")
    original={"id":"task-a","folder":str(tmp_path),"items":[{
        "msg":1,"name":"demo.mp4","size":13,"status":status}]}
    task=copy.deepcopy(original)
    api=gui.Api(SimpleNamespace(),delivery_resolver=resolver)
    reconcile=api._job_dependencies().reconcile_task
    build=Mock(side_effect=ValueError("test stop before starting job"))
    save=Mock()
    deps=SimpleNamespace(client=lambda:object(),load_task=lambda _id:task,
            resolve_runtime_folder=lambda *args,**kw:(tmp_path,""),
            is_task_active=lambda _id:False,is_task_moving=lambda _id:False,
            reconcile_task=reconcile,build_planned=build,save_task=save)
    result=jobs.resume_task("task-a",**(flags or {}),deps=deps)
    return result,task,build,save

def test_resume_preserves_staged_items_until_remote_confirmation(tmp_path):
    for status, flags in [("pending",{}),("failed",{"only_failed":True})]:
        selected=Mock(return_value=lambda *args:True)
        result,task,build,save=preflight(selected,tmp_path,status,flags)
        selected.assert_called_once_with("task-a")
        build.assert_called_once()
        assert task["items"][0]["status"]==status
        assert "test stop" in result["error"]
        save.assert_not_called()

def test_local_reconcile_still_promotes_existing_file(tmp_path):
    result,task,build,save=preflight(None,tmp_path)
    assert not result["ok"] and task["items"][0]["status"]=="exists"
    build.assert_not_called()
    save.assert_called_once()

def test_changed_share_cannot_reconcile_or_start_remote_session(tmp_path):
    selected=Mock(side_effect=ValueError("private UNC not reportable"))
    result,task,build,save=preflight(selected,tmp_path)
    assert result=={"ok":False,"error":"Could not verify the download destination."}
    assert task["items"][0]["status"]=="pending"
    build.assert_not_called()
    save.assert_not_called()
