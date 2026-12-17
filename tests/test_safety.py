"""These tests never open a block device or run the real privileged helper."""
from contextlib import ExitStack
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import secrets
import sys
import types
import unittest
from unittest.mock import patch, mock_open

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "profile/airootfs/usr/local/lib/larplinux"
sys.path[:0] = [str(APP), str(APP / "live")]
import storage

# Use a minimal substitute for POSIX-only imports on the Windows development host.
if sys.platform == "win32":
    with patch.dict(sys.modules, {"fcntl": types.ModuleType("fcntl"), "pwd": types.ModuleType("pwd")}):
        import engine
else:
    import engine


def row(**overrides):
    record = {"name": "vda", "type": "disk", "path": "/dev/vda", "size": storage.MIN_SIZE,
              "maj:min": "254:0", "ro": False, "rm": False, "tran": "virtio", "model": None,
              "mountpoints": [], "fstype": None, "pttype": None}
    record.update(overrides)
    return record


def request(disk):
    return dict(disk=disk.name, identity=disk.identity, confirmation=disk.confirmation,
                username="ivan", hostname="larplinux", password=secrets.token_urlsafe(24),
                encrypted=True, passphrase=secrets.token_urlsafe(24), acknowledged=True)


class Safeguards(unittest.TestCase):
    def setUp(self):
        self.disk = storage.classify(row(), 17, False)
        self.obj = request(self.disk)

    def test_blank_virtio_is_available(self):
        self.assertFalse(self.disk.reason)
        self.assertEqual(self.disk.path, "/dev/vda")
        self.assertEqual(storage.select([self.disk], self.obj), self.disk)
        storage.validate(self.obj)

    def test_busy_or_unrecognised(self):
        for attrs in [{"ro": True}, {"rm": 1}, {"tran": "usb"}, {"tran": "iscsi"},
                      {"mountpoints": ["/run/archiso/bootmnt"]}, {"mountpoints": ["[SWAP]"]},
                      {"children": [{"type": "part"}]}, {"fstype": "crypto_LUKS"},
                      {"pttype": "gpt"}, {"path": "/dev/vdb"}, {"size": storage.MIN_SIZE - 1},
                      {"maj:min": "?"}]:
            with self.subTest(**attrs):
                self.assertTrue(storage.classify(row(**attrs), 17, False).reason)
        self.assertTrue(storage.classify(row(), 0, False).reason)
        self.assertTrue(storage.classify(row(), 17, True).reason)
        for key in ["fstype", "mountpoints", "pttype", "ro", "rm", "tran"]:
            value = row()
            del value[key]
            self.assertTrue(storage.classify(value, 17, False).reason)

    def test_no_loop_partition_or_arbitrary_path(self):
        for name in ["loop1", "sr0", "vda1", "nvme1n1p2", "dm-0", "md10", "vda\n", "../../sda",
                     "sda;whoami", "/dev/sda", "vda\\", "sda --help"]:
            self.assertIsNone(storage.classify(row(name=name), 17, False))
            with self.assertRaises(storage.Refused):
                storage.validate({**self.obj, "disk": name})
        self.assertIsNone(storage.classify(row(type="part"), 17, False))

    def test_partition_names(self):
        for name, expected in (("nvme0n1", "nvme0n1p2"), ("vda", "vda2"),
                               ("mmcblk1", "mmcblk1p2"), ("sdaa", "sdaa2")):
            self.assertEqual(replace(self.disk, name=name).part(2), "/dev/" + expected)

    def test_only_a_short_serial_suffix_is_displayed(self):
        disk = storage.classify(row(serial="Private-123456", model="Foo\nBar"), 4, False)
        self.assertIn("Foo Bar", disk.description)
        self.assertIn("…123456", disk.description)
        self.assertNotIn("Private", disk.description)
        self.assertNotIn("123456", disk.identity)

    def test_probe_refuses_short_reads_or_data_between_signatures(self):
        size = storage.MIN_SIZE
        mib = 1024**2
        zero = bytes(mib)
        with patch.object(engine.os, "pread", create=True, return_value=zero) as read:
            engine.check_samples(1, size)
            offsets = {call.args[2] for call in read.call_args_list}
            self.assertTrue({0, mib, 1025 * mib, size // 2, size - mib} <= offsets)
        for data in (b"", zero[:-1] + b"Y"):
            with patch.object(engine.os, "pread", create=True,
                              side_effect=lambda fd, n, off: data if off == size // 2 else zero):
                with self.assertRaises(storage.Refused):
                    engine.check_samples(1, size)

    def test_hot_swap_and_exact_confirmation(self):
        for changes in (dict(sequence=18), dict(devno="254:1"), dict(size=storage.MIN_SIZE * 2),
                        dict(reason="busy"), dict(name="vdb")):
            with self.assertRaises(storage.Refused):
                storage.select([replace(self.disk, **changes)], self.obj)
        for change in (dict(acknowledged=False), dict(acknowledged=1), dict(confirmation=""),
                       dict(confirmation="ERASE vdb"), dict(confirmation=" ERASЕ vda")):
            with self.assertRaises(storage.Refused):
                storage.select([self.disk], {**self.obj, **change})

    def test_refuse_credentials_or_unknown_schema(self):
        for change in (dict(username="root"), dict(username="larp"), dict(username="-x"),
                       dict(username="new\nroot"), dict(hostname="bad name"), dict(hostname="-x"),
                       dict(password="short"), dict(password="a" * 24), dict(password="xx:x" * 4),
                       dict(password="a\n" * 10), dict(passphrase="русский пароль"),
                       dict(encrypted="yes"), dict(encrypted=False),
                       dict(passphrase=self.obj["password"]), dict(extra=True), dict(password=[])):
            with self.subTest(field=next(iter(change))):
                with self.assertRaises(storage.Refused):
                    storage.validate({**self.obj, **change})
        storage.validate({**self.obj, "encrypted": False, "passphrase": ""})

    def test_refuse_wrong_session_before_partitioning(self):
        with patch.object(engine, "live_session", return_value=False), patch.object(engine, "run") as call, \
                patch.object(engine, "report"):
            with self.assertRaises(storage.Refused):
                engine.install(self.obj, None)
            call.assert_not_called()

    def test_wipefs_protects_filesystems_and_fails_closed(self):
        for signatures in ({"signatures": [{"type": "ntfs"}]}, {}, {"signatures": None}):
            with patch.object(engine, "verify_node"), patch.object(engine, "run",
                    side_effect=["0", json.dumps(signatures)]) as commands:
                with self.assertRaises(storage.Refused):
                    engine.blank_only(self.disk)
                self.assertEqual(commands.call_count, 2)

    def test_never_selects_boot_medium(self):
        with patch.object(engine, "verify_node"), patch.object(engine, "run", side_effect=[
                "0", '{"signatures":[]}', "/dev/vda1", "vda1\nvda"]), patch.object(os, "open") as opened:
            with self.assertRaises(storage.Refused):
                engine.blank_only(self.disk)
            opened.assert_not_called()

    def test_partition_is_revalidated_after_inspection(self):
        # Even if the path and advertised capacity are reused, diskseq must change.
        with patch.object(engine, "check_source"), patch.object(engine, "run"), \
                patch.object(engine, "report"), patch.object(engine, "blank_only"), \
                patch.object(engine.os, "unshare", create=True), \
                patch.object(engine.os, "CLONE_NEWNS", 0, create=True), \
                patch.object(engine, "disks", side_effect=[[self.disk], [replace(self.disk, sequence=99)]]), \
                patch.object(engine, "partition") as partition, patch.object(Path, "read_text", return_value=""):
            with self.assertRaises(storage.Refused):
                engine.install(self.obj, "1000")
            partition.assert_not_called()

    def test_password_is_only_in_stdin(self):
        pw = self.obj["password"]
        with patch.object(engine, "write"), patch.object(Path, "read_text", return_value=""), \
                patch.object(engine, "run") as calls, patch.object(engine, "report"):
            engine.configure(Path("/not-a-root"), self.obj, "id", "boot")
        self.assertFalse(any(pw in str(call.args) for call in calls.call_args_list))
        changes = [c for c in calls.call_args_list if "chpasswd" in c.args]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].kwargs["data"], f"ivan:{pw}\n".encode())
        self.assertNotIn("password", self.obj)

    def test_encrypted_and_plain_plans(self):
        for encrypted in (True, False):
            obj = request(self.disk)
            obj["encrypted"] = encrypted
            phrase = obj["passphrase"]
            if not encrypted:
                obj["passphrase"] = ""
            with patch.object(engine, "verify_node"), patch.object(engine, "report"), \
                    patch.object(engine, "identifier", return_value="root-id"), \
                    patch.object(engine, "run") as commands, ExitStack() as cleanup:
                *_, opts = engine.create_volumes(self.disk, obj, cleanup)
            calls = [c for c in commands.call_args_list if c.args[0] == "cryptsetup"]
            self.assertFalse(any(phrase in str(c.args) for c in calls))
            if encrypted:
                self.assertEqual([c.args[1] for c in calls], ["luksFormat", "open", "close"])
                self.assertEqual(calls[0].kwargs["data"], phrase.encode())
                self.assertEqual(calls[1].kwargs["data"], phrase.encode())
                self.assertIn("rd.luks.name=root-id=larproot", opts)
            else:
                self.assertFalse(calls)
                self.assertEqual(opts, "root=UUID=root-id")

    def test_rsync_only_uses_the_unmodified_tree(self):
        with patch.object(engine, "run_copy") as called:
            engine.copy_root(Path("/virtual-test"))
        args = called.call_args.args
        self.assertEqual(args[-2], "/run/archiso/airootfs/")
        self.assertIn("--exclude=/etc/pacman.d/gnupg", args)
        self.assertIn("--exclude=/usr/local/lib/larplinux/live", args)
        self.assertIn("--exclude=/etc/mkinitcpio.conf.d/90-larp-live.conf", args)

    def test_copy_reports_monotonic_counters_without_raw_output(self):
        lines = ["file.tmp", "  15 0% 1MB/s", "  25 0% 1MB/s", "  1,073,741,824  50% 1MB/s",
                 "  42  27% stall", "  100 130% bad", "  2,147,483,648 100% file.tmp"]
        with patch.object(engine, "report") as reports:
            engine.copy_progress(lines)
        self.assertEqual([c.args[0] for c in reports.call_args_list], [30, 42, 54])
        self.assertIn("1,00 ГиБ", reports.call_args_list[1].args[1])
        self.assertNotIn("file.tmp", str(reports.call_args_list))

    def test_duplicate_and_oversized_input(self):
        with self.assertRaises(storage.Refused):
            engine.unique_fields([("disk", "vda"), ("disk", "vdb")])
        for obj in (b"x" * 8193, b"[]", b"no json", b'{"a":1,"a":2}'):
            class Input:
                buffer = io.BytesIO(obj)
            out = io.StringIO()
            with patch.object(sys, "stdin", Input), patch.object(sys, "stdout", out), \
                    patch.object(engine.signal, "alarm", create=True), \
                    patch("builtins.open", mock_open()), patch.object(engine, "install") as install:
                self.assertNotEqual(engine.main(None), 0)
                install.assert_not_called()
            self.assertNotIn(obj.decode(), out.getvalue())
