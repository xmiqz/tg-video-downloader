from hashlib import sha256
import os
from pathlib import Path

import pytest

import tvd_smb_vault as vault

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
_UNC = r"\\fixture.invalid\Share\Folder"


def _binding(unc=_UNC, port=445, pin="ab" * 32):
    raw = f"{unc}\0{port}\0{pin}\0fixture"
    return "smb-" + sha256(raw.encode("utf-8")).hexdigest()


_BINDING = _binding()
_PAIR = ("synthetic-user-测试", " synthetic-only-🔒 ")


def test_roundtrip(tmp_path, caplog, capsys):
    root = tmp_path / "nested" / "vault"
    v = vault.WindowsVault(root)
    v.store(_BINDING, *_PAIR)
    entry, = root.iterdir()
    assert entry.suffix == ".bin"
    for value in (*_PAIR, _UNC):
        assert value not in entry.name
        for encoding in ("utf-8", "utf-16-le"):
            assert value.encode(encoding) not in entry.read_bytes()
    assert vault.WindowsVault(root).load(_BINDING) == _PAIR
    v.store(_BINDING, *_PAIR[::-1])
    assert v.load(_BINDING) == _PAIR[::-1]
    v.delete(_BINDING)
    v.delete(_BINDING)
    assert not list(root.iterdir())
    with pytest.raises(FileNotFoundError):
        v.load(_BINDING)
    assert not caplog.records
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("other", [
    _binding(unc=_UNC.replace("Folder", "folder")),
    _binding(pin="ac" * 32),
    _binding(port=446),
], ids=["unc-case", "fingerprint", "port"])
def test_relocated_ciphertext(tmp_path, other):
    v = vault.WindowsVault(tmp_path)
    v.store(_BINDING, *_PAIR)
    first, = tmp_path.iterdir()
    with pytest.raises(FileNotFoundError):
        v.load(other)
    v.store(other, *_PAIR[::-1])
    second, = set(tmp_path.iterdir()) - {first}
    second.write_bytes(first.read_bytes())
    with pytest.raises(OSError):
        v.load(other)
    assert v.load(_BINDING) == _PAIR


@pytest.mark.parametrize("operation", ["fsync", "replace"])
def test_atomic_failure(tmp_path, monkeypatch, operation):
    v = vault.WindowsVault(tmp_path)
    v.store(_BINDING, *_PAIR)
    entry, = tmp_path.iterdir()

    def fail(*args):
        raise OSError("fixture")

    with monkeypatch.context() as patch:
        patch.setattr(os, operation, fail)
        with pytest.raises(OSError, match="fixture"):
            v.store(_BINDING, *_PAIR[::-1])
    assert list(tmp_path.iterdir()) == [entry]
    assert v.load(_BINDING) == _PAIR


def test_unsafe_paths(tmp_path, monkeypatch):
    for path in (Path(_UNC), Path("relative"), tmp_path / ".." / "vault"):
        with pytest.raises(OSError):
            vault.WindowsVault(path)
    with monkeypatch.context() as patch:
        patch.setattr(vault.ct.windll.kernel32, "GetDriveTypeW", lambda drive: 4)
        with pytest.raises(OSError):
            vault.WindowsVault(tmp_path).store(_BINDING, *_PAIR)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("leaf", [True, False])
def test_reparse_after_setup(tmp_path, leaf):
    import _winapi

    root = tmp_path / "holder" / "vault"
    v = vault.WindowsVault(root)
    v.store(_BINDING, *_PAIR)
    target = tmp_path / "isolated"
    if leaf:
        link, = root.iterdir()
        link.unlink()
        target.mkdir()
    else:
        link = root.parent
        link.rename(target)
    _winapi.CreateJunction(str(target), str(link))
    try:
        for operation in (v.load, v.delete, lambda b: v.store(b, *_PAIR)):
            with pytest.raises(OSError):
                operation(_BINDING)
        assert link.is_junction()
        if leaf:
            assert not list(target.iterdir())
        else:
            assert vault.WindowsVault(target / "vault").load(_BINDING) == _PAIR
    finally:
        link.rmdir()


@pytest.fixture
def tmp_path():
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix="tvd-vault-") as directory:
        yield Path(directory)
