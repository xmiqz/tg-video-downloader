import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tvd_download import DownloadHooks, DownloadPolicy, download_one, _deliver_verified_download
from tvd_smb_delivery import DeliveryStatus, deliver_staged_file


class DiskFixture:
    def __init__(self,root):self.root=root
    def create_exclusive(self,name):return (self.root/name).open("xb")
    def open_read(self,name):return (self.root/name).open("rb")
    def publish_exclusive(self,pending,final):
        import os
        if os.name == "nt":
            # Windows rename is atomic and fails if the destination exists.
            os.rename(self.root/pending, self.root/final)
            return
        os.link(self.root/pending,self.root/final)
        self.remove(pending)
    def remove(self,name):(self.root/name).unlink()


def test_verified_spool_retry_goes_to_selected_directory_without_redownload(tmp_path):
    source=tmp_path/"test.mp4"
    source.write_bytes(b"synthetic test download")
    dest=tmp_path/"test-share";dest.mkdir()
    item={"size":source.stat().st_size,"msg":SimpleNamespace(id=1)}
    downloads=Mock()
    async def exists(*_):return True
    def deliver(path,*_):
        with Path(path).open("rb") as io:
            return deliver_staged_file(DiskFixture(dest),io,"remote.mp4",cancelled=lambda:False) is DeliveryStatus.DELIVERED
    hooks=DownloadHooks(validate_target=lambda p,*_:p,metadata_paths=lambda p:(tmp_path/"meta",tmp_path/"meta"/"id"),
                       existing_matches=exists,exec_cap=None,resolve_retries=None,parallel_download=downloads,
                       simple_download=downloads,identity=None,hash_file=None,write_metadata=None,
                       retry_log=None,describe_exception=None,refresh_record=None,classify_error=None,
                       retry_sleep=None,control=None,pause_error=RuntimeError,remove_error=RuntimeError,
                       skip_error=RuntimeError,deliver_verified=deliver)
    policy=DownloadPolicy("fixture",1,1,(),1)
    async def run():
        assert await download_one(None,item,source,None,policy=policy,hooks=replace(hooks,deliver_verified=None))=="skip-exists"
        assert await download_one(None,item,source,None,policy=policy,hooks=hooks)=="ok"
        assert (dest/"remote.mp4").read_bytes()==source.read_bytes()
        assert (await download_one(None,item,source,None,policy=policy,hooks=hooks))[0]=="fail"
        assert source.read_bytes()==b"synthetic test download"
        assert not list(dest.glob(".tvd-delivery-*"))
    asyncio.run(run());downloads.assert_not_called()
