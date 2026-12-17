"""Headless UI checks. Never start the privileged installer or a real media player."""
import importlib.util
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "profile/airootfs/usr/local/lib/larplinux"
sys.path.insert(0, str(APP))
import catalog
import checkup


class DiagnosticsTests(unittest.TestCase):
    def test_signature_defaults_and_override(self):
        required = "PackageRequired\nPackageTrustedOnly\nDatabaseOptional"
        for policy, expected in (("", True), (required, True), (None, False),
                                 ("PackageNever", False), ("PackageRequired PackageTrustAll", False)):
            with patch.object(checkup, "query", side_effect=[required, "core\nextra", required, policy]):
                self.assertEqual(checkup.signature_policy(), expected)

    def test_only_describes_crypto_if_found_in_parent_chain(self):
        with patch.object(checkup, "query", side_effect=["/dev/mapper/larproot", "crypt\npart\ndisk"]):
            self.assertEqual(checkup.root_volume(), "dm-crypt")
        with patch.object(checkup, "query", side_effect=["/dev/vda2", "part\ndisk"]):
            self.assertIn("не обнаружено", checkup.root_volume())
        with patch.object(checkup, "query", return_value=None):
            self.assertIn("Не удалось", checkup.root_volume())

    def test_feed_uses_local_paths_and_rejects_disguised_playlists(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            valid = directory / "- option.MP4"
            invalid = directory / "other.webm"
            valid.write_bytes(b"\x00\x00\x00\x18ftypisom")
            invalid.write_bytes(b"#EXTM3U\n")
            with patch.object(catalog, "media", side_effect=lambda topic: [invalid, valid] if topic == "chess" else []):
                command = catalog.feed_args()
            self.assertIn("--access-references=no", command)
            self.assertIn("--load-scripts=no", command)
            self.assertEqual(command[-2:], ["--", str(valid)])
            self.assertNotIn(str(invalid), command)
            with patch.object(catalog, "media", return_value=[invalid]):
                self.assertEqual(catalog.feed_args(), [])


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Optional PySide6 unavailable on build host")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        global hub, storage
        import hub
        import storage
        cls.app = hub.QApplication.instance() or hub.QApplication(["larp-test"])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(hub.STYLE)

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        for obj, key, value in ((catalog, "personal", lambda: Path(self.home.name)),
                                (catalog, "SYSTEM", Path(self.home.name) / "system"),
                                (hub.desktop, "SETTINGS", Path(self.home.name) / "settings")):
            patcher = patch.object(obj, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = hub.Hub(True)
        self.window.resize(776, 520)
        self.window.show()
        self.addCleanup(self.window.close)
        self.app.processEvents()

    def test_desktop_and_library(self):
        self.window.home.collection()
        self.assertEqual(self.window.pages.currentIndex(), 1)
        library = self.window.library
        for key in catalog.TOPICS:
            library.buttons[key].click()
            self.assertEqual(library.active, key)
            library.shift(-1)
            self.assertEqual(library.story.text(), catalog.TOPICS[key][2][-1])
            library.shift(1)
            self.assertEqual(library.index, 0)
        self.assertIsNone(hub.Hub(False).wizard)

    def test_feed_uses_every_caption_and_can_pause(self):
        dialog = hub.CaptionFeed(self.window)
        self.addCleanup(dialog.close)
        items = set()
        for _ in range(24):
            items.add(dialog.story.text())
            dialog.step()
        self.assertEqual(len(items), 24)
        self.assertEqual(dialog.index, 0)
        dialog.play_pause()
        dialog.step(-1)
        self.assertEqual(dialog.index, 23)
        self.assertFalse(dialog.timer.isActive())

    def test_disabled_until_two_independent_confirmations(self):
        import wizard
        disk = storage.Disk("vda", "Test", 28 * storage.GIB, "254:0", 8)
        used = storage.Disk("vdb", "Other", 32 * storage.GIB, "254:1", 9, "Used")
        with patch.object(wizard.Path, "is_dir", return_value=True), \
                patch.object(wizard, "disks", return_value=[disk, used]):
            self.window.go(2)
            w = self.window.wizard
            self.assertEqual(len(w.group.buttons()), 1)
            self.assertFalse(w.next.isEnabled())
            w.group.buttons()[0].click()
            w.next.click()
            self.assertTrue(w.encrypt.isChecked())
            w.username.setText("ivan")
            for first, second in [(w.password, w.repeat), (w.phrase, w.again)]:
                first.setText(secrets.token_hex(14))
                second.setText(first.text())
            w.review()
            self.assertEqual(w.currentIndex(), 2)
            w.confirm.setText(disk.confirmation)
            self.assertFalse(w.commit.isEnabled())
            w.consent.setChecked(True)
            self.assertTrue(w.commit.isEnabled())
            w.confirm.setText("ERASE vdb")
            self.assertFalse(w.commit.isEnabled())
            w.reset_user()
            for field in (w.password, w.repeat, w.phrase, w.again, w.confirm):
                self.assertEqual(field.text(), "")
            self.assertFalse(w.consent.isChecked())

    def test_plain_mode_drops_cached_phrases(self):
        w = self.window.wizard
        w.phrase.setText(secrets.token_hex(14))
        w.again.setText(w.phrase.text())
        w.encrypt.setChecked(False)
        self.assertFalse(w.phrase.text() or w.again.text())

    def test_install_result_requires_complete_event_and_clean_exit(self):
        w = self.window.wizard
        w.process = hub.QProcess(w)
        w.finished(0)
        self.assertFalse(w.complete)
        w.complete = True
        w.finished(1)
        self.assertFalse(w.complete)
        w.complete = True
        w.finished(0)
        self.assertTrue(w.complete)
        self.assertIn("Выключить", w.finished_action.text())
