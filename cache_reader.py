"""Read-only discovery of media URLs in WeChat Chromium caches."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import re
import struct
import time
from urllib.parse import urlsplit


@dataclass
class Candidate:
    url: str
    accessed: float
    source: str
    app_match: bool = False


def read_shared(path: Path, limit: int = 32 * 1024 * 1024) -> bytes:
    """Coexist with Chromium's open cache files; never acquire a write handle."""
    if os.name != "nt":
        with path.open("rb") as handle:
            return handle.read(limit)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.ReadFile.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        remaining = min(path.stat().st_size, limit)
        result = bytearray()
        while remaining > 0:
            length = min(1024 * 1024, remaining)
            buffer = ctypes.create_string_buffer(length)
            count = wintypes.DWORD()
            if not kernel.ReadFile(handle, buffer, length, ctypes.byref(count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not count.value:
                break
            result.extend(buffer.raw[:count.value])
            remaining -= count.value
        return bytes(result)
    finally:
        kernel.CloseHandle(handle)


def cache_roots(extra: list[str] | None = None) -> list[Path]:
    roaming = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
    bases = [roaming / "Tencent/xwechat/radium", roaming / "Tencent/WeChat"]
    result = []
    # Deliberately inspect only the WeChat cache layout, never the whole disk.
    patterns = ["web/profiles/*/Cache/Cache_Data", "web/profiles/*/Cache",
                "Cache/Cache_Data", "Cache", "Cache_Data"]
    for base in bases + [Path(p).expanduser() for p in extra or []]:
        if (base / "data_1").is_file():
            result.append(base)
        for pattern in patterns:
            try:
                result.extend(p for p in base.glob(pattern) if (p / "data_1").is_file())
            except OSError:
                pass
    return list(dict.fromkeys(p.resolve() for p in result))


def windows_time(value: int) -> float:
    value = value / 1_000_000 - 11_644_473_600
    return value if 1_577_836_800 < value < time.time() + 86400 else 0


def scan_cache(extra: list[str] | None = None) -> tuple[list[Candidate], list[str]]:
    found: dict[str, Candidate] = {}
    issues = []
    roots = cache_roots(extra)
    for folder in roots:
        buffers = {}

        def block(address: int, length: int) -> bytes:
            if not address & 0x80000000 or length <= 0 or length > 65536:
                return b""
            kind = (address >> 28) & 7
            if kind == 0:
                return read_shared(folder / f"f_{address & 0x0fffffff:06x}", length)
            unit = {1: 36, 2: 256, 3: 1024, 4: 4096}.get(kind)
            if not unit:
                return b""
            number = (address >> 16) & 255
            if number not in buffers:
                buffers[number] = read_shared(folder / f"data_{number}")
            start = 8192 + (address & 65535) * unit
            return buffers[number][start:start + length]

        try:
            data = read_shared(folder / "data_1")
            buffers[1] = data
            if len(data) < 8192 or struct.unpack_from("<I", data)[0] != 0xC104CAC3:
                issues.append(f"缓存格式暂不支持：{folder}")
                continue
            for offset in range(8192, len(data) - 96, 256):
                state = struct.unpack_from("<i", data, offset + 20)[0]
                key_length, key_address = struct.unpack_from("<iI", data, offset + 32)
                flags = struct.unpack_from("<I", data, offset + 72)[0]
                if state != 0 or flags & 2 or not 1 <= key_length <= 8192:
                    continue
                try:
                    key_bytes = (block(key_address, key_length) if key_address else
                                 data[offset + 96:offset + 96 + min(key_length, 927)])
                    key = key_bytes.decode("utf-8", "replace")
                    if key.startswith(("Range_", "Sparse_")):
                        continue
                    # A Chromium key can contain an isolation-key URL before the media URL.
                    urls = re.findall(r'https?://[^\x00-\x20"<>]+', key)
                    media_urls = [u for u in urls if re.search(r"\.mp4(?:\?|$)", u, re.I)]
                    # Isolated keys sometimes concatenate URLs with whitespace/punctuation.
                    if not media_urls:
                        media_urls = re.findall(r'https?://[^\x00-\x20"<>]*?\.mp4(?:\?[^\x00-\x20"<>]*)?', key)
                    if not media_urls:
                        continue
                    ranking = block(struct.unpack_from("<I", data, offset + 8)[0], 36)
                    accessed = windows_time(struct.unpack_from("<Q", ranking)[0]) if len(ranking) >= 8 else 0
                    created = windows_time(struct.unpack_from("<Q", data, offset + 24)[0])
                    accessed = max(accessed, created)
                    for url in media_urls:
                        # Keep query strings intact, including expiring media signatures.
                        if url.count("http") != 1:
                            url = url[url.rfind("https://"):] if "https://" in url else url
                        host = (urlsplit(url).hostname or "").lower()
                        app_match = "wxe0625314f2bcfa0e" in key
                        if not app_match and not host.endswith((".vod-qcloud.com", ".myqcloud.com")):
                            continue
                        candidate = Candidate(url, accessed, str(folder), app_match)
                        if url not in found or candidate.accessed > found[url].accessed:
                            found[url] = candidate
                except (OSError, ValueError, struct.error):
                    continue
        except OSError as error:
            issues.append(f"读取缓存失败：{folder}（{error.strerror or str(error)}）")
    if not roots:
        issues.append("没有找到电脑版微信缓存。请先打开小程序播放，或在设置中指定缓存目录。")
    return sorted(found.values(), key=lambda c: (c.app_match, c.accessed), reverse=True)[:30], issues
