import io
from contextlib import contextmanager

import pytest

from tvd_smb_delivery import DeliveryStatus as Status, deliver_staged_file


class Directory:
    def __init__(self, **faults):
        self.files, self.faults = {}, faults
        self.removed = []
        self.at_publish = lambda: None

    @contextmanager
    def create_exclusive(self, name):
        if self.faults.get("create_conflict"):
            self.files[name] = b"not ours"
            raise FileExistsError()
        self.files[name] = b""
        out = io.BytesIO()
        try:
            yield out
        finally:
            self.files[name] = out.getvalue()

    @contextmanager
    def open_read(self, name):
        if self.faults.get("offline"):
            raise OSError("private location")
        yield io.BytesIO(self.files[name] + self.faults.get("suffix", b""))

    def publish_exclusive(self, pending, final):
        self.at_publish()
        if final in self.files:
            raise FileExistsError()
        self.files[final] = self.files.pop(pending)

    def remove(self, name):
        self.removed.append(name)
        if self.faults.get("cleanup_failure"):
            raise OSError("private location")
        del self.files[name]


def test_delivers_multichunk_without_retaining_partial():
    d = Directory()
    payload = b"x" * 2_500_011
    assert deliver_staged_file(d, io.BytesIO(payload), "試験.mp4", cancelled=lambda: False) == Status.DELIVERED
    assert d.files == {"試験.mp4": payload}


@pytest.mark.parametrize("name", ["..", "NUL.txt", "a/b", r"a\b", "x:ads", ".tvd-delivery-evil"])
def test_invalid_output_name_touches_no_files(name):
    d = Directory()
    assert deliver_staged_file(d, io.BytesIO(b"x"), name, cancelled=lambda: False) == Status.INVALID_NAME
    assert not d.files


def test_never_overwrites_existing_and_removes_own_partial():
    d = Directory()
    d.files["x.mp4"] = b"existing"
    assert deliver_staged_file(d, io.BytesIO(b"x"), "x.mp4", cancelled=lambda: False) == Status.CONFLICT
    assert d.files == {"x.mp4": b"existing"}
    assert len(d.removed) == 1


def test_exclusive_create_failure_never_deletes_unowned_partial():
    d = Directory(create_conflict=True)
    assert deliver_staged_file(d, io.BytesIO(b"x"), "x.mp4", cancelled=lambda: False) == Status.CONFLICT
    assert list(d.files.values()) == [b"not ours"]
    assert not d.removed


@pytest.mark.parametrize("faults,status", [
    ({"offline": True}, Status.IO_ERROR),
    ({"suffix": b"x"}, Status.VERIFY_FAILED),
    ({"offline": True, "cleanup_failure": True}, Status.CLEANUP_FAILED),
])
def test_failure_never_publishes_final_file(faults, status):
    d = Directory(**faults)
    assert deliver_staged_file(d, io.BytesIO(b"data"), "x.mp4", cancelled=lambda: False) == status
    assert "x.mp4" not in d.files
    assert len(d.removed) == 1
    assert bool(d.files) == bool(faults.get("cleanup_failure"))


def test_cancellation_before_publish():
    d = Directory()
    states = iter([False, False, False, False, False, True])
    assert deliver_staged_file(d, io.BytesIO(b"x"), "x.mp4", cancelled=lambda: next(states)) == Status.CANCELLED
    assert not d.files
