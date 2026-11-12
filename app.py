from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QUrl, QLockFile, QSize
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPen, QPixmap, QDesktopServices
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QFrame, QProgressBar, QFileDialog, QMessageBox,
    QComboBox, QDialog, QListWidget, QListWidgetItem, QSizePolicy)

from appearance import build_window, frame_event, THEMES, TitleBar
from cache_reader import scan_cache
from engine import (Media, UserError, Paused, parse_input, safe_name, atomic_json,
                    identity, probe_media, inspect_local, download)

APP_NAME = "Match Downloader"
VERSION = "2.4.0"
ASSETS = Path(__file__).resolve().parent / "assets"
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def human_size(value):
    return f"{value / 1024 ** 3:.2f} GB" if value >= 1024 ** 3 else f"{value / 1024 ** 2:.1f} MB"


def human_time(value):
    seconds = round(value)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "记录.json"
        self.data = {"links": {}, "completed": {}, "save_dir": str(APP_DIR / "视频"), "cache_dirs": []}
        self.warning = ""
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or not isinstance(saved.get("links", {}), dict) or not isinstance(saved.get("completed", {}), dict):
                    raise ValueError("记录格式错误")
                self.data.update(saved)
            except (OSError, ValueError):
                backup = self.folder / f"记录_读取失败_{int(time.time())}.json"
                # Preserve an unreadable history, then start clean.
                backup.write_bytes(self.path.read_bytes())
                self.warning = "旧记录无法读取，已另存备份；视频文件未受影响。"
        self.seeds = json.loads((ASSETS / "known_links.json").read_text(encoding="utf-8"))

    def save(self):
        atomic_json(self.path, self.data)

    def known(self, key):
        return self.data["links"].get(key) or self.seeds.get(key)

    def completed(self, url):
        record = self.data["completed"].get(identity(url))
        if record:
            path = Path(record.get("path", ""))
            try:
                stat = path.stat()
                if stat.st_size == record["size"] and stat.st_mtime_ns == record["mtime_ns"]:
                    return record
            except (KeyError, OSError):
                pass
        return None

    def remember(self, key, media, record=None):
        if key.startswith("#小程序://"):
            self.data["links"][key] = asdict(media)
        if record:
            self.data["completed"][identity(media.url)] = record
        self.save()


class Job(QThread):
    succeeded = Signal(object)
    failed = Signal(str, bool)
    progress = Signal(dict)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self.function = function
        self.stop = threading.Event()

    def run(self):
        try:
            self.succeeded.emit(self.function(self.stop, self.progress.emit))
        except Paused as error:
            self.failed.emit(str(error), True)
        except Exception as error:
            logging.exception("Operation failed")
            message = str(error)
            if isinstance(error, PermissionError):
                message = "没有目录的读写权限，请在保存位置或缓存设置中选择可访问的目录。"
            elif not isinstance(error, UserError):
                message = f"未能完成：{message[:180]}。详细原因已保存在运行日志。"
            self.failed.emit(message, False)


class Preview(QLabel):
    def __init__(self):
        super().__init__()
        self.picture = None
        self.theme = THEMES["球场夜绿"]
        self.setMinimumSize(380, 214)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setObjectName("preview")

    def set_frame(self, frame):
        self.picture = QImage(frame["rgb"], frame["width"], frame["height"], frame["stride"], QImage.Format_RGB888).copy()
        self.update()

    def clear_frame(self):
        self.picture = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(self.theme["field"]))
        if self.picture:
            scaled = self.picture.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawImage((self.width() - scaled.width()) // 2, (self.height() - scaled.height()) // 2, scaled)
        else:
            p.setPen(QColor(self.theme["muted"]))
            p.setFont(QFont("Microsoft YaHei UI", 10))
            p.drawText(self.rect(), Qt.AlignCenter, "无预览")
        p.end()




def label(text, name=None):
    result = QLabel(text)
    if name: result.setObjectName(name)
    return result


class MainWindow(QMainWindow):
    def __init__(self, store, locate_dirs=None):
        super().__init__()
        self.store = store
        self.locate_dirs = [APP_DIR] + (locate_dirs or [])
        self.jobs = []
        self.job = None
        self.busy = False
        self.media = None
        self.current_key = ""
        self.confirmed = False
        self.local_path = None
        self.pending_record = None
        self.candidates = []
        self.bili_ready = False
        self.bili_heights = []
        self.wait_deadline = 0
        self.auto_start = False
        self.close_when_idle = False
        self.setWindowTitle(f"{APP_NAME} · 我的足球队")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.resize(960, 820)
        self.setMinimumSize(880, 770)
        self.build()
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(3500)
        self.watch_timer.timeout.connect(self.watch_tick)
        if self.store.warning:
            self.status(self.store.warning, error=True)

    def build(self):
        build_window(self, Preview, VERSION)

    def eventFilter(self, watched, event):
        if frame_event(self, watched, event):
            return True
        return super().eventFilter(watched, event)

    def status(self, text, detail=None, error=False):
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))
        self.status_label.setProperty("error", error)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        if detail is not None:
            self.detail_label.setText(detail)
        self.detail_label.setVisible(bool(self.detail_label.text()))

    def input_changed(self):
        if self.busy:
            return
        self.watch_timer.stop() if hasattr(self, "watch_timer") else None
        self.media = None
        self.local_path = None
        self.pending_record = None
        self.confirmed = False
        self.auto_start = False
        self.current_key = ""
        self.pause.hide()
        self.source_row.hide()
        self.quality_row.hide()
        self.bili_ready = False
        self.bili_heights = []
        self.preview.clear_frame()
        self.title.setText("未选择视频")
        self.subtitle.clear()
        self.badge.setText("等待识别")
        for metric in self.metrics: metric.setText("—")
        self.filename.clear()
        self.filename.setEnabled(True)
        self.primary.setText("识别并下载")
        self.primary.setEnabled(True)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.status("就绪", "")

    def set_busy(self, value, downloading=False):
        self.busy = value
        for control in (self.link, self.paste, self.choose_path, self.sources, self.rescan, self.quality):
            control.setEnabled(not value)
        self.filename.setEnabled(not value and not self.local_path)
        self.primary.setEnabled(not value)
        self.pause.setVisible(value)
        self.pause.setEnabled(True)
        self.pause.setText("暂停" if downloading else "停止")
        if value:
            self.primary.setText("下载中…" if downloading else "识别中…")

    def run_job(self, function, on_success, downloading=False):
        if self.busy:
            return
        self.set_busy(True, downloading)
        job = Job(function, self)
        self.job = job
        self.jobs.append(job)
        job.progress.connect(self.on_progress)
        def succeeded(result):
            self.set_busy(False)
            if self.close_when_idle:
                return
            on_success(result)
        job.succeeded.connect(succeeded)
        job.failed.connect(self.on_error)
        job.finished.connect(lambda: self.job_finished(job))
        job.start()

    def job_finished(self, job):
        if self.job is job:
            self.job = None
        if job in self.jobs:
            self.jobs.remove(job)
        job.deleteLater()
        if self.close_when_idle and not self.jobs:
            self.close()

    def primary_action(self):
        if self.busy:
            return
        self.watch_timer.stop()
        if self.local_path:
            if self.local_path.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.local_path)))
            else:
                self.local_path = None
                self.media = None
                self.pending_record = None
                self.confirmed = False
                self.status("本地视频已被移动，请重新识别。", error=True)
                self.primary.setText("重新识别")
            return
        if self.current_key.startswith(("https://www.bilibili.com/video/", "https://www.youtube.com/watch?")) and self.bili_ready and not self.local_path:
            self.start_bilibili()
            return
        if self.media:
            if self.pending_record:
                self.confirmed = True
                self.on_downloaded(self.pending_record)
                self.pending_record = None
                return
            self.start_download()
            return
        try:
            kind, self.current_key = parse_input(self.link.text())
        except UserError as error:
            self.status(str(error), error=True)
            return
        self.store.data["last_input"] = self.current_key
        self.store.save()
        if kind in ("bilibili", "youtube"):
            self.start_bilibili()
            return
        known = self.store.known(self.current_key)
        self.auto_start = kind == "url" or bool(known)
        self.progress_bar.setRange(0, 0)
        self.status("正在识别视频…", "先检查本地记录，避免重复下载。")
        if known:
            self.confirmed = True
            self.resolve_known(known)
        elif kind == "url":
            self.confirmed = True
            url = self.current_key
            self.resolve_url(url, None)
        else:
            self.confirmed = False
            self.begin_scan(False)

    def quality_changed(self, index):
        if not self.bili_ready or self.busy: return
        self.local_path = None
        self.media = None
        self.preview.clear_frame()
        self.filename.clear()
        for metric in self.metrics: metric.setText("—")
        self.badge.setText("选择画质")
        self.progress_bar.setValue(0)
        self.filename.setEnabled(True)
        self.primary.setText("下载视频")
        self.status("", "")

    def start_bilibili(self):
        from bilibili import download_bilibili, inspect_bilibili
        url, destination = self.current_key, Path(self.save_path.text())
        if not self.bili_ready:
            self.status("正在获取可用画质…", "")
            def identified(info):
                self.bili_heights = info["heights"]
                self.quality.blockSignals(True)
                self.quality.clear()
                self.quality.addItem(f"自动最佳（当前 {self.bili_heights[0]}p）", None)
                for height in self.bili_heights:
                    self.quality.addItem(f"{height}p", height)
                self.quality.blockSignals(False)
                self.bili_ready = True
                self.quality_row.show()
                self.title.setText(info["title"])
                self.badge.setText("选择画质")
                self.status("选择画质后下载", "显示当前可访问的画质。")
                self.primary.setText("下载视频")
            self.run_job(lambda stop, progress: inspect_bilibili(url, stop), identified)
            return
        height = self.quality.currentData() or self.bili_heights[0]
        key = url + "#quality=" + str(height)
        record = self.store.completed(key)
        if record and record.get("height") != height:
            record = None
        for legacy_key in (url + "#quality=best", url):
            if record: break
            legacy = self.store.completed(legacy_key)
            if legacy and legacy.get("height") == height:
                record = legacy
        if record:
            self.confirmed = True
            self.media = Media.from_dict(record)
            self.on_resolved((self.media, inspect_local(Path(record["path"]))[1], record))
            return
        self.confirmed = True
        self.status("正在下载视频…", "")
        self.badge.setText("下载中")
        def done(result):
            media, preview, record = result
            self.media = media
            self.preview.set_frame(preview)
            self.title.setText(media.title)
            self.metrics[0].setText(f"{media.height}p")
            self.metrics[1].setText(human_time(media.duration))
            self.metrics[2].setText(human_size(media.size))
            self.filename.setText(media.filename)
            self.on_downloaded(record)
        self.run_job(lambda stop, progress: download_bilibili(url, destination, stop, progress, height), done, downloading=True)

    def resolve_known(self, known):
        media = Media.from_dict(known)
        record = self.store.completed(media.url)
        locations = [Path(record["path"])] if record else []
        if media.filename:
            locations += [folder / media.filename for folder in self.locate_dirs + [Path(self.save_path.text())]]
        def resolve(stop, emit):
            for path in locations:
                if path.is_file() and path.stat().st_size == media.size:
                    metadata, preview = inspect_local(path)
                    if abs(metadata["duration"] - media.duration) > 1:
                        continue
                    digest = record.get("sha256") if record else None
                    if not record and known.get("sha256"):
                        emit({"phase": "verify", "message": "已发现本地视频，正在核对文件…"})
                        hasher = hashlib.sha256()
                        with path.open("rb") as source:
                            for data in iter(lambda: source.read(8 * 1024 * 1024), b""):
                                if stop.is_set(): raise Paused("已停止，视频文件未修改。")
                                hasher.update(data)
                        digest = hasher.hexdigest()
                        if digest != known["sha256"]:
                            continue
                    restored = {**asdict(media), "path": str(path), "sha256": digest,
                                "mtime_ns": path.stat().st_mtime_ns, "finished": time.time()}
                    return media, preview, restored
            result, preview = probe_media(media.url, stop)
            result.title, result.filename = media.title, media.filename
            return result, preview, None
        self.run_job(resolve, self.on_resolved)

    def resolve_url(self, url, title):
        record = self.store.completed(url)
        def resolve(stop, emit):
            if record:
                media = Media.from_dict(record)
                _, preview = inspect_local(Path(record["path"]))
                return media, preview, record
            media, preview = probe_media(url, stop)
            media.title = title or "足球比赛回放"
            media.filename = f"足球比赛_{time.strftime('%Y%m%d')}_{identity(url)[:6]}_{media.height}p.mp4"
            for item in list(self.store.data["links"].values()) + list(self.store.seeds.values()):
                if item["url"] == url:
                    media.title = item.get("title", media.title)
                    media.filename = item.get("filename", media.filename)
                    break
            return media, preview, None
        self.run_job(resolve, self.on_resolved)

    def on_resolved(self, result):
        self.media, preview, record = result
        self.preview.set_frame(preview)
        self.title.setText(self.media.title)
        self.subtitle.setText("原始画质 · MP4 文件")
        self.metrics[0].setText(f"{self.media.height}p")
        self.metrics[1].setText(human_time(self.media.duration))
        self.metrics[2].setText(human_size(self.media.size))
        self.filename.setText(self.media.filename)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        if record and self.confirmed:
            self.on_downloaded(record)
            return
        self.pending_record = record
        self.badge.setText("已识别" if self.confirmed else "待确认")
        self.primary.setText("确认使用本地" if record else "下载视频" if self.confirmed else "确认下载")
        self.status("就绪" if self.confirmed else "", "")
        if self.auto_start and self.confirmed:
            self.auto_start = False
            selected_media, selected_key = self.media, self.current_key
            QTimer.singleShot(0, lambda: self.start_download() if self.media is selected_media and self.current_key == selected_key and self.confirmed and not self.close_when_idle else None)

    def begin_scan(self, watching=False):
        if self.busy: return
        self.auto_start = False
        extra = list(self.store.data.get("cache_dirs", []))
        if not watching:
            self.media, self.local_path, self.pending_record = None, None, None
            self.confirmed = False
            self.preview.clear_frame()
            self.title.setText("等待微信中的比赛")
            self.subtitle.setText("新链接需要核对预览后选定")
            self.filename.clear()
            for metric in self.metrics: metric.setText("—")
            self.status("扫描缓存…", "")
        def scan(stop, emit):
            if stop.is_set(): raise Paused("已停止扫描。")
            result = scan_cache(extra)
            if stop.is_set(): raise Paused("已停止扫描。")
            return result
        self.run_job(scan, lambda result: self.on_scanned(result, watching))

    def on_scanned(self, result, watching=False):
        candidates, issues = result
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.source_row.show()
        self.candidates = candidates
        if not candidates:
            self.sources.clear()
            self.badge.setText("等待微信播放")
            self.primary.setText("重新识别")
            self.status("请在电脑微信打开此视频，播放几秒", issues[0] if issues else "工具会自动检查新缓存，无需完整播放比赛。")
            if not watching:
                self.wait_deadline = time.monotonic() + 180
                self.watch_timer.start()
            self.pause.setText("停止等待")
            self.pause.setEnabled(True)
            self.pause.show()
            return
        self.watch_timer.stop()
        self.sources.blockSignals(True)
        self.sources.clear()
        for candidate in candidates:
            date = time.strftime("%m-%d %H:%M", time.localtime(candidate.accessed)) if candidate.accessed else "时间未知"
            self.sources.addItem(f"{date} 播放   ·   {candidate.url.split('/')[2]}")
        self.sources.blockSignals(False)
        self.candidate_selected(0)

    def candidate_selected(self, index):
        if self.busy or not 0 <= index < len(self.candidates): return
        self.media, self.local_path = None, None
        self.pending_record = None
        self.confirmed, self.auto_start = False, False
        self.status("读取预览…", "")
        self.progress_bar.setRange(0, 0)
        self.resolve_url(self.candidates[index].url, None)

    def watch_tick(self):
        if time.monotonic() > self.wait_deadline:
            self.watch_timer.stop()
            self.pause.hide()
            self.status("还没有检测到视频缓存", "请确认使用电脑版微信播放；播放后点“重新扫描”。")
        elif not self.busy:
            self.begin_scan(True)

    def start_download(self):
        if not self.media or self.busy: return
        self.media.filename = safe_name(self.filename.text() or self.media.title)
        self.store.remember(self.current_key, self.media)
        self.confirmed = True
        media, destination = self.media, Path(self.save_path.text())
        self.store.data["save_dir"] = str(destination)
        self.store.save()
        self.status("正在准备下载…", "完整分片自动保留，暂停后可继续。")
        self.badge.setText("下载中")
        self.run_job(lambda stop, progress: download(media, destination, stop, progress),
                     self.on_downloaded, downloading=True)

    def on_downloaded(self, record):
        self.store.remember(self.current_key, self.media, record)
        self.local_path = Path(record["path"])
        self.badge.setText("已保存到本地")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self.primary.setText("打开视频")
        self.primary.setEnabled(True)
        self.filename.setEnabled(False)
        self.status("已保存", "")
        self.save_path.setText(str(self.local_path.parent))
        self.save_path.setToolTip(str(self.local_path))

    def on_progress(self, progress):
        if progress["phase"] == "download":
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(int(1000 * progress["received"] / progress["size"]))
            percent = 100 * progress["received"] / progress["size"]
            self.status(f"正在下载  {percent:.1f}%",
                        f"{human_size(progress['received'])} / {human_size(progress['size'])}   ·   "
                        f"{progress['speed'] / 1024 ** 2:.1f} MB/s   ·   预计剩余 {human_time(progress['eta'])}")
        else:
            self.progress_bar.setRange(0, 0)
            self.status(progress.get("message", "正在处理…"), "校验完成后才会标记为已下载。")

    def on_error(self, message, paused):
        self.set_busy(False)
        self.progress_bar.setRange(0, 1000)
        self.badge.setText("已暂停" if paused else "需要处理")
        self.primary.setText("继续下载" if self.media else "重新识别")
        self.status(message, "" if paused else "原视频和完整分片均会保留。", error=not paused)
        self.auto_start = False
        self.watch_timer.stop()
        if not paused and self.current_key.startswith("#小程序://"):
            self.source_row.show()

    def pause_job(self):
        self.watch_timer.stop()
        if not self.busy:
            self.pause.hide()
            self.status("已停止等待", "播放视频后，可随时重新扫描。")
            return
        if self.job:
            self.job.stop.set()
            self.pause.setEnabled(False)
            self.status("正在停止当前操作…", "等待正在传输的连接结束，完整分片会保留。")

    def choose_destination(self):
        folder = QFileDialog.getExistingDirectory(self, "选择视频保存位置", self.save_path.text())
        if folder:
            self.save_path.setText(folder)
            self.store.data["save_dir"] = folder
            self.store.save()

    def open_destination(self):
        path = self.local_path.parent if self.local_path else Path(self.save_path.text())
        try:
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except OSError as error:
            self.status(f"无法打开保存目录：{error}", error=True)

    def open_wechat(self):
        # Copy only the link the user supplied; never send a message automatically.
        if self.link.text().strip():
            QApplication.clipboard().setText(self.link.text().strip())
        if not QDesktopServices.openUrl(QUrl("weixin://")):
            self.status("链接已复制，请手动打开电脑版微信。", "在微信打开视频并播放几秒，然后回来识别。")
        else:
            self.status("链接已复制，微信已打开", "请在微信中打开这个视频并播放几秒。")

    def show_settings(self):
        dialog = QDialog(self)
        dialog.setWindowFlag(Qt.FramelessWindowHint)
        dialog.setSizeGripEnabled(True)
        dialog.setWindowTitle("设置")
        dialog.resize(570, 275)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addWidget(TitleBar(dialog, "设置"))
        theme_row = QHBoxLayout()
        theme_row.addWidget(label("外观"))
        theme = QComboBox()
        theme.addItems(THEMES)
        theme.setCurrentText(self.theme_selector.currentText())
        theme.currentTextChanged.connect(self.theme_selector.setCurrentText)
        theme_row.addWidget(theme, 1)
        layout.addLayout(theme_row)
        layout.addWidget(label("微信缓存位置", "videoTitle"))
        help_text = label("默认自动查找当前用户的微信缓存。只有微信数据位置不同或识别不到时，才需要手动选择。", "muted")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        edit = QLineEdit(";".join(self.store.data.get("cache_dirs", [])))
        edit.setPlaceholderText("自动识别（推荐）")
        layout.addWidget(edit)
        buttons = QHBoxLayout()
        browse = QPushButton("选择缓存目录")
        def choose():
            value = QFileDialog.getExistingDirectory(dialog, "选择 radium 或 Cache_Data 目录")
            if value: edit.setText(value)
        browse.clicked.connect(choose)
        buttons.addWidget(browse)
        reset = QPushButton("恢复自动")
        reset.clicked.connect(edit.clear)
        buttons.addWidget(reset)
        buttons.addStretch()
        save = QPushButton("保存")
        save.setObjectName("primary")
        def persist():
            self.store.data["cache_dirs"] = [p.strip() for p in edit.text().split(";") if p.strip()]
            self.store.save()
            dialog.accept()
        save.clicked.connect(persist)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        info = label(f"版本 {VERSION}  ·  支持可访问的 MP4 回放\n记录和日志：{self.store.folder}", "muted")
        info.setWordWrap(True)
        layout.addWidget(info)
        dialog.exec()

    def show_history(self):
        dialog = QDialog(self)
        dialog.setWindowFlag(Qt.FramelessWindowHint)
        dialog.setSizeGripEnabled(True)
        dialog.setWindowTitle("下载记录")
        dialog.resize(720, 420)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addWidget(TitleBar(dialog, "下载记录"))
        search = QLineEdit()
        search.setPlaceholderText("搜索比赛名称或文件路径")
        layout.addWidget(search)
        listing = QListWidget()
        records = sorted(self.store.data["completed"].values(), key=lambda x: x.get("finished", 0), reverse=True)
        for record in records:
            path = Path(record["path"])
            state = "已保存" if path.is_file() else "文件已移动"
            item = QListWidgetItem(f"{record.get('title', path.name)}\n{record.get('height', 0)}p  ·  {human_time(record.get('duration', 0))}  ·  {human_size(record['size'])}  ·  {state}")
            item.setData(Qt.UserRole, str(path))
            item.setToolTip(str(path))
            listing.addItem(item)
        if not records:
            listing.addItem("下载完成后，这里会自动保留记录。")
        layout.addWidget(listing)
        def filter_records(value):
            for index in range(listing.count()):
                item = listing.item(index)
                item.setHidden(value.casefold() not in (item.text() + item.toolTip()).casefold())
            if listing.currentItem() and listing.currentItem().isHidden(): listing.setCurrentRow(-1)
        search.textChanged.connect(filter_records)
        if records: listing.setCurrentRow(0)
        actions = QHBoxLayout()
        actions.addStretch()
        for title, folder in [("打开文件夹", True), ("播放视频", False)]:
            button = QPushButton(title)
            def open_selected(checked=False, folder=folder):
                item = listing.currentItem()
                if item and not item.isHidden() and item.data(Qt.UserRole):
                    path = Path(item.data(Qt.UserRole))
                    target = path.parent if folder else path
                    if target.exists():
                        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
                    else:
                        QMessageBox.information(dialog, "文件已移动", "原位置已找不到文件，请到实际保存位置查找。")
            button.clicked.connect(open_selected)
            actions.addWidget(button)
        layout.addLayout(actions)
        dialog.exec()

    def closeEvent(self, event):
        self.watch_timer.stop()
        if self.jobs:
            for job in self.jobs:
                job.stop.set()
            self.close_when_idle = True
            self.status("正在保存断点并退出…", "不强制中断磁盘写入，稍等片刻即可。")
            event.ignore()
        else:
            event.accept()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--locate-dir", action="append", default=[])
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--smoke-link", default="")
    parser.add_argument("--smoke-height", type=int)
    parser.add_argument("--screenshot")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    # The offscreen Qt backend has no system font database; use the installed
    # Windows CJK font for both QA and systems with incomplete Qt font discovery.
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    if font_path.is_file():
        QFontDatabase.addApplicationFont(str(font_path))
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    folder = Path(args.data_dir) if args.data_dir else APP_DIR / "球赛下载器数据"
    try:
        store = Store(folder)
    except OSError:
        selected = QFileDialog.getExistingDirectory(None, "程序目录不可写，请选择存放记录的位置")
        if not selected: return 1
        store = Store(Path(selected) / "球赛下载器数据")
    logging.basicConfig(filename=str(store.folder / "运行日志.log"), level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    instance = QLockFile(str(store.folder / "应用.lock"))
    if not instance.tryLock(100):
        QMessageBox.information(None, APP_NAME, "下载器已经打开，请回到原来的窗口。")
        return 0
    window = MainWindow(store, [Path(p) for p in args.locate_dir])
    window.show()
    clipboard = QApplication.clipboard().text()
    try:
        _, normalized = parse_input(clipboard)
        window.link.setText(normalized)
    except UserError:
        if store.data.get("last_input"):
            window.link.setText(store.data["last_input"])
    if args.smoke_test:
        # Validate the bundled GUI and offline existing-file path; do not redownload 4.3 GB.
        window.link.setText(args.smoke_link or store.data.get("last_input", ""))
        QTimer.singleShot(100, window.primary_action)
        deadline = time.monotonic() + 45
        poller = QTimer(window)
        smoke_bili_started = [False]
        def finish_test():
            if window.bili_ready and not smoke_bili_started[0] and not window.busy:
                smoke_bili_started[0] = True
                if args.smoke_height:
                    index = window.quality.findData(args.smoke_height)
                    if index >= 0: window.quality.setCurrentIndex(index)
                window.primary_action()
            if window.local_path and not window.jobs:
                if args.screenshot:
                    window.grab().save(args.screenshot)
                atomic_json(store.folder / "smoke-result.json", {
                    "ok": True, "path": str(window.local_path), "title": window.title.text(),
                    "button": window.primary.text(), "size": window.media.size})
                poller.stop()
                window.close()
            elif time.monotonic() > deadline:
                atomic_json(store.folder / "smoke-result.json", {"ok": False, "status": window.status_label.text()})
                poller.stop()
                window.close()
        poller.timeout.connect(finish_test)
        poller.start(250)
    def exception_hook(kind, error, trace):
        logging.error("UI exception", exc_info=(kind, error, trace))
        QMessageBox.critical(window, "操作未完成", f"{error}\n\n详细原因已记录，视频文件会保留。")
    sys.excepthook = exception_hook
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
