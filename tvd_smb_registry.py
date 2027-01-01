"""Credential-free registry for owner-approved SMB destination definitions.

There is no network transport or authorization bypass in this layer. Only
trusted owner configuration may be loaded; an eventual RPC layer must enforce
ownership before calling it and must not pass task or import payloads here.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import ContextManager, Iterable, Mapping, Protocol

from tvd_smb import SmbProbeSession, SmbProbeStatus, SmbTarget, parse_smb_target, probe_smb_write

_DESTINATION_ID = re.compile(r"smb-[a-f0-9]{32}")
_MAX_DESTINATIONS = 32


@dataclass(frozen=True)
class SmbDestinationOption:
    """Only the stable ID and owner-supplied label enter a task picker."""

    id: str
    label: str


@dataclass(frozen=True)
class _SmbDestination:
    option: SmbDestinationOption
    target: SmbTarget


class SmbConnector(Protocol):
    """An injected, explicit connector for an approved destination.

    The implementation must bind its session to this target, use bounded
    I/O, and manage credential scope and server identity itself.
    """

    def __call__(
        self, destination_id: str, target: SmbTarget, /
    ) -> ContextManager[SmbProbeSession]: ...


class SmbDestinationRegistry:
    """Immutable snapshot of approved targets, without credentials or network I/O."""

    def __init__(self, owner_records: Iterable[Mapping[str, object]]):
        entries: dict[str, _SmbDestination] = {}
        normalized_targets: set[str] = set()
        for record in owner_records:
            if (
                len(entries) >= _MAX_DESTINATIONS
                or not isinstance(record, Mapping)
                or record.keys() != {"id", "label", "unc"}
            ):
                raise ValueError("invalid_smb_config")
            destination_id, label, unc = record["id"], record["label"], record["unc"]
            if not isinstance(destination_id, str) or not _DESTINATION_ID.fullmatch(destination_id):
                raise ValueError("invalid_smb_destination_id")
            if (
                not isinstance(label, str)
                or not 1 <= len(label) <= 80
                or label.strip() != label
                or any(unicodedata.category(c).startswith("C") for c in label)
            ):
                raise ValueError("invalid_smb_destination_label")
            if not isinstance(unc, str):
                raise ValueError("invalid_smb_target")
            target = parse_smb_target(unc)
            target_key = target.unc.casefold()
            if destination_id in entries or target_key in normalized_targets:
                raise ValueError("duplicate_smb_destination")
            entries[destination_id] = _SmbDestination(
                SmbDestinationOption(destination_id, label), target
            )
            normalized_targets.add(target_key)
        self._entries = MappingProxyType(entries)

    def options(self) -> tuple[SmbDestinationOption, ...]:
        return tuple(entry.option for entry in self._entries.values())

    def probe(self, destination_id: str, connect: SmbConnector) -> SmbProbeStatus:
        """Probe an approved ID, never a path supplied by a task or request."""
        if not isinstance(destination_id, str) or not _DESTINATION_ID.fullmatch(destination_id):
            raise ValueError("unknown_smb_destination")
        entry = self._entries.get(destination_id)
        if entry is None:
            raise ValueError("unknown_smb_destination")
        result = SmbProbeStatus.IO_ERROR
        try:
            with connect(entry.option.id, entry.target) as session:
                result = probe_smb_write(session)
        except OSError:
            return (
                result if result is SmbProbeStatus.CLEANUP_FAILED else SmbProbeStatus.IO_ERROR
            )
        return result
