"""MediaPlayer 전용 Windows(Win32 API / 레지스트리) 유틸리티."""

import os
import re
import sys

from storage import (
    GWL_STYLE,
    HAS_WIN32,
    HAS_WINREG,
    STARTUP_APP_NAME,
    STARTUP_REG_PATH,
    WS_MAXIMIZEBOX,
    WS_MINIMIZEBOX,
    WS_SYSMENU,
    ctypes,
    winreg,
    wintypes,
)

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GA_ROOT = 2

_STARTUP_RUNNER_NAMES = {"python.exe", "pythonw.exe", "main.py"}


def enable_aero_snap_style(hwnd: int) -> None:
    """프레임리스 창에 Aero Snap 및 최소화·최대화·시스템 메뉴 스타일을 부여한다."""
    if not HAS_WIN32 or ctypes is None or wintypes is None or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t

        style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
        new_style = style | WS_MAXIMIZEBOX | WS_MINIMIZEBOX | WS_SYSMENU
        user32.SetWindowLongPtrW(hwnd, GWL_STYLE, new_style)
    except Exception as e:
        print(f"[Win32 스타일 적용 참고] {e}")


def set_window_topmost(hwnd: int, topmost: bool) -> bool:
    """SetWindowPos로 대상 창의 항상 위(Z-order) 상태를 적용한다."""
    if not HAS_WIN32 or ctypes is None or wintypes is None or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
        ok = user32.SetWindowPos(
            hwnd,
            insert_after,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
        return bool(ok)
    except Exception:
        return False


def is_cursor_over_hwnds(cursor_x: int, cursor_y: int, allowed_hwnds: set[int]) -> bool | None:
    """커서 좌표 아래 최상위 창 핸들이 허용 집합에 포함되는지 판정한다."""
    if not HAS_WIN32 or ctypes is None or wintypes is None:
        return None
    try:
        user32 = ctypes.windll.user32
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND

        pt = wintypes.POINT(int(cursor_x), int(cursor_y))
        hwnd_at = user32.WindowFromPoint(pt)
        if not hwnd_at:
            return False
        root_hwnd = user32.GetAncestor(hwnd_at, GA_ROOT)
        return int(root_hwnd or 0) in allowed_hwnds
    except Exception:
        return None


def build_startup_command(target_media_path: str, script_dir: str) -> str:
    """Windows 시작 프로그램 등록용 실행 커맨드라인 문자열을 생성한다."""
    norm_media = os.path.abspath(target_media_path)
    if getattr(sys, "frozen", False):
        exe_path = os.path.abspath(sys.executable)
        return f'"{exe_path}" "{norm_media}"'
    py_exe = os.path.abspath(sys.executable)
    pyw_exe = os.path.join(os.path.dirname(py_exe), "pythonw.exe")
    runner = pyw_exe if os.path.exists(pyw_exe) else py_exe
    base_dir = os.path.abspath(script_dir) if script_dir else os.path.dirname(os.path.abspath(__file__))
    script_path = os.path.join(base_dir, "main.py")
    return f'"{runner}" "{script_path}" "{norm_media}"'


def get_startup_registered_file(has_winreg: bool | None = None, winreg_mod=None) -> str:
    """레지스트리 Run 키에 등록된 부팅 자동 재생 미디어 경로를 조회한다."""
    use_winreg = HAS_WINREG if has_winreg is None else bool(has_winreg)
    reg = winreg if winreg_mod is None else winreg_mod
    if not use_winreg or reg is None:
        return ""
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, reg.KEY_READ) as key:
            val, _ = reg.QueryValueEx(key, STARTUP_APP_NAME)
        matches = re.findall(r'"([^"]+)"', str(val))
        exe_norm = os.path.normcase(os.path.abspath(sys.executable))
        valid_paths = [
            m
            for m in matches
            if os.path.basename(m).lower() not in _STARTUP_RUNNER_NAMES
            and os.path.normcase(os.path.abspath(m)) != exe_norm
        ]
        return valid_paths[-1] if valid_paths else ""
    except FileNotFoundError:
        return ""
    except Exception:
        return ""


def set_startup_auto_play(
    file_path: str,
    script_dir: str,
    has_winreg: bool | None = None,
    winreg_mod=None,
) -> tuple[bool, str]:
    """지정 미디어 파일을 부팅 시 자동 실행 레지스트리에 등록한다."""
    use_winreg = HAS_WINREG if has_winreg is None else bool(has_winreg)
    reg = winreg if winreg_mod is None else winreg_mod
    if not use_winreg or reg is None:
        return False, "Windows 환경에서만 지원하는 기능입니다"
    if not file_path or not os.path.isfile(file_path):
        return False, "유효한 파일이 아닙니다"
    try:
        cmd = build_startup_command(file_path, script_dir)
        with reg.OpenKey(reg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, reg.KEY_SET_VALUE) as key:
            reg.SetValueEx(key, STARTUP_APP_NAME, 0, reg.REG_SZ, cmd)
        return True, f"부팅 시 자동 재생 등록됨: {os.path.basename(file_path)}"
    except Exception as e:
        return False, f"레지스트리 등록 실패: {e}"


def remove_startup_auto_play(has_winreg: bool | None = None, winreg_mod=None) -> tuple[bool, str]:
    """부팅 시 자동 실행 레지스트리 등록 값을 제거한다."""
    use_winreg = HAS_WINREG if has_winreg is None else bool(has_winreg)
    reg = winreg if winreg_mod is None else winreg_mod
    if not use_winreg or reg is None:
        return False, "Windows 환경에서만 지원하는 기능입니다"
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, reg.KEY_SET_VALUE) as key:
            reg.DeleteValue(key, STARTUP_APP_NAME)
        return True, "부팅 시 자동 실행 설정이 해제되었습니다"
    except FileNotFoundError:
        return False, "등록된 부팅 자동 실행 설정이 없습니다"
    except Exception as e:
        return False, f"자동 실행 해제 실패: {e}"
