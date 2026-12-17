from pathlib import Path
import ast
import os
import shutil
import sys
import tarfile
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
import deep_scan
import export_source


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

    def test_source_bundle_is_explicit_and_portable(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print"):
            root = Path(tmp).resolve() / "project"
            for path, name in export_source.inputs(ROOT):
                if name.startswith("media/") and not name.endswith((".gitkeep", "README.md")):
                    continue
                dest = root / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
            (root / "personal.txt").write_text("local notes")
            (root / "media/chess/my surname.jpg").write_bytes(b"\xff\xd8\xff" + bytes(8))
            archive = root.parent / "source.tar.gz"
            export_source.export(root, archive)
            with tarfile.open(archive, "r:gz") as bundle:
                names = bundle.getnames()
                self.assertEqual(len(names), len(set(names)))
                self.assertTrue(all(f.isfile() and f.name.startswith("LarpLinux/")
                                    and ".." not in f.name.split("/") and f.mode == 0o644
                                    for f in bundle))
                self.assertFalse(any("my surname" in n or "personal.txt" in n or "/.git/" in n
                                     or "/out/" in n for n in names))
                self.assertIn("LarpLinux/media/chess/0001.jpg", names)
                self.assertIn("LarpLinux/tools/build.sh", names)
                self.assertIn("LarpLinux/tests/test_project.py", names)
                self.assertIn("LarpLinux/docs/SECURITY.md", names)
                self.assertEqual(bundle.extractfile("LarpLinux/README.md").read(), (root / "README.md").read_bytes())
            with self.assertRaises(FileExistsError):
                export_source.export(root, archive)
            with self.assertRaises(audit.Problem):
                export_source.export(root, root / "inside.tar.gz")
            (root / ".env").touch()
            with self.assertRaises(audit.Problem):
                export_source.export(root, root.parent / "bad.tar.gz")
            self.assertFalse((root.parent / "bad.tar.gz").exists())


class SecretTests(unittest.TestCase):
    def test_deep_scan_checks_content_even_on_exception_paths(self):
        import io
        prefix = b"-----BEGIN " + b"PRIVATE KEY-----" + b"\n"
        fixture = prefix + b"Q" * 60
        self.assertFalse(deep_scan.has_payload(io.BytesIO(prefix + b"\0")))
        self.assertTrue(deep_scan.has_payload(io.BytesIO(bytes(1024**2 - 7) + fixture)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "usr/bin/gnutls-cli"
            path.parent.mkdir(parents=True)
            path.write_bytes(fixture)
            with self.assertRaisesRegex(ValueError, "possible private key material"):
                deep_scan.scan(root)
            path.write_bytes(b"ordinary binary")
            with patch("builtins.print"):
                deep_scan.scan(root)
            (root / "unexpected.key").touch()
            with self.assertRaisesRegex(ValueError, "suspicious path"):
                deep_scan.scan(root)

    def test_require_real_image_and_matching_digest(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / "larplinux-2026.01.01-x86_64.iso"
            meta = iso.with_suffix(".iso.sha256")
            pkg = iso.with_suffix(".iso.packages.txt")
            iso.write_bytes(b"not an iso")
            meta.touch()
            pkg.write_text("linux-cachyos test\n")
            with self.assertRaises(audit.Problem):
                audit.check_image(iso)
            body = bytearray(17 * 2048)
            offset = 16 * 2048
            for index, value in [(0, b"\x01CD001\x01"), (40, b"LARP_"), (80, (17).to_bytes(4, "little")),
                                 (574, b"LARPLINUX LIVE AND INSTALLER".ljust(128))]:
                body[offset+index:offset+index+len(value)] = value
            iso.write_bytes(body)
            with self.assertRaisesRegex(audit.Problem, "SHA-256 mismatch"):
                audit.check_image(iso)
            meta.write_text(f"{hashlib.sha256(body).hexdigest()}  {iso.name}\n")
            with patch("builtins.print"):
                audit.check_image(iso)
            with iso.open("ab") as stream:
                stream.write(b"unexpected extra data")
            with self.assertRaisesRegex(audit.Problem, "length mismatch"):
                audit.check_image(iso)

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
