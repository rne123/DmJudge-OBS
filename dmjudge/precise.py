"""정교한 캡처 (기본 켜짐, 모든 버튼. 설정에서 끌 수 있음): 기본 추적(tracker.NoteTracker) 위에 추적을 한 번 더 한다.

기본 추적이 놓치는 두 경우를 막는다 (2026-12-24, 8B 9곡 영상과 키 기록 대조):
1. 트리거·사이드 위에 겹친 같은 계열의 어두운 노트(S.F. 스킨 L2·L5)를 그 트리거의 일부로 봄 → 줄마다 가장 밝은 곳과 견줘
   뚜렷이 어두운 점은 트리거·사이드 색으로 세지 않음
2. 화면에 노트 묶음 하나만 남았을 때 스크롤 기준을 잃어 그 묶음을 통째로 놓침 → 노트마다 자기가 지나온 자리를 따로 기억하고,
   '모든 노트가 같은 만큼 내려온다'는 것만으로 스크롤을 다시 구함
"""
from __future__ import annotations

import numpy as np

from .tracker import NoteTracker, _line, _NID, med


class _Tr:
    __slots__ = ("ch", "p", "n", "miss", "h", "long", "last_t", "seen", "nid", "ref")

    def __init__(self, ch, p, h, long, t, ref):
        self.ch, self.p, self.h, self.long, self.last_t, self.ref = ch, p, h, long, t, ref
        self.n, self.miss, self.seen, self.nid = 1, 0, False, next(_NID)


class Second:
    """덩어리 목록만 받아 스크롤과 노트를 따로 추적"""

    def __init__(self, g):
        self.g = g
        self.G, self.v, self.t = 0.0, None, None
        self.tr, self.hist, self.prev, self.lost = [], [], None, 0
        self.seen = None                                  # 마지막으로 노트를 보고 확인한 (시각, 스크롤)
        self.last = {}                                    # 채널 → 마지막 도달 시각
        self.jumps = []                                   # 밀린 화면을 따라잡은 시각 (기록용)
        self.vr = 0.0                                     # 천천히 따라가는 빠르기 — _front용
        self.un = []                                      # 스크롤을 아직 믿을 수 없는 동안 본 화면들 (시각, 덩어리) — _relock용
        self.live = 0                                     # 바로 앞 화면에서 본 노트 중 이번 화면에도 보여야 할 수
        self.gone = None                                  # 보이던 노트가 한 화면 만에 모두 사라진 시각 (아직 확인 중)
        self.wipes = []                                   # 확인된 것: 빠른 재시작이면 판정선은 그대로인 채 노트만 모두 사라짐

    def _boot(self, obs, t):
        """속도를 모를 때: 앞 화면과 같은 자리 덩어리들이 함께 움직인 거리"""
        if self.prev is None or not 0 < t - self.prev[0] < 100:
            return
        lim, dt = 0.25 * (self.g["occl_y"] - self.g["top"]), t - self.prev[0]
        ds = sorted((y - y0) / dt for ch, y, *_ in obs for c0, y0, *_ in self.prev[1] if c0 == ch and 1.0 < y - y0 < lim)
        if ds:
            best = max(ds, key=lambda d: sum(abs(d - x) < 0.06 * d for x in ds))
            near = [x for x in ds if abs(x - best) < 0.06 * best]
            self.v = float(np.median(near))

    def _relock(self, obs, t):
        """스크롤을 믿을 근거가 없을 때(최근 0.15초 안에 6번 넘게 이어 본 노트가 하나도 없음)만: 최근 화면들에서 한 덩어리가 곧은 선으로 내려온 자취를 찾아
        속도를 다시 잡고, 그 노트를 처음 본 때부터 센 것으로 등록. 예전에는 '덩어리가 있는데 8장 연속 못 이음'만 다시 잡아서, 곡 시작 전
        그림에서 배운 틀린 속도 0.30이 화면에 하나뿐인 첫 노트가 다 지나갈 때까지 남았음 (So Happy 8B 첫 노트 2개)"""
        if any(k.n >= 6 and t - k.last_t <= 150.0 for k in self.tr):
            if self.un:
                self.un = []
            return None
        cur = [o for o in obs if not o[4]]
        if not cur:
            return None
        self.un = [u for u in self.un if t - u[0] <= 150.0][-9:] + [(t, cur)]
        if len(self.un) < 5:
            return None
        best = None
        for o in cur:
            for t0, ob0 in self.un[:-4]:
                for o0 in ob0:
                    if o0[0] != o[0] or o[1] - o0[1] < 24.0:
                        continue
                    v = (o[1] - o0[1]) / (t - t0)
                    fr = [u for u in self.un if u[0] >= t0]
                    q = [min((abs(x[1] - (o[1] - v * (t - u[0]))) for x in u[1] if x[0] == o[0]), default=1e9) for u in fr]
                    n = sum(e <= max(4.0, 4.0 * v) for e in q)       # 화면 시각이 4ms 흔들리는 만큼
                    if n >= 5 and n >= 0.8 * len(q) and (best is None or n > best[0]):
                        best = (n, v, o)
        if best is None or (self.v and abs(self.v - best[1]) < 0.15 * best[1]):
            return None
        self.v = self.vr = best[1]
        return best[2]

    def step(self, blobs, t, head, long_thr, band, v0):
        """head: 채널 → 롱노트 머리 두께"""
        g = self.g
        obs = []                                          # (채널, 기준 y, 두께, 롱?, 윗면 기준점?)
        for ch, tp, bt, ct, cb in blobs:
            hgt = bt - tp + 1
            lg = hgt > long_thr
            if not cb:
                obs.append((ch, float(bt), head(ch) if lg else hgt, lg, False, ct))
            if not ct and lg:
                obs.append((ch + "^", float(tp), 0.0, True, True, False))
        if self.t is None:
            self.t = t
            self.prev = (t, obs)
            return []
        dt = t - self.t
        if dt <= 0:
            return []
        if self.v is None or self.lost >= 8:
            self._boot(obs, t)
            if self.v is None:
                self.v = v0 or None
            if self.lost >= 8:                            # 다시 잡기: 아직 보여야 할 것은 버리고 지나간 것만 둠
                self.tr = [k for k in self.tr if k.p + self.G > g["occl_y"]]
                self.lost, self.seen = 0, None
        old = self.prev[1] if self.prev else []
        self.prev = (t, obs)
        relock = self._relock(obs, t)
        if relock:                                        # 틀린 속도로 등록한 것은 버리고, 가림선을 지난 노트만 둠
            self.tr = [k for k in self.tr if k.p + self.G > g["occl_y"]]
            self.lost, self.seen, self.hist = 0, None, []
        v = self.v
        if v is None:
            self.t = t
            return []
        G0, pred = self.G, self.G + v * dt
        by = {}
        for k in self.tr:
            by.setdefault(k.ch, []).append(k)
        # 화면은 뒤로 가지 않으므로 마지막으로 확인한 자리보다 앞이기만 하면 됨. 못 본 시간이 길수록 앞쪽도 넓게
        ts, gs = self.seen or (self.t, G0)
        lo, hi = gs - pred - 3.0, 1.2 * v * dt + 8.0 + 0.25 * v * (self.t - ts)
        allc = [(y - k.p - pred, i, k) for i, (ch, y, *_) in enumerate(obs) for k in by.get(ch, ()) if y - k.p - pred >= lo]
        cand = [c for c in allc if c[0] <= hi]
        jump = False
        if not cand and allc:
            # 게임 화면이 잠깐 느려졌다가 밀린 만큼 한꺼번에 따라잡음: 앞쪽 한계를 넘어 아무것도 못 이으면, 새 노트로 또 등록되어 같은 노트가
            # 60ms 늦게 도달하거나 사라졌음 (INTO THE CHAOS 8B 115.8초). 보여야 할 노트 대부분이 같은 만큼 내려온 경우에만 넓게 봄
            # 따라잡아도 느려지기 전 속도로 계속 왔을 자리보다 앞설 수는 없음 → 그 자리까지만 (같은 레인의 다음 노트로 잘못 잇지 않게)
            far = min(0.25 * (g["occl_y"] - g["top"]), self._front(t) - pred + 8.0)
            cand = [c for c in allc if c[0] <= far and c[2].n >= 4]
            jump = True
        pairs, corr = [], 0.0
        if cand:
            r = np.array([c[0] for c in cand])
            w = np.array([min(c[2].n, 10) for c in cand], float)
            near = np.abs(r[:, None] - r[None, :]) <= 4.0
            r0 = r[int(np.argmax((near * w[None, :]).sum(1) - 0.02 * np.abs(r)))]
            ub, uk = set(), set()
            for d, i, k in sorted(cand, key=lambda c: abs(c[0] - r0)):
                if abs(d - r0) > 5.0:
                    break
                if i in ub or id(k) in uk:
                    continue
                ub.add(i)
                uk.add(id(k))
                pairs.append((d, i, k))
            corr = med([p[0] for p in pairs])
            if jump:
                a0, b0 = (band[0] + g["top"], band[1] + g["top"]) if band else (0, -1)
                due = sum(1 for k in self.tr if k.n >= 4 and k.last_t >= self.t - 1.0 and not k.ref
                          and k.p + pred + corr < g["occl_y"] - 6.0 and not a0 - 4 <= k.p + pred + corr <= b0 + k.h + 4)
                if sum(1 for _, _, k in pairs if not k.ref) < max(1, 0.7 * due):
                    pairs, corr = [], 0.0
                else:
                    self.jumps.append(t)
            # 크게 바로잡을 때는 실제로 내려온 것이 보인 노트로만: 노트가 다 가려진 사이 갑자기 나타난 멈춘 그림에
            # 맞춰 스크롤이 뒤로 가서 도달이 67ms 늦어지던 문제 (5B 영상). 진짜 노트면 다음 화면에서 바로 인정됨
            if abs(corr) > 5.0 and not (self.hist and self.hist[-1][2]):
                far = 3.0 * v * dt + 8.0
                if not any(c0 == obs[i][0] and 1.0 < obs[i][1] - y0 < far for _, i, _ in pairs for c0, y0, *_ in old):
                    pairs, corr = [], 0.0
        G = pred + corr
        if len(pairs) and abs(G - G0) < 0.5 and v * dt > 4.0 and dt < 120.0:
            return []                                     # 화면이 잠깐 멈춘 프레임: 다음 화면에서 한꺼번에
        self.G = G
        if pairs:
            self.seen = (t, G)
        self._wipe(t, dt, G, v, pairs)
        used = set()
        for d, i, k in pairs:
            ch, y, h, lg, ref, ct = obs[i]
            used.add(i)
            m = min(k.n, 40)
            k.p = (k.p * m + (y - G)) / (m + 1)
            k.n += 1
            k.last_t = t
            if lg and not k.long:
                k.long, k.h = True, head(ch)
            elif not k.long and not ct:
                k.h += (h - k.h) / min(k.n, 12)
        self.lost = 0 if pairs or not [o for o in obs if not o[4]] else self.lost + 1
        self.hist.append((t, G, bool(pairs)))
        del self.hist[:-64]
        self._speed(t, bool(pairs))
        top, occ = g["top"], g["occl_y"]
        lim = top + 0.6 * (occ - top)
        for i, (ch, y, h, lg, ref, ct) in enumerate(obs):
            if i in used:
                continue
            if not ref and y <= lim:
                # 바로 앞 화면까지 따라가던 노트인데 몇 px 어긋나 못 이은 것: 같은 레인에서 DUP_MS 안의 둘은 한 노트이므로 새로 만들지 않고 그 노트에 이음.
                # (동그란 노트는 위에서 들어오는 동안 아래 테두리가 7px쯤 다르게 읽혀 자취가 둘로 갈라지고, 본 횟수도 나뉘어 둘 다 버려졌음.
                #  Lasting Flare 8B 127.4초 L2)
                same = [k for k in self.tr if k.ch == ch and self.t <= k.last_t < t and abs(k.p + G - y) < NoteTracker.DUP_MS * v]
                if same:
                    k = min(same, key=lambda k: abs(k.p + G - y))
                    m = min(k.n, 40)
                    k.p = (k.p * m + (y - G)) / (m + 1)
                    k.n += 1
                    k.last_t = t
                    continue
            if y <= lim or obs[i] is relock:
                self.tr.append(_Tr(ch, y - G, h, lg, t, ref))
                if obs[i] is relock:                      # 이미 여러 화면에서 본 노트
                    self.tr[-1].n = 4
        out, keep = [], []
        J = g["judge_y"]
        for k in self.tr:
            y = k.p + G
            if k.ref:
                if y < occ and t - k.last_t < 400.0:
                    keep.append(k)
                continue
            if k.last_t != t and y < occ - 6.0 and not (band and band[0] - 4 <= y - top <= band[1] + k.h + 4):
                k.miss += 1
                if k.miss > max(4, k.n):
                    continue
            tgt = J - k.p + k.h / 2.0
            if G0 < tgt <= G:
                ta = self.t + (tgt - G0) / (G - G0) * dt
                f = self._fit(t, 100.0)
                if f and abs(t + (tgt - f[0]) / f[1] - ta) < 15.0:
                    ta = t + (tgt - f[0]) / f[1]
                if k.n >= 4 and k.n >= k.miss and abs(ta - self.last.get(k.ch, -1e9)) >= NoteTracker.DUP_MS:
                    self.last[k.ch] = ta
                    out.append((k.ch, ta, k.long, k))
                continue
            if tgt <= G0:
                continue
            keep.append(k)
        self.tr = keep
        self.t = t
        return out

    WIPE_MS = 500.0

    def _wipe(self, t, dt, G, v, pairs):
        """빠른 재시작 알아내기: 한가운데 보이던 노트 2개 이상이 한 화면 만에 모두 사라지고 0.5초 동안 아무 노트도 안 보임.
        그것만으로 곡을 나누지 않고 시각만 알린다 (곡 끝에 채보가 처음부터 다시 나왔는지와 함께 봄: session.restart_start)"""
        if pairs:
            self.gone = None
            lim = self.g["occl_y"] - 12.0 - 2.5 * v * dt  # 다음 화면이 조금 늦어도 가림선 위에 있을 자리
            self.live = sum(1 for _, _, k in pairs if k.n >= 4 and not k.ref and k.p + G < lim)
            return
        if self.live >= 2 and dt < 60.0:
            self.gone = t
        self.live = 0
        if self.gone is not None and t - self.gone >= self.WIPE_MS:
            self.wipes.append(self.gone)
            self.gone = None

    def _front(self, t):
        """화면이 느려지지 않았다면 지금 와 있을 자리: 최근 0.4초의 빠르기(60ms쯤 떨어진 화면끼리 잰 값의 가운데)로 이은 것 중 가장 앞"""
        q = [(a, b) for a, b, o in self.hist if o and t - a <= 400.0]
        sl, j = [], 0
        for a, b in q:
            while a - q[j + 1][0] >= 60.0 if j + 1 < len(q) else False:
                j += 1
            if a - q[j][0] >= 60.0:
                sl.append((b - q[j][1]) / (a - q[j][0]))
        if not q:
            return self.G + (self.v or 0.0) * (t - self.t)
        v = med(sl) if len(sl) >= 4 else max(self.vr, self.v or 0.0)      # 긴 쉼 뒤 첫 노트: 쉬기 전 빠르기
        return max(b + v * (t - a) for a, b in q)

    def _fit(self, t, span):
        q = [(a - t, b) for a, b, o in self.hist if o and t - a <= span]
        if len(q) < 4:
            return None
        x, y = np.array([a for a, _ in q]), np.array([b for _, b in q])
        for _ in range(2):                                # 늦게 찍힌 한두 장은 빼고 다시
            k, c = _line(x, y)
            e = np.abs(y - k * x - c)
            m = e <= max(3.0, 2.5 * med(e.tolist()))
            if m.all() or m.sum() < 4:
                break
            x, y = x[m], y[m]
        k, c = _line(x, y)
        return (c, k) if k > 0.05 else None

    def _speed(self, t, seen):
        if seen:
            f = self._fit(t, 90.0)
            if f:
                self.v = f[1]
                self.vr = self.vr + 0.05 * (f[1] - self.vr) if self.vr else f[1]
        elif len(self.hist) > 1 and self.hist[-2][2]:     # 막 끊김: 조금 더 긴 직선으로
            f = self._fit(self.hist[-2][0], 250.0)
            if f:
                self.v = f[1]


class PreciseTracker(NoteTracker):
    """기본 추적은 덩어리 찾기·두께 배우기·변속 알림을 맡고, 노트 도달과 예상은 두 번째 추적의 것을 내보냄"""

    def __init__(self, geom, colors, lanes=6):
        c = dict(colors, precise=True)
        c["v_min"] = min(int(c.get("v_min", 140)), 90)    # 어두운 노트도 봄 (설정의 '어두운 노트'와 같은 기준)
        super().__init__(geom, c, lanes)
        self.second = Second(self.g)

    def update(self, frame, t):
        super().update(frame, t)
        ev = self.second.step(self.last_blobs, t, self.head_of, self.long_thr(), self.band, self.v)
        self.last_ids = [e[3].nid for e in ev]
        return [(ch, float(ta), 1.0, lg) for ch, ta, lg, _ in ev]

    def predictions(self, t, horizon=400.0):
        s = self.second
        f = self.__class__.scroll_fit(s, t)               # 최근 스크롤 직선 (기본 추적과 같은 방법, 기록만 두 번째 추적의 것)
        G, v = (f[0], f[1]) if f and f[2] else (s.G, s.v or 0.0)
        if v <= 0.05:
            return []
        rel = (bool(f and f[2]) and s.seen is not None and t - s.seen[0] <= 40.0 and all(o for _, _, o in s.hist[-3:]))
        out = []
        for k in s.tr:
            if k.ref or k.n < 3 or k.n < k.miss:
                continue
            dt = (self.g["judge_y"] - k.p + k.h / 2.0 - G) / v
            if -30.0 < dt < horizon:
                out.append((k.nid, k.ch, t + dt, k.long, rel and k.n >= 5))
        return out
