"""MediaPlayer 메인 윈도우 모듈 (로컬 동영상 · 오디오 · 이미지 전용)."""

import os
import sys
import time

from PyQt6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QCursor, QImageReader, QKeySequence, QShortcut
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer, QSoundEffect
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMainWindow, QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QSlider,
    QStackedWidget, QStyle, QSystemTrayIcon, QTextEdit, QVBoxLayout, QWidget
)

from playlist_engine import PlaylistEngine, REPEAT_MODES
from storage import (
    AUDIO_EXTS, HAS_WIN32, HAS_WINREG, IMAGE_EXTS, SEEK_STEP_MODES, VIDEO_EXTS,
    build_multi_size_qicon, compute_magnetic_snap, compute_resized_rect,
    cursor_shape_for_edges, detect_rect_resize_edges,
    ensure_default_transition_sound, format_ms_to_time, get_data_root_dir,
    load_app_settings, load_auto_oriented_pixmap, resolve_app_icon_path,
    resolve_asset_path, save_app_settings, winreg
)
from theme import repolish
from widgets import (
    AnimatedGraphicsView, DetachablePanel, EmberDotWidget, WarmRimFrame
)
from win32_utils import (
    build_startup_command, enable_aero_snap_style, get_startup_registered_file,
    is_cursor_over_hwnds, remove_startup_auto_play, set_startup_auto_play,
    set_window_topmost
)


DYNAMIC_SEEK_CONFIG = {
    "idle_reset_ms": 600,
    "min_repeat_interval_ms": 0,
    "stages": (
        {"stage": 1, "stage_duration_ms": 3000, "step_sec": 1},
        {"stage": 2, "stage_duration_ms": 3000, "step_sec": 3},
        {"stage": 3, "stage_duration_ms": 3000, "step_sec": 6},
        {"stage": 4, "stage_duration_ms": None, "step_sec": 10},
    ),
}


class LocalMediaPlayer(QMainWindow):
    """로컬 동영상·오디오·이미지 전용 Darkroom Filament 플레이어 윈도우."""

    ACTIVE_INSTANCES: list["LocalMediaPlayer"] = []
    SHARED_SETTINGS: dict | None = None

    RESIZE_MARGIN = 8
    SNAP_BAR_TOP_ZONE = 48

    STACK_GUIDE = 0
    STACK_IMAGE = 1
    STACK_VIDEO = 2
    STACK_AUDIO = 3

    def __init__(self, initial_paths=None):
        self._ui_initialized = False
        self._is_cleaned_up = False
        self._win32_snap_applied = False
        self._normal_geometry = None

        self.playlist_panel = None
        self.jump_input = None
        self.interval_input = None
        self.osd_window = None
        self.control_bar = None
        self._active_interacting_panel = None

        super().__init__()
        LocalMediaPlayer.ACTIVE_INSTANCES.append(self)

        self._win_num = len(LocalMediaPlayer.ACTIVE_INSTANCES)
        title_suffix = f" #{self._win_num}" if self._win_num > 1 else ""
        self.setWindowTitle(f"MediaPlayer{title_suffix}")
        self.resize(1280, 720)
        self.setMinimumSize(460, 300)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        data_root = get_data_root_dir()
        self.settings_file = os.path.join(data_root, "settings.json")
        if LocalMediaPlayer.SHARED_SETTINGS is None:
            LocalMediaPlayer.SHARED_SETTINGS = load_app_settings(self.settings_file)

        cfg = LocalMediaPlayer.SHARED_SETTINGS
        self.drag_pos = QPoint()
        self._is_dragging_window = False
        self._is_resizing = False
        self._resize_edges = Qt.Edge(0)
        self._resize_start_global = QPoint()
        self._resize_start_geom = QRect()

        self.is_slider_dragging = False
        self.custom_seek_sec = cfg.get("custom_seek_sec", 89)
        init_seek_mode = cfg.get("seek_step_mode", "seek_3")
        self.seek_step_mode = init_seek_mode if init_seek_mode in SEEK_STEP_MODES else "seek_3"
        self._dyn_last_tick_ms: float | None = None
        self._dyn_last_dir: int = 0
        self._dyn_start_ms: float | None = None
        self.playback_rate = float(cfg.get("playback_rate", 1.0))
        init_repeat_mode = cfg.get("repeat_mode")
        if init_repeat_mode not in REPEAT_MODES:
            init_repeat_mode = "all" if bool(cfg.get("is_repeat_all", False)) else "none"
        self.playlist_engine = PlaylistEngine(
            is_shuffle=bool(cfg.get("is_shuffle", False)),
            repeat_mode=init_repeat_mode,
        )
        self.is_always_on_top = bool(cfg.get("always_on_top", False))
        self.is_muted = bool(cfg.get("is_muted", False))
        self._muted_by_solo = False
        self._initial_volume_percent = max(0, min(100, int(cfg.get("volume", 70))))

        self.image_slideshow_interval = max(500, int(cfg.get("image_slideshow_interval", 5000)))
        self.image_timer = QTimer(self)
        self.image_timer.setSingleShot(True)
        self.image_timer.timeout.connect(self._on_media_finished)
        self.is_image_paused = False

        self._settings_save_timer = QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(300)
        self._settings_save_timer.timeout.connect(self._flush_settings_to_disk)

        self._init_media_core()
        self._init_sound_effect()
        self._init_ui()
        self._init_top_level_overlays()
        self._restore_saved_ui_state()
        self._init_global_shortcuts()
        self._init_tray()
        self._position_initial_window()

        self.hover_poll_timer = QTimer(self)
        self.hover_poll_timer.setInterval(45)
        self.hover_poll_timer.timeout.connect(self._poll_mouse_state)
        self.hover_poll_timer.start()

        self.installEventFilter(self)
        for child_w in (
            self.central_widget,
            self.stack,
            self.guide_surface,
            self.guide_card,
            self.video_widget,
            self.image_view.viewport(),
            self.audio_surface,
            self.audio_card,
            self.playlist_panel,
        ):
            child_w.installEventFilter(self)

        self._ui_initialized = True

        if initial_paths:
            QTimer.singleShot(80, lambda: self._append_paths_to_playlist(initial_paths))

    @property
    def playlist(self) -> list[str]:
        return self.playlist_engine.items

    @playlist.setter
    def playlist(self, value: list[str]) -> None:
        self.playlist_engine.items = list(value) if value is not None else []

    @property
    def current_index(self) -> int:
        return self.playlist_engine.current_index

    @current_index.setter
    def current_index(self, value: int) -> None:
        self.playlist_engine.current_index = int(value)

    @property
    def is_shuffle(self) -> bool:
        return self.playlist_engine.is_shuffle

    @is_shuffle.setter
    def is_shuffle(self, value: bool) -> None:
        self.playlist_engine.is_shuffle = bool(value)

    @property
    def repeat_mode(self) -> str:
        return self.playlist_engine.repeat_mode

    @repeat_mode.setter
    def repeat_mode(self, value: str) -> None:
        self.playlist_engine.repeat_mode = value if value in REPEAT_MODES else "none"

    @property
    def is_repeat_all(self) -> bool:
        return self.playlist_engine.is_repeat_all

    @is_repeat_all.setter
    def is_repeat_all(self, value: bool) -> None:
        self.playlist_engine.is_repeat_all = bool(value)

    @property
    def shuffle_order(self) -> list[int]:
        return self.playlist_engine.shuffle_order

    @shuffle_order.setter
    def shuffle_order(self, value: list[int]) -> None:
        self.playlist_engine.shuffle_order = list(value) if value is not None else []

    @property
    def shuffle_pos(self) -> int:
        return self.playlist_engine.shuffle_pos

    @shuffle_pos.setter
    def shuffle_pos(self, value: int) -> None:
        self.playlist_engine.shuffle_pos = int(value)

    def _restore_saved_ui_state(self) -> None:
        cfg = LocalMediaPlayer.SHARED_SETTINGS
        self.image_view.transition_mode = int(cfg.get("transition_mode", 4))
        self.btn_speed.setText(f"{self.playback_rate:.2f}x")
        self.btn_seek_unit.setText(f"{self._get_custom_seek_str()}s")
        self._sync_seek_step_button()
        self._sync_volume_controls()
        self._update_always_on_top_button()
        self._sync_playlist_toggle_button(force=True)

        panels_cfg = cfg.get("panels", {})
        p_cfg = panels_cfg.get("playlist", {}) if isinstance(panels_cfg, dict) else {}
        if isinstance(p_cfg, dict) and self.playlist_panel is not None:
            dw = int(p_cfg.get("dock_width", self.playlist_panel.dock_width))
            bh = int(p_cfg.get("bottom_height", self.playlist_panel.bottom_height))
            self.playlist_panel.dock_width = max(220, min(900, dw))
            self.playlist_panel.bottom_height = max(180, min(1400, bh))
            mode = p_cfg.get("mode", "right")
            if mode in ("right", "bottom", "floating"):
                self.playlist_panel.set_panel_mode(mode, notify=False)

    def _collect_current_settings(self) -> dict:
        saved_muted = (
            bool(LocalMediaPlayer.SHARED_SETTINGS.get("is_muted", False))
            if self._muted_by_solo and isinstance(LocalMediaPlayer.SHARED_SETTINGS, dict)
            else self.is_muted
        )
        return {
            "volume": round(self.audio_output.volume() * 100),
            "is_muted": saved_muted,
            "playback_rate": self.playback_rate,
            "custom_seek_sec": self.custom_seek_sec,
            "seek_step_mode": self.seek_step_mode,
            "transition_mode": self.image_view.transition_mode,
            "image_slideshow_interval": self.image_slideshow_interval,
            "is_shuffle": self.is_shuffle,
            "repeat_mode": self.repeat_mode,
            "is_repeat_all": self.is_repeat_all,
            "always_on_top": self.is_always_on_top,
            "panels": {
                "playlist": {
                    "mode": self.playlist_panel.mode,
                    "dock_width": self.playlist_panel.dock_width,
                    "bottom_height": self.playlist_panel.bottom_height,
                },
            },
        }

    def _schedule_save_settings(self) -> None:
        if not self._ui_initialized or self._is_cleaned_up:
            return
        self._settings_save_timer.start()

    def _flush_settings_to_disk(self) -> None:
        if self._settings_save_timer.isActive():
            self._settings_save_timer.stop()
        LocalMediaPlayer.SHARED_SETTINGS = self._collect_current_settings()
        save_app_settings(self.settings_file, LocalMediaPlayer.SHARED_SETTINGS)

    def showEvent(self, event):
        super().showEvent(event)
        if HAS_WIN32 and not self._win32_snap_applied:
            self._win32_snap_applied = True
            self._enable_windows_aero_snap_style()
            if self.is_always_on_top:
                self._apply_always_on_top_native()

    def _enable_windows_aero_snap_style(self) -> None:
        enable_aero_snap_style(int(self.winId()))

    def _all_overlay_windows(self) -> list:
        return [
            w for w in (
                getattr(self, "control_bar", None),
                getattr(self, "osd_window", None),
                getattr(self, "jump_input", None),
                getattr(self, "interval_input", None),
            )
            if w is not None
        ]

    def _sync_overlay_zorder_native(self, overlay_widget) -> None:
        if not overlay_widget or not overlay_widget.isWindow():
            return
        set_window_topmost(int(overlay_widget.winId()), self.is_always_on_top)

    def _apply_always_on_top_native(self) -> None:
        if set_window_topmost(int(self.winId()), self.is_always_on_top):
            for ov in self._all_overlay_windows():
                if ov.isVisible():
                    self._sync_overlay_zorder_native(ov)
            return

        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.is_always_on_top)
        self.show()

    def _update_always_on_top_button(self) -> None:
        if not hasattr(self, "btn_always_on_top") or self.btn_always_on_top is None:
            return
        self.btn_always_on_top.setProperty("active", "true" if self.is_always_on_top else "false")
        repolish(self.btn_always_on_top)

    def toggle_always_on_top(self) -> None:
        self.is_always_on_top = not self.is_always_on_top
        self._apply_always_on_top_native()
        self._update_always_on_top_button()
        self._schedule_save_settings()
        self.show_osd("항상 위 고정 켜짐 (T)" if self.is_always_on_top else "항상 위 고정 해제됨")

    def _is_input_focused(self) -> bool:
        if QApplication.activeModalWidget() is not None:
            return True
        return isinstance(
            QApplication.focusWidget(),
            (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QAbstractSpinBox),
        )

    def _bind_non_conflicting_shortcut(self, key_str: str, callback) -> QShortcut:
        sc = QShortcut(QKeySequence(key_str), self)
        sc.setContext(Qt.ShortcutContext.WindowShortcut)
        sc.activated.connect(lambda: callback() if not self._is_input_focused() else None)
        return sc

    def spawn_new_player_window(self) -> "LocalMediaPlayer":
        new_win = LocalMediaPlayer()
        cur_geom = self.frameGeometry()
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

        if cur_geom.right() + cur_geom.width() <= avail.right():
            new_win.setGeometry(cur_geom.right() + 1, cur_geom.top(), cur_geom.width(), cur_geom.height())
        else:
            new_win.setGeometry(
                min(avail.right() - 640, cur_geom.left() + 40),
                min(avail.bottom() - 400, cur_geom.top() + 40),
                cur_geom.width(),
                cur_geom.height(),
            )
        new_win.show()
        new_win.activateWindow()
        new_win.show_osd(f"새 플레이어 창 #{len(LocalMediaPlayer.ACTIVE_INSTANCES)} 생성됨")
        return new_win

    def _get_snap_target_rects(self, exclude_widget=None) -> list:
        targets = []
        screen = self.screen() or QApplication.primaryScreen()
        if screen:
            targets.append(screen.availableGeometry())

        for inst in LocalMediaPlayer.ACTIVE_INSTANCES:
            if inst is not exclude_widget and inst.isVisible() and not inst.isMinimized():
                targets.append(inst.frameGeometry())
            panel = inst.playlist_panel
            if (
                panel is not None
                and panel is not exclude_widget
                and panel.isVisible()
                and panel.mode in ("bottom", "floating")
            ):
                targets.append(panel.frameGeometry())
        return targets

    def _position_initial_window(self) -> None:
        if len(LocalMediaPlayer.ACTIVE_INSTANCES) == 1:
            screen = QApplication.primaryScreen()
            if screen:
                avail = screen.availableGeometry()
                x = avail.x() + (avail.width() - self.width()) // 2
                y = avail.y() + (avail.height() - self.height()) // 2
                self.move(x, y)

    def _init_global_shortcuts(self) -> None:
        sc_new_win = QShortcut(QKeySequence("Ctrl+N"), self)
        sc_new_win.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_new_win.activated.connect(self.spawn_new_player_window)

        self._bind_non_conflicting_shortcut("G", self.open_jump_popup)
        self._bind_non_conflicting_shortcut("I", self.open_slideshow_interval_popup)
        self._bind_non_conflicting_shortcut("S", self.solo_this_window_audio)
        self._bind_non_conflicting_shortcut("T", self.toggle_always_on_top)
        self._bind_non_conflicting_shortcut("Ctrl+M", self.toggle_mute)
        self._bind_non_conflicting_shortcut("[", lambda: self.prev_media(force=True))
        self._bind_non_conflicting_shortcut("]", lambda: self.next_media(force=True))
        self._bind_non_conflicting_shortcut("Ctrl+Shift+Up", lambda: self.move_playlist_item(-1))
        self._bind_non_conflicting_shortcut("Ctrl+Shift+Down", lambda: self.move_playlist_item(1))
        self._bind_non_conflicting_shortcut("N", self.cycle_seek_step_mode)

    def _init_media_core(self) -> None:
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.audio_output.setVolume(self._initial_volume_percent / 100.0)
        self.audio_output.setMuted(self.is_muted)

        self.player.mediaStatusChanged.connect(self._on_media_status_changed)
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.errorOccurred.connect(self._on_player_error)

    def _on_player_error(self, error, error_string: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            self.show_osd(f"미디어 재생 오류: {error_string}", duration=3500)

    def _init_sound_effect(self) -> None:
        self.sound_path = resolve_asset_path("transition.wav")
        if not os.path.isfile(self.sound_path):
            try:
                ensure_default_transition_sound(self.sound_path)
            except PermissionError:
                pass

        self.transition_sound = QSoundEffect(self)
        if os.path.exists(self.sound_path):
            self.transition_sound.setSource(QUrl.fromLocalFile(self.sound_path))
            self.transition_sound.setVolume(0.65)

    def play_transition_sfx(self) -> None:
        if self.transition_sound.source().isValid():
            if self.transition_sound.isPlaying():
                self.transition_sound.stop()
            self.transition_sound.play()

    def _get_custom_seek_str(self) -> str:
        if float(self.custom_seek_sec).is_integer():
            return str(int(self.custom_seek_sec))
        return f"{self.custom_seek_sec:.1f}"

    def _get_interval_sec_str(self) -> str:
        sec = self.image_slideshow_interval / 1000.0
        if sec.is_integer():
            return str(int(sec))
        return f"{sec:.1f}"

    def _build_startup_command(self, target_media_path: str) -> str:
        return build_startup_command(target_media_path, os.path.dirname(os.path.abspath(__file__)))

    def get_startup_registered_file(self) -> str:
        return get_startup_registered_file(has_winreg=HAS_WINREG, winreg_mod=winreg)

    def set_startup_auto_play(self, file_path: str) -> None:
        ok, msg = set_startup_auto_play(
            file_path,
            os.path.dirname(os.path.abspath(__file__)),
            has_winreg=HAS_WINREG,
            winreg_mod=winreg,
        )
        self.show_osd(msg, duration=3500 if ok or "실패" in msg else 2000)

    def register_current_file_for_startup(self) -> None:
        if 0 <= self.current_index < len(self.playlist):
            self.set_startup_auto_play(self.playlist[self.current_index])
        else:
            self.show_osd("재생 중인 로컬 파일이 없습니다. 먼저 파일을 재생하거나 선택하세요.")

    def select_and_register_startup_file(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS))
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "부팅 시 자동 재생할 미디어 파일 선택",
            "",
            f"Media & Image Files ({patterns});;All Files (*.*)",
        )
        if file_path:
            self.set_startup_auto_play(file_path)

    def remove_startup_auto_play(self) -> None:
        ok, msg = remove_startup_auto_play(has_winreg=HAS_WINREG, winreg_mod=winreg)
        if msg:
            self.show_osd(msg, duration=3000 if ok else 2000)

    def _build_guide_page(self) -> QWidget:
        root = QWidget(self)
        root.setObjectName("guideRoot")
        root.setMouseTracking(True)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(32, 32, 32, 32)
        outer.addStretch(1)

        # 포컬 #1: Darkroom 1px Warm Rim-Light 적용 가이드 카드
        self.guide_card = WarmRimFrame("--radius-card", root)
        self.guide_card.setObjectName("guideCard")
        self.guide_card.setMaximumWidth(640)

        card_layout = QVBoxLayout(self.guide_card)
        card_layout.setContentsMargins(28, 24, 28, 24)
        card_layout.setSpacing(16)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        header_row.addWidget(EmberDotWidget(active=True, parent=self.guide_card))
        badge_lbl = QLabel("Local Darkroom Player", self.guide_card)
        badge_lbl.setProperty("role", "muted")
        header_row.addWidget(badge_lbl)
        header_row.addStretch()
        card_layout.addLayout(header_row)

        title_lbl = QLabel("MediaPlayer", self.guide_card)
        title_lbl.setProperty("role", "editorial")
        card_layout.addWidget(title_lbl)

        desc_lbl = QLabel(
            "동영상(MP4, MKV, WEBM), 오디오(MP3, FLAC, WAV), 이미지(PNG, JPG, WEBP) 파일이나 "
            "폴더를 창으로 끌어다 놓거나 아래 버튼으로 바로 재생하세요.",
            self.guide_card,
        )
        desc_lbl.setWordWrap(True)
        desc_lbl.setProperty("role", "secondary")
        card_layout.addWidget(desc_lbl)

        cta_row = QHBoxLayout()
        cta_row.setSpacing(12)
        btn_open_files = QPushButton("파일 열기", self.guide_card)
        btn_open_files.setProperty("role", "cta-primary")
        btn_open_files.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_open_files.clicked.connect(self.open_files_dialog)

        btn_open_folder = QPushButton("폴더 열기", self.guide_card)
        btn_open_folder.setProperty("role", "cta-ghost")
        btn_open_folder.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_open_folder.clicked.connect(self.open_folder_dialog)

        cta_row.addWidget(btn_open_files)
        cta_row.addWidget(btn_open_folder)
        cta_row.addStretch()
        card_layout.addLayout(cta_row)

        sep = QFrame(self.guide_card)
        sep.setProperty("role", "hairline-h")
        sep.setFrameShape(QFrame.Shape.HLine)
        card_layout.addWidget(sep)

        shortcut_grid = QGridLayout()
        shortcut_grid.setHorizontalSpacing(16)
        shortcut_grid.setVerticalSpacing(8)
        shortcuts = [
            ("Space", "재생 / 일시정지"),
            ("← / →", "탐색 (N 전환) · 이미지 넘김"),
            ("Shift + ← / →", "가속 다이내믹 탐색 (1→10초)"),
            ("1 / 2 / 3 / 4", "이미지 전환 프리셋"),
            ("I", "슬라이드쇼 간격 설정"),
            ("Tab", "재생목록 패널 토글"),
            ("Ctrl + N / S", "새 창 열기 / 이 창만 듣기"),
            ("T / Alt+Enter", "항상 위 / 전체화면"),
        ]
        for idx, (key_txt, desc_txt) in enumerate(shortcuts):
            row_idx = idx // 2
            col_base = (idx % 2) * 2
            k_lbl = QLabel(key_txt, self.guide_card)
            k_lbl.setProperty("role", "mono-badge")
            d_lbl = QLabel(desc_txt, self.guide_card)
            d_lbl.setProperty("role", "muted")
            shortcut_grid.addWidget(k_lbl, row_idx, col_base)
            shortcut_grid.addWidget(d_lbl, row_idx, col_base + 1)
        shortcut_grid.setColumnStretch(1, 1)
        shortcut_grid.setColumnStretch(3, 1)
        card_layout.addLayout(shortcut_grid)

        row_wrap = QHBoxLayout()
        row_wrap.addStretch(1)
        row_wrap.addWidget(self.guide_card, stretch=0)
        row_wrap.addStretch(1)
        outer.addLayout(row_wrap)
        outer.addStretch(1)
        return root

    def _build_audio_page(self) -> QWidget:
        root = QWidget(self)
        root.setObjectName("audioRoot")
        root.setMouseTracking(True)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(32, 32, 32, 80)
        outer.addStretch(1)

        self.audio_card = QFrame(root)
        self.audio_card.setObjectName("audioCard")
        self.audio_card.setMaximumWidth(560)

        card_layout = QVBoxLayout(self.audio_card)
        card_layout.setContentsMargins(28, 24, 28, 24)
        card_layout.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.audio_ember_dot = EmberDotWidget(active=True, parent=self.audio_card)
        top_row.addWidget(self.audio_ember_dot)
        badge = QLabel("Audio Playback", self.audio_card)
        badge.setProperty("role", "filament-badge")
        top_row.addWidget(badge)
        top_row.addStretch()
        card_layout.addLayout(top_row)

        self.audio_title_label = QLabel("재생 대기 중", self.audio_card)
        self.audio_title_label.setProperty("role", "editorial")
        self.audio_title_label.setWordWrap(True)
        card_layout.addWidget(self.audio_title_label)

        self.audio_meta_label = QLabel(
            "[Space] 일시정지/재생   |   [← / →] 탐색(N 전환)   |   [Shift + ← / →] 가속 탐색",
            self.audio_card,
        )
        self.audio_meta_label.setProperty("role", "secondary")
        self.audio_meta_label.setWordWrap(True)
        card_layout.addWidget(self.audio_meta_label)

        row_wrap = QHBoxLayout()
        row_wrap.addStretch(1)
        row_wrap.addWidget(self.audio_card, stretch=0)
        row_wrap.addStretch(1)
        outer.addLayout(row_wrap)
        outer.addStretch(1)
        return root

    def _init_ui(self) -> None:
        self.central_widget = QWidget(self)
        self.central_widget.setMouseTracking(True)
        self.setCentralWidget(self.central_widget)

        self.main_layout = QHBoxLayout(self.central_widget)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

        self.stack = QStackedWidget(self)
        self.stack.setMouseTracking(True)
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.guide_surface = self._build_guide_page()
        self.stack.addWidget(self.guide_surface)  # STACK_GUIDE = 0

        self.image_view = AnimatedGraphicsView(self)
        self.stack.addWidget(self.image_view)  # STACK_IMAGE = 1

        self.video_widget = QVideoWidget(self)
        self.video_widget.setMouseTracking(True)
        self.video_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.player.setVideoOutput(self.video_widget)
        self.stack.addWidget(self.video_widget)  # STACK_VIDEO = 2

        self.audio_surface = self._build_audio_page()
        self.stack.addWidget(self.audio_surface)  # STACK_AUDIO = 3

        self.main_layout.addWidget(self.stack, stretch=1)

        # 재생목록 도킹/분리 패널
        self.playlist_panel = DetachablePanel(self, "재생목록", default_dock_width=320)
        self.playlist_widget = QListWidget(self.playlist_panel)
        self.playlist_widget.setProperty("role", "playlist")
        self.playlist_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.playlist_widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.playlist_widget.itemDoubleClicked.connect(self._on_playlist_item_double_clicked)
        self.playlist_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.playlist_widget.customContextMenuRequested.connect(
            lambda pos: self.show_context_menu(self.playlist_widget.mapToGlobal(pos))
        )

        self.sc_playlist_delete = QShortcut(QKeySequence("Delete"), self.playlist_widget)
        self.sc_playlist_delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.sc_playlist_delete.activated.connect(self.remove_selected_playlist_items)

        self.playlist_panel.set_content_widget(self.playlist_widget)
        self.playlist_panel.hide()
        self.main_layout.addWidget(self.playlist_panel, stretch=0)

    def _create_toolbar_separator(self) -> QFrame:
        sep = QFrame(self.cb_container)
        sep.setProperty("role", "toolbar-sep")
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setFixedWidth(1)
        sep.setFixedHeight(20)
        return sep

    def _init_top_level_overlays(self) -> None:
        """재생바(control_bar), OSD, 입력 팝업을 소유(Owned) Tool 창으로 구성한다."""
        overlay_flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        osd_flags = (
            overlay_flags
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )

        self.osd_window = QWidget(self, osd_flags)
        self.osd_window.setObjectName("overlayTransparent")
        self.osd_window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.osd_window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.osd_window.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        osd_layout = QVBoxLayout(self.osd_window)
        osd_layout.setContentsMargins(0, 0, 0, 0)

        self.osd_label = QLabel(self.osd_window)
        self.osd_label.setObjectName("osdLabel")
        self.osd_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        osd_layout.addWidget(self.osd_label)
        self.osd_window.hide()

        self.osd_timer = QTimer(self)
        self.osd_timer.setSingleShot(True)
        self.osd_timer.timeout.connect(self.osd_window.hide)

        self.jump_input = QLineEdit(self)
        self.jump_input.setProperty("role", "darkroom-input")
        self.jump_input.setWindowFlags(overlay_flags)
        self.jump_input.setPlaceholderText("탐색 단위(초) 입력 (예: 89, 30) 후 Enter")
        self.jump_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.jump_input.setFixedSize(380, 48)
        self.jump_input.returnPressed.connect(self._execute_custom_jump)
        self.jump_input.textChanged.connect(lambda: self._clear_input_error(self.jump_input))
        self.jump_input.installEventFilter(self)
        self.jump_input.hide()

        self.interval_input = QLineEdit(self)
        self.interval_input.setProperty("role", "darkroom-input")
        self.interval_input.setWindowFlags(overlay_flags)
        self.interval_input.setPlaceholderText("이미지 자동 넘김 시간(초) 입력 (예: 5, 3.5) 후 Enter")
        self.interval_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.interval_input.setFixedSize(420, 48)
        self.interval_input.returnPressed.connect(self._execute_slideshow_interval)
        self.interval_input.textChanged.connect(lambda: self._clear_input_error(self.interval_input))
        self.interval_input.installEventFilter(self)
        self.interval_input.hide()

        self.control_bar = QWidget(self, overlay_flags)
        self.control_bar.setObjectName("overlayTransparent")
        self.control_bar.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.control_bar.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.control_bar.setFixedHeight(56)

        cb_outer = QVBoxLayout(self.control_bar)
        cb_outer.setContentsMargins(0, 0, 0, 0)

        # 포컬 #2: Darkroom 1px Warm Rim-Light 적용 플로팅 컨트롤 바
        self.cb_container = WarmRimFrame("--radius-card", self.control_bar)
        self.cb_container.setObjectName("cbContainer")
        cb_layout = QHBoxLayout(self.cb_container)
        cb_layout.setContentsMargins(12, 6, 12, 6)
        cb_layout.setSpacing(6)

        self.btn_play_pause = QPushButton("일시정지", self.cb_container)
        self.btn_play_pause.setProperty("role", "cb-play")
        self.btn_play_pause.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_play_pause.setToolTip("재생 / 일시정지 (Space)")
        self.btn_play_pause.clicked.connect(self.toggle_play_pause)

        self.lbl_current_time = QLabel("00:00", self.cb_container)
        self.lbl_current_time.setProperty("role", "cb-time")
        self.lbl_current_time.setMinimumWidth(44)
        self.lbl_current_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal, self.cb_container)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        self.seek_slider.valueChanged.connect(self._on_slider_value_changed)

        self.lbl_total_time = QLabel("00:00", self.cb_container)
        self.lbl_total_time.setProperty("role", "cb-time")
        self.lbl_total_time.setMinimumWidth(44)
        self.lbl_total_time.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.btn_mute = QPushButton("음량", self.cb_container)
        self.btn_mute.setProperty("role", "cb-btn")
        self.btn_mute.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mute.setToolTip("음소거 토글 (Ctrl+M) · 이 창만 듣기 (S)")
        self.btn_mute.clicked.connect(self.toggle_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal, self.cb_container)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(64)
        self.volume_slider.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.volume_slider.setToolTip("볼륨 조절 (↑/↓ 또는 마우스 휠)")
        self.volume_slider.valueChanged.connect(self._on_volume_slider_changed)

        self.btn_speed = QPushButton("1.00x", self.cb_container)
        self.btn_speed.setProperty("role", "cb-btn")
        self.btn_speed.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_speed.setToolTip("클릭 시 1.00x 복원 (C/X로 배속 조절)")
        self.btn_speed.clicked.connect(lambda: self.adjust_playback_rate(reset=True))

        self.btn_seek_unit = QPushButton(f"{self._get_custom_seek_str()}s", self.cb_container)
        self.btn_seek_unit.setProperty("role", "cb-btn")
        self.btn_seek_unit.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_seek_unit.setToolTip("사용자 지정 탐색 단위 설정 (G)")
        self.btn_seek_unit.clicked.connect(self.open_jump_popup)

        self.btn_seek_step = QPushButton("⏱3s", self.cb_container)
        self.btn_seek_step.setProperty("role", "cb-btn")
        self.btn_seek_step.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_seek_step.setToolTip("탐색 단위 순환 전환 (N)")
        self.btn_seek_step.clicked.connect(self.cycle_seek_step_mode)

        self.btn_new_win = QPushButton("새 창", self.cb_container)
        self.btn_new_win.setProperty("role", "cb-btn")
        self.btn_new_win.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_new_win.setToolTip("새 플레이어 창 추가 열기 (Ctrl+N)")
        self.btn_new_win.clicked.connect(self.spawn_new_player_window)

        self.btn_always_on_top = QPushButton("항상 위", self.cb_container)
        self.btn_always_on_top.setProperty("role", "cb-btn")
        self.btn_always_on_top.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_always_on_top.setToolTip("항상 위 고정 토글 (T)")
        self.btn_always_on_top.clicked.connect(self.toggle_always_on_top)

        self.btn_fullscreen = QPushButton("전체화면", self.cb_container)
        self.btn_fullscreen.setProperty("role", "cb-btn")
        self.btn_fullscreen.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_fullscreen.setToolTip("전체화면 / 창 모드 전환 (Alt+Enter)")
        self.btn_fullscreen.clicked.connect(lambda: self.toggle_fullscreen())

        self.btn_plist_toggle = QPushButton("목록", self.cb_container)
        self.btn_plist_toggle.setProperty("role", "cb-btn")
        self.btn_plist_toggle.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_plist_toggle.setToolTip("재생목록 열기/닫기 (Tab)")
        self.btn_plist_toggle.clicked.connect(self._toggle_playlist_panel)

        cb_layout.addWidget(self.btn_play_pause)
        cb_layout.addWidget(self.lbl_current_time)
        cb_layout.addWidget(self.seek_slider, stretch=1)
        cb_layout.addWidget(self.lbl_total_time)

        cb_layout.addWidget(self._create_toolbar_separator())
        cb_layout.addWidget(self.btn_mute)
        cb_layout.addWidget(self.volume_slider)

        cb_layout.addWidget(self._create_toolbar_separator())
        cb_layout.addWidget(self.btn_speed)
        cb_layout.addWidget(self.btn_seek_unit)
        cb_layout.addWidget(self.btn_seek_step)

        cb_layout.addWidget(self._create_toolbar_separator())
        cb_layout.addWidget(self.btn_new_win)
        cb_layout.addWidget(self.btn_always_on_top)
        cb_layout.addWidget(self.btn_fullscreen)
        cb_layout.addWidget(self.btn_plist_toggle)

        cb_outer.addWidget(self.cb_container)
        self.control_bar.hide()

    def _clear_input_error(self, line_edit: QLineEdit) -> None:
        if line_edit.property("state") == "error":
            line_edit.setProperty("state", "")
            repolish(line_edit)

    def _style_popup_menu(self, menu: QMenu) -> None:
        menu.setWindowFlags(
            menu.windowFlags()
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def _init_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(self)
        icon_path = resolve_app_icon_path()
        app_icon = build_multi_size_qicon(icon_path)
        if app_icon.isNull():
            app_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)

        QApplication.instance().setWindowIcon(app_icon)
        self.tray_icon.setIcon(app_icon)
        self.setWindowIcon(app_icon)
        self.tray_icon.setToolTip("MediaPlayer - 대기 중")

        tray_menu = QMenu()
        self._style_popup_menu(tray_menu)
        act_show = QAction("열기 / 포커스", self)
        act_show.triggered.connect(self._restore_from_tray)

        act_new = QAction("새 플레이어 창 열기", self)
        act_new.triggered.connect(self.spawn_new_player_window)

        act_quit = QAction("전체 종료", self)
        act_quit.triggered.connect(self.quit_all_instances)

        tray_menu.addAction(act_show)
        tray_menu.addAction(act_new)
        tray_menu.addSeparator()
        tray_menu.addAction(act_quit)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        if len(LocalMediaPlayer.ACTIVE_INSTANCES) == 1:
            self.tray_icon.show()

    def _detect_resize_edges(self, global_pos: QPoint) -> Qt.Edge:
        if self.isFullScreen() or self.isMaximized():
            return Qt.Edge(0)
        return detect_rect_resize_edges(self.frameGeometry(), global_pos, margin=self.RESIZE_MARGIN)

    def _update_cursor_for_edges(self, edges: Qt.Edge) -> None:
        shape = cursor_shape_for_edges(edges)
        if shape is None:
            self.unsetCursor()
        else:
            self.setCursor(shape)

    def _perform_manual_resize(self, global_pos: QPoint) -> None:
        delta = global_pos - self._resize_start_global
        g = compute_resized_rect(
            self._resize_start_geom,
            self._resize_edges,
            delta,
            self.minimumWidth(),
            self.minimumHeight(),
        )
        self.setGeometry(g)

    def _is_cursor_over_this_window(self, cursor_global: QPoint) -> bool:
        if HAS_WIN32:
            allowed_hwnds = {int(self.winId())}
            if self.playlist_panel and self.playlist_panel.isVisible() and self.playlist_panel.isWindow():
                allowed_hwnds.add(int(self.playlist_panel.winId()))
            for ov in self._all_overlay_windows():
                if ov and ov.isVisible() and ov.isWindow():
                    allowed_hwnds.add(int(ov.winId()))
            res = is_cursor_over_hwnds(cursor_global.x(), cursor_global.y(), allowed_hwnds)
            if res is not None:
                return res
        top_w = QApplication.topLevelAt(cursor_global)
        return (
            top_w is self
            or top_w is self.playlist_panel
            or top_w in self._all_overlay_windows()
        )

    def _poll_mouse_state(self) -> None:
        if not self._ui_initialized or not self.isVisible() or self.isMinimized():
            if self.control_bar and self.control_bar.isVisible():
                self.control_bar.hide()
            return

        cursor_global = QCursor.pos()
        cursor_over_self = self._is_cursor_over_this_window(cursor_global)

        if not self._is_resizing and not self._active_interacting_panel and (
            QApplication.mouseButtons() == Qt.MouseButton.NoButton
        ):
            if cursor_over_self:
                panel_edge_found = False
                panel = self.playlist_panel
                if panel and panel.isVisible():
                    p_edges = panel.detect_panel_resize_edges(cursor_global)
                    if p_edges:
                        panel.update_panel_cursor(p_edges)
                        if panel.mode == "right":
                            self._update_cursor_for_edges(p_edges)
                        panel_edge_found = True
                    else:
                        panel.unsetCursor()

                if not panel_edge_found:
                    main_edges = self._detect_resize_edges(cursor_global)
                    if main_edges:
                        self._update_cursor_for_edges(main_edges)
                    else:
                        self.unsetCursor()
            else:
                self.unsetCursor()

        if not self.control_bar:
            return
        if self.stack.currentIndex() not in (self.STACK_VIDEO, self.STACK_AUDIO):
            if self.control_bar.isVisible():
                self.control_bar.hide()
            return

        if cursor_over_self:
            video_tl = self.stack.mapToGlobal(QPoint(0, 0))
            video_rect = QRect(video_tl.x(), video_tl.y(), self.stack.width(), self.stack.height())
            if video_rect.contains(cursor_global):
                bottom_threshold = video_rect.bottom() - 95
                if cursor_global.y() >= bottom_threshold:
                    if not self.control_bar.isVisible():
                        self._reposition_control_bar()
                        self.control_bar.show()
                        self._sync_overlay_zorder_native(self.control_bar)
                    return

        if not self.is_slider_dragging and self.control_bar.isVisible():
            self.control_bar.hide()

    def _hide_all_input_popups(self) -> None:
        for inp in (self.jump_input, self.interval_input):
            if inp and inp.isVisible():
                inp.hide()

    def _reposition_control_bar(self) -> None:
        if not self.control_bar or not self._ui_initialized:
            return
        video_global_tl = self.stack.mapToGlobal(QPoint(0, 0))
        vw = self.stack.width()
        vh = self.stack.height()

        min_w = min(240, max(120, vw - 12))
        bar_w = max(0, min(vw, min(max(min_w, vw - 24), 1040)))
        compact = bar_w < 820
        self.volume_slider.setVisible(not compact)
        self.btn_new_win.setText("창+" if compact else "새 창")
        self.btn_always_on_top.setText("고정" if compact else "항상 위")
        self.btn_fullscreen.setText("전체" if compact else "전체화면")

        bar_x = video_global_tl.x() + (vw - bar_w) // 2
        bar_y = video_global_tl.y() + vh - self.control_bar.height() - 22

        self.control_bar.setFixedWidth(bar_w)
        self.control_bar.move(bar_x, bar_y)

    def _sync_attached_bottom_panels(self) -> None:
        if not self._ui_initialized:
            return
        panel = self.playlist_panel
        if panel and panel.isVisible() and panel.mode == "bottom":
            panel.sync_bottom_geometry()

    def _on_position_changed(self, position_ms: int) -> None:
        if not self.is_slider_dragging:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(position_ms)
            self.seek_slider.blockSignals(False)
            self.lbl_current_time.setText(format_ms_to_time(position_ms))

    def _on_duration_changed(self, duration_ms: int) -> None:
        self.seek_slider.blockSignals(True)
        if duration_ms <= 0:
            self.seek_slider.setEnabled(False)
            self.seek_slider.setRange(0, 0)
            self.lbl_current_time.setText("00:00")
            self.lbl_total_time.setText("00:00")
        else:
            self.seek_slider.setEnabled(True)
            self.seek_slider.setRange(0, duration_ms)
            self.lbl_total_time.setText(format_ms_to_time(duration_ms))
        self.seek_slider.blockSignals(False)

    def _on_slider_pressed(self) -> None:
        self.is_slider_dragging = True

    def _on_slider_moved(self, pos_ms: int) -> None:
        self.lbl_current_time.setText(format_ms_to_time(pos_ms))

    def _on_slider_value_changed(self, val: int) -> None:
        if not self.is_slider_dragging:
            self.player.setPosition(val)
            self.lbl_current_time.setText(format_ms_to_time(val))

    def _on_slider_released(self) -> None:
        self.is_slider_dragging = False
        target_ms = self.seek_slider.value()
        self.player.setPosition(target_ms)
        self.show_osd(f"이동: {format_ms_to_time(target_ms)} / {format_ms_to_time(self.player.duration())}")

    def _sync_volume_controls(self) -> None:
        vol_pct = round(self.audio_output.volume() * 100)
        if hasattr(self, "volume_slider") and self.volume_slider:
            self.volume_slider.blockSignals(True)
            self.volume_slider.setValue(0 if self.is_muted else vol_pct)
            self.volume_slider.blockSignals(False)
        if hasattr(self, "btn_mute") and self.btn_mute:
            is_silent = self.is_muted or vol_pct == 0
            self.btn_mute.setText("무음" if is_silent else "음량")
            self.btn_mute.setProperty("active", "true" if is_silent else "false")
            repolish(self.btn_mute)

    def _on_volume_slider_changed(self, value: int) -> None:
        self._set_exact_volume(value)

    def toggle_mute(self) -> None:
        self._muted_by_solo = False
        self.is_muted = not self.is_muted
        self.audio_output.setMuted(self.is_muted)
        self._sync_volume_controls()
        self._schedule_save_settings()
        vol_pct = round(self.audio_output.volume() * 100)
        self.show_osd("음소거 됨" if self.is_muted else f"음소거 해제 ({vol_pct}%)")

    def solo_this_window_audio(self) -> None:
        """현재 창만 소리 켜고 열려 있는 다른 플레이어 창은 모두 음소거한다."""
        self._muted_by_solo = False
        self.is_muted = False
        if round(self.audio_output.volume() * 100) == 0:
            self.audio_output.setVolume(0.7)
        self.audio_output.setMuted(False)
        self._sync_volume_controls()

        muted_others = 0
        for inst in LocalMediaPlayer.ACTIVE_INSTANCES:
            if inst is not self and not inst._is_cleaned_up:
                inst._muted_by_solo = True
                inst.is_muted = True
                inst.audio_output.setMuted(True)
                inst._sync_volume_controls()
                muted_others += 1

        self._schedule_save_settings()
        if muted_others > 0:
            self.show_osd(f"이 창만 소리 듣기 활성화 (다른 {muted_others}개 창 음소거)")
        else:
            self.show_osd(f"이 창 소리 활성화 ({round(self.audio_output.volume() * 100)}%)")

    def _sync_playlist_toggle_button(self, force: bool = False) -> None:
        if not hasattr(self, "btn_plist_toggle") or self.btn_plist_toggle is None:
            return
        is_open = bool(self.playlist_panel and self.playlist_panel.isVisible())
        target_val = "true" if is_open else "false"
        if force or self.btn_plist_toggle.property("active") != target_val:
            self.btn_plist_toggle.setProperty("active", target_val)
            repolish(self.btn_plist_toggle)

    def _toggle_playlist_panel(self) -> None:
        if self.playlist_panel.isVisible():
            self.playlist_panel.hide_panel()
            self.show_osd("재생목록 숨김 (Tab 키로 다시 열기)")
        else:
            self.playlist_panel.show_panel()
            self.show_osd("재생목록 열림")
        self._sync_playlist_toggle_button()
        QTimer.singleShot(25, self._force_layout_sync)

    def _set_panel_layout_mode(self, mode: str) -> None:
        if not self.playlist_panel:
            return
        self.playlist_panel.set_panel_mode(mode)
        if not self.playlist_panel.isVisible():
            self.playlist_panel.show_panel()
        self._sync_playlist_toggle_button()

    def show_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        self._style_popup_menu(menu)

        is_playing = (
            self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            if self.stack.currentIndex() in (self.STACK_VIDEO, self.STACK_AUDIO)
            else not self.is_image_paused
        )
        act_play = menu.addAction(f"{'일시정지' if is_playing else '재생'}\tSpace")
        act_play.triggered.connect(self.toggle_play_pause)

        act_prev = menu.addAction("이전 미디어 (강제 넘김)\t[ / PageUp")
        act_prev.triggered.connect(lambda: self.prev_media(force=True))

        act_next = menu.addAction("다음 미디어 (강제 넘김)\t] / PageDown")
        act_next.triggered.connect(lambda: self.next_media(force=True))

        sec_str = self._get_custom_seek_str()
        step_ms, step_prefix = self._get_current_seek_step_ms()
        step_sec_f = step_ms / 1000.0
        step_str = str(int(step_sec_f)) if step_sec_f.is_integer() else f"{step_sec_f:.1f}"

        seek_menu = menu.addMenu(f"정밀 탐색 및 배속 ({self.playback_rate:.2f}x · {step_str}초)")
        self._style_popup_menu(seek_menu)
        seek_menu.addAction(
            f"{step_str}초 뒤로 (이전 이미지)\t←",
            lambda: self.seek_relative(-step_ms, label_prefix=step_prefix),
        )
        seek_menu.addAction(
            f"{step_str}초 앞으로 (다음 이미지)\t→",
            lambda: self.seek_relative(step_ms, label_prefix=step_prefix),
        )
        seek_menu.addAction("10초 뒤로\tCtrl+←", lambda: self.seek_relative(-10000))
        seek_menu.addAction("10초 앞으로\tCtrl+→", lambda: self.seek_relative(10000))
        seek_menu.addAction("가속 뒤로 탐색\tShift+←", lambda: self.seek_dynamic(-1))
        seek_menu.addAction("가속 앞으로 탐색\tShift+→", lambda: self.seek_dynamic(1))
        seek_menu.addSeparator()
        seek_menu.addAction(f"탐색 단위 순환 전환 ({step_str}초)\tN", self.cycle_seek_step_mode)
        seek_menu.addAction(f"[{sec_str}초] 사용자 지정 단위 설정...\tG", self.open_jump_popup)
        seek_menu.addSeparator()
        for rate in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
            act_rate = QAction(f"{rate:.2f}x 배속", seek_menu, checkable=True)
            act_rate.setChecked(abs(self.playback_rate - rate) < 0.01)
            act_rate.triggered.connect(lambda checked=False, r=rate: self._set_exact_playback_rate(r))
            seek_menu.addAction(act_rate)
        seek_menu.addSeparator()
        seek_menu.addAction("0.25배속 빠르게\tC", lambda: self.adjust_playback_rate(0.25))
        seek_menu.addAction("0.25배속 느리게\tX", lambda: self.adjust_playback_rate(-0.25))
        seek_menu.addAction("1.00x 기본 배속 복원\tZ", lambda: self.adjust_playback_rate(reset=True))

        vol_label = "음소거" if self.is_muted else f"{round(self.audio_output.volume() * 100)}%"
        mode_menu = menu.addMenu(f"재생 모드 및 볼륨 ({self._get_mode_short_label()} · {vol_label})")
        self._style_popup_menu(mode_menu)
        for s_flag, r_mode, m_title in (
            (False, "none", "순차 · 1회 재생"),
            (False, "all", "순차 · 전체 반복"),
            (False, "one", "순차 · 1곡 반복"),
            (True, "none", "셔플 · 1회 재생"),
            (True, "all", "셔플 · 전체 반복"),
            (True, "one", "셔플 · 1곡 반복"),
        ):
            act_m = QAction(m_title, mode_menu, checkable=True)
            act_m.setChecked(self.is_shuffle == s_flag and self.repeat_mode == r_mode)
            act_m.triggered.connect(lambda checked=False, sf=s_flag, rm=r_mode: self._set_matrix_mode(sf, rm))
            mode_menu.addAction(act_m)
        mode_menu.addSeparator()
        act_mute = QAction("음소거\tCtrl+M", mode_menu, checkable=True)
        act_mute.setChecked(self.is_muted)
        act_mute.triggered.connect(self.toggle_mute)
        mode_menu.addAction(act_mute)
        mode_menu.addAction("이 창만 소리 듣기 (Solo)\tS", self.solo_this_window_audio)
        mode_menu.addSeparator()
        mode_menu.addAction("볼륨 +5%\t↑ / 휠 업", lambda: self.change_volume(5))
        mode_menu.addAction("볼륨 -5%\t↓ / 휠 다운", lambda: self.change_volume(-5))
        for v in (100, 70, 50, 25, 0):
            mode_menu.addAction(f"볼륨 {v}% 설정", lambda checked=False, val=v: self._set_exact_volume(val))

        interval_str = self._get_interval_sec_str()
        fx_menu = menu.addMenu(f"이미지 전환 효과 (모드 {self.image_view.transition_mode} · {interval_str}초)")
        self._style_popup_menu(fx_menu)
        fx_menu.addAction(f"[{interval_str}초] 자동 넘김 시간 설정...\tI", self.open_slideshow_interval_popup)
        fx_menu.addSeparator()
        fx_names = {
            1: "모드 1: 즉시 전환 (Instant)\t1",
            2: "모드 2: 크로스페이드 (Cross-Fade)\t2",
            3: "모드 3: 시네마틱 줌 (Cinematic Zoom)\t3",
            4: "모드 4: 모서리 책장 넘기기 (뒷면 투영)\t4",
        }
        for mode_idx, label in fx_names.items():
            act_fx = QAction(label, fx_menu, checkable=True)
            act_fx.setChecked(self.image_view.transition_mode == mode_idx)
            act_fx.triggered.connect(lambda checked=False, m=mode_idx: self.set_transition_preset(m))
            fx_menu.addAction(act_fx)

        menu.addSeparator()

        menu.addAction("로컬 파일 추가 열기 (동영상, 오디오, 이미지)...", self.open_files_dialog)
        menu.addAction("폴더 통째로 추가...", self.open_folder_dialog)

        plist_menu = menu.addMenu(f"재생목록 패널 ({len(self.playlist)}개)")
        self._style_popup_menu(plist_menu)
        act_plist_vis = QAction("재생목록 표시 / 숨기기\tTab", plist_menu, checkable=True)
        act_plist_vis.setChecked(self.playlist_panel.isVisible())
        act_plist_vis.triggered.connect(self._toggle_playlist_panel)
        plist_menu.addAction(act_plist_vis)
        plist_menu.addSeparator()
        plist_menu.addAction("우측에 결합", lambda: self._set_panel_layout_mode("right"))
        plist_menu.addAction("하단에 결합 (폭 맞춤)", lambda: self._set_panel_layout_mode("bottom"))
        plist_menu.addAction("독립 창으로 분리", lambda: self._set_panel_layout_mode("floating"))
        plist_menu.addSeparator()
        has_items = len(self.playlist) > 0
        cur_row = self.playlist_widget.currentRow()
        has_sel = cur_row >= 0 or bool(self.playlist_widget.selectedIndexes())
        act_remove = plist_menu.addAction("선택 항목 제거\tDel", self.remove_selected_playlist_items)
        act_move_up = plist_menu.addAction("위로 이동\tCtrl+Shift+↑", lambda: self.move_playlist_item(-1))
        act_move_down = plist_menu.addAction("아래로 이동\tCtrl+Shift+↓", lambda: self.move_playlist_item(1))
        act_clear = plist_menu.addAction("재생목록 비우기", self.clear_playlist)
        act_remove.setEnabled(has_items and has_sel)
        act_move_up.setEnabled(has_items and cur_row > 0)
        act_move_down.setEnabled(has_items and 0 <= cur_row < len(self.playlist) - 1)
        act_clear.setEnabled(has_items)

        menu.addSeparator()

        reg_file = self.get_startup_registered_file()
        reg_status = os.path.basename(reg_file) if reg_file else "미설정"
        startup_menu = menu.addMenu(f"부팅 시 자동 실행 설정 [{reg_status}]")
        self._style_popup_menu(startup_menu)
        startup_menu.addAction("현재 재생 파일을 부팅 자동 재생으로 등록", self.register_current_file_for_startup)
        startup_menu.addAction("부팅 자동 재생 파일 직접 선택...", self.select_and_register_startup_file)
        startup_menu.addSeparator()
        act_startup_info = QAction(f"등록 파일: {reg_file if reg_file else '없음'}", startup_menu)
        act_startup_info.setEnabled(False)
        startup_menu.addAction(act_startup_info)
        startup_menu.addAction("부팅 시 자동 실행 해제", self.remove_startup_auto_play)

        menu.addAction("새 플레이어 창 열기\tCtrl+N", self.spawn_new_player_window)

        act_pin = QAction("항상 위 고정\tT", menu, checkable=True)
        act_pin.setChecked(self.is_always_on_top)
        act_pin.triggered.connect(self.toggle_always_on_top)
        menu.addAction(act_pin)

        fs_label = "창 모드로 복귀\tAlt+Enter" if self.isFullScreen() else "전체화면 전환\tAlt+Enter"
        menu.addAction(fs_label, lambda: self.toggle_fullscreen())

        menu.addSeparator()
        if len(LocalMediaPlayer.ACTIVE_INSTANCES) > 1:
            menu.addAction("현재 플레이어 창만 닫기\tESC", self.close_this_window)
            menu.addAction("모든 플레이어 창 종료", self.quit_all_instances)
        else:
            menu.addAction("플레이어 종료\tESC", self.close_this_window)

        menu.exec(global_pos)

    def _set_exact_playback_rate(self, rate: float) -> None:
        self.playback_rate = rate
        self.player.setPlaybackRate(self.playback_rate)
        self.btn_speed.setText(f"{self.playback_rate:.2f}x")
        self._schedule_save_settings()
        self.show_osd(f"재생 배속: {self.playback_rate:.2f}x")

    def _set_exact_volume(self, percent: int) -> None:
        clamped = max(0, min(100, int(percent)))
        self.audio_output.setVolume(clamped / 100.0)
        self._muted_by_solo = False
        if clamped > 0 and self.is_muted:
            self.is_muted = False
            self.audio_output.setMuted(False)
        self._sync_volume_controls()
        self._schedule_save_settings()
        self.show_osd(f"볼륨: {clamped}%")

    def _set_matrix_mode(self, shuffle: bool, repeat_mode: bool | str) -> None:
        self.is_shuffle = bool(shuffle)
        if isinstance(repeat_mode, bool):
            self.repeat_mode = "all" if repeat_mode else "none"
        elif repeat_mode in REPEAT_MODES:
            self.repeat_mode = repeat_mode
        else:
            self.repeat_mode = "none"
        if self.is_shuffle:
            self._rebuild_shuffle_order(keep_current=True)
        if 0 <= self.current_index < len(self.playlist):
            self._sync_title_and_tray(os.path.basename(self.playlist[self.current_index]))
        self._schedule_save_settings()
        self.show_osd(f"재생 모드 변경: {self._get_mode_short_label()}")

    def open_files_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "미디어 파일 선택",
            "",
            "Media Files (*.mp4 *.m4v *.mov *.mkv *.avi *.wmv *.webm *.flv *.ts *.mts *.m2ts *.mpg *.mpeg *.3gp *.mp3 *.wav *.flac *.ogg *.m4a *.aac *.wma *.opus *.jpg *.jpeg *.png *.bmp *.webp *.gif *.tiff *.jfif);;All Files (*.*)",
        )
        if files:
            self._append_paths_to_playlist(files)

    def open_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "미디어 폴더 선택")
        if folder:
            self._append_paths_to_playlist([folder])

    def show_osd(self, message: str, duration: int = 2000) -> None:
        if not self.osd_window:
            return
        self.osd_label.setText(message)
        self.osd_label.adjustSize()
        self.osd_window.adjustSize()

        self.osd_window.move(self.mapToGlobal(QPoint(24, 24)))
        self.osd_window.show()
        self._sync_overlay_zorder_native(self.osd_window)
        self.osd_timer.start(duration)

    def _sync_title_and_tray(self, display_name: str) -> None:
        mode_tag = self._get_mode_short_label()
        win_suffix = f" #{self._win_num}" if self._win_num > 1 else ""
        title_text = f"[{mode_tag}] {display_name} - MediaPlayer{win_suffix}"
        self.setWindowTitle(title_text)
        self.tray_icon.setToolTip(f"재생 중: {display_name} ({mode_tag})")

    def _get_mode_short_label(self) -> str:
        order_str = "셔플" if self.is_shuffle else "순차"
        repeat_map = {
            "one": "1곡반복",
            "all": "전체반복",
            "none": "1회재생",
        }
        repeat_str = repeat_map.get(self.repeat_mode, "1회재생")
        return f"{order_str}·{repeat_str}"

    def set_transition_preset(self, mode: int) -> None:
        names = {
            1: "모드 1: 즉시 전환 (Instant)",
            2: "모드 2: 크로스페이드 (Cross-Fade)",
            3: "모드 3: 시네마틱 줌 (Cinematic Zoom)",
            4: "모드 4: 모서리 책장 넘기기 (뒷면 이미지 투영)",
        }
        self.image_view.transition_mode = mode
        self._schedule_save_settings()
        self.show_osd(f"이미지 전환 프리셋: {names.get(mode, '')}")

    def _center_popup_widget(self, widget: QWidget) -> None:
        local_center = QPoint(
            (self.width() - widget.width()) // 2,
            (self.height() - widget.height()) // 2,
        )
        widget.move(self.mapToGlobal(local_center))

    def _open_input_popup(self, line_edit: QLineEdit, initial_text: str) -> None:
        self._hide_all_input_popups()
        self._clear_input_error(line_edit)
        self._center_popup_widget(line_edit)
        line_edit.setText(initial_text)
        line_edit.selectAll()
        line_edit.show()
        self._sync_overlay_zorder_native(line_edit)
        line_edit.activateWindow()
        line_edit.setFocus()

    def open_jump_popup(self) -> None:
        self._open_input_popup(self.jump_input, self._get_custom_seek_str())

    def _execute_custom_jump(self) -> None:
        text = self.jump_input.text().strip()
        if not text:
            self.jump_input.hide()
            self.activateWindow()
            self.setFocus()
            return

        try:
            seconds = abs(float(text))
            if seconds <= 0:
                self.jump_input.setProperty("state", "error")
                repolish(self.jump_input)
                self.show_osd("탐색 단위는 0보다 큰 숫자로 입력하세요 (예: 89, 30)")
                return
            self.jump_input.hide()
            self.activateWindow()
            self.setFocus()
            self.custom_seek_sec = int(seconds) if seconds.is_integer() else round(seconds, 1)
            sec_str = self._get_custom_seek_str()
            if self.btn_seek_unit:
                self.btn_seek_unit.setText(f"{sec_str}s")
            self._sync_seek_step_button()
            if hasattr(self, "audio_meta_label") and self.audio_meta_label:
                self.audio_meta_label.setText(
                    "[Space] 일시정지/재생   |   [← / →] 탐색(N 전환)   |   [Shift + ← / →] 가속 탐색"
                )
            self._schedule_save_settings()
            self.show_osd(f"사용자 지정 탐색 단위 설정: {sec_str}초")
        except ValueError:
            self.jump_input.setProperty("state", "error")
            repolish(self.jump_input)
            self.show_osd("올바른 숫자를 입력하세요 (예: 89, 30)")

    def open_slideshow_interval_popup(self) -> None:
        self._open_input_popup(self.interval_input, self._get_interval_sec_str())

    def _execute_slideshow_interval(self) -> None:
        text = self.interval_input.text().strip()
        if not text:
            self.interval_input.hide()
            self.activateWindow()
            self.setFocus()
            return

        try:
            seconds = abs(float(text))
            if seconds < 0.5:
                self.interval_input.setProperty("state", "error")
                repolish(self.interval_input)
                self.show_osd("자동 넘김 시간은 최소 0.5초 이상으로 입력하세요")
                return
            self.interval_input.hide()
            self.activateWindow()
            self.setFocus()
            self.image_slideshow_interval = int(round(seconds * 1000))
            sec_str = self._get_interval_sec_str()
            if (
                self.stack.currentIndex() == self.STACK_IMAGE
                and not self.is_image_paused
                and not getattr(self.image_view, "is_movie_active", False)
            ):
                self.image_timer.start(self.image_slideshow_interval)
            self._schedule_save_settings()
            self.show_osd(f"이미지 자동 넘김 시간 설정 완료: {sec_str}초")
        except ValueError:
            self.interval_input.setProperty("state", "error")
            repolish(self.interval_input)
            self.show_osd("올바른 숫자를 입력하세요 (예: 5, 3.5)")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        dropped_paths = [url.toLocalFile() for url in event.mimeData().urls()]
        self._append_paths_to_playlist(dropped_paths)

    def _append_paths_to_playlist(self, paths_list) -> None:
        added_count, total_count, was_empty = self.playlist_engine.append_paths(paths_list)
        if added_count == 0 and was_empty:
            self.show_osd("지원하지 않는 파일 형식입니다")
            return
        if added_count == 0 and not was_empty:
            self.show_osd("새로 추가할 항목이 없습니다 (이미 목록에 존재)")
            return

        self._refresh_playlist_ui()

        if was_empty and self.playlist:
            start_idx = self.shuffle_order[0] if self.is_shuffle else 0
            self.shuffle_pos = 0
            self.load_media(start_idx, force=True)
        else:
            self.show_osd(f"목록에 {added_count}개 추가됨 (총 {total_count}개)")

    def _refresh_playlist_ui(self) -> None:
        self.playlist_widget.clear()
        for idx, path in enumerate(self.playlist):
            self.playlist_widget.addItem(f"{idx + 1}. {os.path.basename(path)}")
        if 0 <= self.current_index < len(self.playlist):
            self.playlist_widget.setCurrentRow(self.current_index)

    def _reset_to_guide_state(self) -> None:
        self.image_timer.stop()
        self.player.stop()
        self.image_view.clear_view()
        if self.control_bar:
            self.control_bar.hide()
        self.is_image_paused = False
        self.btn_play_pause.setText("재생")
        if hasattr(self, "audio_ember_dot") and self.audio_ember_dot:
            self.audio_ember_dot.set_active(False)
        self.stack.setCurrentIndex(self.STACK_GUIDE)
        win_suffix = f" #{self._win_num}" if self._win_num > 1 else ""
        self.setWindowTitle(f"MediaPlayer{win_suffix}")
        self.tray_icon.setToolTip("MediaPlayer - 대기 중")
        self._force_layout_sync()

    def remove_selected_playlist_items(self) -> None:
        selected_rows = sorted({idx.row() for idx in self.playlist_widget.selectedIndexes()})
        if not selected_rows:
            row = self.playlist_widget.currentRow()
            if 0 <= row < len(self.playlist):
                selected_rows = [row]
        if not selected_rows:
            return

        removed_count, current_removed = self.playlist_engine.remove_indices(selected_rows)
        if removed_count == 0:
            return

        self._refresh_playlist_ui()

        if not self.playlist:
            self._reset_to_guide_state()
            self.show_osd("재생목록이 비워졌습니다")
        elif current_removed and 0 <= self.current_index < len(self.playlist):
            self.load_media(self.current_index, force=True)
        else:
            if 0 <= self.current_index < len(self.playlist):
                self._sync_title_and_tray(os.path.basename(self.playlist[self.current_index]))
            self.show_osd(f"재생목록에서 {removed_count}개 제거됨 (총 {len(self.playlist)}개)")

    def clear_playlist(self) -> None:
        if not self.playlist:
            return
        self.playlist_engine.clear()
        self._refresh_playlist_ui()
        self._reset_to_guide_state()
        self.show_osd("재생목록 비움")

    def move_playlist_item(self, delta: int) -> None:
        row = self.playlist_widget.currentRow()
        if not (0 <= row < len(self.playlist)):
            return
        new_idx = self.playlist_engine.move_item(row, delta)
        if new_idx == row:
            return
        self._refresh_playlist_ui()
        self.playlist_widget.setCurrentRow(new_idx)
        if 0 <= self.current_index < len(self.playlist):
            self._sync_title_and_tray(os.path.basename(self.playlist[self.current_index]))
        direction_label = "위로" if delta < 0 else "아래로"
        self.show_osd(f"항목 {direction_label} 이동 ({row + 1} → {new_idx + 1})")

    def _rebuild_shuffle_order(self, keep_current: bool = True) -> None:
        self.playlist_engine.rebuild_shuffle_order(keep_current=keep_current)

    def toggle_shuffle_mode(self) -> None:
        self.is_shuffle = not self.is_shuffle
        if self.is_shuffle:
            self._rebuild_shuffle_order(keep_current=True)
        if 0 <= self.current_index < len(self.playlist):
            self._sync_title_and_tray(os.path.basename(self.playlist[self.current_index]))
        self._schedule_save_settings()
        self.show_osd(f"재생 순서: {'랜덤 셔플' if self.is_shuffle else '순차 재생'} ({self._get_mode_short_label()})")

    def toggle_repeat_mode(self) -> None:
        new_mode = self.playlist_engine.cycle_repeat_mode()
        if 0 <= self.current_index < len(self.playlist):
            self._sync_title_and_tray(os.path.basename(self.playlist[self.current_index]))
        self._schedule_save_settings()
        mode_desc = {
            "none": "1회 재생 후 정지",
            "all": "목록 전체 반복",
            "one": "현재 항목 1곡 반복",
        }.get(new_mode, new_mode)
        self.show_osd(f"반복 설정: {mode_desc} ({self._get_mode_short_label()})")

    def _compute_next_index(self, forward: bool = True, manual: bool = False) -> int:
        return self.playlist_engine.compute_next_index(forward=forward, manual=manual)

    def load_media(self, index: int, force: bool = False) -> None:
        if not (0 <= index < len(self.playlist)):
            return

        if self.stack.currentIndex() == self.STACK_IMAGE and self.image_view.is_animating and not force:
            if not self.is_image_paused:
                self.image_timer.start(self.image_slideshow_interval)
            return

        self.image_timer.stop()

        target_path = os.path.abspath(self.playlist[index])
        if not os.path.isfile(target_path):
            self.show_osd(f"파일을 찾을 수 없습니다: {os.path.basename(target_path)}", duration=3000)
            return

        ext = os.path.splitext(target_path)[1].lower()
        base_name = os.path.basename(target_path)

        if ext in IMAGE_EXTS:
            self.player.stop()
            if self.control_bar:
                self.control_bar.hide()
            if self.stack.currentIndex() != self.STACK_IMAGE:
                self.stack.setCurrentIndex(self.STACK_IMAGE)
                self._force_layout_sync()

            is_animated_gif = False
            if ext == ".gif":
                reader = QImageReader(target_path)
                if reader.supportsAnimation() and reader.imageCount() != 1:
                    is_animated_gif = True

            if is_animated_gif:
                accepted = self.image_view.show_movie(
                    target_path, play_sound_callback=self.play_transition_sfx
                )
                if not accepted:
                    return
                self.is_image_paused = False
            else:
                new_pixmap = load_auto_oriented_pixmap(target_path)
                accepted = self.image_view.show_image(
                    new_pixmap, play_sound_callback=self.play_transition_sfx, force=force
                )
                if not accepted:
                    if not self.is_image_paused:
                        self.image_timer.start(self.image_slideshow_interval)
                    return

            self.current_index = index
            if self.is_shuffle and self.current_index in self.shuffle_order:
                self.shuffle_pos = self.shuffle_order.index(self.current_index)

            self.playlist_widget.setCurrentRow(self.current_index)
            self._sync_title_and_tray(base_name)

            if not is_animated_gif and not self.is_image_paused:
                self.image_timer.start(self.image_slideshow_interval)
            self.show_osd(f"[{index + 1}/{len(self.playlist)}] {base_name}")

        elif ext in VIDEO_EXTS or ext in AUDIO_EXTS:
            self.image_view.clear_view()
            self.current_index = index
            if self.is_shuffle and self.current_index in self.shuffle_order:
                self.shuffle_pos = self.shuffle_order.index(self.current_index)

            self.playlist_widget.setCurrentRow(self.current_index)
            self._sync_title_and_tray(base_name)

            if ext in AUDIO_EXTS:
                self.audio_title_label.setText(base_name)
                self.audio_meta_label.setText(
                    "[Space] 일시정지/재생   |   [← / →] 탐색(N 전환)   |   [Shift + ← / →] 가속 탐색"
                )
                self.audio_ember_dot.set_active(True)
                self.stack.setCurrentIndex(self.STACK_AUDIO)
            else:
                self.stack.setCurrentIndex(self.STACK_VIDEO)

            self._force_layout_sync()

            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(target_path))
            self.player.setPlaybackRate(self.playback_rate)
            self.btn_speed.setText(f"{self.playback_rate:.2f}x")
            self.player.play()
            self.btn_play_pause.setText("일시정지")
            rate_str = f" ({self.playback_rate:.2f}x)" if self.playback_rate != 1.0 else ""
            self.show_osd(f"[{index + 1}/{len(self.playlist)}] {base_name}{rate_str}")

    def _on_media_status_changed(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._on_media_finished()

    def _on_media_finished(self) -> None:
        next_idx = self._compute_next_index(forward=True, manual=False)
        if next_idx != -1:
            self.load_media(next_idx, force=False)
        else:
            self.btn_play_pause.setText("재생")
            if hasattr(self, "audio_ember_dot") and self.audio_ember_dot:
                self.audio_ember_dot.set_active(False)
            self.show_osd(f"재생 완료 ({self._get_mode_short_label()})")

    def _on_playlist_item_double_clicked(self) -> None:
        row = self.playlist_widget.currentRow()
        self.load_media(row, force=True)

    def toggle_play_pause(self) -> None:
        if self.stack.currentIndex() in (self.STACK_VIDEO, self.STACK_AUDIO):
            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()
                self.btn_play_pause.setText("재생")
                if self.stack.currentIndex() == self.STACK_AUDIO:
                    self.audio_ember_dot.set_active(False)
                self.show_osd("일시정지")
            else:
                self.player.play()
                self.btn_play_pause.setText("일시정지")
                if self.stack.currentIndex() == self.STACK_AUDIO:
                    self.audio_ember_dot.set_active(True)
                self.show_osd("재생")
        elif self.stack.currentIndex() == self.STACK_IMAGE:
            if getattr(self.image_view, "is_movie_active", False):
                self.is_image_paused = not self.is_image_paused
                self.image_view.set_movie_paused(self.is_image_paused)
                self.show_osd("GIF 일시정지" if self.is_image_paused else "GIF 재생")
                return
            sec_str = self._get_interval_sec_str()
            if self.is_image_paused:
                self.is_image_paused = False
                self.image_timer.start(self.image_slideshow_interval)
                self.show_osd(f"이미지 자동넘김 재개 ({sec_str}초 간격)")
            else:
                self.is_image_paused = True
                self.image_timer.stop()
                self.show_osd("이미지 자동넘김 일시정지")

    def seek_relative(self, offset_ms: int, label_prefix: str = "", show_osd: bool = True) -> None:
        if self.stack.currentIndex() in (self.STACK_VIDEO, self.STACK_AUDIO):
            duration = self.player.duration()
            new_pos = max(0, self.player.position() + offset_ms)
            if duration > 0:
                new_pos = min(duration, new_pos)
            self.player.setPosition(new_pos)
            if show_osd:
                offset_sec_f = offset_ms / 1000.0
                offset_str = str(int(offset_sec_f)) if offset_sec_f.is_integer() else f"{offset_sec_f:.1f}"
                sign = "+" if offset_ms >= 0 else ""
                prefix_str = f"{label_prefix} " if label_prefix else ""
                self.show_osd(
                    f"{prefix_str}{sign}{offset_str}초 ({format_ms_to_time(new_pos)} / {format_ms_to_time(duration)})"
                )
        elif self.stack.currentIndex() == self.STACK_IMAGE:
            if offset_ms > 0:
                self.next_media(force=True)
            else:
                self.prev_media(force=True)

    def _sync_seek_step_button(self) -> None:
        if not hasattr(self, "btn_seek_step") or self.btn_seek_step is None:
            return
        label_map = {
            "seek_3": "⏱3s",
            "seek_10": "⏱10s",
            "seek_custom": f"🎯{self._get_custom_seek_str()}s",
        }
        self.btn_seek_step.setText(label_map.get(self.seek_step_mode, "⏱3s"))

    def cycle_seek_step_mode(self) -> str:
        """방향키 탐색 단위를 3단계(3초 / 10초 / 사용자 지정) 순환 전환한다."""
        cur_idx = SEEK_STEP_MODES.index(self.seek_step_mode) if self.seek_step_mode in SEEK_STEP_MODES else 0
        self.seek_step_mode = SEEK_STEP_MODES[(cur_idx + 1) % len(SEEK_STEP_MODES)]
        self._sync_seek_step_button()
        self._schedule_save_settings()

        osd_map = {
            "seek_3": "[⏱ 탐색 단위: 3초]",
            "seek_10": "[⏱ 탐색 단위: 10초]",
            "seek_custom": f"[🎯 사용자 지정: {self._get_custom_seek_str()}초]",
        }
        self.show_osd(osd_map.get(self.seek_step_mode, "[⏱ 탐색 단위: 3초]"))
        return self.seek_step_mode

    def _get_current_seek_step_ms(self) -> tuple[int, str]:
        """현재 탐색 단위 모드에 해당하는 오프셋(ms)과 OSD 접두어를 반환한다."""
        if self.seek_step_mode == "seek_10":
            return (10000, "")
        if self.seek_step_mode == "seek_custom":
            return (int(round(self.custom_seek_sec * 1000)), f"[{self._get_custom_seek_str()}초 이동]")
        return (3000, "")

    def _compute_dynamic_seek_step(
        self, direction: int, now_ms: float | None = None
    ) -> tuple[int, float, float] | None:
        """연타 지속 시간과 방향 전환을 반영해 4단계 기어시프트 탐색 보폭을 계산한다."""
        direction = -1 if direction < 0 else 1
        now_ms = time.monotonic() * 1000.0 if now_ms is None else float(now_ms)
        dt_ms = None if self._dyn_last_tick_ms is None else max(0.0, now_ms - self._dyn_last_tick_ms)
        idle_reset_ms = float(DYNAMIC_SEEK_CONFIG["idle_reset_ms"])
        min_interval_ms = float(DYNAMIC_SEEK_CONFIG["min_repeat_interval_ms"])

        is_opposite = self._dyn_last_dir != 0 and direction != self._dyn_last_dir
        if is_opposite or self._dyn_start_ms is None or dt_ms is None or dt_ms >= idle_reset_ms:
            self._dyn_start_ms = now_ms
            self._dyn_last_tick_ms = now_ms
            self._dyn_last_dir = direction
            elapsed_ms = 0.0
        else:
            if min_interval_ms > 0 and dt_ms < min_interval_ms:
                return None
            self._dyn_last_tick_ms = now_ms
            self._dyn_last_dir = direction
            elapsed_ms = max(0.0, now_ms - self._dyn_start_ms)

        acc_ms = 0.0
        stages = DYNAMIC_SEEK_CONFIG["stages"]
        selected = stages[-1]
        for stage in stages:
            dur = stage["stage_duration_ms"]
            if dur is None or elapsed_ms < acc_ms + float(dur):
                selected = stage
                break
            acc_ms += float(dur)

        return (int(selected["stage"]), float(selected["step_sec"]), elapsed_ms)

    def seek_dynamic(self, direction: int, now_ms: float | None = None) -> None:
        """Shift + 좌우 방향키 누름 유지 시간에 따라 4단계 가속 다이내믹 탐색을 수행한다."""
        direction = -1 if direction < 0 else 1
        cur_stack = self.stack.currentIndex()
        if cur_stack in (self.STACK_VIDEO, self.STACK_AUDIO):
            result = self._compute_dynamic_seek_step(direction, now_ms=now_ms)
            if result is None:
                return
            stage_num, step_sec, elapsed_ms = result
            self.seek_relative(direction * int(round(step_sec * 1000)), show_osd=False)
            sign = "+" if direction > 0 else "-"
            step_val = float(step_sec)
            step_str = str(int(step_val)) if step_val.is_integer() else f"{step_val:.1f}"
            self.show_osd(f"[⚡ 가속 탐색 {stage_num}단] {sign}{step_str}초 ({elapsed_ms / 1000.0:.1f}s)")
        elif cur_stack == self.STACK_IMAGE:
            if direction > 0:
                self.next_media(force=True)
            else:
                self.prev_media(force=True)

    def adjust_playback_rate(self, delta: float = 0.0, reset: bool = False) -> None:
        if reset:
            self.playback_rate = 1.0
        else:
            self.playback_rate = max(0.25, min(4.0, round(self.playback_rate + delta, 2)))

        self.player.setPlaybackRate(self.playback_rate)
        self.btn_speed.setText(f"{self.playback_rate:.2f}x")
        self._schedule_save_settings()
        self.show_osd(f"재생 배속: {self.playback_rate:.2f}x")

    def change_volume(self, delta_percent: int) -> None:
        current_vol = 0 if self.is_muted else round(self.audio_output.volume() * 100)
        new_vol = max(0, min(100, current_vol + delta_percent))
        self._set_exact_volume(new_vol)

    def next_media(self, force: bool = True) -> None:
        if self.stack.currentIndex() == self.STACK_IMAGE and self.image_view.is_animating and not force:
            return
        next_idx = self._compute_next_index(forward=True, manual=True)
        if next_idx != -1:
            self.load_media(next_idx, force=force)

    def prev_media(self, force: bool = True) -> None:
        if self.stack.currentIndex() == self.STACK_IMAGE and self.image_view.is_animating and not force:
            return
        prev_idx = self._compute_next_index(forward=False, manual=True)
        if prev_idx != -1:
            self.load_media(prev_idx, force=force)

    def toggle_fullscreen(self, force_fullscreen: bool = False) -> None:
        if self.isFullScreen() and not force_fullscreen:
            self.showNormal()
            if self._normal_geometry:
                self.setGeometry(self._normal_geometry)
            self.unsetCursor()
            self.show_osd("창 모드")
        else:
            if not self.isFullScreen() and not self.isMaximized():
                self._normal_geometry = self.geometry()
            screen = self.screen() or QApplication.primaryScreen()
            if screen:
                self.setGeometry(screen.geometry())
            self.showFullScreen()
            self.unsetCursor()
            self.show_osd("전체화면 모드")

        QTimer.singleShot(30, self._force_layout_sync)

    def _force_layout_sync(self) -> None:
        if not self._ui_initialized:
            return
        self.central_widget.updateGeometry()
        self.main_layout.activate()
        self.image_view.refresh_scale_on_resize()
        self._sync_playlist_toggle_button()
        if self.control_bar and self.control_bar.isVisible():
            self._reposition_control_bar()
        self._sync_attached_bottom_panels()

    def keyPressEvent(self, event):
        if self._is_input_focused():
            super().keyPressEvent(event)
            return

        key = event.key()
        modifiers = event.modifiers()

        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (modifiers & Qt.KeyboardModifier.AltModifier):
            self.toggle_fullscreen()
            event.accept()
            return

        if key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4):
            self.set_transition_preset(key - Qt.Key.Key_0)
            event.accept()
            return

        if key == Qt.Key.Key_Right:
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.seek_dynamic(1)
            elif modifiers & Qt.KeyboardModifier.ControlModifier:
                self.seek_relative(10000)
            else:
                step_ms, prefix = self._get_current_seek_step_ms()
                self.seek_relative(step_ms, label_prefix=prefix)
            event.accept()
            return

        if key == Qt.Key.Key_Left:
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.seek_dynamic(-1)
            elif modifiers & Qt.KeyboardModifier.ControlModifier:
                self.seek_relative(-10000)
            else:
                step_ms, prefix = self._get_current_seek_step_ms()
                self.seek_relative(-step_ms, label_prefix=prefix)
            event.accept()
            return

        if key == Qt.Key.Key_Home:
            if self.playlist:
                self.load_media(0, force=True)
        elif key == Qt.Key.Key_End:
            if self.playlist:
                self.load_media(len(self.playlist) - 1, force=True)
        elif key == Qt.Key.Key_C:
            self.adjust_playback_rate(delta=0.25)
        elif key == Qt.Key.Key_X:
            self.adjust_playback_rate(delta=-0.25)
        elif key == Qt.Key.Key_Z:
            self.adjust_playback_rate(reset=True)
        elif key == Qt.Key.Key_M and not (modifiers & Qt.KeyboardModifier.ControlModifier):
            self.toggle_shuffle_mode()
        elif key == Qt.Key.Key_R:
            self.toggle_repeat_mode()
        elif key == Qt.Key.Key_Space:
            self.toggle_play_pause()
        elif key == Qt.Key.Key_Up:
            self.change_volume(5)
        elif key == Qt.Key.Key_Down:
            self.change_volume(-5)
        elif key == Qt.Key.Key_PageDown:
            self.next_media(force=True)
        elif key == Qt.Key.Key_PageUp:
            self.prev_media(force=True)
        elif key == Qt.Key.Key_Tab:
            self._toggle_playlist_panel()
        elif key == Qt.Key.Key_Delete:
            if self.playlist_panel and self.playlist_panel.isVisible():
                self.remove_selected_playlist_items()
        elif key == Qt.Key.Key_Escape:
            if any(inp and inp.isVisible() for inp in (self.jump_input, self.interval_input)):
                self._hide_all_input_popups()
                self.activateWindow()
                self.setFocus()
            elif self.isFullScreen():
                self.toggle_fullscreen()
            else:
                self.close_this_window()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        angle = event.angleDelta().y()
        if angle > 0:
            self.change_volume(5)
        elif angle < 0:
            self.change_volume(-5)
        event.accept()

    def eventFilter(self, source, event):
        if not self._ui_initialized:
            return super().eventFilter(source, event)

        if source is self.playlist_panel:
            if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
                self._sync_playlist_toggle_button()
            elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Delete:
                if self.playlist_panel.isVisible():
                    self.remove_selected_playlist_items()
                    return True

        active_inputs = [inp for inp in (self.jump_input, self.interval_input) if inp is not None]
        if source in active_inputs and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                source.hide()
                self.activateWindow()
                self.setFocus()
                return True
            return False

        if not isinstance(source, QWidget):
            return super().eventFilter(source, event)

        top_win = source.window()
        if top_win not in (self, self.playlist_panel):
            return super().eventFilter(source, event)

        etype = event.type()
        draggable_surfaces = (
            self,
            self.central_widget,
            self.stack,
            self.guide_surface,
            self.guide_card,
            self.video_widget,
            self.image_view.viewport(),
            self.audio_surface,
            self.audio_card,
        )

        if etype == QEvent.Type.MouseButtonPress:
            global_pos = event.globalPosition().toPoint()
            if any(inp and inp.isVisible() for inp in active_inputs):
                self._hide_all_input_popups()
                self.activateWindow()
                self.setFocus()

            if source in draggable_surfaces:
                self.setFocus()

            if event.button() == Qt.MouseButton.RightButton:
                self.show_context_menu(global_pos)
                return True

            if event.button() == Qt.MouseButton.LeftButton:
                panel = self.playlist_panel
                if panel and panel.isVisible() and panel.mode == "right":
                    if panel.start_panel_interaction(global_pos):
                        self._active_interacting_panel = panel
                        return True

                if top_win is self and not self.isFullScreen():
                    edges = self._detect_resize_edges(global_pos)
                    if edges and not self.isMaximized():
                        win_handle = self.windowHandle()
                        if win_handle and win_handle.startSystemResize(edges):
                            return True
                        self._is_resizing = True
                        self._resize_edges = edges
                        self._resize_start_global = global_pos
                        self._resize_start_geom = self.geometry()
                        return True

                    if source in draggable_surfaces:
                        local_y = self.mapFromGlobal(global_pos).y()
                        if 0 <= local_y <= self.SNAP_BAR_TOP_ZONE:
                            win_handle = self.windowHandle()
                            if win_handle and win_handle.startSystemMove():
                                return True

                        if not self.isMaximized():
                            self._is_dragging_window = True
                            self.drag_pos = global_pos - self.frameGeometry().topLeft()

        elif etype == QEvent.Type.MouseMove:
            global_pos = event.globalPosition().toPoint()

            if self._active_interacting_panel is not None:
                if self._active_interacting_panel.perform_panel_drag_or_resize(global_pos):
                    return True

            if self._is_resizing:
                self._perform_manual_resize(global_pos)
                return True

            if (
                self._is_dragging_window
                and (event.buttons() & Qt.MouseButton.LeftButton)
                and top_win is self
                and not self.isFullScreen()
                and not self.isMaximized()
            ):
                if source in draggable_surfaces:
                    raw_tl = global_pos - self.drag_pos
                    cand_rect = QRect(raw_tl.x(), raw_tl.y(), self.width(), self.height())
                    targets = self._get_snap_target_rects(exclude_widget=self)
                    snapped_tl = compute_magnetic_snap(cand_rect, targets, snap_dist=18)
                    self.move(snapped_tl)
                    return True

        elif etype == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                self._is_dragging_window = False
                if self._active_interacting_panel is not None:
                    self._active_interacting_panel.stop_panel_interaction()
                    self._active_interacting_panel = None
                    self.unsetCursor()
                    return True
                if self._is_resizing:
                    self._is_resizing = False
                    self._resize_edges = Qt.Edge(0)
                    self.unsetCursor()
                    return True

        elif etype == QEvent.Type.MouseButtonDblClick:
            if event.button() == Qt.MouseButton.LeftButton and top_win is self:
                global_pos = event.globalPosition().toPoint()
                if not self._detect_resize_edges(global_pos) and source in draggable_surfaces:
                    self.toggle_fullscreen()
                    return True

        elif etype == QEvent.Type.Wheel:
            if top_win is self and source in draggable_surfaces:
                self.wheelEvent(event)
                return True

        return super().eventFilter(source, event)

    def _reposition_overlay_popups(self) -> None:
        if self.control_bar and self.control_bar.isVisible():
            self._reposition_control_bar()
        if self.osd_window and self.osd_window.isVisible():
            self.osd_window.move(self.mapToGlobal(QPoint(24, 24)))
        for inp in (self.jump_input, self.interval_input):
            if inp and inp.isVisible():
                self._center_popup_widget(inp)
        self._sync_attached_bottom_panels()

    def moveEvent(self, event):
        super().moveEvent(event)
        if not self._ui_initialized:
            return
        self._reposition_overlay_popups()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._ui_initialized:
            return
        self.image_view.refresh_scale_on_resize()
        self._reposition_overlay_popups()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        if self._normal_geometry:
            self.setGeometry(self._normal_geometry)
        self.activateWindow()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._restore_from_tray()

    def _cleanup_instance_resources(self) -> None:
        if self._is_cleaned_up:
            return
        self._is_cleaned_up = True

        self._flush_settings_to_disk()

        if hasattr(self, "hover_poll_timer") and self.hover_poll_timer:
            self.hover_poll_timer.stop()
        if hasattr(self, "image_timer") and self.image_timer:
            self.image_timer.stop()
        if hasattr(self, "player") and self.player:
            self.player.stop()
        if hasattr(self, "image_view") and self.image_view:
            self.image_view.clear_view()

        for w in (
            self.osd_window,
            self.control_bar,
            self.jump_input,
            self.interval_input,
            self.playlist_panel,
        ):
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass

        was_tray_visible = False
        if hasattr(self, "tray_icon") and self.tray_icon:
            was_tray_visible = self.tray_icon.isVisible()
            self.tray_icon.hide()

        if self in LocalMediaPlayer.ACTIVE_INSTANCES:
            LocalMediaPlayer.ACTIVE_INSTANCES.remove(self)

        if was_tray_visible and LocalMediaPlayer.ACTIVE_INSTANCES:
            next_inst = LocalMediaPlayer.ACTIVE_INSTANCES[0]
            if hasattr(next_inst, "tray_icon") and next_inst.tray_icon:
                next_inst.tray_icon.show()

    def close_this_window(self) -> None:
        self._cleanup_instance_resources()
        self.close()
        if not LocalMediaPlayer.ACTIVE_INSTANCES:
            QApplication.quit()

    def quit_all_instances(self) -> None:
        for inst in list(LocalMediaPlayer.ACTIVE_INSTANCES):
            inst._cleanup_instance_resources()
            inst.close()
        QApplication.quit()

    def closeEvent(self, event):
        self._cleanup_instance_resources()
        super().closeEvent(event)
        if not LocalMediaPlayer.ACTIVE_INSTANCES:
            QApplication.quit()
