"""리듬게임 코치: 곡 하나의 기록으로 채보 모양을 다시 만들고, 패턴·손·레인별로 판정을 나눠 보고 조언을 만든다.

- 플레이 중에는 아무것도 하지 않는다 (곡이 끝난 뒤, 또는 [코치 조언] 버튼을 누를 때만 계산).
- 입력: 노트 도달(레인, 시각, 롱노트 여부), 짝지어진 판정 오차, 키 입력, 변속 감지 시각.
- 조언마다 [데이터] 근거 수치와 [근거] 출처(커뮤니티 공략 / 연구)를 같이 붙인다.
  원인은 '가능성'으로만 말한다 — 데이터는 '어디서 어떻게 틀어지는지'까지는 정확하지만, '왜'는 추정이다.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import re
import time
from collections import Counter, defaultdict

import numpy as np

# 패턴 이름·공략 문구·출처·늘 지키면 좋은 것은 글이라 coach_text.py에 따로 둠
from .analysis import signed
from .config import TRACK_VER
from .coach_text import SOURCES, TAG_NAME, PAT_TEXT, PAT_SRC, _OUT_CTX_TEXT, GENERAL_TIPS  # noqa: F401

# ------------------------------------------------------------------ 패턴 순서
TAG_ORDER = ["single", "stream", "chord2", "chord3", "jack", "ddak", "burger", "trill", "trill1h", "trill2h", "laser", "drrr", "stair", "fstair",
             "bigstair", "spiral", "turn", "dstair", "pill", "pillstream",
             "zure", "axis", "mixed", "hold", "long", "side", "trigger", "burst", "calm", "bpm"]
NEW_PAT = ("drrr", "trill1h", "trill2h", "laser", "fstair", "bigstair", "spiral", "turn", "dstair", "pill", "pillstream",
           "zure", "axis", "mixed", "burger")   # v0.6.2부터 넣은 패턴

KEY_NAME = {"1E": "A", "1F": "S", "20": "D", "21": "F", "22": "G", "23": "H", "24": "J", "25": "K", "26": "L",
            "27": ";", "2C": "Z", "2D": "X", "2E": "C", "2F": "V", "30": "B", "31": "N", "32": "M", "39": "Space",
            "3A": "CapsLock", "2A": "LShift", "36": "RShift", "1D": "LCtrl", "1De": "RCtrl", "38": "LAlt",
            "38e": "RAlt", "52": "Num0", "4F": "Num1", "50": "Num2", "51": "Num3", "4B": "Num4", "4C": "Num5",
            "4D": "Num6", "47": "Num7", "48": "Num8", "49": "Num9", "4E": "Num+", "4A": "Num-", "37": "Num*",
            "35e": "Num/", "1Ce": "NumEnter", "1C": "Enter", "4De": "→", "4Be": "←", "48e": "↑", "50e": "↓",
            "10": "Q", "11": "W", "12": "E", "13": "R", "14": "T", "15": "Y", "16": "U", "17": "I", "18": "O",
            "19": "P", "53": "Num.", "0F": "Tab"}

LANES_OF = {"4B": 4, "5B": 5, "6B": 6, "8B": 6}
CHORD_TOL = 8.0       # 이 ms 안에 도달한 노트는 동시치기
FAST_GAP = 180.0      # 연타·트릴·계단으로 보는 최대 간격 (ms)
STREAM_GAP = 150.0
SLOW_GAP = 250.0
MIN_N = 20            # 패턴 비교에 필요한 최소 노트 수
# 박자 기준 (곡 BPM을 추정해 '몇 분음표 간격인지'로 패턴을 나눔. 격자가 안 맞는 구간만 위 ms 기준으로)
STREAM_BEAT = 0.36    # 앞 노트와 1/3박(셋잇단 8분) 이하 → 연속 단타 (16분·24분·32분 포함)
SLOW_BEAT = 0.70      # 3/4박(점8분) 이상 → 드문 노트
FAST_BEAT = 0.27      # 16분(1/4박) 이하이거나
FAST_MS = 145.0       # 손이 실제로 이 ms 안에 다시 눌러야 하면(BPM이 높은 곡의 8분 등) → 연타·트릴·계단
GRID_MIN_SCORE = 0.85  # 이 이상 격자에 맞는 구간만 박자 기준 사용
GRID_MERGE_MS = 15.0   # 박자를 찾을 때: 이 안에 이어서 도달한 노트는 한 번으로 (동시치기가 살짝 벌어져 읽히면 엉뚱한 BPM이 맞아 보임)
GRID_TOL_MS = 4.0      # 격자에 '맞는다'고 보는 오차 (기록 시각은 박자 위치와 표준편차 1 ms 안팎)
RESCUE_KEY_MS = 80.0   # 곡이 끝난 뒤: 확신도가 낮아 버려진 노트 후보 중, 이 안에 같은 레인 키를 누른 것은 노트로 살림


def josa(word, pair):
    """받침에 맞는 조사: josa('트릴', '을를') → '트릴을'"""
    base = word.rstrip()
    if base.endswith(")") and "(" in base:            # '대계단(끝에서 끝까지)' → 괄호 앞 '대계단' 받침으로
        base = base[:base.rfind("(")]
    ch = base.rstrip(" )")[-1:] if base else ""
    if ch and not ("가" <= ch <= "힣"):
        # 숫자·영문 끝: 읽는 소리의 받침으로 (5 = 오, 6 = 육, L = 엘 …)
        has = ch in "013678" or ch.upper() in "LMNR"
        if pair == "으로로":
            return word + ("으로" if has and ch.upper() != "L" and ch not in "178" else "로")
        return word + (pair[0] if has else pair[1])
    if "가" <= ch <= "힣":
        has = (ord(ch) - 0xAC00) % 28 != 0
        if pair == "으로로":
            return word + ("으로" if has and (ord(ch) - 0xAC00) % 28 != 8 else "로")
        return word + (pair[0] if has else pair[1])
    return word + pair[0] if pair != "으로로" else word + "으로"


def key_name(k):
    try:
        from .keys_win import KEY_NAMES          # 앱의 키 이름 표가 있으면 그것과 같게
        if str(k) in KEY_NAMES:
            return KEY_NAMES[str(k)]
    except Exception:
        pass
    return KEY_NAME.get(str(k), str(k))


def lane_label(mode, ch, cfg):
    names = {"SL": "왼쪽 사이드", "SR": "오른쪽 사이드", "TL": "왼쪽 트리거", "TR": "오른쪽 트리거"}
    base = names.get(ch, ("레인 %s" % ch[1:]) if ch.startswith("L") else ch)
    keys = ((cfg or {}).get("modes", {}).get(mode, {}).get("keymap", {}) or {}).get(ch)
    if isinstance(keys, str):
        keys = [keys]
    if keys:
        base += " (%s)" % "/".join(key_name(k) for k in keys)
    return base


def hand_of(mode, ch, cfg):
    g = ((cfg or {}).get("modes", {}).get(mode, {}).get("groups", {}) or {}).get(ch, "")
    if g:
        return g
    if ch in ("SL", "SR"):
        return "사이드"
    if ch in ("TL", "TR"):
        return "트리거"
    try:
        n = LANES_OF[mode]
        i = int(ch[1:])
        if n % 2 == 1 and i == (n + 1) // 2:
            return "가운데"
        return "왼손" if i <= n / 2.0 else "오른손"
    except (ValueError, KeyError):
        return "기타"


# ------------------------------------------------------------------ 원본 기록에서 곡 하나 꺼내기
def _f(x):
    return float(x)


def collect(raw, start, end, lanes, live=False, low=None):
    """진단 기록(세션 raw 튜플 또는 _raw.csv 행)에서 [start, end] 구간의 노트 도달·키·변속을 꺼낸다.
    live=True면 끝에서부터 거꾸로 보다가 구간보다 충분히 앞이면 멈춘다 (40만 줄 전체를 보지 않게)."""
    arrs, keys, vch, cuts = [], [], [], []
    lo, hi = start - 2000.0, end + 2000.0
    it = reversed(raw) if live else raw
    for r in it:
        try:
            if len(r) < 3:
                continue
            k = r[1]
            if live:
                stamp = _f(r[0])
                if stamp < lo - 8000.0:
                    break
            if k == "arr":
                t = _f(r[4])
                if lo <= t <= hi and int(_f(r[2])) == lanes:
                    cf = _f(r[5])
                    if cf >= 1.0:
                        arrs.append((t, str(r[3]), str(r[6]) in ("1", "True")))
                    elif cf > 0 and low is not None:
                        low.append((t, str(r[3]), str(r[6]) in ("1", "True")))
            elif k == "key":
                t = _f(r[4])
                if lo <= t <= hi:
                    keys.append((t, str(r[2]), str(r[3]) in ("1", "True")))
            elif k == "vchg":
                t = _f(r[3])
                if lo <= t <= hi and int(_f(r[2])) == lanes:
                    vch.append(t)
            elif k == "cut":                 # 이때부터 이 줄까지의 '노트'는 대기 화면 그림 (session.on_cut)
                cuts.append((_f(r[2]), _f(r[0])))
        except (ValueError, IndexError, TypeError):
            continue
    for a, b in cuts:
        arrs = [x for x in arrs if not a < x[0] <= b]
        if low is not None:
            low[:] = [x for x in low if not a < x[0] <= b]
    arrs.sort()
    keys.sort()
    vch.sort()
    return arrs, keys, vch


# ------------------------------------------------------------------ 곡이 끝난 뒤 정밀화 (실시간 측정·인디케이터와 무관)
def _key_times(keys, cfg, mode):
    """키 입력 → (레인 → 누른 시각들, 레인 → [(누름, 뗌)]). keys에 놓인 순서대로"""
    km = ((cfg or {}).get("modes", {}).get(mode, {}).get("keymap", {})) or {}
    k2c = {str(k).upper(): ch for ch, ks in km.items() for k in ([ks] if isinstance(ks, str) else ks)}
    downs, spans, cur = defaultdict(list), defaultdict(list), {}
    for t, k, dn in keys:
        ch = k2c.get(str(k).upper())
        if not ch:
            continue
        if dn:
            downs[ch].append(t)
            cur.setdefault(ch, t)
        elif ch in cur:
            spans[ch].append((cur.pop(ch), t))
    for ch, a in cur.items():                    # 아직 안 뗀 키
        spans[ch].append((a, 1e18))
    return downs, spans


def near(lst, t, w):
    """정렬된 시각 목록 lst에 t ± w 안의 것이 있는지"""
    i = bisect.bisect_left(lst, t - w)
    return i < len(lst) and lst[i] <= t + w


def clean_chart(arrs, low, keys, hits, cfg, mode, track_ver, center=0.0):
    """곡 끝 채보 정리를 정해진 순서대로 (순서를 바꾸지 말 것: 개발기준 WORK_RULES 4절). 반환: (arrs, hits, 살린 노트 수)"""
    arrs, hits, n = rescue_arrs(arrs, low, keys, hits, cfg, mode)
    hits, _ = shift_chain(arrs, keys, hits, cfg, mode, center)
    hits, _ = rematch_free(arrs, keys, hits, cfg, mode)
    arrs, hits, _ = fix_side_swap(arrs, keys, hits, cfg, mode)
    prune = prune_long_tails if track_ver >= 2 else prune_side_fakes      # 예전 기록에는 가짜가 섞여 있음
    arrs, hits, _, _ = prune(arrs, keys, hits, cfg, mode)
    return arrs, hits, n


def rescue_arrs(arrs, low, keys, hits, cfg, mode):
    """확신도가 낮아 버려진 도달 후보(low: [(시각, 채널, 롱노트?)]) 중, 그 레인 키를 실제로 누른 것만 노트로 되살린다.
    (실제 채보 18판 대조: 놓친 노트 420 → 31, 가짜 +23)
    반환: (arrs, hits, 살린 수). 살린 노트의 오차는 가장 가까운 '아직 안 쓴' 키 누름으로 잰다."""
    if not low:
        return arrs, hits, 0
    downs = _key_times(keys, cfg, mode)[0]
    used = defaultdict(list)                     # 이미 노트와 짝지어진 누름
    for (ch, t2), es in hits.items():
        used[ch].append(t2 + es)
    conf = defaultdict(list)
    for t, ch, _ in arrs:
        conf[ch].append(t)
    for d in (downs, used, conf):
        for ch in d:
            d[ch].sort()
    out = list(arrs)
    hits = dict(hits)
    lastc = {}
    n = 0
    for t, ch, lg in sorted(low):
        if (ch, round(t, 2)) in hits:            # 플레이 중에 이미 키로 확인된 노트 (Matcher.CONFIRM_MS): 노트 목록에만 넣음
            out.append((t, ch, lg))
            lastc[ch] = t
            n += 1
            continue
        if near(conf.get(ch, []), t, 40.0) or (ch in lastc and t - lastc[ch] < 30.0):
            continue
        lastc[ch] = t
        cand = [d for d in downs.get(ch, []) if abs(d - t) <= RESCUE_KEY_MS and not near(used.get(ch, []), d, 1.0)]
        if not cand:
            continue
        d = min(cand, key=lambda v: abs(v - t))
        out.append((t, ch, lg))
        hits[(ch, round(t, 2))] = d - t
        used[ch].append(d)
        used[ch].sort()
        n += 1
    out.sort()
    return out, hits, n


def shift_chain(arrs, keys, hits, cfg, mode, center):
    """빠른 연타에서 한 칸 밀린 짝 바로잡기. 노트 간격의 절반 넘게 늦으면(이르면) 누름이 옆 노트에 더 가까워서, 플레이 중 짝짓기는
    연타 첫 노트를 놓침으로 두고 나머지를 한 칸씩 밀어 SLOW를 FAST로 뒤집음 (DIE IN 4B: 90ms 간격 연타를 50ms 늦게 친 곳).
    놓친 노트와 '안 쓴 누름'이 이어진 노트들의 양 끝에 하나씩 있고, 한 칸씩 옮기면 모두 게임이 받아 주는 거리 안일 때만 옮김
    (남는 누름이 없으면 진짜 놓침일 수 있어 그대로 둠). 기록 138판: 6판 13곳, 게임 결과표와의 차이 151 → 125.
    center = 화면 도달에서 판정 중심까지 (음수). 반환: (hits, 옮긴 곳 수)"""
    downs = _key_times(keys, cfg, mode)[0]
    lim = 4.6 * float(cfg.get("window_ms", 125.0 / 3.0))                 # Session.match_windows와 같은 거리
    late, early = min(float(cfg.get("match_window_ms", 150)), lim), min(float(cfg.get("match_early_ms", 190)), lim)

    def ok(t, p):
        return -early <= p - (t + center) <= late
    lanes, hits, n = defaultdict(set), dict(hits), 0
    for t, ch, _ in arrs:
        lanes[ch].add(t)
    for ch, ts in lanes.items():
        ts = sorted(ts)
        got = {t: t + hits[(ch, round(t, 2))] for t in ts if (ch, round(t, 2)) in hits}
        used = {round(v, 1) for v in got.values()}
        free = [d for d in downs.get(ch, ()) if round(d, 1) not in used]
        for i, t in enumerate(ts):
            if t in got or not free:
                continue
            best = None
            for step in (1, -1):                  # 1 = 늦게 친 연타 (남은 누름이 뒤에), -1 = 일찍 친 연타 (앞에)
                seq, j = [t], i + step
                while 0 <= j < len(ts) and ts[j] in got and ok(seq[-1], got[ts[j]]):
                    seq.append(ts[j])
                    last = got[ts[j]]
                    nxt = got.get(ts[j + step]) if 0 <= j + step < len(ts) else None
                    f = [d for d in free if (d - last) * step > 0 and ok(ts[j], d) and (nxt is None or (nxt - d) * step > 0)]
                    if f:
                        if best is None or len(seq) < len(best[0]):
                            best = (seq, [got[x] for x in seq[1:]] + [min(f, key=lambda v: abs(v - last))])
                        break
                    j += step
            if best:
                for a, p in zip(*best):
                    got[a] = p
                    hits[(ch, round(a, 2))] = p - a
                free.remove(best[1][-1])
                n += 1
    return hits, n


def rematch_free(arrs, keys, hits, cfg, mode):
    """플레이 중 짝짓기가 놓친 짝 다시 잇기: 짝 없는 노트와 '아직 안 쓴' 같은 레인 누름을 RESCUE_KEY_MS 안에서
    가까운 쌍부터 이음. (Nihilism 8B: 같은 노트가 10~30 ms 간격으로 두 번 기록된 곳에서, 플레이 중 짝짓기가 '더 가까운
    다음 노트'에 양보하다 둘 다 놓침 — 누름은 노트와 0~20 ms 차이로 남아 있었음). 반환: (hits, 이은 수)"""
    downs = _key_times(keys, cfg, mode)[0]
    used = defaultdict(set)
    for (ch, t2), es in hits.items():
        used[ch].add(round(t2 + es, 1))
    pairs = []
    for t, ch, lg in arrs:
        if (ch, round(t, 2)) in hits:
            continue
        for d in downs.get(ch, ()):
            if abs(d - t) <= RESCUE_KEY_MS and round(d, 1) not in used[ch]:
                pairs.append((abs(d - t), ch, t, d))
    hits = dict(hits)
    taken_n, taken_p, n = set(), set(), 0
    for _, ch, t, d in sorted(pairs):
        kn, kp = (ch, round(t, 2)), (ch, round(d, 1))
        if kn in taken_n or kp in taken_p:
            continue
        taken_n.add(kn)
        taken_p.add(kp)
        hits[kn] = d - t
        n += 1
    return hits, n


# 8B는 사이드(SL/SR)와 트리거(TL/TR) 키가 따로라, 화면에서 사이드·트리거를 바꿔 잡으면 짝이 없어 놓침이 됨
# (PPPP 8B: 트리거 롱노트 47개를 사이드로 잡아 분석기만 전부 놓침). 같은 쪽 다른 키를 실제로 눌렀으면 그쪽 노트로 바로잡음
SIDE_SWAP_8B = {"SL": "TL", "SR": "TR", "TL": "SL", "TR": "SR"}


def fix_side_swap(arrs, keys, hits, cfg, mode):
    """8B: 짝 없는 사이드/트리거 노트 → RESCUE_KEY_MS 안에 같은 쪽 다른 키(사이드↔트리거)를 '아직 안 쓴' 채로 눌렀으면
    그 채널 노트로 바꾸고 그 누름으로 오차를 잼. 반환: (arrs, hits, 바꾼 수)"""
    if mode != "8B" or not arrs:
        return arrs, hits, 0
    downs = _key_times(keys, cfg, mode)[0]
    used = defaultdict(set)
    for (ch, t2), es in hits.items():
        used[ch].add(round(t2 + es, 1))
    out, hits, n = [], dict(hits), 0
    for t, ch, lg in arrs:
        alt = SIDE_SWAP_8B.get(ch)
        if alt is None or (ch, round(t, 2)) in hits:
            out.append((t, ch, lg))
            continue
        if (alt, round(t, 2)) in hits:       # 플레이 중에 이미 바로잡은 노트 (Matcher._swap_press): 채널 이름만 맞춤
            out.append((t, alt, lg))
            continue
        own = [d for d in downs.get(ch, []) if abs(d - t) <= RESCUE_KEY_MS and round(d, 1) not in used[ch]]
        cand = [d for d in downs.get(alt, []) if abs(d - t) <= RESCUE_KEY_MS and round(d, 1) not in used[alt]]
        if own or not cand:
            out.append((t, ch, lg))
            continue
        d = min(cand, key=lambda v: abs(v - t))
        out.append((t, alt, lg))
        hits[(alt, round(t, 2))] = d - t
        used[alt].add(round(d, 1))
        n += 1
    out.sort()
    return out, hits, n


SIDE_COVER = {"L1": "TL", "L2": "TL", "L3": "TL", "L4": "TR", "L5": "TR", "L6": "TR"}


def prune_long_tails(arrs, keys, hits, cfg, mode):
    """8B, 인식 세대 2부터의 곡 끝 정리: 이미 친 롱노트를 그대로 누르고 있는 동안 같은 레인에 또 생긴 짝 없는 롱노트 = 그 롱노트의
    몸통 조각 → 뺌. '키를 안 눌렀다'는 근거로 쓰지 않는다 (못 친 진짜 노트가 놓침에서 사라지지 않게).
    반환: (arrs, hits, 뺀 수, 0) — prune_side_fakes와 같은 모양"""
    if mode != "8B" or not arrs:
        return arrs, hits, 0, 0
    heads = defaultdict(set)                     # 레인 → 친 롱노트의 누른 시각
    for t, ch, lg in arrs:
        e = hits.get((ch, round(t, 2)))
        if lg and e is not None:
            heads[ch].add(round(t + e, 1))
    spans = _key_times(sorted(keys), cfg, mode)[1]
    out = [(t, ch, lg) for t, ch, lg in arrs
           if not (lg and (ch, round(t, 2)) not in hits
                   and any(a < t <= b and any(abs(a - x) <= 0.2 for x in heads[ch]) for a, b in spans[ch]))]
    return out, hits, len(arrs) - len(out), 0


def prune_side_fakes(arrs, keys, hits, cfg, mode):
    """8B 전용, 곡이 끝난 뒤 채보 정리: 사이드(주황 반폭) 노트 때문에 생긴 가짜 노트를 빼고, 놓친 사이드 노트를 되살린다.
    - 같은 레인 키를 0.12초 넘게 누르고 있는 동안 생긴 노트 = 누르고 있는 롱노트 몸통 → 뺌
    - 사이드 키를 누르는(누르고 있는) 순간 그쪽 절반 레인에 생겼는데 그 레인 키는 안 누른 노트
      = 사이드 노트를 레인 노트로 잘못 본 것 → 뺌. 그 시각에 사이드 노트가 안 잡혀 있으면 사이드 노트로 바꿔 넣음
    (ez2pattern 실제 채보 대조: The Castle of Báthory 8B SC의 '없는데 만든 노트' 57개 중 47개가 이 경우)
    반환: (arrs, hits, 뺀 수, 사이드로 바꾼 수)"""
    if mode != "8B" or not arrs:
        return arrs, hits, 0, 0
    downs, spans = _key_times(sorted(keys), cfg, mode)
    def held(ch, t, pre):
        return any(a <= t - pre and b >= t for a, b in spans.get(ch, ()))

    side_t = {c: sorted(t for t, ch, _ in arrs if ch == c) for c in ("TL", "TR")}
    lane_t = defaultdict(list)
    for t, ch, _ in arrs:
        lane_t[ch].append(t)
    for ch in lane_t:
        lane_t[ch].sort()
    ORDER = ["L1", "L2", "L3", "L4", "L5", "L6"]

    def bleed(ch, t):
        """양옆 레인(또는 한쪽 옆 레인 + 그쪽 사이드)에 같은 순간 노트가 있음 = 옆 노트 빛이 번져 보인 것일 수 있음"""
        if ch not in ORDER:
            return False
        i = ORDER.index(ch)
        nb = [ORDER[k] for k in (i - 1, i + 1) if 0 <= k < 6]
        on = sum(1 for c in nb if near(lane_t.get(c, []), t, 8.0))
        side_on = near(side_t.get(SIDE_COVER[ch], []), t, 8.0)
        return on >= 2 or (on >= 1 and side_on)
    hits = dict(hits)
    out, n_drop, n_side = [], 0, 0
    js_c = float((cfg or {}).get("judge_setting_ms", 0)) + float((cfg or {}).get("calib_ms", 0.0))
    for t, ch, lg in arrs:
        # 옆 노트가 번져 생긴 가짜: 양옆 레인(또는 옆 레인 + 그쪽 사이드)과 같은 순간인데 그 레인 키를 그 순간 안 누름
        # (치는 사람은 보통 판정 기준 ±70ms 안에 누름. 빽빽한 곡에선 0.15초 안에 우연히 누른 키가 있어서 좁게 봄)
        if bleed(ch, t) and not near(downs.get(ch, []), t - js_c, 70.0):
            n_drop += 1
            hits.pop((ch, round(t, 2)), None)
            continue
        if near(downs.get(ch, []), t, 150.0):
            out.append((t, ch, lg))
            continue
        cv = SIDE_COVER.get(ch)
        body = held(ch, t, 120.0)
        side = cv is not None and (held(cv, t, 0.0) or near(downs.get(cv, []), t, 150.0))
        if not (body or side):
            out.append((t, ch, lg))
            continue
        n_drop += 1
        hits.pop((ch, round(t, 2)), None)
        if side and not body and near(downs.get(cv, []), t, 150.0) and not near(side_t[cv], t, 60.0):
            d = min(downs[cv], key=lambda v: abs(v - t))
            out.append((t, cv, False))
            hits[(cv, round(t, 2))] = d - t
            bisect.insort(side_t[cv], t)
            n_side += 1
    out.sort()
    return out, hits, n_drop, n_side


def _grid_fit(gaps, bpms, with_dev=False):
    """간격들이 이 BPM의 16분·24분·32분 격자에 얼마나 맞는지 (점수, 복잡도[, 평균 어긋남])"""
    tick = (60000.0 / bpms / 48.0)[:, None]        # 한 박 = 48칸 (16분=12, 24분=8, 32분=6)
    nb, ng = len(bpms), len(gaps)
    raw, cx, dv = np.empty(nb), np.empty(nb), np.empty(nb)
    # BPM을 조금씩 나눠 같은 자리에 계산 (한꺼번에 하면 큰 배열을 매번 새로 잡느라 3배 느림. 값은 완전히 같음)
    step = max(1, 24576 // max(1, ng))
    q, d, dev = np.empty((step, ng)), np.empty((step, ng)), np.empty((step, ng))

    def off(k, r, out, m):
        """r이 k칸 격자에서 벗어난 만큼 |r - k * 반올림(r / k)| → out"""
        np.multiply(np.rint(np.divide(r, k, out=q[:m]), out=q[:m]), k, out=q[:m])
        return np.abs(np.subtract(r, q[:m], out=out), out=out)
    for i in range(0, nb, step):
        tk = tick[i:i + step]
        m = len(tk)
        r = gaps[None, :] / tk
        a, b = off(6.0, r, dev[:m], m), off(8.0, r, d[:m], m)
        a = np.multiply(np.minimum(a, b, out=a), tk, out=a)
        raw[i:i + m] = np.count_nonzero(a <= GRID_TOL_MS, axis=1) / ng      # 격자에서 몇 ms 안에 떨어지는 간격 비율
        b = np.multiply(off(12.0, r, b, m), tk, out=b)
        cx[i:i + m] = np.count_nonzero(b > GRID_TOL_MS, axis=1) / ng        # 16분 격자 밖(셋잇단·32분) 비율
        if with_dev:
            dv[i:i + m] = np.minimum(a, GRID_TOL_MS, out=a).mean(axis=1)
    # BPM이 높을수록 격자가 촘촘해 우연히 맞는 비율도 커지므로 그만큼 빼고 본다 (한 박 24칸 중 6자리 × 허용 폭)
    chance = np.minimum(0.95, GRID_TOL_MS / (2.0 * tick[:, 0]))
    score = (raw - chance) / (1.0 - chance)
    if with_dev:
        return score, cx, dv
    return score, cx


def _beat_unit(t, res):
    """같은 리듬은 BPM의 절반·두 배로도 맞는다 → 가장 흔한 빠른 간격이 16분이 되는 쪽으로 (사용자: 105의 32분 = 210의 16분).
    절반·두 배를 빼고 같은 BPM인 구간끼리 모아 한 번에 정한다 (한 곡 안에서 140과 280이 섞이지 않게)"""
    gaps = np.diff(t)
    ok = (gaps > 25.0) & (gaps < 2000.0)
    out, done = list(res), [False] * len(res)
    for i, w in enumerate(res):
        if done[i]:
            continue
        same = [j for j, v in enumerate(res) if not done[j] and abs((math.log2(v[2] / w[2]) + 0.5) % 1.0 - 0.5) < 0.012]
        m = np.zeros(len(gaps), bool)
        for j in same:
            done[j] = True
            m |= (t[1:] >= res[j][0]) & (t[1:] < res[j][1])
        g = gaps[m & ok]

        def count(bpm, beat):
            return int(np.count_nonzero(np.abs(g - beat * 60000.0 / bpm) <= GRID_TOL_MS))
        b = Counter(round(res[j][2], 1) for j in same).most_common(1)[0][0]
        while b / 2 >= 118.0 and count(b, 1 / 2) > count(b, 1 / 4):       # 8분이 더 많음 → 절반
            b /= 2
        while b * 2 < 300.0 and count(b, 1 / 8) > count(b, 1 / 4):        # 32분이 더 많음 → 두 배
            b *= 2
        for j in same:
            out[j] = (res[j][0], res[j][1], b, res[j][3])
    return out


def beat_grid(times, win=8000.0, step=4000.0):
    """곡 안 시간 구간별 BPM 추정 → [(구간 시작, 끝, BPM, 맞는 정도)].
    변속곡도 구간마다 따로 잡는다. 같은 패턴이 BPM과 상관없이 같은 이름(몇 분음표)으로 묶이게 하는 데 쓴다."""
    t = np.asarray(sorted(times), dtype=float)
    if len(t) > 1:                            # 거의 같이 도달한 노트는 묶음의 가운데 시각 하나로
        t = np.array([np.median(x) for x in np.split(t, np.flatnonzero(np.diff(t) > GRID_MERGE_MS) + 1)])
    if len(t) < 12:
        return []
    bpms = np.arange(60.0, 400.0, 0.1)        # (맞는 범위를 찾은 뒤 0.02 간격으로 다시 다듬음)
    out = []
    a = t[0]
    while a < t[-1]:
        sel = t[(t >= a) & (t < a + win)]
        if len(sel) >= 8:
            g = np.diff(sel)
            g = g[(g > 25.0) & (g < 2000.0)]
            if len(g) >= 6:
                sc, cx = _grid_fit(g, bpms)
                best = float(sc.max())
                ok = np.where(sc >= best - 0.03)[0]
                # 같은 리듬이 BPM 절반·두 배로도 맞으므로: 디맥에서 흔한 118~300 안에서, 16분 격자로 가장 단순하게
                # 읽히는 것(셋잇단·32분이 적은 것), 비슷하면 낮은 BPM
                inr = ok[(bpms[ok] >= 118.0) & (bpms[ok] < 300.0)]
                inr = inr if len(inr) else ok
                i = inr[cx[inr] <= cx[inr].min() + 0.05][0]      # bpms가 커지는 순서라 맨 앞 = 가장 낮은 BPM
                # 맞는 범위 안에서 어긋남이 가장 작은 BPM으로 다듬기
                near_ = np.arange(bpms[i] * 0.96, bpms[i] * 1.04, 0.02)
                s2, _, dv = _grid_fit(g, near_, True)
                good = s2 >= s2.max() - 0.02
                j = int(np.argmin(np.where(good, dv, 1e9)))
                out.append((float(a), float(a + win), float(near_[j]), float(s2[j]), g))
        a += step
    # 같은 리듬은 4/3배·3/2배·2배 BPM으로도 맞을 수 있고(16분 ↔ 셋잇단), 노트가 드문 구간은 엉뚱한 BPM도 우연히 맞는다.
    # 그래서 곡에서 가장 많이 잡힌 BPM부터 차례로, 그 BPM이 구간에 거의 똑같이 맞으면 그것으로 통일한다.
    # (진짜 변속 구간은 그 BPM이 안 맞으므로 그대로 남는다)
    cnt = defaultdict(int)
    for w in out:
        if w[3] >= GRID_MIN_SCORE:
            cnt[round(w[2] * 2) / 2] += 1
    common = [b for b, _ in sorted(cnt.items(), key=lambda kv: -kv[1])[:4]]
    res = []
    for a, b, bpm, sc, g in out:
        for ci, cb in enumerate(common):
            if abs(cb - bpm) < 0.6:
                break
            s3, _ = _grid_fit(g, np.array([cb], dtype=float))
            if s3[0] >= sc - (0.12 if ci == 0 else 0.05) and s3[0] >= GRID_MIN_SCORE - 0.1:
                bpm, sc = float(cb), float(s3[0])
                break
        res.append((a, b, bpm, sc))
    return _beat_unit(t, res)


def beat_at(grid, t):
    """시각 t의 (BPM, 맞는 정도) — 겹치는 구간 중 가장 잘 맞는 것. 없으면 (None, 0)"""
    best = (None, 0.0)
    for a, b, bpm, sc in grid:
        if a <= t < b and sc > best[1]:
            best = (bpm, sc)
    return best


NOTE_VALUE = [(1 / 8, "32분"), (1 / 6, "24분"), (1 / 4, "16분"), (1 / 3, "셋잇단 8분"), (1 / 2, "8분"),
              (2 / 3, "셋잇단 4분"), (3 / 4, "점8분"), (1.0, "4분"), (2.0, "2분")]


def note_value(beats):
    """박 단위 간격 → '16분' 같은 이름 (가장 가까운 것, 4% 안쪽만)"""
    if beats is None:
        return None
    v, nm = min(NOTE_VALUE, key=lambda x: abs(math.log(beats / x[0])))
    return nm if abs(beats / v - 1.0) <= 0.04 else None


# ------------------------------------------------------------------ 통계 도우미
def _stats(e, miss=0):
    e = np.asarray(e, dtype=float)
    n = len(e)
    if n == 0:
        return {"n": 0, "miss": int(miss), "mean": 0.0, "sd": 0.0, "se": 0.0, "abs": 0.0, "out": 0.0}
    # 흔들림 = (84백분위 - 16백분위) / 2 — 앱의 다른 곳과 같은 정의. 몇 개 튄 노트에 덜 휘둘린다
    if n >= 10:
        p16, p84 = np.percentile(e, [16, 84])
        sd = float((p84 - p16) / 2.0)
    else:
        sd = float(e.std(ddof=1)) if n > 1 else 0.0
    # 평균은 튄 노트까지 넣어 재므로, 평균의 오차(se)도 튄 노트까지 넣은 흔들림으로 (sd로 재면 가끔 크게 튀는 사람에게 우연한 차이가 진짜로 보임)
    return {"n": int(n), "miss": int(miss), "mean": float(e.mean()), "sd": sd,
            "se": float(e.std(ddof=1)) / math.sqrt(n) if n > 1 else 0.0,
            "abs": float(np.abs(e).mean()), "out": 0.0}


def _var(s):
    """평균을 잰 값의 오차 제곱"""
    return s["se"] ** 2 if "se" in s else s["sd"] ** 2 / max(1, s["n"])


def _cmp(a, b):
    """a 그룹이 기준 b와 비교해 평균이 얼마나 다른지 (차이, z)"""
    if a["n"] < 2 or b["n"] < 2:
        return 0.0, 0.0
    d = a["mean"] - b["mean"]
    se = math.sqrt(_var(a) + _var(b)) or 1e-9
    return d, d / se


def _expect_spread(sizes, sd):
    """노트마다 따로(독립적으로) 흔들릴 때 동치 안 '가장 이른 것~가장 늦은 것' 차이의 중앙값 (모의실험)"""
    if not sizes or sd <= 0:
        return 0.0
    rng = np.random.default_rng(0)
    ks = rng.choice(np.array(sizes), 3000)
    x = rng.normal(0, sd, (3000, int(max(sizes))))
    r = [float(np.ptp(x[i, :k])) for i, k in enumerate(ks)]
    return float(np.median(r))


def _robust_mean(v):
    """(평균, 개수, 흔들림) — 크게 튄 값은 가장자리로 눌러서"""
    v = np.asarray(v, dtype=float)
    if len(v) < 2:
        return (float(v.mean()) if len(v) else 0.0, len(v), 0.0)
    md = float(np.median(v))
    p16, p84 = np.percentile(v, [16, 84])
    r = max(2.0, float(p84 - p16) / 2.0)
    w = np.clip(v, md - 3 * r, md + 3 * r)
    return (float(w.mean()), len(v), float(w.std(ddof=1)))


def fmt(v):
    """빠름·늦음 오차 (빨리 = +)"""
    return signed(v)


def fmt_gap(v):
    """누른 간격과 악보 간격의 차이 (길면 +). 빠름·늦음이 아니므로 뒤집지 않음"""
    return "%+.1f" % v


# 값에 빠름·늦음 방향이 들어 있는 오답 (지난번과 견줄 때 fmt로 보여 줌)
_SIGNED_FX = ("bias", "rush", "lag", "jack_drift", "long_press", "drift_song")


# ------------------------------------------------------------------ 분석
DWELL_LONG = 0.5     # 다음 노트(같은 레인)까지 간격의 이 비율 넘게 누르고 있으면 '오래 누름'
DWELL_SHORT = 0.35   # 이보다 짧으면 '짧게 뗌'
DWELL_BINS = ((60.0, 150.0), (150.0, 250.0), (250.0, 400.0))   # 간격이 비슷한 것끼리 비교


def _dwell_stats(pairs):
    """오래 누른 뒤 다음 노트 오차 − 짧게 뗀 뒤 다음 노트 오차 (간격 구간별로 나눠 가중 평균, 크게 튄 값은 눌러서)"""
    num = den = var = 0.0
    nl = ns = 0
    longs, shorts = [], []
    for lo, hi in DWELL_BINS:
        L = [b["e"] for g, r, b in pairs if lo <= g < hi and r >= DWELL_LONG]
        S = [b["e"] for g, r, b in pairs if lo <= g < hi and r < DWELL_SHORT]
        if len(L) >= 6 and len(S) >= 6:
            L_, S_ = np.clip(L, -60, 60), np.clip(S, -60, 60)
            w = 1.0 / (1.0 / len(L_) + 1.0 / len(S_))
            num += w * (float(np.mean(L_)) - float(np.mean(S_)))
            den += w
            var += w * w * (float(np.var(L_)) / len(L_) + float(np.var(S_)) / len(S_))
            nl += len(L_)
            ns += len(S_)
            longs += list(L_)
            shorts += list(S_)
    if den <= 0:
        return None
    return {"d": num / den, "se": (var ** 0.5) / den or 1e-9, "n_long": nl, "n_short": ns,
            "long_mean": float(np.mean(longs)), "short_mean": float(np.mean(shorts))}


# ------------------------------------------------------------------ 패턴 모양 (진입·몰아침·순서·뭉개짐)
SHAPE_COLLAPSE = 0.35   # 악보 간격의 이 비율보다 붙여 누르면 '동시치기처럼 뭉개짐'


def _phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _shape(runs_, bias, sd_pair):
    """패턴 덩어리들(노트 순서대로) → 모양 통계.
    오차는 레인마다의 평소 치우침(bias)을 빼고 본다: '레인 1이 원래 늦다'를 '계단 진입이 늦다'로 착각하지 않게.
    - entry: 첫 노트 - 나머지 평균 (덩어리마다)
    - rush: 둘째 노트 → 마지막 노트 누른 간격 - 악보 간격 (음수 = 몰아침)
    - flip: 뒤 노트를 먼저 누름 / coll: 악보 간격의 SHAPE_COLLAPSE 안으로 붙여 누름 — 흔들림만으로 생길 개수(exp)와 비교
    - tr: 레인 a→b 넘어갈 때마다 간격 오차"""
    def adj(x):
        return x["e"] - bias.get(x["ch"], 0.0)
    ent, rush, lens = [], [], []
    flip = coll = 0
    e_flip = e_coll = 0.0
    npair = 0
    tr = defaultdict(lambda: {"res": [], "g": [], "bad": 0, "fl": 0, "co": 0, "exp": 0.0, "where": [], "tt": [], "bt": []})
    t_ent, t_body, t_bad = [], [], []
    for r in runs_:
        hs = [x for x in r if x["hit"]]
        if len(hs) != len(r):
            continue
        lens.append(len(r))
        if len(r) >= 4:
            ent.append(adj(r[0]) - float(np.mean([adj(x) for x in r[1:]])))
            rush.append(adj(r[-1]) - adj(r[1]))
            t_ent.append(r[0]["t"])
            t_body.extend(x["t"] for x in r[1:])
        for a, b in zip(r, r[1:]):
            g = b["t"] - a["t"]
            if g <= 0:
                continue
            pg = b["press"] - a["press"]
            mb = bias.get(b["ch"], 0.0) - bias.get(a["ch"], 0.0)
            pf = _phi(-(g + mb) / sd_pair)
            pc = max(0.0, _phi((SHAPE_COLLAPSE * g - g - mb) / sd_pair) - pf)
            npair += 1
            e_flip += pf
            e_coll += pc
            k = a["ch"] + ">" + b["ch"]
            d = tr[k]
            d["res"].append(adj(b) - adj(a))
            d["g"].append(g)
            d["tt"].extend((a["t"], b["t"]))
            d["exp"] += pf + pc
            if pg < 0:
                flip += 1
                d["fl"] += 1
            elif pg < SHAPE_COLLAPSE * g:
                coll += 1
                d["co"] += 1
            if pg < SHAPE_COLLAPSE * g:
                d["bad"] += 1
                d["where"].append(a["t"])
                d["bt"].extend((a["t"], b["t"]))
                t_bad.extend((a["t"], b["t"]))
    out = {"runs": len(lens), "len": float(np.mean(lens)) if lens else 0.0, "pairs": npair,
           "t_ent": t_ent, "t_body": t_body, "t_bad": t_bad,
           "flip": flip, "e_flip": e_flip, "coll": coll, "e_coll": e_coll, "tr": {}}
    for nm, v in (("entry", ent), ("rush", rush)):
        if len(v) >= 2:
            m, n, sd = _robust_mean(v)
            out[nm] = {"n": n, "mean": m, "se": (sd / math.sqrt(n)) if n else 0.0}
    for k, d in tr.items():
        if len(d["res"]) >= 2:
            m, n, sd = _robust_mean(d["res"])
            out["tr"][k] = {"n": n, "mean": m, "se": sd / math.sqrt(n), "gap": float(np.median(d["g"])),
                            "bad": d["bad"], "fl": d["fl"], "co": d["co"],
                            "exp": d["exp"], "where": d["where"], "tt": d["tt"], "bt": d["bt"]}
    return out


# ------------------------------------------------------------------ analyze 구역들 (analyze가 차례로 부름)

def _an_chords(beats, beats_m, groups, gt):
    """analyze 구역: 동치 패턴(이어지는 동시치기) 붙이기"""
    # 동치 패턴 = 동시치기가 계속 이어지는 곳 (동시치기가 사이에 단타 없이, 8분 간격 이하로 한 마디 이상 연달아).
    # 폭타 안에 한두 번 섞인 동시치기는 폭타로 본다
    def chord_gap_ok(gp, t):
        b = beats_m(gp, t)                       # 그 자리 박자, 없으면 곡의 주 BPM (임의 ms 기준 없음)
        return (b <= 0.55) if b is not None else gp <= 400.0
    run_ = []

    def flush_chords():
        # 동치 패턴은 한 마디(4박) 정도는 이어져야 함 (사용자): 첫 동치~마지막 동치 + 한 칸이 3.5박 이상
        if len(run_) >= 3:
            sp_ = gt[run_[-1]] - gt[run_[0]]
            st_ = (gt[run_[-1]] - gt[run_[-2]]) if len(run_) >= 2 else 0.0
            b_ = beats(sp_ + st_, gt[run_[0]])
            if (b_ is not None and b_ < 3.5) or (b_ is None and len(run_) < 8):
                return
            for gj in run_:
                mm = [x for x in groups[gj] if x["ch"].startswith("L")]
                for x in mm:
                    x["tags"].add("chord2" if len(mm) == 2 else "chord3")
    for gi, g in enumerate(groups):
        nm = sum(1 for x in g if x["ch"].startswith("L"))
        if nm >= 2 and run_ and gi == run_[-1] + 1 and chord_gap_ok(gt[gi] - gt[gi - 1], gt[gi]):
            run_.append(gi)
        else:
            flush_chords()
            run_ = [gi] if nm >= 2 else []
    flush_chords()


def _an_jacks(N, beats, beats_m):
    """analyze 구역: 같은 레인 연타 붙이기"""
    # 같은 레인 연타: 같은 레인 노트가 12분·16분 같은 빠른 간격으로 3개 이상 이어질 때만 (2개짜리는 연타로 안 봄)
    # 연타 사슬 안 순서(jack_pos): 첫 노트 1, 다시 누르는 노트 2, 3 … — 'jack' 태그는 다시 누르는 노트에만
    def jack_gap_ok(gp, t):
        b = beats_m(gp, t)                       # 12분·16분(1/3박 이하)만 — 그 자리 박자, 없으면 곡의 주 BPM
        return (b <= 0.36) if b is not None else gp <= FAST_GAP
    for x in N:
        x["jack_pos"] = 0
    chains = defaultdict(list)
    for x in N:
        if not x["ch"].startswith("L"):
            continue
        c_ = chains[x["ch"]]
        if c_ and c_[-1] and jack_gap_ok(x["t"] - c_[-1][-1]["t"], x["t"]):
            c_[-1].append(x)
        else:
            c_.append([x])
    for ch_, cs_ in chains.items():
        for c_ in cs_:
            if len(c_) < 3:
                continue
            for i_, x in enumerate(c_):
                x["jack_pos"] = i_ + 1
                if i_ >= 1:
                    x["tags"].add("jack")
                    x["jack_gap"] = x["t"] - c_[i_ - 1]["t"]
                    x["jack_nv"] = note_value(beats(x["jack_gap"], x["t"]))


def _side(x):
    """그 노트를 치는 손: 트리거·사이드는 왼쪽(TL·SL)이면 왼손, 오른쪽이면 오른손"""
    return {"TL": "왼손", "SL": "왼손", "TR": "오른손", "SR": "오른손"}.get(x["ch"], x["hand"])


def _an_trills(N, beats_m, groups, mode):
    """analyze 구역: 트릴·레이저·계단 찾기"""
    # 단일 레인 묶음의 흐름에서 트릴·계단 찾기
    singles = [(gi, g[0]) for gi, g in enumerate(groups) if len(g) == 1 and g[0]["ch"].startswith("L")]

    def runs(pred, minlen):
        out, cur = [], []
        for k in range(len(singles)):
            if cur and pred(cur, singles[k]):
                cur.append(singles[k])
            else:
                if len(cur) >= minlen:
                    out.append(cur)
                cur = [singles[k]]
        if len(cur) >= minlen:
            out.append(cur)
        return out

    def lane(x):
        return int(x["ch"][1:])

    # 트릴 (v0.6.2, 사용자 정의): 두 레인을 16분음표 이상(16·24·32분…)으로 A-B-A-B 번갈아 치기, 4개 이상.
    #  - 손은 상관없음 (43434343 / 양손 / 한 손 모두). 중간에 다른 레인 노트가 한두 개 끼어도 이어짐.
    #  - 다른 레인을 롱노트로 잡은 채(예: 1·5 잡고 24242424) 치는 것도 트릴.
    def is16(gap, t):
        b_ = beats_m(gap, t)
        return (b_ <= 0.27) if b_ is not None else gap <= 125.0
    LN = [x for x in N if x["ch"].startswith("L")]
    trills = []
    in_tr = set()
    MAX_EXTRA = 2
    i = 0
    while i < len(LN):
        x0 = LN[i]
        if id(x0) in in_tr:
            i += 1
            continue
        A = x0["ch"]
        # 짝 B: 다음 A 노트보다 먼저, 16분 안에 오는 다른 레인 (같은 시각 동치는 빼고)
        best = None
        for k in range(i + 1, min(len(LN), i + 6)):
            y = LN[k]
            if y["t"] - x0["t"] <= 1.0:
                continue
            if y["ch"] == A or not is16(y["t"] - x0["t"], y["t"]):
                break
            best = k
            break
        if best is None:
            i += 1
            continue
        B = LN[best]["ch"]
        run_ = [x0, LN[best]]
        exp, other, k, extra = A, B, best + 1, 0
        while k < len(LN):
            y = LN[k]
            last = run_[-1]
            if y["t"] - last["t"] <= 1.0 and y["ch"] not in (A, B):
                k += 1                                    # 짝 노트와 같이 오는 동치: 상관없음
                continue
            if y["ch"] == exp and is16(y["t"] - last["t"], y["t"]):
                run_.append(y)
                exp, other = other, exp
                extra = 0
                k += 1
                continue
            if y["ch"] == other or y["t"] - last["t"] > 400.0:
                break                                     # 같은 레인이 두 번 / 너무 벌어짐
            extra += 1                                    # 다른 레인 노트가 끼어듦
            if extra > MAX_EXTRA:
                break
            k += 1
        # 길이 기준 (사용자): 16분은 4세트(ABABABAB, 8개)부터, 24분·32분처럼 더 빠르면 3세트(6개)부터 트릴
        gaps_ = [b_["t"] - a_["t"] for a_, b_ in zip(run_, run_[1:])]
        g_med = float(np.median(gaps_)) if gaps_ else 1e9
        bm_ = beats_m(g_med, run_[0]["t"])
        need = 6 if (bm_ is not None and bm_ <= 0.2) or (bm_ is None and g_med <= 60.0) else 8
        if len(run_) >= need:
            trills.append([(x_.get("gi", 0), x_) for x_ in run_])
            for x_ in run_:
                in_tr.add(id(x_))
            i = LN.index(run_[-1]) if False else i + 1
        else:
            i += 1
    # 레이저 (사용자, 5B): 가운데 레인은 키 두 개(양손 검지)를 같이 쓰므로, 가운데 레인 16분 이상 연타가 길게(16분 8개·
    # 더 빠르면 6개 이상) 이어지면 양손을 번갈아 치는 '레이저'로 봄 (연타가 아님, 트릴과도 따로 셈)
    lasers = []
    if mode == "5B":
        cur_c = []
        for x in [y for y in LN if y["hand"] == "가운데"] + [None]:
            if x is not None and cur_c and is16(x["t"] - cur_c[-1]["t"], x["t"]):
                cur_c.append(x)
                continue
            if len(cur_c) >= 6:
                g_med = float(np.median([b_["t"] - a_["t"] for a_, b_ in zip(cur_c, cur_c[1:])]))
                bm_ = beats_m(g_med, cur_c[0]["t"])
                need = 6 if (bm_ is not None and bm_ <= 0.2) or (bm_ is None and g_med <= 60.0) else 8
                if len(cur_c) >= need:
                    lasers.append(cur_c)
                    for x_ in cur_c:
                        x_["tags"].discard("jack")
                        x_["jack_pos"] = 0
            cur_c = [x] if x is not None else []
    for r in lasers:
        for x in r:
            x["tags"].add("laser")
    for r in trills:
        hs_ = {x["hand"] for _, x in r}
        tg_ = "trill1h" if (hs_ <= {"왼손"} or hs_ <= {"오른손"}) else "trill2h" if hs_ == {"왼손", "오른손"} else None
        for _, x in r:
            x["tags"].add("trill")
            if tg_:
                x["tags"].add(tg_)

    # 양손 트릴 (2026-12-26 사용자: 디오메데스): 왼손·오른손이 16분 이상으로 번갈아 나오면서 두 칸 전과 레인이 절반 이상 겹치는 곳.
    # 동치·트리거가 섞이거나 레인이 조금씩 옮겨 가도(12-56-12-45…) 트릴. 레인이 계속 흘러가면 폭타.
    # 트리거도 트릴로 셈 (사용자): 레인과 판정 차이가 0.2ms쯤이라(판정선 실험) 평균·손 비교에도 같이 넣음
    def one_hand(g):
        h = {_side(x) for x in g}
        return h.pop() if len(h) == 1 and h <= {"왼손", "오른손"} else None
    sides = [one_hand(g) for g in groups]
    chs = [{x["ch"] for x in g} for g in groups]
    ts_ = [g[0]["t"] for g in groups]
    a = 0
    for k in range(1, len(groups) + 1):
        if k < len(groups) and sides[k] and sides[k - 1] and sides[k] != sides[k - 1] and is16(ts_[k] - ts_[k - 1], ts_[k]):
            continue
        if k - a >= 6:
            g_med = float(np.median(np.diff(ts_[a:k])))
            bm_ = beats_m(g_med, ts_[a])
            need = 6 if (bm_ is not None and bm_ <= 0.2) or (bm_ is None and g_med <= 60.0) else 8
            same = sum(1 for j in range(a + 2, k) if chs[j] & chs[j - 2])
            if k - a >= need and same * 2 >= k - a - 2:
                for g in groups[a:k]:
                    for x in g:
                        if x["ch"].startswith("L") or x["ch"] in ("TL", "TR"):
                            x["alt"] = True
                            x["tags"].discard("trill1h")
                            x["tags"].update(("trill", "trill2h"))
        a = k

    def stair_pred(cur, nx):
        gi, x = nx
        pgi, p = cur[-1]
        if gi != pgi + 1 or not is16(x["t"] - p["t"], x["t"]):     # 고속 계단: 16분 이상만 (8분 계단은 계단으로 안 봄)
            return False
        d = lane(x) - lane(p)
        if abs(d) != 1:
            return False
        if len(cur) >= 2:
            return d == lane(p) - lane(cur[-2][1])
        return True

    stairs = runs(stair_pred, 4)          # 고속 계단: 한 방향 4개 이상 (3개짜리 16분은 그냥 폭타)
    return is16, lane, runs, stairs, trills


def _an_drrr(beats, beats_m, groups, gt, lane, stairs):
    """analyze 구역: 드르륵·고속 계단 붙이기"""
    # 드르륵 (사용자): 32분음표 이상(1/8박 이하) 간격으로 이어지는 노트 3개 이상 — 짧은 것도 긴 것도.
    # 32분 계단·흐름은 드르륵으로 보고 계단·폭타에서 뺌 (32분 트릴은 트릴로 둠)
    def is32(gap, t):
        b_ = beats_m(gap, t)
        return (b_ <= 0.145) if b_ is not None else gap <= 45.0
    drrr_runs, cur_d = [], []
    for gi in range(len(groups)):
        mm = [x for x in groups[gi] if x["ch"].startswith("L")]
        if not mm:
            continue
        if cur_d and gi == cur_d[-1] + 1 and is32(gt[gi] - gt[gi - 1], gt[gi]):
            cur_d.append(gi)
        else:
            if len(cur_d) >= 3:
                drrr_runs.append(cur_d)
            cur_d = [gi]
    if len(cur_d) >= 3:
        drrr_runs.append(cur_d)
    drrr_ids = set()
    for r in drrr_runs:
        xs_ = [x for gj in r for x in groups[gj] if x["ch"].startswith("L")]
        if sum(1 for x in xs_ if x["tags"] & {"trill", "laser"}) >= len(xs_) / 2:
            continue
        for x in xs_:
            x["tags"].add("drrr")
            drrr_ids.add(id(x))
    stairs = [r for r in stairs if sum(1 for _, x in r if id(x) in drrr_ids) < len(r) / 2]
    for r in stairs:
        d = lane(r[1][1]) - lane(r[0][1])
        for _, x in r:
            x["tags"].add("stair")
            x["stair_dir"] = d

    # 계단: 고속(1/6박 이하 또는 60 ms 이하 간격). 대계단은 아래 왕복 계단에서 정함
    for r in stairs:
        gaps_ = [b["t"] - a["t"] for (_, a), (_, b) in zip(r, r[1:])]
        g_med = float(np.median(gaps_))
        b_ = beats(g_med, r[0][1]["t"])
        fast_ = (b_ is not None and b_ <= 0.17) or (b_ is None and g_med <= 60.0)
        for _, x in r:
            if fast_:
                x["tags"].add("fstair")
    return drrr_ids, stairs


def _an_others(beats, drrr_ids, groups, gt, is16, is_fast, lane, nl, runs):
    """analyze 구역: 왕복 계단·대계단·겹계단·알약·즈레·축 붙이기"""
    # --- 그 밖의 패턴: 왕복 계단·대계단 / 겹계단 / 알약 / 즈레 / 축 / 폴리리듬
    # 왕복 계단 (사용자: 계단에 넣음): 옆 레인으로 16분 이상 이어지다 방향이 꺾이는 계단 (3레인 이상, 5개 이상)
    # 대계단 (사용자): 그중 모든 레인을 순서대로 지나고, 끝 레인(1번·마지막)에서만 꺾이는 것 (예: 12345432123454321)
    def zig_pred(cur, nx):
        gi, x = nx
        pgi, p = cur[-1]
        return gi == pgi + 1 and is16(x["t"] - p["t"], x["t"]) and abs(lane(x) - lane(p)) == 1
    for r in runs(zig_pred, 5):
        ls = [lane(x) for _, x in r]
        if len(set(ls)) < 3:                         # 두 레인만 오가면 트릴
            continue
        turns = [i for i in range(1, len(ls) - 1) if (ls[i] - ls[i - 1]) * (ls[i + 1] - ls[i]) < 0]
        if not turns:
            continue
        if sum(1 for _, x in r if id(x) in drrr_ids) >= len(r) / 2:
            continue                                 # 32분이면 드르륵
        big_ = min(ls) == 1 and max(ls) == nl and all(ls[i] in (1, nl) for i in turns)
        for _, x in r:
            x["tags"].add("stair")
            x["tags"].add("spiral")
            if big_:
                x["tags"].add("bigstair")
        for i in turns:
            r[i][1]["tags"].add("turn")

    mains = [[x for x in g if x["ch"].startswith("L")] for g in groups]
    dr, pl = [], []
    for gi in range(len(groups)):
        m = mains[gi]
        ok = False
        if len(m) == 2 and gi > 0 and len(mains[gi - 1]) == 2 and is_fast(gt[gi] - gt[gi - 1], gt[gi]):
            a_ = sorted(lane(x) for x in mains[gi - 1])
            b_ = sorted(lane(x) for x in m)
            sh_ = (b_[0] - a_[0], b_[1] - a_[1])
            ok = sh_[0] == sh_[1] and abs(sh_[0]) == 1
            # 겹계단 (사용자): 한 칸 띈 동치(13 24 35 46)가 한 칸씩 같은 방향으로
            if ok and a_[1] - a_[0] == 2 and b_[1] - b_[0] == 2:
                if dr and dr[-1][1] == gi - 1 and dr[-1][2] == sh_[0]:
                    dr[-1] = (dr[-1][0], gi, sh_[0])
                else:
                    dr.append((gi - 1, gi, sh_[0]))
            # 알약 (사용자): 붙은 두 노트(12 23 34 …)가 한 칸씩 옮겨 감 — 한 레인을 이어서 다시 누르므로 연타·가치오시류
            if ok and a_[1] - a_[0] == 1 and b_[1] - b_[0] == 1:
                if pl and pl[-1][1] == gi - 1:
                    pl[-1] = (pl[-1][0], gi)
                else:
                    pl.append((gi - 1, gi))
        # 즈레: 동시치기는 아닌데 아주 붙어 오는 두 노트 (1/6박 이하 또는 45 ms 이하),
        # 앞뒤 노트와는 그 간격의 2배 넘게 떨어져 있어야 함 (빠른 계단·스트림 전체가 즈레로 잡히지 않게)
        if gi > 0 and m and mains[gi - 1]:
            gp_ = gt[gi] - gt[gi - 1]
            b = beats(gp_, gt[gi])
            before_ = gt[gi - 1] - gt[gi - 2] if gi >= 2 else 1e9
            after_ = gt[gi + 1] - gt[gi] if gi + 1 < len(groups) else 1e9
            if (gp_ > CHORD_TOL and ((b is not None and b <= 0.17) or gp_ <= 45.0)
                    and before_ >= 2.0 * gp_ and after_ >= 2.0 * gp_):
                for x in m + mains[gi - 1]:
                    x["tags"].add("zure")
    for g0, g1, _ in dr:
        if g1 - g0 >= 2:                              # 동치 3개 이상이 한 칸씩 옮겨 감
            for gi in range(g0, g1 + 1):
                for x in mains[gi]:
                    x["tags"].add("dstair")
    for g0, g1 in pl:
        if g1 - g0 >= 2:
            for gi in range(g0, g1 + 1):
                for x in mains[gi]:
                    x["tags"].add("pill")
    # 알약폭타 (사용자): 붙은 두 노트 동치가 폭타처럼 16분 이상으로 이어지는 흐름 (폭타와 같은 길이: 8그룹 이상)
    cur_p = []

    def flush_pill(cs):
        if len(cs) >= 8:
            for gj in cs:
                for x in mains[gj]:
                    x["tags"].discard("pill")
                    x["tags"].add("pillstream")
    for gi in range(len(groups)):
        m = mains[gi]
        is_p = len(m) == 2 and abs(lane(m[0]) - lane(m[1])) == 1
        if is_p and cur_p and gi == cur_p[-1] + 1 and is16(gt[gi] - gt[gi - 1], gt[gi]):
            cur_p.append(gi)
            continue
        flush_pill(cur_p)
        cur_p = [gi] if is_p else []
    flush_pill(cur_p)

    for r in runs(lambda cur, nx: nx[0] == cur[-1][0] + 1 and is_fast(nx[1]["t"] - cur[-1][1]["t"], nx[1]["t"])
                  and nx[1]["ch"] != cur[-1][1]["ch"], 6):
        cnt_ = defaultdict(int)
        for _, x in r:
            cnt_[x["ch"]] += 1
        if len(cnt_) < 3:                             # 두 레인만이면 트릴
            continue
        ch_, c_ = max(cnt_.items(), key=lambda kv: kv[1])
        if c_ >= 3 and c_ >= 0.4 * len(r):
            for _, x in r:
                if x["ch"] == ch_:
                    x["tags"].add("axis")


def _an_mixed(N, grid, main_bpm):
    """analyze 구역: 복잡한 박자 찾기"""
    # 복잡한 박자 (사용자): 2분할(8분·16분) 계열과 3분할(셋잇단·24분) 계열이 한 마디 안에 많이 섞여 나오는 곳
    #  - 박은 곡의 주 BPM과 그 간단한 비율 중 16분 격자에 가장 잘 맞는 것 (섞인 구간은 격자가 1.5배 BPM으로 읽히기 쉬움)
    #  - 4박씩 1박씩 밀며, 노트(트리거·사이드 포함)가 가장 많이 맞는 1/24박 격자 위치·BPM(±1.5%)과 정박을 찾음
    #  - 박마다 엇박 노트 자리로 '2'(1/4·1/2박 계열) / '3'(1/3·1/6박 계열) / 'b'(둘 다)
    #    24분 자리가 있는 박의 1/2박 노트는 24분 흐름의 일부(3)
    #  - 2계열 박 2박 이상, 3계열 박 2박 이상이고, 두 계열이 한 박에 같이 있거나 박마다 2번 이상 번갈아 나오면 복잡한 박자
    #    (16분 → 셋잇단으로 한 번 넘어가는 곳, 마디에 한 번 끼는 24분 드르륵은 빠짐)
    #  - 섞인 구간이 한 마디(첫 노트~마지막 노트 3.5박) 이상 이어지는 곳만 남김
    TWO_ = {3, 6, 9, 15, 18, 21}
    THR_ = {4, 8, 16, 20}
    W0_ = {0: 3.0, 12: 2.0, 6: 1.0, 18: 1.0, 8: 1.0, 16: 1.0}
    W24_ = np.zeros(24)
    for k_, v_ in W0_.items():
        W24_[k_] = v_
    ROT24_ = (np.arange(24)[None, :] - np.arange(24)[:, None]) % 24     # [k, m] = (m - k) % 24
    cx_ts = np.array(sorted({round(x["t"], 1) for x in N}))
    cx_beat = None
    if main_bpm and len(cx_ts) >= 40:
        g_ = np.diff(cx_ts)
        g_ = g_[(g_ > 20) & (g_ < 1500)]

        best_ = None
        for rr in (1, 0.5, 2 / 3, 0.75, 4 / 3, 1.5, 2):
            c_ = main_bpm * rr
            if not (118 <= c_ <= 300):
                continue
            cs_ = np.arange(c_ * 0.97, c_ * 1.03, 0.05)
            u_ = (60000.0 / cs_ / 4.0)[:, None]
            r_ = g_ / u_
            fs_ = (np.abs(r_ - np.round(r_)) * u_ <= GRID_TOL_MS).mean(axis=1)      # BPM마다 16분 격자에 맞는 비율
            k_ = int(np.argmax(fs_))
            if best_ is None or fs_[k_] > best_[0] + 0.02 or (abs(fs_[k_] - best_[0]) <= 0.02 and cs_[k_] < best_[1]):
                best_ = (float(fs_[k_]), float(cs_[k_]))
        cx_beat = best_[1] if best_ else None
    SIMPLE_ = {p_ / q_ for p_ in range(1, 5) for q_ in range(1, 5)}
    byt_ = defaultdict(list)
    for x in N:
        if x["ch"].startswith("L"):
            byt_[round(x["t"], 1)].append(x)
    W24R_, phs_ = W24_[ROT24_], np.arange(0, 1, 0.02)
    t_ = cx_ts[0] if (cx_beat and len(cx_ts)) else 0.0
    while cx_beat and t_ < cx_ts[-1]:
        bpm_, sc_ = beat_at(grid, t_)
        if bpm_ is None or sc_ < GRID_MIN_SCORE:
            t_ += 500.0
            continue
        B_ = cx_beat if any(abs(bpm_ / cx_beat / r_ - 1) < 0.02 for r_ in SIMPLE_) else bpm_
        L0_ = 60000.0 / B_
        lo_, hi_ = np.searchsorted(cx_ts, t_ - L0_ / 48), np.searchsorted(cx_ts, t_ + 4 * L0_ - L0_ / 48)
        w_ = cx_ts[lo_:hi_]
        if len(w_) < 8:
            t_ += L0_
            continue
        bs_ = B_ * np.arange(0.985, 1.0151, 0.0025)
        # [BPM, 격자 위치, 노트]를 한 번에. x - floor(x) = x % 1 (값이 똑같고 훨씬 빠름)
        us_ = 60000.0 / bs_ / 24.0
        r_ = ((w_ - t_) / us_[:, None])[:, None, :] - phs_[None, :, None]
        r_ += .5
        r_ -= np.floor(r_)
        r_ -= .5
        c_ = np.count_nonzero(np.abs(r_, out=r_) <= (GRID_TOL_MS / us_)[:, None, None], axis=2)
        j_, k_ = divmod(int(np.argmax(c_)), len(phs_))      # 가장 많이 맞는 첫 BPM·위치
        best_ = (int(c_[j_, k_]), j_, float(phs_[k_]))
        u_ = 60000.0 / bs_[best_[1]] / 24.0
        r_ = (w_ - t_) / u_
        q_ = np.round(r_ - best_[2]).astype(int)
        on_ = np.abs(r_ - best_[2] - q_) <= GRID_TOL_MS / u_
        cnt_ = np.bincount(q_[on_] % 24, minlength=24)     # 격자 위 노트가 한 박 24칸 중 어디에 몇 개
        kb_ = int(np.argmax((W24R_ * cnt_[None, :]).sum(1)))   # 마디 첫 박 자리 = 가중치 합이 가장 큰 칸
        pos_ = [int((qq - kb_) % 24) if o else None for qq, o in zip(q_, on_)]
        bt_ = [int((qq - kb_) // 24) if o else None for qq, o in zip(q_, on_)]
        lab_ = []
        for b_ in range(4):
            P_ = {pos_[i] for i in range(len(w_)) if bt_[i] == b_}
            h3_ = bool(P_ & THR_)
            h2_ = bool(P_ & TWO_) or (12 in P_ and not (P_ & {4, 20}))
            lab_.append("b" if (h2_ and h3_) else "2" if h2_ else "3" if h3_ else "-")
        n2_ = sum(1 for l_ in lab_ if l_ in "2b")
        n3_ = sum(1 for l_ in lab_ if l_ in "3b")
        sw_ = sum(1 for a_, c_ in zip(lab_, lab_[1:]) if a_ in "23" and c_ in "23" and a_ != c_)
        if n2_ >= 2 and n3_ >= 2 and ("b" in lab_ or sw_ >= 2):
            k3_ = [j_ for j_ in range(4) if lab_[j_] in "3b"]
            for i in range(len(w_)):
                if bt_[i] is not None and k3_[0] <= bt_[i] <= k3_[-1] and lab_[bt_[i]] != "-":
                    for x in byt_.get(round(float(w_[i]), 1), []):
                        x["tags"].add("mixed")
        t_ += L0_
    if cx_beat:                                   # 짧게 스치는 곳은 빼고, 섞인 구간이 한 마디(4박) 이상 이어지는 곳만
        Lb_ = 60000.0 / cx_beat
        mx_ = [x for x in N if "mixed" in x["tags"]]
        run_ = []
        for x in mx_ + [None]:
            if x is not None and run_ and x["t"] - run_[-1]["t"] <= 1.5 * Lb_:
                run_.append(x)
                continue
            if run_ and run_[-1]["t"] - run_[0]["t"] < 3.5 * Lb_:
                for y in run_:
                    y["tags"].discard("mixed")
            run_ = [x] if x is not None else []


def _an_holds(N, key2ch, keys):
    """analyze 구역: 롱잡·키 누름 시간·밀도"""
    # 롱노트 잡고 있는 동안 다른 레인 치기
    downs = defaultdict(list)
    ups = defaultdict(list)
    for t, k, dn in keys:
        ch = key2ch.get(k)
        if ch is None:
            continue
        (downs if dn else ups)[ch].append(t)
    holds = []
    for x in N:
        if x["long"] and x["hit"]:
            u = [t for t in ups.get(x["ch"], []) if t > x["press"] + 20]
            if u and u[0] - x["press"] > 120:
                holds.append((x["press"] + 30.0, u[0] - 30.0, x["ch"], x["hand"]))
    if holds:
        for x in N:
            for a, b, ch, hd in holds:
                if a <= x["t"] <= b and x["ch"] != ch:
                    x["tags"].add("hold")
                    x["hold_same_hand"] = (hd == x["hand"])
                    break

    # 키를 누르고 있던 시간(누름→뗌). 같은 레인에 다음 노트가 빨리 올 때 오래 누르고 있으면 다음 누름이 밀리는지
    # (IIDX 연타 공략 '누르는 힘보다 빨리 떼기', oh! 포럼 '필요 이상 오래 누르면 스트림이 밀림'). 롱노트는 뺌.
    import bisect as _bs
    ups_s = {ch: sorted(v) for ch, v in ups.items()}
    for x in N:
        if x["hit"] and not x["long"] and x["ch"].startswith("L"):
            u = ups_s.get(x["ch"], [])
            i = _bs.bisect_left(u, x["press"] - 5.0)
            if i < len(u) and 0.0 <= u[i] - x["press"] < 1000.0:
                x["dwell"] = u[i] - x["press"]
    bylane = defaultdict(list)
    for x in N:
        if x["ch"].startswith("L"):
            bylane[x["ch"]].append(x)
    dw_pairs = []        # (다음 노트까지 간격, 누름 비율, 다음 노트)
    for ch, xs in bylane.items():
        for a, b in zip(xs, xs[1:]):
            g = b["t"] - a["t"]
            if a.get("dwell") is None or not b["hit"] or b["long"] or not (60.0 <= g <= 400.0):
                continue
            dw_pairs.append((g, a["dwell"] / g, b))
            if a["dwell"] / g >= DWELL_LONG:
                b["tags"].add("after_long_press")

    ts = np.array([x["t"] for x in N])
    nps = (np.searchsorted(ts, ts + 500.0) - np.searchsorted(ts, ts - 500.0)).astype(float)
    hi_d = max(10.0, float(np.percentile(nps, 80)))
    lo_d = float(np.percentile(nps, 40))
    for x, d in zip(N, nps):
        x["nps"] = float(d)
        if d >= hi_d:
            x["tags"].add("burst")
        elif d <= lo_d:
            x["tags"].add("calm")
    return dw_pairs, hi_d


def _an_burger(groups, gt, beats_m, mode):
    """analyze 구역: 햄부기 붙이기 (8B만)"""
    # 햄부기 (2026-12-26 사용자): 한 손이 트리거와 그 손 세 레인 동치를 번갈아 치는 것 (왼손 TL ↔ 1+2+3, 오른손 TR ↔ 4+5+6).
    # 트리거+동치가 한 세트, 2세트(네 번)부터. 다른 손 노트는 상관없음.
    # 12비트(1/3박) 이상으로 빠를 때만 햄부기. 같은 모양이 8비트면 그 동치는 그냥 동치 (사용자)
    if mode != "8B":
        return
    for tr, ls, top, slow, tag in [(*h, *v) for v in ((0.36, FAST_GAP, "burger"), (0.55, 400.0, "chord3")) for h in (("TL", {"L1", "L2", "L3"}), ("TR", {"L4", "L5", "L6"}))]:
        run_, last = [], None                        # run_ = [(시각, 노트들)], last = 마지막 종류

        def flush():
            if len(run_) >= 4:
                for _, xs in run_:
                    for x in xs:
                        if tag == "burger" or (x["ch"] in ls and "burger" not in x["tags"]):
                            x["tags"].add(tag)
        for t, g in zip(gt, groups):
            xs = [x for x in g if x["ch"] == tr or x["ch"] in ls]
            if not xs:
                continue
            cs = {x["ch"] for x in xs}
            kind = "T" if cs == {tr} else "C" if cs == ls else None
            if run_:
                gap = t - run_[-1][0]
                b = beats_m(gap, t)
                if kind is None or kind == last or not ((b <= top) if b is not None else gap <= slow):
                    flush()
                    run_ = []
            if kind:
                run_.append((t, xs))
            last = kind
        flush()


DDAK_BPM = 130.0      # 따닥: 이 BPM의 16분 이상으로 빠를 때만 (사용자)


def _an_ddak(N, beats_m):
    """analyze 구역: 따닥 붙이기 (패턴 우선순위를 정한 뒤에)"""
    # 따닥 (사용자): 같은 레인을 16분 간격으로 딱 두 번 (130 BPM 이상). 세 번부터는 연타.
    # 사이에 다른 레인 노트가 끼면 아님: 123454321의 4-5-4처럼 꺾이는 계단에서 같은 레인이 다시 나오는 것
    other = {"burger", "jack", "laser", "trill", "stair", "drrr", "pill", "pillstream", "dstair"}

    def ok(a, b):
        gap = b["t"] - a["t"]
        q = beats_m(gap, b["t"])
        if q is None:
            return gap <= 15000.0 / DDAK_BPM + 2.0           # 박자를 못 찾은 곡: 130 BPM 16분의 길이로
        if q > FAST_BEAT:
            return False
        # 격자가 절반·2배 BPM으로 읽혀도 같은 답이 나오게 '16분으로 쳤을 때의 BPM'으로 바꿔 봄
        near = min((1 / 4, 1 / 6, 1 / 8, 1 / 12), key=lambda v: abs(v - q))
        return 60000.0 * q / gap * 0.25 / near >= DDAK_BPM - 0.5
    LN = [x for x in N if x["ch"].startswith("L")]
    ts = np.array([x["t"] for x in LN])
    lanes = defaultdict(list)
    for x in LN:
        lanes[x["ch"]].append(x)
    for xs in lanes.values():
        fast = [ok(a, b) for a, b in zip(xs, xs[1:])]
        for i, f in enumerate(fast):
            if not f or (i and fast[i - 1]) or (i + 1 < len(fast) and fast[i + 1]):
                continue
            a, b = xs[i], xs[i + 1]
            if a.get("jack_pos") or b.get("jack_pos") or (a["tags"] | b["tags"]) & other:
                continue
            if np.searchsorted(ts, b["t"] - CHORD_TOL, "left") > np.searchsorted(ts, a["t"] + CHORD_TOL, "right"):
                continue
            a["tags"].add("ddak")
            b["tags"].add("ddak")


def _an_finish_tags(N, groups, gt, is16, vch):
    """analyze 구역: 변속 직후·단타·패턴 우선순위·폭타"""
    # 변속 직후
    for x in N:
        if any(0 <= x["t"] - v <= 3000.0 for v in vch):
            x["tags"].add("bpm")

    # 연속 단타 / 느린 단타(기준)
    special = {"burger", "jack", "trill", "laser", "stair", "drrr", "dstair", "pill", "pillstream", "hold", "side", "trigger",
               "chord2", "chord3", "long"}
    for x in N:
        if x["tags"] & special:
            continue
        b = x.get("beat_p")
        fast = (b <= STREAM_BEAT) if b is not None else x["gap_p"] <= STREAM_GAP
        slow = (b >= SLOW_BEAT) if b is not None else x["gap_p"] >= SLOW_GAP
        if fast and x["ch"].startswith("L"):
            pass                                   # 폭타는 아래에서 '이어지는 16분 흐름'으로 따로 정함
        elif slow and x["ch"].startswith("L") and "burst" not in x["tags"]:
            x["tags"].add("single")

    # 패턴은 한 노트에 하나만 (우선순위: 햄부기 > 레이저 > 알약폭타 > 알약 > 겹계단 > 트릴 > 드르륵 > 고속 계단 > 연타)
    # — 같은 노트가 두 패턴에 겹치지 않게. 알약폭타·알약·겹계단은 동치 모양 자체가 패턴이라 그 노트에서는 트릴·동치보다 먼저
    PRIO = ("burger", "laser", "pillstream", "pill", "dstair", "trill", "drrr", "stair", "jack")
    # 단, 양손 트릴(alt)은 번갈아 치는 것이 먼저라 동치 모양보다 앞섬
    for x in N:
        if x.pop("alt", None):
            x["tags"] -= {"pillstream", "pill", "dstair", "chord2", "chord3"}
        hit_ = [t_ for t_ in PRIO if t_ in x["tags"]]
        for t_ in hit_[1:]:
            x["tags"].discard(t_)
        if x["tags"] & {"burger", "pillstream", "pill", "dstair"}:
            x["tags"].discard("chord2")
            x["tags"].discard("chord3")
        if "stair" not in x["tags"]:
            for t_ in ("fstair", "bigstair", "spiral", "turn"):
                x["tags"].discard(t_)
        if "trill" not in x["tags"]:
            for t_ in ("trill1h", "trill2h"):
                x["tags"].discard(t_)

    # 폭타 (사용자): 일반적인 16비트 — 16분(주 BPM 기준 1/4박) 간격으로 노트가 8개(2박) 이상 이어지는 흐름.
    # 이미 트릴·드르륵·고속 계단·연타·동치 패턴인 노트는 빼고 셈 (그 패턴들이 끊는 곳에서 흐름도 끊김)
    taken = ("burger", "trill", "laser", "drrr", "stair", "jack", "chord2", "chord3", "dstair", "pill", "pillstream")
    cur_s = []
    def flush_stream(cs):
        if len(cs) >= 8:
            for gj in cs:
                for x in groups[gj]:
                    if x["ch"].startswith("L"):
                        x["tags"].add("stream")
    for gi, g in enumerate(groups):
        mm = [x for x in g if x["ch"].startswith("L")]
        free = mm and not any(t_ in x["tags"] for x in mm for t_ in taken)
        if free and cur_s and gi == cur_s[-1] + 1 and is16(gt[gi] - gt[gi - 1], gt[gi]):
            cur_s.append(gi)
            continue
        flush_stream(cur_s)
        cur_s = [gi] if free else []
    flush_stream(cur_s)
    return special


def _an_stats(N, special, win):
    """analyze 구역: 전체·패턴별 통계"""
    # ---- 통계
    H = [x for x in N if x["hit"]]
    E = np.array([x["e"] for x in H])
    allst = _stats(E, len(N) - len(H))
    allst["out"] = float((np.abs(E) > win).mean())
    # 비교용 오차는 크게 튄 노트(짝짓기 실수·노트 잘못 봄 등)를 가장자리로 눌러서 (평균이 몇 개에 끌려가지 않게)
    med = float(np.median(E))
    rs = max(3.0, allst["sd"])
    for x in H:
        x["e_raw"] = x["e"]
        x["e"] = float(min(med + 3 * rs, max(med - 3 * rs, x["e"])))
    base_notes = [x for x in H if "single" in x["tags"]]
    base_name = "느린 단타"
    if len(base_notes) < 40:
        base_notes = [x for x in H if not (x["tags"] & (special | {"burst"}))]
        base_name = "특별한 패턴 없는 노트"
    if len(base_notes) < 30:
        base_notes = H
        base_name = "전체 노트"
    base = _stats([x["e"] for x in base_notes],
                  sum(1 for x in N if not x["hit"] and ("single" in x["tags"] if base_name == "느린 단타" else True)))
    base["n_all"] = len(base_notes) + base["miss"]

    # 손 전체 치우침(예: 오른손이 다 늦음)이 패턴 비교에 섞이지 않게, 레인 노트는 손별 치우침을 빼고 비교
    def _is_chord(x):                          # 동시치기 하나라도 (이어지는 동치 패턴이 아니어도)
        return x.get("gsize", 1) >= 2
    mn = [x["e"] for x in H if x["ch"].startswith("L") and not _is_chord(x)]
    mn_mu = float(np.mean(mn)) if mn else 0.0
    hand_adj = {}
    for hd_ in ("왼손", "오른손", "가운데"):
        v = [x["e"] for x in H if x["hand"] == hd_ and x["ch"].startswith("L") and not _is_chord(x)]
        hand_adj[hd_] = (float(np.mean(v)) - mn_mu) if len(v) >= 60 else 0.0
    for x in H:
        x["ea"] = x["e"] - (hand_adj.get(x["hand"], 0.0) if x["ch"].startswith("L") else 0.0)

    def tagstat(tag):
        """이 패턴 노트 vs 이 곡의 나머지 노트 (한 곡 안에서 비교하므로 곡 전체 치우침·영점은 빠진다)"""
        xs = [x for x in N if tag in x["tags"]]
        rs = [x for x in N if tag not in x["tags"]]
        hs = [x["e"] for x in xs if x["hit"]]
        s = _stats(hs, sum(1 for x in xs if not x["hit"]))
        r = _stats([x["e"] for x in rs if x["hit"]], sum(1 for x in rs if not x["hit"]))
        s["n_all"] = len(xs)
        r["n_all"] = len(rs)
        if hs:
            s["out"] = float((np.abs(np.array(hs)) > win).mean())
        # 차이는 손 치우침을 뺀 값으로
        d, z = _cmp(_stats([x["ea"] for x in xs if x["hit"]]), _stats([x["ea"] for x in rs if x["hit"]]))
        s["d"], s["z"] = d, z
        s["rest"] = r
        return s

    tags = {t: tagstat(t) for t in TAG_ORDER}
    return E, H, allst, base, base_name, tags


def _an_lanes(H, N, allst, cfg, mode):
    """analyze 구역: 레인·손 치우침"""
    # 레인·손
    lanes = {}
    for ch in sorted({x["ch"] for x in N}):
        xs = [x for x in N if x["ch"] == ch]
        hs = [x["e"] for x in xs if x["hit"]]
        s = _stats(hs, sum(1 for x in xs if not x["hit"]))
        s["n_all"] = len(xs)
        s["d"], s["z"] = _cmp(s, allst)
        s["hand"] = hand_of(mode, ch, cfg)
        lanes[ch] = s
    # 동치가 아닌 노트만으로 본 레인 치우침 (동치 속 어긋남과 섞이지 않게)
    def is_chord(x):
        return x.get("gsize", 1) >= 2
    nc_all = [x["e"] for x in H if not is_chord(x) and x["ch"].startswith("L")]
    nc_mu = float(np.mean(nc_all)) if nc_all else 0.0
    lane_bias, bias_se = {}, {}
    for ch in lanes:
        v = [x["e"] for x in H if x["ch"] == ch and not is_chord(x)]
        lanes[ch]["nc"] = _stats(v)
        lane_bias[ch] = (float(np.mean(v)) - nc_mu) if len(v) >= 15 else 0.0
        bias_se[ch] = float(np.std(v, ddof=1)) / math.sqrt(len(v)) if len(v) >= 15 else 0.0      # 그 값을 얼마나 믿을 수 있나
    hands = {}
    for hd in sorted({x["hand"] for x in N}):
        xs = [x for x in N if x["hand"] == hd]
        hs = [x["e"] for x in xs if x["hit"]]
        s = _stats(hs, sum(1 for x in xs if not x["hit"]))
        s["n_all"] = len(xs)
        s["nc"] = _stats([x["e"] for x in xs if x["hit"] and not is_chord(x)])
        hands[hd] = s
    return hands, lane_bias, bias_se, lanes


def _an_detail(H, N, allst, groups, lane_bias, bias_se, nl, trills):
    """analyze 구역: 동치·트릴·연타·계단·롱잡 세부"""
    # 동치: 누른 시각 퍼짐, 레인별 늦게 누르는 경향, 양손 중 먼저 나가는 손
    spreads, lane_off, lr, sizes_ = [], defaultdict(list), [], []
    off_in, lr_in = defaultdict(list), []                # 그 값이 나온 동치에 들어 있던 레인들
    used = defaultdict(lambda: defaultdict(float))      # 레인마다, 다른 레인의 평소 치우침을 몇 번 몫으로 뺐나
    for g in groups:
        main = [x for x in g if x["ch"].startswith("L")]
        if len(main) < 2 or not all(x["hit"] for x in main):
            continue
        pr = np.array([x["press"] for x in main])
        spreads.append(float(pr.max() - pr.min()))
        sizes_.append(len(main))
        for i_, x in enumerate(main):
            # 같은 동치의 '다른' 노트들보다 얼마나 늦게/먼저 눌렀나 — 레인 자체 치우침으로 설명되는 만큼은 뺀다
            oth = [y for j_, y in enumerate(main) if j_ != i_]
            mo = np.mean([y["press"] for y in oth])
            eb = np.mean([lane_bias.get(y["ch"], 0.0) for y in oth])
            lane_off[x["ch"]].append(x["press"] - mo - (lane_bias.get(x["ch"], 0.0) - eb))
            off_in[x["ch"]].append({y["ch"] for y in main})
            for y in oth:
                used[x["ch"]][y["ch"]] += 1.0 / len(oth)
        L = [x["press"] for x in main if x["hand"] == "왼손"]
        R = [x["press"] for x in main if x["hand"] == "오른손"]
        if L and R:
            lr.append(float(np.mean(L) - np.mean(R)))
            lr_in.append({x["ch"] for x in main})

    def off_stat(ch, v):
        """(평균, 개수, 흔들림) — 뺀 '평소 치우침'도 몇 개 안 되는 노트로 잰 값이라, 그 불확실함까지 흔들림에 넣음"""
        mu, n, sd = _robust_mean(v)
        var = bias_se.get(ch, 0.0) ** 2 + sum((w / n * bias_se.get(c, 0.0)) ** 2 for c, w in used[ch].items())
        return mu, n, math.sqrt(sd ** 2 + n * var)

    # 한 손가락이 늦으면 같이 누른 옆 버튼은 '먼저', 그 손은 '늦게'로도 보임 → 가장 뚜렷한 레인이 든 동치를 빼고 다시 잰 값
    offs = {ch: off_stat(ch, v) for ch, v in lane_off.items()}
    zs = {ch: abs(mu) / (s_ / math.sqrt(n)) for ch, (mu, n, s_) in offs.items() if n >= 15 and s_ > 0}
    top = max(zs, key=zs.get) if zs else None
    without = {"top": top, "lanes": {ch: [v for v, g in zip(lane_off[ch], off_in[ch]) if top not in g] for ch in lane_off if ch != top},
               "lr": [v for v, g in zip(lr, lr_in) if top not in g]}
    chord = {"n": len(spreads), "spread": float(np.median(spreads)) if spreads else 0.0,
             "spreads": spreads,
             "spread_p90": float(np.percentile(spreads, 90)) if spreads else 0.0,
             "lane_off": offs,
             "lr": (float(np.mean(lr)), len(lr), float(np.std(lr, ddof=1)) if len(lr) > 1 else 0.0) if lr else None,
             "without": without,
             "expect": _expect_spread(sizes_, float(allst["sd"]))}   # 손가락이 서로 따로 흔들릴 때 예상 퍼짐(중앙값)

    # 트릴: 손별 / 레인별 평균
    tr_hand, tr_lane = defaultdict(list), defaultdict(list)
    in_ab = {id(x) for r in trills for _, x in r}
    for x in N:                                        # 트릴 = 양손 번갈아: 손별로 비교 (동치·트리거가 섞인 양손 트릴도)
        if x["hit"] and _side(x) in ("왼손", "오른손") and (id(x) in in_ab or "trill2h" in x["tags"]):
            tr_hand[_side(x)].append(x["e"])
    for x in N:                                        # 한 손 트릴: 손가락끼리 비교
        if x["hit"] and "trill1h" in x["tags"]:
            tr_lane[x["ch"]].append(x["e"])
    lane_mu = {}
    for x in H:
        lane_mu.setdefault(x["ch"], []).append(x["e"])
    lane_mu = {c: float(np.mean(v)) for c, v in lane_mu.items()}
    tr_res = {c: _stats([e - lane_mu[c] for e in v]) for c, v in tr_lane.items()}
    trill = {"hand": {h: _stats(v) for h, v in tr_hand.items()},
             "lane": {c: _stats(v) for c, v in tr_lane.items()}, "lane_res": tr_res, "runs": len(trills)}

    # 연타 사슬 안 순서별
    jpos = defaultdict(list)
    for x in H:
        if x.get("jack_pos", 0) >= 1:
            jpos[min(x["jack_pos"], 4)].append(x["e"])
    jack = {k: _stats(v) for k, v in jpos.items()}

    # 계단 방향: 손 안쪽(가운데로) / 바깥쪽
    sdir = defaultdict(list)
    for x in H:
        d = x.get("stair_dir")
        if not d:
            continue
        i = int(x["ch"][1:])
        center = (nl + 1) / 2.0
        inward = (i < center and d > 0) or (i > center and d < 0)
        sdir["안쪽" if inward else "바깥쪽"].append(x["e"])
    stair = {k: _stats(v) for k, v in sdir.items()}

    # 롱노트 잡은 손과 같은 손 / 다른 손
    hd_s = defaultdict(list)
    for x in N:
        if "hold" in x["tags"]:
            hd_s["같은 손" if x.get("hold_same_hand") else "다른 손"].append(x)
    hold = {}
    rest_h = _stats([x["e"] for x in H if "hold" not in x["tags"]])
    for k, xs in hd_s.items():
        s = _stats([x["e"] for x in xs if x["hit"]], sum(1 for x in xs if not x["hit"]))
        s["n_all"] = len(xs)
        s["d"], s["z"] = _cmp(s, rest_h)
        s["rest"] = rest_h
        hold[k] = s
    return chord, hold, jack, stair, trill


def _an_flow(E, H, N, allst, hold, tags, win):
    """analyze 구역: 곡 흐름·실수 직후·연속 상관·밀도 효과"""
    # 곡 흐름: 3등분 / 처음 40노트 / 실수 직후 / 연속 노트 오차 상관
    third = []
    if len(H) >= 90:
        for part in np.array_split(np.arange(len(H)), 3):
            third.append(_stats(E[part]))
    start = None
    if len(H) >= 160:
        start = {"first": _stats(E[:40]), "rest": _stats(E[40:])}
        a1, a2 = np.abs(E[:40]), np.abs(E[40:])
        start["z"] = float((a1.mean() - a2.mean()) / (math.sqrt(a1.var(ddof=1) / len(a1) + a2.var(ddof=1) / len(a2)) or 1e-9))
    bad = [i for i, x in enumerate(N) if (not x["hit"]) or abs(x["e_raw"]) > win]
    after = set()
    for i in bad:
        for j in range(i + 1, min(len(N), i + 7)):
            after.add(j)
    after -= set(bad)
    ea = [abs(N[j]["e"]) for j in after if N[j]["hit"]]
    eo = [abs(x["e"]) for j, x in enumerate(N) if x["hit"] and j not in after and j not in bad]
    pz = 0.0
    if len(ea) >= 5 and len(eo) >= 5:
        pz = float((np.mean(ea) - np.mean(eo)) / (math.sqrt(np.var(ea, ddof=1) / len(ea) + np.var(eo, ddof=1) / len(eo)) or 1e-9))
    post = {"z": pz, "after": float(np.mean(ea)) if ea else 0.0, "other": float(np.mean(eo)) if eo else 0.0,
            "n_err": len(bad), "n_after": len(ea)}
    # 패턴별 평균을 뺀 나머지로 연속 상관 (빽빽한 구간이 통째로 이른 것 같은 '패턴 효과'는 빼고 순수 흐름만)
    ac1 = None
    if len(H) >= 100:
        res = []
        for x in H:
            t0 = next((t for t in ("burger", "jack", "trill", "laser", "stair", "pillstream", "pill", "dstair", "chord3", "chord2",
                                   "hold", "stream", "single")
                       if t in x["tags"]), None)
            mu = tags[t0]["mean"] if t0 and tags[t0]["n"] >= 10 else allst["mean"]
            res.append((x["t"], x["e"] - mu))
        a, b = [], []
        for (t1, r1), (t2, r2) in zip(res, res[1:]):
            if 0 < t2 - t1 <= 600:
                a.append(r1)
                b.append(r2)
        if len(a) >= 60 and np.std(a) > 0 and np.std(b) > 0:
            ac1 = float(np.corrcoef(a, b)[0, 1])

    # 연속한 노트 오차가 서로 비슷하면(물결) 노트 수만큼 독립적인 정보가 아니다 → 확실성(z)을 그만큼 낮춘다
    rho = min(0.8, max(0.0, ac1 or 0.0))
    infl = math.sqrt((1 + rho) / (1 - rho))
    for t in tags.values():
        t["z"] /= infl
    for v in hold.values():
        v["z"] /= infl

    # 밀도와 치우침의 관계 (기울기: 초당 노트 1개 늘 때 ms)
    slope = None
    if len(H) >= 100:
        d = np.array([x["nps"] for x in H])
        if d.std() > 1.0:
            slope = float(np.polyfit(d, E, 1)[0])
    return ac1, infl, post, slope, start, third


def _an_keys(H, N, dw_pairs, key2ch, keys):
    """analyze 구역: 키 입력(빈 누름·채터)·누름 시간"""
    # 키 입력: 남는 누름(빈 누름), 채터
    gkeys = set(key2ch)
    ghost, bounce = defaultdict(int), set()
    t0, t1 = N[0]["t"] - 300.0, N[-1]["t"] + 300.0
    kd = [(t, k) for t, k, dn in keys if dn and k in gkeys and t0 <= t <= t1]
    lastup, chat = {}, 0
    used = {(x["ch"], round(x["press"], 1)) for x in H if x.get("press") is not None}      # 노트를 친 누름
    lastdn = {}
    chat_k = defaultdict(int)
    for t, k, dn in keys:
        if k not in gkeys:
            continue
        if dn:
            u = lastup.get(k)
            two = all((key2ch[k], round(v, 1)) in used for v in (lastdn.get(k, -1e9), t))      # 둘 다 노트를 맞힘 = 진짜 빠른 연타
            if u is not None and t - u < 25.0 and not two:
                chat += 1
                chat_k[k] += 1
                bounce.add((k, t))
            lastdn[k] = t
        else:
            lastup[k] = t
    # 헛누름: 노트를 친 것도, 튄 입력도, 놓친 노트를 치려던 것도 아닌 누름
    lost = sorted(x["t"] for x in N if not x["hit"])
    for t, k in kd:
        if (key2ch[k], round(t, 1)) not in used and (k, t) not in bounce and not near(lost, t, 150.0):
            ghost[k] += 1
    extra = max(0, len(kd) - len(H))

    # 밀도 효과를 패턴별로 나눠서 (빽빽한 구간이 연타·트릴 투성이라 생긴 차이인지, 밀도 자체 때문인지)
    def prim(x):
        for t in ("burger", "jack", "trill", "laser", "stair", "pillstream", "pill", "dstair", "chord3", "chord2", "hold", "side",
                  "trigger", "long", "stream", "single"):
            if t in x["tags"]:
                return t
        return "etc"
    num = den = 0.0
    pH = [(prim(x), x) for x in H]
    for p_ in {p for p, _ in pH}:
        bh = [x["e"] for p, x in pH if p == p_ and "burst" in x["tags"]]
        ch_ = [x["e"] for p, x in pH if p == p_ and "calm" in x["tags"]]
        if len(bh) >= 8 and len(ch_) >= 8:
            w = 1.0 / (1.0 / len(bh) + 1.0 / len(ch_))
            num += w * (np.mean(bh) - np.mean(ch_))
            den += w
    dens_strat = float(num / den) if den > 0 else None

    # 키 누름 시간 요약
    dws = [x["dwell"] for x in H if x.get("dwell") is not None]
    fast_r = [r for g, r, b in dw_pairs if g <= 250.0]
    dwell = {"n": len(dws), "med": float(np.median(dws)) if dws else None,
             "n_pairs": len(dw_pairs), "fast_ratio_med": float(np.median(fast_r)) if fast_r else None,
             "long_frac": (float(np.mean([r >= DWELL_LONG for g, r, b in dw_pairs])) if dw_pairs else None),
             "cmp": _dwell_stats(dw_pairs)}
    return chat, chat_k, dens_strat, dwell, extra, kd, ghost


def _an_beats(N, grid):
    """analyze 구역: 박자 요약"""
    # 박자 요약 (보고서 머리말용)
    bl = [beat_at(grid, x["t"]) for x in N]
    okb = [round(b) for b, sc in bl if b is not None and sc >= GRID_MIN_SCORE]
    bcount = defaultdict(int)
    for b in okb:
        bcount[b] += 1
    bpm_main = sorted(bcount.items(), key=lambda kv: -kv[1])[:3]
    jv = defaultdict(list)
    for x in N:
        if "jack" in x["tags"]:
            jv[x.get("jack_nv") or "기타"].append(x.get("jack_gap", 0.0))
    gridsum = {"ok": len(okb) / max(1, len(N)), "bpms": [b for b, _ in bpm_main],
               "jack": sorted(((k, len(v), float(np.mean(v))) for k, v in jv.items()), key=lambda r: -r[1])}
    return bpm_main, gridsum


def _an_shape(H, N, allst, drrr_ids, is_fast, runs, stairs, trills):
    """analyze 구역: 패턴 모양(진입·몰아침·순서·뭉개짐)"""
    # 패턴 모양: 계단·트릴·그 밖의 폭타 덩어리마다 진입·몰아침·순서·뭉개짐
    def other_pred(cur, nx):
        gi, x = nx
        pgi, p = cur[-1]
        return gi == pgi + 1 and is_fast(x["t"] - p["t"], x["t"]) and x["ch"] != p["ch"]
    used = set(id(x) for r in stairs + trills for _, x in r) | drrr_ids
    streams = [r for r in runs(other_pred, 4) if not any(id(x) in used for _, x in r)]
    bias = {}
    for ch in set(x["ch"] for x in H):
        v = [x["e"] for x in H if x["ch"] == ch]
        if len(v) >= 10:
            bias[ch] = _robust_mean(v)[0]
    res_all = []
    for r in stairs + trills + streams:
        for (_, a), (_, b) in zip(r, r[1:]):
            if a["hit"] and b["hit"]:
                res_all.append((b["e"] - bias.get(b["ch"], 0.0)) - (a["e"] - bias.get(a["ch"], 0.0)))
    if len(res_all) >= 20:
        p16, p84 = np.percentile(res_all, [16, 84])
        sd_pair = max(4.0, float(p84 - p16) / 2.0)
    else:
        sd_pair = max(4.0, allst["sd"] * 1.2)
    shape = {"sd_pair": sd_pair}
    for nm, rs in (("stair", stairs), ("trill", trills), ("stream", streams)):
        shape[nm] = _shape([[x for _, x in r] for r in rs], bias, sd_pair)

    t_first = N[0]["t"]
    notes = [{"t": x["t"] - t_first, "ch": x["ch"], "e": x["e"], "hand": x["hand"], "tags": x["tags"],
              "jp": x.get("jack_pos", 0), "sd": x.get("stair_dir", 0), "gs": x.get("gsize", 1), "hs": x.get("hold_same_hand"),
              "nv": note_value(x.get("beat_p")), "er": x.get("e_raw", x["e"]), "bp": x.get("beat_p"),
              "fp": bool(x.get("fast_p")), "fn": bool(x.get("fast_n")), "ln": x.get("ln", 0.0)} for x in N]
    return notes, shape, t_first


def analyze(arrs, hits, keys, vch, cfg, mode, js_calib, win=None, grid=None):
    """arrs: [(도달 시각, 채널, 롱노트?)] (신뢰도 1 이상, 이 곡 레인 수)
    hits: {(채널, round(도달,2)): 화면 기준 오차}  (짝지어진 것)
    keys: [(시각, 키, 누름?)], vch: [변속 시각]
    js_calib: 판정 타이밍 + 영점 보정 (판정 기준 오차 = 화면 기준 + 이 값)
    반환: 보고서 dict (조언 만들기의 입력)"""
    win = float(win if win is not None else (cfg or {}).get("window_ms", 125.0 / 3.0))
    km = ((cfg or {}).get("modes", {}).get(mode, {}).get("keymap", {})) or {}
    key2ch = {}
    for ch, ks in km.items():
        for k in ([ks] if isinstance(ks, str) else ks):
            key2ch[str(k)] = ch

    # 노트 목록
    N = []
    for t, ch, lg in arrs:
        es = hits.get((ch, round(t, 2)))
        N.append({"t": t, "ch": ch, "long": lg, "hit": es is not None,
                  "e": (es + js_calib) if es is not None else None,
                  "press": (t + es) if es is not None else None,
                  "hand": hand_of(mode, ch, cfg), "tags": set()})
    if len(N) < 30:
        return None
    nl = LANES_OF.get(mode, 6)

    # 동시치기 묶음
    groups, cur = [], [N[0]]
    for nt in N[1:]:
        if nt["t"] - cur[0]["t"] <= CHORD_TOL:
            cur.append(nt)
        else:
            groups.append(cur)
            cur = [nt]
    groups.append(cur)
    gt = [g[0]["t"] for g in groups]
    if grid is None:                 # (시험용으로 정답 격자를 넣을 수 있게)
        grid = beat_grid([x["t"] for x in N])

    seen_b = {}                      # 시각 → beat_at (같은 시각을 여러 번 물어봄)

    def beats(gap, t):
        v = seen_b.get(t)
        if v is None:
            v = seen_b[t] = beat_at(grid, t)
        bpm, sc = v
        if bpm is None or sc < GRID_MIN_SCORE or gap >= 1e8:
            return None
        return gap / (60000.0 / bpm)

    # 곡의 주 BPM (박자 격자가 맞은 노트들에서 가장 많이 나온 BPM): 격자를 못 찾은 곳(변속 직후·곡 끝)에서
    # 16분·32분을 가를 때 '임의의 ms' 대신 이 BPM의 음표 길이로 판단
    bc_ = defaultdict(int)
    for t_ in gt:
        b_, sc_ = beat_at(grid, t_)
        if b_ is not None and sc_ >= GRID_MIN_SCORE:
            bc_[round(b_)] += 1
    main_bpm = max(bc_.items(), key=lambda kv: kv[1])[0] if bc_ else None

    def beats_m(gap, t):
        """beats()와 같지만, 그 자리 격자가 없으면 곡의 주 BPM으로 (둘 다 없으면 None)"""
        b_ = beats(gap, t)
        if b_ is None and main_bpm:
            b_ = gap / (60000.0 / main_bpm)
        return b_

    def is_fast(gap, t):
        b = beats(gap, t)
        return (b <= FAST_BEAT or gap <= FAST_MS) if b is not None else gap <= FAST_GAP
    for gi, g in enumerate(groups):
        main = [x for x in g if x["ch"].startswith("L")]
        gp = gt[gi] - gt[gi - 1] if gi > 0 else 1e9
        gn = gt[gi + 1] - gt[gi] if gi + 1 < len(groups) else 1e9
        for x in g:
            x["gi"], x["gsize"], x["gap_p"], x["gap_n"] = gi, len(main), gp, gn
            x["beat_p"] = beats(gp, gt[gi])
            x["fast_p"], x["fast_n"] = is_fast(gp, gt[gi]), is_fast(gn, gt[gi])
            if x["ch"] in ("SL", "SR"):
                x["tags"].add("side")
            elif x["ch"] in ("TL", "TR"):
                x["tags"].add("trigger")
            if x["long"]:
                x["tags"].add("long")

    # 동치 패턴(이어지는 동시치기) 붙이기
    _an_chords(beats, beats_m, groups, gt)

    # 같은 레인 연타 붙이기
    _an_jacks(N, beats, beats_m)

    # 트릴·레이저·계단 찾기
    is16, lane, runs, stairs, trills = _an_trills(N, beats_m, groups, mode)
    # 드르륵·고속 계단 붙이기
    drrr_ids, stairs = _an_drrr(beats, beats_m, groups, gt, lane, stairs)

    # 왕복 계단·대계단·겹계단·알약·즈레·축 붙이기
    _an_others(beats, drrr_ids, groups, gt, is16, is_fast, lane, nl, runs)

    # 복잡한 박자 찾기
    _an_mixed(N, grid, main_bpm)

    # 롱잡·키 누름 시간·밀도
    dw_pairs, hi_d = _an_holds(N, key2ch, keys)

    # 변속 직후·단타·패턴 우선순위·폭타
    _an_burger(groups, gt, beats_m, mode)
    special = _an_finish_tags(N, groups, gt, is16, vch)
    _an_ddak(N, beats_m)

    # 전체·패턴별 통계
    E, H, allst, base, base_name, tags = _an_stats(N, special, win)

    # 레인·손 치우침
    hands, lane_bias, bias_se, lanes = _an_lanes(H, N, allst, cfg, mode)

    # 동치·트릴·연타·계단·롱잡 세부
    chord, hold, jack, stair, trill = _an_detail(H, N, allst, groups, lane_bias, bias_se, nl, trills)

    # 곡 흐름·실수 직후·연속 상관·밀도 효과
    ac1, infl, post, slope, start, third = _an_flow(E, H, N, allst, hold, tags, win)

    # 키 입력(빈 누름·채터)·누름 시간
    chat, chat_k, dens_strat, dwell, extra, kd, ghost = _an_keys(H, N, dw_pairs, key2ch, keys)

    # 박자 요약
    bpm_main, gridsum = _an_beats(N, grid)

    # 롱노트를 누르고 있은 길이 (닮은 곡의 그래프용)
    ups = defaultdict(list)
    for t, k, dn in sorted(keys):
        if not dn and k in key2ch:
            ups[key2ch[k]].append(t)
    for x in N:
        if x["long"] and x["press"] is not None:
            i = bisect.bisect_right(ups[x["ch"]], x["press"])
            x["ln"] = ups[x["ch"]][i] - x["press"] if i < len(ups[x["ch"]]) else 0.0

    # 패턴 모양(진입·몰아침·순서·뭉개짐)
    notes, shape, t_first = _an_shape(H, N, allst, drrr_ids, is_fast, runs, stairs, trills)
    return {"notes": notes, "game": None,
            "mode": mode, "win": win, "n": len(N), "hit": len(H), "all": allst, "base": base, "base_name": base_name,
            "tags": tags, "lanes": lanes, "hands": hands, "chord": chord, "trill": trill, "jack": jack,
            "stair": stair, "hold": hold, "third": third, "start": start, "post": post, "ac1": ac1, "dwell": dwell,
            "slope": slope, "dens_hi": hi_d, "dens_strat": dens_strat, "infl": infl, "extra": extra, "chatter": chat, "chatter_keys": dict(chat_k), "ghost_keys": dict(ghost), "key_ch": key2ch, "presses": len(kd),
            "key_presses": dict(Counter(k for _, k in kd)),
            "dur": (N[-1]["t"] - N[0]["t"]) / 1000.0, "n_bpm": len(vch), "grid": gridsum, "rescued": 0,
            "shape": shape, "t0": t_first,
            "beat_ms": (60000.0 / main_bpm) if main_bpm else (60000.0 / bpm_main[0][0] if bpm_main else None)}


# ------------------------------------------------------------------ 조언 만들기
def mmss(ms):
    s = max(0, int(round(ms / 1000.0)))
    return "%d:%02d" % (s // 60, s % 60)


class _Spans(list):
    """구간 글 목록 + 그 오답에 해당하는 노트를 고르는 함수(pred) — 판정 손해(100% 밖 개수)를 셀 때 씀"""
    pred = None


def bar_ms(rep):
    """1마디(4박) 길이 ms — 곡의 주 BPM 기준 (박자를 못 찾은 곡은 3초)"""
    b = (rep or {}).get("beat_ms")
    return 4.0 * b if b else 3000.0


def _raw(x):
    """평균 비교용으로 눌러 둔 오차 대신 원래 오차를 쓴 노트 (튄 노트를 셀 때)"""
    return x if "er" not in x or x["e"] is None else dict(x, e=x["er"])


def spans(rep, pred, bad, top=None, gap=None):
    """pred(노트)에 해당하면서 bad(노트)인 노트가 몰린 곡 구간 (첫 노트 기준 시간) — 1마디 안에 이어지면 한 구간"""
    r = _Spans(spans_t([x["t"] for x in rep.get("notes", []) if pred(x) and bad(_raw(x))], top,
                       gap if gap is not None else bar_ms(rep)))
    r.pred = pred
    return r


def spans_t(ts, top=None, gap=3000.0):
    """시각 목록(첫 노트 기준 ms) → 몰린 구간 (3개 이상 몰린 곳 모두, 없으면 2개 몰린 첫 곳)"""
    ts = sorted(ts)
    if not ts:
        return []
    grp, cur = [], [ts[0]]
    for t in ts[1:]:
        if t - cur[-1] <= gap:
            cur.append(t)
        else:
            grp.append(cur)
            cur = [t]
    grp.append(cur)
    big = [g for g in grp if len(g) >= 3]
    grp = big if big else [g for g in grp if len(g) >= 2][:1]
    grp.sort(key=lambda g: -len(g))
    out = []
    for g in sorted(grp if top is None else grp[:top], key=lambda g: g[0]):
        out.append("%s~%s (%d개)" % (mmss(g[0]), mmss(g[-1]), len(g)) if g[-1] - g[0] >= 1000 else
                   "%s 부근 (%d개)" % (mmss(g[0]), len(g)))
    return out


def _adv(rid, score, title, where, wrong, lack, todo, goal, src, kind="fix", metric=None, spans_=None):
    return {"id": rid, "score": float(score), "title": title, "where": where, "spans": list(spans_ or []),
            "wrong": wrong, "lack": lack, "todo": list(todo), "goal": goal, "src": list(src), "kind": kind,
            "metric": metric, "_pred": getattr(spans_, "pred", None)}


# 패턴별 오답에는 '그 패턴만 따로 연습'(BMS 테마별 연습·4/5/6키 난이도표) 근거를 같이 붙인다
for _k in PAT_SRC:
    if _k != "bpm":
        PAT_SRC[_k] = PAT_SRC[_k] + ["bms_uya", "bms_dmrv"]


# ------------------------------------------------------------------ 튄 노트(100% 밖) 몰림 — 평균은 안 움직여도 몇 개씩 크게 튀는 버릇
def _binom_sf(k, n, p):
    """이항분포 P(X >= k) — n번 중 확률 p인 일이 k번 이상 일어날 확률"""
    if k <= 0:
        return 1.0
    if k > n or p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    lp, lq = math.log(p), math.log1p(-p)
    lc = math.lgamma(n + 1)
    return min(1.0, sum(math.exp(lc - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
                        for i in range(k, n + 1)))


def _pois_sf(k, lam):
    """포아송 P(X >= k)"""
    if k <= 0:
        return 1.0
    if lam <= 0.0:
        return 0.0
    return max(0.0, 1.0 - sum(math.exp(-lam + i * math.log(lam) - math.lgamma(i + 1)) for i in range(k)))


PM_TAGS = ("stream", "chord2", "chord3", "jack", "ddak", "trill", "stair") + NEW_PAT + ("long", "hold")     # '이 패턴에서 이 버튼만'을 볼 패턴
SIG_ALPHA = 0.05   # 여러 곳을 한꺼번에 볼 때 전체에서 우연히 하나라도 걸릴 확률 (본페로니로 나눔)


def _wider(a, b, ratio):
    """a 묶음의 흔들림이 b보다 ratio배·3 ms 넘게 크고, 우연히 그렇게 재인 것도 아닌가 (흔들림을 잰 값의 오차 ≈ 1/√개수)"""
    if a["n"] < 2 or b["n"] < 2 or b["sd"] <= 0 or a["sd"] < b["sd"] * ratio or a["sd"] - b["sd"] < 3.0:
        return False
    return math.log(a["sd"] / b["sd"]) / math.sqrt(1.0 / a["n"] + 1.0 / b["n"]) >= 3.0


def _miss_sure(xs, ys, M, gap):
    """xs(ys의 한 부분)의 놓침이 ys 전체 비율보다 우연으론 보기 어려울 만큼 많나 — 튄 노트와 같은 이항 검정, 본 칸 수 M으로 본페로니.
    한 번 무너져 이어서 놓친 것(gap 안)은 여러 번의 실수로 세지 않음. 단 연타·트릴은 노트 자체가 붙어 있어 따로 놓쳐도 이어져 보이므로,
    같은 수를 그 노트들에서 아무렇게나 놓쳤을 때보다 더 붙어 있는 만큼만 줄임 (연타 44개 중 10개를 놓쳐도 못 짚던 것)."""
    ts = sorted(x["t"] for x in xs if x["e"] is None)
    K = sum(1 for x in ys if x["e"] is None)
    if not ts or len(xs) >= len(ys):
        return False

    def lump(q):
        c = [1]
        for a, b in zip(q, q[1:]):
            if b - a <= gap:
                c[-1] += 1
            else:
                c.append(1)
        return c
    c = lump(ts)
    if len(c) < 2:
        return False
    al = np.array(sorted(x["t"] for x in xs))
    rg = np.random.default_rng(len(al))                # 같은 판은 늘 같은 답
    base = np.mean([sum(v * v for v in lump(np.sort(rg.choice(al, len(ts), replace=False)))) for _ in range(200)])
    d = max(1.0, sum(v * v for v in c) / float(base))
    return _binom_sf(int(round(len(ts) / d)), int(round(K / d)), len(xs) / float(len(ys))) < SIG_ALPHA / max(1, M)


MISS_NOTE = " (디맥냥이 놓침에는 노트를 잘못 본 경우가 섞일 수 있어요)"


def _miss_cells(rep):
    """놓침을 견줘 보는 칸 수: 패턴, 버튼, 패턴 안의 버튼"""
    T = rep["tags"]
    return (sum(1 for t in T if T[t].get("n_all", 0) > 0) + len(rep["lanes"])
            + len({(t, x["ch"]) for x in rep.get("notes") or [] if x["ch"].startswith("L") for t in x["tags"] if t in PM_TAGS}))


def _miss_item(rep, tag, base, M):
    """base 노트 안에서 tag 패턴을 유난히 많이 놓쳤으면 그 오답, 아니면 None"""
    xs, ys = [x for x in base if tag in x["tags"]], [x for x in base if tag not in x["tags"]]
    k, k2 = sum(x["e"] is None for x in xs), sum(x["e"] is None for x in ys)
    mr, rr = k / max(1.0, len(xs)), k2 / max(1.0, len(ys))
    if k < 3 or mr < 0.03 or mr < 2.5 * max(rr, 0.004) or not _miss_sure(xs, base, M, rep.get("beat_ms") or 500.0):
        return None
    name = TAG_NAME[tag]
    return _adv("miss_" + tag, 4 + mr * 50, "%s에서 많이 놓침" % name, name,
                "놓침 %d / %d개 (%.1f%%), 나머지 %.1f%%%s." % (k, len(xs), mr * 100, rr * 100, "" if miss_trust(rep) else MISS_NOTE),
                "읽기나 손 배치 때문일 수 있어요.",
                ["이 패턴이 나오는 낮은 레벨 곡으로 모양에 먼저 익숙해지세요."],
                "놓침 %d개 이하 (지금 %d)" % (k // 2, k), ["oh_4k", "react_read"],
                metric=k, spans_=spans(rep, lambda x: tag in x["tags"], lambda x: x["e"] is None))


def _pat_text(tag, notes):
    """패턴 지침. 연타·따닥은 실제로 앞 키를 오래 누르고 있던 때가 절반이 안 되면 '늦게 떼서'라고 하지 않음"""
    pt = PAT_TEXT.get(tag) or PAT_TEXT["single"]
    if tag not in ("jack", "ddak"):
        return pt
    last, n, k = {}, 0, 0
    for x in sorted((x for x in notes if tag in x["tags"]), key=lambda x: x["t"]):
        a, last[x["ch"]] = last.get(x["ch"]), x
        if a is not None and x["t"] - a["t"] <= 400.0 and x["e"] is not None:
            n += 1
            k += "after_long_press" in x["tags"]
    return pt if n and 2 * k >= n else dict(pt, late=(
        "같은 키를 다시 누르는 노트가 늦게 나가요.",
        ["이 구간만 연습 모드에서 느린 속도로, 다시 누르는 노트의 박자까지 미리 세면서 치세요."]))


OUT_CTX = {"rest": "쉼(1박 이상) 뒤 첫 노트", "run_in": "빠른 덩어리 첫 노트", "run_out": "빠른 덩어리 마지막 노트"}


def _out_keys(x):
    """튄 노트를 나눠 볼 칸: 패턴 / 레인 / 손 / 자리(쉼 뒤·덩어리 처음·끝)"""
    ks = [("pat", _note_pat(x)[1]), ("lane", x["ch"])]
    if x.get("hand") in ("왼손", "오른손", "가운데"):
        ks.append(("hand", x["hand"]))
    bp = x.get("bp")
    if bp is not None and bp >= 1.0:
        ks.append(("ctx", "rest"))
    if x.get("fn") and not x.get("fp"):
        ks.append(("ctx", "run_in"))
    if x.get("fp") and not x.get("fn"):
        ks.append(("ctx", "run_out"))
    return ks


def out_counts(rep):
    """칸마다 (튄 노트 수, 친 노트 수) + 전체 (튄 노트, 친 노트) — 곡 기록에도 남겨 여러 곡을 합쳐 봄"""
    win = float(rep["win"])
    H = [x for x in rep.get("notes") or [] if x.get("er", x["e"]) is not None]
    O = [x for x in H if abs(x.get("er", x["e"])) > win]
    cnt = defaultdict(lambda: [0, 0])
    for x in H:
        for k in _out_keys(x):
            cnt[k][1] += 1
    for x in O:
        for k in _out_keys(x):
            cnt[k][0] += 1
    return dict(cnt), len(O), len(H), O


NORM_WIN = 125.0 / 3.0       # 노멀 100% 범위


def _batchim(w):
    """단어 끝 받침 있나 (조사 고르기용) — 끝의 '(…)'는 빼고 봄"""
    w = re.sub(r"\s*\([^)]*\)\s*$", "", w or "").strip()
    if not w:
        return False
    c = w[-1]
    if "가" <= c <= "힣":
        return (ord(c) - 0xAC00) % 28 != 0
    if c.isdigit():
        return c in "013678"
    return False


def _j(w, a, b):
    """받침 있으면 a, 없으면 b를 붙임 (예: _j('왼손', '은', '는'))"""
    return w + (a if _batchim(w) else b)


def out_name(k, mode=None, cfg=None):
    f, v = k
    if f == "pat":
        return next((nm for _, nm, key in SEC_PAT if key == v), "단타(패턴 밖 노트)" if v == "single" else v)
    if f == "lane":
        try:
            return lane_label(mode, v, cfg)
        except Exception:
            return v
    if f == "ctx":
        return OUT_CTX.get(v, v)
    return v


CHORD_SAME = 12.0      # 앞 노트와 이 안(ms)이면 같이 친 것 (화면에서 잰 도달은 동시여도 몇 ms 어긋남)


def out_groups(rep):
    """100% 밖으로 나간 노트가 어느 칸에 곡 전체 비율보다 우연으론 보기 어려울 만큼 몰렸나 (이항 검정, 칸 수로 본페로니)"""
    cnt, nO, nH, O = out_counts(rep)
    if nO < 2 or nH < 30:
        return []
    M = max(1, sum(1 for v in cnt.values() if v[1] > 0))
    # 우연인지 따질 때는 한 번에 같이 놓친 동시치기를 여러 번의 실수로 세지 않게, 한 번에 몇 개씩 몰려 나갔는지로 수를 줄여 봄
    outk, prev, i = defaultdict(lambda: defaultdict(int)), None, 0
    for x in sorted(O, key=lambda x: x["t"]):
        i += prev is not None and x["t"] - prev > CHORD_SAME
        prev = x["t"]
        for k in _out_keys(x):
            outk[k][i] += 1
    res = []
    for k, (ko, nn) in cnt.items():
        if ko < 2 or nn <= 0 or nn >= nH or len(outk[k]) < 2:
            continue
        p0 = nn / nH
        d = sum(c * c for c in outk[k].values()) / float(ko)          # 1 = 모두 따로 나감, 2 = 늘 두 개씩 같이
        pv = _binom_sf(int(round(ko / d)), int(round(nO / d)), p0)
        if pv < SIG_ALPHA / M:
            res.append({"key": k, "k": ko, "n": nn, "exp": p0 * nO, "p": pv, "nO": nO,
                        "notes": [x for x in O if k in _out_keys(x)]})
    # 레인 몰림이 같은 손 몰림 안에 들어가면 손 항목에 '특히 그 레인'으로 붙임
    hands = {g["key"][1]: g for g in res if g["key"][0] == "hand"}
    keep = []
    for g in res:
        if g["key"][0] == "lane":
            hs = [x["hand"] for x in g["notes"]]
            h0 = max(set(hs), key=hs.count) if hs else None
            if h0 in hands and all(h == h0 for h in hs):
                if g["k"] < hands[h0]["k"]:                  # 손에 레인이 하나뿐(5B 가운데)이면 같은 말이라 안 붙임
                    hands[h0].setdefault("sub", []).append(g)
                continue
        keep.append(g)
    keep.sort(key=lambda g: -(g["k"] - g["exp"]))
    # 튄 노트가 앞서 적은 몰림에 전부 들어 있으면 같은 이야기라 뺌 (예: '사이드' 안의 '왼쪽 사이드')
    res2 = []
    for g in keep:
        ids = {id(x) for x in g["notes"]}
        if any(ids <= {id(x) for x in h["notes"]} for h in res2):
            continue
        res2.append(g)
    return res2


def _out_dir(xs):
    nf = sum(1 for x in xs if x["er"] < 0)
    ns = len(xs) - nf
    sure = _binom_sf(max(nf, ns), nf + ns, 0.5) < SIG_ALPHA         # 8 대 4쯤은 우연히도 흔함
    return ("early" if sure and nf >= 2 * max(1, ns) else "late" if sure and ns >= 2 * max(1, nf) else "spread"), nf, ns


def _out_text(g, mode, cfg):
    """튄 노트 몰림 → (제목, 부족한 점, 지침들, 근거)"""
    f, v = g["key"]
    d_, nf, ns = _out_dir(g["notes"])
    nm = out_name(g["key"], mode, cfg)
    dtxt = {"early": "주로 FAST로", "late": "주로 SLOW로", "spread": "FAST·SLOW 양쪽으로"}[d_]
    title = "%s에서 %s 크게 튐" % (nm, dtxt)
    src = []
    if f == "pat":
        pt = _pat_text(v, g["notes"])
        if d_ == "spread":
            lack = "이 패턴에서 평균은 괜찮지만 가끔 손이 따라가지 못하고 크게 빗나가요. 패턴을 확실히 읽지 못한 채 치는 순간이 있어요."
            todo = ["이 패턴이 나오는 구간만 연습 모드에서 느린 속도로 따로 반복해, 매번 같은 손 배치로 치세요.",
                    (pt.get("late") or pt.get("early"))[1][0]]
        else:
            lack, todo = pt.get(d_) or pt.get("late")
            todo = list(todo)[:2]
        src = PAT_SRC.get(v) or []
    elif f == "ctx":
        tx = _OUT_CTX_TEXT[v]
        lack, todo = tx.get(d_) or (
            "이 자리에서 박자를 놓쳐 앞뒤로 크게 빗나가요.", tx["early"][1][:1] + tx["late"][1][:1])
        todo = list(todo)
    else:
        who = nm if f == "hand" else "이 레인"
        side = {"early": "먼저 나가요", "late": "늦게 나가요", "spread": "앞뒤로 빗나가요"}[d_]
        lack = "평균은 다른 노트와 비슷한데, %s 손가락이 가끔 크게 %s." % (who, side)
        todo = ["%s 노트만 의식해서 치는 연습을 하세요. 쉬운 곡에서 그 손가락만 판정선 정중앙을 노리세요." % who,
                "그 레인 키가 걸리거나 덜 눌리지 않는지, 손가락 위치가 키 가운데인지도 확인하세요."]
    return title, lack, todo, src


def out_items(rep, cfg=None):
    """튄 노트 몰림 → 오답 항목 (판정 손해 = 곡 전체 비율보다 더 나간 개수)"""
    out = []
    mode = rep["mode"]
    for g in out_groups(rep):
        title, lack, todo, src = _out_text(g, mode, cfg)
        d_, nf, ns = _out_dir(g["notes"])
        far = max(g["notes"], key=lambda x: abs(x["er"]))["er"]
        nm = out_name(g["key"], mode, cfg)
        sub = ""
        if g.get("sub"):
            sub = " 특히 " + ", ".join("%s %d개" % (out_name(s_["key"], mode, cfg), s_["k"]) for s_ in g["sub"]) + "."
        wrong = ("100%% 밖으로 나간 노트 %d개 중 %d개가 %s. %s 친 노트의 %.0f%%라 곡 전체와 같은 비율이면 %.1f개였을 거예요 "
                 "(우연히 이만큼 몰릴 확률 %s). FAST %d · SLOW %d, 가장 크게 %s ms.%s"
                 % (g["nO"], g["k"], _j(nm, "이에요", "예요"), _j(nm, "은", "는"), g["n"] / max(1, rep["hit"]) * 100, g["exp"],
                    ("%.1f%%" % (g["p"] * 100)) if g["p"] >= 0.001 else "0.1% 미만", nf, ns, fmt(far), sub))
        ts = sorted(set(mmss(x["t"]) for x in g["notes"]))
        ex = g["k"] - g["exp"]
        it = _adv("out_%s_%s" % g["key"], ex, title, nm, wrong, lack, todo,
                  "%s에서 100%% 밖 %d개 이하" % (nm, max(1, int(math.ceil(g["exp"])))), src, "fix", metric=g["k"],
                  spans_=ts)
        it["cost"] = (round(ex, 1), round(ex, 1))
        it["p"] = g["p"]
        it["_outs"] = [x["t"] for x in g["notes"]]
        out.append(it)
    return out


def read_note(rep):
    """노트를 다 못 읽었거나 노트 아닌 것이 많이 섞인 판이면 그 안내 글, 아니면 None. 이런 판은 분석도 통계도 안 함.
    기준은 영점 추천(session.count_ok)과 같게: 게임 노트 수의 85~110%"""
    g = rep.get("game")
    tot = int(sum(g)) if g else 0
    if tot <= 0 or 0.85 * tot <= rep["n"] <= 1.10 * tot:
        return None
    if rep["n"] < tot:
        from .edition import is_clean
        return ("게임 노트 %s개 중 %s개만 읽은 판이라 분석하지 않았어요. 디맥냥이 창이 기어를 가리지 않는지, [설정]의 노트 스킨이 게임과 맞는지 봐 주세요." if is_clean() else
                "게임 노트 %s개 중 %s개만 읽은 판이라 분석하지 않았어요. 인디케이터나 디맥냥이 창이 기어를 가리지 않는지, [설정]의 노트 스킨이 게임과 맞는지 봐 주세요.") % (
            format(tot, ","), format(rep["n"], ","))
    return "노트가 아닌 그림이 섞여 읽힌 판이라 분석하지 않았어요 (게임 %s개, 디맥냥이 %s개). [설정]의 노트 스킨이 게임과 맞는지 봐 주세요." % (
        format(tot, ","), format(rep["n"], ","))


def miss_trust(rep):
    """분석기 놓침을 믿어도 되는지: 게임 결과 BREAK와 비교 (None = 결과 없음, False = 분석기 놓침이 BREAK의 2배 넘게 많음
    → 화면 효과 등을 노트로 잘못 본 가짜 노트가 섞였다는 뜻). BREAK가 0이면 놓친 노트는 없었던 것"""
    g = rep.get("game")
    brk = int(g[11]) if g and len(g) > 11 else int(g[2]) if g and len(g) == 3 else None
    return None if brk is None else rep["all"]["miss"] == 0 if brk == 0 else rep["all"]["miss"] <= max(3, 2 * brk)


def key_lines(rep, cfg=None):
    """헛누름이 잦은 키, 채터링이 의심되는 키를 한 줄씩. 버릇이 아니라 참고라서 오답과 섞지 않음 (사이드의 간접 입력처럼 일부러 두는 것도 있음)
    헛누름은 게임 노트 수를 알 때만 말하고, 덜 읽은 노트 수만큼은 그 노트를 친 것으로 보고 뺀다."""
    def nm(k):
        lb = lane_label(rep["mode"], rep["key_ch"][k], None)
        return "%s (%s)" % (lb, key_name(k))
    out, g = [], rep.get("game")
    if g and sum(g) > 0:
        less = max(0, int(sum(g)) - rep["n"])
        v = [(c - less, k) for k, c in rep["ghost_keys"].items()]
        v = sorted((x for x in v if x[0] >= 10 and x[0] >= 0.05 * rep["key_presses"][x[1]]), reverse=True)[:3]
        if v:
            out.append("자주 헛눌리는 키: " + ", ".join("%s %d번" % (nm(k), c) for c, k in v))
    v = sorted(((c, k) for k, c in rep["chatter_keys"].items() if c >= 3), reverse=True)[:3]      # 한두 번은 우연일 수 있음
    if v:
        out.append("채터링이 의심되는 키: " + ", ".join("%s %d번" % (nm(k), c) for c, k in v))
    return out


def _without(rep, left):
    """rep에서 left 노트만 남긴 보고서 (패턴·레인·손 통계를 다시 냄) — 이미 찾은 약점을 빼고 다음 약점을 찾을 때"""
    def st(xs, k="e"):
        s = _stats([x[k] for x in xs if x["e"] is not None], sum(1 for x in xs if x["e"] is None))
        s["n_all"] = len(xs)
        return s

    def alone(xs):
        return [x for x in xs if x.get("gs", 1) < 2]
    N = [dict(x) for x in left]
    q = dict(rep, notes=N, n=len(N), hit=sum(x["e"] is not None for x in N), all=dict(rep["all"], **st(N)))
    main = [x for x in N if x["ch"].startswith("L")]
    mu = st(alone(main))["mean"]
    adj = {}
    for h in ("왼손", "오른손", "가운데"):             # 손 전체 치우침은 패턴 비교에서 뺌 (_an_base와 같게)
        v = st(alone([x for x in main if x["hand"] == h]))
        adj[h] = v["mean"] - mu if v["n"] >= 60 else 0.0
    for x in N:
        x["ea"] = None if x["e"] is None else x["e"] - (adj.get(x["hand"], 0.0) if x["ch"].startswith("L") else 0.0)
    q["tags"] = {}
    for t in rep["tags"]:
        a, b = [x for x in N if t in x["tags"]], [x for x in N if t not in x["tags"]]
        s = dict(st(a), rest=st(b))
        s["d"], s["z"] = _cmp(st(a, "ea"), st(b, "ea"))
        q["tags"][t] = s
    for k, f in (("lanes", "ch"), ("hands", "hand")):
        q[k] = {}
        for v, old in rep[k].items():
            xs = [x for x in N if x[f] == v]
            if xs:
                q[k][v] = dict(old, nc=st(alone(xs)), **st(xs))
    return q


def _whole_too(x, rep):
    """두 번째 찾기의 '늦음·빠름'은 곡 전체로 재도 같은 쪽으로 절반 넘게 남아야 인정.
    (늦은 노트를 빼고 나면 나머지가 빨라져서, 곡 평균과 비슷한 패턴까지 늦어 보임)"""
    rid = x["id"]
    if rid.startswith("pat_"):
        d = rep["tags"][_item_tag(rid)]["d"]
    elif rid.startswith("lane_") and not rid.startswith("lane_miss_"):
        q = [y for y in rep["notes"] if y["e"] is not None and y.get("gs", 1) < 2]
        a = [y for y in q if y["ch"] == rid[5:]]
        b = [y["e"] for y in q if a and y["hand"] == a[0]["hand"] and y["ch"] != rid[5:]]
        d = float(np.mean([y["e"] for y in a]) - np.mean(b)) if a and b else 0.0
    else:
        return True
    m = x["metric"] or 0.0
    return d * m > 0 and abs(d) >= 0.5 * abs(m)


def advise(rep, cfg=None):
    """보고서 → 오답 목록 (중요한 순서). kind: fix(오답) / good(잘한 점) / info(참고)"""
    if not rep or read_note(rep):
        return []
    out, left = _own_only(_dedupe(_lucky(_find(rep, cfg), _looks(rep))), rep)
    # 약점이 둘 이상이면 첫 약점이 '나머지 노트'에 섞여 다음 약점을 가림 → 찾은 약점의 노트를 빼고 다시 찾음
    n0 = len(rep.get("notes") or [])
    for _ in range(3):
        if len(left) == n0 or len(left) < 200:
            break
        n0, q = len(left), _without(rep, left)
        have = {x["id"] for x in out}
        tags = {_item_tag(k) for k in have} - {None}
        fam = {"out_pat_" + key for tg, _, key in SEC_PAT if tg in tags}
        more = [x for x in _lucky(_find(q, cfg), _looks(rep), len([x for x in out if x["kind"] == "fix"])) if x["kind"] == "fix" and x["id"] not in have and x["id"] not in fam
                and x["id"].startswith(("pat_", "sd_", "miss_", "lane_", "out_")) and x["id"] not in ("sd_high", "sd_good")
                and _item_tag(x["id"]) not in tags]
        more = [x for x in more if _whole_too(x, rep)]
        more, left = _own_only(_dedupe(more), q)
        for x in more:
            x["_base"] = q["notes"]
            x["wrong"] += " (앞에서 찾은 오답의 노트를 빼고 견준 값)"
        out += more
    # 늦음·흔들림으로 짚은 패턴은 많이 놓치기도 했는지, 다른 약점의 노트를 빼고 한 번 더 봄
    if miss_trust(rep) is not False:
        tags = {_item_tag(x["id"]) for x in out if x["kind"] == "fix"} - {None}
        for tg in sorted(tags - {x["id"][5:] for x in out if x["id"].startswith("miss_")}):
            if tg not in TAG_NAME:
                continue
            base = [y for y in rep["notes"] if tg in y["tags"] or not (y["tags"] & (tags - {tg}))]
            x = _miss_item(rep, tg, base, _miss_cells(rep))
            if x:
                x["_base"] = base
                out.append(x)
    _tier(out, rep)
    out = _join_same(out, rep)
    out.sort(key=lambda x: ({"fix": 0, "deep": 1}.get(x["kind"], 2),
                            -(x.get("cost") or (0, 0))[0 if x["kind"] == "fix" else 1] - x.get("lost", 0), -x["score"]))
    return out


def _tail(z, n=None):
    """확실성 z가 우연히 나올 확률 (양쪽). n = 적은 쪽 노트 수: 몇 개 안 되는 노트로 잰 값은 그만큼 덜 믿음 (t 분포, Wallace 근사)"""
    z = abs(z)
    if n is not None:
        v = max(1.0, n - 1.0)
        z = (8 * v + 1) / (8 * v + 3) * math.sqrt(v * math.log1p(z * z / v))
    return math.erfc(z / math.sqrt(2.0))


def _looks(rep):
    """한 판에서 견줘 보는 횟수 (늦음·흔들림·모양). 많이 볼수록 우연히 걸리는 것이 생기므로 _lucky에서 이만큼 엄하게 봄"""
    T, SH, C = rep["tags"], rep.get("shape") or {}, rep["chord"]
    m = sum((T[t]["n"] >= MIN_N) + (T[t]["n"] >= 30) for t in T)
    m += sum(s["n"] >= 40 for s in rep["lanes"].values()) + sum(s["n"] >= MIN_N for s in rep["hold"].values())
    m += (2 + sum(v[1] >= 15 for v in C["lane_off"].values())) if C["n"] >= 15 else 0
    for sh in SH.values():
        if isinstance(sh, dict) and sh.get("runs", 0) >= 5:
            m += 4 + sum(v["n"] >= 15 for v in sh.get("tr", {}).values())
    m += sum(1 for v in out_counts(rep)[0].values() if v[1] > 0)          # 크게 튐이 몰렸나 보는 칸
    return m + 11          # 빽빽한 구간 둘, 연타 이어짐, 오래 누름, 양손 트릴, 손 둘, 계단 방향, 후반 둘, 실수 뒤


def _lucky(out, M, found=0):
    """여러 가지를 한꺼번에 봐서 우연히 걸린 것 빼기 (벤야미니-호크버그). found = 앞서 이미 인정한 약점 수"""
    ps = sorted(x["p"] for x in out if x.get("p") is not None)
    k = max([i + 1 for i, p in enumerate(ps) if p <= SIG_ALPHA * (i + 1 + found) / max(1, M)] or [0])
    lim = ps[k - 1] if k else -1.0
    return [x for x in out if x.get("p") is None or x["p"] <= lim]


def _find(rep, cfg=None):
    """보고서 → 오답 후보 (겹침 정리 전)"""
    out = []
    mode = rep["mode"]
    win = rep["win"]
    a = rep["all"]
    T = rep["tags"]
    dev = win * 0.4            # 이 정도 넘게 벗어난 노트를 '틀린 노트'로 보고 구간을 찾는다
    IF = rep.get("infl", 1.0)  # 오차가 물결처럼 이어지는 만큼 확실성을 낮춤

    g = rep.get("game")
    brk = int(g[11]) if g and len(g) > 11 else int(g[2]) if g and len(g) == 3 else None
    miss_ok = miss_trust(rep)
    beat = rep.get("beat_ms") or 500.0
    main_ = [x for x in rep.get("notes") or [] if x["ch"].startswith("L")]
    M_miss = _miss_cells(rep)
    miss_note = "" if miss_ok else MISS_NOTE

    def where_tag(tag, k):
        sign = 1 if k == "late" else -1

        def bad(x):
            return x["e"] is None or (x["e"] - rest_mean) * sign >= dev
        rest_mean = T[tag]["rest"]["mean"] if "rest" in T[tag] else a["mean"]
        return spans(rep, lambda x: tag in x["tags"], bad)

    # 1) 전체 치우침
    m = a["mean"]
    sg = T.get("single", {})
    ref = sg["mean"] if sg.get("n", 0) >= 40 else None
    hh = rep["hands"]
    hands_same = all(hh[h]["n"] < 60 or (hh[h]["mean"] * m > 0 and abs(hh[h]["mean"]) >= 3.0)
                     for h in ("왼손", "오른손") if h in hh)
    if abs(m) >= 4.0 and a["n"] >= 200 and hands_same and (ref is None or (ref * m > 0 and abs(ref) >= 3.0)):
        k = "일찍(FAST 쪽)" if m < 0 else "늦게(SLOW 쪽)"
        out.append(_adv("bias", abs(m) * 2.0, "곡 전체가 %s 치우침" % k, "곡 전체 (패턴과 상관없이 고르게)",
                        "평균 %s ms%s." % (fmt(m), (", 느린 단타에서도 %s ms" % fmt(ref)) if ref is not None else ""),
                        "손 습관보다는 영점(판정 타이밍) 설정과 내 감각이 어긋나 있을 가능성이 커요.",
                        ["다른 곡에서도 계속 그러면, 게임의 판정 타이밍을 [판정선] 탭에 나온 추천값으로 바꾸세요.",
                         "영점을 아직 안 맞췄다면 튜토리얼의 [영점 맞추기]부터 하세요.",
                         "특정 패턴에서만 치우친다면 영점은 건드리지 마세요.",
                         "한 번 맞춘 뒤에는 그날 컨디션이나 곡마다 바꾸지 마세요."],
                        "편한 곡에서 평균 ±2 ms 안 (지금 %s ms)" % fmt(m), ["etterna", "oh_acc", "bandori", "iidx_judge", "iidx_fasttrap"],
                        metric=round(m, 1)))
    elif abs(m) >= 4.0 and ref is not None and abs(ref) < 2.5:
        out.append(_adv("bias_pattern", abs(m), "평균 치우침은 패턴 탓 (영점은 그대로)", "곡 전체",
                        "전체 평균 %s ms인데 느린 단타는 %s ms." % (fmt(m), fmt(ref)),
                        "쉬운 곳은 정확한데 특정 패턴에서 한쪽으로 몰려서 평균이 끌려갔어요.",
                        ["아래 패턴별 오답을 고치세요. 이럴 때 영점을 옮기면 잘 치던 곳이 틀어져요.",
                         "[판정선] 탭이 바꾸라고 해도, 이 곡 때문일 수 있으니 다른 곡을 두세 판 더 친 뒤에 정하세요."],
                        "", ["bandori", "etterna", "iidx_fasttrap"], "info"))

    # 2) 흔들림 수준
    sd = a["sd"]
    if a["n"] >= 100:
        r = sd / NORM_WIN                # 손의 흔들림은 게임 판정 종류와 상관없음: 하드·맥스라고 '넓게 흩어짐'이라 하지 않게 노멀 폭으로 잼
        if r <= 0.25:
            out.append(_adv("sd_good", 3, "흔들림이 아주 작아요", "곡 전체",
                            "흔들림 ±%.1f ms." % sd, "",
                            ["이제는 치우침과 패턴별 약점을 다듬는 단계예요."], "", ["sms", "ur"], "good"))
        elif r >= 0.45:
            out.append(_adv("sd_high", 6 + (r - 0.45) * 30, "판정이 넓게 흩어짐", "곡 전체",
                            "흔들림 ±%.1f ms, 100%% 밖 %.0f%%." % (sd, a["out"] * 100),
                            "흔들림은 영점으로 못 고쳐요. 곡이 실력보다 어려워 처리에 급급하거나, 박자를 '보고 반응'해서 치는 비중이 커요.",
                            ["정확도 연습은 풀콤이 여유 있는 한두 단계 낮은 곡, BPM이 일정한 곡으로 하세요.",
                             "화면만 보지 말고 음악 박자에도 맞추세요."] +
                            (["가끔 게임 판정을 하드로 바꿔 쉬운 곡을 치면 대충 치는 버릇이 줄어요."] if judge_of(rep) == "normal" else []),
                            "흔들림 ±%.0f ms 이하 (지금 ±%.1f)" % (sd * 0.9, sd), ["sms", "challenge", "oh_acc", "visual", "dc_lowlv",
                                                                         "bms_uya", "bms_tight"],
                            metric=round(sd, 1)))

    # 3) 곡 난이도
    miss_n = brk if brk is not None else a["miss"]
    miss_r = miss_n / max(1, rep["n"])
    er_ = [abs(x.get("er", x["e"])) for x in rep.get("notes") or [] if x["e"] is not None]
    wide = sum(v > NORM_WIN for v in er_) / max(1, len(er_)) if win < NORM_WIN else a["out"]      # 노멀이었다면 100% 밖이었을 비율
    if (miss_r >= 0.03 and (miss_ok is not False)) or wide >= 0.25:
        out.append(_adv("too_hard", 5 + miss_r * 60 + wide * 10, "정확도 연습용으로는 어려운 곡", "곡 전체",
                        "%s %d개 (%.1f%%), 100%% 밖 %.0f%%." % ("게임 BREAK" if brk is not None else "놓침", miss_n,
                                                            miss_r * 100, a["out"] * 100),
                        "처리하기 바쁜 곡에서는 '일단 누르기'가 먼저라 판정 습관이 망가지기 쉬워요.",
                        ["이 곡은 클리어·처리력 연습으로 두세요.",
                         "판정 연습은 BREAK가 거의 없고 정확도 95~99%가 나오는 곡에서 하세요.",
                         "어려운 곡만 반복(꼴박)하지 말고 한 단계 낮은 곡 여러 개와 섞어서 치세요."],
                        "", ["challenge", "bandori", "dc_setup", "dc_speed", "dc_rotate", "bms_uya"]))

    # 4) 밀도
    burst, calm = T["burst"], T["calm"]
    if burst["n"] >= MIN_N and calm["n"] >= MIN_N:
        d, z = _cmp(burst, calm)
        z /= IF
        ds = rep.get("dens_strat")
        # 같은 패턴끼리 비교해도 차이가 남아 있어야 '밀도 때문' (아니면 그 구간의 패턴 오답으로 이미 나옴)
        if abs(d) >= 4.0 and abs(z) >= 3.0 and (ds is None or (ds * d > 0 and abs(ds) >= 3.0)):
            k = "late" if d > 0 else "early"
            sign = 1 if d > 0 else -1
            sp = spans(rep, lambda x: "burst" in x["tags"],
                       lambda x: x["e"] is None or (x["e"] - calm["mean"]) * sign >= dev)
            if k == "early":
                out.append(_adv("rush", abs(d) * 1.6 + min(abs(z), 8) * 0.3, "빽빽한 구간에서 서둘러 일찍 침",
                                "밀도 높은 구간 (초당 %.0f노트 이상)" % rep["dens_hi"],
                                "평균 %s ms, 한산한 구간 %s ms → %.1f ms 일찍 (노트 %d개). 같은 패턴끼리 비교해도 %.1f ms 일찍."
                                % (fmt(burst["mean"]), fmt(calm["mean"]), abs(d), burst["n"], abs(ds if ds is not None else d)),
                                "노트가 몰리면 놓칠까 봐 '시간을 벌려고' 앞당기는 패닉 반응이에요. 일찍 치는 것 ≠ 빠르게 치는 것.",
                                ["비슷한 밀도의 쉬운 곡에서 판정선 정중앙을 맞추는 연습을 하세요.",
                                 "빽빽해질수록 속으로 '여유 있게, 소리에 맞춰'를 떠올리세요.",
                                 "이 때문에 영점·판정선을 바꾸지 마세요."],
                                "빽빽한 구간과 한산한 구간 차이 ±3 ms 안 (지금 %s)" % fmt(d), ["rush", "bandori", "arca_early", "iidx_judge"],
                                metric=round(d, 1), spans_=sp))
                out[-1]["p"] = _tail(z, burst["n"])
            else:
                out.append(_adv("lag", abs(d) * 1.6 + min(abs(z), 8) * 0.3, "빽빽한 구간에서 늦게 따라감",
                                "밀도 높은 구간 (초당 %.0f노트 이상)" % rep["dens_hi"],
                                "평균 %s ms, 한산한 구간 %s ms → %.1f ms 늦게 (노트 %d개). 같은 패턴끼리 비교해도 %.1f ms 늦게."
                                % (fmt(burst["mean"]), fmt(calm["mean"]), abs(d), burst["n"], abs(ds if ds is not None else d)),
                                "노트를 미리 읽지 못하고 판정선 근처에서 '보고 반응'해서 치고 있어요.",
                                ["시선을 판정선보다 조금 위에 고정해 미리 읽으세요.",
                                 "노트를 하나씩이 아니라 모양(덩어리)으로 보세요.",
                                 "배속은 패턴마다 바꾸지 말고 한 값으로 꾸준히 쓰세요."],
                                "차이 ±3 ms 안 (지금 %s)" % fmt(d), ["react_read", "arca_gaze", "etterna", "iidx_slow", "iidx_yoko"],
                                metric=round(d, 1), spans_=sp))
                out[-1]["p"] = _tail(z, burst["n"])
        if burst["n"] >= 40 and _wider(burst, calm, 1.35):
            out.append(_adv("burst_sd", 4 + (burst["sd"] / max(1, calm["sd"]) - 1.35) * 8, "빽빽한 구간에서 판정이 크게 흔들림",
                            "밀도 높은 구간", "흔들림 ±%.1f ms (한산한 구간 ±%.1f ms)." % (burst["sd"], calm["sd"]),
                            "처리 한계 근처라 손이 따라가기 바쁜 상태예요.",
                            ["그 밀도를 여유 있게 칠 수 있는 낮은 레벨 곡으로 '정확히' 치는 시간을 늘리세요.",
                             "체력 구간 정확도와 기술 구간 정확도는 따로 연습해야 늘어요."],
                            "흔들림 ±%.0f ms 이하 (지금 ±%.1f)" % (max(calm["sd"], burst["sd"] * 0.85), burst["sd"]),
                            ["oh_acc", "challenge", "bms_jose"], metric=round(burst["sd"], 1),
                            spans_=spans(rep, lambda x: "burst" in x["tags"],
                                         lambda x: x["e"] is None or abs(x["e"] - burst["mean"]) >= win * 0.6)))
            out[-1]["p"] = _tail(math.log(burst["sd"] / calm["sd"]) / math.sqrt(1.0 / burst["n"] + 1.0 / calm["n"]))

    # 5) 패턴별
    for tag in ("single", "stream", "chord2", "chord3", "jack", "ddak", "trill", "stair") + NEW_PAT + ("long", "hold", "side", "trigger", "bpm"):
        s = T.get(tag)
        if not s or s["n"] < MIN_N:
            continue
        name = TAG_NAME[tag]
        r = s["rest"]
        d, z = s["d"], s["z"]
        if tag != "hold" and abs(d) >= 4.0 and abs(z) >= 3.0:
            k = "late" if d > 0 else "early"
            lack, todo = _pat_text(tag, rep["notes"])[k]
            sc = abs(d) * 1.4 + min(abs(z), 8) * 0.3 + math.log10(s["n"])
            if tag == "bpm":
                sc *= 0.6
                lack += " (디맥냥이도 변속 지점에선 측정이 몇 ms 덜 정확해요.)"
            out.append(_adv("pat_%s_%s" % (tag, k), sc, "%s %s%s 침" % (josa(name, "을를"), "다른 노트보다 " if s["mean"] * d <= 0 else "",
                                                                     "늦게" if d > 0 else "일찍"), name,
                            "평균 %s ms (노트 %d개), 이 곡 나머지 노트 %s ms → %.1f ms %s."
                            % (fmt(s["mean"]), s["n"], fmt(r["mean"]), abs(d), "늦게" if d > 0 else "일찍"),
                            lack, todo, "다음 곡에서 나머지와 차이 ±3 ms 안 (지금 %s)" % fmt(d), PAT_SRC[tag],
                            metric=round(d, 1), spans_=where_tag(tag, k)))
            out[-1]["p"] = _tail(z, s["n"])
        if s["n"] >= 30 and _wider(s, r, 1.35):
            lack = ("속도가 바뀐 뒤 새 박자에 맞추는 동안 흔들려요 (디맥냥이도 변속 지점에선 측정이 몇 ms 덜 정확해요)."
                    if tag == "bpm" else "이 패턴에 아직 익숙하지 않아 칠 때마다 타이밍이 달라져요.")
            out.append(_adv("sd_" + tag, (1.5 if tag == "bpm" else 2.5) + (s["sd"] - r["sd"]) * 0.35,
                            "%s에서 판정이 흔들림" % name, name,
                            "흔들림 ±%.1f ms (노트 %d개), 나머지 노트 ±%.1f ms." % (s["sd"], s["n"], r["sd"]), lack,
                            ["이 패턴이 많이 나오는 쉬운 곡에서 정확히 치는 연습을 하세요.",
                             "약한 패턴부터 메우면 전체 실력이 같이 올라요."],
                            "흔들림 ±%.0f ms 이하 (지금 ±%.1f)" % (max(r["sd"], s["sd"] * 0.85), s["sd"]),
                            ["oh_4k", "sdvx_phys"], metric=round(s["sd"], 1),
                            spans_=spans(rep, lambda x, tg=tag: tg in x["tags"],
                                         lambda x, mu=s["mean"]: x["e"] is None or abs(x["e"] - mu) >= win * 0.6)))
            out[-1]["p"] = _tail(math.log(s["sd"] / r["sd"]) / math.sqrt(1.0 / s["n"] + 1.0 / r["n"]))
        x = _miss_item(rep, tag, rep["notes"], M_miss) if miss_ok is not False else None
        if x:
            out.append(x)

    # 6) 연타 사슬: 두 번째 → 세 번째 이후
    J = rep["jack"]
    if J.get(2, {}).get("n", 0) >= 15 and J.get(3, {}).get("n", 0) >= 15:
        dj = J[3]["mean"] - J[2]["mean"]
        sej = math.sqrt(_var(J[3]) + _var(J[2])) or 1e-9
        if abs(dj) >= 5.0 and abs(dj) / sej / IF >= 3.0:
            lt = dj > 0
            out.append(_adv("jack_drift", abs(dj) * 1.2, "연타가 이어질수록 %s" % ("점점 늦어짐" if lt else "점점 빨라짐"),
                            "같은 레인 3연타 이상",
                            "두 번째 노트 %s ms → 세 번째 이후 %s ms." % (fmt(J[2]["mean"]), fmt(J[3]["mean"])),
                            ("키를 끝까지 누르고 늦게 떼거나, 힘이 들어가서 누를 때마다 조금씩 밀려요." if lt else
                             "연타가 이어지면 박자보다 빨리 달려요."),
                            (["가볍게 튕기듯 치세요. 누르는 힘보다 빨리 떼는 걸 의식하세요.",
                              "손가락 끝에 힘을 주지 말고 손목 스냅·팔뚝으로 치세요.",
                              "손목·팔뚝이 타는 느낌이면 멈추고 풀어 주세요."] if lt else
                             ["연타 개수를 소리로 세면서 일정한 간격으로 치세요."]),
                            "두 번째와 세 번째 이후 차이 ±3 ms 안 (지금 %s)" % fmt(dj),
                            ["oh_4k", "fatigue", "iidx_jack", "bms_jose"] if lt else ["rush"], metric=round(dj, 1),
                            spans_=spans(rep, lambda x: x["jp"] >= 3,
                                         lambda x: x["e"] is None or (x["e"] - J[2]["mean"]) * (1 if lt else -1) >= dev)))
            out[-1]["p"] = _tail(dj / sej / IF, min(J[2]["n"], J[3]["n"]))

    # 6-1) 키를 오래 누른 뒤 같은 레인 다음 노트가 늦는지
    Dw = (rep.get("dwell") or {}).get("cmp")
    if Dw and Dw["n_long"] >= 20 and Dw["n_short"] >= 20 and Dw["d"] >= 4.0 and Dw["d"] / Dw["se"] / IF >= 3.0:
        dwi = rep["dwell"]
        out.append(_adv("long_press", Dw["d"] * 1.3, "키를 오래 누른 다음 노트가 늦음",
                        "같은 레인에 다음 노트가 빨리 오는 곳 (연타·폭타)",
                        "다음 노트까지 간격의 절반 넘게 누르고 있던 뒤 %s ms, 짧게 뗀 뒤 %s ms → %.1f ms 늦게 "
                        "(오래 누른 경우 %d번, 간격이 비슷한 것끼리 비교). 빠른 곳에서 누르고 있는 시간은 보통 간격의 %.0f%%."
                        % (fmt(Dw["long_mean"]), fmt(Dw["short_mean"]), Dw["d"], Dw["n_long"],
                           (dwi.get("fast_ratio_med") or 0) * 100),
                        "키를 끝까지 꾹 누르고 늦게 떼면 손가락이 돌아올 시간이 모자라 다음 누름이 밀려요. "
                        "빽빽해지면 힘이 들어가 더 오래 누르게 되기 쉬워요.",
                        ["누르자마자 떼는 느낌으로 짧게 치세요. 누르는 힘보다 빨리 떼는 걸 의식하세요.",
                         "손가락 끝에 힘을 빼고 손목 스냅·팔뚝으로 튕기듯 치세요."],
                        "오래 누른 뒤와 짧게 뗀 뒤 차이 ±3 ms 안 (지금 %s)" % fmt(Dw["d"]),
                        ["oh_stream", "iidx_jack", "oh_4k"], metric=round(Dw["d"], 1),
                        spans_=spans(rep, lambda x: "after_long_press" in x["tags"],
                                     lambda x: x["e"] is None or x["e"] - Dw["short_mean"] >= dev)))
        out[-1]["p"] = _tail(Dw["d"] / Dw["se"] / IF, Dw["n_long"])

    # 7) 트릴: 손별·손가락별
    th = rep["trill"]["hand"]
    if "왼손" in th and "오른손" in th and th["왼손"]["n"] >= 15 and th["오른손"]["n"] >= 15:
        d = th["왼손"]["mean"] - th["오른손"]["mean"]
        se = math.sqrt(_var(th["왼손"]) + _var(th["오른손"])) or 1e-9
        if abs(d) >= 6.0 and abs(d) / se / IF >= 3.0:
            late = "왼손" if d > 0 else "오른손"
            out.append(_adv("trill_hand", abs(d) * 1.3, "양손 트릴에서 %s이 늦음" % late, "양손 트릴 (%s)" % late,
                            "트릴 안에서 왼손 %s ms, 오른손 %s ms → %s이 %.1f ms 늦게."
                            % (fmt(th["왼손"]["mean"]), fmt(th["오른손"]["mean"]), late, abs(d)),
                            "한 손이 리듬을 끌고 %s이 따라가는 상태예요. 덜 쓰는 손이 늦는 경우가 흔해요." % late,
                            ["%s만으로 같은 리듬을 일정한 간격으로 치는 연습을 따로 하세요." % late,
                             "양손 트릴은 느린 템포에서 두 손 간격을 똑같이 맞추는 것부터."],
                            "양손 차이 ±3 ms 안 (지금 %.1f ms)" % abs(d), ["bimanual", "sdvx_phys"], metric=round(abs(d), 1),
                            spans_=spans(rep, lambda x: "trill" in x["tags"] and _side(x) == late,
                                         lambda x: x["e"] is None or x["e"] - th["왼손" if late == "오른손" else "오른손"]["mean"] >= dev
                                         if True else False)))
            out[-1]["p"] = _tail(d / se / IF, min(v["n"] for v in th.values()))
    tl = rep["trill"]["lane"]
    tr = rep["trill"]["lane_res"]      # 레인 자체의 치우침을 뺀, 트릴에서만 생기는 차이
    for hd in ("왼손", "오른손"):
        chs = [c for c in tr if rep["lanes"].get(c, {}).get("hand") == hd and tr[c]["n"] >= 15]
        if len(chs) >= 2:
            ms_ = sorted(chs, key=lambda c: tr[c]["mean"])
            hi_, lo_ = tr[ms_[-1]], tr[ms_[0]]
            d = hi_["mean"] - lo_["mean"]
            se = math.sqrt(_var(hi_) + _var(lo_)) or 1e-9
            if d >= 7.0 and d / se / IF >= 3.0:
                lab = lane_label(mode, ms_[-1], cfg)
                out.append(_adv("trill_finger_" + ms_[-1], d * 1.1, "%s 트릴에서 %s 늦음" % (hd, josa(lab, "이가")),
                                "%s 트릴 (%s ↔ %s)" % (hd, lab, lane_label(mode, ms_[0], cfg)),
                                "트릴 안에서 %s %s ms, %s %s ms (각 레인 평소 치우침을 빼도 %.1f ms 차이)."
                                % (lab, fmt(tl[ms_[-1]]["mean"]), lane_label(mode, ms_[0], cfg), fmt(tl[ms_[0]]["mean"]), d),
                                "같은 손 안에서 이 손가락이 덜 독립적으로 움직여요.",
                                ["이 두 손가락 트릴을 천천히, 간격을 똑같이 치는 연습을 하세요."],
                                "두 레인 차이 ±3 ms 안 (지금 %.1f ms)" % d, ["sdvx_phys"], metric=round(d, 1)))
                out[-1]["p"] = _tail(d / se / IF, min(hi_["n"], lo_["n"]))

    # 8) 동치
    C = rep["chord"]
    if C["n"] >= 15:
        if C["spread"] >= 12.0 and C["spread"] >= C["expect"] * 1.3:
            out.append(_adv("chord_spread", 3 + C["spread"] * 0.25, "동치에서 손가락이 따로 내려옴", "동치 전체",
                            "동치 안 누른 시각 차이 중앙값 %.1f ms (10개 중 1개는 %.0f ms 이상). "
                            "손가락이 서로 상관없이 흔들릴 때 예상되는 %.1f ms보다도 커요."
                            % (C["spread"], C["spread_p90"], C["expect"]),
                            "손가락을 하나씩 굴리듯 내리거나 손 모양을 늦게 잡아요.",
                            ["동치는 손 모양을 미리 만들어 두고 한 번에 내리세요.",
                             "노트를 하나씩 보지 말고 가로 모양으로 한 번에 읽으세요."],
                            "차이 중앙값 %.0f ms 이하 (지금 %.1f)" % (max(8.0, C["spread"] * 0.8), C["spread"]), ["chord", "iidx_yoko"],
                            metric=round(C["spread"], 1)))
            out[-1]["p"] = _binom_sf(sum(v > C["expect"] for v in C["spreads"]), C["n"], 0.5)
        wo = C["without"]
        # 가장 뚜렷한 레인이 정말 오답일 때만 나머지를 다시 봄
        tm = C["lane_off"].get(wo["top"])
        top_on = tm is not None and abs(tm[0]) >= 6.0 and abs(tm[0]) / (tm[2] / math.sqrt(tm[1])) >= 3.5

        def own(v0, xs):
            """그 레인이 든 동치를 빼도 차이가 절반 넘게 남나"""
            return not top_on or (len(xs) >= 8 and float(np.mean(xs)) * v0 > 0 and abs(float(np.mean(xs))) >= 0.5 * abs(v0))
        for ch, (mu, n, s_) in C["lane_off"].items():
            if n < 15 or s_ <= 0 or (ch != wo["top"] and not own(mu, wo["lanes"][ch])):
                continue
            zz = mu / (s_ / math.sqrt(n))
            if abs(mu) >= 6.0 and abs(zz) >= 3.5:      # 레인 여러 개를 동시에 보므로 더 엄격하게
                lab = lane_label(mode, ch, cfg)
                out.append(_adv("chord_lane_" + ch, abs(mu) * 1.1,
                                "동치에서 %s %s 누름" % (josa(lab, "을를"), "늦게" if mu > 0 else "먼저"), "동치 속 %s" % lab,
                                "같은 동치의 다른 노트보다 평균 %s ms (동치 %d번, 이 레인의 평소 치우침은 뺀 값)." % (fmt(mu), n),
                                "이 손가락이 다른 손가락보다 %s 내려와요." % ("늦게" if mu > 0 else "먼저"),
                                ["이 레인이 들어간 동치를 천천히 '동시에' 누르는 연습을 하세요."],
                                "±3 ms 안 (지금 %s)" % fmt(mu), ["chord", "sdvx_phys"], metric=round(mu, 1)))
                out[-1]["p"] = _tail(zz, n)
        if C["lr"] and C["lr"][1] >= 15 and own(C["lr"][0], wo["lr"]):
            mu, n, s_ = C["lr"]
            if abs(mu) >= 6.0 and s_ > 0 and abs(mu) / (s_ / math.sqrt(n)) >= 3.0:
                late = "왼손" if mu > 0 else "오른손"
                out.append(_adv("chord_lr", abs(mu) * 1.2, "양손 동치에서 %s이 늦게 내려옴" % late, "양손 동치",
                                "왼손이 오른손보다 평균 %s ms (동치 %d번)." % (fmt(mu), n),
                                "한 손이 이끌고 %s이 따라가요. 양손 사이 어긋남은 한 손 안보다 원래 큰 편이에요." % late,
                                ["양손 동치만 나오는 느린 구간에서 두 손을 같이 내리는 연습을 하세요."],
                                "양손 차이 ±3 ms 안 (지금 %.1f ms)" % abs(mu), ["chord", "bimanual"], metric=round(abs(mu), 1)))
                out[-1]["p"] = _tail(mu / (s_ / math.sqrt(n)), n)

    # 9) 손·레인
    hd = rep["hands"]
    if "왼손" in hd and "오른손" in hd and hd["왼손"]["n"] >= 60 and hd["오른손"]["n"] >= 60:
        d, z = _cmp(hd["왼손"], hd["오른손"])
        if abs(d) >= 5.0 and abs(z) / IF >= 3.0:
            late = "왼손" if d > 0 else "오른손"
            other = "오른손" if late == "왼손" else "왼손"
            out.append(_adv("hand_bias", abs(d) * 1.3, "%s이 전반적으로 늦음" % late, late,
                            "왼손 평균 %s ms, 오른손 %s ms → %.1f ms 차이." % (fmt(hd["왼손"]["mean"]), fmt(hd["오른손"]["mean"]), abs(d)),
                            "주로 쓰는 손과 다른 손의 타이밍 차이는 흔하고, 연습으로 줄어들어요.",
                            ["%s 쪽 레인이 많은 패턴에서 %s만 박자에 맞추는 연습을 하세요." % (late, late)],
                            "양손 차이 ±3 ms 안 (지금 %.1f ms)" % abs(d), ["bimanual", "sdvx_phys", "bms_hstk"], metric=round(abs(d), 1),
                            spans_=spans(rep, lambda x: x["hand"] == late,
                                         lambda x: x["e"] is None or x["e"] - hd[other]["mean"] >= dev)))
            out[-1]["p"] = _tail(z / IF)
        w = "왼손" if hd["왼손"]["sd"] > hd["오른손"]["sd"] else "오른손"
        o = "오른손" if w == "왼손" else "왼손"
        if _wider(hd[w], hd[o], 1.3):
            out.append(_adv("hand_sd", 3 + (hd[w]["sd"] - hd[o]["sd"]) * 0.4, "%s 판정이 더 흔들림" % w, w,
                            "흔들림 %s ±%.1f ms, %s ±%.1f ms." % (w, hd[w]["sd"], o, hd[o]["sd"]),
                            "%s 연습량이 부족한 경우가 많아요." % w, ["%s만 쓰는 패턴을 따로 연습하세요." % w],
                            "%s 흔들림 ±%.0f ms 이하 (지금 ±%.1f)" % (w, hd[o]["sd"] * 1.1, hd[w]["sd"]),
                            ["sdvx_phys", "bimanual"], metric=round(hd[w]["sd"], 1)))
            out[-1]["p"] = _tail(math.log(hd[w]["sd"] / hd[o]["sd"]) / math.sqrt(1.0 / hd[w]["n"] + 1.0 / hd[o]["n"]))
    L = rep["lanes"]
    for ch, s0 in L.items():
        s = dict(s0)
        lab = lane_label(mode, ch, cfg)
        mr = s["miss"] / max(1, s["n_all"])
        if miss_ok is not False and s["miss"] >= 4 and mr >= 0.03 and mr >= 3 * (a["miss"] / max(1, rep["n"])) \
                and _miss_sure([x for x in rep["notes"] if x["ch"] == ch], rep["notes"], M_miss, beat):
            out.append(_adv("lane_miss_" + ch, 4 + mr * 40, "%s에서 많이 놓침" % lab, lab,
                            "놓침 %d / %d개 (%.1f%%)%s." % (s["miss"], s["n_all"], mr * 100, miss_note),
                            "그 손가락이 노트를 놓치거나, 키보드가 그 키 조합을 동시에 못 받는 경우일 수 있어요.",
                            ["특정 동치에서만 빠진다면 키보드 동시 입력(N키 롤오버)을 확인하세요."],
                            "놓침 %d개 이하 (지금 %d)" % (s["miss"] // 2, s["miss"]), ["kbd"], metric=s["miss"],
                            spans_=spans(rep, lambda x, c=ch: x["ch"] == c, lambda x: x["e"] is None)))
        sn = s0.get("nc") or s0          # 동치 밖 노트로만
        hs0 = hd.get(s["hand"])
        hs = (hs0 or {}).get("nc") or hs0
        if sn["n"] < 40 or not hs or hs["n"] - sn["n"] < 60:
            continue
        no = hs["n"] - sn["n"]
        mo = (hs["mean"] * hs["n"] - sn["mean"] * sn["n"]) / no      # 같은 손 다른 레인들 평균
        d = sn["mean"] - mo
        s["mean"] = sn["mean"]
        se = math.sqrt(_var(sn) + _var(hs) * hs["n"] / no) or 1e-9
        if abs(d) >= 6.0 and abs(d / se) / IF >= 3.0 and s["hand"] in ("왼손", "오른손", "가운데"):
            out.append(_adv("lane_" + ch, abs(d) * 1.1, "%s %s%s 침" % (josa(lab, "을를"), "다른 버튼보다 " if s["mean"] * d <= 0 else "", "늦게" if d > 0 else "일찍"),
                            "%s (%s)" % (lab, s["hand"]),
                            "동치 밖 노트에서 이 레인 %s ms, %s 다른 레인 %s ms → %.1f ms %s." % (fmt(s["mean"]), s["hand"], fmt(mo),
                                                                          abs(d), "늦게" if d > 0 else "일찍"),
                            "이 키를 맡은 손가락 하나의 습관이에요 (키가 멀거나 손가락 힘이 약한 경우도).",
                            ["이 레인이 섞인 패턴을 느리게, 박자에 맞춰 연습하세요.", "키 배치가 불편한지도 확인하세요."],
                            "같은 손 다른 레인과 ±3 ms 안 (지금 %s)" % fmt(d), ["sdvx_phys"], metric=round(d, 1)))
            out[-1]["p"] = _tail(d / se / IF, sn["n"])

    # 10) 롱노트 잡은 채
    for k, s in rep["hold"].items():
        if s["n"] >= MIN_N and abs(s["d"]) >= 5.0 and abs(s["z"]) >= 3.0:
            same = (k == "같은 손")
            sign = 1 if s["d"] > 0 else -1
            out.append(_adv("hold_" + k, abs(s["d"]) * 1.3,
                            "롱노트 잡은 채 %s으로 칠 때 %s" % (k, "늦음" if s["d"] > 0 else "서두름"),
                            "롱노트를 누르고 있는 동안 %s 노트" % k,
                            "평균 %s ms (노트 %d개), 나머지 노트 %s ms → %.1f ms %s."
                            % (fmt(s["mean"]), s["n"], fmt(s["rest"]["mean"]), abs(s["d"]), "늦게" if s["d"] > 0 else "일찍"),
                            ("한 손가락이 키를 누르고 있으면 같은 손 다른 손가락까지 같이 굳어(따로 못 놀아) 타이밍이 틀어져요."
                             if same else "한 손이 롱노트를 잡고 있으면 다른 손까지 같이 긴장해 타이밍이 틀어져요."),
                            ["롱노트를 잡은 손가락은 힘을 빼고 '얹어 두기'만 하세요. 많은 사람이 여기에 힘을 너무 줘서 다른 손가락이 막혀요.",
                             "롱노트를 잡고 %s 손가락으로 치는 패턴만 천천히 연습하세요." % ("같은 손 다른" if same else "다른 손")],
                            "나머지와 차이 ±3 ms 안 (지금 %s)" % fmt(s["d"]), ["sdvx_hold", "dc_skill2", "bimanual"], metric=round(s["d"], 1),
                            spans_=spans(rep, lambda x, sm=same: "hold" in x["tags"] and bool(x["hs"]) == sm,
                                         lambda x, mu=s["rest"]["mean"], sg_=sign: x["e"] is None or (x["e"] - mu) * sg_ >= dev)))
            out[-1]["p"] = _tail(s["z"], s["n"])

    # 11) 계단 방향
    S = rep["stair"]
    if len(S) == 2 and all(v["n"] >= 15 for v in S.values()):
        d = S["안쪽"]["mean"] - S["바깥쪽"]["mean"]
        se = math.sqrt(_var(S["안쪽"]) + _var(S["바깥쪽"])) or 1e-9
        if abs(d) >= 6.0 and abs(d) / se / IF >= 3.0:
            ref_m = T["stair"]["rest"]["mean"] if "rest" in T["stair"] else a["mean"]
            k = max(S, key=lambda q: abs(S[q]["mean"] - ref_m))
            dd = S[k]["mean"] - ref_m
            out.append(_adv("stair_dir", abs(d) * 1.1, "%s 계단에서 %s" % ("손 안쪽(가운데)으로 가는" if k == "안쪽" else "손 바깥쪽으로 가는", "늦음" if dd > 0 else "서두름"),
                            "계단 · %s 방향 (안쪽 = 손가락이 키보드 가운데 쪽으로)" % k,
                            "안쪽 계단 %s ms, 바깥쪽 계단 %s ms, 나머지 노트 %s ms."
                            % (fmt(S["안쪽"]["mean"]), fmt(S["바깥쪽"]["mean"]), fmt(ref_m)),
                            "한 방향으로 쓸어내리듯 치면 앞당겨지고, 손가락 순서가 어색하면 밀려요.",
                            ["%s 방향 계단만 천천히, 손가락 하나하나 일정한 간격으로 연습하세요." % k],
                            "두 방향 차이 ±3 ms 안 (지금 %.1f ms)" % abs(d), ["sdvx_phys"], metric=round(abs(d), 1)))
            out[-1]["p"] = _tail(d / se / IF, min(v["n"] for v in S.values()))

    # 11-0) 특정 패턴에서 특정 버튼만 빼먹음 (그 패턴의 다른 레인보다 놓침이 훨씬 많음)
    if miss_ok is not False:
        pm = []
        for tag in PM_TAGS:
            xs = [x for x in rep["notes"] if tag in x["tags"] and x["ch"].startswith("L")]
            if len(xs) < MIN_N:
                continue
            by = defaultdict(lambda: [0, 0])
            for x in xs:
                by[x["ch"]][0] += 1
                by[x["ch"]][1] += x["e"] is None
            for ch, (n_, m_) in by.items():
                on = sum(v[0] for c, v in by.items() if c != ch)
                om = sum(v[1] for c, v in by.items() if c != ch)
                if n_ >= 6 and m_ >= 3 and m_ / n_ >= 0.08 and m_ / n_ >= 3.0 * max(om / max(on, 1), 0.01) \
                        and _miss_sure([x for x in xs if x["ch"] == ch], xs, M_miss, beat):
                    pm.append((m_ / n_, tag, ch, n_, m_, om, on))
        seen = set()
        for r_, tag, ch, n_, m_, om, on in sorted(pm, reverse=True):
            if ch in seen:                    # 같은 버튼은 가장 심한 패턴 하나로
                continue
            seen.add(ch)
            lab = lane_label(mode, ch, cfg)
            name = TAG_NAME[tag]
            out.append(_adv("pmiss_%s_%s" % (tag, ch), 4 + r_ * 40, "%s에서 %s 빼먹음" % (name, josa(lab, "을를")),
                            "%s · %s" % (name, lab),
                            "이 패턴에서 %s 놓침 %d / %d개 (%.0f%%), 같은 패턴의 다른 버튼은 %d / %d개 (%.1f%%)%s."
                            % (lab, m_, n_, r_ * 100, om, on, om / max(on, 1) * 100, miss_note),
                            "이 패턴 안에서 이 손가락만 늦게 반응하거나, 다른 손가락에 힘이 들어가 같이 못 내려가요.",
                            ["이 패턴을 느린 곡에서 이 버튼을 의식하며 치세요.",
                             "손가락이 키 위에 제대로 올라가 있는지(손 위치가 밀리지 않는지)도 확인하세요."],
                            "놓침 %d개 이하 (지금 %d)" % (m_ // 2, m_), ["oh_4k", "react_read"], metric=m_,
                            spans_=spans(rep, lambda x, tg=tag, c=ch: tg in x["tags"] and x["ch"] == c,
                                         lambda x: x["e"] is None)))

    # 11-1) 패턴 모양: 진입 / 몰아침 / 순서 뒤바뀜 / 동시치기처럼 뭉개짐 / 특정 레인 사이
    SH = rep.get("shape") or {}
    SHN = {"stair": "고속 계단", "trill": "트릴", "stream": "폭타"}
    t0 = rep.get("t0", 0.0)

    def lbl(ch):
        return lane_label(mode, ch, cfg)

    def pair_txt(k):
        a_, b_ = k.split(">")
        return "%s → %s" % (lbl(a_), lbl(b_))

    def tsel(ts):
        S_ = set(round(t - t0, 1) for t in ts)
        return lambda x: round(x["t"], 1) in S_

    def all_t(sh, keys_=None):
        return [t for k, v in sh["tr"].items() if keys_ is None or k in keys_ for t in v["tt"]]

    def where_of(sh, keys_=None):
        ws = [w - t0 for k, v in sh["tr"].items() if keys_ is None or k in keys_ for w in v["where"]]
        return spans_t(ws, None, bar_ms(rep))

    def excess(obs, exp):
        return obs >= max(3, exp + 3.0 * math.sqrt(max(exp, 0.3)) + 1.0)

    for tag, nm in SHN.items():
        sh = SH.get(tag)
        if not sh or sh["runs"] < 5:
            continue
        en = sh.get("entry")
        if en and en["n"] >= 8 and abs(en["mean"]) >= 5.0 and abs(en["mean"]) / max(en["se"], 1e-9) / IF >= 3.0:
            early = en["mean"] < 0
            out.append(_adv("shape_entry_" + tag, abs(en["mean"]) * 1.2, "%s 진입(첫 노트)이 %s" % (nm, "빠름" if early else "늦음"),
                            "%s 첫 노트" % nm,
                            "첫 노트가 이어지는 노트보다 평균 %.1f ms %s (%s %d개, 레인마다 평소 치우침은 뺀 값)."
                            % (abs(en["mean"]), "일찍" if early else "늦게", nm, en["n"]),
                            ("패턴이 보이면 '들어가야지' 하고 첫 노트를 미리 눌러요. 그 뒤는 박자에 맞게 쳐요."
                             if early else "첫 노트에서 머뭇거리다가 다음 노트부터 따라붙어요."),
                            (["첫 노트를 '패턴의 시작'이 아니라 그냥 박자 하나로 치세요. 소리에 맞춰 들어가세요.",
                              "%s만 나오는 쉬운 곡에서 첫 노트를 판정선 정중앙에 맞추는 연습을 하세요." % nm]
                             if early else
                             ["패턴이 화면에 보일 때 손가락을 미리 첫 키 위에 올려 두세요.",
                              "첫 노트를 놓칠까 망설이지 말고 박자에 맞춰 바로 누르세요."]),
                            "첫 노트와 나머지 차이 ±3 ms 안 (지금 %s)" % fmt(en["mean"]), ["sdvx_phys", "rush"],
                            metric=round(en["mean"], 1)))
            out[-1]["p"] = _tail(en["mean"] / max(en["se"], 1e-9) / IF, en["n"])
            out[-1]["_pred"] = tsel(sh["t_ent"])
        ru = sh.get("rush")
        if ru and ru["n"] >= 10 and abs(ru["mean"]) / max(ru["se"], 1e-9) / IF >= 3.5 and (ru["mean"] <= -5.0 or ru["mean"] >= 6.0):
            fast_ = ru["mean"] < 0
            out.append(_adv("shape_rush_" + tag, abs(ru["mean"]) * 1.2,
                            "%s 전체를 급하게 몰아침" % nm if fast_ else "%s 갈수록 늘어짐" % josa(nm, "이가"), nm,
                            "둘째 노트부터 마지막 노트까지 누른 간격이 악보보다 평균 %.1f ms %s (%s %d개, 평균 %.1f노트)."
                            % (abs(ru["mean"]), "짧음" if fast_ else "김", nm, ru["n"], sh["len"]),
                            ("빠른 패턴이 나오면 박자보다 손가락 움직임에 맡겨 한꺼번에 쓸어 버려요."
                             if fast_ else "패턴 안에서 손가락이 박자를 못 따라가 점점 밀려요."),
                            (["%s 소리 박자에 맞춰 하나하나 세면서 치세요. 빠르게 치는 게 아니라 '일정하게' 치는 연습이에요." % josa(nm, "을를"),
                              "속도를 낮춘 곡(배속이 아닌 BPM이 낮은 곡)에서 같은 모양을 일정한 간격으로 치는 연습부터."]
                             if fast_ else
                             ["%s 느린 곡에서 끝까지 일정한 간격으로 치는 연습을 하세요." % josa(nm, "을를"),
                              "손가락 끝에 힘을 빼고 가볍게 치세요."]),
                            "악보 간격과 차이 ±3 ms 안 (지금 %s)" % fmt_gap(ru["mean"]), ["rush", "sdvx_phys"], metric=round(ru["mean"], 1)))
            out[-1]["p"] = _tail(ru["mean"] / max(ru["se"], 1e-9) / IF, ru["n"])
            out[-1]["_pred"] = tsel(sh["t_body"])
        def most(f):
            w_ = sorted(sh["tr"].items(), key=lambda kv: -kv[1][f])
            return ", ".join("%s %d번" % (pair_txt(k), v[f]) for k, v in w_[:3] if v[f] >= 2)
        if excess(sh["flip"], sh["e_flip"]):
            out.append(_adv("shape_flip_" + tag, 5 + (sh["flip"] - sh["e_flip"]) * 1.0, "%s 순서가 뒤바뀜" % nm, nm,
                            "뒤 노트를 앞 노트보다 먼저 누른 곳 %d번 (넘어가는 곳 %d개 중, 흔들림만으로 생길 정도는 약 %.0f번)%s."
                            % (sh["flip"], sh["pairs"], sh["e_flip"], (" · 많이 나온 곳: " + most("fl")) if most("fl") else ""),
                            "손가락 순서가 아직 몸에 안 붙어서, 빠르면 먼저 내려가는 손가락이 앞질러요.",
                            ["그 손가락 순서만 천천히 반복해 순서를 먼저 익히세요. 속도는 그다음이에요.",
                             "많이 나온 두 레인을 번갈아 '하나-둘' 소리 내며 치는 연습이 좋아요."],
                            "뒤바뀜 %d번 이하" % max(0, int(round(sh["e_flip"]))), ["sdvx_phys", "dc_skill2"], metric=sh["flip"], spans_=where_of(sh)))
            out[-1]["p"] = _pois_sf(sh["flip"], sh["e_flip"])
            out[-1]["_pred"] = tsel(all_t(sh))
        rate = sh["coll"] / max(1, sh["pairs"])
        if excess(sh["coll"], sh["e_coll"]) and sh["coll"] >= 4 and rate >= 0.03:
            out.append(_adv("shape_coll_" + tag, 5 + (sh["coll"] - sh["e_coll"]) * 0.7, "%s 동시치기처럼 뭉개짐" % josa(nm, "이가"), nm,
                            "악보 간격의 1/3도 안 되게 붙여 누른 곳 %d번 (넘어가는 곳 %d개 중 %.0f%%, 흔들림만으로 생길 정도는 약 %.0f번)%s."
                            % (sh["coll"], sh["pairs"], rate * 100, sh["e_coll"], (" · 많이 나온 곳: " + most("co")) if most("co") else ""),
                            "%s 한 노트씩이 아니라 손을 굴리듯 한 덩어리로 눌러요. 판정은 앞뒤 노트가 반대쪽으로 갈라져요." % josa(nm, "을를"),
                            ["많이 나온 두 레인 사이를 '따-닥'이 아니라 '따, 닥'으로 또렷이 끊어 치는 연습을 하세요.",
                             "같은 모양이 나오는 느린 곡에서 두 노트 사이 간격을 소리로 확인하며 치세요."],
                            "뭉개짐 %d번 이하" % max(0, int(round(sh["e_coll"]))), ["sdvx_phys", "bms_uya"], metric=sh["coll"], spans_=where_of(sh)))
            out[-1]["p"] = _pois_sf(sh["coll"], sh["e_coll"])
            out[-1]["_pred"] = tsel(all_t(sh))
        # 특정 레인 사이만 붙거나 벌어짐 (위 뭉개짐에 이미 나온 곳이면 하나로)
        def sig(v):
            return (v["n"] >= 15 and abs(v["mean"]) >= max(6.0, 0.2 * v["gap"])
                    and abs(v["mean"]) / max(v["se"], 1e-9) / IF >= 3.0)
        shown, done = 0, set()
        for k, v in sorted(sh["tr"].items(), key=lambda kv: -abs(kv[1]["mean"]) / max(kv[1]["se"], 1e-9)):
            if shown >= 2:
                break
            if k in done or not sig(v):
                continue
            tight = v["mean"] < 0
            shown += 1
            a_, b_ = k.split(">")
            kr = b_ + ">" + a_
            vr = sh["tr"].get(kr)
            if vr and sig(vr) and (vr["mean"] < 0) == tight:
                # 양쪽 방향 다 같은 쪽: 두 레인 사이를 오갈 때마다 (계단이 꺾이는 곳·두 손가락이 같이 내려감)
                done.update((k, kr))
                out.append(_adv("shape_tr_%s_%s" % (tag, "".join(sorted((a_, b_)))),
                                (abs(v["mean"]) + abs(vr["mean"])) * 0.6 + (v["bad"] + vr["bad"]) * 0.3,
                                "%s에서 %s ↔ %s 사이가 양쪽 다 %s" % (nm, lbl(a_), lbl(b_), "붙음" if tight else "벌어짐"),
                                "%s · %s ↔ %s" % (nm, lbl(a_), lbl(b_)),
                                "%s: 악보 %.0f ms → %.0f ms, %s: 악보 %.0f ms → %.0f ms (%d번 + %d번, 레인마다 평소 치우침은 뺀 값)."
                                % (pair_txt(k), v["gap"], v["gap"] + v["mean"], pair_txt(kr), vr["gap"], vr["gap"] + vr["mean"],
                                   v["n"], vr["n"]),
                                ("두 손가락이 따로 놀지 못하고 거의 같이 내려가요." if tight else
                                 "이 두 레인을 오갈 때마다 멈칫해요. 계단이 꺾이는 곳이면 방향을 바꿀 때 손이 늦게 돌아와요."),
                                ["%s 두 키만 번갈아 일정한 간격으로 치는 연습을 하세요." % (lbl(a_) + "·" + lbl(b_)),
                                 "느린 곡에서 이 두 노트 사이 간격을 소리로 확인하세요."],
                                "간격 차이 ±3 ms 안 (지금 %s / %s)" % (fmt_gap(v["mean"]), fmt_gap(vr["mean"])), ["sdvx_phys", "bimanual"],
                                metric=round(v["mean"], 1), spans_=where_of(sh, (k, kr))))
                out[-1]["p"] = _tail(v["mean"] / max(v["se"], 1e-9) / IF, v["n"])
                out[-1]["_pred"] = tsel(all_t(sh, (k, kr)))
                continue
            out.append(_adv("shape_tr_%s_%s" % (tag, k), abs(v["mean"]) * 1.1 + v["bad"] * 0.3,
                            "%s에서 %s 사이가 %s" % (nm, pair_txt(k), "붙음" if tight else "벌어짐"),
                            "%s · %s" % (nm, pair_txt(k)),
                            "악보 간격 %.0f ms인데 평균 %.0f ms로 눌림 (%d번, 레인마다 평소 치우침은 뺀 값)%s."
                            % (v["gap"], v["gap"] + v["mean"], v["n"],
                               (", 그중 거의 동시로 누른 곳 %d번" % v["bad"]) if v["bad"] >= 2 else ""),
                            ("이 두 손가락이 따로 놀지 못하고 같이 내려가요." if tight else
                             "이 두 손가락 사이에서 다음 손가락이 늦게 따라와요."),
                            ["%s 두 키만 번갈아 일정한 간격으로 치는 연습을 하세요." % pair_txt(k).replace(" → ", "·"),
                             "느린 곡에서 이 두 노트 사이 간격을 소리로 확인하세요."],
                            "간격 차이 ±3 ms 안 (지금 %s)" % fmt_gap(v["mean"]), ["sdvx_phys", "bimanual"], metric=round(v["mean"], 1),
                            spans_=where_of(sh, (k,))))
            out[-1]["p"] = _tail(v["mean"] / max(v["se"], 1e-9) / IF, v["n"])
            out[-1]["_pred"] = tsel(all_t(sh, (k,)))

    # 12) 곡 흐름
    th3 = rep["third"]
    dur = rep.get("dur", 0) * 1000.0
    if len(th3) == 3:
        if _wider(th3[2], th3[0], 1.25):
            out.append(_adv("fatigue", 3 + (th3[2]["sd"] - th3[0]["sd"]) * 0.5, "곡 후반에 흔들림이 커짐",
                            "곡 마지막 1/3 (%s 이후)" % mmss(dur * 2 / 3),
                            "흔들림 앞부분 ±%.1f → 뒷부분 ±%.1f ms." % (th3[0]["sd"], th3[2]["sd"]),
                            "지구력이 떨어지거나 집중이 풀려요. 곡 후반이 원래 어려운 곡일 수도 있어요.",
                            ["곡 중간의 쉬운 곳에서 손에 힘을 한 번 빼 주세요.", "손목·팔뚝이 타는 느낌이면 멈추고 풀어 주고, 저리면 그만하세요."],
                            "뒷부분 흔들림 ±%.0f ms 이하 (지금 ±%.1f)" % (th3[0]["sd"] * 1.1, th3[2]["sd"]),
                            ["fatigue", "oh_4k", "health", "bms_elma", "iidx_slow"], metric=round(th3[2]["sd"], 1)))
            out[-1]["p"] = _tail(math.log(th3[2]["sd"] / th3[0]["sd"]) / math.sqrt(1.0 / th3[2]["n"] + 1.0 / th3[0]["n"]))
        dm = th3[2]["mean"] - th3[0]["mean"]
        se3 = math.sqrt(_var(th3[2]) + _var(th3[0])) or 1e-9
        if abs(dm) >= 4.0 and abs(dm) / se3 / IF >= 3.0:
            out.append(_adv("drift_song", abs(dm), "곡 후반으로 갈수록 %s" % ("늦어짐" if dm > 0 else "빨라짐"),
                            "곡 마지막 1/3 (%s 이후)" % mmss(dur * 2 / 3),
                            "평균 앞부분 %s → 뒷부분 %s ms." % (fmt(th3[0]["mean"]), fmt(th3[2]["mean"])),
                            ("지치면서 손이 처져요." if dm > 0 else "긴장이 쌓이며 서둘러요."),
                            (["곡 후반에도 손에 힘을 빼고 가볍게 치세요."] if dm > 0 else ["후반에는 화면보다 음악 박자를 들으면서 치세요."]),
                            "앞뒤 차이 ±3 ms 안 (지금 %s)" % fmt(dm), ["fatigue"] if dm > 0 else ["rush", "choking"],
                            metric=round(dm, 1)))
            out[-1]["p"] = _tail(dm / se3 / IF)
    st = rep["start"]
    if st and st["first"]["n"] >= 30:
        f, r = st["first"], st["rest"]
        if f["abs"] >= r["abs"] * 1.3 and f["abs"] - r["abs"] >= 3.0 and st.get("z", 9) >= 3.0:
            out.append(_adv("warmup", 3 + (f["abs"] - r["abs"]) * 0.4, "곡 시작 부분이 덜 정확함", "곡 처음 40노트",
                            "평균 오차 크기 %.1f ms, 나머지 %.1f ms." % (f["abs"], r["abs"]),
                            "쉬었다 다시 하면 처음 몇 분은 감이 덜 돌아와요(워밍업 감소). 첫 곡이었다면 특히 그래요.",
                            ["본격적으로 치기 전에 쉬운 곡 하나로 손을 풀어 주세요. 같은 동작으로 푸는 게 가장 효과적이에요.",
                             "워밍업 곡은 늘 같은 순서로 정해 두고, 빠른 16분이 또렷이 쳐지는지 확인한 뒤 어려운 곡으로 가세요."],
                            "처음 40노트 오차 크기 %.0f ms 이하 (지금 %.1f)" % (r["abs"] * 1.1, f["abs"]), ["warmup", "bms_elma", "bms_djamn"],
                            metric=round(f["abs"], 1)))
            out[-1]["p"] = _tail(st.get("z", 9), f["n"])
    po = rep["post"]
    if (po["n_after"] >= 30 and po["other"] > 0 and po["after"] >= po["other"] * 1.3 and po["after"] - po["other"] >= 3
            and po.get("z", 9) >= 3.0):
        out.append(_adv("post_err", 3 + (po["after"] - po["other"]) * 0.5, "실수 직후 몇 노트가 같이 무너짐",
                        "실수(놓침·100% 밖) 바로 뒤 6노트",
                        "평균 오차 크기 %.1f ms, 평소 %.1f ms (실수 %d번)." % (po["after"], po["other"], po["n_err"]),
                        "실수를 의식하면서 손을 하나하나 통제하려 들면 오히려 무너지기 쉬워요.",
                        ["틀린 노트는 바로 잊고 다음 노트·소리에 주의를 두세요.", "손가락을 일일이 의식하지 마세요."],
                        "실수 뒤 오차 크기 %.0f ms 이하 (지금 %.1f)" % (po["other"] * 1.1, po["after"]),
                        ["choking", "arca_gaze", "etterna"], metric=round(po["after"], 1)))
        out[-1]["p"] = _tail(po.get("z", 9), po["n_after"])
    # (v0.6.2) '어긋남이 물결처럼 이어짐'(연속 노트 오차 상관)은 무엇을 고치라는 건지 알 수 없어 오답노트에서 뺌.
    # 실제로 밀린 구간은 곡 흐름 그래프의 노란 선과 '빽빽한 구간'·'곡 후반' 오답으로 보인다.

    # 13) 헛누름·채터링은 오답이 아니라 key_lines에서 한 줄로만 적음

    # 14) 잘한 점
    good = []
    for tag in ("jack", "trill", "stair", "chord2", "chord3", "stream", "side", "burst"):
        s = T.get(tag)
        if (s and s["n"] >= 40 and abs(s["d"]) <= 2.0 and s["sd"] <= s["rest"]["sd"] * 1.1
                and s["sd"] <= 0.25 * NORM_WIN and (miss_ok is False or s["miss"] <= 0.01 * s["n_all"])):      # 나머지만큼 흔들리는 것은 칭찬할 일이 아님
            good.append(TAG_NAME[tag])
    if good:
        out.append(_adv("good_pat", 2, "흔들리지 않는 패턴: " + ", ".join(good), "",
                        "나머지 노트와 평균·흔들림 차이가 거의 없어요.", "", ["지금처럼 유지하세요."], "", [], "good"))

    try:
        out.extend(out_items(rep, cfg))
    except Exception:
        pass
    return out


# ------------------------------------------------------------------ 그래프 아래 패턴 띠
# 패턴 분류 띠: 노트마다 대표 패턴 하나(_note_pat)로 한 줄에만 들어감 (어느 패턴에도 안 든 단타·띄엄띄엄 나오는 동시치기는 띠에 안 나옴)
# (알약·롱노트·복잡박자는 그래프에서만 뺌, 2026-12-28 사용자 요청: 오답노트에는 그대로 나옴. 트리거는 8B면 늘 나오는 노트라 패턴이 아니어서 줄 없음)
BAND_ROWS = [("폭타", ("stream",), "#4a6fa5"), ("계단", ("stair", "dstair"), "#8a6fd1"),
             ("드르륵", ("drrr",), "#d06a3a"),
             ("트릴", ("trill",), "#3fa7a0"), ("레이저", ("laser",), "#2f8f8a"), ("연타", ("jack",), "#c98b2b"),
             ("따닥", ("ddak",), "#c25b8f"), ("햄부기", ("burger",), "#c94f4f"),
             ("동치", ("chord2", "chord3"), "#6b8f3a"),
             ("즈레", ("zure",), "#c2557a"), ("롱잡", ("hold",), "#5f7d8c"),
             ("사이드", ("side",), "#6c7a4a")]


class _Bands(list):
    """패턴 띠 줄들 + .secs (점수를 많이 잃은 구간, 그래프 초) + .fs"""
    secs = ()
    fs = 0.0


def pattern_bands(rep, w0, fs, gap=None, min_notes=1):
    """곡 흐름 그래프 아래 띠: 패턴마다 그 패턴이 나온 구간. 노트는 대표 패턴 한 줄에만 들어가요.
    구간은 1마디 안에 이어지면 하나. w0 = 그래프 가로축 0초의 시각(ms).
    반환 [{"name", "color", "spans": [(초, 초)]}] — 이 곡에 나온 패턴만. .secs = 점수를 많이 잃은 구간 [(초, 초)]."""
    res = _Bands()
    if not rep or not rep.get("notes"):
        return res
    t0 = float(rep.get("t0", 0.0))
    gap = float(gap) if gap is not None else bar_ms(rep)
    res.fs = float(fs)
    for name, tg, col in BAND_ROWS:
        xs = [x for x in rep["notes"] if _note_pat(x)[1] in tg]
        if not xs:
            continue
        ts = sorted((t0 + x["t"] - w0) / 1000.0 for x in xs)
        spans_, a, b, k = [], ts[0], ts[0], 1
        for t in ts[1:]:
            if (t - b) * 1000.0 <= gap:
                b, k = t, k + 1
            else:
                if k >= min_notes:
                    spans_.append((a, b))
                a, b, k = t, t, 1
        if k >= min_notes:
            spans_.append((a, b))
        if not spans_:
            continue
        res.append({"name": name, "color": col, "spans": spans_})
    try:
        res.secs = [((t0 + s_["t0"] - w0) / 1000.0, (t0 + s_["t1"] - w0) / 1000.0) for s_ in loss_sections(rep)]
    except Exception:
        res.secs = []
    return res


TIER_MAIN = 2.0     # 노멀(지금 판정)에서 이 버릇 때문에 100% 밖으로 나간 노트가 이만큼 넘으면 본 오답
TIER_DEEP = 2.0     # 노멀에선 괜찮은데 하드였다면 이만큼 넘게 나갔을 것 → 심화


def _pout(mu, sd, w):
    sd = max(sd, 1e-6)
    return _phi((-w - mu) / sd) + 1.0 - _phi((w - mu) / sd)


def _item_pred(x, notes):
    """오답 → 그 오답에 해당하는 노트를 고르는 함수 (못 정하면 None)"""
    if x.get("_pred") is not None:
        return x["_pred"]
    rid = x["id"]
    n = len(notes)
    if rid.startswith("chord_lane_"):
        ch = rid[len("chord_lane_"):]
        return lambda y: y["ch"] == ch and y.get("gs", 1) >= 2
    if rid in ("chord_spread", "chord_lr"):
        return lambda y: y.get("gs", 1) >= 2
    if rid == "stair_dir":
        return lambda y: "stair" in y["tags"]
    if rid.startswith("trill_finger_"):
        ch = rid[len("trill_finger_"):]
        return lambda y: "trill" in y["tags"] and y["ch"] == ch
    if rid.startswith("sd_") and rid not in ("sd_high", "sd_good"):
        tg = rid[3:]
        return lambda y: tg in y["tags"]
    if rid.startswith("pat_"):
        tg = rid[4:].rsplit("_", 1)[0]
        return lambda y: tg in y["tags"]
    if rid in ("burst_sd", "rush", "lag"):
        return lambda y: "burst" in y["tags"]
    if rid in ("fatigue", "drift_song"):
        t2 = notes[int(n * 2 / 3)]["t"] if n else 0.0
        return lambda y: y["t"] >= t2
    if rid == "warmup":
        t1 = notes[min(n - 1, 39)]["t"] if n else 0.0
        return lambda y: y["t"] <= t1
    return None


def _tier(out, rep):
    """오답을 판정 손해로 나눔: 노멀(지금 판정) 100% 밖으로 나간 노트를 만든 버릇 = 본 오답(fix),
    노멀에선 100% 안인데 하드였다면 나갔을 버릇 = 심화(deep). cost = (노멀에서 더 나간 개수, 하드에서 더 나간 개수)
    같은 곡의 나머지 노트가 나가는 비율만큼은 '원래 나갈 몫'으로 빼고 센다."""
    notes = rep.get("notes") or []
    w = float(rep["win"])
    hw = float(rep.get("hard_win") or w / 2.0)

    def is_out(y, ww):
        e_ = y.get("er", y["e"])
        return e_ is None or abs(e_) > ww

    for x in out:
        if x["id"].startswith("out_"):
            continue                          # 튄 노트 몰림은 이미 '더 나간 개수'로 셈
        x["cost"] = None
        if x["kind"] != "fix":
            continue
        rid = x["id"]
        if rid.startswith(("miss_", "lane_miss_", "pmiss_")) or rid in ("too_hard", "sd_high"):
            continue                          # 놓침·곡 난이도·키보드 문제는 그대로 본 오답
        if rid == "waves":
            x["kind"] = "info"
            continue
        if rid == "bias":
            a = rep["all"]
            x["cost"] = (round(a["n"] * (_pout(a["mean"], a["sd"], w) - _pout(0.0, a["sd"], w)), 1),
                         round(a["n"] * (_pout(a["mean"], a["sd"], hw) - _pout(0.0, a["sd"], hw)), 1))
        else:
            pr = _item_pred(x, notes)
            if pr is None:
                x["kind"] = "deep"
                continue
            G, R = [], []
            for y in x.get("_base") or notes:
                (G if pr(y) else R).append(y)
            if len(G) < 5 or len(R) < 20:
                x["kind"] = "deep"
                continue
            G, R = [y for y in G if y["e"] is not None], [y for y in R if y["e"] is not None]      # 놓친 노트는 '많이 놓침'에서 셈
            if not G or not R:
                x["kind"] = "deep"
                continue
            cn = sum(is_out(y, w) for y in G) - len(G) * sum(is_out(y, w) for y in R) / len(R)
            ch = sum(is_out(y, hw) for y in G) - len(G) * sum(is_out(y, hw) for y in R) / len(R)
            x["cost"] = (round(cn, 1), round(ch, 1))
        if x["cost"][0] < TIER_MAIN:
            x["kind"] = "deep"


def _item_tag(rid):
    """오답 이름 → 어느 패턴 이야기인가 (패턴 이야기가 아니면 None)"""
    if rid.startswith("hold_"):
        return "hold"
    if rid.startswith("pat_"):
        return rid[4:].rsplit("_", 1)[0]
    if rid.startswith("miss_"):
        return rid[5:]
    if rid.startswith("sd_") and rid not in ("sd_high", "sd_good"):
        return rid[3:]
    return None


BASE_TAG = {"fstair": "stair", "bigstair": "stair", "spiral": "stair", "turn": "stair", "trill1h": "trill", "trill2h": "trill"}


def _own_only(out, rep):
    """가장 뚜렷한 약점부터 인정하고, 그 노트를 빼고도 남는 것만 따로 적음.
    한 약점의 노트가 섞여 '곡 후반'·'빽빽한 구간'·옆 버튼·겹치는 다른 패턴까지 나빠 보이는 것을 여러 약점으로 말하지 않게.
    돌려주는 것: (남긴 오답, 찾은 약점에 안 들어가는 노트)"""
    notes = rep.get("notes") or []
    win = float(rep["win"])
    if len(notes) < 30:
        return out, notes
    e_of = {id(y): (y.get("er", y["e"]) if y["e"] is not None else None) for y in notes}
    loss = {id(y): 1.0 if e_of[id(y)] is None else min(1.0, abs(e_of[id(y)]) / win) for y in notes}
    t1, t2 = notes[len(notes) // 3]["t"], notes[int(len(notes) * 2 / 3)]["t"]

    def vals(ys):
        return _stats([y["e"] for y in ys if y["e"] is not None])

    def wide(g, o):
        a, b = vals(g), vals(o)
        if a["sd"] <= 0 or b["sd"] <= 0:
            return 0.0, 0.0
        v = math.log(a["sd"] / b["sd"])
        return v, v / math.sqrt(1.0 / a["n"] + 1.0 / b["n"])

    def rate(bad):
        def f(g, o):
            pg, po = (sum(map(bad, q)) / float(max(1, len(q))) for q in (g, o))
            pp = (pg * len(g) + po * len(o)) / float(max(1, len(g) + len(o)))
            se = math.sqrt(pp * (1 - pp) * (1.0 / max(1, len(g)) + 1.0 / max(1, len(o))))
            return pg - po, (pg - po) / se if se else 0.0
        return f
    missed = rate(lambda y: y["e"] is None)
    far = rate(lambda y: e_of[id(y)] is not None and abs(e_of[id(y)]) > win)

    def plan(x):
        """(묶음 이름, 노트 고르기, 차이 재기 → (크기, 확실성)) — 여기서 안 다루는 오답은 None"""
        rid = x["id"]
        tg = _item_tag(rid)
        sign = 1 if (x["metric"] or 0) > 0 else -1
        if tg is not None:
            f = (missed if rid.startswith("miss_") else wide if rid.startswith("sd_") else
                 lambda g, o: tuple(v * sign for v in _cmp(vals(g), vals(o))))
            return "t:" + tg, (lambda y: tg in y["tags"]), f
        if rid.startswith("lane_miss_"):
            return "l:" + rid[10:], (lambda y: y["ch"] == rid[10:]), missed
        if rid.startswith(("out_lane_", "out_hand_", "out_ctx_")):
            key = tuple(rid[4:].split("_", 1))
            return "%s:%s" % ("l" if key[0] == "lane" else key[0], key[1]), (lambda y: key in _out_keys(y)), far
        if rid.startswith("out_pat_"):
            tgs = {tg for tg, _, key in SEC_PAT if key == rid[8:]}
            same = sorted(tgs & {_item_tag(z["id"]) for z in out if z["kind"] == "fix"})
            if same:                              # 같은 패턴의 흔들림·놓침과 한 묶음
                return "t:" + same[0], (lambda y: same[0] in y["tags"]), far
            return "p:" + rid[8:], (lambda y: ("pat", rid[8:]) in _out_keys(y)), far
        if rid == "drift_song":
            return "z:end", (lambda y: y["t"] >= t2), lambda g, o: tuple(v * sign for v in _cmp(vals(g), vals([y for y in o if y["t"] < t1])))
        if rid == "burst_sd":
            return "z:burst", (lambda y: "burst" in y["tags"]), lambda g, o: wide(g, [y for y in o if "calm" in y["tags"]])
        if rid == "fatigue":
            return "z:end", (lambda y: y["t"] >= t2), lambda g, o: wide(g, [y for y in o if y["t"] < t1])
        return None

    def still(f, pred, g, o):
        """더 뚜렷한 약점의 노트를 빼도 그 차이가 절반 넘게 남나 (처음 찾을 때 이미 엄하게 봤으니 여기서는 '사라지는지'만 봄)"""
        if len(g) < 8 or len(o) < MIN_N:
            return False
        v0 = f([y for y in notes if pred(y)], [y for y in notes if not pred(y)])[0]
        v, z = f(g, o)
        return v >= 0.5 * v0 and z >= 1.645

    plans = {x["id"]: plan(x) for x in out if x["kind"] == "fix"}
    plans = {k: v for k, v in plans.items() if v}
    power = {}
    for name, pred, _ in plans.values():
        if name not in power:
            g, o = [loss[id(y)] for y in notes if pred(y)], [loss[id(y)] for y in notes if not pred(y)]
            se = math.sqrt(np.var(g) / max(1, len(g)) + np.var(o) / max(1, len(o))) if g and o else 0.0
            power[name] = (float(np.mean(g)) - float(np.mean(o))) / se if se else 0.0
    for name in power:
        b = "t:" + BASE_TAG.get(name[2:], "")
        if name.startswith("t:") and b in power:           # '왕복 계단'보다 '계단', '양손 트릴'보다 '트릴'을 먼저
            power[name] = min(power[name], power[b] - 1e-6)
    left, drop, kept = list(notes), set(), []
    for name in sorted(power, key=lambda k: (k.startswith("z:"), -power[k])):      # 자리(후반·빽빽함)는 맨 뒤에
        mine = [(k, v) for k, v in plans.items() if v[0] == name]
        pred = mine[0][1][1]
        g, o = [y for y in left if pred(y)], [y for y in left if not pred(y)]
        whole = len(left) == len(notes)
        ok = [k for k, v in mine if whole or still(v[2], pred, g, o)]
        drop |= {k for k, _ in mine} - set(ok)
        if ok:
            kept.append(name)
            if len(o) >= MIN_N:
                left = o
    # 곡이 어려운 게 아니라 짚어 낸 약점에서 놓친 것이면 '어려운 곡'이라 하지 않음
    if kept and sum(1 for y in left if y["e"] is None) < 0.03 * len(left) \
            and sum(1 for y in left if e_of[id(y)] is not None and abs(e_of[id(y)]) > max(win, NORM_WIN)) < 0.25 * len(left):
        drop.add("too_hard")
    drop |= {x["id"] for x in out if x["id"].startswith("pmiss_") and "l:" + x["id"].rsplit("_", 1)[1] in kept}
    # 크게 튐은 같은 패턴의 오답이 이미 있으면 그쪽에
    mine = {_item_tag(x["id"]) for x in out if x["id"] not in drop and x["kind"] == "fix"}
    fam = defaultdict(set)
    for tg, _, key in SEC_PAT:
        fam["out_pat_" + key].add(tg)
    drop |= {x["id"] for x in out if fam.get(x["id"], set()) & mine}
    return [x for x in out if x["id"] not in drop], left


def _join_same(out, rep):
    """같은 패턴의 '치우침·흔들림'과 '많이 놓침'을 오답 하나로. lost = 그 버릇 때문에 더 놓친 수"""
    notes = rep.get("notes") or []
    first, res = {}, []
    out = sorted(out, key=lambda x: 2 if x["id"].startswith("miss_") else 1 if x["id"].startswith("sd_") else 0)      # 늦음·빠름의 지침이 가장 구체적이라 앞에
    for x in out:
        tg = _item_tag(x["id"])
        if tg is None or x["kind"] not in ("fix", "deep"):
            res.append(x)
            continue
        if x["id"].startswith("miss_"):
            base = x.get("_base") or notes
            g, o = [y for y in base if tg in y["tags"]], [y for y in base if tg not in y["tags"]]
            x["lost"] = round(sum(y["e"] is None for y in g) - len(g) * sum(y["e"] is None for y in o) / float(max(1, len(o))), 1)
            x["_pred"] = lambda y, t=tg: t in y["tags"]
        h = first.get(tg)
        if h is None:
            first[tg] = x
            res.append(x)
            continue
        h["title"] += " · 많이 놓침" if x["id"].startswith("miss_") else " · 흔들림도 큼" if x["id"].startswith("sd_") else ""
        h["wrong"] += " " + x["wrong"]
        if x["goal"] and x["id"].startswith("miss_"):
            h["goal"] = (h["goal"] + " · " if h["goal"] else "") + x["goal"]
        h["score"] = max(h["score"], x["score"])
        h["lost"] = h.get("lost", 0) + x.get("lost", 0)
        h["kind"] = "fix" if "fix" in (h["kind"], x["kind"]) else "deep"
        if h.get("cost") is None:
            h["cost"] = x.get("cost")
    return res


def _dedupe(out):
    """같은 버릇이 여러 오답으로 겹쳐 나오지 않게 (더 큰 원인 하나로)"""
    ids = {x["id"]: x for x in out}
    drop = set()
    # 같은 패턴의 '치우침'과 '흔들림'은 같은 노트라 하나로 합침
    for x in out:
        if x["id"].startswith("pat_") and x["kind"] == "fix":
            tg = x["id"][4:].rsplit("_", 1)[0]
            y = ids.get("sd_" + tg)
            if y is not None and y["kind"] == "fix":
                x["title"] += " · 흔들림도 큼"
                x["wrong"] += " " + y["wrong"]
                x["score"] = max(x["score"], y["score"])
                drop.add(y["id"])
    # 가장 뚜렷한 레인을 빼고도 한 손이 늦으면 손 이야기 → 그 손의 레인을 하나씩 또 적지 않음
    if "chord_lr" in ids:
        drop |= {k for k in ids if k.startswith("chord_lane_")}
    hb = ids.get("hand_bias")
    if hb:
        late = hb["title"].split("이")[0]
        for k in ("trill_hand", "chord_lr"):
            x = ids.get(k)
            if x and late in x["title"] and abs(x["metric"] or 0) < abs(hb["metric"] or 0) + 5:
                drop.add(k)
    if hb:
        # 손 하나가 통째로 늦으면, 손이 없는 사이드·트리거는 '평균'과 비교해 반대로 보인다 → 그 정도면 뺌
        for k in ("pat_side_early", "pat_side_late", "pat_trigger_early", "pat_trigger_late"):
            x = ids.get(k)
            if x and abs(x["metric"] or 0) <= abs(hb["metric"] or 0) / 2.0 + 3.0:
                drop.add(k)
    return [x for x in out if x["id"] not in drop]


# ------------------------------------------------------------------ 여러 곡 합쳐 보기 (한 곡에선 노트가 적어 안 보이던 버릇)
def _se(d, z):
    return abs(d / z) if z else 0.0


def measures(rep, cfg=None):
    """곡마다 저장해 두고 여러 곡을 합쳐 다시 검정할 값: {이름: [차이 ms, 표준오차, 노트 수]}"""
    M = {}
    if not rep:
        return M
    T = rep["tags"]
    for t in ("single", "stream", "chord2", "chord3", "jack", "trill", "stair", "long", "side", "trigger"):
        s = T.get(t)
        if s and s["n"] >= 10 and s["z"]:
            M["pat_" + t] = [round(s["d"], 2), round(_se(s["d"], s["z"]), 2), s["n"]]
    b, c = T["burst"], T["calm"]
    if b["n"] >= 10 and c["n"] >= 10:
        d, z = _cmp(b, c)
        if z:
            M["burst"] = [round(d, 2), round(_se(d, z), 2), b["n"]]
    hd = rep["hands"]
    if "왼손" in hd and "오른손" in hd and hd["왼손"]["n"] >= 30 and hd["오른손"]["n"] >= 30:
        d, z = _cmp(hd["왼손"], hd["오른손"])
        if z:
            M["hand"] = [round(d, 2), round(_se(d, z), 2), hd["왼손"]["n"] + hd["오른손"]["n"]]
    th = rep["trill"]["hand"]
    if "왼손" in th and "오른손" in th and th["왼손"]["n"] >= 5 and th["오른손"]["n"] >= 5:
        d, z = _cmp(th["왼손"], th["오른손"])
        if z:
            M["trill_hand"] = [round(d, 2), round(_se(d, z), 2), th["왼손"]["n"] + th["오른손"]["n"]]
    for ch, (mu, n, s_) in rep["chord"]["lane_off"].items():
        if n >= 5 and s_ > 0:
            M["chord_lane_" + ch] = [round(mu, 2), round(s_ / math.sqrt(n), 2), n]
    if rep["chord"]["lr"] and rep["chord"]["lr"][1] >= 5 and rep["chord"]["lr"][2] > 0:
        mu, n, s_ = rep["chord"]["lr"]
        M["chord_lr"] = [round(mu, 2), round(s_ / math.sqrt(n), 2), n]
    for k, s in rep["hold"].items():
        if s["n"] >= 5 and s["z"]:
            M["hold_" + k] = [round(s["d"], 2), round(_se(s["d"], s["z"]), 2), s["n"]]
    for ch, s0 in rep["lanes"].items():
        sn = s0.get("nc")
        hs = (hd.get(s0["hand"]) or {}).get("nc")
        if sn and hs and sn["n"] >= 10 and hs["n"] - sn["n"] >= 10 and s0["hand"] in ("왼손", "오른손", "가운데"):
            no = hs["n"] - sn["n"]
            mo = (hs["mean"] * hs["n"] - sn["mean"] * sn["n"]) / no
            se = math.sqrt(_var(sn) + _var(hs) * hs["n"] / no)
            if se > 0:
                M["lane_" + ch] = [round(sn["mean"] - mo, 2), round(se, 2), sn["n"]]
    J = rep["jack"]
    if J.get(2, {}).get("n", 0) >= 5 and J.get(3, {}).get("n", 0) >= 5:
        d, z = _cmp(J[3], J[2])
        if z:
            M["jack_drift"] = [round(d, 2), round(_se(d, z), 2), J[3]["n"]]
    Dw = (rep.get("dwell") or {}).get("cmp")
    if Dw and Dw["n_long"] >= 5 and Dw["n_short"] >= 5 and Dw["se"] > 0:
        M["long_press"] = [round(Dw["d"], 2), round(Dw["se"], 2), Dw["n_long"]]
    return M


def _mname(k, d, mode=None, cfg=None):
    """합쳐 보기 결과 이름과 할 일"""
    late = d > 0
    if k.startswith("pat_"):
        t = k[4:]
        lack, todo = PAT_TEXT[t]["late" if late else "early"]
        return "%s %s 침" % (josa(TAG_NAME[t], "을를"), "늦게" if late else "일찍"), lack, todo
    if k == "burst":
        return ("빽빽한 구간에서 늦게 따라감" if late else "빽빽한 구간에서 서둘러 일찍 침",
                "노트를 미리 읽지 못하고 반응해서 쳐요." if late else "노트가 몰리면 시간을 벌려고 앞당겨요.",
                ["시선을 조금 위에 고정하고 덩어리로 읽으세요."] if late else ["비슷하게 빽빽한 쉬운 곡에서 판정선 정중앙을 맞추는 연습을 하세요."])
    if k == "hand":
        h = "왼손" if late else "오른손"
        return "%s이 전반적으로 늦음" % h, "두 손 타이밍 차이예요.", ["%s만 박자에 맞추는 연습을 하세요." % h]
    if k == "trill_hand":
        h = "왼손" if late else "오른손"
        return "양손 트릴에서 %s이 늦음" % h, "번갈아 칠 때 %s이 따라가요." % h, ["%s만으로 같은 리듬을 일정한 간격으로 연습하세요." % h]
    if k == "chord_lr":
        h = "왼손" if late else "오른손"
        return "양손 동치에서 %s이 늦게 내려옴" % h, "한 손이 이끌고 다른 손이 따라가요.", ["양손 동치를 느리게 같이 내리는 연습을 하세요."]
    if k.startswith("chord_lane_"):
        lab = lane_label(mode, k[11:], cfg) if mode else "레인 " + k[12:]
        return ("동치에서 %s %s 누름" % (josa(lab, "을를"), "늦게" if late else "먼저"),
                "이 손가락이 동치에서 따로 내려와요.", ["이 레인이 들어간 동치를 천천히 '동시에' 누르세요."])
    if k.startswith("lane_"):
        lab = lane_label(mode, k[5:], cfg) if mode else "레인 " + k[6:]
        return ("%s %s 침" % (josa(lab, "을를"), "늦게" if late else "일찍"),
                "이 키를 맡은 손가락 하나의 습관이에요.", ["이 레인이 섞인 패턴을 느리게 박자에 맞춰 연습하세요."])
    if k.startswith("hold_"):
        return ("롱노트 잡은 채 %s으로 칠 때 %s" % (k[5:], "늦음" if late else "서두름"),
                "롱노트를 잡은 손가락 때문에 다른 손가락까지 굳어요.",
                ["롱노트 잡은 손가락은 힘을 빼고 얹어 두기만, 다른 손가락만 박자에 맞추는 연습을 하세요."])
    if k == "jack_drift":
        return ("연타가 이어질수록 %s" % ("늦어짐" if late else "빨라짐"),
                "누를 때마다 조금씩 밀려요." if late else "박자보다 빨리 달려요.",
                ["가볍게 튕기듯 치세요."] if late else ["연타 개수를 소리로 세면서 치세요."])
    if k == "long_press":
        if late:
            return ("키를 오래 누른 다음 노트가 늦음",
                    "키를 꾹 누르고 늦게 떼면 손가락이 돌아올 시간이 모자라 같은 레인 다음 누름이 밀려요.",
                    ["누르자마자 떼는 느낌으로 짧게 치세요. 누르는 힘보다 빨리 떼는 걸 의식하세요."])
        return "키를 오래 누른 다음 노트가 오히려 일찍", "", []
    return k, "", []


# ------------------------------------------------------------------ 기록 (곡별 요약) — 내 습관·막대그래프용
def history_path():
    from .config import app_dir
    return os.path.join(app_dir(), "coach_history.json")


def load_history():
    from .config import load_json
    return load_json(history_path(), lambda d: isinstance(d, list)) or []


def mark_partial(hist, results, ok):
    """노트를 다 못 읽은 판이 통계에 들어가 있으면 빼 두는 표시만 함 (지우지는 않음). ok(기록): 노트 수가 맞는지"""
    bad = [r for r in results if r.get("ts") and not ok(r)]
    for h in hist:
        if not h.get("skip") and h.get("ts") and any(r.get("mode") == h.get("mode") and abs(r["ts"] - h["ts"]) < 60.0 for r in bad):
            h["skip"] = "노트를 다 못 읽음"
    return hist


def save_history(h):
    from .config import save_json
    save_json(history_path(), [_slim(x) for x in h[:-HIST_FULL]] + h[-HIST_FULL:])


HIST_FULL = 400         # 최근 이만큼은 모두, 더 오래된 판은 누적 약점에 쓰는 숫자만 남김 (판 수 제한 없음)
_SLIM = ("when", "ts", "start", "mode", "judge", "n", "mean", "sd", "miss", "len", "tags", "skip")


def _slim(h):
    return {k: h[k] for k in _SLIM if k in h}


PAT_SHORT = {"burger": "햄부기", "laser": "레이저", "trill": "트릴", "drrr": "드르륵", "pillstream": "알약폭타", "pill": "알약", "dstair": "겹계단",
             "stair": "계단", "ddak": "따닥", "stream": "폭타", "jack": "연타", "zure": "즈레", "chord3": "3개 이상 동치",
             "chord2": "2개 동치", "hold": "롱잡", "trigger": "트리거", "side": "사이드", "long": "롱노트"}
WEAK_SONGS = 8          # 누적 약점: 패턴이 서로 다른 채보 이만큼에 나와야 판단
WEAK_LEAST = 1.05       # 누적 약점: 곡 전체보다 이만큼은 더 흔들려야 말함


def _chart_of(h):
    return h.get("len"), h["n"] + h["miss"], {k: v[0] + v[3] for k, v in h["tags"].items()}


def _same_chart(a, b):
    """기록 두 개가 같은 채보인지 (곡 이름이 없는 기록이라 노트 수·패턴 개수·길이로). a, b: _chart_of"""
    (la, n, s), (lb, m, t) = a, b
    if la and lb and abs(la - lb) > 2.0 or abs(n - m) > 0.03 * max(n, m):
        return False
    return sum(abs(s.get(k, 0) - t.get(k, 0)) for k in set(s) | set(t)) <= 0.12 * sum(s.values())


def _t_crit(d):
    """t분포 한쪽 1/1000 자리 (자유도 d, 정규분포에서 펼친 식)"""
    z = 3.0902
    return (z + (z ** 3 + z) / (4 * d) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * d * d)
            + (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * d ** 3))


def weak_patterns(mode, hist):
    """누적 약점: 같은 곡 안에서 그 패턴의 타이밍이 곡 전체보다 얼마나 더 흔들리는지를 채보마다 재서 합침.
    → ([(패턴, 배수, 채보 수)] 많이 흔들리는 순, 채보 수, 판단할 만큼 쌓인 패턴이 있는지)
    곡 전체가 치우친 것은 빼고, 흔들림은 비율이라 판정 종류가 달라도 합침. 같은 채보를 여러 번 친 것은 한 번으로 셈.
    우연을 약점이라 하지 않게 한쪽 1/1000보다 뚜렷한 것만 (시험: 개발기준/도구/패턴성향/accum2.py)"""
    charts, heads, near = [], [], defaultdict(list)          # near: 노트 수(3% 폭 칸) → 채보 번호. 옆 칸까지만 견주면 모두와 견준 것과 같음
    for h in hist:
        if h.get("mode") != mode or h.get("skip") or not h.get("sd") or not h.get("tags"):
            continue
        a = _chart_of(h)
        z = int(math.log(max(1, a[1])) / 0.0305)
        i = next((i for i in sorted(near[z - 1] + near[z] + near[z + 1]) if _same_chart(heads[i], a)), None)
        if i is None:
            near[z].append(len(charts))
            charts.append([h])
            heads.append(a)
        else:
            charts[i].append(h)
    got = defaultdict(list)
    for c in charts:
        one = defaultdict(list)
        for h in c:
            for k, v in h["tags"].items():
                if k in PAT_SHORT and v[0] >= 10 and v[2] > 0:
                    # -1/(4n): 노트가 n개뿐일 때 흔들림이 이론상 치우치는 만큼
                    one[k].append((math.log(math.hypot(v[2], v[1] - h["mean"]) / h["sd"]) - 0.25 / v[0], v[0]))
        for k, v in one.items():
            n = sum(x[1] for x in v)
            got[k].append((sum(x[0] * x[1] for x in v) / n, 1.0 / (0.02 + 0.5 / n)))      # 노트가 많은 채보를 더 믿되, 한 채보가 다 정하지는 않게
    out = []
    ready = [k for k, v in got.items() if len(v) >= WEAK_SONGS]
    for k in ready:
        v, n = got[k], len(got[k])
        w = sum(x[1] for x in v)
        m = sum(x[0] * x[1] for x in v) / w
        se = math.sqrt(sum((x[1] * (x[0] - m)) ** 2 for x in v)) / w * math.sqrt(n / (n - 1.0))
        if math.exp(m) >= WEAK_LEAST and m > se * _t_crit(n - 1):
            out.append((PAT_SHORT[k], math.exp(m), n))
    return sorted(out, key=lambda r: -r[1]), len(charts), bool(ready)


def pattern_bars(rep, hist):
    """막대그래프 자료. 이 곡 = {"avg": 전체 비율, "rows": [(패턴, 100% 밖 비율, 밖, 친 노트)] 많이 나가는 순}
    누적 약점 = {"weak": [(패턴, 배수, 채보 수)], "songs": 채보 수, "ready": 판단할 만큼 쌓였는지}. 놓친 노트는 분석기가 못 본 것과 섞일 수 있어 안 셈"""
    res = []
    if not read_note(rep):
        c = {k[1]: v for k, v in out_counts(rep)[0].items() if k[0] == "pat"}
        rows = [(PAT_SHORT[k], v[0] / v[1], v[0], v[1]) for k, v in c.items() if k in PAT_SHORT and v[1] >= MIN_N]
        if rows:
            res.append({"avg": sum(v[0] for v in c.values()) / max(1, sum(v[1] for v in c.values())), "rows": sorted(rows, key=lambda r: (-r[1], -r[3]))})
    weak, songs, ready = weak_patterns(rep["mode"], hist)
    if songs:
        res.append({"weak": weak, "songs": songs, "ready": ready})
    return res


def _game_nb(g):
    """게임 결과 → (100% 아닌 개수, BREAK). 일반 결과 화면 12개 또는 미션 결과 화면 3개"""
    return (int(g[1]), int(g[2])) if len(g) == 3 else (int(sum(g[1:11])), int(g[11]))


def summary(rep, judge="normal", start_t=None):
    from . import coach_habit
    T = rep["tags"]
    oc = out_counts(rep)
    return {"when": time.strftime("%Y-%m-%d %H:%M"), "ts": time.time(), "mode": rep["mode"], "judge": judge,
            "start": start_t, "n": rep["n"], "mean": round(rep["all"]["mean"], 2), "sd": round(rep["all"]["sd"], 2),
            "out": round(rep["all"]["out"], 4), "miss": rep["all"]["miss"],
            "tags": {t: [T[t]["n"], round(T[t]["mean"], 1), round(T[t]["sd"], 1), T[t]["miss"]]
                     for t in TAG_ORDER if T[t]["n_all"] > 0},
            "len": round((max(x["t"] for x in rep["notes"]) - min(x["t"] for x in rep["notes"])) / 1000.0, 1) if rep.get("notes") else None,
            "ms": measures(rep),
            "hb": coach_habit.measure(rep),
            "oc": {"%s|%s" % k: v for k, v in oc[0].items()},
            "oc_n": [oc[1], oc[2]]}


def judge_of(rep):
    """보고서의 판정 종류 (100% 범위 ±10.4 / 20.8 / 41.7)"""
    return "max" if rep["win"] <= 15 else "hard" if rep["win"] <= 30 else "normal"


def record(hist, rep, judge="normal", start_t=None, ts=None):
    """ts: 나중에 넣는 판이면 그 판이 끝난 때"""
    s = summary(rep, judge, start_t)
    if ts is not None:
        s["ts"], s["when"] = ts, time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
    if start_t is not None:
        boot = time.time() - time.perf_counter() - 60.0      # 곡 시작 시각은 컴퓨터를 켠 뒤로 잰 것: 다시 켜기 전의 곡과 우연히 같을 수 있음
        for i, h in enumerate(hist):
            if h.get("ts", 0.0) > boot and h.get("start") is not None and abs(h["start"] - start_t) < 3000.0 and h.get("mode") == s["mode"]:
                hist[i] = s
                return hist
    hist.append(s)
    return hist


def trend_advice(hist, mode=None):
    """최근 기록 흐름: 흔들림 추이, 오래 칠 때 나빠지는지 (되풀이되는 버릇은 coach_habit)"""
    H = [h for h in hist if (mode is None or h.get("mode") == mode) and not h.get("skip")]
    out = []
    if len(H) < 3:
        return out, H
    same = [h for h in H if h.get("judge") == H[-1].get("judge")]
    if len(same) >= 10:
        a = [h["sd"] for h in same[-5:]]
        b = [h["sd"] for h in same[-10:-5]]
        d = float(np.mean(a) - np.mean(b))
        out.append(("흔들림 추이 (같은 판정, 최근 5곡 vs 그 전 5곡)",
                    "±%.1f → ±%.1f ms (%s)" % (np.mean(b), np.mean(a), "좋아짐" if d < -0.5 else "나빠짐" if d > 0.5 else "비슷함"),
                    "곡 난이도에 따라 달라지니 몇 곡 단위로 길게 보세요. 단기적으로는 들쭉날쭉해도 길게 보면 늘어요."))
    sess, cur = [], [H[0]]
    for h in H[1:]:
        if h.get("ts") and cur[-1].get("ts") and h["ts"] - cur[-1]["ts"] <= 1200:
            cur.append(h)
        else:
            sess.append(cur)
            cur = [h]
    sess.append(cur)
    long_s = [s for s in sess if len(s) >= 8]
    if long_s:
        s = long_s[-1]
        k = len(s) // 3
        early = float(np.mean([h["sd"] for h in s[:k]]))
        late = float(np.mean([h["sd"] for h in s[-k:]]))
        if late >= early * 1.15 and late - early >= 1.5:
            out.append(("오래 칠수록 흔들림이 커짐 (한 번에 %d곡)" % len(s),
                        "처음 %d곡 ±%.1f → 마지막 %d곡 ±%.1f ms." % (k, early, k, late),
                        "쉬지 않고 오래 치면 지쳐서 정확도가 떨어져요. 1~2시간 집중 후 쉬고, 나눠서 치는 편이 학습에도 좋아요."))
    return out, H


# ------------------------------------------------------------------ 오답노트 글
# 점수를 많이 잃은 구간 (v0.6.2): 구간마다 '그 구간을 만든 패턴' 기준으로 오답노트
SEC_PAT = [("burger", "햄부기", "burger"), ("laser", "레이저", "laser"), ("trill", "트릴", "trill"), ("drrr", "드르륵", "drrr"),
           ("pillstream", "알약폭타", "pillstream"), ("pill", "알약", "pill"), ("dstair", "겹계단", "dstair"),
           ("bigstair", "대계단", "stair"), ("spiral", "왕복 계단", "stair"), ("stair", "고속 계단", "stair"),
           ("ddak", "따닥", "ddak"), ("stream", "폭타", "stream"), ("jack", "연타", "jack"),
           ("zure", "즈레", "zure"), ("chord3", "3개 이상 동치", "chord3"), ("chord2", "동치", "chord2"),
           ("hold", "롱잡", "hold"), ("trigger", "트리거", "trigger"), ("side", "사이드", "side"),
           ("long", "롱노트 시작", "long")]


def _note_pat(x):
    for tg, nm, key in SEC_PAT:
        if tg in x["tags"]:
            return nm, key
    return "단타(패턴 밖 노트)", "single"


def loss_sections(rep):
    """100% 밖·놓친 노트가 곡 전체 비율보다 우연으론 보기 어려울 만큼 몰린 구간 모두 (개수 제한 없음, 손해 큰 순서).
    1마디(4박) 창마다 이항 검정 → 곡 마디 수로 본페로니. 걸린 창이 겹치거나 1마디 안에 이어지면 한 구간.
    점수 손해 = 노트마다 (1 - 판정 %) — 원래 오차 기준, 놓친 노트는 1개 몫."""
    from .analysis import grade_levels, GRADE_PTS
    notes = rep.get("notes") or []
    if len(notes) < 30:
        return []
    win = float(rep["win"])
    pts = np.asarray(GRADE_PTS)
    miss_w = 0.0 if miss_trust(rep) is False else 1.0    # 놓침을 못 믿는 곡은 놓침을 손해로 세지 않음 (가짜 노트)
    loss = []
    for x in notes:
        e_ = x.get("er", x["e"])
        loss.append(miss_w if e_ is None else float(1.0 - pts[int(grade_levels([e_], win)[0])]))
    loss = np.asarray(loss)
    ts = np.asarray([x["t"] for x in notes], float)
    total = float(loss.sum())
    badv = loss > 0
    nb = int(badv.sum())
    if total <= 0 or nb < 2:
        return []
    p0 = nb / len(notes)
    # 우연인지는 동시치기를 한 번으로 세어 따짐 (한 번 어긋난 3동치가 '세 번 몰아서 틀림'이 되지 않게)
    gid, g0 = np.zeros(len(notes), int), 0
    for i in range(1, len(notes)):
        if ts[i] - ts[g0] > CHORD_TOL:
            g0 = i
            gid[i:] += 1
    gbad = np.zeros(int(gid[-1]) + 1, bool)
    gbad[gid[badv]] = True
    pg = float(gbad.mean())
    W = bar_ms(rep)
    M = max(1.0, (ts[-1] - ts[0]) / W)
    hitbad = np.asarray([x.get("er", x["e"]) is not None for x in notes]) & badv
    win_ = []
    for i in np.nonzero(badv)[0]:
        j = int(np.searchsorted(ts, ts[i] + W))
        a_, b_ = int(gid[i]), int(gid[j - 1]) + 1
        k = int(gbad[a_:b_].sum())
        if k >= 2 and _binom_sf(k, b_ - a_, pg) < SIG_ALPHA / M:
            win_.append([int(i), j])
    merged = []
    for i, j in win_:
        if merged and ts[i] - ts[merged[-1][1] - 1] <= W:
            merged[-1][1] = max(merged[-1][1], j)
        else:
            merged.append([i, j])
    picked = []
    for i, j in merged:
        bi = [k for k in range(i, j) if badv[k]]
        i, j = bi[0], bi[-1] + 1
        if not hitbad[i:j].any():                    # 놓친 노트(분석기가 못 본 것일 수도)만으로 된 구간은 뺌
            continue
        picked.append((float(loss[i:j].sum()), i, j))
    out = []
    pp = 1_000_000.0 / max(1, rep.get("n", len(notes)))
    mu_all = float(rep["all"]["mean"])
    out = _Secs(out)
    out.p0 = p0 * 100
    out.miss_off = miss_w == 0.0
    for sc, i, j in sorted(picked, key=lambda c: -c[0]):
        idx = [k for k in range(i, j)]
        bad = [k for k in idx if loss[k] > 0]
        t0, t1 = ts[bad[0]], ts[bad[-1]]
        by = defaultdict(float)
        for k in bad:
            # 놓친 노트(분석기가 못 본 것일 수도 있음)는 패턴 고를 때 반만 셈
            by[_note_pat(notes[k])] += loss[k] * (0.5 if notes[k]["e"] is None else 1.0)
        cnt = defaultdict(int)
        for k in idx:
            if notes[k]["e"] is not None:
                cnt[_note_pat(notes[k])] += 1
        order_ = sorted(by.items(), key=lambda kv: -kv[1])
        (pname, pkey), pl = next(((k_, v) for k_, v in order_ if cnt[k_] >= 5), order_[0])
        sub = [notes[k] for k in idx if _note_pat(notes[k])[0] == pname and notes[k]["e"] is not None]
        es = np.asarray([x["e"] for x in sub], float) if sub else np.asarray([0.0])
        mu, sd = float(np.mean(es)), float(np.std(es))
        nout = sum(1 for k in idx if notes[k]["e"] is not None and abs(notes[k].get("er", notes[k]["e"])) > win)
        nmiss = sum(1 for k in idx if notes[k]["e"] is None)
        nf = sum(1 for x in sub if x.get("er", x["e"]) < -win)
        ns = sum(1 for x in sub if x.get("er", x["e"]) > win)
        # 어느 손·레인이 더 틀렸나 (그 패턴 노트 중에서)
        hand = defaultdict(list)
        for x in sub:
            hand[x["hand"]].append(x["e"])
        hand_txt = ""
        hm = {h: float(np.mean(v)) for h, v in hand.items() if len(v) >= 4 and h in ("왼손", "오른손")}
        if len(hm) == 2 and abs(hm["왼손"] - hm["오른손"]) >= 5.0 and _differ(hand["왼손"], hand["오른손"]):
            lt = max(hm, key=hm.get)
            hand_txt = " · %s이 %.1f ms 더 늦음" % (lt, abs(hm["왼손"] - hm["오른손"]))
        rel = mu - mu_all
        if abs(rel) >= max(4.0, 0.35 * sd) or abs(mu) >= win * 0.5:
            d_ = "late" if (rel if abs(rel) >= 4.0 else mu) > 0 else "early"
        else:
            d_ = "spread"
        tot_by = max(1e-9, sum(by.values()))
        others = sorted(((nm_, v * sc / tot_by) for (nm_, _), v in by.items() if nm_ != pname), key=lambda kv: -kv[1])
        out.append({"t0": t0, "t1": t1, "pat": pname, "key": pkey, "loss": sc * pp, "share": sc / total,
                    "pshare": pl / max(1e-9, sum(by.values())), "mu": mu, "sd": sd, "rel": rel, "nout": nout, "nmiss": nmiss,
                    "nf": nf, "ns": ns, "dir": d_, "hand": hand_txt, "n": len(sub),
                    "others": [(nm_, v / sc) for nm_, v in others[:2] if v / sc >= 0.15],
                    "notes": [notes[k] for k in idx]})
    return out


class _Secs(list):
    p0 = 0.0
    miss_off = False


def _runs_of(xs, gap=300.0):
    out = []
    for x in sorted(xs, key=lambda x: x["t"]):
        if out and x["t"] - out[-1][-1]["t"] <= gap:
            out[-1].append(x)
        else:
            out.append([x])
    return out


def _differ(a, b):
    """두 묶음의 평균 차이가 우연히 흔들리는 폭(표준오차)의 2.5배를 넘는가: 노트 서너 개로 버릇을 말하지 않게"""
    se = math.sqrt(np.var(a, ddof=1) / len(a) + np.var(b, ddof=1) / len(b)) if min(len(a), len(b)) >= 2 else 1e9
    return abs(float(np.mean(a)) - float(np.mean(b))) >= 2.5 * se


def _no_bare(lines):
    """뒤에 '· …' 줄이 없는 '… 분석:' 제목 줄은 뺌"""
    return [a for i, a in enumerate(lines) if not a.endswith("분석:") or (i + 1 < len(lines) and lines[i + 1].startswith("·"))]


def _sec_text(s_):
    """구간에 붙일 지침 묶음. 단타라도 빽빽한 곳이면 '노트가 드문 곳' 글이 아니라 빠른 흐름 글"""
    if s_["key"] == "single" and 2 * sum("burst" in x["tags"] for x in s_["notes"]) >= len(s_["notes"]):
        return PAT_TEXT["stream"]
    return _pat_text(s_["key"], s_["notes"])


def _section_detail(sec_notes, key, rep):
    """구간 안 주된 패턴을 '어떻게' 잘못 쳤는지: 패턴마다 따로 재는 값들 → (설명 줄들, 고르는 지침 방향 또는 None, 덧붙일 지침)"""
    win = float(rep["win"])
    hit = [x for x in sec_notes if x["e"] is not None]
    lines, extra = [], []
    pick = None

    def press(x):
        return x["t"] + x["e"]
    if key in ("stair", "fstair"):
        rs = [r for r in _runs_of([x for x in hit if "stair" in x["tags"]], 250.0) if len(r) >= 3]
        ent, ratio, flip, coll, npair = [], [], 0, 0, 0
        for r in rs:
            ent.append(r[0]["e"] - float(np.mean([x["e"] for x in r[1:]])))
            ct, pt_ = r[-1]["t"] - r[0]["t"], press(r[-1]) - press(r[0])
            if ct > 0:
                ratio.append(pt_ / ct)
            for a, b in zip(r, r[1:]):
                g = b["t"] - a["t"]
                if g <= 0:
                    continue
                npair += 1
                pg = press(b) - press(a)
                if pg < 0:
                    flip += 1
                elif pg < 0.35 * g:
                    coll += 1
        if rs:
            lines.append("계단 %d덩어리 분석:" % len(rs))
            me = float(np.mean(ent))
            if abs(me) >= 6 and len(ent) >= 2 and abs(me) >= 2.5 * float(np.std(ent, ddof=1)) / math.sqrt(len(ent)):
                lines.append("· 진입(첫 노트)이 나머지보다 %s ms %s" % (fmt(me), "늦음 — 계단 시작을 보고 나서 출발" if me > 0 else "빠름 — 첫 노트를 덮침"))
            if ratio:
                rr = float(np.median(ratio))
                if rr < 0.85:
                    lines.append("· 계단 전체를 악보보다 %.0f%% 짧은 시간에 쓸어내림 (몰아치기)" % ((1 - rr) * 100))
                    pick = "early"
                elif rr > 1.15:
                    lines.append("· 계단 전체를 악보보다 %.0f%% 길게 침 (뒤로 갈수록 밀림)" % ((rr - 1) * 100))
                    pick = "late"
            if npair:
                if flip:
                    lines.append("· 순서가 뒤바뀌어 눌림 %d번 (전체 %d칸 중)" % (flip, npair))
                if coll:
                    lines.append("· 두 노트가 거의 동시에 눌림(간격이 악보의 35%% 미만) %d번 — 계단이 동치처럼 뭉개짐" % coll)
                if flip + coll >= max(2, 0.15 * npair):
                    extra.append("계단 순서를 손가락 하나하나 '따-다-다-닥'으로 소리 내 세면서, 느린 속도에서 간격을 고르게 연습하세요.")
    elif key == "trill":
        rs = [r for r in _runs_of([x for x in hit if "trill" in x["tags"]], 200.0) if len(r) >= 4]
        hand = defaultdict(list)
        res = defaultdict(list)
        ratio = []
        for r in rs:
            for x in r:
                hand[_side(x)].append(x["e"])
            for a, b in zip(r, r[1:]):
                g = b["t"] - a["t"]
                if g > CHORD_TOL:                      # 같은 동치 안의 노트끼리는 빼고
                    res[(a["ch"], b["ch"])].append((press(b) - press(a)) - g)
            ct = r[-1]["t"] - r[0]["t"]
            if ct > 0:
                ratio.append((press(r[-1]) - press(r[0])) / ct)
        if rs:
            lines.append("트릴 %d덩어리 분석:" % len(rs))
            hm = {h: float(np.mean(v)) for h, v in hand.items() if len(v) >= 4}
            if "왼손" in hm and "오른손" in hm and abs(hm["왼손"] - hm["오른손"]) >= 4 and _differ(hand["왼손"], hand["오른손"]):
                late = "왼손" if hm["왼손"] > hm["오른손"] else "오른손"
                lines.append("· %s이 %.1f ms 늦게 따라옴 (왼손 %s · 오른손 %s ms)" % (
                    late, abs(hm["왼손"] - hm["오른손"]), fmt(hm["왼손"]), fmt(hm["오른손"])))
                pick = "late"
            pairs = sorted(((k_, float(np.mean(v))) for k_, v in res.items() if len(v) >= 3), key=lambda kv: kv[1])
            if len(pairs) >= 2 and pairs[-1][1] - pairs[0][1] >= 8 and _differ(res[pairs[0][0]], res[pairs[-1][0]]):
                (a1, b1), s1 = pairs[0]
                lines.append("· 간격이 고르지 않음(절뚝임): %s→%s는 %.0f ms 짧게, %s→%s는 %.0f ms 길게" % (
                    a1, b1, -s1, pairs[-1][0][0], pairs[-1][0][1], pairs[-1][1]))
                extra.append("메트로놈에 맞춰 두 손가락을 '똑같은 간격'으로 번갈아 치는 연습을 하세요. 절뚝이면 트릴 전체가 무너져요.")
            if ratio:
                rr = float(np.median(ratio))
                if rr < 0.9:
                    lines.append("· 트릴이 악보보다 %.0f%% 빨리 끝남 (달림)" % ((1 - rr) * 100))
                    pick = "early"
                elif rr > 1.1:
                    lines.append("· 트릴이 악보보다 %.0f%% 늦게 끝남 (처짐)" % ((rr - 1) * 100))
                    pick = "late"
    elif key == "jack":
        first = [x["e"] for x in hit if x.get("jp") == 1]
        rep_ = [x["e"] for x in hit if (x.get("jp") or 0) >= 2]
        if len(first) >= 2 and len(rep_) >= 3:
            d = float(np.mean(rep_)) - float(np.mean(first))
            lines.append("연타: 첫 노트 평균 %s ms, 다시 누르는 노트 평균 %s ms (차이 %s)" % (
                fmt(float(np.mean(first))), fmt(float(np.mean(rep_))), fmt(d)))
            sure = _differ(rep_, first)
            if d >= 5 and sure:
                lines.append("· 연타가 이어질수록 손가락이 늦게 돌아옴")
                pick = "late"
            elif d <= -5 and sure:
                lines.append("· 연타를 뭉개서 앞당겨 누름")
                pick = "early"
            sd_r = float(np.std(rep_))
            if sd_r > 0.6 * win:
                lines.append("· 다시 누르는 노트 흔들림 ±%.1f ms — 박자 없이 누르고 있음" % sd_r)
    elif key in ("chord2", "chord3"):
        grp = defaultdict(list)
        for x in hit:
            if x.get("gs", 1) >= 2:
                grp[round(x["t"])].append(x)
        sp = [(max(v, key=lambda y: y["e"]), min(v, key=lambda y: y["e"]))
              for v in grp.values() if len(v) >= 2]
        if sp:
            spread = [a["e"] - b["e"] for a, b in sp]
            nb = sum(1 for d in spread if d > win * 0.5)
            lines.append("동치 %d번: 손가락끼리 누른 시각 차이 평균 %.1f ms, %.0f ms 넘게 벌어진 동치 %d번" % (
                len(sp), float(np.mean(spread)), win * 0.5, nb))
            if nb >= max(2, 0.2 * len(sp)):
                lc = defaultdict(int)
                for a, b in sp:
                    if a["e"] - b["e"] > win * 0.5:
                        lc[a["ch"]] += 1
                lt = max(lc, key=lc.get) if lc else None
                lines.append("· 동치를 한 번에 못 누르고 나눠 누름%s" % ((" — 늦게 들어가는 레인: %s" % lt) if lt else ""))
            elif nb == 0:
                lines.append("· 동치는 손가락끼리 잘 맞춰 누름 → 틀린 건 동치 전체가 박자에서 앞뒤로 흔들린 것")
    elif key == "stream":
        rs = [r for r in _runs_of([x for x in hit if "stream" in x["tags"]], 200.0) if len(r) >= 6]
        if rs:
            ha, hb = [], []
            for r in rs:
                m = len(r) // 2
                ha += [x["e"] for x in r[:m]]
                hb += [x["e"] for x in r[m:]]
            d = float(np.mean(hb)) - float(np.mean(ha))
            lines.append("폭타 %d덩어리: 앞쪽 절반 평균 %s ms → 뒤쪽 절반 %s ms" % (
                len(rs), fmt(float(np.mean(ha))), fmt(float(np.mean(hb)))))
            sure = _differ(hb, ha)
            if d <= -5 and sure:
                lines.append("· 뒤로 갈수록 앞당겨짐 (달림)")
                pick = "early"
            elif d >= 5 and sure:
                lines.append("· 뒤로 갈수록 밀림 (따라가기 바쁨)")
                pick = "late"
    elif key in ("long", "hold"):
        hd = [x["e"] for x in hit if "hold" in x["tags"]]
        ot = [x["e"] for x in hit if "hold" not in x["tags"]]
        if len(hd) >= 4 and len(ot) >= 4:
            d = float(np.mean(hd)) - float(np.mean(ot))
            lines.append("롱노트를 잡은 채 친 노트 평균 %s ms, 이 구간 나머지 %s ms (차이 %s)" % (
                fmt(float(np.mean(hd))), fmt(float(np.mean(ot))), fmt(d)))
            same = [x["e"] for x in hit if "hold" in x["tags"] and x.get("hs")]
            if len(same) >= 3:
                lines.append("· 롱노트를 잡은 손으로 같이 친 노트 %d개 평균 %s ms" % (len(same), fmt(float(np.mean(same)))))
    return _no_bare(lines), pick, extra


def _section_lines(rep, secs=None):
    L = []
    if secs is None:
        secs = loss_sections(rep)
    if not secs:
        return L
    L.append(("h", "점수를 많이 잃은 구간 (구간마다 그 구간을 만든 패턴 기준)"))
    L.append(("dim", "1마디 안에 100%% 밖·놓친 노트가 곡 전체 비율(%.1f%%)보다 우연으론 보기 어려울 만큼 몰린 곳을 모두, 손해 큰 순서로. "
                     "점수 손해 = 노트마다 100%%에서 깎인 만큼(놓친 노트는 1개 몫)을 점수로 바꾼 값." % secs.p0))
    if getattr(secs, "miss_off", False):
        L.append(("dim", "디맥냥이 놓침이 게임 BREAK보다 많아서(화면 효과를 노트로 잘못 봤을 수 있음) 놓침은 빼고 친 노트만으로 찾았어요."))
    for k, s_ in enumerate(secs):
        when = ("%s~%s" % (mmss(s_["t0"]), mmss(s_["t1"]))) if s_["t1"] - s_["t0"] >= 1000 else ("%s 부근" % mmss(s_["t0"]))
        L.append(("t", "구간 %d. %s · %s" % (k + 1, when, s_["pat"])))
        lt = "약 %s점 (이 곡에서 잃은 점수의 %.0f%%) · 100%% 밖 %d개" % (
            format(int(round(s_["loss"], -1)), ","), s_["share"] * 100, s_["nout"])
        if s_["nmiss"]:
            lt += ", 놓침 %d개" % s_["nmiss"]
        L.append(("k", "점수 손해", lt))
        if s_["dir"] == "spread":
            w_ = "%s %d노트 평균 %s ms (%s) · 흔들림 ±%.1f ms · FAST %d · SLOW %d%s" % (
                s_["pat"], s_["n"], fmt(s_["mu"]), "곡 평균과 비슷" if abs(s_["rel"]) < 4.0 else
                "곡 평균과 %s ms 차이지만 노트가 적어 한쪽으로 쏠렸다고 하긴 일러요" % fmt(s_["rel"]), s_["sd"], s_["nf"], s_["ns"], s_["hand"])
        else:
            w_ = "%s %d노트 평균 %s ms (%s, 곡 평균보다 %s ms) · 흔들림 ±%.1f ms · FAST %d · SLOW %d%s" % (
                s_["pat"], s_["n"], fmt(s_["mu"]), "늦음" if s_["dir"] == "late" else "빠름", fmt(s_["rel"]),
                s_["sd"], s_["nf"], s_["ns"], s_["hand"])
        L.append(("k", "무엇이 틀렸나", w_))
        det, pick, extra = [], None, []
        try:
            det, pick, extra = _section_detail(s_["notes"], s_["key"], rep)
        except Exception:
            pass
        for j_, d in enumerate(det):
            L.append(("k", "어떻게" if j_ == 0 else "", d))
        if s_["others"]:
            L.append(("k", "같이 나온 패턴", ", ".join("%s (손해의 %.0f%%)" % (n_, v * 100) for n_, v in s_["others"])))
        pt = _sec_text(s_)
        if pick and s_["dir"] == "spread":
            s_["dir"] = pick
        if s_["dir"] == "spread":
            lack = "이 구간에서 타이밍이 한쪽으로 쏠리진 않았지만 노트마다 들쭉날쭉해요. 손이 패턴을 따라가기 바빠요."
            todo = ["이 구간만 연습 모드에서 느린 속도로 따로 반복해, 노트마다 같은 타이밍이 나오게 하세요.",
                    (pt.get("late") or pt.get("early"))[1][0]]
        else:
            lack, todo = pt.get(s_["dir"]) or pt.get("late")
        L.append(("k", "부족한 점", lack))
        todo = list(extra[:1]) + [d for d in todo if d not in extra][:2]
        for j_, d in enumerate(todo[:3]):
            L.append(("k", "이렇게 고치기" if j_ == 0 else "", "%d) %s" % (j_ + 1, d)))
        src = PAT_SRC.get(s_["key"]) or []
        if src:
            L.append(("src", "구간 %d. %s" % (k + 1, s_["pat"]), src))
    return L


def brief_text(rep, adv, cfg=None, trend=None, title="이 곡", habit=None):
    """오답노트 첫 화면: 무엇을 · 어디서 · 이렇게 고치기만. 숫자와 표는 report_text([숫자까지 자세히 보기])에.
    habit: 여러 곡에 쌓인 내 습관 글 (coach_habit.lines) — 이번 곡 이야기가 다 끝난 맨 뒤에"""
    if not rep:
        return [("h", "분석할 곡이 없어요"), ("p", "곡을 끝까지 친 뒤에 다시 눌러 주세요.")]
    said, L = set(), []
    if read_note(rep):
        return [("h", "%s · %s" % (title, rep["mode"])), ("p", read_note(rep))] + list(habit or [])

    def how(todo, n=2):
        """할 일을 n개까지. 위에서 이미 한 말은 건너뜀"""
        new = [d for d in todo if d not in said][:n]
        said.update(new)
        for j, d in enumerate(new):
            L.append(("k", "이렇게 고치기" if j == 0 else "", d))
    fixes = [x for x in adv if x["kind"] == "fix"]
    try:
        secs = loss_sections(rep)
    except Exception:
        secs = []
    win = float(rep["win"])
    g = rep.get("game")
    nout = _game_nb(g)[0] if g else sum(1 for x in rep.get("notes") or [] if x["e"] is not None and abs(x.get("er", x["e"])) > win)
    L.append(("h", "%s · %s" % (title, rep["mode"])))
    head = "MAX 100%%가 아닌 노트 %d개%s" % (nout, " · BREAK %d개" % _game_nb(g)[1] if g else " · 놓침 %d개" % rep["all"]["miss"] if rep["all"]["miss"] else "")
    lost = _game_nb(g)[1] if g else rep["all"]["miss"]
    if fixes or secs or (lost and not nout):
        L.append(("p", head))
    else:
        L.append(("p", head + ("\n따로 고칠 버릇은 안 보여요. 틀린 노트는 그때그때 나온 실수예요." if nout else "\n완벽해요! 고칠 게 없어요.")))
    if fixes:
        L.append(("h", "이번 곡 오답"))
        for i, x in enumerate(fixes):                         # 줄이지 않고 모두
            L.append(("t", "%d. %s" % (i + 1, x["title"])))
            if x["spans"]:
                L.append(("k", "어디서", ", ".join(x["spans"][:3])))
            how(x["todo"])
    if secs:
        L.append(("h", "점수를 많이 잃은 곳"))
        for s_ in secs[:3]:
            when = "%s~%s" % (mmss(s_["t0"]), mmss(s_["t1"])) if s_["t1"] - s_["t0"] >= 1000 else "%s 부근" % mmss(s_["t0"])
            L.append(("t", "%s · %s · 약 %s점" % (when, s_["pat"].replace("단타(패턴 밖 노트)", "단타"), format(int(round(s_["loss"], -1)), ","))))
            pick, extra = None, []
            try:
                _, pick, extra = _section_detail(s_["notes"], s_["key"], rep)
            except Exception:
                pass
            d_ = pick if s_["dir"] == "spread" and pick else s_["dir"]
            pt = _sec_text(s_)
            how(list(extra[:1]) + (["이 구간만 연습 모드에서 느린 속도로 반복하세요."] if d_ == "spread" else (pt.get(d_) or pt["late"])[1]), 1)
    if not fixes and not secs:
        deep = sorted([x for x in adv if x["kind"] == "deep" and (x.get("cost") or (0, 0))[1] >= TIER_DEEP], key=lambda x: -x["cost"][1])[:2]
        if deep:
            L.append(("h", "더 올리고 싶다면"))
            for x in deep:
                L.append(("t", x["title"]))
                how(x["todo"], 1)
    if any(x[0].startswith("오래") for x in trend or []):
        L += [("h", "오래 칠수록 정확도가 떨어져요"), ("p", "1~2시간 치면 쉬어 주세요.")]
    kl = key_lines(rep, cfg)
    if kl:
        L += [("h", "키 입력")] + [("p", x) for x in kl]
    return L + list(habit or [])


def report_text(rep, adv, cfg=None, trend=None, title="이 곡", habit=None):
    """[숫자까지 자세히 보기]에 보여줄 글: [(스타일, 글)]  스타일 = h(제목) t(소제목) p(본문) k(항목 이름) dim(작게) mono(표), src(출처: 본문엔 안 보이고 [근거 자료 보기]에만)"""
    L = []
    if not rep:
        return [("h", "분석할 곡이 없어요"),
                ("p", "곡을 끝까지 친 뒤(노트 30개 이상)에 다시 눌러 주세요. 기록 보기 창에서는 고른 곡을 분석해요.")]
    if read_note(rep):
        return [("h", "%s · %s" % (title, rep["mode"])), ("p", read_note(rep))] + list(habit or [])
    a = rep["all"]
    mode = rep["mode"]
    L.append(("h", "오답노트 · %s · %s · %d노트 · %s" % (title, mode, rep["n"], mmss(rep["dur"] * 1000))))
    g = rep.get("game")
    gt = (" · 게임 결과 100%%아님 %d, BREAK %d" % _game_nb(g)) if g else ""
    L.append(("p", "평균 %s ms · 흔들림 ±%.1f ms · 100%% 밖 %.1f%%%s" % (fmt(a["mean"]), a["sd"], a["out"] * 100, gt)))
    gd = rep.get("grid") or {}
    if gd.get("bpms"):
        line = "박자: BPM 약 %s · 노트 %.0f%%가 박자 격자에 맞아 패턴을 '몇 분음표'로 나눴어요" % (
            " / ".join(str(b) for b in gd["bpms"]), gd.get("ok", 0) * 100)
        jk = [r for r in gd.get("jack", []) if r[0] != "기타"][:2]
        if jk:
            line += " · 연타는 " + ", ".join("%s %d개(간격 %.0f ms)" % r for r in jk)
        if rep.get("rescued"):
            line += " · 확신도가 낮던 노트 %d개를 키 누름으로 확인해 살림" % rep["rescued"]
        L.append(("dim", line + "."))
    L.append(("dim", "평균 = 치우침(+ = 빨리, - = 늦게), 흔들림 = 일관성. 시간은 첫 노트부터 잰 곡 안 위치예요."))

    secs = []
    try:
        secs = loss_sections(rep)
    except Exception:
        pass
    fixes = [x for x in adv if x["kind"] == "fix"]
    deeps = [x for x in adv if x["kind"] == "deep"]
    w_, hw_ = rep["win"], rep["win"] / 2.0
    L.append(("h", "이번 곡 오답 (100%% 밖 ±%.1f ms로 나간 노트를 만든 버릇, 손해 큰 순서)" % w_))
    win_ = float(rep["win"])
    outs = [x for x in rep.get("notes") or [] if x["e"] is not None and abs(x.get("er", x["e"])) > win_]
    if not fixes:
        if outs:
            nm_ = sum(1 for x in rep["notes"] if x["e"] is None) if miss_trust(rep) is not False else 0
            L.append(("p", "100%% 밖으로 나간 노트 %d개%s 한곳에 몰렸다고 볼 만큼은 아니에요. "
                           "아래에 적은 위치를 리플레이로 확인해 보세요." % (len(outs), "와 놓친 노트 %d개가" % nm_ if nm_ else "가")))
        else:
            L.append(("p", "100%% 밖으로 나간 노트가 없어요.%s" % (" 아래 심화에서 더 엄한 판정 기준의 버릇을 보세요." if deeps else "")))
    if len(fixes) > 1 and outs:
        L.append(("dim", "같은 노트가 여러 오답에 겹쳐 세어질 수 있어요. 이 곡에서 100%% 밖으로 나간 노트는 모두 %d개예요." % len(outs)))
    for i, x in enumerate(fixes):
        L.append(("t", "오답 %d. %s" % (i + 1, x["title"])))
        wh = x["where"] + (("  —  " + ", ".join(x["spans"])) if x["spans"] else "")
        L.append(("k", "어디서", wh))
        hurt = (["놓친 노트 약 %.0f개" % x["lost"]] if x.get("lost", 0) >= 0.5 else []) \
            + (["100%% 밖으로 나간 노트 약 %.0f개" % x["cost"][0]] if x.get("cost") and x["cost"][0] >= 0.5 else [])
        if hurt:
            L.append(("k", "판정 손해", "이 버릇 때문에 %s (곡의 나머지 노트와 같은 비율이었다면 없었을 것)" % ", ".join(hurt)))
        L.append(("k", "무엇이 틀렸나", x["wrong"]))
        if x["lack"]:
            L.append(("k", "부족한 점", x["lack"]))
        for j, d in enumerate(x["todo"]):
            L.append(("k", "이렇게 고치기" if j == 0 else "", "%d) %s" % (j + 1, d)))
        if x["goal"]:
            L.append(("k", "다음 목표", x["goal"]))
        if x["src"]:
            L.append(("src", x["title"], x["src"]))
    try:
        L.extend(_section_lines(rep, secs))
    except Exception:
        pass
    if outs:
        got = set()
        for x in fixes:
            got.update(round(t, 1) for t in x.get("_outs") or ())
            tg = _item_tag(x["id"])
            if tg:
                got.update(round(y["t"], 1) for y in outs if tg in y["tags"])
        sp = [(s_["t0"], s_["t1"]) for s_ in secs]
        rest = [x for x in outs if round(x["t"], 1) not in got and not any(a_ <= x["t"] <= b_ for a_, b_ in sp)]
        if rest:
            L.append(("t", "흩어진 튄 노트 %d개 (위 구간·오답에 안 들어간 100%% 밖 노트 전부, 시간 순서)" % len(rest)))
            L.append(("p", " · ".join("%s %s %s %s" % (mmss(x["t"]), lane_label(rep["mode"], x["ch"], cfg) if cfg else x["ch"],
                                                      _note_pat(x)[0], fmt(x["er"])) for x in sorted(rest, key=lambda x: x["t"]))))
            far = [x for x in rest if abs(x["er"]) > win_ * (1 + 0.4 * 10)]
            if far:
                L.append(("dim", "이 중 %d개는 BREAK 범위 밖이라, 노트를 잘못 본 게 아니면 디맥냥이가 키 누름을 다른 노트와 짝지었을 수 있어요." % len(far)))
    if miss_trust(rep) is not False:
        mt = {_item_tag(x["id"]) for x in fixes if x.get("lost")} - {None}
        ml = [x for x in rep.get("notes") or [] if x["e"] is None and not (x["tags"] & mt)
              and not any(s_["t0"] <= x["t"] <= s_["t1"] for s_ in secs)]
        if ml:
            L.append(("t", "그 밖에 놓친 노트 %d개 (위 구간·오답에 안 들어간 것, 시간 순서)" % len(ml)))
            L.append(("p", " · ".join("%s %s %s" % (mmss(x["t"]), lane_label(rep["mode"], x["ch"], cfg) if cfg else x["ch"], _note_pat(x)[0])
                                      for x in sorted(ml, key=lambda x: x["t"])[:40]) + (" …" if len(ml) > 40 else "")))
    dz = [x for x in deeps if (x.get("cost") or (0, 0))[1] >= TIER_DEEP]
    dsmall = [x for x in deeps if x not in dz]
    if dz or dsmall:
        L.append(("h", "심화 (지금 판정 100%%엔 들어오지만 한 단계 엄한 판정 ±%.1f ms였다면 나갔을 버릇)" % hw_))
        L.append(("dim", "하드·맥스 판정을 노리거나 정확도를 더 올릴 때 보세요. 지금 점수엔 거의 영향이 없어요."))
    for x in dz[:6]:
        L.append(("t", "심화. %s" % x["title"]))
        wh = x["where"] + (("  —  " + ", ".join(x["spans"])) if x["spans"] else "")
        L.append(("k", "어디서", wh))
        L.append(("k", "판정 손해", "지금 판정에선 약 %.0f개, ±%.1f ms였다면 약 %.0f개 더 나감"
                  % (max(0.0, x["cost"][0]), hw_, x["cost"][1])))
        L.append(("k", "무엇이 틀렸나", x["wrong"]))
        if x["todo"]:
            L.append(("k", "이렇게 고치기", "1) " + x["todo"][0]))
    rest_ = dz[6:] + dsmall
    if rest_:
        L.append(("dim", "그 밖에 작은 버릇 %d개 (엄한 판정에서도 손해가 거의 없음): %s"
                  % (len(rest_), ", ".join(x["title"] for x in rest_))))
    for x in [x for x in adv if x["kind"] == "info"]:
        L.append(("t", "참고: " + x["title"]))
        L.append(("p", x["wrong"] + " " + " ".join(x["todo"])))
    kl = key_lines(rep, cfg)
    if kl:
        L += [("h", "키 입력")] + [("p", x) for x in kl]
    goods = [x for x in adv if x["kind"] == "good"]
    if goods:
        L.append(("h", "잘하고 있는 점"))
        for x in goods:
            L.append(("p", "✓ %s — %s" % (x["title"], x["wrong"])))
    if trend:
        L.append(("h", "최근 기록 흐름"))
        for t, d, c in trend:
            L.append(("t", t))
            L.append(("p", d))
            L.append(("dim", c))
    L.append(("h", "패턴별 판정 (이 곡의 나머지 노트와 비교)"))
    L.append(("row", ("패턴", "노트", "평균", "흔들림", "나머지와 차이", "놓침")))
    for t in TAG_ORDER:
        s = rep["tags"][t]
        if s["n_all"] < 5:
            continue
        L.append(("row", (TAG_NAME[t], str(s["n_all"]), fmt(s["mean"]), "±%.1f" % s["sd"], fmt(s["d"]) if s["n"] >= MIN_N else "적음", str(s["miss"]))))
    L.append(("h", "손·레인별"))
    L.append(("row", ("구분", "노트", "평균", "흔들림", "", "놓침")))
    for hd, s in rep["hands"].items():
        L.append(("row", (hd, str(s["n_all"]), fmt(s["mean"]), "±%.1f" % s["sd"], "", str(s["miss"]))))
    for ch, s in rep["lanes"].items():
        L.append(("row", (lane_label(mode, ch, cfg), str(s["n_all"]), fmt(s["mean"]), "±%.1f" % s["sd"], "",
                          str(s["miss"]))))
    C = rep["chord"]
    if C["n"]:
        L.append(("dim", "동치 %d번 (띄엄띄엄 나온 것까지): 누른 시각 차이 중앙값 %.1f ms (손가락이 서로 따로 흔들릴 때 예상 %.1f ms)."
                  % (C["n"], C["spread"], C["expect"])))
    dwi = rep.get("dwell") or {}
    if dwi.get("med") is not None:
        L.append(("dim", "키를 누르고 있던 시간 중앙값 %.0f ms%s." % (
            dwi["med"], (" · 같은 레인 다음 노트가 빨리 오는 곳에서는 간격의 %.0f%%, 절반 넘게 누른 경우 %.0f%%"
                         % (dwi["fast_ratio_med"] * 100, (dwi["long_frac"] or 0) * 100))
            if dwi.get("fast_ratio_med") is not None else "")))
    L.append(("h", "읽는 법과 한계"))
    L.append(("dim", "패턴은 기록된 노트 도달로 채보를 다시 만들어 나눈 것이라 실제 채보 이름과 조금 다를 수 있어요. "
                     "노트 20개 미만인 패턴은 비교하지 않고, 우연으로 보기 어려운 차이(약 99%)만 오답으로 적어요. "
                     "'어디서' 옆 괄호의 수는 그곳에서 놓치거나 크게 벗어난 노트 수예요. "
                     "'부족한 점'은 데이터로 확인한 게 아니라 공략·연구에서 흔한 원인이에요. 롱노트 끝(뗄 때) 판정은 재지 않아요. "
                     "게임 결과보다 디맥냥이 놓침이 많으면 놓침 관련 오답은 빼요."))
    return L + list(habit or [])


def tips_text():
    """[리듬게임 팁 펼치기]: 곡과 상관없는 팁"""
    L = [("h", "리듬게임 팁 (곡과 상관없이 늘 지키면 좋은 것)")]
    from .edition import is_clean
    for t, d, s in GENERAL_TIPS:
        if is_clean() and t == "인디케이터는 가끔 끄고 쳐 보세요":      # 클린판에는 인디케이터가 없음
            continue
        L += [("t", t), ("p", d), ("src", t, s)]
    return L


def sources_text(lines=()):
    """[근거 자료 보기]: 이 오답노트의 조언마다 쓴 출처 이름, 그 아래 모든 출처의 요점과 주소"""
    L = []
    for h, ls in (("이 오답노트에 쓴 근거", lines), ("리듬게임 팁에 쓴 근거", tips_text())):
        rows = [r for r in ls if r[0] == "src"]
        if rows:
            L.append(("h", h))
        for _, t, ids in rows:
            L += [("t", t), ("dim", " / ".join(SOURCES[x][1] for x in ids if x in SOURCES))]
    L.append(("h", "근거 자료 전체"))
    for k, (desc, name, url) in SOURCES.items():
        L.append(("t", name))
        L.append(("p", desc))
        L.append(("dim", url))
    return L


# ------------------------------------------------------------------ 세션·기록에서 바로 쓰는 입구
def from_session(ses, start=None, end=None):
    """측정 세션의 마지막 곡 보고서 → (보고서, 곡 시작 시각)"""
    m = ses.active_mode()
    g = ses._last_song_hits()
    if g is None or len(g[2]) < 30 or ses.is_bad(g):
        return None, None
    start, end, hs = g
    # 재시작(리트)으로 앞부분이 버려진 곡: 결과 화면에서 게임 노트 수에 맞춰 자른 시작(song_end)을 따른다
    se = getattr(ses, "song_end", None)
    if se is not None and abs(float(se[1]) - end) <= 1.0 and float(se[0]) > start:
        start = float(se[0])
        hs = [h for h in hs if h[0] >= start]
        if len(hs) < 30:
            return None, None
    m = hs[0][1] or m
    if m is None:
        return None, None
    lanes = LANES_OF.get(m, 6)
    raw = ses.raw[-150000:]           # 측정 스레드가 계속 덧붙이므로 복사본으로 (곡 하나는 보통 3만 줄 안쪽)
    low = []
    arrs, keys, vch = collect(raw, start, end, lanes, live=True, low=low)
    # 기록(raw)의 도달 시각은 잡은 그대로라, 측정 세션처럼 레인별 도달 치우침을 고쳐 짝(hits)과 맞춘다
    ao = getattr(ses, "_aoff", None)
    if ao is not None:
        arrs = [(t + ao(lanes, c), c) + tuple(r_) for t, c, *r_ in arrs]
        low = [(t + ao(lanes, c), c) + tuple(r_) for t, c, *r_ in low]
    hits = {(str(h[2]), round(h[0], 2)): h[3] for h in hs if h[1] == m}
    arrs = [x for x in arrs if start - 1500 <= x[0] <= end + 500]
    low = [x for x in low if start - 1500 <= x[0] <= end + 500]
    arrs, hits, nres = clean_chart(arrs, low, keys, hits, ses.cfg, m, TRACK_VER, ses._center())
    # 그 판을 친 때의 판정 종류와 판정 타이밍으로 (래더 하드 판이 끝나면 설정은 되돌아가고, 나중에 설정을 바꿀 수도 있음)
    rt, js, win = getattr(ses, "_last_result_t", None), float(ses.cfg.get("judge_setting_ms", 0)), None
    r = ses.results[-1] if ses.results and rt is not None and end <= rt <= end + 120000.0 else None
    if r is not None and r.get("mode") == m and r.get("start") is not None and start - 3000.0 <= r["start"] <= end:
        js, win = float(r.get("js", js)), float(ses._rec_win(r))
    rep = analyze(arrs, hits, keys, vch, ses.cfg, m, js + float(ses.cfg.get("calib_ms", 0.0)), win=win)
    if rep is not None:
        rep["rescued"] = nres
        rep["own_win"] = win is not None
        if rt is not None and end <= rt <= end + 120000.0 and ses.results:
            rep["game"] = ses.results[-1].get("game")
    return rep, start


def from_song(sg, cfg):
    """기록 보기([기록 불러오기])의 곡 하나 보고서"""
    arrs = sg.get("arrs") or []
    if not arrs:
        return None
    hits = {(str(h[2]), round(h[0], 2)): h[3] for h in sg["hits"]}
    js_c = float(sg.get("js", 0.0)) + float(sg.get("calib", 0.0))
    arrs, hits, nres = clean_chart(arrs, sg.get("arrs_low") or [], sg.get("keys") or [], hits, cfg, sg["mode"],
                                   int(sg.get("track_ver", 1)), center=-js_c)
    rep = analyze(arrs, hits, sg.get("keys") or [], sg.get("vchg") or [], cfg, sg["mode"], js_c)
    if rep is not None:
        rep["game"] = sg.get("result")
        rep["rescued"] = nres
    return rep
