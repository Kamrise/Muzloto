import os
import sys
import json
from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QFileDialog, QLabel, QSlider, QMessageBox,
    QToolButton, QDialog, QSizePolicy, QGridLayout,
    QStackedWidget, QColorDialog, QFrame, QScrollArea
)

import vlc


# =============================================================================
# Paths / Utils
# =============================================================================
def resource_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def ensure_vlc_env():
    base = resource_dir()
    plugins = os.path.join(base, "plugins")
    if os.path.isdir(plugins):
        os.environ["VLC_PLUGIN_PATH"] = plugins


def settings_path() -> str:
    return os.path.join(resource_dir(), "settings.json")


def is_image_file(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp")


def compact_path(p: str, max_len: int = 52) -> str:
    if not p:
        return ""
    return p if len(p) <= max_len else (p[: max_len - 3] + "...")


MEDIA_FILTER_SCENE = "Media (*.mp4 *.mkv *.avi *.mov *.mp3 *.wav *.flac *.m4a *.png *.jpg *.jpeg *.bmp *.webp);;All files (*.*)"
MEDIA_FILTER_BG = "Media (*.mp4 *.mkv *.avi *.mov *.png *.jpg *.jpeg *.bmp *.webp);;All files (*.*)"
MEDIA_FILTER_NUMBER = "Media (*.mp4 *.mkv *.avi *.mov *.png *.jpg *.jpeg *.bmp *.webp);;All files (*.*)"


def pick_file(parent, title: str, file_filter: str) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, title, "", file_filter)
    return path or ""


# =============================================================================
# Settings Store (JSON)
# =============================================================================
DEFAULT_SETTINGS = {
    "field": {
        "count": 60,
        "bg_color": "#4a4a4a",
        "text_color": "#ffffff",
        "called_bg": "#2e7d32",
        "called_text": "#ffffff",
    },
    "state": {"called_numbers": [], "history": []},
    "media": {
        "scenes": {
            "promo": "",
            "intro": "",
            "opening": "",
            "rules": "",
            "sponsors": "",
            "break": "",
            "bingo": "",
            "final": ""
        },
        "field_bg": "",
        "numbers": {}
    }
}


class SettingsStore:
    def __init__(self):
        self.data = self._load()

    @staticmethod
    def _deep_merge(dst: dict, src: dict):
        for k, v in src.items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                SettingsStore._deep_merge(dst[k], v)
            else:
                dst[k] = v

    def _load(self) -> dict:
        if not os.path.exists(settings_path()):
            return json.loads(json.dumps(DEFAULT_SETTINGS))
        try:
            with open(settings_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return json.loads(json.dumps(DEFAULT_SETTINGS))
        merged = json.loads(json.dumps(DEFAULT_SETTINGS))
        self._deep_merge(merged, data)
        return merged

    def save(self):
        try:
            with open(settings_path(), "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass


# =============================================================================
# Game field widgets (responsive tiles)
# =============================================================================
class BarrelTile(QFrame):
    clicked = Signal(int)

    def __init__(self, number: int, parent=None):
        super().__init__(parent)
        self.number = number
        self._interactive = True

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignCenter)

        self.lbl = QLabel(str(number))
        self.lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lbl)

    def set_interactive(self, enabled: bool):
        self._interactive = enabled
        self.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        if self._interactive and event.button() == Qt.LeftButton:
            self.clicked.emit(self.number)
        super().mousePressEvent(event)


class GameFieldWidget(QWidget):
    toggled = Signal(int, bool)  # number, is_called

    def __init__(self, parent=None, interactive: bool = False, show_title: bool = True):
        super().__init__(parent)
        self.interactive = interactive

        self.count = 60
        self.bg_color = QColor("#4a4a4a")
        self.text_color = QColor("#ffffff")
        self.called_bg = QColor("#2e7d32")
        self.called_text = QColor("#ffffff")

        self.called_set: set[int] = set()
        self.history: list[int] = []

        self._rows = 10
        self._cols = 6

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)
        self._root = root

        self.lbl_title = QLabel("Игровое поле")
        self.lbl_title.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.lbl_title.setVisible(show_title)
        root.addWidget(self.lbl_title)

        self.grid_wrap = QWidget()
        self.grid = QGridLayout(self.grid_wrap)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        root.addWidget(self.grid_wrap, 1)

        self.tiles: dict[int, BarrelTile] = {}
        self.build_grid()

    def set_compact_margins(self):
        self._root.setContentsMargins(6, 6, 6, 6)

    def set_settings(self, count: int, bg: QColor, fg: QColor, called_bg: QColor | None = None, called_fg: QColor | None = None):
        self.count = int(count)
        self.bg_color = QColor(bg)
        self.text_color = QColor(fg)
        if called_bg is not None:
            self.called_bg = QColor(called_bg)
        if called_fg is not None:
            self.called_text = QColor(called_fg)
        self.build_grid()
        self.apply_state_to_tiles()

    def set_state(self, called_numbers: list[int], history: list[int]):
        self.called_set = set(int(x) for x in called_numbers)
        self.history = [int(x) for x in history]
        self.apply_state_to_tiles()

    def clear_grid(self):
        self.tiles.clear()
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

    def build_grid(self):
        """
        Исправление: защита от дублей (например "60" два раза).
        Даже если где-то будет ошибка пересчёта cols/rows — второй раз номер не создадим.
        """
        self.clear_grid()

        self._rows = 10
        self._cols = max(1, self.count // 10)
        self.lbl_title.setText(f"Игровое поле ({self.count})")

        created: set[int] = set()

        for r in range(self._rows):
            for c in range(self._cols):
                n = (r + 1) + (c * 10)
                if n > self.count:
                    continue
                if n in created:         # <-- ключевое: убираем дубль
                    continue
                created.add(n)

                tile = BarrelTile(n)
                tile.set_interactive(self.interactive)
                tile.clicked.connect(self._on_tile_clicked)

                self.tiles[n] = tile
                self.grid.addWidget(tile, r, c)

        self._apply_responsive_sizes()
        self.apply_state_to_tiles()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_responsive_sizes()

    def _calc_tile_size(self) -> tuple[int, int]:
        wrap_w = max(1, self.grid_wrap.width())
        wrap_h = max(1, self.grid_wrap.height())

        cols, rows = self._cols, self._rows
        hsp, vsp = self.grid.horizontalSpacing(), self.grid.verticalSpacing()

        avail_w = max(1, wrap_w - (cols - 1) * hsp)
        avail_h = max(1, wrap_h - (rows - 1) * vsp)

        tile = max(18, min(avail_w // cols, avail_h // rows))
        tile = max(26, min(tile, 92))
        font = max(10, min(30, int(tile * 0.38)))
        return tile, font

    def _tile_style(self, is_called: bool, font_size: int) -> str:
        bg = self.called_bg.name() if is_called else self.bg_color.name()
        fg = self.called_text.name() if is_called else self.text_color.name()
        radius = max(8, int(font_size * 0.7))
        return f"""
            QFrame {{
                background: {bg};
                border: 1px solid rgba(255,255,255,0.18);
                border-radius: {radius}px;
            }}
            QLabel {{
                color: {fg};
                font-size: {font_size}px;
                font-weight: 800;
            }}
        """

    def _apply_responsive_sizes(self):
        if not self.tiles:
            return
        tile, font = self._calc_tile_size()
        for n, t in self.tiles.items():
            t.setMinimumSize(tile, tile)
            t.setMaximumSize(tile, tile)
            t.setStyleSheet(self._tile_style(n in self.called_set, font))

    def apply_state_to_tiles(self):
        if not self.tiles:
            return
        tile, font = self._calc_tile_size()
        for n, t in self.tiles.items():
            t.setMinimumSize(tile, tile)
            t.setMaximumSize(tile, tile)
            t.setStyleSheet(self._tile_style(n in self.called_set, font))

    def _on_tile_clicked(self, number: int):
        if number in self.called_set:
            self.called_set.remove(number)
            self.history = [x for x in self.history if x != number]
            self.apply_state_to_tiles()
            self.toggled.emit(number, False)
        else:
            self.called_set.add(number)
            self.history.append(number)
            self.apply_state_to_tiles()
            self.toggled.emit(number, True)


# =============================================================================
# Settings: Number-media grid (responsive) — FIX: no duplicate 60
# =============================================================================
class NumberMediaGrid(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.count = 60
        self.assigned: dict[str, str] = {}
        self.pick_callback = None

        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(12, 12, 12, 12)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)

        self._rows = 10
        self._cols = 6
        self.cells: dict[int, tuple[QPushButton, QLabel]] = {}

    def set_data(self, count: int, assigned: dict, pick_callback):
        self.count = int(count)
        self.assigned = assigned or {}
        self.pick_callback = pick_callback
        self._cols = max(1, self.count // 10)
        self._rebuild()

    def _clear(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        self.cells.clear()

    def _rebuild(self):
        """
        Исправление: защита от дублей (например "60" два раза)
        """
        self._clear()

        created: set[int] = set()

        for r in range(self._rows):
            for c in range(self._cols):
                n = (r + 1) + (c * 10)
                if n > self.count:
                    continue
                if n in created:   # <-- ключевое: убираем дубль
                    continue
                created.add(n)

                cell = QWidget()
                v = QVBoxLayout(cell)
                v.setContentsMargins(0, 0, 0, 0)
                v.setSpacing(6)

                btn = QPushButton(str(n))
                btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                btn.clicked.connect(lambda checked=False, num=n: self.pick_callback and self.pick_callback(num))

                lbl = QLabel("")
                lbl.setStyleSheet("font-size: 12px; opacity: 0.95;")
                lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)

                path = (self.assigned.get(str(n), "") or "").strip()
                lbl.setText(compact_path(path, 28))
                lbl.setToolTip(path)

                v.addWidget(btn)
                v.addWidget(lbl)

                self.cells[n] = (btn, lbl)
                self.grid.addWidget(cell, r, c)

        self._apply_responsive()

    def update_number(self, number: int, path: str):
        if number not in self.cells:
            return
        _, lbl = self.cells[number]
        lbl.setText(compact_path(path, 28))
        lbl.setToolTip(path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_responsive()

    def _apply_responsive(self):
        if not self.cells:
            return

        w = max(1, self.width())
        h = max(1, self.height())
        cols, rows = self._cols, self._rows
        hsp, vsp = self.grid.horizontalSpacing(), self.grid.verticalSpacing()

        avail_w = max(1, w - (cols - 1) * hsp - 24)
        avail_h = max(1, h - (rows - 1) * vsp - 24)

        tile = max(42, min(avail_w // cols, avail_h // rows))
        tile = min(tile, 150)
        font_btn = max(12, min(24, int(tile * 0.22)))

        for _, (btn, _) in self.cells.items():
            btn.setMinimumHeight(tile)
            btn.setStyleSheet(f"font-size:{font_btn}px; font-weight:700; padding:10px; border-radius:14px;")


# =============================================================================
# Video Window (Monitor 2)
# =============================================================================
class VideoWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VIDEO (Monitor 2)")

        self._current_pixmap: QPixmap | None = None
        self._bg_pixmap: QPixmap | None = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        # Page 0: VLC video
        self.video_page = QWidget()
        vlay = QVBoxLayout(self.video_page)
        vlay.setContentsMargins(0, 0, 0, 0)
        self.video_frame = QWidget()
        self.video_frame.setAttribute(Qt.WA_NativeWindow, True)
        self.video_frame.setAttribute(Qt.WA_DontCreateNativeAncestors, True)
        self.video_frame.setStyleSheet("background:black;")
        vlay.addWidget(self.video_frame)
        self.stack.addWidget(self.video_page)

        # Page 1: Field (left 3/4) + empty right
        self.field_page = QWidget()
        outer = QHBoxLayout(self.field_page)
        outer.setContentsMargins(40, 40, 40, 40)
        outer.setSpacing(30)

        self.field_left = QWidget()
        left_grid = QGridLayout(self.field_left)
        left_grid.setContentsMargins(0, 0, 0, 0)
        left_grid.setSpacing(0)

        self.field_bg_image = QLabel()
        self.field_bg_image.setAlignment(Qt.AlignCenter)
        self.field_bg_image.setStyleSheet("background:#111111; border-radius:18px;")
        left_grid.addWidget(self.field_bg_image, 0, 0)

        self.field_bg_vlc = QWidget()
        self.field_bg_vlc.setAttribute(Qt.WA_NativeWindow, True)
        self.field_bg_vlc.setAttribute(Qt.WA_DontCreateNativeAncestors, True)
        self.field_bg_vlc.setStyleSheet("background:#111111; border-radius:18px;")
        self.field_bg_vlc.hide()
        left_grid.addWidget(self.field_bg_vlc, 0, 0)

        self.field_widget = GameFieldWidget(interactive=False, show_title=False)
        self.field_widget.setStyleSheet("background:transparent;")
        left_grid.addWidget(self.field_widget, 0, 0)

        self.field_right = QWidget()
        outer.addWidget(self.field_left, 3)
        outer.addWidget(self.field_right, 1)

        self.stack.addWidget(self.field_page)

        # Page 2: Image
        self.image_page = QWidget()
        ilay = QVBoxLayout(self.image_page)
        ilay.setContentsMargins(0, 0, 0, 0)
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet("background:black;")
        ilay.addWidget(self.image_label)
        self.stack.addWidget(self.image_page)

        self.stack.setCurrentIndex(0)

    def move_to_screen(self, screen):
        geo = screen.geometry()
        self.setGeometry(geo)
        self.showFullScreen()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.stack.currentIndex() == 2 and self._current_pixmap is not None:
            self._apply_pixmap_scaled()
        if self._bg_pixmap is not None:
            self._apply_bg_pixmap_scaled()

    def video_win_id(self) -> int:
        return int(self.video_frame.winId())

    def field_bg_win_id(self) -> int:
        return int(self.field_bg_vlc.winId())

    def show_video(self):
        self.stack.setCurrentIndex(0)

    def show_game_field(self):
        self.stack.setCurrentIndex(1)

    def show_image(self, path: str):
        pm = QPixmap(path)
        self._current_pixmap = pm if not pm.isNull() else None
        self._apply_pixmap_scaled()
        self.stack.setCurrentIndex(2)

    def _apply_pixmap_scaled(self):
        if self._current_pixmap is None:
            self.image_label.clear()
            return
        scaled = self._current_pixmap.scaled(self.image_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.image_label.setPixmap(scaled)

    def set_field_background_image(self, path: str | None):
        if path and os.path.exists(path) and is_image_file(path):
            pm = QPixmap(path)
            self._bg_pixmap = pm if not pm.isNull() else None
        else:
            self._bg_pixmap = None
        self._apply_bg_pixmap_scaled()

    def _apply_bg_pixmap_scaled(self):
        if self._bg_pixmap is None:
            self.field_bg_image.setPixmap(QPixmap())
            return
        scaled = self._bg_pixmap.scaled(self.field_bg_image.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        self.field_bg_image.setPixmap(scaled)

    def show_field_bg_video_frame(self, enabled: bool):
        self.field_bg_vlc.setVisible(enabled)

    def set_game_field_settings(self, count: int, bg: QColor, fg: QColor, called_bg: QColor, called_fg: QColor):
        self.field_widget.set_settings(count, bg, fg, called_bg, called_fg)

    def set_game_field_state(self, called_numbers: list[int], history: list[int]):
        self.field_widget.set_state(called_numbers, history)


# =============================================================================
# Settings Dialog
# =============================================================================
SCENE_UPLOADS = [
    ("promo", "Загрузка Промо"),
    ("intro", "Загрузка Заставки"),
    ("opening", "Загрузка Открытие"),
    ("rules", "Загрузка Правила Игры"),
    ("sponsors", "Загрузка Спонсоры"),
    ("break", "Загрузка Перерыва"),
    ("bingo", "Загрузка Бинго"),
    ("final", "Загрузка Финал"),
]


class SettingsDialog(QDialog):
    def __init__(self, parent, initial_settings: dict, on_save_field_settings, on_save_media_settings):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.setModal(True)

        # УВЕЛИЧИЛ ОКНО, как просил
        self.resize(1240, 860)

        self.on_save_field_settings = on_save_field_settings
        self.on_save_media_settings = on_save_media_settings
        self.local = json.loads(json.dumps(initial_settings))  # local copy

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_main_page())
        self.stack.addWidget(self._build_field_page())
        self.stack.addWidget(self._build_video_page())

        self.apply_styles()

    def apply_styles(self):
        self.setStyleSheet("""
            QDialog { background:#3a3a3a; }
            QLabel { color:#ffffff; }
            QPushButton {
                background:#4a4a4a; color:#ffffff;
                border:1px solid #5a5a5a;
                border-radius:14px;
                padding:12px 16px;
                font-size:14px;
            }
            QPushButton:hover { background:#5a5a5a; }
            QPushButton:pressed { background:#2f2f2f; }
            QScrollArea { border:1px solid #5a5a5a; border-radius:12px; background:#2f2f2f; }
        """)

    # ---------------- Main page
    def _build_main_page(self) -> QWidget:
        page = QWidget()
        p = QVBoxLayout(page)
        p.setSpacing(12)

        hdr = QLabel("Настройки")
        hdr.setStyleSheet("font-size:18px; font-weight:700;")
        p.addWidget(hdr)

        row = QHBoxLayout()
        row.setSpacing(12)

        btn_field = QPushButton("Игровое поле")
        btn_video = QPushButton("Видео наполнение")

        btn_field.clicked.connect(lambda: self.stack.setCurrentIndex(1))
        btn_video.clicked.connect(lambda: self.stack.setCurrentIndex(2))

        row.addWidget(btn_field)
        row.addWidget(btn_video)
        row.addStretch(1)

        p.addLayout(row)
        p.addStretch(1)
        return page

    # ---------------- Field page
    def _build_field_page(self) -> QWidget:
        page = QWidget()
        p = QVBoxLayout(page)
        p.setSpacing(12)

        top = QHBoxLayout()
        btn_back = QPushButton("← Назад")
        btn_back.setFixedWidth(110)
        btn_back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        title = QLabel("Игровое поле — настройка")
        title.setStyleSheet("font-size:16px; font-weight:700;")
        top.addWidget(btn_back)
        top.addWidget(title)
        top.addStretch(1)
        p.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(14)
        p.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(10)
        body.addLayout(left, 0)

        btn_60 = QPushButton("Поле 60 бочонков")
        btn_90 = QPushButton("Поле 90 бочонков")
        btn_bg = QPushButton("Цвет фон бочонка")
        btn_fg = QPushButton("Цвет цифр бочонка")
        btn_save = QPushButton("Сохранить")

        left.addWidget(btn_60)
        left.addWidget(btn_90)
        left.addSpacing(8)
        left.addWidget(btn_bg)
        left.addWidget(btn_fg)
        left.addStretch(1)
        left.addWidget(btn_save)

        self.preview_field = GameFieldWidget(interactive=False, show_title=True)
        body.addWidget(self.preview_field, 1)

        def refresh_preview():
            f = self.local["field"]
            self.preview_field.set_settings(
                int(f["count"]),
                QColor(f["bg_color"]),
                QColor(f["text_color"]),
                QColor(f.get("called_bg", "#2e7d32")),
                QColor(f.get("called_text", "#ffffff"))
            )

        def set_count(v: int):
            self.local["field"]["count"] = int(v)
            refresh_preview()

        def pick_bg():
            c = QColorDialog.getColor(QColor(self.local["field"]["bg_color"]), self, "Цвет фон бочонка")
            if c.isValid():
                self.local["field"]["bg_color"] = c.name()
                refresh_preview()

        def pick_fg():
            c = QColorDialog.getColor(QColor(self.local["field"]["text_color"]), self, "Цвет цифр бочонка")
            if c.isValid():
                self.local["field"]["text_color"] = c.name()
                refresh_preview()

        def save_field():
            f = self.local["field"]
            self.on_save_field_settings(
                int(f["count"]),
                QColor(f["bg_color"]),
                QColor(f["text_color"]),
                QColor(f.get("called_bg", "#2e7d32")),
                QColor(f.get("called_text", "#ffffff"))
            )
            QMessageBox.information(self, "Сохранено", "Настройки игрового поля сохранены (settings.json).")
            self.stack.setCurrentIndex(0)

        btn_60.clicked.connect(lambda: set_count(60))
        btn_90.clicked.connect(lambda: set_count(90))
        btn_bg.clicked.connect(pick_bg)
        btn_fg.clicked.connect(pick_fg)
        btn_save.clicked.connect(save_field)

        refresh_preview()
        return page

    # ---------------- Video content page
    def _build_video_page(self) -> QWidget:
        page = QWidget()
        p = QVBoxLayout(page)
        p.setSpacing(12)

        top = QHBoxLayout()
        btn_back = QPushButton("← Назад")
        btn_back.setFixedWidth(110)
        btn_back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        title = QLabel("Видео наполнение — настройка")
        title.setStyleSheet("font-size:16px; font-weight:700;")
        top.addWidget(btn_back)
        top.addWidget(title)
        top.addStretch(1)
        p.addLayout(top)

        # Upload rows
        rows_wrap = QWidget()
        rows = QGridLayout(rows_wrap)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setHorizontalSpacing(10)
        rows.setVerticalSpacing(10)

        self._scene_labels: dict[str, QLabel] = {}

        def add_row(r: int, key: str, btn_text: str):
            btn = QPushButton(btn_text)
            lbl = QLabel("")
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            rows.addWidget(btn, r, 0)
            rows.addWidget(lbl, r, 1)
            self._scene_labels[key] = lbl

            def act():
                path = pick_file(self, "Выберите файл (видео или фото)", MEDIA_FILTER_SCENE)
                if path:
                    self.local["media"]["scenes"][key] = path
                    self._refresh_media_labels()
            btn.clicked.connect(act)

        for i, (key, btn_text) in enumerate(SCENE_UPLOADS):
            add_row(i, key, btn_text)

        btn_bg = QPushButton("Загрузка фона Игровое Поле")
        self.lbl_field_bg = QLabel("")
        self.lbl_field_bg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rows.addWidget(btn_bg, len(SCENE_UPLOADS), 0)
        rows.addWidget(self.lbl_field_bg, len(SCENE_UPLOADS), 1)

        def pick_field_bg():
            path = pick_file(self, "Выберите фон (видео или фото)", MEDIA_FILTER_BG)
            if path:
                self.local["media"]["field_bg"] = path
                self._refresh_media_labels()
        btn_bg.clicked.connect(pick_field_bg)

        p.addWidget(rows_wrap)

        # Save button
        save_row = QHBoxLayout()
        save_row.addStretch(1)
        btn_save = QPushButton("Сохранить")
        save_row.addWidget(btn_save)
        p.addLayout(save_row)

        def save_media():
            self.on_save_media_settings(self.local["media"])
            QMessageBox.information(self, "Сохранено", "Видео наполнение сохранено (settings.json).")
            self.stack.setCurrentIndex(0)
        btn_save.clicked.connect(save_media)

        # Number grid
        hdr = QLabel("Привязка файлов к номерам (для игрового поля)")
        hdr.setStyleSheet("font-size:14px; font-weight:700; margin-top:6px;")
        p.addWidget(hdr)

        self.lbl_choose_field = QLabel("")
        p.addWidget(self.lbl_choose_field)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)

        # СДЕЛАЛ ЗОНУ МАТРИЦЫ “ДЛИННЕЕ” (выше)
        self.scroll.setMinimumHeight(520)

        p.addWidget(self.scroll, 1)

        self.num_grid = NumberMediaGrid()
        self.scroll.setWidget(self.num_grid)

        self._refresh_media_labels()
        self._rebuild_number_grid()

        return page

    def _refresh_media_labels(self):
        scenes = self.local["media"]["scenes"]
        for k, lbl in self._scene_labels.items():
            path = (scenes.get(k, "") or "").strip()
            lbl.setText(compact_path(path))
            lbl.setToolTip(path)

        bgp = (self.local["media"].get("field_bg", "") or "").strip()
        self.lbl_field_bg.setText(compact_path(bgp))
        self.lbl_field_bg.setToolTip(bgp)

    def _rebuild_number_grid(self):
        count = int(self.local["field"]["count"])
        if count not in (60, 90):
            self.lbl_choose_field.setText("Выберите игровое поле")
            self.scroll.hide()
            return

        self.lbl_choose_field.setText("")
        self.scroll.show()
        assigned = self.local["media"].get("numbers", {}) or {}

        def pick(num: int):
            path = pick_file(self, f"Файл для номера {num} (видео или фото)", MEDIA_FILTER_NUMBER)
            if path:
                self.local["media"].setdefault("numbers", {})
                self.local["media"]["numbers"][str(num)] = path
                self.num_grid.update_number(num, path)

        self.num_grid.set_data(count, assigned, pick)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_media_labels()
        self._rebuild_number_grid()


# =============================================================================
# Control Window
# =============================================================================
@dataclass
class Scene:
    key: str
    title: str


class ControlWindow(QMainWindow):
    def __init__(self, video_window: VideoWindow):
        super().__init__()
        self.setWindowTitle("CONTROL (Monitor 1)")
        self.video_window = video_window

        ensure_vlc_env()

        self.store = SettingsStore()
        self.data = self.store.data

        self._load_field_settings()
        self._load_state()
        self._load_media()

        # VLC
        self.vlc_instance = vlc.Instance()
        self.player_main = self.vlc_instance.media_player_new()
        self.player_preview = self.vlc_instance.media_player_new()
        self.player_preview.audio_set_mute(True)

        self.player_field_bg = self.vlc_instance.media_player_new()
        self.player_field_bg.audio_set_mute(True)

        # clip return
        self.clip_watch_timer = QTimer(self)
        self.clip_watch_timer.setInterval(200)
        self.clip_watch_timer.timeout.connect(self._clip_watch_tick)
        self._return_to_field_after_clip = False
        self._pending_mark_number: int | None = None

        self._build_ui()
        self._apply_styles()
        self._bind_outputs()

        self._apply_field_settings_to_output()
        self._apply_field_background_to_output()
        self.video_window.set_game_field_state(self.called_numbers, self.history)

        self._update_preview_size()

    def _load_field_settings(self):
        f = self.data["field"]
        self.field_count = int(f["count"])
        self.field_bg = QColor(f["bg_color"])
        self.field_fg = QColor(f["text_color"])
        self.called_bg = QColor(f.get("called_bg", "#2e7d32"))
        self.called_fg = QColor(f.get("called_text", "#ffffff"))

    def _load_state(self):
        st = self.data.get("state", {})
        self.called_numbers = [int(x) for x in st.get("called_numbers", [])]
        self.history = [int(x) for x in st.get("history", [])]

    def _load_media(self):
        m = self.data.get("media", DEFAULT_SETTINGS["media"])
        self.scene_media = m.get("scenes", {})
        self.field_bg_media = (m.get("field_bg", "") or "").strip()
        self.number_media = m.get("numbers", {}) or {}

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(10)
        root.addLayout(top)

        self.preview_stack = QStackedWidget()
        self.preview_stack.setObjectName("PreviewFrame")
        self.preview_stack.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.preview_vlc = QWidget()
        self.preview_vlc.setAttribute(Qt.WA_NativeWindow, True)
        self.preview_vlc.setAttribute(Qt.WA_DontCreateNativeAncestors, True)
        self.preview_stack.addWidget(self.preview_vlc)

        self.preview_field = GameFieldWidget(interactive=True, show_title=False)
        self.preview_field.set_compact_margins()
        self.preview_field.set_settings(self.field_count, self.field_bg, self.field_fg, self.called_bg, self.called_fg)
        self.preview_field.set_state(self.called_numbers, self.history)
        self.preview_field.toggled.connect(self.on_field_toggled)
        self.preview_stack.addWidget(self.preview_field)

        self.preview_stack.setCurrentIndex(0)
        top.addWidget(self.preview_stack, 0, Qt.AlignLeft | Qt.AlignTop)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top.addWidget(spacer)

        self.btn_settings = QToolButton()
        self.btn_settings.setText("⚙")
        self.btn_settings.setFixedSize(38, 38)
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.open_settings)
        top.addWidget(self.btn_settings, 0, Qt.AlignRight | Qt.AlignTop)

        self.status = QLabel("Готово.")
        root.addWidget(self.status)

        self.history_label = QLabel("")
        root.addWidget(self.history_label)
        self.refresh_history_label()

        self.scenes = [
            Scene("promo", "Видео Промо"),
            Scene("intro", "Заставка"),
            Scene("opening", "Открытие"),
            Scene("rules", "Правила Игры"),
            Scene("sponsors", "Спонсоры"),
            Scene("field", "Игровое Поле"),
            Scene("break", "Перерыв"),
            Scene("bingo", "Бинго"),
            Scene("final", "Финал"),
        ]

        grid_wrap = QWidget()
        grid = QGridLayout(grid_wrap)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(10)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        self.scene_buttons: dict[str, QPushButton] = {}
        for i, sc in enumerate(self.scenes):
            b = QPushButton(sc.title)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, k=sc.key: self.play_scene(k))
            self.scene_buttons[sc.key] = b
            (row1 if i < 5 else row2).addWidget(b)

        grid.addLayout(row1, 0, 0)
        grid.addLayout(row2, 1, 0)
        root.addWidget(grid_wrap)

        transport = QHBoxLayout()
        transport.setSpacing(10)
        root.addLayout(transport)

        self.btn_play = QPushButton("Play")
        self.btn_pause = QPushButton("Pause")
        self.btn_fs = QPushButton("FullScreen (видео)")

        self.btn_play.clicked.connect(self.play_last_or_prompt)
        self.btn_pause.clicked.connect(self.pause)
        self.btn_fs.clicked.connect(self.toggle_video_fullscreen)

        transport.addWidget(self.btn_play)
        transport.addWidget(self.btn_pause)
        transport.addWidget(self.btn_fs)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        root.addLayout(controls)

        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.valueChanged.connect(self.on_volume)

        self.position = QSlider(Qt.Horizontal)
        self.position.setRange(0, 1000)
        self.position.sliderMoved.connect(self.on_seek)

        controls.addWidget(QLabel("Громкость:"))
        controls.addWidget(self.volume, 1)
        controls.addWidget(QLabel("Позиция:"))
        controls.addWidget(self.position, 2)

        self.timer_ui = QTimer(self)
        self.timer_ui.setInterval(250)
        self.timer_ui.timeout.connect(self.sync_ui)

        self.timer_preview = QTimer(self)
        self.timer_preview.setInterval(350)
        self.timer_preview.timeout.connect(self.sync_preview_position)

        self._ignore_pos = False
        self._current_path: str | None = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_preview_size()

    def _update_preview_size(self):
        w = max(1, self.width())
        target_w = int(w * 0.26)
        target_w = max(220, min(target_w, 520))
        target_h = int(target_w * 0.56)
        target_h = max(130, min(target_h, 340))
        self.preview_stack.setFixedSize(target_w, target_h)

    def _apply_styles(self):
        self.setStyleSheet("""
            QMainWindow { background-color: #3a3a3a; }
            QWidget { background-color: transparent; color: #ffffff; font-family: Segoe UI, Inter, Arial; font-size: 14px; }
            QLabel { color: #ffffff; }
            QStackedWidget#PreviewFrame { background-color: #000000; border: 1px solid #555555; border-radius: 10px; }
            QPushButton {
                background-color: #4a4a4a; color: #ffffff;
                border: 1px solid #5a5a5a; border-radius: 14px;
                padding: 14px 18px; font-size: 15px;
            }
            QPushButton:hover { background-color: #5a5a5a; }
            QPushButton:pressed { background-color: #2f2f2f; }
            QToolButton {
                background-color: #4a4a4a; color: #ffffff;
                border: 1px solid #5a5a5a; border-radius: 12px;
                font-size: 18px;
            }
            QToolButton:hover { background-color: #5a5a5a; }
            QToolButton:pressed { background-color: #2f2f2f; }
            QSlider::groove:horizontal { background: #5a5a5a; height: 6px; border-radius: 3px; }
            QSlider::handle:horizontal { background: #ffffff; width: 14px; margin: -5px 0; border-radius: 7px; }
        """)
        for btn in self.scene_buttons.values():
            btn.setMinimumHeight(56)

    def _bind_outputs(self):
        wid_main = self.video_window.video_win_id()
        wid_preview = int(self.preview_vlc.winId())
        wid_bg = self.video_window.field_bg_win_id()

        if sys.platform.startswith("win"):
            self.player_main.set_hwnd(wid_main)
            self.player_preview.set_hwnd(wid_preview)
            self.player_field_bg.set_hwnd(wid_bg)
        elif sys.platform.startswith("linux"):
            self.player_main.set_xwindow(wid_main)
            self.player_preview.set_xwindow(wid_preview)
            self.player_field_bg.set_xwindow(wid_bg)
        elif sys.platform == "darwin":
            self.player_main.set_nsobject(wid_main)
            self.player_preview.set_nsobject(wid_preview)
            self.player_field_bg.set_nsobject(wid_bg)

    def move_to_screen(self, screen):
        geo = screen.availableGeometry()
        self.setGeometry(geo)
        self.show()

    # ---------------- settings
    def open_settings(self):
        dlg = SettingsDialog(
            parent=self,
            initial_settings=self.data,
            on_save_field_settings=self.save_field_settings,
            on_save_media_settings=self.save_media_settings
        )
        dlg.exec()

    def save_field_settings(self, count: int, bg: QColor, fg: QColor, called_bg: QColor, called_fg: QColor):
        self.field_count = int(count)
        self.field_bg = QColor(bg)
        self.field_fg = QColor(fg)
        self.called_bg = QColor(called_bg)
        self.called_fg = QColor(called_fg)

        f = self.data["field"]
        f["count"] = self.field_count
        f["bg_color"] = self.field_bg.name()
        f["text_color"] = self.field_fg.name()
        f["called_bg"] = self.called_bg.name()
        f["called_text"] = self.called_fg.name()

        self.store.save()

        self.preview_field.set_settings(self.field_count, self.field_bg, self.field_fg, self.called_bg, self.called_fg)
        self.preview_field.set_state(self.called_numbers, self.history)

        self._apply_field_settings_to_output()
        self.video_window.set_game_field_state(self.called_numbers, self.history)
        self.status.setText("Сохранено: Игровое поле")

    def save_media_settings(self, media_dict: dict):
        self.data["media"] = media_dict
        self.store.save()

        self._load_media()
        self._apply_field_background_to_output()
        self.status.setText("Сохранено: Видео наполнение")

    # ---------------- field apply
    def _apply_field_settings_to_output(self):
        self.video_window.set_game_field_settings(
            self.field_count, self.field_bg, self.field_fg, self.called_bg, self.called_fg
        )

    def _apply_field_background_to_output(self):
        self.player_field_bg.stop()
        self.video_window.show_field_bg_video_frame(False)

        p = self.field_bg_media
        if not p or not os.path.exists(p):
            self.video_window.set_field_background_image(None)
            return

        if is_image_file(p):
            self.video_window.set_field_background_image(p)
            self.video_window.show_field_bg_video_frame(False)
            return

        self.video_window.set_field_background_image(None)
        self.video_window.show_field_bg_video_frame(True)
        media = self.vlc_instance.media_new(p)
        try:
            media.add_option("input-repeat=-1")
        except Exception:
            pass
        self.player_field_bg.set_media(media)
        self.player_field_bg.play()

    # ---------------- field toggles + number media
    def on_field_toggled(self, number: int, is_called: bool):
        self.called_numbers = sorted(self.preview_field.called_set)
        self.history = list(self.preview_field.history)

        self.video_window.set_game_field_state(self.called_numbers, self.history)

        st = self.data.setdefault("state", {})
        st["called_numbers"] = self.called_numbers
        st["history"] = self.history
        self.store.save()

        self.refresh_history_label()

        if is_called and self.video_window.stack.currentIndex() == 1:
            path = (self.number_media.get(str(int(number)), "") or "").strip()
            if path and os.path.exists(path):
                self._play_number_media_and_return(int(number), path)

    def refresh_history_label(self):
        if not self.history:
            self.history_label.setText("История: —")
            return
        last = self.history[-12:]
        self.history_label.setText("История (последние): " + ", ".join(map(str, last)))

    # ---------------- scenes
    def play_scene(self, key: str):
        if key == "field":
            self.show_game_field_scene()
            return

        p = (self.scene_media.get(key, "") or "").strip()
        if p and os.path.exists(p):
            self.play_any_media(p)
            return

        QMessageBox.information(
            self,
            "Не задан файл",
            "Файл для этой сцены не задан. Откройте ⚙ Настройки → Видео наполнение и выберите файл."
        )

    def show_game_field_scene(self):
        self._stop_video_players()

        self._apply_field_settings_to_output()
        self._apply_field_background_to_output()
        self.video_window.set_game_field_state(self.called_numbers, self.history)
        self.video_window.show_game_field()

        self.preview_field.set_settings(self.field_count, self.field_bg, self.field_fg, self.called_bg, self.called_fg)
        self.preview_field.set_state(self.called_numbers, self.history)
        self.preview_stack.setCurrentIndex(1)

        self.status.setText("Показ: Игровое Поле (кликайте номера в preview)")

    # ---------------- transport
    def play_last_or_prompt(self):
        if self._current_path and os.path.exists(self._current_path):
            self.play_any_media(self._current_path)
        else:
            QMessageBox.information(self, "Нет выбранного медиа", "Выберите сцену или назначьте файлы в ⚙ → Видео наполнение.")

    def pause(self):
        if self.video_window.stack.currentIndex() == 0:
            self.player_main.pause()
            self.player_preview.pause()
            self.status.setText("⏸ Пауза")
        else:
            self.status.setText("⏸ Пауза (не применимо)")

    def toggle_video_fullscreen(self):
        if self.video_window.isFullScreen():
            self.video_window.showNormal()
        else:
            self.video_window.showFullScreen()

    def on_volume(self, v: int):
        self.player_main.audio_set_volume(int(v))

    # ---------------- seek / sync
    def sync_ui(self):
        try:
            pos = self.player_main.get_position()
            if pos is not None and pos >= 0:
                self._ignore_pos = True
                self.position.setValue(int(pos * 1000))
                self._ignore_pos = False
        except Exception:
            pass

    def on_seek(self, value: int):
        if self._ignore_pos:
            return
        pos = float(value) / 1000.0
        self.player_main.set_position(pos)
        self.player_preview.set_position(pos)

    def sync_preview_position(self):
        try:
            pos = self.player_main.get_position()
            if pos is not None and pos >= 0:
                self.player_preview.set_position(pos)
        except Exception:
            pass

    # ---------------- media playback
    def _stop_video_players(self):
        self.player_main.stop()
        self.player_preview.stop()
        self.timer_ui.stop()
        self.timer_preview.stop()
        self.clip_watch_timer.stop()

    def play_any_media(self, path: str):
        self._current_path = path

        if is_image_file(path):
            self._stop_video_players()
            self.video_window.show_image(path)
            self.status.setText(f"🖼 Показ изображения: {os.path.basename(path)}")
            return

        self.video_window.show_video()
        self.preview_stack.setCurrentIndex(0)

        media = self.vlc_instance.media_new(path)
        self.player_main.set_media(media)

        media2 = self.vlc_instance.media_new(path)
        self.player_preview.set_media(media2)

        self._bind_outputs()

        self.player_main.play()
        self.player_preview.play()

        self.timer_ui.start()
        self.timer_preview.start()
        self.clip_watch_timer.stop()

        self.player_main.audio_set_volume(int(self.volume.value()))
        self.player_preview.audio_set_mute(True)

        self.status.setText(f"▶ Воспроизведение: {os.path.basename(path)}")

    def _play_number_media_and_return(self, number: int, path: str):
        self._return_to_field_after_clip = True
        self._pending_mark_number = number

        if is_image_file(path):
            self.play_any_media(path)
            QTimer.singleShot(3000, self._return_to_field_now)
            return

        self.play_any_media(path)
        self.clip_watch_timer.start()

    def _clip_watch_tick(self):
        if not self._return_to_field_after_clip:
            self.clip_watch_timer.stop()
            return
        state = self.player_main.get_state()
        if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
            self.clip_watch_timer.stop()
            self._return_to_field_now()

    def _return_to_field_now(self):
        if not self._return_to_field_after_clip:
            return
        self._return_to_field_after_clip = False

        if self._pending_mark_number is not None:
            n = int(self._pending_mark_number)
            self._pending_mark_number = None
            if n not in self.preview_field.called_set:
                self.preview_field.called_set.add(n)
                self.preview_field.history.append(n)
                self.preview_field.apply_state_to_tiles()

        self.show_game_field_scene()


# =============================================================================
# main
# =============================================================================
def main():
    app = QApplication(sys.argv)

    screens = app.screens()
    if len(screens) < 2:
        QMessageBox.information(
            None,
            "Один монитор",
            "Обнаружен 1 монитор. Окна откроются на одном экране.\n"
            "Для сценария 2 экранов подключите второй монитор."
        )

    video = VideoWindow()
    control = ControlWindow(video)

    if len(screens) >= 2:
        control.move_to_screen(screens[0])
        video.move_to_screen(screens[1])
    else:
        control.show()
        video.show()
        video.resize(960, 540)

    sys.exit(app.exec())


if __name__ == "__main__":
    ensure_vlc_env()
    main()
