"""튜토리얼: 아무것도 모르는 사람도 차례로 따라 하면 게임 준비부터 영점·판정 타이밍까지 다 맞춰지는 안내.
- 한 화면에 할 일 하나. 다 되면 스스로 알아채고, 할 수 있는 곳은 저절로 다음으로 넘어간다. 꾸밈은 넣지 않는다.
- 무엇을 정하고 나면 그것이 실제 화면 어디에 있는지 바로 짚어 준다 (STOPS, 튜토리얼을 열 때마다). 하면서 자리를 익히게.
- 자주 바꾸는 것은 표 하나로 보여 주고(places), 누르면 실제 화면의 그 자리를 짚어 준다 (Tour).

- 게임과 똑같이 넣어야 하는 것(판정·출력 타이밍, 판정 종류, 키)만 사람이 넣고,
  기어 위치·영역·판정선·노트 모양·게임 글자 자리는 한 판 치는 동안 스스로 찾는다 (autoset.py).
- 값을 바꾸는 것은 늘 버튼을 눌렀을 때만 (영점 자동 변경 없음).
- 치는 중에는 글자가 바뀔 때만 화면을 고친다.
"""
from __future__ import annotations

import ctypes
import copy
import time
import tkinter as tk
from tkinter import ttk

from . import config as C
from . import look
from .edition import is_clean
from .look import pal
from .keys_win import key_name

STEPS = (("learn", "FAST/SLOW 배우기"), ("game", "게임 연결하기"), ("values", "게임 설정 옮겨 적기"), ("keys", "버튼과 키 설정"),
         ("play", "첫 판 치기"), ("check", "찾은 것 확인"), ("ind", "인디케이터"), ("zero", "영점 맞추기"),
         ("mine", "내 판정 타이밍"), ("done", "마무리"))
SHORT = {"learn": "배우기", "game": "연결", "values": "설정", "keys": "키", "play": "첫 판", "check": "확인", "ind": "표시",
         "zero": "영점", "mine": "내 타이밍", "done": "완료"}
if is_clean():                      # 클린판: 치는 동안 보여 주는 것이 없으니 그 단계도 없음
    STEPS = tuple(x for x in STEPS if x[0] != "ind")
IDS = [s for s, _ in STEPS]
JUDGES = (("노멀", "노멀 판정"), ("하드", "하드 판정"), ("맥스", "맥스 판정"))
# 추천 인디케이터 모양: 100% 범위를 벗어난 노트에만 FAST/SLOW 글자, 숫자는 모든 노트
IND_BEST = {"seconds": 3.0, "flash_sec": 0.8, "bar": True, "fs_mode": "win", "ms_mode": "up", "fade": "mid",
            "text_fade": "end", "text_scale": 1.3, "swap_colors": False}
# 단계를 끝내면 실제 화면에서 짚어 줄 자리와 할 말 (자리는 places의 이름)
STOPS = {"values": (("judge", "게임에서 쓰는 판정을 여기서 눌러 주세요. 잘 모르면 노멀 그대로 두면 돼요."),
                    ("timing", "방금 정한 판정 타이밍은 여기 있어요. 게임에서 바꾸면 여기도 똑같이 바꿔요.")),
         "keys": (("mode", "치는 버튼은 여기서 바꿔요. [자동]이면 저절로 알아봐요."),
                  ("keys", "방금 확인한 키는 [설정]의 [키 설정]에 있어요. 게임에서 키를 바꾸면 여기로 오세요."),
                  ("color", "게임에서 사이드·트리거 노트 색을 바꿨다면 지금 [게임에서 읽기]를 눌러 주세요. 색이 다르면 노트를 못 찾아요. "
                            "바꾼 적이 없으면 그냥 넘어가요.")),
         "check": (("gear", "방금 찾은 기어 위치예요. 게임에서 기어를 옮기면 여기도 똑같이 골라요."),
                   ("skin", "노트 스킨을 바꾸고 노트를 놓치면 여기를 봐요.")),
         "ind": (("ind", None),),
         "zero": (("zero", "방금 맞춘 영점이에요. 모니터나 해상도를 바꾸면 [영점 조절하기]로 다시 맞춰요."),),
         "mine": (("auto", "방금 쓴 자동 중점은 여기 있어요. 치는 자리가 바뀐 것 같으면 다시 켜서 재 봐요."),
                  ("rec", "추천은 곡이 끝날 때마다 여기에도 나와요.")),
         "done": (("t_graph", "이번 곡을 그래프로 보는 곳이에요. 보고 싶은 그래프는 위 칸에서 골라요."),
                  ("t_coach", "저장한 곡을 여기서 고르면 어디서 밀리고 당겼는지, 어떻게 고칠지 알려줘요."),
                  ("t_rec", "친 곡을 게임처럼 다시 봐요. 아래 [자동으로 저장]을 켜 두면 곡마다 기록이 쌓여요."),
                  ("t_set", "나머지는 모두 [설정]에 있어요. 기어·키·스킨은 [화면·키], 표시 모양은 [인디케이터]에서 바꿔요." if not is_clean() else
                   "나머지는 모두 [설정]에 있어요. 기어·키·스킨은 [화면·키]에서 바꿔요."))}
EASY = "AURORA 4B NORMAL"           # 노트가 드문드문하고 게임에 기본으로 든 곡 (172노트)
ZERO_SONG = "MX 10 이하"      # 영점용: 일부러 어긋나게 칠 여유가 있으면서 노트도 넉넉한 곡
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
        ok |= {"learn", "game", "play", "check"}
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


def zero_mine(ses):
    """영점 화면에 들어온 뒤에 친 판 (계산에 같이 넣는 튜토리얼 첫 판은 뺌: 그때는 글자를 켜라고 안내하기 전)"""
    z = ses.cfg.get("zero_run") or {}
    s0, s1 = float(z.get("start", 0.0)), float(z.get("first", 0.0))
    return [r for r in ses.results if float(r.get("ts", 0.0)) >= s0 and float(r.get("ts", 0.0)) > s1]


def zero_next(ses, z):
    """튜토리얼에서 [다음]으로 가도 되는가: 영점 화면에서 한 판이라도 쳤고 범위가 ±3 안 (한 판만으로는 ±3에 못 들어와서, 튜토리얼 첫 판과 견준 값임)"""
    return bool(z.get("near")) and any(r.get("use", True) and not r.get("excl") for r in zero_mine(ses))


def zero_good(ses):
    """영점이 맞는지: 맞춤으로 적어 뒀거나, 재는 중인데 지금 값이 이미 ±3 안"""
    if ses.zero_run_on():
        z = ses.zero_run_state()
        return bool(zero_next(ses, z) and z.get("inside"))
    return ses.zero_status().startswith("영점 맞춤")


def next_step(app):
    ok = passed(app)
    return next((s for s in IDS if s not in ok), "done")


def _dark():
    """기어 안쪽 색: 밝은 색 조합에서도 노트가 잘 보이게"""
    return "#0b0c10" if not pal.light else look._mix(pal.FIELD, pal.FG, .12)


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
        self.ready, self.fwd, self.jobs = None, False, {}
        self.v_sel = None               # 게임 설정 값: 바꾼 적 없음 "zero" / 직접 넣음 "own"
        self.seen = {}                  # 키 확인: 버튼 → 눌러 본 자리들
        self.l_ok, self.l_marks = set(), []
        self.no_geo = False
        self.shown = set()              # 이번에 열고 나서 이미 짚어 준 자리
        fr = self.frame = tk.Frame(app.root, bg=pal.BG)
        fr.place(x=0, y=0, relwidth=1, relheight=1)
        fr.lift()
        top = tk.Frame(fr, bg=pal.BG)
        top.pack(fill="x", padx=18, pady=(12, 0))
        self.lbl_no = app._lbl(top, "", 9, True, pal.DIM)
        self.lbl_no.pack(side="left")
        app._btn(top, "닫기", self.close).pack(side="right")
        self.dots = tk.Canvas(fr, bg=pal.BG, height=50, highlightthickness=0)
        self.dots.pack(fill="x", padx=10, pady=(6, 0))
        self.dots.bind("<Configure>", lambda e: self._dots())
        hd = tk.Frame(fr, bg=pal.BG)             # 단계 이름과 지금 할 일
        hd.pack(fill="x", padx=18, pady=(10, 8))
        r = tk.Frame(hd, bg=pal.BG)              # 단계 이름 바로 오른쪽에 [다음] [이전]
        r.pack(fill="x")
        self.lbl_t = app._lbl(r, "", 17, True, anchor="w")
        self.lbl_t.pack(side="left")
        self.btn_next = app._btn(r, "다음", self.on_next, primary=True)
        self.btn_next.configure(font=("Malgun Gothic", 11, "bold"), padx=18, pady=5)
        self.btn_next.pack(side="left", padx=(16, 0))
        self.btn_prev = app._btn(r, "이전", lambda: self.move(-1))
        self.lbl_s = app._para(hd, "", 11, fg=pal.FG)
        self.lbl_s.pack(fill="x", pady=(4, 0))
        self.lbl_alert = app._para(fr, "", 10, fg=pal.WARN)      # 창이 숫자를 가림·키가 안 들어옴 같은 안내 (본 화면의 안내 줄은 이 화면에 덮임)
        self.mid = tk.Frame(fr, bg=pal.BG)
        self.mid.pack(fill="both", expand=True, padx=14, pady=(2, 4))
        self.go(step or "home")

    # ------------------------------------------------------------ 예약
    def alive(self):
        return self.app.tut in (self, None) and bool(self.frame.winfo_exists())

    def later(self, name, ms, f):
        """이름마다 하나만 도는 예약 (닫으면 모두 취소)"""
        self.stop_job(name)

        def run():
            self.jobs.pop(name, None)
            if self.alive():
                f()
        self.jobs[name] = self.app.root.after(ms, run)

    def stop_job(self, name):
        j = self.jobs.pop(name, None)
        if j is not None:
            self.app.root.after_cancel(j)

    def show_alert(self, txt):
        self.app._cfg(self.lbl_alert, text=("⚠ " + txt) if txt else "")
        if bool(txt) != bool(self.lbl_alert.winfo_manager()):
            self.lbl_alert.pack(side="bottom", fill="x", padx=18, pady=(2, 10), before=self.mid) if txt else self.lbl_alert.pack_forget()

    def say(self, txt):
        self.app._cfg(self.lbl_s, text=txt)

    def set_ready(self, ok, text="다음", skip="나중에 하기"):
        """제목 옆 버튼: 다 됐으면 노랗게 [다음], 아니면 흐리게 [나중에 하기]"""
        if self.ready == (ok, text, skip):
            return
        self.ready = (ok, text, skip)
        self.btn_next.configure(text=text if ok else skip, bg=pal.OKC if ok else pal.BTN, fg=pal.INK if ok else pal.FG)

    def next_soon(self, ms=800):
        """다 된 것을 잠깐 보여 주고 다음으로"""
        step = self.step
        self.later("next", ms, lambda: self.step == step and self.on_next())

    # ------------------------------------------------------------ 움직이기
    def _dots(self):
        """위쪽: 단계마다 동그라미 하나 (누르면 그 단계로)"""
        cv = self.dots
        cv.delete("all")
        W, n = cv.winfo_width(), len(STEPS)
        if W < 100:
            return
        i, ok, w = IDS.index(self.step) if self.step in IDS else -1, passed(self.app), W / float(n)
        for k in range(n - 1):
            cv.create_line(w * (k + .5) + 14, 15, w * (k + 1.5) - 14, 15, width=3, fill=pal.DONE if IDS[k] in ok else pal.LINE)
        for k, s in enumerate(IDS):
            x, on, d = w * (k + .5), k == i, s in ok
            z = 28 if on else 22
            cv.create_image(x, 15, image=look.pill(cv, z, z, z / 2.0, pal.OKC if on else pal.DONE if d else pal.BTN, pal.BG), tags=s)
            cv.create_text(x, 15, text="✔" if d and not on else str(k + 1), fill=pal.INK if on else pal.FG, tags=s, font=("Malgun Gothic", 10, "bold"))
            cv.create_text(x, 40, text=SHORT[s], fill=pal.OKC if on else pal.DIM, tags=s, font=("Malgun Gothic", 8, "bold" if on else "normal"))
            cv.tag_bind(s, "<Button-1>", lambda e, s=s: self.go(s))
            cv.tag_bind(s, "<Enter>", lambda e: cv.configure(cursor="hand2"))
            cv.tag_bind(s, "<Leave>", lambda e: cv.configure(cursor=""))

    def go(self, step):
        a = self.app
        old, self.step = self.step, step if step in IDS else "home"
        if old == "play" and self.step not in ("play", "check"):
            self._stop_auto()
        if old == "keys":
            a.key_watch = a.bind_req = None
        if old == "learn":
            self.stop_job("fall")
            for k in ("<KeyPress>", "<KeyRelease>"):
                self.frame.unbind(k)
        if old == "zero" and self.step != "zero":
            self._zero_leave()
        self.fwd, fwd = False, self.fwd
        self.ready = None
        for w in self.mid.winfo_children():
            w.destroy()
        self.live = {}
        self.pics = []
        from .ui import ScrollBox
        self.body = ScrollBox(self.mid).body
        i = IDS.index(self.step) if self.step in IDS else -1
        self.lbl_no.configure(text="" if i < 0 else "%d / %d" % (i + 1, len(STEPS)))
        self.lbl_t.configure(text="튜토리얼" if i < 0 else STEPS[i][1])
        self.lbl_s.configure(text="")
        if i >= 0 and not self.btn_prev.winfo_manager():
            self.btn_prev.pack(side="left", padx=(8, 0))
        elif i < 0:
            self.btn_prev.pack_forget()
        self.auto_ok = fwd                      # 앞에서부터 온 때만 저절로 넘김 ([이전]으로 돌아왔는데 또 넘어가지 않게)
        getattr(self, "p_" + self.step)(self.body)
        if self.ready is None:
            self.set_ready(True)
        from .ui import numeric_only
        numeric_only(self.body)
        self._dots()
        if i >= 0 and not state(self.cfg).get("done"):
            state(self.cfg)["step"] = self.step
            self.ctrl.save_cfg()
        self.frame.focus_set()
        self.tick()

    def _zero_leave(self):
        """영점 단계에 들어와서 구경만 하고 나감: 저절로 시작한 것은 저절로 끔"""
        if getattr(self, "z_auto", False) and self.ses.zero_run_on() and not self.ses.zero_run_state().get("n"):
            self.ses.stop_zero_run()
        if self.ses.zero_run_on() and (getattr(self, "z_res", False) or zero_good(self.ses)):      # ±3 안에서 넘어감: 영점은 계속 재고, 이제부터는 평소처럼 치는 판
            self.ses.zero_rest()
            if zero_good(self.ses):
                self.ses.mark_zero_ok()
            self.ctrl.save_cfg()
        self.z_auto = self.z_res = False

    def move(self, d):
        i = IDS.index(self.step) if self.step in IDS else -1
        self.go("home" if i + d < 0 else IDS[min(len(IDS) - 1, i + d)])

    def on_next(self):
        ok = bool(self.ready and self.ready[0])
        f = getattr(self, "n_" + self.step, None)
        if f is not None and f() is False:
            return
        if self.step in IDS and ok:              # [나중에 하기]로 넘긴 것은 끝낸 것으로 치지 않음
            oks = state(self.cfg)["ok"]
            if self.step not in oks:
                oks.append(self.step)
            self.ctrl.save_cfg()
        if self.step == "done":
            state(self.cfg)["done"] = True
            stops = self.stops()
            self.close()
            if stops:
                Tour(self.app, stops)
            return
        stops = self.stops() if ok else None
        if stops:                                # 방금 정한 것이 실제 화면 어디에 있는지 보고 다음 단계로
            self.frame.place_forget()
            Tour(self.app, stops, self.back)
            return
        self.forward()

    def stops(self):
        """이 단계에서 짚어 줄 자리들 (튜토리얼을 다시 열면 다시 나옴)"""
        new = [(k, t) for k, t in STOPS.get(self.step, ()) if k not in self.shown]
        if not new or self.ses.in_song():
            return []
        self.shown.update(k for k, _ in new)
        p = {x["key"]: x for x in places(self.app)}
        p["rec"] = dict(p["timing"], name="추천 판정 타이밍", w=self.app._reccard.card)
        a = self.app                             # 마지막에 한 번씩 보여 줄 탭들 (to: 여기 아래 끝까지 밝게)
        for k, name, page, w, to in (("t_graph", "그래프", "그래프", a._graphrow, a.cv), ("t_coach", "오답노트", "오답노트·기록", a._coachcard.card, None),
                                     ("t_rec", "리플레이와 기록", "오답노트·기록", a._replaycard.card, a._savecard.card), ("t_set", "설정", "설정", a._setrow, None)):
            p[k] = dict(key=k, name=name, page=page, w=w, to=to)
        return [dict(p[k], say=t or p[k]["say"]) for k, t in new]

    def back(self):
        if self.frame.winfo_exists():
            self.frame.place(x=0, y=0, relwidth=1, relheight=1)
            self.frame.lift()
            self.forward()

    def forward(self):
        self.fwd = True
        if self.step == "home":
            self.go(self.start_at)
        else:
            self.move(1)

    def close(self):
        a = self.app
        self._stop_auto()
        self._zero_leave()
        if self.jump_job is not None:
            a.root.after_cancel(self.jump_job)
        for k in list(self.jobs):
            self.stop_job(k)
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
        self.app._lbl(r, name, 10, True, width=15, anchor="w").pack(side="left", padx=(6, 6), anchor="n")
        t = self.app._para(r, "", 10)
        t.pack(side="left", fill="x", expand=True, anchor="n")
        self.live[key] = (d, t)

    def set_line(self, key, ok, txt):
        """ok: True 초록 / False 노랑 / "bad" 빨강 / None 회색"""
        if key in self.live:
            d, t = self.live[key]
            self.app._cfg(d, fg=pal.LATE if ok == "bad" else pal.GREEN if ok else pal.WARN if ok is False else pal.OFF)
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
        self.lbl_s.configure(text="차례로 따라 하면 설정이 끝나요. 중간에 닫아도 이어서 할 수 있어요.")
        self.start_at = IDS[0] if first else st["step"] if st.get("step") in IDS and not st.get("done") else next_step(self.app)
        if st.get("done") and self.start_at == "done":
            self.start_at = IDS[0]
        sub = {"learn": "빠름과 늦음을 직접 눌러 보기", "game": "디맥을 켜면 저절로 확인", "values": "바꾼 적 없으면 버튼 한 번", "keys": "게임에서 쓰는 키 확인",
               "play": "치는 동안 기어와 노트를 저절로 찾기", "check": "잘 찾았는지 보기", "ind": "FAST/SLOW를 게임 위에" if not self.app.obs_edition else "OBS 방송 화면에",
               "zero": "두 판 쳐서 게임과 똑같이 맞추기", "mine": "귀판정을 재고 자동 중점 써 보기", "done": "기록 저장과 그래프 고르기"}
        if self.cfg.get("geometry"):             # 이미 맞춰 둔 사람은 이 표가 먼저
            self.table()
        c = self.card("처음부터 차례로" if self.cfg.get("geometry") else "")
        for i, (s, name) in enumerate(STEPS):
            r = tk.Frame(c, bg=self.CARD, cursor="hand2")
            r.pack(fill="x")
            d, now = s in ok, s == self.start_at
            ws = [tk.Label(r, image=look.pill(r, 22, 22, 11, pal.DONE if d else pal.OKC if now else pal.BTN, self.CARD), compound="center",
                           text="✔" if d else str(i + 1), fg=pal.INK if now and not d else pal.FG, bg=self.CARD, bd=0, font=("Malgun Gothic", 9, "bold")),
                  self.app._lbl(r, name, 11, True, anchor="w", width=18), self.app._lbl(r, sub[s], 9, fg=pal.DIM, anchor="w")]
            for w, px in zip(ws, ((0, 10), 0, 0)):
                w.pack(side="left", pady=5, padx=px)
            for w in [r] + ws:
                w.bind("<Button-1>", lambda e, s=s: self.go(s))
        c = self.card()
        self.text(c, "화면과 키보드만 보고, 기록은 인터넷으로 보내지 않아요. 대전 모드에서는 권하지 않아요.", 9, pal.DIM)
        self.set_ready(True, "시작하기" if self.start_at == IDS[0] else "이어서 하기: " + dict(STEPS)[self.start_at])

    # ------------------------------------------------------------ 배우기: 떨어지는 노트 하나로 FAST/SLOW 알기
    L_GAP, L_WIN = 1.7, 125.0 / 3.0      # 노트 간격(초), 100% 범위(노멀, ms)

    def p_learn(self, b):
        self.lbl_s.configure(text="노트가 노란 선에 닿는 순간 아무 키나 눌러 보세요. 빨리 누르면 FAST, 늦게 누르면 SLOW예요.")
        c = self.card()
        self.l_cv = tk.Canvas(c, height=250, width=200, bg=pal.FIELD, highlightthickness=0, cursor="hand2")
        self.l_cv.pack(fill="x")
        self.l_cv.bind("<Configure>", lambda e: self.l_draw())
        self.l_cv.bind("<Button-1>", lambda e: (self.frame.focus_set(), self.l_press()))
        for k, n in (("l_fast", "일부러 빨리"), ("l_slow", "일부러 늦게"), ("l_hit", "딱 맞게")):
            self.check_line(c, k, n)
        self.l_down = False
        self.frame.bind("<KeyPress>", self.l_key)
        self.frame.bind("<KeyRelease>", lambda e: setattr(self, "l_down", False))
        self.l_t, self.l_hit, self.l_msg = time.perf_counter() + 1.6, False, None
        self.l_lines()
        c = self.card()
        self.more(c, "ms가 뭐예요?", "1000분의 1초예요. 디맥 노멀 판정은 앞뒤로 약 42ms 안에 누르면 MAX 100%%예요. 숫자의 +는 빨리, −는 늦게 눌렀다는 뜻이에요.".replace("%%", "%"))
        self.later("fall", 16, self.l_loop)

    def l_lines(self):
        for k, a, z in (("l_fast", "노트가 선에 닿기 전에 눌러 보세요", "이게 FAST예요"), ("l_slow", "선을 살짝 지나간 다음 눌러 보세요", "이게 SLOW예요"),
                        ("l_hit", "선에 닿는 순간 눌러 보세요", "이게 MAX 100%예요")):
            self.set_line(k, True if k in self.l_ok else None, z if k in self.l_ok else a)
        self.set_ready(len(self.l_ok) == 3 or "learn" in passed(self.app), skip="건너뛰기")

    def l_draw(self):
        cv = self.l_cv
        cv.delete("all")
        W = cv.winfo_width()
        if W < 100:
            return
        x = self.l_x = W * .28
        cv.create_rectangle(x - 55, 0, x + 55, 250, fill=_dark(), outline=pal.LINE)
        cv.create_rectangle(x - 55, 196, x + 55, 202, fill=pal.OKC, outline="")
        cv.create_text(x, 226, text="아무 키나 누르기", fill=pal.DIM, font=("Malgun Gothic", 9))
        cv.create_rectangle(x - 48, -30, x + 48, -14, fill=pal.EARLY, outline="", tags="note")
        m = self.l_m = W * .72
        cv.create_text(m, 74, text="", tags="msg", font=("Malgun Gothic", 24, "bold"))
        cv.create_text(m, 110, text="", tags="ms", font=("Malgun Gothic", 12), fill=pal.FG)
        # 진짜 인디케이터와 같은 모양: 왼쪽 빠름, 오른쪽 늦음
        cv.create_rectangle(m - 100, 168, m + 100, 176, fill=pal.TRACK, outline="")
        cv.create_rectangle(m - self.L_WIN * .8, 168, m + self.L_WIN * .8, 176, fill=pal.DONE, outline="")
        cv.create_line(m, 158, m, 186, fill=pal.FG, width=2)
        for dx, t, col in ((-100, "빠름", pal.EARLY), (0, "100%", pal.GREEN), (100, "늦음", pal.LATE)):
            cv.create_text(m + dx, 200, text=t, fill=col, font=("Malgun Gothic", 9))
        self.l_show()

    def l_show(self):
        cv = self.l_cv
        cv.delete("mark")
        for i, e in enumerate(self.l_marks[-6:][::-1]):
            x = self.l_m + max(-100.0, min(100.0, e * .8))
            cv.create_line(x, 160, x, 184, width=4 if i == 0 else 2, tags="mark", fill=look._mix(self.l_kind(e)[1], pal.FIELD, min(.8, i * .16)))
        if self.l_msg:
            cv.itemconfigure("msg", text=self.l_msg[0], fill=self.l_msg[1])
            cv.itemconfigure("ms", text=self.l_msg[2])

    def l_kind(self, e):
        return ("FAST", pal.EARLY, "l_fast") if e < -self.L_WIN else ("SLOW", pal.LATE, "l_slow") if e > self.L_WIN else ("MAX 100%", pal.GREEN, "l_hit")

    def l_loop(self):
        if self.step != "learn":
            return
        if self.ses.in_song():                     # 게임을 치는 중이면 멈춤
            self.later("fall", 500, self.l_loop)
            return
        d = time.perf_counter() - self.l_t
        if d > .42:
            self.l_t += self.L_GAP * max(1, int((d - .42) / self.L_GAP) + 1)
            self.l_hit = False
            d = time.perf_counter() - self.l_t
        if hasattr(self, "l_x"):
            y = 199 + d * 175 if not self.l_hit else -40
            self.l_cv.coords("note", self.l_x - 48, y - 8, self.l_x + 48, y + 8)
        self.later("fall", 12, self.l_loop)

    def l_key(self, e):
        if e.keysym in ("Escape", "Tab") or self.l_down:          # 누르고 있을 때 되풀이되는 것은 한 번만
            return
        self.l_down = True
        self.l_press()

    def l_press(self):
        from .analysis import signed
        e = (time.perf_counter() - self.l_t) * 1000.0
        if self.l_hit or abs(e) > 350 or not hasattr(self, "l_m"):
            return
        self.l_hit = True
        name, col, key = self.l_kind(e)
        self.l_marks = (self.l_marks + [e])[-6:]
        self.l_msg = (name, col, "%s ms" % signed(e, 0) + (" · 조금만 천천히" if e < -self.L_WIN else " · 조금만 빨리" if e > self.L_WIN else " · 딱 맞아요"))
        self.l_show()
        if key not in self.l_ok:
            self.l_ok.add(key)
            self.l_lines()
            if len(self.l_ok) == 3:
                self.say("디맥냥이는 이걸 모든 노트마다 재서 알려 줘요.")
                self.next_soon(1500)

    # ------------------------------------------------------------ 1 게임 켜기
    def p_game(self, b):
        self.lbl_s.configure(text="디맥을 켜 주세요. 세 개가 모두 초록색이 되면 저절로 다음으로 가요.")
        c = self.card()
        for k, n in (("g_on", "게임"), ("g_full", "창 방식"), ("g_main", "모니터")):
            self.check_line(c, k, n)
        c = self.card("준비")
        self.text(c, "• 게임 설정의 디스플레이 모드를 Borderless Windowed로 고르기")
        self.text(c, "• 디맥냥이 창은 노트가 내려오는 곳을 가리지 않게 두기")

    def t_game(self):
        from .gamewin import game_info, window_ok
        g = game_info()
        ok = bool(g and not g["min"] and g["main"] and (g["full"] or window_ok(g)))
        self.set_ready(ok)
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
        self.set_line("g_full", ok or not g["main"] and g["full"], "화면을 꽉 채우고 있어요 (%d×%d)" % g["size"] if g["full"] else
                      "창 모드예요 (%d×%d). 이대로 써도 돼요. 치는 중에는 창을 옮기지 마세요." % g["size"] if ok else
                      "창이 너무 작거나 화면 밖으로 나가 있어요 (%d×%d). 1176×664 이상으로 키워 화면 안에 두거나, Borderless Windowed로 바꿔 주세요." % g["size"])
        self.set_line("g_main", g["main"], "주 모니터에 있어요" if g["main"] else "다른 모니터에 있어요. 주 모니터로 옮겨 주세요.")
        if self.auto_ok and ok:
            self.auto_ok = False
            self.say("연결됐어요.")
            self.next_soon()

    # ------------------------------------------------------------ 2 게임과 똑같이
    def p_values(self, b):
        a = self.app
        self.lbl_s.configure(text="디맥냥이는 게임과 같은 기준으로 재야 해요. 게임에서 이 두 숫자를 바꾼 적이 있나요?")
        if self.v_sel is None and (self.cfg.get("timing_set") or int(self.cfg.get("judge_setting_ms", 0)) or int(self.cfg.get("output_setting_ms", 0))):
            self.v_sel = "own" if int(self.cfg.get("judge_setting_ms", 0)) or int(self.cfg.get("output_setting_ms", 0)) else "zero"
        c = self.card("판정 타이밍 · 출력 타이밍", "게임 설정에 있는 숫자예요. 잘 모르겠으면 게임 설정을 열어서 두 숫자가 0인지 봐 주세요.")
        f = tk.Frame(c, bg=self.CARD)
        f.pack(fill="x", pady=(0, 6))
        a._btn(f, "바꾼 적 없어요 (둘 다 0)", lambda: self.v_pick("zero"), primary=self.v_sel == "zero").pack(side="left")
        a._btn(f, "숫자가 있어요, 직접 넣을게요", lambda: self.v_pick("own"), primary=self.v_sel == "own").pack(side="left", padx=8)
        if self.v_sel == "own":
            self.text(c, a.SAME_AS_GAME, 11, pal.WARN)
            r = a._row(c, "판정 타이밍")
            a._spin(r, a.var_judge, -150, 150, 1, "%.0f", a.on_settings).pack(side="left")
            r = a._row(c, "출력 타이밍")
            a._spin(r, a.var_out, -150, 150, 1, "%.0f", a.on_settings).pack(side="left")
        self.text(c, "좋은 값을 찾으려고 하지 않아도 돼요. 나에게 맞는 값은 뒤에서 알려 드려요.", 9, pal.DIM)
        self.more(c, "둘이 뭐가 달라요?", "판정 타이밍은 '언제 누르면 100%인지'를, 출력 타이밍은 '노트가 언제 내려오는지'를 옮기는 값이에요. "
                                   "디맥냥이는 이 숫자를 보고 게임과 같은 기준으로 계산하니, 게임에서 바꾸면 여기도 꼭 같이 바꿔 주세요.")
        self.set_ready(self.v_sel is not None)
        c = self.card("게임에서 하나만 켜 주세요")
        self.text(c, "게임 설정 → GAME → PLAY HUD SETTINGS에서 FAST/SLOW 가이드를 켜고, 출력 내용은 TEXT로 두세요. 영점을 더 빨리 맞출 수 있어요.")

    def judge_now(self):
        return self.app._fs_preset_name(float(self.cfg.get("window_ms", 125 / 3.0)))

    def judge_row(self, r, cmd, best=None):
        self.var_j = tk.StringVar(value=self.judge_now())
        for n, full in JUDGES:
            tk.Radiobutton(r, text=n + (" (추천)" if full == best else ""), value=full, variable=self.var_j, command=cmd,
                           **look.toggle_kw(r, True)).pack(side="left", padx=(0, 14))

    def on_judge(self):
        a, v = self.app, dict(self.app._fs_presets())[self.var_j.get()]
        same = abs(float(self.cfg.get("fs_ms") or 0) - float(self.cfg.get("window_ms") or 0)) < 0.01
        a.var_win.set(v)
        if same:                      # FAST/SLOW 범위를 따로 정해 둔 사람 것은 그대로
            a.var_fs.set(v)
        a.on_settings()

    def v_pick(self, k):
        self.v_sel = k
        if k == "zero":
            self.cfg["ear_keep"] = None             # 둘 다 0이라고 했으니 묶어 둔 것도 풀기
            self.app.var_judge.set(0)
            self.app.var_out.set(0)
            self.app.on_settings()
        self.go("values")

    def n_values(self):
        if self.v_sel is None:
            return
        self.app.on_settings()
        self.cfg["timing_set"] = True

    # ------------------------------------------------------------ 3 버튼과 키
    def p_keys(self, b):
        a = self.app
        self.lbl_s.configure(text="치는 버튼을 고르고, 게임에서 쓰는 키를 하나씩 눌러 보세요. 맞는 칸은 초록색이 돼요.")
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
        self.btn_seq.configure(hold=("그만",))
        self.btn_seq.pack(side="right")
        self.kcv = tk.Canvas(c, height=230, width=200, bg="#0f1116", highlightthickness=0)
        self.kcv.pack(fill="x", pady=(10, 4))
        self.kcv.bind("<Configure>", lambda e: self.draw_keys())
        self.lbl_k = self.text(c, "", 11, pal.OKC)
        c = self.card("여러 버튼을 치나요?")
        self.var_auto = tk.IntVar(value=1 if self.cfg.get("auto_mode") or not self.cfg.get("mode_picked") else 0)
        a._ck(c, "4·5·6·8버튼을 저절로 알아보기 (추천)", self.var_auto, lambda: None).pack(anchor="w")
        self.text(c, "내가 치는 버튼은 모두 위에서 골라 키를 확인해 주세요.", 9, pal.DIM)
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
        self.keys_ready()

    def keys_ready(self):
        n, m = len(self.seen.get(self.kmode, ())), len(self.chans())
        self.set_ready(n >= m or bool(self.cfg.get("keys_ok")), skip="확인 없이 넘어가기")
        if n >= m:
            self.say("%s 키가 모두 맞아요. 다른 버튼도 치면 위에서 골라 확인해 보세요." % self.kmode)
        elif n:
            self.say("%d / %d칸 확인했어요." % (n, m))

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
        done = self.seen.get(self.kmode, ())

        def box(ch, xa, ya, xb, yb, col):
            lit, sel = ch in self.hot, ch == want
            cv.create_rectangle(xa, ya, xb, yb, fill=pal.OKC if lit else "#4a4224" if sel else col,
                                outline=pal.OKC if sel or lit else pal.GREEN if ch in done else "#3a4152", width=2 if sel or ch in done else 1, tags=ch)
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
            self.seen.setdefault(self.kmode, set()).update(hit)
            self.keys_ready()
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

    def _put(self, ch, kid, add=False):
        km = self.cfg["modes"][self.kmode]["keymap"]
        for c2, ks in km.items():                  # 다른 자리에 쓰던 키면 거기서 뺌
            if isinstance(ks, list) and kid in ks and c2 != ch:
                ks.remove(kid)
        km[ch] = (self.keys_of(ch) + [kid]) if add and kid not in self.keys_of(ch) else self.keys_of(ch) if add else [kid]
        self.seen.setdefault(self.kmode, set()).add(ch)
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

    def _ask(self, second=False):
        # second: 5B 가운데 레인은 양손으로 치므로 두 번째 키도 이어서 물어봄
        chs, i = self.seq
        self.btn_seq.configure(text="그만")
        self.say_keys("%s 자리의 다른 손 키도 눌러 주세요. 한 키만 쓰면 방금 누른 키를 한 번 더 누르세요." % C.CH_LABEL[chs[i]] if second else
                      "%s 자리에서 치는 키를 눌러 주세요%s" % (C.CH_LABEL[chs[i]], " (%d/%d)" % (i + 1, len(chs)) if len(chs) > 1 else ""))
        self.draw_keys()

        def got(kid):
            if self.step != "keys" or self.seq is None:
                return
            self._put(chs[i], kid, add=second)
            if self.kmode == "5B" and chs[i] == "L3" and not second:
                self._ask(second=True)
                return
            if i + 1 < len(chs):
                self.seq = (chs, i + 1)
                self._ask()
            else:
                self.seq_stop()
                self.say_keys("정했어요. 한 번씩 눌러서 확인해 보세요.", pal.GREEN)
                self.keys_ready()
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
        self.lbl_s.configure(text="게임에서 아무 곡이나 끝까지 쳐 주세요. 치는 동안 아래 네 가지를 저절로 찾아요.")
        c = self.card()
        for k, n in (("a_gear", "기어 위치·영역"), ("a_skin", "노트 모양"), ("a_text", "FAST/SLOW 글자"), ("a_res", "결과 화면")):
            self.check_line(c, k, n)
        c = self.card("이렇게 치면 잘 찾아요")
        self.text(c, "• 편하게 칠 수 있는 곡. 노트가 300개 넘게 나오면 좋아요")
        self.text(c, "• 게임의 FAST/SLOW 가이드를 켜고(출력 내용은 TEXT), 몇 번은 일부러 빠르게와 늦게 쳐서 글자를 띄워 주세요")
        self.text(c, "• 디맥냥이 창은 기어와 결과 숫자를 안 가리는 곳에")
        self.text(c, "• 끝나면 결과 화면에서 숫자가 다 올라갈 때까지 3초만 기다려 주세요")
        f = tk.Frame(self.body, bg=self.BG)
        f.pack(fill="x", padx=4, pady=6)
        self.app._btn(f, "처음부터 다시 찾기", self.restart_auto).pack(side="left")
        self.app._btn(f, "직접 맞추기", self.by_hand).pack(side="left", padx=6)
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
        if self.step == "play":
            self.set_ready(bool(self.over and s == "done"), skip="건너뛰기")
        if f:
            self.set_line("a_gear", True, "%s 기어를 찾았어요 (%d레인)%s" % (f["pos"], f["lanes"], " · 맞춰 둔 것과 같아요" if f.get("same") else ""))
        else:
            self.set_line("a_gear", False if self.err else None, self.err or "노트가 내려오면 찾아요")
        if self.skin:
            self.set_line("a_skin", True, self.skin_text())
        else:
            self.set_line("a_skin", None, "치는 키와 견주는 중이에요" if f else "기어를 찾은 다음에 봐요")
        if self.rec:
            self.set_line("a_text", True if self.text_ok() else None, "자리를 찾았어요" if self.text_ok() else "못 찾았어요. 영점 맞출 때 다시 찾아요")
            self.set_line("a_res", True, "읽었어요: MAX 100%% %d개 · 나머지 %d개" % (self.rec["game"][0], self.rec["non100"])
                          if self.rec.get("game") else "읽었어요")
        else:
            self.set_line("a_text", True if self.text_ok() else None, "자리를 찾았어요" if self.text_ok() else "FAST나 SLOW가 뜨면 찾아요")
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
            self.on_next()

    def text_ok(self):
        """게임 FAST/SLOW 글자가 뜨는 자리를 확인했는지"""
        from .capture import fs_key
        p = self.cfg.get("fs_pos") or {}
        return bool(p.get("pos")) and p.get("key") == fs_key(self.cfg)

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
            self.text(r, self.skin_text())
        else:
            self.text(r, "보통 스킨이면 모두 꺼 두면 돼요.", 9, pal.DIM)
        if f and self.over and self.rec is None:
            self.text(r, "결과 화면은 못 읽었어요. 게임 창이 화면을 꽉 채우는지, 디맥냥이 창이 결과 숫자를 가리지 않는지 봐 주세요.", 9, pal.WARN)
        self.sk = {}
        from .autoset import SKIN_KEYS, SKIN_NAME
        for k in SKIN_KEYS + ("cat_notes",):              # 고양이는 저절로 못 알아봐서 지금 설정을 그대로 보여 줌
            v = tk.IntVar(value=1 if (rec if rec and k in SKIN_KEYS else self.cfg).get(k) else 0)
            self.sk[k] = v
            a._ck(r, SKIN_NAME[k] + ("  (추천)" if rec and rec.get(k) else ""), v, lambda: None).pack(anchor="w")
        q = tk.Frame(r, bg=r["bg"])
        q.pack(fill="x", pady=(8, 0))
        a._lbl(q, "게임 이펙터 FADE", 10, anchor="w").pack(side="left", padx=(0, 10))
        cb = ttk.Combobox(q, textvariable=a.var_fade, values=a.FADE_NAMES, state="readonly", width=10)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: a.on_fade())
        if self.rec and self.rec.get("excl") and not self.rec.get("ladder"):
            a._lbl(r, "이번 판", 10, True, anchor="w").pack(fill="x", pady=(10, 0))
            tot = sum(self.rec["game"])
            self.text(r, "게임 노트 %d개 중 %d개를 읽었어요." % (tot, self.rec["n"]) + (
                " 이 판은 영점에 안 써요.") + ("\n" + self.rec["why"][1] if self.rec.get("why") else ""))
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
        self.set_ready(True, "이대로 쓰기")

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
            for v, k in ((a.var_dark, "dark_notes"), (a.var_ring, "ring_notes"), (a.var_cat, "cat_notes"), (a.var_big, "big_effects")):
                v.set(1 if self.cfg.get(k) else 0)
        except Exception:
            pass

    def n_check(self):
        if not self.cfg.get("geometry"):
            if not self.no_geo:                  # 한 번은 알려 주고, 또 누르면 다음으로 (여기 갇히지 않게)
                self.no_geo = True
                self.lbl_c.configure(text="아직 영역이 없어요. 위에서 기어 위치를 고르거나 한 판 쳐 주세요. 나중에 하려면 한 번 더 누르세요.")
                self.set_ready(False)
                return False
            return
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
        self.lbl_s.configure(text="노트를 칠 때마다 빨랐는지 늦었는지 %s에 보여 줘요." % ("OBS 방송 화면" if obs else "게임 위") +
                             (" 게임 위에는 안 떠요." if obs else " 처음이라면 추천 모양으로 두면 돼요."))
        c = self.card("이렇게 보여요")
        self.pbox = tk.Frame(c, bg=self.CARD)
        self.pbox.pack(anchor="w")
        self.text(c, "가운데가 딱 맞음, 왼쪽이 빠름, 오른쪽이 늦음. 굵은 선이 방금 친 노트예요.", 9, pal.DIM)
        f = tk.Frame(c, bg=self.CARD)
        f.pack(fill="x", pady=(8, 0))
        a._btn(f, "추천 모양으로", self.ind_best, primary=True).pack(side="left")
        a._btn(f, "숫자는 벗어났을 때만", lambda: self.ind_best("fs")).pack(side="left", padx=(6, 0))
        a._btn(f, "내 마음대로 바꾸기", lambda: self.leave_to("인디케이터")).pack(side="left", padx=6)
        self.lbl_i = self.text(c, "", 9, pal.GREEN)
        if not obs:
            c = self.card("자리와 크기", "치면서 눈에 잘 들어오는 높이로 옮겨 보세요.")
            f = tk.Frame(c, bg=self.CARD)
            f.pack(fill="x")
            a._ck(f, "게임 위에 켜기", a.var_ind, a.on_indicator).pack(side="left", padx=(0, 10))
            self.b_mv = a._btn(f, "자리 옮기기", self.ind_move)
            self.b_mv.configure(hold=("이동 끝",))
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

    def ind_best(self, ms=None):
        a, x = self.app, dict(IND_BEST, **({"ms_mode": ms} if ms else {}))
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
        self.lbl_i.configure(text="FAST/SLOW 글자는 100% 범위를 벗어났을 때만 떠요. " + ("숫자도 벗어났을 때만 나와요." if ms else "숫자는 노트마다 나와요."))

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
        self.lbl_s.configure(text="다 맞췄어요. 이제 디맥냥이와 게임이 똑같이 봐요." if self.z_fin() else
                             "디맥냥이가 게임과 똑같이 보도록 맞춰요. 아래 둘 중 편한 쪽으로 두 판 쳐요. 한 판 만에 초록색(±3 안)이 되면 바로 넘어가도 돼요. 아직 넓으면 더 쳐요. 점수는 신경 쓰지 마세요.")
        self.z_auto = False
        a._zero_ban(self.body).pack(fill="x", pady=(6, 2))
        old = "zero_judge" in state(self.cfg)
        if self.z_fin() and old:                # 되돌릴 것이 있으면 맨 위에
            self.p_zero_end()
        elif not self.z_fin() and not self.ses.zero_run_on():
            self.z_start()                      # 모으기만 저절로 시작. 영점은 버튼을 눌러야만 바뀜
            self.z_auto = True
        elif not self.z_fin():
            self.z_res = self.ses.zero_resume()
        if not self.z_fin():
            c = self.card("① 게임과 똑같이 맞추기", "게임 설정을 열고 둘 다 똑같이 맞춰 주세요. 다르면 그 차이만큼 틀린 값이 나와요.")
            self.text(c, "게임의 FAST/SLOW 가이드를 반드시 켜고, 출력 내용은 TEXT로 두세요. 눈금이 아니라 FAST/SLOW 글자가 떠야 디맥냥이가 읽어요.", 11, pal.WARN, bold=True)
            r = a._row(c, "판정 종류")
            self.judge_row(r, self.z_judge)
            r = a._row(c, "판정 타이밍")
            a._spin(r, a.var_judge, -150, 150, 1, "%.0f", a.on_settings).pack(side="left")
            self.check_line(c, "z_kind", "판정 종류 확인")
            self.check_line(c, "z_fs", "FAST/SLOW 가이드")
            c = self.card("② 둘 중 편한 쪽으로 두 판", "판마다 결과 화면의 숫자가 다 올라갈 때까지 봐 주세요.")
            self.text(c, "쉬운 곡 (%s): 한 판은 일부러 빠르게, 한 판은 일부러 늦게 치기" % ZERO_SONG, 11, pal.FG, bold=True)
            self.text(c, "어려운 곡: 결과가 70~80%쯤 나오게 개박살 내기 두 판. 90% 이하가 많이 뜰수록 좋아요. 끝까지만 치면 돼요.", 11, pal.FG, bold=True)
            self.check_line(c, "z_f", "FAST 글자")
            self.check_line(c, "z_s", "SLOW 글자")
            self.check_line(c, "z_r", "영점 ±3 안")
        else:
            c = self.card("내 영점")
        h = tk.Frame(c, bg=self.CARD)
        h.pack(fill="x")
        x = tk.Frame(h, bg=self.CARD)
        x.pack(side="left")
        a._lbl(x, "디맥냥이 전용 숫자 (게임 판정 아님)", 10, True, fg=pal.WARN, anchor="w").pack(anchor="w")
        self.z_big = a._lbl(x, "", 26, True, anchor="w")
        self.z_big.pack(anchor="w")
        self.z_sub = a._lbl(x, "", 9, fg=pal.DIM, anchor="w")
        self.z_sub.pack(anchor="w")
        self.z_btn = a._btn(h, "시작하기", self.z_click, primary=True)
        self.z_btn.configure(font=("Malgun Gothic", 11, "bold"), padx=16, pady=6)
        q = a._btn(h, "궁금하면 ?", self.z_help)                   # 자주 묻는 것: 누르면 작은 창으로
        q.configure(font=("Malgun Gothic", 10), padx=10, pady=7)
        q.pack(side="right", padx=(6, 0))
        self.z_btn.pack(side="right")
        self.z_re = a._btn(h, "다시 재기", self.z_again)            # 추천값을 넣지 않고도 처음부터 다시
        self.z_re.configure(font=("Malgun Gothic", 10), padx=10, pady=7)
        self.z_cv = tk.Canvas(c, height=12, width=200, bg=self.CARD, highlightthickness=0)
        self.z_cv.pack(fill="x", pady=(10, 4))
        self.z_txt = self.text(c, "", 10)
        if self.z_fin() and not old:
            self.p_zero_end()

    def z_help(self):
        self.app._help("영점, 궁금하면", self.app.zero_faq())

    def z_fin(self):
        return not self.ses.zero_run_on() and self.ses.zero_status().startswith("영점 맞춤")

    def z_judge(self):
        """영점을 맞추느라 판정 종류를 바꿈: 끝나고 되돌릴 수 있게 처음 것을 적어 둠 (창을 닫아도 남음)"""
        st, old = state(self.cfg), self.judge_now()
        self.on_judge()
        if "zero_judge" not in st and old in [f for _, f in JUDGES]:
            st["zero_judge"] = old
        if st.get("zero_judge") == self.judge_now():
            st.pop("zero_judge")
        self.ctrl.save_cfg()
        self.tick()

    def p_zero_end(self):
        """③ 다 맞춘 뒤에만: 바꿨던 판정 종류 되돌리기 · 일부러 어긋나게 친 기록 비우기"""
        a, old = self.app, state(self.cfg).get("zero_judge")
        c = self.card("③ 원래대로 되돌리기" if old else "")
        if old:
            self.text(c, "게임의 판정 종류를 %s으로 되돌린 다음 눌러 주세요. 계속 지금 판정으로 칠 거면 그냥 넘어가도 돼요." % old)
            a._btn(c, "%s으로 되돌리기" % old, self.z_back, primary=True).pack(anchor="w", pady=(6, 8))
        self.text(c, "일부러 어긋나게 친 판이 판정 타이밍 추천에 섞이지 않게 비워 주세요. 영점과 저장한 기록은 그대로예요.", 9, pal.DIM)
        f = tk.Frame(c, bg=self.CARD)
        f.pack(fill="x", pady=(4, 0))
        a._btn(f, "이번에 모은 기록 비우기", self.z_clear).pack(side="left")
        self.lbl_z = a._lbl(f, "", 9, fg=pal.GREEN)
        self.lbl_z.pack(side="left", padx=10)

    def z_back(self):
        self.var_j = tk.StringVar(value=state(self.cfg).pop("zero_judge"))
        self.on_judge()
        self.ctrl.save_cfg()
        self.go("zero")

    def z_clear(self):
        self.app.on_reset()
        self.lbl_z.configure(text="비웠어요")

    def t_zero_lines(self, on):
        """① 아래 두 줄: 맞추는 동안 친 판의 결과로 저절로 확인"""
        rs = zero_mine(self.ses) if on else []
        name = {"normal": "노멀", "hard": "하드", "max": "맥스"}
        r = rs[-1] if rs else None
        if r is None:
            self.set_line("z_kind", None, "한 판 치면 게임과 같은지 확인해요")
        elif r.get("judge_set"):
            self.set_line("z_kind", False, "방금 판은 게임이 %s 판정이었어요. 그 판은 %s로 계산했으니 괜찮아요. 다음 판부터는 게임과 위의 칸을 똑같이 맞춰 주세요." % (
                (name.get(r.get("judge"), "다른"),) * 2))
        else:
            self.set_line("z_kind", True, "방금 판은 %s 판정으로 계산했어요" % name.get(r.get("judge"), "지금"))
        self.z_side = self.sides(rs)
        for key, k_, how, word in (("z_f", 0, "노트가 선에 닿기 조금 전에 누르세요. FAST와 MAX 90%가 많이 뜨면 돼요.", "FAST"),
                                   ("z_s", 1, "선을 살짝 지난 다음 누르세요. SLOW와 MAX 90%가 많이 뜨면 돼요.", "SLOW")):
            m = self.z_side[k_]
            self.set_line(key, None if not m else m >= self.Z_MIN, how if not m else "%s %d개. 충분해요." % (word, m) if m >= self.Z_MIN else
                          "%s %d개. %d개는 넘게, 조금 더 %s 한 판 쳐 주세요." % (word, m, self.Z_MIN, "빠르게" if not k_ else "늦게"))
        k = sum(1 for r in rs for x in (r.get("lab") or ()) if x)
        miss = sum(int(r.get("non100") or 0) for r in rs)
        if k:
            self.set_line("z_fs", True, "게임이 띄운 글자를 읽고 있어요 (%d개)" % k)
        elif miss >= 5:
            self.set_line("z_fs", False, "글자를 하나도 못 읽었어요. 가이드가 켜져 있는지, 출력 내용이 TEXT인지 봐 주세요. 끄는 건 자동 중점 때만이에요.")
        else:
            self.set_line("z_fs", None, "PLAY HUD SETTINGS에서 FAST/SLOW 가이드를 켜고 TEXT로 두세요. 치면 확인해요.")
        return rs, miss

    Z_MIN = 30                               # 한쪽에 이만큼은 있어야 경계가 잡힘 (가상 시험: 이보다 적으면 범위 ±3에서 안 줄어듦)

    def sides(self, rs):
        """100%를 벗어난 노트가 빠른 쪽·늦은 쪽에 몇 개인지. 게임 글자를 읽은 판은 글자로, 못 읽은 판은 결과 숫자를 치우친 쪽에"""
        f = s = 0
        for r in rs:
            if r.get("excl") or not r.get("use", True):
                continue
            lab = r.get("lab") or ()
            a, b = sum(1 for x in lab if x < 0), sum(1 for x in lab if x > 0)
            if not a + b and r.get("e0"):
                e = sorted(r["e0"])
                m = e[len(e) // 2] + float(self.cfg.get("calib_ms", 0.0))
                a, b = (int(r.get("non100") or 0), 0) if m < 0 else (0, int(r.get("non100") or 0))
            f, s = f + a, s + b
        return f, s

    def z_start(self):
        self.ses.start_zero_run()
        # 방금 튜토리얼에서 끝까지 친 판도 같은 설정이면 계산에 넣음 (글자를 못 읽었어도 결과 숫자는 쓸 수 있음). 아래 확인 줄에는 안 넣음 (zero_mine)
        if self.rec is not None and self.rec.get("ts") and getattr(self, "skin_same", False) and not self.rec.get("excl"):
            self.cfg["zero_run"].update(start=float(self.rec["ts"]) - 1.0, first=float(self.rec["ts"]))
        self.ctrl.save_cfg()

    def n_zero(self):
        """[다음]: ±3 안이면 추천 영점을 넣고 넘어감. 그 뒤에 친 판도 계속 모음 (_zero_leave)"""
        if self.ses.zero_run_on() and zero_next(self.ses, self.ses.zero_run_state()):
            self.ses.apply_zero_run()
            self.ctrl.save_cfg()

    def z_again(self):
        if self.app.on_zero_again():
            self.go("zero")

    def z_click(self):
        a = self.app
        z = self.ses.zero_run_state() if self.ses.zero_run_on() else {}      # 화면을 아직 안 그렸어도(곡 중이면 쉼) 누를 수 있음
        if not self.ses.zero_run_on():
            self.z_start()
            self.go("zero")                     # 다시 맞추기: ①부터 보여 줌
            return
        elif z.get("done") and z.get("inside"):
            self.ses.stop_zero_run()
            self.ctrl.save_cfg()
        else:
            a.on_zero_apply()
        a.refresh()
        if self.z_fin():
            self.go("zero")                 # 다 맞춤: ③을 보여 줌
        else:
            self.tick()

    def t_zero(self):
        a = self.app
        on = self.ses.zero_run_on()
        cur = float(self.cfg.get("calib_ms", 0.0))
        fin = self.z_fin()
        z = self.ses.zero_run_state() if on else {}
        half = z.get("half")
        rs, miss = self.t_zero_lines(on)
        if not rs:                               # 첫 판만 있을 때: 아직 시작 전으로 보여 줌
            half = None
            z = {k: v for k, v in z.items() if k in ("n", "cur", "mode", "skip")}
        ok = bool(z.get("done") and z.get("inside"))
        near = on and zero_next(self.ses, z)      # [다음]을 누르면 추천값을 넣고 넘어감 (n_zero). 영점은 계속 잼
        for key, m in zip(("z_f", "z_s"), self.z_side):      # 한쪽으로만 쏠려 쳤어도 범위가 좁혀졌으면 됨
            if near and m < self.Z_MIN:
                self.set_line(key, True, "이만하면 충분해요")
        if half is None:
            self.set_line("z_r", None, "한 판 치면 확인해요")
        elif z.get("near"):
            self.set_line("z_r", True, "지금 ±%.1f. 들어왔어요." % half)
        else:
            self.set_line("z_r", "bad", "지금 ±%.1f. 더 쳐 주세요." % half)
        a._cfg(self.z_big, text="영점 %+.1f ±%.1f" % (cur, half) if half is not None else "영점 %+.1f" % cur, fg=pal.GREEN if fin or near else pal.FG)
        if not on:
            a._cfg(self.z_sub, text=self.ses.zero_status())
            a._cfg(self.z_btn, text="다시 맞추기" if fin else "시작하기")
            t = "다 맞췄어요. 모니터나 해상도를 바꾸면 그때 다시 맞춰 주세요." if fin else "[시작하기]를 누르고 두 판 쳐 주세요."
        else:
            a._cfg(self.z_sub, text="%d판 모았어요" % z.get("n", 0))
            f_, s_ = self.z_side
            both = min(f_, s_) >= self.Z_MIN
            if both:
                go = "한 판 더 쳐 주세요. 절반은 빠르게 절반은 늦게 치거나, 어려운 곡을 한 번 더 개박살 내면 돼요. 먼저 넘어가려면 [나중에 이어서]를 누르세요. 그 뒤에 친 판도 계속 모여요."
            elif max(f_, s_) >= self.Z_MIN:
                go = "이제 일부러 %s 한 판 치거나, 어려운 곡을 한 판 더 개박살 내 주세요." % ("늦게" if f_ > s_ else "빠르게")
            else:
                go = "쉬운 곡을 빠르게 한 판, 늦게 한 판 치거나, 어려운 곡을 두 판 개박살 내 주세요."
            if "best" not in z:
                t = go if not rs else "아직 계산할 노트가 모자라요. " + go
            elif z.get("at_end"):
                t = "맞는 값을 못 찾았어요. 게임의 판정 종류와 판정 타이밍을 디맥냥이에도 똑같이 넣었는지 봐 주세요."
            elif z.get("amb"):
                t = "빠른 쪽과 느린 쪽 값이 비슷하게 맞아서 아직 못 정했어요. " + go
            elif ok:
                t = "지금 영점이 잘 맞아요. [끝내기]를 누르면 돼요."
            elif near:
                t = "추천 영점은 %+.1f이에요 (±%.1f). [다음]을 누르면 이 값으로 맞추고 넘어가요. 그 뒤에 친 판도 계속 모아서, 더 정확해지면 알려 드려요." % (z["best"], half)
            else:
                t = "추천은 %+.1f이에요 (맞는 범위 ±%.1f). %s%s" % (z["best"], half, "지금 넣어도 돼요. " if both else "", go)
            can = "best" in z and not z.get("amb") and not z.get("at_end")
            put = can and not ok and abs(cur - z["best"]) < 0.05       # 추천을 이미 넣음: 더 칠 일만 남음
            if put:
                t = "추천 %+.1f을 넣어 뒀어요 (맞는 범위 ±%.1f). %s" % (cur, half, go)
            a._cfg(self.z_btn, text="끝내기" if ok else "적용했어요" if put else "%+.1f로 맞추기" % z["best"] if can else "치는 중")
            if rs and rs[-1].get("excl"):
                w = rs[-1].get("why")
                t = "방금 판은 영점에서 뺐어요 (%s)." % rs[-1]["excl"] + "\n" + (w[1] + "\n" if w else "") + t
            elif z.get("skip"):
                t = z["skip"] + "\n" + t
        busy = on and (put or not can)
        re_ = on and bool(z.get("n"))
        if re_ != bool(self.z_re.winfo_manager()):
            self.z_re.pack(side="right", padx=(0, 6)) if re_ else self.z_re.pack_forget()
        self.z_btn.configure(bg=pal.BTN if busy or fin else pal.OKC, fg=pal.FG if busy or fin else pal.INK)
        self.set_ready(fin or near, skip="나중에 이어서")
        a._cfg(self.z_txt, text=t)
        # 얼마나 좁혀졌는지: ±3에서 가득 참 (여러 판을 합치면 폭이 판 수의 제곱근만큼 줄어듦)
        p = 1.0 if fin or near else 0.0 if half is None or z.get("amb") else max(0.05, min(0.97, 3.0 / max(half, 3.0)))
        W = self.z_cv.winfo_width()
        if (W, p) != getattr(self, "_zp", None) or not self.z_cv.find_all():
            self._zp = (W, p)
            self.z_cv.delete("all")
            self.z_cv.create_rectangle(0, 2, W, 10, fill=pal.TRACK, outline="")
            self.z_cv.create_rectangle(0, 2, W * p, 10, fill=pal.GREEN if p >= 1 else pal.OKC, outline="")

    # ------------------------------------------------------------ 8 내 판정 타이밍: 귀판정(출력 타이밍) → 자동 중점(판정 타이밍)
    # 귀부터 맞추고 묶어 두면(귀판정 유지), 그다음 판정 타이밍을 바꿔도 소리가 같이 따라와서 다시 잴 일이 없다.
    # 어디까지 했는지는 설정에 남겨, 닫았다가 다시 열어도 이어서 한다: 없음 → ear(재는 중) → eye(귀 끝남) → auto(자동 중점 중) → done
    EAR_MIN = 100

    def m_at(self):
        at, c = state(self.cfg).get("mine"), self.cfg
        if at == "ear" and c.get("measure") != "ear":         # 다른 화면에서 눈판정으로 바꿈
            return None
        if at == "auto" and not c.get("auto_center"):         # 다른 화면에서 자동 중점을 끔
            return "eye"
        return at

    def m_set(self, at):
        state(self.cfg)["mine"] = at
        self.ctrl.save_cfg()
        self.go("mine")

    def m_measure(self, how):
        """재는 방법을 바꾸고 새로 모음 (눈·귀 기록이 섞이지 않게). 영점과 저장된 기록은 그대로"""
        a = self.app
        a.on_reset()
        if a.var_measure.get() != how:
            a.var_measure.set(how)
            a.on_settings()
            a.set_status(msg="귀판정으로 재기 시작했어요." if how == "ear" else "눈판정으로 돌아왔어요.")

    def m_auto(self, on):
        a = self.app
        if bool(self.cfg.get("auto_center")) != on or on:
            a.var_auto.set(1 if on else 0)
            a.on_auto_center()

    def p_mine(self, b):
        a, at = self.app, self.m_at()
        self.lbl_s.configure(text="소리부터 맞추고, 그다음 판정 타이밍을 맞춰요. 다 해서 두세 판이면 돼요." if at != "done" else
                             "다 맞췄어요. 이제 평소처럼 치면 돼요.")
        self.m_v = self.m_btn = None
        if not zero_good(self.ses):
            c = self.card()
            self.text(c, "영점을 아직 안 맞춰서 추천이 조금 어긋날 수 있어요. 영점부터 맞추는 게 좋아요.", 10, pal.WARN)
        ear_ok = at in ("eye", "auto", "done")
        c = self.card("① 귀판정 재기 (출력 타이밍)")
        if ear_ok:
            self.text(c, "끝났어요. 출력 타이밍 %+d, 귀판정 유지 %s." % (int(self.cfg.get("output_setting_ms", 0)),
                      "켜짐" if self.cfg.get("ear_keep") is not None else "꺼짐"))
            a._btn(c, "다시 재기", self.m_ear).pack(anchor="w", pady=(6, 0))
        else:
            self.text(c, "1. 게임 소리를 켜고 아주 쉬운 곡을 골라요 (추천: %s)." % EASY)
            self.text(c, "게임 키음을 꺼 주세요. 노트를 보지 말고 노래에만 맞춰 쳐요.", 11, pal.WARN)
            self.text(c, "2. 소리에만 맞춰 한 판 쳐요. 노래와 키보드 타건음이 완전히 일치하면 좋아요.")
            self.text(c, "3. 여기 나온 숫자로 게임 설정의 출력 타이밍을 바꿔요.")
            self.m_ui(c)
            if at is None:
                self.more(c, "소리 싱크는 이미 맞아요", "이 순서는 건너뛰고 아래 버튼을 눌러 주세요. 출력 타이밍은 지금 그대로 둬요.")
                a._btn(c, "건너뛰고 ②부터", lambda: self.m_ear_done(False)).pack(anchor="w", pady=(6, 0))
        c = self.card("② 자동 중점 써 보기 (판정 타이밍)")
        if at == "done":
            self.text(c, "끝났어요. 판정 타이밍 %+d." % int(self.cfg.get("judge_setting_ms", 0)))
            a._btn(c, "다시 재기", self.m_auto_go).pack(anchor="w", pady=(6, 0))
        else:
            self.text(c, "1. 게임의 PLAY HUD SETTINGS에서 FAST/SLOW 가이드를 잠깐 꺼요. 그걸 보고 치면 내 자리가 안 나와요.")
            self.text(c, "2. 쉬운 곡을 편하게 한두 판 쳐요. 디맥냥이 판정선이 내가 치는 자리로 저절로 옮겨 가요.")
            self.text(c, "3. 곡이 끝나면 나오는 숫자로 게임 설정을 바꿔요. FAST/SLOW 가이드는 다시 켜도 돼요.")
            if ear_ok:
                self.m_ui(c)
            else:
                self.text(c, "①이 끝나면 시작해요.", 9, pal.DIM)

    def m_ui(self, c):
        """지금 하는 순서의 큰 숫자 · 할 말 · 버튼"""
        self.m_big = self.app._lbl(c, "", 22, True, anchor="w")
        self.m_big.pack(fill="x", pady=(8, 0))
        self.m_txt = self.text(c, "", 10)
        f = tk.Frame(c, bg=self.CARD, height=1)
        f.pack(fill="x", pady=(8, 0))
        self.m_btn = self.app._btn(f, "", self.m_click, primary=True)
        self.m_btn.pack(side="left")
        self.m_re = self.app._btn(f, "다시 재기", self.m_again)      # 추천값을 넣지 않고도 다시 잴 수 있게 바로 옆에

    def m_again(self):
        (self.m_ear if self.m_at() == "ear" else self.m_auto_go)()

    def m_ear(self):
        self.m_auto(False)                       # 자동 중점이 켜져 있으면 움직이는 선을 보고 치게 되므로 끄고 잼
        self.m_measure("ear")
        self.m_set("ear")

    def m_ear_done(self, keep=True):
        if keep:                                 # 지금 두 숫자의 차이로 묶어 둠 = [귀판정 유지]
            self.cfg["ear_keep"] = int(self.cfg.get("output_setting_ms", 0)) - int(self.cfg.get("judge_setting_ms", 0))
            self.app.apply_detail()
        self.m_measure("eye")
        self.m_set("eye")

    def m_auto_go(self):
        self.m_measure("eye")
        self.m_auto(True)
        self.m_set("auto")

    def t_mine(self):
        a, at = self.app, self.m_at()
        self.set_ready(at == "done")
        if self.m_btn is None or self.ses.in_song():
            return
        self.m_v, fg, fit_ = None, pal.DIM, False
        if at is None:
            big, t, bt = "", "버튼을 누르고 치세요. 이번에 모은 기록은 비우고 새로 재요 (영점과 저장한 기록은 그대로예요).", "귀판정 재기 시작"
        elif at == "ear":
            o, out = self.ses.stats()["overall"], int(self.cfg.get("output_setting_ms", 0))
            n = int(o.get("n") or 0)
            bt = None
            if n < self.EAR_MIN or "best_setting" not in o:
                big, t = "재는 중", "소리에만 맞춰 한 판 치고 오세요." if not n else "아직 %d노트예요. %d노트쯤 모일 때까지 더 쳐 주세요." % (n, self.EAR_MIN)
            elif o["robust_std"] > max(float(self.cfg.get("window_ms", 125 / 3.0)), 30.0):
                big, t = "아직 몰라요", "치는 자리가 많이 흔들렸어요. 더 쉬운 곡으로 한 판 더 쳐 주세요."
            else:
                d = int(o["best_setting"]) - int(self.cfg.get("judge_setting_ms", 0))
                v = max(-150, min(150, out - d))
                if abs(d) <= 2:
                    self.m_v, fg = out, pal.GREEN
                    big, t, bt = "출력 타이밍 %+d 그대로" % out, "소리가 이미 잘 맞아요 (%d노트로 쟀어요)." % n, "이대로 묶어 두고 ②로"
                else:
                    self.m_v, fg = v, pal.OKC
                    big = "추천 출력 타이밍 %+d" % v
                    t = "게임 설정의 출력 타이밍을 %s 바꾼 다음 눌러 주세요 (지금 %+d, %d노트로 쟀어요)." % (a._ro(v), out, n)
                    bt = "게임에서 %+d로 바꿨어요" % v
                t += " 그러면 귀판정 유지도 켜져서, 나중에 판정 타이밍을 바꿔도 소리가 같이 따라와요."
        elif at == "eye":
            big, t, bt = "", "게임의 FAST/SLOW 가이드를 끈 다음 눌러 주세요.", "자동 중점 켜기"
            if not self.ses.zero_known():
                t, bt = "얼마로 바꿀지는 영점을 맞춰야 알 수 있어요. 영점부터 맞춰 주세요.", "영점 맞추러 가기"
        else:
            a._show_auto()                       # [판정선]의 자동 중점과 똑같은 값과 글
            v, t = a._auto_v, a.lbl_auto.cget("text").replace("[게임에서 바꿨어요]를 누르세요", "아래 버튼을 누르세요")
            fit = v is None and "딱 맞아요" in t
            lost = not self.ses.zero_known()
            fit_ = not lost and bool(v or fit)
            big, fg = ("추천 판정 타이밍 %+d" % v[1], pal.OKC) if v else ("딱 맞아요", pal.GREEN) if fit else ("재는 중", pal.DIM)
            bt = "게임에서 바꿨어요" if v else "자동 중점 끄고 끝내기" if fit else "영점 맞추러 가기" if lost else None
            if lost:
                big = ""
        a._cfg(self.m_big, text=big, fg=fg)
        if bool(big) != bool(self.m_big.winfo_manager()):            # 숫자가 없을 때 빈 줄이 안 생기게
            self.m_big.pack(fill="x", pady=(8, 0), before=self.m_txt) if big else self.m_big.pack_forget()
        a._cfg(self.m_txt, text=t)
        if bt:
            a._cfg(self.m_btn, text=bt)
        if bool(bt) != bool(self.m_btn.winfo_manager()):
            self.m_btn.pack(side="left") if bt else self.m_btn.pack_forget()
        re_ = at == "ear" and self.m_v is not None or at == "auto" and fit_
        if re_ != bool(self.m_re.winfo_manager()):
            self.m_re.pack(side="left", padx=(8, 0)) if re_ else self.m_re.pack_forget()

    def m_click(self):
        a, at = self.app, self.m_at()
        if at in ("eye", "auto") and not self.ses.zero_known():
            self.m_auto(False)
            state(self.cfg)["mine"] = "eye"
            self.go("zero")
        elif at is None:
            self.m_ear()
        elif at == "ear" and self.m_v is not None:
            a.var_out.set(self.m_v)
            a.on_settings()
            self.m_ear_done()
        elif at == "eye":
            self.m_auto_go()
        elif at == "auto":
            if a._auto_v is not None:
                a.on_auto_apply()
            self.m_auto(False)
            self.m_set("done")

    # ------------------------------------------------------------ 9 마무리
    def p_done(self, b):
        a, c0 = self.app, self.cfg
        ok = passed(a)
        left = [(s, n) for s, n in STEPS[:-1] if s not in ok]
        self.lbl_s.configure(text="다 끝났어요. 이제 디맥냥이를 켜 두고 평소처럼 치면 돼요." if not left else
                             "남은 것은 나중에 [튜토리얼 보기]로 이어서 해도 돼요.")
        if left:
            c = self.card("남은 것")
            for s, n in left:
                a._btn(c, n, lambda s=s: self.go(s)).pack(anchor="w", pady=2)
        self.table()
        c = self.card("같이 켜 두면 좋은 것", "필요 없으면 꺼 주세요. [완료]를 누르면 적용돼요.")
        again = bool(state(c0).get("done"))      # 이미 끝낸 적이 있으면 지금 설정 그대로 보여 줌 (꺼 둔 것이 다시 켜지지 않게)
        self.d_rec = tk.IntVar(value=1 if not again or c0.get("record_save") else 0)
        self.d_gr = tk.IntVar(value=1 if not again or str(c0.get("graph") or "").startswith(GRAPH_BEST) else 0)
        self.d_det = tk.IntVar(value=1 if c0.get("detail_view") else 0)
        for txt, v, sub in (("곡마다 기록 저장", self.d_rec, "나중에 리플레이와 오답노트를 볼 수 있어요"),
                            ("그래프를 추천 보기로", self.d_gr, "곡 흐름 · 패턴 · 밀도를 한 화면에서"),
                            ("자세히 보기", self.d_det, "설정을 하나하나 만지고 싶은 분만")):
            a._ck(c, txt, v, lambda: None).pack(anchor="w", pady=(4, 0))
            self.text(c, "      " + sub, 9, pal.DIM)
        self.set_ready(True, "완료")

    def table(self):
        """자주 바꾸는 것 한눈에: 이름 · 지금 값 · 언제 바꾸는지 · [바꾸기]"""
        a = self.app
        c = self.card("자주 바꾸는 것", "[바꾸기]를 누르면 바꾸는 자리로 가요.")
        g = tk.Frame(c, bg=self.CARD)
        g.pack(fill="x")
        g.columnconfigure(2, weight=1)
        for i, p in enumerate(places(a)):
            if i:
                tk.Frame(g, bg=pal.LINE, height=1).grid(row=2 * i - 1, column=0, columnspan=4, sticky="we")
            a._lbl(g, p["name"], 10, True, anchor="w").grid(row=2 * i, column=0, sticky="w", pady=5)
            a._lbl(g, p["now"], 10, True, pal.OKC, anchor="w").grid(row=2 * i, column=1, sticky="w", padx=(16, 16))
            a._lbl(g, p["when"], 9, fg=pal.DIM, anchor="w").grid(row=2 * i, column=2, sticky="w")
            a._btn(g, "보기" if p["key"] == "note" else "바꾸기", lambda p=p: self.jump(p)).grid(row=2 * i, column=3, sticky="e", pady=3)

    def jump(self, p):
        """표에서 고른 것: 튜토리얼을 닫고 실제 화면의 그 자리를 짚어 줌"""
        if self.step == "done":                  # 마무리에서 눌렀으면 [완료]를 누른 것과 같이
            self.n_done()
            state(self.cfg)["done"] = True
        self.close()
        Tour(self.app, [p])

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


def places(app):
    """자주 바꾸는 것들: 이름 · 지금 값 · 언제 · 실제 자리(쪽, 칸) · 그 자리에서 할 말"""
    from .autoset import SKIN_KEYS, SKIN_NAME
    c, obs = app.cfg, app.obs_edition
    jn = app._fs_preset_name(float(c.get("window_ms", 125 / 3.0)))
    skin = [SKIN_NAME[k] for k in SKIN_KEYS + ("cat_notes",) if c.get(k)]
    if app.clean:
        ind = False
    elif obs:
        from .obs_server import obs_opts
        ind = obs_opts(c)["enabled"]
    else:
        ind = c.get("indicator", {}).get("enabled", True)
    rows = (
        ("mode", "버튼", "자동" if c.get("auto_mode") else c.get("mode") or "4B", "치는 버튼을 바꿀 때", "판정선", app._seg,
         "치는 버튼을 골라요. [자동]이면 저절로 알아봐요."),
        ("judge", "게임 판정", jn.split()[0] if jn in dict(app._fs_presets()) else "직접 정함", "게임 판정을 하드·맥스로 바꿀 때", "판정선", app._judgerow,
         "게임에서 고른 판정과 똑같이 골라 주세요."),
        ("timing", "판정 타이밍", "%+d" % int(c.get("judge_setting_ms", 0)), "게임에서 이 숫자를 바꿨을 때", "판정선", app._rec_row["judge"],
         "게임 설정의 판정 타이밍과 같은 숫자를 넣어 주세요."),
        ("zero", "영점", "%+.1f" % float(c.get("calib_ms", 0.0)), "모니터나 해상도를 바꿨을 때", "판정선", app._r_cal2,
         "[영점 조절하기]를 누르고 쉬운 곡을 빠르게 한 판, 늦게 한 판 치거나, 어려운 곡을 두 판 개박살 내면 추천값이 나와요."),
        ("auto", "자동 중점", "켜짐" if c.get("auto_center") else "꺼짐", "치는 자리가 바뀐 것 같을 때", "판정선", app._r_auto2,
         "켜 두고 편하게 치면 게임에 넣을 판정 타이밍을 알려줘요."),
        ("ind", "인디케이터", "켜짐" if ind else "꺼짐", "모양을 바꿀 때" if obs else "모양이나 자리를 바꿀 때", "인디케이터", None if app.clean else app._indcard.card,
         "방송 화면에 보일 모양을 바꿔요. 켜고 끄기는 바로 아래에 있어요." if obs else "켜고 끄기와 자리는 여기, 모양은 바로 아래에서 바꿔요."),
        ("gear", "기어 위치", c.get("gear_pos") or "가운데", "게임에서 기어를 옮겼을 때", "화면·키", app._scrcard.card,
         "[기어 위치]를 게임과 똑같이 골라요. 어긋나면 [영역 보정]을 눌러 주세요."),
        ("skin", "노트 스킨", "보통" if not skin else skin[0] if len(skin) == 1 else "%d개 켬" % len(skin), "스킨을 바꾸고 노트를 놓칠 때", "화면·키", app._skincard.card,
         "내 스킨에 해당하는 것만 켜요. 보통 스킨이면 모두 꺼 두면 돼요."),
        ("color", "사이드·트리거 색", "정함" if c.get("wide_rgb") else "기본", "게임에서 노트 색을 바꿨을 때", "화면·키", app._widerow,
         "[게임에서 읽기]를 누르고, 게임 설정에서 사이드 노트·L & R 노트 색을 고르는 화면을 띄워 주세요."),
        ("keys", "키", "확인함" if c.get("keys_ok") or "keys" in state(c)["ok"] else "아직", "게임에서 키를 바꿨을 때", "화면·키", app._scrcard.card,
         "[키 설정]에서 게임과 똑같이 맞춰 주세요."),
        ("note", "오답노트", "", "어디서 틀렸는지 볼 때", "판정선", app._morecard.card, "곡이 끝난 뒤 [오답노트 열기]를 누르면 고칠 곳이 나와요."))
    out = [dict(zip(("key", "name", "now", "when", "page", "w", "say"), r)) for r in rows if r[0] != "ind" or not app.clean]
    return out


def own(w, owner):
    """윈도우에 '이 창의 주인'을 알려 줌: 주인보다 늘 위에 있고, 주인을 내리면 같이 내려감 (tk의 transient는 테두리 없는 창에 안 먹음)"""
    f = getattr(ctypes.windll.user32, "SetWindowLongPtrW", ctypes.windll.user32.SetWindowLongW)
    f(ctypes.c_void_p(int(w.wm_frame(), 16)), -8, ctypes.c_void_p(int(owner.wm_frame(), 16)))
    w.lift()


class Tour:
    """실제 화면에서 바꾸는 자리를 짚어 줌: 나머지를 어둡게 덮고 그 칸만 뚫어 둠 (뚫린 곳은 그대로 누를 수 있음).
    노래를 치기 시작하거나 다른 화면으로 가면 스스로 닫힘"""
    HOLE, DIM, PAD = "#010203", 0.5, 8       # 뚫린 곳을 나타내는 색(화면에 안 보임), 어두운 정도, 칸 둘레 여백

    def __init__(self, app, items, end=None):
        self.app, self.items, self.end = app, items, end      # end: 닫힌 뒤에 할 일 (튜토리얼로 돌아가기)
        self.i, self.job, self.at = 0, None, None
        r = app.root
        self.edges = [tk.Frame(r, bg=pal.OKC) for _ in range(4)]
        self.shade = self._win(r, "#000000")
        self.shade.attributes("-alpha", self.DIM, "-transparentcolor", self.HOLE)
        self.hole = tk.Frame(self.shade, bg=self.HOLE)
        self.box = self._win(self.shade, pal.OKC)             # 덮개의 주인이 아니라 자식으로: 덮개를 눌러도 글이 늘 위에
        in_ = tk.Frame(self.box, bg=pal.BTN)
        in_.pack(fill="both", expand=True, padx=2, pady=2)
        self.no = app._lbl(in_, "", 10, True, pal.OKC, anchor="w")
        self.no.pack(fill="x", padx=18, pady=(12, 0))
        self.txt = app._para(in_, "", 12, fg=pal.FG)
        self.txt.pack(fill="x", padx=18, pady=(2, 10))
        f = tk.Frame(in_, bg=pal.BTN)
        f.pack(fill="x", padx=18, pady=(0, 14))
        self.btn = app._btn(f, "다음", self.next, primary=True)
        self.btn.pack(side="right")
        self.skip = app._btn(f, "그만 보기", self.close)
        self.skip.pack(side="right", padx=6)
        self.bind = r.bind("<Configure>", self._moved, add="+")
        self.show()

    @staticmethod
    def _win(owner, bg):
        w = tk.Toplevel(owner, bg=bg)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", bool(owner.attributes("-topmost")))      # 항상 위인 창 뒤로 숨지 않게
        return w

    def alive(self):
        return bool(self.box.winfo_exists() and self.edges[0].winfo_exists())      # 화면 색을 바꾸면 창 안이 새로 그려짐

    def _moved(self, e):
        """창을 끌거나 크기를 바꾸면 덮개도 바로 따라감"""
        if e.widget is self.app.root and self.at is not None and self.alive():
            self.place()

    def show(self):
        p, n = self.items[self.i], len(self.items)
        self.app._cfg(self.txt, text=p["say"])
        self.no.configure(text=p["name"] + ("  %d / %d" % (self.i + 1, n) if n > 1 else ""))
        last = self.i == n - 1
        self.btn.configure(text="다음" if self.end or not last else "알겠어요")
        if last:
            self.skip.pack_forget()
        self.app.go_page(p["page"])
        if self.job is not None:
            self.app.root.after_cancel(self.job)
        self.job = self.app.root.after(60, self.arrive)          # 새 화면이 자리를 잡은 다음에

    def arrive(self):
        self.job, w = None, self.items[self.i]["w"]
        if not self.box.winfo_exists():
            return
        for sb in getattr(self.app.root, "_dm_wheel", ()):          # 창이 짧으면 그 칸이 보이게 내림
            if sb.cv.winfo_exists() and str(w).startswith(str(sb.cv) + "."):
                y = w.winfo_rooty() - sb.body.winfo_rooty()
                sb.cv.yview_moveto(max(0.0, (y - 12) / float(max(1, sb.body.winfo_height()))) if sb.on else 0.0)
        self.app.root.update_idletasks()
        self.at = None
        self.loop()

    def place(self):
        """짚는 칸이나 창이 움직였을 때만 다시 놓음"""
        r, w, P = self.app.root, self.items[self.i]["w"], self.PAD
        X0, Y0, RW, RH = r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height()
        x, y, W, H = w.winfo_rootx() - X0, w.winfo_rooty() - Y0, w.winfo_width(), w.winfo_height()
        to = self.items[self.i].get("to")
        if to is not None:
            H = max(H, to.winfo_rooty() - Y0 + to.winfo_height() - y)
        x0, y0, x1, y1 = max(0, x - P), max(0, y - P), min(RW, x + W + P), min(RH, y + H + P)      # 창 밖으로 안 나가게
        bw = min(440, RW - 24)
        self.box.geometry("%dx%d" % (bw, max(1, self.box.winfo_height())))
        self.box.update_idletasks()                      # 줄바꿈이 정해져야 높이를 앎
        bh = self.box.winfo_reqheight()
        at = (X0, Y0, x0, y0, x1, y1, RW, RH, bh)
        if at == self.at:
            return
        self.at = at
        for e, (ex, ey, ew, eh) in zip(self.edges, ((x0, y0, x1 - x0, 3), (x0, y1 - 3, x1 - x0, 3), (x0, y0, 3, y1 - y0), (x1 - 3, y0, 3, y1 - y0))):
            e.place(x=ex, y=ey, width=ew, height=eh)
            e.lift()
        self.hole.place(x=x0, y=y0, width=x1 - x0, height=y1 - y0)
        by = y1 + 12 if y1 + 12 + bh <= RH - 8 else y0 - bh - 12 if y0 - bh - 12 >= 8 else RH - bh - 8
        self.shade.geometry("%dx%d+%d+%d" % (RW, RH, X0, Y0))
        self.box.geometry("%dx%d+%d+%d" % (bw, bh, X0 + max(12, min(RW - bw - 12, x1 - bw)), Y0 + by))
        for t in (self.shade, self.box):
            if t.state() == "withdrawn":
                t.deiconify()
                t.update_idletasks()
                own(t, r if t is self.shade else self.shade)

    def loop(self):
        a = self.app
        try:
            if not self.alive():
                return self.close()
            if a.root.state() == "iconic":                           # 창을 내려 둠: 덮개는 같이 숨으니 기다림
                self.job = a.root.after(300, self.loop)
                return
            if (a.tut is None) == (self.end is not None) or a.ses.in_song() or not self.items[self.i]["w"].winfo_viewable():
                return self.close()
            self.place()
        except tk.TclError:
            return
        self.job = a.root.after(150, self.loop)

    def next(self):
        self.i += 1
        if self.i >= len(self.items):
            if self.items[-1]["key"] == "t_set":                     # 탭 구경이 끝나면 처음 화면으로
                self.app.go_page("판정선")
            return self.close()
        self.show()

    def close(self):
        if self.job is not None:
            self.app.root.after_cancel(self.job)
            self.job = None
        self.at = None
        for w in self.edges + [self.box, self.shade]:
            w.destroy()
        f, self.end = self.end, None
        if f:
            f()
