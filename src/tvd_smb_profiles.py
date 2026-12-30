"""Desktop-only SMB profiles. The web surface sees aliases and outcomes only."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import re
import threading
import uuid

from tvd_smb import parse_smb_target


DIRECT_SMB_MODE = "direct-smb3-445"

_OUTCOMES = frozenset({
    "saved", "verified", "auth_failed", "write_failed", "unavailable",
    "trust_changed", "timeout", "permission", "path", "cleanup", "mismatch",
    "cancelled", "identity", "protocol", "interrupted",
    "create_failed", "flush_failed", "read_failed", "dfs_unsupported",
    "encryption_failed",
})
_INDEX = "tvd-smb-profiles-v1"
_UNCHECKED = object()


class CleanupWarning(OSError):
    """The new index was saved, but obsolete ciphertext could not be deleted."""


@dataclass(frozen=True, repr=False)
class Profile:
    alias: str
    unc: str
    port: int
    pin: str
    state: str = "saved"
    checked: str = ""
    key: str = ""

    @property
    def binding(self):
        raw = f"{self.unc}\0{self.port}\0{self.pin}\0{self.key}"
        return "smb-" + sha256(raw.encode("utf-8")).hexdigest()

    @property
    def is_direct(self):
        return self.pin == DIRECT_SMB_MODE and self.port == 445

    @property
    def target_id(self):
        """Opaque selection ID valid only for one verified direct binding."""
        if not self.is_direct or self.state != "verified" or not self.key:
            return ""
        raw = f"{self.binding}\0{self.pin}"
        return "smb-" + sha256(raw.encode("utf-8")).hexdigest()

    @classmethod
    def direct(cls, address, alias=None):
        target = parse_smb_target(address)
        if len(target.unc) > 1024:
            raise ValueError("address")
        label = (
            alias
            if alias is not None
            else "SMB " + sha256(target.unc.encode("utf-8")).hexdigest()[:8]
        )
        if not isinstance(label, str) or not re.fullmatch(r"[\w .()-]{1,40}", label):
            raise ValueError("alias")
        return cls(label, target.unc, 445, DIRECT_SMB_MODE)

    @classmethod
    def from_input(cls, alias, address, port, fingerprint):
        if not all(isinstance(field, str) for field in (alias, address, fingerprint)):
            raise ValueError("address")
        alias = alias.strip()
        if not re.fullmatch(r"[\w .()-]{1,40}", alias):
            raise ValueError("alias")
        try:
            if any(c in address for c in ("\t", "\n", "\r")):
                raise ValueError("address")
            target = parse_smb_target(address.strip())
        except ValueError:
            raise ValueError("address") from None
        if not target.directories or len(target.unc) > 1024:
            raise ValueError("directory")
        if not re.fullmatch(r"[0-9]{1,5}", str(port)) or not 1 <= int(port) <= 65535:
            raise ValueError("port")
        pin = fingerprint.replace(":", "").replace(" ", "").lower()
        if not re.fullmatch(r"[a-f0-9]{64}", pin):
            raise ValueError("fingerprint")
        return cls(alias, target.unc, int(port), pin)


class ProfileStore:
    """The encrypted index contains no credentials. Replace it only after a vault write."""
    def __init__(self, vault):
        self.vault = vault
        self.lock = threading.RLock()

    def profiles(self):
        with self.lock:
            try:
                record = self.vault.load(_INDEX)
            except FileNotFoundError:
                return {}
            if record is None:
                return {}
            version, contents = record
            if version != "v1":
                raise ValueError("invalid_index")
            rows = {}
            for line in contents.split("\n"):
                if not line:
                    continue
                alias, unc, port, pin, state, checked, key = line.split("\t")
                if pin == DIRECT_SMB_MODE:
                    profile = Profile.direct(unc, alias)
                    if port != "445":
                        raise ValueError("invalid_index")
                else:
                    profile = Profile.from_input(alias, unc, port, pin)
                if (state not in _OUTCOMES or not re.fullmatch(r"(?:[a-f0-9]{32})?", key)
                        or not re.fullmatch(r"[0-9T:+.-]{0,40}", checked)
                        or (state == "verified" and not key) or alias in rows):
                    raise ValueError("invalid_index")
                rows[alias] = replace(profile, state=state, checked=checked, key=key)
            return rows

    def _write(self, rows):
        lines = ["\t".join((p.alias, p.unc, str(p.port), p.pin, p.state, p.checked, p.key))
                 for p in rows.values()]
        self.vault.store(_INDEX, "v1", "\n".join(lines) or "\n")

    def summary(self):
        try:
            rows = []
            for profile in self.profiles().values():
                row = {
                    "name": profile.alias,
                    "status": profile.state,
                    "checked": profile.checked,
                }
                target_id = profile.target_id
                if target_id:
                    row["id"] = target_id
                rows.append(row)
            return rows
        except Exception:
            return [{"name": "SMB", "status": "storage_error", "checked": ""}]

    def save(self, profile, state="saved", credentials=None, *, expected=_UNCHECKED):
        if state not in _OUTCOMES or (state == "verified") != (credentials is not None):
            raise ValueError("invalid_result")
        with self.lock:
            rows = self.profiles()
            current = rows.get(profile.alias)
            if expected is not _UNCHECKED and current != expected:
                raise ValueError("changed")
            if current and (current.unc, current.port, current.pin) != (
                    profile.unc, profile.port, profile.pin):
                raise ValueError("alias_used")
            key = current.key if current else ""
            if credentials is not None:
                key = uuid.uuid4().hex
            checked = datetime.now(timezone.utc).isoformat(timespec="seconds") if state != "saved" else ""
            updated = replace(profile, state=state, checked=checked, key=key)
            if credentials is not None:
                self.vault.store(updated.binding, *credentials)
            rows[profile.alias] = updated
            try:
                self._write(rows)
            except Exception:
                if credentials is not None:
                    try:
                        self.vault.delete(updated.binding)
                    except Exception:
                        pass
                raise
            if current and current.key and current.key != key:
                try:
                    self.vault.delete(current.binding)
                except Exception as exc:
                    raise CleanupWarning("cleanup") from exc
            return updated

    def rename_direct(self, profile, alias):
        if not profile.is_direct:
            raise ValueError("invalid_profile")
        renamed = Profile.direct(profile.unc, alias)
        with self.lock:
            rows = self.profiles()
            if rows.get(profile.alias) != profile:
                raise ValueError("changed")
            if renamed.alias == profile.alias:
                return profile
            if renamed.alias in rows:
                raise ValueError("alias_used")
            updated = replace(profile, alias=renamed.alias)
            del rows[profile.alias]
            rows[updated.alias] = updated
            self._write(rows)
            return updated

    def forget(self, profile):
        with self.lock:
            rows = self.profiles()
            old = rows.get(profile.alias)
            if old != profile:
                raise ValueError("changed")
            del rows[profile.alias]
            self._write(rows)
            if old.key:
                try:
                    self.vault.delete(old.binding)
                except Exception:
                    rows[old.alias] = old
                    self._write(rows)
                    raise
