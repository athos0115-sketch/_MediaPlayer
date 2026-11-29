"""MediaPlayer 단위 테스트 및 오프스크린 통합 테스트."""

import ast
import copy
import os
import re
import struct
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PyQt6.QtCore import QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QPixmap
from PyQt6.QtWidgets import QApplication

import main as mp
import storage
import theme
import widgets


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
        qss = theme.build_qss()
        self.assertIn("#121316", qss)
        self.assertIn("#F06E35", qss)
        self.assertNotIn("#000000", qss.upper())
        self.assertNotIn("#FFFFFF", qss.upper())

        for k, v in theme.TOKENS.items():
            self.assertNotIn("#000000", v.upper(), msg=f"Pure black in token {k}")
            self.assertNotIn("#FFFFFF", v.upper(), msg=f"Pure white in token {k}")

        hex_re = re.compile(r"#[0-9a-fA-F]{3,8}\b")
        rgba_re = re.compile(r"\brgba?\s*\(", re.IGNORECASE)
        for fname in ("storage.py", "widgets.py", "player_window.py", "main.py"):
            fpath = os.path.join(PROJECT_ROOT, fname)
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertEqual(hex_re.findall(content), [], msg=f"Raw hex color found in {fname}")
            self.assertEqual(rgba_re.findall(content), [], msg=f"Raw rgb/rgba color found in {fname}")
            if fname != "main.py":
                self.assertNotIn("setStyleSheet(", content, msg=f"Inline setStyleSheet found in {fname}")

    def test_main_sets_passthrough_dpi_before_qapplication(self):
        main_path = os.path.join(PROJECT_ROOT, "main.py")
        with open(main_path, "r", encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
        policy_line = None
        qapp_line = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if (
                    isinstance(func, ast.Attribute)
                    and func.attr == "setHighDpiScaleFactorRoundingPolicy"
                ):
                    policy_line = node.lineno
                elif isinstance(func, ast.Name) and func.id == "QApplication":
                    qapp_line = node.lineno if qapp_line is None else min(qapp_line, node.lineno)
        self.assertIsNotNone(policy_line)
        self.assertIsNotNone(qapp_line)
        self.assertLess(policy_line, qapp_line)

    def test_resolve_asset_path_transition_wav(self):
        resolved = storage.resolve_asset_path("transition.wav")
        self.assertTrue(os.path.isfile(resolved))
        self.assertEqual(os.path.basename(resolved), "transition.wav")


class TestLocalMediaPlayerOffscreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setHighDpiScaleFactorRoundingPolicy(
                Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
        cls.app = QApplication.instance() or QApplication(sys.argv)
        theme.apply_dpi_and_fonts(cls.app)
        cls.app.setStyleSheet(theme.build_qss())

    def test_passthrough_dpi_policy_active(self):
        self.assertEqual(
            QApplication.highDpiScaleFactorRoundingPolicy(),
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough,
        )

    def test_convert_png_to_ico_argb32_and_build_multi_size_qicon(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rgb_png = os.path.join(tmpdir, "sample.png")
            ico_path = os.path.join(tmpdir, "sample.ico")

            # Alpha 없는 24-bit RGB PNG 생성 후 32-bit ARGB ICO 변환 검증
            rgb_img = QImage(256, 256, QImage.Format.Format_RGB888)
            orange = QColor(theme.TOKENS["--filament-orange"])
            rgb_img.fill(orange)
            self.assertTrue(rgb_img.save(rgb_png, "PNG"))

            self.assertTrue(storage.convert_png_to_ico_pure_qt(rgb_png, ico_path))
            self.assertTrue(os.path.isfile(ico_path))

            with open(ico_path, "rb") as f:
                raw_ico = f.read()
            _reserved, ico_type, count = struct.unpack_from("<HHH", raw_ico, 0)
            self.assertEqual(ico_type, 1)
            self.assertEqual(count, 7)

            for i in range(count):
                _w, _h, _cc, _r, _planes, bpp, size, offset = struct.unpack_from(
                    "<BBBBHHII", raw_ico, 6 + i * 16
                )
                self.assertEqual(bpp, 32)
                payload = raw_ico[offset:offset + size]
                self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
                decoded = QImage.fromData(payload, "PNG")
                self.assertFalse(decoded.isNull())
                self.assertTrue(decoded.hasAlphaChannel())

            # 동일 stem의 sibling .png가 존재하면 build_multi_size_qicon이 고해상도 PNG를 소스로 사용
            tiny_gold_ico = os.path.join(tmpdir, "tiny.ico")
            tiny_gold_png = os.path.join(tmpdir, "tiny_src.png")
            gold_img = QImage(16, 16, QImage.Format.Format_ARGB32)
            gold = QColor(theme.TOKENS["--filament-gold"])
            gold_img.fill(gold)
            self.assertTrue(gold_img.save(tiny_gold_png, "PNG"))
            self.assertTrue(storage.convert_png_to_ico_pure_qt(tiny_gold_png, tiny_gold_ico))

            sibling_png = os.path.join(tmpdir, "tiny.png")
            self.assertTrue(rgb_img.save(sibling_png, "PNG"))

            icon = storage.build_multi_size_qicon(tiny_gold_ico)
            self.assertFalse(icon.isNull())
            pm256 = icon.pixmap(QSize(256, 256))
            self.assertEqual(pm256.size(), QSize(256, 256))
            self.assertEqual(pm256.toImage().pixelColor(128, 128).rgb(), orange.rgb())

    def test_detachable_panel_styled_background_and_bottom_drag_saves(self):
        prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
        mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
        p1 = mp.LocalMediaPlayer()
        try:
            panel = p1.playlist_panel
            self.assertTrue(panel.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
            self.assertTrue(panel.header.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))

            panel.set_panel_mode("bottom", notify=False)
            panel.show_panel()
            header_global = panel.header.mapToGlobal(QPoint(panel.header.width() // 2, 10))
            with patch.object(p1, "_schedule_save_settings") as mock_save:
                started = panel.start_panel_interaction(header_global)
            self.assertTrue(started)
            self.assertEqual(panel.mode, "floating")
            mock_save.assert_called_once()
            panel.stop_panel_interaction()
        finally:
            p1._cleanup_instance_resources()
            p1.close()
            mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_animated_graphics_view_hidpi_and_motion_disabled(self):
        view = widgets.AnimatedGraphicsView()
        view.resize(200, 100)
        view.show()
        try:
            raw1 = QPixmap(400, 200)
            raw1.fill(QColor(theme.TOKENS["--filament-orange"]))
            raw2 = QPixmap(400, 200)
            raw2.fill(QColor(theme.TOKENS["--filament-gold"]))

            with patch.object(view.viewport(), "devicePixelRatioF", return_value=2.0):
                scaled = view._fit_pixmap_to_view(raw1)
                self.assertEqual(scaled.devicePixelRatioF(), 2.0)
                vw = max(10, view.viewport().width())
                vh = max(10, view.viewport().height())
                self.assertEqual(scaled.width(), int(round(vw * 2.0)))
                self.assertEqual(scaled.height(), int(round(vh * 2.0)))

                view.front_item.setPixmap(scaled)
                view._center_item(view.front_item)
                self.assertAlmostEqual(view.front_item.pos().x(), 0.0, places=2)
                self.assertAlmostEqual(view.front_item.pos().y(), 0.0, places=2)

                scaled_back = view._fit_pixmap_to_view(raw2)
                curl_canvas = view._render_page_curl_frame(scaled, scaled_back, 0.5)
                self.assertEqual(curl_canvas.devicePixelRatioF(), 2.0)
                self.assertEqual(curl_canvas.width(), int(round(vw * 2.0)))

            # MOTION_ENABLED = False 시 즉시 전환 폴백
            view.transition_mode = 4
            self.assertTrue(view.show_image(raw1))
            with patch.object(widgets, "MOTION_ENABLED", False):
                accepted = view.show_image(raw2)
            self.assertTrue(accepted)
            self.assertFalse(view.is_animating)
            self.assertIs(view.current_raw_pixmap, raw2)
        finally:
            view.clear_view()
            view.close()

    def test_seek_slider_missing_file_guard_and_playback_finished(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                # 1. seek_slider 트랙 클릭(valueChanged) 및 _on_position_changed signal block 검증
                with patch.object(p1.player, "setPosition") as mock_set_pos:
                    p1._on_duration_changed(10000)
                    p1._on_position_changed(2500)
                    mock_set_pos.assert_not_called()
                    self.assertEqual(p1.lbl_current_time.text(), "00:02")

                    p1.is_slider_dragging = False
                    p1.seek_slider.setValue(6000)
                    mock_set_pos.assert_called_once_with(6000)
                    self.assertEqual(p1.lbl_current_time.text(), "00:06")

                # 2. 누락 파일 load_media 가드: image_timer 재시작 없음
                missing_img = os.path.join(tmpdir, "missing_frame.png")
                p1.playlist = [missing_img]
                p1.current_index = -1
                p1.is_image_paused = False
                p1.load_media(0, force=True)
                self.assertFalse(p1.image_timer.isActive())
                self.assertEqual(p1.current_index, -1)
                self.assertIn("파일을 찾을 수 없습니다", p1.osd_label.text())

                # 3. _on_media_finished 종료 시 btn_play_pause 텍스트 "재생" 복원
                p1.is_repeat_all = False
                p1.playlist = [missing_img]
                p1.current_index = 0
                p1.btn_play_pause.setText("일시정지")
                p1._on_media_finished()
                self.assertEqual(p1.btn_play_pause.text(), "재생")
            finally:
                p1._cleanup_instance_resources()
                p1.close()
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_multi_window_title_preserved_and_solo_mute_does_not_leak(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            mp.LocalMediaPlayer.SHARED_SETTINGS["is_muted"] = False

            settings_path = os.path.join(tmpdir, "settings.json")
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = settings_path
            p2 = p1.spawn_new_player_window()
            p2.settings_file = settings_path
            try:
                img_path = os.path.join(tmpdir, "frame.png")
                im = QImage(32, 32, QImage.Format.Format_ARGB32)
                im.fill(QColor(theme.TOKENS["--filament-orange"]))
                im.save(img_path, "PNG")

                p2._append_paths_to_playlist([img_path])
                self.assertIn("#2", p2.windowTitle())

                # p1에서 Solo 실행 시 p2만 음소거, p1 먼저 종료 후 p2가 마지막 창으로 종료돼도 settings.json에 is_muted: True 누수 없음
                p1.solo_this_window_audio()
                self.assertFalse(p1.is_muted)
                self.assertTrue(p2.is_muted)
                self.assertTrue(p2._muted_by_solo)

                p1._cleanup_instance_resources()
                p1.close()
                p2._cleanup_instance_resources()
                p2.close()

                saved = storage.load_app_settings(settings_path)
                self.assertFalse(saved["is_muted"])
            finally:
                if not p1._is_cleaned_up:
                    p1._cleanup_instance_resources()
                    p1.close()
                if not p2._is_cleaned_up:
                    p2._cleanup_instance_resources()
                    p2.close()
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_startup_registry_parsing_and_dialog_filter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                fake_reg_cmd = '"C:\\Python312\\pythonw.exe" "C:\\Projects\\MediaPlayer\\main.py" "C:\\Media\\clip.mp4"'
                mock_key = MagicMock()
                mock_key.__enter__.return_value = mock_key
                mock_key.__exit__.return_value = False

                fake_winreg = MagicMock()
                fake_winreg.HKEY_CURRENT_USER = 1
                fake_winreg.KEY_READ = 2
                fake_winreg.OpenKey.return_value = mock_key
                fake_winreg.QueryValueEx.return_value = (fake_reg_cmd, 1)

                with patch("player_window.HAS_WINREG", True), patch("player_window.winreg", fake_winreg):
                    self.assertEqual(p1.get_startup_registered_file(), "C:\\Media\\clip.mp4")

                    fake_winreg.QueryValueEx.return_value = (
                        '"C:\\Python312\\pythonw.exe" "C:\\Projects\\MediaPlayer\\main.py"',
                        1,
                    )
                    self.assertEqual(p1.get_startup_registered_file(), "")

                with patch("player_window.QFileDialog.getOpenFileName", return_value=("", "")) as mock_dlg:
                    p1.select_and_register_startup_file()
                mock_dlg.assert_called_once()
                filter_arg = mock_dlg.call_args[0][3]
                for ext in ("*.mp4", "*.m4v", "*.mp3", "*.flac", "*.png", "*.webp"):
                    self.assertIn(ext, filter_arg)
            finally:
                p1._cleanup_instance_resources()
                p1.close()
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_multi_window_solo_and_playlist_flow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)

            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            p2 = p1.spawn_new_player_window()
            p2.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                # 1. 볼륨 및 음소거
                p1._set_exact_volume(55)
                self.assertEqual(round(p1.audio_output.volume() * 100), 55)
                p1.toggle_mute()
                self.assertTrue(p1.is_muted)
                self.assertTrue(p1.audio_output.isMuted())
                p1._set_exact_volume(60)
                self.assertFalse(p1.is_muted)

                # 2. 다중 창 & 이 창만 듣기(Solo)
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
            finally:
                p2._cleanup_instance_resources()
                p2.close()
                p1._cleanup_instance_resources()
                p1.close()
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings


if __name__ == "__main__":
    unittest.main(verbosity=2)
