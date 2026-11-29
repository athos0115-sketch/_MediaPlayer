"""MediaPlayer 진입점 (로컬 동영상 · 오디오 · 이미지 전용)."""

import os
import sys

# Qt Multimedia FFmpeg 백엔드 지정 (MP4 / MKV / MP3 / FLAC / H.264 / HEVC 재생 보장)
os.environ["QT_MEDIA_BACKEND"] = "ffmpeg"
os.environ["AV_LOG_FORCE_NOCOLOR"] = "1"

# Windows 작업표시줄 AppUserModelID 분리
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Wonjae.MediaPlayer.v1")
    except Exception:
        pass

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication

from player_window import LocalMediaPlayer
from storage import (
    AUDIO_EXTS, IMAGE_EXTS, SUPPORTED_EXTS, VIDEO_EXTS,
    compute_magnetic_snap, format_ms_to_time, get_base_dir,
    get_data_root_dir, load_app_settings, load_auto_oriented_pixmap,
    safe_load_json, safe_save_json, save_app_settings
)
from theme import apply_dpi_and_fonts, build_qss
from widgets import AnimatedGraphicsView, DetachablePanel

__all__ = [
    "LocalMediaPlayer",
    "DetachablePanel",
    "AnimatedGraphicsView",
    "VIDEO_EXTS",
    "AUDIO_EXTS",
    "IMAGE_EXTS",
    "SUPPORTED_EXTS",
    "get_base_dir",
    "get_data_root_dir",
    "safe_save_json",
    "safe_load_json",
    "load_app_settings",
    "save_app_settings",
    "compute_magnetic_snap",
    "format_ms_to_time",
    "load_auto_oriented_pixmap",
]


if __name__ == "__main__":
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    apply_dpi_and_fonts(app)
    app.setStyleSheet(build_qss())

    known_flags = {"--test-mode"}
    is_test_mode = "--test-mode" in sys.argv
    cli_paths = [
        cleaned
        for arg in sys.argv[1:]
        if arg not in known_flags
        and os.path.exists(cleaned := arg.strip('"').strip("'"))
    ]

    player = LocalMediaPlayer(initial_paths=cli_paths)
    player.show()
    if is_test_mode:
        QTimer.singleShot(1200, player.quit_all_instances)
    sys.exit(app.exec())
