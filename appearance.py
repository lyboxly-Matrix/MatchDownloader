"""Native desktop presentation shared by the main window and dialogs."""
from PySide6.QtCore import Qt, QEvent, QRect
from PySide6.QtGui import QColor, QPainter, QLinearGradient, QPen
from PySide6.QtWidgets import (QApplication, QWidget, QFrame, QLabel, QPushButton,
    QVBoxLayout, QHBoxLayout, QLineEdit, QComboBox, QProgressBar, QSizePolicy)

THEMES = {
    "石墨灰": dict(bg="#202020", panel="#252525", field="#191919", edge="#414141",
        text="#e5e5e5", muted="#aaaaaa", accent="#c2d3e2", deep="#384959", shine="#dbe5ee"),
    "浅色": dict(bg="#f3f3f3", panel="#f3f3f3", field="#ffffff", edge="#c8c8c8",
        text="#242424", muted="#626262", accent="#315f86", deep="#d5e2ed", shine="#315f86"),
    "球场夜绿": dict(bg="#091512", panel="#11241e", field="#091c16", edge="#29453a",
        text="#edf5ef", muted="#9eb5a8", accent="#91e8b0", deep="#236346", shine="#d8ffe6"),
    "曜石黑金": dict(bg="#080909", panel="#171817", field="#0c0d0c", edge="#494234",
        text="#f5f0e5", muted="#b8ae9a", accent="#d8bf86", deep="#685638", shine="#fff7db"),
}


def stylesheet(t):
    return f"""
    QWidget {{ color:{t['text']}; font-family:'Microsoft YaHei UI'; font-size:13px; }}
    QMainWindow, QDialog {{ background:{t['bg']}; }}
    QLabel {{ background:transparent; border:none; }}
    QLabel#brand {{ font-size:16px; font-weight:600; }}
    QLabel#videoTitle {{ font-size:16px; font-weight:600; }}
    QLabel#muted {{ color:{t['muted']}; }}
    QLabel#metric {{ font-size:14px; font-weight:400; }}
    QLabel#badge {{ color:{t['muted']}; background:transparent; padding:0; font-size:12px; }}
    QLabel#status {{ color:{t['text']}; font-size:13px; font-weight:400; }}
    QLabel#status[error="true"] {{ color:#ffb3a1; }}
    QFrame#card {{ background:transparent; border:none; }}
    QFrame#titlebar {{ background:transparent; border:none; }}
    QLineEdit {{ background:{t['field']}; border:1px solid {t['edge']}; border-radius:3px;
        padding:11px 12px; selection-background-color:{t['deep']}; }}
    QLineEdit:focus {{ border-color:{t['accent']}; }}
    QLineEdit:disabled {{ color:{t['muted']}; }}
    QPushButton {{ background:{t['panel']}; border:1px solid {t['edge']}; border-radius:3px;
        padding:10px 16px; font-weight:500; }}
    QPushButton:hover {{ background:{t['deep']}; border-color:{t['accent']}; }}
    QPushButton:pressed {{ background:{t['field']}; }}
    QPushButton:disabled {{ color:{t['muted']}; background:{t['field']}; border-color:{t['edge']}; }}
    QPushButton#primary {{ color:{t['bg']}; border:1px solid {t['shine']}; font-size:13px; font-weight:600;
        background:{t['accent']}; }}
    QPushButton#primary:hover {{ background:{t['shine']}; }}
    QPushButton#primary:pressed {{ background:{t['accent']}; }}
    QPushButton#primary:disabled {{ color:{t['muted']}; background:{t['field']}; border-color:{t['edge']}; }}
    QPushButton#text, QPushButton#window {{ background:transparent; border:none; padding:7px 10px; }}
    QPushButton#text:hover, QPushButton#window:hover {{ background:{t['edge']}; }}
    QPushButton#close {{ background:transparent; border:none; font-size:18px; padding:6px; }}
    QPushButton#close:hover {{ background:#a53c3c; color:white; }}
    QProgressBar {{ background:{t['field']}; border:none; border-radius:3px; }}
    QProgressBar::chunk {{ background:{t['accent']}; border-radius:3px; }}
    QComboBox {{ background:{t['field']}; border:1px solid {t['edge']}; border-radius:3px; padding:8px 12px; }}
    QComboBox::drop-down {{ border:none; width:22px; }}
    QComboBox QAbstractItemView, QListWidget {{ color:{t['text']}; background:{t['panel']};
        border:1px solid {t['edge']}; selection-background-color:{t['deep']}; border-radius:3px; }}
    QListWidget::item {{ padding:15px; border-bottom:1px solid {t['edge']}; }}
    QListWidget::item:selected {{ background:{t['deep']}; }}
    QScrollBar:vertical {{ background:{t['field']}; width:10px; margin:0; }}
    QScrollBar::handle:vertical {{ background:{t['edge']}; min-height:24px; border-radius:3px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
    QToolTip {{ color:{t['text']}; background:{t['panel']}; border:1px solid {t['edge']}; padding:6px; }}
    """


class Backdrop(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme = THEMES["球场夜绿"]

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self.theme['bg']))
        p.setPen(QPen(QColor(self.theme['edge']), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class TitleBar(QFrame):
    def __init__(self, host, title):
        super().__init__(host)
        self.host = host
        self.drag_offset = None
        self.setObjectName('titlebar')
        self.setFixedHeight(55)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 4, 0)
        brand = QLabel(title)
        brand.setObjectName('brand')
        brand.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(brand)
        row.addStretch()
        self.row = row
        self.buttons = []
        actions = [('−', '最小化', host.showMinimized), ('□', '最大化 / 还原', self.toggle),
                   ('×', '关闭', host.close)]
        for text, tip, callback in actions:
            button = QPushButton(text)
            button.setObjectName('close' if text == '×' else 'window')
            button.setAccessibleName(tip)
            button.setToolTip(tip)
            button.setFixedSize(38, 32)
            button.clicked.connect(callback)
            row.addWidget(button)
            self.buttons.append(button)

    def toggle(self):
        self.host.showNormal() if self.host.isMaximized() else self.host.showMaximized()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton: self.toggle()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.host.isMaximized():
                ratio = event.position().x() / max(1, self.width())
                self.host.showNormal()
                self.host.move(int(event.globalPosition().x() - self.host.width() * ratio),
                               int(event.globalPosition().y() - 25))
            self.drag_offset = event.globalPosition().toPoint() - self.host.pos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.host.move(event.globalPosition().toPoint() - self.drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self.drag_offset = None


def frame_event(host, watched, event):
    """Handle frameless edges without relying on a platform modal resize loop."""
    active = getattr(host, '_resize_drag', None)
    if active and event.type() == QEvent.MouseMove:
        edges, origin, initial = active
        delta = event.globalPosition().toPoint() - origin
        r = QRect(initial)
        if edges & Qt.LeftEdge: r.setLeft(min(initial.left() + delta.x(), initial.right() - host.minimumWidth() + 1))
        if edges & Qt.RightEdge: r.setRight(max(initial.right() + delta.x(), initial.left() + host.minimumWidth() - 1))
        if edges & Qt.TopEdge: r.setTop(min(initial.top() + delta.y(), initial.bottom() - host.minimumHeight() + 1))
        if edges & Qt.BottomEdge: r.setBottom(max(initial.bottom() + delta.y(), initial.top() + host.minimumHeight() - 1))
        host.setGeometry(r)
        return True
    if active and event.type() == QEvent.MouseButtonRelease:
        host._resize_drag = None
        host.releaseMouse()
        return True
    if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and not host.isMaximized():
        pos = host.mapFromGlobal(event.globalPosition().toPoint())
        edges = Qt.Edges()
        if pos.x() < 6: edges |= Qt.LeftEdge
        elif pos.x() >= host.width() - 6: edges |= Qt.RightEdge
        if pos.y() < 6: edges |= Qt.TopEdge
        elif pos.y() >= host.height() - 6: edges |= Qt.BottomEdge
        if edges:
            host._resize_drag = (edges, event.globalPosition().toPoint(), host.geometry())
            host.grabMouse()
            return True
    return False


def build_window(w, preview_type, version):
    def text(value, name=None):
        widget = QLabel(value)
        if name: widget.setObjectName(name)
        return widget
    def button(value, callback, name=None):
        b = QPushButton(value)
        if name: b.setObjectName(name)
        b.clicked.connect(callback)
        return b
    w.setWindowFlag(Qt.FramelessWindowHint)
    w.resize(1040, 790)
    w.setMinimumSize(940, 700)
    w.backdrop = Backdrop()
    w.setCentralWidget(w.backdrop)
    outer = QVBoxLayout(w.backdrop)
    outer.setContentsMargins(16, 6, 16, 16)
    outer.setSpacing(12)
    w.titlebar = TitleBar(w, 'Match Downloader')
    w.theme_selector = QComboBox()
    w.theme_selector.setAccessibleName('界面主题')
    w.theme_selector.addItems(THEMES)
    w.theme_selector.setCurrentText(w.store.data.get('theme', '石墨灰') if w.store.data.get('appearance_revision') == 3 else '石墨灰')
    w.theme_selector.hide()
    w.titlebar.row.insertWidget(2, button('记录', w.show_history, 'text'))
    w.titlebar.row.insertWidget(3, button('设置', w.show_settings, 'text'))
    outer.addWidget(w.titlebar)

    row = QHBoxLayout()
    w.link = QLineEdit()
    w.link.setPlaceholderText('粘贴小程序、B站、YouTube 或 MP4 地址')
    w.link.setAccessibleName('视频链接')
    w.link.setMinimumHeight(38)
    w.link.setClearButtonEnabled(True)
    w.link.textChanged.connect(w.input_changed)
    w.link.returnPressed.connect(w.primary_action)
    row.addWidget(w.link, 1)
    w.paste = button('粘贴链接', lambda: w.link.setText(QApplication.clipboard().text().strip()))
    w.paste.setMinimumHeight(38)
    row.addWidget(w.paste)
    outer.addLayout(row)
    w.source_row = QWidget()
    sr = QHBoxLayout(w.source_row)
    sr.setContentsMargins(0, 0, 0, 0)
    sr.addWidget(text('最近播放', 'muted'))
    w.sources = QComboBox()
    w.sources.setAccessibleName('选择缓存中的视频')
    w.sources.currentIndexChanged.connect(w.candidate_selected)
    sr.addWidget(w.sources, 1)
    w.rescan = button('重新扫描', lambda: w.begin_scan(False))
    sr.addWidget(w.rescan)
    w.source_row.hide()
    outer.addWidget(w.source_row)

    w.quality_row = QWidget()
    qr = QHBoxLayout(w.quality_row)
    qr.setContentsMargins(0, 0, 0, 0)
    qr.addWidget(text('画质', 'muted'))
    w.quality = QComboBox()
    w.quality.setAccessibleName('视频画质')
    w.quality.currentIndexChanged.connect(w.quality_changed)
    qr.addWidget(w.quality, 1)
    w.quality_row.hide()
    outer.addWidget(w.quality_row)

    card = QFrame()
    card.setObjectName('card')
    cl = QVBoxLayout(card)
    cl.setContentsMargins(0, 0, 0, 0)
    cl.setSpacing(14)
    heading = QHBoxLayout()
    heading.addWidget(text('预览', 'muted'))
    heading.addStretch()
    w.badge = text('等待识别', 'badge')
    w.badge.setMinimumWidth(125)
    w.badge.setAlignment(Qt.AlignCenter)
    heading.addWidget(w.badge)
    cl.addLayout(heading)
    w.preview = preview_type()
    w.preview.setMinimumHeight(220)
    cl.addWidget(w.preview, 1)
    info = QHBoxLayout()
    details = QVBoxLayout()
    details.setSpacing(4)
    w.title = text('未选择视频', 'videoTitle')
    w.title.setWordWrap(True)
    w.subtitle = text('', 'muted')
    w.subtitle.setWordWrap(True)
    w.subtitle.hide()
    details.addWidget(w.title)
    details.addWidget(w.subtitle)
    info.addLayout(details, 1)
    w.metrics = []
    for caption in ('画质', '时长', '大小'):
        column = QVBoxLayout()
        column.setSpacing(2)
        metric = text('—', 'metric')
        metric.setMinimumWidth(120 if caption == '时长' else 100)
        column.addWidget(metric)
        column.addWidget(text(caption, 'muted'))
        info.addSpacing(14)
        info.addLayout(column)
        w.metrics.append(metric)
    cl.addLayout(info)
    outer.addWidget(card, 1)

    w.file_row = QWidget()
    file_row = QHBoxLayout(w.file_row)
    file_row.setContentsMargins(0, 0, 0, 0)
    file_row.addWidget(text('文件名', 'muted'))
    w.filename = QLineEdit()
    w.filename.setAccessibleName('保存文件名')
    w.filename.setPlaceholderText('识别后自动填写，可自行修改')
    file_row.addWidget(w.filename, 1)
    outer.addWidget(w.file_row)
    save_row = QHBoxLayout()
    save_row.addWidget(text('保存到', 'muted'))
    w.save_path = QLineEdit(w.store.data['save_dir'])
    w.save_path.setAccessibleName('保存目录')
    w.save_path.setReadOnly(True)
    save_row.addWidget(w.save_path, 1)
    w.choose_path = button('更改', w.choose_destination)
    save_row.addWidget(w.choose_path)
    w.open_folder = button('打开文件夹', w.open_destination)
    save_row.addWidget(w.open_folder)
    outer.addLayout(save_row)
    w.progress_bar = QProgressBar()
    w.progress_bar.setAccessibleName('下载进度')
    w.progress_bar.setRange(0, 1000)
    w.progress_bar.setValue(0)
    w.progress_bar.setTextVisible(False)
    w.progress_bar.setFixedHeight(6)
    outer.addWidget(w.progress_bar)
    bottom = QHBoxLayout()
    messages = QVBoxLayout()
    messages.setSpacing(4)
    w.status_label = text('就绪', 'status')
    w.status_label.setWordWrap(True)
    messages.addWidget(w.status_label)
    w.detail_label = text('', 'muted')
    w.detail_label.setWordWrap(True)
    messages.addWidget(w.detail_label)
    w.detail_label.hide()
    bottom.addLayout(messages, 1)
    w.wechat = button('打开微信', w.open_wechat)
    bottom.addWidget(w.wechat)
    w.pause = button('暂停', w.pause_job)
    w.pause.hide()
    bottom.addWidget(w.pause)
    w.primary = button('识别并下载', w.primary_action, 'primary')
    w.primary.setMinimumSize(148, 38)
    bottom.addWidget(w.primary)
    outer.addLayout(bottom)
    w.titlebar.setToolTip(f'我的足球队 · v{version} · 双击顶部可最大化')
    for child in w.findChildren(QWidget): child.installEventFilter(w)
    w.installEventFilter(w)
    def apply_theme(name, persist=True):
        t = THEMES.get(name, THEMES['球场夜绿'])
        w.backdrop.theme = t
        w.backdrop.update()
        w.preview.theme = t
        w.preview.update()
        QApplication.instance().setStyleSheet(stylesheet(t))
        if persist:
            w.store.data['theme'] = name
            w.store.data['appearance_revision'] = 3
            w.store.save()
    apply_theme(w.theme_selector.currentText(), True)
    w.theme_selector.currentTextChanged.connect(apply_theme)
