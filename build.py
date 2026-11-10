"""Build a self-contained Windows EXE; all intermediate files stay in work/."""
import os
from pathlib import Path
import sys
import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent
BUILD = ROOT.parent / "app-build"
sys.path.insert(0, str(ROOT / "vendor"))
os.environ["PYINSTALLER_CONFIG_DIR"] = str(BUILD / "cache")
# Prevent unrelated tools on PATH (for example Poppler's ICU) from being
# mistaken for the Windows/Qt runtime used by this application.
windows = Path(os.environ.get("WINDIR", "C:/Windows"))
os.environ["PATH"] = os.pathsep.join([str(Path(sys.executable).parent),
                                    str(windows / "System32"), str(windows)])
PyInstaller.__main__.run([
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "MatchDownloader",
    "--icon", str(ROOT / "assets/app.ico"),
    "--add-data", str(ROOT / "assets") + ";assets",
    "--add-binary", str(ROOT / "bin/ffmpeg.exe") + ";bin",
    "--collect-all", "yt_dlp",
    "--add-data", str(ROOT / "licenses") + ";licenses",
    "--add-data", str(ROOT / "THIRD_PARTY_NOTICES.md") + ";.",
    "--exclude-module", "numpy", "--exclude-module", "tkinter",
    "--exclude-module", "matplotlib", "--exclude-module", "scipy",
    "--exclude-module", "pandas", "--exclude-module", "PySide6.QtWebEngineCore",
    "--exclude-module", "PySide6.QtQml", "--exclude-module", "PySide6.QtQuick",
    "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "temp"),
    "--specpath", str(BUILD), str(ROOT / "app.py"),
])
