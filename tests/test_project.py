from pathlib import Path
import ast
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profile"
OVERLAY = PROFILE / "airootfs"
LIB = OVERLAY / "usr/local/lib/larplinux"
sys.path[:0] = [str(ROOT / "tools"), str(LIB)]

import audit
import catalog


class BuildTests(unittest.TestCase):
    def test_profile_and_creator(self):
        names = {path.relative_to(PROFILE).as_posix() for path in PROFILE.rglob("*")
                 if path.is_file() and "__pycache__" not in path.parts}
        self.assertEqual(names, set((ROOT / "tools/profile.list").read_text().splitlines()))
        packages = [s for s in (PROFILE / "packages.x86_64").read_text().splitlines()
                    if s.strip() and not s.startswith("#")]
        self.assertEqual(len(set(packages)), len(packages))
        self.assertNotIn("linux", packages)
        for pkg in ("linux-cachyos", "cachyos-keyring", "pyside6", "lightdm", "xfce4-session", "nftables"):
            self.assertIn(pkg, packages)
        for file in ("hub.py", "live/os-release"):
            self.assertIn("Иван Бог Сони", (LIB / file).read_text(encoding="utf-8"))

    def test_overlay_syntax(self):
        for path in [*LIB.rglob("*.py"), LIB / "live/install"]:
            ast.parse(path.read_text(encoding="utf-8"))
        for path in [*OVERLAY.rglob("*.xml"), LIB / "live/installer.policy"]:
            ET.parse(path)

    def test_boot_entries_and_offline_source(self):
        entries = list((PROFILE / "efiboot/loader/entries").glob("*.conf"))
        self.assertEqual(len(entries), 2)
        for entry in entries:
            text = entry.read_text()
            for item in ("initramfs-linux-cachyos.img", "vmlinuz-linux-cachyos", "checksum=y",
                         "archisosearchuuid=%ARCHISO_UUID%", "copytoram=n", "larp.live=1"):
                self.assertIn(item, text)
            self.assertNotIn("debug_shell", text)
        self.assertNotIn("archiso", (LIB / "live/target.conf").read_text())
        self.assertIn("sd-encrypt", (LIB / "live/target.conf").read_text())
        self.assertFalse((OVERLAY / "etc/shadow").exists())

    def test_no_relaxed_signature_settings(self):
        for path in (LIB / "live/pacman.conf", ROOT / "tools/build.sh"):
            text = path.read_text(encoding="utf-8")
            self.assertIn("SigLevel = Required DatabaseOptional", text)
            self.assertIn("LocalFileSigLevel = Required", text)
            self.assertNotRegex(text, r"(?:SigLevel.*(?:Never|TrustAll)|http://)")
        self.assertIn("882DCFE48E2051D48E2562ABF3B607488DB35A47", (ROOT / "tools/trust.sh").read_text())

    def test_catalog(self):
        self.assertEqual(len(catalog.TOPICS), 6)
        for topic, (_, _, stories) in catalog.TOPICS.items():
            self.assertTrue((ROOT / "media" / topic).is_dir())
            self.assertGreaterEqual(len(stories), 4)
        args = catalog.launch_args(Path("a b -x.mp4"))
        self.assertEqual(args[-2], "--")
        self.assertTrue(args[-1].endswith("a b -x.mp4"))
        self.assertIn("--access-references=no", args)
        self.assertIn("--load-scripts=no", args)

    def test_media_filter(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            folder = path / "chess"
            folder.mkdir()
            for file in ["01.jpg", "02.MP4", "03.sh", ".hidden.jpg", "url.desktop"]:
                (folder / file).touch()
            with patch.object(catalog, "personal", return_value=path), \
                    patch.object(catalog, "SYSTEM", path / "absent"):
                self.assertEqual([p.name for p in catalog.media("chess")], ["01.jpg", "02.MP4"])
                with self.assertRaises(ValueError):
                    catalog.media("../")


class SecretTests(unittest.TestCase):
    def test_sensitive_paths(self):
        for name in (".env", ".env.local", "a/.ssh/x", "key.pem", "test.pfx", "foo/.aws/config",
                     "token.key", "network.nmconnection", "etc/shadow", "folder/id_ed25519",
                     "secrets.json", "transfer.p12", ".gnupg/config"):
            with self.assertRaises(audit.Problem):
                audit.check_name(Path(name))

    def test_signatures_and_secrets_not_echoed(self):
        specimens = [b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----", b"ghp_" + b"x" * 36,
                     b"AKIA" + b"Q" * 16, b"sk-" + b"n" * 40,
                     b'api_key = "' + b"x" * 20 + b'"',
                     b"https://user:" + b"A" * 22 + b"@example.invalid/",
                     b"Authorization: " + b"Bearer " + b"x" * 32]
        for sample in specimens:
            for data in (sample, sample.decode().encode("utf-16")):
                with self.assertRaises(audit.Problem) as issue:
                    audit.check_data(data, "fixture")
                self.assertNotIn(sample.decode(), str(issue.exception))

    def test_boundary_and_ignored_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes"
            path.write_bytes(b" " * (audit.MIB - 8) + b"ghp_" + b"w" * 32)
            with self.assertRaises(audit.Problem):
                audit.check_file(path, path.name)
            (Path(tmp) / ".env").touch()
            with self.assertRaises(audit.Problem):
                list(audit.regular_files(Path(tmp)))

    @unittest.skipIf(os.name == "nt", "Windows symlinks may require administrator privileges")
    def test_no_symlink_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "link"
            path.symlink_to(Path(tmp), target_is_directory=True)
            with self.assertRaises(audit.Problem):
                list(audit.regular_files(Path(tmp)))

    def test_media_allowlist_and_magic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "media/chess"
            folder.mkdir(parents=True)
            bad = folder / "test.jpg"
            bad.write_bytes(b"script with an incorrect extension")
            with self.assertRaises(audit.Problem):
                list(audit.media_plan(root))
            bad.write_bytes(b"\xff\xd8\xff" + bytes(8))
            items = list(audit.media_plan(root))
            self.assertEqual(items[0][1].as_posix(), "airootfs/usr/local/share/larplinux/media/chess/0001.jpg")
            (folder / "run.desktop").touch()
            with self.assertRaises(audit.Problem):
                list(audit.media_plan(root))
