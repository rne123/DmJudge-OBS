"""키 입력 ↔ 노트 도달 매칭, 통계, 추천 판정값 계산 (플랫폼 독립)."""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np


class Matcher:
    """채널별로 '눌린 시각'과 '노트 중앙이 판정선 정중앙에 닿은 시각'을 짝짓는다.

    e = t_press - t_arrival  (ms, 화면 기준. 음수 = 빨리 침)
    도달 이벤트는 실시간으로 들어오므로, t_arrival + window 가 지난 뒤에 확정한다.
    """

    def __init__(self, window_ms=100.0, chatter_ms=25.0, early_ms=None):
        self.W = window_ms                  # 늦게 친 쪽 최대 거리
        self.WE = window_ms if early_ms is None else early_ms   # 일찍 친 쪽 최대 거리 (게임은 빠른 쪽을 더 넓게 받음)
        # 짝짓기 중심: 화면 도달 시각 + center (= 실제 판정 중심).
        # 판정 타이밍을 +N 으로 올리면 보이지 않는 판정선이 N ms 위에 있으므로 center = -(N + 보정값)
        self.center = 0.0
        self.fast_win = 42.0
        self.fs = 42.0                      # FAST/SLOW 범위 (판정 기준 ±ms)
        self.events = []                    # ("fast"/"slow", ch, 발생 시각, 오차)
        self.chatter_ms = chatter_ms
        self.presses = defaultdict(list)    # ch -> [t, used, chatter]
        self.arrivals = defaultdict(list)   # ch -> [t, conf, long]
        self.hits = []                      # (t_arr, ch, e, conf)
        self.missed = defaultdict(int)
        self.phantom = 0                    # 가짜 도달(전환 화면 등)로 걸러낸 수
        self._ph_t = []                     # 가짜 묶음이 나온 시각
        self.ghost = defaultdict(int)
        self.chatter = defaultdict(int)     # key_id -> 횟수
        self._last_up = {}
        self._any_press = deque(maxlen=64)  # 레인 상관없이 최근 누른 시각 (아무것도 안 누른 구간의 '놓침'은 세지 않음)
        self._held = {}                     # ch -> 지금 누르고 있는 키를 누른 시각
        self._holds = defaultdict(lambda: deque(maxlen=16))   # ch -> 최근 (누름, 뗌)
        self.body_drop = 0                  # 누르고 있는 롱노트 몸통을 새 노트로 잘못 잡은 것 (버림)

    def on_key(self, key_id, is_down, t, ch):
        if is_down:
            ch_ = ch
            lu = self._last_up.get(key_id)
            chat = lu is not None and (t - lu) < self.chatter_ms
            if chat:
                self.chatter[key_id] += 1
            if ch_ is not None:
                self.presses[ch_].append([t, False, chat])
                self._any_press.append(t)
                self._held[ch_] = t
        else:
            self._last_up[key_id] = t
            if ch is not None:
                d = self._held.pop(ch, None)
                if d is not None:
                    self._holds[ch].append((d, t))

    def held_since(self, ch, t, pre):
        """ch 키를 t - pre 이전부터 t까지 계속 누르고 있었는지"""
        d = self._held.get(ch)
        if d is not None and d <= t - pre:
            return True
        return any(a <= t - pre and b >= t for a, b in self._holds.get(ch, ()))

    # 8B: 사이드(TL/TR) 롱노트의 주황 몸통은 그쪽 절반 레인을 덮는다. 몸통 아래에서 생기는 가짜 노트 판별용
    COVER = {"L1": "TL", "L2": "TL", "L3": "TL", "L4": "TR", "L5": "TR", "L6": "TR"}
    HOLD_PRE = 120.0
    old_track = False        # 인식 세대 1의 기록을 다시 읽을 때만 True (아래 UNDER_MS 규칙). 겹친 트리거를 레인 노트로 읽지 않게 된(R23) 뒤로는
                             # 몸통 아래 짝이 진짜라서, 이 규칙을 쓰면 진짜 SLOW가 숨겨짐 (엘레리논 8B: 게임 글자 42개 중 설명 33 → 39)
    UNDER_MS = 125.0 / 3.0   # 몸통 아래 짝을 의심하는 거리 = 노멀 100% 범위. 사용자가 FAST/SLOW 범위를 좁혀도 따라 좁아지지 않게

    PHANTOM_MS = 25.0      # 같은 레인에 이보다 가깝게 붙은 도달은 노트가 아님 (실제 채보 최소 간격은 40ms 이상)
    PHANTOM_SPAN = 300.0
    CONFIRM_MS = 80.0      # coach.RESCUE_KEY_MS와 같게: 확신 낮은 노트를 키로 확인하는 거리

    def on_arrival(self, ch, t, conf, is_long, nid=None):
        arr = self.arrivals[ch]
        # 같은 레인 키를 이 노트 도달 전부터 계속 누르고 있으면, 이 '노트'는 그 키로 누르고 있는 롱노트의 몸통을
        # 새 노트로 잘못 잡은 것 (새 노트는 키를 다시 눌러야만 칠 수 있으므로 진짜 노트일 수 없음).
        # 8B 사이드 롱노트에서 0.15초마다 가짜 노트가 생겨 '놓침'이 늘고 다른 입력을 가로채던 문제
        # 단, 그 누름이 아직 어느 노트에도 안 쓰였고 판정 창 안이면 롱노트를 잡은 키가 아니라 이 노트를 일찍 친 것
        # (120ms 넘게 일찍 치고 누르고 있으면 진짜 노트가 통째로 사라지던 문제). 롱노트로 보이는 것은 몸통일 때가 많아 그대로 버림
        if conf > 0 and self.held_since(ch, t, self.HOLD_PRE) and (is_long or not any(
                not p[1] and self.HOLD_PRE <= t - p[0] and t + self.center - p[0] <= self.WE for p in self.presses.get(ch, ()))):
            self.body_drop += 1
            arr.append([t, -1.0, is_long, False, nid, False])
            return
        cv = self.COVER.get(ch)
        under = self.old_track and cv is not None and self.held_since(cv, t, self.HOLD_PRE)
        # 롱노트끼리 25ms 안에 겹친 것: 롱노트 머리를 두 번 잡은 것 → 뒤의 것만 버림
        # (전환 화면 번쩍임으로 보고 앞뒤 0.3초 모든 레인을 지우면, 8B 전 레인 롱노트 동치가 통째로 사라짐)
        if any(abs(a[0] - t) < self.PHANTOM_MS and a[1] >= 0 and (is_long or a[2]) for a in arr[-6:]) \
                and not any(abs(pt - t) < self.PHANTOM_SPAN for pt in self._ph_t[-8:]):
            arr.append([t, -1.0, is_long, False, nid, under])
            return
        # 곡 시작·전환 화면의 번쩍임/와이프는 같은 레인에 몇 ms 간격으로 '도달'을 줄줄이 만든다
        # → 서로 붙어 있는 것끼리 전부 가짜로 표시 (짝짓기·놓침 집계에서 빠짐).
        # 그런 묶음이 나온 앞뒤 PHANTOM_SPAN ms 안의 다른 레인 도달도 같은 화면 효과로 보고 뺀다.
        fake = any(abs(pt - t) < self.PHANTOM_SPAN for pt in self._ph_t[-8:])
        for a in arr[-6:]:
            if abs(a[0] - t) < self.PHANTOM_MS:
                a[1] = -1.0
                fake = True
                self._ph_t.append(t)
        if fake:
            sp = self.PHANTOM_SPAN
            for lst in self.arrivals.values():
                for a in lst[-12:]:
                    if a[1] >= 0 and abs(a[0] - t) < sp:
                        a[1] = -1.0
                        self.phantom += 1
            self.phantom += 1
            conf = -1.0
        arr.append([t, conf, is_long, False, nid, under])   # [3] = 안 씀, [4] = 노트 번호, [5] = 사이드 롱노트 몸통 아래

    def resolve(self, now):
        """now 시각까지 확정할 수 있는 노트를 확정한다.
        - 입력이 있으면: 창 안에서 먼저 누른 입력으로 바로 확정
        - 창이 끝날 때까지 입력이 없으면: 8B 사이드↔트리거가 바뀐 것인지 보고, 아니면 놓침
        """
        W = self.W
        WE = self.WE
        fs = self.fs
        c = self.center
        for ch in list(self.arrivals.keys()):
            arr = self.arrivals[ch]
            prs = self.presses.get(ch, [])
            done = 0
            for i, a in enumerate(arr):
                ta, conf = a[0], a[1]
                if conf < 0:                     # 가짜 도달: 버림
                    done = i + 1
                    continue
                tc = ta + c                      # 이 노트의 판정 중심 시각
                best = None
                for p in prs:
                    if p[1] or p[0] > now or p[0] - tc > W or tc - p[0] > WE:
                        continue
                    d = abs(p[0] - tc)
                    # 다음 노트에 더 가까운 입력은 이 노트 것이 아님
                    if any(b[1] >= 0 and abs(p[0] - (b[0] + c)) < d for b in arr[i + 1:i + 4]):
                        continue
                    # 게임처럼 '창 안에서 먼저 누른 입력'이 이 노트의 판정 (더 가까운 나중 입력이 아니라)
                    if best is None or p[0] < best[0]:
                        best = p
                if best is not None:
                    dd = best[0] - tc
                    # 화면만으로는 확신이 낮던 노트라도 같은 레인 키를 바로 그때 눌렀으면 진짜 노트 (화면 + 키, 두 증거)
                    if 0.0 < conf < 1.0 and abs(dd) <= self.CONFIRM_MS:
                        conf = 1.0
                    # 사이드 롱노트 몸통 아래 노트가 범위 밖으로 짝지어지면: 몸통 그림을 노트로 잘못 잡아 다른 입력을
                    # 가져온 경우가 대부분(8B 실측 12개 중 11개) → FAST/SLOW 표시·통계에서 뺀다
                    if len(a) > 5 and a[5] and abs(dd) > max(fs, self.UNDER_MS):
                        conf = min(conf, 0.3)
                    # 먼저 누른 입력이 정해졌으면 더 기다릴 것 없이 바로 확정
                    best[1] = True
                    self.hits.append((ta, ch, best[0] - ta, conf, a[4]))
                    if conf >= 1.0:
                        if dd < -fs:
                            self.events.append(("fast", ch, now, dd, a[4]))
                        elif dd > fs:
                            self.events.append(("slow", ch, now, dd, a[4]))
                    done = i + 1
                    continue
                if now >= tc + W:
                    sw = self._swap_press(ch, tc, now)
                    if sw == "wait":
                        break
                    if sw is not None:
                        ach, p = sw
                        p[1] = True
                        dd = p[0] - tc
                        self.hits.append((ta, ach, p[0] - ta, conf, a[4]))
                        if conf >= 1.0:
                            if dd < -fs:
                                self.events.append(("fast", ach, now, dd, a[4]))
                            elif dd > fs:
                                self.events.append(("slow", ach, now, dd, a[4]))
                        done = i + 1
                        continue
                    # 앞뒤로 키를 하나도 안 누르던 구간(곡 시작 전 화면, 데모 재생 등)은 놓침으로 안 셈
                    if conf >= 1.0 and not (len(a) > 5 and a[5]) and any(abs(p - ta) < 1500.0 for p in self._any_press):
                        self.missed[ch] += 1
                    done = i + 1
                    continue
                break
            if done:
                del arr[:done]
            # 오래된 입력 정리
            keep = []
            for p in prs:
                if now - p[0] > 3 * max(W, WE):
                    if not p[1]:
                        self.ghost[ch] += 1
                    continue
                keep.append(p)
            if ch in self.presses:
                self.presses[ch] = keep

    # 8B: 사이드(SL/SR)와 트리거(TL/TR)는 색이 비슷해 화면에서 서로 바뀌어 잡힐 때가 있다.
    # 짝 없이 끝나는 노트인데 같은 쪽 다른 키(사이드↔트리거)를 SWAP_MS 안에 '아직 안 쓴' 채로 눌렀으면 그 누름이 이 노트.
    # 곡 끝 정리 coach.fix_side_swap과 같은 규칙·같은 값 (RESCUE_KEY_MS). 4B·5B·6B는 TL/TR 키가 없어 아무 일도 안 함.
    SIDE_SWAP = {"SL": "TL", "SR": "TR", "TL": "SL", "TR": "SR"}
    SWAP_MS = 80.0

    def _swap_press(self, ch, tc, now):
        """짝 없이 끝나는 ch 노트(판정 중심 tc)에 쓸 수 있는 반대쪽 키 누름 → (채널, 누름) / None / 'wait'"""
        alt = self.SIDE_SWAP.get(ch)
        if alt is None:
            return None
        cand = [p for p in self.presses.get(alt, ()) if not p[1] and not p[2] and abs(p[0] - tc) <= self.SWAP_MS]
        if not cand:
            return None
        p = min(cand, key=lambda q: abs(q[0] - tc))
        # 그 누름 근처(창 안)에 올 반대쪽 채널 진짜 노트가 아직 화면에 안 닿았을 수 있으면 조금 기다림
        if now < p[0] + self.W:
            return "wait"
        d = abs(p[0] - tc)
        if any(b[1] >= 0 and abs(p[0] - (b[0] + self.center)) <= d for b in self.arrivals.get(alt, ())):
            return None
        return alt, p

    def reset(self):
        c, fw, fs = self.center, self.fast_win, self.fs
        self.__init__(self.W, self.chatter_ms, self.WE)
        self.center, self.fast_win, self.fs = c, fw, fs


# ------------------------------------------------------------ 점수 (게임 판정 단계)
# 100% 범위 바깥으로 100% 범위의 0.4배(노멀 16.67ms = 1/60초)마다 한 단계씩 90% → 80% … 10% → 1%, 그 밖은 BREAK.
GRADE_PCT = (100, 90, 80, 70, 60, 50, 40, 30, 20, 10, 1)      # 레벨 0~10, 레벨 11 = BREAK
GRADE_PTS = (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.0, 0.0)   # 1%는 10점 미만이라 0점으로 셈
MAX_SCORE = 1000000
BREAK_LV = len(GRADE_PCT)


def grade_levels(j, win: float) -> np.ndarray:
    """판정 기준 오차(ms) → 판정 레벨 (0 = 100%, 1 = 90% … 10 = 1%, 11 = BREAK)"""
    a = np.abs(np.asarray(j, dtype=float))
    step = float(win) * 0.4
    lv = np.ceil((a - float(win)) / step)
    lv = np.where(a <= float(win), 0, lv)
    return np.minimum(lv, BREAK_LV).astype(int)


def judge_score(j, win: float, n_break: int = 0):
    """만점 1,000,000점을 노트 수로 나눠 노트 하나의 점수, 판정 %만큼 받음 (1%·BREAK = 0점).
    반환 dict(score 점수, rate 퍼센트, counts 레벨별 개수, n 노트 수) 또는 노트가 없으면 None"""
    lv = grade_levels(j, win)
    counts = np.bincount(lv, minlength=BREAK_LV + 1)
    counts[BREAK_LV] += int(n_break)
    n = int(counts.sum())
    if n == 0:
        return None
    rate = float((counts * np.array(GRADE_PTS)).sum()) / n
    return {"score": int(round(MAX_SCORE * rate)), "rate": 100.0 * rate, "counts": counts.tolist(), "n": n}


def score_from_counts(counts):
    """판정 개수 [100%, 90%, 80% … 10%, 1%, BREAK] (12개, 게임 결과 화면과 같은 순서) → judge_score와 같은 dict"""
    c = np.asarray(list(counts)[:BREAK_LV + 1], dtype=float)
    if len(c) < BREAK_LV + 1 or c.sum() <= 0:
        return None
    n = int(c.sum())
    rate = float((c * np.array(GRADE_PTS)).sum()) / n
    return {"score": int(round(MAX_SCORE * rate)), "rate": 100.0 * rate, "counts": [int(x) for x in c], "n": n}


def judge_probs(e, game, wins):
    """결과 화면 12칸 모양이 100% 범위 wins(노멀·하드·맥스)마다 얼마나 그럴듯한지 → 확률 목록.
    영점은 모르는 값이라 -30~40을 고르게 평균내고(지금 영점이 틀려도 됨), BREAK는 분석기가 모르므로 뺀다.
    곡마다 비율이 몇 %쯤 흔들리는 것(디리클레-다항, 집중도 200)까지 허락해 지나치게 확신하지 않게"""
    from math import lgamma
    lg = np.vectorize(lgamma, otypes=[float])
    c = np.asarray(game[:BREAK_LV], dtype=float)
    n, e = c.sum(), np.asarray(e, dtype=float)
    ks, out = np.arange(-30.0, 40.01, 1.0), []
    for w in wins:
        lv = grade_levels(e[None, :] + ks[:, None], w)
        P = np.stack([(lv == i).sum(1) for i in range(BREAK_LV)], 1) + 0.05
        a = 200.0 * P / P.sum(1, keepdims=True)
        out.append(np.logaddexp.reduce(lgamma(200.0) - lgamma(n + 200.0) + (lg(c + a) - lg(a)).sum(1)))
    p = np.exp(np.array(out) - max(out))
    return (p / p.sum()).tolist()


def summarize(e: np.ndarray, judge_setting: float, win: float, bias: float = 0.0, fs: float = 0.0,
              rec: bool = True):
    """e: 화면 기준 오차(ms) 배열. 반환: 통계 dict"""
    n = len(e)
    if n == 0:
        return {"n": 0}
    j = e + judge_setting + bias          # 판정 기준 오차
    med = float(np.median(e))
    mad = float(np.median(np.abs(e - med)) * 1.4826)
    res = {
        "n": n,
        "mean_e": float(e.mean()),
        "median_e": med,
        "std": float(e.std()),
        "robust_std": mad,
        "mean_j": float(j.mean()),
        "median_j": float(np.median(j)),
        "fast": int((j < -fs).sum()),        # FAST/SLOW 기준(±fs ms) 밖
        "slow": int((j > fs).sum()),
        "in_now": float((np.abs(j) <= win).mean()),
        "rate_now": float(judge_score(j, win)["rate"]),     # 예상 정확도(점수 %): 판정 단계별 점수로
        "early_now": int((j < -win).sum()),
        "late_now": int((j > win).sum()),
    }
    if rec:
        # 계산량 제한: 최근 3000개로 추천값 계산 (화면 반응이 끊기지 않게)
        res.update(recommend(e[-3000:], win, bias))
    return res


def recommend(e: np.ndarray, win: float, bias: float = 0.0, lo=-120, hi=120):
    """예상 정확도(점수 %)가 가장 높아지는 판정 타이밍 값(정수 ms)."""
    if len(e) == 0:
        return {}
    ss = np.arange(lo, hi + 1)
    je = e[None, :] + ss[:, None] + bias
    a = np.abs(je)
    cnt = (a <= win).sum(1)
    lv = np.where(a <= win, 0, np.minimum(np.ceil((a - win) / (0.4 * win)), BREAK_LV)).astype(int)
    pts = np.asarray(GRADE_PTS)[lv]
    rate = pts.mean(1)
    # 점수가 가장 높은 자리와 '차이가 있다고 할 수 없는' 자리도 똑같이 좋은 자리로 봄 (노트마다 짝지은 점수 차이가 그 흔들림의 2배 안).
    # 예전에는 크게 튄 노트 두세 개 때문에 0.02% 높은 자리를 골라, 내 평균은 딱 맞는데 추천은 10ms 넘게 떨어져 나왔음
    df = pts[int(rate.argmax())] - pts
    plateau = ss[df.mean(1) <= 2.0 * df.std(1) / np.sqrt(len(e)) + 1e-12]
    center = -(np.median(e) + bias)
    groups = np.split(plateau, np.where(np.diff(plateau) > 1)[0] + 1)
    s_best = int(min((min(max(center, g[0]), g[-1]) for g in groups), key=lambda v: abs(v - center)).round())     # 그중 내 평균이 한가운데 오는 자리
    margin_lo = win - (-(e + s_best + bias).min())   # 가장 빠른 노트까지 남은 여유
    margin_hi = win - (e + s_best + bias).max()
    return {
        "best_setting": s_best,
        "in_best": float(cnt[s_best - lo] / len(e)),
        "rate_best": float(rate[s_best - lo] * 100.0),
        "margin_early": float(margin_lo),
        "margin_late": float(margin_hi),
    }


def signed(v, nd=1):
    """화면에 보여 줄 오차 글자: 빨리 = +, 늦게 = −. (계산과 저장은 모두 늦게가 +라서 보여 줄 때만 뒤집는다)"""
    return "%+.*f" % (nd, 0.0 - round(float(v), nd))


def histogram(values, lo=-100, hi=100, step=4, win=None):
    """오차 분포 막대. 기본 ±100ms. win(게임 100% 범위)을 주면, 50% 미만 판정(|오차| > 100% 범위의 3배)이
    하나라도 있을 때만 가로축을 가장 먼 오차까지 넓힌다 (BREAK 경계에서 멈춤). 없으면 ±100 그대로."""
    if win:
        try:
            a = np.abs(np.asarray(values, dtype=float))
            w = float(win)
            if len(a) and float(a.max()) > 3.0 * w:
                far = min(float(a.max()), w * (1 + 0.4 * 11) + 10)      # BREAK 경계 + 조금
                R = max(hi, int(np.ceil(far / 25.0)) * 25)
                lo, hi = -R, R
                step = 5                                                 # 25ms 단위라 딱 나눠짐
        except Exception:
            pass
    edges = np.arange(lo, hi + step, step)
    h, _ = np.histogram(np.clip(values, lo, hi - 1e-6), bins=edges)
    return edges, h


# 곡마다 추가 흔들림(추적 오류 곡·결과 숫자와 안 맞는 노트): 분산에 더함. 0이면 예전과 같음.
# 사용자 22곡 실측: 예전(0, 0)은 3~5곡일 때 "95% 범위"에 실제 값이 66~68%만 들어갔음 → (0.5, 0.2)로 95~98%
OVER_A = 0.5
OVER_B = 0.2


LADDER_Q = np.linspace(0.0, 1.0, 11)      # 래더: 짝 못 지은 노트 중 진짜 BREAK 비율 후보


def _score_ll(e, ex, win, ks, sigma, phi):
    """점수만 아는 곡(래더)의 영점 K별 로그 우도.
    잃은 점수 D = (1 - 점수/1,000,000) x 노트 수 = 노트마다 (100% - 판정%)의 합 (1%·BREAK는 1).
    분석기 오차 + K로 노트마다 판정 단계를 정해 잃은 점수의 기댓값·분산을 구한다(단계 경계 근처는 측정 흔들림만큼 나눔).
    BREAK 개수 b는 게임이 안 알려 준다. 짝 못 지은 노트(N - 본 노트) 중 진짜 BREAK 비율 q도 모르므로 (정말 놓쳤거나, 쳤는데 분석기가 못 봤거나)
    q = 0~1 열한 가지마다 따로 구해 돌려주고, 부르는 쪽이 모든 래더 곡에 같은 q를 쓰며 고르게 평균낸다. b ~ 포아송(lam*N + q*(N - 본 노트)).
    (예전에는 lam만 봐서, 많이 놓치는 사람은 놓쳐서 잃은 점수까지 영점 탓으로 돌려 추천이 끝까지(-30) 밀렸음)
    반환: (로그 우도 [q, K], K별 잃은 점수 기댓값)"""
    from math import lgamma
    N = max(float(ex.get("N") or len(e)), float(len(e)))
    D = (1.0 - float(ex["score"]) / MAX_SCORE) * N
    lam = max(1e-4, float(ex.get("lam") or 0.003))
    h = float(len(e))
    loss = 1.0 - np.array(GRADE_PTS)
    step = 0.4 * win
    nb = lam * N + (N - h)
    bs = np.arange(0, int(min(N, nb + 8.0 * nb ** 0.5 + 40.0)) + 1)
    nq = lam * N + LADDER_Q[:, None] * (N - h)
    lpb = -nq + bs * np.log(nq) - np.array([lgamma(b + 1) for b in bs])      # [q, b]
    kc = np.arange(ks[0], ks[-1] + 0.25, 0.25)              # 계산은 0.25ms 간격으로 하고 사이는 이어 붙임 (가볍게)
    ll = np.empty((len(kc), len(LADDER_Q)))
    mus = np.empty(len(kc))
    for i, k in enumerate(kc):
        a = np.abs(e + k)
        # 가장 가까운 단계 경계: win + step*j (j = 0..10)
        j = np.clip(np.round((a - win) / step), 0, 10)
        edge = win + step * j
        p_out = 1.0 - phi((edge - a) / sigma)               # 경계 바깥(한 단계 아래)일 확률
        lo_lv = j.astype(int)                                # 경계 안쪽 단계 = j (0 = 100%)
        hi_lv = np.minimum(lo_lv + 1, BREAK_LV)
        L1, L2 = loss[lo_lv], loss[hi_lv]
        m_ = L1 + p_out * (L2 - L1)
        v_ = p_out * (1 - p_out) * (L2 - L1) ** 2
        T, vT = float(m_.sum()), float(v_.sum())
        mb = T * (N - bs) / h + bs                           # 못 본 BREAK b개: 나머지는 본 노트처럼
        var = vT + 0.05 + OVER_A * 0.04 + (OVER_B * mb) ** 2
        q = lpb - 0.5 * (D - mb) ** 2 / var - 0.5 * np.log(var)
        mx = q.max(1)
        ll[i] = mx + np.log(np.exp(q - mx[:, None]).sum(1))
        mus[i] = T * N / h
    return np.array([np.interp(ks, kc, v) for v in ll.T]), np.interp(ks, kc, mus)


def _erf_np(x):
    """오차 함수 (numpy, Abramowitz-Stegun 7.1.26, 오차 1.5e-7). 예전 np.vectorize(math.erf)는 노트마다 파이썬 호출이라 느렸음"""
    x = np.asarray(x, float)
    s_ = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-a * a)
    return s_ * y


TEXT_Q = (0.0, 0.3, 0.5, 0.7, 0.8, 0.9, 0.97)      # 100% 아닌 노트에 뜬 게임 글자를 읽어 그 노트에 붙였을 비율 후보 (0 = 글자를 못 쓰는 곡)
TEXT_R = (0.0003, 0.002, 0.01)                     # 엉뚱한 노트에 글자가 붙는 비율 후보 (노트당)
# 아래 둘은 PC마다 다르고 미리 알 수 없는 값이라 하나로 박지 않는다. 후보마다 계산해 그 사람이 친 곡들에 맞는 만큼만 믿는다.
# (한 사람 기록에서 구한 1.5와 0.75로 박아 두었을 때, 키를 60Hz로 받는 가상 PC에서는 '95% 범위'에 정답이 절반만 들었음)
ZERO_SIGMA = (0.5, 1.5, 2.5, 4.0, 6.0)             # 노트마다의 측정 흔들림(ms): 화면 주사율, 게임이 키를 확인하는 간격, 느린 배속
ZERO_DRIFT = (0.25, 0.75, 1.5, 3.0)                # 곡마다 진짜 영점이 다른 정도(ms). 한 곡만으로는 알 수 없어서 두 판째부터 범위가 확 좁아진다
ZERO_STEP = 0.25                                   # 영점 후보 간격(ms)


def _phi(x):
    return 0.5 * (1.0 + _erf_np(np.asarray(x, float) / 2.0 ** 0.5))


def _song_ll(e, lab, n, win, kc):
    """곡 하나의 (로그 우도 [흔들림 후보, 영점 kc], 영점별 100% 아닌 개수 기댓값). 곡이 끝난 뒤에만 부름.
    노트마다 '게임 FAST/SLOW 글자가 떴다 / 안 떴다'와 결과 화면 개수 n을 한 번에 본다. 분석기는 범위 밖이라는데 글자가 없거나
    그 반대인 노트가 영점을 가장 많이 좁힌다. 글자를 읽은 비율(TEXT_Q)과 엉뚱하게 붙는 비율(TEXT_R)은 모르는 값이라 고르게 평균낸다.
    개수는 '글자로 이미 본 노트'를 뺀 나머지에만 맞춰서 같은 노트를 두 번 세지 않는다. n이 None(래더)이면 글자만.
    (결과 화면의 90% · 80% … 칸별 개수도 시험했는데 거의 안 좁혀지고, 멀리 튄 노트 때문에 틀린 값을 확신한 곡이 있어 안 씀)"""
    b = np.round(e / ZERO_STEP).astype(int)
    b0, nk = int(b.min()), len(kc)
    g = np.arange(b0, int(b.max()) + nk) * ZERO_STEP + kc[0]      # 나올 수 있는 게임 오차 전부
    H = [np.bincount(b[c] - b0, minlength=len(g) - nk + 1).astype(float) for c in (lab < 0, lab > 0, lab == 0)]
    row = np.arange(nk)

    def table(h):                                          # 곡선 @ table = 영점마다 노트 전체의 합
        z = np.flatnonzero(h)
        T = np.zeros((len(g), nk))
        T[z[:, None] + row, row] = h[z][:, None]
        return T
    T0, T1, T2 = [table(h) for h in H]
    m = float(H[0].sum() + H[1].sum())
    q = np.array(TEXT_Q if m else TEXT_Q[:1])[:, None]
    r = np.array(TEXT_R if m else (0.0,))
    res, mean = [], None
    for sg in ZERO_SIGMA:
        fa, sl = np.clip(_phi((-win - g) / sg), 0.0, 1.0), np.clip(1.0 - _phi((win - g) / sg), 0.0, 1.0)
        out = np.minimum(fa + sl, 1.0)
        mu = out @ (T0 + T1 + T2)
        if sg == 1.5:
            mean = mu
        ll = np.log(1.0 - q * out) @ T2                    # [q, 영점]
        if n is not None:
            u = out * (1.0 - q) / (1.0 - q * out)          # 글자를 못 본 노트가 그래도 100%가 아니었을 확률
            var = (u * (1.0 - u)) @ T2 + 0.25 + OVER_A + (OVER_B * mu) ** 2
            ll = ll - 0.5 * (n - m - u @ T2) ** 2 / var - 0.5 * np.log(var)
        if m:
            ll = np.stack([ll + np.log(q * fa + x) @ T0 + np.log(q * sl + x) @ T1 + H[2].sum() * np.log(1.0 - 2.0 * x) for x in r]).reshape(-1, nk)
        res.append(np.logaddexp.reduce(ll, axis=0) - np.log(len(ll)))
    return np.array(res), mean


def judge_ll(e, lab, n, wins, lo=-30.0, hi=40.0):
    """100% 범위가 wins(노멀·하드·맥스) 각각일 때 글자와 개수가 얼마나 그럴듯한지 (영점·흔들림을 모르는 채로 평균낸 로그 우도)"""
    e = np.asarray(e, float)
    lab = np.asarray(lab, float) if lab is not None and len(lab) == len(e) else np.zeros(len(e))
    ok = np.abs(e) < 300
    kc = np.arange(lo, hi + ZERO_STEP / 2, ZERO_STEP)
    return np.array([float(np.logaddexp.reduce(_song_ll(e[ok], lab[ok], n, w, kc)[0], axis=None)) for w in wins])


_CURVES = {}                # 곡 하나의 영점별 곡선. 노트 오차·범위가 똑같은 곡은 다시 계산하지 않음 (곡이 끝나면 새 곡 하나만 계산)


def _song_curve(make, e, *key):
    key = (e.tobytes(),) + key
    v = _CURVES.get(key)
    if v is None:
        v = make()
        while len(_CURVES) >= 300:               # 모아 두는 곡(120)의 두 배 (래더는 점수·글자 두 가지)
            _CURVES.pop(next(iter(_CURVES)), None)
        _CURVES[key] = v
    return v


def fit_zero(songs, win: float = 125.0 / 3.0, lo=-30.0, hi=40.0, prior=None):
    """영점 보정 추천 (추천만 함, 영점을 스스로 바꾸지 않음).
    songs: [(e0 배열, 게임의 MAX 100% 아닌 개수(BREAK 제외)[, 노트별 게임 글자 -1 FAST / +1 SLOW / 0 못 봄[, 그 곡의 100% 범위[, 래더]]])]
    e0 = 화면 기준 오차 + 판정 타이밍 (보정 전). 게임 오차 = e0 + 영점. 영점은 판정 종류와 상관없어 하드·맥스 곡도 그 곡의 범위로 같이 쓴다.
    래더 = 점수만 아는 곡: {"score": 게임 점수, "N": 노트 수, "lam": BREAK·1% 비율} (게임 개수는 None)
    측정 흔들림(ZERO_SIGMA)과 곡마다 다른 정도(ZERO_DRIFT)는 모든 곡에 같은 값이라 보고 영점과 같이 구한다:
    곡들이 서로 잘 맞으면 범위가 빨리 좁아지고, 어긋나면 넓게 남는다.
    prior: 다른 곡들로 구한 두 값의 확률(결과의 "w"). 곡 하나를 그 곡들과 견줄 때 씀.
    반환: dict(best 가장 그럴듯한 영점, lo·hi 95% 범위, per=[(게임 개수, best일 때 예상 개수)], w …) 또는 None"""
    kc = np.arange(lo, hi + ZERO_STEP / 2, ZERO_STEP)
    ns, curves, one, lad = [], [], [], []
    for s_ in songs:
        e, n = np.asarray(s_[0], float), s_[1]
        if len(e) < 50:
            continue
        lab = s_[2] if len(s_) > 2 else None
        lab = np.asarray(lab, float) if lab is not None and len(lab) == len(e) else np.zeros(len(e))
        w_ = float(s_[3]) if len(s_) > 3 and s_[3] else float(win)
        ex = s_[4] if len(s_) > 4 else None
        ok = np.abs(e) < 300
        e, lab = e[ok], lab[ok]
        ladder = ex is not None and ex.get("score") is not None
        ns.append(-1 if n is None else int(n))
        n = None if ladder else ns[-1]
        ll, mu = _song_curve(lambda: _song_ll(e, lab, n, w_, kc), e, w_, lo, hi, n, lab.tobytes())
        if ladder:
            sc, mu = _song_curve(lambda: _score_ll(e, ex, w_, kc, 1.5, _phi), e, w_, lo, hi, ex["score"], ex.get("N"), ex.get("lam"))
            lad.append(sc[:, None, :] + ll[None])          # [BREAK 비율, 흔들림, 영점]
        else:
            one.append(ll)
        curves.append(mu)
    if not ns:
        return None
    LL = np.zeros((len(ZERO_DRIFT), len(ZERO_SIGMA), len(kc)))
    for i, tau in enumerate(ZERO_DRIFT):
        D = np.exp(-0.5 * ((kc[:, None] - kc[None, :]) / tau) ** 2)
        D /= D.sum(0)

        def blur(x):                                       # 곡마다 영점이 tau만큼 다를 수 있으니 그만큼 번지게
            mx = x.max(-1, keepdims=True)
            return (mx + np.log(np.exp(x - mx) @ D + 1e-300)).sum(0)
        if one:
            LL[i] += blur(np.array(one))
        if lad:
            LL[i] += np.logaddexp.reduce(blur(np.array(lad)), axis=0)
    if prior is not None:
        LL += np.log(np.asarray(prior, float) + 1e-12)[..., None]
    L = np.logaddexp.reduce(LL.reshape(-1, len(kc)), axis=0)
    i = int(np.argmax(L))
    best = float(kc[i])
    if 0 < i < len(kc) - 1:                                # 간격 사이의 진짜 꼭대기
        a, b, c = L[i - 1:i + 2]
        if a + c - 2 * b < 0:
            best += ZERO_STEP * 0.5 * float((a - c) / (a - 2 * b + c))
    P = np.exp(LL - LL.max())
    P /= P.sum()
    cum = np.cumsum(P.sum((0, 1)))
    res = {"best": best, "lo": min(best, float(np.interp(0.025, cum, kc))), "hi": max(best, float(np.interp(0.975, cum, kc))), "w": P.sum(2)}
    # ---- 거울 해 검사: '100% 아닌 개수'만 보면 FAST 쪽으로 밀린 값과 SLOW 쪽으로 밀린 값이 똑같이 맞을 수 있다
    #      (예: 실제는 FAST 1·SLOW 4인데 FAST 4·SLOW 1로 개수만 맞는 값). 곡이 적을 때 생김.
    #      게임 FAST/SLOW 글자를 읽은 곡은 방향까지 우도에 들어 있어 대개 하나로 정해진다. 그래도 거의 같은 높이의 봉우리가 둘 이상이면 '아직 모름'.
    AMB = 3.0                                    # 우도 차이 3 = 약 20배 안쪽이면 '비슷하게 맞음'
    good = L >= L[i] - AMB
    peaks = []                                   # 이어진 구간마다 가장 높은 점
    j = 0
    while j < len(kc):
        if good[j]:
            k0 = j
            while j + 1 < len(kc) and good[j + 1]:
                j += 1
            peaks.append(k0 + int(np.argmax(L[k0:j + 1])))
        j += 1
    if len(peaks) > 1:
        res["ambiguous"] = [float(kc[q]) for q in sorted(peaks, key=lambda q: -L[q])]
        res["lo"] = min(res["lo"], float(kc[min(peaks)]))
        res["hi"] = max(res["hi"], float(kc[max(peaks)]))
    res["edge"] = bool(max(L[0], L[-1]) >= L[i] - 1.92)       # 찾는 끝도 그럴듯함: 진짜 값은 더 밖일 수 있음
    res["at_end"] = bool(i in (0, len(kc) - 1))               # 추천값 자체가 끝값: 숫자로 권하면 안 됨
    res["per"] = [(n, float(np.interp(best, kc, c))) for n, c in zip(ns, curves)]
    return res
