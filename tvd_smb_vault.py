"""Windows current-user SMB secrets. The trusted caller supplies the complete
binding (exact UNC, verified certificate fingerprint and port, unambiguously
framed). Never normalize it or accept a binding from an untrusted client.
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import tempfile

_LIMIT = 65536


class _Blob(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("data", ct.c_void_p)]


def _dpapi(data: bytes, entropy: bytes, *, decrypt: bool) -> bytes:
    crypt = ct.WinDLL("crypt32")
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    ptr = ct.POINTER(_Blob)
    operation.argtypes = [ptr, ct.c_void_p, ptr, ct.c_void_p, ct.c_void_p, wt.DWORD, ptr]
    operation.restype = wt.BOOL
    free = ct.windll.kernel32.LocalFree
    free.argtypes = [ct.c_void_p]
    free.restype = ct.c_void_p
    source = _Blob(len(data), ct.cast(ct.c_char_p(data), ct.c_void_p))
    extra = _Blob(len(entropy), ct.cast(ct.c_char_p(entropy), ct.c_void_p))
    result = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN only. Never set LOCAL_MACHINE.
    if not operation(source, None, extra, None, None, 1, result):
        raise OSError("smb_vault_crypto_failed")
    try:
        return ct.string_at(result.data, result.size)
    finally:
        ct.memset(result.data, 0, result.size)
        free(result.data)


def _pin(path: Path, stack: ExitStack, *, directory: bool):
    import _winapi

    # Open the object itself, without traversing junctions. Keep ancestors
    # open without FILE_SHARE_DELETE until the operation has finished.
    handle = _winapi.CreateFile(
        str(path), 0x80 if directory else 0x80000000, 3 if directory else 1,
        0, 3, 0x00200000 | (0x02000000 if directory else 0), 0,
    )
    stack.callback(_winapi.CloseHandle, handle)
    info = (wt.DWORD * 2)()  # FileAttributeTagInfo
    if not ct.windll.kernel32.GetFileInformationByHandleEx(
        wt.HANDLE(handle), 9, ct.byref(info), ct.sizeof(info)
    ):
        raise OSError("smb_vault_path_unavailable")
    if info[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT or bool(
        info[0] & stat.FILE_ATTRIBUTE_DIRECTORY
    ) != directory:
        raise OSError("unsafe_smb_vault_path")
    return handle


def _key(binding: str) -> bytes:
    if not isinstance(binding, str) or not binding.strip():
        raise ValueError("invalid_smb_binding")
    return sha256(b"TVD/SMB/v1\0" + binding.encode("utf-8")).digest()


class WindowsVault:
    def __init__(self, root: Path):
        if os.name != "nt":
            raise OSError("windows_vault_unavailable")
        root = Path(root)
        if (not root.is_absolute() or not re.fullmatch("[a-zA-Z]:", root.drive)
                or len(root.parts) < 2 or any(
                    part.endswith((" ", ".")) or ":" in part or Path(part).is_reserved()
                    for part in root.parts[1:]
                )):
            raise OSError("unsafe_smb_vault_path")
        self._root = root

    @contextmanager
    def _entry(self, key: bytes, *, create=False):
        root = self._root
        if ct.windll.kernel32.GetDriveTypeW(root.anchor) != 3:  # DRIVE_FIXED
            raise OSError("unsafe_smb_vault_drive")
        with ExitStack() as stack:
            current = Path(root.anchor)
            for part in root.parts[1:]:
                current /= part
                try:
                    _pin(current, stack, directory=True)
                except FileNotFoundError:
                    if not create:
                        raise
                    current.mkdir(exist_ok=True)
                    _pin(current, stack, directory=True)
            yield root / (key.hex() + ".bin")

    def store(self, binding: str, account: str, password: str) -> None:
        key = _key(binding)
        if any(not isinstance(s, str) or not s or "\0" in s for s in (account, password)):
            raise ValueError("invalid_smb_credentials")
        data = (account + "\0" + password).encode("utf-8")
        if len(data) > _LIMIT // 2:
            raise ValueError("invalid_smb_credentials")
        with self._entry(key, create=True) as path:
            try:
                with ExitStack() as stack:
                    _pin(path, stack, directory=False)
            except FileNotFoundError:
                pass
            encrypted = _dpapi(data, key, decrypt=False)
            temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
            name = Path(temp.name)
            try:
                with temp:
                    temp.write(encrypted)
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(name, path)
            finally:
                name.unlink(missing_ok=True)

    def load(self, binding: str) -> tuple[str, str]:
        key = _key(binding)
        with self._entry(key) as path, ExitStack() as stack:
            handle = _pin(path, stack, directory=False)
            buf = ct.create_string_buffer(_LIMIT + 1)
            count = wt.DWORD()
            if not ct.windll.kernel32.ReadFile(
                wt.HANDLE(handle), buf, len(buf), ct.byref(count), None
            ) or not 0 < count.value <= _LIMIT:
                raise OSError("smb_vault_read_failed")
            data = _dpapi(buf.raw[:count.value], key, decrypt=True)
        try:
            account, password = data.decode("utf-8").split("\0")
        except ValueError:
            raise OSError("invalid_smb_vault_record") from None
        if not account or not password:
            raise OSError("invalid_smb_vault_record")
        return account, password

    def delete(self, binding: str) -> None:
        key = _key(binding)
        try:
            with self._entry(key) as path:
                with ExitStack() as stack:
                    _pin(path, stack, directory=False)
                path.unlink()
        except FileNotFoundError:
            pass
