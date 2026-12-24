"""노트 추적 엔진 (플랫폼 독립, numpy/opencv만 사용).

원리
- 화면의 모든 노트는 같은 순간 같은 속도로 스크롤된다.
  → 프레임마다 보이는 노트 전체로 '스크롤 위치 S(t)'를 추정한다.
- 각 노트는 고정된 채보 위치 p 를 가진다 (화면 y = p + S(t)).
- 노트 중앙이 판정선 정중앙(judge_y)에 닿는 순간 = S(t) 가 judge_y - p 를 지나는 순간.
  판정선 근처가 이펙트로 가려져도, 다른 노트로 S(t)를 계속 알 수 있으므로 계산 가능.
- 변속/정지도 S(t) 자체가 따라가므로 그대로 대응된다.

좌표는 모두 '캡처 영역 기준 픽셀', 시간은 ms.
"""
from __future__ import annotations

import itertools

import cv2
import numpy as np

_NID = itertools.count(1)

# 채널 이름: 일반 레인 L1~L6, 트리거 TL/TR, 사이드 트랙 SL/SR
LANES = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8"]


def _edges(m):
    """bool 배열에서 True 구간들의 (시작, 끝+1) — np.diff/concatenate/where 두 번보다 가볍다"""
    c = np.flatnonzero(m[1:] != m[:-1]) + 1
    if m[0] or m[-1]:
        c = np.concatenate((c[:0] if not m[0] else [0], c, c[:0] if not m[-1] else [len(m)])).astype(np.intp)
    return c[::2], c[1::2]


def _line(x, y):
    """최소제곱 직선 (기울기, 절편) — 두 변수뿐이라 식으로 바로 (np.linalg.lstsq와 같은 값)"""
    n = len(x)
    mx, my = float(x.sum()) / n, float(y.sum()) / n
    dx = x - mx
    q = float(dx @ dx)
    k = float(dx @ (y - my)) / q if q > 0 else 0.0
    return k, my - k * mx


class Note:
    __slots__ = ("ch", "p_bot", "h", "n", "first_t", "last_t", "done", "long", "obs", "anchor", "nid")

    def __init__(self, ch, p_bot, h, t, is_long, anchor=False):
        self.ch = ch
        self.p_bot = p_bot      # 아랫면의 채보 위치 (y - S)
        self.h = h              # 머리 두께(px)
        self.n = 1
        self.first_t = t
        self.last_t = t
        self.done = False
        self.long = is_long
        self.obs = None
        self.anchor = anchor    # 롱노트 윗면(스크롤 기준점 전용, 판정 이벤트 없음)
        self.nid = next(_NID)   # 노트 고유 번호 (예측 ↔ 실제 도달 연결용)

    @property
    def p_center(self):
        return self.p_bot - self.h / 2.0


class NoteTracker:
    def __init__(self, geom: dict, colors: dict, lanes: int = 6):
        """geom: x0,x1 (플레이 영역 좌우), top (추적 시작 y), occl_y (추적 끝 y,
        이 아래는 이펙트로 가려지는 구간), judge_y (판정선 정중앙). 모두 캡처 영역 기준.
        """
        self.g = dict(geom)
        self.c = dict(colors)
        self.nl = lanes
        x0, x1 = self.g["x0"], self.g["x1"]
        self.lw = (x1 - x0) / lanes
        self._thin, self._thin_seen = False, [0, 0]      # 얇은 노트 스킨인지, 위쪽에서 내려온 [보통 두께, 얇은] 노트 수
        self._tap_now, self._tap_old = [], []
        self.hu = (x1 - x0) / 6.0           # 노트 두께를 재는 단위: 두께는 버튼 수(레인 폭)와 상관없이 같음
        step = max(2, int(round(self.lw / 18)))           # 레인당 약 18개 샘플
        self.xs = np.arange(int(x0) + 1, int(x1) - 1, step)
        self._xsl = slice(int(self.xs[0]), int(self.xs[-1]) + 1, step)
        rel = (self.xs - x0) / self.lw
        self.lane_of = np.clip(rel.astype(int), 0, lanes - 1)
        frac = rel - self.lane_of
        self.inner = (frac > 0.15) & (frac < 0.85)          # 레인 안쪽 샘플
        # 반폭 노트(트리거/사이드)는 레인 수와 무관하게 화면 절반 기준 (5B 대응)
        self.half_of = (self.xs >= (x0 + x1) / 2.0).astype(int)
        self.half_n = np.array([(self.half_of == h).sum() for h in (0, 1)])
        # 처리 속도용 미리 계산: 레인별 안쪽 샘플 열(연속) / 반쪽 화면별 레인 열
        self._inner_cols = np.where(self.inner)[0]
        il = self.lane_of[self._inner_cols]
        self._lane_ids = [l for l in range(lanes) if (il == l).any()]
        self._lane_starts = np.array([np.where(il == l)[0][0] for l in self._lane_ids])
        self._lane_k = np.array([(il == l).sum() for l in self._lane_ids])
        self._lane_cols = {l: np.where(self.lane_of == l)[0] for l in range(lanes)}
        self._full_starts = np.array([c_[0] for c_ in self._lane_cols.values() if len(c_)])     # 레인별 전체 샘플 시작
        self._full_n = np.array([len(c_) for c_ in self._lane_cols.values() if len(c_)])
        self._half_cols = []
        for h in (0, 1):
            m = self.half_of == h
            cols = np.where(m)[0]
            lane_cols = [np.where(m & (self.lane_of == l))[0] for l in range(lanes)]
            self._half_cols.append((cols, [lc for lc in lane_cols if len(lc)]))
        # 6레인(6B·8B): 반쪽 안 레인별 (전체 샘플, 안쪽 샘플, 노트로 볼 최소 개수)
        # → 반폭 노트 위에 일반 노트가 겹쳐 반폭 노트 색이 한 레인에만 보일 때도 반폭 노트로 보기 위해
        # (위치는 모두 그 반쪽 샘플 열 cols 안에서의 번호)
        self._half_lanes = []
        for h in (0, 1):
            hl = None
            cols = self._half_cols[h][0]
            ls = []
            if lanes >= 6:
                for l in range(lanes):
                    pos = np.where(self.lane_of[cols] == l)[0]
                    if len(pos) == len(self._lane_cols[l]) and len(pos) >= 4:
                        ipos = pos[self.inner[cols][pos]]
                        ls.append((pos, ipos))
            if ls:
                st = np.array([p_[0] for p_, _ in ls])
                ln = np.array([len(p_) for p_, _ in ls])
                ip = np.concatenate([i_ for _, i_ in ls])
                ist = np.cumsum([0] + [len(i_) for _, i_ in ls])[:-1]
                need = np.array([max(1, int(np.ceil(len(i_) * self.c["lane_frac"]))) for _, i_ in ls])
                hl = dict(st=st, en=st + ln - 1, ln=ln, ip=ip, ist=ist, need=need, n=len(cols))
            self._half_lanes.append(hl)
        # 6레인에서 반쪽 경계와 레인 경계가 같으면 색별 레인 샘플 수를 한 번만 세어 같이 쓴다
        self._lane3 = lanes == 6 and len(self._full_n) == 6 and all(
            hl is not None and len(hl["st"]) == 3 and hl["n"] == int(hl["ln"].sum()) for hl in self._half_lanes)
        # 인디케이터 등으로 가려지는 줄 (캡처 영역 기준 y 범위) → 추적 구간에서 '가려짐'으로 처리
        self.band = None
        if self.g.get("mask"):
            a, b = self.g["mask"]
            ra, rb = int(a - self.g["top"]), int(b - self.g["top"]) + 1
            rows = int(self.g["occl_y"]) - int(self.g["top"])
            ra, rb = max(0, ra), min(rows, rb)
            if rb > ra:
                self.band = (ra, rb)

        self.S = 0.0
        self.v = None          # px/ms
        self.hist = []         # (t, S, observed)
        self.last_obs_t = None
        self.notes: list[Note] = []
        self.head_h = self.lw * 0.33   # 탭 노트 두께 추정(초기값, 이후 실측)
        self._tap_h = []
        self._wide_h = {"T": [], "S": []}      # 트리거·사이드 노트 두께 (종류마다 다름)
        self.prev_t = None
        self._boot_prev = None
        self._lost = 0
        self.debug = False
        self.pending = []
        self._bfit = None      # 관측이 끊긴 동안 쓰는 스크롤 직선 (끊긴 순간 한 번만 계산): (끊긴 시각, S, v, 믿을 만함)
        self.last_ids = []
        self._last_cross = {}  # 채널 → 마지막으로 내보낸 확신 도달 시각 (같은 노트 두 번 잡기 막기)
        self._last_any = {}    # 채널 → 마지막 도달 시각 (확신도 상관없음, R22 조각 사슬용)
        self._wide_seen = [[0, 0], [0, 0]]   # 트리거 색 / 사이드 색으로 찬 레인 줄 수 [나머지 레인도 덮임, 혼자] (R23)
        self._sb = []          # 직전 프레임 덩어리 [(ch, top, bot, 제자리 연속 횟수)]
        self.n_static = 0      # 이번 프레임에서 '화면 고정 그림'으로 뺀 덩어리 수
        self.static_on = True
        self._zones = {}       # 채널 → [[top, bot, 마지막 확인 t]] 고정 그림이 있는 줄(가림 구역)
        self._zclip = set()    # 이번 프레임에서 가림 구역에 걸려 잘린 덩어리 (새 노트로 등록 안 함)
        self._vref = None      # 변속 감지: 지금 기준 속도 (px/ms)
        self._vanchor = None   # 마지막 변속 이후 기준 속도
        self._vc = []          # 기준과 다른 속도가 연속으로 나온 값들
        self._vdet_t = None
        self.vchanges = []     # [(t, 이전 속도, 새 속도)] — 꺼내 간 쪽이 비움

    # ------------------------------------------------------------ 검출
    def _strip(self, frame, top, occ):
        """화면에서 추적에 쓰는 줄·열만 (줄, 샘플, 3)"""
        strip = frame[top:occ, :, :3]
        if strip.strides[2] == 1 and strip.dtype == np.uint8 and frame.shape[2] == 3:
            return strip.view("V3")[:, self._xsl, 0].copy().view(np.uint8).reshape(occ - top, len(self.xs), 3)
        return np.ascontiguousarray(strip[:, self._xsl])

    def detect(self, frame):
        """frame: BGR 이미지(캡처 영역 전체). 반환: [(ch, top, bot, clipped_top, clipped_bot)]"""
        top, occ = int(self.g["top"]), int(self.g["occl_y"])
        # rows, ns, 3 (픽셀 3바이트를 한 덩어리로 보고 일정 간격으로 읽음: take보다 빠름)
        strip = self._strip(frame, top, occ)
        hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
        c = self.c
        vmin = int(min(255, max(0, c["v_min"])))
        smin = int(min(255, max(0, c["sat_min"])))

        def rng(h0, h1, s0):
            lo = np.array([min(255, max(0, int(h0))), s0, vmin], np.uint8)
            hi = np.array([min(255, max(0, int(h1))), 255, 255], np.uint8)
            if int(h1) < 0 or int(h0) > 255 or int(h0) > int(h1):
                return np.zeros(hsv.shape[:2], bool)
            m = cv2.inRange(hsv, lo, hi)                       # 0/255
            np.bitwise_and(m, 1, out=m)                        # 0/1 로 만든 뒤 bool로 보기 (복사 없음)
            return m.view(bool)

        bright = hsv[..., 2] >= vmin
        trig = rng(c["trig_h"][0], c["trig_h"][1], smin)
        haze_box = []

        def get_haze():
            # 6레인: 트리거(주황) 롱노트 몸통 위에 키 빔(빛)이 겹쳐 노랑~연두로 보이는 부분 (일반 노트보다 어두움)
            # 필요할 때(반쪽에 트리거 몸통이 있을 때)만 한 번 계산
            if not haze_box:
                lo = np.array([max(0, int(c["trig_h"][0])), 60, vmin], np.uint8)
                hi = np.array([50, 255, 225], np.uint8)        # 노랑 롱노트 몸통(밝기 234~)·노트(255)는 빼고
                hz_ = cv2.inRange(hsv, lo, hi)
                np.bitwise_and(hz_, 1, out=hz_)
                hz_ = hz_.view(bool)
                if self.band is not None:
                    hz_[self.band[0]:self.band[1]] = False
                haze_box.append(hz_)
            return haze_box[0]
        side = rng(c["side_h"][0], c["side_h"][1], smin)
        if self.band is not None:
            bright[self.band[0]:self.band[1]] = False
            trig[self.band[0]:self.band[1]] = False
            side[self.band[0]:self.band[1]] = False

        out = []
        rows = occ - top
        # 반폭 노트(트리거/사이드): 반쪽 화면에서 그 색이 일정 비율 이상이고, 레인 2개 이상에 걸쳐 있어야 함
        # (하늘색·주황색 노트 스킨의 일반 노트 하나를 사이드/트리거로 착각하지 않도록)
        excl = None
        lcs = {}                                    # 색 → 레인별 샘플 수 (줄, 6)
        if self._lane3:
            for mask, k_ in ((trig, "t"), (side, "s")):
                if mask.any():
                    lcs[k_] = np.add.reduceat(mask.view(np.uint8), self._full_starts, axis=1, dtype=np.int16)
        for h, (tl, sl) in enumerate((("TL", "SL"), ("TR", "SR"))):
            cols, lane_cols = self._half_cols[h]
            n = self.half_n[h]
            for mask, name in ((trig, tl), (side, sl)):
                if self._lane3:
                    lc3 = lcs.get("t" if mask is trig else "s")
                    if lc3 is None:
                        continue
                    lc3 = lc3[:, 3 * h:3 * h + 3]
                    cnt = lc3[:, 0] + lc3[:, 1] + lc3[:, 2]
                    if not cnt.any():
                        continue
                    sub = mask[:, cols[0]:cols[-1] + 1]
                    frac = cnt / n
                    nl_on = (lc3[:, 0] > 0).astype(np.int16) + (lc3[:, 1] > 0) + (lc3[:, 2] > 0)
                else:
                    lc3 = None
                    sub = mask[:, cols]
                    cnt = sub.sum(1)
                    if not cnt.any():                   # 이 색이 반쪽에 하나도 없으면 건너뜀 (대부분의 프레임)
                        continue
                    frac = cnt / n
                    nl_on = np.zeros(rows, dtype=np.int16)
                    for lc in lane_cols:
                        nl_on += mask[:, lc].any(1)
                ok = (frac >= 0.55) | ((frac >= c["wide_frac"]) & (nl_on >= 2))
                hl = self._half_lanes[h]
                hz = None
                if hl:
                    # 반폭 노트 위에 일반 노트가 겹친 줄: 반폭 노트 색이 레인 하나를 가장자리까지 꽉 채우고
                    # (일반 노트는 레인보다 좁음) 나머지 레인은 그 색이 아닌 노트로 덮여 있으면 반폭 노트
                    # (예: 8B 사이드 노트 L4~L6 + L5·L6 노트 → L4에 보이는 주황을 L4 노트로 잘못 보던 것)
                    # 반폭 노트 조각: 레인 대부분이 그 색이고, 레인 끝이 반쪽 화면 끝이거나
                    # 옆 레인의 같은 색과 이어짐 (일반 노트는 레인보다 좁아 양옆과 안 이어짐)
                    # (끝 샘플 하나는 옆 노트 그림자·선 때문에 비어 있을 수 있어 두 개까지 봄)
                    lsum = lc3 if lc3 is not None else np.add.reduceat(sub.view(np.uint8), hl["st"], axis=1, dtype=np.int16)
                    fr_ = (lsum >= 0.75 * hl["ln"]) & ~ok[:, None]     # 이미 반폭 노트인 줄은 볼 필요 없음
                    full = None
                    if fr_.any():
                        n_ = hl["n"]
                        fl = np.zeros_like(fr_)
                        for j, (p0, p1) in enumerate(zip(hl["st"], hl["en"])):
                            if not fr_[:, j].any():
                                continue
                            e0 = sub[:, p0] | sub[:, p0 + 1]
                            if p0 > 0:
                                e0 = e0 & (sub[:, p0 - 1] | sub[:, max(0, p0 - 2)])
                            e1 = sub[:, p1] | sub[:, p1 - 1]
                            if p1 < n_ - 1:
                                e1 = e1 & (sub[:, p1 + 1] | sub[:, min(n_ - 1, p1 + 2)])
                            fl[:, j] = fr_[:, j] & (e0 | e1)
                        full = fl
                    cov_box = []

                    def get_cov():
                        # 반쪽의 모든 레인이 '반폭 노트 조각' 또는 '그 색이 아닌 노트'로 덮였는지
                        if not cov_box:
                            bs = bright[:, cols].take(hl["ip"], axis=1) & ~sub.take(hl["ip"], axis=1)
                            bsum = np.add.reduceat(bs.view(np.uint8), hl["ist"], axis=1, dtype=np.int16)
                            busy = bsum >= hl["need"]
                            if full is not None:
                                busy |= full
                            cov_box.append(busy.all(1))
                        return cov_box[0]
                    if full is not None and full.any():
                        ok |= full.any(1) & get_cov()
                    hz = None
                    if mask is trig and ok.any():
                        # 몸통에 키 빔이 겹친 줄: 주황+빔 색이 반쪽 대부분이고 위아래로 몸통과 이어져 있으면 몸통
                        haze = get_haze()
                        hsub = haze[:, cols] | sub
                        wr = hsub.sum(1) >= 0.55 * n
                        st_, en_ = _edges(wr)
                        gw = max(3, int(0.15 * self.lw))          # 콤보 글자 등으로 생긴 짧은 틈은 메움
                        for a_, b_ in zip(en_[:-1], st_[1:]):
                            if b_ - a_ <= gw:
                                wr[a_:b_] = True
                        st_, en_ = _edges(wr)
                        ext = np.zeros(rows, bool)
                        for a_, b_ in zip(st_, en_):
                            # 빔은 판정선 쪽(아래)에서 올라옴: 몸통에서 아래로 이어지는 부분만
                            k = np.where(ok[max(0, a_ - 1):b_])[0]
                            if len(k):
                                ext[max(0, a_ - 1) + k[0]:b_] = True
                        ext &= ~ok
                        if ext.any():
                            hz = (ext, haze[:, cols])
                            ok |= ext
                    # 반폭 롱노트 몸통 위를 일반 노트가 반쪽 전체를 덮고 지나가는 줄: 몸통이 끊긴 것으로 보지 않음
                    if ok.any():
                        st_, en_ = _edges(ok)
                        gmax = 0.6 * self.lw
                        for a_, b_ in zip(en_[:-1], st_[1:]):
                            if b_ - a_ <= gmax and get_cov()[a_:b_].all():
                                ok[a_:b_] = True
                out += self._runs(ok.copy(), name, rows, top)
                if ok.any():
                    if excl is None:
                        excl = np.zeros_like(bright)
                    if c.get("precise"):
                        excl[:, cols] |= self._own_color(sub & ok[:, None], hsv, cols)
                    else:
                        excl[:, cols] |= sub & ok[:, None]
                    if hl and hz is not None:
                        excl[:, cols] |= hz[1] & hz[0][:, None]
        # 일반 레인: 색과 상관없이 밝은 노트 (반폭 노트로 판정된 줄의 그 색 픽셀만 제외)
        note = bright if excl is None else (bright & ~excl)
        sums = np.add.reduceat(note[:, self._inner_cols].view(np.uint8), self._lane_starts, axis=1, dtype=np.int16)
        if lcs and c.get("precise"):                # 겹친 어두운 노트는 트리거·사이드 색으로 세지 않음
            lcs = {k_: np.add.reduceat(np.concatenate([self._own_color(m_[:, hc], hsv, hc) for hc, _ in self._half_cols], 1)
                                       .view(np.uint8), self._full_starts, axis=1, dtype=np.int16)
                   for k_, m_ in (("t", trig), ("s", side)) if k_ in lcs}
        blc = []                                    # 밝은 샘플의 레인별 수 (R23에서 필요할 때 한 번만)
        for i, l in enumerate(self._lane_ids):
            on = sums[:, i] >= max(1, int(np.ceil(self._lane_k[i] * c["lane_frac"])))
            if lcs and on.any():
                self._drop_wide_color(on, l, bright, lcs, blc)
            ring = None
            if on.any() and c.get("ring_merge"):
                # 고리(테두리) 모양 동그란 노트: 가운데 줄은 양옆 테두리만 밝아서 노트로 안 잡힘 →
                # 그 줄에서 왼쪽 끝·오른쪽 끝 밝은 점이 레인 폭의 절반 넘게 벌어져 있으면 '고리 옆면'으로 표시
                cols = self._lane_cols[l]
                sub = note[:, cols]
                anyb = sub.any(1)
                if anyb.any():
                    left = np.argmax(sub, axis=1)
                    right = sub.shape[1] - 1 - np.argmax(sub[:, ::-1], axis=1)
                    ring = anyb & ((self.xs[cols][right] - self.xs[cols][left]) >= 0.5 * self.lw)
            out += self._runs(on, LANES[l], rows, top, ring)
        return out

    def _own_color(self, m, hsv, cols):
        """정교한 캡처: 트리거·사이드 색 중 그 줄(반쪽)의 가장 밝은 곳보다 뚜렷이 어두운 점은 위에 겹친 다른 노트로 봄
        (실측: 트리거 한 줄의 밝기는 최대의 80~90%, 겹친 S.F. 빨간 노트는 25~63%)"""
        q = np.flatnonzero(m.any(1))
        if not len(q):
            return m
        v = np.where(m[q], hsv[q, int(cols[0]):int(cols[-1]) + 1, 2], 0)
        m = m.copy()
        m[q] &= v >= 0.7 * v.max(1)[:, None]
        return m

    def _drop_wide_color(self, on, l, bright, lcs, blc):
        """R23 겹친 노트 사이로 보이는 트리거·사이드를 레인 노트로 읽지 않음 (on에서 그 줄을 뺌).
        예: 8B 트리거 위에 L1·L3 노트가 겹치면 가운데 L2 자리에 트리거 색만 남아 L2 노트로 잡혔다. 위의 '반폭 노트 조각' 규칙은
        그 색이 화면 끝이나 옆 레인까지 이어져야 해서, 양옆이 가려진 가운데 레인(L2·L5)은 알아보지 못했다.
        조건: 레인이 그 색으로 꽉 참 + 같은 쪽 나머지 레인도 모두 노트로 덮임 (반폭 노트라면 덮이지 않은 레인에도 그 색이 보여야 함).
        일반 노트가 그 색인 스킨: 나머지 레인이 비었는데 혼자 그 색인 줄이 더 많이 보이므로, 그런 색에는 쓰지 않음"""
        h3 = l // 3 * 3
        for k, name in enumerate("ts"):
            lc = lcs.get(name)
            if lc is None:
                continue
            q = np.flatnonzero((lc[:, l] >= 0.75 * self._full_n[l]) & on)
            if not len(q):
                continue
            if not blc:
                blc.append(np.add.reduceat(bright.view(np.uint8), self._full_starts, axis=1, dtype=np.int16)
                           >= self.c["lane_frac"] * self._full_n)
            o1, o2 = [o for o in (h3, h3 + 1, h3 + 2) if o != l]
            cov = blc[0][q, o1] & blc[0][q, o2]
            n = int(np.count_nonzero(cov))
            self._wide_seen[k][0] += n
            self._wide_seen[k][1] += len(q) - n
            if n and self._wide_seen[k][0] > self._wide_seen[k][1]:
                on[q[cov]] = False

    def _runs(self, mask, ch, rows, top, ring=None):
        res = []
        if not mask.any():
            return res
        # 1) 노트 내부 무늬로 생긴 짧은 틈 메우기
        g = max(3, int(self.lw * 0.08))
        st, en = _edges(mask)
        for a, b in zip(en[:-1], st[1:]):
            if b - a <= g and not (self.band is not None and a <= self.band[0] < b + 1 and self.band[1] > a):
                mask[a:b] = True
        # 2) 속 빈 테두리 노트: 얇은 위 테두리와 얇은 아래 테두리 사이를 메움 (둘 다 얇을 때만)
        thin = max(2, int(self.lw * 0.15))
        g2 = max(4, int(self.lw * float(self.c.get("gap_frac", 0.35))))
        st, en = _edges(mask)
        for i in range(len(st) - 1):
            a, b = en[i], st[i + 1]
            if b - a <= g2 and en[i] - st[i] <= thin and en[i + 1] - st[i + 1] <= thin and \
                    not (self.band is not None and a <= self.band[0] < b + 1 and self.band[1] > a):
                mask[a:b] = True
        # 3) 고리 모양 동그란 노트: 위 테두리 / (가운데 무늬) / 아래 테두리 조각 사이가 전부 '고리 옆면' 줄이고,
        #    합친 높이가 레인 폭 정도(동그라미 지름, 0.7~1.35배)이면 한 노트로 합친다
        if ring is not None:
            st, en = _edges(mask)
            bd = self.band
            i = 0
            while i < len(st) - 1:
                j = i
                while j + 1 < len(st):
                    a, b = en[j], st[j + 1]
                    if b - a > 1.0 * self.lw or en[j + 1] - st[i] > 1.35 * self.lw:
                        break
                    if bd is not None and a <= bd[0] < b + 1 and bd[1] > a:
                        break
                    if ring[a:b].mean() < 0.8:
                        break
                    j += 1
                n_ = len(mask)
                top0 = 0 if bd is None or st[i] < bd[1] else bd[1]
                bot0 = n_ if bd is None or en[j] > bd[0] else bd[0]
                # 위/아래가 화면(또는 가림 구간)에서 잘려 보이는 중이면 짧아도 합침
                # (잘린 쪽 끝까지 고리 옆면만 이어지는 경우 포함)
                clipped = (st[i] == top0 or (st[i] - top0 < self.lw and ring[top0:st[i]].mean() >= 0.8) or
                           en[j] == bot0 or (bot0 - en[j] < self.lw and ring[en[j]:bot0].mean() >= 0.8))
                if j > i and (en[j] - st[i] >= 0.7 * self.lw or clipped):
                    mask[st[i]:en[j]] = True
                i = j + 1
        starts, ends = _edges(mask)
        ends = ends - 1
        min_h = max(3, int(self.lw * 0.18))   # 노트 두께의 절반 정도 미만은 잡음
        # 얇은 노트 스킨(4B·5B): 화면 위쪽에서 내려오는 노트가 얇은 것이 더 많을 때만 더 얇은 것도 노트로 봄 (_learn_thin)
        low_h, half = max(3, int(self.hu * 0.18)), rows // 2
        bd = self.band
        for s, e in zip(starts, ends):
            ct = s == 0 or (bd is not None and s == bd[1])        # 위쪽이 가려짐
            cb = e == rows - 1 or (bd is not None and e == bd[0] - 1)   # 아래쪽이 가려짐
            if not ct and not cb:
                h = e - s + 1
                if h < low_h:
                    continue
                if low_h < min_h and e < half and h <= 0.5 * self.lw:
                    self._tap_now.append((ch, int(e), int(h), bool(h < min_h)))
                if h < min_h and not self._thin:
                    continue
            res.append((ch, s + top, e + top, ct, cb))
        return res

    def _learn_thin(self):
        """얇은 노트 스킨인지: 이펙트가 없는 화면 위쪽에서 '실제로 내려온' 것만 센다 (가만히 있는 글자·그림은 노트가 아님)"""
        now, old = self._tap_now, self._tap_old
        self._tap_old, self._tap_now = now, []
        for ch, e, h, th in now:
            if any(c == ch and t == th and abs(k - h) <= 2 and 1 <= e - y <= self.lw for c, y, k, t in old):
                self._thin_seen[th] += 1
        n, t = self._thin_seen
        self._thin = t >= 3 and t > n
        if n + t > 4000:
            self._thin_seen = [n // 2, t // 2]

    # ------------------------------------------------------------ 갱신
    def update(self, frame, t):
        """한 프레임 처리. 반환: 판정선 도달 이벤트 [(ch, t_arrival, conf, is_long)]"""
        self.last_ids = []
        blobs = self._drop_static(self.detect(frame), t)
        if self._tap_now or self._tap_old:
            self._learn_thin()
        self.last_blobs = blobs
        if self.prev_t is None:
            self.prev_t = t
            self._register_new(blobs, t, force=True)
            self.hist.append((t, self.S, False))
            return []
        dt = t - self.prev_t
        if dt <= 0:
            return []
        if self._frozen(blobs, t, dt):
            return []

        if self.v is None or self._lost >= 2:
            self._bootstrap(blobs, t)
        self._boot_prev = (t, [(b[0], b[2]) for b in blobs if not b[4]])
        v = self.v or 0.0
        S_pred = self.S + v * dt

        # 관측 노트와 기존 노트 매칭 → S 보정
        # 변속으로 속도가 급변해도 맞도록, 넓은 범위의 후보 중 '가장 많은 노트가 동의하는 보정량'을 고른다.
        hh = self.head_h
        wide = 3.0 * hh + 0.8 * v * dt + 6.0
        cand = [nt for nt in self.notes if not nt.done]
        bych = {}
        for nt in cand:
            bych.setdefault(nt.ch, []).append(nt)
        obsl = []          # (key, y, blob_idx)
        for bi, (ch, tp, bt, ct, cb) in enumerate(blobs):
            if not cb:
                obsl.append((ch, bt, bi))
            if not ct and (bt - tp + 1) > self.long_thr():
                obsl.append((ch + "^", tp, bi))      # 롱노트 윗면
        allr = []          # (residual, obs_idx, note)
        for oi, (key, y, bi) in enumerate(obsl):
            for nt in bych.get(key, ()):
                r = (y - S_pred) - nt.p_bot
                if abs(r) < wide:
                    allr.append((r, oi, nt))
        resid, pairs = [], []
        if allr:
            rs = np.array([a[0] for a in allr])
            band = max(3.0, 0.35 * hh)
            score = np.array([(np.abs(rs - r0) <= band).sum() - 0.001 * abs(r0) for r0 in rs])
            # v0.6.2: 화면은 뒤로(위로) 가지 않는다. 같은 레인에 노트가 촘촘히 같은 간격으로 이어지면
            # '노트 한 칸만큼 위로 올라감'도 덩어리가 똑같이(오히려 더 많이) 맞아 보여서, 그걸 고르면 판정선 아래
            # 가려진 노트들이 도로 올라가 도달을 놓쳤다 (The Universe 5B 가운데 연타: 17개 중 4개만 도달).
            # 뒤로 가지 않는 보정량 중에서 고르고, 그런 것이 하나도 없을 때만 예전처럼 전체에서 고른다.
            fwd = (S_pred + rs) >= self.S - max(2.0, 0.2 * v * dt)
            if fwd.any():
                score = np.where(fwd, score, -1e9)
            r_star = rs[int(np.argmax(score))]
            used_b, used_n = set(), set()
            for r, bi, nt in sorted(allr, key=lambda a: abs(a[0] - r_star)):
                if abs(r - r_star) > band or bi in used_b or id(nt) in used_n:
                    continue
                used_b.add(bi); used_n.add(id(nt))
                resid.append(r); pairs.append((bi, nt))
        observed = len(resid) > 0
        corr = float(np.median(resid)) if observed else 0.0
        movable = [b for b in blobs if not b[4]]
        self._lost = 0 if (observed or not movable) else self._lost + 1
        S_now = S_pred + corr
        if not observed and self.v:
            # 관측이 끊긴 프레임: 마지막 몇 프레임 속도(self.v)로만 외삽하면, 그 몇 프레임 중 하나가
            # 늦게 찍혔을 때 속도가 크게 틀려 판정선까지 가는 동안 수십 ms가 밀린다 → 최근 관측 여러 개의 직선으로 외삽
            # (BPM이 바뀐 마디가 그 안에 있으면 바뀐 뒤 구간만)
            # 직선은 끊긴 순간에 한 번만 구해 그대로 쓴다. (프레임마다 '지금부터 350ms 전까지'로 다시 구하면
            # 끊긴 시간이 길수록 쓸 점이 줄어 흔들리고, 계산도 매번 새로 함)
            lo = self.last_obs_t
            if lo is not None:
                if self._bfit is None or self._bfit[0] != lo:
                    self._bfit = (lo,) + (self.blind_fit(lo) or (None, 0.0, False))
                if self._bfit[1] is not None:
                    sb = self._bfit[1] + self._bfit[2] * (t - lo)
                    if sb > self.S:
                        S_now = sb
        if observed:
            self.last_obs_t = t

        # 매칭된 노트 위치 갱신(평균)
        matched_obs = {oi for oi, _ in pairs}
        for oi, nt in pairs:
            key, y, bi = obsl[oi]
            ch, tp, bt, ct, cb = blobs[bi]
            if nt.anchor:
                nt.p_bot = (nt.p_bot * nt.n + (y - S_now)) / (nt.n + 1)
                nt.n += 1
                nt.last_t = t
                continue
            pb = bt - S_now
            nt.p_bot = (nt.p_bot * nt.n + pb) / (nt.n + 1)
            nt.n += 1
            nt.last_t = t
            if self.debug:
                nt.obs = (nt.obs or []) + [(t, bt, tp, ct)]
            hgt = bt - tp + 1
            if hgt > self.long_thr():
                if not nt.long:
                    nt.long = True
                    nt.h = self.head_of(ch)
            elif not ct and not nt.long:
                if not ch.startswith("L"):
                    # 예전에는 트리거·사이드의 두께를 화면 위에서 잘려 보인 첫 순간 값으로 굳혀 3~7ms 일찍 잡았음
                    # (그래서 레인마다 ms를 더하는 보정을 썼음. 2026-12-24 같은 영상으로 확인하고 여기서 고침)
                    self._learn_wide(ch, hgt)
                    nt.h = hgt if nt.n < 3 else (nt.h * 0.7 + hgt * 0.3)
                elif 0.15 * self.hu <= hgt <= 1.2 * self.lw:
                    self._tap_h.append(hgt)
                    if len(self._tap_h) > 400:
                        self._tap_h = self._tap_h[-400:]
                    self.head_h = float(np.median(self._tap_h))
                    nt.h = hgt if nt.n < 3 else (nt.h * 0.7 + hgt * 0.3)
        matched_idx = {obsl[oi][2] for oi in matched_obs if not obsl[oi][0].endswith("^")}
        new_tops = [obsl[oi] for oi in range(len(obsl))
                    if obsl[oi][0].endswith("^") and oi not in matched_obs]
        S_prev = self.S
        self.S = S_now
        self.hist.append((t, S_now, observed))
        if len(self.hist) > 64:
            self.hist = self.hist[-64:]
        self._update_v()

        if observed:
            self._detect_speed_change(t)
        self._register_new([b for i, b in enumerate(blobs) if i not in matched_idx], t)
        for key, y, bi in new_tops:
            self.notes.append(Note(key, y - self.S, 0, t, True, anchor=True))

        # 도달 판정: S가 (judge_y - p_center)를 지나갔는가
        ev = []
        J = self.g["judge_y"]
        # 관측이 끊긴 구간(추정 스크롤)에서 계산된 도달은 보류했다가, 다음 관측으로 검증
        if self.pending:
            if observed:
                ok = abs(corr) <= max(3.0, 0.35 * self.head_h)
                for e in self.pending:
                    ta = e[1] if ok else self._gap_time(e, t)      # 추정이 어긋났으면 앞뒤 관측으로 도달 시각을 다시 계산
                    ev.append((e[0], e[1] if ta is None else ta, 0.0 if ta is None else 1.0) + e[3:])
                self.pending = []
            elif t - self.pending[0][1] > self.c["max_blind_ms"]:
                # 쉬는 구간·곡 끝: 뒤에 나올 노트가 없어 '다음 관측으로 검증'을 못 할 뿐, 노트는 가림선까지 제대로 봤다.
                # 예전에는 전부 확신도 0.3으로 내려 쉬기 직전 노트가 통째로 버려졌다 (미래소녀 5B 1976개 중 18개,
                # ouroboros 5B 1845개 중 9개 = 결과 화면과 모자란 수 전부). → 끊기기 전 스크롤이 일정했으면 그대로 인정
                ev += [(e[0], e[1], e[2] if self._blind_ok(e) else min(e[2], 0.3)) + e[3:] for e in self.pending]
                self.pending = []
        fit = None
        for nt in self.notes:
            if nt.done or nt.anchor:
                continue
            target = J - nt.p_center
            if S_prev < target <= S_now:
                frac = (target - S_prev) / (S_now - S_prev)
                t_arr = self.prev_t + frac * dt
                # 두 프레임 사이 보간은 한 프레임이 늦게 찍히면 몇 ms 틀어진다 → 최근 스크롤 직선으로 다시 계산
                if fit is None:
                    fit = self.scroll_fit(t) or (0.0, 0.0, False)
                if fit[2]:
                    tf = t + (target - fit[0]) / fit[1]
                    if abs(tf - t_arr) < 15.0:
                        t_arr = tf
                conf = 0.0 if nt.n < 3 else 1.0
                e = (nt.ch, t_arr, conf, nt.long, nt.nid, nt)
                if observed or conf == 0.0:
                    ev.append(e)
                else:
                    self.pending.append(e)
                nt.done = True
        # 오래된 노트 정리
        self.notes = [nt for nt in self.notes
                      if not nt.done and t - nt.last_t < self.c["note_ttl_ms"]
                      and not (nt.anchor and nt.p_bot + S_now > self.g["occl_y"] + 5)]
        # 같은 노트를 두 번 잡은 것: 한 프레임 기존 노트를 덩어리와 못 이으면 덩어리가 새 노트로 등록되고, 짝 잃은 기존
        # 노트도 예상 위치대로 판정선을 지나 같은 레인에 몇 ms 간격으로 확신 도달이 두 번 나옴. 짝짓기는 이걸 전환 화면
        # 번쩍임으로 보고 앞뒤 0.3초 모든 레인 노트를 지웠다 (기록 171개 중 45개에서 진짜 노트 수천 개가 플레이 중 빠짐).
        # → 같은 레인 DUP_MS 안의 두 번째 확신 도달은 확신도 0으로 내보냄 (플레이 중엔 버려지고 기록엔 남음)
        # R22: 8B 트리거 롱 몸통이 그 반쪽을 덮는 동안(이번 프레임에 TL/TR 덩어리가 가림선까지 이어짐) 몸통이 효과에
        # 잘린 조각이 7~20ms마다 새 노트로 이어 생긴다. R6는 마지막 '확신' 도달과만 견줘서 확신도 0 조각이 사슬로
        # 이어지면 25ms 넘은 조각이 확신도 1로 빠져나감 → 덮인 동안엔 바로 앞 도달(확신도 상관없음)과도 DUP_MS로 견줌,
        # 사슬 세 번째부터만 (첫째·둘째는 몸통 위 진짜 노트인 경우가 많음). 지우지 않고 확신도 0으로 내보냄.
        cov = None
        for i, e in enumerate(ev):
            prev = self._last_any.get(e[0])          # (바로 앞 도달, 그 앞 도달이 사슬이었나)
            link = prev is not None and abs(e[1] - prev[0]) < self.DUP_MS
            self._last_any[e[0]] = (e[1], link)
            if e[2] < 1.0:
                continue
            lt = self._last_cross.get(e[0])
            if lt is not None and abs(e[1] - lt) < self.DUP_MS:
                ev[i] = (e[0], e[1], 0.0) + tuple(e[3:])
                continue
            side = self.COVER.get(e[0])
            if side is not None and link and prev[1]:   # 사슬 세 번째부터 (첫째·둘째는 진짜 노트일 수 있음)
                if cov is None:
                    cov = {b[0] for b in blobs if b[4] and b[0] in ("TL", "TR")}
                if side in cov:
                    ev[i] = (e[0], e[1], 0.0) + tuple(e[3:])
                    continue
            self._last_cross[e[0]] = e[1]
        self.prev_t = t
        self.last_ids = [e[4] for e in ev]
        return [(e[0], e[1], e[2], e[3]) + ((e[5],) if self.debug else ()) for e in ev]

    COVER = {"L1": "TL", "L2": "TL", "L3": "TL", "L4": "TR", "L5": "TR", "L6": "TR"}   # analysis.Matcher.COVER와 같게 (8B만 TL/TR 덩어리가 있음)
    DUP_MS = 25.0          # analysis.Matcher.PHANTOM_MS와 같게: 같은 레인에 이보다 가까운 노트는 실제 채보에 없음

    FREEZE_MAX_MS = 120.0

    def _frozen(self, blobs, t, dt):
        """게임 화면이 잠깐 멈춘 프레임(노트가 전부 그대로)인지. 맞으면 이 프레임은 건너뛴다.
        실측(ENERGY SYNERGY MATRIX): 노트가 40ms쯤 멈췄다가 멈춘 만큼 한 번에 따라잡음 — 게임 시간은 그대로 흐름.
        건너뛰지 않으면 멈춘 동안 속도를 0 가까이로 낮췄다가 따라잡는 움직임을 놓쳐서, 그 전에 보인 노트들의
        도달이 수십 ms 늦게 계산된다. 일시정지처럼 길게 멈추면(FREEZE_MAX_MS 넘음) 예전처럼 처리한다."""
        prev = getattr(self, "_frz_prev", None)
        cur = sorted((b[0], int(b[2])) for b in blobs if not b[4] and not b[3])
        self._frz_prev = cur
        v = self.v or 0.0
        if prev is None or len(cur) < 2 or v < 0.4 or v * dt < 4.0 or cur != prev:
            if getattr(self, "_frz_t0", None) is not None:
                self._frz_t0 = None
            return False
        if getattr(self, "_frz_t0", None) is None:
            self._frz_t0 = self.prev_t
        if t - self._frz_t0 > self.FREEZE_MAX_MS:
            # 길게 멈춤(일시정지 등): 건너뛰기를 그만두고, 멈춘 마지막 프레임부터 이어서 예전처럼
            self.prev_t = max(self.prev_t, getattr(self, "_frz_last", self.prev_t))
            return False
        self._frz_last = t
        return True

    def _drop_static(self, blobs, t):
        """화면에 고정된 그림(SIDE TRACK 알람 상자, FAST/SLOW 글자 등)을 '가림 구역'으로 처리한다.
        - 다른 노트들은 분명히 내려오는데(2개 이상) 혼자 3프레임 연속 제자리인 덩어리 → 그 채널의 그 줄을 가림 구역으로 기억
          (제자리: 보이는 아랫면 ±1.5px·윗면 ±6px, 아랫면이 가려진 덩어리는 윗면 ±1.5px. 위아래 다 가려진 것은 판단 안 함)
        - 구역 안에 들어간 덩어리는 버리고, 구역에 걸친 덩어리는 걸친 쪽을 '가려짐'으로 바꾼다
          (노트가 알람 글자 뒤를 지나며 한 덩어리로 붙어도 아랫면이 멈춘 것처럼 보이지 않게)
        - 구역은 고정 그림이 다시 확인되지 않으면 0.5초 뒤 사라진다
        - 모든 덩어리가 멈춘 프레임(진짜 정지, 캡처가 거의 같은 화면을 준 경우)에는 새 구역을 만들지 않는다."""
        self._zclip = set()
        if not self.static_on:
            self.n_static = 0
            return blobs
        prev = self._sb
        H = self.g["occl_y"] - self.g["top"]
        cur, moving = [], 0
        for b in blobs:
            ch, tp, bt, ct, cb = b
            k, mv = 0, False
            if not (ct and cb):
                for pch, ptp, pbt, pct, pcb, pk in prev:
                    if pch != ch or pcb != cb or pct != ct:
                        continue
                    if cb:
                        same = abs(tp - ptp) <= 1.5
                    else:
                        same = abs(bt - pbt) <= 1.5 and (ct or abs(tp - ptp) <= 6)
                    if same:
                        k = max(k, pk + 1)
                    elif not cb and 2.0 < bt - pbt < 0.25 * H:
                        mv = True
            if mv and k == 0:
                moving += 1
            cur.append((ch, tp, bt, ct, cb, k))
        self._sb = cur
        zs = self._zones
        # 디맥엔 정지가 없다(일시정지는 창이 노트를 가림). 스크롤이 움직이는 중(최근 속도가 있음)이거나
        # 다른 덩어리가 내려오고 있으면, 3프레임 연속 제자리인 것은 화면 고정 그림이다.
        # (노트가 하나뿐일 때 SIDE TRACK 알람이 스크롤을 붙잡던 문제)
        scrolling = self.v is not None and self.v > 0.3 * (self._vref or self.v) and self.v > 0.05
        if moving >= 1 or scrolling:
            zmax = 0.3 * H
            for ch, tp, bt, ct, cb, k in cur:
                # 구역은 위아래가 다 보이는 짧은 덩어리로만 만든다 (위가 잘린 롱노트가 고정 그림과 붙은 덩어리 등으로
                # 레인 전체가 구역이 되지 않게)
                if k < 2 or ct or cb or bt - tp > zmax:
                    continue
                for z in zs.setdefault(ch, []):
                    if tp <= z[1] + 2 and bt >= z[0] - 2:
                        if max(z[1], bt) - min(z[0], tp) <= zmax:
                            z[0], z[1] = min(z[0], tp), max(z[1], bt)
                        z[2] = t
                        break
                else:
                    zs[ch].append([tp, bt, t])
        for ch in list(zs):
            zs[ch] = [z for z in zs[ch] if t - z[2] <= 500.0]
            if not zs[ch]:
                del zs[ch]
        if not zs:
            self.n_static = 0
            return blobs
        # 알람 상자는 불투명하고 글자가 굴러가는 애니메이션이 있다 → 글자 줄 단위가 아니라 상자 전체를 가림 구역으로:
        # 같은 레인에서 가까운 구역끼리 합치고(틈 ≤ 레인 폭 30%) 위아래로 여유(레인 폭 12%, 최소 4px)를 둔다.
        # (롱노트 아래 끝이 상자 윗변에 걸려 멈춘 것처럼 보이거나, 굴러가는 글자 조각이 노트와 엉키던 문제)
        pad, gap = max(4.0, 0.12 * self.lw), 0.3 * self.lw
        zuse = {}
        for ch, lst in zs.items():
            m = []
            for z0, z1, zt in sorted(lst):
                if m and z0 - m[-1][1] <= gap:
                    m[-1][1] = max(m[-1][1], z1)
                else:
                    m.append([z0, z1])
            zuse[ch] = [(a - pad, b + pad, 0) for a, b in m]
        out, n = [], 0
        for ch, tp, bt, ct, cb in blobs:
            drop, clip = False, False
            for z0, z1, zt in zuse.get(ch, ()):
                if tp >= z0 - 2 and bt <= z1 + 2:          # 구역 안 → 고정 그림 자체
                    drop = True
                    break
                if z0 - 2 <= bt <= z1 + 2 and tp < z0 - 2:  # 아랫면이 구역에 걸림 → 아래쪽이 가려진 노트
                    bt, cb, clip = z0 - 3, True, True
                elif z0 - 2 <= tp <= z1 + 2 and bt > z1 + 2:  # 윗면이 구역에 걸림 → 위쪽이 가려진 노트
                    tp, ct, clip = z1 + 3, True, True
                # 노트가 구역을 완전히 덮고 위아래로 삐져나옴(롱노트 몸통) → 그대로 둠
            if drop:
                n += 1
            else:
                out.append((ch, tp, bt, ct, cb))
                if clip:
                    self._zclip.add(out[-1])
        self.n_static = n
        return out

    def _detect_speed_change(self, t):
        """노트 속도 변화(변속) 감지 — 상태줄 표시용.
        최근 250ms 스크롤 직선의 속도가 기준과 6% 넘게 다른 상태가 200ms 넘게 이어지고 그동안 서로 비슷하면 한 번.
        서서히 바뀌는 경우: 기준이 마지막 변속 때보다 6% 넘게 움직이면 한 번.
        캡처 시각이 한두 프레임 튀어 잠깐 빨라졌다 돌아오는 것은 세지 않는다.
        1.5초 넘게 노트를 못 봤으면(곡 사이) 기준을 새로 잡는다."""
        f = self.scroll_fit(t, span=250.0, nmax=40, min_n=8)
        if f is None or not f[2]:
            return
        v = f[1]
        if self._vdet_t is None or t - self._vdet_t > 1500.0:
            self._vref = self._vanchor = v
            self._vc = []
        self._vdet_t = t
        if abs(v / self._vref - 1.0) > 0.06:
            self._vc.append((t, v))
            vs = [x[1] for x in self._vc]
            if max(vs) - min(vs) > 0.05 * v:
                self._vc = self._vc[-1:]          # 아직 자리 잡는 중: 새로 시작
            elif t - self._vc[0][0] >= 200.0:
                nv = float(np.median(vs))
                self.vchanges.append((t, self._vref, nv))
                self._vref = self._vanchor = nv
                self._vc = []
            return
        self._vc = []
        self._vref = 0.97 * self._vref + 0.03 * v
        if abs(self._vref / self._vanchor - 1.0) > 0.06:
            self.vchanges.append((t, self._vanchor, self._vref))
            self._vanchor = self._vref

    BLIND_MIN_OBS = 8       # 그 노트를 실제로 본 프레임 수

    def _blind_ok(self, e):
        """검증할 다음 관측이 없는 도달을 믿어도 되는지: 끊기기 전 스크롤이 일정했고(blind_fit), 노트를 충분히 봤고,
        그 노트가 화면 중간에서 사라진 게 아니라 가림선에 다 와서 안 보이게 된 것일 때.
        끊긴 순간의 아랫면이 가림선에서 (노트 두께 + 한 프레임에 내려오는 거리) 안이어야 함 — 시간 기준값을 따로 정하지 않음"""
        b = self._bfit
        if b is None or not b[3] or b[0] != self.last_obs_t or e[5].n < self.BLIND_MIN_OBS or len(self.hist) < 9:
            return False
        frame = (self.hist[-1][0] - self.hist[-9][0]) / 8.0
        bottom = self.g["judge_y"] + e[5].h / 2.0 - (e[1] - b[0]) * b[2]       # 끊긴 순간 노트 아랫면
        return bottom >= self.g["occl_y"] - self.head_h - b[2] * frame

    def _gap_time(self, e, t):
        """관측이 잠깐 끊긴 사이(노트가 모두 인디케이터 뒤로 지나갈 때 등) 도달한 노트인데, 다시 본 위치가 추정과 어긋났을 때:
        끊기기 직전 위치와 지금 본 위치를 이은 직선으로 다시 구한 도달 시각. 믿을 수 없으면 None (예전처럼 버림).
        조건: 노트를 충분히 봤고 가림선에 다 와서 안 보이게 됨(_blind_ok와 같음), 다시 본 위치와 추정의 차이가
        '속도 12%(blind_fit이 변속으로 보는 차이) + 한 프레임 거리(화면이 한 프레임 늦게 찍힌 것)' 안,
        끊기기 직전 관측도 직선에서 한 프레임 거리 안 (타격 효과를 노트로 잘못 이어 위치가 크게 튄 뒤에는 살리지 않음 —
        Eternalize 8B 123초: 125px 튄 채로 살리면 130ms 틀린 롱노트 4개가 생김)"""
        b = self._bfit
        if b is None or b[1] is None or e[5].n < self.BLIND_MIN_OBS or len(self.hist) < 9 or t <= b[0]:
            return None
        frame = (self.hist[-1][0] - self.hist[-9][0]) / 8.0
        last = next((h[1] for h in reversed(self.hist) if h[2] and h[0] <= b[0]), None)
        if last is None or abs(last - b[1]) > b[2] * frame:
            return None
        if abs(self.S - b[1] - b[2] * (t - b[0])) > b[2] * (0.12 * (t - b[0]) + frame):
            return None
        va = (self.S - b[1]) / (t - b[0])
        if va <= 0.05:
            return None
        ta = b[0] + (self.g["judge_y"] - e[5].p_center - b[1]) / va
        bottom = self.g["judge_y"] + e[5].h / 2.0 - (ta - b[0]) * va            # 끊긴 순간 노트 아랫면
        return ta if ta <= t and bottom >= self.g["occl_y"] - self.head_h - va * frame else None

    def blind_fit(self, t, span=350.0, nmax=64):
        """관측이 끊겼을 때 쓸 스크롤 직선 (S, v). 최근 span ms의 관측 S에 직선을 맞추되,
        디맥은 BPM이 바뀌는 마디에서 속도가 계단처럼 바뀌므로 두 직선으로 나눠 맞춰 보고
        기울기가 12% 넘게 다르고 확실히 더 잘 맞으면 바뀐 뒤 구간만 쓴다. 점이 부족하면 None.
        반환 (S, v, 믿을 만함): 쓴 점들이 직선에 잘 붙어 있으면(벗어남의 중앙값 2px 이하) 믿을 만함"""
        obs = [(a, b) for a, b, o in self.hist[-nmax:] if o and t - a <= span]
        n = len(obs)
        if n < 8:
            return None
        ts = np.array([o[0] for o in obs]) - t
        ss = np.array([o[1] for o in obs])

        def fit(x, y):
            k, c = _line(x, y)
            r = y - (k * x + c)
            return k, c, float((r * r).sum())

        k1, c1, e1 = fit(ts, ss)
        best = None
        for j in range(4, n - 7):
            if ts[-1] - ts[j] < 60.0:          # 바뀐 뒤 구간은 점 8개·60ms 이상 (몇 프레임 튄 것을 변속으로 보지 않게)
                break
            ka, ca, ea = fit(ts[:j], ss[:j])
            kb, cb, eb = fit(ts[j:], ss[j:])
            if best is None or ea + eb < best[0]:
                best = (ea + eb, j, ka, kb, cb)
        k, c, j0 = k1, c1, 0
        if best is not None:
            e2, j, ka, kb, cb = best
            if kb > 0.05 and abs(kb - ka) > 0.12 * max(ka, kb) and e2 < 0.5 * e1:
                k, c, j0 = kb, cb, j
        if k <= 0.05:
            return None
        good = ts[-1] - ts[j0] >= 60.0 and float(np.median(np.abs(ss[j0:] - (k * ts[j0:] + c)))) <= 2.0
        return float(c), float(k), good

    def scroll_fit(self, t, span=100.0, nmax=14, min_n=5):
        """최근 관측된 스크롤 위치들에 직선을 맞춰 지금(t) 위치와 속도를 구한다.
        한두 프레임이 늦게 찍히거나(게임/캡처 끊김) 위치가 몇 px 튀어도 예상이 흔들리지 않게,
        크게 벗어난 점은 빼고 다시 맞춘다. 반환 (S, v, ok) / 점이 부족하면 None.
        ok: 남은 점들이 직선에 3px 안으로 붙어 있음 (속도가 일정 = 예상을 믿어도 됨)."""
        obs = [(a, b) for a, b, o in self.hist[-nmax:] if o and t - a <= span]
        if len(obs) < min_n:
            return None
        ts = np.array([o[0] for o in obs]) - t
        ss = np.array([o[1] for o in obs])
        keep = np.ones(len(ts), bool)
        drop_max = max(2, len(ts) // 4)
        while True:
            k, c0 = _line(ts[keep], ss[keep])
            r = ss - (k * ts + c0)
            ra = np.where(keep, np.abs(r), -1.0)
            w = int(np.argmax(ra))
            if ra[w] <= 3.0:
                break
            if (~keep).sum() >= drop_max or keep.sum() <= 5:
                return float(c0), float(k), False
            keep[w] = False                       # 가장 크게 벗어난 점(늦게 찍힌 프레임 등)을 빼고 다시
        ok = k > 0.05
        return float(c0), float(k), bool(ok)

    def predictions(self, t, horizon=400.0):
        """아직 판정선에 닿지 않은 노트의 '예상' 도달 시각 [(nid, ch, t_pred, is_long, reliable)].
        키를 누르는 순간 바로 오차를 계산하기 위해 쓴다 (실제 도달 시 정확한 값으로 교체).
        reliable: 지금 화면의 노트들로 스크롤을 실제로 보고 있고, 최근 스크롤이 일정한 속도로 움직임."""
        v = self.v or 0.0
        if v <= 0.05:
            return []
        J = self.g["judge_y"]
        S = self.S
        rel = (self.last_obs_t is not None and t - self.last_obs_t <= 40.0
               and not self.pending and len(self.hist) >= 3 and all(o for _, _, o in self.hist[-3:]))
        f = self.scroll_fit(t)
        if f is not None:                      # 점이 부족하면(저fps) 예전 방식 그대로
            if f[2]:
                S, v = f[0], f[1]
            else:
                rel = False
        out = []
        for nt in self.notes:
            if nt.done or nt.anchor or nt.n < 3:
                continue
            dt = (J - nt.p_center - S) / v
            if -30.0 < dt < horizon:
                out.append((nt.nid, nt.ch, t + dt, nt.long, rel and nt.n >= 5))
        return out

    # 두께를 아직 못 잰 동안 쓰는 값: 일반 노트의 몇 배인지 (기본 노트 모양: 일반 31, 트리거 26, 사이드 22 px)
    WIDE_RATIO = {"T": 26 / 31.0, "S": 22 / 31.0}

    def _learn_wide(self, ch, h):
        q = self._wide_h[ch[0]]
        q.append(h)
        if len(q) > 400:
            del q[:-400]

    def head_of(self, ch):
        """롱노트 머리의 두께: 머리와 몸통이 붙어 있어 직접 못 재므로 같은 종류의 짧은 노트에서 잰 값"""
        if ch[0] not in self.WIDE_RATIO:
            return self.head_h
        q = self._wide_h[ch[0]]
        return float(np.median(q)) if len(q) >= 15 else self.head_h * self.WIDE_RATIO[ch[0]]

    def long_thr(self):
        """이 높이보다 크면 롱노트. 노트 두께를 충분히 재기 전에는 넉넉하게 (동그란·큰 노트를 롱노트로 오해하지 않게)"""
        if len(self._tap_h) >= 15:
            return 1.8 * self.head_h
        return 1.3 * self.lw

    def _register_new(self, blobs, t, force=False):
        lim = self.g["top"] + (self.g["occl_y"] - self.g["top"]) * 0.6
        for b in blobs:
            ch, tp, bt, ct, cb = b
            if cb:
                continue
            if not force and b in self._zclip:
                continue                 # 고정 그림(가림 구역)에 걸려 잘린 조각: 기존 노트 짝짓기에만 씀
            if not force and bt > lim:
                # 노트는 위에서 내려온다: 아래쪽에서 갑자기 나타난 것은 새 노트가 아님.
                # 위가 가려진 것(롱노트 몸통, 인디케이터 바로 아래)은 이미 알던 노트를 위치가 틀어져 못 이은 것일 수 있음 → R24
                if not ct or (self.nl >= 6 and self._rebind(ch, bt, t)):
                    continue
            hgt = bt - tp + 1
            is_long = hgt > self.long_thr()
            if self.nl >= 6 and is_long and not force and bt <= lim and self._rebind(ch, bt, t):
                continue
            h = self.head_of(ch) if is_long else hgt
            self.notes.append(Note(ch, bt - self.S, h, t, is_long))

    def _rebind(self, ch, y, t):
        """R24 롱노트 묶음 두 번 잡기 막기: 화면에 보여야 하는데(가림선 위) 이번 프레임에 안 보인 같은 레인 노트가 있으면,
        새로 만들지 않고 그 노트의 위치를 지금 본 아랫면으로 바로잡는다. (예전에는 새 노트로 또 등록해서 진짜 노트와 옛 위치의
        노트가 50~100ms 간격으로 둘 다 도달했다 — 트리거+레인 롱노트가 한꺼번에 내려올 때 묶음 전체)"""
        best = None
        for nt in self.notes:
            if nt.ch != ch or nt.done or nt.anchor or not nt.long or nt.n < 3 or nt.last_t == t:
                continue
            y0 = nt.p_bot + self.S
            if y0 < self.g["occl_y"] and (best is None or abs(y0 - y) < best[0]):
                best = (abs(y0 - y), nt)
        if best is not None:
            best[1].p_bot = y - self.S
            best[1].last_t = t
        return best is not None

    def _update_v(self):
        obs = [(t, s) for t, s, o in self.hist[-5:] if o]
        if len(obs) >= 3:
            ts = np.array([o[0] for o in obs])
            ss = np.array([o[1] for o in obs])
            if ts[-1] - ts[0] > 1e-3:
                v = _line(ts - ts[-1], ss)[0]
                if v >= -0.05:
                    self.v = max(0.0, v)

    def _bootstrap(self, blobs, t):
        """속도를 모르거나 놓쳤을 때: 직전 프레임 대비 같은 채널 아랫면 이동량으로 추정"""
        cur = [(ch, bt) for ch, tp, bt, ct, cb in blobs if not cb]
        if self._boot_prev is not None and 0 < t - self._boot_prev[0] < 100:
            pt, prev = self._boot_prev
            dt = t - pt
            ds = []
            for ch, bt in cur:
                for ch2, bt2 in prev:
                    if ch == ch2 and 0 < bt - bt2 < 0.25 * (self.g["occl_y"] - self.g["top"]):
                        ds.append((bt - bt2) / dt)
            if len(ds) >= 2:
                ds = np.array(ds)
                hist, edges = np.histogram(ds, bins=np.arange(0, ds.max() + 0.1, 0.05))
                k = hist.argmax()
                sel = ds[(ds >= edges[k] - 0.05) & (ds <= edges[k + 1] + 0.05)]
                if len(sel) >= 2:
                    self.v = float(np.median(sel))
                    self._lost = 0

    @property
    def speed(self):
        return self.v


DEFAULT_COLORS = {
    "v_min": 140,          # 밝기 기준
    "sat_min": 120,
    "trig_h": [0, 13],     # 트리거(붉은 주황) 색상 범위 (OpenCV H: 0~180)
    "side_h": [80, 97],    # 사이드 트랙(하늘색)
    "wide_frac": 0.2,      # 반폭에서 이 비율 이상이면 트리거/사이드로 인정 (가려져도 OK)
    "lane_frac": 0.45,     # 레인 안쪽 샘플 중 이 비율 이상 밝으면 노트 (동그라미·아이콘 모양도 잡히게)
    "gap_frac": 0.35,      # 속 빈 테두리 노트의 위·아래 테두리 사이를 메울 최대 길이 (레인 폭 비율)
    "max_blind_ms": 120,   # 스크롤 관측이 이만큼 끊기면 신뢰도 낮음
    "note_ttl_ms": 3000,
}


# v0.6.2: 자동 판별을 되살림 (곡 초반에만 쓰고, 정해지면 끔)
class LaneFinder:
    """화면에 내려오는 노트로 버튼(4/5/6레인)을 알아낸다 (자동 판별).
    레인 한가운데에 있고, 폭이 레인에 맞고, 실제로 아래로 움직이는 덩어리만 센다 → 선곡·로딩·결과 화면 그림에 속지 않음
    (예전에는 한 줄 한 줄의 폭만 세서, 로딩 그림을 6레인으로 잘못 정하고 곡 초반까지 그대로 갔음).
    노트가 화면 위에 나타나자마자 세므로 판정선에 닿기 전에 정해지고, 정한 뒤에도 가끔 봐서 틀렸으면 바로잡는다."""
    NEED = 6                # 내려오는 노트를 이만큼 보면 정함 (한 화면에 노트 여러 개면 그만큼 빨리)
    KEEP = 1500.0           # 최근 이만큼(ms)만 봄
    INSET = 0.0205          # 레인은 기어 양끝에서 폭의 약 2%씩 안쪽에 있음 (실제 화면에서 잰 값: 500px 기어에 80px x 6레인)
    AGREE = 0.7             # 움직인 덩어리 중 그 레인 수에 맞는 비율

    def __init__(self, geom: dict, colors: dict):
        self.g, self.c = geom, colors
        self.W = (geom["x1"] - geom["x0"]) / 2.0            # 가로는 한 칸 건너 읽음 (부하 절반)
        self.reset()

    def reset(self):
        self.obs, self.prev, self.count = [], None, 0

    def fit(self, x, w):
        """왼쪽 x, 폭 w인 노트가 맞는 레인 수 (없으면 0). 폭과 자리를 같이 보면 4/5/6레인이 겹치지 않는다"""
        c = x + w / 2.0 - self.INSET * self.W
        for n in (4, 5, 6):
            lw = (1.0 - 2.0 * self.INSET) * self.W / n
            if 0.75 * lw <= w <= 1.04 * lw and abs(c / lw - int(c / lw) - 0.5) < 0.06:
                return n
        return 0

    @staticmethod
    def _boxes(m, lo, hi):
        n, _, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=4)
        st = st[1:n]
        return st[(st[:, 2] >= lo) & (st[:, 2] <= hi) & (st[:, 3] >= 2)][:, :4].tolist()

    def feed(self, frame, t, every=12.0):
        """every: 앞서 본 화면과 이만큼(ms) 떨어진 화면만 봄. 반환: 정해진 레인 수 또는 None (본 화면이 아니어도 None)"""
        if self.prev is not None and 0 <= t - self.prev[0] < every:
            return None
        top, occ = int(self.g["top"]), int(self.g["occl_y"])
        x0, x1 = int(self.g["x0"]), int(self.g["x1"])
        hsv = cv2.cvtColor(np.ascontiguousarray(frame[top:occ:3, x0:x1:2]), cv2.COLOR_BGR2HSV)
        H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        c = self.c
        colored = S >= c["sat_min"]
        m = (V >= c["v_min"]) & ~(colored & (((H >= c["trig_h"][0]) & (H <= c["trig_h"][1]))
                                            | ((H >= c["side_h"][0]) & (H <= c["side_h"][1]))))
        if self.g.get("mask"):
            a, b = self.g["mask"]
            ra, rb = max(0, int((a - top) // 3)), max(0, int((b - top) // 3) + 1)
            m[ra:rb] = False
        last = m.shape[0] - 1
        cur = (t, self._boxes(m, self.W / 8.2, self.W / 3.8))
        old, self.prev = self.prev, cur
        if old is None or not 0 < t - old[0] < 200.0:
            return None
        far = 4.0 * (t - old[0]) / 3.0 + 1.0                # 노트가 그동안 내려올 수 있는 가장 먼 줄 수

        def fell(b, olds):
            x, y, w, h = b
            for px, py, pw, ph in olds:
                if abs(px - x) <= 2 and abs(pw - w) <= 2:
                    d = (y + h) - (py + ph) if y + h <= last else y - py     # 아랫면이 가려졌으면 윗면으로
                    if 1 <= d <= far:
                        return True
            return False
        for b in cur[1]:
            if fell(b, old[1]):
                self.obs.append((t, self.fit(b[0], b[2])))
        while self.obs and t - self.obs[0][0] > self.KEEP:
            self.obs.pop(0)
        k = [0] * 7
        for _, n in self.obs:
            k[n] += 1
        best = max((4, 5, 6), key=lambda n: k[n])
        self.count = k[best]
        if k[best] < self.NEED or k[best] < self.AGREE * len(self.obs):
            return None
        return best


class FastSlowText:
    """게임이 띄우는 FAST(왼쪽)/SLOW(오른쪽) 노란 글자가 '새로 나타나는 순간'을 잡는다.
    (영점 추천에서 방향을 고르는 데만 쓴다. 영점을 자동으로 바꾸지 않음)
    글자 자리는 게임에서 완전히 고정이라 그 작은 칸 두 개만 본다. 색이 아니라 글자 모양과 닮은 정도로 확인하므로
    지나가는 노란 노트를 글자로 착각하지 않는다. 글자는 나타날 때 가장 밝고 0.6초쯤에 걸쳐 어두워지므로,
    밝기가 다시 뛰어오르는 순간이 새 글자다."""

    REF_W = 500.48                                  # 모양을 잰 화면의 기어 폭(px)
    # 기어 왼쪽 끝·판정선에서 글자 왼쪽 위 모서리까지 (기어 폭에 대한 비율)
    POS = {"fast": (0.13307, 1.00004), "slow": (0.75847, 1.00004)}
    SHAPE = {"fast": ((15, 47),
        "eNpt0u9LIkEYB/Bx81QkhOuFP0J8cUjcqxCJ600scYQQRBkcUiBLiUmn0otDzJNeREQvjhDbIkS4jII9uMQOAjlk3Z19Zly7+6tu"
        "ZnfvwKPvmxme57MzD7vrL5UKLLncxgZC6PXeXiaD7LjW17NZXpWk7e0dJ6HfwGOM2nmEfBLodBSx9JqiDjBW1WwMAP9L6JlSCkBp"
        "u4DQGwljGEctriiazX2EsOOchCnIH53rkdTpdoGWvQgJcwCVFEILC1NWR/7eveQr56W/vNPp5kyzLLLB54hRibHHBDTBgyN6f+B1"
        "ezysFcd4N/qlPbhg9Wk+8MH8S/w+nV5dnUHuuK7uvtpsDwbMeAF0fHy8tDTJZykQTKlJF4VgncCsayZDqch84v3NDRiqmhYcLjtc"
        "18bPhC661+pAwsiTMYjIRpsKFL+yG7T02wmua7eVCIsfKZhdYoJpGI139gjBeYzP0v/zTy7+BvwYj/k3oIzXbC6EAJ9tTXDzl5y3"
        "Wsvm6LCYTCYS1y3yYzr+s7/sCexQnE/y7tXjw5XFh6q8ZXNNO/QLLKkWJaKoqsVitQok7+Pd5uNDk6+Rfr/2gW9WTp6ewvYIqV5v"
        "v3B6OlSxfnTktmqN5uW5xZXb2grfVE++XQcc3rrYj8bKvSG++2z/b6jWOK/z9Q+43/L5"),
             "slow": ((15, 55),
        "eNo9ku9LU1EYx8+u83pdM8TMCkXBxCxCQyFxLhuiIYg2S+a0kNQYMnOKhNabZTVGDEssGDpzbiOhYPoi13RX7cXV7u7Ofc7x/kmd"
        "49DnzfPwfZ4Pz49zEGpt9XhGR8tRY9vExDWUN0vl+PjUlMtVhMSm2dmm61xzOnt7uW/omJ6utHoJqCrAxtIDv6rZzDxR6Pibwxh0"
        "DPJsYZsBu6+5msVE5T5wgMHy1EuImmZYv92Psa2QJxy9GOuYUF2X5bY6CrsbTJR0TGkRC9IHkDYl9+UUQlX1VUL7B4B7rJvpyomS"
        "StXWInFwEOvrjekMQJlJGiBEB4e5oIpCOIAS+3ICoQIzusDQTU1L+SSBbdhp0PW1YEaHcnPxAADVHWahxjgN96B4XIOIq0JCyP4e"
        "oJlh1mGsu8vyp/mVpEZfCGin1Bzc+XF8vHineATIkIiexzGOxZxOE8cIxyzDgN2X8ths0qD2EGXYXHDn5c/jxVFphJChQiRUh8ME"
        "CIm02Pz5bhYv0P6SPObdJLS1h9BAxf6/ybueoCbXhYBcFZBJcLw7JYRGvpxjVi/O9Vvy2Nwm03oMEvCq6qSlLkjhVQigRMhnS5NJ"
        "ADvDWhhm7s5pwRtnunCIFUUUj440hdJbQtEjQk+Mre/o3HxJfIGJ3blc8O0ZVYGxEkXo25GmAXCMXdPYcrHUR/lzg1SXzsYitkWM"
        "vVaxWCqLx9VsqL3ivnebQl81QuMBSjIZVlxCdELHqlgky8vLMzOqEnthZ5jf7/G43Z3xXC4cXljY3tZyfexp6gPUyCzx9uyD0TG+"
        "t8+nKJoWjdYgm+8Ps8PD9VUkzc8rCkAq1fWQD2vuSKXmHvNo5eve3m3+AaVnq0pWXnuCUK0vGk8kYonVN0gonYwpQH5/uizyYrFj"
        "PTLHR0NdKxvRBh78B8DTQig=")}
    LIKE = 0.9                                      # 글자가 있으면 0.99~1.0, 없으면 0.4 아래 (영상 실측)
    RISE = 0.2                                      # 새 글자 밝기 0.9~1.2, 0.1초 뒤 0.75쯤

    def __init__(self, geom: dict, pos: dict | None = None):
        import base64
        import zlib
        self.geom = geom
        x0, W, J = geom["x0"], geom["x1"] - geom["x0"], geom["judge_y"]
        k = W / self.REF_W
        self.box, self.tpl = {}, {}
        for kind, ((h, w), b) in self.SHAPE.items():
            a = np.frombuffer(zlib.decompress(base64.b64decode(b)), np.uint8).reshape(h, w).astype(np.float32)
            if abs(k - 1.0) > 0.01:
                a = cv2.resize(a, (max(8, round(w * k)), max(5, round(h * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
            px, py = (pos or {}).get(kind) or self.POS[kind]
            self.box[kind] = (int(round(x0 + px * W)), int(round(J - py * W)), a.shape[1], a.shape[0])
            t = a - a.mean()
            self.tpl[kind] = (a, t, float((t * t).sum()))
        self.last = {"fast": (0.0, -1e9), "slow": (0.0, -1e9)}      # (밝기, 시각) 마지막으로 글자가 보였을 때

    @staticmethod
    def yellow(img):
        """노란 정도 (초록·빨강 중 작은 값 - 파랑)"""
        q = img.astype(np.float32)
        return np.minimum(q[..., 1], q[..., 2]) - q[..., 0]

    def feed(self, frame, t):
        out = []
        for kind, (x, y, w, h) in self.box.items():
            a = frame[y:y + h, x:x + w] if y >= 0 and x >= 0 else frame[:0]
            if a.shape[:2] != (h, w):
                continue
            _, tp, ss = self.tpl[kind]
            v = self.yellow(a)
            v -= v.mean()
            cov = float((v * tp).sum())
            if cov < 0.05 * ss or cov < self.LIKE * (float((v * v).sum()) * ss) ** 0.5:
                continue
            amp = cov / ss
            pa, pt = self.last[kind]
            if amp > 0.7 and (amp - pa > self.RISE or t - pt > 700.0):
                out.append((kind, t))
            self.last[kind] = (amp, t)
        return out


class FastSlowFinder:
    """게임 글자 자리 찾기. 100% 아닌 노트가 있었는데 글자를 하나도 못 읽은 다음 곡에서 한 번만 돈다.
    치는 중에는 0.12초마다 화면을 한 장 복사해 두고(최근 8장), 범위 밖으로 친 순간의 그림만 남긴다.
    모양 찾기 계산은 곡이 끝난 뒤에 한 장씩."""
    RING, MAX, NEED = 8, 24, 3

    def __init__(self, geom):
        self.geom, self.ref = geom, FastSlowText(geom)
        self.ring, self.keep, self.got, self.looked = [], [], {"fast": [], "slow": []}, 0

    def feed(self, frame, t):
        if len(self.keep) < self.MAX and (not self.ring or t - self.ring[-1][0] >= 120.0):
            self.ring = self.ring[1 - self.RING:] + [(t, frame[:int(self.geom["judge_y"] * 0.9)].copy())]

    def pick(self, t):
        """t = 범위 밖으로 누른 시각: 글자가 가장 밝을 0.1초 뒤에 가까운 그림을 남긴다"""
        if self.ring and len(self.keep) < self.MAX:
            b = min(self.ring, key=lambda r: abs(r[0] - t - 100.0))
            if abs(b[0] - t - 100.0) < 150.0 and all(b[0] != k[0] for k in self.keep):
                self.keep.append(b)

    def step(self):
        """그림 한 장 살펴보기 (곡이 끝난 뒤). 다 보면 False"""
        if not self.keep:
            return False
        v = FastSlowText.yellow(self.keep.pop()[1])
        self.looked += 1
        for kind, (a, tp, ss) in self.ref.tpl.items():
            _, best, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(v, a, cv2.TM_CCOEFF_NORMED))
            p = v[y:y + a.shape[0], x:x + a.shape[1]]
            if best > FastSlowText.LIKE and float(((p - p.mean()) * tp).sum()) > 0.3 * ss:
                self.got[kind].append((x, y))
        return True

    def result(self):
        """찾은 자리 {"fast": [x, y], "slow": [x, y]} (비율) / False = 글자가 안 뜨는 설정인 듯 / None = 아직 모자람"""
        g = self.geom
        W, res = g["x1"] - g["x0"], {}
        for kind, L in self.got.items():
            p = max(set(L), key=L.count) if L else None
            if p is not None and L.count(p) >= self.NEED:          # 자리가 고정이라 진짜 글자는 늘 같은 곳
                res[kind] = [(p[0] - g["x0"]) / W, (g["judge_y"] - p[1]) / W]
        if not res:
            return False if self.looked >= self.MAX and not any(self.got.values()) else None
        k0 = next(iter(res))
        for kind, p0 in FastSlowText.POS.items():                  # 한쪽만 찾았으면 다른 쪽도 같은 만큼 옮긴 곳
            if kind not in res:
                res[kind] = [p0[i] + res[k0][i] - FastSlowText.POS[k0][i] for i in (0, 1)]
        return res


class JudgeLineWatch:
    """기어의 판정선이 화면에서 사라지면 곡이 끝난 것으로 본다 (결과 화면·선택 화면에는 판정선이 없음).

    - 판정선 모양: 곡이 시작될 때(첫 확실한 도달 직전 0.5~2초, 기어는 보이고 이펙트는 거의 없을 때) 판정선 줄을 기억한다.
      기어 스킨마다 색이 달라도 되게 색을 고정하지 않는다.
    - 판정 이펙트·롱노트가 판정선을 자주 가리므로, '1.2초 넘게 한 번도 안 보이고, 그동안 판정선 쪽으로 이어지는 노트(아래가
      가려진 덩어리)도 없을 때'만 곡 끝.
    - 안전장치: 그 곡에서 판정선이 충분히 자주 보였을 때만 곡 끝을 낸다 (모양을 잘못 기억했으면 아무것도 안 함).
    feed() 반환: "end"(곡 끝) / "start"(판정선이 다시 보임) / None
    """

    def __init__(self, geom: dict, ncol: int = 64):
        x0, x1 = geom["x0"], geom["x1"]
        self.xs = np.linspace(x0 + 2, x1 - 2, ncol).astype(int)
        self.y = int(round(geom["judge_y"]))
        self.buf = []            # (t, band) 최근 2.5초
        self.tmpl = None
        self.last_seen = None
        self.seen_n = 0
        self.samp_n = 0
        self.playing = False
        self.ended = False
        self.last_cover = None
        self.first_arr = None
        self.last_arr = None
        self._tops = []          # 최근 몇 프레임의 '아래가 가려진 덩어리' 윗끝 {레인: [y]}
        self._gated = []         # '곡 끝' 상태에서 버려진 확실한 도달 시각 (다시 시작 감지용)
        self.start_kind = None   # 마지막 '다시 시작'의 근거: "judge"(판정선 보임) / "reopen"(도달이 꾸준히 나옴)

    def _band(self, frame):
        y0 = max(0, self.y - 2)
        return frame[y0:self.y + 3].take(self.xs, axis=1).astype(np.float32)

    def visible(self, band):
        if self.tmpl is None or band.shape != self.tmpl.shape:
            return False
        d = np.abs(band - self.tmpl).mean(axis=(0, 2))
        return float((d < 40).mean()) > 0.45

    def cover_from(self, blobs, t):
        """판정선 쪽으로 이어지는 '진짜 노트'가 있는지.
        아래가 가려진 덩어리 중 윗끝이 내려오고 있는 것(롱노트 몸통)만 센다.
        위아래가 다 잘린 덩어리(레인을 꽉 채운 롱노트)는 마지막 도달 4초 안에서만 센다.
        (곡 끝 효과·결과 화면 그림처럼 제자리에 있는 덩어리 때문에 곡 끝을 못 잡던 문제)"""
        cur, res = {}, False
        for b in blobs:
            ch, tp, bt, ct, cb = b[:5]
            if not cb:
                continue
            if ct:
                if self.last_arr is not None and t - self.last_arr < 4000.0:
                    res = True
                continue
            cur.setdefault(ch, []).append(tp)
            for old in self._tops:
                if any(1.5 < tp - y < 120 for y in old.get(ch, ())):
                    res = True
                    break
        self._tops.append(cur)
        if len(self._tops) > 6:
            self._tops.pop(0)
        return res

    REOPEN_N = 10          # '곡 끝' 상태에서 확실한 도달이 이만큼
    REOPEN_SPAN = 1500.0   # 이 시간(ms) 넘게 이어지면 곡이 다시 시작된 것으로 봄
    REOPEN_WIN = 3000.0

    def _regrab(self, t, vis):
        """곡 중 판정선이 잘 안 보이면(노트·이펙트가 많은 순간에 모양을 기억한 경우) 2.5초마다
        최근 2.5초 화면의 중앙값으로 모양을 다시 만들어 보고, 그게 최근 화면과 더 잘 맞을 때만 바꾼다.
        (곡 끝을 못 잡던 문제: 안전장치 '판정선이 15% 넘게 보여야 곡 끝'에 막힘)"""
        self._w_n = getattr(self, "_w_n", 0) + 1
        self._w_seen = getattr(self, "_w_seen", 0) + vis
        if t - getattr(self, "_w_t", -1e18) < 2500.0:
            return
        r = self._w_seen / max(1, self._w_n)
        self._w_t, self._w_n, self._w_seen = t, 0, 0
        if r >= 0.3 or len(self.buf) < 60:
            return
        bands = np.stack([b for _, b in self.buf])
        cand = np.median(bands, axis=0)

        def score(tm):
            d = np.abs(bands - tm[None]).mean(axis=(1, 3))
            return int(((d < 40).mean(axis=1) > 0.45).sum())
        if self.tmpl is None or score(cand) > score(self.tmpl) * 1.5 + 5:
            self.tmpl = cand
            self.seen_n = self.samp_n = 0

    def reopen(self):
        """'곡 끝' 상태를 바깥에서 푼다: 버려진 확실한 도달이 그 레인 키 입력과 박자 맞게 겹침 = 곡을 치고 있음
        (기억한 판정선 모양이 새 곡 화면과 안 맞아 곡 시작을 못 잡던 문제). 판정선 모양은 다음 도달 때 새로 기억"""
        if not self.ended:
            return False
        self.ended = False
        self.playing = False
        self._gated = []
        return True

    def feed(self, frame, t, arrived: bool, covered: bool, gated: int = 0):
        """arrived: 이번 프레임에 확실한 도달이 있었음 / covered: 판정선 쪽으로 이어지는 노트가 보임
        gated: '곡 끝' 상태라서 버려진 이번 프레임의 확실한 도달 수"""
        try:
            band = self._band(frame)
        except Exception:
            return None
        self.buf.append((t, band))
        while self.buf and t - self.buf[0][0] > 2500.0:
            self.buf.pop(0)
        if covered:
            self.last_cover = t
        if arrived:
            self.last_arr = t
        ev = None
        if arrived and not self.playing:
            # 곡 시작: 첫 도달 0.5~2초 전 판정선 줄의 중앙값을 판정선 모양으로
            old = [b for tt, b in self.buf if 500.0 <= t - tt <= 2000.0]
            if len(old) >= 5:
                self.tmpl = np.median(np.stack(old), axis=0)
            self.playing, self.ended = True, False
            self.seen_n = self.samp_n = 0
            self.last_seen = t
        vis = self.visible(band)
        if vis:
            self.last_seen = t
            if self.ended:
                self.ended = False
                self._gated = []
                self.start_kind = "judge"
                ev = "start"
        elif self.ended and gated:
            # 기억한 판정선 모양이 안 보여도(다른 버튼 수·기어, 선곡 화면 그림을 잘못 기억한 경우) 확실한 도달이
            # 1.5초 넘게 꾸준히 나오면 곡이 시작된 것: 다시 받고, 판정선 모양은 다음 도달 때 이 곡 기준으로 새로 기억
            self._gated.append(t)
            while self._gated and t - self._gated[0] > self.REOPEN_WIN:
                self._gated.pop(0)
            if len(self._gated) >= self.REOPEN_N and t - self._gated[0] >= self.REOPEN_SPAN:
                self.ended = False
                self.playing = False
                self._gated = []
                self.start_kind = "reopen"
                ev = "start"
        if self.playing:
            self.samp_n += 1
            self.seen_n += vis
            self._regrab(t, vis)
            if arrived:
                self.last_seen = max(self.last_seen or t, t - 300.0)
            quiet = t - (self.last_seen or t)
            cov = self.last_cover is not None and t - self.last_cover < 1200.0
            if quiet > 1200.0 and not cov and self.samp_n > 200 and self.seen_n > 0.15 * self.samp_n:
                self.playing, self.ended = False, True
                ev = "end"
        return ev
