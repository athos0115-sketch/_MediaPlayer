"""MediaPlayer 전용 파일·설정·아이콘·윈도우 스냅 스토리지 유틸리티."""

import json
import math
import os
import shutil
import struct
import sys
import tempfile
import wave

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QIcon, QImage, QImageReader, QPixmap

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    import winreg
    HAS_WIN32 = True
    HAS_WINREG = True
else:
    ctypes = None
    wintypes = None
    winreg = None
    HAS_WIN32 = False
    HAS_WINREG = False

VIDEO_EXTS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv",
    ".webm", ".flv", ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp",
}
AUDIO_EXTS = {
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".wma", ".opus",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tiff", ".jfif"}
SUPPORTED_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS

STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APP_NAME = "MediaPlayer_AutoPlay"

GWL_STYLE = -16
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000

DEFAULT_SETTINGS = {
    "volume": 70,
    "is_muted": False,
    "playback_rate": 1.0,
    "custom_seek_sec": 89,
    "seek_step_mode": "seek_3",
    "transition_mode": 4,
    "image_slideshow_interval": 5000,
    "is_shuffle": False,
    "repeat_mode": "none",
    "is_repeat_all": False,
    "always_on_top": False,
    "panels": {
        "playlist": {"mode": "right", "dock_width": 320, "bottom_height": 600},
    },
}

SEEK_STEP_MODES = ("seek_3", "seek_10", "seek_custom")


def get_base_dir() -> str:
    """실행 파일(.exe) 또는 스크립트(.py)의 기본 폴더 반환."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _is_dir_writable(dir_path: str) -> bool:
    """대상 디렉터리에 임시 파일을 생성·삭제할 수 있는지 쓰기 권한을 확인한다."""
    if not dir_path or not os.path.isdir(dir_path):
        return False
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=dir_path,
            prefix=".write_check_",
            delete=True,
        ):
            pass
        return True
    except OSError:
        return False


def get_data_root_dir() -> str:
    """PyInstaller dist 하위 실행 시 상위 프로젝트 루트를 반환하고, 읽기 전용이면 LOCALAPPDATA로 폴백."""
    base = get_base_dir()
    candidate = base
    parent1 = os.path.dirname(base)
    if os.path.basename(parent1).lower() in ("dist", "dist_v2", "dist_new"):
        project_root = os.path.dirname(parent1)
        if os.path.isdir(project_root):
            candidate = project_root

    if _is_dir_writable(candidate):
        return candidate

    fallback_base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    fallback_dir = os.path.join(fallback_base, "MediaPlayer")
    try:
        os.makedirs(fallback_dir, exist_ok=True)
    except OSError:
        pass
    return fallback_dir


def resolve_asset_path(filename: str) -> str:
    """data_root, base_dir, PyInstaller _MEIPASS의 assets 폴더에서 에셋 경로를 탐색한다."""
    candidates = [
        os.path.join(get_data_root_dir(), "assets", filename),
        os.path.join(get_base_dir(), "assets", filename),
    ]
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, "assets", filename))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return os.path.join(get_data_root_dir(), "assets", filename)


def convert_png_to_ico_pure_qt(png_path: str, ico_path: str) -> bool:
    """외부 Pillow 없이 순수 PyQt6 + struct만으로 멀티 해상도 .ico 파일 생성."""
    pix = QPixmap(png_path)
    if pix.isNull():
        return False

    src_image = pix.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    png_payloads = []
    for sz in sizes:
        scaled = src_image.scaled(
            QSize(sz, sz),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if scaled.format() != QImage.Format.Format_ARGB32:
            scaled = scaled.convertToFormat(QImage.Format.Format_ARGB32)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        scaled.save(buf, "PNG")
        buf.close()
        raw_bytes = bytes(ba)
        if raw_bytes:
            png_payloads.append((sz, raw_bytes))

    if not png_payloads:
        return False

    try:
        ico_dir = os.path.dirname(ico_path)
        if ico_dir:
            os.makedirs(ico_dir, exist_ok=True)
        header = struct.pack("<HHH", 0, 1, len(png_payloads))
        offset = 6 + 16 * len(png_payloads)
        dir_entries = []
        for sz, data in png_payloads:
            b_sz = 0 if sz >= 256 else sz
            entry = struct.pack(
                "<BBBBHHII",
                b_sz, b_sz, 0, 0, 1, 32, len(data), offset,
            )
            dir_entries.append(entry)
            offset += len(data)

        with open(ico_path, "wb") as f:
            f.write(header)
            for entry in dir_entries:
                f.write(entry)
            for _, data in png_payloads:
                f.write(data)
        return True
    except Exception:
        return False


def resolve_app_icon_path() -> str:
    """실행 폴더, assets, PyInstaller _MEIPASS에서 앱 아이콘 경로를 탐색한다."""
    base = get_base_dir()
    data_root = get_data_root_dir()

    search_dirs = [
        os.path.join(data_root, "assets"),
        os.path.join(base, "assets"),
        data_root,
        base,
    ]
    if hasattr(sys, "_MEIPASS"):
        search_dirs.append(os.path.join(sys._MEIPASS, "assets"))
        search_dirs.append(sys._MEIPASS)

    icon_names = (
        "player_icon.ico",
        "app_icon.ico",
        "player_icon.png",
        "app_icon.png",
        "icon.ico",
        "icon.png",
    )

    found_path = ""
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for name in icon_names:
            cand = os.path.join(d, name)
            if os.path.isfile(cand):
                found_path = cand
                break
        if found_path:
            break

    if not found_path:
        return ""

    target_dirs = {os.path.dirname(found_path), os.path.join(data_root, "assets")}
    for t_dir in target_dirs:
        ico_target = os.path.join(t_dir, "player_icon.ico")
        if not os.path.exists(ico_target) and found_path.lower().endswith(".png"):
            convert_png_to_ico_pure_qt(found_path, ico_target)

    preferred_ico = os.path.join(data_root, "assets", "player_icon.ico")
    if os.path.isfile(preferred_ico):
        return preferred_ico
    return found_path


def build_multi_size_qicon(icon_path: str) -> QIcon:
    """트레이(16x16), 제목줄(32x32), 작업표시줄(48~256px) 대응 다중 해상도 QIcon 생성."""
    if not icon_path or not os.path.isfile(icon_path):
        return QIcon()
    icon = QIcon(icon_path)
    pix_source = icon_path
    if icon_path.lower().endswith(".ico"):
        stem, _ = os.path.splitext(icon_path)
        sibling_png = f"{stem}.png"
        if os.path.isfile(sibling_png):
            pix_source = sibling_png
    pix = QPixmap(pix_source)
    if pix.isNull() and pix_source != icon_path:
        pix = QPixmap(icon_path)
    if not pix.isNull():
        for sz in (16, 24, 32, 48, 64, 128, 256):
            scaled = pix.scaled(
                QSize(sz, sz),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            icon.addPixmap(scaled)
    return icon


def load_auto_oriented_pixmap(image_path: str) -> QPixmap:
    """EXIF Orientation 메타데이터를 자동 반영하여 QPixmap 로드."""
    reader = QImageReader(image_path)
    reader.setAutoTransform(True)
    img = reader.read()
    if not img.isNull():
        return QPixmap.fromImage(img)
    return QPixmap(image_path)


def format_ms_to_time(ms: int) -> str:
    """밀리초(ms)를 HH:MM:SS 또는 MM:SS 문자열로 변환."""
    total_sec = max(0, int(ms // 1000))
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    seconds = total_sec % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def safe_save_json(file_path: str, data) -> None:
    """기존 파일을 .bak으로 백업한 뒤 임시 파일을 거쳐 원자적으로 JSON 저장."""
    try:
        parent_dir = os.path.dirname(os.path.abspath(file_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        if os.path.exists(file_path) and os.path.getsize(file_path) > 2:
            shutil.copy2(file_path, file_path + ".bak")
        tmp_path = file_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, file_path)
    except Exception as e:
        print(f"[JSON 안전 저장 오류 ({file_path})] {e}")


def safe_load_json(file_path: str, default_val):
    """메인 JSON 손상 시 .bak 백업 파일에서 자동 복구."""
    for candidate in (file_path, file_path + ".bak"):
        if os.path.exists(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if data is not None:
                        return data
            except Exception:
                pass
    return default_val


def _deep_merge_settings(defaults: dict, loaded: dict) -> dict:
    merged = {}
    for k, v in defaults.items():
        if isinstance(v, dict):
            sub = loaded.get(k) if isinstance(loaded.get(k), dict) else {}
            merged[k] = _deep_merge_settings(v, sub)
        else:
            merged[k] = loaded.get(k, v)
    return merged


def load_app_settings(file_path: str) -> dict:
    """settings.json에서 사용자 설정을 불러오고 누락 키는 기본값으로 보완한다."""
    raw = safe_load_json(file_path, {})
    if not isinstance(raw, dict):
        raw = {}
    merged = _deep_merge_settings(DEFAULT_SETTINGS, raw)
    if "repeat_mode" not in raw and bool(raw.get("is_repeat_all", False)):
        merged["repeat_mode"] = "all"
    if merged.get("repeat_mode") not in ("none", "all", "one"):
        merged["repeat_mode"] = "none"
    if merged.get("seek_step_mode") not in SEEK_STEP_MODES:
        merged["seek_step_mode"] = "seek_3"
    merged["is_repeat_all"] = merged["repeat_mode"] == "all"
    return merged


def save_app_settings(file_path: str, settings: dict) -> None:
    """사용자 설정을 settings.json에 안전하게 저장한다."""
    safe_save_json(file_path, settings)


def compute_magnetic_snap(moving_rect: QRect, target_rects: list, snap_dist: int = 18) -> QPoint:
    """화면 및 타 창 경계에 달라붙는 마그네틱 스냅 좌표 계산."""
    x, y = moving_rect.left(), moving_rect.top()
    w, h = moving_rect.width(), moving_rect.height()

    best_dx = snap_dist + 1
    best_dy = snap_dist + 1
    snapped_x = x
    snapped_y = y

    for r in target_rects:
        if not (y + h < r.top() - 60 or y > r.bottom() + 60):
            x_candidates = [
                (r.right() + 1, x),
                (r.left() - w - 1, x),
                (r.left(), x),
                (r.right() - w + 1, x),
            ]
            for target_x, cur_x in x_candidates:
                dist = abs(target_x - cur_x)
                if dist < best_dx:
                    best_dx = dist
                    snapped_x = target_x

        if not (x + w < r.left() - 60 or x > r.right() + 60):
            y_candidates = [
                (r.bottom() + 1, y),
                (r.top() - h - 1, y),
                (r.top(), y),
                (r.bottom() - h + 1, y),
            ]
            for target_y, cur_y in y_candidates:
                dist = abs(target_y - cur_y)
                if dist < best_dy:
                    best_dy = dist
                    snapped_y = target_y

    return QPoint(snapped_x, snapped_y)


def detect_rect_resize_edges(
    rect: QRect,
    global_pos: QPoint,
    margin: int = 8,
    allow_horizontal: bool = True,
    allow_vertical: bool = True,
) -> Qt.Edge:
    """사각형 경계선 기준으로 마우스 위치의 리사이즈 방향 엣지를 판별한다."""
    if not rect.adjusted(-2, -2, 2, 2).contains(global_pos):
        return Qt.Edge(0)

    edges = Qt.Edge(0)
    if allow_horizontal:
        if global_pos.x() <= rect.left() + margin:
            edges |= Qt.Edge.LeftEdge
        elif global_pos.x() >= rect.right() - margin:
            edges |= Qt.Edge.RightEdge

    if allow_vertical:
        if global_pos.y() <= rect.top() + margin:
            edges |= Qt.Edge.TopEdge
        elif global_pos.y() >= rect.bottom() - margin:
            edges |= Qt.Edge.BottomEdge

    return edges


def cursor_shape_for_edges(edges: Qt.Edge) -> Qt.CursorShape | None:
    """리사이즈 엣지 조합에 대응하는 Qt 커서 형태를 반환한다."""
    if not edges:
        return None
    if edges in (
        Qt.Edge.TopEdge | Qt.Edge.LeftEdge,
        Qt.Edge.BottomEdge | Qt.Edge.RightEdge,
    ):
        return Qt.CursorShape.SizeFDiagCursor
    if edges in (
        Qt.Edge.TopEdge | Qt.Edge.RightEdge,
        Qt.Edge.BottomEdge | Qt.Edge.LeftEdge,
    ):
        return Qt.CursorShape.SizeBDiagCursor
    if edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
        return Qt.CursorShape.SizeHorCursor
    if edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
        return Qt.CursorShape.SizeVerCursor
    return None


def compute_resized_rect(
    start_geom: QRect,
    edges: Qt.Edge,
    delta: QPoint,
    min_w: int,
    min_h: int,
) -> QRect:
    """시작 지오메트리와 드래그 델타, 최소 크기 제약으로 리사이즈된 사각형을 계산한다."""
    g = QRect(start_geom)

    if edges & Qt.Edge.LeftEdge:
        new_left = g.left() + delta.x()
        if g.right() - new_left >= min_w:
            g.setLeft(new_left)
    elif edges & Qt.Edge.RightEdge:
        new_w = g.width() + delta.x()
        if new_w >= min_w:
            g.setWidth(new_w)

    if edges & Qt.Edge.TopEdge:
        new_top = g.top() + delta.y()
        if g.bottom() - new_top >= min_h:
            g.setTop(new_top)
    elif edges & Qt.Edge.BottomEdge:
        new_h = g.height() + delta.y()
        if new_h >= min_h:
            g.setHeight(new_h)

    return g


def ensure_default_transition_sound(sound_path: str) -> None:
    """기본 페이지 전환 효과음 WAV가 없을 경우 절차적으로 생성한다."""
    if os.path.exists(sound_path):
        return
    try:
        os.makedirs(os.path.dirname(sound_path), exist_ok=True)
        sample_rate = 44100
        duration = 0.08
        num_samples = int(sample_rate * duration)
        with wave.open(sound_path, "w") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            for i in range(num_samples):
                t = i / sample_rate
                freq = 600 * math.exp(-t * 35) + 120
                envelope = math.exp(-t * 45)
                val = int(32767.0 * 0.25 * envelope * math.sin(2.0 * math.pi * freq * t))
                wav_file.writeframesraw(struct.pack("<h", val))
    except Exception:
        pass
