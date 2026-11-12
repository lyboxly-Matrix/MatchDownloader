from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass, asdict
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
from urllib.parse import urlsplit

import av
import requests


class UserError(Exception):
    pass


class Paused(UserError):
    pass


def parse_input(text: str) -> tuple[str, str]:
    text = text.strip().replace("\\#", "#")
    match = re.search(r"#小程序://我的足球队/([A-Za-z0-9]+)(?![A-Za-z0-9])", text)
    if match:
        return "share", f"#小程序://我的足球队/{match.group(1)}"
    youtube = re.search(r"https?://(?:www\.|m\.)?(?:youtube\.com/watch\?[^\s]+|youtu\.be/[A-Za-z0-9_-]{11}[^\s]*)", text, re.I)
    if youtube:
        from urllib.parse import parse_qs
        parts = urlsplit(youtube.group(0))
        video_id = parts.path.strip('/') if parts.hostname.lower() == 'youtu.be' else parse_qs(parts.query.replace('\\&', '&')).get('v', [''])[0]
        if re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            return 'youtube', f'https://www.youtube.com/watch?v={video_id}'
    bili = re.search(r"https?://(?:www\.|m\.)?bilibili\.com/video/(BV[A-Za-z0-9]+)(?:\?[^\s]*)?", text, re.I)
    if bili:
        parts = urlsplit(bili.group(0))
        from urllib.parse import parse_qs
        page = parse_qs(parts.query).get("p", ["1"])[0]
        if not page.isdigit() or int(page) < 1: page = "1"
        return "bilibili", f"https://www.bilibili.com/video/{bili.group(1)}?p={page}"
    if text.startswith(("https://", "http://")):
        parts = urlsplit(text)
        if parts.hostname and parts.path.lower().endswith(".mp4") and not parts.username:
            return "url", text
    raise UserError("请粘贴“我的足球队”的小程序链接、B站或 YouTube 视频链接，或 MP4 播放地址。")


def safe_name(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip().strip(".")[:120]
    if not value or value.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(10)], *[f"LPT{i}" for i in range(10)]}:
        value = "足球比赛"
    return value.removesuffix(".mp4") + ".mp4"


def identity(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:20]


def atomic_json(path: Path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, path)


@dataclass
class Media:
    url: str
    size: int
    etag: str = ""
    last_modified: str = ""
    duration: float = 0
    width: int = 0
    height: int = 0
    title: str = "足球比赛回放"
    filename: str = ""

    @classmethod
    def from_dict(cls, item):
        return cls(**{k: v for k, v in item.items() if k in cls.__dataclass_fields__})


def friendly_http(error: Exception) -> UserError:
    if isinstance(error, requests.HTTPError):
        code = error.response.status_code
        if code in (401, 403):
            return UserError("播放地址已过期或需要授权。请回到微信重新播放，再重新识别。")
        if code == 404:
            return UserError("这个视频地址已失效。请重新播放并识别，或联系视频提供方。")
        return UserError(f"视频服务器返回 HTTP {code}，请稍后重试。")
    if isinstance(error, requests.RequestException):
        return UserError("无法连接视频服务器。请检查网络后重试，已下载的分片会保留。")
    return UserError(str(error))


def remote_info(url: str) -> Media:
    try:
        # Range 0-0 works even when a CDN refuses HEAD; the body is bounded.
        with requests.get(url, headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"},
                          stream=True, timeout=(10, 20)) as response:
            response.raise_for_status()
            match = re.fullmatch(r"bytes 0-0/(\d+)", response.headers.get("Content-Range", ""))
            if response.status_code != 206 or not match:
                raise UserError("此地址不支持分段读取，暂不能使用本工具下载。")
            size = int(match.group(1))
            if size <= 0:
                raise UserError("服务器返回了空视频。")
            if len(response.raw.read(2)) != 1:
                raise UserError("服务器未返回视频数据。")
            return Media(url, size, response.headers.get("ETag", ""),
                         response.headers.get("Last-Modified", ""))
    except requests.RequestException as error:
        raise friendly_http(error) from error


class RangeReader(io.RawIOBase):
    """A bounded seekable HTTP reader for metadata and a single preview frame."""
    def __init__(self, media: Media, stop: threading.Event | None = None):
        super().__init__()
        self.media, self.position = media, 0
        self.blocks = OrderedDict()
        self.session = requests.Session()
        self.stop = stop or threading.Event()
        self.fetched = 0
        self.block_size = 1024 * 1024

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.position

    def seek(self, offset, whence=0):
        position = offset if whence == 0 else self.position + offset if whence == 1 else self.media.size + offset
        if position < 0:
            raise ValueError("Negative seek")
        self.position = position
        return position

    def read(self, size=-1):
        if self.stop.is_set():
            raise Paused("已停止识别。")
        if self.position >= self.media.size:
            return b""
        if size < 0:
            size = self.media.size - self.position
        size = min(size, self.media.size - self.position)
        result = bytearray()
        while len(result) < size:
            index = self.position // self.block_size
            if index not in self.blocks:
                if self.fetched >= 48 * 1024 * 1024:
                    raise UserError("预览读取量达到上限，未能识别视频结构。")
                start = index * self.block_size
                end = min(start + self.block_size, self.media.size) - 1
                headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
                if self.media.etag:
                    headers["If-Match"] = self.media.etag
                with self.session.get(self.media.url, headers=headers, stream=True, timeout=(10, 20)) as response:
                    response.raise_for_status()
                    if response.status_code != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{self.media.size}":
                        raise UserError("服务器未返回预期的视频范围。")
                    body = response.raw.read(end - start + 2)
                    if len(body) != end - start + 1:
                        raise UserError("视频预览数据不完整。")
                self.blocks[index] = body
                self.fetched += len(body)
                if len(self.blocks) > 8:
                    self.blocks.popitem(last=False)
            block = self.blocks[index]
            offset = self.position % self.block_size
            part = block[offset:offset + size - len(result)]
            result.extend(part)
            self.position += len(part)
        return bytes(result)

    def close(self):
        self.session.close()
        super().close()


def frame_bytes(frame):
    frame = frame.reformat(width=640, height=max(2, round(frame.height * 640 / frame.width / 2) * 2), format="rgb24")
    return {"rgb": bytes(frame.planes[0]), "width": frame.width,
            "height": frame.height, "stride": frame.planes[0].line_size}


def probe_media(url: str, stop: threading.Event | None = None):
    media = remote_info(url)
    try:
        with RangeReader(media, stop) as reader, av.open(reader) as container:
            if not container.streams.video:
                raise UserError("地址里没有可识别的视频轨道。")
            video = container.streams.video[0]
            media.duration = (container.duration or 0) / av.time_base
            media.width, media.height = video.width, video.height
            frame = next(container.decode(video=0))
            preview = frame_bytes(frame)
        return media, preview
    except requests.RequestException as error:
        raise friendly_http(error) from error


def inspect_local(path: Path):
    with av.open(str(path)) as container:
        video = container.streams.video[0]
        metadata = {"duration": (container.duration or 0) / av.time_base,
                    "width": video.width, "height": video.height}
        return metadata, frame_bytes(next(container.decode(video=0)))


class FileLock:
    """OS-released lock: no stale lock blocks a download after a crash."""
    def __init__(self, path):
        self.path, self.handle = path, None

    def __enter__(self):
        self.handle = self.path.open("a+b")
        self.handle.seek(0, 2)
        if not self.handle.tell():
            self.handle.write(b"0")
            self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.handle.close()
            raise UserError("这个下载正在另一个窗口中运行，请回到原窗口。") from error
        return self

    def __exit__(self, *args):
        self.handle.close()


def check_video(path: Path, media: Media, stop: threading.Event, progress):
    if path.stat().st_size != media.size:
        raise UserError("下载文件大小不一致，未标记为完成。")
    progress({"phase": "verify", "message": "正在校验文件与首尾画面…"})
    with av.open(str(path)) as container:
        duration = (container.duration or 0) / av.time_base
        if not container.streams.video or duration <= 0:
            raise UserError("下载内容无法识别为完整视频。")
        if media.duration and abs(media.duration - duration) > 1:
            raise UserError("下载视频时长不一致。")
        for seconds in (0, duration / 2, max(0, duration - 4)):
            if stop.is_set():
                raise Paused("已暂停，完整分片已保留。")
            container.seek(int(seconds * av.time_base))
            next(container.decode(video=0))
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(8 * 1024 * 1024), b""):
            if stop.is_set():
                raise Paused("已暂停，完整分片已保留。")
            digest.update(data)
    return digest.hexdigest()


def download(media: Media, destination: Path, stop: threading.Event, progress,
             workers=8, chunk_size=32 * 1024 * 1024) -> dict:
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    current = remote_info(media.url)
    if (current.size != media.size or (media.etag and current.etag != media.etag)
            or (not media.etag and media.last_modified and current.last_modified != media.last_modified)):
        raise UserError("源文件已变化，请重新识别。已有分片不会被删除。")
    # A stable validator is required for safe resumable ranges.
    validator = current.etag or current.last_modified
    if not validator:
        raise UserError("服务器没有提供文件版本标记，无法可靠地断点续传。")
    key = identity(media.url + validator + str(media.size))
    transfer_dir = destination / ".球赛下载临时"
    transfer_dir.mkdir(exist_ok=True)
    with FileLock(transfer_dir / f"{key}.lock"):
        return _download_locked(media, current, destination, transfer_dir, key, stop,
                                progress, workers, chunk_size)


def _download_locked(media, current, destination, temp, key, stop, progress, workers, chunk_size):
    part, manifest = temp / f"{key}.part", temp / f"{key}.json"
    finished_path = temp / f"{key}.finished.json"
    if finished_path.exists():
        try:
            prior = json.loads(finished_path.read_text(encoding="utf-8"))
            saved_path = Path(prior["path"])
            stat = saved_path.stat()
            if (saved_path.parent.resolve() == destination and prior["url"] == media.url
                    and prior["size"] == media.size == stat.st_size
                    and stat.st_mtime_ns == prior["mtime_ns"]):
                return prior
        except (OSError, ValueError, KeyError):
            pass
    chunk_count = (media.size + chunk_size - 1) // chunk_size
    expected = {"url": media.url, "size": media.size, "etag": current.etag,
                "last_modified": current.last_modified, "chunk_size": chunk_size}
    completed = {}
    if manifest.exists():
        try:
            state = json.loads(manifest.read_text(encoding="utf-8"))
            if any(state.get(k) != v for k, v in expected.items()):
                raise ValueError("源信息不匹配")
            # Publishing can succeed just before writing the completion record fails.
            # Reconcile the actual file instead of restarting or discarding the job.
            ready = state.get("ready_record")
            if ready and not part.exists():
                published = Path(ready["path"])
                if published.parent.resolve() != destination or ready["url"] != media.url:
                    raise ValueError("完成记录路径异常")
                if published.is_file() and check_video(published, media, stop, progress) == ready["sha256"]:
                    ready["mtime_ns"] = published.stat().st_mtime_ns
                    atomic_json(finished_path, ready)
                    manifest.unlink(missing_ok=True)
                    return ready
                raise ValueError("已发布文件未通过校验")
            if not part.exists() or part.stat().st_size != media.size:
                raise ValueError("分片文件大小异常")
            completed = state["completed"]
            filename = state["filename"]
            if not isinstance(completed, dict) or Path(filename).name != filename or safe_name(filename) != filename:
                raise ValueError("记录格式异常")
            progress({"phase": "verify", "message": "正在核对断点，避免重复下载…"})
            valid = {}
            with part.open("rb") as previous:
                for number, digest in completed.items():
                    if stop.is_set():
                        raise Paused("已暂停，分片已保留。")
                    index = int(number)
                    if not 0 <= index < chunk_count:
                        raise ValueError("分片序号异常")
                    previous.seek(index * chunk_size)
                    data = previous.read(min(chunk_size, media.size - index * chunk_size))
                    if hashlib.sha256(data).hexdigest() == digest:
                        valid[number] = digest
            completed = valid
        except (KeyError, ValueError, OSError) as error:
            raise UserError(f"续传记录损坏（{error}）。原分片已保留，请更换保存目录重试。") from error
    else:
        if part.exists():
            raise UserError("发现没有记录的临时文件。请更换保存目录，避免覆盖。")
        if shutil.disk_usage(destination).free < media.size + 256 * 1024 * 1024:
            raise UserError("保存磁盘空间不足，请更换目录。")
        filename = safe_name(media.filename or media.title)
        base_name = filename[:-4]
        count = 2
        while (destination / filename).exists():
            filename = f"{base_name} ({count}).mp4"
            count += 1
        with part.open("xb") as target:
            target.truncate(media.size)
    target_path = destination / filename
    state = dict(expected, completed=completed, filename=filename)
    atomic_json(manifest, state)
    gate = threading.Lock()
    local_stop = threading.Event()
    live = {}
    started = time.monotonic()
    baseline = sum(min(chunk_size, media.size - int(i) * chunk_size) for i in completed)

    def block_job(index):
        start = index * chunk_size
        end = min(start + chunk_size, media.size) - 1
        length = end - start + 1
        for attempt in range(4):
            if stop.is_set() or local_stop.is_set():
                raise Paused("已暂停，完整分片已保留。")
            headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
            if current.etag:
                headers["If-Match"] = current.etag
            elif current.last_modified:
                headers["If-Unmodified-Since"] = current.last_modified
            try:
                with requests.get(media.url, headers=headers, stream=True, timeout=(10, 15)) as response:
                    response.raise_for_status()
                    if response.status_code != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{media.size}":
                        raise UserError("服务器返回的视频范围不一致。")
                    if current.etag and response.headers.get("ETag") != current.etag:
                        raise UserError("下载过程中源文件版本变化。")
                    digest, written = hashlib.sha256(), 0
                    with part.open("r+b", buffering=0) as target:
                        target.seek(start)
                        for data in response.iter_content(512 * 1024):
                            if stop.is_set() or local_stop.is_set():
                                raise Paused("已暂停，完整分片已保留。")
                            if written + len(data) > length:
                                raise UserError("下载分片大小超出预期。")
                            if target.write(data) != len(data):
                                raise OSError("磁盘写入不完整")
                            written += len(data)
                            digest.update(data)
                            with gate:
                                live[index] = written
                        if written != length:
                            raise requests.ConnectionError("Incomplete range")
                        os.fsync(target.fileno())
                    with gate:
                        completed[str(index)] = digest.hexdigest()
                        live.pop(index, None)
                        atomic_json(manifest, state)
                    return
            except Paused:
                raise
            except (requests.RequestException, UserError) as error:
                with gate:
                    live.pop(index, None)
                if isinstance(error, UserError) or attempt == 3:
                    raise friendly_http(error) from error
                if stop.wait(min(2 ** attempt, 4)):
                    raise Paused("已暂停，完整分片已保留。")

    with ThreadPoolExecutor(max_workers=min(max(1, workers), 8)) as pool:
        pending = {pool.submit(block_job, i) for i in range(chunk_count) if str(i) not in completed}
        try:
            while pending:
                finished, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                for future in finished:
                    future.result()
                with gate:
                    saved = sum(min(chunk_size, media.size - int(i) * chunk_size) for i in completed)
                    received = saved + sum(live.values())
                elapsed = time.monotonic() - started
                speed = max(0, received - baseline) / max(elapsed, 0.1)
                progress({"phase": "download", "received": received, "size": media.size,
                          "speed": speed, "eta": (media.size - received) / speed if speed else 0})
        except BaseException:
            local_stop.set()
            for future in pending:
                future.cancel()
            raise
    if stop.is_set():
        raise Paused("已暂停，完整分片已保留。")
    if len(completed) != chunk_count:
        raise UserError("分片尚未全部完成。")
    digest = check_video(part, media, stop, progress)
    base_name, suffix = filename[:-4], 2
    while target_path.exists():
        filename = f"{base_name} ({suffix}).mp4"
        target_path = destination / filename
        suffix += 1
    record = {**asdict(media), "path": str(target_path), "filename": filename,
              "sha256": digest, "mtime_ns": part.stat().st_mtime_ns,
              "finished": time.time()}
    state["filename"] = filename
    state["ready_record"] = record
    atomic_json(manifest, state)
    # Windows rename refuses replacement; never overwrite an existing video.
    part.rename(target_path)
    record["mtime_ns"] = target_path.stat().st_mtime_ns
    atomic_json(temp / f"{key}.finished.json", record)
    manifest.unlink(missing_ok=True)
    return record
