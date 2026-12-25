from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from tvd_smb import SmbProbeStatus, parse_smb_target, probe_smb_write


class LocalProbeSession:
    """Scratch-only byte I/O, no network or credentials."""

    def __init__(self, root: Path):
        self.root = root
        self.remove_called = False

    def create_exclusive(self, name):
        return (self.root / name).open("xb")

    def read_prefix(self, name, limit):
        with (self.root / name).open("rb") as file:
            return file.read(limit)

    def remove(self, name):
        self.remove_called = True
        (self.root / name).unlink()


class TestSmbTarget(unittest.TestCase):
    def test_normal_unc_preserves_share_and_unicode_folders(self):
        target = parse_smb_target(r"\\Lab.Example.Test\Media$\电影\TV Shows")
        self.assertEqual(target.host, "lab.example.test")
        self.assertEqual(target.share, "Media$")
        self.assertEqual(target.directories, ("电影", "TV Shows"))
        self.assertEqual(target.unc, r"\\lab.example.test\Media$\电影\TV Shows")

    def test_canonical_ipv4(self):
        target = parse_smb_target(r"\\192.0.2.23\files")
        self.assertEqual(target.directories, ())
        self.assertEqual(target.unc, r"\\192.0.2.23\files")

    def test_rejects_non_smb_and_ambiguous_paths(self):
        malformed = [
            r"C:\local",
            "smb://example.test/share",
            r"\\host@SSL\DavWWWRoot",
            r"\\host:1445\media",
            r"\\?\UNC\host\media",
            r"\\.\pipe\capture",
            r"\\192.000.2.1\media",
            r"\\999.0.0.1\media",
            r"\\host",
            r"\\host\media\\folder",
            r"\\host\media\..\other",
            r"\\host\media\folder.",
            r"\\host\media\folder ",
            r"\\host\media\file:name",
            r"\\host\media\AUX.txt",
            r"\\host\media\COM¹.log",
            r"\\host\media\a/b",
            "\\\\host\\media\\a\u202eb",
            "\\\\host\\media\\a\0b",
            "\\\\host\\media\\" + "🎵" * 128,
        ]
        for value in malformed:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^invalid_smb_"):
                parse_smb_target(value)

    def test_rejects_admin_shares(self):
        for share in ("C$", "aDmIn$", "IPC$", "print$"):
            with self.subTest(share=share), self.assertRaisesRegex(ValueError, "invalid_smb_share"):
                parse_smb_target(r"\\host" + "\\" + share)


class TestWriteProbe(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.session = LocalProbeSession(self.root)

    def test_verifies_local_scratch_bytes_and_leaves_no_probe(self):
        sentinel = self.root / "existing.mp4"
        sentinel.write_bytes(b"unchanged")
        self.assertEqual(probe_smb_write(self.session), SmbProbeStatus.WRITABLE)
        self.assertEqual(list(self.root.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"unchanged")

    def test_corrupt_readback_does_not_report_writable_and_cleans_up(self):
        with patch.object(self.session, "read_prefix", return_value=b"mismatch") as read:
            self.assertEqual(probe_smb_write(self.session), SmbProbeStatus.VERIFY_FAILED)
        self.assertEqual(read.call_args.args[1], 17)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_read_failure_is_redacted_and_cleans_up(self):
        with patch.object(self.session, "read_prefix", side_effect=OSError("private path")):
            self.assertEqual(probe_smb_write(self.session), SmbProbeStatus.IO_ERROR)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_probe_name_is_not_overwritten_or_removed(self):
        probe_id = uuid.UUID("b47c363c-d979-4fed-bc33-60bcdac6c52f")
        existing = self.root / f".tvd-probe-{probe_id.hex}.tmp"
        existing.write_bytes(b"pre-existing")
        with patch("tvd_smb.uuid.uuid4", return_value=probe_id):
            self.assertEqual(probe_smb_write(self.session), SmbProbeStatus.IO_ERROR)
        self.assertFalse(self.session.remove_called)
        self.assertEqual(existing.read_bytes(), b"pre-existing")

    def test_cleanup_error_is_not_reported_as_writable(self):
        with patch.object(self.session, "remove", side_effect=PermissionError("private path")):
            self.assertEqual(probe_smb_write(self.session), SmbProbeStatus.CLEANUP_FAILED)
        self.assertEqual(len(list(self.root.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
