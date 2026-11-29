"""MediaPlayer 단위 테스트 및 오프스크린 통합 테스트."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

import main as mp
import storage
import theme


class TestMediaPlayerStorageAndIsolation(unittest.TestCase):
    def test_format_ms_to_time(self):
        self.assertEqual(storage.format_ms_to_time(0), "00:00")
        self.assertEqual(storage.format_ms_to_time(65000), "01:05")
        self.assertEqual(storage.format_ms_to_time(3661000), "01:01:01")
        self.assertEqual(storage.format_ms_to_time(-500), "00:00")

    def test_safe_json_and_backup_recovery(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fpath = os.path.join(tmpdir, "sample.json")
            storage.safe_save_json(fpath, {"a": 1})
            storage.safe_save_json(fpath, {"a": 2})
            self.assertEqual(storage.safe_load_json(fpath, None), {"a": 2})

            with open(fpath, "w", encoding="utf-8") as f:
                f.write("{broken json")
            self.assertEqual(storage.safe_load_json(fpath, None), {"a": 1})

    def test_settings_merge_defaults_local_only(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            s_path = os.path.join(tmpdir, "settings.json")
            storage.safe_save_json(s_path, {"volume": 42, "panels": {"playlist": {"dock_width": 410}}})
            loaded = storage.load_app_settings(s_path)
            self.assertEqual(loaded["volume"], 42)
            self.assertEqual(loaded["custom_seek_sec"], 89)
            self.assertEqual(loaded["panels"]["playlist"]["dock_width"], 410)
            self.assertEqual(loaded["panels"]["playlist"]["mode"], "right")
            self.assertNotIn("preferred_quality", loaded)
            self.assertNotIn("chat", loaded["panels"])
            self.assertNotIn("streamer", loaded["panels"])

    def test_compute_magnetic_snap(self):
        target = QRect(0, 0, 500, 500)
        moving = QRect(510, 5, 300, 400)
        snapped = storage.compute_magnetic_snap(moving, [target], snap_dist=18)
        self.assertEqual(snapped, QPoint(500, 0))

    def test_scope_isolation_no_webengine_or_streaming(self):
        forbidden = (
            "PyQt6.QtWebEngineCore",
            "PyQt6.QtWebEngineWidgets",
            "streamlink",
            "yt_dlp",
        )
        for mod in forbidden:
            self.assertNotIn(mod, sys.modules)
        self.assertEqual(storage.STARTUP_APP_NAME, "MediaPlayer_AutoPlay")

    def test_darkroom_theme_no_pure_black_or_white(self):
        import re

        qss = theme.build_qss()
        self.assertIn("#121316", qss)
        self.assertIn("#F06E35", qss)
        self.assertNotIn("#000000", qss.upper())
        self.assertNotIn("#FFFFFF", qss.upper())

        for k, v in theme.TOKENS.items():
            self.assertNotIn("#000000", v.upper(), msg=f"Pure black in token {k}")
            self.assertNotIn("#FFFFFF", v.upper(), msg=f"Pure white in token {k}")

        hex_re = re.compile(r"#[0-9a-fA-F]{3,8}\b")
        for fname in ("storage.py", "widgets.py", "player_window.py", "main.py"):
            fpath = os.path.join(PROJECT_ROOT, fname)
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertEqual(hex_re.findall(content), [], msg=f"Raw hex color found in {fname}")
            if fname != "main.py":
                self.assertNotIn("setStyleSheet(", content, msg=f"Inline setStyleSheet found in {fname}")


class TestLocalMediaPlayerOffscreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        theme.apply_dpi_and_fonts(cls.app)
        cls.app.setStyleSheet(theme.build_qss())

    def test_multi_window_solo_and_playlist_flow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = dict(storage.DEFAULT_SETTINGS)

            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")

            # 1. 볼륨 및 음소거
            p1._set_exact_volume(55)
            self.assertEqual(round(p1.audio_output.volume() * 100), 55)
            p1.toggle_mute()
            self.assertTrue(p1.is_muted)
            self.assertTrue(p1.audio_output.isMuted())
            p1._set_exact_volume(60)
            self.assertFalse(p1.is_muted)

            # 2. 다중 창 & 이 창만 듣기(Solo)
            p2 = p1.spawn_new_player_window()
            p2.settings_file = os.path.join(tmpdir, "settings.json")
            p1.solo_this_window_audio()
            self.assertFalse(p1.is_muted)
            self.assertTrue(p2.is_muted)

            # 3. 항상 위 토글
            orig_pin = p1.is_always_on_top
            p1.toggle_always_on_top()
            self.assertEqual(p1.is_always_on_top, not orig_pin)
            p1.toggle_always_on_top()
            self.assertEqual(p1.is_always_on_top, orig_pin)

            # 4. 이미지 재생목록 중복 제거 및 전환 모드
            img1 = os.path.join(tmpdir, "01.png")
            img2 = os.path.join(tmpdir, "02.png")
            for p in (img1, img2):
                im = QImage(64, 64, QImage.Format.Format_ARGB32)
                im.fill(QColor(theme.TOKENS["--filament-orange"]))
                im.save(p, "PNG")
            p1._append_paths_to_playlist([img1, img2, img1])
            self.assertEqual(len(p1.playlist), 2)
            self.assertEqual(p1.stack.currentIndex(), p1.STACK_IMAGE)

            p1.set_transition_preset(4)
            p1.next_media(force=True)
            self.assertEqual(p1.current_index, 1)

            # 5. 설정 저장 검증
            p1._flush_settings_to_disk()
            saved = storage.load_app_settings(p1.settings_file)
            self.assertEqual(saved["volume"], 60)
            self.assertEqual(saved["transition_mode"], 4)

            p2._cleanup_instance_resources()
            p2.close()
            p1._cleanup_instance_resources()
            p1.close()
            mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings


if __name__ == "__main__":
    unittest.main(verbosity=2)
