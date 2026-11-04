import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import Store, MainWindow
from engine import Media


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
        if font.exists(): QFontDatabase.addApplicationFont(str(font))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.store = Store(self.folder / "data")
        self.window = MainWindow(self.store)

    def tearDown(self):
        self.window.close()
        self.application.processEvents()
        self.temp.cleanup()

    def test_unknown_share_not_bound_to_existing_cached_video_until_selected(self):
        unknown = "#小程序://我的足球队/NEW_LINK_123"
        self.window.current_key = unknown
        self.window.confirmed = False
        media = Media("https://cdn.example/a.mp4", 128, duration=60, width=1920, height=1080,
                      title="A队 VS B队", filename="match.mp4")
        video = self.folder / "match.mp4"
        video.write_bytes(b"x"*128)
        record = {**vars(media), "path": str(video), "mtime_ns": video.stat().st_mtime_ns,
                  "finished": time.time(), "sha256": "test"}
        preview = {"rgb": bytes(12), "width": 2, "height": 2, "stride": 6}
        self.window.on_resolved((media, preview, record))
        self.assertIsNone(self.store.known(unknown))
        self.assertIsNone(self.window.local_path)
        self.assertIn("确认", self.window.primary.text())
        self.window.primary_action()
        self.assertEqual(self.store.known(unknown)["url"], media.url)
        self.assertEqual(self.window.local_path, video)
        self.assertEqual(self.window.primary.text(), "打开视频")

    def test_changed_input_discards_prior_selection(self):
        self.window.media = Media("https://cdn.example/a.mp4", 1)
        self.window.local_path = self.folder / "old.mp4"
        self.window.pending_record = {"fake": True}
        self.window.link.setText("#小程序://我的足球队/new123")
        self.assertIsNone(self.window.media)
        self.assertIsNone(self.window.local_path)
        self.assertIsNone(self.window.pending_record)
        self.assertEqual(self.window.primary.text(), "识别并下载")

    def test_completed_file_modification_invalidates_record(self):
        media = Media("https://cdn.example/a.mp4", 128)
        path = self.folder / "file.mp4"
        path.write_bytes(b"x"*128)
        record = {"path": str(path), "size": 128, "mtime_ns": path.stat().st_mtime_ns}
        self.store.remember("", media, record)
        self.assertIsNotNone(self.store.completed(media.url))
        path.write_bytes(b"other file")
        self.assertIsNone(self.store.completed(media.url))

    def test_invalid_input_has_visible_error_without_network(self):
        self.window.link.setText("not a video")
        with patch("app.probe_media") as probe:
            self.window.primary_action()
            probe.assert_not_called()
        self.assertIn("请粘贴", self.window.status_label.text())

    def test_moved_local_video_discards_stale_download_target(self):
        self.window.media = Media('https://cdn.example/a.mp4', 128)
        self.window.local_path = self.folder / 'moved.mp4'
        self.window.primary_action()
        self.assertIsNone(self.window.media)
        self.assertIsNone(self.window.local_path)
        self.assertEqual(self.window.primary.text(), '重新识别')

    def test_changed_input_cancels_queued_automatic_download(self):
        self.window.confirmed = self.window.auto_start = True
        media = Media('https://cdn.example/a.mp4', 128)
        preview = {'rgb': bytes(12), 'width': 2, 'height': 2, 'stride': 6}
        with patch.object(self.window, 'start_download') as download:
            self.window.on_resolved((media, preview, None))
            self.window.link.setText('#小程序://我的足球队/new123')
            self.application.processEvents()
            download.assert_not_called()

    def test_waiting_for_cache_can_be_stopped(self):
        self.window.on_scanned(([], []))
        self.assertTrue(self.window.watch_timer.isActive())
        self.window.pause_job()
        self.assertFalse(self.window.watch_timer.isActive())
        self.assertIn('已停止等待', self.window.status_label.text())

    def test_theme_persists_without_resetting_input(self):
        self.window.link.setText('#小程序://我的足球队/new123')
        self.window.theme_selector.setCurrentText('曜石黑金')
        self.assertEqual(Store(self.store.folder).data['theme'], '曜石黑金')
        self.assertEqual(self.window.link.text(), '#小程序://我的足球队/new123')


if __name__ == "__main__": unittest.main(verbosity=2)
