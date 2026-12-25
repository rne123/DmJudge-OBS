"""튜토리얼: 처음 켠 사람이 게임 준비부터 영점·판정 타이밍까지 차례로 끝내는 안내.

- 게임과 똑같이 넣어야 하는 것(판정·출력 타이밍, 판정 종류, 키)만 사람이 넣고,
  기어 위치·영역·판정선·노트 모양·게임 글자 자리는 한 판 치는 동안 스스로 찾는다 (autoset.py).
- 값을 바꾸는 것은 늘 버튼을 눌렀을 때만 (영점 자동 변경 없음).
- 치는 중에는 글자가 바뀔 때만 화면을 고친다.
"""
from __future__ import annotations

import copy
import time
import tkinter as tk

from . import config as C
from . import look
from .look import pal
from .keys_win import key_name

STEPS = (("game", "게임 켜기"), ("values", "게임과 똑같이 맞추기"), ("keys", "버튼과 키"), ("play", "한 판 치기"),
         ("check", "찾은 것 확인"), ("ind", "인디케이터"), ("zero", "영점 맞추기"), ("mine", "내 판정 타이밍"),
         ("done", "마무리"))
IDS = [s for s, _ in STEPS]
JUDGES = (("노멀", "노멀 판정"), ("하드", "하드 판정"), ("맥스", "맥스 판정"))
# 추천 인디케이터 모양: 100% 범위를 벗어난 노트에만 FAST/SLOW, 숫자는 내 FAST/SLOW 범위 밖만
IND_BEST = {"seconds": 3.0, "flash_sec": 0.8, "bar": True, "fs_mode": "win", "ms_mode": "fs", "fade": "mid",
            "text_fade": "end", "text_scale": 1.3, "swap_colors": False}
GRAPH_BEST = "곡 흐름 + 패턴 분류 + 밀도"


def state(cfg):
    t = cfg.setdefault("tut", {})
    t.setdefault("ok", [])
    return t


def passed(app):
    """끝난 단계들: 튜토리얼에서 넘긴 것 + 이미 맞춰져 있는 것 (전부터 쓰던 사람도 처음부터 할 필요 없게)"""
    c, ses = app.cfg, app.ses
    ok = set(state(c)["ok"]) - {"zero"}      # 영점은 [다음]을 눌렀는지가 아니라 실제로 맞는지로 봄
    if c.get("geometry"):
        ok |= {"game", "play", "check"}
    if c.get("timing_set") or c.get("judge_setting_ms") or c.get("output_setting_ms"):
        ok.add("values")
    if c.get("keys_ok"):
        ok.add("keys")
    if c.get("indicator", {}).get("fs_mode"):       # 모양을 한 번이라도 골라 둠
        ok.add("ind")
    if zero_good(ses):
        ok.add("zero")
    if c.get("judge_setting_ms") and len(ses.results) >= 3:
        ok.add("mine")
    return ok


def zero_good(ses):
    """영점이 맞는지: 맞춤으로 적어 뒀거나, 맞추는 중인데 지금 값이 이미 충분히 좁은 범위 안"""
    if ses.zero_run_on():
        z = ses.zero_run_state()
        return bool(z.get("done") and z.get("inside"))
    return ses.zero_status().startswith("영점 맞춤")


def next_step(app):
    ok = passed(app)
    return next((s for s in IDS if s not in ok), "done")


class Tutorial:
    def __init__(self, app, step=None):
        self.app, self.cfg, self.ses, self.ctrl = app, app.cfg, app.ses, app.ctrl
        self.BG, self.CARD = pal.BG, pal.CARD
        self.auto_state = None          # None / wait / found / done / fail
        self.found = self.skin = self.rec = None
        self.new_geo = False
        self.jump_job = None
        self.over = False               # 이 판이 끝났는지 (결과 화면을 읽음)
        self.last_key = 0.0             # 마지막으로 노트를 친 시각
        self.n_hits = 0
        self.t_play = 0.0
        self.step = None
        self.live = {}                  # 단계마다 저절로 바뀌는 글자들
        self.pics = []
        fr = self.frame = tk.Frame(app.root, bg=pal.BG)
        fr.place(x=0, y=0, relwidth=1, relheight=1)
        fr.lift()
        top = tk.Frame(fr, bg=pal.BG)
        top.pack(fill="x", padx=18, pady=(14, 0))
        self.lbl_no = app._lbl(top, "", 9, True, pal.DIM)
        self.lbl_no.pack(side="left")
        app._btn(top, "닫기", self.close).pack(side="right")
        self.dots = tk.Canvas(fr, bg=pal.BG, height=6, highlightthickness=0)
        self.dots.pack(fill="x", padx=18, pady=(8, 0))
        self.dots.bind("<Configure>", lambda e: self._dots())
        self.lbl_t = app._lbl(fr, "", 18, True, anchor="w")
        self.lbl_t.pack(fill="x", padx=18, pady=(10, 0))
        self.lbl_s = app._para(fr, "", 10)
        self.lbl_s.pack(fill="x", padx=18, pady=(2, 4))
        foot = tk.Frame(fr, bg=pal.FOOT)
        foot.pack(side="bottom", fill="x")
        self.btn_prev = app._btn(foot, "이전", lambda: self.move(-1))
        self.btn_next = app._btn(foot, "다음", self.on_next, primary=True)
        self.btn_next.configure(font=("Malgun Gothic", 11, "bold"), padx=22, pady=6)
        self.btn_skip = app._btn(foot, "나중에 하기", lambda: self.move(1))
        self.btn_next.pack(side="right", padx=(6, 16), pady=10)
        self.btn_skip.pack(side="right", padx=4, pady=10)
        self.btn_prev.pack(side="left", padx=16, pady=10)
        self.mid = tk.Frame(fr, bg=pal.BG)
        self.mid.pack(fill="both", expand=True, padx=14, pady=(2, 4))
        self.go(step or "home")

    # ------------------------------------------------------------ 움직이기
    def _dots(self):
        cv = self.dots
        cv.delete("all")
        W, n = cv.winfo_width(), len(STEPS)
        i = IDS.index(self.step) if self.step in IDS else -1
        g = 4
        w = (W - g * (n - 1)) / n
        for k in range(n):
            x = k * (w + g)
            cv.create_rectangle(x, 0, x + w, 5, outline="", fill=pal.OKC if k == i else pal.DONE if k < i else pal.LINE)

    def go(self, step):
        a = self.app
        old, self.step = self.step, step if step in IDS else "home"
        if old == "play" and self.step not in ("play", "check"):
            self._stop_auto()
        if old == "keys":
            a.key_watch = a.bind_req = None
        for w in self.mid.winfo_children():
            w.destroy()
        self.live = {}
        self.pics = []
        from .ui import ScrollBox
        self.body = ScrollBox(self.mid).body
        i = IDS.index(self.step) if self.step in IDS else -1
        self.lbl_no.configure(text="튜토리얼" if i < 0 else "튜토리얼 %d / %d" % (i + 1, len(STEPS)))
        self.lbl_t.configure(text="같이 맞춰 볼까요?" if i < 0 else STEPS[i][1])
        self.lbl_s.configure(text="")
        self.btn_next.configure(text="다음")
        for b, on in ((self.btn_prev, i >= 0), (self.btn_skip, 0 <= i < len(STEPS) - 1)):
            if on and not b.winfo_manager():
                b.pack(side="left" if b is self.btn_prev else "right", padx=16 if b is self.btn_prev else 4, pady=10)
            elif not on:
                b.pack_forget()
        getattr(self, "p_" + self.step)(self.body)
        from .ui import numeric_only
        numeric_only(self.body)
        self._dots()
        if i >= 0 and not state(self.cfg).get("done"):
            state(self.cfg)["step"] = self.step
            self.ctrl.save_cfg()
        self.frame.focus_set()
        self.tick()

    def move(self, d):
        i = IDS.index(self.step) if self.step in IDS else -1
        self.go("home" if i + d < 0 else IDS[min(len(IDS) - 1, i + d)])

    def on_next(self):
        f = getattr(self, "n_" + self.step, None)
        if f is not None and f() is False:
            return
        if self.step in IDS:
            ok = state(self.cfg)["ok"]
            if self.step not in ok:
                ok.append(self.step)
            self.ctrl.save_cfg()
        if self.step == "done":
            state(self.cfg)["done"] = True
            self.close()
            return
        if self.step == "home":
            self.go(self.start_at)
        else:
            self.move(1)

    def close(self):
        a = self.app
        self._stop_auto()
        if self.jump_job is not None:
            a.root.after_cancel(self.jump_job)
        a.key_watch = a.bind_req = None
        if a.indicator is not None and a.indicator.moving:
            a.on_ind_move()
        self.ctrl.save_cfg()
        a.tut = None
        self.frame.destroy()
        a.refresh()

    def _stop_auto(self):
        if self.auto_state in ("wait", "found"):
            self.auto_state = None
        self.ctrl.stop_auto()

    # ------------------------------------------------------------ 자주 쓰는 모양
    def card(self, *a, **k):
        return self.app._card(self.body, *a, **k)

    def text(self, p, t, size=10, fg=None, **k):
        w = self.app._para(p, t, size, fg=fg or pal.FG, **k)
        w.pack(fill="x", pady=1)
        return w

    def more(self, p, title, txt):
        """눌러야 펼쳐지는 자세한 설명 (처음인 사람은 건너뛰고, 궁금한 사람만)"""
        b = tk.Label(p, text="▸ " + title, bg=p["bg"], fg=pal.DIM, font=("Malgun Gothic", 9), cursor="hand2", anchor="w")
        b.pack(fill="x", pady=(6, 0))
        w = self.app._para(p, txt, 9)

        def flip(e=None):
            if w.winfo_manager():
                w.pack_forget()
                b.configure(text="▸ " + title)
            else:
                w.pack(fill="x", pady=(2, 0), after=b)
                b.configure(text="▾ " + title)
        b.bind("<Button-1>", flip)
        return b

    def check_line(self, p, key, name):
        """저절로 확인되는 한 줄: 점 + 이름 + 지금 상태"""
        r = tk.Frame(p, bg=p["bg"])
        r.pack(fill="x", pady=3)
        d = self.app._lbl(r, "●", 11, fg=pal.OFF)
        d.pack(side="left", anchor="n")
        self.app._lbl(r, name, 10, True, width=13, anchor="w").pack(side="left", padx=(6, 6), anchor="n")
        t = self.app._para(r, "", 10)
        t.pack(side="left", fill="x", expand=True, anchor="n")
        self.live[key] = (d, t)

    def set_line(self, key, ok, txt):
        """ok: True 초록 / False 노랑 / None 회색"""
        if key in self.live:
            d, t = self.live[key]
            self.app._cfg(d, fg=pal.GREEN if ok else pal.WARN if ok is False else pal.OFF)
            self.app._cfg(t, text=txt, fg=pal.FG if ok is not None else pal.DIM)

    def pic(self, parent, bgr):
        """numpy BGR 그림을 라벨로"""
        h, w = bgr.shape[:2]
        im = tk.PhotoImage(master=self.app.root, data=b"P6 %d %d 255 " % (w, h) + bgr[:, :, ::-1].tobytes(), format="PPM")
        self.pics.append(im)
        return tk.Label(parent, image=im, bg=parent["bg"], bd=0)

    # ------------------------------------------------------------ 시작 화면
    def p_home(self, b):
        ok, st = passed(self.app), state(self.cfg)
        first = not (ok - {"values"})
        self.lbl_s.configure(text="게임과 똑같이 넣을 것만 넣고 한 판 치면, 나머지는 디맥냥이가 스스로 찾아요. "
                                  "그다음 영점만 맞추면 끝이에요. 중간에 닫아도 이어서 할 수 있어요.")
        self.start_at = IDS[0] if first else st["step"] if st.get("step") in IDS and not st.get("done") else next_step(self.app)
        if st.get("done") and self.start_at == "done":
            self.start_at = IDS[0]
        c = self.card("순서", "이미 맞춘 것은 초록색이에요. 필요한 것만 골라서 눌러도 돼요.")
        sub = {"game": "창 방식과 모니터를 저절로 확인", "values": "판정 타이밍 · 출력 타이밍 · 판정 종류", "keys": "눌러 보면서 확인",
               "play": "기어 위치 · 영역 · 판정선 · 노트 모양을 자동으로", "check": "사진으로 한눈에",
               "ind": "FAST/SLOW를 게임 위에" if not self.app.obs_edition else "OBS 방송 화면에", "zero": "평소처럼 몇 판 더 치기",
               "mine": "나에게 맞는 값 넣기", "done": "기록 저장 · 그래프"}
        for i, (s, name) in enumerate(STEPS):
            r = tk.Frame(c, bg=self.CARD, cursor="hand2")
            r.pack(fill="x")
            ws = [self.app._lbl(r, "✔" if s in ok else str(i + 1), 11, True, pal.GREEN if s in ok else pal.DIM, width=3),
                  self.app._lbl(r, name, 11, True, anchor="w", width=19), self.app._lbl(r, sub[s], 9, fg=pal.DIM, anchor="w")]
            for w in ws:
                w.pack(side="left", pady=4)
            for w in [r] + ws:
                w.bind("<Button-1>", lambda e, s=s: self.go(s))
                w.bind("<Enter>", lambda e, ws=ws, r=r: [x.configure(bg=pal.LINE) for x in [r] + ws])
                w.bind("<Leave>", lambda e, ws=ws, r=r: [x.configure(bg=self.CARD) for x in [r] + ws])
        c = self.card("먼저 알아 두면 좋아요")
        self.text(c, "디맥냥이는 화면을 보고 노트가 판정선에 닿는 순간을 재서, 내가 누른 순간과 비교해요. "
                     "게임 메모리는 읽지 않고, 인터넷으로 보내는 것도 없어요.", 9, pal.DIM)
        self.text(c, "연습용 도구예요. 래더·버서스 같은 대전 모드에서는 권하지 않아요.", 9, pal.DIM)
        self.btn_next.configure(text="처음부터 시작" if self.start_at == IDS[0] else
                                "이어서 하기: " + dict(STEPS)[self.start_at])

    # ------------------------------------------------------------ 1 게임 켜기
    def p_game(self, b):
        self.lbl_s.configure(text="디맥을 켜 주세요. 켜면 아래가 저절로 초록색이 돼요.")
        c = self.card()
        for k, n in (("g_on", "게임"), ("g_full", "창 방식"), ("g_main", "모니터")):
            self.check_line(c, k, n)
        c = self.card("게임에서 바꾸는 곳")
        self.text(c, "게임 설정에서 화면 모드를 '보더리스 창'으로 골라 주세요.")
        self.text(c, "디맥냥이 창은 기어를 가리지 않는 곳에 두면 돼요. 모니터가 두 개면 디맥냥이만 다른 쪽에 두는 게 제일 편해요.")
        self.more(c, "왜 보더리스 창이에요?", "전체 화면(독점)은 화면 캡처가 끊기거나 안 될 수 있어요. 보더리스 창은 화면을 꽉 채우면서 "
                                       "캡처가 안정적이에요. 해상도와 주사율은 평소 쓰던 그대로 두세요.")

    def t_game(self):
        from .gamewin import game_info
        g = game_info()
        if g is None:
            self.set_line("g_on", None, "아직 안 보여요. 디맥을 켜 주세요.")
            self.set_line("g_full", None, "게임을 켜면 확인해요")
            self.set_line("g_main", None, "게임을 켜면 확인해요")
            return
        self.set_line("g_on", True, "켜져 있어요")
        if g["min"]:
            self.set_line("g_full", None, "게임 창이 내려가 있어요. 한 번 띄워 주세요.")
            self.set_line("g_main", None, "게임 창을 띄우면 확인해요")
            return
        self.set_line("g_full", g["full"], "화면을 꽉 채우고 있어요 (%d×%d)" % g["size"] if g["full"] else
                      "창 모드예요 (%d×%d). 보더리스 창으로 바꿔 주세요. 창 모드면 결과 화면을 못 읽을 수 있어요." % g["size"])
        self.set_line("g_main", g["main"], "주 모니터에 있어요" if g["main"] else "다른 모니터에 있어요. 주 모니터로 옮겨 주세요.")

    # ------------------------------------------------------------ 2 게임과 똑같이
    def p_values(self, b):
        a = self.app
        self.lbl_s.configure(text="게임 설정을 열고, 거기 보이는 숫자를 그대로 넣어 주세요. 바꾼 적이 없으면 0 그대로 두면 돼요.")
        c = self.card("게임 설정에 있는 값")
        r = a._row(c, "판정 타이밍")
        a._spin(r, a.var_judge, -150, 150, 1, "%.0f", a.on_settings).pack(side="left")
        r = a._row(c, "출력 타이밍")
        a._spin(r, a.var_out, -150, 150, 1, "%.0f", a.on_settings).pack(side="left")
        self.text(c, "지금 좋은 값을 찾으려고 하지 않아도 돼요. 나에게 맞는 값은 뒤에서 알려 드려요.", 9, pal.DIM)
        self.more(c, "둘이 뭐가 달라요?", "판정 타이밍은 '언제 누르면 100%인지'를, 출력 타이밍은 '노트가 언제 내려오는지'를 옮기는 값이에요. "
                                   "디맥냥이는 이 숫자를 보고 게임과 같은 기준으로 계산하니, 게임에서 바꾸면 여기도 꼭 같이 바꿔 주세요.")
        c = self.card("판정 종류", "잘 모르면 노멀이에요. 미션·일부 대전은 하드일 수 있어요.")
        self.var_j = tk.StringVar(value=a._fs_preset_name(float(self.cfg.get("window_ms", 125 / 3.0))))
        r = tk.Frame(c, bg=self.CARD)
        r.pack(fill="x")
        for n, full in JUDGES:
            tk.Radiobutton(r, text=n, value=full, variable=self.var_j, command=self.on_judge, **look.toggle_kw(r, True)).pack(side="left", padx=(0, 14))
        self.more(c, "더 좁은 기준으로 연습하고 싶어요", "[판정·영점] 탭에서 [자세히 보기]를 켜면 'FAST/SLOW 범위'를 따로 정할 수 있어요. "
                                                "게임은 노멀로 치면서, 디맥냥이는 하드만큼 좁게 알려 주게 할 수 있어요.")
        c = self.card("게임에서 켜 두면 좋은 것")
        self.text(c, "플레이 화면의 FAST/SLOW 표시를 켜 두세요. 게임이 띄운 글자를 같이 보면 영점을 더 적은 판으로 맞출 수 있어요. "
                     "글자를 옮겨 놨어도 자리는 알아서 찾아요.")

    def on_judge(self):
        a, v = self.app, dict(self.app._fs_presets())[self.var_j.get()]
        same = abs(float(self.cfg.get("fs_ms") or 0) - float(self.cfg.get("window_ms") or 0)) < 0.01
        a.var_win.set(v)
        if same:                      # FAST/SLOW 범위를 따로 정해 둔 사람 것은 그대로
            a.var_fs.set(v)
        a.on_settings()

    def n_values(self):
        self.app.on_settings()
        self.cfg["timing_set"] = True

    # ------------------------------------------------------------ 3 버튼과 키
    def p_keys(self, b):
        a = self.app
        self.lbl_s.configure(text="치는 버튼을 고르고 키를 하나씩 눌러 보세요. 게임에서 치는 자리에 불이 들어오면 맞는 거예요.")
        c = self.card()
        h = tk.Frame(c, bg=self.CARD)
        h.pack(fill="x")
        self.kmode = self.cfg.get("mode") if self.cfg.get("mode") in C.MODES else "4B"
        self.kbtns = {}
        for m in C.MODES:
            x = look.Btn(h, text=m, width=6, relief="flat", bd=0, font=("Malgun Gothic", 11, "bold"), takefocus=0, cursor="hand2",
                          command=lambda m=m: self.set_kmode(m))
            x.pack(side="left", padx=(0, 4))
            self.kbtns[m] = x
        self.btn_seq = a._btn(h, "순서대로 다시 정하기", self.seq_toggle)
        self.btn_seq.pack(side="right")
        self.kcv = tk.Canvas(c, height=230, width=200, bg="#0f1116", highlightthickness=0)
        self.kcv.pack(fill="x", pady=(10, 4))
        self.kcv.bind("<Configure>", lambda e: self.draw_keys())
        self.lbl_k = self.text(c, "", 11, pal.OKC)
        c = self.card("여러 버튼을 치나요?")
        self.var_auto = tk.IntVar(value=1 if self.cfg.get("auto_mode") or not self.cfg.get("mode_picked") else 0)
        a._ck(c, "4·5·6·8버튼을 저절로 알아보기 (추천)", self.var_auto, lambda: None).pack(anchor="w")
        self.text(c, "켜 두면 버튼을 바꿔 칠 때 디맥냥이를 만질 필요가 없어요. 대신 치는 버튼마다 키가 맞아야 하니, "
                     "위에서 버튼을 바꿔 가며 한 번씩 확인해 주세요.", 9, pal.DIM)
        self.seq = None
        self.hot = {}
        a.key_watch = self.on_key
        self.set_kmode(self.kmode)

    def chans(self):
        return C.mode_channels(self.kmode)

    def keys_of(self, ch):
        ks = self.cfg["modes"][self.kmode]["keymap"].get(ch, [])
        return [ks] if isinstance(ks, str) else list(ks)

    def set_kmode(self, m):
        self.seq_stop()
        self.kmode = m
        for k, x in self.kbtns.items():
            on = k == m
            x.configure(bg=pal.OKC if on else pal.BTN, fg=pal.INK if on else pal.FG,
                        activebackground=pal.OKC_ON if on else pal.BTN_ON)
        self.say_keys()
        self.draw_keys()

    def say_keys(self, t=None, fg=None):
        fg = fg or pal.OKC
        no = [C.CH_LABEL[c] for c in self.chans() if not self.keys_of(c)]
        self.lbl_k.configure(fg=fg, text=t or ("키가 비어 있어요: " + ", ".join(no) if no else
                                              "다르면 그 칸을 눌러서 키를 바꿔 주세요. (한 칸에 두 키를 쓰면 [키 설정]에서 추가)"))

    def draw_keys(self):
        cv = self.kcv
        cv.delete("all")
        W = cv.winfo_width()
        if W < 60:
            return
        n = 6 if self.kmode == "8B" else int(self.kmode[0])
        gw = min(W - 30, 78 * n)
        x0 = (W - gw) / 2.0
        lw = gw / n
        self.boxes = {}
        rows = [("S", 176, look._mix("#0b0c10", pal.SIDE, .34))] + ([("T", 118, look._mix("#0b0c10", pal.TRIG, .34))] if self.kmode == "8B" else [])
        lane_y = 48 if self.kmode == "8B" else 100
        cv.create_rectangle(x0 - 4, 14, x0 + gw + 4, 226, fill="#0b0c10", outline="#272c37")
        want = self.seq[0][self.seq[1]] if self.seq else None

        def box(ch, xa, ya, xb, yb, col):
            lit, sel = ch in self.hot, ch == want
            cv.create_rectangle(xa, ya, xb, yb, fill=pal.OKC if lit else "#4a4224" if sel else col,
                                outline=pal.OKC if sel or lit else "#3a4152", width=2 if sel else 1, tags=ch)
            ks = self.keys_of(ch)
            tx = " / ".join(key_name(k) for k in ks) or "없음"
            cv.create_text((xa + xb) / 2, (ya + yb) / 2, text=tx, tags=ch, width=xb - xa - 4, justify="center",
                           fill=pal.INK if lit else "#eceef2" if ks else "#ff5a5a",
                           font=("Malgun Gothic", 11 if len(tx) < 6 else 9, "bold"))
            cv.tag_bind(ch, "<Button-1>", lambda e, ch=ch: self.bind_one(ch))
        for i in range(n):
            xa = x0 + i * lw
            if i:
                cv.create_line(xa, 16, xa, lane_y + 46, fill="#1f232d")
            box("L%d" % (i + 1), xa + 3, lane_y, xa + lw - 3, lane_y + 46, "#262b38")
        cv.create_text(x0 + gw / 2, lane_y - 22, text="%s · 레인" % self.kmode, fill="#5b6270", font=("Malgun Gothic", 9))
        for k, y, col in rows:
            for s, xa in (("L", x0), ("R", x0 + gw / 2)):
                box(k + s, xa + 3, y, xa + gw / 2 - 3, y + 38, col)
            cv.create_text(x0 + gw / 2, y - 8, text="사이드 트랙" if k == "S" else "트리거", fill="#5b6270",
                           font=("Malgun Gothic", 9))

    def on_key(self, kid):
        """키를 누를 때마다: 그 자리에 불"""
        if self.app.bind_req is not None or self.step != "keys":
            return
        hit = [c for c in self.chans() if kid in self.keys_of(c)]
        for c in hit:
            self.hot[c] = time.time()
        if hit:
            self.say_keys("%s → %s" % (key_name(kid), ", ".join(C.CH_LABEL[c] for c in hit)), pal.GREEN)
            self.app.root.after(260, self.cool)
        else:
            self.say_keys("%s 키는 %s에서 안 써요. 게임에서 이 키를 쓰면, 그 자리 칸을 누른 다음 이 키를 눌러 주세요." % (
                key_name(kid), self.kmode))
        self.draw_keys()

    def cool(self):
        if self.step != "keys":
            return
        now = time.time()
        self.hot = {c: t for c, t in self.hot.items() if now - t < 0.25}
        self.draw_keys()

    def _put(self, ch, kid):
        km = self.cfg["modes"][self.kmode]["keymap"]
        for c2, ks in km.items():                  # 다른 자리에 쓰던 키면 거기서 뺌
            if isinstance(ks, list) and kid in ks and c2 != ch:
                ks.remove(kid)
        km[ch] = [kid]
        self.ctrl.save_cfg()
        self.ses.update_keymap()

    def bind_one(self, ch):
        self.seq = ([ch], 0)
        self._ask()

    def seq_toggle(self):
        if self.seq:
            self.seq_stop()
            self.say_keys()
            self.draw_keys()
            return
        self.seq = (self.chans(), 0)
        self._ask()

    def seq_stop(self):
        self.seq = None
        self.app.bind_req = None
        self.btn_seq.configure(text="순서대로 다시 정하기")

    def _ask(self):
        chs, i = self.seq
        self.btn_seq.configure(text="그만")
        self.say_keys("%s 자리에서 치는 키를 눌러 주세요%s" % (C.CH_LABEL[chs[i]], " (%d/%d)" % (i + 1, len(chs)) if len(chs) > 1 else ""))
        self.draw_keys()

        def got(kid):
            if self.step != "keys" or self.seq is None:
                return
            self._put(chs[i], kid)
            if i + 1 < len(chs):
                self.seq = (chs, i + 1)
                self._ask()
            else:
                self.seq_stop()
                self.say_keys("정했어요. 한 번씩 눌러서 확인해 보세요.", pal.GREEN)
                self.draw_keys()
        self.app.bind_req = got

    def n_keys(self):
        a = self.app
        self.seq_stop()
        c = self.cfg
        old = (bool(c.get("auto_mode")), c.get("mode"))
        c["auto_mode"], c["mode"], c["mode_picked"] = bool(self.var_auto.get()), self.kmode, True
        if old != (c["auto_mode"], c["mode"]):
            a._paint_mode()
            self.ses.rebuild()
            if c.get("geometry"):
                self.ctrl.restart_capture()

    # ------------------------------------------------------------ 4 한 판 치기
    def p_play(self, b):
        self.lbl_s.configure(text="이제 디맥에서 아무 곡이나 끝까지 한 판 쳐 주세요. 치는 동안 필요한 걸 전부 찾아요. 이 창은 안 봐도 돼요.")
        c = self.card()
        for k, n in (("a_gear", "기어 위치·영역"), ("a_skin", "노트 모양"), ("a_text", "FAST/SLOW 글자"), ("a_res", "결과 화면")):
            self.check_line(c, k, n)
        c = self.card("이렇게 치면 잘 찾아요")
        self.text(c, "• 편하게 칠 수 있는 곡. 노트가 300개 넘게 나오면 좋아요")
        self.text(c, "• 디맥냥이 창은 기어와 결과 숫자를 안 가리는 곳에")
        self.text(c, "• 끝나면 결과 화면에서 숫자가 다 올라갈 때까지 3초만 기다려 주세요")
        self.more(c, "뭘 어떻게 찾는 거예요?",
                  "내려오는 노트의 자리로 기어가 왼쪽·가운데·오른쪽 중 어디인지, 레인이 어디인지 알아내요. 그다음 노트 모양 설정을 "
                  "여러 개 동시에 시험해서 내가 누른 키와 가장 잘 맞는 것을 골라요. 이건 튜토리얼에서만 돌고, 끝나면 꺼져요.")
        f = tk.Frame(self.body, bg=self.BG)
        f.pack(fill="x", padx=4, pady=6)
        self.app._btn(f, "처음부터 다시 찾기", self.restart_auto).pack(side="left")
        self.app._btn(f, "직접 맞추기", self.by_hand).pack(side="left", padx=6)
        self.btn_next.configure(text="찾은 것 확인")
        if self.auto_state not in ("wait", "found"):
            self.restart_auto()

    def restart_auto(self):
        self.auto_state, self.found, self.skin, self.rec = "wait", None, None, None
        self.new_geo, self.over = False, False
        self.last_key = 0.0
        self.err = ""
        self.t_play = time.time()
        self.ctrl.start_auto()
        self.t_play_lines()

    def on_auto(self, kind, d):
        """자동 맞추기 프로세스의 소식 (main.py가 불러 줌)"""
        if self.auto_state is None:
            return
        if kind == "found":
            self.found, self.auto_state = d, "found"
            self.t_play = time.time()
            old, g = self.cfg.get("geometry"), d["geometry"]
            pos = self.cfg.get("gear_pos") or "가운데"
            # 이미 맞춰 둔 영역과 같은 곳이면 손으로 맞춘 값을 그대로 둠
            if old and pos == d["pos"] and all(abs(float(old[k]) - g[k]) <= 3.0 for k in ("x0", "x1", "top", "judge_y")):
                d["same"] = True
            else:
                self.old = (copy.deepcopy(old), pos)
                self.new_geo = True
                self.ctrl.set_geometry(g, d["pos"])
                self.sync_vars()
            self.ctrl.auto_send("cfg", copy.deepcopy(self.cfg))
        elif kind == "skin":
            self.skin, self.auto_state = d, "done"
        elif kind == "nofind":
            self.err = "아직 기어를 못 찾았어요. 디맥냥이 창이 기어를 가리고 있지 않은지 봐 주세요. 계속 안 되면 [직접 맞추기]를 눌러 주세요."
        elif kind == "error":
            self.auto_state, self.err = "fail", "자동으로 찾다가 문제가 생겼어요. [처음부터 다시 찾기]나 [직접 맞추기]를 눌러 주세요."
        if self.step == "play":
            self.t_play_lines()

    def on_result(self, rec):
        """결과 화면을 읽음"""
        if self.found is None and rec is not None and self.auto_state == "wait":
            return                      # 기어를 찾기 전에 끝난 곡: 다음 곡에서 찾음
        self.over = True
        if rec is not None:
            self.rec = rec
        if self.step == "play":
            self.t_play_lines()

    def t_play_lines(self):
        s, f = self.auto_state, self.found
        if f:
            self.set_line("a_gear", True, "%s 기어를 찾았어요 (%d레인)%s" % (f["pos"], f["lanes"], " · 맞춰 둔 것과 같아요" if f.get("same") else ""))
        else:
            self.set_line("a_gear", False if self.err else None, self.err or "노트가 내려오면 찾아요")
        if self.skin:
            self.set_line("a_skin", True, self.skin_text())
        else:
            self.set_line("a_skin", None, "치는 키와 견주는 중이에요" if f else "기어를 찾은 다음에 봐요")
        fp = (self.cfg.get("fs_pos") or {})
        if self.rec:
            self.set_line("a_text", True, self.text_text())
            self.set_line("a_res", True, "읽었어요: MAX 100%% %d개 · 나머지 %d개" % (self.rec["game"][0], self.rec["non100"])
                          if self.rec.get("game") else "읽었어요")
        else:
            self.set_line("a_text", None, "곡이 끝나면 확인해요")
            self.set_line("a_res", None, "결과 화면이 나오면 읽어요")
        if self.over and s == "done" and self.jump_job is None and self.step == "play":
            self.jump_job = self.app.root.after(1200, self.auto_jump)

    def watch_end(self):
        """결과 화면을 못 읽었을 때만: 노트를 1분 넘게 안 치면 끝난 것으로 보고 여기까지 본 것으로 정함.
        (판정선이 사라지는 것은 곡 중간에도 있어서 곡 끝으로 쓰지 않음. 1분 넘게 노트가 안 나오는 곡은 없음)"""
        if self.over or self.found is None or self.auto_state not in ("found", "done"):
            return
        n = sum(len(m.hits) for m in self.ses.matchers.values())
        if n != self.n_hits:
            self.n_hits, self.last_key = n, time.time()
        elif self.last_key and time.time() - self.last_key > 60.0:
            self.over = True
            self.ctrl.auto_send("over")

    def auto_jump(self):
        self.jump_job = None
        if self.step == "play":
            self.go("check")

    def text_text(self):
        from .capture import fs_key
        p = self.cfg.get("fs_pos") or {}
        if p.get("key") == fs_key(self.cfg):
            return "자리를 찾았어요" if p.get("pos") else "게임에서 꺼져 있는 것 같아요 (없어도 괜찮아요)"
        return "기본 자리에서 봐요" if not self.cfg.get("fs_seek") else "다음 판에서 마저 확인해요"

    def skin_text(self):
        from .autoset import SKIN_NAME
        d = self.skin or {}
        on = [SKIN_NAME[k] for k, v in (d.get("skin") or {}).items() if v]
        if not d.get("match"):
            return "친 키가 모자라 비교하지 못했어요. 보통 스킨으로 두었어요"
        if d.get("weak"):
            return "누른 키와 노트가 잘 안 맞아서 정하지 못했어요. 키가 맞는지 보고 한 판 다시 쳐 주세요"
        return ("%s 설정이 잘 맞아요" % ", ".join(on) if on else "보통 스킨 설정이 잘 맞아요")

    def by_hand(self):
        self._stop_auto()
        self.auto_state = "hand"
        self.go("check")

    # ------------------------------------------------------------ 5 확인
    def p_check(self, b):
        a, f, g = self.app, self.found, self.cfg.get("geometry")
        hand = self.auto_state == "hand"
        self.lbl_s.configure(text="초록 상자가 레인에, 빨간 선이 판정선 가운데에 있으면 잘 맞은 거예요." if f else
                             "기어 위치를 고르거나, 화면에서 직접 끌어서 맞춰 주세요." if hand or not g else "지금 맞춰 둔 값이에요.")
        c = self.card()
        if f and f.get("shot") is not None:
            im = f["shot"].copy()
            import cv2
            t = {k: int(round(v)) for k, v in f["at"].items()}
            cv2.rectangle(im, (t["x0"], t["top"]), (t["x1"], t["judge_y"]), (120, 220, 120), 2)
            cv2.line(im, (t["x0"] - 8, t["judge_y"]), (t["x1"] + 8, t["judge_y"]), (70, 70, 255), 2)
            self.pic(c, im).pack(side="left", anchor="n", padx=(0, 14))
        r = tk.Frame(c, bg=self.CARD)
        r.pack(side="left", fill="both", expand=True)
        a._lbl(r, "기어 위치", 10, True, anchor="w").pack(fill="x")
        self.text(r, (f["pos"] + (" · 맞춰 둔 값 그대로예요" if f.get("same") else "")) if f else
                  (self.cfg.get("gear_pos") or "가운데") if g else "아직 안 맞췄어요")
        a._lbl(r, "노트 모양", 10, True, anchor="w").pack(fill="x", pady=(10, 0))
        sk = self.skin or {}
        rec = sk.get("skin") if sk.get("match") and not sk.get("weak") else None
        if self.skin:
            m = self.skin.get("match")
            self.text(r, self.skin_text() + (". 누른 키 %d번 중 %d번이 노트와 맞았어요." % (m[1], m[0]) if m and m[1] else ""))
        else:
            self.text(r, "보통 스킨이면 모두 꺼 두면 돼요.", 9, pal.DIM)
        if f and self.over and self.rec is None:
            self.text(r, "결과 화면은 못 읽었어요. 게임 창이 화면을 꽉 채우는지, 디맥냥이 창이 결과 숫자를 가리지 않는지 봐 주세요.", 9, pal.WARN)
        self.sk = {}
        from .autoset import SKIN_KEYS, SKIN_NAME
        for k in SKIN_KEYS:
            v = tk.IntVar(value=1 if (rec or self.cfg).get(k) else 0)
            self.sk[k] = v
            a._ck(r, SKIN_NAME[k] + ("  (추천)" if rec and rec.get(k) else ""), v, lambda: None).pack(anchor="w")
        if self.rec and not self.rec.get("ladder"):
            a._lbl(r, "이번 판", 10, True, anchor="w").pack(fill="x", pady=(10, 0))
            tot = sum(self.rec["game"])
            self.text(r, "게임 노트 %d개 중 %d개를 읽었어요." % (tot, self.rec["n"]) + (
                "" if not self.rec.get("excl") else " 다 읽지는 못해서 이 판은 영점에 안 써요."))
        fx = getattr(self.ses, "key_fixes", None) or []
        ms = getattr(self.ses, "key_miss", None) or []
        if fx or ms:
            c = self.card("키가 다른 것 같아요")
            if fx:
                self.text(c, " · ".join("%s %s → %s" % (m, C.CH_LABEL.get(ch, ch), key_name(k)) for m, ch, k in fx))
                a._btn(c, "이 키로 바꾸기", self.fix_keys, primary=True).pack(anchor="w", pady=(6, 0))
            else:
                self.text(c, " · ".join("%s %s" % (m, C.CH_LABEL.get(ch, ch)) for m, ch, _, _ in ms) +
                          " 자리에서 노트를 쳤는데 정해 둔 키가 안 눌렸어요.")
                a._btn(c, "키 다시 정하기", lambda: self.go("keys")).pack(anchor="w", pady=(6, 0))
        if f and not self.cfg.get("auto_mode"):
            m = self.cfg.get("mode")
            if int(self.cfg["modes"][m]["lanes"]) != f["lanes"]:
                c = self.card("버튼이 달라요")
                self.text(c, "%s로 골라 두셨는데 %d레인 노트가 내려왔어요." % (m, f["lanes"]))
                a._btn(c, "버튼 저절로 알아보기 켜기", self.use_auto, primary=True).pack(anchor="w", pady=(6, 0))
        c = self.card("안 맞으면", "기어 위치만 고르면 화면 크기에 맞춰 자동으로 잡아요. 그래도 어긋나면 직접 끌어서 맞춰 주세요.")
        from .ui import WrapFrame
        w = WrapFrame(c, bg=self.CARD)
        w.pack(fill="x")
        for p in C.GEAR_POS:
            w.add(a._btn(w, p, lambda p=p: self.by_pos(p)), 0, 6)
        w.add(a._btn(w, "직접 끌어서 맞추기", self.drag), 0, 6)
        w.add(a._btn(w, "노트 따라가는지 보기", a.on_preview), 0, 6)
        w.add(a._btn(w, "한 판 다시 치기", self.again), 0, 6)
        if self.new_geo and self.old[0]:
            w.add(a._btn(w, "전에 쓰던 영역으로", self.undo), 0, 6)
        self.lbl_c = self.text(c, "", 9, pal.WARN)
        self.btn_next.configure(text="이대로 쓰기")

    def by_pos(self, pos):
        """화면 크기와 기어 위치만으로 영역 잡기"""
        from .autoset import POS, geometry_at, view_of
        from .gamewin import game_info
        r = self.app.root
        gi = game_info()
        vw = view_of(r.winfo_screenwidth(), r.winfo_screenheight(), gi.get("rect") if gi else None)
        self.found = None
        self.ctrl.set_geometry(geometry_at(vw, dict(POS)[pos]), pos)
        self.sync_vars()
        self.go("check")
        self.lbl_c.configure(text="%s 기어로 맞췄어요. 곡을 틀고 [노트 따라가는지 보기]로 확인해 보세요." % pos)

    def drag(self):
        self.app.on_calib()
        self.found = None
        self.go("check")

    def again(self):
        self.auto_state = None
        self.go("play")

    def undo(self):
        g, pos = self.old
        self.new_geo, self.found = False, None
        self.ctrl.set_geometry(g, pos)
        self.sync_vars()
        self.go("check")

    def fix_keys(self):
        self.app.on_kfix()
        self.go("check")

    def use_auto(self):
        self.app.on_mode("auto")
        self.go("check")

    def sync_vars(self):
        a = self.app
        try:
            a.var_gear.set(self.cfg.get("gear_pos") or "가운데")
            for v, k in ((a.var_dark, "dark_notes"), (a.var_ring, "ring_notes"), (a.var_big, "big_effects")):
                v.set(1 if self.cfg.get(k) else 0)
        except Exception:
            pass

    def n_check(self):
        if not self.cfg.get("geometry"):
            self.lbl_c.configure(text="아직 영역이 없어요. 위에서 기어 위치를 고르거나 한 판 쳐 주세요.")
            return False
        new = {k: bool(v.get()) for k, v in self.sk.items()}
        self.skin_same = new == {k: bool(self.cfg.get(k)) for k in new}
        if not self.skin_same:
            self.cfg.update(new)
            self.sync_vars()
            self.ctrl.restart_capture()

    # ------------------------------------------------------------ 6 인디케이터
    def ind_pic(self, parent):
        import numpy as np
        from .capture import indicator_size
        from .ind_render import render
        from .ind_state import opts_of, side_w
        io = opts_of(self.cfg)
        W, H = 225 + 2 * side_w(io), indicator_size(io)[1]
        fs = float(self.cfg.get("fs_ms") or 41.67)
        win = float(self.cfg.get("window_ms") or 41.67)
        k = win / 41.67
        vis = [(e * k, 2600 - i * 190) for i, e in enumerate((-9, 6, 14, -3, 20, 2, -14, 9, 4, -6, 11, 1, 7))] + [(52.0 * k, 60)]
        im = render(W, H, vis, fs / 0.416, fs, win, [("slow", 60, 52.0 * k, "R", "SLOW", "SLOW", "-%.1fms" % (52.0 * k))], io,
                    fl_ms=float(io["flash_sec"]) * 1000.0, avg=4.0 * k)
        im = np.asarray(im if isinstance(im, np.ndarray) else im.bgra_premul())
        bg = np.full(im.shape[:2] + (3,), (24, 18, 16), np.float32)
        out = np.clip(im[..., :3].astype(np.float32) + bg * (1 - im[..., 3:4].astype(np.float32) / 255.0), 0, 255).astype(np.uint8)
        pad = np.full((out.shape[0] + 24, out.shape[1] + 60, 3), (24, 18, 16), np.uint8)
        pad[12:-12, 30:-30] = out
        return self.pic(parent, np.ascontiguousarray(pad))

    def p_ind(self, b):
        a, obs = self.app, self.app.obs_edition
        self.lbl_s.configure(text="키를 누를 때마다 얼마나 빨랐는지·늦었는지 바로 보여줘요." +
                             (" 이 판은 게임 위에 아무것도 안 띄우고, OBS 방송 화면에만 보내요." if obs else " 처음이라면 추천 모양으로 두면 돼요."))
        c = self.card("이렇게 보여요")
        self.pbox = tk.Frame(c, bg=self.CARD)
        self.pbox.pack(anchor="w")
        self.text(c, "가운데 흰 선 = 딱 맞음 · 왼쪽 = 빠름 · 오른쪽 = 늦음 · 굵은 선 = 방금 친 노트 · 아래 화살표 = 최근 20개 평균", 9, pal.DIM)
        f = tk.Frame(c, bg=self.CARD)
        f.pack(fill="x", pady=(8, 0))
        a._btn(f, "추천 모양으로", self.ind_best, primary=True).pack(side="left")
        a._btn(f, "내 마음대로 바꾸기", lambda: self.leave_to("인디케이터")).pack(side="left", padx=6)
        self.lbl_i = self.text(c, "", 9, pal.GREEN)
        if not obs:
            c = self.card("자리와 크기", "기어 가운데, 판정선에서 조금 위가 기본이에요. 치면서 눈에 들어오는 높이로 옮겨 보세요.")
            f = tk.Frame(c, bg=self.CARD)
            f.pack(fill="x")
            a._ck(f, "게임 위에 켜기", a.var_ind, a.on_indicator).pack(side="left", padx=(0, 10))
            self.b_mv = a._btn(f, "자리 옮기기", self.ind_move)
            self.b_mv.pack(side="left")
            a._btn(f, "처음 자리로", lambda: a.indicator and a.indicator.reset_position()).pack(side="left", padx=6)
        c = self.card("방송이나 녹화를 하나요?" if not obs else "OBS에 넣기",
                      "OBS → 소스 추가 → 브라우저 → 복사한 주소를 URL에 붙여넣기. 안 하면 넘어가도 돼요." if not obs else
                      "OBS → 소스 추가 → 브라우저 → 복사한 주소를 URL에 붙여넣으면 돼요.")
        f = tk.Frame(c, bg=self.CARD)
        f.pack(fill="x")
        a._ck(f, "OBS로 내보내기", a.var_obs, a.on_obs).pack(side="left", padx=(0, 10))
        a._btn(f, "주소 복사", self.obs_copy).pack(side="left")
        a._btn(f, "브라우저로 보기", a.on_obs_open).pack(side="left", padx=6)
        self.lbl_o = self.text(c, "", 9, pal.GREEN)
        self.ind_show()
        if "ind" not in state(self.cfg)["ok"] and "fs_mode" not in (self.cfg.get("indicator") or {}):
            self.ind_best()                 # 모양을 한 번도 안 바꾼 사람만 추천 모양에서 시작

    def ind_show(self):
        for w in self.pbox.winfo_children():
            w.destroy()
        try:
            self.ind_pic(self.pbox).pack()
        except Exception as e:
            self.text(self.pbox, "견본을 못 그렸어요: %r" % (e,), 9)

    def ind_best(self):
        a, x = self.app, IND_BEST
        a.var_in.set(x["seconds"])
        a.var_fl.set(x["flash_sec"])
        a.var_its.set(int(round(x["text_scale"] * 100)))
        a.var_ibar.set(1)
        a.var_iswap.set(0)
        a.var_ifm.set(a.FS_LABELS[x["fs_mode"]])
        a.var_imm.set(a.MS_LABELS[x["ms_mode"]])
        a.var_ifade.set(a.FADE_LABELS[x["fade"]])
        a.var_itfade.set(a.TFADE_LABELS[x["text_fade"]])
        a.on_indicator()
        self.ind_show()
        self.lbl_i.configure(text="추천 모양이에요. 100% 범위를 벗어난 노트에만 FAST/SLOW 글자가 떠요.")

    def ind_move(self):
        a = self.app
        a.on_ind_move()
        on = a.indicator is not None and a.indicator.moving
        self.b_mv.configure(text="이동 끝" if on else "자리 옮기기", bg=pal.OKC if on else pal.BTN, fg=pal.INK if on else pal.FG)

    def obs_copy(self):
        a = self.app
        if not a.var_obs.get():
            a.var_obs.set(1)
            a.on_obs()
        a.on_obs_copy()
        self.lbl_o.configure(text=a.status.get("msg", ""))

    def leave_to(self, tab):
        a = self.app
        self.close()
        a.go_page(tab)

    def n_ind(self):
        a = self.app
        if a.indicator is not None and a.indicator.moving:
            a.on_ind_move()

    # ------------------------------------------------------------ 7 영점
    def p_zero(self, b):
        a = self.app
        self.lbl_s.configure(text="게임이 100%라고 한 노트를 디맥냥이도 100%라고 하게, 둘 사이의 오차를 맞춰요. 두세 판이면 끝나요.")
        c = self.card()
        h = tk.Frame(c, bg=self.CARD)
        h.pack(fill="x")
        x = tk.Frame(h, bg=self.CARD)
        x.pack(side="left")
        self.z_big = a._lbl(x, "", 26, True, anchor="w")
        self.z_big.pack(anchor="w")
        self.z_sub = a._lbl(x, "", 9, fg=pal.DIM, anchor="w")
        self.z_sub.pack(anchor="w")
        self.z_btn = a._btn(h, "시작하기", self.z_click, primary=True)
        self.z_btn.configure(font=("Malgun Gothic", 11, "bold"), padx=16, pady=6)
        self.z_btn.pack(side="right")
        self.z_cv = tk.Canvas(c, height=12, width=200, bg=self.CARD, highlightthickness=0)
        self.z_cv.pack(fill="x", pady=(10, 4))
        self.z_txt = self.text(c, "", 10)
        c = self.card("가장 빨리 맞추는 방법")
        self.text(c, "• 하드 판정으로 평소대로 두세 판 치기 (300노트 넘는 곡). 2단계의 판정 종류도 하드로 바꿔 주세요")
        self.text(c, "• 판정 종류와 판정 타이밍은 게임과 디맥냥이가 늘 똑같게. 다르면 그 차이만큼 틀린 값이 나와요")
        self.text(c, "• 게임 설정에서 FAST/SLOW 표시를 켜 두기. 글자가 떴는지 안 떴는지로 맞춰요")
        self.text(c, "• 곡마다 결과 화면까지 보기. 결과 숫자를 읽어야 추천이 나와요")
        self.more(c, "잘 치는 편인데 잘 안 좁혀져요", "거의 다 100%만 나오면 맞출 거리가 없어요. 노트가 적은 곡에서 일부러 살짝 빠르거나 늦게 쳐서 MAX 90%를 "
                                          "많이 내 보세요. 크게 어긋나게 칠 필요는 없어요. 이렇게 친 다음에는 디맥냥이 창 위쪽 [초기화]를 눌러 주세요.")
        self.more(c, "언제 다시 맞춰야 해요?", "모니터, 주사율, 해상도, 전체 화면·창 모드, 수직동기화를 바꿨을 때예요. 배속, 버튼, 키보드, 판정 타이밍을 바꾼 것은 "
                                        "다시 안 맞춰도 돼요.")
        self.more(c, "영점과 판정 타이밍은 뭐가 달라요?", "판정 타이밍은 게임에 넣는 내 취향 값이고, 영점은 디맥냥이에만 있는 '재는 자의 0점'이에요. "
                                              "PC와 모니터마다 달라서 한 번은 맞춰야 해요. 저절로 바뀌는 일은 없고 [이 값으로]를 눌러야만 바뀌어요.")

    def z_click(self):
        a, z = self.app, self.zs
        if not self.ses.zero_run_on():
            self.ses.start_zero_run()
            # 방금 튜토리얼에서 끝까지 친 판도 같은 설정이면 첫 판으로 씀
            if self.rec is not None and self.rec.get("ts") and getattr(self, "skin_same", False) and not self.rec.get("excl"):
                self.cfg["zero_run"]["start"] = float(self.rec["ts"]) - 1.0
            self.ctrl.save_cfg()
        elif z.get("done") and z.get("inside"):
            self.ses.stop_zero_run()
            self.ctrl.save_cfg()
        else:
            a.on_zero_apply()
        a.refresh()
        self.tick()

    def t_zero(self):
        a = self.app
        on = self.ses.zero_run_on()
        cur = float(self.cfg.get("calib_ms", 0.0))
        fin = self.ses.zero_status().startswith("영점 맞춤")
        z = self.zs = self.ses.zero_run_state() if on else {}
        half = z.get("half")
        ok = bool(z.get("done") and z.get("inside"))
        a._cfg(self.z_big, text="영점 %+.1f" % cur, fg=pal.GREEN if fin or ok else pal.FG)
        if not on:
            a._cfg(self.z_sub, text=self.ses.zero_status())
            a._cfg(self.z_btn, text="다시 맞추기" if fin else "시작하기")
            t = "다 맞췄어요. 모니터나 해상도를 바꾸면 그때 다시 맞춰 주세요." if fin else "[시작하기]를 누르고 게임에서 두세 판 쳐 주세요."
        else:
            a._cfg(self.z_sub, text="%d판 모았어요" % z.get("n", 0))
            if "best" not in z:
                t = "곡을 끝까지 치고 결과 화면이 나오면 추천이 떠요." if not z.get("n") else "아직 계산할 노트가 모자라요. 한 판 더 쳐 주세요."
            elif z.get("at_end"):
                t = "맞는 값을 못 찾았어요. 게임의 판정 종류와 판정 타이밍을 디맥냥이에도 똑같이 넣었는지 봐 주세요."
            elif z.get("amb"):
                t = "빠른 쪽과 느린 쪽 값이 비슷하게 맞아서 아직 못 정했어요. 한두 판 더 쳐 주세요."
            elif ok:
                t = "지금 영점이 잘 맞아요. [끝내기]를 누르면 돼요."
            elif z.get("done"):
                t = "충분히 정확해졌어요. [%+.1f로 맞추기]를 누르면 끝이에요." % z["best"]
            elif z.get("n") == 1:
                t = "추천은 %+.1f이에요. 지금 넣어도 되지만, 한 판으로는 맞는지 확인할 수 없어요. 한두 판 더 쳐 주세요." % z["best"]
            else:
                t = "추천은 %+.1f인데 아직 ±%.1f만큼 흐릿해요. ±2.0 안으로 들어올 때까지 몇 판 더 쳐 주세요. 지금 먼저 적용해도 괜찮아요." % (z["best"], half)
                if z.get("hard_tip"):
                    t += " 고르게 치는 편이라 하드 판정으로 치면 더 빨라요."
            can = "best" in z and not z.get("amb") and not z.get("at_end")
            put = can and not ok and abs(cur - z["best"]) < 0.05       # 추천을 이미 넣음: 더 칠 일만 남음
            if put:
                t = "지금까지의 추천 %+.1f을 넣어 뒀어요. 아직 ±%.1f만큼 흐릿하니, ±2.0 안으로 들어올 때까지 몇 판 더 쳐 주세요. 이 화면을 닫고 쳐도 위쪽 막대가 알려 드려요." % (cur, half)
                if z.get("hard_tip"):
                    t += " 고르게 치는 편이라 하드 판정으로 치면 더 빨라요."
            a._cfg(self.z_btn, text="끝내기" if ok else "적용했어요" if put else "%+.1f로 맞추기" % z["best"] if can else "치는 중")
        busy = on and (put or not can)
        a._cfg(self.z_btn, state="disabled" if busy else "normal")
        a._cfg(self.z_txt, text=t)
        # 얼마나 좁혀졌는지: ±15에서 ±2까지 (여러 판을 합치면 폭이 판 수의 제곱근만큼 줄어듦)
        p = 1.0 if fin or ok or z.get("done") else 0.0 if half is None or z.get("amb") else max(0.05, min(0.97, 2.0 / max(half, 2.0)))
        W = self.z_cv.winfo_width()
        if (W, p) != getattr(self, "_zp", None) or not self.z_cv.find_all():
            self._zp = (W, p)
            self.z_cv.delete("all")
            self.z_cv.create_rectangle(0, 2, W, 10, fill=pal.TRACK, outline="")
            self.z_cv.create_rectangle(0, 2, W * p, 10, fill=pal.GREEN if p >= 1 else pal.OKC, outline="")

    # ------------------------------------------------------------ 8 내 판정 타이밍
    def p_mine(self, b):
        a = self.app
        self.lbl_s.configure(text="늘 조금 빠르거나 늦게 친다면, 게임 판정을 내 쪽으로 옮기는 게 제일 쉬운 점수 올리기예요.")
        c = self.card()
        self.m_big = a._lbl(c, "", 26, True, anchor="w")
        self.m_big.pack(fill="x")
        self.m_txt = self.text(c, "", 10)
        self.m_btn = a._btn(c, "", self.m_click, primary=True)
        c = self.card("잘 재려면")
        self.text(c, "• 영점을 맞추느라 일부러 어긋나게 친 판이 있으면, 디맥냥이 창 위쪽 [초기화]를 먼저 누르기 (그 판이 추천에 섞여요)")
        self.text(c, "• 소리를 끄고 눈으로만 치기. 그래야 노트를 보고 누르는 내 버릇이 나와요")
        self.text(c, "• 평소 치는 난이도로 3곡쯤")
        self.text(c, "• 바꾼 다음에도 가끔 [판정선] 탭을 보고 ±3 넘게 차이 나면 다시 맞추기")
        self.more(c, "소리가 안 맞는 느낌이에요 (출력 타이밍)",
                  "판정 타이밍을 먼저 맞춘 다음에 해요. [판정·영점] 탭에서 [자세히 보기]를 켜고 측정을 '귀판정'으로 바꾼 뒤 [초기화], "
                  "아주 쉬운 곡을 소리에만 맞춰 쳐 보세요. 그러면 [판정선] 탭에 추천 출력 타이밍이 나와요.")

    def t_mine(self):
        a = self.app
        if self.ses.in_song():
            return
        s = self.ses.stats()
        o = s["overall"]
        js = int(self.cfg.get("judge_setting_ms", 0))
        zero = zero_good(self.ses)
        self.m_v = None
        if not o.get("n") or "best_setting" not in o:
            a._cfg(self.m_big, text="아직 기록이 없어요", fg=pal.DIM)
            t = "곡을 결과 화면까지 치면 추천이 나와요."
        else:
            v, d = int(o["best_setting"]), int(o["best_setting"]) - js
            a._cfg(self.m_big, text="추천 판정 타이밍 %+d" % v, fg=pal.GREEN if d == 0 else pal.OKC)
            songs = len(self.ses.results)
            if d == 0:
                t = "지금 값이 나에게 딱 맞아요. 이대로 넘어가면 돼요."
            else:
                t = "지금 %+d → %+d로 바꾸면 예상 정확도가 %.2f%% → %.2f%%예요. 게임 설정의 판정 타이밍을 %+d로 바꾼 다음 아래 버튼을 눌러 주세요." % (
                    js, v, o.get("rate_now", 0.0), o.get("rate_best", 0.0), v)
                self.m_v = v
            if songs < 3:
                t += "\n지금까지 %d곡이에요. 3곡쯤 모으면 더 믿을 만해요." % songs
        if not zero:
            t += "\n영점을 아직 안 맞춰서 추천이 조금 어긋날 수 있어요. 영점부터 맞추는 게 좋아요."
        a._cfg(self.m_txt, text=t)
        if self.m_v is not None:
            a._cfg(self.m_btn, text="게임에서 %+d로 바꿨어요" % self.m_v)
            if not self.m_btn.winfo_manager():
                self.m_btn.pack(anchor="w", pady=(8, 0))
        elif self.m_btn.winfo_manager():
            self.m_btn.pack_forget()

    def m_click(self):
        if self.m_v is None:
            return
        self.app.var_judge.set(self.m_v)
        self.app.on_settings()
        self.tick()

    # ------------------------------------------------------------ 9 마무리
    def p_done(self, b):
        a, c0 = self.app, self.cfg
        ok = passed(a)
        left = [(s, n) for s, n in STEPS[:-1] if s not in ok]
        self.lbl_s.configure(text="다 됐어요! 이제 디맥냥이를 켜 두고 평소처럼 치면 돼요." if not left else
                             "아직 남은 게 있어요. 지금 해도 되고, 나중에 [튜토리얼 보기]로 이어서 해도 돼요.")
        if left:
            c = self.card("남은 것")
            for s, n in left:
                a._btn(c, n, lambda s=s: self.go(s)).pack(anchor="w", pady=2)
        c = self.card("내 설정")
        from .ui import WrapFrame
        g = c0.get("geometry")
        for n, v in (("버튼", "자동으로 알아보기" if c0.get("auto_mode") else c0.get("mode")),
                     ("기어 위치", (c0.get("gear_pos") or "가운데") if g else "아직"),
                     ("판정 · 출력 타이밍", "%+d · %+d" % (int(c0.get("judge_setting_ms", 0)), int(c0.get("output_setting_ms", 0)))),
                     ("영점", "%+.1f (%s)" % (float(c0.get("calib_ms", 0.0)), self.ses.zero_status().replace("영점 ", "")))):
            a._lbl(a._row(c, n), str(v), 10, True).pack(side="left")
        c = self.card("같이 켜 두면 좋은 것", "필요 없으면 꺼 주세요. [완료]를 누르면 적용돼요.")
        self.d_rec, self.d_gr = tk.IntVar(value=1), tk.IntVar(value=1)
        self.d_det = tk.IntVar(value=1 if c0.get("detail_view") else 0)
        for txt, v, sub in (("곡마다 기록 저장", self.d_rec, "결과 화면 사진과 친 기록이 남아서 나중에 리플레이와 오답노트를 볼 수 있어요"),
                            ("그래프를 추천 보기로", self.d_gr, "곡 흐름 · 패턴 · 밀도를 한 화면에서"),
                            ("자세히 보기", self.d_det, "출력 타이밍 · FAST/SLOW 범위 · 버튼별 영점까지 만지고 싶은 분")):
            a._ck(c, txt, v, lambda: None).pack(anchor="w", pady=(4, 0))
            self.text(c, "      " + sub, 9, pal.DIM)
        c = self.card("이제 이렇게 써요")
        self.text(c, "• 곡이 끝나면 [판정선] 탭에 이번 곡 결과와 추천이 나와요")
        self.text(c, "• 어디서 밀리는지 궁금하면 [오답노트·기록] 탭")
        self.text(c, "• 게임에서 판정 타이밍을 바꾸면 여기도 같이. 노트 스킨이나 기어 위치를 바꾸면 [한 판 치기]를 한 번 더")
        self.btn_next.configure(text="완료")

    def n_done(self):
        a, c = self.app, self.cfg
        if bool(c.get("record_save")) != bool(self.d_rec.get()):
            a.var_rec.set(self.d_rec.get())
            a.on_record()
        if self.d_gr.get():
            g = next((x for x in a.graph_names if x.startswith(GRAPH_BEST)), None)
            if g:
                a.graph_var.set(g)
                c["graph"] = g
        if bool(c.get("detail_view")) != bool(self.d_det.get()):
            a.var_detail.set(self.d_det.get())
            a.on_detail()
        if self.ses.zero_status().startswith("영점 맞춤"):
            c["checklist_hide"] = True

    # ------------------------------------------------------------ 0.5초마다 (글자가 바뀔 때만 고침)
    def tick(self):
        if self.step == "play":
            self.watch_end()
            self.t_play_lines()
        elif self.step in ("game", "zero", "mine"):
            try:
                if self.step == "game" or not self.ses.in_song():
                    getattr(self, "t_" + self.step)()
            except tk.TclError:
                pass
