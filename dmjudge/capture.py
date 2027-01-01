"""화면 캡처 + 노트 추적 (별도 프로세스에서 실행).

dxcam(Desktop Duplication)으로 플레이 영역만 캡처한다.
주사율은 따로 설정하지 않는다: 새 프레임이 나올 때마다 시각을 찍으므로 60/144/240Hz 모두 자동.
메시지: ("arr", lanes, ch, t_ms, conf, is_long), ("garr", ...) — '곡 끝' 상태라 버린 도달,
        ("cap", fps, speed, head_h, proc_ms_p95, 건너뛴 프레임 수), ("error", msg),
        ("result", [MAX 100%, 90%, ..., 1%, BREAK], t) — 곡이 끝나고 결과 화면 숫자를 읽었을 때,
        ("songend", t) / ("songstart", t, 근거) — 기어의 판정선이 사라짐 / 곡이 다시 시작됨
"""
from __future__ import annotations

import base64
import math
import time


# 새 화면을 기다리는 시간(ms, 0 = 안 기다림) / 마지막으로 답을 받은 시각(초) / 화면을 받는 간격(초, 0 = 모두 받음) / 다음에 받을 시각
ACQ = {"wait": 0, "t": 0.0, "gap": 0.0, "next": 0.0}


def rate_gap(rate):
    """[초당 캡처] → 화면을 받는 간격(초)"""
    return 1.0 / rate if rate in (36, 72, 144) else 0.0


def fix_dxcam():
    """dxcam의 메모리 이중 반납 고치기 (0.0.5 ~ 0.3.0 모두 있음).
    기어 영역 ↔ 전체 화면으로 크기를 바꿀 때마다 texture.Release()로 직접 반납한 뒤, 파이썬이 손잡이를 버리며 한 번 더 반납한다
    → 이미 없어진 메모리를 건드려 캡처 프로세스가 0xC0000005로 죽음 (결과 화면을 읽는 곡 끝에 몰림, 12/19~23 기록 82개에 11번).
    손잡이만 버리면 한 번씩만 반납된다. 반환: 고친 것 이름들"""
    done = []
    try:
        # '새 화면 없음'은 1초에 1500번쯤 오는 평범한 답인데, comtypes는 그때마다 오류 설명 글까지 만들어 예외를 던짐(70us)
        # → 같은 함수를 숫자로 답을 받게 부르고, 설명 없는 예외로 바꿔 던짐 (dxcam은 오류 번호만 봄)
        import comtypes
        import ctypes
        from dxcam._libs import dxgi
        k = [m[1] for m in dxgi.IDXGIOutputDuplication._methods_].index("AcquireNextFrame") + 7      # 앞의 IUnknown 3 + IDXGIObject 4
        call = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)(k, "AcquireNextFrame")

        def acquire(self, ms, info, res):
            hr = call(self, ACQ["wait"] or ms, info, res)
            ACQ["t"] = time.perf_counter()
            if hr < 0:
                timeout = hr & 0xFFFFFFFF == 0x887A0027
                raise comtypes.COMError(hr, "" if timeout else ctypes.FormatError(hr), (None,) * 5)
            if ACQ["gap"] and info._obj.AccumulatedFrames:      # (0 = 마우스만 움직임)
                late = ACQ["t"] - ACQ["next"]
                if late < -0.002:                               # 2ms = 화면이 나오는 시각의 흔들림
                    self.ReleaseFrame()                         # 베끼기 전에 바로 돌려줌: 화면 복사도 노트 읽기도 안 함
                    raise comtypes.COMError(0x887A0027 - (1 << 32), "", (None,) * 5)
                ACQ["next"] = (ACQ["next"] if late < ACQ["gap"] else ACQ["t"]) + ACQ["gap"]      # 멈칫한 뒤에는 새로 셈
            return hr
        dxgi.IDXGIOutputDuplication.AcquireNextFrame = acquire
        done.append("acquire")
    except Exception:
        pass
    try:
        from dxcam.core.stagesurf import StageSurface

        def release(self):
            if self.texture is not None:
                self.width = self.height = 0
                self.interface = None
                self.texture = None
        StageSurface.release = release
        done.append("stagesurf")
    except Exception:
        pass
    try:
        try:
            from dxcam.core.dxgi_duplicator import DXGIDuplicator as Dup      # 0.3
        except ImportError:
            from dxcam.core.duplicator import Duplicator as Dup               # 0.0.5

        def release_dup(self):
            if self.duplicator is not None:
                try:
                    self.release_frame()
                except Exception:
                    pass
                self.duplicator = None
        Dup.release = release_dup
        done.append("duplicator")
    except Exception:
        pass
    return done


def _crash_log():
    """캡처가 메모리 오류로 죽으면 어느 줄이었는지 capture_crash.log에 남긴다 (평소엔 빈 파일). 반환: 열어 둔 파일"""
    try:
        import faulthandler
        import os
        from .config import app_dir
        p = os.path.join(app_dir(), "capture_crash.log")
        f = open(p, "w" if os.path.exists(p) and os.path.getsize(p) > 200000 else "a", encoding="utf-8")
        faulthandler.enable(f, all_threads=True)
        return f
    except Exception:
        return None


def capture_process_main(q, stop_evt, cfg, cmd_q=None, nid_base=0):
    """nid_base: 노트 번호 시작값. 캡처를 다시 켤 때마다 겹치지 않게 본체가 올려 준다
    (예전엔 늘 1부터라, 앞에서 이미 FAST/SLOW 글자를 띄운 번호와 겹쳐 글자가 안 떴음)"""
    keep_log = _crash_log()
    from .power import follow_parent
    follow_parent()
    try:
        from . import tracker
        import itertools
        tracker._NID = itertools.count(int(nid_base) + 1)
    except Exception:
        pass
    try:
        import ctypes
        # 보통보다 높음(게임을 방해하지 않을 정도)
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x8000)
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 본체와 같게 (GDI 전체 화면 캡처가 실제 해상도로)
        except Exception:
            pass
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass
    from .power import no_throttle
    no_throttle()
    try:
        _run(q, stop_evt, cfg, cmd_q)
    except Exception as e:  # pragma: no cover
        import traceback
        q.put(("error", "캡처 오류: %r\n%s" % (e, traceback.format_exc())))


def gdi_grab_screen():
    """주 모니터 전체를 GDI(BitBlt)로 한 장 (BGR numpy). 화면이 멈춰 있어 dxcam이 '새 화면 없음'만 줄 때 결과 화면을 읽으려고.
    (분석기 창을 화면 캡처에서 빼 두면 여기에도 안 찍힘)"""
    import ctypes
    import numpy as np
    u32, g32 = ctypes.windll.user32, ctypes.windll.gdi32
    vp = ctypes.c_void_p                     # 64비트에서 핸들이 잘리지 않게
    u32.GetDC.restype = vp
    u32.GetDC.argtypes = [vp]
    u32.ReleaseDC.argtypes = [vp, vp]
    g32.CreateCompatibleDC.restype = vp
    g32.CreateCompatibleDC.argtypes = [vp]
    g32.CreateCompatibleBitmap.restype = vp
    g32.CreateCompatibleBitmap.argtypes = [vp, ctypes.c_int, ctypes.c_int]
    g32.SelectObject.restype = vp
    g32.SelectObject.argtypes = [vp, vp]
    g32.BitBlt.argtypes = [vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, vp, ctypes.c_int,
                           ctypes.c_int, ctypes.c_uint32]
    g32.GetDIBits.argtypes = [vp, vp, ctypes.c_uint, ctypes.c_uint, vp, vp, ctypes.c_uint]
    g32.DeleteObject.argtypes = [vp]
    g32.DeleteDC.argtypes = [vp]
    w, h = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
    sdc = u32.GetDC(0)
    mdc = g32.CreateCompatibleDC(sdc)
    bmp = g32.CreateCompatibleBitmap(sdc, w, h)
    old = g32.SelectObject(mdc, bmp)
    try:
        g32.BitBlt(mdc, 0, 0, w, h, sdc, 0, 0, 0x00CC0020 | 0x40000000)     # SRCCOPY | CAPTUREBLT

        class BIH(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                        ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                        ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                        ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]
        bi = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = np.empty((h, w, 4), dtype=np.uint8)
        if not g32.GetDIBits(mdc, bmp, 0, h, buf.ctypes.data_as(ctypes.c_void_p), ctypes.cast(ctypes.byref(bi), vp), 0):
            return None
        return np.ascontiguousarray(buf[:, :, :3])
    finally:
        g32.SelectObject(mdc, old)
        g32.DeleteObject(bmp)
        g32.DeleteDC(mdc)
        u32.ReleaseDC(0, sdc)


class Grabber:
    """캡처 전용 스레드: 새 프레임만 기다리다가 나오는 순간 시각을 찍는다.

    예전에는 분석이 끝난 뒤에 grab()을 불러서, 분석이 프레임 간격(144Hz = 6.9ms)만큼 걸리면
    이미 몇 ms 지난 프레임에 '지금' 시각이 찍혔다 → 노트 도달 시각이 늦게, 들쭉날쭉하게 잡힘.
    이제 분석 속도와 상관없이 시각은 '프레임이 처음 보인 순간' (직전 빈 확인과 이번 확인의 중간).
    """

    def __init__(self, grab_fn):
        import threading
        self.grab_fn = grab_fn
        self.cond = threading.Condition()
        self.frame = None
        self.t = 0.0
        self.seq = 0
        self.stop = False
        self.err = None
        self.full_fn = None        # 결과 화면 확인용 전체 화면 캡처 (요청이 있을 때만 한 장)
        self.full_req = False
        self.full = None
        self.full_fb = None        # 화면이 멈춰 dxcam이 새 화면을 안 줄 때 쓰는 GDI 캡처 (주 모니터만)
        self.full_req_t = None
        self.hb = time.perf_counter()     # 캡처 스레드가 살아 있는지 (멈추면 본체가 캡처를 다시 시작)
        self.stage = ""
        self.on_stage = None       # 결과 화면용 전체 캡처에 들어갈 때 본체에 알림 (캡처 프로세스가 죽으면 어디서 죽었는지 남기려고)
        self.present_fn = None     # 방금 받은 프레임이 화면에 나온 시각(초). 없으면 재지 않음
        self.lags = []             # 화면에 나온 뒤 우리가 찍은 시각까지 (ms) — 재기만 하고 판정에는 쓰지 않음
        self.wait = False          # True = grab_fn이 새 화면이 나올 때까지 기다림 (ACQ)
        self.th = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.th.start()

    def _loop(self):
        try:
            import comtypes
            comtypes.CoInitializeEx(0)
        except Exception:
            pass
        prev_empty = None                       # 직전에 '새 프레임 없음'을 확인하기 시작한 시각
        while not self.stop:
            self.hb = time.perf_counter()
            if self.full_req and self.full_fn is not None:
                now_ = time.perf_counter()
                if self.full_req_t is None:
                    self.full_req_t = now_
                ACQ["next"] = 0.0               # 부탁받은 전체 화면은 건너뛰지 않음 (그 뒤로 화면이 안 바뀔 수 있음)
                try:
                    self.stage = "full"
                    if self.on_stage is not None:
                        self.on_stage("full")
                    ff = self.full_fn()
                except Exception:
                    ff = None
                if ff is None and self.full_fb is not None and now_ - self.full_req_t > 0.25:
                    # 0.25초 동안 화면이 안 바뀜(멈춘 결과 화면) → GDI로 한 장
                    try:
                        self.stage = "gdi"
                        if self.on_stage is not None:
                            self.on_stage("gdi")
                        ff = self.full_fb()
                    except Exception:
                        ff = None
                    if ff is None:
                        self.full_fb = None          # 안 되는 환경이면 다시 시도하지 않음
                if ff is not None:
                    self.full = ff.copy()
                    self.full_req = False
                    self.full_req_t = None
                    continue
            t0 = time.perf_counter()
            try:
                self.stage = "grab"
                f = self.grab_fn()
            except Exception as e:              # pragma: no cover
                self.err = e
                with self.cond:
                    self.cond.notify_all()
                return
            if f is None:
                prev_empty = t0
                if not self.wait or time.perf_counter() - t0 < 0.0002:      # 기다리지 않고 바로 돌아옴 (화면을 못 받는 중)
                    time.sleep(0.0002)
                continue
            # 프레임은 prev_empty ~ t0 사이 어딘가에 나왔다 → 가운데로 추정 (간격이 넓으면 t0)
            if self.wait:
                tf = ACQ["t"]                   # 기다리다가 화면이 나온 순간 깨어남
            elif prev_empty is not None and t0 - prev_empty < 0.003:
                tf = (prev_empty + t0) / 2.0
            else:
                tf = t0
            prev_empty = None
            if self.present_fn is not None:
                try:
                    lag = (tf - self.present_fn()) * 1000.0
                    if -50.0 < lag < 200.0:
                        self.lags.append(lag)
                except Exception:
                    self.present_fn = None
            if not getattr(f, "flags", None) or not f.flags.owndata:
                f = f.copy()                    # 캡처 라이브러리 버퍼를 다음 grab이 덮어써도 안전하게
            with self.cond:
                self.frame, self.t = f, tf
                self.seq += 1
                self.cond.notify_all()

    def get(self, last_seq, timeout=0.05):
        """last_seq 다음 프레임 중 가장 최근 것: (seq, frame, t_sec, 건너뛴 수) 또는 None"""
        with self.cond:
            if self.seq == last_seq and self.err is None:
                self.cond.wait(timeout)
            if self.err is not None:
                raise self.err
            if self.seq == last_seq:
                return None
            return self.seq, self.frame, self.t, self.seq - last_seq - 1


def colors_of(cfg):
    c = dict(cfg["colors"])
    if cfg.get("dark_notes"):
        c["v_min"] = min(int(c.get("v_min", 140)), 90)
    from .tracker import wide_colors
    wide_colors(c, cfg.get("wide_rgb"))                      # 게임에서 바꾼 사이드·트리거 색
    c["cat"] = bool(cfg.get("cat_notes", False))             # 고양이 노트 스킨: 레인 노트의 기준 자리 (tracker.lift)
    c["ring_merge"] = bool(cfg.get("ring_notes", False))     # 동그란(고리) 노트 스킨: 위·아래 테두리 조각 합치기
    return c


def make_tracker(geom, cfg, lanes):
    """노트 추적기: 늘 정교한 추적(precise.py). 예전에 있던 끄는 칸은 없앴고, 설정에 남은 "precise" 값은 보지 않음 (2026-12-28).
    FADE IN을 골랐으면 그 전용 추적"""
    if cfg.get("fade_in"):
        from .fade import FadeTracker, kind_of
        if kind_of(cfg):
            return FadeTracker(geom, colors_of(cfg), lanes=lanes, kind=kind_of(cfg), dark=bool(cfg.get("dark_notes")))
    from .precise import PreciseTracker
    return PreciseTracker(geom, colors_of(cfg), lanes=lanes)


BIG_EFFECT_FRAC = 0.30


def fs_key(cfg):
    """영역 보정이 바뀌면 글자 자리도 다시 봐야 하므로, 어느 영역에서 찾은 자리인지 표시"""
    g = cfg.get("geometry") or {}
    return [round(float(g.get(k, 0.0)), 1) for k in ("x0", "x1", "top", "judge_y")]


def fs_pos_of(cfg):
    """저장해 둔 게임 FAST/SLOW 글자 자리 (없으면 None = 기본 자리)"""
    p = cfg.get("fs_pos") or {}
    return p.get("pos") or None if p.get("key") == fs_key(cfg) else None


def judge_shape_of(cfg):
    """저장해 둔 판정선 모양 (없거나 영역이 바뀌었으면 None = 첫 곡에서 배움)"""
    import numpy as np
    p = cfg.get("judge_shape") or {}
    try:
        a = np.frombuffer(base64.b64decode(p["px"]), np.uint8).reshape(p["dim"]) if p.get("key") == fs_key(cfg) else None
        return a if a is not None and a.shape == (5, 64, 3) else None
    except Exception:
        return None


def pack_shape(cfg, band):
    import numpy as np
    b = np.clip(np.rint(band), 0, 255).astype(np.uint8)
    return {"key": fs_key(cfg), "dim": list(b.shape), "px": base64.b64encode(b.tobytes()).decode("ascii")}


def _region_and_geom(cfg):
    g = cfg["geometry"]
    pad = 2
    left = int(g["x0"]) - pad
    top = int(g["top"])
    right = int(g["x1"]) + pad
    bottom = int(g["judge_y"]) + 4
    occl = g["occl_y"]
    if cfg.get("big_effects"):
        # 판정 이펙트가 큰 스킨(판정선 위로 높이 솟는 캔 모양 등): 추적 한계선을 영역 높이 30% 지점까지 올림
        occl = min(occl, g["judge_y"] - (g["judge_y"] - g["top"]) * BIG_EFFECT_FRAC)
    geom = {
        "x0": g["x0"] - left, "x1": g["x1"] - left,
        "top": 0, "occl_y": occl - top, "judge_y": g["judge_y"] - top,
    }
    ind = indicator_rect(cfg)
    if ind is not None and ind[0] < g["x1"] and ind[0] + ind[2] > g["x0"]:
        geom["mask"] = (ind[1] - top - 2, ind[1] + ind[3] - top + 2)
    return (left, top, right, bottom), geom


def indicator_size(o):
    """(기본 높이, 실제 창 높이, 위로 늘린 만큼): 글자가 크면 창을 위로 늘리고 막대 줄은 그대로 둔다"""
    from .ind_render import text_px
    h0 = int(o["height"])
    P = text_px(o)
    h = max(h0, int(math.ceil((16 + 1.1 * P) / 0.62)) + 2)
    up = int(round((h - h0) * 0.62))
    return h0, h, up


def indicator_rect(cfg):
    """인디케이터 창의 화면 위치 (x, y, w, h). 꺼져 있으면 None.
    드래그로 옮긴 적이 있으면 그 위치(x, y), 없으면 플레이 영역 기준 기본 위치."""
    from .ind_state import opts_of, side_w
    from .edition import is_obs
    g = cfg.get("geometry")
    o = opts_of(cfg)
    if not g or not o["enabled"] or is_obs():      # OBS판: 게임 위에 띄우는 창이 없음
        return None
    h0, h, up = indicator_size(o)
    fw = g["x1"] - g["x0"]
    w = int(fw * max(0.2, min(1.5, float(o["width_frac"])))) + 2 * side_w(o)      # 막대 + 양옆 FAST/SLOW 자리
    if o.get("x") is not None and o.get("y") is not None:
        cx = float(o["x"])                     # 저장된 값 = 막대 가운데 x, 위쪽 y (기본 글자 크기 기준)
        return int(cx - w / 2), int(o["y"]) - up, w, h
    y = int(g["judge_y"] - (g["judge_y"] - g["top"]) * float(o["y_frac"]) - h0 / 2) - up
    x = int(g["x0"] + (fw - w) / 2)
    return x, y, w, h


class FrameDump:
    """진단용: 최근 1.2초 동안 분석기가 본 화면(플레이 영역, 3px 간격 세로줄)을 메모리에 두었다가
    요청이 오면 그 순간 앞뒤 프레임을 파일로 저장한다 (누르는 순간 예상과 확정값이 크게 다를 때)."""

    def __init__(self, geom, out_dir, keep_ms=1200.0, max_files=15):
        import collections
        self.top, self.occ = int(geom["top"]), int(geom["occl_y"])
        self.bot = int(round(geom["judge_y"])) + 4
        self.buf = collections.deque()
        self.keep = keep_ms
        self.pending = []
        self.out_dir = out_dir
        self.left = max_files
        self.last_req = -1e9
        self.geom = dict(geom)

    def feed(self, frame, t):
        if self.left <= 0 and not self.pending:           # 더 저장할 수 없음: 매 장 복사할 까닭도 없음
            if self.buf:
                self.buf.clear()
            return
        f = frame[self.top:self.bot]
        w = f.shape[1] // 3
        if w:                                             # f[:, ::3]와 같은 세로줄인데 여섯 배쯤 빠름
            import cv2
            f = cv2.resize(f[:, :w * 3], (w, f.shape[0]), interpolation=cv2.INTER_NEAREST)
        self.buf.append((t, f))
        while self.buf and t - self.buf[0][0] > self.keep:
            self.buf.popleft()
        if self.pending and t > self.pending[0][0] + self.pending[0][2]:
            tr, pre, post, tag = self.pending.pop(0)
            sel = [(tt, f) for tt, f in self.buf if tr - pre <= tt <= tr + post]
            if sel and self.left > 0:
                self.left -= 1
                self._save(tr, sel, tag)

    def request(self, t, pre=900.0, post=300.0, tag=""):
        if self.left > 0 and t - self.last_req > 1500.0:
            self.last_req = t
            self.pending.append((t, pre, post, tag))

    def _save(self, tr, sel, tag=""):
        import os
        import threading
        import zipfile
        import numpy as np
        os.makedirs(self.out_dir, exist_ok=True)
        path = os.path.join(self.out_dir, "dump_%d%s.npz" % (int(tr), ("_" + tag) if tag else ""))
        ts = np.array([x[0] for x in sel])
        g = self.geom

        def w():
            try:
                # 한 장씩 씀: 1.2초치(60MB 넘음)를 한 덩어리로 묶으면 그동안 화면 읽기가 26ms 멈췄음 (2026-12-30, 치는 중 간헐적인 렉)
                rest = dict(t=ts, t_req=tr, step=3, top=self.top,
                            geom=np.array([g["x0"], g["x1"], g["top"], g["occl_y"], g["judge_y"]]))
                f0 = sel[0][1]
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
                    with z.open("frames.npy", "w", force_zip64=True) as o:
                        np.lib.format.write_array_header_1_0(o, {"descr": np.lib.format.dtype_to_descr(f0.dtype), "fortran_order": False,
                                                                 "shape": (len(sel),) + f0.shape})
                        for _, f in sel:
                            o.write(f.tobytes())
                            time.sleep(0.002)
                    for k, v in rest.items():
                        with z.open(k + ".npy", "w") as o:
                            np.lib.format.write_array(o, np.asanyarray(v))
            except Exception:
                pass
        threading.Thread(target=w, daemon=True).start()


def open_cam(monitor=0):
    """화면 캡처 열기. 0 = 주 모니터: 그래픽카드가 둘이거나 첫 번째 출력이 주 모니터가 아닌 PC에서도 주 모니터를 찾아 연다"""
    import dxcam
    m = int(monitor or 0)
    if m == 0:
        for d in range(4):
            try:
                return dxcam.create(device_idx=d, output_idx=None, output_color="BGR")
            except (IndexError, RuntimeError):      # 이 그래픽카드에는 주 모니터가 없음 / 그래픽카드가 더 없음
                continue
    return dxcam.create(output_idx=m, output_color="BGR")


def _run(q, stop_evt, cfg, cmd_q=None):
    import cv2
    cv2.setNumThreads(1)       # 그림이 작아 나눠 해도 빨라지지 않고, 스레드를 깨우고 기다리는 데 CPU만 더 씀
    can_wait = "acquire" in fix_dxcam()
    from queue import Empty
    from .config import log_error
    from .tracker import FastSlowText, JudgeLineWatch, LaneFinder

    region, geom = _region_and_geom(cfg)
    cam = open_cam(cfg.get("monitor", 0))
    if cam is None:
        q.put(("error", "화면 캡처 장치를 만들 수 없어요 (모니터 번호 확인)"))
        return
    mode = cfg.get("mode")
    nl = int(cfg["modes"][mode]["lanes"]) if mode in cfg.get("modes", {}) else 6
    # 자동 판별: 분석은 늘 한 가지 레인 수로만 하고(부하 그대로), 내려오는 노트를 보고 버튼이 바뀐 걸 알면 그때 갈아 끼운다.
    # 노트가 위에 나타나자마자 알아내므로 첫 노트가 판정선에 닿기 전에 바뀐다.
    # 버튼을 직접 골랐어도 늘 확인한다: 고른 버튼은 첫 짐작일 뿐 (골라 둔 것을 잊고 다른 버튼을 치면 그 판이 통째로 틀리게 저장됐음).
    # 다만 고른 것을 뒤집을 때는 훨씬 확실해야 함 (finder.firm)
    auto = bool(cfg.get("auto_mode"))
    trackers = {nl: make_tracker(geom, cfg, nl)}
    finder = LaneFinder(geom, colors_of(cfg))
    det = {"sent": None, "ok": False, "new": False, "n": 0}               # 본체에 알린 레인 수. 곡이 바뀌면 다시 알림
    cur_n = [nl]
    bias = float(cfg.get("capture_bias_ms", 0.0))
    fstext = FastSlowText(geom, fs_pos_of(cfg))            # 게임 FAST/SLOW 글자 (영점 추천용)
    jwatch = JudgeLineWatch(geom, ref=judge_shape_of(cfg))                          # 판정선이 사라지면 곡 끝
    # 진단용 화면 저장은 [설정]의 '진단용 화면 저장'을 켰을 때만 (v0.6.2: 기본 꺼짐).
    # 꺼져 있으면 화면을 모아 두지도 않음 → 프레임마다 복사·압축 저장 부담 없음
    def make_dumper(n_files=40):
        try:
            from .config import app_dir, dump_room
            import os
            return FrameDump(geom, os.path.join(app_dir(), "dumps"), max_files=min(n_files, dump_room()))
        except Exception:
            return None
    dumper = make_dumper() if (cfg.get("diag_8b") and cmd_q is not None) else None
    q.put(("info", "캡처 시작: 영역 %s" % (region,)))

    n, t_rep = 0, time.perf_counter()
    proc = []
    import sys
    sys.setswitchinterval(0.0005)            # 분석 중에도 캡처 스레드가 바로 깨어나게

    def grab_new():
        """새로 그려진 기어 화면만. 마우스만 움직여도 윈도우가 '바뀜'이라며 옛 그림을 다시 주는데, 거기에 지금 시각을 붙이면 노트가 늦게 온 것처럼 보임"""
        f = cam.grab(region=region)
        return None if getattr(getattr(cam, "_duplicator", None), "accumulated_frames", 1) == 0 else f
    grabber = Grabber(grab_new)
    grabber.full_fn = lambda: cam.grab()
    dup_ = getattr(cam, "_duplicator", None)
    if getattr(dup_, "performance_frequency", 0) and hasattr(dup_, "latest_frame_ticks"):      # dxcam 0.3부터
        grabber.present_fn = lambda: cam._duplicator.latest_frame_ticks / cam._duplicator.performance_frequency
    if int(cfg.get("monitor", 0) or 0) == 0 and sys.platform == "win32":
        grabber.full_fb = gdi_grab_screen
    grabber.on_stage = lambda st: q.put(("cstage", st, time.perf_counter() * 1000.0))
    # 새 화면이 나왔는지 1초에 1500번 물어보는 대신, 나올 때까지 윈도우 안에서 기다림 (2026-12-31: 묻는 횟수 1/7, 시각 흔들림 0.19→0.01ms).
    # 10ms마다는 돌아와서 전체 화면 부탁이나 끄라는 말이 왔는지 봄
    if can_wait:
        ACQ["wait"], grabber.wait = 10, True
        ACQ["gap"] = rate_gap(cfg.get("cap_rate"))
    grabber.start()
    seq, skipped = 0, 0
    # 곡 끝 → 결과 화면 숫자 읽기: 노트(확실한 도달)가 100개 넘게 나온 뒤 1.5초 넘게 끊기면 0.4초마다 전체 화면 확인
    from .gamewin import game_box, game_in_front, mine_over_game
    from .result_ocr import read_button, read as read_result, read_mission, read_open, read_center, read_ladder, read_judge_badge, to_1080
    QUIET_MS = 4000.0            # 노트나 판정선이 이만큼 안 보이면 결과 화면인지 확인
    NO_GHOST = (None, 0)
    rs = {"ghost": NO_GHOST, "n": 0, "last": None, "next": 0.0, "prev": None, "jtry": 0, "jwait": False, "cover": None,
          "m100": None, "told": False, "g": 0, "r": 0, "vals": None, "tdue": None, "tn": 0,
          "mid": None, "midp": None, "mids": 0.0, "lad": None, "btn": None,
          "w0": None, "w": 0.0, "wg": 0.0, "saw": False, "blind": False, "said": False, "box": None, "away": 0.0, "hid": False, "end": False,
          "tfor": None, "twin": False, "tpk": False}      # 이름 다시 읽기: 이미 게임 창만 찍어 본 결과 / 이번에 그렇게 할지 / 그렇게 찍는 중      # w: 곡이 끝난 뒤 결과 화면이 나오는지 지켜본 것 (no_result)
    # mid 등: 결과 화면 가운데 세 숫자: (멈춘 값, 화면, 가린 창) / 바로 앞에 읽은 값 / 마지막으로 보인 시각

    # 분석기 창이 결과 화면 숫자 자리를 가리는지 (1080p 기준 칸): 일반 결과 = 왼쪽 JUDGEMENT DETAILS,
    # 미션 결과 = 오른쪽 원 둘레의 MAX 100% · MAX 1~90% · BREAK. 가린 칸은 읽지 않고 '창을 옮겨 주세요'라고 알림 (rhid).
    # 예전에는 읽는 동안 분석기 창을 화면 캡처에서 숨겼는데, 보안 프로그램이 의심할 만한 동작이라 v0.6.7에서 없앰
    # 칸은 result_ocr가 실제로 읽는 숫자 자리 그대로 (가운데 빈 곳을 가린 창 때문에 안 읽지 않게)
    from .result_ocr import MISSION_BOX, OPEN_BOX, OPEN2_BOX, FREE_BOX, X0, X1, Y0, Y1
    NUM_AREAS = [[(X0, Y0, X1, Y1)]] + [[b_[:4] for b_ in bs] for bs in (MISSION_BOX, OPEN_BOX + OPEN2_BOX, FREE_BOX)]

    mon0 = int(cfg.get("monitor", 0) or 0) == 0
    from .wincap import Peek
    peek = Peek()                            # 게임이 다른 창에 가려졌을 때만 씀

    def ask_full():
        """화면 한 장을 찍어 달라고 함. 창 모드면 그때 게임 창이 있던 곳도 적어 둠"""
        try:
            rs["box"] = game_box() if mon0 else None
        except Exception:
            rs["box"] = None
        grabber.full_req = True

    def take_full():
        """찍힌 화면 (없으면 None). 창 모드면 게임 창만큼만 잘라서: 뒤에서 쓰는 숫자 자리는 모두 게임 화면 기준"""
        full, grabber.full = grabber.full, None
        b = rs["box"]
        return full if full is None or b is None else full[b[1]:b[3], b[0]:b[2]].copy()

    def cover_now():
        """게임 화면을 가리는 분석기 창의 위치 (x, y, w, h, 화면 폭, 화면 높이). 창 모드면 게임 창 기준. 창이 게임보다 뒤에 있으면 None"""
        c, b = rs["cover"], rs["box"]
        if not c or not mine_over_game():
            return None
        return c if b is None else (c[0] - b[0], c[1] - b[1], c[2], c[3], b[2] - b[0], b[3] - b[1])

    def cover_areas():
        """(일반 결과 숫자를 가림, 미션 결과 숫자를 가림, 오픈매치 결과 숫자를 가림, 일반 결과 가운데 숫자를 가림)"""
        c = cover_now()
        if not c:
            return False, False, False, False
        x, y, w, h, sw, sh = c
        k = 1920.0 / max(1.0, float(sw))
        x0, y0, x1, y1 = x * k, y * k, (x + w) * k, (y + h) * k
        return tuple(any(x0 < a1 and a0 < x1 and y0 < b1 and b0 < y1 for a0, b0, a1, b1 in ar) for ar in NUM_AREAS)
    # 래더·버서스: 곡 첫 노트 때 전체 화면 한 장으로 'HARD JUDGEMENT' 띠 확인 (곡마다 최대 3번, 프레임 1장만 씀)
    J_AT = (1, 40, 120)

    def check_judge():
        if rs["jtry"] >= len(J_AT) or rs["n"] < J_AT[rs["jtry"]]:
            return
        if rs["jwait"]:
            if grabber.full is None:
                return
            full = take_full()
            rs["jwait"] = False
            try:
                kind = read_judge_badge(full)
            except Exception:
                log_error("판정 띠 읽기")
                kind = None
            if kind is not None:
                q.put(("judge", kind, time.perf_counter() * 1000.0))
                rs["jtry"] = len(J_AT)
            else:
                rs["jtry"] += 1
        elif not grabber.full_req:
            ask_full()
            rs["jwait"] = True
    # [기록 저장]이 켜져 있으면 확정된 결과 화면 한 장을 메인으로 넘긴다 (곡이 끝난 뒤 한 번, 플레이 중 부하 없음)
    rec = {"on": bool(cfg.get("record_save", False))}

    def drain_cmds():
        nonlocal dumper
        if cmd_q is None:
            return
        try:
            while True:
                cmd = cmd_q.get_nowait()
                if cmd[0] == "dump" and dumper is not None:
                    if len(cmd) > 2:          # 8B 진단: 그 순간 앞 0.35초 ~ 뒤 0.08초만 (파일 크기 줄임)
                        dumper.request(cmd[1], 350.0, 80.0, cmd[2])
                    else:
                        dumper.request(cmd[1])
                elif cmd[0] == "dumpmax":
                    if dumper is None:
                        dumper = make_dumper(int(cmd[1]))
                elif cmd[0] == "dumpoff":
                    dumper = None
                elif cmd[0] == "resultwatch":
                    # 캡처가 결과 화면을 읽다가 죽어서 다시 켜짐 → 새 캡처도 바로 결과 화면을 찾게 (곡 끝 상태를 이어받음)
                    rs["n"] = max(rs["n"], 100)
                    rs["last"] = time.perf_counter() * 1000.0 - 4000.0
                    rs["blind"] = True                     # 캡처가 꺼져 있던 동안 결과 화면이 지나갔을 수 있음
                elif cmd[0] == "fsseek":               # 지난 곡에서 게임 글자를 못 읽음 (글자를 옮겼을 수 있음) → 자리를 다시 찾기
                    fstext.known = False
                elif cmd[0] == "relearn":              # 게임이 써 준 버튼과 레인 수가 달랐음
                    finder.forget()
                elif cmd[0] == "rate":
                    ACQ["gap"] = rate_gap(cmd[1]) if can_wait else 0.0
                elif cmd[0] == "recsave":
                    rec["on"] = bool(cmd[1])
                elif cmd[0] == "rcover":
                    rs["cover"] = cmd[1]
                elif cmd[0] == "title":            # 곡 이름을 못 읽음(알림창에 가림 등) → 결과 화면을 다시 찍어 보냄
                    if rs["vals"] is not None:
                        # 처음 한 번은 바로, 게임 창만 (위에 뜬 다른 프로그램의 알림은 안 찍힘). 그래도 못 읽으면 1.5초마다 화면 그대로
                        rs["twin"], rs["tfor"] = rs["tfor"] is not rs["vals"], rs["vals"]
                        rs["tdue"], rs["tn"] = time.perf_counter() * 1000.0 + (0.0 if rs["twin"] else 1500.0), 0
                elif cmd[0] == "reopen":
                    # 버려진 도달이 키 입력과 맞음(본체 판단) → 곡이 시작된 것: 다시 받는다
                    if jwatch.reopen():
                        if not use_mid(time.perf_counter() * 1000.0, late=True):
                            drop_pics(True)
                            no_result(time.perf_counter() * 1000.0)
                            rs["btn"] = None              # 앞 곡 화면에서 읽은 버튼 글자를 새 곡 결과에 쓰지 않음
                        q.put(("songstart", cmd[1] if len(cmd) > 1 else 0.0, "keys"))
                        det["sent"], det["new"] = None, True
                        rs["jtry"], rs["jwait"] = 0, False
        except Empty:
            pass
        except Exception:
            log_error("캡처 명령")

    def check_title():
        """이름을 못 읽은 결과 화면이 아직 떠 있으면 한 장 더 보냄. 다음 곡 노트가 나왔거나 화면이 바뀌었으면 그만둠"""
        if rs["tdue"] is None:
            return
        now = time.perf_counter() * 1000.0
        if rs["n"] > 0:
            rs["tdue"] = rs["vals"] = None
            return
        if now < rs["tdue"]:
            return
        if rs["tn"] % 2 == 0:                     # 새로 찍어 달라고 함
            grabber.full, peek.im = None, None
            rs["tpk"] = rs["twin"] or not game_in_front()
            (peek.ask if rs["tpk"] else ask_full)()
            rs["tn"] += 1
            return
        full = peek.take() if rs["tpk"] else take_full()
        if full is None:
            if rs["tpk"] and not peek.busy() and not peek.works():      # 게임 창만 찍을 수 없음 (최소화·예전 윈도우): 화면 그대로 다시
                rs["twin"], rs["tn"], rs["tdue"] = False, rs["tn"] + 1, now + 1000.0
                if rs["tn"] >= 6:
                    rs["tdue"] = rs["vals"] = None
            return
        rs["tn"] += 1
        try:
            small = to_1080(full)
            same = (rs["tpk"] or game_in_front()) and rs["vals"] in (read_result(small, False), read_open(small, False), read_center(small, False))
        except Exception:
            same = False
        if same:
            q.put(("title", full, None if rs["tpk"] else cover_now()))
            rs["tdue"] = None
        elif rs["tn"] < 6:                        # 화면이 바뀌는 중이거나 잠깐 다른 창: 두 번 더
            rs["tdue"] = now + 1000.0
        else:
            rs["tdue"] = rs["vals"] = None

    pics = {"b": [], "next": 0.0}              # 결과를 아직 못 읽은 화면들 (JPEG, 최대 6장): 끝내 못 읽으면 왜 못 읽었는지 보려고 남김

    def keep_pic(full, now):
        """곡 끝 4초 뒤부터 2초마다 한 장. [기록 저장]이 켜져 있고 게임이 앞에 있을 때만 (부르는 쪽에서 확인)"""
        if not rec["on"] or len(pics["b"]) >= 6 or now < pics["next"] or now - rs["last"] < 4000.0:
            return
        import cv2
        pics["next"] = now + 2000.0
        try:
            ok, b = cv2.imencode(".jpg", full, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                pics["b"].append(b.tobytes())
        except Exception:
            log_error("못 읽은 화면 남기기")

    def drop_pics(send):
        b, pics["b"], pics["next"] = pics["b"], [], 0.0
        if send and b:
            q.put(("upics", b))

    def no_result(now):
        """앞 판에 결과 화면이 없었던 것이 확실하면(중간에 나감·재시작) 본체에 알림: 그 판은 저장하지 않는다.
        게임 화면을 1.5초 넘게 못 본 적이 있거나(다른 창·분석기 창에 가림·캡처가 다시 켜짐) 숫자가 한 번이라도 보였으면 알리지 않음"""
        if rs["last"] is None or rs["blind"] or rs["saw"]:
            return
        if rs["w0"] is None:                      # 지켜볼 틈도 없이 다시 시작함: 결과 화면이 나올 시간이 없었음
            ok = now - rs["last"] < 6000.0
        else:
            ok = max(rs["wg"], now - rs["w"]) <= 1500.0
        if ok:
            q.put(("nores", now, rs["last"]))

    def new_song():
        """곡이 끝남: 다음 곡의 버튼을 새로 알아내서 알림"""
        det.update(sent=None, ok=False, new=False, n=0)
        finder.reset()

    def done(kind, vals, full, opened, now, cover, late=False):
        """결과 확정 → 본체에 알림. late: 다음 곡이 이미 시작됨 (판정선 상태는 건드리지 않음)"""
        drop_pics(False)
        closed, cut = False, None
        if not late:
            # 결과 화면이 확인됐으므로 판정선이 사라진 뒤의 '노트'는 대기 화면의 그림 (게임 합계를 알면 빼는 쪽이 더 맞을 때만)
            a_, k_ = rs["ghost"]
            if a_ is not None and a_ == jwatch.shown and (kind != "result" or abs(rs["n"] - k_ - sum(vals)) < abs(rs["n"] - sum(vals))):
                cut = a_
                q.put(("cut", cut))
            closed = jwatch.close()
            shape = jwatch.keep()
            if shape is not None:
                q.put(("jline", pack_shape(cfg, shape)))
        if closed:                              # 판정선으로 곡 끝을 못 알아챈 판
            q.put(("songend", now if cut is None else cut))
            new_song()
        button, rs["btn"] = rs["btn"] if kind == "result" else None, None
        q.put((kind, vals, now, full if rec["on"] else None, opened, cover, button))
        if closed and not jwatch.shape_ok() and jwatch.reopen():
            # 판정선 모양을 믿을 수 없으면 다음 곡 시작을 그것으로 못 알아챔(앞부분 노트가 버려짐) → 기다리지 않고 바로 새 곡으로
            q.put(("songstart", now, "result"))
            det["new"] = True
        rs["vals"], rs["tdue"] = vals if kind == "result" else None, None
        rs["n"], rs["prev"], rs["jtry"] = 0, None, 0
        rs["m100"], rs["told"] = None, False
        rs["mid"] = rs["midp"] = None
        rs["ghost"] = NO_GHOST

    def use_mid(now, late=False):
        """왼쪽 표를 읽기 전에 결과 화면을 넘김 → 가운데에서 두 번 같게 읽어 둔 세 숫자로 확정"""
        m, rs["mid"], rs["midp"] = rs["mid"], None, None
        if m is None:
            return False
        done("result", m[0], m[1], True, rs["mids"], m[2], late)      # 화면을 본 때: 확정을 다음 곡이 시작된 뒤에 해도 앞 판의 결과로
        return True

    def check_result():
        now = time.perf_counter() * 1000.0
        if rs["n"] < 100 or rs["last"] is None:
            return
        quiet = now - rs["last"] >= (1500.0 if jwatch.ended else QUIET_MS)
        # 대기 화면의 움직이는 그림이 노트로 읽히면 노트가 안 끊긴다 → 판정선이 그만큼 안 보여도 결과 화면을 확인 (2027-01-02 버서스: 곡 끝을 25초 늦게 앎)
        if not quiet and jwatch.lost(now) < QUIET_MS:
            return                                # 치는 중 잠깐 쉬는 곳에서는 전체 화면을 찍지 않는다 (찍는 동안 노트 시각이 밀림)
        if rs["mid"] is not None and now - rs["mids"] > 1500.0:
            use_mid(now)
            return
        if rs["w0"] is None and quiet:
            rs["w0"] = rs["w"] = now
        if jwatch.ended and quiet and not rs["said"] and now - rs["w0"] > 20000.0:      # 20초를 지켜봐도 결과 화면이 없음: 중간에 나간 판
            rs["said"] = True
            no_result(now)
        if now - rs["last"] - rs["away"] > 120000.0:          # 2분 넘게 결과 화면을 못 찾으면 포기 (게임 화면을 볼 수 없던 시간은 빼고)
            q.put(("rstat", rs["g"], rs["r"]))
            if use_mid(now):
                return
            drop_pics(True)
            no_result(now)
            q.put(("rfail", now, rs["n"], rs["g"], rs["r"], rs["told"]))      # 본체가 '결과 화면을 못 읽었어요' 안내 (v0.6.2)
            rs["n"], rs["jtry"] = 0, 0
            rs["m100"], rs["told"] = None, False
            return
        full, hid = take_full(), False
        cn, cm, co, cc = cover_areas()
        pk = peek.take()
        if pk is not None:                        # 가려진 게임 창에서 받은 그림: 가린 창이 안 찍히므로 모든 칸을 읽을 수 있음
            full, hid, cn, cm, co, cc = pk, True, False, False, False, False
        elif (cn or cm or co or cc) and peek.works():
            full = None                           # 디맥냥이 창이 숫자를 가림: 게임 창만 따로 받아서 봄
            if now >= rs["next"]:
                peek.ask()
                rs["next"] = now + 1000.0
            return
        if (cn or co) and not rs["told"] and now - rs["last"] > 10000.0:
            rs["told"] = True                     # 10초가 지나도 못 읽음: 창이 왼쪽 숫자 자리에 있다고 알림
            q.put(("rhid", now, "왼쪽"))
        if full is None and now >= rs["next"] and not grabber.full_req:
            if not game_in_front():               # 다른 창을 보는 중 (인터넷 글의 결과 사진을 읽지 않게)
                peek.ask()                        # 게임 창의 그림만 따로 받음 (2026-12-30: 알트탭하면 결과를 못 읽던 것)
                if not peek.works():              # 최소화했거나 이 윈도우에서 안 됨: 돌아올 때까지 기다림
                    rs["prev"] = None
                    rs["away"] += 1000.0
                rs["next"] = now + 1000.0
                return
            ask_full()
            rs["next"] = now + 400.0
        if full is None:
            return
        if not hid and not game_in_front():       # 찍는 사이에 다른 창으로 넘어감
            rs["prev"] = None
            return
        kind = "result"
        vals, opened = None, False
        try:
            small = to_1080(full)                 # 한 번만 줄여 같이 씀 (1440p·4K는 줄이는 데 시간이 걸림)
            # 분석기 창이 가린 칸은 읽지 않는다 (창 글자를 숫자로 잘못 읽지 않게)
            if not cn:
                vals = read_result(small, False)
            if vals is None and not cm:
                vals = read_mission(small, False)          # 미션 모드 결과 화면 (MAX 100% / 1~90% / BREAK만)
            if vals is None and not co:
                vals = read_open(small, False)             # 오픈매치 결과 화면 (숫자 종류는 미션과 같지만 보통 곡)
                opened = vals is not None
            if vals is None:
                lv = read_ladder(small, False)             # 래더 대기 화면 (라운드 점수만)
                if lv is not None:
                    kind, vals = "lresult", lv
        except Exception:
            log_error("결과 화면 읽기")
            vals, small = None, None
        rs["g"] += 1
        mid = None
        if kind == "result" and not opened and (vals is None or len(vals) == 12) and not cc:
            try:
                mid = read_center(small, False)
            except Exception:
                log_error("결과 가운데 숫자 읽기")
        if kind == "result" and not opened and (vals or mid):
            # 게임이 써 준 버튼: 결과 화면을 볼 때마다 읽어 둔다. 결과를 빨리 넘기면 마지막에 찍은 화면은 어두워지는 중이라 글자를 못 읽음
            try:
                rs["btn"] = read_button(small, False) or rs["btn"]
            except Exception:
                log_error("버튼 글자 읽기")
        if mid is not None:
            if mid == rs["midp"]:
                rs["mid"] = (mid, full, None if hid else cover_now())
            elif rs["mid"] is not None and rs["mid"][0] != mid:
                rs["mid"] = None                  # 아직 올라가는 중이던 값: 새 값이 두 번 나올 때까지 모르는 것으로
            rs["midp"], rs["mids"] = mid, now
            rs["saw"] = True
            if vals is None:
                rs["prev"] = None
                rs["next"] = now + 200.0          # 곧 표가 나오거나 화면이 넘어감: 조금 더 자주 봄
                rs["r"] += 1
                return
        rs["r"] += vals is not None
        if small is not None and not (cn or cm or co or cc):       # 결과 화면이 떠 있었다면 보였을 화면
            rs["wg"], rs["w"] = max(rs["wg"], now - rs["w"]), now
        rs["saw"] = rs["saw"] or vals is not None or mid is not None
        if vals is None:
            rs["prev"] = None
            keep_pic(full, now)
            if cm and not rs["told"]:
                # 미션 결과 화면인지: 창에 안 가린 왼쪽 MAX 100% 숫자(노란 글자)가 두 번 연속 같은 값으로 읽히면
                # (숫자가 올라가는 애니메이션이 끝남) 창이 나머지 숫자를 가린 것
                try:
                    from .result_ocr import MISSION_BOX, _read_box
                    m100 = _read_box(small, MISSION_BOX[0])
                except Exception:
                    m100 = None
                if m100 and m100 == rs["m100"]:
                    rs["told"] = True
                    q.put(("rhid", now, "오른쪽"))
                rs["m100"] = m100
            return
        if kind == "lresult" and (vals["round"], vals["L"]) == rs["lad"]:       # (상대 점수는 늦게 나오기도 해서 안 견줌)
            return                                # 앞 라운드 점수 줄이 그대로 보임: 이번 라운드 점수가 아직 안 나옴
        # 확정: 표와 가운데 숫자가 서로 맞으면 한 화면으로 충분, 하나만 보이면 두 번 연속 같을 때.
        # 서로 다르면 합이 작은 쪽이 틀린 것 (올라가는 중이거나 다른 창에 앞자리가 잘린 값은 늘 작음)
        ref = None if len(vals) != 12 else mid or (rs["mid"][0] if rs["mid"] is not None else None)
        if (ref is not None and ref == [vals[0], sum(vals[1:11]), vals[11]]) or (
                vals == rs["prev"] and (ref is None or sum(ref) <= sum(vals))):
            if kind == "lresult":
                rs["lad"] = (vals["round"], vals["L"])
            done(kind, vals, full, opened, now, None if hid else cover_now())
        else:
            rs["mids"] = now
            rs["prev"] = vals

    REST_MS = 30.0               # 플레이 화면이 아닐 때 노트를 살피는 간격
    wake_t = look_t = -1e9       # 이때까지는 모두 봄 / 마지막으로 살핀 시각
    hid = [False, -1e9]          # 게임 창이 안 보임 / 마지막으로 확인한 시각
    by_front = mon0 and bool(cfg.get("focus_only", True))      # 게임 창이 아닐 때의 키도 받도록 설정했으면 창을 안 따짐
    hb_sent = [0.0]
    btn_ok, got_t = False, -1e9          # 버튼이 확실해져 그만 보는 중 / 마지막 확실한 도달
    while not stop_evt.is_set():
        check_result()
        check_title()
        check_judge()
        got_f = grabber.get(seq)
        nowh = time.perf_counter()
        if nowh - hb_sent[0] > 1.0:
            hb_sent[0] = nowh
            age = nowh - grabber.hb
            q.put(("hb", round(age, 2), grabber.stage))
            if age > 4.0:
                # 캡처 스레드가 4초 넘게 멈춤 (캡처 장치가 응답 없음) → 본체가 캡처를 다시 시작하게 알리고 끝냄
                q.put(("caphang", grabber.stage, round(age, 1)))
                return
        if got_f is None:
            drain_cmds()                             # 결과 화면이 멈춰 있어도 '제목 다시'·창 옮긴 소식은 받는다
            continue
        seq, frame, tf, sk = got_f
        skipped += sk
        t0 = time.perf_counter()
        t = tf * 1000.0 + bias
        got = False
        gate = jwatch.ended          # 곡이 끝나 판정선이 없는 동안: 화면에 잡히는 것은 노트로 치지 않음 (결과 화면 전환 그림 등)
        # 게임 창이 꺼졌거나 다른 창에 가렸으면 쉼 (바탕화면의 글자를 노트로 읽지도 않음).
        # 플레이 화면이 아닌 것이 확실하면 30ms마다 한 장만 살핌. 무엇이 내려오면(모르는 기어 스킨일 수 있음) 바로 모두 봄 (2026-12-31)
        if by_front and not 0.0 <= t - hid[1] < 250.0:
            was, hid[0], hid[1] = hid[0], not game_in_front(), t
            if was and not hid[0]:               # 게임으로 돌아옴: 나가기 전에 보던 노트는 이미 없음
                trackers = {k_: make_tracker(geom, cfg, k_) for k_ in trackers}
                wake_t, btn_ok = t + 500.0, False
        rest = hid[0] or (t > wake_t and 0.0 <= t - look_t < REST_MS and jwatch.away(t))
        if not rest:
            look_t = t
        n_gated = 0                  # 그동안 버린 확실한 도달 수 (꾸준히 나오면 곡이 다시 시작된 것으로 봄)
        # 정하기 전에는 12ms마다, 정한 뒤에는 0.1초마다 (틀렸으면 바로잡게). 확실해지면 그만 보고, 새 곡이거나 노트가 2초 끊기면
        # 다시 봄 (버튼을 바꾸려면 곡을 나가야 하므로 그동안 노트가 끊김)
        if det["sent"] is None or not finder.sure or not 0.0 <= t - got_t < 2000.0:
            btn_ok = False
        g_ = None if rest or btn_ok else finder.feed(frame, t, 12.0 if det["sent"] is None or finder.count < finder.NEED else 100.0)
        if g_ is not None and (auto or g_ == cur_n[0] or finder.firm):
            btn_ok = g_ == det["sent"] and finder.firm
            det["ok"] = True                 # 이번 곡에서 버튼을 알아냄 (곡 시작을 확인하는 동안에도)
            if g_ != cur_n[0]:
                cur_n[0] = g_
                trackers = {g_: make_tracker(geom, cfg, g_)}
            # 결과 화면을 아직 못 읽었으면 노트가 확실히 많이 보일 때만 (앞 곡 결과가 다른 버튼으로 저장되지 않게)
        if (det["ok"] and not gate and cur_n[0] != det["sent"]
                and (det["new"] or rs["n"] < 100 or finder.count >= 15)):
            det["sent"], det["new"] = cur_n[0], False
            q.put(("lanes", cur_n[0], t))
        for lanes, tr in (() if rest else trackers.items()):
            evs = tr.update(frame, t)
            if gate:
                n_gated = max(n_gated, sum(1 for e_ in evs if e_[2] >= 1))
                # 버리는 확실한 도달도 본체에 알려 둔다: 그 레인 키 입력과 맞으면 곡 시작으로 보고 되살림
                for (ch, ta, conf, is_long), nid in zip(evs, tr.last_ids):
                    if conf >= 1:
                        q.put(("garr", lanes, ch, ta, conf, bool(is_long), nid))
                continue
            for (ch, ta, conf, is_long), nid in zip(evs, tr.last_ids):
                q.put(("arr", lanes, ch, ta, conf, bool(is_long), nid))
                if conf >= 1:
                    got, got_t = True, t
                    rs["n"] += 1
                    if jwatch.lost(t) > 0.0:         # 판정선이 안 보이는 동안의 노트: (마지막으로 보인 때, 몇 개)
                        g0 = rs["ghost"]
                        rs["ghost"] = (jwatch.shown, g0[1] + 1 if g0[0] == jwatch.shown else 1)
                    if det["sent"] is None and det["n"] >= 0:
                        det["n"] += 1
                        if det["n"] >= 40:       # 노트가 이만큼 지나도록 버튼을 확인 못 함: 짐작인 채로 조용히 넘어가지 않고 알림
                            det["n"] = -1
                            q.put(("lanes", None, t))
                    now_ = time.perf_counter() * 1000.0
                    if (rs["n"] > 100 and rs["w0"] is not None and not rs["saw"] and not rs["blind"] and not rs["end"] and jwatch.shape_ok()
                            and max(rs["wg"], now_ - rs["w"]) <= 1500.0):
                        q.put(("norest", rs["last"]))      # 노트가 끊긴 동안 기어가 한 번도 안 사라졌고 결과 화면도 없었음 (쉬는 곳이거나 빠르게 다시 시작)
                    rs["last"], rs["away"], rs["end"] = now_, 0.0, False
                    rs["m100"], rs["told"] = None, False
                    rs["w0"], rs["wg"], rs["saw"], rs["blind"], rs["said"] = None, 0.0, False, False, False
            if tr.vchanges:
                for tv, v0, v1 in tr.vchanges:
                    q.put(("vchg", lanes, tv, v0, v1))
                tr.vchanges = []
            s2 = getattr(tr, "second", None)
            if s2 is not None and s2.wipes:              # 보이던 노트가 한꺼번에 사라짐 (빠른 재시작일 수 있음)
                for tw in s2.wipes:
                    q.put(("wipe", tw))
                s2.wipes = []
            if s2 is not None and s2.jumps:              # 멈칫한 뒤 따라잡음
                for tw in s2.jumps:
                    q.put(("jump", tw))
                s2.jumps = []
            pr = tr.predictions(t)
            if pr or evs or getattr(tr, "last_blobs", None):      # 노트처럼 생긴 것이 움직임 (제자리 그림은 이미 빠져 있음)
                wake_t = t + 500.0
            if (pr or evs) and not gate:
                # (게임 FAST/SLOW 글자가 떠 있어도 예상은 안 틀어짐: 글자를 그려 넣은 화면과 비교해 99%가 0.1ms 안)
                q.put(("pred", lanes, [(x[0], x[1], x[2], bool(x[3]), bool(x[4]) if len(x) > 4 else False) for x in pr]))
        try:
            jev = None
            if got or not jwatch.idle(t):
                tr0_ = trackers.get(cur_n[0]) or next(iter(trackers.values()))
                covered = not rest and jwatch.cover_from(getattr(tr0_, "last_blobs", ()), t)
                jev = jwatch.feed(frame, t, got, covered, n_gated)
        except Exception:
            log_error("판정선 보기")
            jev = None
        if jev == "end":
            q.put(("songend", t))
            rs["end"] = True
            new_song()
            if rs["n"] >= 100 and rs["last"] is not None:      # 결과 화면 확인을 바로 시작
                rs["last"] = min(rs["last"], time.perf_counter() * 1000.0 - 1500.0)
        elif jev == "start":
            if not use_mid(time.perf_counter() * 1000.0, late=True):      # 앞 곡 결과가 남아 있으면 새 곡을 알리기 전에 먼저
                drop_pics(True)                       # 앞 곡 결과를 못 읽은 채 다음 곡이 시작됨
                no_result(time.perf_counter() * 1000.0)
            q.put(("songstart", t, jwatch.start_kind))
            if rs["last"] is not None:
                rs["last"] = max(rs["last"], time.perf_counter() * 1000.0)
            det["sent"], det["new"] = None, True       # 새 곡이 시작됨: 알아낸 버튼을 바로 알림
            q.put(("rstat", rs["g"], rs["r"]))        # 앞 곡 결과 화면을 몇 번 찍고 몇 번 읽었는지 (진단용)
            rs["g"] = rs["r"] = 0
            if rs["mid"] is None:
                rs["btn"] = None
            rs["jtry"], rs["jwait"] = 0, False
        for kind, te in (() if rest else fstext.feed(frame, t)):
            q.put(("fstext", kind, te))
        if not gate:
            fstext.seek(frame, t)
        if fstext.found is not None:
            q.put(("fspos", fstext.found))
            fstext.found = None
        if dumper is not None:
            dumper.feed(frame, t)
            drain_cmds()
        elif gate:
            drain_cmds()             # '곡 끝' 상태에서는 되살림 명령을 바로 받는다
        n += 1
        now = time.perf_counter()
        proc.append((now - t0) * 1000.0)
        if now - t_rep >= 0.5:
            if dumper is None:
                drain_cmds()
            tr0 = trackers.get(cur_n[0]) or next(iter(trackers.values()))
            fps = (n + skipped) / (now - t_rep)         # 화면 프레임 수 (분석이 건너뛴 것 포함)
            p95 = sorted(proc)[int(len(proc) * 0.95)] if proc else 0.0
            lags, grabber.lags = sorted(grabber.lags), []
            lag = (round(lags[len(lags) // 2], 2), round(lags[int(len(lags) * 0.95)], 2)) if lags else (None, None)
            q.put(("cap", fps, tr0.speed or 0.0, tr0.head_h, p95, skipped) + lag)
            n, t_rep, proc, skipped = 0, now, [], 0
    use_mid(time.perf_counter() * 1000.0)        # 가운데 숫자는 읽어 두었는데 확정 전에 꺼짐
    q.put(("bye",))
    grabber.stop = True
    grabber.th.join(timeout=1)
    try:
        del cam
    except Exception:
        pass


def grab_fullscreen(monitor=0):
    """보정 도구용 전체 화면 1장."""
    fix_dxcam()
    cam = open_cam(monitor)
    img = None
    for _ in range(50):
        img = cam.grab()
        if img is not None:
            break
        time.sleep(0.02)
    del cam
    return img
