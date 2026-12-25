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


# 영점 거울 해를 게임 FAST/SLOW 글자로 가를 때: 실시간 글자 짝짓기는 틀린 노트에 붙는 일이 많아서(실측 절반 가까이) 보수적으로
LAB_SIGMA = 5.0
LAB_NOISE = 0.3
LAB_MIN = 8
LAB_MARGIN = 4.0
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


def _out_curves(e, ks, step, win, sigma, brk, phi):
    """영점 K(ks)마다 '범위 밖 개수'의 기댓값 mu와 분산(노트 몫) — 히스토그램 x 확률 곡선의 상관을 FFT로.
    예전 계산(노트마다 범위 근처면 오차 함수, 멀면 0/1)과 같은 값 (노트 위치를 0.05ms 칸으로 반올림하는 차이만)"""
    if len(e) == 0:
        z = np.zeros(len(ks))
        return z, z
    j0 = int(np.floor(e.min() / step)) - 1
    idx = np.round(e / step).astype(np.int64) - j0
    h = np.bincount(idx).astype(float)                   # h[j] = 위치 (j0 + j) * step 인 노트 수
    nk, nh = len(ks), len(h)
    # 확률 곡선을 d = (j0 + j) * step + ks[i] 자리마다: 칸 번호 m = i + j, d_m = j0*step + ks[0] + m*step
    g = j0 * step + ks[0] + np.arange(nk + nh - 1) * step
    ad = np.abs(g)
    P = 1.0 - (phi((win - g) / sigma) - phi((-win - g) / sigma))
    near = np.abs(ad - win) < 6 * sigma
    P = np.where(near, P, np.where((ad > win) & (ad <= brk), 1.0, 0.0))   # 멀면 정확히 0/1 (예전과 같게)
    Q = P * (1.0 - P)
    n = 1
    while n < nk + 2 * nh:
        n *= 2
    hr = np.fft.rfft(h[::-1], n)
    mu = np.fft.irfft(np.fft.rfft(P, n) * hr, n)[nh - 1:nh - 1 + nk]
    pv = np.fft.irfft(np.fft.rfft(Q, n) * hr, n)[nh - 1:nh - 1 + nk]
    return np.clip(mu, 0.0, None), np.clip(pv, 0.0, None)


_CURVES = {}                # 곡 하나의 영점별 곡선. 노트 오차·범위가 똑같은 곡은 다시 계산하지 않음 (곡이 끝나면 새 곡 하나만 계산)


def _song_curve(make, e, *key):
    key = (e.tobytes(),) + key
    v = _CURVES.get(key)
    if v is None:
        v = make()
        while len(_CURVES) >= 150:               # 모아 두는 곡(120)보다 조금 넉넉히
            _CURVES.pop(next(iter(_CURVES)), None)
        _CURVES[key] = v
    return v


def fit_zero(songs, win: float = 125.0 / 3.0, sigma: float = 1.5, lo=-30.0, hi=40.0, step=0.05, brk=1e9):
    """결과 화면 기반 영점 보정 추천.
    songs: [(e0 배열, 게임의 MAX 100% 아닌 개수(BREAK 제외))] — e0 = 화면 기준 오차 + 판정 타이밍 (보정 전).
    게임 오차 = e0 + 보정값 이라고 보고, 노트마다 분석기 측정 흔들림(sigma)을 반영해
    '보정값 K일 때 범위 밖 개수'의 기댓값·분산을 구한 뒤, 모든 곡의 개수가 동시에 나올 확률이 가장 높은 K를 찾는다.
    (brk: 이보다 큰 오차는 BREAK로 볼 때 쓰는 값. 판정 등급이 1/60초씩 넓어져 MAX 1%가 분석기 짝짓기 범위(-190~+150)보다 넓으므로 기본은 끔)  
    반환: dict(best, lo, hi(95%), per=[(게임 개수, K=best일 때 예상 개수)]) 또는 None"""
    from math import sqrt
    # songs 항목: (e0, 게임 개수[, 노트별 게임 글자 -1 FAST / +1 SLOW / 0 못 봄[, 그 곡의 100% 범위]])
    # 영점(기기 지연)은 판정 종류와 상관없으므로, 하드·맥스 곡도 그 곡의 100% 범위로 계산해 같이 쓸 수 있다.
    # 5번째 값 = 래더처럼 점수만 아는 곡: {"score": 게임 점수, "N": 노트 수, "lam": BREAK·1% 비율} (게임 개수는 None)
    raw = []
    wins = []
    extras = []
    for s_ in songs:
        e, n = s_[0], s_[1]
        lab = s_[2] if len(s_) > 2 else None
        if len(e) < 50:
            continue
        e = np.asarray(e, float)
        lab = np.asarray(lab, float) if lab is not None and len(lab) == len(e) else np.zeros(len(e))
        raw.append((e, -1 if n is None else int(n), lab))
        wins.append(float(s_[3]) if len(s_) > 3 and s_[3] else float(win))
        extras.append(s_[4] if len(s_) > 4 else None)
    songs = [(e, n) for e, n, _ in raw]
    if not songs:
        return None
    ks = np.arange(lo, hi + step / 2, step)

    def phi(x):
        return 0.5 * (1.0 + _erf_np(np.asarray(x, float) / sqrt(2.0)))

    LL = np.zeros(len(ks))
    LQ = np.zeros((len(LADDER_Q), len(ks)))      # 래더 곡들의 우도 (BREAK 비율 q마다)
    curves = []
    for (e, n), win, ex in zip(songs, wins, extras):
        e = e[np.abs(e) < 300]
        if ex is not None and ex.get("score") is not None:
            ll_s, mu_s = _song_curve(lambda: _score_ll(e, ex, win, ks, sigma, phi), e, win, sigma, lo, hi, step,
                                     ex["score"], ex.get("N"), ex.get("lam"))
            LQ += ll_s
            curves.append(mu_s)
            continue
        # v0.6.2: 영점 후보(ks)마다 노트 전체를 다시 보던 반복(곡 끝 랙 2초+)을 없앰.
        # 노트를 ks와 같은 간격(0.05ms) 히스토그램으로 묶으면 '영점 K일 때 범위 밖 개수 기댓값'은
        # 히스토그램과 범위 밖 확률 곡선의 상관(correlation)이라 FFT 한 번으로 모든 K를 계산한다.
        mu, pv = _song_curve(lambda: _out_curves(e, ks, step, win, sigma, brk, phi), e, win, sigma, lo, hi, step, brk)
        var = pv + 0.25 + OVER_A + (OVER_B * mu) ** 2
        LL += -0.5 * (n - mu) ** 2 / var - 0.5 * np.log(var)
        curves.append(mu)
    LL += np.logaddexp.reduce(LQ, axis=0)
    i = int(np.argmax(LL))
    ok = ks[LL >= LL[i] - 1.92]
    res = {"best": float(ks[i]), "lo": float(ok.min()), "hi": float(ok.max())}
    # ---- 거울 해 검사: '100% 아닌 개수'만 보면 FAST 쪽으로 밀린 값과 SLOW 쪽으로 밀린 값이 똑같이 맞을 수 있다
    #      (예: 실제는 FAST 1·SLOW 4인데 FAST 4·SLOW 1로 개수만 맞는 값). 곡이 적을 때 생김.
    #      거의 같은 높이의 봉우리가 둘 이상이면, 게임 FAST/SLOW 글자(방향)로 고르고, 글자가 모자라면 '아직 모름'.
    AMB = 3.0                                    # 우도 차이 3 = 약 20배 안쪽이면 '비슷하게 맞음'
    good = LL >= LL[i] - AMB
    peaks = []                                   # 이어진 구간마다 가장 높은 점
    j = 0
    while j < len(ks):
        if good[j]:
            k0 = j
            while j + 1 < len(ks) and good[j + 1]:
                j += 1
            seg = np.arange(k0, j + 1)
            peaks.append(int(seg[np.argmax(LL[seg])]))
        j += 1
    if len(peaks) > 1:
        E = np.concatenate([e for e, _, _ in raw])
        L = np.concatenate([lab for _, _, lab in raw])
        Wn = np.concatenate([np.full(len(e), w_) for (e, _, _), w_ in zip(raw, wins)])
        m_ = L != 0
        sc = []
        for pk in peaks:
            d = E[m_] + ks[pk]
            s3 = LAB_SIGMA
            pf = phi((-Wn[m_] - d) / s3)                  # 게임 오차가 FAST 쪽 범위 밖일 확률
            ps = 1.0 - phi((Wn[m_] - d) / s3)
            p = np.where(L[m_] < 0, pf, ps)
            sc.append(float(np.log(LAB_NOISE / 2 + (1 - LAB_NOISE) * p).sum()))   # 글자 짝짓기 실수 몫
        order = np.argsort(sc)[::-1]
        if m_.sum() >= LAB_MIN and sc[order[0]] - sc[order[1]] >= LAB_MARGIN:
            pk = peaks[int(order[0])]
            # 고른 봉우리 주변만으로 95% 범위
            a_ = pk
            while a_ > 0 and LL[a_ - 1] >= LL[pk] - 1.92:
                a_ -= 1
            b_ = pk
            while b_ + 1 < len(ks) and LL[b_ + 1] >= LL[pk] - 1.92:
                b_ += 1
            i = pk
            res = {"best": float(ks[pk]), "lo": float(ks[a_]), "hi": float(ks[b_]), "by_text": True,
                   "alt": [float(ks[q]) for q in peaks if q != pk]}
        else:
            res["ambiguous"] = [float(ks[q]) for q in sorted(peaks, key=lambda q: -LL[q])]
            res["lo"] = min(res["lo"], float(ks[min(peaks)]))
            res["hi"] = max(res["hi"], float(ks[max(peaks)]))
    res["edge"] = bool(res["lo"] <= ks[0] + step or res["hi"] >= ks[-1] - step)       # 맞는 범위가 찾는 끝에 닿음: 진짜 값은 더 밖일 수 있음
    res["at_end"] = bool(res["best"] <= ks[0] + step or res["best"] >= ks[-1] - step) # 추천값 자체가 끝값: 숫자로 권하면 안 됨
    res["per"] = [(n, float(c[i])) for (e, n), c in zip(songs, curves)]
    return res
