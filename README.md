# Match Downloader

Windows 桌面比赛视频下载器（原“球赛下载器”）。

## 使用

从 Releases 下载 MatchDownloader.exe，双击运行。粘贴“我的足球队”小程序链接、B站、YouTube 视频地址或可访问的 MP4 地址。

新链接首次需在电脑版微信播放几秒，再选择预览并确认下载。支持分段下载、暂停续传、已有文件识别和下载记录。仅支持可访问且支持 Range 的 MP4，不支持任意小程序口令解析、HLS 或 DRM。

原用户将新 EXE 放在旧程序目录即可。保留“球赛下载器数据”和视频目录：为兼容原有记录，数据目录名不变。移动程序后可在界面更改保存位置；旧历史中的绝对路径不会自动迁移。

## 构建

Python 3.11 x64，Windows：

```powershell
python -m pip install -r requirements.txt
python build.py
```

构建前请将 Windows x64 的 ffmpeg.exe 放入 bin/。发布版已内置合并组件。输出：源码目录旁的 app-build/dist/MatchDownloader.exe。

B站和 YouTube 链接识别后会列出当前可访问的画质，可选自动最佳或具体分辨率。画质和内容可用性取决于平台及登录状态；当前不读取浏览器登录信息。不同画质分别保存，避免覆盖或误判已有文件。

针对下载逻辑的测试：`python -m unittest discover -s tests -v`。

源码不含个人比赛链接、视频、下载记录或凭据。第三方许可证见 licenses/ 与 THIRD_PARTY_NOTICES.md。
