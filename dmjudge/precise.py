"""정교한 캡처 (기본 켜짐, 모든 버튼. 설정에서 끌 수 있음): 기본 추적(tracker.NoteTracker) 위에 추적을 한 번 더 한다.

기본 추적이 놓치는 두 경우를 막는다 (2026-12-24, 8B 9곡 영상과 키 기록 대조):
1. 트리거·사이드 위에 겹친 같은 계열의 어두운 노트(S.F. 스킨 L2·L5)를 그 트리거의 일부로 봄 → 줄마다 가장 밝은 곳과 견줘
   뚜렷이 어두운 점은 트리거·사이드 색으로 세지 않음
2. 화면에 노트 묶음 하나만 남았을 때 스크롤 기준을 잃어 그 묶음을 통째로 놓침 → 노트마다 자기가 지나온 자리를 따로 기억하고,
   '모든 노트가 같은 만큼 내려온다'는 것만으로 스크롤을 다시 구함
"""
from __future__ import annotations

import numpy as np

from .tracker import NoteTracker, _line, _NID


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
        cand = [(y - k.p - pred, i, k) for i, (ch, y, *_) in enumerate(obs) for k in by.get(ch, ())
                if lo <= y - k.p - pred <= hi]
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
            corr = float(np.median([p[0] for p in pairs]))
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
            if i not in used and y <= lim:
                self.tr.append(_Tr(ch, y - G, h, lg, t, ref))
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

    def _fit(self, t, span):
        q = [(a - t, b) for a, b, o in self.hist if o and t - a <= span]
        if len(q) < 4:
            return None
        x, y = np.array([a for a, _ in q]), np.array([b for _, b in q])
        for _ in range(2):                                # 늦게 찍힌 한두 장은 빼고 다시
            k, c = _line(x, y)
            e = np.abs(y - k * x - c)
            m = e <= max(3.0, 2.5 * float(np.median(e)))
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
