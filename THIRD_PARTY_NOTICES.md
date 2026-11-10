# 第三方组件

球赛下载器使用以下组件，随附许可证见 `licenses/`。软件不包含微软字体；运行时使用 Windows 已安装的中文字体。

| 组件 | 版本 | 许可证与源代码 |
|---|---|---|
| Python | 3.11.9 | PSF；https://www.python.org/downloads/source/ |
| PySide6 / Qt for Python / Shiboken | 6.11.1 | LGPL-3.0；https://code.qt.io/cgit/pyside/pyside-setup.git/ |
| Qt | 6.11.1 | LGPL-3.0（所用模块）；https://download.qt.io/archive/qt/6.11/6.11.1/submodules/ |
| PyAV | 17.1.0 | BSD-3-Clause；https://github.com/PyAV-Org/PyAV/tree/v17.1.0 |
| FFmpeg（PyAV 动态库） | 以打包库的版本为准 | 随附构建报告声明 LGPL version 3 or later；https://ffmpeg.org/download.html |
| Requests | 2.34.2 | Apache-2.0；https://github.com/psf/requests |
| urllib3 | 2.7.0 | MIT；https://github.com/urllib3/urllib3 |
| certifi | 2026.5.20 | MPL-2.0；https://github.com/certifi/python-certifi |
| charset-normalizer | 3.4.7 | MIT；https://github.com/jawah/charset_normalizer |
| idna | 3.18 | BSD；https://github.com/kjd/idna |
| PyInstaller | 6.20.0 | GPL with bootloader exception；https://github.com/pyinstaller/pyinstaller |

本源码包提供应用源代码、资源、固定依赖和构建脚本。Qt 与 FFmpeg 以动态库形式打包；可通过源代码构建，替换兼容库。允许为调试对 LGPL 库的修改而进行必要的逆向工程。第三方组件保留各自的版权和许可证。

运行 `python build.py` 可重新构建独立 EXE；运行环境使用 Python 3.11 x64。构建结果在源码目录旁的 `app-build/dist/FootballDownloader.exe`。

## B站支持组件

- yt-dlp 2026.10.26：Unlicense，源代码和许可证 https://github.com/yt-dlp/yt-dlp/tree/2026.10.26 。
- FFmpeg 8.1.1 Windows full build：GPL 版本，源代码 https://ffmpeg.org/releases/ ，许可证见 licenses/GPL-3.0.txt 。
