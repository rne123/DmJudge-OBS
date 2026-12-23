"""화면 캡처 + 노트 추적 (별도 프로세스에서 실행).

dxcam(Desktop Duplication)으로 플레이 영역만 캡처한다.
주사율은 따로 설정하지 않는다: 새 프레임이 나올 때마다 시각을 찍으므로 60/144/240Hz 모두 자동.
메시지: ("arr", lanes, ch, t_ms, conf, is_long), ("garr", ...) — '곡 끝' 상태라 버린 도달,
        ("cap", fps, speed, head_h, proc_ms_p95, 건너뛴 프레임 수), ("error", msg),
        ("result", [MAX 100%, 90%, ..., 1%, BREAK], t) — 곡이 끝나고 결과 화면 숫자를 읽었을 때,
        ("songend", t) / ("songstart", t, 근거) — 기어의 판정선이 사라짐 / 곡이 다시 시작됨
"""
from __future__ import annotations

import math
import time


def fix_dxcam():
    """dxcam의 메모리 이중 반납 고치기 (0.0.5 ~ 0.3.0 모두 있음).
    기어 영역 ↔ 전체 화면으로 크기를 바꿀 때마다 texture.Release()로 직접 반납한 뒤, 파이썬이 손잡이를 버리며 한 번 더 반납한다
    → 이미 없어진 메모리를 건드려 캡처 프로세스가 0xC0000005로 죽음 (결과 화면을 읽는 곡 끝에 몰림, 12/19~23 기록 82개에 11번).
    손잡이만 버리면 한 번씩만 반납된다. 반환: 고친 것 이름들"""
    done = []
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
                time.sleep(0.0002)
                continue
            # 프레임은 prev_empty ~ t0 사이 어딘가에 나왔다 → 가운데로 추정 (간격이 넓으면 t0)
            if prev_empty is not None and t0 - prev_empty < 0.003:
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
    c["ring_merge"] = bool(cfg.get("ring_notes", False))     # 동그란(고리) 노트 스킨: 위·아래 테두리 조각 합치기
    return c


BIG_EFFECT_FRAC = 0.30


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
        self.buf.append((t, frame[self.top:self.bot, ::3].copy()))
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
        import numpy as np
        os.makedirs(self.out_dir, exist_ok=True)
        path = os.path.join(self.out_dir, "dump_%d%s.npz" % (int(tr), ("_" + tag) if tag else ""))
        ts = np.array([x[0] for x in sel])
        fr = np.stack([x[1] for x in sel])
        g = self.geom

        def w():
            try:
                np.savez_compressed(path, t=ts, frames=fr, t_req=tr, step=3, top=self.top,
                                    geom=np.array([g["x0"], g["x1"], g["top"], g["occl_y"], g["judge_y"]]))
            except Exception:
                pass
        threading.Thread(target=w, daemon=True).start()


def _run(q, stop_evt, cfg, cmd_q=None):
    import dxcam
    fix_dxcam()
    from .tracker import NoteTracker, FastSlowText, JudgeLineWatch, LaneCounter

    region, geom = _region_and_geom(cfg)
    cam = dxcam.create(output_idx=int(cfg.get("monitor", 0)), output_color="BGR")
    if cam is None:
        q.put(("error", "화면 캡처 장치를 만들 수 없어요 (모니터 번호 확인)"))
        return
    mode = cfg.get("mode")
    nl = int(cfg["modes"][mode]["lanes"]) if mode in cfg.get("modes", {}) else 6
    # 자동 판별 (v0.6.2): 곡이 시작될 때만 4·5·6레인을 같이 분석하다가 노트 폭으로 레인 수가 정해지면 하나만 남김.
    # 부하는 곡 초반 몇 초 + 곡과 곡 사이뿐. 20초 안에 못 정하면 고른 모드로.
    auto = bool(cfg.get("auto_mode"))

    def make_all():
        return {n_: NoteTracker(geom, colors_of(cfg), lanes=n_) for n_ in (4, 5, 6)}
    trackers = make_all() if auto else {nl: NoteTracker(geom, colors_of(cfg), lanes=nl)}   # 고른 모드 하나만 분석
    counter = LaneCounter(geom, colors_of(cfg)) if auto else None
    det = {"on": auto, "t0": None, "k": 0}
    cur_n = [nl]
    bias = float(cfg.get("capture_bias_ms", 0.0))
    fstext = FastSlowText(geom, cfg.get("fs_text"))       # 게임 FAST/SLOW 글자 (보정 추천용)
    jwatch = JudgeLineWatch(geom)                          # 판정선이 사라지면 곡 끝
    # 진단용 화면 저장은 [설정]의 '진단용 화면 저장'을 켰을 때만 (v0.6.2: 기본 꺼짐).
    # 꺼져 있으면 화면을 모아 두지도 않음 → 프레임마다 복사·압축 저장 부담 없음
    def make_dumper(n_files=40):
        try:
            from .config import app_dir
            import os
            return FrameDump(geom, os.path.join(app_dir(), "dumps"), max_files=n_files)
        except Exception:
            return None
    dumper = make_dumper() if (cfg.get("diag_8b") and cmd_q is not None) else None
    q.put(("info", "캡처 시작: 영역 %s" % (region,)))

    n, t_rep = 0, time.perf_counter()
    proc = []
    import sys
    sys.setswitchinterval(0.0005)            # 분석 중에도 캡처 스레드가 바로 깨어나게
    grabber = Grabber(lambda: cam.grab(region=region))
    grabber.full_fn = lambda: cam.grab()
    dup_ = getattr(cam, "_duplicator", None)
    if getattr(dup_, "performance_frequency", 0) and hasattr(dup_, "latest_frame_ticks"):      # dxcam 0.3부터
        grabber.present_fn = lambda: cam._duplicator.latest_frame_ticks / cam._duplicator.performance_frequency
    if int(cfg.get("monitor", 0) or 0) == 0 and sys.platform == "win32":
        grabber.full_fb = gdi_grab_screen
    grabber.on_stage = lambda st: q.put(("cstage", st, time.perf_counter() * 1000.0))
    grabber.start()
    seq, skipped = 0, 0
    last_fs_t = -1e9
    # 곡 끝 → 결과 화면 숫자 읽기: 노트(확실한 도달)가 100개 넘게 나온 뒤 1.5초 넘게 끊기면 0.4초마다 전체 화면 확인
    from .result_ocr import read as read_result, read_mission, read_ladder, read_judge_badge
    rs = {"n": 0, "last": None, "next": 0.0, "prev": None, "jtry": 0, "jwait": False, "cover": None, "peek": None,
          "needpeek": False, "grab_peeked": False, "npeek": 0, "m100": None,
          "xsent": False, "xok": None, "xt": 0.0}

    # 분석기 창이 결과 화면 숫자 자리를 가리는지 (1080p 기준 칸): 일반 결과 = 왼쪽 JUDGEMENT DETAILS,
    # 미션 결과 = 오른쪽 원 둘레의 MAX 100% · MAX 1~90% · BREAK. 가리면 읽는 동안만 분석기 창을 화면 캡처에서 빼 달라고
    # 본체에 부탁 (rexcl, v0.6.2). 그게 안 되는 윈도우면 '창이 가려서 못 읽어요' 안내만 (rhid)
    PEEK_MAX = 0            # 창을 투명하게 했다 찍는 방식은 끔 (깜빡임이 거슬림)
    NUM_AREAS = ((60, 260, 450, 660), (1050, 290, 1830, 540))

    def cover_areas():
        """(일반 결과 숫자를 가림, 미션 결과 숫자를 가림)"""
        c = rs["cover"]
        if not c:
            return False, False
        x, y, w, h, sw, sh = c
        k = 1920.0 / max(1.0, float(sw))
        x0, y0, x1, y1 = x * k, y * k, (x + w) * k, (y + h) * k
        return tuple(bool(x0 < a1 and a0 < x1 and y0 < b1 and b0 < y1) for a0, b0, a1, b1 in NUM_AREAS)
    # 래더·버서스: 곡 첫 노트 때 전체 화면 한 장으로 'HARD JUDGEMENT' 띠 확인 (곡마다 최대 3번, 프레임 1장만 씀)
    J_AT = (1, 40, 120)

    def check_judge():
        if rs["jtry"] >= len(J_AT) or rs["n"] < J_AT[rs["jtry"]]:
            return
        if rs["jwait"]:
            if grabber.full is None:
                return
            full, grabber.full = grabber.full, None
            rs["jwait"] = False
            try:
                kind = read_judge_badge(full)
            except Exception:
                kind = None
            if kind is not None:
                q.put(("judge", kind, time.perf_counter() * 1000.0))
                rs["jtry"] = len(J_AT)
            else:
                rs["jtry"] += 1
        elif not grabber.full_req:
            grabber.full_req = True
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
                    elif dumper is not None:
                        dumper.left = max(dumper.left, int(cmd[1]))
                elif cmd[0] == "dumpoff":
                    dumper = None
                elif cmd[0] == "resultwatch":
                    # 캡처가 결과 화면을 읽다가 죽어서 다시 켜짐 → 새 캡처도 바로 결과 화면을 찾게 (곡 끝 상태를 이어받음)
                    rs["n"] = max(rs["n"], 100)
                    rs["last"] = time.perf_counter() * 1000.0 - 1500.0
                elif cmd[0] == "recsave":
                    rec["on"] = bool(cmd[1])
                elif cmd[0] == "rcover":
                    rs["cover"] = cmd[1]
                elif cmd[0] == "rexcl_ok":         # 본체: 분석기 창을 화면 캡처에서 뺐음(True) / 못 뺌(False, 옛 윈도우)
                    rs["xok"], rs["xt"] = bool(cmd[1]), time.perf_counter() * 1000.0
                elif cmd[0] == "reopen":
                    # 버려진 도달이 키 입력과 맞음(본체 판단) → 곡이 시작된 것: 다시 받는다
                    if jwatch.reopen():
                        q.put(("songstart", cmd[1] if len(cmd) > 1 else 0.0, "keys"))
                        rs["jtry"], rs["jwait"] = 0, False
        except Exception:
            pass

    def excl_off():
        if rs["xsent"]:
            q.put(("rexcl", False))
        rs["xsent"], rs["xok"] = False, None

    def check_result():
        now = time.perf_counter() * 1000.0
        if rs["n"] < 100 or rs["last"] is None or now - rs["last"] < 1500.0:
            if rs["xsent"]:
                excl_off()
            return
        if now - rs["last"] > 120000.0:          # 2분 넘게 결과 화면을 못 찾으면 포기
            q.put(("rfail", now, rs["n"]))      # 본체가 '결과 화면을 못 읽었어요' 안내 (v0.6.2)
            rs["n"], rs["jtry"] = 0, 0
            rs["needpeek"], rs["npeek"], rs["m100"] = False, 0, None
            excl_off()
            return
        full = None
        if grabber.full is not None:
            full, grabber.full = grabber.full, None
        cn, cm = cover_areas()
        if (cn or cm) and not rs["xsent"]:
            # 분석기 창이 결과 숫자 자리를 가림 → 결과 화면을 읽는 동안만 분석기 창을 화면 캡처에서 빼 달라고 함
            # (눈에 보이는 창은 그대로, 깜빡임 없음. 캡처에는 창 밑의 게임 화면이 찍힘)
            q.put(("rexcl", True))
            rs["xsent"], rs["xok"], rs["xt"] = True, None, now
        if rs["xok"] and now - rs["xt"] > 250.0:
            cn = cm = False                       # 창이 캡처에 안 찍힘 = 안 가림
        elif (cn or cm) and rs["xok"] is None and now - rs["xt"] < 3000.0:
            return                                # 본체 답을 기다리는 중 (가린 그림을 읽지 않게)
        if full is None and now >= rs["next"] and not grabber.full_req:
            if (cn or cm) and rs["needpeek"] and PEEK_MAX > 0:
                # 결과 화면인데 숫자가 가려짐 → 본체에 '창을 잠깐 투명하게' 부탁하고 0.3초 뒤에 찍는다.
                # 한 곡에 최대 PEEK_MAX번만 (못 읽어도 계속 깜빡이지 않게)
                if rs["peek"] is None:
                    if rs["npeek"] >= PEEK_MAX:
                        rs["needpeek"] = False
                        rs["next"] = now + 400.0
                        return
                    q.put(("rpeek", now))
                    rs["peek"] = now
                    rs["npeek"] += 1
                    return
                if now - rs["peek"] < 300.0:
                    return
                rs["peek"] = None
                grabber.full_req, rs["grab_peeked"] = True, True
                rs["next"] = now + 1500.0
            else:
                grabber.full_req, rs["grab_peeked"] = True, False
                rs["next"] = now + 400.0
        if full is None:
            return
        peeked = rs["grab_peeked"]
        kind = "result"
        vals = None
        try:
            # 분석기 창이 가린 칸은 창을 투명하게 하고 찍은 사진에서만 읽는다 (창 글자를 숫자로 잘못 읽지 않게)
            if peeked or not cn:
                vals = read_result(full)
            if vals is None and (peeked or not cm):
                vals = read_mission(full)          # 미션 모드 결과 화면 (MAX 100% / 1~90% / BREAK만)
            if vals is None:
                lv = read_ladder(full)             # 래더 대기 화면 (라운드 점수만)
                if lv is not None:
                    kind, vals = "lresult", lv
        except Exception:
            vals = None
        if vals is None:
            rs["prev"] = None
            if cm and not peeked and not rs["needpeek"] and rs["xok"] is not True:
                # 미션 결과 화면인지: 창에 안 가린 왼쪽 MAX 100% 숫자(노란 글자)가 두 번 연속 같은 값으로 읽히면
                # (숫자가 올라가는 애니메이션이 끝남) 그때 한 번만 창을 투명하게 해서 나머지 숫자를 읽는다
                try:
                    from .result_ocr import MISSION_BOX, _read_box, to_1080
                    m100 = _read_box(to_1080(full), MISSION_BOX[0])
                except Exception:
                    m100 = None
                if m100 and m100 == rs["m100"]:
                    rs["needpeek"] = True
                    if PEEK_MAX <= 0:
                        q.put(("rhid", now))           # 본체가 '분석기 창이 미션 결과 숫자를 가려요' 안내
                rs["m100"] = m100
            return
        if peeked and kind == "result" and len(vals) == 3 and rs["m100"] and vals[0] == rs["m100"]:
            rs["prev"] = vals                    # 미션: 안 가린 숫자가 이미 멈춰 있었으니 한 번 읽은 걸로 확정
        if vals == rs["prev"]:                  # 숫자가 올라가는 애니메이션이 끝나 두 번 연속 같을 때 확정
            q.put((kind, vals, now, full if rec["on"] else None))
            rs["n"], rs["prev"], rs["jtry"] = 0, None, 0
            rs["needpeek"], rs["npeek"], rs["m100"] = False, 0, None
            excl_off()
        else:
            rs["prev"] = vals

    hb_sent = [0.0]
    while not stop_evt.is_set():
        check_result()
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
            continue
        seq, frame, tf, sk = got_f
        skipped += sk
        t0 = time.perf_counter()
        t = tf * 1000.0 + bias
        got = False
        gate = jwatch.ended          # 곡이 끝나 판정선이 없는 동안: 화면에 잡히는 것은 노트로 치지 않음 (결과 화면 전환 그림 등)
        n_gated = 0                  # 그동안 버린 확실한 도달 수 (꾸준히 나오면 곡이 다시 시작된 것으로 봄)
        for lanes, tr in trackers.items():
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
                    got = True
                    rs["n"] += 1
                    rs["last"] = time.perf_counter() * 1000.0
                    rs["needpeek"], rs["npeek"], rs["m100"] = False, 0, None
            if tr.vchanges:
                for tv, v0, v1 in tr.vchanges:
                    q.put(("vchg", lanes, tv, v0, v1))
                tr.vchanges = []
            pr = tr.predictions(t)
            if (pr or evs) and not gate:
                # 게임의 FAST/SLOW 글자가 떠 있는 동안(약 0.8초)은 그 글자가 지나가는 노트와 붙어 보여
                # 위치가 몇 ms 틀어질 수 있으므로 '믿을 만한 예상'에서 뺀다
                txt_ok = t - last_fs_t > 800.0
                q.put(("pred", lanes, [(x[0], x[1], x[2], bool(x[3]),
                                        bool(x[4]) and txt_ok if len(x) > 4 else False) for x in pr]))
        if got:
            det["last"] = t
        if det["on"] and not gate and det.get("last") is not None and t - det["last"] < 1500.0:
            # 노트가 흐르는 동안만 (선곡·결과 화면 그림을 노트 폭으로 세지 않게). 매 프레임 넣고 10프레임마다 판단
            if det["t0"] is None or t - det.get("prev", t) > 3000.0:
                det["t0"] = t                                 # 노트가 3초 넘게 끊겼다 다시 나오면 시간 재기 새로
            det["prev"] = t
            det["k"] += 1
            counter.feed(frame)
            if det["k"] % 10 == 0:
                g_ = counter.guess(min_samples=300)
                if g_ is not None and g_ in trackers:
                    q.put(("lanes", g_, t))
                    cur_n[0] = g_
                    trackers = {g_: trackers[g_]}
                    det["on"] = False
            if det["on"] and t - det["t0"] > 20000.0:          # 못 정함: 고른(지난) 모드 하나로
                q.put(("lanes", None, t))
                trackers = {cur_n[0]: trackers.get(cur_n[0]) or NoteTracker(geom, colors_of(cfg), lanes=cur_n[0])}
                det["on"] = False
        try:
            tr0_ = trackers.get(cur_n[0]) or next(iter(trackers.values()))
            covered = jwatch.cover_from(getattr(tr0_, "last_blobs", ()), t)
            jev = jwatch.feed(frame, t, got, covered, n_gated)
        except Exception:
            jev = None
        if jev == "end":
            q.put(("songend", t))
            if auto:                         # 다음 곡을 위해 세 가지 레인 수로 다시 (곡 사이·초반에만)
                trackers = make_all()
                counter.reset()
                det.update(on=True, t0=None, k=0, last=None)
            if rs["n"] >= 100 and rs["last"] is not None:      # 결과 화면 확인을 바로 시작
                rs["last"] = min(rs["last"], time.perf_counter() * 1000.0 - 1500.0)
        elif jev == "start":
            q.put(("songstart", t, jwatch.start_kind))
            rs["jtry"], rs["jwait"] = 0, False
        for kind, te in fstext.feed(frame, t):
            q.put(("fstext", kind, te))
            last_fs_t = te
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
    grabber.stop = True
    grabber.th.join(timeout=1)
    try:
        del cam
    except Exception:
        pass


def grab_fullscreen(monitor=0):
    """보정 도구용 전체 화면 1장."""
    import dxcam
    fix_dxcam()
    cam = dxcam.create(output_idx=int(monitor), output_color="BGR")
    img = None
    for _ in range(50):
        img = cam.grab()
        if img is not None:
            break
        time.sleep(0.02)
    del cam
    return img
