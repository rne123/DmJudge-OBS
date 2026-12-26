"""오버레이 창 (tkinter)."""
from __future__ import annotations

import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import config as C
from . import look
from .analysis import signed
from .keys_win import key_name
from .look import FONT, Btn, pal
from .result_ocr import summary as _rsum



def cv_w(cv):
    """캔버스 실제 폭 (아직 안 그려졌으면 300)"""
    try:
        return max(int(cv.winfo_width()), 300)
    except Exception:
        return 420


def fmt_ms(v):
    if v is None:
        return "-"
    return signed(v)


def numeric_only(widget):
    """숫자 칸(Spinbox)에 글자가 못 들어가게: 숫자, 소수점(소수 칸만), 마이너스(음수 가능한 칸만)만 허용"""
    import re as _re
    try:
        kids = widget.winfo_children()
    except Exception:
        return
    for w in kids:
        numeric_only(w)
        if w.winfo_class() != "Spinbox":
            continue
        try:
            inc = float(w.cget("increment"))
            fmt = str(w.cget("format") or "")
            lo = float(w.cget("from"))
        except Exception:
            continue
        dec = (inc % 1 != 0) or (".0f" not in fmt and "f" in fmt)
        neg = lo < 0
        pat = _re.compile("^%s\\d*%s$" % ("-?" if neg else "", "(\\.\\d*)?" if dec else ""))
        vc = w.register(lambda P, pat=pat: bool(pat.match(P)))
        try:
            w.configure(validate="key", validatecommand=(vc, "%P"))
        except Exception:
            pass


class WrapFrame(tk.Frame):
    """창 폭에 맞춰 안의 위젯들을 자동으로 줄바꿈해서 놓는 줄 (가로로 끝없이 길어지지 않게)"""

    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.items = []
        self._lastw = 0
        self.bind("<Configure>", self._relayout)

    def add(self, w, padl=0, padr=4):
        self.items.append((w, padl, padr))
        self._relayout()
        if len(self.items) == 1:
            try:
                self.after_idle(self._relayout)      # 위젯 크기가 계산된 뒤 한 번 더
            except Exception:
                pass
        return w

    def _relayout(self, ev=None):
        W = int(ev.width if ev is not None else self.winfo_width())
        if W <= 1:
            try:
                W = max(300, int(self.master.winfo_width()) - 16)
            except Exception:
                W = 640
            if W <= 300:
                W = 640
        if ev is not None and W == self._lastw:
            return
        if ev is not None:
            self._lastw = W
        x = y = rowh = 0
        row = []

        def put():
            for w, x0, h0 in row:                    # 키가 다른 스위치·버튼을 위아래 가운데로 맞춤
                w.place(x=x0, y=y + (rowh - h0) // 2)
            row.clear()
        for w, pl, pr in self.items:
            need = int(w.winfo_reqwidth()) + pl + pr
            if x > 0 and x + need > W:
                put()
                x, y, rowh = 0, y + rowh + 6, 0
            row.append((w, x + pl, int(w.winfo_reqheight())))
            x += need
            rowh = max(rowh, int(w.winfo_reqheight()))
        put()
        h = max(1, y + rowh)
        try:
            cur = int(self.cget("height") or 0)
        except Exception:
            cur = -1
        if cur != h:
            self.configure(height=h)


class ScrollBox:
    """내용이 창보다 길면 휠로 내려 볼 수 있는 칸. 다 보이면 막대를 숨김"""

    def __init__(self, parent):
        bg = parent["bg"]
        self.cv = tk.Canvas(parent, bg=bg, highlightthickness=0)
        self.bar = ttk.Scrollbar(parent, command=self.cv.yview, style="Dm.Vertical.TScrollbar")
        self.cv.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.cv, bg=bg)
        self.win = self.cv.create_window(0, 0, window=self.body, anchor="nw")
        self.cv.configure(yscrollcommand=self.bar.set)
        self.cv.bind("<Configure>", lambda e: (self.cv.itemconfigure(self.win, width=e.width), self._fit()))
        self.body.bind("<Configure>", lambda e: self._fit())
        self.on = False
        top = parent.winfo_toplevel()
        if not getattr(top, "_dm_wheel", None):
            top._dm_wheel = []
            top.bind("<MouseWheel>", lambda e: self._wheel(top, e))
        top._dm_wheel.append(self)

    def _fit(self):
        h, H = self.body.winfo_reqheight(), self.cv.winfo_height()
        self.cv.configure(scrollregion=(0, 0, 1, max(h, H)))
        on = h > H + 1 and H > 1
        if on != self.on:
            self.on = on
            if on:
                self.bar.pack(side="right", fill="y", before=self.cv)
            else:
                self.bar.pack_forget()
                self.cv.yview_moveto(0)

    @staticmethod
    def _wheel(top, e):
        """마우스가 올라가 있는 칸만 움직임 (숫자 칸·목록 위에서는 원래대로)"""
        if str(e.widget).endswith("listbox") or getattr(e.widget, "winfo_class", lambda: "")() in ("TCombobox", "Spinbox"):
            return
        top._dm_wheel = [s for s in top._dm_wheel if s.cv.winfo_exists()]
        for s in top._dm_wheel:
            if s.on and str(e.widget).startswith(str(s.cv)) and s.cv.winfo_viewable():
                s.cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
                return


GRAPH_NAMES = ["오차 분포", "곡 흐름 (빠름/느림 쏠림)", "밀도 (초당 노트)", "판정 단계 (FAST/SLOW 기준)",
               "곡 흐름 + 밀도 (2개 같이 보기, 표 숨김)", "오차 분포 + 판정 단계 (2개 같이 보기, 표 숨김)",
               "곡 흐름 + 패턴 분류 + 밀도 (3개 같이 보기, 표 숨김)"]
PAT_WAIT = "곡이 끝나고 결과 화면을 읽으면 여기에 패턴 분류가 나와요"
G_FLOW_PAT = 6          # 곡 흐름 바로 밑에 패턴 분류 띠, 맨 아래 밀도(낮게)


FLOW_MAX_MS = 150.0    # 곡 흐름 그래프 세로축 최대 (이보다 멀리 튄 노트는 끝에 삼각형)


class GraphDraw:
    _title_pad = 16          # 그래프 캔버스 위쪽 여백 (캔버스 안에 제목을 2줄로 쓸 때는 넓힘)

    def _fs(self, win):
        """FAST/SLOW 범위 (설정값). 곡 흐름·판정 단계는 이 값을 기준으로 그림"""
        try:
            v = self.ses.cfg.get("fs_ms") if hasattr(self.ses, "cfg") else None
            if v in (None, ""):
                v = self.cfg.get("fs_ms")
            return float(v) if v not in (None, "") else float(win)
        except Exception:
            return float(win)

    def _win100(self, win):
        """게임의 100% 범위 (판정 단계·예상 점수용, FAST/SLOW 범위를 바꿔도 이 값은 그대로)"""
        for c in (getattr(self.ses, "cfg", None), getattr(self, "cfg", None)):
            try:
                if c and c.get("window_ms") not in (None, ""):
                    return float(c["window_ms"])
            except Exception:
                pass
        return float(win)

    def _tpad(self):
        return self._title_pad

    def _draw_choice(self, g, cv1, cv2, win, hist, titles):
        """g = 고른 그래프 이름. 2개 같이 보기면 cv1 위·cv2 아래에 하나씩.
        titles=True면 캔버스 안에 제목·요약을 쓰고 "" 반환, 아니면 요약 글자를 반환(그래프 1개일 때)."""
        i = GRAPH_NAMES.index(g) if g in GRAPH_NAMES else 0
        if i >= 4:
            self._title_pad = 30
            # 3개 같이 보기면 밀도를 낮게 (곡 흐름·패턴 띠에 자리를 줌), 아니면 위 그래프와 같은 높이
            base = getattr(self, "_cv_base_h", None) or int(cv1["height"])
            self._cv_base_h = base
            h1 = base
            h2 = base if i != G_FLOW_PAT else getattr(self, "_cv_den_h", None) or max(80, base * 6 // 10)
            if int(cv1["height"]) != h1:
                cv1.configure(height=h1)
            if int(cv2["height"]) != h2:
                cv2.configure(height=h2)
            if i in (4, G_FLOW_PAT):
                t1 = self._draw_flow(win, cv1)
                dur = self.ses.flow_points()[1]           # 밀도 가로축을 곡 흐름과 같은 시작~끝으로
                t2 = self._draw_density(cv2, dur=dur)
                names = ("곡 흐름", "밀도")
            else:
                t1 = self._draw_hist(hist, win, cv1)
                t2 = self._draw_grades(win, cv2)
                names = ("오차 분포", "판정 단계")
            for cv, nm, t in ((cv1, names[0], t1), (cv2, names[1], t2)):
                self._title(cv, nm + ("  · " + t if t else ""))
            return ""
        self._title_pad = 30 if titles else 16
        base = getattr(self, "_cv_base_h", None)
        if base and int(cv1["height"]) != base:
            cv1.configure(height=base)
        if i == 1:
            t = self._draw_flow(win, cv1)
        elif i == 2:
            t = self._draw_density(cv1)
        elif i == 3:
            t = self._draw_grades(win, cv1)
        else:
            t = self._draw_hist(hist, win, cv1)
        if titles:
            if t:
                self._title(cv1, t)
            return ""
        return t

    BAND_ROW_H = 14              # 자리가 모자랄 때의 줄 높이
    BAND_ROW_BIG = 30            # 넉넉할 때
    GL = 54                      # 곡 흐름·패턴 분류·밀도의 왼쪽 여백 (셋이 같아야 시간이 위아래로 맞음)


    def _pattern_rows(self):
        f = getattr(self.ses, "pattern_bands", None)
        try:
            return f() if f else None
        except Exception:
            return None

    def _draw_patterns(self, cv, dur, win, title=False, empty_msg=None):
        """곡 흐름 아래 패턴 띠: 패턴마다 한 줄, 그 패턴이 나온 구간을 색 막대로, FAST/SLOW 범위 밖으로 친 노트는 그 줄에 눈금.
        가로축은 곡 흐름 그래프와 같음(왼쪽 GL, 오른쪽 8 여백) → 위 그래프가 튄 곳이 어떤 패턴인지 바로 보임"""
        cv.delete("all")
        rows = self._pattern_rows()
        if not rows or not dur:
            if empty_msg:                              # 3개 같이 보기: 자리를 비워 두고 안내
                if int(cv["height"]) != 34:
                    cv.configure(height=34)
                cv.create_text(cv_w(cv) // 2, 17, text=empty_msg, fill=pal.DIM, font=(FONT, 8))
                return True
            return False
        W = cv_w(cv)
        L, R = self.GL, W - 8
        top = 20 if title else 0
        room = getattr(self, "_pat_room", None)         # 그래프 탭이 남겨 준 높이
        h = self.BAND_ROW_H + 4 if room is None else int((room - top - 6) / len(rows))
        h = max(self.BAND_ROW_H, min(self.BAND_ROW_BIG, h))
        need = len(rows) * h + 6 + top
        if int(cv["height"]) != need:
            cv.configure(height=need)
        def X(t): return L + max(0.0, min(dur, t)) / dur * (R - L)
        # 점수를 많이 잃은 구간(오답노트와 같은 기준, 개수 제한 없음) → 띠 위에 점선 상자
        secs = list(getattr(rows, "secs", None) or [])
        if title:
            cv.create_text(W // 2, 2, text="패턴 분류" + ("  · 노란 점선 = 점수를 많이 잃은 구간" if secs else ""),
                           fill=pal.FG, font=(FONT, 9, "bold"), anchor="n")
        for i, r in enumerate(rows):
            y0, y1 = top + 3 + i * h, top + 3 + i * h + h - 2
            ym = (y0 + y1) / 2
            cv.create_text(L - 4, ym, text=r["name"], fill=pal.FG, font=(FONT, 9 if h >= 17 else 8), anchor="e")
            cv.create_line(L, y1 + 1, R, y1 + 1, fill=pal.GRID)
            for a, b in r["spans"]:
                xa, xb = X(a), X(b)
                cv.create_rectangle(xa, y0 + 1, max(xb, xa + 2), y1, fill=r["color"], outline="")
        yb = top + 3 + len(rows) * h
        for a, b in secs:                              # 점수를 많이 잃은 구간 (자세한 건 오답노트에서)
            cv.create_rectangle(X(a) - 2, top + 2, max(X(b), X(a)) + 2, yb, outline=pal.OKC, dash=(3, 2))
        return True

    def _title(self, cv, text):
        """캔버스 위쪽에 제목·요약 (폭에 맞춰 최대 2줄)"""
        cv.create_text(cv_w(cv) // 2, 2, text=text, fill=pal.FG, font=(FONT, 8, "bold"), width=cv_w(cv) - 12,
                       anchor="n", justify="center")

    """그래프 그리기 (메인 창과 '기록 불러오기' 창이 같이 씀). self.ses에 flow_points/density/song_end/song_window 필요"""

    def _song_label(self, dur):
        if getattr(self, "label_prefix", None):
            head = self.label_prefix
        else:
            done = self.ses.song_end is not None and self.ses.song_window() == self.ses.song_end
            head = "방금 끝난 곡" if done else "지금 곡"
        return head + " · %d:%02d" % (int(dur) // 60, int(dur) % 60)

    def _draw_flow(self, win, cv):
        win = self._fs(win)
        """곡 흐름: 세로축 = 인디케이터 범위(±FAST/SLOW 범위 x2.4).
        위 파랑 색칠 = 범위 안에서 빠르게 친 노트끼리 평균, 아래 빨강 색칠 = 범위 안에서 느리게 친 노트끼리 평균.
        노란 선 = 색칠을 따라가다 크게 벗어난 노트(범위의 절반 넘게)가 있는 곳에서 그 노트 높이 쪽으로 언덕처럼 솟음
        (범위 안 40 ms와 범위 밖 43 ms가 비슷하게 보이도록, 범위 경계에서 끊기지 않고 이어짐).
        범위 밖 노트는 점으로 찍지 않고 노란 선에 반영, 세로축(최대 ±150 ms) 밖으로 간 노트만 끝에 삼각형."""
        cv.delete("all")
        W = cv_w(cv)
        H = int(cv["height"])
        pts, dur = self.ses.flow_points()
        if len(pts) < 10:
            return "곡을 치면 시간에 따른 쏠림이 보여요"
        import numpy as np
        ts = np.array([p[0] for p in pts])
        es = np.array([p[1] for p in pts])
        dur = max(dur or ts.max(), 1.0)
        # 세로축: 멀리 튄 노트까지 그래프 안에 들어오게 넓히되, ±FLOW_MAX_MS를 넘는 건 끝에 삼각형으로만
        # (FAST/SLOW 범위를 좁게 잡아도 축이 같이 좁아져 점이 아래위 끝에 몰리지 않게)
        far = float(np.percentile(np.abs(es), 99.5)) if len(es) else 0.0
        Rg = max(float(win) * 2.4, min(FLOW_MAX_MS, far * 1.1))
        Rg = float(np.ceil(Rg / 10.0) * 10.0)
        L, R, T, B = self.GL, W - 8, self._tpad(), H - 16
        def X(t): return L + t / dur * (R - L)
        def Y(v): return T + (Rg + max(-Rg, min(Rg, v))) / (2 * Rg) * (B - T)   # 빠름 위, 느림 아래
        y0 = Y(0)
        cv.create_rectangle(L, Y(win), R, Y(-win), fill=pal.IN, outline="")   # FAST/SLOW 안쪽
        for v in (-Rg, -win, win, Rg):
            cv.create_line(L, Y(v), R, Y(v), fill=pal.MID if abs(v) == win else pal.GRID,
                           dash=(3, 3) if abs(v) == win else ())
            cv.create_text(L - 4, Y(v), text=signed(v, 0), fill=pal.DIM, font=(FONT, 7), anchor="e")
        cv.create_text(L - 4, y0, text="0", fill=pal.DIM, font=(FONT, 7), anchor="e")
        nb = int(max(20, min(120, (R - L) // 5)))               # 시간 구간 수
        edges = np.linspace(0, dur, nb + 1)
        cen = (edges[:-1] + edges[1:]) / 2.0
        half = 1.5 * dur / nb                                   # 각 구간 앞뒤로 조금씩 더 봄(부드럽게)
        def side_mean(mask):
            tt, ee = ts[mask], es[mask]
            out = np.full(nb, np.nan)
            for i, c in enumerate(cen):
                sel = ee[np.abs(tt - c) <= half]
                if len(sel):
                    out[i] = float(sel.mean())
            return out
        inr = np.abs(es) <= win
        slow_in, fast_in = side_mean((es > 0) & inr), side_mean((es < 0) & inr)    # 색칠 = 범위 안 노트끼리 평균
        for m, col in ((slow_in, pal.SLOW_A), (fast_in, pal.FAST_A)):
            for i in range(nb):
                if not np.isnan(m[i]):
                    cv.create_rectangle(X(edges[i]), min(y0, Y(m[i])), X(edges[i + 1]) + 0.5, max(y0, Y(m[i])),
                                        fill=col, outline="")
        cv.create_line(L, y0, R, y0, fill=pal.FG)
        # 선 = 색칠(범위 안 평균)을 따라가다가 튄 노트가 있는 곳에서 그 노트 높이까지 언덕처럼 솟음 (아래쪽도 똑같이)
        gx = np.linspace(0, dur, int(max(100, R - L)))
        sig = max(0.6, dur * 0.012)                              # 언덕 폭 (초)
        def base_on(m):
            ok = ~np.isnan(m)
            if not ok.any():
                return None
            return np.interp(gx, cen[ok], m[ok])
        for m, sgn in ((slow_in, 1), (fast_in, -1)):
            base = base_on(m)
            if base is None:
                base = np.zeros_like(gx)
            line = base.copy()
            # 범위 밖만 솟으면 40 ms(100%)와 43 ms(90%)가 그래프에서 완전히 달라 보임 →
            # 범위의 절반을 넘은 노트부터 서서히 솟게(범위의 90%쯤이면 그 노트 높이까지 다 솟음)
            th0 = 0.5 * float(win)
            for t, e in zip(ts, es):
                if sgn * e <= th0:
                    continue
                wgt = min(1.0, (abs(e) - th0) / (0.4 * float(win)))
                g = np.exp(-((gx - t) / sig) ** 2) * wgt
                hill = base + (e - base) * g
                line = np.maximum(line, hill) if sgn > 0 else np.minimum(line, hill)
            pts_ = []
            for x_, v in zip(gx, line):
                pts_ += [X(x_), Y(v)]
            cv.create_line(*pts_, fill=pal.OKC, width=2, smooth=True)
        # 범위 밖 노트는 점으로 하나하나 찍지 않고 노란 선(언덕)에 반영됨. 세로축 밖으로 간 것만 끝에 작은 삼각형
        out_s = int((es > win).sum())
        out_f = int((es < -win).sum())
        for t, e in zip(ts, es):
            if abs(e) <= Rg:
                continue
            col = pal.LATE if e > 0 else pal.EARLY
            x = X(t)
            y = B if e > 0 else T
            d = -5 if e > 0 else 5
            cv.create_polygon(x - 3, y + d, x + 3, y + d, x, y, fill=col, outline="")
        cv.create_text(L + 4, T + 7, text="빠름", fill=pal.EARLY, font=(FONT, 8, "bold"), anchor="w")
        cv.create_text(L + 4, B - 7, text="느림", fill=pal.LATE, font=(FONT, 8, "bold"), anchor="w")
        for i in range(0, int(dur) + 1, 30 if dur > 90 else 15):
            cv.create_text(X(i), H - 8, text="%d:%02d" % (i // 60, i % 60), fill=pal.DIM, font=(FONT, 7))
        sl, fa = es[es > 0], es[es < 0]
        def avg(a): return signed(a.mean()) if len(a) else "-"
        def far(a, f): return signed(f(a), 0) if len(a) else "-"
        return "%s · 빠름 %s (튄 노트 포함 %s, 최대 %s) · 느림 %s (포함 %s, 최대 %s) · 범위 밖 빠름 %d / 느림 %d" % (
            self._song_label(dur), avg(fa[fa >= -win]), avg(fa), far(fa, np.min),
            avg(sl[sl <= win]), avg(sl), far(sl, np.max), out_f, out_s)

    def _draw_density(self, cv, dur=None):
        """밀도: 초당 지나간 노트 수(막대)와 평균·최고"""
        cv.delete("all")
        W = cv_w(cv)
        H = int(cv["height"])
        d = self.ses.density()
        if d is None:
            return "곡을 치면 초당 노트 수가 보여요"
        import numpy as np
        L, R, T, B = self.GL, W - 8, self._tpad(), H - 16          # 왼쪽 여백 = 곡 흐름과 같게
        mx = max(4.0, float(d.max()))
        top = float(np.ceil(mx / 5.0) * 5)
        n = len(d)
        span = float(dur) if dur else float(n)                 # 가로축 길이(초), 곡 흐름과 맞출 때는 그 길이
        def X(i): return L + min(i, span) / span * (R - L)
        def Y(v): return B - v / top * (B - T)
        for v in np.linspace(0, top, 3):
            cv.create_line(L, Y(v), R, Y(v), fill=pal.BTN)
            cv.create_text(L - 4, Y(v), text="%d" % v, fill=pal.DIM, font=(FONT, 7), anchor="e")
        avg = float(d[d > 0].mean()) if (d > 0).any() else 0.0
        for i, v in enumerate(d):
            if v <= 0:
                continue
            col = pal.LATE if v >= 0.8 * mx else pal.OKC if v >= avg else pal.BAR
            cv.create_rectangle(X(i) + 0.5, Y(v), X(i + 1) - 0.5, B, fill=col, outline="")
        cv.create_line(L, Y(avg), R, Y(avg), fill=pal.FG, dash=(3, 3))
        dur = span
        for i in range(0, int(dur) + 1, 30 if dur > 90 else 15):
            cv.create_text(X(i), H - 8, text="%d:%02d" % (i // 60, i % 60), fill=pal.DIM, font=(FONT, 7))
        pk = int(np.argmax(d))
        return "%s · 평균 %.1f · 최고 %.0f 노트/초 (%d:%02d)" % (self._song_label(dur), avg, mx, pk // 60, pk % 60)

    GRADE_NAMES = ["90%", "80%", "70%", "60%", "50%", "40%", "30%", "20%", "10%", "1%", "BREAK"]

    def _draw_grades(self, win, cv):
        """판정 단계: 게임의 100% 범위를 가운데로, 바깥으로 100% 범위의 0.4배(노멀 16.67ms = 1/60초)마다 한 단계씩
        (게임의 MAX 90%, 80% … 1%, 그 밖은 BREAK). 위 = 빠름, 아래 = 느림. 막대 길이 = 개수(제곱근 눈금).
        예상 점수: 만점 1,000,000을 노트 수로 나눠 판정 %만큼 (1%·BREAK = 0점)."""
        from .analysis import grade_levels, judge_score
        win = self._win100(win)
        cv.delete("all")
        W = cv_w(cv)
        H = int(cv["height"])
        pts, dur = self.ses.flow_points()
        if len(pts) < 10:
            return "곡을 치면 판정 단계별 개수가 보여요"
        import numpy as np
        es = np.array([p[1] for p in pts])
        step = float(win) * 0.4      # 노멀(41.67)이면 1/60초(16.67ms), 하드·맥스는 같은 비율로 줄어듦
        nlv = len(self.GRADE_NAMES)
        lv = grade_levels(es, win)
        sc = judge_score(es, win)
        fast = [int(((lv == k) & (es < 0)).sum()) for k in range(1, nlv + 1)]
        slow = [int(((lv == k) & (es > 0)).sum()) for k in range(1, nlv + 1)]
        center = int((lv == 0).sum())
        far = max([k + 1 for k in range(nlv) if fast[k] or slow[k]] + [3])
        rows = []
        for k in range(far - 1, -1, -1):
            rows.append(("FAST " + self.GRADE_NAMES[k], fast[k], pal.EARLY))
        rows.append(("100%% (±%.2f)" % win, center, pal.OKC))
        for k in range(far):
            rows.append(("SLOW " + self.GRADE_NAMES[k], slow[k], pal.LATE))
        total = max(1, len(es))
        L, R, T, B = 92, W - 70, self._tpad(), H - 4
        rh = (B - T) / len(rows)
        mx = max(r[1] for r in rows) or 1
        def bw(n): return (R - L) * (n / mx) ** 0.5
        for i, (name, n, col) in enumerate(rows):
            y = T + (i + 0.5) * rh
            th = max(2.0, min(12.0, rh * 0.7))
            cv.create_text(L - 6, y, text=name, fill=col if n else pal.DIM, font=(FONT, 7, "bold" if col == pal.OKC else ""),
                           anchor="e")
            if n:
                cv.create_rectangle(L, y - th / 2, L + max(2.0, bw(n)), y + th / 2, fill=col, outline="")
            cv.create_text(L + max(2.0, bw(n)) + 4, y, text="%d (%.1f%%)" % (n, 100.0 * n / total) if n else "0",
                           fill=pal.FG if n else pal.DIM, font=(FONT, 7), anchor="w")
        cv.create_line(L, T, L, B, fill=pal.MID)
        return "%s · 예상 %.2f%% (%s점) · FAST %d · 100%% %d · SLOW %d · 한 단계 %.2fms, 막대 길이는 제곱근 눈금" % (
            self._song_label(dur), sc["rate"], format(sc["score"], ","), sum(fast), center, sum(slow), step)

    def _draw_hist(self, hist, win, cv=None):
        cv = cv or self.cv
        cv.delete("all")
        W = cv_w(cv)
        H = int(cv["height"])
        lo, hi = -100, 100
        if hist is not None:
            lo, hi = float(hist[0][0]), float(hist[0][-1])      # 50% 미만이 나온 곡은 그 오차까지 넓어짐
        def X(v): return 10 + (v - lo) / (hi - lo) * (W - 20)
        cv.create_rectangle(X(-win), 0, X(win), H - 16, fill=pal.IN, outline="")
        w100 = self._win100(win)
        if hi > 100:
            # 넓어진 경우: 게임 50% 경계(100% 범위의 3배)를 점선으로
            for v in (-3 * w100, 3 * w100):
                cv.create_line(X(v), 12, X(v), H - 16, fill="#8a6a3a", dash=(3, 3))
            cv.create_text(X(3 * w100) + 3, 14, text="50%", fill="#b08850", font=(FONT, 7), anchor="w")
        if hist is not None:
            edges, h = hist
            mx = max(1, h.max())
            for i, c in enumerate(h):
                a, b = edges[i], edges[i + 1]
                y = (H - 18) * (1 - c / mx)
                col = pal.EARLY if b <= 0 else pal.LATE if a >= 0 else pal.FG
                if abs(a) >= win or abs(b) > win:
                    col = pal.OFF
                if c and hi > 100 and (b <= -3 * w100 or a >= 3 * w100):
                    # 50% 미만 판정: 몇 개뿐이라 막대가 안 보이므로 최소 높이 + 개수
                    y = min(y, H - 26)
                    cv.create_rectangle(X(a) + 1, y, X(b) - 1, H - 16, fill="#d08a3a", outline="")
                    cv.create_text((X(a) + X(b)) / 2, y - 6, text=str(int(c)), fill="#d08a3a", font=(FONT, 7))
                    continue
                cv.create_rectangle(X(a) + 1, y + 2, X(b) - 1, H - 16, fill=col, outline="")
        for v, col in ((0, pal.FG), (-win, pal.GREEN), (win, pal.GREEN)):
            cv.create_line(X(v), 0, X(v), H - 16, fill=col)
        tk_step = 50 if hi <= 150 else 100
        for v in range(-int(hi) // tk_step * tk_step, int(hi) + 1, tk_step):
            cv.create_text(X(v), H - 8, text=signed(v, 0) if v else "0", fill=pal.DIM, font=(FONT, 8))
        cv.create_text(14, 8, text="빠름", fill=pal.EARLY, font=(FONT, 8), anchor="w")
        cv.create_text(W - 14, 8, text="느림", fill=pal.LATE, font=(FONT, 8), anchor="e")
        return ""


class App(GraphDraw):
    def __init__(self, root, cfg, session, ctrl):
        """ctrl: start_capture(), stop_capture(), calibrate(), preview(), save_cfg()"""
        self.root, self.cfg, self.ses, self.ctrl = root, cfg, session, ctrl
        self.bind_req = None
        self.tut = None                # 튜토리얼 화면 (떠 있을 때만)
        from .update import Updater
        self.upd, self.upd_box, self._upd_seen, self._upd_wait = Updater(cfg), None, None, False
        self.indicator = None          # 게임 위 오버레이 (일반판만)
        self.obs = None                # OBS 브라우저 소스
        from .edition import is_obs, is_personal
        self.obs_edition = is_obs()
        self._restart_job, self._closed = None, False
        self._cfg_last = {}
        self._graph_key = self._graph_ref = None
        self._tree_ref = self._tree_win = None
        self.status = {"fps": 0.0, "speed": 0.0, "proc": 0.0, "skip": 0.0,
                       "keys": "대기", "msg": ""}
        root.title("디맥 판정 분석기" + (" (개인용)" if is_personal() else " (OBS판)" if self.obs_edition else ""))
        look.use(cfg["ui"].get("theme"))
        old = self._join_colors()
        look.notes(cfg["ui"].get("note_colors"))
        look.icon(root)
        look.window(root)
        # OBS판은 기본이 보통 창(게임 위에 강제로 올리지 않음). [설정]의 '분석기 창 항상 위'로 켤 수 있음
        root.attributes("-topmost", bool(cfg["ui"].get("topmost", not self.obs_edition)))
        try:
            root.attributes("-alpha", float(cfg["ui"].get("alpha", 0.92)))
        except Exception:
            pass
        # 창 크기를 고정해서 글자 길이가 바뀔 때마다 창이 늘었다 줄었다 하지 않게 한다
        # 저장된 크기가 화면보다 크면 화면 안에 들어오게 줄임 (아래 버튼이 화면 밖으로 안 나가게)
        geo = cfg["ui"].get("geometry") or "680x880"
        try:
            import re as _re
            m = _re.match(r"(\d+)x(\d+)([+-]-?\d+)?([+-]-?\d+)?", geo)
            sw, sh = int(root.winfo_screenwidth()), int(root.winfo_screenheight())
            w, h = int(m.group(1)), int(m.group(2))
            w, h = min(max(w, 660), max(560, sw - 20)), min(h, max(500, sh - 90))    # 작업 표시줄·제목 표시줄 몫
            x = int(m.group(3).lstrip("+")) if m.group(3) else None
            y = int(m.group(4).lstrip("+")) if m.group(4) else None
            if x is not None and y is not None:
                x = max(0, min(x, sw - w))
                y = max(0, min(y, sh - h - 60))
                geo = "%dx%d+%d+%d" % (w, h, x, y)
            else:
                geo = "%dx%d" % (w, h)
            root.geometry(geo)
        except Exception:
            root.geometry("680x880")
        root.minsize(640, 520)
        try:
            ttk.Style().theme_use("clam")
        except Exception:
            pass
        self._style()
        self._build()
        numeric_only(root)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(4000, self._upd_tick)
        if old:
            self.set_status(msg="리플레이 색과 노트를 찾는 색을 하나로 합쳤어요. 게임에서 사이드·트리거 색을 바꿨다면 [설정]의 [색]에서 게임과 같게 골라 주세요.")
        r = self.upd.result
        if r:
            self.set_status(msg="업데이트하지 못해서 원래 버전 그대로예요. (%s)" % r.get("why", "") if not r.get("ok") else
                            "새 버전이 제대로 안 켜져서 이전 버전 v%s(으)로 되돌렸어요." % r["to"] if r.get("auto") else
                            "이전 버전 v%s(으)로 돌아왔어요." % r["to"] if r.get("back") else "v%s(으)로 업데이트했어요." % r["to"])

    def _style(self):
        """표·고르는 칸·스크롤 막대의 색 (색 조합을 바꾸면 다시 부름)"""
        root, st = self.root, ttk.Style()
        root.configure(bg=pal.BG)
        st.configure("Treeview", background=pal.CARD, fieldbackground=pal.CARD, foreground=pal.FG, font=(FONT, 9), rowheight=22,
                     borderwidth=0, bordercolor=pal.LINE, lightcolor=pal.CARD, darkcolor=pal.CARD)
        st.configure("Treeview.Heading", background=pal.BTN, foreground=pal.FG, font=(FONT, 9, "bold"), relief="flat",
                     bordercolor=pal.LINE, lightcolor=pal.BTN, darkcolor=pal.BTN)
        st.map("Treeview", background=[("selected", pal.BTN_ON)], foreground=[("selected", pal.FG)])
        st.map("Treeview.Heading", background=[("active", pal.BTN_ON)])
        st.configure("TCombobox", fieldbackground=pal.FIELD, background=pal.FIELD, foreground=pal.FG, arrowcolor=pal.DIM, bordercolor=pal.LINE,
                     lightcolor=pal.FIELD, darkcolor=pal.FIELD, padding=4)
        look.scroll_style(st)
        st.map("TCombobox", fieldbackground=[("readonly", pal.FIELD)], foreground=[("readonly", pal.FG)],
               selectbackground=[("readonly", pal.FIELD)], selectforeground=[("readonly", pal.FG)],
               background=[("active", pal.BTN)], arrowcolor=[("active", pal.FG)],
               bordercolor=[("focus", pal.BTN_ON), ("active", pal.BTN_ON)])
        for k, v in (("background", pal.CARD), ("foreground", pal.FG), ("selectBackground", pal.BTN_ON), ("selectForeground", pal.FG),
                     ("font", "{%s} 9" % FONT)):
            root.option_add("*TCombobox*Listbox." + k, v)
        root.option_add("*TCombobox.justify", "center")            # 칸 안의 숫자·글자는 모두 가운데
        root.option_add("*TCombobox*Listbox.justify", "center")
        # 탭 줄은 숨김: 고르기는 왼쪽 메뉴(look.Rail)가 하고, 여기는 화면을 바꿔 끼우는 일만
        st.configure("Dm.TNotebook", background=pal.BG, borderwidth=0, tabmargins=0, bordercolor=pal.BG, lightcolor=pal.BG, darkcolor=pal.BG)
        st.layout("Dm.TNotebook.Tab", [])

    def on_theme(self, name):
        """[화면 색]: 창 안을 새 색으로 다시 만듦 (설정·기록은 그대로). 따로 떠 있는 창은 다음에 열 때부터"""
        if name == pal.name:
            return
        self.cfg["ui"]["theme"] = name
        self.ctrl.save_cfg()
        if self.indicator is not None and self.indicator.moving:
            self.on_ind_move()
        at = self._set_box.cv.yview()[0]
        look.use(name)
        for w in self.root.winfo_children():
            if w.winfo_class() != "Toplevel":
                w.destroy()
        self._cfg_last, self._bar_lbls = {}, []
        self._graph_key = self._graph_ref = self._tree_ref = self._tree_win = self._painted_mode = None
        self._tut_hot = not self.started()
        self._style()
        self._build()
        numeric_only(self.root)
        look.title_bar(self.root)
        self.refresh()
        self.root.update_idletasks()
        self._set_box.cv.yview_moveto(at)

    # ------------------------------------------------------------ 화면 구성
    def _lbl(self, parent, text="", size=10, bold=False, fg=None, bg=None, **kw):
        kw = dict(dict(bd=0, padx=0, pady=2), **kw)
        return tk.Label(parent, text=text, bg=parent["bg"] if bg is None else bg, fg=fg or pal.FG,
                        font=(FONT, size, "bold" if bold else "normal"), **kw)

    _ruler = None

    def _para(self, parent, text="", size=9, bold=False, fg=None, **kw):
        """폭에 맞춰 저절로 줄바꿈되는 글"""
        lb = self._lbl(parent, text, size, bold, fg or pal.DIM, anchor="w", justify="left", width=1, **kw)
        lb.bind("<Configure>", lambda e: (lb.configure(wraplength=max(60, e.width - 4)), self._fit(lb)))
        return lb

    def _hold(self, lb, *samples):
        """들어올 수 있는 긴 글(samples)만큼 자리를 미리 잡아 둠: 글이 바뀌어도 아래 버튼이 밀리지 않게"""
        if getattr(lb, "samples", None) != samples:
            lb.samples = samples
            lb.configure(anchor="nw")
            self._fit(lb)

    def _fit(self, lb):
        sm = getattr(lb, "samples", None)
        if not sm:
            return
        g = self._ruler                                   # 화면에 안 놓는 자: 그 폭에서 몇 줄이 되는지만 잼
        if g is None or not g.winfo_exists():
            g = self._ruler = tk.Label(self.root, bd=0, padx=0, pady=0, justify="left")
        g.configure(font=lb.cget("font"), wraplength=lb.cget("wraplength"), text="가")
        one, n = g.winfo_reqheight(), 1
        for s in sm + (lb.cget("text"),):
            g.configure(text=s)
            n = max(n, round(g.winfo_reqheight() / one))
        if int(lb.cget("height")) != n:
            lb.configure(height=n)

    def _btn(self, parent, text, cmd, bold=False, primary=False):
        return Btn(parent, text, cmd, bg=pal.OKC if primary else pal.BTN, fg=pal.INK if primary else pal.FG,
                   font=(FONT, 9, "bold" if bold or primary else "normal"), padx=14 if primary else 12, pady=5)

    def _mkbar(self, parent, bg, btn_bg, buttons, bold=False):
        """알림 막대: 왼쪽 글 + 오른쪽 버튼들. 반환 (막대, 글 라벨)"""
        fr = tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=bg)
        look.round_card(fr, pal.BG, 7)
        row = tk.Frame(fr, bg=bg)
        row.pack(side="right", anchor="n", padx=6, pady=6)
        for txt, cmd in buttons:
            Btn(row, txt, cmd, bg=btn_bg, activebackground=btn_bg, padx=10, pady=3).pack(side="left", padx=2)
        lb = self._para(fr, "", 9, bold, pal.FG)
        lb.pack(side="left", fill="x", expand=True, padx=(12, 6), pady=9)
        self._bar_lbls = getattr(self, "_bar_lbls", []) + [(lb, row)]
        return fr, lb

    def _card(self, parent, title="", hint="", pad=(5, 5)):
        """둥근 칸 하나: 제목 + 흐린 설명 + 내용. 반환: 내용 넣을 곳"""
        fr = tk.Frame(parent, bg=pal.CARD, highlightthickness=1, highlightbackground=pal.LINE)
        fr.pack(fill="x", padx=2, pady=pad)
        if title:
            self._lbl(fr, title, 11, True, anchor="w").pack(fill="x", padx=18, pady=(14, 0))
        if hint:
            self._para(fr, hint).pack(fill="x", padx=18, pady=(3, 0))
        body = tk.Frame(fr, bg=pal.CARD)
        body.pack(fill="x", padx=18, pady=(10, 16))
        look.round_card(fr, parent["bg"])
        body.card = fr
        return body

    def _spin(self, parent, var, lo, hi, inc, fmt, cmd, width=6):
        sp = tk.Spinbox(parent, from_=lo, to=hi, increment=inc, format=fmt, width=width, textvariable=var, command=cmd,
                        font=(FONT, 10), bg=pal.FIELD, fg=pal.FG, buttonbackground=pal.FIELD, insertbackground=pal.FG, relief="flat",
                        buttonuprelief="flat", buttondownrelief="flat",
                        highlightthickness=1, highlightbackground=pal.LINE, highlightcolor=pal.OKC, justify="center")
        sp.bind("<Return>", lambda e: cmd())
        sp.bind("<FocusOut>", lambda e: cmd())
        return sp

    def _ck(self, parent, text, var, cmd):
        return tk.Checkbutton(parent, text=text, variable=var, command=cmd, **look.toggle_kw(parent))

    def _row(self, parent, name, sub=""):
        """설정 한 줄: 왼쪽 이름(고정 폭), 오른쪽에 칸들"""
        r = tk.Frame(parent, bg=parent["bg"])
        r.pack(fill="x", pady=4)
        self._lbl(r, name, 10, width=20, anchor="w").pack(side="left")
        if sub:
            self._lbl(r, sub, 9, fg=pal.DIM).pack(side="right")
        return r

    def _build(self):
        r = self.root
        look.safe_spin(r)
        # ---- 왼쪽 메뉴
        self.TAB_NAMES = ("판정선", "판정·영점", "그래프", "오답노트·기록", "설정")
        self.rail = look.Rail(r, tuple(zip("\ue81d\ue9e9\ue9d2\ue82d\ue713", self.TAB_NAMES)),
                              lambda i: self.nb.select(self._tabs[i]))
        self.rail.pack(side="left", fill="y")
        # ---- 맨 아래: 알림 글 (있을 때만 보임)
        self.foot = tk.Frame(r, bg=pal.FOOT)
        self.foot.pack(side="bottom", fill="x")
        tk.Frame(self.foot, bg=pal.FOOT, height=1).pack(fill="x")        # 글이 사라지면 높이가 줄어들게
        self.lbl_msg = self._para(self.foot, "", 9)

        # ---- 맨 위: 화면 이름 + 상태 한 줄 (점 색 = 초록 잘 됨 / 노랑 살펴볼 것 / 회색 아직)
        top = tk.Frame(r, bg=pal.BG)
        top.pack(fill="x", padx=16, pady=(12, 0))
        self.lbl_page = self._lbl(top, "", 17, True, anchor="w")
        self.lbl_page.pack(side="left")
        self.upd_box = None
        self.btn_upd = Btn(top, "\uea8f", self.on_upd, font=(look.ICONS, 12), padx=8, pady=6, bg=pal.BG)       # 종 그림
        self.btn_upd.pack(side="right", padx=(6, 0))
        self.upd_dot = tk.Canvas(self.btn_upd, width=9, height=9, bg=pal.BG, highlightthickness=0, bd=0, cursor="hand2")
        self.upd_dot.create_oval(0, 0, 8, 8, fill="#ff4d4f", outline="#ff4d4f")
        self.upd_dot.bind("<ButtonRelease-1>", lambda e: self.on_upd())
        self.btn_tut = self._btn(top, "튜토리얼 보기", self.on_tutorial, primary=not self.started())
        self.btn_tut.pack(side="right")
        self._upd_seen = None
        self._upd_paint()
        ln = tk.Frame(r, bg=pal.BG)
        ln.pack(fill="x", padx=16, pady=(1, 8))
        self.lbl_dot = self._lbl(ln, "●", 9, fg=pal.OFF)
        self.lbl_dot.pack(side="left")
        self.lbl_status = self._lbl(ln, "", 9, fg=pal.DIM, anchor="w", width=1)
        self.lbl_status.pack(side="left", fill="x", expand=True, padx=(4, 0))
        # ---- 버튼 고르기 + [초기화] [일시정지]
        ln = tk.Frame(r, bg=pal.BG)
        ln.pack(fill="x", padx=16, pady=(0, 6))
        seg = tk.Frame(ln, bg=pal.CARD, highlightthickness=1, highlightbackground=pal.LINE)
        seg.pack(side="left")
        self._seg = seg
        look.round_card(seg, pal.BG, 8)          # 버튼보다 먼저 (귀퉁이 그림이 버튼을 덮지 않게)
        self.mode_btns = {}
        for val, txt in (("4B", "4B"), ("5B", "5B"), ("6B", "6B"), ("8B", "8B"), ("auto", "자동")):
            b = Btn(seg, txt, lambda v=val: self.on_mode(v), width=3, font=(FONT, 10, "bold"), padx=11, pady=3)
            b.pack(side="left", padx=3, pady=3)
            self.mode_btns[val] = b
        self.btn_pause = self._btn(ln, "일시정지", self.on_pause)
        self.btn_pause.configure(width=8)
        self.btn_pause.pack(side="right", padx=(6, 0))
        self._btn(ln, "초기화", self.on_reset).pack(side="right")
        self._paint_mode()

        # ---- 처음 설정이 얼마나 됐는지 (다 되거나 [숨기기]를 누르면 안 보임)
        self.chk, self.lbl_chk = self._mkbar(r, pal.OK_BG, pal.OK_BTN, (("이어서 하기", self.on_chk_go),
                                                                      ("숨기기", self.on_chk_hide)), True)
        self._chk_on = False

        # ---- 알림 막대 자리 (키 확인 · 영점 조절 중 · 영점 보정 추천): 어느 탭에서든 보임
        self._alertbox = tk.Frame(r, bg=pal.BG)
        self._alertbox.pack(fill="x")
        tk.Frame(self._alertbox, bg=pal.BG, height=1).pack(fill="x")     # 막대가 다 사라져도 높이가 줄어들게
        self._sumbox = self._alertbox
        ab = self._alertbox
        self.kbar, self.lbl_kbar = self._mkbar(ab, pal.BAD_BG, pal.BAD_BTN,
                                               (("닫기", self.on_kfix_close), ("키 설정 열기", self.on_keys),
                                                ("이 키로 바꾸기", self.on_kfix)), True)
        self._kfix_btn = self._bar_lbls[-1][1].winfo_children()[-1]      # 무슨 키인지 알 때만 보임
        self._kbar_on = False
        self.zbar, self.lbl_zbar = self._mkbar(ab, pal.INFO_BG, pal.INFO_BTN,
                                               (("보정 적용", self.on_zero_apply), ("그만두기", self.on_zero_run)), True)
        self._zapply_btn, self._zstop_btn = self._bar_lbls[-1][1].winfo_children()
        self._zbar_on = False
        self.banner, self.lbl_banner = self._mkbar(ab, pal.WARN_BG, pal.WARN_BTN,
                                                   (("보정 적용", self.on_apply_suggest), ("무시", self.on_dismiss)), True)
        self.lbl_banner.configure(fg=pal.WARN)
        self._banner_on = False

        # ---- 탭: 기능별로 나눠서 한 번에 하나만 (나만의 판정선은 맨 앞)
        self.nb = ttk.Notebook(r, style="Dm.TNotebook", takefocus=0)
        self.nb.pack(fill="both", expand=True, padx=(14, 12), pady=(0, 6))
        tabs, bodies = [], []
        for name in self.TAB_NAMES:
            fr = tk.Frame(self.nb, bg=pal.BG)
            self.nb.add(fr, text=name)
            tabs.append(fr)
            bodies.append(fr if name in ("그래프", "설정") else ScrollBox(fr).body)      # 창이 짧으면 휠로 내려 볼 수 있게
        t_line, t_judge, t_graph, t_rec, t_set = bodies
        self._vars()
        self._build_line(t_line)
        self._build_graph(t_graph)
        self._build_judge(t_judge)
        self._build_rec(t_rec)
        self._build_set(t_set)

        # 마지막에 보던 탭으로 열기 (영역 보정 전이면 [판정선]: 시작하는 곳 안내가 거기 있음)
        try:
            tn = self.cfg["ui"].get("tab_name")
            if tn is None and "tab" in self.cfg["ui"]:      # 예전 설정: 이름 없이 번호만 있던 때의 탭 순서
                tn = ("그래프", "판정·영점", "인디케이터", "오답노트·기록", "설정")[int(self.cfg["ui"]["tab"])]
            if tn in self.SET_PAGES:                        # 예전에 따로 있던 탭 → [설정] 안
                self._show_set(tn)
                tn = "설정"
            ti = self.TAB_NAMES.index(tn) if tn in self.TAB_NAMES else 0
            if not self.cfg.get("geometry"):
                ti = 0
            if 0 <= ti < len(tabs):
                self.nb.select(tabs[ti])
        except Exception:
            pass
        self._tabs = tabs
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.on_tab())
        self._show_page(tabs.index(self.root.nametowidget(self.nb.select())))
        self.apply_detail()

    MS_LABELS = {"off": "표기 안 함", "all": "모든 노트 (FAST/SLOW 범위 밖은 색으로)",
                 "up": "모든 노트 (한 단계 위 판정 밖은 색으로)",
                 "fs": "FAST/SLOW 범위를 벗어났을 때만", "win": "100% 범위를 벗어났을 때만"}

    def _vars(self):
        """여러 탭에서 같이 쓰는 설정 값 (한 곳에서 바꾸면 다른 곳도 같이 바뀜)"""
        from .ind_state import modes_of
        c = self.cfg
        self.var_judge = tk.IntVar(value=int(c.get("judge_setting_ms", 0)))
        self.var_out = tk.IntVar(value=int(c.get("output_setting_ms", 0)))
        self.var_win = tk.DoubleVar(value=float(c.get("window_ms", 41.6)))
        self.var_fs = tk.DoubleVar(value=float(c.get("fs_ms", 41.6) or 41.6))
        self.var_calib = tk.DoubleVar(value=float(c.get("calib_ms", 0.0)))
        self.var_measure = tk.StringVar(value=c.get("measure", "eye"))
        self.var_imm = tk.StringVar(value=self.MS_LABELS[modes_of(c.get("indicator", {}))[1]])      # 인디케이터 ms 숫자

    def _ms_box(self, r):
        """인디케이터 ms 숫자 고르는 칸 ([판정·영점]과 [인디케이터]에 같은 것)"""
        cb = ttk.Combobox(r, textvariable=self.var_imm, values=list(self.MS_LABELS.values()), state="readonly", width=34, font=(FONT, 9))
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_indicator())

    def _paint_judge(self):
        """[판정선]의 노멀·하드·맥스 버튼: 지금 100% 범위와 같은 것만 노랑 (직접 넣은 숫자면 아무것도 안 켜짐)"""
        try:
            v = float(self.var_win.get())
        except (tk.TclError, ValueError):            # 숫자를 고쳐 쓰는 중
            return
        now = self._fs_preset_name(v)
        for n, b in self.judge_btns.items():
            on = n == now
            b.configure(bg=pal.OKC if on else pal.BTN, fg=pal.INK if on else pal.FG)
        self._cfg(self.lbl_judge, text="100%% 범위 ±%.2f ms%s" % (v, "" if now in self.judge_btns else " (사용자 설정)"))

    def on_judge_btn(self, name):
        """판정 종류를 한 번에: 100% 범위와 FAST/SLOW 범위를 같이 바꿈 (사용자가 정함, 12-25). 따로 두려면 [판정·영점]에서"""
        for v in (self.var_win, self.var_fs):
            v.set(dict(self._fs_presets())[name])
        self.on_settings()

    # ===== 탭: 나만의 판정선 · 추천과 맞추기 · 이번 곡 (한 판 치고 볼 것과 바꿀 것을 한 화면에)
    def _build_line(self, t):
        self.hello = self._card(t, "처음이세요?", "게임 준비부터 영점까지 하나씩 같이 해요. 중간에 꺼도 다음에 이어서 할 수 있어요.").card
        self._btn(self.hello, "튜토리얼 보기", self.on_tutorial, primary=True).pack(anchor="w", padx=14, pady=(0, 14))
        self._hello_on = True

        b = self._card(t)
        self._hero = b.card
        h = tk.Frame(b, bg=pal.CARD)
        h.pack(fill="x")
        self._lbl(h, "나만의 판정선", 10, True, pal.DIM).pack(side="left")
        self.lbl_zero = self._lbl(h, "", 9, fg=pal.DIM)
        self.lbl_zero.pack(side="right")
        h = tk.Frame(b, bg=pal.CARD)
        h.pack(fill="x")
        self.lbl_line = self._lbl(h, "", 30, True, anchor="w")
        self.lbl_line.pack(side="left")
        self.lbl_side = self._lbl(h, "", 12, True, anchor="w")
        self.lbl_side.pack(side="left", padx=(10, 0), anchor="s", pady=(0, 11))
        self.lbl_spread = self._lbl(h, "", 11, fg=pal.FG, anchor="e")
        self.lbl_spread.pack(side="right", anchor="s", pady=(0, 11))
        self.cv_line = tk.Canvas(b, height=44, width=200, bg=pal.CARD, highlightthickness=0)
        self.cv_line.pack(fill="x", pady=(2, 0))
        self.cv_line.bind("<Configure>", lambda e: self._draw_line())
        h = tk.Frame(b, bg=pal.CARD)
        h.pack(fill="x", pady=(8, 0))
        self._judgerow = h
        self._lbl(h, "게임 판정", 10).pack(side="left", padx=(0, 10))
        self.judge_btns = {}
        for n, _ in self._fs_presets():
            self.judge_btns[n] = x = self._btn(h, n.split()[0], lambda n=n: self.on_judge_btn(n), bold=True)
            x.pack(side="left", padx=(0, 6))
        self.lbl_judge = self._lbl(h, "", 9, fg=pal.DIM)
        self.lbl_judge.pack(side="right")
        self.var_win.trace_add("write", lambda *a: self._paint_judge())      # 어디서 바뀌어도(칸, 프리셋, 래더 판정 띠) 같이 바뀜
        self._paint_judge()
        self._line_v = None
        self.lbl_big = {}
        self._build_adjust(t)

        b = self._card(t)
        h = tk.Frame(b, bg=pal.CARD)
        h.pack(fill="x")
        self._lbl(h, "이번 곡", 10, True, pal.DIM).pack(side="left")
        self.lbl_in = self._lbl(h, "", 9, fg=pal.DIM)
        self.lbl_in.pack(side="right")
        g = tk.Frame(b, bg=pal.CARD)
        g.pack(fill="x", pady=(2, 0))
        for i, (k, name, col) in enumerate((("fast", "FAST", pal.EARLY), ("slow", "SLOW", pal.LATE), ("rate", "예상 정확도", pal.FG))):
            g.columnconfigure(i, weight=1, uniform="a")
            c = tk.Frame(g, bg=pal.CARD)
            c.grid(row=0, column=i, sticky="w")
            v = self._lbl(c, "-", 22, True, col, anchor="w")
            v.pack(anchor="w")
            n = self._lbl(c, name, 9, fg=pal.DIM, anchor="w")
            n.pack(anchor="w")
            self.lbl_big[k], self.lbl_big[k + "_n"] = v, n
        self.lbl_trust = self._para(b, "", 9, fg=pal.FG)        # 믿음 정도: 게임 결과와 얼마나 같은지

        # 곡 끝 한 줄 분석 (결과 화면을 읽은 뒤에만 바뀜)
        self._advcard = self._card(t, "이번 곡 한 줄 분석")
        self.lbl_adv = self._para(self._advcard, "", 11, fg=pal.FG)
        self.lbl_adv.pack(fill="x")
        self._advcard.card.pack_forget()
        self._adv_on = False

        self._morecard = self._card(t)
        f = WrapFrame(self._morecard, bg=pal.CARD)
        f.pack(fill="x")
        f.add(self._btn(f, "오답노트 열기", self.on_coach), 0, 6)
        f.add(self._btn(f, "방금 친 곡 리플레이", self.on_replay), 0, 6)
        self.lbl_margin = self._para(self._morecard, "")
        self.lbl_margin.pack(fill="x", pady=(8, 0))
        self.lbl_sync = self._para(self._morecard, "")
        self.lbl_sync.pack(fill="x")

    def _build_adjust(self, t):
        """추천 + 바로 바꾸는 칸 (값은 [판정·영점]의 칸과 같은 것)"""
        b = self._card(t)
        h = tk.Frame(b, bg=pal.CARD)
        h.pack(fill="x")
        self._reccard = b
        self.lbl_rec_t = self._lbl(h, "추천 판정 타이밍", 10, True, pal.DIM)
        self.lbl_rec_t.pack(side="left")
        self.lbl_now = self._lbl(h, "", 9, fg=pal.DIM)
        self.lbl_now.pack(side="right")
        g = tk.Frame(b, bg=pal.CARD)
        g.pack(fill="x", pady=(2, 0))
        for i, (k, name) in enumerate((("song", "이 곡만 보면"), ("all", "모은 기록 전체"))):
            g.columnconfigure(i, weight=1, uniform="b")
            c = tk.Frame(g, bg=pal.CARD)
            c.grid(row=0, column=i, sticky="w")
            v = self._lbl(c, "-", 22, True, pal.OKC, anchor="w")
            v.pack(anchor="w")
            n = self._lbl(c, name, 9, fg=pal.DIM, anchor="w")
            n.pack(anchor="w")
            self.lbl_big["rec_" + k], self.lbl_big["rec_%s_n" % k] = v, n
        self.lbl_rec = self._para(b, "", 9, fg=pal.FG)
        self.lbl_rec.pack(fill="x", pady=(6, 0))
        self._ear = tk.Frame(b, bg=pal.CARD)             # 귀판정으로 재는 중일 때만
        self._btn(self._ear, "눈판정으로 바꾸기", self.on_eye).pack(side="right", anchor="n", padx=(10, 0))
        self._para(self._ear, "지금은 귀판정으로 재고 있어요. 노트를 보지 않고 소리에만 맞춰 친 판만 맞아요. "
                              "평소처럼 노트를 보고 쳤다면 눈판정으로 바꿔 주세요.", fg=pal.WARN).pack(side="left", fill="x", expand=True)
        self._ear_on = False
        self._adj = tk.Frame(b, bg=pal.CARD)
        self._adj.pack(fill="x", pady=(10, 0))
        tk.Frame(self._adj, bg=pal.LINE, height=1).pack(fill="x", pady=(0, 6))
        r = self._row(self._adj, "판정 타이밍")
        self._spin(r, self.var_judge, -150, 150, 1, "%.0f", self.on_settings).pack(side="left")
        self.btn_rec = self._btn(self._adj, "추천값 넣기", self.on_apply_rec, primary=True)
        self._rec_v = None                                # (칸, 추천값): 바꿀 것이 있을 때만
        self._rec_row = {"judge": r}
        def strut(row): tk.Frame(row, bg=pal.CARD, width=1, height=self.btn_rec.winfo_reqheight()).pack(side="left")
        strut(r)                                          # 추천 버튼이 사라져도 줄 높이가 그대로이게
        self._r_out2 = self._rec_row["out"] = r = self._row(self._adj, "출력 타이밍")
        self._spin(r, self.var_out, -150, 150, 1, "%.0f", self.on_settings).pack(side="left")
        strut(r)
        self._r_cal2 = r = self._row(self._adj, "영점 보정 ms")
        self.sp_calib2 = self._spin(r, self.var_calib, -40, 40, 0.5, "%.1f", self.on_calib_manual)
        self.sp_calib2.pack(side="left")
        self.btn_zrun2 = self._btn(r, "영점 조절하기", self.on_zero_run)
        self.btn_zrun2.configure(width=16)
        self.btn_zrun2.pack(side="left", padx=(10, 0))
        self._para(self._adj, "판정·출력 타이밍은 게임 설정 화면의 숫자와 늘 같아야 해요. 한쪽을 바꾸면 다른 쪽도 바꿔 주세요.").pack(fill="x", pady=(4, 0))

    def on_eye(self):
        self.var_measure.set("eye")
        self.on_settings()

    def on_apply_rec(self):
        """[추천값 넣기]: 디맥냥이 칸에만 넣음. 게임 설정은 사람이 같은 숫자로 바꿔야 함"""
        if self._rec_v is None:
            return
        k, v = self._rec_v
        (self.var_judge if k == "judge" else self.var_out).set(v)
        self.on_settings()
        self.set_status(msg="디맥냥이의 %s 타이밍을 %+d로 바꿨어요. 게임 설정에서도 똑같이 %+d로 바꿔 주세요." % (
            "판정" if k == "judge" else "출력", v, v))

    def _show_rec(self, rec):
        """추천을 넣는 버튼과 귀판정 알림 (바뀔 때만 다시 놓음)"""
        if rec != self._rec_v:
            self._rec_v = rec
            self.btn_rec.pack_forget()
            if rec is not None:
                self.btn_rec.configure(text="추천값 %+d 넣기" % rec[1])
                self.btn_rec.pack(in_=self._rec_row[rec[0]], side="left", padx=(10, 0))
                self.btn_rec.lift()
        ear = self.cfg.get("measure", "eye") == "ear"
        if ear != self._ear_on:
            self._ear_on = ear
            if ear:
                self._ear.pack(fill="x", pady=(8, 0), before=self._adj)
            else:
                self._ear.pack_forget()
            self.apply_detail()

    def _draw_line(self):
        """판정선 그림: 가운데 = 딱 맞음, 초록 띠 = 100% 범위, 노란 점 = 내 평균, 옅은 노랑 = 흔들림"""
        cv, v = self.cv_line, self._line_v
        cv.delete("all")
        W = cv.winfo_width()
        if W < 50:
            return
        win = float(self.cfg.get("window_ms", 125.0 / 3.0))
        R, y = win * 1.5, 16
        def X(ms): return 4 + (max(-R, min(R, ms)) + R) / (2 * R) * (W - 8)
        cv.create_rectangle(X(-R), y - 4, X(R), y + 4, fill=pal.TRACK, outline="")
        cv.create_rectangle(X(-win), y - 4, X(win), y + 4, fill=pal.BAND, outline="")
        if v:
            mj, sd = v
            cv.create_rectangle(X(mj - sd), y - 4, X(mj + sd), y + 4, fill=pal.SPREAD, outline="")
        cv.create_line(X(0), y - 10, X(0), y + 10, fill=pal.FG, width=2)
        if v:
            cv.create_oval(X(v[0]) - 7, y - 7, X(v[0]) + 7, y + 7, fill=pal.OKC, outline=pal.CARD, width=2)
        for ms, tx in ((-win, "+%.0f" % win), (0, "0"), (win, "−%.0f" % win)):
            cv.create_text(X(ms), y + 20, text=tx, fill=pal.DIM, font=(FONT, 8))
        cv.create_text(4, y + 20, text="빠름", fill=pal.EARLY, font=(FONT, 8), anchor="w")
        cv.create_text(W - 4, y + 20, text="느림", fill=pal.LATE, font=(FONT, 8), anchor="e")

    # ===== 탭: 그래프
    def _build_graph(self, t_graph):
        gb = tk.Frame(t_graph, bg=pal.BG)
        self._t_graph = t_graph
        gb.pack(side="bottom", fill="x", padx=4, pady=(2, 6))
        self._btn(gb, "기록 불러오기", self.on_load).pack(side="left", padx=(2, 4))
        self._btn(gb, "CSV 저장", self.on_csv).pack(side="left")
        gsel = tk.Frame(t_graph, bg=pal.BG)
        gsel.pack(fill="x", padx=6, pady=(10, 2))
        self.graph_names = GRAPH_NAMES
        gsv = self.cfg.get("graph", self.graph_names[0])
        if str(gsv).startswith("전체 보기"):
            gsv = self.graph_names[4]
        self.graph_var = tk.StringVar(value=gsv)
        if self.graph_var.get() not in self.graph_names:
            self.graph_var.set(self.graph_names[0])
        self.cb_graph = ttk.Combobox(gsel, textvariable=self.graph_var, values=self.graph_names,
                                     state="readonly", width=46, font=(FONT, 9))
        self.cb_graph.pack(side="left")
        self.cb_graph.bind("<<ComboboxSelected>>", lambda e: self.on_graph())
        # 그래프 설명은 콤보 아래 줄에, 높이 2줄 고정 (옆으로 길어지거나 위아래로 들썩이지 않게)
        self.lbl_graph = self._para(t_graph, "", 9, height=2)
        self.lbl_graph.configure(anchor="nw")
        self.lbl_graph.pack(fill="x", padx=8)
        self.cv = tk.Canvas(t_graph, width=420, height=130, bg=pal.FIELD, highlightthickness=0)
        self.cv.pack(padx=6, pady=2, fill="x")
        # '전체 보기'용 그래프 2개 (평소엔 숨김)
        self.cv2 = tk.Canvas(t_graph, width=420, height=130, bg=pal.FIELD, highlightthickness=0)
        # 곡 흐름 아래 패턴 띠 (곡이 끝나고 오답노트 분석이 나오면 보임)
        self.cv_pat = tk.Canvas(t_graph, width=420, height=40, bg=pal.FIELD, highlightthickness=0)
        self._pat_shown = False
        self._all_view = False
        cols = ("n", "mean", "std", "fast", "slow", "in", "etc")
        self.tree = ttk.Treeview(t_graph, columns=cols, height=5)     # 창이 짧으면 표가 먼저 줄어듦
        self.tree.heading("#0", text="구분")
        for c, t, w in zip(cols, ("개수", "평균", "흔들림", "FAST", "SLOW", "100%", "놓침/채터"),
                           (42, 52, 52, 44, 44, 52, 62)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="e")
        self.tree.column("#0", width=120)
        self.tree.pack(fill="both", expand=True, padx=6, pady=4)

    # ===== 탭: 판정·영점
    def _build_judge(self, t):
        from .session import GAME_MODES
        b = self._card(t, "게임 설정과 똑같이", "게임 설정 화면의 숫자를 그대로 넣어요. 게임에서 바꾸면 여기도 같이 바꿔 주세요.")
        r = self._row(b, "판정 타이밍")
        self._spin(r, self.var_judge, -150, 150, 1, "%.0f", self.on_settings).pack(side="left")
        self._r_out = self._row(b, "출력 타이밍")
        self._spin(self._r_out, self.var_out, -150, 150, 1, "%.0f", self.on_settings).pack(side="left")
        self._r_win = self._row(b, "100% 범위 ±")
        self._r_fs = self._row(b, "FAST/SLOW 범위 ±")
        names = [n for n, _ in self._fs_presets()] + ["사용자 설정"]
        for rr, var, key in ((self._r_win, self.var_win, "winp"), (self._r_fs, self.var_fs, "fsp")):
            self._spin(rr, var, 5 if key == "winp" else 1, 100, 0.01, "%.2f", self.on_settings).pack(side="left")
            pv = tk.StringVar(value=self._fs_preset_name(float(var.get())))
            setattr(self, "var_" + key, pv)
            cb = ttk.Combobox(rr, textvariable=pv, state="readonly", width=11, font=(FONT, 9), values=names)
            cb.pack(side="left", padx=(8, 0))
            cb.bind("<<ComboboxSelected>>", lambda e, pv=pv, var=var: self.on_fs_preset(pv, var))

        b = self._card(t, "인디케이터 ms 숫자", "친 노트가 몇 ms 빨랐는지·늦었는지 인디케이터에 숫자로 보여줘요. [설정] → [인디케이터]의 칸과 같은 값이에요.")
        self._ms_box(self._row(b, "ms 숫자"))

        b = self._card(t, "영점", "게임과 디맥냥이 사이의 오차를 맞추는 값이에요. [보정 적용]을 눌러야만 바뀌어요.")
        r = self._row(b, "영점 보정 ms")
        self.sp_calib = self._spin(r, self.var_calib, -40, 40, 0.5, "%.1f", self.on_calib_manual)
        self.sp_calib.pack(side="left")
        self.lbl_zero2 = self._lbl(r, "", 9, fg=pal.DIM)
        self.lbl_zero2.pack(side="left", padx=10)
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x", pady=(6, 0))
        self.btn_zrun = self._btn(f, "영점 조절하기", self.on_zero_run, primary=True)
        self.btn_zrun.configure(width=16)          # '영점 조절 그만두기'로 바뀌어도 옆 버튼과 안 겹치게 폭 고정
        f.add(self.btn_zrun, 0, 6)
        f.add(self._btn(f, "모은 곡 보기", self.on_game_calib), 0, 6)
        f.add(self._btn(f, "영점이란?", self.on_zero_help), 0, 6)
        self._advin = tk.Frame(b, bg=pal.CARD)          # 자세히 보기에서만
        self._advin.pack(fill="x", pady=(8, 0))
        fb = WrapFrame(self._advin, bg=pal.CARD)
        fb.pack(fill="x")
        fb.add(self._lbl(fb, "버튼별로 따로", 10), 0, 8)
        self.var_split = {}
        sp_ = self.cfg.get("calib_split") or {}
        for m in ("4B", "5B", "6B", "8B"):
            v = tk.IntVar(value=1 if sp_.get(m) else 0)
            self.var_split[m] = v
            fb.add(self._ck(fb, m, v, lambda m=m: self.on_calib_split(m)), 0, 4)
        self.lbl_calib_src = self._para(self._advin, "")
        self.lbl_calib_src.pack(fill="x")
        self._hold(self.lbl_calib_src, "지금 공통 영점 사용 · 공통 +10.0 / 4B +10.0 / 5B +10.0 / 6B +10.0 / 8B +10.0")

        b = self._card(t, "재는 방법과 저장", "숫자는 모두 지금 설정 기준 ms예요. + = 빠르게(FAST), − = 늦게(SLOW)")
        self._r_meas = self._row(b, "측정")
        for txt, val in (("눈판정 (소리 끔)", "eye"), ("귀판정", "ear")):
            tk.Radiobutton(self._r_meas, text=txt, value=val, variable=self.var_measure, command=self.on_settings,
                           **look.toggle_kw(self._r_meas, True)).pack(side="left", padx=(0, 8))
        self._r_pre = r = self._row(b, "설정 묶음")
        self.var_preset = tk.IntVar(value=1 if self.cfg.get("preset_on") else 0)
        for txt, val in (("하나로", 0), ("게임 모드마다 따로", 1)):
            tk.Radiobutton(r, text=txt, value=val, variable=self.var_preset, command=self.on_preset,
                           **look.toggle_kw(r, True)).pack(side="left", padx=(0, 8))
        self.f_gmode = tk.Frame(r, bg=pal.CARD)          # 하나로 써도 늘 보임 (숨기면 어디 갔는지 못 찾음)
        self.var_gmode = tk.StringVar(value=self.cfg.get("game_mode", GAME_MODES[0]))
        cgm = ttk.Combobox(self.f_gmode, textvariable=self.var_gmode, values=GAME_MODES, state="readonly", width=11,
                           font=(FONT, 9))
        cgm.pack(side="left")
        cgm.bind("<<ComboboxSelected>>", lambda e: self.on_gmode())
        self.f_gmode.pack(side="left")
        self.var_detail = tk.IntVar(value=1 if self.cfg.get("detail_view") else 0)
        self._ck(b, "자세히 보기 (출력 타이밍 · FAST/SLOW 범위 · 버튼별 영점 · 귀판정)", self.var_detail,
                 self.on_detail).pack(anchor="w", pady=(6, 0))

    # ===== [설정] 안: 인디케이터
    def _build_ind(self, t):
        io = self.cfg.get("indicator", {})
        self.var_ind = tk.IntVar(value=1 if io.get("enabled", True) else 0)
        self.var_in = tk.DoubleVar(value=float(io.get("seconds", 3.0)))
        self.var_fl = tk.DoubleVar(value=float(io.get("flash_sec", 1.5)))
        self.var_its = tk.IntVar(value=int(round(float(io.get("text_scale", 1.0)) * 100)))
        if not self.obs_edition:
            b = self._card(t, "기어 위 인디케이터", "친 노트가 얼마나 빨랐는지·늦었는지 게임 위에 바로 보여줘요.")
            self._indcard = b
            f3 = WrapFrame(b, bg=pal.CARD)
            f3.pack(fill="x")
            f3.add(self._ck(f3, "켜기", self.var_ind, self.on_indicator), 0, 10)
            self.btn_move = self._btn(f3, "인디케이터 이동", self.on_ind_move)
            self.btn_move.configure(width=13)
            f3.add(self.btn_move, 0, 6)
            f3.add(self._btn(f3, "위치 초기화", lambda: self.indicator and self.indicator.reset_position()), 0, 6)
            f3.add(self._btn(f3, "폭 초기화", lambda: self.indicator and self.indicator.reset_width()), 0, 6)
        else:
            self.btn_move = self._btn(t, "인디케이터 이동", self.on_ind_move)
        # 모양
        from .ind_state import modes_of
        fm = modes_of(io)[0]
        self.FS_LABELS = {"off": "표기 안 함", "fs": "FAST/SLOW 범위를 벗어났을 때", "win": "100% 범위를 벗어났을 때"}
        self.FADE_LABELS = {"weak": "약하게", "mid": "보통", "strong": "강하게 (최근 것만 진하게)"}
        self.TFADE_LABELS = {"end": "끝에서만 (마지막 30%)", "mid": "보통 (40%부터 서서히)", "linear": "뜨자마자 서서히"}
        self.var_ifm = tk.StringVar(value=self.FS_LABELS[fm])
        self.var_ifade = tk.StringVar(value=self.FADE_LABELS.get(io.get("fade", "weak"), "약하게"))
        self.var_itfade = tk.StringVar(value=self.TFADE_LABELS.get(io.get("text_fade", "end"), "끝에서만 (마지막 30%)"))
        self.var_ibar = tk.IntVar(value=1 if io.get("bar", True) else 0)
        self.var_iswap = tk.IntVar(value=1 if io.get("swap_colors", False) else 0)
        b = self._card(t, "모양")
        if self.obs_edition:
            self._indcard = b
        for txt, var, lo, hi, inc, fmt in (("선이 남는 시간 (초)", self.var_in, 0.5, 10, 0.5, "%.1f"),
                                           ("글자가 남는 시간 (초)", self.var_fl, 0.3, 5, 0.1, "%.1f"),
                                           ("글자 크기 %", self.var_its, 50, 250, 10, "%.0f")):
            self._spin(self._row(b, txt), var, lo, hi, inc, fmt, self.on_indicator, 5).pack(side="left")
        for txt, var, labels in (("FAST/SLOW 글자", self.var_ifm, self.FS_LABELS), ("ms 숫자", None, None),
                                 ("선 연해짐", self.var_ifade, self.FADE_LABELS),
                                 ("글자 연해짐", self.var_itfade, self.TFADE_LABELS)):
            if var is None:
                self._ms_box(self._row(b, txt))
                continue
            cbx = ttk.Combobox(self._row(b, txt), textvariable=var, values=list(labels.values()), state="readonly",
                               width=34, font=(FONT, 9))
            cbx.pack(side="left")
            cbx.bind("<<ComboboxSelected>>", lambda e: self.on_indicator())
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x", pady=(4, 0))
        f.add(self._ck(f, "인디케이터 막대 사용", self.var_ibar, self.on_indicator), 0, 10)
        f.add(self._ck(f, "FAST/SLOW 색 반대로", self.var_iswap, self.on_indicator), 0, 4)
        # OBS 브라우저 소스 (방송·녹화 화면에만 보임). 일반판은 기본 꺼짐, OBS판은 기본 켜짐
        from .obs_server import obs_opts, obs_scale
        b = self._card(t, "OBS 인디케이터", "방송·녹화 화면에 보이게 해요. OBS → 소스 추가 → 브라우저 → 주소 붙여넣기. "
                                        "크기는 OBS에서 늘리지 말고 아래 '크기 %'로 바꿔 주세요.")
        self.var_obs = tk.IntVar(value=1 if obs_opts(self.cfg)["enabled"] else 0)
        self.var_obss = tk.IntVar(value=int(round(obs_scale(self.cfg) * 100)))
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        f.add(self._ck(f, "켜기", self.var_obs, self.on_obs), 0, 10)
        pf = tk.Frame(f, bg=pal.CARD)
        self._lbl(pf, "크기 %", 10).pack(side="left")
        self._spin(pf, self.var_obss, 50, 400, 10, "%.0f", self.on_obs, 5).pack(side="left", padx=(6, 0))
        f.add(pf, 0, 10)
        f.add(self._btn(f, "주소 복사", self.on_obs_copy), 0, 6)
        f.add(self._btn(f, "브라우저로 보기", self.on_obs_open), 0, 6)
        self.lbl_range = self._para(b, "")
        self.lbl_range.pack(fill="x", pady=(8, 0))

    # ===== 탭: 오답노트·기록
    def _build_rec(self, t):
        b = self._card(t, "오답노트", "친 곡에서 어디서 밀리고 당겼는지 박자·패턴별로 짚어줘요.")
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        k = self._btn(f, "오답노트 열기", None, primary=True)              # 눈에 띄라고 두는 표시: 안 눌림. 여는 것은 옆의 목록으로
        k.configure(cursor="arrow", activebackground=pal.OKC)
        f.add(k, 0, 6)
        self.cb_coach = self._song_box(f, self._show_coach)
        f.add(self.cb_coach, 0, 6)
        b = self._card(t, "리플레이", "복원한 채보 위에 내가 누른 키를 겹쳐서 게임처럼 다시 봐요.")
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        f.add(self._btn(f, "방금 친 곡", self.on_replay, bold=True), 0, 6)
        f.add(self._btn(f, "저장한 기록에서 고르기", self.on_replay_file), 0, 6)
        self.cb_songs = self._song_box(f, self._show_replay)
        f.add(self.cb_songs, 0, 6)
        b = self._card(t, "기록 저장", "켜 두면 곡이 끝날 때마다 결과 화면 사진과 친 기록을 곡 이름으로 저장해요.")
        self.var_rec = tk.IntVar(value=1 if self.cfg.get("record_save") else 0)
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        f.add(self._ck(f, "자동으로 저장", self.var_rec, self.on_record), 0, 10)
        f.add(self._btn(f, "폴더 열기", self.on_record_dir), 0, 6)
        f.add(self._btn(f, "기록 불러오기", self.on_load), 0, 6)
        f.add(self._btn(f, "지금까지 CSV로 저장", self.on_csv), 0, 6)
        f.add(self._btn(f, "곡 목록 갱신", self.on_songs), 0, 6)

    # ===== 탭: 설정 (위의 버튼으로 네 쪽을 오감)
    SET_PAGES = ("화면·키", "인디케이터", "창·기록", "색")

    def _build_set(self, t):
        seg = tk.Frame(t, bg=pal.CARD, highlightthickness=1, highlightbackground=pal.LINE)
        seg.pack(anchor="w", padx=2, pady=(2, 4))
        look.round_card(seg, pal.BG, 8)
        self._subs, self._sub = {}, None
        for name, make in zip(self.SET_PAGES, (self._build_screen, self._build_ind, self._build_win, self._build_color)):
            bt = Btn(seg, name, lambda n=name: self._show_set(n, True), font=(FONT, 10, "bold"), padx=14, pady=4)
            bt.pack(side="left", padx=3, pady=3)
            fr = tk.Frame(t, bg=pal.BG)
            box = ScrollBox(fr)
            self._subs[name] = (bt, fr, box)
            make(box.body)
        n = self.cfg["ui"].get("set_page")
        self._show_set(n if n in self._subs else self.SET_PAGES[0])

    def _show_set(self, name, save=False):
        if self._sub != name:
            if self._sub:
                self._subs[self._sub][1].pack_forget()
            self._sub = name
            self._subs[name][1].pack(fill="both", expand=True)
            self._set_box = self._subs[name][2]
            for n, (bt, _, _) in self._subs.items():
                on = n == name
                bt.configure(bg=pal.OKC if on else pal.CARD, fg=pal.INK if on else pal.FG)
        if save and self.cfg["ui"].get("set_page") != name:
            self.cfg["ui"]["set_page"] = name
            self.ctrl.save_cfg()

    def go_page(self, name):
        """이름으로 화면 열기 ([설정] 안의 쪽 이름도 됨)"""
        if name in self.SET_PAGES:
            self._show_set(name, True)
            name = "설정"
        self.nb.select(self._tabs[self.TAB_NAMES.index(name)])

    def _build_screen(self, t):
        b = self._card(t, "화면과 키", "처음 한 번만 맞추면 돼요. 차근차근 하려면 위의 [튜토리얼 보기]를 눌러 주세요.")
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        for txt, cmd in (("영역 보정", self.on_calib), ("미리보기", self.on_preview), ("키 설정", self.on_keys)):
            f.add(self._btn(f, txt, cmd), 0, 6)
        r = self._row(b, "기어 위치")
        r.pack_configure(pady=(10, 0))
        self.var_gear = tk.StringVar(value=self.cfg.get("gear_pos") or "가운데")
        cg = ttk.Combobox(r, textvariable=self.var_gear, values=list(C.GEAR_POS), state="readonly", width=8, font=(FONT, 9))
        cg.pack(side="left")
        cg.bind("<<ComboboxSelected>>", lambda e: self.on_gear_pos())
        self._para(b, "게임 설정과 같게 골라요. 위치마다 영역 보정을 따로 기억하고, 처음 고른 위치는 화면 폭의 1/3만큼 "
                      "옮겨서 시작해요. 어긋나면 그 위치에서 [영역 보정]을 해 주세요.").pack(fill="x")
        self._scrcard = b
        b = self._skincard = self._card(t, "노트 스킨", "해당되는 것만 켜 주세요. 보통 스킨이면 모두 꺼 두면 돼요.")
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        self.var_dark = tk.IntVar(value=1 if self.cfg.get("dark_notes") else 0)
        self.var_ring = tk.IntVar(value=1 if self.cfg.get("ring_notes") else 0)
        self.var_big = tk.IntVar(value=1 if self.cfg.get("big_effects") else 0)
        for txt, var, cmd in (("어두운 노트", self.var_dark, self.on_dark), ("동그란 노트", self.var_ring, self.on_ring),
                              ("판정 이펙트가 큰 스킨", self.var_big, self.on_big)):
            f.add(self._ck(f, txt, var, cmd), 0, 12)
        w = self._widerow = tk.Frame(b, bg=pal.CARD)              # 튜토리얼이 이 칸을 짚음
        w.pack(fill="x", pady=(6, 0))
        r = self._row(w, "사이드·트리거 색")
        self._wide_sw = {}
        for k, name in (("S", "사이드"), ("T", "트리거")):
            self._wide_sw[k] = s = tk.Button(r, text=name, width=7, font=(FONT, 9), bd=0, relief="flat", cursor="hand2",
                                             command=lambda k=k: self.on_wide_pick(k))
            s.pack(side="left", padx=(0, 6))
        self.btn_wide = self._btn(r, "게임에서 읽기", self.on_wide_read)
        self.btn_wide.pack(side="left", padx=(6, 6))
        self._btn(r, "기본 색", lambda: self.set_wide(None)).pack(side="left")
        self.lbl_wide = self._para(w, self.WIDE_TIP)
        self.lbl_wide.pack(fill="x")
        self._hold(self.lbl_wide, *self._wide_says())
        self._wide_btns, self._wide_lbls, self._nc = [self.btn_wide], [self.lbl_wide], None      # [색] 쪽에도 같은 것이 하나 더 있음
        self._wide_job = None
        self._paint_wide()
        b = self._card(t, "정교한 캡처", "겹친 노트와 몰려오는 노트를 더 꼼꼼히 따라가요. 켜 두는 걸 권해요. "
                               "컴퓨터가 버거우면 꺼 보세요. 끄면 예전 방식 그대로예요.")
        self.var_precise = tk.IntVar(value=1 if self.cfg.get("precise", True) else 0)
        self._ck(b, "정교한 캡처 사용", self.var_precise, self.on_precise).pack(anchor="w")

    def _build_win(self, t):
        b = self._card(t, "창과 기록")
        self.var_alpha = tk.IntVar(value=int(round(float(self.cfg["ui"].get("alpha", 0.92)) * 100)))
        self._spin(self._row(b, "창 투명도 %"), self.var_alpha, 40, 100, 5, "%.0f", self.on_alpha, 5).pack(side="left")
        self.var_top = tk.IntVar(value=1 if self.cfg["ui"].get("topmost", not self.obs_edition) else 0)
        self._ck(b, "디맥냥이 창을 항상 위에", self.var_top, self.on_topmost).pack(anchor="w")
        self.var_focus = tk.IntVar(value=1 if self.cfg.get("focus_only", True) else 0)
        self._ck(b, "게임 창이 맨 앞일 때만 키 기록 (켜 두는 게 좋아요)", self.var_focus, self.on_focus_only).pack(anchor="w")
        self.var_upd = tk.IntVar(value=1 if self.cfg.get("update_check", True) else 0)
        self._ck(b, "새 버전이 나오면 알려주기", self.var_upd, self.on_upd_check).pack(anchor="w")
        df = tk.Frame(b, bg=pal.CARD)
        df.pack(anchor="w")
        self.var_diag = tk.IntVar(value=1 if self.cfg.get("diag_8b") else 0)
        self._ck(df, "진단용 화면 저장 (문제를 알려줄 때만)", self.var_diag, self.on_diag).pack(side="left")
        self._btn(df, "폴더", self.on_open_dumps).pack(side="left", padx=6)

    def _build_color(self, t):
        b = self._card(t, "화면 색", "누르면 바로 바뀌어요. 게임 위 인디케이터 색은 그대로예요.")
        f = WrapFrame(b, bg=pal.CARD)
        f.pack(fill="x")
        for name in look.THEMES:
            f.add(look.Swatch(f, name, self.on_theme), 0, 10)

        b = self._card(t, "노트 색", "사이드·트리거는 게임과 같은 색으로 골라 주세요. 이 색으로 노트를 찾고 리플레이에도 그려요. 노트 1·2는 그림에만 써요.")
        nc = self._nc = look.NoteColors(b, self.cfg["ui"].setdefault("note_colors", {}), self.ctrl.save_cfg,
                                        lambda k, col: self.pick_wide(k[0], look._rgb(col)))
        nc.pack(fill="x")
        r = tk.Frame(b, bg=pal.CARD)
        r.pack(fill="x", pady=(8, 0))
        self._wide_btns.append(self._btn(r, "게임에서 읽기", self.on_wide_read))
        self._wide_btns[-1].pack(side="left", padx=(0, 6))
        self._btn(r, "모두 처음 색으로", lambda: (nc.set(None, None), self.set_wide(None))).pack(side="left")
        self._wide_lbls.append(self._para(b, self.WIDE_TIP))
        self._wide_lbls[-1].pack(fill="x", pady=(6, 0))
        self._hold(self._wide_lbls[-1], *self._wide_says())

    def window_rect(self):
        """이 창이 화면에서 차지하는 곳 (테두리·제목 표시줄 몫 포함): 결과 화면 글자 인식 때 가리는 데 씀"""
        try:
            r = self.root
            return (r.winfo_rootx() - 12, r.winfo_rooty() - 45, r.winfo_width() + 24, r.winfo_height() + 57)
        except Exception:
            return None

    # ------------------------------------------------------------ 튜토리얼
    def on_tutorial(self, step=None):
        from .tutorial import Tutorial
        if getattr(self, "tut", None) is None:
            self.tut = Tutorial(self, step)
        elif step:
            self.tut.go(step)

    def on_chk_go(self):
        from .tutorial import next_step
        self.on_tutorial(next_step(self))

    def started(self):
        """화면을 맞추고 한 곡이라도 결과까지 쳐 봤는지 (아니면 [튜토리얼 보기]를 노랗게)"""
        return bool(self.cfg.get("geometry")) and bool(self.ses.results)


    @staticmethod
    def _key_of(labels, text, default):
        for k, v in labels.items():
            if v == text:
                return k
        return default


    # ------------------------------------------------------------ 이벤트
    def _fs_presets(self):
        """[(이름, 범위 ms)]. 측정으로 확인: 하드 = 노멀의 1/2 (±20.90, 단계 8.33), 맥스 = 1/4 (±10.0~10.2, 단계 4.3).
        config.json의 fs_presets 에서 바꿀 수 있음"""
        p = self.cfg.get("fs_presets") or {}
        normal = 125.0 / 3.0
        hard = float(p.get("hard", round(normal / 2, 2)))
        mx = float(p.get("max", round(normal / 4, 2)))
        return [("노멀 판정", round(normal, 2)), ("하드 판정", hard), ("맥스 판정", mx)]

    def _fs_preset_name(self, v):
        for n, pv in self._fs_presets():
            if abs(v - pv) < 0.005:
                return n
        return "사용자 설정"

    def on_fs_preset(self, pvar, var):
        """100% 범위 / FAST/SLOW 범위 옆 판정 종류 칸 (서로 따로 움직임)"""
        name = pvar.get()
        for n, pv in self._fs_presets():
            if n == name:
                var.set(pv)
                self.on_settings()
                return
        pvar.set(self._fs_preset_name(float(var.get())))   # '사용자 설정' 고르면 숫자 그대로

    def on_settings(self):
        try:
            js_, os_ = int(self.var_judge.get()), int(self.var_out.get())
            if (js_, os_) != (int(self.cfg.get("judge_setting_ms", 0)), int(self.cfg.get("output_setting_ms", 0))):
                self.cfg["timing_set"] = True          # 체크리스트 ④: 게임 판정·출력 타이밍을 넣어 봄
            self.cfg["judge_setting_ms"] = js_
            self.cfg["output_setting_ms"] = os_
            self.cfg["window_ms"] = round(float(self.var_win.get()), 2)
            self.cfg["fs_ms"] = round(float(self.var_fs.get()), 2)
        except (tk.TclError, ValueError):
            return
        try:
            self.var_fsp.set(self._fs_preset_name(self.cfg["fs_ms"]))
            self.var_winp.set(self._fs_preset_name(self.cfg["window_ms"]))
        except Exception:
            pass
        if self.var_measure.get() != self.cfg.get("measure", "eye") and (self.ses.past or self.ses.results):
            self.set_status(msg="측정 방식을 바꿨어요. 눈판정·귀판정 기록이 섞이면 추천이 둘 다 틀어지니, "
                                "위의 [초기화]를 누르고 새로 시작해 주세요.")
        self.cfg["measure"] = self.var_measure.get()
        # 값은 바로 적용(인디케이터), 저장·다시그리기는 연달아 바꿀 때 한 번만
        if getattr(self, "_set_job", None):
            try:
                self.root.after_cancel(self._set_job)
            except Exception:
                pass
        self._set_job = self.root.after(150, self._settings_flush)

    def _settings_flush(self):
        self._set_job = None
        self.ctrl.save_cfg()
        self._draw_line()                  # 기록이 없어도 초록 띠(100% 범위)는 새 값으로
        self.refresh()

    def on_calib_manual(self):
        try:
            v = round(max(-40.0, min(40.0, float(self.var_calib.get()))), 1)
        except (tk.TclError, ValueError):
            return
        if abs(v - float(self.cfg.get("calib_ms", 0.0))) < 0.05:
            return
        self.ses.set_calib(v)
        self.ses.suggest = None
        self.ctrl.save_cfg()
        self.refresh()

    def on_indicator(self):
        try:
            io = self.cfg.setdefault("indicator", {})
            new = {"enabled": bool(self.var_ind.get()),
                   "seconds": max(0.5, min(10.0, float(self.var_in.get()))),
                   "flash_sec": round(max(0.3, min(5.0, float(self.var_fl.get()))), 1),
                   "bar": bool(self.var_ibar.get()),
                   "fs_mode": self._key_of(self.FS_LABELS, self.var_ifm.get(), "fs"),
                   "ms_mode": self._key_of(self.MS_LABELS, self.var_imm.get(), "off"),
                   "fade": self._key_of(self.FADE_LABELS, self.var_ifade.get(), "weak"),
                   "text_fade": self._key_of(self.TFADE_LABELS, self.var_itfade.get(), "end"),
                   "text_scale": round(max(50, min(250, int(float(self.var_its.get())))) / 100.0, 2),
                   "swap_colors": bool(self.var_iswap.get())}
        except (tk.TclError, ValueError):
            return
        moved = (new["enabled"] != io.get("enabled", True)
                 or abs(new["text_scale"] - float(io.get("text_scale", 1.0))) > 1e-6)   # 글자 크기 → 창 높이가 바뀜
        io.update(new)
        for k in ("fs_text", "ms_all", "fs_label_win"):      # 예전 방식 설정은 지움
            io.pop(k, None)
        self.ctrl.save_cfg()
        if self.indicator is not None:
            self.indicator.update(force=True)
        if self.obs is not None:
            self.obs.update(force=True)
        if moved and not self.obs_edition:
            self.schedule_restart()

    def on_obs(self):
        try:
            sc = max(50, min(400, int(float(self.var_obss.get())))) / 100.0
        except (tk.TclError, ValueError):
            return
        oo = self.cfg.setdefault("obs", {})
        oo["enabled"] = bool(self.var_obs.get())
        oo["scale"] = sc
        oo.pop("width", None)
        self.ctrl.save_cfg()
        if self.obs is not None:
            self.obs.update(force=True)
        self.refresh()

    def on_obs_copy(self):
        if self.obs is None or not self.obs.url:
            self.set_status(msg="OBS 인디케이터를 먼저 켜 주세요.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.obs.url)
        self.set_status(msg="복사했어요: %s  (OBS → 소스 추가 → 브라우저 → URL에 붙여넣기)" % self.obs.url)

    def on_focus_only(self):
        on = bool(self.var_focus.get())
        self.cfg["focus_only"] = on
        fo = getattr(self.ctrl, "focus_only", None)
        if fo is not None:
            fo.value = 1 if on else 0
        self.ctrl.save_cfg()

    def on_obs_open(self):
        if self.obs is None or not self.obs.url:
            self.set_status(msg="OBS 인디케이터를 먼저 켜 주세요.")
            return
        import webbrowser
        webbrowser.open(self.obs.url)

    def schedule_restart(self):
        # 인디케이터가 덮는 줄은 분석에서 '가려짐'으로 처리하므로 위치가 바뀌면 캡처를 다시 시작
        if self._restart_job is not None:
            self.root.after_cancel(self._restart_job)
        self._restart_job = self.root.after(800, self.ctrl.restart_capture)

    def on_ind_move(self):
        if self.indicator is None:
            return
        on = not self.indicator.moving
        if on and not self.var_ind.get():
            self.var_ind.set(1)
            self.on_indicator()
        self.indicator.set_moving(on)
        self.btn_move.configure(text="이동 끝" if on else "인디케이터 이동",
                                bg=pal.OKC if on else pal.BTN, fg=pal.INK if on else pal.FG)

    def _show_page(self, i):
        self.rail.select(i)
        self.lbl_page.configure(text=self.TAB_NAMES[i])

    def on_tab(self):
        """고른 탭을 기억해 두었다가 다음에 그 탭으로 연다"""
        try:
            i = self._tabs.index(self.root.nametowidget(self.nb.select()))
        except Exception:
            return
        self._show_page(i)
        if self.cfg["ui"].get("tab_name") != self.TAB_NAMES[i]:
            self.cfg["ui"]["tab"] = i
            self.cfg["ui"]["tab_name"] = self.TAB_NAMES[i]
            self.ctrl.save_cfg()

    def on_alpha(self):
        try:
            a = max(40, min(100, int(self.var_alpha.get()))) / 100.0
        except (tk.TclError, ValueError):
            return
        self.cfg["ui"]["alpha"] = a
        try:
            self.root.attributes("-alpha", a)
        except Exception:
            pass
        self.ctrl.save_cfg()

    def _paint_mode(self):
        """고른 모드는 노랑. 자동이면 [자동]이 노랑이고, 지금 판별된(또는 지난) 모드는 옅은 노랑"""
        cur, auto = self.cfg.get("mode"), bool(self.cfg.get("auto_mode"))
        for v, b in self.mode_btns.items():
            if v == "auto":
                on = auto
                b.configure(bg=pal.OKC if on else pal.CARD, fg=pal.INK if on else pal.DIM, activebackground=pal.OKC if on else pal.BTN_ON)
            elif v == cur:
                b.configure(bg=pal.SOFT if auto else pal.OKC, fg=pal.SOFT_FG if auto else pal.INK,
                            activebackground=pal.SOFT if auto else pal.OKC)
            else:
                b.configure(bg=pal.CARD, fg=pal.DIM, activebackground=pal.BTN_ON, activeforeground=pal.FG)

    WIDE_TIP = ("게임에서 색을 바꿨다면 [게임에서 읽기]를 누르고, 게임 설정에서 사이드 노트·L & R 노트 색을 고르는 화면을 띄워 주세요. "
                "색 칸을 눌러 직접 골라도 돼요.")
    WIDE_BAD = {"pale": "흰색·회색에 가까운 %s 색은 일반 노트와 구별할 수 없어요. 게임에서 다른 색으로 바꿔 주세요.",
                "dark": "%s 색이 너무 어두워서 알아볼 수 없어요. 게임에서 더 밝은 색으로 바꿔 주세요.",
                "same": "사이드와 트리거 색이 너무 비슷해요. 게임에서 둘 중 하나를 다른 색으로 바꿔 주세요."}

    def _join_colors(self):
        """사이드·트리거 색은 하나(wide_rgb: 노트를 찾는 색)이고 그림 색(note_colors)은 그것을 따라감.
        True: 예전에 그림에만 쓰려고 고른 색이 있었음 → 게임 색인지 알 수 없어서 노트 찾기에는 쓰지 않고 지금 찾는 색으로 맞춤"""
        own, w = self.cfg["ui"].setdefault("note_colors", {}), self.cfg.get("wide_rgb")
        want = {n: "#%02x%02x%02x" % tuple(w[n[0]]) for n in ("SIDE", "TRIG")} if w else {}
        old = any(own.get(n) and own.get(n) != want.get(n) for n in ("SIDE", "TRIG"))
        for n in ("SIDE", "TRIG"):
            own.pop(n, None)
        own.update(want)
        return old

    def _say_wide(self, text, fg=None):
        for b in self._wide_lbls:
            b.configure(text=text, fg=fg or pal.FG)
            self._fit(b)

    def _wide_says(self):
        return (self.WIDE_TIP,) + tuple(m.replace("%s", "트리거") for m in self.WIDE_BAD.values())

    def _paint_wide(self):
        for k, s in self._wide_sw.items():
            q = look._rgb(pal.SIDE if k == "S" else pal.TRIG)
            bg = "#%02x%02x%02x" % tuple(int(x) for x in q)
            fg = "#000000" if 0.3 * q[0] + 0.59 * q[1] + 0.11 * q[2] > 120 else "#ffffff"
            s.configure(bg=bg, fg=fg, activebackground=bg, activeforeground=fg)

    def set_wide(self, rgb):
        """사이드·트리거 색을 정함 (None: 게임 기본 색). 가릴 수 없는 색이면 까닭을 알리고 그대로 둠"""
        from .tracker import wide_color_error
        self._wide_stop()
        bad = rgb and wide_color_error(rgb)
        if bad:
            m = self.WIDE_BAD[bad[0]]
            self._say_wide(m % {"S": "사이드", "T": "트리거"}[bad[1]] if "%s" in m else m)
            return False
        self.cfg["wide_rgb"] = dict({k: [int(x) for x in rgb[k]] for k in ("S", "T")},
                                    hue={k: [int(x) for x in h] for k, h in (rgb.get("hue") or {}).items()}) if rgb else None
        self._join_colors()
        look.notes(self.cfg["ui"]["note_colors"])
        self._paint_wide()
        if self._nc is not None:
            self._nc.paint()
        self._say_wide("이 색으로 노트를 찾아요. 일반 노트와 비슷한 색이면 가끔 헷갈릴 수 있어요." if rgb else self.WIDE_TIP, pal.DIM)
        self.ctrl.save_cfg()
        self.schedule_restart()
        return True

    def on_wide_pick(self, k):
        from tkinter import colorchooser
        q = colorchooser.askcolor(pal.SIDE if k == "S" else pal.TRIG, parent=self.root, title="사이드 색" if k == "S" else "트리거 색")[0]
        if q:
            self.pick_wide(k, q)

    def pick_wide(self, k, q):
        """k("S"/"T") 색만 q(RGB)로. 다른 하나는 그대로"""
        from .tracker import WIDE_HUE, WIDE_RGB
        cur = dict(self.cfg.get("wide_rgb") or dict(WIDE_RGB, hue=WIDE_HUE))
        return self.set_wide(dict(cur, **{k: [int(x) for x in q], "hue": {o: h for o, h in (cur.get("hue") or {}).items() if o != k}}))

    def _wide_stop(self):
        if self._wide_job is not None:
            self.root.after_cancel(self._wide_job)
            self._wide_job = None
        for b in self._wide_btns:
            b.configure(text="게임에서 읽기")

    def on_wide_read(self):
        if self._wide_job is not None:
            self._wide_stop()
            self._say_wide(self.WIDE_TIP, pal.DIM)
            return
        for b in self._wide_btns:
            b.configure(text="그만 읽기")
        self._say_wide("게임의 색 고르는 화면을 기다리는 중이에요. 오른쪽 미리보기의 노트가 디맥냥이 창에 가려지지 않게 해 주세요.")
        self._wide_poll(80, None)

    def _wide_poll(self, left, last):
        """0.75초마다 화면 한 장을 보고, 두 번 이어서 같은 색이면 그 색으로 정함. 1분 동안 못 찾거나 노래를 치기 시작하면 그만둠"""
        from .calibrate import read_note_colors
        from .capture import gdi_grab_screen
        from .gamewin import game_in_front
        self._wide_job = got = None
        if left <= 0 or self.ses.playing():
            self._wide_stop()
            self._say_wide("색을 읽지 못했어요. 색 칸을 눌러 게임과 같은 색을 직접 골라 주세요.")
            return
        try:
            img = gdi_grab_screen() if game_in_front() else None
            got = read_note_colors(img) if img is not None else None
        except Exception:
            pass
        if got and got == last:
            if self.set_wide(got):
                self._say_wide("색을 읽었어요. " + self.lbl_wide.cget("text"))
            return
        self._wide_job = self.root.after(750, lambda: self._wide_poll(left - 1, got))

    def on_dark(self):
        self.cfg["dark_notes"] = bool(self.var_dark.get())
        self.ctrl.save_cfg()
        self.schedule_restart()

    def on_record(self):
        self.cfg["record_save"] = bool(self.var_rec.get())
        self.ctrl.save_cfg()
        if self.cfg["record_save"]:
            from . import record
            self.set_status(msg="기록 저장 켜짐: 곡이 끝나 결과 화면을 읽으면 '%s'에 자동 저장해요." % record.record_dir(self.cfg))

    def on_record_dir(self):
        from . import record
        d = record.record_dir(self.cfg)
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
        except Exception as e:
            messagebox.showerror("기록 폴더", "폴더를 열지 못했어요: %r" % (e,))

    def on_diag(self):
        """8B 진단 저장: 사이드(주황) 노트 때문에 노트를 잘못 본 것으로 보이는 순간의 기어 화면(앞 0.35초)을
        앱 폴더의 dumps 안에 저장 (곡 하나에 최대 몇 장, 1.5초에 한 번). PC 안에만 저장하고 보내지 않음."""
        self.cfg["diag_8b"] = bool(self.var_diag.get())
        self.ctrl.save_cfg()
        if self.cfg["diag_8b"]:
            self.set_status(msg="진단용 화면 저장 켬: 인디케이터가 잘못 본 것 같은 순간의 화면을 dumps 폴더에 저장해요 "
                                "(켤 때마다 최대 40개, 1개 약 8MB). 문제가 있을 때만 켜고, [폴더]의 dump_*.npz와 "
                                "그 판 _raw.csv를 보내 주세요.")
        else:
            self.set_status(msg="진단용 화면 저장 끔 (평소엔 꺼 두세요). 이미 저장된 dumps 폴더 파일은 지워도 돼요.")

    def on_open_dumps(self):
        import os
        d = os.path.join(C.app_dir(), "dumps")
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
        except Exception as e:
            messagebox.showerror("진단 폴더", "폴더를 열지 못했어요: %r\n%s" % (e, d))

    def on_topmost(self):
        on = bool(self.var_top.get())
        self.cfg["ui"]["topmost"] = on
        try:
            self.root.attributes("-topmost", on)
        except Exception:
            pass
        self.ctrl.save_cfg()

    def on_gear_pos(self):
        new = self.var_gear.get()
        dx = C.switch_gear_pos(self.cfg, new)
        self.ctrl.save_cfg()
        if self.indicator is not None:
            self.indicator.update(force=True)
        self.ctrl.restart_capture()
        g = self.cfg.get("geometry") or {}
        self.set_status(msg="기어 위치 %s: 영역 x %.0f ~ %.0f%s" % (
            new, g.get("x0", 0), g.get("x1", 0), "" if not dx else " (%+.0f px 옮김)" % dx))

    def on_big(self):
        self.cfg["big_effects"] = bool(self.var_big.get())
        self.ctrl.save_cfg()
        self.schedule_restart()

    def on_precise(self):
        self.cfg["precise"] = bool(self.var_precise.get())
        self.ctrl.save_cfg()
        self.schedule_restart()

    def on_ring(self):
        self.cfg["ring_notes"] = bool(self.var_ring.get())
        self.ctrl.save_cfg()
        self.schedule_restart()

    def on_mode(self, v):
        if v == "auto":
            if self.cfg.get("auto_mode"):
                return
            self.cfg["auto_mode"] = True
            self.cfg["mode_picked"] = True
            self._paint_mode()
            self.ctrl.save_cfg()
            self.ses.rebuild()
            self.ctrl.restart_capture()
            self.set_status(msg="자동 판별: 곡이 시작되면 처음 몇 초 동안 4/5/6/8B를 알아내요 (그동안만 분석이 조금 무거워요)")
            return
        if v == self.cfg.get("mode") and not self.cfg.get("auto_mode"):
            return
        self.cfg["auto_mode"] = False
        self.cfg["mode"] = v
        self.cfg["mode_picked"] = True
        self._paint_mode()
        self.ctrl.save_cfg()
        self.ses.rebuild()
        self.ctrl.restart_capture()

    def sync_window_setting(self):
        """100% 범위가 밖에서(플레이 화면 판정 띠) 바뀌었을 때 칸을 맞추고 저장"""
        try:
            self.var_win.set(float(self.cfg.get("window_ms", 125.0 / 3.0)))
            self.var_winp.set(self._fs_preset_name(float(self.cfg["window_ms"])))
        except Exception:
            pass
        self.ctrl.save_cfg()
        self._draw_line()
        self.refresh()

    def on_preset(self):
        """[기본] ↔ [프리셋 사용]: 지금 값을 지금 묶음에 저장하고 바뀐 쪽 값을 불러옴"""
        on = bool(self.var_preset.get())
        if not self.ses.set_preset_on(on):
            return
        self._after_preset_change(self.ses.cur_preset())

    def on_gmode(self):
        """게임 모드 = 프리셋: 판정·출력 타이밍과 영점을 그 모드에 저장된 값으로 바꿈"""
        new = self.var_gmode.get()
        if new == self.cfg.get("game_mode"):
            return
        self.ses.switch_gmode(new)
        if not self.ses.preset_on():                 # [하나로]: 어떤 모드인지만 기억하고 값은 그대로
            self.ctrl.save_cfg()
            self.set_status(msg="게임 모드: %s · 설정값은 그대로예요 (모드마다 다르게 쓰려면 [게임 모드마다 따로])" % new)
            self.refresh()
            return
        self._after_preset_change(new)

    def _after_preset_change(self, new):
        """프리셋이 바뀐 뒤: 칸들을 새 값으로, 추천 지우고 저장, 상태줄 안내"""
        try:
            self.var_judge.set(int(self.cfg.get("judge_setting_ms", 0)))
            self.var_out.set(int(self.cfg.get("output_setting_ms", 0)))
            self.var_calib.set(round(float(self.cfg.get("calib_ms", 0.0)), 1))
            self.var_win.set(float(self.cfg.get("window_ms", 125.0 / 3.0)))
            self.var_winp.set(self._fs_preset_name(float(self.cfg.get("window_ms", 125.0 / 3.0))))
            if self.cfg.get("fs_ms") not in (None, ""):
                self.var_fs.set(float(self.cfg["fs_ms"]))
                self.var_fsp.set(self._fs_preset_name(float(self.cfg["fs_ms"])))
        except Exception:
            pass
        self.ses.suggest = None
        self.ctrl.save_cfg()
        self.set_status(msg="%s 설정: %s · 판정 타이밍 %+d · 출력 타이밍 %+d · 영점 보정 %+.1f ms" % (
            new, self._fs_preset_name(float(self.cfg.get("window_ms", 125.0 / 3.0))),
            int(self.cfg.get("judge_setting_ms", 0)), int(self.cfg.get("output_setting_ms", 0)),
            float(self.cfg.get("calib_ms", 0.0))))
        self.refresh()

    def _apply_zero_preset(self, force=False):
        """버튼 모드가 바뀌면 그 버튼의 영점으로 (버튼별 따로 쓰기를 켠 버튼만 전용 값, 나머지는 공통 값)"""
        if self.ses.sync_calib():
            try:
                self.var_calib.set(self.cfg["calib_ms"])
            except Exception:
                pass
            self.ctrl.save_cfg()
            m = self.ses.active_mode()
            self.set_status(msg="영점 보정 %+.1f ms (%s)" % (self.cfg["calib_ms"], self.ses.calib_label(m)))
        try:
            m = self.ses.active_mode() or self.cfg.get("mode")
            on = [k for k, v in self.var_split.items() if v.get()]
            if on:
                parts = ["공통 %+.1f" % self.ses.calib_common()] + [
                    "%s %+.1f" % (k, self.ses.calib_for(k)) for k in on]
                self.lbl_calib_src.configure(text="지금 %s 영점 사용 · %s" % (
                    self.ses.calib_label(m) if m in ("4B", "5B", "6B", "8B") else "공통", " / ".join(parts)))
            else:
                self.lbl_calib_src.configure(text="모든 버튼이 같은 영점을 써요")
        except Exception:
            pass

    def on_calib_split(self, m):
        on = bool(self.var_split[m].get())
        self.cfg.setdefault("calib_split", {})[m] = on
        if on and m not in (self.cfg.get("calib_btn") or {}):
            # 처음 켤 때는 지금 공통 값에서 시작
            self.cfg.setdefault("calib_btn", {})[m] = round(self.ses.calib_common(), 1)
        if "calib_common" not in self.cfg:
            self.cfg["calib_common"] = float(self.cfg.get("calib_ms", 0.0))
        self.ses.update_zero()
        self._apply_zero_preset()
        self.ctrl.save_cfg()
        self.refresh()

    def on_reset(self):
        self.ses.reset()
        self.refresh()

    def on_pause(self):
        self.ses.paused = not self.ses.paused
        self.btn_pause.configure(text="다시 시작" if self.ses.paused else "일시정지")

    def on_csv(self):
        p = filedialog.asksaveasfilename(defaultextension=".csv", initialdir=C.app_dir(),
                                         initialfile=time.strftime("dmjudge_%Y%m%d_%H%M%S.csv"),
                                         filetypes=[("CSV", "*.csv")])
        if p:
            self.ses.export_csv(p)
            rp = p[:-4] + "_raw.csv" if p.lower().endswith(".csv") else p + "_raw.csv"
            try:
                self.ses.export_raw(rp)
                self.set_status(msg="저장: %s (+ 진단용 %s)" % (os.path.basename(p), os.path.basename(rp)))
            except Exception as e:
                self.set_status(msg="진단 기록 저장 실패: %r" % (e,))

    def on_calib(self):
        self.ctrl.calibrate()

    def on_preview(self):
        if not self.cfg.get("geometry"):
            messagebox.showinfo("미리보기", "먼저 '영역 보정'을 해주세요.")
            return
        self.ctrl.preview()

    # ------------------------------------------------------------ 새 버전 알림 (오른쪽 위 종)
    def _upd_paint(self):
        """상태가 바뀌었을 때만 빨간 점과 알림 상자를 다시 그림"""
        u = self.upd
        key = (u.state, u.dot, u.pct, self._upd_wait)
        if key == self._upd_seen:
            return
        self._upd_seen = key
        if u.dot:
            self.upd_dot.place(relx=1.0, x=-13, y=4)
        else:
            self.upd_dot.place_forget()
        if self.upd_box is not None:
            self._upd_open()

    def _upd_tick(self):
        """켜고 4초 뒤와 6시간마다 새 버전 확인. 치는 중에는 안 함. 일하는 동안만 자주 봄"""
        u = self.upd
        try:
            if u.state == "ready" and not self.ses.in_song():
                self.on_close()                                # 끝내면서 파일을 바꾸고 다시 켬 (main)
                return
            self._upd_wait = u.state == "ready"
            if (self.cfg.get("update_check", True) and not u.busy and u.state != "ready" and time.time() - u.at > 6 * 3600
                    and not self.ses.in_song()):
                u.check()
            self._upd_paint()
        except tk.TclError:
            return
        self.root.after(250 if u.busy or u.state == "ready" else 2000, self._upd_tick)

    def on_upd(self):
        if self.upd_box is not None:
            return self._upd_close()
        u = self.upd
        if not u.busy and u.state in ("idle", "latest", "error") and time.time() - u.at > 60.0 and not self.ses.in_song():
            u.check()
        self._upd_open()
        self._upd_seen = (u.state, u.dot, u.pct, self._upd_wait)
        self.root.after(250, self._upd_watch)

    def _upd_watch(self):
        """알림 상자가 떠 있는 동안 상태를 따라 그림"""
        try:
            if self.upd_box is not None and self.upd_box.winfo_exists():
                self._upd_paint()
                self.root.after(250, self._upd_watch)
        except tk.TclError:
            pass

    def _upd_close(self):
        b, self.upd_box = self.upd_box, None
        if b is not None:
            b.destroy()

    def _upd_open(self):
        from .update import VERSION, back_info
        self._upd_close()
        u, song = self.upd, self.ses.in_song()
        b = self.upd_box = tk.Frame(self.root, bg=pal.CARD, highlightthickness=1, highlightbackground=pal.OKC)
        f = tk.Frame(b, bg=pal.CARD)
        f.pack(fill="x", padx=16, pady=14)
        v = (u.info or {}).get("version", "")
        busy = u.busy or u.state == "ready"
        head = {"check": "새 버전이 있는지 보는 중이에요", "down": "새 버전을 받는 중이에요  %d%%" % u.pct, "test": "잘 켜지는지 시험하는 중이에요",
                "ready": "곧 다시 켜져요", "error": "업데이트를 못 했어요", "new": "새 버전 v%s이 나왔어요" % v}.get(u.state, "최신 버전이에요")
        if u.state == "idle":
            head = "아직 확인하지 않았어요"
        self._lbl(f, head, 12, True, anchor="w").pack(fill="x")
        self._para(f, "지금 버전 v%s" % VERSION, 9).pack(fill="x")
        if u.state == "error":
            self._para(f, u.why, 10, fg=pal.FG).pack(fill="x", pady=(6, 0))
        elif u.state == "ready" and self._upd_wait:
            self._para(f, "노래가 끝나면 다시 켤게요.", 10, fg=pal.FG).pack(fill="x", pady=(6, 0))
        elif u.state == "new":
            for s in [x for x in (u.info.get("notes") or []) if isinstance(x, str)][:6]:
                self._para(f, "• " + s[:90], 10, fg=pal.FG).pack(fill="x", pady=(4, 0))
            self._para(f, "설정과 기록은 그대로 남고, 끝나면 저절로 다시 켜져요.", 9).pack(fill="x", pady=(8, 0))
        if song and not busy:
            self._para(f, "치는 중에는 업데이트할 수 없어요.", 9, fg=pal.WARN).pack(fill="x", pady=(8, 0))
        r = tk.Frame(f, bg=pal.CARD)
        r.pack(fill="x", pady=(12, 0))
        self._btn(r, "닫기", self._upd_close).pack(side="right")
        if not busy and not song:
            if u.info:
                self._btn(r, "업데이트하기" if u.state != "error" else "다시 해 보기", self.on_upd_go, primary=True).pack(side="right", padx=6)
            else:
                self._btn(r, "다시 확인", u.check).pack(side="right", padx=6)
        self._btn(r, "깃허브로 가기", self.on_upd_page).pack(side="left")
        j = back_info() if not busy and not song else None
        if j:
            self._btn(f, "이전 버전 v%s(으)로 돌아가기" % j["from"], self.on_upd_back).pack(anchor="w", pady=(8, 0))
        b.place(relx=1.0, x=-14, y=56, anchor="ne", width=380)
        b.lift()

    def on_upd_page(self):
        """직접 보고 받고 싶은 사람: 저장소를 브라우저로"""
        import webbrowser
        from .update import page_url
        webbrowser.open(page_url())

    def on_upd_go(self):
        if not self.ses.in_song():
            self.upd.get()
            self._upd_kick()

    def on_upd_back(self):
        if not self.ses.in_song():
            self.upd.back()
            self._upd_kick()

    def _upd_kick(self):
        self._upd_paint()
        if not getattr(self, "_upd_fast", False):              # 받는 동안은 0.25초마다
            self._upd_fast = True
            self._upd_fast_tick()

    def _upd_fast_tick(self):
        u = self.upd
        if u.busy or u.state == "ready":
            self._upd_paint()
            if u.state == "ready" and not self.ses.in_song():
                return self.on_close()
            self.root.after(250, self._upd_fast_tick)
        else:
            self._upd_fast = False
            self._upd_paint()

    def on_upd_check(self):
        self.cfg["update_check"] = bool(self.var_upd.get())
        self.ctrl.save_cfg()

    def on_close(self):
        if self._closed:
            return
        self._closed = True
        self.cfg["ui"]["geometry"] = self.root.geometry()
        self.ctrl.save_cfg()
        try:                                     # 창부터 바로 감추고, 정리와 저장은 그다음에
            for w in [self.root] + [x for x in self.root.winfo_children() if isinstance(x, tk.Toplevel)]:
                w.withdraw()
        except tk.TclError:
            pass
        try:
            self.ctrl.shutdown()
        finally:
            self.root.destroy()

    def on_kfix(self):
        n = self.ses.apply_key_fixes()
        self.ctrl.save_cfg()
        self.set_status(msg="키 %d개를 바꿨어요. 다음 곡부터 적용돼요 (확인은 [설정] 탭 [키 설정])" % n)
        self.refresh()

    def on_kfix_close(self):
        self.ses.key_fixes, self.ses.key_miss = [], []
        self.refresh()

    def _show_kbar(self):
        fx = getattr(self.ses, "key_fixes", None) or []
        ms = getattr(self.ses, "key_miss", None) or []
        if not fx and not ms:
            if self._kbar_on:
                self.kbar.pack_forget()
                self._kbar_on = False
            return
        from .keys_win import key_name
        tx = []
        if fx:
            tx.append("키 설정 확인: " + " · ".join("%s %s → %s" % (m, C.CH_LABEL.get(ch, ch), key_name(k)) for m, ch, k in fx) +
                      "\n곡에서 실제로 누른 키예요. [이 키로 바꾸기]를 누르면 그 레인 키가 이걸로 바뀌어요.")
        if ms:
            tx.append("키 설정 확인: " + " · ".join("%s %s (노트 %d개 중 %d개만 눌림)" % (m, C.CH_LABEL.get(ch, ch), n, h)
                                               for m, ch, n, h in ms) +
                      "\n게임에서는 쳤는데 설정한 키가 안 눌렸어요. [키 설정 열기]에서 실제로 치는 키로 바꿔 주세요.")
        self._cfg(self.lbl_kbar, text="\n".join(tx))
        if bool(fx) != bool(self._kfix_btn.winfo_manager()):
            if fx:
                self._kfix_btn.pack(side="left", padx=2)
            else:
                self._kfix_btn.pack_forget()
        if not self._kbar_on:
            self.kbar.pack(fill="x", padx=16, pady=3)
            self._kbar_on = True

    def on_detail(self):
        self.cfg["detail_view"] = bool(self.var_detail.get())
        self.ctrl.save_cfg()
        self.apply_detail()

    def apply_detail(self):
        """간단히 보기: 출력 타이밍·FAST/SLOW 범위·버튼별 영점·귀판정 측정 숨김 (스킨 옵션은 인식에 필요해서 그대로)"""
        on = bool(self.cfg.get("detail_view"))
        for w, near in ((self._r_out, dict(before=self._r_win)), (self._r_fs, dict(after=self._r_win)),
                        (self._r_meas, dict(before=self._r_pre))):
            if on:
                w.pack(fill="x", pady=3, **near)
            else:
                w.pack_forget()
        if on:
            self._advin.pack(fill="x", pady=(8, 0))
        else:
            self._advin.pack_forget()
        if on or self.cfg.get("measure", "eye") == "ear":        # [판정선]의 출력 타이밍 칸
            self._r_out2.pack(fill="x", pady=4, before=self._r_cal2)
        else:
            self._r_out2.pack_forget()

    def checklist(self):
        """첫 실행 체크리스트: [(이름, 됐는지)]"""
        c, ses = self.cfg, self.ses
        nres = len(ses.results)
        return [("① 영역 보정 ([설정] → 화면·키)", bool(c.get("geometry"))),
                ("② 모드 고르기 (위 4B~8B)", bool(c.get("mode_picked")) or nres > 0),
                ("③ 키 확인 (곡 끝에 키 알림 없으면 끝)", bool(c.get("keys_ok"))),
                (("④ 게임 판정·출력 타이밍 입력 ([판정·영점] 탭)" if c.get("detail_view") else
                  "④ 게임 판정 타이밍 입력 ([판정·영점] 탭)"), bool(c.get("timing_set"))
                 or bool(c.get("judge_setting_ms")) or bool(c.get("output_setting_ms"))),
                ("⑤ 결과 화면까지 한 곡 치기 (%d곡)" % nres, nres > 0),
                ("⑥ 영점 맞추기 ([영점 조절하기])", ses.zero_status().startswith("영점 맞춤"))]

    def on_chk_hide(self):
        self.cfg["checklist_hide"] = True
        self.ctrl.save_cfg()
        self.refresh()

    def _show_chk(self):
        items = self.checklist()
        done = all(d for _, d in items)
        go = self.started()
        if go == getattr(self, "_tut_hot", True):       # 한 곡이라도 분석했으면 [튜토리얼 보기]는 차분한 색으로
            self._tut_hot = not go
            self.btn_tut.configure(bg=pal.BTN if go else pal.OKC, fg=pal.FG if go else pal.INK)
        show = not self.cfg.get("checklist_hide") and not done and bool(self.cfg.get("geometry")) and not self.ses.zero_run_on()
        if not show:
            if self._chk_on:
                self.chk.pack_forget()
                self._chk_on = False
            return
        nxt = next(n for n, d in items if not d)
        self._cfg(self.lbl_chk, text="처음 설정 %d/%d · 다음: %s" % (sum(d for _, d in items), len(items),
                                                              nxt.split(" (")[0][2:]))
        if not self._chk_on:
            self.chk.pack(fill="x", padx=16, pady=(3, 3), before=self._sumbox)
            self._chk_on = True

    ZERO_HELP = ("영점 = 디제이맥스와 이 분석기 사이의 오차를 맞추는 값이에요. 게임에는 없는 값이고, "
                 "게임의 [판정 타이밍] 설정과는 달라요 (판정 타이밍은 게임 설정 화면 값을 그대로 넣어요).\n\n"
                 "[영점 조절하기]를 누르고 치면, 곡이 끝나 결과 화면이 나올 때마다 추천이 갱신돼요. "
                 "맞는 범위가 ±2 ms 안으로 좁아지면 끝이에요. 영점은 [보정 적용]을 눌러야만 바뀌어요.\n\n"
                 "한 노트로 방향 보기 (디맥냥이를 게임에 맞춰요)\n"
                 "· 게임 100%(PERFECT)인데 디맥냥이 +43 ms(FAST) → 디맥냥이가 빠르게 재는 것 → 영점 올리기(+)\n"
                 "· 게임 100%인데 디맥냥이 −43 ms(SLOW) → 느리게 재는 것 → 영점 내리기(−)\n"
                 "· 게임 FAST인데 디맥냥이 0 근처 → 내리기(−),  게임 SLOW인데 0 근처 → 올리기(+)\n\n"
                 "주의: 비교 기준은 게임의 100% 범위(노멀 ±41.67 / 하드 ±20.83)예요. 인디케이터의 FAST/SLOW는 "
                 "내가 정한 FAST/SLOW 범위 기준이라, 그 범위가 더 좁으면 게임 100%여도 FAST로 뜨는 게 정상이에요. "
                 "얼마나 바꿀지는 한 노트로는 몰라요 (위 예라면 적어도 +1.3 ms). 정확한 값은 [영점 조절하기]로.\n\n"
                 "빨리 맞추려면: 게임 FAST/SLOW 표시를 켜고 하드 판정으로 평소대로 두세 판 치세요. 판정 종류와 판정 타이밍은 게임과 "
                 "디맥냥이에 똑같이 넣어야 해요. 거의 다 100%만 나오면 일부러 살짝 어긋나게 쳐서 90%를 내면 빨라요 "
                 "(그 뒤에는 [초기화]를 눌러야 판정 타이밍 추천에 안 섞여요).\n\n"
                 "모니터·주사율·해상도·창 모드를 바꾸면 다시 맞춰 주세요. 배속이나 버튼, 키보드를 바꾼 것은 괜찮아요.")

    def on_zero_help(self):
        """[?]: 영점 설명을 작은 창으로 (탭 안에 펼치면 화면을 밀어내서)"""
        try:
            if getattr(self, "_zhelp_win", None) is not None and self._zhelp_win.winfo_exists():
                self._zhelp_win.lift()
                return
        except Exception:
            pass
        top = self._zhelp_win = tk.Toplevel(self.root)
        top.title("영점이란?")
        top.configure(bg=pal.BG)
        look.window(top)
        top.attributes("-topmost", True)
        for i, para in enumerate(self.ZERO_HELP.split("\n\n")):
            tk.Label(top, text=para, bg=pal.BG, fg=pal.OKC if i == 0 else pal.FG, font=(FONT, 10, "bold" if i == 0 else "normal"),
                     justify="left", anchor="w", wraplength=540).pack(fill="x", padx=14, pady=(10 if i == 0 else 4, 2))
        Btn(top, text="닫기", command=top.destroy, bg=pal.BTN, fg=pal.FG, relief="flat",
                  font=(FONT, 9), padx=10).pack(anchor="e", padx=14, pady=10)

    def on_zero_run(self):
        """[영점 조절하기] / [그만두기]"""
        if self.ses.zero_run_on():
            self.ses.stop_zero_run()
            self.set_status(msg="영점 조절을 그만뒀어요 (지금 영점 %+.1f ms 그대로)" % float(self.cfg.get("calib_ms", 0.0)))
        else:
            self.ses.start_zero_run()
            self.set_status(msg="영점 조절을 시작해요. 곡이 끝날 때마다 추천이 떠요. 하드 판정으로 평소대로 두세 판이면 돼요")
        self.ctrl.save_cfg()
        self.refresh()

    def on_zero_apply(self):
        """영점 조절 중 [보정 적용]: 추천값으로 (범위가 충분히 좁으면 맞춤 완료)"""
        st = self.ses.apply_zero_run()
        if "best" not in st or st.get("amb"):
            self.set_status(msg="아직 적용할 추천이 없어요. 한 판 더 쳐 주세요.")
        elif st.get("at_end"):
            self.set_status(msg="맞는 값을 못 찾아서 적용하지 않았어요. 판정 종류와 판정 타이밍이 게임과 같은지 봐 주세요.")
        elif st.get("done"):
            self.set_status(msg="영점 %+.1f ms로 맞췄어요. 영점 조절 끝!" % st["best"])
        else:
            self.set_status(msg="영점 %+.1f ms 적용 (범위 ±%.1f ms라 몇 판 더 치면 더 정확해져요)" % (st["best"], st["half"]))
        self.ctrl.save_cfg()
        self.refresh()

    def _show_zbar(self):
        on = self.ses.zero_run_on()
        try:
            for w in (self.btn_zrun, self.btn_zrun2):
                self._cfg(w, text="영점 조절 그만두기" if on else "영점 조절하기")
        except Exception:
            pass
        if not on:
            if self._zbar_on:
                self.zbar.pack_forget()
                self._zbar_on = False
            return
        z = self.ses.zero_run_state()
        ok = bool(z.get("done") and z.get("inside"))
        self._cfg(self.lbl_zbar, text=("영점 %+.1f이 잘 맞아요 (%d판, 맞는 범위 %+.1f ±%.1f). [끝내기]를 누르면 돼요" % (
            z["cur"], z["n"], z["best"], z["half"])) if ok else self.ses.zero_run_text(z))
        self._cfg(self._zstop_btn, text="끝내기" if ok else "그만두기")
        can = "best" in z and not z.get("amb") and not z.get("at_end") and not z.get("inside")      # 적용할 추천이 있을 때만 [보정 적용]
        if can != bool(self._zapply_btn.winfo_manager()):
            if can:
                self._zapply_btn.pack(side="left", padx=2, before=self._zstop_btn)
            else:
                self._zapply_btn.pack_forget()
        if not self._zbar_on:
            self.zbar.pack(fill="x", padx=16, pady=3)
            self._zbar_on = True

    def on_apply_suggest(self):
        self.ses.apply_suggestion()
        self.ctrl.save_cfg()
        self.refresh()

    def on_dismiss(self):
        self.ses.dismiss_suggestion()
        self.refresh()

    def _show_banner(self):
        sg = self.ses.suggest
        if sg is None:
            if self._banner_on:
                self.banner.pack_forget()
                self._banner_on = False
            return
        b, lo, hi, n = sg
        cur = float(self.cfg.get("calib_ms", 0.0))
        self.lbl_banner.configure(
            text="영점을 %+.1f → %+.1f로 바꾸는 게 좋아요\n결과 화면 %d곡으로 보니 맞는 범위가 %+.1f ~ %+.1f예요." % (cur, b, n, lo, hi))
        if not self._banner_on:
            self.banner.pack(fill="x", padx=16, pady=3)
            self._banner_on = True

    def on_load(self):
        self._pick_record(lambda *r: RecordViewer(self, *r))

    def on_replay(self):
        """방금 끝난 곡 리플레이"""
        from . import replay
        return replay.open_last(self)

    def on_replay_file(self):
        """저장한 기록을 골라 리플레이"""
        self._pick_record(self._show_replay)

    def _show_replay(self, name, cfg, songs):
        """여러 곡이 들어 있으면 곡을 고를 수 있게 기록 보기 창으로"""
        if len(songs) > 1:
            RecordViewer(self, name, cfg, songs)
            return
        from . import replay
        replay.open_song(self, songs[0], cfg, name.replace("_raw.csv", ""))

    def _show_coach(self, name, cfg, songs):
        """고른 곡의 오답노트. 여러 곡이 들어 있으면 곡을 고를 수 있게 기록 보기 창으로"""
        if len(songs) > 1:
            RecordViewer(self, name, cfg, songs)
            return
        from . import record
        from .session import SongView
        w = dict(record.list_songs(record.record_dir(self.cfg))).get(name, name.replace("_raw.csv", "")).split(" · ")
        from . import replay
        make = SongView(songs[0], cfg).report
        CoachWindow(self, make=make, cfg=cfg, title="%s (%s)" % (w[-1], w[0]) if len(w) > 1 else w[0],
                    replay=lambda: replay.open_song(self, songs[0], cfg, name.replace("_raw.csv", ""), make),
                    at=(songs[0]["start"], record.when_of(name)))

    def on_songs(self):
        """[곡 목록 갱신]: 새 팩이 나왔을 때 곡 이름을 제대로 알아보게"""
        from . import songs
        if getattr(self, "_songs_busy", False):
            return
        self._songs_busy, res = True, {}

        def work():
            try:
                res["r"] = songs.refresh()
            except PermissionError:
                res["err"] = "곡 목록을 저장하지 못했어요. 디맥냥이 폴더에 쓸 수 있는지 봐 주세요."
            except OSError:                                # 인터넷이 안 됨 (받는 쪽 오류도 여기로 옴)
                res["err"] = "곡 목록을 받지 못했어요. 인터넷 연결을 확인하고 다시 눌러 주세요."
            except Exception:
                C.log_error("곡 목록 갱신")
                res["err"] = "받은 곡 목록이 이상해서 넣지 않았어요. 지금 목록을 그대로 써요."
        th = threading.Thread(target=work, daemon=True)

        def wait():
            if th.is_alive():
                self.root.after(30, wait)
                return
            self._songs_busy = False
            if "err" in res:
                self.set_status(msg=res["err"])
                return
            new, n = res["r"]
            self.set_status(msg="새 곡 %d개를 넣었어요: %s%s" % (len(new), ", ".join(new[:5]), " …" if len(new) > 5 else "") if new else
                            "곡 목록이 최신이에요. (%d곡)" % n)
        self.set_status(msg="곡 목록을 받는 중…")
        th.start()
        self.root.after(30, wait)

    SONG_BOX = "친 곡 목록"

    def _song_box(self, parent, then):
        """그동안 친 곡 목록: 펼쳐서 누르면 바로 그 곡을 읽어 then(파일 이름, 설정, 곡들)"""
        from . import record
        ttk.Style().configure("Song.TCombobox", postoffset=(0, 0, 130, 0))     # 펼친 목록은 칸보다 넓게 (긴 곡 이름)
        cb = ttk.Combobox(parent, state="readonly", width=26, height=18, font=(FONT, 9), style="Song.TCombobox")
        cb.set(self.SONG_BOX)
        files = []

        def fill():                                        # 펼칠 때마다 새로 (방금 친 곡도 나오게)
            rows = record.list_songs(record.record_dir(self.cfg))
            files[:] = [f for f, _ in rows]
            cb.configure(values=[t for _, t in rows] or ["저장된 곡이 없어요"])
            pop = cb.tk.call("ttk::combobox::PopdownWindow", cb)
            cb.tk.call("%s.f.l" % pop, "configure", "-justify", "left")

        def pick(e):
            i = cb.current()
            cb.set(self.SONG_BOX)
            cb.selection_clear()
            if 0 <= i < len(files):
                self._read_record(os.path.join(record.record_dir(self.cfg), files[i]), then)
        cb.configure(postcommand=fill)
        cb.bind("<<ComboboxSelected>>", pick)
        cb.bind("<MouseWheel>", lambda e: "break")         # 펼치지 않고 휠만 굴려서 곡이 열리지 않게
        return cb

    def _pick_record(self, then):
        """저장한 기록을 골라 then(파일 이름, 설정, 곡들). 읽는 데 0.2~0.5초 걸려 따로 읽는다 (창이 멈추지 않게)"""
        from . import record
        if getattr(self, "_load_busy", False):             # 읽는 중에 또 눌러도 하나만
            return
        rd = record.record_dir(self.cfg)
        p = filedialog.askopenfilename(initialdir=rd if os.path.isdir(rd) else C.app_dir(), title="저장한 기록 불러오기",
                                       filetypes=[("분석기 기록", "*.csv"), ("모든 파일", "*.*")])
        if not p:
            return
        if not p.endswith("_raw.csv"):                     # 결과 CSV를 골랐으면 같은 이름의 진단 기록을 찾음
            q = p[:-4] + "_raw.csv"
            if os.path.exists(q):
                p = q
        self._read_record(p, then)

    def _read_record(self, p, then):
        from .session import replay_raw
        if getattr(self, "_load_busy", False):
            return
        self._load_busy, res = True, {}

        def work():
            try:
                res["r"] = replay_raw(p)
            except Exception as e:
                res["err"] = e
        th = threading.Thread(target=work, daemon=True)

        def wait():
            if th.is_alive():
                self.root.after(20, wait)
                return
            self._load_busy = False
            self.set_status(msg="")
            if "err" in res:
                messagebox.showerror("기록 불러오기", "불러오지 못했어요: %s" % (res["err"],))
            elif not res["r"][1]:
                messagebox.showinfo("기록 불러오기", "이 기록에는 끝까지 친 곡이 없어요.")
            else:
                then(os.path.basename(p), *res["r"])
        self.set_status(msg="기록을 불러오는 중…")
        th.start()
        self.root.after(20, wait)

    def on_game_calib(self):
        GameCalibDialog(self)

    def on_coach(self):
        """방금 끝난 곡의 오답노트 (곡이 끝난 뒤 계산 — 플레이 중 부하 없음)"""
        CoachWindow(self)

    # ------------------------------------------------------------ 키 설정
    def on_keys(self):
        KeyDialog(self)

    play_key = None              # 다른 창이 키를 먼저 받아야 할 때 그 창의 함수

    def key_event(self, kid, is_down, t=None):
        """키 입력 프로세스에서 온 키 (바인딩 대기 중이거나 리플레이에서 직접 치는 중이면 여기서 소비)"""
        if self.play_key is not None and t is not None and self.play_key(kid, is_down, t):
            return True                             # 연습으로 친 키는 실제 플레이 기록에 넣지 않음
        kw = getattr(self, "key_watch", None)       # 키 설정 창이 열려 있으면 '방금 누른 키' 표시
        if kw is not None and is_down:
            try:
                kw(kid)
            except Exception:
                pass
        if self.bind_req is not None and is_down:
            cb = self.bind_req
            self.bind_req = None
            cb(kid)
            return True
        return False

    # ------------------------------------------------------------ 표시
    def set_status(self, **kw):
        self.status.update(kw)

    def _cfg(self, w, **kw):
        """글자·색이 바뀔 때만 다시 그리기 (0.5초마다 같은 글자를 다시 넣으면 창 배치를 매번 다시 계산해 버벅임)"""
        last = self._cfg_last.get(id(w))
        if last == kw:
            return
        self._cfg_last[id(w)] = kw
        w.configure(**kw)
        if "text" in kw and getattr(w, "samples", None):
            self._fit(w)

    def refresh(self):
        try:
            self._apply_zero_preset()      # 버튼 모드가 바뀌면 그 버튼의 영점으로 (인디케이터에 쓰이므로 치는 중에도)
        except Exception:
            pass
        try:
            self._show_banner()
        except Exception:
            pass
        try:
            self._show_zbar()
        except Exception:
            pass
        if self.cfg.get("auto_mode") and getattr(self, "_painted_mode", None) != self.cfg.get("mode"):
            self._painted_mode = self.cfg.get("mode")      # 자동 판별: 곡 중간에 8B(트리거 노트)로 바뀌어도 버튼 색 맞춤
            try:
                self._paint_mode()
            except Exception:
                pass
        try:
            self._show_chk()
        except Exception:
            pass
        try:
            self._show_kbar()
        except Exception:
            pass
        try:
            adv = getattr(self.ses, "advice", None)
            if adv:
                self._cfg(self.lbl_adv, text=adv)
                if not self._adv_on:
                    self._advcard.card.pack(fill="x", padx=2, pady=5, before=self._morecard.card)
                    self._adv_on = True
            elif self._adv_on:
                self._advcard.card.pack_forget()
                self._adv_on = False
        except Exception:
            pass
        try:   # 다른 곳(게임 결과 보정, 보정 적용 등)에서 바뀐 영점 보정값을 칸에 반영 (입력 중이면 건드리지 않음)
            if self.root.focus_get() not in (self.sp_calib, self.sp_calib2):
                cb = round(float(self.cfg.get("calib_ms", 0.0)), 1)
                if abs(float(self.var_calib.get()) - cb) > 0.05:
                    self.var_calib.set(cb)
        except Exception:
            pass
        try:
            from .ind_state import bar_range
            fs = self.ses.fs_range()
            if self.indicator is not None and self.indicator.moving:
                self._cfg(self.lbl_range, text="이동 중: 막대를 끌어서 옮기기 (기어 가운데 근처에서 자동으로 딱 맞춰짐) · "
                                              "막대를 한 번 클릭한 뒤 방향키 1px, Shift+방향키 10px · 휠 = 폭")
            else:
                t = "막대 양끝 ±%.0f ms (FAST/SLOW 범위 ±%.1f에 맞춰 자동)" % (bar_range(self.cfg, fs), fs)
                if self.obs is not None:
                    from .obs_server import obs_size
                    if self.obs.error:
                        t += "\nOBS: " + self.obs.error
                    elif self.obs.running:
                        w, h = obs_size(self.cfg)
                        con = " · 연결됨" if self.obs.hub and self.obs.hub.clients > 0 else ""
                        t += "\nOBS 주소 %s · 브라우저 소스 크기 %d × %d (크기 100%% = 원래 인디케이터와 같음, OBS에서 늘리거나 줄이지 말고 '크기 %%'로)%s" % (
                            self.obs.url, w, h, con)
                self._cfg(self.lbl_range, text=t)
        except Exception:
            pass
        # 곡 중(결과 화면 전)에는 통계·그래프·표를 계산하지도 그리지도 않음 (인디케이터 스터터링 방지).
        # 상태줄과 '이번 곡 FAST/SLOW'(가벼움)만 갱신하고, 결과 화면을 읽으면 한 번에 그린다.
        playing = self.ses.in_song()
        s = {"mode": self.ses.active_mode(), "overall": {}} if playing else self.ses.stats()
        o = s["overall"]
        win = float(self.cfg.get("window_ms", 41.6))
        js = int(self.cfg.get("judge_setting_ms", 0))
        out = int(self.cfg.get("output_setting_ms", 0))
        self._show_status(s["mode"] or self.cfg.get("mode"))
        big, eye = self.lbl_big, self.cfg.get("measure", "eye") == "eye"
        self._cfg(self.lbl_rec_t, text="추천 판정 타이밍" if eye else "추천 출력 타이밍 (귀판정)")
        self._cfg(self.lbl_now, text="지금 %+d" % (js if eye else out))
        # FAST/SLOW 개수는 곡마다 0부터 (다른 값은 모을수록 정확해지는 값이라 [초기화] 전까지 누적)
        sf = self.ses.song_fs()
        sc = sf[3] if sf and len(sf) > 3 else None
        self._cfg(big["fast"], text=str(sf[0]) if sf else "-")
        self._cfg(big["slow"], text=str(sf[1]) if sf else "-")
        self._cfg(big["rate"], text="%.2f%%" % sc["rate"] if sc else "-")
        self._cfg(big["rate_n"], text="예상 정확도" + (" · %s점" % format(sc["score"], ",") if sc and not playing else ""))
        self._cfg(self.lbl_in, text="%d노트 · ±%.1f ms 밖만 셈" % (sf[2], self.ses.fs_range()) if sf else "")
        if playing:
            self.ses.trust = None                       # 앞 곡 것
        self._cfg(self.lbl_trust, text=self.ses.trust or "")
        if self.ses.trust and not self.lbl_trust.winfo_manager():
            self.lbl_trust.pack(fill="x", pady=(8, 0))
        elif not self.ses.trust and not playing:
            self.lbl_trust.pack_forget()
        if playing:
            for k in ("song", "all"):
                self._cfg(big["rec_" + k], text="-")
            self._cfg(self.lbl_rec, text="치는 중이에요. 결과 화면이 나오면 계산해요.")
            self._show_rec(None)
            return
        cb = float(self.cfg.get("calib_ms", 0.0))
        zs = self.ses.zero_status()
        self._cfg(self.lbl_zero, text="영점 %+.1f · %s" % (cb, zs.replace("영점 ", "")),
                  fg=pal.GREEN if zs.startswith("영점 맞춤") else pal.DIM)
        self._cfg(self.lbl_zero2, text=zs)
        if bool(self.cfg.get("geometry")) == self._hello_on:      # 영역 보정 전에만 '처음이세요?'
            self._hello_on = not self._hello_on
            if self._hello_on:
                self.hello.pack(fill="x", padx=2, pady=5, before=self._hero)
            else:
                self.hello.pack_forget()
        if not o.get("n"):
            self._cfg(self.lbl_line, text="아직 기록이 없어요", fg=pal.DIM, font=(FONT, 16, "bold"))
            for w in (self.lbl_side, self.lbl_spread, self.lbl_margin, self.lbl_sync):
                self._cfg(w, text="")
            for k in ("song", "all"):
                self._cfg(big["rec_" + k], text="-")
                self._cfg(big["rec_%s_n" % k], text="이 곡만 보면" if k == "song" else "모은 기록 전체")
            self._cfg(self.lbl_rec, text="곡을 결과 화면까지 치면 여기에 나와요.")
            self._show_rec(None)
            if self._line_v is not None:
                self._line_v = None
                self._draw_line()
            self._draw_graph(None, win)
            self._fill_tree(s, win)
            return
        mj = o["median_j"]                 # 판정 기준 중심 (보정값 포함)
        self._cfg(self.lbl_line, text="%s ms" % fmt_ms(mj), font=(FONT, 30, "bold"),
                  fg=pal.EARLY if mj < -2 else pal.LATE if mj > 2 else pal.FG)
        self._cfg(self.lbl_side, text="빠르게 쳐요" if mj < -2 else "늦게 쳐요" if mj > 2 else "딱 맞아요",
                  fg=pal.EARLY if mj < -2 else pal.LATE if mj > 2 else pal.GREEN)
        self._cfg(self.lbl_spread, text="흔들림 ±%.1f ms" % o["robust_std"])
        lv = (round(mj, 1), round(o["robust_std"], 1), win)
        if self._line_v is None or lv != self._line_k:
            self._line_k, self._line_v = lv, lv[:2]
            self._draw_line()

        def rec_of(oo):
            """(추천값, 지금과의 차이). 귀판정: 판정 타이밍은 그대로 두고 출력 타이밍 = 판정 타이밍 + n 으로 알려 줌"""
            d_ = oo["best_setting"] - js
            return (oo["best_setting"], d_) if eye else (out - d_, d_)
        so = s.get("song")
        so = so if so and so.get("n") and "best_setting" in so else None
        for k, oo, nm in (("song", so, "이 곡만 보면"), ("all", o, "모은 기록 전체")):
            self._cfg(big["rec_" + k], text="%+d" % rec_of(oo)[0] if oo else "-")
            self._cfg(big["rec_%s_n" % k], text=nm + (" · 예상 %.2f%%" % oo.get("rate_best", 0.0) if oo else ""))
        v, d = rec_of(o)
        near = abs(d) <= 2                 # 판정선의 '딱 맞아요'와 같은 기준
        self._show_rec(None if near else ("judge" if eye else "out", v))
        good = "지금 설정이 잘 맞아요. 그대로 두면 돼요."
        def way(v, js):
            return ("게임과 디맥냥이의 판정 타이밍을 둘 다 %+d로 바꾸면 내 평균이 가운데로 와요" % v if eye else
                    "게임과 디맥냥이의 출력 타이밍을 둘 다 %+d로 바꾸면 돼요 (판정 타이밍 %+d %s %d)" % (
                        v, js, "+" if v - js >= 0 else "−", abs(v - js)))
        more = "\n흔들림이 큰 편이라 설정만으로는 다 못 줄여요. 오답노트도 같이 봐 주세요." if o["robust_std"] > win / 2 else ""
        self._cfg(self.lbl_rec, text=(good if near else way(v, js)) + more)
        self._hold(self.lbl_rec, good + more, way(-100, 100) + more)      # 화살표를 누르는 동안 줄 수가 바뀌지 않게
        lat = self.ses.lat[-50:]
        self._cfg(self.lbl_margin, text="모은 기록 %d노트 · 지금 설정 예상 %.2f%% · 추천값일 때 여유: 빠른 쪽 %.0f / 느린 쪽 %.0f ms" % (
            o["n"], o.get("rate_now", 0.0), o["margin_early"], o["margin_late"]))
        self._cfg(self.lbl_sync, text="출력 타이밍 = 판정 타이밍 %s %d · 화면 기준 평균 %s ms%s" % (
            "+" if out - js >= 0 else "−", abs(out - js), fmt_ms(o["mean_e"]),
            (" · 누르고 표시까지 %.1f ms" % (sorted(lat)[len(lat) // 2])) if lat else ""))
        self._draw_graph(s["hist"], win)
        self._fill_tree(s, win)

    def _show_status(self, mode):
        """위쪽 상태 한 줄(점 색 + 짧은 글)과 아래쪽 알림 글"""
        st, warn = self.status, ""
        if 0 < st["fps"] < 55:
            warn = "화면 캡처가 느려요 (초당 %.0f장)" % st["fps"]
        else:
            # 캡처 스레드가 시각을 따로 찍으므로 분석이 느려도 시각은 정확. 게임이 화면 주사율보다 빠르게 그리면 건너뛰는 건 정상.
            # 실제로 분석한 프레임이 초당 90개 아래로 떨어질 때만 알림
            done = st["fps"] * (1.0 - min(1.0, st["skip"]))
            if st["fps"] > 0 and done < 90 and st["speed"] > 0.05:   # 결과·선곡 화면(노트 없음)에선 알리지 않음
                warn = "분석하는 화면이 적어요 (초당 %.0f장, PC가 바빠요)" % done
        try:   # 노트 하나가 둘로 쪼개져 잡히는 스킨(고리 모양 동그란 노트) 알림
            m_ = self.ses.active_mode()
            mt_ = self.ses.matchers.get(m_) if m_ else None
            if (mt_ is not None and not self.cfg.get("ring_notes") and mt_.phantom > 40
                    and mt_.phantom > 0.15 * (len(mt_.hits) + 1)):
                warn = "노트가 둘로 쪼개져 보여요. 동그란 노트 스킨이면 [설정]에서 '동그란 노트'를 켜 주세요"
        except Exception:
            pass
        no_geo = not self.cfg.get("geometry")
        bad = no_geo or st["keys"] in ("꺼짐", "오류")
        if no_geo:
            t = "아직 게임 화면을 안 맞췄어요"
        else:
            t = "%s 분석 중 · 화면 %.0f fps · 키 입력 %s" % (mode, st["fps"], st["keys"])
            if self.cfg.get("detail_view") and st["speed"] > 0.05:
                t += " · 노트 속도 %.2f px/ms" % st["speed"]
                try:
                    nv, vr = self.ses.speed_changes()
                    if nv:
                        t += " · 변속 %d회 (%.2f~%.2f)" % (nv, vr[0], vr[1])
                except Exception:
                    pass
        self._cfg(self.lbl_dot, fg=pal.LATE if bad and not no_geo else pal.WARN if warn or bad else
                  pal.GREEN if st["fps"] > 0 else pal.OFF)
        self._cfg(self.lbl_status, text=t)
        tx = "\n".join(x for x in (("⚠ " + warn) if warn else "", st["msg"]) if x)
        self._cfg(self.lbl_msg, text=tx)
        if tx and not self.lbl_msg.winfo_manager():
            self.lbl_msg.pack(fill="x", padx=16, pady=(7, 8))
        elif not tx and self.lbl_msg.winfo_manager() and not self.ses.in_song():     # 치는 중에는 화면을 들썩이지 않음
            self.lbl_msg.pack_forget()

    def on_graph(self):
        self.cfg["graph"] = self.graph_var.get()
        self.ctrl.save_cfg()
        self.refresh()

    def on_song_end(self):
        """결과 화면으로 곡이 끝났을 때 (그래프가 그 곡 전체를 보여주도록 다시 그림)"""
        self.refresh()

    def _set_all_view(self, on):
        """2개 같이 보기: 통계표를 숨기고 그래프 2개를 세로로"""
        if on == self._all_view:
            return
        self._all_view = on
        if on:
            self.tree.pack_forget()
            self.lbl_graph.pack_forget()          # 같이 보기는 제목이 그래프 안에 있어 설명 줄이 비어 있음 → 자리 아끼기
            self.cv2.pack(padx=6, pady=2, fill="x", after=self.cv)
        else:
            self.cv2.pack_forget()
            self.lbl_graph.pack(fill="x", padx=8, before=self.cv)
            self.tree.pack(fill="both", expand=True, padx=6, pady=4, after=self.cv)

    def _draw_graph(self, hist, win):
        g = self.graph_var.get()
        two = GRAPH_NAMES.index(g) >= 4 if g in GRAPH_NAMES else False
        self._set_all_view(two)
        H = self._t_graph.winfo_height()
        if H > 200:                      # 창 높이에 맞춰 그래프 키우기 (같이 보기면 둘이 나눠 가짐)
            room = H - 90
            if g == GRAPH_NAMES[G_FLOW_PAT]:   # 패턴 분류가 다 보이게 먼저 자리를 주고, 남은 곳을 곡 흐름과 밀도가 6:4로
                n = len(self._pattern_rows() or ())
                self._pat_room = min(26 + n * self.BAND_ROW_BIG, max(26 + n * self.BAND_ROW_H, room - 190)) if n else 34
                rest = room - self._pat_room
                self._cv_base_h = max(110, min(220, rest * 6 // 10))
                self._cv_den_h = max(80, min(130, rest * 4 // 10))
            else:
                self._pat_room = None
                self._cv_base_h = max(120, min(300, room // 2 if two else int(room * 0.45)))
            if not two and int(self.cv["height"]) != self._cv_base_h:
                self.cv.configure(height=self._cv_base_h)
        # 기록·설정·그래프 종류·창 크기가 그대로면 다시 그리지 않음 (통계는 바뀌면 새 dict라 hist도 새 것)
        c = self.cfg
        key = (g, id(hist), win, id(getattr(self.ses, "coach_last", None)), self.cv.winfo_width(), self.cv.winfo_height(), self.cv2.winfo_width(),
               self.cv2.winfo_height(), c.get("judge_setting_ms"), c.get("calib_ms"), c.get("fs_ms"),
               c.get("output_setting_ms"), c.get("measure"), len(self.ses.results), self.ses.song_end,
               len(self.ses.past), self.ses.active_mode(), self._t_graph.winfo_height(), getattr(self, "_cv_base_h", 0),
               getattr(self, "_cv_den_h", 0), getattr(self, "_pat_room", 0))
        if key == self._graph_key and hist is self._graph_ref:
            return
        self._graph_key, self._graph_ref = key, hist
        try:
            self.cv.delete("all")
            self.cv2.delete("all")
            self.lbl_graph.configure(text=self._draw_choice(g, self.cv, self.cv2, win, hist, titles=False) or "")
            self._show_patterns(g, win)
        except Exception as e:          # 그래프 오류로 창 전체가 멈추지 않게
            self.cv.delete("all")
            self.lbl_graph.configure(text="그래프 오류: %r" % (e,))

    def _show_patterns(self, g, win):
        """곡 흐름 그래프를 볼 때만, 맨 아래 곡 흐름(또는 밀도) 밑에 패턴 띠"""
        i = GRAPH_NAMES.index(g) if g in GRAPH_NAMES else 0
        ok = False
        if i == 1:
            ok = self._draw_patterns(self.cv_pat, self.ses.flow_points()[1], win)
        elif i == G_FLOW_PAT:
            ok = self._draw_patterns(self.cv_pat, self.ses.flow_points()[1], win, title=True,
                                     empty_msg=PAT_WAIT)
        if ok:
            self.cv_pat.pack(padx=6, pady=(0, 2), fill="x", after=self.cv)     # 곡 흐름 바로 밑
        elif not ok and self._pat_shown:
            self.cv_pat.pack_forget()
        self._pat_shown = ok

    def _fill_tree(self, s, win):
        if s is self._tree_ref and win == self._tree_win:
            return                        # 통계가 그대로면 표를 다시 채우지 않음
        self._tree_ref, self._tree_win = s, win
        t = self.tree
        t.delete(*t.get_children())
        def row(name, o, etc=""):
            if not o.get("n"):
                return
            t.insert("", "end", text=name, values=(
                o["n"], fmt_ms(o["median_j"]), "±%.1f" % o["robust_std"], o["fast"], o["slow"],
                "%.1f%%" % (o["in_now"] * 100), etc))
        for g, o in sorted(s["groups"], key=lambda x: x[0]):
            row("■ " + g, o)
        for m, ch, keys, o, miss in s["channels"]:
            chat = sum(s["chatter"].get(k, 0) for k in keys)
            kn = "/".join(key_name(k) for k in keys) or "?"
            row("  %s %s" % (kn, C.CH_LABEL.get(ch, ch)), o, "%d / %d" % (miss, chat))


class KeyDialog:
    def __init__(self, app: App):
        self.app = app
        top = self.top = tk.Toplevel(app.root)
        top.title("키 설정")
        top.configure(bg=pal.BG)
        look.window(top)
        top.attributes("-topmost", True)
        f = tk.Frame(top, bg=pal.BG)
        f.pack(fill="x", padx=10, pady=8)
        tk.Label(f, text="모드", bg=pal.BG, fg=pal.FG, font=(FONT, 10)).pack(side="left")
        self.var_m = tk.StringVar(value=(app.ses.active_mode() or "8B"))
        cb = ttk.Combobox(f, textvariable=self.var_m, values=C.MODES, width=5, state="readonly")
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.draw())
        tk.Label(f, text="'추가'를 누르고 원하는 키를 누르세요. 한 레인에 키 여러 개 가능.",
                 bg=pal.BG, fg=pal.DIM, font=(FONT, 9)).pack(side="left", padx=6)
        # 방금 누른 키 + 차례로 지정 (v0.6.2): 내 키가 무엇으로 잡히는지 바로 보고, 레인 순서대로 한 번에 지정
        f2 = tk.Frame(top, bg=pal.BG)
        f2.pack(fill="x", padx=10, pady=(0, 6))
        self.lbl_last = tk.Label(f2, text="방금 누른 키: (아무 키나 눌러 보세요)", bg=pal.BTN, fg=pal.OKC,
                                 font=(FONT, 10, "bold"), width=28, anchor="w")
        self.lbl_last.pack(side="left")
        self.btn_seq = Btn(f2, text="레인 순서대로 지정", hold=("그만",), command=self.seq_start, bg=pal.BTN, fg=pal.FG,
                                 relief="flat", font=(FONT, 9))
        self.btn_seq.pack(side="left", padx=6)
        self.lbl_seq = tk.Label(f2, text="", bg=pal.BG, fg=pal.OKC, font=(FONT, 10, "bold"))
        self.lbl_seq.pack(side="left", padx=4)
        self.seq = None
        app.key_watch = self.on_any_key
        top.protocol("WM_DELETE_WINDOW", self.close)
        self.body = tk.Frame(top, bg=pal.BG)
        self.body.pack(fill="both", padx=10, pady=(0, 10))
        self.draw()

    def on_any_key(self, kid):
        m = self.var_m.get()
        km = self.app.cfg["modes"][m]["keymap"]
        lanes = [C.CH_LABEL.get(c, c) for c, ks in km.items() if (kid in ks if isinstance(ks, list) else kid == ks)]
        self.lbl_last.configure(text="방금 누른 키: %s%s" % (key_name(kid), ("  → " + ", ".join(lanes)) if lanes
                                                             else "  (이 모드에선 안 씀)"))

    def seq_start(self):
        """레인 1번부터 차례로: 누른 키가 그 레인의 키가 된다 (원래 키는 바뀜). 다시 누르면 그만"""
        if self.seq is not None:
            self.seq_stop("그만뒀어요")
            return
        m = self.var_m.get()
        self.seq = (m, list(C.mode_channels(m)), 0)
        self.btn_seq.configure(text="그만")
        self._seq_next()

    def _seq_next(self):
        m, chs, i = self.seq
        if i >= len(chs):
            self.seq_stop("다 지정했어요")
            return
        self.lbl_seq.configure(text="%s 키를 누르세요 (%d/%d)" % (C.CH_LABEL.get(chs[i], chs[i]), i + 1, len(chs)))

        def got(kid):
            if self.seq is None:
                return
            km = self.app.cfg["modes"][m]["keymap"]
            for c2, ks in km.items():                  # 다른 레인에 쓰던 키면 거기서 뺌
                if isinstance(ks, list) and kid in ks and c2 != chs[i]:
                    ks.remove(kid)
            km[chs[i]] = [kid]
            self.app.ctrl.save_cfg()
            self.app.ses.update_keymap()
            self.draw()
            self.seq = (m, chs, i + 1)
            self._seq_next()
        self.app.bind_req = got

    def seq_stop(self, msg):
        self.seq = None
        self.app.bind_req = None
        self.btn_seq.configure(text="레인 순서대로 지정")
        self.lbl_seq.configure(text=msg)

    def close(self):
        self.app.key_watch = None
        self.app.bind_req = None
        self.top.destroy()

    def draw(self):
        for w in self.body.winfo_children():
            w.destroy()
        m = self.var_m.get()
        mc = self.app.cfg["modes"][m]
        for i, ch in enumerate(C.mode_channels(m)):
            keys = mc["keymap"].get(ch, [])
            if isinstance(keys, str):
                keys = [keys]
            tk.Label(self.body, text=C.CH_LABEL[ch], bg=pal.BG, fg=pal.FG, font=(FONT, 10), width=11,
                     anchor="w").grid(row=i, column=0, sticky="w", pady=2)
            lab = tk.Label(self.body, text=" / ".join(key_name(k) for k in keys) or "(없음)", bg=pal.BTN,
                           fg=pal.FG, font=(FONT, 10), width=16, anchor="w")
            lab.grid(row=i, column=1, padx=4)
            Btn(self.body, text="추가", command=lambda ch=ch, lab=lab: self.listen(m, ch, lab),
                      bg=pal.BTN, fg=pal.FG, relief="flat", font=(FONT, 9)).grid(row=i, column=2, padx=2)
            Btn(self.body, text="지우기", command=lambda ch=ch: self.clear(m, ch),
                      bg=pal.BTN, fg=pal.FG, relief="flat", font=(FONT, 9)).grid(row=i, column=3, padx=2)
            gv = tk.StringVar(value=mc["groups"].get(ch, ""))
            e = tk.Entry(self.body, textvariable=gv, width=8, bg=pal.BTN, fg=pal.FG, insertbackground=pal.FG,
                         relief="flat", font=(FONT, 10), justify="center")
            e.grid(row=i, column=4, padx=4)
            e.bind("<FocusOut>", lambda ev, ch=ch, gv=gv: self.set_group(m, ch, gv.get()))
            e.bind("<Return>", lambda ev, ch=ch, gv=gv: self.set_group(m, ch, gv.get()))
        tk.Label(self.body, text="오른쪽 칸 = 손 그룹 이름(통계 묶음)", bg=pal.BG, fg=pal.DIM,
                 font=(FONT, 9)).grid(row=99, column=0, columnspan=5, sticky="w", pady=(6, 0))

    def listen(self, m, ch, lab):
        lab.configure(text="키를 누르세요…", fg=pal.OKC)

        def done(kid):
            km = self.app.cfg["modes"][m]["keymap"]
            cur = km.get(ch, [])
            if isinstance(cur, str):
                cur = [cur]
            # 같은 모드 안에서 다른 레인에 쓰던 키면 거기서 뺀다
            for c2, ks in km.items():
                if isinstance(ks, list) and kid in ks and c2 != ch:
                    ks.remove(kid)
            if kid not in cur:
                cur.append(kid)
            km[ch] = cur
            self.apply()
        self.app.bind_req = done

    def clear(self, m, ch):
        self.app.cfg["modes"][m]["keymap"][ch] = []
        self.apply()

    def set_group(self, m, ch, g):
        self.app.cfg["modes"][m]["groups"][ch] = g.strip() or "기타"
        self.app.ctrl.save_cfg()

    def apply(self):
        self.app.ctrl.save_cfg()
        self.app.ses.update_keymap()
        self.draw()


class GameCalibDialog:
    """결과 화면으로 모은 곡들로 영점 보정 추천 (곡이 끝나면 결과 화면 숫자를 자동으로 읽어 모은다)"""

    def __init__(self, app: App):
        self.app = app
        top = self.top = tk.Toplevel(app.root)
        top.title("영점 보정 (결과 화면)")
        top.configure(bg=pal.BG)
        look.window(top)
        top.attributes("-topmost", True)
        msg = ("곡을 끝까지 치고 결과 화면이 뜨면 분석기가 MAX 100%~BREAK 숫자를 자동으로 읽어 여기에 모아요.\n"
               "3곡 이상 모이면, 곡마다 '게임의 100% 아닌 개수'와 노트마다 뜬 게임 FAST/SLOW 글자에 가장 잘 맞는\n"
               "영점 보정값과 그 범위를 계산해요 (100% 범위 ±41.67 ms, 경계 근처 노트가 많은 어려운 곡일수록 정확).\n"
               "더블클릭: 그 곡을 계산에서 빼기/넣기 · 모은 곡은 분석기를 껐다 켜도 남아요.")
        tk.Label(top, text=msg, bg=pal.BG, fg=pal.FG, font=(FONT, 10), justify="left").pack(padx=12, pady=(10, 6), anchor="w")
        cols = ("when", "mode", "n", "game", "brk", "now", "rec", "use")
        tv = self.tv = ttk.Treeview(top, columns=cols, show="headings", height=9)
        for c, t, w in zip(cols, ("시각", "모드", "노트", "게임 100%아님(래더=점수)", "BREAK", "분석기(지금)", "분석기(추천)", "계산"),
                           (88, 96, 52, 150, 54, 96, 96, 44)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor="center")
        tv.pack(padx=12, pady=4, fill="x")
        tv.bind("<Double-1>", self.toggle)
        self.res = tk.Label(top, text="", bg=pal.BG, fg=pal.OKC, font=(FONT, 11, "bold"), justify="left")
        self.res.pack(padx=12, pady=4, anchor="w")
        # 그룹별 (버튼 모드 × 게임 모드): 루머 확인용
        self.grp = tk.Label(top, text="", bg=pal.BG, fg=pal.FG, font=(FONT, 9), justify="left")
        self.grp.pack(padx=12, pady=(0, 4), anchor="w")
        # 영점을 바꾼 이력 (v0.6.2): 언제 얼마로 바꿨는지, 그때 화면 환경
        hist = (app.cfg.get("zero_hist") or [])[-5:]
        if hist:
            tk.Label(top, text="영점 바꾼 기록 (최근 %d개):\n" % len(hist) + "\n".join(
                "  %s  %s  %+.1f → %+.1f ms  (%s%s)" % (h["when"], h["label"], h["from"], h["to"], h["how"],
                                                       (", " + h["env"]) if h.get("env") else "")
                for h in reversed(hist)), bg=pal.BG, fg=pal.DIM, font=(FONT, 9), justify="left").pack(padx=12, anchor="w")
        tk.Label(top, text="버튼별로 영점을 따로 쓰려면 메인 창 [판정·영점] 탭의 '버튼별 영점 따로'에서 체크하세요. "
                           "[프리셋 사용]이면 게임 모드마다 영점도 따로 기억해요.",
                 bg=pal.BG, fg=pal.DIM, font=(FONT, 9)).pack(padx=12, anchor="w")
        b = tk.Frame(top, bg=pal.BG)
        b.pack(padx=12, pady=(2, 4), anchor="w")
        for t, c in (("추천값 적용", self.apply), ("모은 곡 비우기", self.forget), ("보정 해제(0)", self.clear),
                     ("닫기", top.destroy)):
            Btn(b, text=t, command=c, bg=pal.BTN, fg=pal.FG, relief="flat", font=(FONT, 9),
                      padx=8).pack(side="left", padx=3)
        f = tk.Frame(top, bg=pal.BG)
        f.pack(padx=12, pady=(2, 10), anchor="w")
        tk.Label(f, text="결과 화면을 못 읽었을 때: 방금 곡의 100% 아닌 개수(90%~1% 합, BREAK 제외)", bg=pal.BG, fg=pal.DIM,
                 font=(FONT, 9)).pack(side="left")
        self.vn = tk.IntVar(value=0)
        tk.Spinbox(f, from_=0, to=999, width=5, textvariable=self.vn, font=(FONT, 9), justify="center",
                   bg=pal.FIELD, fg=pal.FG, buttonbackground=pal.FIELD, insertbackground=pal.FG, relief="flat", buttonuprelief="flat",
                   buttondownrelief="flat", highlightthickness=1, highlightbackground=pal.LINE, highlightcolor=pal.OKC).pack(side="left", padx=4)
        numeric_only(f)
        Btn(f, text="직접 추가", command=self.manual, bg=pal.BTN, fg=pal.FG, relief="flat", font=(FONT, 9),
                  padx=6).pack(side="left")
        self._show()

    def _show(self, extra=""):
        ses, cfg = self.app.ses, self.app.cfg
        m = ses.active_mode() or cfg.get("mode")
        z = ses.zero_for(m)
        for i in self.tv.get_children():
            self.tv.delete(i)
        for i, r in enumerate(ses.results):
            zr = ses.zero_for(r.get("mode"))
            best = zr["best"] if zr else None
            if r.get("non100") is None and r.get("score") is not None:
                # 래더: 단계별 개수가 없어 점수로 비교 (게임 점수 / 지금 영점일 때 예상 점수 / 추천값일 때 예상 점수)
                g_, now_, rec_ = "%s점" % format(r["score"], ","), "%s점" % format(ses.predicted_score(r) or 0, ","), \
                    "-" if best is None else "%s점" % format(ses.predicted_score(r, best) or 0, ",")
            else:
                g_, now_ = r["non100"], ses.predicted_out(r)
                rec_ = "-" if best is None else ses.predicted_out(r, best)
            self.tv.insert("", "end", iid=str(i), values=(
                r.get("when", ""), r.get("mode", "") + {"래더": " 래더", "버서스 매치": " 버서스", "미션": " 미션"}.get(
                    r.get("gmode"), "") + {"hard": " 하드", "max": " 맥스", "custom": " 사용자"}.get(
                    r.get("judge", "normal"), ""), r.get("n", ""), g_,
                "-" if r.get("brk") is None else r["brk"], now_, rec_, "O" if r.get("use", True) else "-"))
        cb = float(cfg.get("calib_ms", 0.0))
        src = ses.calib_label(m)
        if z is None or z.get("n", 0) < 1:
            txt = "[%s] 모은 곡 없음 · 지금 영점 보정 %+.1f ms" % (src, cb)
        elif z.get("ambiguous"):
            txt = ("아직 정할 수 없어요: %s ms가 비슷하게 맞아요 (%d곡)\n"
                   "'100%% 아닌 개수'만으로는 FAST 쪽으로 밀린 값과 SLOW 쪽으로 밀린 값을 못 가려요. "
                   "곡을 더 모으거나, 게임 FAST/SLOW 표시를 켜고 치면 정해져요. 지금 %+.1f ms" % (
                       " / ".join("%+.1f" % v for v in z["ambiguous"]), z["n"], cb))
        else:
            ok = "  ✔ 지금 값이 범위 안이에요" if z["lo"] <= cb <= z["hi"] else "  → 바꾸는 게 좋아요"
            few = "  (3곡 이상 모으면 믿을 만해요)" if z["n"] < 3 else ""
            txt = "[%s] 추천 영점 보정 %+.1f ms  (맞는 범위 %+.1f ~ %+.1f, %d곡)%s\n지금 %+.1f ms%s" % (
                src, z["best"], z["lo"], z["hi"], z["n"], few, cb, ok)
        self.res.configure(text=(extra + "\n" if extra else "") + txt)
        self.grp.configure(text=self._group_text())

    def _group_text(self):
        """버튼별 추천 영점과 맞는 범위 (따로 쓰기 여부와 상관없이 비교용, 지금 게임 모드 곡만). 범위가 안 겹치면 '차이 있음'"""
        ses = self.app.ses
        zb = getattr(ses, "zero_btn", {}) or {}
        if not zb:
            return "버튼별: 아직 없음"
        lines = ["버튼별 (%s · 노멀·하드·맥스 곡, 곡마다 그 판정 범위로):" % (
            ("%s 곡만" % ses.cur_preset()) if ses.preset_on() else "모든 게임 모드 곡")]
        for k in ses.BTN_MODES:
            z = zb.get(k)
            if z is None:
                continue
            lines.append("  %s : %+.1f ms (맞는 범위 %+.1f ~ %+.1f, %d곡) · 지금 %s %+.1f%s" % (
                k, z["best"], z["lo"], z["hi"], z["n"], "전용" if ses.calib_split_on(k) else "공통", ses.calib_for(k),
                "  · 아직 못 정함 (%s)" % " / ".join("%+.1f" % v for v in z["ambiguous"]) if z.get("ambiguous") else ""))
        ok = [z for z in zb.values() if z["n"] >= 3 and not z.get("ambiguous")]
        if len(ok) >= 2:
            sep = any(a["hi"] < b["lo"] or b["hi"] < a["lo"] for a in ok for b in ok)
            lines.append("  → " + ("범위가 안 겹치는 버튼이 있어요: 버튼별로 따로 쓰는 게 나을 수 있어요" if sep else
                                   "3곡 이상 모인 버튼끼리 범위가 겹쳐요: 같은 영점을 써도 돼요"))
        else:
            lines.append("  → 비교하려면 버튼마다 3곡 이상 필요해요")
        return "\n".join(lines)

    def toggle(self, ev=None):
        sel = self.tv.selection()
        if not sel:
            return
        r = self.app.ses.results[int(sel[0])]
        r["use"] = not r.get("use", True)
        from .session import save_results_later
        save_results_later(self.app.ses.results)
        self.app.ses.update_zero()
        self._show()

    def _set(self, v):
        self.app.ses.set_calib(v)
        self.app.ctrl.save_cfg()
        self.app.refresh()

    def apply(self):
        app = self.app
        m = app.ses.active_mode() or app.cfg.get("mode")
        src = app.ses.calib_label(m)
        z = app.ses.zero_for(m)
        if z is None:
            self._show("[%s] 모은 곡이 없어요." % src)
            return
        if z.get("ambiguous"):
            self._show("[%s] 아직 FAST 쪽/SLOW 쪽 값을 못 가려서 적용하지 않았어요." % src)
            return
        app.ses.log_zero(app.cfg.get("calib_ms", 0.0), z["best"], "영점 보정 창 %d곡 (±%.1f)" % (
            z.get("n", 0), (z["hi"] - z["lo"]) / 2.0), m)
        if (z["hi"] - z["lo"]) / 2.0 <= app.ses.ZERO_DONE_HALF:
            app.ses.mark_zero_ok(m)
        self._set(z["best"])
        self._show("[%s] 영점 보정 %+.1f ms 적용" % (src, z["best"]))

    def manual(self):
        try:
            n = int(self.vn.get())
        except (tk.TclError, ValueError):
            return
        rec = self.app.ses.add_manual_result(n)
        self._show("추가했어요." if rec else "방금 친 곡 기록이 없어요 (노트 100개 이상인 곡을 끝까지 쳐주세요).")

    def forget(self):
        from .session import save_results_later
        self.app.ses.results = []
        save_results_later([])
        self.app.ses.update_zero()
        self._show("모은 곡을 비웠어요.")

    def clear(self):
        self._set(0.0)
        self._show("보정을 해제했어요.")


class RecordViewer(GraphDraw):
    """저장한 기록(_raw.csv)을 다시 흘려 넣어 곡별로 그래프를 보는 창"""

    def __init__(self, app, name, cfg, songs):
        from .session import SongView
        self.app, self.cfg, self.songs, self.name = app, cfg, songs, name
        self.views = [SongView(sg, cfg) for sg in songs]
        self._making = []                    # 패턴 띠를 계산하고 있는(한) 곡들
        self.label_prefix = "불러온 곡"
        top = self.top = tk.Toplevel(app.root)
        top.title("기록 보기 - " + name)
        top.configure(bg=pal.BG)
        look.window(top)
        f = tk.Frame(top, bg=pal.BG)
        f.pack(fill="x", padx=8, pady=(8, 2))
        tk.Label(f, text="곡", bg=pal.BG, fg=pal.DIM, font=(FONT, 9)).pack(side="left")
        self.song_names = []
        for i, sg in enumerate(songs):
            d = (sg["end"] - sg["start"]) / 1000.0
            r = sg.get("result")
            rs = (" · 결과 100%%아님 %d, BREAK %d" % _rsum(r)[1:]) if r else ""
            self.song_names.append("%d. %s · %d:%02d · %d노트%s" % (i + 1, sg["mode"], int(d) // 60, int(d) % 60, sg["n"], rs))
        self.song_var = tk.StringVar(value=self.song_names[-1])
        cb = ttk.Combobox(f, textvariable=self.song_var, values=self.song_names, state="readonly", width=48, font=(FONT, 9))
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.draw())
        f2 = tk.Frame(top, bg=pal.BG)
        f2.pack(fill="x", padx=8, pady=2)
        tk.Label(f2, text="그래프", bg=pal.BG, fg=pal.DIM, font=(FONT, 9)).pack(side="left")
        self.graph_names = app.graph_names
        self.graph_var = tk.StringVar(value=self.graph_names[4])     # 기본 = 곡 흐름 + 밀도
        cg = ttk.Combobox(f2, textvariable=self.graph_var, values=self.graph_names, state="readonly", width=44, font=(FONT, 9))
        cg.pack(side="left", padx=6)
        cg.bind("<<ComboboxSelected>>", lambda e: self.draw())
        self.lbl = tk.Label(top, text="", bg=pal.BG, fg=pal.FG, font=(FONT, 10), anchor="nw", justify="left",
                            width=1, height=2, wraplength=550)
        self.lbl.pack(fill="x", padx=8, pady=2)
        # 판정선 추천 (저장된 기록만으로: 그때 설정 기준 예상 점수 / 판정 타이밍을 바꾸면)
        self.lbl_rec = tk.Label(top, text="", bg=pal.BG, fg=pal.OKC, font=(FONT, 10, "bold"), anchor="nw", justify="left",
                                width=1, height=2, wraplength=550)
        self.lbl_rec.pack(fill="x", padx=8, pady=(0, 2))
        self._rec_all = None
        self.cvs = [tk.Canvas(top, width=560, height=150, bg=pal.FIELD, highlightthickness=0) for _ in range(2)]
        for c in self.cvs:
            c.pack(fill="x", padx=8, pady=2)
        self.cv_pat = tk.Canvas(top, width=560, height=40, bg=pal.FIELD, highlightthickness=0)
        self.cv_pat.pack(fill="x", padx=8, pady=(0, 2))
        fb = tk.Frame(top, bg=pal.BG)
        fb.pack(fill="x", padx=8, pady=(2, 8))
        Btn(fb, text="닫기", command=top.destroy, bg=pal.BTN, fg=pal.FG, relief="flat",
                  font=(FONT, 9), padx=8).pack(side="right")
        Btn(fb, text="이 곡 오답노트", command=self.on_coach, bg=pal.BTN, fg=pal.FG, relief="flat",
                  font=(FONT, 9), padx=8).pack(side="right", padx=4)
        Btn(fb, text="이 곡 리플레이", command=self.on_replay, bg=pal.BTN, fg=pal.FG, relief="flat",
                  font=(FONT, 9), padx=8).pack(side="right")
        top.after(80, self.draw)

    def _rec_of(self, sgs):
        """곡들의 기록 → (그때 판정 타이밍, summarize 결과). 판정 타이밍·영점은 곡을 칠 때 값, 100% 범위는 기록의 설정"""
        from .analysis import summarize
        import numpy as np
        win = float(self.cfg.get("window_ms", 125.0 / 3.0))
        js = float(sgs[-1]["js"])
        # 곡마다 판정 타이밍·영점이 달랐을 수 있어서, 마지막 곡의 설정 기준 화면 오차로 맞춰 합침
        e = np.concatenate([np.array([h[3] for h in sg["hits"]], float) + (sg["js"] + sg["calib"]) - (js + sgs[-1]["calib"])
                            for sg in sgs])
        return js, summarize(e, js, win, float(sgs[-1]["calib"]), win)

    def _rec_text(self, sg):
        js, o = self._rec_of([sg])
        t = "이 곡: 그때 판정 타이밍 %+d → 예상 %.2f%%   ·   추천 판정 타이밍 %+d → 예상 %.2f%%" % (
            js, o["rate_now"], o["best_setting"], o["rate_best"])
        if len(self.songs) > 1:
            if self._rec_all is None:
                self._rec_all = self._rec_of(self.songs)
            ja, oa = self._rec_all
            t += "\n이 기록의 %d곡 합쳐서: 추천 판정 타이밍 %+d → 예상 %.2f%%  (지금 %+d → %.2f%%)" % (
                len(self.songs), oa["best_setting"], oa["rate_best"], ja, oa["rate_now"])
        return t

    def on_replay(self, i=None):
        from . import replay
        if i is None:
            i = self.song_names.index(self.song_var.get()) if self.song_var.get() in self.song_names else len(self.songs) - 1
        nm = self.name.replace("_raw.csv", "")
        return replay.open_song(self.app, self.songs[i], self.cfg, nm + (" (%d번째 곡)" % (i + 1) if len(self.songs) > 1 else ""),
                                self.views[i].report)

    def on_coach(self):
        i = self.song_names.index(self.song_var.get()) if self.song_var.get() in self.song_names else len(self.songs) - 1
        CoachWindow(self.app, make=self.views[i].report, cfg=self.cfg, title="불러온 곡 %d" % (i + 1), replay=lambda: self.on_replay(i))

    def _pattern_rows(self):
        """패턴 띠: 처음 볼 때만 따로 계산하고, 다 되면 다시 그린다"""
        v = self.ses
        if hasattr(v, "_bands"):
            return v.pattern_bands()
        if v not in self._making:
            self._making.append(v)
            th = threading.Thread(target=v.pattern_bands, daemon=True)

            def wait():
                if not self.top.winfo_exists():
                    return
                if th.is_alive():
                    self.top.after(30, wait)
                elif self.ses is v:
                    self.draw()
            th.start()
            self.top.after(30, wait)
        return None

    def draw(self):
        from .analysis import histogram
        i = self.song_names.index(self.song_var.get()) if self.song_var.get() in self.song_names else len(self.views) - 1
        self.ses = self.views[i]
        sg = self.songs[i]
        win = float(self.cfg.get("fs_ms", 41.67) or 41.67)
        e = self.ses.judge_errors()
        nf, ns = int((e < -win).sum()), int((e > win).sum())
        r = sg.get("result")
        gtxt = ("   ·   게임: 100%% 아님 %d, BREAK %d" % _rsum(r)[1:]) if r else ""
        from .analysis import score_from_counts
        gs = score_from_counts(r) if r else None
        if not r and sg.get("lscore") is not None:
            gtxt = "   ·   게임(래더): %s점" % format(sg["lscore"], ",")
        if gs:
            gtxt += " → %.2f%% (%s점)" % (gs["rate"], format(gs["score"], ","))
        import numpy as np
        self.lbl.configure(text="분석기: FAST %d · SLOW %d (±%.2f 밖) · 중앙 %s ms · 흔들림 ±%.1f%s" % (
            nf, ns, win, signed(np.median(e)), float(np.subtract(*np.percentile(e, [84, 16])) / 2), gtxt))
        try:
            self.lbl_rec.configure(text=self._rec_text(sg))
        except Exception as ex:
            self.lbl_rec.configure(text="추천 계산 오류: %r" % (ex,))
        g = self.graph_var.get()
        try:
            hist = histogram(e, win=float(self.cfg.get("window_ms", 41.67) or 41.67))
        except Exception:
            hist = histogram(e)
        for c in self.cvs:
            c.delete("all")
        try:
            two = g in GRAPH_NAMES and GRAPH_NAMES.index(g) >= 4
            if two:
                self.cvs[1].pack(fill="x", padx=8, pady=2)
            else:
                self.cvs[1].pack_forget()
            self._draw_choice(g, self.cvs[0], self.cvs[1], win, hist, titles=True)
            ip = GRAPH_NAMES.index(g) if g in GRAPH_NAMES else 0
            self.cv_pat.pack(fill="x", padx=8, pady=(0, 2), after=self.cvs[0])   # 곡 흐름 바로 밑
            dur = self.ses.flow_points()[1]
            ok = (ip == 1 and self._draw_patterns(self.cv_pat, dur, win)) or \
                 (ip == G_FLOW_PAT and self._draw_patterns(self.cv_pat, dur, win, title=True,
                                                          empty_msg="이 기록은 패턴 분류를 만들 수 없어요" if hasattr(self.ses, "_bands")
                                                          else "패턴 분류를 만드는 중…"))
            if not ok:
                self.cv_pat.delete("all")
                self.cv_pat.configure(height=1)
        except Exception as ex:
            self.lbl.configure(text="그래프 오류: %r" % (ex,))


class CoachWindow:
    """오답노트 창: 첫 화면은 무엇을 · 어디서 · 이렇게 고치기만, [숫자까지 자세히 보기]를 누르면 수치와 표까지"""

    def __init__(self, app, make=None, cfg=None, title=None, replay=None, at=None):
        """at: 전에 친 곡이면 (곡 시작, 저장한 때) — 쌓인 기록 전부로 찾은 내 습관도 보여 줌.
        replay: 이 곡 리플레이를 여는 함수 (방금 친 곡이면 없음 → 만들 때 잡아 둔 것으로).
        make: 보고서를 만드는 함수 (없으면 측정 중인 세션의 마지막 곡). 계산은 별도 스레드에서 해서 창이 멈추지 않는다"""
        from . import coach
        self.app = app
        self.coach = coach
        self.cfg = cfg or app.cfg
        self.make = make
        self.replay, self.at = replay, at
        title = title or ("방금 친 곡" if make is None else "불러온 곡")
        self.lines = [("p", "오답노트를 만들고 있어요…")]
        self._got = None                     # 계산이 끝나면 보여 줄 글
        self.bars, self.bar_i = [], None     # 패턴 막대그래프 자료, 보고 있는 것

        top = self.top = tk.Toplevel(app.root)
        top.title("오답노트 - " + title)
        top.configure(bg=pal.BG)
        look.window(top)
        top.geometry("680x760")
        fr = tk.Frame(top, bg=pal.BG)
        fr.pack(fill="both", expand=True, padx=8, pady=(8, 2))
        sb = ttk.Scrollbar(fr, style="Dm.Vertical.TScrollbar")
        sb.pack(side="right", fill="y")
        tx = self.tx = tk.Text(fr, bg=pal.FIELD, fg=pal.FG, wrap="word", relief="flat", padx=12, pady=10,
                               yscrollcommand=sb.set, font=(FONT, 10), spacing2=2, cursor="arrow")
        tx.pack(side="left", fill="both", expand=True)
        sb.config(command=tx.yview)
        tx.tag_configure("h", font=(FONT, 12, "bold"), foreground=pal.OKC, spacing1=14, spacing3=4)
        tx.tag_configure("t", font=(FONT, 11, "bold"), foreground=pal.FG, spacing1=10, spacing3=2)
        tx.tag_configure("p", font=(FONT, 10), foreground=pal.FG, lmargin1=4, lmargin2=4)
        tx.tag_configure("dim", font=(FONT, 9), foreground=pal.DIM, lmargin1=4, lmargin2=4, spacing3=2)
        tx.tag_configure("k", font=(FONT, 10), foreground=pal.FG, tabs=(118,), lmargin1=8, lmargin2=126)
        tx.tag_configure("klab", font=(FONT, 9, "bold"), foreground=pal.KEY)
        tx.tag_configure("row", font=(FONT, 9), foreground=pal.FG, tabs=(190, 240, 300, 360, 470), lmargin1=8)
        tx.tag_configure("rowh", font=(FONT, 9, "bold"), foreground=pal.DIM, tabs=(190, 240, 300, 360, 470), lmargin1=8)
        fb = tk.Frame(top, bg=pal.BG)
        fb.pack(fill="x", padx=8, pady=(2, 8))
        Btn(fb, text="닫기", command=top.destroy, bg=pal.BTN, fg=pal.FG, relief="flat",
                  font=(FONT, 9), padx=8).pack(side="right")
        self.btn_src = Btn(fb, text="근거 자료 보기", hold=("오답노트로 돌아가기",), command=self.toggle_src, bg=pal.BTN, fg=pal.FG,
                                 relief="flat", font=(FONT, 9), padx=8)
        self.btn_src.pack(side="right", padx=4)
        self.btn_tip = Btn(fb, text="리듬게임 팁 펼치기", hold=("리듬게임 팁 접기",), command=self.toggle_tips, bg=pal.BTN, fg=pal.FG,
                                 relief="flat", font=(FONT, 9), padx=8)
        self.btn_tip.pack(side="right")
        self.btn_num = Btn(fb, text="숫자까지 자세히 보기", hold=("간단히 보기",), command=self.toggle_num, bg=pal.BTN, fg=pal.FG,
                                 relief="flat", font=(FONT, 9), padx=8)
        self.btn_num.pack(side="left")
        self.btn_rep = Btn(fb, text="이 곡 리플레이", command=self.on_replay, bg=pal.BTN, fg=pal.FG,
                                 relief="flat", font=(FONT, 9), padx=8)      # 다 만들어지면 나옴
        self.src_on = self.tips_on = self.num_on = False   # 근거 자료 / 오답노트 끝에 팁 / 수치와 표
        self.brief = self.lines
        self.render(self.lines)
        threading.Thread(target=self._work, args=(title,), daemon=True).start()
        self._wait()

    def _work(self, title):
        """보고서를 만들어 글로 (별도 스레드: 여기서 화면을 건드리지 않음)"""
        coach, hist, trend, habit = self.coach, None, None, (None, None)
        try:
            if self.make is not None:
                rep = self.make()
                adv = coach.advise(rep, self.cfg) if rep else []
                if rep and self.at:
                    hist = getattr(self.app.ses, "coach_hist", None) or coach.load_history()
            else:
                ses = self.app.ses
                rep, adv, st = ses.coach_make()
                if rep:
                    from . import replay
                    src = replay.session_src(ses, rep, st)
                    self.replay = lambda: replay.open_src(self.app, src)
                    hist = ses.coach_hist
            if rep and hist is not None:                     # 남의 기록일 수 있는 [기록 불러오기]에는 내 습관을 안 붙임
                try:
                    from . import coach_habit
                    trend, _ = coach.trend_advice(hist, rep["mode"])
                    habit = [coach_habit.lines(hist, rep["mode"], self.cfg, full) for full in (False, True)]
                except Exception:
                    C.log_error("내 습관")
            if rep:
                try:
                    self.bars = coach.pattern_bars(rep, getattr(self.app.ses, "coach_hist", None) or coach.load_history())
                except Exception:
                    C.log_error("패턴 막대그래프")
            if not rep:
                self.replay = None
            kw = dict(trend=trend, title=title)
            self._got = (coach.brief_text(rep, adv, self.cfg, habit=habit[0], **kw),
                         coach.report_text(rep, adv, self.cfg, habit=habit[1], **kw))
        except Exception as ex:
            C.log_error("오답노트 창")
            self.replay = None
            self._got = ([("h", "오답노트"), ("p", "분석하지 못했어요: %r" % (ex,))],) * 2

    def _wait(self):
        if not self.top.winfo_exists():
            return
        if self._got is None:
            self.top.after(30, self._wait)
            return
        self.brief, self.lines = self._got
        if self.replay:
            self.btn_rep.pack(side="left", padx=4)
        self._draw_view()

    def on_replay(self):
        return self.replay()

    def render(self, lines, add=False):
        tx = self.tx
        tx.configure(state="normal")
        if not add:
            tx.delete("1.0", "end")
        first_row = True
        for row in lines:
            st = row[0]
            if st == "src":                  # 출처는 [근거 자료 보기]에서만
                continue
            if st == "k":
                lab, text = row[1], row[2]
                tx.insert("end", (lab or "") + "\t", ("k", "klab"))
                tx.insert("end", text + "\n", "k")
            elif st == "row":
                tag = "rowh" if first_row or row[1][1] == "노트" else "row"
                first_row = False
                tx.insert("end", "\t".join(row[1]) + "\n", tag)
            else:
                if st == "h":
                    first_row = True
                tx.insert("end", row[1] + "\n", st if st in ("h", "t", "p", "dim") else "p")
        tx.configure(state="disabled")
        if not add:
            tx.yview_moveto(0)

    def toggle_src(self):
        self.src_on = not self.src_on
        self._draw_view()

    def toggle_num(self):
        self.num_on, self.src_on = not self.num_on or self.src_on, False
        self._draw_view()

    def toggle_tips(self):
        """오답노트 끝에 리듬게임 팁을 펼치고 그 자리로 옮긴다. 접으면 보던 자리로"""
        if self.src_on:                      # 근거 자료를 보던 중이면 오답노트로 돌아가 펼친 채로
            self.src_on, self.tips_on = False, True
        else:
            self.tips_on = not self.tips_on
            if self.tips_on:
                self._back = self.tx.index("@0,0")
        self._draw_view()
        if not self.tips_on:
            self.tx.yview(getattr(self, "_back", "1.0"))

    def _put_bars(self):
        """맨 위에 '많이 나가는 패턴' 막대그래프 (글과 같이 스크롤됨. 글을 새로 쓰면 지워지므로 그때마다 새로 만듦)"""
        tx, bg = self.tx, pal.FIELD
        if self.bar_i is None:
            self.bar_i = 0                                   # 처음에는 이 곡
        fr = tk.Frame(tx, bg=bg)
        hd = tk.Frame(fr, bg=bg)
        hd.pack(fill="x")
        tk.Label(hd, text="많이 나가는 패턴", bg=bg, fg=pal.OKC, font=(FONT, 12, "bold")).pack(side="left")
        cv = tk.Canvas(fr, bg=bg, highlightthickness=0, height=10)
        btns = []

        def show(i):
            self.bar_i = i
            for k, b in enumerate(btns):
                b.configure(bg=pal.OKC if k == i else pal.BTN, fg=pal.INK if k == i else pal.FG)
            draw()

        def draw(e=None):
            W = cv.winfo_width()
            cv.delete("all")
            if W < 200:
                return
            _, _, avg, rows = self.bars[self.bar_i]
            rows = rows[:8]
            x0, x1, h = 108, W - 132, 24
            top = max([r[1] for r in rows] + [avg]) or 1.0
            for k, (nm, p, o, n) in enumerate(rows):
                y = 6 + k * h
                cv.create_text(x0 - 10, y + 9, text=nm, anchor="e", fill=pal.FG, font=(FONT, 9))
                cv.create_rectangle(x0, y, x1, y + 18, fill=pal.CARD, width=0)
                if o:
                    cv.create_rectangle(x0, y, x0 + max(2, (x1 - x0) * p / top), y + 18, fill=pal.OKC if p > avg else pal.DIM, width=0)
                cv.create_text(x1 + 8, y + 9, text="%.1f%%" % (p * 100), anchor="w", fill=pal.FG, font=(FONT, 9, "bold"))
                cv.create_text(W - 4, y + 9, text="%s/%s" % (format(o, ","), format(n, ",")), anchor="e", fill=pal.DIM, font=(FONT, 8))
            H, x = 6 + len(rows) * h, x0 + (x1 - x0) * avg / top
            cv.create_line(x, 2, x, H, fill=pal.FG, dash=(3, 3))
            cv.create_text(max(x0 + 40, min(x1 - 40, x)), H + 8, text="내 평균 %.1f%%" % (avg * 100), fill=pal.FG, font=(FONT, 8))
            full = 24 + max(min(8, len(b[3])) for b in self.bars) * h      # 셋 중 가장 긴 것에 맞춤: 바꿔 봐도 아래 글이 안 밀리게
            if int(cv["height"]) != full:
                cv.configure(height=full)
        for k in reversed(range(len(self.bars))):
            b = Btn(hd, text=self.bars[k][0], command=lambda k=k: show(k), bg=pal.BTN, fg=pal.FG, relief="flat", font=(FONT, 9), padx=8)
            b.pack(side="right", padx=(4, 0))
            btns.insert(0, b)
        tk.Label(fr, text="친 노트 중 100% 범위 밖으로 나간 비율이에요. 놓친 노트는 안 셌어요.", bg=bg, fg=pal.DIM, font=(FONT, 9),
                 anchor="w").pack(fill="x", pady=(2, 4))
        cv.pack(fill="x")
        cv.bind("<Configure>", draw)
        fit = lambda e=None: fr.winfo_exists() and hold.configure(width=max(300, tx.winfo_width() - 28))
        hold = tk.Frame(fr, bg=bg, height=1, width=max(300, tx.winfo_width() - 28))      # 글 칸 폭에 맞춤
        hold.pack()
        tx.bind("<Configure>", fit)
        for w in [fr, hd, cv, hold] + hd.winfo_children() + fr.winfo_children():
            w.bind("<MouseWheel>", lambda e: (tx.yview_scroll(-3 if e.delta > 0 else 3, "units"), "break")[1])
        show(self.bar_i)
        self.bar_cv, self.bar_btns = cv, btns
        tx.configure(state="normal")
        tx.window_create("1.0", window=fr)
        tx.insert("1.1", "\n")
        tx.configure(state="disabled")
        tx.yview_moveto(0)

    def _draw_view(self):
        self.btn_src.configure(text="오답노트로 돌아가기" if self.src_on else "근거 자료 보기")
        self.btn_tip.configure(text="리듬게임 팁 접기" if self.tips_on and not self.src_on else "리듬게임 팁 펼치기")
        if self.src_on:
            return self.render(self.coach.sources_text(self.lines))
        self.btn_num.configure(text="간단히 보기" if self.num_on else "숫자까지 자세히 보기")
        self.render(self.lines if self.num_on else self.brief)
        if self.bars:
            self._put_bars()
        if self.tips_on:
            at = self.tx.index("end-1c")
            self.render(self.coach.tips_text(), add=True)
            self.tx.yview(at)
