"""게임 창이 화면 앞에 보이는지 (결과 화면을 읽기 직전에만 확인. 창 제목·위치만 보고 게임 메모리는 읽지 않음)"""
import ctypes
import os
from ctypes import wintypes as wt

TITLE = "DJMAX RESPECT V"
_seen = [False]


def _api():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetTopWindow.argtypes, u.GetTopWindow.restype = [wt.HWND], wt.HWND
    u.GetWindow.argtypes, u.GetWindow.restype = [wt.HWND, wt.UINT], wt.HWND
    u.GetForegroundWindow.argtypes, u.GetForegroundWindow.restype = [], wt.HWND
    u.IsWindowVisible.argtypes = u.IsIconic.argtypes = [wt.HWND]
    u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    return u


_u = None


def _title(h):
    b = ctypes.create_unicode_buffer(256)
    _u.GetWindowTextW(h, b, 256)
    return b.value


def _cloaked(h):
    v = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(h), 14, ctypes.byref(v), 4)
    except Exception:
        return False
    return v.value != 0


def game_in_front():
    """게임 창이 맨 앞이거나, 다른 창에 안 가려져 있으면 True.
    알탭해서 보던 인터넷 글의 결과 사진을 내 점수로 읽던 문제 (2026-12-24 래더) 때문에 만듦.
    분석기 창과 클릭이 통과하는 겹침 창은 가린 것으로 치지 않음. 게임 창을 한 번도 못 찾았으면 막지 않음."""
    global _u
    try:
        if _u is None:
            _u = _api()
        fg = _u.GetForegroundWindow()
        if fg and _title(fg).strip() == TITLE:
            _seen[0] = True
            return True
        mine = {os.getpid(), os.getppid()}
        above = []
        h = _u.GetTopWindow(None)
        for _ in range(3000):
            if not h:
                break
            if _u.IsWindowVisible(h):
                rc = wt.RECT()
                _u.GetWindowRect(h, ctypes.byref(rc))
                if _title(h).strip() == TITLE:
                    _seen[0] = True
                    if _u.IsIconic(h):
                        return False
                    w, y = rc.right - rc.left, (rc.top + rc.bottom) // 2
                    for i in (1, 2, 3):
                        x = rc.left + w * i // 4
                        if any(a.left <= x < a.right and a.top <= y < a.bottom for a in above):
                            return False
                    return True
                pid = wt.DWORD(0)
                _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if (pid.value not in mine and not _u.IsIconic(h) and not (_u.GetWindowLongW(h, -20) & 0x20)
                        and rc.right > rc.left and rc.bottom > rc.top and not _cloaked(h)):
                    above.append(rc)
            h = _u.GetWindow(h, 2)
        return not _seen[0]
    except Exception:
        return True


def mine_over_game():
    """분석기 창이 게임 창보다 앞에 있으면 True. 뒤에 있으면 위치가 겹쳐도 결과 화면을 가리지 않음
    (2026-12-25: '항상 위에'를 끈 창이 게임 뒤에 있는데도 가린 것으로 보고 결과를 안 읽던 문제). 모르면 True"""
    global _u
    try:
        if _u is None:
            _u = _api()
        mine, over = {os.getpid(), os.getppid()}, False
        h = _u.GetTopWindow(None)
        for _ in range(3000):
            if not h:
                break
            if _u.IsWindowVisible(h):
                if _title(h).strip() == TITLE:
                    return over
                pid = wt.DWORD(0)
                _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value in mine and not _u.IsIconic(h) and not (_u.GetWindowLongW(h, -20) & 0x20):   # 클릭이 통과하는 겹침 창은 뺌
                    over = True
            h = _u.GetWindow(h, 2)
    except Exception:
        pass
    return True


def _covers(rc, w, h):
    return rc[0] <= 0 and rc[1] <= 0 and rc[2] >= w and rc[3] >= h


def game_info():
    """튜토리얼용: 게임 창 상태 (창 제목과 위치만 봄). 못 찾으면 None.
    {front: 앞에 보임, min: 최소화, rect: 게임 화면이 차지하는 곳(주 모니터 기준), full: 주 모니터를 꽉 채움, main: 주 모니터에 있음}"""
    global _u
    try:
        if _u is None:
            _u = _api()
        _u.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        _u.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        h = _u.GetTopWindow(None)
        for _ in range(3000):
            if not h:
                return None
            if _u.IsWindowVisible(h) and _title(h).strip() == TITLE:
                w, y = _u.GetSystemMetrics(0), _u.GetSystemMetrics(1)
                if _u.IsIconic(h):
                    return {"front": False, "min": True, "rect": None, "full": False, "main": True, "size": (0, 0)}
                c, p = wt.RECT(), wt.POINT(0, 0)
                _u.GetClientRect(h, ctypes.byref(c))
                _u.ClientToScreen(h, ctypes.byref(p))
                rc = (p.x, p.y, p.x + c.right, p.y + c.bottom)
                cx, cy = (rc[0] + rc[2]) // 2, (rc[1] + rc[3]) // 2
                return {"front": game_in_front(), "min": False, "rect": rc, "full": _covers(rc, w, y),
                        "main": 0 <= cx < w and 0 <= cy < y, "size": (c.right, c.bottom)}
            h = _u.GetWindow(h, 2)
    except Exception:
        pass
    return None
