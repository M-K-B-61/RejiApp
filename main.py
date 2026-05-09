import sys
import shutil
import json
from pathlib import Path

from mutagen.mp3 import MP3

from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QFileDialog,
    QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QScrollArea,
    QMessageBox, QInputDialog, QSlider, QSizePolicy,
)
from PySide6.QtGui import QPixmap, QFont, QDrag, QCursor
from PySide6.QtCore import Qt, QTimer, QMimeData, QByteArray, QPoint, QSize

import pygame

pygame.mixer.pre_init(frequency=44100, size=-16, channels=2, buffer=256)
pygame.init()
pygame.mixer.init()

BASE_DIR = Path.cwd()
SHOWS_DIR = BASE_DIR / "shows"
SHOWS_DIR.mkdir(exist_ok=True)


def get_meta_path(show_dir):
    return show_dir / "_reji_meta.json"


def load_meta(show_dir):
    meta_path = get_meta_path(show_dir)
    if meta_path.exists():
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            return {}
    return {}


def save_meta(show_dir, meta):
    meta_path = get_meta_path(show_dir)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


# ─── Drag Handle ───────────────────────────────────────────────────────────────
class DragHandle(QLabel):
    """6-dot grip icon – user grabs this to reorder cards."""
    def __init__(self, parent_card):
        super().__init__("⠿⠿")
        self.parent_card = parent_card
        self.setObjectName("dragHandle")
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Sürükle & Bırak ile sırala")
        self._drag_start = None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_start = e.pos()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag_start is None:
            return
        if (e.pos() - self._drag_start).manhattanLength() < 8:
            return
        drag = QDrag(self)
        mime = QMimeData()
        idx = self.parent_card._get_grid_index()
        mime.setData("application/x-reji-card", QByteArray(str(idx).encode()))
        drag.setMimeData(mime)
        pix = self.parent_card.grab().scaled(
            QSize(220, 140), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        drag.setPixmap(pix)
        drag.setHotSpot(QPoint(pix.width() // 2, pix.height() // 2))
        drag.exec(Qt.MoveAction)
        self.setCursor(Qt.OpenHandCursor)
        self._drag_start = None

    def mouseReleaseEvent(self, e):
        self.setCursor(Qt.OpenHandCursor)
        self._drag_start = None


# ─── MusicCard ─────────────────────────────────────────────────────────────────
class MusicCard(QFrame):
    def __init__(self, path, play_callback, stop_callback, show_dir, meta_entry=None):
        super().__init__()

        self.path = path
        self.play_callback = play_callback
        self.stop_callback = stop_callback
        self.show_dir = show_dir
        self.image_path = None
        self.state = "idle"

        self.using_music_channel = False
        self.sound_channel = None
        self.paused = False
        self.elapsed_seconds = 0.0
        self.total_seconds = 0.0
        self.seek_position = 0.0
        self.resume_position = 0.0

        try:
            audio = MP3(path)
            self.total_seconds = audio.info.length
        except:
            self.total_seconds = 0.0

        self.setObjectName("musicCard")
        self.setMinimumWidth(340)
        self.setMinimumHeight(520)
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        # ── IMAGE ──
        self.image_label = QLabel()
        self.image_label.setFixedHeight(170)
        self.image_label.setObjectName("imageArea")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.hide()
        layout.addWidget(self.image_label)

        # ── TOP BAR: drag handle + title + edit btn ──
        top = QHBoxLayout()
        self.drag_handle = DragHandle(self)
        top.addWidget(self.drag_handle)

        self.title = QLabel(Path(path).stem)
        self.title.setObjectName("title")
        self.title.setWordWrap(True)

        self.edit_btn = QPushButton("⚙")
        self.edit_btn.setObjectName("editBtn")
        self.edit_btn.setFixedSize(38, 38)
        self.edit_btn.clicked.connect(self._open_settings_menu)

        top.addWidget(self.title)
        top.addStretch()
        top.addWidget(self.edit_btn)
        layout.addLayout(top)

        # ── DURATION ──
        self.duration_label = QLabel(self._fmt_duration())
        self.duration_label.setObjectName("duration")
        layout.addWidget(self.duration_label)

        # ── SEEK SLIDER ──
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setObjectName("seekSlider")
        self.slider.setMinimum(0)
        self.slider.setMaximum(max(1, int(self.total_seconds)))
        self.slider.setValue(0)
        self.slider.setTracking(False)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderMoved.connect(self._on_slider_moved)
        self.slider.sliderReleased.connect(self._on_slider_released)
        self._slider_dragging = False
        layout.addWidget(self.slider)

        # ── TIME ROW ──
        time_row = QHBoxLayout()
        self.elapsed_label = QLabel("0:00")
        self.elapsed_label.setObjectName("elapsed")
        self.remaining_label = QLabel(self._fmt_sec(self.total_seconds))
        self.remaining_label.setObjectName("remaining")
        time_row.addWidget(self.elapsed_label)
        time_row.addStretch()
        time_row.addWidget(self.remaining_label)
        layout.addLayout(time_row)

        # ── +10 / -10 / RESET ROW ──
        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)

        self.back10_btn = QPushButton("⏪ -10s")
        self.back10_btn.setObjectName("seekBtn")
        self.back10_btn.clicked.connect(lambda: self._relative_seek(-10))

        self.fwd10_btn = QPushButton("+10s ⏩")
        self.fwd10_btn.setObjectName("seekBtn")
        self.fwd10_btn.clicked.connect(lambda: self._relative_seek(10))

        self.reset_btn = QPushButton("↺ Sıfırla")
        self.reset_btn.setObjectName("resetBtn")
        self.reset_btn.clicked.connect(self._reset_state)

        seek_row.addWidget(self.back10_btn)
        seek_row.addWidget(self.fwd10_btn)
        seek_row.addStretch()
        seek_row.addWidget(self.reset_btn)
        layout.addLayout(seek_row)

        # ── NOTE ROW (image btn removed from here) ──
        note_row = QHBoxLayout()
        note_row.setSpacing(8)

        self.note_text = ""
        self.note = QLabel("⚡ Giriş noktası notu yaz")
        self.note.setObjectName("noteCard")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        note_row.addWidget(self.note, stretch=1)

        layout.addLayout(note_row)

        layout.addStretch()

        # ── PLAY / PAUSE / STOP BUTTONS ──
        buttons = QHBoxLayout()
        self.play_btn = QPushButton("▶ PLAY")
        self.play_btn.setObjectName("playBtn")
        self.play_btn.clicked.connect(self.play_music)

        self.pause_btn = QPushButton("⏸")
        self.pause_btn.setObjectName("pauseBtn")
        self.pause_btn.setFixedWidth(48)
        self.pause_btn.clicked.connect(self.pause_music)

        self.stop_btn = QPushButton("■ STOP")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.clicked.connect(self.stop_music)

        buttons.addWidget(self.play_btn)
        buttons.addWidget(self.pause_btn)
        buttons.addWidget(self.stop_btn)
        layout.addLayout(buttons)

        # ── TIMER ──
        self.timer = QTimer()
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)

        if meta_entry:
            if meta_entry.get("note"):
                self.note_text = meta_entry["note"]
                self.note.setText(f"⚡ {self.note_text}")
            if meta_entry.get("image"):
                img_path = Path(meta_entry["image"])
                if img_path.exists():
                    self.image_path = str(img_path)
                    self._load_image(str(img_path))

        self._apply_card_style()

    # ── settings menu (⚙ button) — note + image ──
    def _open_settings_menu(self):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextEdit

        dlg = QDialog(self)
        dlg.setWindowTitle("Kart Ayarları")
        dlg.setMinimumWidth(400)
        dlg.setStyleSheet("""
            QDialog { background-color: #0f1117; color: white; font-family: Segoe UI; }
            QLabel { font-size: 13px; color: #9ca3af; font-weight: 700; }
            QTextEdit {
                background-color: #1b1f2a; color: white; border: 1px solid #2b3245;
                border-radius: 8px; padding: 8px; font-size: 14px;
            }
            QPushButton {
                border: none; border-radius: 10px; padding: 10px 20px;
                font-size: 14px; font-weight: 800;
            }
            #imgBtn { background-color: #7c3aed; color: white; }
            #imgBtn:hover { background-color: #9333ea; }
            #removeImgBtn { background-color: #dc2626; color: white; }
            #removeImgBtn:hover { background-color: #ef4444; }
            QDialogButtonBox QPushButton { background-color: #2563eb; color: white; }
            QDialogButtonBox QPushButton:hover { background-color: #3b7ef5; }
        """)

        v = QVBoxLayout(dlg)
        v.setSpacing(12)
        v.setContentsMargins(20, 20, 20, 20)

        v.addWidget(QLabel("📝 Reji Notu:"))
        note_edit = QTextEdit()
        note_edit.setPlainText(self.note_text)
        note_edit.setFixedHeight(90)
        v.addWidget(note_edit)

        v.addWidget(QLabel("🖼 Resim:"))
        img_row = QHBoxLayout()
        img_btn = QPushButton("Resim Seç / Değiştir")
        img_btn.setObjectName("imgBtn")
        remove_img_btn = QPushButton("Resmi Kaldır")
        remove_img_btn.setObjectName("removeImgBtn")
        img_row.addWidget(img_btn)
        img_row.addWidget(remove_img_btn)
        v.addLayout(img_row)

        self._pending_image = self.image_path  # track within dialog

        def pick_image():
            file, _ = QFileDialog.getOpenFileName(dlg, "Resim Seç", "", "Images (*.png *.jpg *.jpeg)")
            if file:
                self._pending_image = file

        def remove_image():
            self._pending_image = None

        img_btn.clicked.connect(pick_image)
        remove_img_btn.clicked.connect(remove_image)

        bbox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bbox.accepted.connect(dlg.accept)
        bbox.rejected.connect(dlg.reject)
        v.addWidget(bbox)

        if dlg.exec() == QDialog.Accepted:
            self.note_text = note_edit.toPlainText().strip()
            self.note.setText(f"⚡ {self.note_text}" if self.note_text else "⚡ Giriş noktası notu yaz")
            if self._pending_image != self.image_path:
                if self._pending_image:
                    self.image_path = self._pending_image
                    self._load_image(self.image_path)
                else:
                    self.image_path = None
                    self.image_label.hide()
            self._save_meta()

    # ── helper: find own index in the grid ──
    def _get_grid_index(self):
        window = self._find_reji_window()
        if window:
            try:
                return window.cards.index(self)
            except ValueError:
                return -1
        return -1

    # ── drag-over highlight ──
    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat("application/x-reji-card"):
            e.acceptProposedAction()
            self.setStyleSheet(self.styleSheet() + "border: 2px dashed #22c55e;")

    def dragLeaveEvent(self, e):
        self._apply_card_style()

    def dropEvent(self, e):
        self._apply_card_style()
        if not e.mimeData().hasFormat("application/x-reji-card"):
            return
        src_idx = int(e.mimeData().data("application/x-reji-card").toStdString())
        dst_idx = self._get_grid_index()
        if src_idx == dst_idx:
            return
        window = self._find_reji_window()
        if window:
            window.swap_cards(src_idx, dst_idx)
        e.acceptProposedAction()

    def _find_reji_window(self):
        w = self.parent()
        while w:
            if isinstance(w, RejiWindow):
                return w
            w = w.parent()
        return None

    # ── formatting ──
    def _fmt_sec(self, secs):
        secs = max(0, int(secs))
        return f"{secs // 60}:{secs % 60:02d}"

    def _fmt_duration(self):
        try:
            audio = MP3(self.path)
            total = int(audio.info.length)
            return f"⏱ {total // 60}:{total % 60:02d}"
        except:
            return "⏱ --:--"

    def _apply_card_style(self):
        colors = {
            "idle":    ("#2b3245", "#1b1f2a"),
            "playing": ("#22c55e", "#1a2a1e"),
            "stopped": ("#dc2626", "#2a1010"),
            "skipped": ("#a855f7", "#1e1a2a"),
            "paused":  ("#f59e0b", "#2a2010"),
        }
        border, bg = colors.get(self.state, ("#2b3245", "#1b1f2a"))
        self.setStyleSheet(f"""
            #musicCard {{
                background-color: {bg};
                border-radius: 24px;
                border: 2px solid {border};
            }}
        """)

    def _is_busy(self):
        if self.using_music_channel:
            return pygame.mixer.music.get_busy()
        elif self.sound_channel:
            return self.sound_channel.get_busy()
        return False

    def _tick(self):
        if self._slider_dragging:
            return
        self.elapsed_seconds += 0.5
        pos = self.seek_position + self.elapsed_seconds
        pos = min(pos, self.total_seconds)

        self.slider.setValue(int(pos))
        self.elapsed_label.setText(self._fmt_sec(pos))
        self.remaining_label.setText(self._fmt_sec(max(0, self.total_seconds - pos)))

        if not self._is_busy() and not self.paused:
            self._finish()

    def _finish(self):
        self.state = "stopped"
        self.timer.stop()
        self.paused = False
        self.elapsed_seconds = 0.0
        self.seek_position = 0.0
        self.resume_position = 0.0
        self.slider.setValue(0)
        self.elapsed_label.setText("0:00")
        self.remaining_label.setText(self._fmt_sec(self.total_seconds))
        self._apply_card_style()

    def _reset_state(self):
        if self.state in ("playing", "paused"):
            self.internal_stop()
        self.state = "idle"
        self.paused = False
        self.elapsed_seconds = 0.0
        self.seek_position = 0.0
        self.resume_position = 0.0
        self.slider.setValue(0)
        self.elapsed_label.setText("0:00")
        self.remaining_label.setText(self._fmt_sec(self.total_seconds))
        self._apply_card_style()

    def _relative_seek(self, delta):
        if self.state not in ("playing", "paused"):
            return
        current = self.seek_position + self.elapsed_seconds
        target = max(0.0, min(self.total_seconds - 0.5, current + delta))
        was_paused = self.state == "paused"
        self._do_seek(target, pause_after=was_paused)
        self.slider.setValue(int(target))
        self.elapsed_label.setText(self._fmt_sec(target))
        self.remaining_label.setText(self._fmt_sec(max(0, self.total_seconds - target)))

    def _on_slider_pressed(self):
        self._slider_dragging = True

    def _on_slider_moved(self, value):
        self.elapsed_label.setText(self._fmt_sec(value))
        self.remaining_label.setText(self._fmt_sec(max(0, self.total_seconds - value)))

    def _on_slider_released(self):
        self._slider_dragging = False
        target = self.slider.value()
        if self.state in ("playing", "paused"):
            was_paused = self.state == "paused"
            self._do_seek(target, pause_after=was_paused)

    def _do_seek(self, target_sec, pause_after=False):
        self.seek_position = target_sec
        self.elapsed_seconds = 0.0
        if self.using_music_channel:
            pygame.mixer.music.play(start=float(target_sec))
            if pause_after:
                pygame.mixer.music.pause()
                self.paused = True
            else:
                self.paused = False
                self.state = "playing"
                self.timer.start()
        else:
            self.using_music_channel = True
            self.sound_channel = None
            pygame.mixer.music.load(self.path)
            pygame.mixer.music.play(start=float(target_sec))
            if pause_after:
                pygame.mixer.music.pause()
                self.paused = True
            else:
                self.paused = False
                self.state = "playing"
                self.timer.start()
        self._apply_card_style()

    def play_music(self):
        self.play_callback(self)

    def stop_music(self):
        self.stop_callback(self)

    def pause_music(self):
        if self.state == "playing":
            if self.using_music_channel:
                pygame.mixer.music.pause()
            elif self.sound_channel:
                self.sound_channel.pause()
            self.paused = True
            self.state = "paused"
            self.timer.stop()
            self._apply_card_style()
        elif self.state == "paused":
            if self.using_music_channel:
                pygame.mixer.music.unpause()
            elif self.sound_channel:
                self.sound_channel.unpause()
            self.paused = False
            self.state = "playing"
            self.timer.start()
            self._apply_card_style()

    def internal_stop(self):
        self.resume_position = self.seek_position + self.elapsed_seconds
        self.timer.stop()
        self.paused = False
        if self.using_music_channel:
            try:
                pygame.mixer.music.stop()
            except:
                pass
        elif self.sound_channel:
            try:
                self.sound_channel.stop()
            except:
                pass
        self.using_music_channel = False
        self.sound_channel = None

    def set_playing_music_channel(self, from_resume=False):
        self.using_music_channel = True
        self.sound_channel = None
        self.state = "playing"
        self.paused = False
        if not from_resume:
            self.elapsed_seconds = 0.0
            self.seek_position = 0.0
            self.resume_position = 0.0
            self.slider.setValue(0)
            self.elapsed_label.setText("0:00")
            self.remaining_label.setText(self._fmt_sec(self.total_seconds))
        self.timer.start()
        self._apply_card_style()

    def set_stopped(self):
        self.state = "stopped"
        self.paused = False
        self.timer.stop()
        self._apply_card_style()

    def set_skipped(self):
        self.state = "skipped"
        self.paused = False
        self.timer.stop()
        self._apply_card_style()

    def set_idle(self):
        self.state = "idle"
        self.paused = False
        self.timer.stop()
        self._apply_card_style()

    def _load_image(self, file):
        self.image_label.show()
        pix = QPixmap(file)
        self.image_label.setPixmap(
            pix.scaled(self.image_label.width() or 300, self.image_label.height(),
                       Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        )

    def _save_meta(self):
        meta = load_meta(self.show_dir)
        key = Path(self.path).name
        meta[key] = {"note": self.note_text, "image": self.image_path or ""}
        save_meta(self.show_dir, meta)


# ─── RejiWindow ────────────────────────────────────────────────────────────────
class RejiWindow(QWidget):
    def __init__(self, show_dir):
        super().__init__()

        self.show_dir = show_dir
        self.setWindowTitle(f"REJI - {show_dir.name}")
        self.resize(1600, 900)

        self.current_card = None
        self.cards = []

        main = QVBoxLayout(self)

        # ── TOP BAR: title + reset all btn ──
        top_bar = QHBoxLayout()
        title = QLabel(show_dir.name)
        title.setObjectName("mainTitle")

        self.reset_all_btn = QPushButton("↺ Hepsini Sıfırla")
        self.reset_all_btn.setObjectName("resetAllBtn")
        self.reset_all_btn.clicked.connect(self._reset_all_cards)

        top_bar.addWidget(title)
        top_bar.addStretch()
        top_bar.addWidget(self.reset_all_btn)
        main.addLayout(top_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.grid = QGridLayout(self.container)
        self.grid.setSpacing(20)
        scroll.setWidget(self.container)
        main.addWidget(scroll)

        self.add_btn = QPushButton("+ MÜZİK EKLE")
        self.add_btn.setObjectName("addMainBtn")
        self.add_btn.clicked.connect(self.add_music)
        main.addWidget(self.add_btn)

        self.setStyleSheet("""
            QWidget {
                background-color: #0f1117;
                color: white;
                font-family: Segoe UI;
            }
            #mainTitle {
                font-size: 34px;
                font-weight: 900;
                margin-bottom: 14px;
            }
            #resetAllBtn {
                background-color: #3b1f3b;
                color: #e879f9;
                font-size: 14px;
                font-weight: 800;
                border-radius: 10px;
                padding: 10px 20px;
                border: none;
            }
            #resetAllBtn:hover {
                background-color: #7e22ce;
                color: white;
            }
            #musicCard {
                background-color: #1b1f2a;
                border-radius: 24px;
                border: 2px solid #2b3245;
            }
            #title {
                font-size: 20px;
                font-weight: 900;
                color: white;
            }
            #duration {
                font-size: 15px;
                color: #9ca3af;
                font-weight: 700;
            }
            #elapsed {
                font-size: 13px;
                color: #22c55e;
                font-weight: 800;
            }
            #remaining {
                font-size: 13px;
                color: #6b7280;
                font-weight: 700;
            }
            QSlider#seekSlider {
                height: 22px;
            }
            QSlider#seekSlider::groove:horizontal {
                height: 6px;
                background: #2b3245;
                border-radius: 3px;
            }
            QSlider#seekSlider::sub-page:horizontal {
                background: #22c55e;
                border-radius: 3px;
            }
            QSlider#seekSlider::handle:horizontal {
                background: white;
                width: 14px;
                height: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }
            #seekBtn {
                background-color: #1e3a5f;
                color: #60a5fa;
                font-size: 13px;
                font-weight: 800;
                border-radius: 10px;
                padding: 8px 14px;
            }
            #seekBtn:hover {
                background-color: #2563eb;
                color: white;
            }
            #resetBtn {
                background-color: #3b1f3b;
                color: #e879f9;
                font-size: 13px;
                font-weight: 800;
                border-radius: 10px;
                padding: 8px 14px;
            }
            #resetBtn:hover {
                background-color: #7e22ce;
                color: white;
            }
            #noteCard {
                background-color: #3b1020;
                border: 2px solid #ff4d8d;
                border-radius: 14px;
                padding: 14px;
                color: white;
                font-size: 15px;
                font-weight: 900;
                min-height: 60px;
            }
            #dragHandle {
                color: #4b5563;
                font-size: 22px;
                padding: 4px 6px;
                border-radius: 8px;
                font-family: monospace;
                letter-spacing: -4px;
            }
            #dragHandle:hover {
                color: #9ca3af;
                background-color: #1e2535;
            }
            QPushButton {
                border: none;
                border-radius: 12px;
                padding: 14px;
                font-size: 15px;
                font-weight: 900;
            }
            #playBtn { background-color: #2563eb; }
            #playBtn:hover { background-color: #3b7ef5; }
            #pauseBtn {
                background-color: #374151;
                font-size: 16px;
                padding: 14px 8px;
                border-radius: 10px;
            }
            #pauseBtn:hover { background-color: #4b5563; }
            #stopBtn { background-color: #dc2626; }
            #stopBtn:hover { background-color: #ef4444; }
            #editBtn { background-color: #374151; }
            #editBtn:hover { background-color: #4b5563; }
            #addMainBtn {
                background-color: #22c55e;
                font-size: 18px;
                padding: 18px;
            }
            #addMainBtn:hover { background-color: #16a34a; }
            #imageArea {
                background-color: #111827;
                border-radius: 18px;
                border: 2px dashed #374151;
            }
            QScrollArea { border: none; }
        """)

        self.load_existing_music()

    def _reset_all_cards(self):
        if self.current_card:
            try:
                pygame.mixer.music.stop()
            except:
                pass
            self.current_card = None
        for card in self.cards:
            card.state = "idle"
            card.paused = False
            card.elapsed_seconds = 0.0
            card.seek_position = 0.0
            card.resume_position = 0.0
            card.timer.stop()
            card.slider.setValue(0)
            card.elapsed_label.setText("0:00")
            card.remaining_label.setText(card._fmt_sec(card.total_seconds))
            card._apply_card_style()

    # ── grid layout helpers ──
    COLS = 4

    def _rebuild_grid(self):
        while self.grid.count():
            self.grid.takeAt(0)
        for idx, card in enumerate(self.cards):
            row = idx // self.COLS
            col = idx % self.COLS
            self.grid.addWidget(card, row, col)

    def _save_card_order(self):
        """Persist the current card order to meta so it survives restart."""
        meta = load_meta(self.show_dir)
        order = [Path(card.path).name for card in self.cards]
        meta["__order__"] = order
        save_meta(self.show_dir, meta)

    def swap_cards(self, src_idx, dst_idx):
        if src_idx < 0 or dst_idx < 0:
            return
        if src_idx >= len(self.cards) or dst_idx >= len(self.cards):
            return
        self.cards[src_idx], self.cards[dst_idx] = self.cards[dst_idx], self.cards[src_idx]
        self._rebuild_grid()
        self._save_card_order()

    def load_existing_music(self):
        meta = load_meta(self.show_dir)
        saved_order = meta.get("__order__", [])

        all_audio = {
            f.name: f
            for f in self.show_dir.iterdir()
            if f.suffix.lower() in (".mp3", ".wav")
        }

        # Build ordered list: saved order first, then any new files sorted
        ordered_names = [n for n in saved_order if n in all_audio]
        remaining = sorted(n for n in all_audio if n not in ordered_names)
        ordered_names.extend(remaining)

        for name in ordered_names:
            file = all_audio[name]
            try:
                entry = meta.get(name, {})
                card = MusicCard(str(file), self.play_music, self.stop_music, self.show_dir, meta_entry=entry)
                self.cards.append(card)
            except Exception as e:
                print(f"Yüklenemedi: {file} - {e}")
        self._rebuild_grid()

    def add_music(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Müzik Seç", "", "Audio Files (*.mp3 *.wav)")
        if not files:
            return
        for file in files:
            try:
                target = self.show_dir / Path(file).name
                if not target.exists():
                    shutil.copy(file, target)
                card = MusicCard(str(target), self.play_music, self.stop_music, self.show_dir)
                self.cards.append(card)
            except Exception as e:
                QMessageBox.critical(self, "Hata", str(e))
        self._rebuild_grid()
        self._save_card_order()

    def play_music(self, card):
        try:
            if self.current_card and self.current_card is not card:
                prev = self.current_card
                prev.internal_stop()
                prev.set_skipped()

            resume = card.resume_position if (card.state == "stopped" and card.resume_position > 0) else 0.0

            pygame.mixer.music.load(card.path)
            pygame.mixer.music.play(start=float(resume))

            if resume > 0:
                card.seek_position = resume
                card.elapsed_seconds = 0.0
                card.slider.setValue(int(resume))
                card.elapsed_label.setText(card._fmt_sec(resume))
                card.remaining_label.setText(card._fmt_sec(max(0, card.total_seconds - resume)))
                card.set_playing_music_channel(from_resume=True)
            else:
                card.resume_position = 0.0
                card.set_playing_music_channel(from_resume=False)

            self.current_card = card

        except Exception as e:
            QMessageBox.critical(self, "Play Error", str(e))

    def stop_music(self, card):
        try:
            card.internal_stop()
            card.set_stopped()
            if self.current_card is card:
                self.current_card = None
        except:
            pass


# ─── ShowCard ──────────────────────────────────────────────────────────────────
class ShowCard(QFrame):
    def __init__(self, show_dir, open_callback):
        super().__init__()
        self.setObjectName("showCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(340)
        self.setMinimumHeight(160)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        # ── TOP: icon + arrow ──
        top_row = QHBoxLayout()
        icon = QLabel("🎬")
        icon.setObjectName("showIcon")
        arrow = QLabel("→")
        arrow.setObjectName("showArrow")
        top_row.addWidget(icon)
        top_row.addStretch()
        top_row.addWidget(arrow)
        layout.addLayout(top_row)

        # ── SHOW NAME ──
        name_lbl = QLabel(show_dir.name)
        name_lbl.setObjectName("showName")
        name_lbl.setWordWrap(True)
        layout.addWidget(name_lbl)

        # ── FILE COUNT ──
        files = list(show_dir.glob("*.mp3")) + list(show_dir.glob("*.wav"))
        count_lbl = QLabel(f"⏱ {len(files)} müzik dosyası")
        count_lbl.setObjectName("showCount")
        layout.addWidget(count_lbl)

        layout.addStretch()

        # ── OPEN BUTTON ──
        open_btn = QPushButton("▶ Gösteriyi Aç")
        open_btn.setObjectName("showOpenBtn")
        open_btn.clicked.connect(lambda: open_callback(show_dir))
        layout.addWidget(open_btn)

        self.mousePressEvent = lambda e: open_callback(show_dir)
        self._apply_style()

    def _apply_style(self):
        self.setStyleSheet("""
            #showCard {
                background-color: #1b1f2a;
                border-radius: 24px;
                border: 2px solid #2b3245;
            }
        """)

    def enterEvent(self, e):
        self.setStyleSheet("""
            #showCard {
                background-color: #1a2a1e;
                border-radius: 24px;
                border: 2px solid #22c55e;
            }
        """)

    def leaveEvent(self, e):
        self._apply_style()


# ─── ShowSelector ──────────────────────────────────────────────────────────────
class ShowSelector(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Reji — Gösteri Seç")
        self.resize(1200, 800)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── TOP BAR ──
        top_bar_widget = QWidget()
        top_bar_widget.setObjectName("selectorTopBar")
        top_bar_layout = QHBoxLayout(top_bar_widget)
        top_bar_layout.setContentsMargins(36, 20, 36, 20)

        title = QLabel("🎭 REJI")
        title.setObjectName("selectorTitle")

        self.create_btn = QPushButton("＋ Yeni Gösteri")
        self.create_btn.setObjectName("createBtn")
        self.create_btn.clicked.connect(self.create_show)

        top_bar_layout.addWidget(title)
        top_bar_layout.addStretch()
        top_bar_layout.addWidget(self.create_btn)
        root.addWidget(top_bar_widget)

        # ── SECTION LABEL ──
        section_widget = QWidget()
        section_widget.setObjectName("sectionWidget")
        section_layout = QHBoxLayout(section_widget)
        section_layout.setContentsMargins(36, 18, 36, 6)
        section_lbl = QLabel("GÖSTERİLER")
        section_lbl.setObjectName("sectionTitle")
        section_layout.addWidget(section_lbl)
        section_layout.addStretch()
        root.addWidget(section_widget)

        # ── SCROLL AREA with GRID ──
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("showsScroll")

        self.shows_container = QWidget()
        self.shows_container.setObjectName("showsContainer")
        self.shows_grid = QGridLayout(self.shows_container)
        self.shows_grid.setSpacing(20)
        self.shows_grid.setContentsMargins(36, 16, 36, 36)
        self.shows_grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        scroll.setWidget(self.shows_container)
        root.addWidget(scroll)

        self.setStyleSheet("""
            QWidget {
                background-color: #0f1117;
                color: white;
                font-family: Segoe UI;
            }
            #selectorTopBar {
                background-color: #0f1117;
                border-bottom: 1px solid #1e2340;
            }
            #selectorTitle {
                font-size: 34px;
                font-weight: 900;
                color: white;
                letter-spacing: 4px;
            }
            #createBtn {
                background-color: #22c55e;
                border: none;
                border-radius: 12px;
                padding: 14px 24px;
                font-size: 15px;
                font-weight: 900;
                color: white;
            }
            #createBtn:hover {
                background-color: #16a34a;
            }
            #sectionWidget {
                background-color: #0f1117;
            }
            #sectionTitle {
                font-size: 11px;
                font-weight: 900;
                color: #4b5563;
                letter-spacing: 3px;
            }
            #showsScroll {
                border: none;
                background: transparent;
            }
            #showsContainer {
                background-color: #0f1117;
            }
            #showCard {
                background-color: #1b1f2a;
                border-radius: 24px;
                border: 2px solid #2b3245;
            }
            #showIcon {
                font-size: 32px;
            }
            #showName {
                font-size: 20px;
                font-weight: 900;
                color: white;
            }
            #showCount {
                font-size: 13px;
                color: #9ca3af;
                font-weight: 700;
            }
            #showArrow {
                font-size: 22px;
                color: #4b5563;
                font-weight: 900;
            }
            #showOpenBtn {
                background-color: #2563eb;
                border: none;
                border-radius: 12px;
                padding: 12px;
                font-size: 14px;
                font-weight: 900;
                color: white;
            }
            #showOpenBtn:hover {
                background-color: #3b7ef5;
            }
            QScrollArea {
                border: none;
            }
        """)

        self.load_shows()

    COLS = 3

    def load_shows(self):
        while self.shows_grid.count():
            item = self.shows_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        shows = sorted([s for s in SHOWS_DIR.iterdir() if s.is_dir()])

        if not shows:
            empty = QLabel("Henüz gösteri yok. Yeni bir gösteri oluşturun.")
            empty.setStyleSheet("color: #4b5563; font-size: 14px; padding: 20px;")
            empty.setAlignment(Qt.AlignCenter)
            self.shows_grid.addWidget(empty, 0, 0, 1, self.COLS)
        else:
            for i, show in enumerate(shows):
                card = ShowCard(show, self.open_show)
                row = i // self.COLS
                col = i % self.COLS
                self.shows_grid.addWidget(card, row, col)

    def create_show(self):
        name, ok = QInputDialog.getText(self, "Gösteri Oluştur", "Gösteri Adı:")
        if ok and name.strip():
            show_dir = SHOWS_DIR / name.strip()
            show_dir.mkdir(exist_ok=True)
            self.open_show(show_dir)

    def open_show(self, show_dir):
        self.reji = RejiWindow(show_dir)
        self.reji.show()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    window = ShowSelector()
    window.show()
    sys.exit(app.exec())