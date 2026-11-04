import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import re
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import (Media, UserError, Paused, FileLock, parse_input, safe_name,
                    probe_media, remote_info, download, identity, atomic_json)
from cache_reader import scan_cache


class ServerHandler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_GET(self):
        fixture = self.server.fixture
        header = self.headers.get("Range", "")
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", header)
        if not match:
            self.send_error(400)
            return
        start, end = map(int, match.groups())
        end = min(end, len(fixture) - 1)
        with self.server.lock:
            self.server.ranges.append((start, end))
            fail = self.server.failures > 0 and end > start
            if fail: self.server.failures -= 1
        if fail:
            self.send_error(502)
            return
        if self.server.forbidden:
            self.send_error(403)
            return
        if self.headers.get("If-Match") and self.headers["If-Match"] != self.server.etag:
            self.send_error(412)
            return
        self.send_response(200 if self.server.no_range else 206)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Content-Range", f"bytes {start}-{end}/{len(fixture)}")
        if self.server.etag:
            self.send_header("ETag", self.server.etag)
        if self.server.modified:
            self.send_header("Last-Modified", self.server.modified)
        self.end_headers()
        try:
            self.wfile.write(fixture[start:end+1])
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def make_video(path):
    generator = random.Random(72)
    with av.open(str(path), "w", options={"movflags": "faststart"}) as container:
        video = container.add_stream("libx264", rate=24)
        video.width, video.height = 320, 180
        video.pix_fmt = "yuv420p"
        video.options = {"crf": "21", "preset": "ultrafast"}
        for number in range(72):
            frame = av.VideoFrame(320, 180, "rgb24")
            frame.planes[0].update(generator.randbytes(frame.planes[0].buffer_size))
            for packet in video.encode(frame): container.mux(packet)
        for packet in video.encode(): container.mux(packet)


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_folder = tempfile.TemporaryDirectory()
        path = Path(cls.fixture_folder.name) / "sample.mp4"
        make_video(path)
        cls.fixture = path.read_bytes()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ServerHandler)
        cls.server.fixture = cls.fixture
        cls.server.lock = threading.Lock()
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/sample.mp4"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.fixture_folder.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.server.etag = '"fixture-v1"'
        self.server.modified = "Sat, 12 Sep 2026 09:22:13 GMT"
        self.server.failures = 0
        self.server.ranges = []
        self.server.no_range = False
        self.server.forbidden = False

    def tearDown(self):
        self.temp.cleanup()

    def media(self):
        return Media(self.url, len(self.fixture), self.server.etag, self.server.modified,
                     3.0, 320, 180, "测试足球赛", "测试足球赛.mp4")

    def transfer(self, stop=None, progress=lambda x: None, **kwargs):
        return download(self.media(), self.folder, stop or threading.Event(), progress,
                        workers=1, chunk_size=128*1024, **kwargs)

    def test_share_input_and_filename(self):
        kind, key = parse_input(r"分享：\#小程序://我的足球队/ExampleShare123")
        self.assertEqual(kind, "share")
        self.assertEqual(key, "#小程序://我的足球队/ExampleShare123")
        self.assertEqual(parse_input(self.url)[0], "url")
        for text in ("", "random", "#小程序://其他程序/123", "file:///x.mp4"):
            with self.assertRaises(UserError): parse_input(text)
        self.assertNotIn("/", safe_name("../甲队:乙队"))
        self.assertEqual(safe_name("CON"), "足球比赛.mp4")

    def test_probe_actual_video(self):
        media, preview = probe_media(self.url)
        self.assertEqual((media.width, media.height), (320, 180))
        self.assertAlmostEqual(media.duration, 3, delta=.1)
        self.assertEqual(media.size, len(self.fixture))
        self.assertGreater(len(preview["rgb"]), 1000)

    def test_download_integrity_and_unicode_path(self):
        result = self.transfer()
        self.assertEqual(Path(result["path"]).read_bytes(), self.fixture)
        self.assertEqual(result["sha256"], hashlib.sha256(self.fixture).hexdigest())
        self.assertTrue(Path(result["path"]).name.startswith("测试足球赛"))

    def test_preserves_existing_video(self):
        existing = self.folder / "测试足球赛.mp4"
        existing.write_bytes(b"preserve this original")
        result = self.transfer()
        self.assertEqual(existing.read_bytes(), b"preserve this original")
        self.assertTrue(result["path"].endswith("(2).mp4"))

    def test_pause_resume_without_redownloading_completed_ranges(self):
        stop = threading.Event()
        def progress(value):
            if value["phase"] == "download" and value["received"] >= 128*1024:
                stop.set()
        with self.assertRaises(Paused): self.transfer(stop, progress)
        state_path = next((self.folder / ".球赛下载临时").glob("*.json"))
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertGreater(len(state["completed"]), 0)
        self.server.ranges = []
        result = self.transfer()
        repeated = [start for start, end in self.server.ranges if end > start]
        for number in state["completed"]:
            self.assertNotIn(int(number)*128*1024, repeated)
        self.assertEqual(Path(result["path"]).read_bytes(), self.fixture)

    def test_corrupt_completed_block_is_repaired(self):
        stop = threading.Event()
        def pause(value):
            if value["phase"] == "download" and value["received"] >= 128*1024: stop.set()
        with self.assertRaises(Paused): self.transfer(stop, pause)
        partial = next((self.folder / ".球赛下载临时").glob("*.part"))
        with partial.open("r+b") as stream: stream.write(b"corruption")
        self.server.ranges = []
        result = self.transfer()
        self.assertIn((0, 128*1024-1), self.server.ranges)
        self.assertEqual(Path(result["path"]).read_bytes(), self.fixture)

    def test_http_retry(self):
        self.server.failures = 1
        result = self.transfer()
        self.assertEqual(Path(result["path"]).stat().st_size, len(self.fixture))

    def test_source_changed_rejected(self):
        media = self.media()
        self.server.etag = '"fixture-v2"'
        with self.assertRaisesRegex(UserError, "源文件已变化"):
            download(media, self.folder, threading.Event(), lambda x: None)
        self.assertFalse(list(self.folder.glob("*.mp4")))

    def test_forbidden_and_range_unsupported(self):
        self.server.forbidden = True
        with self.assertRaisesRegex(UserError, "授权"): remote_info(self.url)
        self.server.forbidden = False
        self.server.no_range = True
        with self.assertRaisesRegex(UserError, "分段"): remote_info(self.url)

    def test_no_validator_rejected(self):
        self.server.etag = ""
        self.server.modified = ""
        with self.assertRaisesRegex(UserError, "版本标记"): self.transfer()

    def test_duplicate_finished_job_only_reads_one_byte(self):
        first = self.transfer()
        self.server.ranges = []
        second = self.transfer()
        self.assertEqual(first["path"], second["path"])
        self.assertEqual(self.server.ranges, [(0, 0)])

    def test_recovers_published_video_after_completion_record_write_fails(self):
        def interrupted(path, value):
            if path.name.endswith('.finished.json'):
                raise OSError('simulated full disk during final record write')
            atomic_json(path, value)
        with patch('engine.atomic_json', side_effect=interrupted):
            with self.assertRaises(OSError): self.transfer()
        self.assertEqual(len(list(self.folder.glob('*.mp4'))), 1)
        self.server.ranges = []
        recovered = self.transfer()
        self.assertEqual(Path(recovered['path']).read_bytes(), self.fixture)
        self.assertEqual(self.server.ranges, [(0, 0)])
        self.assertEqual(len(list(self.folder.glob('*.mp4'))), 1)

    def test_filename_collision_at_publish_keeps_both_files(self):
        existing = self.folder / '测试足球赛.mp4'
        def progress(value):
            if value['phase'] == 'download' and not existing.exists():
                existing.write_bytes(b'created while download was active')
        result = self.transfer(progress=progress)
        self.assertEqual(existing.read_bytes(), b'created while download was active')
        self.assertEqual(Path(result['path']).read_bytes(), self.fixture)
        self.assertNotEqual(Path(result['path']), existing)

    def test_last_modified_change_without_etag_is_rejected(self):
        self.server.etag = ''
        media = self.media()
        self.server.modified = 'Sun, 13 Sep 2026 09:22:13 GMT'
        with self.assertRaisesRegex(UserError, '源文件已变化'):
            download(media, self.folder, threading.Event(), lambda x: None)

    def test_process_lock_releases(self):
        path = self.folder / "transfer.lock"
        with FileLock(path):
            with self.assertRaises(UserError):
                with FileLock(path): pass
        with FileLock(path): pass

    def test_insufficient_space(self):
        with patch("engine.shutil.disk_usage", return_value=type("D", (), {"free": 1})()):
            with self.assertRaisesRegex(UserError, "空间不足"): self.transfer()

    def test_cache_parent_only_with_query_preserved(self):
        cache = self.folder / "Cache_Data"
        cache.mkdir()
        blob = bytearray(8192 + 6*256)
        struct.pack_into("<I", blob, 0, 0xC104CAC3)
        urls = ["https://1234567890.vod-qcloud.com/a.mp4?sign=keep_me",
                "Range_https://1234567890.vod-qcloud.com/child.mp4",
                "https://1234567890.vod-qcloud.com/evicted.mp4",
                "https://irrelevant.example/video.mp4"]
        now = int((time.time()+11644473600)*1000000)
        for i, url in enumerate(urls):
            start = 8192 + i*256
            key = ("1/0/"+url).encode()
            struct.pack_into("<i", blob, start+20, 1 if i==2 else 0)
            struct.pack_into("<Q", blob, start+24, now)
            struct.pack_into("<i", blob, start+32, len(key))
            struct.pack_into("<I", blob, start+72, 2 if i==1 else 1)
            blob[start+96:start+96+len(key)] = key
        (cache/"data_1").write_bytes(blob)
        with patch("cache_reader.cache_roots", return_value=[cache]):
            result, issues = scan_cache()
        self.assertEqual([c.url for c in result], [urls[0]])
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
