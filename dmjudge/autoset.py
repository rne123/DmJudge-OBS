"""한 판 치는 동안 스스로 맞추기 (튜토리얼): 기어 위치(왼쪽·가운데·오른쪽)와 플레이 영역, 노트 모양.

보통 분석과 따로 도는 프로세스에서 튜토리얼 때 한 번만 돈다. 화면 캡처와 (본체가 넘겨주는) 게임 키만 쓴다.
1) 화면 전체에서 '아래로 내려오는 덩어리'를 모아, 레인 가운데 줄에 맞는 자리를 찾는다 → 기어 위치와 버튼.
   바로 본체에 알려서 그 판의 나머지는 평소처럼 분석한다.
2) 그 자리에서 노트 모양 설정을 하나씩 다르게 한 추적기를 같이 돌려, 실제로 누른 키와 가장 잘 맞는 설정을 고른다.
"""
from __future__ import annotations

import math
import time

import cv2
import numpy as np

# 1920x1080 게임 화면 기준. 레인 6칸 = 480px (화면 폭의 1/4), 기어는 화면을 셋으로 나눈 칸의 가운데에 있다.
LANE_W = 480.0
PAD = 10.24                 # 영역 보정에서 쓰는 폭은 레인보다 양쪽 2%씩 넓다 (tracker.LaneFinder.INSET와 같은 약속)
TOP, JUDGE = 2.5, 753.5     # 노트가 보이기 시작하는 줄, 판정선 가운데 (디맥 영상 50여 개에서 잰 값)
POS = (("가운데", 960.0), ("왼쪽", 320.0), ("오른쪽", 1600.0))
LINE_H = 20.0               # 판정선 두께 (왼쪽·가운데·오른쪽 기어 영상 모두 같음)
SHIFT = 30.0                # 정해진 자리에서 이만큼(px)까지 어긋난 것도 찾음 (6B 레인 반 칸보다 작게)


def view_of(w, h, rect=None):
    """게임 화면이 화면 캡처의 어디에 어떤 크기로 있는지 → (왼쪽 x, 위 y, 1080p 대비 배율). 16:9가 아니면 가운데에 맞춤"""
    x0, y0, x1, y1 = rect or (0, 0, w, h)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    s = min((x1 - x0) / 1920.0, (y1 - y0) / 1080.0)
    return (x0 + x1 - 1920.0 * s) / 2.0, (y0 + y1 - 1080.0 * s) / 2.0, s


def geometry_at(view, cx):
    """레인 가운데가 cx(1080p 기준)인 기어의 영역 보정 값 (화면 픽셀)"""
    ox, oy, s = view
    top, jy = oy + TOP * s, oy + JUDGE * s
    h = LANE_W / 2.0 + PAD
    return {"x0": round(ox + (cx - h) * s, 2), "x1": round(ox + (cx + h) * s, 2), "top": round(top, 2),
            "occl_y": round(jy - (jy - top) * 0.17, 2), "judge_y": round(jy, 2)}


def refine_judge(img, geom, s):
    """노란 판정선이 또렷이 보이면 그 가운데로 맞춤 (정해진 자리에서 10px 안쪽일 때만).
    판정 글자·이펙트에 일부가 가려져 얇게 보이면 가운데가 밀리므로, 온전한 두께로 보일 때만 잰다"""
    from .calibrate import auto_judge_line
    try:
        y = auto_judge_line(img, geom["x0"], geom["x1"], geom["top"], geom["judge_y"], LINE_H * s - 1.0)
    except Exception:
        return geom
    if y is None or abs(y - geom["judge_y"]) > 10.0 * s:
        return geom
    g = dict(geom)
    g["occl_y"] = round(y - (y - g["top"]) * 0.17, 2)
    g["judge_y"] = round(float(y), 2)
    return g


class GearFinder:
    """내려오는 노트로 기어를 찾는다. 배경 영상·분석기 창·키 뷰어에 속지 않게, 레인 가운데 줄에 맞는 것이 대부분일 때만 정함"""
    KEEP, NEED, AGREE = 4000.0, 6, 0.7      # 최근 4초에 서로 다른 노트 6개 이상, 그 자리 덩어리의 70%가 레인에 맞음
    MOVES = 3                                # 노트 하나를 이만큼 이어서 봐야 셈 (번쩍이는 그림을 노트로 보지 않게)

    def __init__(self, view, v_mins=(140, 90)):
        self.view, self.v = view, v_mins
        self.prev, self.obs, self.k = [None] * len(v_mins), [[] for _ in v_mins], 0
        s = view[2]
        self.sy, self.sx = max(1, int(round(3 * s))), max(1, int(round(2 * s)))
        self.y0, self.y1 = int(view[1] + 40 * s), int(view[1] + 600 * s)
        self.x0, self.x1 = int(view[0]), int(view[0] + 1920 * s)

    def _boxes(self, gray, vmin):
        s = self.view[2]
        n, _, st, _ = cv2.connectedComponentsWithStats((gray >= vmin).astype(np.uint8), connectivity=4)
        st = st[1:n]
        w = st[:, 2] * self.sx / s
        q = st[(w >= 0.4 * 80) & (w <= 1.06 * 120) & (st[:, 3] >= 3)]
        return q[:, :4].tolist()

    def feed(self, frame, t):
        """frame: 화면 전체(BGR). 반환: None 또는 {pos, cx, lanes, dark}"""
        i = self.k % len(self.v)                         # 밝은 노트용·어두운 노트용 기준을 번갈아
        self.k += 1
        gray = np.ascontiguousarray(frame[self.y0:self.y1:self.sy, self.x0:self.x1:self.sx]).max(axis=2)
        cur = (t, [b + [None] for b in self._boxes(gray, self.v[i])])
        old, self.prev[i] = self.prev[i], cur
        obs = self.obs[i]
        if old is not None and 0 < t - old[0] < 200.0:
            s, far = self.view[2], 5.0 * (t - old[0]) * self.view[2] / self.sy + 1.0
            last = gray.shape[0] - 1
            used = set()
            for b in cur[1]:
                x, y, w, h, _ = b
                for j, (px, py, pw, ph, tr) in enumerate(old[1]):
                    if j in used or abs(px - x) > 2 or abs(pw - w) > 2:
                        continue
                    d = (y + h) - (py + ph) if y + h <= last else y - py
                    if 1 <= d <= far:
                        used.add(j)
                        # tr = 이 노트의 [이어서 본 횟수, 내려오는 속도 px/ms]
                        v = d * self.sy / s / (t - old[0])
                        tr = b[4] = [1, v] if tr is None else [tr[0] + 1, tr[1] + (v - tr[1]) / (tr[0] + 1)]
                        if tr[0] == self.MOVES:
                            obs.append((t, (x + w / 2.0) * self.sx / s, w * self.sx / s, tr))
                        break
        while obs and t - obs[0][0] > self.KEEP:
            obs.pop(0)
        r = self.solve(obs)
        if r is not None:
            r["bright"] = i == 0
        return r

    def solve(self, obs):
        if len(obs) < self.NEED or obs[-1][0] - obs[0][0] < 500.0:
            return None
        c, w = np.array([o[1] for o in obs]), np.array([o[2] for o in obs])
        best = []
        for name, cx in POS:
            left = cx - LANE_W / 2.0
            in_ = (c > left - SHIFT) & (c < left + LANE_W + SHIFT)
            tot = int(in_.sum())
            for n in (4, 5, 6):
                lw = LANE_W / n
                k = np.clip(np.floor((c - left) / lw), 0, n - 1)
                d = c - (left + (k + 0.5) * lw)
                ok = in_ & (np.abs(d) <= SHIFT) & (w >= 0.45 * lw) & (w <= 1.06 * lw)
                if ok.sum() < self.NEED:
                    continue
                # 가장 많이 모인 어긋남
                dd = np.sort(d[ok])
                tol = 0.05 * lw
                hi = np.searchsorted(dd, dd + 2 * tol, side="right") - np.arange(len(dd))
                a = int(np.argmax(hi))
                m = float(np.median(dd[a:a + hi[a]]))
                hit = ok & (np.abs(d - m) <= tol)
                # 노트는 모두 같은 속도로 내려온다
                v = np.array([o[3][1] for o in obs])
                hit &= np.abs(v - np.median(v[hit])) <= 0.25 * np.median(v[hit])
                cnt = int(hit.sum())
                if cnt < self.NEED:
                    continue
                # 노트는 그 버튼의 레인 폭에 가까울수록 맞음 (4·5·6레인이 비슷하게 맞을 때 가르는 데 씀)
                best.append((cnt - 0.2 * cnt * abs(float(np.median(w[hit])) / lw - 0.9), cnt, tot, name, cx + m, n,
                             len(set(k[hit]))))
        if not best:
            return None
        b = max(best)
        other = max([x[1] for x in best if x[3] != b[3]] + [0])
        if b[1] < self.NEED or b[1] < self.AGREE * b[2] or b[6] < 2 or other > 0.4 * b[1]:
            return None
        cx0 = dict(POS)[b[3]]
        if abs(b[4] - cx0) > 3.0 and b[1] < 3 * self.NEED:      # 알려진 자리에서 어긋나 있으면 훨씬 더 보고 정함
            return None
        return {"pos": b[3], "cx": cx0 if abs(b[4] - cx0) <= 3.0 else round(b[4], 1), "raw": round(b[4], 1), "lanes": b[5],
                "n": b[1], "of": b[2]}


SKIN_KEYS = ("dark_notes", "ring_notes", "big_effects")
SKIN_NAME = {"dark_notes": "어두운 노트", "ring_notes": "동그란 노트", "big_effects": "판정 이펙트 큰 스킨"}


def match_keys(arrs, keys, tol=90.0):
    """노트 도달 [(레인, 시각)]과 누른 키 [(레인, 시각)]를 레인마다 짝지음 → (맞은 수, 짝 없는 키 번호들, 짝 없는 도달들).
    사람마다 일정하게 빠르거나 늦으므로 전체가 밀린 만큼은 빼고 본다"""
    by = {}
    for ch, t in arrs:
        by.setdefault(ch, ([], []))[0].append(t)
    for i, (ch, t) in enumerate(keys):
        by.setdefault(ch, ([], []))[1].append((t, i))
    d = []
    for a, k in by.values():
        if a and k:
            a = np.sort(np.array(a, float))
            for t, _ in k:
                d.append(t - a[int(np.abs(a - t).argmin())])
    d = [x for x in d if abs(x) < 150.0]
    off = float(np.median(d)) if d else 0.0
    m, lk, la = 0, set(), []
    for ch, (a, k) in by.items():
        a, k = sorted(a), sorted(k)
        i = j = 0
        while i < len(a) or j < len(k):
            x = a[i] - k[j][0] + off if i < len(a) and j < len(k) else None
            if x is not None and abs(x) <= tol:
                m, i, j = m + 1, i + 1, j + 1
            elif j >= len(k) or (x is not None and x < 0):
                la.append((ch, a[i]))
                i += 1
            else:
                lk.add(k[j][1])
                j += 1
    return m, lk, la


def compare(r0, r1):
    """두 설정이 서로 다르게 본 것만 셈 → (r0만 틀린 수, r1만 틀린 수). 둘 다 틀린 것(내가 놓친 노트 등)은 상관없음"""
    def only(a, b):
        return sum(1 for ch, t in a if not any(c == ch and abs(t - u) < 40.0 for c, u in b))
    return len(r0[1] - r1[1]) + only(r0[2], r1[2]), len(r1[1] - r0[1]) + only(r1[2], r0[2])


def chance(e0, e1):
    """두 설정이 똑같이 좋은데 우연히 e1이 이만큼 이하로 적을 확률 (동전 던지기)"""
    n = e0 + e1
    if n == 0 or e1 >= e0:
        return 1.0
    return sum(math.exp(math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) - n * math.log(2))
               for k in range(e1 + 1))


class SkinTrial:
    """노트 모양 설정을 하나씩 켠 추적기를 나란히 돌려, 실제로 누른 키와 더 잘 맞는 것이 있으면 그 설정을 켠다.
    우연이라고 보기 어려울 만큼 나을 때만 켜고, 켠 다음에는 거기서 하나 더 켜면 나아지는지 다시 본다"""
    EVERY, LIMIT = 150, 900                       # 키 150번마다 견주고, 900번까지 나은 것이 없으면 지금 설정이 맞는 것
    SURE = 0.05

    def __init__(self, cfg, lanes):
        self.cfg, self.lanes = cfg, lanes
        self.modes = {4: ("4B",), 5: ("5B",), 6: ("6B", "8B")}[lanes]
        self.best, self.info, self.match = {}, [], None
        self._start()

    def _start(self):
        from .capture import _region_and_geom, colors_of
        from .tracker import NoteTracker
        self.run, self.keys, self.t0, self.next = [], [], None, self.EVERY
        opts = [dict(self.best)] + [dict(self.best, **{k: True}) for k in SKIN_KEYS if not self.best.get(k)]
        for o in opts:
            c = dict(self.cfg, **dict({k: False for k in SKIN_KEYS}, **o))
            r, g = _region_and_geom(c)
            self.region = r
            self.run.append((o, NoteTracker(g, colors_of(c), lanes=self.lanes), []))

    def feed(self, frame, t):
        """frame: self.region 만큼 자른 화면"""
        self.t0 = t if self.t0 is None else self.t0
        for _, tr, out in self.run:
            for e in tr.update(frame, t):
                if e[2] >= 1 and e[0][0] == "L":
                    out.append((e[0], float(e[1])))

    def key(self, kid, t):
        self.keys.append((kid, t))

    def _lane_keys(self, t0, t1):
        best = []
        for m in self.modes:
            lane = {k: ch for ch, ks in self.cfg["modes"][m]["keymap"].items() if ch[0] == "L" for k in ks}
            q = [(lane[k], t) for k, t in self.keys if k in lane and t0 <= t <= t1]
            best = q if len(q) > len(best) else best
        return best

    def step(self, now, over=False):
        """over: 곡이 끝남(가진 것으로 정함). 반환: 정해졌으면 결과 dict, 아니면 None"""
        if self.t0 is None:
            return self.result(0) if over else None
        if len(self.keys) < self.next and not over:
            return None
        # 추적이 자리 잡은 뒤부터, 아직 판정선에 안 온 노트는 빼고
        t0, t1 = self.t0 + 1500.0, now - 500.0
        ks = self._lane_keys(t0, t1)
        if len(ks) < self.next and not over:
            return None
        self.next = len(ks) + self.EVERY
        rs = [match_keys([a for a in out if t0 <= a[1] <= t1], ks) for _, _, out in self.run]
        cmp_ = [compare(rs[0], r) for r in rs[1:]]
        self.info.append([len(ks), rs[0][0], cmp_])
        if ks:
            self.match = (rs[0][0], len(ks))
        good = [(chance(*c), i + 1) for i, c in enumerate(cmp_)]
        lim = self.SURE / max(1, len(good) * (self.LIMIT // self.EVERY))      # 여러 번 견주는 만큼 엄격하게
        good = [g for g in good if g[0] < lim]
        if good:
            i = min(good)[1]
            self.best, self.match = dict(self.run[i][0]), (rs[i][0], len(ks))
            if not over and len(self.best) < len(SKIN_KEYS):
                self._start()
                return None
            return self.result(len(ks))
        return self.result(len(ks)) if over or len(ks) >= self.LIMIT else None

    def result(self, n):
        # 고른 설정으로도 누른 키의 절반이 노트와 안 맞으면 견줄 근거가 못 됨 (다른 키로 쳤거나 화면이 밀림): 아무것도 안 켬
        if self.match and self.match[0] * 2 < self.match[1]:
            return {"skin": {k: False for k in SKIN_KEYS}, "match": self.match, "keys": n, "info": self.info, "weak": True}
        return {"skin": {k: bool(self.best.get(k)) for k in SKIN_KEYS}, "match": self.match, "keys": n, "info": self.info}


def _shot(frame, geom, s):
    """확인 화면에 보여 줄 기어 사진 (작게 줄인 BGR)과 그 사진에서 영역의 자리"""
    h, w = frame.shape[:2]
    m = 46 * s
    x0, x1 = int(max(0, geom["x0"] - m)), int(min(w, geom["x1"] + m))
    y0, y1 = int(max(0, geom["top"] - 2)), int(min(h, geom["judge_y"] + 90 * s))
    f = 380.0 / max(1, y1 - y0)
    im = cv2.resize(frame[y0:y1, x0:x1], None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return im, {k: (geom[k] - (x0 if k[0] == "x" else y0)) * f for k in ("x0", "x1", "top", "judge_y")}


def auto_process_main(q, stop_evt, cfg, cmd_q):
    """튜토리얼에서만 도는 프로세스. 보내는 소식은 ("auto", 종류, 내용), 받는 것은 ("key", 키, 시각) / ("cfg", 설정) / ("over",)"""
    import ctypes
    cam = None
    try:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)      # 보통보다 낮게
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
        cv2.setNumThreads(1)
        import dxcam
        from .capture import fix_dxcam
        fix_dxcam()
        cam = dxcam.create(output_idx=int(cfg.get("monitor", 0) or 0), output_color="BGR")
        if cam is None:
            q.put(("auto", "error", "화면 캡처 장치를 만들 수 없어요"))
            return
        from .gamewin import game_info
        run_auto(q, stop_evt, cfg, cmd_q, cam.grab, game_info)
    except Exception as e:
        import traceback
        q.put(("auto", "error", "%r\n%s" % (e, traceback.format_exc())))
    finally:
        try:
            del cam
        except Exception:
            pass


GIVE_UP_KEYS = 250          # 게임에서 이만큼 눌렀는데도 기어를 못 찾으면 직접 맞추기를 권함 (계속 찾기는 함)


def run_auto(q, stop_evt, cfg, cmd_q, grab, game_info, clock=None):
    """grab(region=None) → 화면(BGR) 또는 None. 시험에서는 영상으로 바꿔 끼움"""
    clock = clock or (lambda: time.perf_counter() * 1000.0)
    finder, trial, found, over = None, None, None, False
    rect, next_info, gaming = None, -1e9, False
    nkeys, gave_up, last = 0, False, -1e9
    lines, cand, t_found = [], None, 0.0
    last_prog = 0
    while not stop_evt.is_set():
        try:
            while True:
                m = cmd_q.get_nowait()
                if m[0] == "key":
                    nkeys += gaming
                    if trial is not None:
                        trial.key(m[1], m[2])
                elif m[0] == "cfg":
                    trial = SkinTrial(m[1], found["lanes"])
                elif m[0] == "over":
                    over = True
        except Exception:                      # 비었음
            pass
        now = clock()
        if over and found is not None and trial is not None:
            q.put(("auto", "skin", trial.step(now, over=True)))
            return
        over = over and found is not None      # 기어를 찾기 전에 끝난 곡은 상관없음
        if now - last < 11.0:
            time.sleep(0.001)
            continue
        if found is None or trial is None:
            if now >= next_info:
                next_info = now + 700.0
                gi = game_info()
                gaming = bool(gi and gi.get("front"))
                rect = gi.get("rect") if gi else None
            if not gaming:
                time.sleep(0.05)
                last = now
                if finder is not None and cand is None:
                    finder = None
                continue
            if found is not None:
                time.sleep(0.002)
                continue
            f = grab()
            if f is None:
                time.sleep(0.001)
                continue
            last = t = clock()
            vw = view_of(f.shape[1], f.shape[0], rect)
            if finder is None or finder.view != vw:
                finder, cand = GearFinder(vw), None
            if cand is None:
                cand = finder.feed(f, t)
                if cand is None:
                    if nkeys > GIVE_UP_KEYS and not gave_up:
                        gave_up = True
                        q.put(("auto", "nofind", nkeys))
                    continue
                t_found, lines = t, []
            # 판정선: 이펙트에 안 가린 순간 몇 장에서 재서 가운데 값
            g0 = geometry_at(vw, cand["cx"])
            g = refine_judge(f, g0, vw[2])
            if g is not g0:
                lines.append(g["judge_y"])
            if len(lines) < 5 and t - t_found < 2000.0:
                continue
            if lines:
                y = float(np.median(lines))
                g = dict(g0, judge_y=round(y, 2), occl_y=round(y - (y - g0["top"]) * 0.17, 2))
            im, at = _shot(f, g, vw[2])
            found = dict(cand, geometry=g, line=bool(lines), shot=im, at=at)
            q.put(("auto", "found", found))
            continue
        f = grab(region=trial.region)
        if f is None:
            time.sleep(0.001)
            continue
        last = t = clock()
        trial.feed(f, t)
        r = trial.step(t)
        if r is not None:
            q.put(("auto", "skin", r))
            return
        n = len(trial.info)
        if n != last_prog:
            last_prog = n
            q.put(("auto", "prog", len(trial.keys)))
