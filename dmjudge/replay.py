"""리플레이: 화면에서 복원한 채보 위에 내가 실제로 누른 키를 겹쳐, 게임처럼 위에서 아래로 떨어뜨려 보여 주는 창.

- 노트와 짝은 오답노트(coach)가 곡 끝에 정리한 결과를 그대로 쓴다 → 두 화면의 숫자가 서로 맞는다.
- 창을 열어 재생할 때만 돈다. 곡을 치기 시작하면 스스로 멈춘다 (0순위 = 플레이 중 인디케이터).
- 채보 쪽 롱노트는 끝나는 시각이 기록에 없어 시작만 그린다. 길이는 내 입력(누른 시간)으로 본다.
"""
from __future__ import annotations

import bisect
import time
import tkinter as tk
from tkinter import messagebox, ttk

import numpy as np

from .analysis import signed
from .look import FONT, Btn, pal, toggle_kw, window

JUDGES = (("노멀", 125.0 / 3.0), ("하드", 125.0 / 6.0), ("맥스", 125.0 / 12.0))      # 게임이 정한 100% 범위
RESTART_GAP = 2500.0          # session._trim_song과 같은 값: 이보다 길게 끊긴 곳만 '다시 시작한 자리' 후보


# ---------------------------------------------------------------- 자료 만들기 (화면과 무관)
class Data:
    """리플레이 한 곡. 시각은 모두 초 (0 = 첫 노트 1초 전)
    lanes: 일반 레인 이름들, notes: [(시각, 채널, 롱?, 오차 ms 또는 None)] 판정 중심 기준,
    bars: [(누름, 뗌, 채널, 오차 또는 None)] 누른 순서"""


def _cut_restart(N, total):
    """재시작 앞부분이 한 곡으로 묶인 기록: 길게 끊긴 자리에서 잘라 게임 노트 수에 훨씬 가까워지면 거기부터"""
    n = len(N)
    if not total or n <= total:
        return 0
    cand = [i for i in range(1, n) if N[i]["t"] - N[i - 1]["t"] > RESTART_GAP]
    if not cand:
        return 0
    i = min(cand, key=lambda i: abs(n - i - total))
    return i if abs(n - i - total) < 0.25 * (n - total) else 0


def build(rep, keys, cfg, js_calib, name=""):
    """rep: coach 보고서, keys: [(ms, 키, 누름?)], js_calib: 판정 타이밍 + 영점 → Data"""
    mode = rep["mode"]
    km = ((cfg.get("modes") or {}).get(mode) or {}).get("keymap") or {}
    k2c = {str(k).upper(): ch for ch, ks in km.items() for k in ([ks] if isinstance(ks, str) else ks)}
    g = rep.get("game")
    g = [int(v) for v in g] if isinstance(g, (list, tuple)) and len(g) == 12 else None
    # 보고서의 노트: t = 첫 노트(rep["t0"]) 기준 ms, er = 판정 기준 오차 원래 값(짝 없으면 None)
    N = [{"t": rep["t0"] + x["t"], "ch": x["ch"], "long": "long" in x["tags"], "e": x.get("er", x["e"])}
         for x in rep["notes"]]
    N.sort(key=lambda x: x["t"])
    cut = _cut_restart(N, sum(g) if g else 0)
    N = N[cut:]
    t0 = N[0]["t"] - js_calib - 1000.0
    d = Data()
    d.name, d.mode, d.game, d.cut = name, mode, g, cut
    d.notes = [((x["t"] - js_calib - t0) / 1000.0, x["ch"], x["long"], x["e"]) for x in N]
    d.dur = max(x[0] for x in d.notes) + 1.0
    press = {}
    for x in N:
        if x["e"] is not None:                       # 누른 시각 = 도달 + 화면 기준 오차
            press.setdefault(x["ch"], []).append((x["t"] + x["e"] - js_calib, x["e"]))
    for v in press.values():
        v.sort()

    def err_of(ch, t):
        v = press.get(ch)
        if not v:
            return None
        i = bisect.bisect_left(v, (t - 0.5,))
        return v[i][1] if i < len(v) and v[i][0] <= t + 0.5 else None

    held, bars = {}, []
    for t, k, dn in sorted(keys, key=lambda r: r[0]):
        ch = k2c.get(str(k).upper())
        s = (t - t0) / 1000.0
        if ch is None or s > d.dur:
            continue
        if dn:
            held[k] = (s, ch, err_of(ch, t))
        elif k in held:
            a, c, e = held.pop(k)
            bars.append((a, s, c, e))
    bars += [(a, d.dur, c, e) for a, c, e in held.values()]
    d.bars = sorted((b for b in bars if b[1] >= 0.0), key=lambda b: b[0])
    d.lanes = ["L%d" % (i + 1) for i in range({"4B": 4, "5B": 5, "6B": 6, "8B": 6}.get(mode, 6))]
    seen = {x[1] for x in d.notes} | {b[2] for b in d.bars}
    d.wide = [c for c in ("SL", "SR", "TL", "TR") if c in seen or c in km]
    # 100% 범위: 게임 결과가 있으면 그 100% 개수와 가장 잘 맞는 판정, 없으면 기록에 적힌 설정
    w = float(cfg.get("window_ms") or JUDGES[0][1])
    if g:
        e = np.array([abs(x[3]) for x in d.notes if x[3] is not None])
        w = min((j[1] for j in JUDGES), key=lambda v: abs(int((e <= v).sum()) - g[0]))
    d.win = w
    return d


def from_song(sg, cfg, name="", report=None):
    """[기록 불러오기]의 곡 하나 → Data (못 만들면 None). report: 보고서를 주는 함수 (이미 만든 것이 있을 때)"""
    from . import coach
    rep = report() if report else coach.from_song(sg, cfg)
    if not rep:
        return None
    return build(rep, sg.get("keys") or [], cfg, float(sg.get("js", 0.0)) + float(sg.get("calib", 0.0)), name)


def from_session(ses):
    """방금 끝난 곡 → Data (못 만들면 None)"""
    from . import coach
    rep, start = ses.coach_ready() or coach.from_session(ses)      # 곡이 끝났을 때 만들어 둔 보고서가 있으면 그것으로
    return build(*session_src(ses, rep, start), "방금 친 곡") if rep else None


def session_src(ses, rep, start):
    """방금 끝난 곡의 보고서 + 그 곡에서 누른 키 → build에 넣을 것 (다음 곡을 쳐도 이 곡을 볼 수 있게 미리 잡아 둠)"""
    ts = [rep["t0"] + x["t"] for x in rep["notes"]]
    keys = [(float(r[4]), r[2], bool(int(r[3]))) for r in list(ses.raw[-150000:])
            if len(r) > 4 and r[1] == "key" and start - 2000.0 <= float(r[4]) <= max(ts) + 2000.0]
    js = float(ses.cfg.get("judge_setting_ms", 0)) + float(ses.cfg.get("calib_ms", 0.0))
    return rep, keys, ses.cfg, js


def _note_color(ch, n):
    """채널의 노트 색 (채보 노트와 긴 누름 속에 같이 씀). n: 일반 레인 수. 일반 레인은 게임처럼 흰색·파란색"""
    return {"S": pal.SIDE, "T": pal.TRIG}.get(ch[0]) or (pal.NOTE2 if ch in BLUE.get(n, ()) else pal.NOTE)


def _mmss(t):
    return "%d:%04.1f" % (t // 60, t % 60)


def _mix(c, bg, k):
    """색 c를 바탕색 bg 위에 k만큼 비치게 섞은 색"""
    return "#%02x%02x%02x" % tuple(round(int(c[i:i + 2], 16) * k + int(bg[i:i + 2], 16) * (1 - k)) for i in (1, 3, 5))


# ---------------------------------------------------------------- 클랩음
SR = 22050


def _clap(freq, seed):
    """박수 소리: 짧은 잡음 세 번 + 꼬리"""
    n = int(SR * 0.13)
    x = np.random.default_rng(seed).standard_normal(n)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    x = np.fft.irfft(np.fft.rfft(x) * np.exp(-0.5 * ((f - freq) / (freq * 0.35)) ** 2), n)
    t = np.arange(n) / SR
    env = np.zeros(n)
    for o in (0.0, 0.011, 0.022):
        env = np.maximum(env, np.where(t >= o, np.exp(-(t - o) / (0.007 if o < 0.02 else 0.028)), 0.0))
    x *= env
    return (x / np.abs(x).max() * 15000).astype(np.int32)


def _tone(kind, hz, seed=0):
    """소리 하나 (첫 소리가 바로 나게 앞은 1~2ms만 부드럽게). hz: 음높이 (드럼·틱은 종류마다 정해진 값을 줌)"""
    noise = np.random.default_rng(seed).standard_normal
    sec, amp = {"틱": (0.04, 13000), "우드블록": (0.12, 14000), "킥": (0.22, 17000), "스네어": (0.18, 13000), "하이햇": (0.07, 8000),
                "피아노": (0.9, 12000), "오르골": (0.9, 11000), "마림바": (0.45, 14000), "8비트": (0.16, 6500)}[kind]
    t = np.arange(int(SR * sec)) / SR
    sin = lambda f, ph=0.0: np.sin(2 * np.pi * f * t + ph)
    if kind == "피아노":                                      # 배음마다 조금씩 높고(현의 뻣뻣함) 높은 배음일수록 빨리 사라짐
        x = np.zeros(len(t))
        for k in range(1, 11):
            f = hz * k * (1 + 0.0004 * k * k) ** 0.5
            if f < SR * 0.45:
                a = k ** -1.25 * np.exp(-t * (2.6 + 1.5 * k) * (hz / 262.0) ** 0.5)
                x += a * (sin(f) + 0.6 * sin(f * 1.0008, 0.7))
        x += 0.25 * noise(len(t)) * np.exp(-t / 0.004)          # 해머가 때리는 소리
    elif kind == "오르골":
        x = sin(hz * 2) * np.exp(-t / 0.28) + 0.35 * sin(hz * 5.4) * np.exp(-t / 0.05) + 0.2 * sin(hz * 4) * np.exp(-t / 0.15)
    elif kind == "마림바":
        x = sin(hz) * np.exp(-t / 0.13) + 0.35 * sin(hz * 3.93) * np.exp(-t / 0.03) + 0.1 * sin(hz * 9.2) * np.exp(-t / 0.01)
    elif kind == "8비트":
        x = np.where((t * hz) % 1.0 < 0.25, 1.0, -0.33) * np.exp(-t / 0.07)
    elif kind == "우드블록":
        x = sin(hz) * np.exp(-t / 0.016) + 0.5 * sin(hz * 1.52) * np.exp(-t / 0.01)
    elif kind == "킥":
        x = np.sin(2 * np.pi * (hz * t + 5.0 * (1 - np.exp(-t / 0.03)))) * np.exp(-t / 0.07) + 0.15 * noise(len(t)) * np.exp(-t / 0.003)
    elif kind == "스네어":
        x = 0.6 * noise(len(t)) * np.exp(-t / 0.045) + sin(hz) * np.exp(-t / 0.03)
    else:                                                       # 틱·하이햇: 높은 잡음만
        x = np.diff(noise(len(t) + 2), 2) * np.exp(-t / (0.004 if kind == "틱" else 0.018))
    x *= np.minimum(1.0, t / 0.0015) * np.minimum(1.0, (t[-1] - t) / 0.01)
    return (x / np.abs(x).max() * amp).astype(np.int32)


KINDS = ("박수", "틱", "우드블록", "드럼 비트", "피아노", "오르골", "마림바", "8비트")
PITCHED = KINDS[4:]                                             # 음계를 고를 수 있는 것
SCALES = {"도레미": (0, 2, 4, 5, 7, 9, 11), "단음계": (0, 2, 3, 5, 7, 8, 10), "펜타토닉": (0, 2, 4, 7, 9), "블루스": (0, 3, 5, 6, 7, 10),
          "도미솔도": (0, 4, 7), "반음씩": tuple(range(12))}
SHAPES = ("올라가기", "내려가기", "왕복")


def loop_steps(scale, shape, n):
    """n개마다 되풀이되는 음들 (도 = 0, 반음 단위). 음계를 다 쓰면 한 옥타브 위로 이어짐"""
    sc = SCALES[scale]
    f = lambda i: sc[i % len(sc)] + 12 * (i // len(sc))
    if shape == "왕복":                                         # 올라갔다가 내려와 처음 음으로 이어짐
        return [f(min(i, n - i)) for i in range(n)]
    return [f(n - 1 - i if shape == "내려가기" else i) for i in range(n)]


def make_sounds(kind, scale, shape, n):
    """→ (채보 소리들, 내 입력 소리들). 노트 순서대로 돌려 가며 냄. 내 입력은 같은 음의 한 옥타브 아래"""
    if kind == "박수":
        return [_clap(2200.0, 1)], [_clap(1100.0, 2)]
    if kind == "틱":
        return [_tone("틱", 0, 1)], [_tone("우드블록", 700.0)]
    if kind == "우드블록":
        return [_tone(kind, 1150.0)], [_tone(kind, 760.0)]
    if kind == "드럼 비트":
        k, h, s = _tone("킥", 52.0, 1), _tone("하이햇", 0, 2), _tone("스네어", 190.0, 3)
        return [k, h, s, h], [_tone("우드블록", 760.0)]
    return tuple([_tone(kind, b * 2 ** (x / 12.0)) for x in loop_steps(scale, shape, n)] for b in (261.63, 130.81))


def beat_index(ts):
    """노트마다 몇 번째 소리인지 (8ms 안에 같이 나오는 노트는 한 번으로 셈)"""
    ts = np.asarray(ts, float)
    out, k, last = np.zeros(len(ts), int), -1, -1.0
    for i, t in enumerate(ts):
        if t - last >= 0.008:
            k, last = k + 1, t
        out[i] = k
    return out


def mix(tracks, start, dur, speed, vol):
    """tracks: [(시각 배열(초), 몇 번째 소리인지, 소리들)] → start부터 끝까지의 16비트 소리. 8ms 안에 겹친 노트는 소리 하나로"""
    out = np.zeros(int((dur - start) / speed * SR) + SR // 4, np.int16)
    for ts, idx, snds in tracks:
        snds, last = [(x * vol).astype(np.int32) for x in snds], -1.0
        for j in range(bisect.bisect_left(ts, start), len(ts)):
            t = ts[j]
            if t - last < 0.008:
                continue
            last, s = t, snds[idx[j] % len(snds)]
            i = int((t - start) / speed * SR)
            seg = out[i:i + len(s)]
            if len(seg):
                seg[:] = np.clip(seg.astype(np.int32) + s[:len(seg)], -32768, 32767)
    return out


class Player:
    """윈도우 기본 소리 출력(winmm)으로 한 덩어리를 재생하고 지금 몇 초째인지 알려 준다. 안 되면 조용히 넘어감"""

    def __init__(self):
        self.h = self.hdr = self.buf = None
        try:
            import ctypes
            from ctypes import wintypes as wt

            class FMT(ctypes.Structure):
                _pack_ = 1
                _fields_ = [("tag", wt.WORD), ("ch", wt.WORD), ("sr", wt.DWORD), ("bps", wt.DWORD),
                            ("align", wt.WORD), ("bits", wt.WORD), ("cb", wt.WORD)]

            class HDR(ctypes.Structure):
                _fields_ = [("data", ctypes.c_void_p), ("len", wt.DWORD), ("rec", wt.DWORD), ("user", ctypes.c_size_t),
                            ("flags", wt.DWORD), ("loops", wt.DWORD), ("next", ctypes.c_void_p), ("res", ctypes.c_size_t)]

            class MMT(ctypes.Structure):
                _fields_ = [("type", wt.UINT), ("v", wt.DWORD), ("pad", wt.DWORD)]
            self.ct, self.FMT, self.HDR, self.MMT = ctypes, FMT, HDR, MMT
            w = self.w = ctypes.WinDLL("winmm")
            P = ctypes.c_void_p
            w.waveOutOpen.argtypes = [ctypes.POINTER(P), wt.UINT, ctypes.POINTER(FMT), P, P, wt.DWORD]
            for f in (w.waveOutPrepareHeader, w.waveOutWrite, w.waveOutUnprepareHeader):
                f.argtypes = [P, ctypes.POINTER(HDR), wt.UINT]
            w.waveOutGetPosition.argtypes = [P, ctypes.POINTER(MMT), wt.UINT]
            w.waveOutReset.argtypes = w.waveOutClose.argtypes = [P]
        except Exception:
            self.w = None

    def play(self, pcm):
        self.stop()
        if self.w is None:
            return False
        ct = self.ct
        h, fmt = ct.c_void_p(), self.FMT(1, 1, SR, SR * 2, 2, 16, 0)
        if self.w.waveOutOpen(ct.byref(h), 0xFFFFFFFF, ct.byref(fmt), None, None, 0):
            return False                                   # 소리 장치 없음
        self.h, self.buf = h, pcm                          # 재생이 끝날 때까지 메모리를 붙잡아 둔다
        self.hdr = self.HDR(data=pcm.ctypes.data, len=pcm.nbytes)
        n = ct.sizeof(self.HDR)
        if self.w.waveOutPrepareHeader(h, ct.byref(self.hdr), n) or self.w.waveOutWrite(h, ct.byref(self.hdr), n):
            self.stop()
            return False
        return True

    def pos(self):
        """재생 시작 뒤 실제로 나간 소리 길이(초). 모르면 None"""
        if self.h is None:
            return None
        m = self.MMT(type=2)                               # TIME_SAMPLES
        if self.w.waveOutGetPosition(self.h, self.ct.byref(m), self.ct.sizeof(m)) or m.type != 2:
            return None
        return m.v / SR

    def stop(self):
        if self.h is not None:
            self.w.waveOutReset(self.h)
            self.w.waveOutUnprepareHeader(self.h, self.ct.byref(self.hdr), self.ct.sizeof(self.HDR))
            self.w.waveOutClose(self.h)
            self.h = self.hdr = self.buf = None


# ---------------------------------------------------------------- 창
CBG = "#05080b"            # 노트 색은 [설정]의 '노트 색' (look.NOTES)
BLUE = {4: ("L2", "L3"), 5: ("L2", "L4"), 6: ("L2", "L5")}      # 파란 노트가 내려오는 레인
WHITE, BAD = "#ffffff", "#b57bff"      # FAST/SLOW 색은 인디케이터 설정을 따름. BAD(보라) = 놓친 노트
MISS = {"n": "#3f2b5c", "w": "#31214a"}
SOUNDS = ("채보", "내 입력", "둘 다", "끔")
SPD = 25, 200, 5, 1            # 속도 %: 범위, 화살표 한 번에 바뀌는 양, 직접 적을 때의 단위
FALL = 1.0, 9.9, 0.1, 0.1      # 노트 배속 (게임의 SPEED와 같은 숫자)
# 게임 노트는 1080p에서 SPEED × 0.28 px/ms로 내려오고 화면 위에서 판정선까지 753.5px (12-23~24 영상 16개에서 SPEED 글자와 같이 잼:
# 6.0 → 1.680, 6.1 → 1.708, 6.2 → 1.736, 6.3 → 1.764. 곡·버튼과 상관없음) → 떨어지는 시간(초) = 2.691 / SPEED
FALL_SEC = 753.5 / 0.28 / 1000.0


class NumBox:
    """화살표·휠·직접 적기로 바꾸는 숫자 칸. val = 지금 값"""

    def __init__(self, parent, rng, val, width, cb, after, FONT):
        self.lo, self.hi, self.inc, self.unit = rng
        self.cb = cb
        self.fmt = "%.1f" if self.unit < 1 else "%d"
        self.val = self._fit(val)
        self.var = tk.StringVar(value=self.fmt % self.val)
        b = self.box = tk.Spinbox(parent, from_=self.lo, to=self.hi, increment=self.inc, textvariable=self.var, width=width,
                                  justify="center", command=(parent.register(self.step), "%d"), bg=pal.FIELD, fg=pal.FG,
                                  buttonbackground=pal.BTN, insertbackground=pal.FG, relief="flat", font=(FONT, 9), takefocus=0,
                                  disabledbackground=pal.BG, disabledforeground=pal.OFF)
        b.bind("<Up>", lambda e: (self.step("up"), "break")[1])
        b.bind("<Down>", lambda e: (self.step("down"), "break")[1])
        b.bind("<MouseWheel>", lambda e: (self.step("up" if e.delta > 0 else "down"), "break")[1])
        b.bind("<Return>", lambda e: (self.commit(), after(), "break")[2])
        b.bind("<FocusOut>", lambda e: self.commit())

    def _fit(self, v):
        v = round(max(self.lo, min(self.hi, float(v))) / self.unit) * self.unit
        return round(v, 1) if self.unit < 1 else int(v)

    def commit(self):
        """적은 숫자를 값으로 (범위 밖은 가까운 끝으로, 숫자가 아니면 되돌림)"""
        try:
            v = self._fit(self.var.get().strip().rstrip("%"))
        except (ValueError, OverflowError):
            v = self.val
        self.var.set(self.fmt % v)
        if v != self.val:
            self.val = v
            self.cb()

    def step(self, d):
        """화살표·휠: 다음 자리로 (속도 83에서 올리면 85, 내리면 80)"""
        if str(self.box["state"]) == "disabled":
            return
        k = round(self.val / self.inc, 6)
        self.var.set(self.fmt % (((k // 1 + 1) if d == "up" else (-(-k // 1) - 1)) * self.inc))
        self.commit()


class ReplayWindow:
    WHEEL_PX = 50.0           # 휠 한 칸 = 화면에서 늘 같은 거리
    FRAME_MS = 8

    def __init__(self, app, data):
        self.app, self.d, self.FONT = app, data, FONT
        from .ind_render import fs_color
        io = app.cfg.get("indicator") or {}
        self.fast, self.slow = ("#%02x%02x%02x" % tuple(fs_color(k, io)) for k in ("fast", "slow"))
        o = dict((app.cfg.get("ui") or {}).get("replay") or {})
        self.t = self.tgt = 0.0
        self.playing = self.gliding = False
        self.job = self.sjob = None
        self.player, self.sounds = Player(), None
        self._excl, self._excl_chk = False, -1e9
        self._txt_png = self._txt_img = None
        d = data
        self.nt = [x[0] for x in d.notes]
        self.bt = [b[0] for b in d.bars]
        # 몇 번째 소리인지: 곡 처음부터 센 값이라 어디서 재생해도 같은 노트는 같은 음. 내 입력은 짝지은 노트와 같은 음
        self.ni = beat_index(self.nt)
        at = np.array([b[0] - (b[3] or 0.0) / 1000.0 for b in d.bars])
        k = np.clip(np.searchsorted(self.nt, at), 1, max(1, len(self.nt) - 1))
        nt = np.array(self.nt + self.nt[-1:])
        self.bi = self.ni[np.minimum(np.where(at - nt[k - 1] <= nt[k] - at, k - 1, k), len(self.nt) - 1)]
        self.sec = None                       # 고른 구간 (시작, 끝) 초
        self.maxbar = max([b[1] - b[0] for b in d.bars] + [0.0])      # 화면 밖에서 시작한 긴 누름까지 찾으려고

        top = self.top = tk.Toplevel(app.root)
        top.title("리플레이 - %s" % (d.name or d.mode))
        top.configure(bg=pal.BG)
        window(top)
        sh = top.winfo_screenheight()
        top.geometry("600x%d" % min(900, sh - 120))
        top.minsize(460, 520)
        top.protocol("WM_DELETE_WINDOW", self.close)
        st = dict(bg=pal.BG, fg=pal.DIM, font=(FONT, 9))
        bt = dict(bg=pal.BTN, fg=pal.FG, activebackground=pal.BTN_ON, activeforeground=pal.FG, relief="flat",
                  font=(FONT, 9), padx=8, takefocus=0)
        # 아래쪽 조작 줄들부터 자리를 잡아 창이 짧아도 늘 보이게
        low = self.low = tk.Frame(top, bg=pal.BG)
        low.pack(side="bottom", fill="x", padx=8, pady=(4, 8))
        r1 = tk.Frame(low, bg=pal.BG)
        r1.pack(fill="x")
        self.btn = Btn(r1, text="재생", width=6, command=self.toggle, **bt)
        self.btn.pack(side="left")
        self.lbl_t = tk.Label(r1, text="", width=13, anchor="e", bg=pal.BG, fg=pal.FG, font=(FONT, 9))
        self.lbl_t.pack(side="right")
        sc = dict(orient="horizontal", showvalue=0, bg=pal.KNOB, troughcolor=pal.TRACK, highlightthickness=0, bd=0,
                  activebackground=pal.OKC, sliderrelief="flat", takefocus=0)
        self.v_pos = tk.DoubleVar(value=0.0)
        self.pos = tk.Scale(r1, from_=0.0, to=d.dur, resolution=0.01, variable=self.v_pos,
                            command=self._on_seek, **sc)
        self.pos.pack(side="left", fill="x", expand=True, padx=8)
        self.strip = tk.Canvas(low, height=16, bg="#0c0f14", highlightthickness=0, takefocus=0, cursor="hand2")
        self.strip.pack(fill="x", pady=(4, 0))
        self.strip.bind("<Configure>", lambda e: self._draw_strip())
        self.strip.bind("<Button-1>", lambda e: self._on_strip(e, 0))
        self.strip.bind("<B1-Motion>", lambda e: self._on_strip(e, 1))
        self.strip.bind("<ButtonRelease-1>", lambda e: self._on_strip(e, 2))
        rs = self.rs = tk.Frame(low, bg=pal.BG)
        rs.pack(fill="x", pady=(4, 0))
        for txt, cb in (("여기부터", lambda: self.mark(0)), ("여기까지", lambda: self.mark(1)),
                        ("구간 지우기", lambda: self.set_section(None))):
            Btn(rs, text=txt, command=cb, **bt).pack(side="left", padx=(0, 4))
        self.v_loop = tk.IntVar(value=0)
        tk.Checkbutton(rs, text="반복", variable=self.v_loop, command=self._resound, **toggle_kw(rs)).pack(side="left", padx=4)
        self.lbl_sec = tk.Label(rs, text="", **st)
        self.lbl_sec.pack(side="left")
        r2 = self.r2 = tk.Frame(low, bg=pal.BG)
        r2.pack(fill="x", pady=(6, 0))

        def combo(parent, text, vals, val, w, cb):
            tk.Label(parent, text=text, **st).pack(side="left")
            v = tk.StringVar(value=val if val in vals else vals[0])
            c = ttk.Combobox(parent, textvariable=v, values=list(vals), state="readonly", width=w, font=(FONT, 9),
                             takefocus=0)
            c.pack(side="left", padx=(3, 10))
            c.bind("<<ComboboxSelected>>", lambda e: (self.cv.focus_set(), cb()))
            return v

        def slider(parent, text, lo, hi, res, val, fmt, cb, length=90):
            tk.Label(parent, text=text, **st).pack(side="left")
            v = tk.DoubleVar(value=max(lo, min(hi, val)))
            lb = tk.Label(parent, text=fmt % v.get(), width=6, anchor="w", bg=pal.BG, fg=pal.FG, font=(FONT, 9))
            tk.Scale(parent, from_=lo, to=hi, resolution=res, variable=v, length=length,
                     command=lambda _: (lb.configure(text=fmt % v.get()), cb()), **sc).pack(side="left", padx=3)
            lb.pack(side="left", padx=(0, 8))
            return v

        def num(parent, text, unit, rng, val, w, cb):
            if text:
                tk.Label(parent, text=text, **st).pack(side="left")
            x = NumBox(parent, rng, val, w, cb, self.cv_focus, FONT)
            x.box.pack(side="left", padx=(3, 1))
            lb = tk.Label(parent, text=unit, **st)
            lb.pack(side="left", padx=(0, 10))
            return x, lb

        v = str(o.get("speed", 100))                         # 예전 설정은 "0.5배"처럼 저장돼 있음
        try:
            v = float(v[:-1]) * 100.0 if v.endswith("배") else float(v)
        except ValueError:
            v = 100.0
        self.n_spd, _ = num(r2, "속도", "%", SPD, v, 5, lambda: (self._resound(), self.draw()))
        # 예전 설정은 떨어지는 시간(초)으로 저장돼 있음 → 같은 빠르기의 배속으로
        v = o.get("fall") or (FALL_SEC / float(o["span"]) if o.get("span") else 5.0)
        self.n_fall, self.lb_fall = num(r2, "노트 배속", "", FALL, v, 5, self._on_fall)
        self.v_th = slider(r2, "단노트 기준", 60, 400, 10, float(o.get("tap_ms", 150)), "%.0fms", self.draw, 56)
        self._on_fall()
        r3 = tk.Frame(low, bg=pal.BG)
        r3.pack(fill="x", pady=(4, 0))
        self.v_snd = combo(r3, "클랩음", SOUNDS, o.get("sound", "채보"), 7, self._resound)
        self.v_kind = combo(r3, "소리", KINDS, o.get("kind", KINDS[0]), 9, self._on_kind)
        self.v_vol = slider(r3, "크기", 0, 100, 5, float(o.get("vol", 50)), "%.0f%%", self._resound, 70)
        r3 = tk.Frame(low, bg=pal.BG)
        r3.pack(fill="x", pady=(4, 0))
        self.v_scale = combo(r3, "음계", tuple(SCALES), o.get("scale", "도레미"), 9, self._on_kind)
        self.cb_scale = r3.winfo_children()[-1]
        self.v_shape = combo(r3, "", SHAPES, o.get("shape", SHAPES[0]), 9, self._on_kind)
        self.cb_shape = r3.winfo_children()[-1]
        self.n_loop, _ = num(r3, "", "개마다 반복", (1, 16, 1, 1), o.get("loop", 8), 4, self._on_kind)
        self._pitch_state()
        r4 = tk.Frame(low, bg=pal.BG)
        r4.pack(fill="x", pady=(4, 0))
        js = list(JUDGES)
        if all(abs(j[1] - d.win) > 0.5 for j in js):
            js.append(("기록 설정", d.win))
        self.wins = {"%s ±%.2f" % j: j[1] for j in js}
        cur = min(self.wins, key=lambda k: abs(self.wins[k] - d.win))
        self.v_win = combo(r4, "100% 범위", list(self.wins), cur, 15, self._on_win)
        self.v_txt = combo(r4, "FAST/SLOW·ms", ("켬", "끔"), o.get("text", "켬"), 4, self.draw)
        r5 = tk.Frame(low, bg=pal.BG)
        r5.pack(fill="x", pady=(4, 0))
        info = "%s · 복원한 노트 %d" % (d.mode, len(d.notes))
        if d.game:
            info += " / 게임 %d" % sum(d.game)
        if d.cut:
            info += " · 다시 시작하기 전 %d개는 뺐어요" % d.cut
        tk.Label(r5, text=info, **st).pack(side="left")
        lg = self.lg = tk.Frame(low, bg=pal.BG)
        lg.pack(fill="x", pady=(6, 0))
        for col, txt in ((pal.FG if pal.light else WHITE, "100% 안·맞는 노트 없음"), (self.fast, "빨리(FAST)"), (self.slow, "늦게(SLOW)"), (BAD, "놓친 노트")):
            tk.Label(lg, text="□", bg=pal.BG, fg=col, font=(FONT, 11, "bold")).pack(side="left")
            tk.Label(lg, text=txt, **st).pack(side="left", padx=(1, 8))
        tk.Label(lg, text="채워진 노트 = 채보", **st).pack(side="left")
        self.live = tk.Label(top, text="", bg=pal.BG, fg=pal.FG, font=(FONT, 9), anchor="w", justify="left", padx=8, pady=4)
        self.live.pack(side="bottom", fill="x", padx=8)
        self.cv = tk.Canvas(top, bg=CBG, highlightthickness=0, takefocus=1)
        self.cv.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Button-1>", lambda e: self.cv.focus_set())
        top.bind("<MouseWheel>", self._on_wheel)
        # 숫자 칸에 적는 중이면 그 칸이 쓰게 둠 (Backspace로 지우다가 처음으로 돌아가지 않게)
        hot = lambda ids, f: lambda e: None if isinstance(e.widget, tk.Spinbox) else (
            None if self._own_key(ids) else f(), "break")[1]
        top.bind("<space>", hot(("39",), self.toggle))
        top.bind("<Return>", hot(("1C", "1CE"), self.toggle))
        top.bind("<BackSpace>", hot(("0E",), self.restart))
        top.bind("<Right>", hot(("4D", "4DE"), lambda: self.nudge(240.0)))
        top.bind("<Left>", hot(("4B", "4BE"), lambda: self.nudge(-240.0)))
        # 분석기를 통째로 닫아도 소리가 쓰던 메모리보다 먼저 멈추게
        self.cv.bind("<Destroy>", lambda e: self.player.stop())
        self.cv.focus_set()
        self._on_win()

    # ------------------------------------------------------------ 조작
    def speed(self):
        return self.n_spd.val / 100.0

    def cv_focus(self):
        self.cv.focus_set()

    def _on_fall(self):
        """노트 배속이 바뀜: 화면 위에서 판정선까지 걸리는 시간도 옆에 보여 줌"""
        self.lb_fall.configure(text="%.2f초" % (FALL_SEC / self.n_fall.val))
        if hasattr(self, "cum"):                             # 창을 만드는 중이 아니면
            self.draw()

    def _pitch_state(self):
        on = self.v_kind.get() in PITCHED
        for c in (self.cb_scale, self.cb_shape):
            c.configure(state="readonly" if on else "disabled")
        self.n_loop.box.configure(state="normal" if on else "disabled")

    def _on_kind(self):
        """소리 종류·음계가 바뀜. 재생 중이 아니면 한 바퀴 들려줌"""
        self._pitch_state()
        self.sounds = None
        if self.playing:
            self._resound()
        elif self.v_vol.get() > 0 and not self.app.ses.in_song():
            self._make_sounds()
            n = max(4, len(self.sounds[0]))
            ts = [i * 0.14 for i in range(n)]
            self.player.play(mix([(ts, range(n), self.sounds[0])], 0.0, n * 0.14 + 0.6, 1.0, self.v_vol.get() / 100.0))

    def _make_sounds(self):
        if self.sounds is None:
            self.sounds = make_sounds(self.v_kind.get(), self.v_scale.get(), self.v_shape.get(), self.n_loop.val)

    def _on_win(self):
        """100% 범위가 바뀌면 노트마다 누적 개수를 다시 셈 (그릴 때는 자리만 찾으면 되게)"""
        self.win = self.wins[self.v_win.get()]
        e = np.array([np.nan if x[3] is None else x[3] for x in self.d.notes], float)
        ok = ~np.isnan(e)
        z = np.where(ok, e, 0.0)
        self.cum = [np.concatenate(([0], np.cumsum(a))) for a in
                    (ok & (np.abs(z) <= self.win), ok & (z < -self.win), ok & (z > self.win), ~ok, z)]
        self.cum_x = np.concatenate(([0], np.cumsum([b[3] is None for b in self.d.bars])))
        self._draw_strip()
        self.draw()

    # ------------------------------------------------------------ 구간
    def span_ab(self):
        return self.sec or (0.0, self.d.dur)

    def set_section(self, sec):
        """구간을 정하면 반복도 켠다. None = 곡 전체"""
        self.sec = sec
        self.v_loop.set(1 if sec else 0)
        self.lbl_sec.configure(text="%s ~ %s" % (_mmss(sec[0]), _mmss(sec[1])) if sec else "")
        self._draw_strip()
        self._sec_changed()

    def _sec_changed(self):
        self._resound()
        self.draw()

    def mark(self, k):
        """지금 자리를 구간의 시작(0) 또는 끝(1)으로"""
        t = max(self._left(), min(self.d.dur, self.t))
        a, b = self.span_ab()
        a, b = (t, b if b > t + 0.3 else self.d.dur) if k == 0 else (a if a < t - 0.3 else 0.0, t)
        if b - a > 0.3:
            self.set_section((a, b))

    def _on_strip(self, e, k):
        """띠를 끌면 그만큼이 구간, 그냥 누르면 그 자리로 이동"""
        W = max(1, self.strip.winfo_width())
        at = lambda x: max(0.0, min(1.0, x / W)) * self.d.dur
        if k == 0:
            self._drag = e.x
            return
        a, b = sorted((self._drag, e.x))
        if k == 1:
            self.strip.coords(self.s_sec, a, 0, b, 16)
        elif b - a >= 5 and at(b) - at(a) > 0.3:
            self.set_section((at(a), at(b)))
        else:
            self._draw_strip()
            self._go(at(e.x))

    def _draw_strip(self):
        """곡 전체 띠: 고른 구간과, 기록에서 범위를 벗어났거나 놓친 노트 자리"""
        cv, W = self.strip, self.strip.winfo_width()
        if W < 20 or not hasattr(self, "win"):
            return
        cv.delete("all")
        x = lambda t: t / self.d.dur * W
        a, b = self.sec or (0.0, 0.0)
        self.s_sec = cv.create_rectangle(x(a), 0, x(b), 16, fill="#3b4a2c", width=0)
        for s, ch, lg, e in self.d.notes:
            if e is None or abs(e) > self.win:
                cv.create_line(x(s), 3, x(s), 13, fill=BAD if e is None else self.fast if e < 0 else self.slow)
        self.s_cur = cv.create_line(x(self.t), 0, x(self.t), 16, fill="#ffffff", width=2)

    # ------------------------------------------------------------ 재생
    def _own_key(self, ids):
        """이 키를 조작 키로 쓰면 안 되는지"""
        return False

    def _left(self):
        """갈 수 있는 가장 앞 자리(초)"""
        return 0.0

    def _jump(self, t):
        self.t = self.tgt = t

    def restart(self):
        """구간(없으면 곡)의 처음으로"""
        self._go(self.span_ab()[0])

    def _go(self, t):
        self.gliding = False
        self._jump(t)
        self._resound()
        self._show_pos()
        self.draw()

    def _show_pos(self):
        self.v_pos.set(max(0.0, self.t))
        if hasattr(self, "s_cur"):
            x = max(0.0, self.t) / self.d.dur * self.strip.winfo_width()
            self.strip.coords(self.s_cur, x, 0, x, 16)

    def _finish(self):
        """구간 끝: 반복이면 다시"""
        if self.v_loop.get():
            self._jump(self.span_ab()[0])
            self._start_sound()
        else:
            self.pause()

    def toggle(self):
        if self.playing:
            self.pause()
            return
        for x in (self.n_spd, self.n_fall, self.n_loop):       # 적어만 두고 단추를 눌러도 되게
            x.commit()
        if self.app.ses.in_song():
            messagebox.showinfo("리플레이", "곡을 치는 중에는 재생하지 않아요. 곡이 끝난 뒤에 눌러 주세요.", parent=self.top)
            return
        self._ready(*self.span_ab())
        self.playing, self.gliding = True, False
        self.btn.configure(text="멈춤")
        self._start_sound()
        self._schedule()

    def _ready(self, a, b):
        """재생을 시작할 자리"""
        if self.v_loop.get() and self.sec and not a <= self.t < b:
            self.t = a
        elif self.t >= self.d.dur - 0.01:
            self.t = 0.0

    def pause(self):
        self.playing = False
        self.player.stop()
        if self.sjob is not None:
            self.top.after_cancel(self.sjob)
            self.sjob = None
        self.tgt = self.t
        self.btn.configure(text="재생")
        self._exclude(False)

    def _start_sound(self):
        """지금 자리부터 소리를 새로 만들어 재생하고 시계를 맞춘다"""
        self.sjob = None
        self.player.stop()
        if not self.playing:
            return
        m, vol = self.v_snd.get(), self.v_vol.get() / 100.0
        self.audio = False
        if m != "끔" and vol > 0:
            self._make_sounds()
            end, tr = self._tracks(m)
            if self.t < end:
                self.audio = self.player.play(mix(tr, self.t, end + 0.5 * self.speed(), self.speed(), vol))
        self.a_t, self.a_spd = self.t, self.speed()
        self.last = time.perf_counter()

    def _tracks(self, m):
        """(소리를 낼 끝 시각, [(시각들, 몇 번째 소리, 소리)])"""
        end = self.span_ab()[1] if self.v_loop.get() else self.d.dur
        cut = lambda v: v[:bisect.bisect_right(v, end)]
        return end, ([(cut(self.nt), self.ni, self.sounds[0])] if m != "내 입력" else []) + (
            [(cut(self.bt), self.bi, self.sounds[1])] if m != "채보" else [])

    def _resound(self):
        """속도·소리·자리가 바뀜: 잠깐 모았다가 한 번만 다시 (끄는 동안 계속 만들지 않게)"""
        if not self.playing:
            return
        self.player.stop()
        self.audio = False
        if self.sjob is not None:
            self.top.after_cancel(self.sjob)
        self.sjob = self.top.after(120, self._start_sound)

    def _on_seek(self, v):
        v = float(v)
        if abs(v - max(0.0, self.t)) < 0.006:   # 재생이 막대를 움직인 것
            return
        self._go(v)

    def _on_wheel(self, e):
        self.nudge(max(-3.0, min(3.0, -e.delta / 120.0)) * -self.WHEEL_PX)

    def nudge(self, px):
        """화면 거리 px만큼 이동 (노트 배속을 바꿔도 화면에서는 늘 같은 거리)"""
        cl = lambda x: max(0.0, min(self.d.dur, x))
        s = px / self.pps
        if self.playing:
            self.t = cl(self.t + s)
            self._resound()
        else:
            self.tgt = cl(self.tgt + s)
            self.gliding = True
            self._schedule()

    def _schedule(self):
        if self.job is None:
            self.job = self.top.after(self.FRAME_MS, self._tick)

    def _tick(self):
        self.job = None
        if self.playing:
            now = time.perf_counter()
            self.t += (now - self.last) * self.speed()
            self.last = now
            if self.audio and self.sjob is None:            # 소리가 실제로 나간 만큼에 화면을 맞춤
                p = self.player.pos()
                if p:
                    a = self.a_t + p * self.a_spd
                    self.t += (a - self.t) * (1.0 if abs(a - self.t) > 0.1 else 0.05)
            if now - self._excl_chk > 0.5:
                self._excl_chk = now
                if self.app.ses.in_song():
                    self.pause()
                else:
                    self._exclude(self._over_gear())
            if self.playing:
                self._step(now)
        elif self.gliding:
            d = self.tgt - self.t
            if abs(d) < 0.0005:
                self.t, self.gliding = self.tgt, False
            else:
                self.t += d * 0.2
        self._show_pos()
        self.draw()
        if self.playing or self.gliding:
            self._schedule()

    def _step(self, now):
        """재생 중 매번: 끝에 닿았는지"""
        if self.t >= (self.span_ab()[1] if self.v_loop.get() else self.d.dur):
            self.t = min(self.t, self.d.dur)
            self._finish()

    # 떨어지는 노트 그림이 기어 자리 위에 있으면 분석기가 진짜 노트로 볼 수 있다 → 그동안만 이 창을 캡처에서 뺀다
    def _over_gear(self):
        g = self.app.cfg.get("geometry")
        if not g:
            return False
        if int(self.app.cfg.get("monitor", 0) or 0):
            return True
        x, y, w, h = self.top.winfo_rootx(), self.top.winfo_rooty(), self.top.winfo_width(), self.top.winfo_height()
        return x < g["x1"] and x + w > g["x0"] and y < g["judge_y"] + 20 and y + h > g["top"]

    def _exclude(self, on):
        if on == self._excl:
            return
        self._excl = on
        try:
            import ctypes
            from ctypes import wintypes as wt
            f = ctypes.WinDLL("user32").SetWindowDisplayAffinity
            f.argtypes = [wt.HWND, wt.DWORD]
            f(int(self.top.wm_frame(), 16), 0x11 if on else 0)
        except Exception:
            pass

    def close(self):
        self.playing = self.gliding = False
        self.player.stop()
        for j in (self.job, self.sjob):
            if j is not None:
                self.top.after_cancel(j)
        self.job = self.sjob = None
        self.app.cfg.setdefault("ui", {})["replay"] = self._opts()
        try:
            self.app.ctrl.save_cfg()
        finally:
            self.top.destroy()

    def _opts(self):
        """다음에 열 때 그대로 쓸 설정"""
        return {
            "speed": self.n_spd.val, "sound": self.v_snd.get(), "vol": self.v_vol.get(),
            "fall": self.n_fall.val, "tap_ms": self.v_th.get(), "kind": self.v_kind.get(), "scale": self.v_scale.get(),
            "shape": self.v_shape.get(), "loop": self.n_loop.val,
            "text": self.v_txt.get()}

    # ------------------------------------------------------------ 그리기
    def draw(self):
        cv, d, t = self.cv, self.d, self.t
        W, H = cv.winfo_width(), cv.winfo_height()
        if W < 50 or H < 100 or not hasattr(self, "cum"):
            return
        cv.delete("all")
        span, th = FALL_SEC / self.n_fall.val * self._fall_rate(), self.v_th.get() / 1000.0
        n = len(d.lanes)
        ww = min(W - 24, 96 * n)
        x0, lw = (W - ww) / 2.0, ww / n
        rows = 1 + any(c[0] == "S" for c in d.wide) + any(c[0] == "T" for c in d.wide)
        jy = H - 14 - 26 * rows
        pps = self.pps = jy / span
        half = {"L": (x0, x0 + ww / 2), "R": (x0 + ww / 2, x0 + ww)}
        X = {c: (x0 + i * lw, x0 + (i + 1) * lw) for i, c in enumerate(d.lanes)}
        X.update({c: half[c[1]] for c in d.wide})
        rect, F = cv.create_rectangle, self.FONT
        # 내 입력 중 화면에 보이는 것. 길게 누른 것은 보일 때부터 속을 노트 색으로 옅게 채움 (칸 선·채보보다 먼저 = 뒤에 비침)
        j0, j1 = bisect.bisect_left(self.bt, t - 0.25 - self.maxbar), bisect.bisect_right(self.bt, t + span + 0.05)
        mine = []
        for a, b, ch, e in self._my_bars(j0, j1):
            if b < t - 0.25 or ch not in X:
                continue
            col = WHITE if e is None or abs(e) <= self.win else self.fast if e < 0 else self.slow
            xa, xb = X[ch]
            wide = ch[0] in "ST"
            p, m = (12 if wide else 9), 1 if wide else lw * 0.05
            ya = jy - (a - t) * pps
            yb = jy - (b - t) * pps if b - a >= th else ya
            mine.append((xa + m, yb - p, xb - m, ya + p, col, a <= t <= b, b - a >= th, ch))
        order = {"S": 0, "T": 1}
        for x_, y_, x2, y2, col, now, lg, ch in sorted(mine, key=lambda v: order.get(v[7][0], 2)):
            if lg:
                rect(x_, y_, x2, y2, fill=_mix(_note_color(ch, n), CBG, 0.3), width=0)
        for i in range(n + 1):
            edge = i in (0, n)
            cv.create_line(x0 + i * lw, 0, x0 + i * lw, H, fill="#c9d3e0" if edge else "#1f242c", width=2 if edge else 1)
        rect(x0, jy - 1, x0 + ww, jy + 1, fill="#49917f", width=0)

        # 채보: 넓은 노트(사이드 → 트리거)를 먼저, 일반 노트를 위에
        i0, i1 = bisect.bisect_left(self.nt, t - 0.25), bisect.bisect_right(self.nt, t + span + 0.05)
        vis = self._chart(t, i0, i1, X, order, n, jy, pps, lw)
        for s, ch, lg, e in sorted(vis, key=lambda v: order.get(v[1][0], 2)):
            if e is not None and s < t - 0.03:          # 친 노트는 판정선에서 사라짐, 놓친 노트는 지나가는 게 보임
                continue
            a, b = X[ch]
            wide = ch[0] in "ST"
            y, h, m = jy - (s - t) * pps, (8 if wide else 6) + (2 if lg else 0), 3 if wide else lw * 0.15
            col = MISS["w" if wide else "n"] if e is None else _note_color(ch, n)
            rect(a + m, y - h, b - m, y + h, fill=col, outline=BAD if e is None else "", width=1 if e is None else 0)
        # 내 입력: 테두리. 짧게 누른 건 두께 고정, 길게 누른 건 누른 시간만큼
        on = self._held(mine)
        for x_, y_, x2, y2, col, now, lg, ch in mine:
            rect(x_, y_, x2, y2, outline=col, width=2 if col == WHITE else 3)      # 범위 밖은 조금 굵게
        # 판정선 아래: 버튼 자리로 지나간 것은 가리고 버튼을 그림
        rect(x0 + 1, jy + 14, x0 + ww - 1, H, fill=CBG, width=0)
        y = jy + 16
        for grp in (d.lanes, [c for c in d.wide if c[0] == "S"], [c for c in d.wide if c[0] == "T"]):
            for ch in grp:
                a, b = X[ch]
                c0, c1 = "#27303b", "#7ff0d0"
                if ch[0] != "L":                      # 사이드·트리거 칸은 그 노트 색을 어둡게, 누르는 동안 밝게
                    c1 = _note_color(ch, n)
                    c0 = _mix(c1, CBG, 0.24)
                rect(a + 4, y, b - 4, y + 20, fill=c1 if ch in on else c0, width=0)
                cv.create_text((a + b) / 2, y + 10, text=ch, fill="#06241c" if ch in on else "#7d8798", font=(F, 8))
            y += 26 if grp else 0
        # 방금 지나간 노트의 오차: 범위 밖은 크게, 안은 옅게
        for s, ch, lg, e in self._passed(t, vis):
            dt = t - s
            if e is None or not 0.0 <= dt <= 0.3:
                continue
            a, b = X[ch]
            out = abs(e) > self.win
            cv.create_text((a + b) / 2, jy - 24 - dt * 60, text=signed(e, 0), font=(F, 13 if out else 9, "bold"),
                           fill=(self.fast if e < 0 else self.slow) if out else "#8b96a6")
        if self.v_txt.get() != "끔":
            self._judge_text(x0, ww, jy)
        self.lbl_t.configure(text="%d:%04.1f / %d:%02d" % (max(0.0, t) // 60, max(0.0, t) % 60, d.dur // 60, d.dur % 60))
        self._show_live(t)

    # 무엇을 그릴지: 보기에서는 기록 그대로
    def _fall_rate(self):
        return 1.0

    def _my_bars(self, j0, j1):
        return self.d.bars[j0:j1]

    def _chart(self, t, i0, i1, X, order, n, jy, pps, lw):
        return self.d.notes[i0:i1]

    def _held(self, mine):
        """지금 누르고 있는 채널들"""
        return {v[7] for v in mine if v[5]}

    def _passed(self, t, vis):
        """방금 지나가 오차를 띄울 노트들"""
        return vis

    def _show_live(self, t):
        k = bisect.bisect_right(self.nt, t)
        c, f, s_, mi, sm = (v[k] for v in self.cum)
        hit = int(c + f + s_)
        self.live.configure(text="지나간 노트 %d  ·  100%% 안 %d  ·  빨리 %d  ·  늦게 %d  ·  놓침 %d  ·  노트 없는 입력 %d  ·  평균 %sms" % (
            k, c, f, s_, mi, self.cum_x[bisect.bisect_right(self.bt, t)], signed(sm / hit if hit else 0.0)))

    def _recent(self, now, look, spd):
        """look초 안에 친 것: [(누른 시각 ms, 곡 시각, 채널, 오차)]"""
        return [(now - (self.t - s - (e or 0.0) / 1000.0) / spd * 1000.0, s, ch, e) for s, ch, lg, e in self.d.notes[
            bisect.bisect_left(self.nt, self.t - look):bisect.bisect_right(self.nt, self.t + 0.3)]]

    def _judge_text(self, x0, ww, jy):
        """막대를 끈 인디케이터와 똑같은 FAST/SLOW·ms 글자. 무엇을 띄울지(IndModel)도 그림(render)도 인디케이터 것을 그대로 쓰므로
        글자 기준·크기·색·머무는 시간·자리가 인디케이터 설정을 따른다. 재생 속도와 상관없이 실제 시간만큼 떠 있음"""
        from .capture import indicator_size
        from .ind_render import render
        from .ind_state import IndModel, opts_of
        from .obs_server import base_size, to_png
        app, live = self.app, self.app.cfg
        win0, fs0 = float(live.get("window_ms") or self.win), live.get("fs_ms")
        # FAST/SLOW 범위가 100% 범위와 같게 되어 있으면 이 창에서 고른 100% 범위를 따르고, 따로 정했으면 그 값 그대로
        fs = self.win if fs0 in (None, "") or abs(float(fs0) - win0) < 0.01 else float(fs0)
        cfg = dict(live, judge_setting_ms=0, calib_ms=0, window_ms=self.win, fs_ms=fs,
                   indicator=dict(live.get("indicator") or {}, bar=False))
        o = opts_of(cfg)
        now, spd = time.perf_counter() * 1000.0, self.speed()
        look = max(float(o["seconds"]), float(o["flash_sec"])) * spd + 0.3
        items, fl = [], []
        for at, s, ch, e in self._recent(now, look, spd):
            if e is None or at > now:
                continue
            items.append((at, s * 1000.0, e, None))
            if abs(e) > fs:
                fl.append(("fast" if e < 0 else "slow", at, e, app.ses.flash_side(self.d.mode, ch)))
        items.sort()

        class Ses:                                           # IndModel이 보는 만큼만
            disp, disp_rev, song_t0, flashes = items, 0, -1e18, fl
            fs_range = staticmethod(lambda: fs)
            recent_presses = staticmethod(lambda since: [i for i in items if i[0] >= since])
        f = IndModel().frame(cfg, Ses, force=True)
        if not f["fl"] and f["last"] is None:
            return
        w, h = base_size(cfg)
        img = render(w, h, f["vis"], f["R"], f["fs"], f["win"], f["fl"], f["o"], fl_ms=f["FL"], last=f["last"],
                     n_main=max(1, f["n_main"]), avg=f["avg"])
        # 투명 그림은 Tk가 느리게 그린다 → 글자가 있는 부분만 잘라 쓰고, 그림이 그대로면 앞의 것을 다시 씀
        a = img.px[..., 3] > 0.004
        if not a.any():
            return
        ys, xs = np.flatnonzero(a.any(1)), np.flatnonzero(a.any(0))
        ya, yb, xa, xb = int(ys[0]), int(ys[-1]) + 1, int(xs[0]), int(xs[-1]) + 1
        img.px = img.px[ya:yb, xa:xb]
        png = to_png(img)
        if png != self._txt_png:
            self._txt_png = png
            self._txt_img = tk.PhotoImage(master=self.cv, data=png)              # 그림을 붙잡아 두어야 보임
        g, fx, fy = live.get("geometry"), 0.5, 1.0 - float(o["y_frac"])
        if g:                                                # 기어 안에서 인디케이터가 있는 자리
            h0, _, up = indicator_size(o)
            if o.get("x") is not None and o.get("y") is not None:
                fx = (float(o["x"]) - g["x0"]) / (g["x1"] - g["x0"])
                fy = (float(o["y"]) - up + h / 2.0 - g["top"]) / (g["judge_y"] - g["top"])
            else:
                fy -= (h0 / 2.0 + up - h / 2.0) / (g["judge_y"] - g["top"])
        self.cv.create_image(x0 + ww * min(1.0, max(0.0, fx)) - w / 2.0 + xa, jy * min(0.95, max(0.05, fy)) - h / 2.0 + ya,
                             image=self._txt_img, anchor="nw")


def window_class():
    from .edition import is_personal
    if is_personal():
        from .practice import PracticeWindow
        return PracticeWindow
    return ReplayWindow


def open_song(app, sg, cfg, name="", report=None):
    """기록의 곡 하나를 리플레이 창으로"""
    return _open(app, lambda: from_song(sg, cfg, name, report))


def open_src(app, src):
    """session_src로 잡아 둔 곡을 리플레이 창으로"""
    return _open(app, lambda: build(*src, "방금 친 곡"))


def open_last(app):
    """방금 끝난 곡을 리플레이 창으로"""
    if app.ses.in_song():
        messagebox.showinfo("리플레이", "곡이 끝나고 결과 화면을 읽은 뒤에 볼 수 있어요.")
        return None
    return _open(app, lambda: from_session(app.ses))


def _open(app, make):
    """노트 정리에 1초쯤 걸리므로 따로 계산하고, 다 되면 창을 띄운다. 반환: {"win": 창 또는 None, "done": 끝났는지}"""
    import threading
    job, res = {"win": None, "done": False}, {}
    if getattr(app, "_replay_busy", False):              # 단추를 여러 번 눌러도 하나만
        return None
    app._replay_busy = True

    def work():
        try:
            res["d"] = make()
        except Exception as ex:
            res["err"] = ex

    th = threading.Thread(target=work, daemon=True)

    def wait():
        if th.is_alive():
            app.root.after(30, wait)
            return
        app._replay_busy = False
        job["done"] = True
        app.set_status(msg="")
        if "err" in res:
            messagebox.showerror("리플레이", "만들지 못했어요: %r" % (res["err"],))
        elif res.get("d") is None:
            messagebox.showinfo("리플레이", "보여 줄 곡이 없어요. 한 곡을 끝까지 친 뒤에 누르거나, 저장한 기록을 골라 주세요.")
        else:
            job["win"] = window_class()(app, res["d"])

    app.set_status(msg="리플레이를 만드는 중…")
    th.start()
    app.root.after(30, wait)
    return job
