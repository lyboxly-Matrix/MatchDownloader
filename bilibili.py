from pathlib import Path
import hashlib
import os
import sys
import time
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import yt_dlp
from engine import Media, UserError, Paused, inspect_local


def inspect_bilibili(url, stop):
    options = {"quiet": True, "noprogress": True, "ignoreconfig": True, "noplaylist": True,
               "socket_timeout": 20, "retries": 2, "no_warnings": True}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
        if stop.is_set(): raise Paused("已停止识别。")
        heights = sorted({int(f["height"]) for f in info.get("formats", [])
                          if f.get("height") and f.get("vcodec") not in (None, "none")
                          and f.get("ext") == "mp4"}, reverse=True)
        if not heights: raise UserError("未找到可下载的 MP4 画质。")
        return {"title": info.get("title") or "B站视频", "heights": heights}
    except yt_dlp.utils.DownloadError as e:
        raise UserError(f"B站识别失败：{str(e)[:200]}") from e


def download_bilibili(url, destination, stop, progress, height=None):
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    ffmpeg = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "bin" / "ffmpeg.exe"
    if not ffmpeg.is_file():
        raise UserError("缺少视频合并组件，请重新下载完整程序。")
    saved = []
    def check(data):
        if stop.is_set(): raise Paused("已暂停；临时文件会保留。")
        if data.get("status") == "downloading":
            size = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            if size:
                progress({"phase": "download", "received": min(data.get("downloaded_bytes", 0), size),
                          "size": size, "speed": data.get("speed") or 0, "eta": data.get("eta") or 0})
        elif data.get("status") == "finished":
            progress({"phase": "verify", "message": "正在合并或校验…"})
    def post(data):
        if data.get("status") == "finished" and data.get("postprocessor") == "MoveFiles":
            saved.append(data["info_dict"].get("filepath"))
    if height is not None and (not isinstance(height, int) or not 1 <= height <= 4320):
        raise UserError("无效的画质。")
    selector = (f"bv*[ext=mp4][height={height}]+ba[ext=m4a]/b[ext=mp4][height={height}]"
                if height else "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b")
    suffix = f" [{height}p]" if height else " [best]"
    options = {"quiet": True, "noprogress": True, "ignoreconfig": True, "windowsfilenames": True, "noplaylist": True, "ignoreerrors": False,
        "format": selector, "merge_output_format": "mp4",
        "outtmpl": str(destination / ("%(title).100B [%(id)s]" + suffix + ".%(ext)s")),
        "ffmpeg_location": str(ffmpeg), "progress_hooks": [check], "postprocessor_hooks": [post],
        "continuedl": True, "nopart": False, "overwrites": False,
        "socket_timeout": 20, "retries": 3, "no_warnings": True}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            path = Path(saved[-1] if saved and saved[-1] else ydl.prepare_filename(info)).with_suffix(".mp4")
        if stop.is_set(): raise Paused("已暂停；临时文件会保留。")
        if not path.is_file(): raise UserError("下载完成但未找到 MP4，请检查保存目录。")
        meta, preview = inspect_local(path)
        if not meta["duration"]: raise UserError("下载的视频无法读取时长。")
        media = Media(url + "#quality=" + (str(height) if height else "best"), path.stat().st_size, duration=meta["duration"], width=meta["width"],
                      height=meta["height"], title=info.get("title") or path.stem, filename=path.name)
        record = {**vars(media), "path": str(path), "mtime_ns": path.stat().st_mtime_ns,
                  "sha256": None, "finished": time.time()}
        return media, preview, record
    except Paused: raise
    except yt_dlp.utils.DownloadError as e:
        if stop.is_set(): raise Paused("已暂停；临时文件会保留。")
        raise UserError(f"B站下载失败：{str(e)[:200]}") from e
