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

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QImageReader, QKeyEvent, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QLineEdit, QPlainTextEdit, QSpinBox,
    QTextEdit
)

import main as mp
import player_window
import playlist_engine
import storage
import theme
import widgets
import win32_utils


def _build_two_frame_gif_bytes() -> bytes:
    """외부 Pillow 없이 2프레임 2x2 애니메이션 GIF89a 바이너리를 생성한다."""
    return bytes([
        # Header: GIF89a
        0x47, 0x49, 0x46, 0x38, 0x39, 0x61,
        # Logical Screen Descriptor: 2x2, GCT=1 (2 colors), bg=0, aspect=0
        0x02, 0x00, 0x02, 0x00, 0x80, 0x00, 0x00,
        # Global Color Table (2 colors: dark charcoal, filament orange)
        0x12, 0x13, 0x16,
        0xF0, 0x6E, 0x35,
        # Netscape 2.0 Application Extension (loop forever)
        0x21, 0xFF, 0x0B,
        0x4E, 0x45, 0x54, 0x53, 0x43, 0x41, 0x50, 0x45, 0x32, 0x2E, 0x30,
        0x03, 0x01, 0x00, 0x00, 0x00,
        # Frame 1 Graphic Control Extension (delay 100ms = 10)
        0x21, 0xF9, 0x04, 0x04, 0x0A, 0x00, 0x00, 0x00,
        # Frame 1 Image Descriptor (0,0 2x2)
        0x2C, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x02, 0x00, 0x00,
        # LZW min code size=2, data: [clear(4), 0, 0, 0, 0, eoi(5)] -> bits (LSB first):
        # 100 (3) | 000 (3) | 000 (3) | 000 (3) | 000 (3) | 101 (3) = 18 bits -> 0x04, 0x00, 0x02 (Wait: pack carefully!)
        # Bits: 100 000 00 | 0 000 000 1 | 01 -> 0b00000100=0x04, 0b10000000=0x80? Let's pack exact LSB bits:
        # c0=4(100), c1=0(000), c2=0(000), c3=0(000), c4=0(000), c5=5(101)
        # byte0: bits 0..7 = [0,0,1, 0,0,0, 0,0] -> 0x04
        # byte1: bits 8..15 = [0, 0,0,0, 0,0,0, 1] -> 0x80
        # byte2: bits 16..17 = [0,1] -> 0x01
        0x02, 0x03, 0x04, 0x80, 0x01, 0x00,
        # Frame 2 Graphic Control Extension (delay 100ms = 10)
        0x21, 0xF9, 0x04, 0x04, 0x0A, 0x00, 0x00, 0x00,
        # Frame 2 Image Descriptor (0,0 2x2)
        0x2C, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x02, 0x00, 0x00,
        # c0=4(100), c1=1(001), c2=1(001), c3=1(001), c4=1(001), c5=5(101)
        # byte0: [0,0,1, 1,0,0, 1,0] -> 0x4C
        # byte1: [0, 1,0,0, 1,0,0, 1] -> 0x92
        # byte2: [0,1] -> 0x01
        0x02, 0x03, 0x4C, 0x92, 0x01, 0x00,
        # Trailer
        0x3B,
    ])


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
        for fname in (
            "storage.py",
            "widgets.py",
            "player_window.py",
            "main.py",
            "win32_utils.py",
            "playlist_engine.py",
        ):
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

    def test_seek_step_modes_default_fallback_and_no_knob_remnants(self):
        self.assertEqual(
            storage.SEEK_STEP_MODES,
            ("seek_3", "seek_10", "seek_custom"),
        )
        self.assertEqual(storage.DEFAULT_SETTINGS["seek_step_mode"], "seek_3")
        with tempfile.TemporaryDirectory() as tmpdir:
            s_path = os.path.join(tmpdir, "settings.json")
            for invalid in ("volume", "dynamic", "unknown_mode"):
                storage.safe_save_json(s_path, {"seek_step_mode": invalid})
                loaded = storage.load_app_settings(s_path)
                self.assertEqual(loaded["seek_step_mode"], "seek_3")

            storage.safe_save_json(s_path, {"seek_step_mode": "seek_custom"})
            loaded_valid = storage.load_app_settings(s_path)
            self.assertEqual(loaded_valid["seek_step_mode"], "seek_custom")

        forbidden_tokens = (
            "F13", "F14", "F15", "KNOB_MODES", "knob_mode",
            "KNOB_DYNAMIC_SEEK_CONFIG", "btn_knob_mode",
            "cycle_knob_mode", "handle_knob_rotation",
        )
        for fname in ("storage.py", "player_window.py"):
            fpath = os.path.join(PROJECT_ROOT, fname)
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            for tok in forbidden_tokens:
                self.assertNotIn(tok, content, msg=f"Removed knob symbol {tok} still in {fname}")

    def test_load_app_settings_legacy_repeat_migration_and_resize_helpers(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            s_path = os.path.join(tmpdir, "settings.json")
            storage.safe_save_json(s_path, {"is_repeat_all": True})
            migrated = storage.load_app_settings(s_path)
            self.assertEqual(migrated["repeat_mode"], "all")
            self.assertTrue(migrated["is_repeat_all"])

            storage.safe_save_json(s_path, {"repeat_mode": "one", "is_repeat_all": True})
            one_cfg = storage.load_app_settings(s_path)
            self.assertEqual(one_cfg["repeat_mode"], "one")
            self.assertFalse(one_cfg["is_repeat_all"])

            storage.safe_save_json(s_path, {"repeat_mode": "invalid"})
            bad_cfg = storage.load_app_settings(s_path)
            self.assertEqual(bad_cfg["repeat_mode"], "none")
            self.assertFalse(bad_cfg["is_repeat_all"])

        rect = QRect(100, 100, 400, 300)
        tl_edges = storage.detect_rect_resize_edges(rect, QPoint(102, 102), margin=8)
        self.assertEqual(tl_edges, Qt.Edge.LeftEdge | Qt.Edge.TopEdge)
        self.assertEqual(storage.cursor_shape_for_edges(tl_edges), Qt.CursorShape.SizeFDiagCursor)
        self.assertEqual(
            storage.cursor_shape_for_edges(Qt.Edge.TopEdge | Qt.Edge.RightEdge),
            Qt.CursorShape.SizeBDiagCursor,
        )
        self.assertEqual(storage.cursor_shape_for_edges(Qt.Edge.LeftEdge), Qt.CursorShape.SizeHorCursor)
        self.assertEqual(storage.cursor_shape_for_edges(Qt.Edge.TopEdge), Qt.CursorShape.SizeVerCursor)
        self.assertIsNone(storage.cursor_shape_for_edges(Qt.Edge(0)))

        resized = storage.compute_resized_rect(
            rect,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
            QPoint(-250, -250),
            min_w=200,
            min_h=150,
        )
        # width=150 < min_w=200 이므로 가로 변경 무시, height=50 < min_h=150 이므로 세로 변경 무시
        self.assertEqual(resized, rect)
        grown = storage.compute_resized_rect(
            rect,
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            QPoint(-20, -10),
            min_w=200,
            min_h=150,
        )
        self.assertEqual(grown, QRect(80, 90, 420, 310))

    def test_playlist_engine_collect_dedup_edit_and_modes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sub = os.path.join(tmpdir, "sub")
            os.makedirs(sub, exist_ok=True)
            f2 = os.path.join(sub, "2.png")
            f10 = os.path.join(sub, "10.png")
            f1 = os.path.join(tmpdir, "1.mp3")
            ignored = os.path.join(tmpdir, "notes.txt")
            for p in (f1, f2, f10, ignored):
                with open(p, "wb") as fh:
                    fh.write(b"x")

            eng = playlist_engine.PlaylistEngine()
            collected = eng.collect_supported_paths([tmpdir])
            self.assertEqual(
                [os.path.basename(p) for p in collected],
                ["1.mp3", "2.png", "10.png"],
            )

            # 수동 순서 보존 및 대소문자/정규화 기반 중복 제거 검증
            added, total, was_empty = eng.append_paths([f10])
            self.assertEqual((added, total, was_empty), (1, 1, True))
            added2, total2, was_empty2 = eng.append_paths([f10.upper(), f1, f2])
            self.assertEqual((added2, total2, was_empty2), (2, 3, False))
            self.assertEqual([os.path.basename(p) for p in eng.items], ["10.png", "1.mp3", "2.png"])

            # move_item 및 current_index 추적
            eng.current_index = 0  # "10.png"
            new_idx = eng.move_item(0, 2)
            self.assertEqual(new_idx, 2)
            self.assertEqual(eng.current_index, 2)
            self.assertEqual([os.path.basename(p) for p in eng.items], ["1.mp3", "2.png", "10.png"])

            # remove_indices (현재 항목 이전 제거 -> current_index 감소)
            removed, cur_removed = eng.remove_indices([0])
            self.assertEqual((removed, cur_removed), (1, False))
            self.assertEqual(eng.current_index, 1)

            # cycle_repeat_mode 및 compute_next_index
            self.assertEqual(eng.cycle_repeat_mode(), "all")
            self.assertTrue(eng.is_repeat_all)
            self.assertEqual(eng.cycle_repeat_mode(), "one")
            self.assertFalse(eng.is_repeat_all)
            # repeat_mode == "one": 자동 종료는 현재 인덱스 유지, 수동 이동은 순환
            self.assertEqual(eng.compute_next_index(forward=True, manual=False), 1)
            self.assertEqual(eng.compute_next_index(forward=True, manual=True), 0)
            self.assertEqual(eng.cycle_repeat_mode(), "none")
            self.assertEqual(eng.compute_next_index(forward=True, manual=False), -1)

            # shuffle 경계 (repeat none vs all / manual)
            eng.is_shuffle = True
            eng.rebuild_shuffle_order(keep_current=True)
            eng.current_index = eng.shuffle_order[-1]
            self.assertEqual(eng.compute_next_index(forward=True, manual=False), -1)
            wrapped = eng.compute_next_index(forward=True, manual=True)
            self.assertIn(wrapped, range(len(eng.items)))

            eng.clear()
            self.assertEqual(eng.items, [])
            self.assertEqual(eng.current_index, -1)
            self.assertEqual(eng.shuffle_order, [])

    def test_win32_utils_startup_registry_mocked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            media_file = os.path.join(tmpdir, "ambient.mp3")
            with open(media_file, "wb") as fh:
                fh.write(b"ID3")

            cmd = win32_utils.build_startup_command(media_file, PROJECT_ROOT)
            self.assertIn(os.path.abspath(media_file), cmd)
            if not getattr(sys, "frozen", False):
                self.assertIn(os.path.join(PROJECT_ROOT, "main.py"), cmd)

            reg_store = {}
            mock_key = MagicMock()
            mock_key.__enter__.return_value = mock_key
            mock_key.__exit__.return_value = False

            fake_winreg = MagicMock()
            fake_winreg.HKEY_CURRENT_USER = 1
            fake_winreg.KEY_READ = 2
            fake_winreg.KEY_SET_VALUE = 4
            fake_winreg.REG_SZ = 1
            fake_winreg.OpenKey.return_value = mock_key

            def fake_set(key, name, reserved, rtype, val):
                reg_store[name] = val

            def fake_query(key, name):
                if name not in reg_store:
                    raise FileNotFoundError(name)
                return (reg_store[name], 1)

            def fake_delete(key, name):
                if name not in reg_store:
                    raise FileNotFoundError(name)
                del reg_store[name]

            fake_winreg.SetValueEx.side_effect = fake_set
            fake_winreg.QueryValueEx.side_effect = fake_query
            fake_winreg.DeleteValue.side_effect = fake_delete

            ok, _msg = win32_utils.set_startup_auto_play(
                os.path.join(tmpdir, "missing.mp3"), PROJECT_ROOT, has_winreg=True, winreg_mod=fake_winreg
            )
            self.assertFalse(ok)

            ok_set, msg_set = win32_utils.set_startup_auto_play(
                media_file, PROJECT_ROOT, has_winreg=True, winreg_mod=fake_winreg
            )
            self.assertTrue(ok_set)
            self.assertIn("ambient.mp3", msg_set)
            self.assertEqual(
                win32_utils.get_startup_registered_file(has_winreg=True, winreg_mod=fake_winreg),
                os.path.abspath(media_file),
            )

            ok_del, _ = win32_utils.remove_startup_auto_play(has_winreg=True, winreg_mod=fake_winreg)
            self.assertTrue(ok_del)
            self.assertEqual(
                win32_utils.get_startup_registered_file(has_winreg=True, winreg_mod=fake_winreg),
                "",
            )
            ok_del2, _ = win32_utils.remove_startup_auto_play(has_winreg=True, winreg_mod=fake_winreg)
            self.assertFalse(ok_del2)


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

    def tearDown(self):
        QApplication.processEvents()

    def _dispose_player(self, player: mp.LocalMediaPlayer) -> None:
        if not player._is_cleaned_up:
            player._cleanup_instance_resources()
        player.close()
        player.deleteLater()
        QApplication.processEvents()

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
            self._dispose_player(p1)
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
            view.deleteLater()
            QApplication.processEvents()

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
                self._dispose_player(p1)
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
                self._dispose_player(p1)
                self._dispose_player(p2)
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
                self._dispose_player(p1)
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
                self._dispose_player(p2)
                self._dispose_player(p1)
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_animated_graphics_view_transitions_and_movie_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            gif_path = os.path.join(tmpdir, "anim.gif")
            with open(gif_path, "wb") as f:
                f.write(_build_two_frame_gif_bytes())

            reader = QImageReader(gif_path)
            self.assertTrue(reader.supportsAnimation())
            self.assertGreater(reader.imageCount(), 1)
            del reader

            view = widgets.AnimatedGraphicsView()
            view.resize(240, 160)
            view.show()
            try:
                p1 = QPixmap(120, 80)
                p1.fill(QColor(theme.TOKENS["--filament-orange"]))
                p2 = QPixmap(120, 80)
                p2.fill(QColor(theme.TOKENS["--filament-gold"]))
                p3 = QPixmap(120, 80)
                p3.fill(QColor(theme.TOKENS["--filament-red"]))

                # 모드 1 (즉시 전환)
                view.transition_mode = 1
                self.assertTrue(view.show_image(p1))
                self.assertTrue(view.show_image(p2))
                self.assertFalse(view.is_animating)

                # 모드 2, 3, 4 스텝 & 완료 검증
                for mode in (2, 3, 4):
                    view.transition_mode = mode
                    self.assertTrue(view.show_image(p3, force=True))
                    self.assertTrue(view.is_animating)
                    view._on_anim_step(0.25)
                    view._on_anim_step(0.5)
                    view._on_anim_step(0.75)
                    view._on_anim_finished()
                    self.assertFalse(view.is_animating)
                    self.assertIs(view.current_raw_pixmap, p3)

                # 애니메이션 중 force=False 차단 vs force=True 중단 후 새 이미지 적용
                view.transition_mode = 2
                self.assertTrue(view.show_image(p1))
                self.assertFalse(view.show_image(p2, force=False))
                self.assertTrue(view.show_image(p2, force=True))
                view.anim.stop()
                view._on_anim_finished()
                self.assertIs(view.current_raw_pixmap, p2)

                view.refresh_scale_on_resize()
                self.assertFalse(view.front_item.pixmap().isNull())

                # QMovie 애니메이션 GIF 재생/일시정지/정리
                self.assertTrue(view.show_movie(gif_path))
                self.assertTrue(view.is_movie_active)
                self.assertIsNotNone(view._movie)
                view.set_movie_paused(True)
                view.refresh_scale_on_resize()
                view.clear_view()
                self.assertFalse(view.is_movie_active)
                self.assertIsNone(view._movie)
                self.assertIsNone(view.current_raw_pixmap)
            finally:
                view.clear_view()
                view.close()
                view.deleteLater()
                QApplication.processEvents()

    def test_detachable_panel_all_modes_and_sync_bottom_geometry(self):
        prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
        mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
        p1 = mp.LocalMediaPlayer()
        p1.setGeometry(100, 80, 640, 360)
        p1.show()
        try:
            panel = p1.playlist_panel
            panel.show_panel()
            panel.set_panel_mode("right", notify=False)
            self.assertEqual(panel.mode, "right")
            self.assertIs(panel.parent(), p1.central_widget)

            panel.bottom_height = 240
            panel.set_panel_mode("bottom", notify=False)
            self.assertEqual(panel.mode, "bottom")
            self.assertIsNone(panel.parent())
            panel.sync_bottom_geometry()
            self.assertEqual(panel.width(), p1.frameGeometry().width())
            self.assertGreaterEqual(panel.height(), 180)

            panel.set_panel_mode("floating", notify=False)
            self.assertEqual(panel.mode, "floating")
            self.assertIsNone(panel.parent())

            panel.set_panel_mode("right", notify=False)
            self.assertEqual(panel.mode, "right")
            self.assertIs(panel.parent(), p1.central_widget)
        finally:
            self._dispose_player(p1)
            mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_player_popups_rate_seek_playlist_editing_and_animated_gif(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                # 1. 점프/인터벌 팝업 유효성 검증 (state="error" 및 정상 갱신)
                p1.open_jump_popup()
                p1.jump_input.setText("0")
                p1._execute_custom_jump()
                self.assertEqual(p1.jump_input.property("state"), "error")

                p1.jump_input.setText("abc")
                p1._execute_custom_jump()
                self.assertEqual(p1.jump_input.property("state"), "error")

                p1.jump_input.setText("15")
                p1._execute_custom_jump()
                self.assertEqual(p1.custom_seek_sec, 15)
                self.assertEqual(p1.btn_seek_unit.text(), "15s")

                p1.open_slideshow_interval_popup()
                p1.interval_input.setText("0.2")
                p1._execute_slideshow_interval()
                self.assertEqual(p1.interval_input.property("state"), "error")

                p1.interval_input.setText("2.5")
                p1._execute_slideshow_interval()
                self.assertEqual(p1.image_slideshow_interval, 2500)

                # 2. 배속 조절 및 리셋 + 경계 클램프
                p1.adjust_playback_rate(delta=0.25)
                self.assertAlmostEqual(p1.playback_rate, 1.25)
                p1.adjust_playback_rate(delta=5.0)
                self.assertAlmostEqual(p1.playback_rate, 4.0)
                p1.adjust_playback_rate(delta=-5.0)
                self.assertAlmostEqual(p1.playback_rate, 0.25)
                p1.adjust_playback_rate(reset=True)
                self.assertAlmostEqual(p1.playback_rate, 1.0)

                # 3. seek_relative 음수 소수점 오프셋 포맷 (-1500ms -> -1.5초)
                p1.stack.setCurrentIndex(p1.STACK_VIDEO)
                with patch.object(p1.player, "position", return_value=5000), \
                     patch.object(p1.player, "duration", return_value=20000), \
                     patch.object(p1.player, "setPosition") as mock_pos:
                    p1.seek_relative(-1500)
                mock_pos.assert_called_once_with(3500)
                self.assertIn("-1.5초", p1.osd_label.text())

                # 4. 재생목록 이동 / 선택 제거 / 비우기 (STACK_GUIDE 복귀) + 애니메이션 GIF 로드/일시정지
                img1 = os.path.join(tmpdir, "a.png")
                img2 = os.path.join(tmpdir, "b.png")
                for img_p in (img1, img2):
                    im = QImage(32, 32, QImage.Format.Format_ARGB32)
                    im.fill(QColor(theme.TOKENS["--filament-orange"]))
                    im.save(img_p, "PNG")
                gif_path = os.path.join(tmpdir, "c_anim.gif")
                with open(gif_path, "wb") as f:
                    f.write(_build_two_frame_gif_bytes())

                p1._append_paths_to_playlist([img1, img2, gif_path])
                self.assertEqual(len(p1.playlist), 3)

                p1.playlist_widget.setCurrentRow(0)
                p1.move_playlist_item(1)
                self.assertEqual(os.path.basename(p1.playlist[1]), "a.png")

                # GIF 로드 시 QMovie 활성화 및 image_timer 미동작
                gif_idx = p1.playlist.index(gif_path)
                p1.load_media(gif_idx, force=True)
                self.assertEqual(p1.stack.currentIndex(), p1.STACK_IMAGE)
                self.assertTrue(p1.image_view.is_movie_active)
                self.assertFalse(p1.image_timer.isActive())

                p1.toggle_play_pause()
                self.assertTrue(p1.is_image_paused)
                self.assertIn("GIF 일시정지", p1.osd_label.text())
                p1.toggle_play_pause()
                self.assertFalse(p1.is_image_paused)
                self.assertIn("GIF 재생", p1.osd_label.text())

                # 선택 항목 제거
                p1.playlist_widget.clearSelection()
                p1.playlist_widget.setCurrentRow(0)
                p1.remove_selected_playlist_items()
                self.assertEqual(len(p1.playlist), 2)

                # 전체 비우기 -> STACK_GUIDE 복귀
                p1.clear_playlist()
                self.assertEqual(p1.playlist, [])
                self.assertEqual(p1.stack.currentIndex(), p1.STACK_GUIDE)
                self.assertFalse(p1.image_view.is_movie_active)
            finally:
                self._dispose_player(p1)
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_seek_step_cycle_button_shortcut_osd_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            settings_path = os.path.join(tmpdir, "settings.json")
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = settings_path
            p2 = None
            try:
                self.assertEqual(p1.seek_step_mode, "seek_3")
                self.assertEqual(p1.btn_seek_step.text(), "⏱3s")

                shortcuts = {
                    sc.key().toString(): sc
                    for sc in p1.findChildren(QShortcut)
                }
                self.assertIn("N", shortcuts)

                expected_cycle = [
                    ("seek_10", "⏱10s", "[⏱ 탐색 단위: 10초]"),
                    ("seek_custom", "🎯89s", "[🎯 사용자 지정: 89초]"),
                    ("seek_3", "⏱3s", "[⏱ 탐색 단위: 3초]"),
                ]
                with patch.object(QApplication, "activeModalWidget", return_value=None), \
                     patch.object(QApplication, "focusWidget", return_value=p1):
                    for idx, (mode, btn_txt, osd_txt) in enumerate(expected_cycle):
                        if idx % 2 == 0:
                            p1.btn_seek_step.click()
                        else:
                            shortcuts["N"].activated.emit()
                            QApplication.processEvents()
                        self.assertEqual(p1.seek_step_mode, mode)
                        self.assertEqual(p1.btn_seek_step.text(), btn_txt)
                        self.assertEqual(p1.osd_label.text(), osd_txt)

                # seek_custom 상태에서 custom_seek_sec 변경 시 버튼 텍스트 갱신
                p1.cycle_seek_step_mode()  # seek_10
                p1.cycle_seek_step_mode()  # seek_custom
                self.assertEqual(p1.seek_step_mode, "seek_custom")
                p1.open_jump_popup()
                p1.jump_input.setText("25")
                p1._execute_custom_jump()
                self.assertEqual(p1.btn_seek_step.text(), "🎯25s")

                p1._flush_settings_to_disk()
                saved = storage.load_app_settings(settings_path)
                self.assertEqual(saved["seek_step_mode"], "seek_custom")

                mp.LocalMediaPlayer.SHARED_SETTINGS = saved
                p2 = mp.LocalMediaPlayer()
                p2.settings_file = settings_path
                self.assertEqual(p2.seek_step_mode, "seek_custom")
                self.assertEqual(p2.btn_seek_step.text(), "🎯25s")
            finally:
                if p2 is not None:
                    self._dispose_player(p2)
                self._dispose_player(p1)
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_arrow_keys_seek_step_modes_ctrl_and_image_navigation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                p1.stack.setCurrentIndex(p1.STACK_VIDEO)
                with patch.object(QApplication, "activeModalWidget", return_value=None), \
                     patch.object(QApplication, "focusWidget", return_value=p1):
                    # 1. Left / Right under seek_3, seek_10, seek_custom
                    for mode, delta_ms in (
                        ("seek_3", 3000),
                        ("seek_10", 10000),
                        ("seek_custom", 89000),
                    ):
                        p1.seek_step_mode = mode
                        with patch.object(p1.player, "position", return_value=100000), \
                             patch.object(p1.player, "duration", return_value=300000), \
                             patch.object(p1.player, "setPosition") as mock_pos:
                            p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
                            p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier))
                        self.assertEqual(
                            [c.args[0] for c in mock_pos.call_args_list],
                            [100000 + delta_ms, 100000 - delta_ms],
                        )

                    # 2. Ctrl + Left / Right (±10s fixed)
                    p1.seek_step_mode = "seek_3"
                    with patch.object(p1.player, "position", return_value=100000), \
                         patch.object(p1.player, "duration", return_value=300000), \
                         patch.object(p1.player, "setPosition") as mock_ctrl_pos:
                        p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier))
                        p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier))
                    self.assertEqual(
                        [c.args[0] for c in mock_ctrl_pos.call_args_list],
                        [110000, 90000],
                    )

                    # 3. STACK_IMAGE prev / next navigation
                    img1 = os.path.join(tmpdir, "01.png")
                    img2 = os.path.join(tmpdir, "02.png")
                    for img_p in (img1, img2):
                        im = QImage(32, 32, QImage.Format.Format_ARGB32)
                        im.fill(QColor(theme.TOKENS["--filament-orange"]))
                        im.save(img_p, "PNG")
                    p1._append_paths_to_playlist([img1, img2])
                    self.assertEqual(p1.stack.currentIndex(), p1.STACK_IMAGE)
                    self.assertEqual(p1.current_index, 0)

                    for mode in ("seek_3", "seek_10", "seek_custom"):
                        p1.seek_step_mode = mode
                        p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
                        self.assertEqual(p1.current_index, 1)
                        p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier))
                        self.assertEqual(p1.current_index, 0)
            finally:
                self._dispose_player(p1)
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_shift_arrow_dynamic_seek_tiers_reversal_idle_and_image(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                p1.stack.setCurrentIndex(p1.STACK_VIDEO)
                pos_calls = []

                with patch.object(p1.player, "position", return_value=200000), \
                     patch.object(p1.player, "duration", return_value=600000), \
                     patch.object(p1.player, "setPosition", side_effect=pos_calls.append):
                    # 1단 (0.0s .. <3.0s): 1초
                    t0 = 1000.0
                    p1.seek_dynamic(1, now_ms=t0)
                    self.assertEqual(pos_calls[-1], 201000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] +1초 (0.0s)")

                    # 500ms 간격(<600ms) 연타 유지 -> 2.5s 시점 여전히 1단
                    for offset in (500.0, 1000.0, 1500.0, 2000.0, 2500.0):
                        p1.seek_dynamic(1, now_ms=t0 + offset)
                    self.assertEqual(pos_calls[-1], 201000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] +1초 (2.5s)")

                    # 2단 (3.0s .. <6.0s): 3초 (3.4s)
                    p1.seek_dynamic(1, now_ms=t0 + 3000.0)
                    p1.seek_dynamic(1, now_ms=t0 + 3400.0)
                    self.assertEqual(pos_calls[-1], 203000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 2단] +3초 (3.4s)")

                    # 3단 (6.0s .. <9.0s): 6초 (6.5s)
                    for offset in (3900.0, 4400.0, 4900.0, 5400.0, 5900.0, 6200.0, 6500.0):
                        p1.seek_dynamic(1, now_ms=t0 + offset)
                    self.assertEqual(pos_calls[-1], 206000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 3단] +6초 (6.5s)")

                    # 4단 (>=9.0s): 10초 (9.2s)
                    for offset in (7000.0, 7500.0, 8000.0, 8500.0, 9000.0, 9200.0):
                        p1.seek_dynamic(1, now_ms=t0 + offset)
                    self.assertEqual(pos_calls[-1], 210000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 4단] +10초 (9.2s)")

                    # 역방향 급브레이크 (<600ms 내에서도 0.0s / 1단 -1초 리셋)
                    p1.seek_dynamic(-1, now_ms=t0 + 9350.0)
                    self.assertEqual(pos_calls[-1], 199000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] -1초 (0.0s)")

                    # 400ms 후 같은 방향(-1): 0.4s -> 1단 유지
                    p1.seek_dynamic(-1, now_ms=t0 + 9750.0)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] -1초 (0.4s)")

                    # idle_reset_ms (600ms) 이상 휴지기 -> 0.0s / 1단 리셋
                    p1.seek_dynamic(-1, now_ms=t0 + 10350.0)
                    self.assertEqual(pos_calls[-1], 199000)
                    self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] -1초 (0.0s)")

                    # min_repeat_interval_ms > 0 쿨다운 스킵 및 역방향 즉시 허용 검증
                    with patch.dict(player_window.DYNAMIC_SEEK_CONFIG, {"min_repeat_interval_ms": 100}):
                        p1._dyn_start_ms = None
                        p1._dyn_last_tick_ms = None
                        p1._dyn_last_dir = 0

                        before_count = len(pos_calls)
                        p1.seek_dynamic(1, now_ms=20000.0)
                        self.assertEqual(len(pos_calls), before_count + 1)
                        self.assertEqual(pos_calls[-1], 201000)

                        # dt=50ms < 100ms: 동일 방향 스킵 (위치 이동 없음, _dyn_last_tick_ms 유지)
                        p1.seek_dynamic(1, now_ms=20050.0)
                        self.assertEqual(len(pos_calls), before_count + 1)
                        self.assertEqual(p1._dyn_last_tick_ms, 20000.0)

                        # dt=100ms >= 100ms: 동일 방향 허용
                        p1.seek_dynamic(1, now_ms=20100.0)
                        self.assertEqual(len(pos_calls), before_count + 2)
                        self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] +1초 (0.1s)")

                        # dt=20ms < 100ms라도 역방향은 쿨다운 없이 즉시 리셋 수행
                        p1.seek_dynamic(-1, now_ms=20120.0)
                        self.assertEqual(len(pos_calls), before_count + 3)
                        self.assertEqual(pos_calls[-1], 199000)
                        self.assertEqual(p1.osd_label.text(), "[⚡ 가속 탐색 1단] -1초 (0.0s)")

                # keyPressEvent(ShiftModifier) + STACK_AUDIO 검증
                p1.stack.setCurrentIndex(p1.STACK_AUDIO)
                with patch.object(QApplication, "activeModalWidget", return_value=None), \
                     patch.object(QApplication, "focusWidget", return_value=p1), \
                     patch.object(p1, "seek_dynamic") as mock_dyn:
                    p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier))
                    p1.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier))
                self.assertEqual([c.args[0] for c in mock_dyn.call_args_list], [1, -1])

                p1._dyn_start_ms = None
                p1._dyn_last_tick_ms = None
                p1._dyn_last_dir = 0
                with patch.object(p1.player, "position", return_value=50000), \
                     patch.object(p1.player, "duration", return_value=300000), \
                     patch.object(p1.player, "setPosition") as mock_audio_pos:
                    p1.seek_dynamic(1, now_ms=9000.0)
                mock_audio_pos.assert_called_once_with(51000)

                # STACK_IMAGE prev / next navigation on seek_dynamic
                img1 = os.path.join(tmpdir, "d1.png")
                img2 = os.path.join(tmpdir, "d2.png")
                for img_p in (img1, img2):
                    im = QImage(32, 32, QImage.Format.Format_ARGB32)
                    im.fill(QColor(theme.TOKENS["--filament-orange"]))
                    im.save(img_p, "PNG")
                p1._append_paths_to_playlist([img1, img2])
                self.assertEqual(p1.stack.currentIndex(), p1.STACK_IMAGE)
                self.assertEqual(p1.current_index, 0)
                p1.seek_dynamic(1)
                self.assertEqual(p1.current_index, 1)
                p1.seek_dynamic(-1)
                self.assertEqual(p1.current_index, 0)
            finally:
                self._dispose_player(p1)
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings

    def test_input_focus_blocks_n_shortcut(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_settings = mp.LocalMediaPlayer.SHARED_SETTINGS
            mp.LocalMediaPlayer.SHARED_SETTINGS = copy.deepcopy(storage.DEFAULT_SETTINGS)
            p1 = mp.LocalMediaPlayer()
            p1.settings_file = os.path.join(tmpdir, "settings.json")
            try:
                shortcuts = {
                    sc.key().toString(): sc
                    for sc in p1.findChildren(QShortcut)
                }
                self.assertIn("N", shortcuts)
                for removed_key in ("F13", "F14", "F15"):
                    self.assertNotIn(removed_key, shortcuts)

                # 다양한 입력 위젯 & 모달 다이얼로그 가드 확인
                line_edit = QLineEdit(p1)
                text_edit = QTextEdit(p1)
                plain_edit = QPlainTextEdit(p1)
                combo = QComboBox(p1)
                spin = QSpinBox(p1)
                modal = QDialog(p1)
                for w in (p1.jump_input, line_edit, text_edit, plain_edit, combo, spin):
                    with patch.object(QApplication, "activeModalWidget", return_value=None), \
                         patch.object(QApplication, "focusWidget", return_value=w):
                        self.assertTrue(p1._is_input_focused())

                with patch.object(QApplication, "activeModalWidget", return_value=modal), \
                     patch.object(QApplication, "focusWidget", return_value=None):
                    self.assertTrue(p1._is_input_focused())

                # jump_input 포커스 시 N 단축키 차단
                self.assertEqual(p1.seek_step_mode, "seek_3")
                with patch.object(QApplication, "activeModalWidget", return_value=None), \
                     patch.object(QApplication, "focusWidget", return_value=p1.jump_input):
                    shortcuts["N"].activated.emit()
                    QApplication.processEvents()
                    self.assertEqual(p1.seek_step_mode, "seek_3")

                # 일반 상태에서는 N 단축키 정상 전달
                with patch.object(QApplication, "activeModalWidget", return_value=None), \
                     patch.object(QApplication, "focusWidget", return_value=p1):
                    shortcuts["N"].activated.emit()
                    QApplication.processEvents()
                    self.assertEqual(p1.seek_step_mode, "seek_10")
            finally:
                self._dispose_player(p1)
                mp.LocalMediaPlayer.SHARED_SETTINGS = prev_settings


if __name__ == "__main__":
    unittest.main(verbosity=2)
