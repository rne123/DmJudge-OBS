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


def from_song(sg, cfg, name=""):
    """[기록 불러오기]의 곡 하나 → Data (못 만들면 None)"""
    from . import coach
    rep = coach.from_song(sg, cfg)
    if not rep:
        return None
    return build(rep, sg.get("keys") or [], cfg, float(sg.get("js", 0.0)) + float(sg.get("calib", 0.0)), name)


def from_session(ses):
    """방금 끝난 곡 → Data (못 만들면 None)"""
    from . import coach
    rep, start = coach.from_session(ses)
    if not rep:
        return None
    ts = [rep["t0"] + x["t"] for x in rep["notes"]]
    keys = [(float(r[4]), r[2], bool(int(r[3]))) for r in list(ses.raw[-150000:])
            if len(r) > 4 and r[1] == "key" and start - 2000.0 <= float(r[4]) <= max(ts) + 2000.0]
    js = float(ses.cfg.get("judge_setting_ms", 0)) + float(ses.cfg.get("calib_ms", 0.0))
    return build(rep, keys, ses.cfg, js, "방금 친 곡")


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


def mix(tracks, start, dur, speed, vol):
    """tracks: [(시각 배열(초), 소리)] → start부터 끝까지의 16비트 소리. 8ms 안에 겹친 노트는 소리 하나로"""
    out = np.zeros(int((dur - start) / speed * SR) + SR // 4, np.int16)
    for ts, snd in tracks:
        s, last = (snd * vol).astype(np.int32), -1.0
        for t in ts[bisect.bisect_left(ts, start):]:
            if t - last < 0.008:
                continue
            last = t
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
CBG, NOTE, SIDE, TRIG = "#05080b", "#e8eef5", "#3fb4e8", "#f0246f"
WHITE, FAST, SLOW, BAD = "#ffffff", "#5ab0ff", "#ffb04a", "#ff6178"
MISS = {"n": "#5d2833", "w": "#4a1f2b"}
SOUNDS = ("채보", "내 입력", "둘 다", "끔")
SPEEDS = ("0.25배", "0.5배", "0.75배", "1배")


class ReplayWindow:
    WHEEL_PX = 50.0           # 휠 한 칸 = 화면에서 늘 같은 거리
    FRAME_MS = 8

    def __init__(self, app, data):
        from .ui import BG, DIM, FG, FONT
        self.app, self.d, self.FONT = app, data, FONT
        o = dict((app.cfg.get("ui") or {}).get("replay") or {})
        self.t = self.tgt = 0.0
        self.playing = self.gliding = False
        self.job = self.sjob = None
        self.player, self.sounds = Player(), None
        self._excl, self._excl_chk = False, -1e9
        d = data
        self.nt = [x[0] for x in d.notes]
        self.bt = [b[0] for b in d.bars]
        self.maxbar = max([b[1] - b[0] for b in d.bars] + [0.0])      # 화면 밖에서 시작한 긴 누름까지 찾으려고

        top = self.top = tk.Toplevel(app.root)
        top.title("리플레이 - %s" % (d.name or d.mode))
        top.configure(bg=BG)
        sh = top.winfo_screenheight()
        top.geometry("600x%d" % min(900, sh - 120))
        top.minsize(460, 520)
        top.protocol("WM_DELETE_WINDOW", self.close)
        st = dict(bg=BG, fg=DIM, font=(FONT, 9))
        bt = dict(bg="#262a35", fg=FG, activebackground="#343a48", activeforeground=FG, relief="flat",
                  font=(FONT, 9), padx=8, takefocus=0)
        # 아래쪽 조작 줄들부터 자리를 잡아 창이 짧아도 늘 보이게
        low = tk.Frame(top, bg=BG)
        low.pack(side="bottom", fill="x", padx=8, pady=(4, 8))
        r1 = tk.Frame(low, bg=BG)
        r1.pack(fill="x")
        self.btn = tk.Button(r1, text="재생", width=6, command=self.toggle, **bt)
        self.btn.pack(side="left")
        self.lbl_t = tk.Label(r1, text="", width=13, anchor="e", bg=BG, fg=FG, font=(FONT, 9))
        self.lbl_t.pack(side="right")
        sc = dict(orient="horizontal", showvalue=0, bg="#3a4152", troughcolor="#20232c", highlightthickness=0, bd=0,
                  activebackground="#5a647c", sliderrelief="flat", takefocus=0)
        self.v_pos = tk.DoubleVar(value=0.0)
        self.pos = tk.Scale(r1, from_=0.0, to=d.dur, resolution=0.01, variable=self.v_pos,
                            command=self._on_seek, **sc)
        self.pos.pack(side="left", fill="x", expand=True, padx=8)
        r2 = tk.Frame(low, bg=BG)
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
            lb = tk.Label(parent, text=fmt % v.get(), width=6, anchor="w", bg=BG, fg=FG, font=(FONT, 9))
            tk.Scale(parent, from_=lo, to=hi, resolution=res, variable=v, length=length,
                     command=lambda _: (lb.configure(text=fmt % v.get()), cb()), **sc).pack(side="left", padx=3)
            lb.pack(side="left", padx=(0, 8))
            return v

        self.v_spd = combo(r2, "속도", SPEEDS, o.get("speed", "1배"), 6, self._resound)
        self.v_snd = combo(r2, "클랩음", SOUNDS, o.get("sound", "채보"), 7, self._resound)
        self.v_vol = slider(r2, "소리", 0, 100, 5, float(o.get("vol", 50)), "%.0f%%", self._resound, 70)
        r3 = tk.Frame(low, bg=BG)
        r3.pack(fill="x", pady=(4, 0))
        self.v_span = slider(r3, "떨어지는 시간", 0.6, 3.0, 0.1, float(o.get("span", 1.5)), "%.1f초", self.draw)
        self.v_th = slider(r3, "단노트 기준", 60, 400, 10, float(o.get("tap_ms", 150)), "%.0fms", self.draw)
        r4 = tk.Frame(low, bg=BG)
        r4.pack(fill="x", pady=(4, 0))
        js = list(JUDGES)
        if all(abs(j[1] - d.win) > 0.5 for j in js):
            js.append(("기록 설정", d.win))
        self.wins = {"%s ±%.2f" % j: j[1] for j in js}
        cur = min(self.wins, key=lambda k: abs(self.wins[k] - d.win))
        self.v_win = combo(r4, "100% 범위", list(self.wins), cur, 15, self._on_win)
        info = "%s · 복원한 노트 %d" % (d.mode, len(d.notes))
        if d.game:
            info += " / 게임 %d" % sum(d.game)
        if d.cut:
            info += " · 다시 시작하기 전 %d개는 뺐어요" % d.cut
        tk.Label(r4, text=info, **st).pack(side="left")
        lg = tk.Frame(low, bg=BG)
        lg.pack(fill="x", pady=(6, 0))
        for col, txt in ((WHITE, "100% 안"), (FAST, "빨리(FAST)"), (SLOW, "늦게(SLOW)"), (BAD, "맞는 노트 없음")):
            tk.Label(lg, text="□", bg=BG, fg=col, font=(FONT, 11, "bold")).pack(side="left")
            tk.Label(lg, text=txt, **st).pack(side="left", padx=(1, 8))
        tk.Label(lg, text="채워진 노트 = 채보", **st).pack(side="left")
        self.live = tk.Label(top, text="", bg="#101217", fg=FG, font=(FONT, 9), anchor="w", justify="left", padx=8, pady=4)
        self.live.pack(side="bottom", fill="x", padx=8)
        self.cv = tk.Canvas(top, bg=CBG, highlightthickness=0, takefocus=1)
        self.cv.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Button-1>", lambda e: self.cv.focus_set())
        top.bind("<MouseWheel>", self._on_wheel)
        top.bind("<space>", lambda e: (self.toggle(), "break")[1])
        top.bind("<Right>", lambda e: self.nudge(240.0))
        top.bind("<Left>", lambda e: self.nudge(-240.0))
        # 분석기를 통째로 닫아도 소리가 쓰던 메모리보다 먼저 멈추게
        self.cv.bind("<Destroy>", lambda e: self.player.stop())
        self.cv.focus_set()
        self._on_win()

    # ------------------------------------------------------------ 조작
    def speed(self):
        return float(self.v_spd.get()[:-1])

    def _on_win(self):
        """100% 범위가 바뀌면 노트마다 누적 개수를 다시 셈 (그릴 때는 자리만 찾으면 되게)"""
        self.win = self.wins[self.v_win.get()]
        e = np.array([np.nan if x[3] is None else x[3] for x in self.d.notes], float)
        ok = ~np.isnan(e)
        z = np.where(ok, e, 0.0)
        self.cum = [np.concatenate(([0], np.cumsum(a))) for a in
                    (ok & (np.abs(z) <= self.win), ok & (z < -self.win), ok & (z > self.win), ~ok, z)]
        self.cum_x = np.concatenate(([0], np.cumsum([b[3] is None for b in self.d.bars])))
        self.draw()

    def toggle(self):
        if self.playing:
            self.pause()
            return
        if self.app.ses.in_song():
            messagebox.showinfo("리플레이", "곡을 치는 중에는 재생하지 않아요. 곡이 끝난 뒤에 눌러 주세요.", parent=self.top)
            return
        if self.t >= self.d.dur - 0.01:
            self.t = 0.0
        self.playing, self.gliding = True, False
        self.btn.configure(text="멈춤")
        self._start_sound()
        self._schedule()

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
            if self.sounds is None:
                self.sounds = _clap(2200.0, 1), _clap(1100.0, 2)
            tr = ([(self.nt, self.sounds[0])] if m != "내 입력" else []) + ([(self.bt, self.sounds[1])] if m != "채보" else [])
            self.audio = self.player.play(mix(tr, self.t, self.d.dur, self.speed(), vol))
        self.a_t, self.a_spd = self.t, self.speed()
        self.last = time.perf_counter()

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
        if abs(v - self.t) < 0.006:             # 재생이 막대를 움직인 것
            return
        self.t = self.tgt = v
        self._resound()
        self.draw()

    def _on_wheel(self, e):
        self.nudge(max(-3.0, min(3.0, -e.delta / 120.0)) * -self.WHEEL_PX)

    def nudge(self, px):
        """화면 거리 px만큼 이동 (떨어지는 시간을 바꿔도 화면에서는 늘 같은 거리)"""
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
            if self.t >= self.d.dur:
                self.t = self.d.dur
                self.pause()
        elif self.gliding:
            d = self.tgt - self.t
            if abs(d) < 0.0005:
                self.t, self.gliding = self.tgt, False
            else:
                self.t += d * 0.2
        self.v_pos.set(self.t)
        self.draw()
        if self.playing or self.gliding:
            self._schedule()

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
        self.app.cfg.setdefault("ui", {})["replay"] = {
            "speed": self.v_spd.get(), "sound": self.v_snd.get(), "vol": self.v_vol.get(),
            "span": round(self.v_span.get(), 1), "tap_ms": self.v_th.get()}
        try:
            self.app.ctrl.save_cfg()
        finally:
            self.top.destroy()

    # ------------------------------------------------------------ 그리기
    def draw(self):
        cv, d, t = self.cv, self.d, self.t
        W, H = cv.winfo_width(), cv.winfo_height()
        if W < 50 or H < 100 or not hasattr(self, "cum"):
            return
        cv.delete("all")
        span, th = self.v_span.get(), self.v_th.get() / 1000.0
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
        # 내 입력 중 화면에 보이는 것. 길게 누르고 있는 동안은 속을 옅게 채워 누르는 중인 걸 보여 줌 (칸 선·채보보다 먼저 = 뒤에 비침)
        j0, j1 = bisect.bisect_left(self.bt, t - 0.25 - self.maxbar), bisect.bisect_right(self.bt, t + span + 0.05)
        mine = []
        for a, b, ch, e in d.bars[j0:j1]:
            if b < t - 0.25 or ch not in X:
                continue
            col = BAD if e is None else WHITE if abs(e) <= self.win else FAST if e < 0 else SLOW
            xa, xb = X[ch]
            wide = ch[0] in "ST"
            p, m = (12 if wide else 9), 1 if wide else lw * 0.05
            ya = jy - (a - t) * pps
            yb = jy - (b - t) * pps if b - a >= th else ya
            mine.append((xa + m, yb - p, xb - m, ya + p, col, a <= t <= b, b - a >= th, ch))
        for x_, y_, x2, y2, col, now, lg, ch in sorted(mine, key=lambda v: v[7][0] == "L"):
            if now and lg:
                rect(x_, y_, x2, y2, fill=_mix(col, CBG, 0.3), width=0)
        for i in range(n + 1):
            edge = i in (0, n)
            cv.create_line(x0 + i * lw, 0, x0 + i * lw, H, fill="#c9d3e0" if edge else "#1f242c", width=2 if edge else 1)
        rect(x0, jy - 1, x0 + ww, jy + 1, fill="#49917f", width=0)

        # 채보: 넓은 노트(사이드 → 트리거)를 먼저, 일반 노트를 위에
        i0, i1 = bisect.bisect_left(self.nt, t - 0.25), bisect.bisect_right(self.nt, t + span + 0.05)
        vis = d.notes[i0:i1]
        order = {"S": 0, "T": 1}
        for s, ch, lg, e in sorted(vis, key=lambda v: order.get(v[1][0], 2)):
            if e is not None and s < t - 0.03:          # 친 노트는 판정선에서 사라짐, 놓친 노트는 지나가는 게 보임
                continue
            a, b = X[ch]
            wide = ch[0] in "ST"
            y, h, m = jy - (s - t) * pps, (8 if wide else 6) + (2 if lg else 0), 3 if wide else lw * 0.15
            col = MISS["w" if wide else "n"] if e is None else SIDE if ch[0] == "S" else TRIG if wide else NOTE
            rect(a + m, y - h, b - m, y + h, fill=col, outline=BAD if e is None else "", width=1 if e is None else 0)
        # 내 입력: 테두리. 짧게 누른 건 두께 고정, 길게 누른 건 누른 시간만큼
        on = {v[7] for v in mine if v[5]}
        for x_, y_, x2, y2, col, now, lg, ch in mine:
            rect(x_, y_, x2, y2, outline=col, width=2)
        # 판정선 아래: 버튼 자리로 지나간 것은 가리고 버튼을 그림
        rect(x0 + 1, jy + 14, x0 + ww - 1, H, fill=CBG, width=0)
        y = jy + 16
        for grp in (d.lanes, [c for c in d.wide if c[0] == "S"], [c for c in d.wide if c[0] == "T"]):
            for ch in grp:
                a, b = X[ch]
                c0, c1 = {"S": ("#16323f", "#7fd6ff"), "T": ("#3a1526", "#ff6aa0")}.get(ch[0], ("#27303b", "#7ff0d0"))
                rect(a + 4, y, b - 4, y + 20, fill=c1 if ch in on else c0, width=0)
                cv.create_text((a + b) / 2, y + 10, text=ch, fill="#06241c" if ch in on else "#7d8798", font=(F, 8))
            y += 26 if grp else 0
        # 방금 지나간 노트의 오차: 범위 밖은 크게, 안은 옅게
        for s, ch, lg, e in vis:
            dt = t - s
            if e is None or not 0.0 <= dt <= 0.3:
                continue
            a, b = X[ch]
            out = abs(e) > self.win
            cv.create_text((a + b) / 2, jy - 24 - dt * 60, text="%+.0f" % e, font=(F, 13 if out else 9, "bold"),
                           fill=(FAST if e < 0 else SLOW) if out else "#8b96a6")
        k = bisect.bisect_right(self.nt, t)
        c, f, s_, mi, sm = (v[k] for v in self.cum)
        hit = int(c + f + s_)
        self.live.configure(text="지나간 노트 %d  ·  100%% 안 %d  ·  빨리 %d  ·  늦게 %d  ·  놓침 %d  ·  노트 없는 입력 %d  ·  평균 %+.1fms" % (
            k, c, f, s_, mi, self.cum_x[bisect.bisect_right(self.bt, t)], sm / hit if hit else 0.0))
        self.lbl_t.configure(text="%d:%04.1f / %d:%02d" % (t // 60, t % 60, d.dur // 60, d.dur % 60))


def open_song(app, sg, cfg, name=""):
    """기록의 곡 하나를 리플레이 창으로"""
    return _open(app, lambda: from_song(sg, cfg, name))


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
            job["win"] = ReplayWindow(app, res["d"])

    app.set_status(msg="리플레이를 만드는 중…")
    th.start()
    app.root.after(30, wait)
    return job
