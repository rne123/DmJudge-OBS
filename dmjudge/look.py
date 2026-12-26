"""창 모양 부품: 둥근 버튼 · 스위치 · 둥근 칸 · 왼쪽 메뉴 · 어두운 제목 표시줄 (기능은 없고 그리기만)"""
from __future__ import annotations

import ctypes
import re
import tkinter as tk
from tkinter import font as tkfont

import numpy as np

FONT, ICONS = "Malgun Gothic", "Segoe MDL2 Assets"      # 아이콘 글꼴은 윈도우 10·11에 들어 있음


class pal:
    """지금 색 조합. 쓰는 곳은 늘 pal.이름으로 읽어서, 조합을 바꾸고 다시 그리면 그대로 따라온다 (채우는 곳: use)"""
    name, light = "", False


#            BG 바탕   CARD 칸   LINE 테두리 FIELD 입력 칸 FOOT 메뉴  BTN 버튼  BTN_ON     FG 글자   DIM 흐린 글 OKC 강조  INK 강조 위 글자
THEMES = {
    "다크 골드": "#101217 #191c23 #272c37 #0f1116 #0b0d11 #282d38 #363d4c #eef0f4 #8d94a3 #ffd166 #15171c",
    "라이트": "#f3f5f9 #ffffff #dde2ea #f7f8fb #e8ecf2 #dde3ec #ccd4e0 #1b1f27 #5b6474 #1a66d9 #ffffff",
    "핑크": "#fdf2f6 #ffffff #f2d5df #fdf7f9 #fae3eb #f5d0dd #edbacb #2b1d23 #7a5c68 #d6336c #ffffff",
    "민트": "#f0f7f5 #ffffff #d3e5e0 #f6faf9 #e0eeea #cfe4de #b9d6ce #18241f #55685f #0b7a6e #ffffff",
    "다크 블루": "#0f131a #181e28 #273040 #0d1117 #0a0e14 #263042 #34415a #edf1f8 #8c98ad #4c9aff #0b1220",
    "네이비": "#0b1426 #13203a #213253 #0a1222 #070e1c #1e2f52 #2b4170 #e9f0fb #8a9cbd #2dd4bf #06201c",
    "다크 핑크": "#17111a #221923 #35273a #130e16 #100b12 #35283a #47354d #f5eef3 #a2909e #ff7eb0 #2a0d1a",
    "퍼플": "#12101c #1c1829 #2d2740 #0f0d18 #0b0a13 #2d2742 #3d3559 #f0edf8 #958fab #a78bfa #170f2e",
    "블랙 그린": "#101010 #1b1b1b #2c2c2c #0d0d0d #080808 #2a2a2a #3a3a3a #f0f0f0 #969696 #8fd14f #122005",
}


def _mix(a, b, k):
    """색 a에 b를 k만큼 섞음"""
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * k)) for x, y in zip(_rgb(a), _rgb(b)))


def use(name):
    """색 조합 고르기. 나머지 색은 기본 색에서 섞어 만들어 조합마다 어울리게 함"""
    p = pal
    p.name = name = name if name in THEMES else "다크 골드"
    p.BG, p.CARD, p.LINE, p.FIELD, p.FOOT, p.BTN, p.BTN_ON, p.FG, p.DIM, p.OKC, p.INK = THEMES[name].split()
    p.light = _rgb(p.BG).mean() > 128
    # 빠름·느림·잘 됨·살펴볼 것은 어느 조합에서나 같은 뜻의 색
    p.EARLY, p.LATE, p.GREEN, p.WARN = (("#0878ba", "#cf2f2f", "#177a43", "#7f4b00") if p.light else
                                        ("#38b6ff", "#ff5a5a", "#6fd08c", "#ffd166"))
    p.OKC_ON = _mix(p.OKC, "#000000" if p.light else "#ffffff", .16 if p.light else .35)
    p.GRID, p.MID = _mix(p.FIELD, p.FG, .07), _mix(p.FIELD, p.FG, .25)          # 그래프 눈금, 기준선
    p.IN, p.BAR = _mix(p.FIELD, p.GREEN, .08), _mix(p.FIELD, p.EARLY, .5)       # 범위 안 바탕, 밀도 막대
    p.FAST_A, p.SLOW_A = _mix(p.FIELD, p.EARLY, .36), _mix(p.FIELD, p.LATE, .42)
    p.TRACK, p.OFF, p.KNOB = _mix(p.CARD, p.FG, .08), _mix(p.CARD, p.FG, .3), _mix(p.CARD, p.FG, .22)
    p.BAND, p.SPREAD, p.DONE = _mix(p.CARD, p.GREEN, .28), _mix(p.CARD, p.OKC, .45), _mix(p.CARD, p.GREEN, .6)
    p.SOFT, p.SOFT_FG, p.KEY = _mix(p.CARD, p.OKC, .28), _mix(p.OKC, p.FG, .5), _mix(p.EARLY, p.FG, .4)
    for k, c in (("OK", p.GREEN), ("BAD", p.LATE), ("INFO", p.EARLY), ("WARN", p.WARN)):       # 알림 막대와 그 안의 버튼
        setattr(p, k + "_BG", _mix(p.BG, c, .15))
        setattr(p, k + "_BTN", _mix(p.BG, c, .32))


_imgs = {}


def _rgb(c):
    return np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)], float)


def _shape(w, h, r, x0=0.0, y0=0.0, bw=None, bh=None):
    """둥근 네모가 각 점을 덮는 정도 0~1 (가장자리가 매끈하게)"""
    bw, bh = bw or w, bh or h
    x = np.abs(np.arange(w) + .5 - x0 - bw / 2) - bw / 2 + r
    y = np.abs(np.arange(h) + .5 - y0 - bh / 2)[:, None] - bh / 2 + r
    d = np.hypot(np.maximum(x, 0), np.maximum(y, 0)) + np.minimum(np.maximum(x, y), 0) - r
    return np.clip(.5 - d, 0, 1)[..., None]


def _photo(master, a):
    h, w = a.shape[:2]
    return tk.PhotoImage(master=master, data=b"P6 %d %d 255 " % (w, h) + np.uint8(a + .5).tobytes(), format="PPM")


def _cached(w, key, make):
    """같은 그림은 한 번만 만듦 (창을 새로 띄운 경우만 다시)"""
    root = w._root()
    if _imgs.get("root") is not root:
        _imgs.clear()
        _imgs["root"] = root
    key = key + (pal.name,)
    im = _imgs.get(key)
    if im is None:
        im = _imgs[key] = _photo(root, make())
    return im


def _font(w, spec):
    """글꼴과 (숫자 폭, 줄 높이). 버튼마다 다시 재지 않게 한 번만"""
    root = w._root()
    fs = root.__dict__.setdefault("_dm_fonts", {})
    if spec not in fs:
        f = tkfont.Font(root=root, font=spec)
        fs[spec] = f, f.measure("0"), f.metrics("linespace")
    return fs[spec]


def pill(widget, w, h, r, fill, outer):
    def make():
        c = _shape(w, h, r)
        return _rgb(outer) * (1 - c) + _rgb(fill) * c
    return _cached(widget, ("p", w, h, r, fill, outer), make)


# 노트 색: 색 조합과 따로. 이름 → (설명, 처음 색)
NOTES = {"SIDE": ("사이드 트랙", "#3fd0d8"), "TRIG": ("트리거", "#f0246f"), "NOTE": ("노트 1", "#e8eef5"), "NOTE2": ("노트 2 (파란 노트)", "#4a7dff")}
PALETTE = ("#e8eef5", "#ffd166", "#ff9f43", "#ff5a5a", "#f0246f", "#ff7eb0", "#a78bfa", "#4a7dff", "#38b6ff", "#3fd0d8", "#3ddc97", "#a3e635")


def notes(own):
    """내가 고른 노트 색 넣기 (없거나 잘못 적힌 것은 처음 색)"""
    for k, (_, c) in NOTES.items():
        v = str((own or {}).get(k) or "")
        setattr(pal, k, v.lower() if re.fullmatch("#[0-9a-fA-F]{6}", v) else c)


class NoteColors(tk.Frame):
    """노트 색 고르기: 지금 색 | 누르면 바로 바뀌는 색들 | [RGB로 고르기]. set(이름, 색 또는 None=처음 색)"""

    def __init__(self, parent, own, save, wide=None):
        """wide(이름, 색): 사이드·트리거 색을 바꿀 때 부름 (노트를 찾는 색과 하나라서 ui.set_wide가 같이 정함)"""
        super().__init__(parent, bg=pal.CARD)
        self.own, self.save, self.wide, self.chip, self.code = own, save, wide, {}, {}
        for i, (k, (name, _)) in enumerate(NOTES.items()):
            tk.Label(self, text=name, bg=pal.CARD, fg=pal.FG, font=(FONT, 10), bd=0, padx=0).grid(row=2 * i, column=0, sticky="w", pady=(6, 0))
            c = self.chip[k] = tk.Label(self, bg=pal.CARD, bd=0, cursor="hand2")
            c.grid(row=2 * i, column=1, padx=(10, 4), pady=(6, 0))
            c.bind("<ButtonRelease-1>", lambda e, k=k: self.ask(k))
            c = self.code[k] = tk.Label(self, bg=pal.CARD, fg=pal.DIM, font=(FONT, 9), bd=0, width=21, anchor="w")
            c.grid(row=2 * i, column=2, padx=(4, 4), pady=(6, 0))
            Btn(self, "RGB로 고르기", lambda k=k: self.ask(k), padx=10, pady=3).grid(row=2 * i, column=3, sticky="e", pady=(6, 0))
            f = tk.Frame(self, bg=pal.CARD)
            f.grid(row=2 * i + 1, column=0, columnspan=4, sticky="w", pady=(3, 4))
            for col in PALETTE[1 if k in ("SIDE", "TRIG") else 0:]:           # 사이드·트리거에 흰색은 못 씀 (일반 노트와 같음)
                b = tk.Label(f, image=pill(self, 24, 24, 6, col, pal.CARD), bg=pal.CARD, bd=0, cursor="hand2")
                b.pack(side="left", padx=(0, 6))
                b.bind("<ButtonRelease-1>", lambda e, k=k, col=col: self.set(k, col))
        self.columnconfigure(2, weight=1)
        self.paint()

    def paint(self):
        for k in NOTES:
            c = getattr(pal, k)
            self.chip[k].configure(image=pill(self, 44, 24, 6, c, pal.CARD))
            self.code[k].configure(text="%s  (%d, %d, %d)" % ((c.upper(),) + tuple(int(x) for x in _rgb(c))))

    def set(self, k, col):
        if col is not None and k in ("SIDE", "TRIG") and self.wide:
            return self.wide(k, col)
        if col is None:
            self.own.clear()
        else:
            self.own[k] = col.lower()
        notes(self.own)
        self.paint()
        self.save()

    def ask(self, k):
        """윈도우 색 고르기 창: 색판에서 찍거나 빨강·초록·파랑 숫자를 적음"""
        from tkinter import colorchooser
        c = colorchooser.askcolor(getattr(pal, k), parent=self.winfo_toplevel(), title=NOTES[k][0] + " 색")[1]
        if c and self.winfo_exists():
            self.set(k, c)


class Btn(tk.Label):
    """둥근 버튼. tk.Button처럼 만들고 configure로 글·색을 바꿈 (키보드로는 안 눌림: 스페이스는 게임 키)"""
    R = 6

    def __init__(self, parent, text="", command=None, **kw):
        self._o = dict(text=text, command=command, bg=pal.BTN, fg=pal.FG, activebackground=None, activeforeground=None,
                       font=(FONT, 9), padx=10, pady=4, width=0, hold=(), outer=parent["bg"])       # hold: 바꿔 쓸 글들. 가장 긴 것에 폭을 맞춰 옆 버튼이 안 밀림
        self._hot = False
        super().__init__(parent, bd=0, padx=0, pady=0, highlightthickness=0, compound="center",
                         cursor=kw.pop("cursor", "hand2"), takefocus=0)
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonRelease-1>", self._up)
        self.configure(**kw)

    def configure(self, cnf=None, **kw):
        kw = dict(cnf or {}, **kw)
        for k in ("relief", "bd", "takefocus", "state"):
            kw.pop(k, None)
        new = "hold" in kw
        self._o.update({k: kw.pop(k) for k in list(kw) if k in self._o})
        if new:
            self._o["hold"] = tuple(self._o["hold"]) + (self._o["text"],)      # 처음 글도 같이 (바뀐 뒤에도 폭 그대로)
        if kw:
            super().configure(**kw)
        self._paint()
    config = configure

    def _paint(self):
        o = self._o
        f, zero, line = _font(self, o["font"])
        w = max([f.measure(s) for s in (o["text"],) + tuple(o["hold"])] + [int(o["width"]) * zero]) + 2 * int(o["padx"]) + 4
        h = line + 2 * int(o["pady"]) + 4
        on = o["activebackground"] or (pal.OKC_ON if o["bg"] == pal.OKC else pal.BTN_ON)
        fg = (o["activeforeground"] or o["fg"]) if self._hot else o["fg"]
        super().configure(text=o["text"], font=o["font"], fg=fg, bg=o["outer"], width=w, height=h,
                          image=pill(self, w, h, self.R, on if self._hot else o["bg"], o["outer"]))

    def _hover(self, on):
        self._hot = on
        self._paint()

    def _up(self, e):
        if 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self.invoke()

    def invoke(self):
        if self._o["command"] is not None:
            return self._o["command"]()


def _switch(widget, on, bg):
    def make():
        a = np.zeros((20, 42, 3)) + _rgb(bg)
        c = _shape(42, 20, 9, 0, 1, 34, 18)
        a = a * (1 - c) + _rgb(pal.OKC if on else pal.KNOB) * c
        c = _shape(42, 20, 6, 19 if on else 3, 4, 12, 12)
        return a * (1 - c) + _rgb(pal.INK if on else (pal.CARD if pal.light else _mix(pal.FG, pal.DIM, .4))) * c
    return _cached(widget, ("s", on, bg), make)


def _dot(widget, on, bg):
    def make():
        a = np.zeros((18, 24, 3)) + _rgb(bg)
        for r, col in ((8, pal.OKC if on else pal.OFF), (6.5, pal.FIELD)) + (((3.5, pal.OKC),) if on else ()):
            c = _shape(24, 18, r, 9 - r, 9 - r, 2 * r, 2 * r)
            a = a * (1 - c) + _rgb(col) * c
        return a
    return _cached(widget, ("d", on, bg), make)


def toggle_kw(parent, radio=False):
    """체크 칸을 스위치로, 고르기 단추를 동그라미로 (tk.Checkbutton / tk.Radiobutton에 넣는 값)"""
    b, f = parent["bg"], _dot if radio else _switch
    return dict(bg=b, fg=pal.FG, selectcolor=b, activebackground=b, activeforeground=pal.FG, font=(FONT, 9), takefocus=0, bd=0,
                highlightthickness=0, indicatoron=False, relief="flat", offrelief="flat", compound="left", cursor="hand2",
                image=f(parent, False, b), selectimage=f(parent, True, b))


def round_card(fr, outer, r=9):
    """테두리 1px인 Frame의 네 귀퉁이를 둥글게 덮음 (크기가 바뀌어도 다시 그릴 것 없음)"""
    fill, line = fr["bg"], fr["highlightbackground"]
    for i, (rx, ry, an) in enumerate(((0, 0, "nw"), (1, 0, "ne"), (0, 1, "sw"), (1, 1, "se"))):
        def make(rx=rx, ry=ry):
            a, b = _shape(2 * r, 2 * r, r), _shape(2 * r, 2 * r, r - 1, 1, 1, 2 * r - 2, 2 * r - 2)
            im = _rgb(outer) * (1 - a) + (_rgb(line) * (1 - b) + _rgb(fill) * b) * a
            return im[ry * r:ry * r + r, rx * r:rx * r + r]
        tk.Label(fr, image=_cached(fr, ("c", i, r, fill, line, outer), make), bd=0, padx=0, pady=0,
                 highlightthickness=0).place(relx=rx, rely=ry, anchor=an, bordermode="outside")


class Rail(tk.Frame):
    """왼쪽 메뉴: 그림 + 이름, 고른 곳만 밝게"""

    def __init__(self, parent, items, pick):
        super().__init__(parent, bg=pal.FOOT, width=108)
        self.pack_propagate(False)
        self.cells, self.cur = [], None
        for i, (icon, name) in enumerate(items):
            c = tk.Frame(self, bg=pal.FOOT, cursor="hand2")
            c.pack(fill="x", pady=2)
            bar = tk.Frame(c, bg=pal.FOOT, width=4)
            bar.pack(side="left", fill="y")
            a = tk.Label(c, text=icon, bg=pal.FOOT, fg=_mix(pal.DIM, pal.FG, .55), font=(ICONS, 18))
            a.pack(pady=(10, 3))
            b = tk.Label(c, text=name, bg=pal.FOOT, fg=_mix(pal.DIM, pal.FG, .55), font=(FONT, 10))
            b.pack(pady=(0, 9))
            ws = (c, a, b)
            self.cells.append((ws, bar))
            for w in ws:
                w.bind("<Button-1>", lambda e, i=i: pick(i))
                w.bind("<Enter>", lambda e, i=i: self._paint(i, True))
                w.bind("<Leave>", lambda e, i=i: self._paint(i, False))

    def _paint(self, i, hot=False):
        (c, a, b), bar = self.cells[i]
        on = i == self.cur
        bg = pal.CARD if on else _mix(pal.FOOT, pal.FG, .05) if hot else pal.FOOT
        for w in (c, a, b):
            w.configure(bg=bg)
        off = _mix(pal.DIM, pal.FG, .55)
        a.configure(fg=pal.OKC if on else pal.FG if hot else off)
        b.configure(fg=pal.FG if on or hot else off, font=(FONT, 10, "bold" if on else "normal"))
        bar.configure(bg=pal.OKC if on else bg)

    def select(self, i):
        old, self.cur = self.cur, i
        if old is not None:
            self._paint(old)
        self._paint(i)


def scroll_style(st):
    """화살표 없는 얇은 스크롤 막대"""
    st.layout("Dm.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    st.configure("Dm.Vertical.TScrollbar", background=pal.BTN, troughcolor=pal.BG, bordercolor=pal.BG, lightcolor=pal.BTN, darkcolor=pal.BTN,
                 arrowsize=9, gripcount=0, relief="flat")
    st.map("Dm.Vertical.TScrollbar", background=[("active", pal.BTN_ON), ("disabled", pal.BG)])


def title_bar(top):
    """제목 표시줄을 색 조합에 맞춰 어둡게·밝게 (윈도우 10 20H1부터. 안 되는 윈도우에서는 그대로)"""
    try:
        u = ctypes.windll.user32
        u.GetParent.restype = ctypes.c_void_p
        u.GetParent.argtypes = [ctypes.c_void_p]
        h, on = ctypes.c_void_p(u.GetParent(top.winfo_id())), ctypes.c_int(0 if pal.light else 1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(h, 20, ctypes.byref(on), 4)
        act = 1 if u.GetForegroundWindow() == h.value else 0
        for w in (1 - act, act):                             # 제목 줄을 다시 그리게 함 (안 하면 다음에 창을 누를 때 바뀜)
            u.SendMessageW(h, 0x86, ctypes.c_void_p(w), None)
    except Exception:
        pass


def window(top):
    """새 창: 제목 표시줄 색을 맞추고, 내용이 다 놓인 뒤에 보여서 번쩍이지 않게"""
    top.withdraw()
    top.after_idle(top.deiconify)
    top.update_idletasks()
    title_bar(top)


class Swatch(tk.Label):
    """색 조합 하나: 작은 창 그림 + 이름. 고른 것은 강조색 테두리"""

    def __init__(self, parent, name, pick):
        on, (bg, card, line, _, foot, _, btn, fg, dim, acc, _) = name == pal.name, THEMES[name].split()

        def make():
            a = np.zeros((58, 96, 3)) + _rgb(pal.CARD)
            for x, y, w, h, r, col in ((0, 0, 96, 58, 9, acc if on else pal.LINE), (2, 2, 92, 54, 7, bg), (2, 2, 18, 54, 7, foot),
                                       (26, 9, 62, 25, 4, line), (27, 10, 60, 23, 3, card), (32, 15, 24, 5, 2, fg), (32, 24, 40, 3, 1, dim),
                                       (26, 40, 30, 9, 4, acc), (60, 40, 28, 9, 4, btn), (7, 9, 8, 8, 4, acc), (7, 23, 8, 8, 4, dim), (7, 37, 8, 8, 4, dim)):
                c = _shape(96, 58, r, x, y, w, h)
                a = a * (1 - c) + _rgb(col) * c
            return a
        super().__init__(parent, image=_cached(parent, ("w", name), make), text=name, compound="top", bd=0, padx=0, pady=3, bg=pal.CARD,
                         fg=pal.OKC if on else pal.FG, font=(FONT, 9, "bold" if on else "normal"), cursor="hand2", takefocus=0)
        self.bind("<ButtonRelease-1>", lambda e: pick(name))


def icon(root):
    """창 아이콘: 어두운 둥근 네모 위에 판정선과 노트"""
    def make(n):
        k = n / 32.0
        a = np.zeros((n, n, 3)) + _rgb("#0b0d11")
        for x, y, w, h, r, col in ((0, 0, 32, 32, 7, "#20242e"), (6, 21, 20, 3, 1.5, "#ffd166"), (6, 7, 9, 5, 1.5, "#38b6ff"),
                                   (17, 13, 9, 5, 1.5, "#eef0f4")):
            c = _shape(n, n, r * k, x * k, y * k, w * k, h * k)
            a = a * (1 - c) + _rgb(col) * c
        return a
    try:
        root._dm_icon = [_photo(root, make(n)) for n in (32, 16)]
        root.iconphoto(True, *root._dm_icon)
    except Exception:
        pass


use(None)
notes(None)


def mouse_down():
    """왼쪽 버튼이 지금 실제로 눌려 있나 (창에 온 신호가 아니라 마우스 상태)"""
    import ctypes
    u = ctypes.windll.user32
    return bool(u.GetAsyncKeyState(2 if u.GetSystemMetrics(23) else 1) & 0x8000)


def safe_spin(root, down=mouse_down):
    """숫자 칸 화살표: 누르고 있을 때만 계속 바뀌게. Tk는 '뗐다'는 신호가 올 때까지 0.1초마다 바꿔서, 신호를 놓치면
    한 번 눌러도 끝없이 올라갔음 (2026-12-26: 판정 타이밍 22 → 49). 모든 숫자 칸에 적용됨"""
    root.tk.createcommand("dm_mouse_down", lambda: "1" if down() else "0")
    root.tk.eval("""
        proc ::tk::spinbox::Invoke {w elem} {
            variable ::tk::Priv
            if {![winfo exists $w]} { return }
            if {![dm_mouse_down]} {
                ::tk::spinbox::ButtonUp $w 0 0
                set Priv(repeated) 1
                return
            }
            if {![info exists Priv(outsideElement)]} {
                $w invoke $elem
                incr Priv(repeated)
            }
            set delay [$w cget -repeatinterval]
            if {$delay > 0} {
                set Priv(afterId) [after $delay [list ::tk::spinbox::Invoke $w $elem]]
            }
        }
    """)
