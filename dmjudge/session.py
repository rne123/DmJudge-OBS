"""측정 세션: 키 입력·도달 이벤트를 받아 모드별로 매칭하고 통계를 만든다 (플랫폼 독립)."""
from __future__ import annotations

import csv
import json
import threading
import time
from collections import defaultdict, deque

import numpy as np

from .result_ocr import summary as _rsum
from .analysis import Matcher, summarize, histogram, fit_zero, judge_ll, judge_probs, judge_score, score_from_counts, signed
from .autocenter import AutoCenter
from .config import MODES, mode_channels, load_json, save_json, log_error, FILE_MSGS

LANES_OF = {"4B": 4, "5B": 5, "6B": 6, "8B": 6}


GAME_MODES = ["프리스타일", "래더", "버서스 매치", "미션"]


def split_songs(hits, gap=6000.0):
    """짝지어진 기록(t, mode, ch, e, conf)을 시간순으로 놓고 gap ms 넘게 끊긴 곳에서 곡을 나눔 (신뢰도 무관)"""
    hs = sorted(hits, key=lambda h: h[0])
    groups, cur = [], []
    for h in hs:
        if cur and h[0] - cur[-1][0] > gap:
            groups.append(cur)
            cur = []
        cur.append(h)
    if cur:
        groups.append(cur)
    return groups


def last_group(hits, gap=6000.0):
    """split_songs(hits, gap)의 마지막 묶음과 같은 값 (없으면 None).
    한 자리에서 오래 치면 기록이 수만 개라, 전부 줄 세우지 않고 뒤에서부터 마지막 끊긴 곳까지만 본다"""
    lo = None                                    # 지금까지 본 뒤쪽 기록에서 가장 이른 시각
    for i in range(len(hits) - 1, -1, -1):
        t = hits[i][0]
        if lo is not None and lo - t > gap:
            if lo - max([h[0] for h in hits[:i + 1]]) > gap:      # 앞쪽이 정말 다 그보다 앞인지
                hits = hits[i + 1:]
            break                                # 순서가 크게 섞여 있으면 예전처럼 전부 봄
        if lo is None or t < lo:
            lo = t
    g = split_songs(hits, gap)
    return g[-1] if g else None


REST_MAX = 15000.0      # 곡 중간에 쉬는 구간으로 볼 수 있는 가장 긴 빈틈 (in_song과 같은 값)
PAUSE_MAX = 600000.0    # 게임 결과를 읽은 판에서 일시정지로 볼 수 있는 가장 긴 빈틈


def _same_song(a, b, marks, gap=6000.0, res=None):
    """gap 넘게 끊긴 앞 묶음 a와 뒤 묶음 b가 한 곡인가 (Dreamscape: 곡 중간에 6.6초 쉼).
    노트가 끊긴 것만으로는 곡 끝인지 쉬는 구간인지 모르므로, 그 사이에 곡이 끝나거나 시작된 표시(marks: 판정선 사라짐·
    다시 나타남·결과 화면)가 없고 채보가 처음부터 다시 나오지도 않았을 때만 한 곡으로 본다.
    res: 이 판의 게임 결과를 읽었을 때 결과 화면을 본 시각들. 일시정지해도 판정선이 사라졌다 다시 나타나므로, 그때는 사이에
    다른 결과 화면이 없었는지만 본다 (다른 곡이면 붙였을 때 게임 합계에서 멀어져 _join이 거부함)"""
    x, y = a[-1][0], b[0][0]
    if res is not None:
        marks = res
    if y - x > (REST_MAX if res is None else PAUSE_MAX) or a[-1][1] != b[0][1] or len(a) < 30 or any(x - 500.0 < m < y + 3000.0 for m in marks):
        return False
    A, Q = [(h[0], h[2]) for h in a], _chords([(h[0], h[2]) for h in b[:80]])
    for i in range(len(A)):                      # 앞 묶음 안의 시작 자리마다 (재시작을 여러 번 했을 수 있음)
        if i == 0 or A[i][0] - A[i - 1][0] > RESTART_GAP:
            P = _chords(A[i:i + 80])
            n = min(len(P), len(Q), 16)
            if n >= 8 and _same_begin(P, Q, n, 0.8, True):
                return False
    return True


def _join(a, b, tot, seen=None):
    """앞 묶음 a를 b에 붙인 것, 안 붙이면 None. 게임 결과의 노트 합계는 거부권만: 붙여서 합계에서 더 멀어지면 붙이지 않음.
    a 안에서 채보가 처음부터 다시 나왔으면(재시작) 버린 판을 뺀 것과도 견줘 합계에 더 가까운 쪽을 붙인다.
    seen(처음, 끝): 그 사이 화면에 나온 노트 수. 키와 맞은 수로만 보면, 많이 놓친 판 앞에 치다 나간 다른 곡이 붙어 버린다"""
    if tot <= 0:
        return a + b
    A, nb = [h for h in a if h[4] >= 1.0], sum(1 for h in b if h[4] >= 1.0)
    st, tight = 0, float("inf")
    for i in range(1, len(A)):
        if A[i][0] - A[i - 1][0] > RESTART_GAP:
            P, Q = (_chords([(h[0], h[2]) for h in x[:80]]) for x in (A[st:i], A[i:]))
            n = min(len(P), len(Q), 16)
            if n >= 8 and _same_begin(P, Q, n, 0.8, True):
                st = i
    na = lambda i: len(A) - i
    if seen is not None:
        nb = max(nb, seen(b[0][0] - 2000.0, b[-1][0] + 500.0))
        if nb >= 0.95 * tot:                     # 뒤 묶음만으로 거의 한 곡: 붙여서 합계에 딱 맞을 때만 (첫머리 뒤에 길게 쉬는 곡)
            tight = 0.005 * tot
        na = lambda i: max(len(A) - i, seen(A[i][0] - 500.0, A[-1][0] + 500.0)) if i < len(A) else 0
    off, i = min((abs(na(i) + nb - tot), i) for i in {0, st})
    return None if off >= abs(nb - tot) or off > tight else (a if i == 0 else [h for h in a if h[0] >= A[i][0]]) + b


def last_song(hits, marks, gap=6000.0, tot=0, res=(), seen=None):
    """마지막 곡의 기록: 마지막 묶음에, 쉬는 구간으로 끊겼을 뿐인 앞 묶음들을 붙임"""
    g = last_group(hits, gap)
    while g:
        t0 = g[0][0]
        if not any(t0 - (PAUSE_MAX if tot > 0 else REST_MAX) <= h[0] < t0 for h in hits):
            break
        a = last_group([h for h in hits if h[0] < t0], gap)
        j = _join(a, g, tot, seen) if a and _same_song(a, g, marks, gap, res if tot > 0 else None) else None
        if j is None:
            break
        g = j
    return g


def _newest(s, n):
    """노트 번호 묶음에서 가장 최근(번호가 큰) n개만. 집합은 순서가 없어서 list(s)[-n:]는 방금 넣은 것을 버리기도 했다"""
    return set(sorted(s, key=lambda k: int(k) if str(k).isdigit() else 0)[-n:])


class Session:
    _pc = staticmethod(lambda: time.perf_counter())      # 지금 시각(초). 저장한 기록을 다시 읽을 때만 가짜 시계 (replay_raw)

    def __init__(self, cfg):
        self.record_msgs = []
        self.cfg = cfg
        if "calib_common" not in cfg:          # 버튼별 영점 따로 쓰기 전의 값 = 공통 영점
            cfg["calib_common"] = float(cfg.get("calib_ms", 0.0))
        self.rebuild()

    # ------------------------------------------------------------ 구성
    def update_keymap(self):
        """키 설정만 바뀐 경우: 기록은 유지하고 키→레인 표만 다시 만든다"""
        self._make_keymap()
        self.key_fixes, self.key_miss = [], []      # 키를 바꿨으니 지난 곡의 키 확인 알림은 지움

    def _make_keymap(self):
        self.key_to_ch = {}
        for m in self.candidates:
            d = {}
            for ch, keys in self.cfg["modes"][m]["keymap"].items():
                for k in ([keys] if isinstance(keys, str) else keys):
                    d[k] = ch
            self.key_to_ch[m] = d
        self._game_keys = self._all_game_keys()

    def _all_game_keys(self):
        """모든 모드의 키 설정에 들어 있는 키 (게임에 쓰는 키). 이 밖의 키 입력은 기록하지 않는다."""
        ks = set()
        for mc in self.cfg.get("modes", {}).values():
            for keys in mc.get("keymap", {}).values():
                ks.update([keys] if isinstance(keys, str) else keys)
        return ks

    old_track = False          # 인식 세대 1의 기록을 다시 읽는 중 (replay_raw)
    autosave = False           # 본체에서만 켬 (저장한 기록을 다시 읽을 때 파일이 생기지 않게)
    live = False               # 본체에서만 켬: 버튼을 직접 골랐어도 내려오는 노트로 확인함 (저장한 기록은 적힌 버튼 그대로)
    unsure = False             # 이번 곡의 버튼을 노트로 확인하지 못함 (짐작인 채로 분석 중)
    game_button = None         # 방금 결과 화면에 적혀 있던 버튼 (save_record가 씀)
    why_none = None            # 결과는 읽었는데 통계에 못 넣은 까닭 (상태 줄에 띄움)
    relearn = False            # 배운 기어 자리를 버리라고 캡처에 알릴 것
    button_msg = None          # 게임 결과 화면의 버튼과 달랐을 때 알릴 글

    def rebuild(self):
        self._t_sure = {}
        self._ev68 = []                          # 이 곡의 6B·8B 증거 [(노트 시각, "T"|"S")] (tick)
        self._i68 = {}                           # 증거를 어디까지 봤는지
        if self.autosave and self.cfg.get("record_save") and getattr(self, "matchers", None):
            self.check_unread(self._pc() * 1000.0, close=True)      # 버튼을 바꾸거나 초기화하면 기록이 지워지므로 먼저 저장
        cfg = self.cfg
        self.auto = bool(cfg.get("auto_mode")) or self.live
        # 자동 판별(v0.6.2)이면 곡 초반엔 모든 모드로 받다가 레인 수가 정해지면 그 모드만 남김. 아니면 고른 모드 하나
        self.candidates = list(MODES) if self.auto else [cfg.get("mode") if cfg.get("mode") in MODES else MODES[0]]
        self.lanes_guess = None
        self.seg_trigger = False
        self._make_keymap()
        self.matchers = {m: self._new_matcher() for m in self.candidates}
        self.past = []              # 지난 곡들의 확정 기록: (t, mode, ch, e, conf)
        # 출력 타이밍을 바꾼 시각들: 귀판정에서는 노트마다 '친 당시 출력값'이 다르므로 추천 계산 때 맞춰 준다
        self.out_hist = [(-1e18, int(cfg.get("output_setting_ms", 0)))]
        self.past_missed = defaultdict(int)
        self.seg_start = 0.0
        self.vchg = []             # 변속 감지 [(t, lanes, 이전 속도, 새 속도)]
        self._suspect = set()      # 즉시값과 확정값이 크게 달라 믿지 않는 노트 id
        self.arr_log = []          # 그래프(밀도)용 노트 도달 [(t, lanes)]
        self._coach_lock = threading.Lock()      # 오답노트는 한 번에 하나만 계산
        self._coach_memo = None                  # 마지막으로 만든 오답노트 (_coach_key, 결과)
        self.song_end = None       # 결과 화면으로 끝난 곡의 끝 시각 (그래프는 이 곡을 보여줌)
        self.song_t0 = -1e18       # 지금 곡의 시작 경계 (도달이 4초 넘게 끊겼다가 다시 나온 때 기준)
        self._last_arr = None
        self.chatter = defaultdict(int)
        self._last_up = {}
        self.paused = False
        self.flashes = []          # (kind, 시각, 영점 기준 오차 ms, 'L'/'R' 띄울 쪽)
        self._ev_idx = {}
        self.pred = {}             # lanes → {nid: (ch, 예상 도달 시각)}
        self.pred_ok = {}          # lanes → 예상이 믿을 만한(스크롤을 실제로 보고 있는 중) 노트 번호
        self._inst_flash = {}      # nid → 누르는 순간 띄운 글자 (확정값이 범위 안이면 지움)
        self._last_kid = {}        # (모드, 채널) → 마지막으로 누른 키 (5B 가운데 레인이 어느 손인지)
        self._inst_rel = {}        # nid → 누르는 순간 예상이 '믿을 만한' 것이었는지
        self.dump_requests = []    # 화면 저장 요청 (도달 시각) → 캡처 프로세스로
        self._diag_pend = []       # 8B 진단: [(확인할 시각, 종류, 채널, 시각)]
        self._diag_last = -1e18
        self._diag_prs = defaultdict(lambda: deque(maxlen=12))    # 채널 → 최근 누른 시각
        self._diag_side = defaultdict(lambda: deque(maxlen=12))   # TL/TR → 최근 도달 시각
        self._hit_idx = {}
        self._long_nids = set()
        self.last_instant_t = None
        # 게임 FAST/SLOW 글자 ↔ 분석기 기록 비교 (어긋나면 보정 추천)
        self.fs_events = []        # (kind, 시각) 아직 연결 전
        self.text_links = {}       # (ch, 누른 시각) → "fast"/"slow"
        self.long_ch = {}          # 채널 → 지금 누르고 있는 게 롱노트인지
        self.long_ups = []         # 롱노트를 뗀 시각 (뗄 때 뜨는 LATE는 판단에서 제외)
        self.suggest = None        # (추천 보정값, 어긋난 FAST 수, 어긋난 SLOW 수)
        self.lat = []              # 키 입력 → 인디케이터 표시까지 (ms)
        self.instant = {}          # nid → 키를 누른 순간 예상 도달 기준으로 계산한 기록 (인디케이터용)
        self.disp = []             # 인디케이터에 찍을 입력 목록 (누른 순서) → _disp_* 참고
        self.disp_rev = getattr(self, "disp_rev", 0) + 1   # 찍을 것이 바뀔 때마다 +1 (안 바뀌었으면 다시 계산하지 않음)
        self._inst_swap = {}       # nid → 8B 사이드↔트리거를 바꿔 짝지은 누르는 순간 기록 (확정 때만 씀)
        self._inst_clean = 0.0
        self._disp_new = set()
        self._flashed = set()
        self.autoc = AutoCenter()  # 자동 중점 (켰을 때만 모음)
        self._garr = []            # '곡 끝' 상태라 캡처가 버린 확실한 도달 [(t, lanes, ch, conf, is_long, nid)]
        self._gkeys = deque(maxlen=256)   # 최근 누른 게임 키 (t, kid) — 버린 도달과 맞춰 곡 시작을 알아냄
        self._reopen_t = -1e18     # 키 입력으로 곡 시작을 알아낸 시각
        if not hasattr(self, "raw"):
            self._others = deque(maxlen=5000)      # 게임 키가 아닌 키가 눌린 때
            self.raw = []          # 진단용 원본 기록 (초기화해도 유지, [CSV 저장] 때 _raw.csv로)
        if not hasattr(self, "results"):
            self.results = load_results()   # 결과 화면으로 모은 곡들 (파일에 저장, 영점 추천용)
            self.zero = None
            self.zero_btn = {}
            self._zero_dismissed = -1.0
            self.update_zero()
        if not hasattr(self, "last_song"):
            self.last_song = None  # 마지막으로 끝난 곡의 화면 기준 오차 (게임 결과 보정용)

    def reset(self):
        self.rebuild()
        self.log("reset")

    def log(self, *ev):
        """진단용 원본 기록 (최근 40만 개까지)"""
        self.raw.append((round(self._pc() * 1000.0, 2),) + ev)
        if len(self.raw) > 400000:
            del self.raw[:100000]

    # ------------------------------------------------------------ 이벤트
    def on_quit_key(self, kid, t):
        """게임에서 F5(다시 시작)·Esc(멈춤)를 누름. 이것만으로 판을 버리지 않는다: Esc는 이어 칠 수도 있고 결과 화면에서도 누름 (on_songend가 봄)"""
        if kid not in self._game_keys:
            self._quit_t = t
            if kid == "3F":
                self._f5_t = t

    def _after_f5(self, hs):
        """F5로 버린 판의 노트를 뺀다 (누른 뒤 1초는 화면이 어두워지는 동안). 다시 치기 시작하기 전에는 그대로 보여 준다"""
        k = getattr(self, "_f5_t", None)
        if k is None or not hs or hs[-1][0] <= k + 1000.0:
            return hs
        return [h for h in hs if h[0] > k + 1000.0]

    def on_key(self, kid, is_down, t):
        if kid not in self._game_keys:
            if is_down:                          # 무슨 키인지는 남기지 않고 눌린 때만: 키 설정이 다른지, 입력이 아예 막혔는지 가르는 데 씀
                self._others.append(t)
            return      # 게임 키가 아니면 기록도 처리도 하지 않음 (채팅·비밀번호 등 다른 입력이 _raw.csv에 남지 않게)
        self.log("key", kid, int(bool(is_down)), round(t, 2))
        if self.paused:
            return
        if is_down:
            self._no_key = 0
            self._gkeys.append((t, kid))
            self._blind_key(t)
        if is_down:
            for m_, d_ in self.key_to_ch.items():
                ch_ = d_.get(kid)
                if ch_ is not None:
                    self._last_kid[(m_, ch_)] = kid
        if is_down:
            lu = self._last_up.get(kid)
            if lu is not None and t - lu < float(self.cfg.get("chatter_ms", 25)):
                self.chatter[kid] += 1
        else:
            self._last_up[kid] = t
        for m, mt in self.matchers.items():
            mt.on_key(kid, is_down, t, self.key_to_ch[m].get(kid))
        if is_down:
            self._instant(kid, t)
            self._diag_key(kid, t)
        else:
            m = self.active_mode()
            ch = self.key_to_ch[m].get(kid) if m else None
            if ch is not None and self.long_ch.pop(ch, False):
                self.long_ups.append(t)
                if len(self.long_ups) > 50:
                    self.long_ups = self.long_ups[-50:]

    # 예전 기록(인식 세대 3 앞, 정교한 캡처 없이 친 것)을 다시 볼 때만 쓰는 레인 보정 (ms, 도달 시각에 더함).
    # 그때는 트리거·사이드 노트의 두께를 잘못 재서 시각이 치우쳤음. 지금은 tracker가 두께를 제대로 재므로 더하지 않음.
    # 다른 스킨에서 직접 고치고 싶으면 config.json "arr_offsets"에 같은 모양으로 적으면 됨
    OLD_OFFSETS = {"8B": {"TL": 4.7, "TR": 4.7}, "5B": {"SL": -3.0, "SR": -3.0}, "6B": {"SL": -1.9, "SR": -1.9}}
    old_offsets = None

    def _aoff(self, lanes, ch):
        tab = self.cfg.get("arr_offsets")
        if tab is None:
            tab = self.old_offsets
        if not tab or ch.startswith("L"):
            return 0.0
        if lanes == 6:
            m = "8B" if ch.startswith("T") else (self.active_mode() if self.active_mode() in ("6B", "8B")
                                                 else self.cfg.get("mode"))
        else:
            m = {4: "4B", 5: "5B"}.get(lanes)
        try:
            return float((tab.get(m) or {}).get(ch, 0.0))
        except (TypeError, ValueError, AttributeError):
            return 0.0

    def on_pred(self, lanes, items):
        self.pred[lanes] = {it[0]: (it[1], it[2] + self._aoff(lanes, it[1])) for it in items}
        self.pred_ok[lanes] = {it[0] for it in items if len(it) > 4 and it[4]}
        for it in items:
            if len(it) > 3 and it[3]:
                self._long_nids.add(it[0])
        if len(self._long_nids) > 3000:
            self._long_nids = _newest(self._long_nids, 1000)

    def on_fstext(self, kind, t):
        self.log("text", kind, round(t, 2))
        self.fs_events.append((kind, t))
        self._fs_t = max(self._fs_t, t)

    FS_LOST = 8                         # 게임이 글자를 띄웠을 노트가 이만큼 이어졌는데 글자가 하나도 안 보이면 자리를 다시 찾음
    _fs_t = -1e18                       # 글자를 마지막으로 읽은 때, 또는 다시 찾게 한 때

    def text_lost(self, now):
        """저장해 둔 자리에서 게임 글자가 안 보이는가 (게임 설정에서 글자를 옮겼을 때, 12-30). 1초마다 불리므로 끝부분만 봄"""
        mt = self.matchers.get(self.active_mode())
        if mt is None:
            return False
        a, w = float(self.cfg.get("judge_setting_ms", 0)) + float(self.cfg.get("calib_ms", 0.0)), self.fs_range()
        t0 = max(self._fs_t, self.seg_start)
        if sum(1 for h in mt.hits[-200:] if h[0] > t0 and h[3] >= 1.0 and abs(h[2] + a) > w) < self.FS_LOST:
            return False
        self._fs_t = now
        return True

    def _link_fstext(self, now):
        """게임이 FAST/SLOW 글자를 띄운 순간 → 그 직전에 누른 노트와 연결 (롱노트를 뗄 때 뜬 글자는 제외)"""
        if not self.fs_events:
            return
        keep, hits = [], None
        c = self._center()
        for kind, te in self.fs_events:
            if now - te < 150:
                keep.append((kind, te))
                continue
            if any(te - 100 <= u <= te + 10 for u in self.long_ups):
                continue                            # 롱노트 뗄 때의 판정일 수 있음
            if hits is None:
                m = self.active_mode()               # 0.1초 앞까지만 보므로 끝부분만 (기록 전체를 만들면 오래 칠수록 무거워짐)
                mt = self.matchers.get(m)
                hits = self.past[-300:]
                if mt is not None:
                    fin = self._final_nids(mt)
                    hits = sorted(hits + [(h[0], m, h[1], h[2], h[3]) for h in mt.hits[-300:] if h[0] >= self.seg_start]
                                  + [v[:5] for k, v in self.instant.items() if k not in fin and v[1] == m], key=lambda h: h[0])
            best, bj = None, None
            for h in reversed(hits):
                tp = h[0] + h[3]
                if tp < te - 90:
                    break
                if tp > te + 10 or h[4] < 1.0:
                    continue
                j = tp - (h[0] + c)
                if bj is None or (j > bj if kind == "slow" else j < bj):
                    best, bj = h, j
            if best is not None:
                self.text_links[(best[2], round(best[0] + best[3], 1))] = kind
        self.fs_events = keep


    def apply_suggestion(self):
        if self.suggest is not None:
            self.log_zero(self.cfg.get("calib_ms", 0.0), self.suggest[0], "추천 알림")
            self.set_calib(self.suggest[0])
            sg = self.suggest
            if len(sg) == 4 and (sg[2] - sg[1]) / 2.0 <= self.ZERO_OK_HALF and not (self.zero_for(self.active_mode()) or {}).get("edge"):   # 충분히 좁은 범위로 맞췄으면 '맞춤'
                self.mark_zero_ok()
        self.suggest = None

    def dismiss_suggestion(self):
        self._zero_dismissed = float(self.results[-1].get("ts", 0.0)) if self.results else -1.0      # 이 곡 다음 곡부터 다시 알림
        self.suggest = None

    # ------------------------------------------------------------ 결과 화면 → 곡 기록 → 영점 추천
    def _new_rec(self, m, hits, **kw):
        """results.json에 넣을 곡 기록의 공통 칸. 화면마다 다른 칸(게임 숫자·점수·판정 종류 …)은 kw로"""
        js = float(self.cfg.get("judge_setting_ms", 0))
        rec = {"when": time.strftime("%m-%d %H:%M"), "mode": m, "game": None, "non100": None, "brk": None, "n": len(hits),
               "e0": [round(h[3] + js, 2) for h in hits], "js": js,
               "calib": float(self.cfg.get("calib_ms", 0.0)), "use": True,
               "judge": self.judge_kind(), "fs": self.fs_range(),
               "win": float(self.cfg.get("window_ms", 125.0 / 3.0)),
               "gmode": self.cfg.get("game_mode") or GAME_MODES[0],
               "ch": [str(h[2]) for h in hits],        # 노트별 레인 (키별 차이 확인용)
               # 노트별 게임 글자 (-1 FAST / +1 SLOW / 0 못 봄): 영점 거울 해를 가를 때 방향 정보로 씀
               "lab": [{"fast": -1, "slow": 1}.get(self.text_links.get((h[2], round(h[0] + h[3], 1))), 0)
                       for h in hits],
               "start": hits[0][0] if hits else None,  # 기록 파일과 짝짓기 (친 곡 지우기)
               "ts": time.time(),                      # 영점 조절하기: 누른 뒤에 친 곡만 고를 때 씀
               "env": display_env(self.cfg)}           # 해상도·주사율 (바뀌면 영점 다시 확인 안내)
        rec.update(kw)
        return rec

    def _add_rec(self, rec):
        """곡 기록을 목록에 넣고(최근 120곡) 저장, 영점 추천 다시 계산"""
        self.results.append(rec)
        if len(self.results) > 120:
            self.results = self.results[-120:]
        save_results_later(self.results)
        self.update_zero()

    @staticmethod
    def _rec_win(r):
        """그 곡을 친 판정 종류의 100% 범위 (노멀 = 41.67, 하드·맥스는 그때 범위)"""
        nm = 125.0 / 3.0
        return nm if r.get("judge", "normal") == "normal" else float(r.get("win", r.get("fs", nm)))

    def _by_game(self, b, g):
        """결과 화면에 적힌 버튼 b가 이 판을 분석한 버튼과 다르면 게임을 따름 → 이 판의 노트 기록을 믿어도 되는지.
        6B·8B는 레인이 같아서 양쪽으로 다 받아 두었으므로 그대로 바꿔 끼운다. 레인 수가 달랐으면 노트를 엉뚱한 자리로 본 것이라 못 믿음"""
        m = self._song_mode(g)
        if b is None or m is None or b == m:
            return True
        self.log("button", m, b)
        same = LANES_OF[b] == LANES_OF[m]
        if same and b in self.matchers and g[1] >= self.seg_start and self.lanes_guess == LANES_OF[b]:
            self.seg_trigger, self.cfg["mode"], self._ev68 = b == "8B", b, []
            self._hit_idx[b], self._ev_idx[b] = len(self.matchers[b].hits), len(self.matchers[b].events)     # 지나간 노트라 글자는 띄우지 않음
            self.disp_rev += 1
            self.button_msg = "게임 결과 화면에 %s라고 나와서 이 판을 %s로 저장했어요 (노트로는 %s로 보였어요)." % (b, b, m)
            return True
        self.button_msg = "이 판은 %s인데 %s로 분석돼서 값이 맞지 않아요. 영점 추천과 오답노트에서 뺐어요.%s" % (
            b, m, "" if same else " 영역 보정이 맞는지 확인해 주세요.")
        self.relearn = not same
        return False

    def on_result(self, vals, t, opened=False, button=None):
        """곡이 끝나고 결과 화면 숫자를 읽었을 때: 그 곡 기록과 짝지어 저장. 반환: 저장한 기록 또는 None
        opened: 오픈매치 결과 화면 (숫자는 미션처럼 3개지만 보통 곡)"""
        self.log("result", *vals)
        self.game_button, self.why_none = button, None
        if getattr(self, "_last_result_t", -1e18) > t - 5000.0:
            return None
        self._mark(t)
        self._res_marks = (getattr(self, "_res_marks", []) + [float(t)])[-60:]
        self._song_tot = (t, sum(int(v) for v in vals))
        g = self._play_hits(t, "_res_g")
        m = self._song_mode(g)
        if m is None:
            return None
        self.bad_button = None
        if g is not None and len(g[2]) and not self._by_game(button, g):
            self.bad_button, self._last_result_t = button, t      # 저장은 하되(save_record) 통계에는 안 넣음
            self.bad_songs = (self.bad_songs + [(g[0], g[1])])[-60:]
            return None
        g = self._play_hits(t, "_res_g")
        m = self._song_mode(g)
        if g is None or len(g[2]) < 100:
            self.why_none = self._why_few(sum(int(v) for v in vals), len(g[2]) if g else 0)
            return None
        if self._again("_res_g", g):             # 이미 결과를 받은 판
            return None
        g = self._cut_restart(g, m, sum(int(v) for v in vals))
        hits = self._cut_to_game(g[2], vals)
        if hits is not g[2]:
            g = (hits[0][0] - 1000.0, g[1], hits)
        self._last_result_t = t
        self.song_end = (g[0], g[1])
        mission = len(vals) == 3 and not opened          # 미션 결과 화면 (MAX 100% / 1~90% / BREAK만): 미션은 하드 판정, 게임 모드는 미션
        gm = self.cfg.get("game_mode") or GAME_MODES[0]
        # 일반 결과 화면은 프리스타일(버서스를 고른 경우만 버서스): 설정이 미션·래더로 남아 있어도 화면을 따름
        rec = self._new_rec(m, hits, game=[int(v) for v in vals], non100=int(_rsum(vals)[1]), brk=int(_rsum(vals)[2]),
                            gmode=gm if gm in ("프리스타일", "버서스 매치") else "프리스타일")
        if mission:
            rec["judge"], rec["win"], rec["gmode"], rec["mission"] = "hard", self.hard_win(), "미션", True
        # 분석기가 잡은 노트가 게임 판정 합계보다 10% 넘게 많으면 가짜 노트가 섞인 곡: 영점 추천(개수 맞추기)에서 뺌 (v0.6.2)
        tot_ = sum(int(v) for v in vals)
        if tot_ > 0 and not (0.85 * tot_ <= len(hits) <= 1.10 * tot_):
            rec["use"], rec["excl"] = False, "노트 수 %+d%%" % round(100.0 * (len(hits) / tot_ - 1))
            self.log("excl", len(hits), tot_)
            try:
                rec["why"] = self.why_excl(rec, m, g, vals)
            except Exception:                    # 안내를 못 만들어도 기록은 그대로
                from .config import log_error
                log_error("노트·키 확인")
            if hits and not self.read_ok({"game": vals, "n": len(hits)}):     # 판정 타이밍 추천에서도 뺌: 일부만 읽은 판의 평균은 내 평균이 아님
                self._off = getattr(self, "_off", []) + [(hits[0][0] - 1.0, hits[-1][0] + 1.0)]
        elif self.unsure and button is None:     # 노트로도 게임 글자로도 버튼을 확인하지 못한 판: 틀린 값이 영점에 섞이지 않게
            rec["use"], rec["excl"] = False, "버튼을 확인하지 못함"
        if not mission:
            g_ = self.guess_judge(rec)
            if g_ is not None and g_[0] != rec["judge"]:
                # 설정의 100% 범위로는 게임 결과와 안 맞음 (예: 미션 하드로 맞춰 둔 채 프리스타일 노멀을 침) → 게임 결과 쪽으로 저장
                self.log("jguess", rec["judge"], g_[0], *g_[2])
                rec["judge_set"], rec["judge"], rec["win"] = rec["judge"], g_[0], g_[1]
        self._add_rec(rec)
        self.trust = self.trust_text(rec, self._n_arr(g, m))
        self.coach_after_song()
        return rec

    def _why_few(self, tot, n):
        """결과는 읽었는데 짝지어진 노트가 적어 통계에 못 넣은 까닭 → 상태 줄에 띄울 글"""
        t0 = self.raw[-1][0] - 200000.0 if self.raw else 0.0
        a = k = 0
        for r in reversed(self.raw):
            if r[0] < t0 or r[1] in ("songstart", "lresult"):
                break
            a += r[1] == "arr" and r[5] >= 1.0
            k += r[1] == "key" and r[3] == 1
        if tot < 100:
            return self.SHORT
        m = self.active_mode()
        if m is not None and self.raw:
            t1 = self.raw[-1][0]
            self._note_log(m, t0, t1, self._lane_counts(m, t0, t1), tot)
        if a < 0.5 * tot:
            return "게임 노트 %d개 중 %d개만 보여서 이 판은 쓸 수 없어요. [영역 보정]을 다시 해 주세요." % (tot, a) + "\n" + self.TELL
        if k < 0.3 * tot:
            return self._keys_msg(t0)
        return "노트 %d개 중 %d개만 키와 맞아서 이 판은 쓸 수 없어요. [설정]의 [키 설정]이 게임과 같은지 확인해 주세요." % (tot, n) + "\n" + self.TELL

    SHORT = "노트가 100개보다 적은 곡이라 영점 추천과 오답노트에는 넣지 않았어요."
    TELL = "같은 일이 계속되면 [의견 보내기]에서 '오류 기록도 같이 보내기'를 켜고 보내 주세요."
    NO_KEYS = ("노트는 보이는데 키보드 입력이 하나도 안 들어와요. 게임을 관리자 권한으로 켰다면 디맥냥이도 관리자 권한으로 켜 주세요. "
               "키를 바꿔 주는 프로그램이나 보안 프로그램도 확인해 주세요. 패드 입력은 읽지 못해요." + "\n" + TELL)
    OTHER_KEYS = "노트는 보이는데 [키 설정]에 없는 키만 눌려요. [설정]의 [키 설정]을 게임과 똑같이 맞춰 주세요." + "\n" + TELL

    def _keys_msg(self, t0):
        """t0 뒤로 게임 키가 안 들어온 까닭: 다른 키는 눌렸으면 키 설정, 아무것도 없으면 입력이 막힌 것"""
        return self.OTHER_KEYS if sum(1 for t in self._others if t >= t0) >= 20 else self.NO_KEYS

    def _lane_counts(self, m, t0, t1, hits=None):
        """{레인: [화면에서 본 노트, 그 레인 키를 누른 횟수, 서로 맞은 수]}"""
        ln = LANES_OF.get(m, 6)
        n = {c: [0, 0, 0] for c in mode_channels("8B" if ln == 6 else m)}      # 트리거 키가 하나도 안 들어온 8B는 6B로 보임: 트리거 노트도 셈
        for r in reversed(self.raw):
            if r[0] < t0 - 5000.0:
                break
            if r[1] == "arr" and r[2] == ln and r[5] >= 1.0 and t0 <= r[4] <= t1:
                c, k = r[3], 0
            elif r[1] == "key" and r[3] == 1 and t0 <= r[4] <= t1:
                c, k = self.key_to_ch.get(m, {}).get(r[2]), 1
            else:
                continue
            if c in n:
                n[c][k] += 1
        if hits is None:
            hits = [h for h in self.all_hits() if t0 <= h[0] <= t1]
        for h in hits:
            if h[2] in n:
                n[h[2]][2] += 1
        return n

    def _note_log(self, m, t0, t1, n, tot=None, brk=None):
        """[의견 보내기]로 받을 때 까닭을 알 수 있게 개수만 남김 (어떤 키인지·언제 눌렀는지는 안 남김)"""
        from .config import CH_LABEL, log_note
        fps = [r[2] for r in self.raw[-200000:] if r[1] == "cap" and t0 <= r[0] <= t1]
        log_note("노트·키 확인", "%s · 게임 노트 %s (BREAK %s) · 본 노트 %d · 키와 맞음 %d · 키 설정에 없는 키 %d번 · 화면 %.0f장/초\n%s" % (
            m, "?" if tot is None else tot, "?" if brk is None else brk, sum(v[0] for v in n.values()), sum(v[2] for v in n.values()),
            sum(1 for t in self._others if t0 <= t <= t1), float(np.median(fps)) if fps else 0.0,
            "\n".join("%s: 노트 %d, 누름 %d, 맞음 %d" % ((CH_LABEL.get(c, c),) + tuple(v)) for c, v in n.items())))

    def why_excl(self, rec, m, g, vals):
        """노트 수가 게임과 안 맞아 뺀 판의 까닭 → (종류, 안내 글). 종류: key 키 설정 / unseen 노트를 못 봄 / extra 너무 많이 봄 / missed 안 친 노트가 많음 / pair 짝이 안 맞음"""
        from .config import CH_LABEL
        tot, brk = sum(int(v) for v in vals), int(rec["brk"])
        t0, t1 = g[0] - 500.0, g[1] + 1000.0
        n = self._lane_counts(m, t0, t1, g[2])
        seen, name = sum(v[0] for v in n.values()), lambda cs: ", ".join(CH_LABEL.get(c, c) for c in cs)
        hint = self.key_hint(rec)
        trig = n["TL"][0] + n["TR"][0] if m == "6B" else 0
        bad = [x[1] for x in self.key_fixes + self.key_miss]
        if bad:
            kind, tx = "key", "키가 게임과 다른 것 같아요: %s" % name(bad) + "\n" + "[설정]의 [키 설정]에서 확인해 주세요."
        elif hint and trig:                      # 8B인데 트리거 키가 안 들어와 6B로 보인 판
            kind, tx = "trig", ("트리거 노트가 %d개 내려왔는데 트리거 키가 안 눌렸어요. 8B였다면 [설정]의 [키 설정]에서 8B 트리거 키를 확인해 주세요." % trig)
        elif seen < 0.85 * tot:
            kind, tx = "unseen", "게임 노트 %d개 중 %d개만 보였어요." % (tot, seen)
            dark = [c for c, v in n.items() if v[1] >= 20 and v[0] < 0.5 * v[1]]
            if dark and any(v[1] >= 20 and c not in dark for c, v in n.items()):      # 모두 안 보였으면 어디인지 말할 것이 없음
                tx += "\n" + "특히 안 보인 곳: %s" % name(dark)
            tx += "\n" + ("기어를 가린 창이 없는지, 치는 동안 게임이 맨 앞에 있었는지 봐 주세요. FADE를 썼다면 [설정]의 [게임 이펙터 FADE]에서 고르고, "
                   "그래도 그러면 [영역 보정]을 다시 해 주세요.")
        elif len(g[2]) > 1.10 * tot or seen > 1.15 * tot:
            kind, tx = "extra", "게임 노트는 %d개인데 %d개로 봤어요. 노트가 아닌 것이 섞인 것 같아요. [영역 보정]을 다시 해 주세요." % (tot, max(seen, len(g[2])))
        elif len(g[2]) >= 0.85 * (tot - brk):
            return "missed", "노트는 잘 보였어요. 안 누른 노트가 많은 판이라 뺐어요."
        else:
            kind, tx = "pair", "노트는 보였는데 %d개 중 %d개만 누른 키와 맞았어요. [키 설정]과 판정 타이밍이 게임과 같은지 확인해 주세요." % (seen, len(g[2]))
        self._note_log(m, t0, t1, n, tot, brk)
        return kind, tx + "\n" + self.TELL

    _no_key = 0                  # 마지막 키 입력 뒤에 지나간 확실한 노트 수

    # 노트를 절반 넘게 못 보고 있는가: 화면은 더 안 보고, 누른 키와 잡은 노트의 수만 견줌. 키 50번을 한 묶음으로 네 묶음 잇따라
    # 잡은 노트가 키의 6~60%면 알림 (0에 가까우면 선곡 화면에서 누른 것). 게임은 FADE IN인데 설정은 '안 씀'이면 처음부터 끝까지
    # 70%를 못 보면서 아무 말도 없었다(12-27 네 판). 실제 기록: 무너진 6판 모두 알림, 멀쩡한 428판에서 헛알림 0 (도구\\놓침분석\\blind2.py)
    BLIND = ("노트를 많이 놓치고 있는 것 같아요. 이 판의 숫자는 틀릴 수 있어요. 게임 이펙터 FADE IN을 쓴다면 [설정]의 [게임 이펙터 FADE]에서 골라 주세요. FADE IN 2는 읽지 못해요. "
             "안 쓴다면 튜토리얼에서 기어 위치와 노트 스킨을 다시 맞춰 주세요.")
    _bl_key = _bl_arr = _bl_bad = 0
    _bl_t = 0.0

    def _blind_key(self, t):
        if self._bl_key == 0:
            self._bl_t = t
        self._bl_key += 1
        if self._bl_key < 50:
            return
        n, self._bl_key, self._bl_arr = self._bl_arr, 0, 0
        if t - self._bl_t < 40000.0 and 3 <= n < 30:
            self._bl_bad += 1
        else:
            self._bl_bad = 0

    def no_keys(self):
        """치는 중인데 키가 하나도 안 들어오거나 노트를 절반 넘게 못 보면 알릴 글 (한 번만), 아니면 None"""
        if self._bl_bad >= 4:
            self._bl_bad = -100000               # 다시 제대로 보일 때까지 또 알리지 않음
            return self.BLIND
        if self._no_key < 60:
            return None
        self._no_key = -100000                   # 키가 다시 들어올 때까지 또 알리지 않음
        t1 = self._pc() * 1000.0
        self._nk = self._keys_msg(t1 - 60000.0)
        m = self.active_mode()
        if m is not None:
            self._note_log(m, t1 - 60000.0, t1, self._lane_counts(m, t1 - 60000.0, t1))
        return self._nk

    _nk = NO_KEYS
    _away_t = None               # 다른 프로그램을 보기 시작한 때

    def on_front(self, kind, now):
        """0.5초마다: 게임이 맨 앞이 아니면 키가 안 들어오는 것이 당연하므로 '키 입력이 안 들어와요'를 세지 않는다.
        (인터넷을 보는 동안 화면 그림을 노트로 세어 안내가 뜨고, 게임 키를 누를 때까지 안 사라지던 것. 2026-12-31 제보)
        이미 뜬 글은 디맥냥이 창에서 읽을 수 있게 두고, 다른 프로그램을 30초 보고 있으면 지움"""
        if kind == "game":
            self._away_t = None
            return
        if self._no_key > 0:
            self._no_key = 0
        if kind == "mine":
            self._away_t = None
        elif self._away_t is None:
            self._away_t = now
        elif now - self._away_t > 30000.0 and self._no_key < 0:
            self._no_key = 0

    def notes_bad(self):
        """no_keys가 알린 문제가 아직 그대로면 그 글 (해결되면 None)"""
        return self.BLIND if self._bl_bad < -1000 else self._nk if self._no_key < -1000 else None

    def _undo_window(self):
        """래더 화면을 보고 바꿔 둔 100% 범위를 원래대로 (그사이 사용자가 바꿨으면 그대로 둠)"""
        w, self._win_was = getattr(self, "_win_was", None), None
        if w is not None and abs(float(self.cfg.get("window_ms", 0)) - w[1]) < 0.01:
            self.cfg["window_ms"] = w[0]
            return True
        return False

    def on_ladder_result(self, info, t):
        """래더 대기 화면에서 방금 라운드의 내 점수(늘 왼쪽)를 읽었을 때: 결과 화면처럼 곡 끝 · 기록 · 영점 추천 목록에 넣는다.
        단계별 개수가 없어서 영점 추천은 점수(잃은 점수)로 계산한다. 반환: 저장한 기록 또는 None"""
        L, R = info.get("L"), info.get("R")
        if L is None:
            return None
        if getattr(self, "_last_result_t", -1e18) > t - 5000.0:
            return None
        g = self._play_hits(t, "_res_g")
        m = self._song_mode(g)
        if m is None or g is None or len(g[2]) < 100:
            self.log("lresult", L, R if R is not None else -1, int(info.get("round", 0)), "")
            return None
        hits = g[2]
        self._last_result_t = t
        self.song_end = (g[0], g[1])
        n_arr = self._n_arr(g, m)
        gm = self.cfg.get("game_mode") or GAME_MODES[0]
        sj = getattr(self, "screen_judge", None)
        if sj and sj[0] in ("hard", "max", "normal") and sj[1] >= g[0] - 30000.0:
            jk = sj[0]
            jw = {"hard": self.hard_win(), "max": self.max_win(), "normal": 125.0 / 3.0}[jk]
        else:
            jk, jw = self.judge_kind(), float(self.cfg.get("window_ms", 125.0 / 3.0))
        self.log("lresult", L, int(info.get("round", 0)), "L")
        # 래더·버서스는 티어에 따라 노멀/하드: 플레이 화면의 HARD JUDGEMENT 띠를 봤으면 하드, 아니면 설정값 (jk, jw)
        rec = self._new_rec(m, hits, score=L, N=int(max(n_arr, len(hits))), round=int(info.get("round", 0)), opp=R,
                            judge=jk, win=jw, gmode=gm if gm in ("래더", "버서스 매치") else "래더", ladder=True)
        if self.unsure:                          # 버튼을 노트로 확인하지 못한 판 (래더 화면에는 버튼 글자도 없음)
            rec["use"], rec["excl"] = False, "버튼을 확인하지 못함"
        self._add_rec(rec)
        self.trust = self.trust_text(rec, n_arr)
        self.coach_after_song()
        return rec

    def on_judge(self, kind, t):
        """래더·버서스 플레이 화면의 판정 종류 띠를 봤을 때. 'hard'면 100% 범위(게임이 정하는 범위)를 하드로 맞춘다.
        반환: 상태 줄에 띄울 글 또는 None"""
        self.log("judge", kind)
        self.screen_judge = (kind, t)
        win = float(self.cfg.get("window_ms", 125.0 / 3.0))
        for k_, w_, nm in (("hard", self.hard_win(), "HARD JUDGEMENT → 100%% 범위를 하드"),
                           ("max", self.max_win(), "MAX JUDGEMENT → 100%% 범위를 맥스"),
                           ("normal", 125.0 / 3.0, "판정 띠 없음(노멀) → 100%% 범위를 노멀")):
            if kind == k_ and abs(win - w_) > 0.01:
                old = getattr(self, "_win_was", None)
                self._win_was = (old[0] if old and abs(old[1] - win) < 0.01 else win, round(w_, 2))
                self.cfg["window_ms"] = round(w_, 2)
                return ("플레이 화면에 " + nm + "(±%.2f)로 바꿨어요 (%s)") % (w_, self.cur_preset())
        return None

    def key_hint(self, rec=None):
        """방금 곡에서 어떤 레인 노트에 그 레인 키가 거의 안 눌렸으면 키 설정 안내 글.
        1) 다른 키가 꾸준히 눌렸으면 그 키를 알려 준다 (예: 8B 오른쪽 트리거를 → 로 설정했는데 실제로는 Num0을 누름)
        2) 무슨 키인지 모르면(설정에 없는 키는 기록하지 않음) 키 설정을 확인해 달라고만 한다.
           정말 안 친 노트는 게임에서 BREAK가 되므로, 키 없는 노트가 곡 전체 BREAK보다 많을 때만 (rec = 결과 화면 기록)"""
        self.key_fixes = []                 # [(모드, 레인, 실제로 누른 키)]: 키 확인 막대의 [이 키로 바꾸기]
        self.key_miss = []                  # [(모드, 레인, 노트 수, 그 레인 키가 눌린 노트 수)]: 무슨 키인지는 모름
        g = self._last_song_hits()
        m = self._song_mode(g)
        if m is None or g is None:
            return None
        t0, t1 = g[0] - 1000.0, g[1] + 1000.0
        km = self.cfg["modes"][m]["keymap"]
        lanes = LANES_OF.get(m, 6)
        arr, downs = {}, []
        for r in self.raw[-200000:]:
            if r[1] == "arr" and r[2] == lanes and t0 <= r[4] <= t1 and r[5] >= 1.0:
                arr.setdefault(r[3], []).append(r[4])
            elif r[1] == "key" and r[3] == 1 and t0 <= r[4] <= t1:
                downs.append((r[4], r[2]))
        nt = sum(len(v) for c, v in arr.items() if c[0] == "T")
        if m == "6B" and self.game_button is None and nt >= 10 and nt > 0.02 * sum(len(v) for v in arr.values()):
            # 트리거가 계속 내려왔는데 트리거 키가 안 눌림 = 8B인데 키 설정이 다름. 6B 키를 바꾸라고 하면 멀쩡한 6B 설정이 망가짐
            return "트리거 노트가 %d개 내려왔는데 트리거 키가 안 눌렸어요. 8B였다면 [설정]의 [키 설정]에서 8B 트리거 키를 확인해 주세요." % nt
        fixes, miss = self._key_check(arr, downs, km, (rec or {}).get("brk"))
        if not fixes and not miss:
            return None
        from .config import CH_LABEL
        from .keys_win import key_name
        nm = lambda ch: CH_LABEL.get(ch, "레인 " + ch[1:])
        ks = lambda ch: "/".join(key_name(k) for k in km[ch])
        out = ["%s %s 노트 %d개 중 %d개에 %s 키를 눌렀어요(설정은 %s)" % (m, nm(ch), n, c, key_name(kid), ks(ch))
               for ch, n, kid, c in fixes]
        out += ["%s %s 노트 %d개 중 %d개에만 설정한 키(%s)가 눌렸어요" % (m, nm(ch), n, h, ks(ch)) for ch, n, h in miss]
        self.key_fixes = [(m, ch, kid) for ch, n, kid, c in fixes]
        self.key_miss = [(m, ch, n, h) for ch, n, h in miss]
        return "키 설정 확인: " + " · ".join(out) + " — [설정] 탭 [키 설정]에서 확인해 주세요"

    @staticmethod
    def _key_check(arr, downs, km, brk=None):
        """arr: {레인: [도달]}, downs: [(시각, 키)] → ([(레인, 노트 수, 실제 키, 그 키가 눌린 수)], [(레인, 노트 수, 제 키가 눌린 수)])"""
        fixes, miss = [], []
        if not downs:
            return fixes, miss
        downs = sorted(downs)
        dt = np.array([d[0] for d in downs])
        k2c = {k: c for c, v in km.items() for k in ([v] if isinstance(v, str) else v)}
        at = {c: np.sort(np.array(v, float)) for c, v in arr.items()}

        def busy(ch, ta):                   # 그 레인에도 같은 때 노트가 있음 = 그 레인 키는 제 노트를 친 것
            v = at.get(ch)
            return v is not None and np.searchsorted(v, ta - 100.0) < np.searchsorted(v, ta + 100.0)

        for ch, ts in arr.items():
            if ch not in km:
                continue
            own = set([km[ch]] if isinstance(km[ch], str) else km[ch])
            swap = Matcher.SIDE_SWAP.get(ch) if "TL" in km else None
            hit_own, other = 0, {}
            for ta in ts:
                i0, i1 = np.searchsorted(dt, ta - 100.0), np.searchsorted(dt, ta + 100.0)
                near = {downs[i][1] for i in range(i0, i1)}
                free = [kid for kid in near - own if not busy(k2c.get(kid), ta)]
                # 8B 사이드↔트리거는 화면에서 바뀌어 잡힐 때가 있다(Matcher.SIDE_SWAP): 그쪽 키를 눌렀으면 키 설정 문제가 아님
                if near & own or (swap is not None and any(k2c.get(kid) == swap for kid in free)):
                    hit_own += 1
                    continue
                for kid in free:
                    other[kid] = other.get(kid, 0) + 1
            if hit_own >= 0.4 * len(ts):
                continue
            kid, c = max(other.items(), key=lambda kv: kv[1]) if other else (None, 0)
            if len(ts) >= 10 and c >= 0.6 * len(ts):
                fixes.append((ch, len(ts), kid, c))
            elif brk is not None and len(ts) - hit_own > int(brk):
                miss.append((ch, len(ts), hit_own))
        return fixes, miss

    def mode_hint(self):
        """곡 끝 모드 확인: 고른 모드에 없는 키가 꾸준히 눌렸으면 그 키들을 다 가진 가장 작은 모드를 알려 줌.
        (자동 판별은 없앴으므로 바꾸는 건 사용자가 모드 버튼으로) 반환: 글 또는 None"""
        g = self._last_song_hits()
        m = self._song_mode(g)
        if m is None or g is None:
            return None
        t0, t1 = g[0] - 1000.0, g[1] + 1000.0
        downs = [r[2] for r in self.raw[-200000:] if r[1] == "key" and r[3] == 1 and t0 <= r[4] <= t1]
        if len(downs) < 100:
            return None

        def keys_of(mm):
            out = set()
            for ks in self.cfg["modes"][mm]["keymap"].values():
                out.update(ks if isinstance(ks, list) else [ks])
            return out
        cur = keys_of(m)
        miss = sum(1 for k in downs if k not in cur)
        if miss < 0.1 * len(downs):
            return None
        for mm in sorted(self.cfg["modes"], key=lambda x: LANES_OF.get(x, 6) + (0.5 if x == "8B" else 0)):
            if mm == m or (self.live and LANES_OF.get(mm, 6) != LANES_OF.get(m, 6)):      # 레인 수는 화면에서 이미 확인함
                continue
            ks = keys_of(mm)
            if sum(1 for k in downs if k in ks) >= 0.97 * len(downs):
                return ("버튼 확인: 이번 곡에서 %s에 없는 키를 %d번 눌렀어요. %s 곡이었다면 위 [%s] 버튼을 눌러 주세요"
                        % (m, miss, mm, mm))
        return None

    def env_hint(self, rec):
        """화면 환경(해상도·주사율)이 지난 곡과 다르면 영점 다시 확인 안내. 반환: 글 또는 None"""
        if not rec or not rec.get("env"):
            return None
        prev = [r.get("env") for r in self.results if r is not rec and r.get("env")]
        if prev and not env_eq(prev[-1], rec["env"]):
            return ("화면 환경이 바뀌었어요 (%s → %s). 영점이 밀렸을 수 있으니 [영점 조절하기]로 한 번 확인해 보세요"
                    % (prev[-1], rec["env"]))
        return None

    def sync_hint(self, rec):
        """판정 타이밍 입력 실수 감지: 이번 곡 한 곡만으로 구한 영점이 지금까지 곡들의 영점과 확실히 다르고 4ms 넘게
        떨어져 있으면, 게임 판정 타이밍을 바꾸고 분석기 칸은 그대로 뒀을 가능성 (그 차이가 영점에 섞임). 반환: 글 또는 None"""
        if rec is None or rec.get("judge") not in ("normal", "hard", "max") or rec.get("non100") is None:
            return None
        m = rec.get("mode")
        run = self.cfg.get("zero_run")                 # 새로 맞추는 중이면 이번에 잰 곡들끼리만 견줌
        prev = [r for r in self._zero_songs(m, float(run.get("start", 0.0)) if run else None) if r is not rec][-30:]
        if len(prev) < 3:
            return None
        zp = fit_zero([self._zero_item(r) for r in prev])
        z1 = fit_zero([self._zero_item(rec)], prior=zp["w"]) if zp is not None else None      # 곡마다 다른 정도는 앞 곡들에서 안 값으로
        if zp is None or z1 is None or zp.get("ambiguous") or z1.get("ambiguous"):
            return None
        d = z1["best"] - zp["best"]
        # 두 값의 차이의 95% 범위가 0을 벗어났을 때만 (마주 보는 쪽 폭 둘을 제곱해 더함)
        far = np.hypot(z1["best"] - z1["lo"], zp["hi"] - zp["best"]) if d > 0 else np.hypot(z1["hi"] - z1["best"], zp["best"] - zp["lo"])
        if abs(d) > far:
            if abs(d) > 4.0:
                return ("판정 타이밍 확인: 이번 곡만 보면 영점이 %+.1f ms로, 지금까지(%+.1f)와 %.0f ms 달라요. 게임의 판정 "
                        "타이밍을 바꾸셨다면 디맥냥이 [판정·영점] 탭의 판정 타이밍(지금 %d)도 같은 값으로 바꿔 주세요. 초당 프레임 제한(V Sync 포함)을 바꾸셨다면 영점을 다시 맞춰 주세요"
                        % (z1["best"], zp["best"], abs(d), int(rec.get("js", 0))))
        return None

    def apply_key_fixes(self):
        """[이 키로 바꾸기]: 곡 끝 키 확인에서 찾은 '실제로 누른 키'를 그 레인 키로. 반환: 바꾼 개수"""
        n = 0
        for m, ch, kid in getattr(self, "key_fixes", []) or []:
            km = self.cfg["modes"][m]["keymap"]
            for c2, ks in km.items():
                if isinstance(ks, list) and kid in ks and c2 != ch:
                    ks.remove(kid)
            km[ch] = [kid]
            n += 1
        self.key_fixes = []
        if n:
            self.update_keymap()
        return n

    def break_rate(self):
        """결과 화면에서 본 BREAK·MAX 1% 비율 (노트당). 래더 점수로 영점을 구할 때 분석기가 못 보는 BREAK 몫"""
        b = n = 0
        for r in self.results:
            g = r.get("game")
            if g and len(g) >= 12:
                b += int(g[10]) + int(g[11])
                n += int(sum(g))
        return (b / n) if n >= 3000 else 0.003

    bad_songs = []               # 버튼을 잘못 보고 분석한 판들의 (시작, 끝): 오답노트·내 습관·영점에 안 넣음
    bad_button = None            # 게임은 이 버튼이라는데 다른 레인 수로 분석한 판 (save_record가 씀)
    trust = None                 # 방금 곡의 믿음 정도 글 (다음 곡을 치기 시작하면 지움)

    def trust_text(self, rec, n_arr):
        """방금 곡에서 분석기가 센 것이 게임 결과와 얼마나 같은지. 결과 화면을 읽은 뒤 한 번만 계산.
        판정 단계(100% · 90% … 1% · BREAK)마다 게임과 분석기 개수 중 작은 쪽을 더해, 둘 중 많은 쪽의 전체 노트 수로 나눔.
        BREAK는 분석기에서 '잡은 노트인데 누른 키가 없는 것'. 래더는 점수만 나오므로 점수를 나란히 보여 줌"""
        if rec.get("score") is not None and not rec.get("game"):
            p = self.predicted_score(rec)
            return None if p is None else "게임 %s점 · 디맥냥이 예상 %s점 (%s점 차이)" % (
                format(rec["score"], ","), format(p, ","), format(abs(p - rec["score"]), ","))
        W = self._rec_win(rec)
        s = judge_score(np.array(rec["e0"]) + float(self.cfg.get("calib_ms", 0.0)), W, max(0, int(n_arr) - rec["n"]))
        if not s or not rec.get("game"):
            return None
        mine, game = s["counts"], rec["game"]
        if len(game) == 3:                         # 미션·오픈매치: 100% / 1~90% / BREAK만 나옴
            mine = [mine[0], sum(mine[1:-1]), mine[-1]]
        tot = max(sum(mine), sum(game))
        if len(mine) != len(game) or tot <= 0:
            return None
        pc = 1000 * sum(min(a, b) for a, b in zip(mine, game)) // tot / 10.0       # 내림: 하나라도 다르면 100%라고 하지 않음
        return "게임 결과와 %.1f%% 일치 · 100%% 아닌 노트: 게임 %d개, 디맥냥이 %d개" % (
            pc, sum(game) - game[0], sum(mine) - mine[0])

    def _seen(self, m):
        """(처음, 끝) 사이에 화면에 나온 노트 수를 세는 함수"""
        ln = LANES_OF.get(m, 6)
        return lambda t0, t1: sum(1 for a_, l_ in self.arr_log if l_ == ln and t0 <= a_ <= t1)

    def _n_arr(self, g, m):
        lanes = LANES_OF.get(m, 6)
        return sum(1 for a_, l_ in self.arr_log if l_ == lanes and g[0] - 500 <= a_ <= g[1] + 500)

    def predicted_score(self, rec, calib=None):
        """이 곡 기록에서 영점 보정 calib일 때 분석기 예상 점수 (래더 곡 비교용)"""
        cb = float(self.cfg.get("calib_ms", 0.0)) if calib is None else calib
        W = self._rec_win(rec)
        s = judge_score(np.array(rec["e0"]) + cb, W)
        return s["score"] if s else None

    def save_record(self, frame, t, cover=None, ladder=None):
        """[기록 저장]: 결과 화면이 확정된 곡의 화면과 기록을 별도 스레드에서 파일로 저장 (곡 이름은 OCR로)
        cover: 분석기 창의 화면 위치 (x, y, w, h) — 결과 화면 제목 위에 겹치면 그 부분은 빼고 읽는다"""
        import json
        import threading
        from . import record
        g = self._play_hits(t, "_named_g")
        early, rows, few = getattr(self, "_early", None), None, False
        if g is None or len(g[2]) < 100:                 # 결과는 읽었는데 짝지어진 노트가 없거나 적음: 그래도 저장은 한다
            if (early is not None and early["b"] <= t < early["b"] + 120000.0
                    and not any(early["b"] < s <= t for s in getattr(self, "_starts", [])) and self._new_arrs(early["b"], t) < 100):
                # 곡이 끝난 뒤 버튼을 바꾸거나 초기화해서 비었음: 먼저 써 둔 그 판에 결과를 붙임
                g = (early["a"] - 1000.0, early["b"], [(early["b"], early["m"], None, 0.0, 1.0)])
                rows = early["rows"] + [r for r in self.raw[-2000:] if r[1] in ("result", "lresult") and r[0] > early["rows"][-1][0]]
            else:
                g = self._arr_song(t)
                if g is None:
                    return False
                few = True
        if self._again("_named_g", g):
            return False                                 # 같은 판의 결과가 한 번 더 옴
        old = [early] if early is not None else []
        if rows is None:
            if any(getattr(self, "_saved_t", -1.0) < h[0] < g[0] for h in self.all_hits()):
                self._save_unread(g[0], g[0])            # 앞에 아직 저장 안 된 판이 있으면 그것부터
            old = [e for e in getattr(self, "_earlies", []) if e["b"] >= g[0] and e["a"] <= g[1]]      # 이 판이 든 파일들 (일시정지하면 여럿)
            rows = record.raw_slice(self.raw, g[0] - 2000.0, max([t] + [r[0] for r in self.raw[-2000:] if r[1] in ("result", "lresult")]) + 1.0)
        self._saved_t = max(getattr(self, "_saved_t", -1.0), g[1])
        cfg = json.loads(json.dumps(self.cfg))
        button = self.bad_button or (None if ladder is not None else self.game_button) or self._song_mode(g)
        cfg["mode"] = button
        counts = next(([int(v) for v in r[2:]] for r in reversed(rows) if r[1] == "result"), None) if ladder is None else None
        rec = self.results[-1] if self.results else None         # 방금 이 판으로 만든 기록이면 게임 결과로 확인한 판정 종류, 아니면 설정
        mine = rec is not None and rec.get("start") is not None and g[0] - 2000.0 <= rec["start"] <= g[1]
        judge = rec["judge"] if mine else self.judge_kind()
        if self.bad_button:                              # 이름은 게임 버튼으로, 기록 안에는 실제로 분석한 버튼과 '못 믿음' 표시를 남김
            cfg["mode"], cfg["bad_button"] = self._song_mode(g), self.bad_button
        self.bad_button = self.game_button = None
        if not hasattr(self, "record_msgs"):
            self.record_msgs = []

        when = time.time()
        self._title_job = self.title_ask = None

        def write():
            """기록과 사진부터 쓴다 (끄는 중에도 끝까지). 곡 이름은 그 뒤에 읽어 파일 이름만 바꾸므로, 이름 때문에 기록이 사라지지 않는다"""
            import os
            base = record.store(frame, rows, cfg, button, when)
            try:
                for e in old:                            # 결과를 읽어 제대로 저장됨 → 먼저 써 둔 파일은 지움
                    e["done"] = True                     # (아직 못 써서 다시 쓰려던 것도 그만둠)
                    e["th"].join()                       # (앞에 버린 판이 같이 들었어도 그 부분은 남기지 않음)
                    if e["path"] and os.path.exists(base + "_raw.csv"):
                        os.remove(e["path"])
                        e["path"] = None
            except OSError:
                log_error("먼저 써 둔 기록 지우기")
            threading.Thread(target=work, args=(base,), daemon=True).start()

        def work(base):
            import os
            try:
                base, info = record.name_song(base, frame, cfg, button, when, cover=cover, ladder=ladder, counts=counts, judge=judge)
                nm = os.path.basename(base)
                if info["sure"]:
                    self._chart_join(song=(record.song_of(nm + "_raw.csv"), g[0]))
                if info.get("texts") is not None and not info["sure"] and ladder is None and not info.get("mission"):
                    # 알림창 등이 제목을 가림: 결과 화면이 떠 있는 동안 몇 번 더 찍어 이름을 다시 읽는다 (retitle)
                    self._title_job = {"base": base, "button": button, "cfg": cfg, "left": 8,
                                       "stamp": info["stamp"]}
                    self.title_ask = True
                if info.get("texts") is None:
                    msg = "기록 저장: %s — 곡 이름을 못 읽었어요(Windows OCR을 쓸 수 없음). 파일 이름을 직접 바꿔 주세요." % nm
                elif not info["sure"]:
                    msg = "기록 저장: %s — 곡 이름이 확실하지 않아요. 맞는지 확인해 주세요." % nm
                else:
                    lv = ("  (Lv.%s · %s층)" % (info["level"], info["floor"])) if info.get("level") else ""
                    msg = "기록 저장: %s%s" % (nm, lv)
            except Exception:
                log_error("곡 이름 읽기")
                msg = "기록 저장: %s — 곡 이름은 못 읽었어요 (기록은 저장됐어요)" % os.path.basename(base)
            if few:                                      # 저장 글이 덮어쓰지 않게 한 글에
                msg += "\n" + "이 판은 노트와 맞는 키 입력이 거의 없었어요. 키 설정을 확인해 주세요. (기록과 결과 화면은 저장해요)"
            self.record_msgs.append(msg)

        self._write(write)
        return True

    def _again(self, k, g):
        """판 g를 이미 받았는가 (그 뒤로 새로 친 노트가 100개 안 됨). 아니면 받은 것으로 적어 둠"""
        o = getattr(self, k, None)
        if o is not None and o[0] == g[0] and sum(1 for h in g[2] if h[0] > o[1]) < 100:
            return True
        setattr(self, k, (g[0], g[1]))
        return False

    closing = False
    unsaved = 0                  # 아직 못 쓴 기록 수 (다시 써지면 줄어듦)
    on_lost = staticmethod(lambda: None)     # 끄는 중에 마지막 기록을 못 썼을 때 (main이 정함)

    def retry_files(self, now, close=False):
        """저장하지 못한 설정·통계 파일을 30초마다 다시 저장 (치는 중에는 안 함)"""
        import os
        from . import coach, config as C
        if not C.SAVE_BAD or not close and (now - getattr(self, "_file_t", -1e18) < 30000.0 or self.in_song()):
            return
        self._file_t = now
        bad = set(C.SAVE_BAD)
        if "config.json" in bad:
            C.save(self.cfg)
        if os.path.basename(_results_path()) in bad:
            save_results_later(self.results)
        if os.path.basename(coach.history_path()) in bad and getattr(self, "coach_hist", None) is not None:
            h = self.coach_hist
            threading.Thread(target=lambda: coach.save_history(h)).start()

    def _write(self, job, again=False):
        """파일 쓰기를 별도 스레드로 (daemon 아님: 끄는 중에도 다 쓰고 끝남). 실패하면 버리지 않고 남겨 두었다가 다시 시도"""
        import threading

        def run():
            try:
                job()
                if again:
                    self.unsaved -= 1
            except Exception:
                log_error("기록 저장")
                if not again:
                    self.unsaved += 1
                if self.closing:                         # 끄는 중: 다시 시도할 다음이 없으므로 한 번만 더 해 보고, 안 되면 창으로 알림
                    time.sleep(1.0)
                    try:
                        return job()
                    except Exception:
                        return self.on_lost()
                self._retry = getattr(self, "_retry", []) + [job]
                if len(self._retry) == 1:
                    self.record_msgs.append("기록을 아직 저장하지 못했어요. 30초마다 다시 시도할게요. 디스크에 남은 공간이 있는지, 디맥냥이 폴더에 쓸 수 있는지 봐 주세요.")
        th = threading.Thread(target=run)
        th.start()
        return th

    def retry_saves(self, now, close=False):
        """못 쓴 기록 다시 쓰기 (치는 중에는 안 함)"""
        js = getattr(self, "_retry", None)
        if not js or not close and (now - getattr(self, "_retry_t", -1e18) < 30000.0 or self.in_song()):
            return
        self._retry_t, self._retry = now, []
        for j in js:
            self._write(j, True)

    def awaiting_result(self):
        """치는 중이거나, 방금 끝난 판의 결과 화면을 아직 못 읽었는가 (캡처를 새로 켤 때 이어서 찾게 함)"""
        e = getattr(self, "_early", None)
        return self.in_song(gap=120000.0) or (e is not None and getattr(self, "_last_result_t", -1e18) < e["b"]
                                              and self._pc() * 1000.0 - e["b"] < 120000.0)

    def _play_hits(self, t, k):
        """t에 읽은 결과의 판. 방금 판에서 키가 하나도 안 맞으면(키 설정이 다름·패드) _last_song_hits는 앞 판을 주므로 그때는 None.
        전에는 '앞 판의 결과가 한 번 더 온 것'으로 보고 기록도 안내도 없이 버렸음. k: 앞 판에 이미 결과를 줬는지 적어 둔 이름"""
        g = self._last_song_hits(t)
        if g is None:
            return None
        o = getattr(self, k, None)
        if (o is not None and o[0] == g[0] or any(g[1] < s <= t for s in getattr(self, "_starts", []))) and self._new_arrs(g[1], t) >= 100:
            return None
        return g

    def _new_arrs(self, a, t):
        """a 뒤에 화면에 나온 노트 수"""
        return sum(1 for x in self.arr_log if a + 500.0 < x[0] <= t)

    def _arr_song(self, t):
        """키와 짝지어진 노트가 거의 없을 때, 화면에서 본 노트(100개 이상)만으로 정한 마지막 판 (시작, 끝, [])"""
        r0 = max([r for r in getattr(self, "_res_marks", []) if r < t - 5000.0], default=-1e18)      # 앞 판의 결과를 읽은 때
        a = sorted(x[0] for x in self.arr_log if r0 < x[0] <= t)
        i = len(a) - 1
        while i > 0 and a[i] - a[i - 1] <= REST_MAX:
            i -= 1
        return (a[i] - 1000.0, a[-1], []) if len(a) - i >= 100 and t - a[-1] < 120000.0 else None

    def retitle(self, frame, cover=None):
        """곡 이름을 못 읽은 판: 다시 찍은 결과 화면으로 이름만 다시 읽는다 (별도 스레드)"""
        import os
        import threading
        from . import record
        j = getattr(self, "_title_job", None)
        if j is None:
            return

        def work():
            try:
                base, info = record.retitle(frame, j["base"], j["button"], j["cfg"], j["stamp"], cover=cover)
            except Exception as e:
                self.record_msgs.append("곡 이름을 다시 읽지 못했어요: %r" % (e,))
                return
            if self._title_job is not j:                     # 그 사이 다음 판이 저장됨
                return
            j["left"] -= 1
            if info["sure"]:
                self._title_job = None
                lv = ("  (Lv.%s · %s층)" % (info["level"], info["floor"])) if info.get("level") else ""
                self.record_msgs.append("기록 저장: %s%s" % (os.path.basename(base), lv))
            elif j["left"] > 0:
                self.title_ask = True

        threading.Thread(target=work, daemon=True).start()

    def _last_hit_t(self):
        """마지막으로 짝지어진 노트 시각 (가볍게)"""
        mt = self.matchers.get(self.active_mode())
        for hs in (mt.hits if mt is not None else (), self.past):
            if hs:
                return max(h[0] for h in hs[-20:])
        return None

    def check_unread(self, now, close=False):
        """끝까지 친 판은 결과 화면을 못 읽어도 기록이 남게 한다 (1초마다 부름).
        1분 넘게 친 판만 남기고, 결과 화면이 없었던 것이 확실해지면(중간에 나감·재시작) 지운다 (on_no_result).
        노트가 6초 넘게 끊기고 판정선도 사라졌으면(또는 1분 넘게 노트가 없거나 프로그램을 끄면) 기록 파일을 먼저 써 둔다.
        그 뒤 결과 화면을 읽으면 곡 이름이 붙은 기록이 저장되고, 먼저 써 둔 파일은 지운다 (save_record).
        치는 중에는 마지막 노트 시각만 확인한다."""
        self.retry_saves(now, close)
        last = self._last_hit_t()
        if last is None or last <= getattr(self, "_saved_t", -1.0) or (last == getattr(self, "_few_t", None) and not close):
            return False
        if not close and now - last < (self.SONG_GAP_MS if (getattr(self, "_end_t", None) or -1.0) >= last else 60000.0):
            return False
        # 치는 도중에 끄거나 버튼을 바꿈: 끝까지 친 판이 아니므로 파일로 남기지 않음
        return self._save_unread(last, now, (getattr(self, "_end_t", None) or -1.0) >= last or now - last >= 4000.0)

    MIN_PLAY_MS = 60000.0        # 결과 화면을 못 읽은 판은 이만큼은 쳤을 때만 저장 (가장 짧은 곡이 1분 25초)

    def _play_ms(self, hs):
        """기록 hs에서 가장 오래 친 판의 길이. 재시작해서 버린 앞부분은 빼고 셈"""
        best, marks = 0.0, getattr(self, "_marks", [])
        plays = []
        for s in split_songs(hs, self.SONG_GAP_MS):
            if plays and _same_song(plays[-1], s, marks):
                plays[-1] = plays[-1] + s
            else:
                plays.append(s)
        for s in plays:
            if s[-1][0] - s[0][0] >= max(best, self.MIN_PLAY_MS):
                g = self._cut_restart((s[0][0], s[-1][0], s), s[-1][1], 0)
                best = max(best, g[2][-1][0] - g[2][0][0])
        return best

    def on_no_result(self, t, last=None):
        """캡처: 앞 판이 끝난 뒤 게임 화면을 계속 봤는데 결과 화면이 없었음 = 중간에 나갔거나 재시작한 판 → 저장하지 않고, 먼저 써 둔 파일도 지움.
        이번에 켠 뒤로 결과를 화면에서 읽은 적이 없으면 읽기가 안 되는 것(게임 패치·창 모드 등)일 수 있어 그대로 둔다"""
        if getattr(self, "_last_result_t", None) is not None:
            if last is not None:                 # 이 소식보다 다음 판 시작이 먼저 적혔을 수 있음(키로 되살린 시작): 버릴 판은 그 앞에서 끝남
                t = min([t] + [s - 1.0 for s in getattr(self, "_starts", []) if s > last])
            self._drop_play(t)

    def _drop_play(self, t):
        """t에 끝난 판만 저장하지 않음. 그 앞 판들(끝까지 쳤는데 결과를 못 읽어 남겨 둔 것)은 건드리지 않는다"""
        import threading
        from . import record
        s0 = max([s for s in getattr(self, "_starts", []) if s <= t], default=-1e18)      # 이 판이 시작된 때
        self.log("nores", round(t, 2))
        old = [h[0] for h in self.all_hits() if getattr(self, "_saved_t", -1.0) < h[0] < s0]
        if old and self.cfg.get("record_save"):
            self._save_unread(max(old), s0)              # 앞 판이 아직 저장 전이면 그것부터
        self._saved_t = max([getattr(self, "_saved_t", -1.0)] + [h[0] for h in self.all_hits() if h[0] <= t])
        es = [e for e in getattr(self, "_earlies", []) if s0 <= e["b"] <= t and not e.get("done") and getattr(self, "_last_result_t", -1e18) < e["b"]]

        def work():
            for e in es:
                e["th"].join()
                try:
                    if e["path"]:
                        record.trash([e["path"]])        # 잘못 버렸어도 되살릴 수 있게 휴지통으로
                except Exception:
                    log_error("중간에 나간 판 지우기")
                e["path"] = None
        for e in es:
            e["done"] = True
        if es:
            threading.Thread(target=work).start()

    no_rests = ()                # 노트가 끊긴 동안 기어가 그대로 있었고 결과 화면도 없던 곳들 (캡처가 알려 줌)

    def _restarted(self, r):
        """다른 판인데 사이에 결과 화면이 없었음 = 치다가 다시 시작한 판: '못 읽은 판'으로 남기지 않는다 (2026-12-30: 하루에 열 개씩 남았음).
        이번에 켠 뒤로 결과를 읽은 적이 없으면 읽기가 안 되는 것일 수 있어 남긴다"""
        if getattr(self, "_last_result_t", None) is None:
            return False
        return any(r[0][0] < b and sum(h[0] > b + 1500.0 for h in r) <= 1 and r[-1][0] > b - 1500.0 for b in self.no_rests)

    def _save_unread(self, last, now, ended=True):
        """아직 저장 안 된 노트(지난 저장 뒤 ~ last)를 파일로. 여러 판이면 한 파일에 (열 때 곡을 고를 수 있음)"""
        import json
        import threading
        t0 = getattr(self, "_saved_t", -1.0)
        hs = [h for h in self.all_hits() if t0 < h[0] <= last]
        if sum(1 for h in hs if h[4] >= 1.0) < 100:
            self._few_t = last                           # 아직 적음: 이어서 치면 그때 같이 저장
            return False
        self._saved_t = last
        # 버튼이 바뀐 곳에서 파일을 나눔 (한 파일에는 한 버튼). 100개 안 되는 토막은 앞 것에 붙임
        runs, marks = [], getattr(self, "_marks", [])
        for s in split_songs(hs, self.SONG_GAP_MS):      # 판마다 (기록 불러오기가 곡을 나누는 것과 같게)
            for h in s:
                if runs and runs[-1][0] == h[1] and (runs[-1][1][-1] is prev or h is s[0] and _same_song(runs[-1][1], s, marks)):
                    runs[-1][1].append(h)
                else:
                    runs.append((h[1], [h]))
                prev = h
            prev = None
        big = []
        for m, r in runs:
            if sum(1 for h in r if h[4] >= 1.0) >= 100:
                big.append((m, r))
            elif big and big[-1][0] == m:
                big[-1][1].extend(r)
        if not big:                                      # 토막이 다 짧음: 가장 많이 친 버튼으로 하나에
            ms = [h[1] for h in hs]
            big = [(max(set(ms), key=ms.count), sorted(hs, key=lambda h: h[0]))]
        from . import record
        if not hasattr(self, "record_msgs"):
            self.record_msgs = []
        jobs = []
        for i, (m, r) in enumerate(big):
            # 파일끼리 겹치지도 비지도 않게: 앞 파일 끝 = 다음 파일 시작 (앞서 저장한 판도 다시 담지 않음)
            beg = max((r[0][0] if i else min(h[0] for h in hs)) - 3000.0, t0 + 1.0)
            end = max(big[i + 1][1][0][0] - 3000.0, r[-1][0] + 500.0) if i + 1 < len(big) else min(now, last + 8000.0)
            if i:
                beg = max(beg, big[i - 1][1][-1][0] + 500.0)
            cfg = json.loads(json.dumps(self.cfg))
            cfg["mode"], cfg["auto_mode"] = m, self.auto      # 설정을 방금 바꿨어도 친 버튼 그대로
            rows = record.raw_slice(self.raw, beg, end, back=False)
            when = time.time() - max(0.0, self._pc() - r[-1][0] / 1000.0)        # 파일 이름은 저장한 때가 아니라 판이 끝난 때
            e = {"when": when, "a": r[0][0], "b": r[-1][0], "m": m, "ts": [h[0] for h in r if h[4] >= 1.0] if i else
                 [h[0] for h in hs if h[4] >= 1.0 and h[0] <= r[-1][0]], "rows": rows, "cfg": cfg, "path": None,
                 "done": not ended or self._play_ms(r) < self.MIN_PLAY_MS or self._restarted(r)}      # done: 파일로 남기지 않음 (결과를 늦게 읽으면 이 내용으로 저장)
            jobs.append((rows, cfg, m, e))

        def work():
            for rows, cfg, m, e in jobs:
                if e["path"] is None and not e["done"]:  # (다시 시도할 때 이미 쓴 것은 건너뜀)
                    e["path"] = record.save_unread(rows, cfg, m, e["when"])
        th = self._write(work)
        for j_ in jobs:
            j_[3]["th"] = th
        self._early = jobs[-1][3]
        self._earlies = (getattr(self, "_earlies", []) + [j_[3] for j_ in jobs])[-6:]
        return True

    def on_cut(self, t):
        """t 뒤의 '노트'는 대기 화면의 움직이는 그림이었음 (판정선이 t에 사라졌고 결과 화면을 확인함): 판정과 노트 수에서 뺀다"""
        self.log("cut", round(t, 2))
        self.past = [h for h in self.past if h[0] <= t]
        self.arr_log = [x for x in self.arr_log if x[0] <= t]
        self.instant = {k: v for k, v in self.instant.items() if v[0] <= t}
        for mt in self.matchers.values():
            mt.hits = [h for h in mt.hits if h[0] <= t]
            for ch, a in mt.arrivals.items():
                a[:] = [x for x in a if x[0] <= t]
        self._hit_idx = {m: min(i, len(self.matchers[m].hits)) if m in self.matchers else i for m, i in self._hit_idx.items()}
        self._i68 = {m: (x[0], min(x[1], len(x[0].hits))) for m, x in self._i68.items()}

    def on_songend(self, t):
        """기어의 판정선이 사라짐: 기록만 남긴다. 곡 끝 처리(그래프 전환·오답노트)는 결과 화면을 읽었을 때만 한다.
        (8B 사이드 롱노트가 기어를 덮는 곳 등에서 곡 중간에 판정선이 안 보여 '곡 끝'으로 잡히던 문제)"""
        self.log("songend", round(t, 2))
        self._end_t = t
        self._mark(t)
        k, last = getattr(self, "_quit_t", None), self._last_hit_t()
        self._quit_t = None
        s0 = max(getattr(self, "_starts", []), default=-1e18)
        if k is not None and last is not None and s0 <= last and last - 1000.0 <= k <= t:      # F5·Esc를 누른 뒤 더 치지 않고 끝남 (화면이 어두워지는 동안의 노트는 봐줌)
            self._drop_play(t)
        if any(e[0] > t for e in self._ev68):    # 판정선이 사라진 뒤 메뉴 그림에 키를 누른 것은 증거가 아님 (6B 판이 8B로 저장되던 문제)
            self._ev68 = [e for e in self._ev68 if e[0] <= t]
            self._set68()

    # ------------------------------------------------------------ 코치 (곡이 끝난 뒤에만, 별도 스레드로)
    coach_bad = False            # 방금 곡의 오답노트를 만들다 오류가 남

    _chart_song = _chart_rep = None

    def _chart_join(self, song=None, rep=None):
        """곡 이름과 분석이 같은 판으로 모이면 채보 한 줄을 쌓음 (곡이 끝난 뒤 도는 스레드에서만)"""
        self._chart_song, self._chart_rep = song or self._chart_song, rep or self._chart_rep
        s, r = self._chart_song, self._chart_rep
        if not self.cfg.get("chart_report", True) or s is None or r is None or s[0] is None or r[1] is None or abs(s[1] - r[1]) > 3000.0 or not r[0].get("game"):
            return
        try:
            from . import similar
            similar.note_chart(r[0], s[0])
        except Exception:
            log_error("채보 쌓기")

    def coach_after_song(self):
        """끝난 곡의 오답노트를 만들어 코치 기록(coach_history.json)에 남긴다. 플레이 중에는 부르지 않는다."""
        if getattr(self, "_coach_busy", False):
            self._coach_again = True
            return
        self._coach_busy = True

        def work():
            try:
                while True:
                    self._coach_again = False
                    rep, adv, st = self.coach_make()
                    self.coach_bad = False
                    if rep is not None:
                        self.coach_last = (rep, adv)
                        self._chart_join(rep=(rep, st))
                    if not self._coach_again:
                        break
            except Exception:
                self.coach_bad = True
                log_error("오답노트")
            finally:
                self._coach_busy = False

        threading.Thread(target=work, daemon=True).start()

    NOTE_WAIT = 130000.0         # 캡처가 결과 화면을 찾는 시간(2분)이 지나, 늦게 읽히거나 중간에 나간 판으로 버려질 일이 없을 때

    def note_unread(self, now):
        """결과 화면을 못 읽어 기록만 남은 판도 오답노트 통계에 넣는다 (전에는 [오답노트 열기]를 누른 판만 들어갔음). 치는 중에는 안 함"""
        if getattr(self, "_coach_busy", False) or self.in_song():
            return
        for e in getattr(self, "_earlies", []):
            if e.get("noted") or e.get("done") or not e.get("path") or now - e["b"] < self.NOTE_WAIT:
                continue
            e["noted"] = self._coach_busy = True
            import threading
            threading.Thread(target=self._note_file, args=(e,), daemon=True).start()
            return

    def _note_file(self, e):
        from . import coach, record
        try:
            c, songs = replay_raw(e["path"])
            n = 0
            for sg in record.own_song(e["path"], songs):
                a, b = float(sg["start"]), float(sg["end"])
                if b - a < self.MIN_PLAY_MS or self._in_zero(a) or self.zero_busy() and b >= self._zspan_a or any(abs(a - d) < 3000.0 for d in self.deleted):
                    continue
                # 게임 노트 수를 모르므로 누른 키 수와 견줌: 노트를 절반만 봤거나 그림을 노트로 본 판은 안 넣음
                # (결과까지 읽은 183판으로 확인: 제대로 읽은 180판은 모두 통과. read_note와 같은 85~110%)
                arr = sum(1 for r in e["rows"] if r[1] == "arr" and a - 500.0 <= r[0] <= b + 500.0 and r[5] >= 1.0)
                key = sum(1 for r in e["rows"] if r[1] == "key" and r[3] == 1 and a - 500.0 <= r[4] <= b + 500.0)
                if not 0.85 * key <= arr <= 1.10 * key:
                    continue
                rep = coach.from_song(sg, c)
                if rep is None:
                    continue
                with self._coach_lock:
                    if e.get("done"):                    # 그 사이 버린 판
                        return
                    if getattr(self, "coach_hist", None) is None:
                        self.coach_hist = coach.mark_partial(coach.load_history(), list(self.results), self.read_ok)
                    coach.record(self.coach_hist, rep, judge=coach.judge_of(rep), start_t=a, ts=e["when"])
                    coach.save_history(self.coach_hist)
                n += 1
            if n:
                self.record_msgs.append("결과 화면은 못 읽었지만 오답노트 통계에는 넣었어요.")
        except Exception:
            log_error("결과 못 읽은 판 통계")
        finally:
            self._coach_busy = False
            if getattr(self, "_coach_again", False):      # 그 사이 끝난 곡의 오답노트
                self._coach_again = False
                self.coach_after_song()

    def _coach_key(self):
        """오답노트 결과를 다시 써도 되는지 가르는 값: 곡(시작·끝·노트 수), 결과 화면, 설정이 모두 같으면 같은 결과"""
        g = self._last_song_hits()
        return (g and (g[0], g[1], len(g[2])), self.song_end, getattr(self, "_last_result_t", None), len(self.results),
                self.results[-1].get("ts") if self.results else None, self.active_mode(), json.dumps(self.cfg, sort_keys=True, default=str))

    def is_bad(self, g):
        """버튼을 잘못 보고 분석한 판인지"""
        return g is not None and any(a <= g[1] and g[0] <= b for a, b in self.bad_songs)

    def coach_make(self):
        """마지막 곡의 오답노트 → (보고서, 오답, 곡 시작). 곡이 끝났을 때 계산해 둔 것이 있으면 그대로 돌려준다.
        오래 걸릴 수 있어(1초 안팎) 화면 스레드에서 부르지 않는다"""
        from . import coach
        with self._coach_lock:
            key = self._coach_key()
            memo = self._coach_memo
            if memo is not None and memo[0] == key:
                return memo[1]
            rep, st = coach.from_session(self)
            adv = []
            if rep is not None:
                adv = coach.advise(rep, self.cfg)
                if getattr(self, "coach_hist", None) is None:
                    self.coach_hist = coach.mark_partial(coach.load_history(), list(self.results), self.read_ok)
                hist = self.coach_hist
                gone = st is not None and any(abs(st - d) < 3000.0 for d in self.deleted)     # 지운 판은 오답노트를 다시 열어도 통계에 안 넣음
                zr = st is not None and (self._in_zero(st) or self.zero_busy() and st >= self._zspan_a)     # 영점용으로 일부러 어긋나게 친 판도
                if not gone and not zr and not coach.read_note(rep):
                    coach.record(hist, rep, judge=coach.judge_of(rep) if rep.get("own_win") else self.judge_kind(), start_t=st)
                    coach.save_history(hist)
            out = (rep, adv, st)
            self._coach_memo = (key, out)
            return out

    deleted = ()                 # 이번에 켠 뒤 [친 곡 지우기]로 지운 판들의 시작 시각

    def delete_records(self, paths):
        """친 곡 지우기: 기록과 사진을 휴지통으로 보내고 습관 통계에서도 뺀다. 화면 스레드에서 부르지 않는다.
        반환: (지운 파일들, 못 지운 파일들, 영점 곡에서 뺄 기록들). 영점 곡은 화면 스레드가 drop_results로 뺀다"""
        import os
        from . import coach, record
        ok, bad, res = [], [], []
        with self._coach_lock:
            if getattr(self, "coach_hist", None) is None:
                self.coach_hist = coach.mark_partial(coach.load_history(), list(self.results), self.read_ok)
            out = []
            for p in paths:
                h, r = record.stats_of(p, self.coach_hist, self.results)      # 파일이 있을 때 먼저 짝을 찾음
                b = p[:-len("_raw.csv")]
                try:
                    gone = os.path.exists(p) and record.trash([p])       # 기록부터: 못 지우면 사진도 남김
                    if gone:
                        record.trash([b + ".jpg", b + ".png"])
                except Exception:
                    log_error("친 곡 지우기")
                    gone = False
                if not gone:                                  # 파일이 남았으면 통계도 그대로
                    bad.append(p)
                    continue
                ok.append(p)
                out += [h] if h is not None else []
                res += [r] if r is not None else []
            if out:
                self.deleted = tuple(self.deleted) + tuple(h["start"] for h in out)
                self.coach_hist = [h for h in self.coach_hist if not any(h is x for x in out)]
                coach.save_history(self.coach_hist)
        return ok, bad, res

    def drop_results(self, ok, res):
        """delete_records의 뒷일 (화면 스레드에서): 영점 곡에서 빼고 추천을 다시 계산"""
        j = getattr(self, "_title_job", None)
        if j is not None and j["base"] + "_raw.csv" in ok:     # 지운 판의 곡 이름을 다시 읽지 않게
            self._title_job = self.title_ask = None
        if res:
            self.results = [r for r in self.results if not any(r is x for x in res)]
            save_results_later(self.results)
            self.update_zero()

    def coach_ready(self):
        """끝난 곡의 보고서를 이미 만들어 뒀으면 (보고서, 곡 시작), 아니면 None. 만드는 중이면 기다리므로 화면 스레드에서 부르지 않는다"""
        with self._coach_lock:
            memo = self._coach_memo
            if memo is None or memo[1][0] is None or memo[0] != self._coach_key():
                return None
            return memo[1][0], memo[1][2]

    def add_manual_result(self, non100):
        """결과 화면을 못 읽었을 때: 방금 끝난 곡에 '100% 아닌 개수'를 직접 넣음"""
        g = self._last_song_hits()
        m = self._song_mode(g)
        hits = g[2] if g else []
        if m is None or len(hits) < 100 or self.is_bad(g):
            return None
        rec = self._new_rec(m, hits, non100=int(non100))
        self._add_rec(rec)
        return rec

    def max_win(self):
        """맥스 판정 100% 범위 (노멀의 1/4 = ±10.42)"""
        p = self.cfg.get("fs_presets") or {}
        return float(p.get("max", round(125.0 / 3.0 / 4, 2)))

    def hard_win(self):
        """하드 판정 100% 범위 (노멀의 1/2 = ±20.83, config.json fs_presets.hard로 바꿀 수 있음)"""
        p = self.cfg.get("fs_presets") or {}
        return float(p.get("hard", round(125.0 / 3.0 / 2, 2)))

    def guess_judge(self, rec):
        """결과 화면과 노트마다의 게임 글자로 판정 종류 확인. 다른 종류일 확률이 95%를 넘을 때만 (종류, 100% 범위, (노멀, 하드, 맥스 예상 개수)),
        아니면 None(설정 그대로). 글자와 100% 아닌 개수(judge_ll)에, 12칸이 다 나온 곡은 칸 모양(judge_probs)도 곱한다. 영점은 모르는 채로 본다."""
        if rec.get("judge") not in ("normal", "hard", "max") or rec.get("non100") is None:
            return None
        e = np.asarray(rec.get("e0") or [], dtype=float) + float(rec.get("calib", 0.0))
        if len(e) < 100:
            return None
        tot = float(sum(rec["game"])) if rec.get("game") else float(len(e))
        sc = tot / len(e)                                  # 분석기가 못 잡은 노트만큼 늘려서 비교
        wins = (("normal", 125.0 / 3.0), ("hard", self.hard_win()), ("max", self.max_win()))
        pred = [float(((np.abs(e) > w) & (np.abs(e) < 190.0)).sum()) * sc for _, w in wins]
        cur = [k for k, _ in wins].index(rec["judge"])
        lp = judge_ll(rec["e0"], rec.get("lab"), rec["non100"], [w for _, w in wins])
        if rec.get("game") and len(rec["game"]) >= 12:
            lp = lp + np.log(np.array(judge_probs(rec["e0"], rec["game"], [w for _, w in wins])) + 1e-12)
        pr = np.exp(lp - lp.max())
        best = int(np.argmax(pr))
        if best == cur or pr[best] / pr.sum() < 0.95:
            return None
        return wins[best][0], round(wins[best][1], 2), tuple(int(round(v)) for v in pred)

    def judge_kind(self):
        """지금 게임 판정 종류: 100% 범위 값으로 판단 (normal / hard / max / custom)"""
        p = self.cfg.get("fs_presets") or {}
        normal = 125.0 / 3.0
        fs = float(self.cfg.get("window_ms", normal))
        for k, v in (("normal", normal), ("hard", float(p.get("hard", round(normal / 2, 2)))),
                     ("max", float(p.get("max", round(normal / 4, 2))))):
            if abs(fs - v) < 0.01:
                return k
        return "custom"

    # ------------------------------------------------------------ 버튼별 영점 (4B/5B/6B/8B 따로 쓰기)
    BTN_MODES = ("4B", "5B", "6B", "8B")

    def calib_split_on(self, m):
        return bool(m) and bool((self.cfg.get("calib_split") or {}).get(m))

    def calib_common(self):
        return float(self.cfg.get("calib_common", self.cfg.get("calib_ms", 0.0)))

    def calib_for(self, m):
        """버튼 m에서 쓸 영점: '따로 쓰기'를 켰으면 그 버튼 값(아직 없으면 공통값), 아니면 공통값"""
        if self.calib_split_on(m):
            v = (self.cfg.get("calib_btn") or {}).get(m)
            if v is not None:
                return float(v)
        return self.calib_common()

    def calib_label(self, m):
        g = self.cur_preset()
        return "%s · %s" % (g, ("%s 전용" % m) if self.calib_split_on(m) else "공통")

    PRESET_KEYS = ("judge_setting_ms", "output_setting_ms", "calib_common", "window_ms", "fs_ms")  # fs_ms는 사용자가 정한 값을 모드마다 기억만 함

    BASIC = "기본"          # 프리셋을 안 쓸 때의 설정 한 벌 (gmode_presets 안의 이름)

    def preset_on(self):
        """[프리셋 사용]: 게임 모드마다 판정·출력 타이밍과 영점을 따로 기억. 끄면 [기본] 한 벌로 모든 곡"""
        return bool(self.cfg.get("preset_on", False))

    def cur_preset(self):
        """지금 쓰는 설정 묶음 이름: 프리셋 사용이면 게임 모드, 아니면 '기본'"""
        return (self.cfg.get("game_mode") or GAME_MODES[0]) if self.preset_on() else self.BASIC

    def _swap_preset(self, old, new):
        """지금 값을 old 이름으로 저장하고 new에 저장된 값을 불러온다 (처음 쓰는 이름은 지금 값 그대로 시작)"""
        cfg = self.cfg
        P = cfg.setdefault("gmode_presets", {})
        P[old] = {k: cfg.get(k) for k in self.PRESET_KEYS}
        P[old]["calib_btn"] = dict(cfg.get("calib_btn") or {})
        p = P.get(new)
        if p:
            for k in self.PRESET_KEYS:
                if p.get(k) is not None:
                    cfg[k] = p[k]
            cfg["calib_btn"] = dict(p.get("calib_btn") or {})
        elif new == "미션":                    # 미션은 기본이 하드 판정: 처음 고를 때 100% 범위(게임이 정하는 범위)만 하드로
            cfg["window_ms"] = self.hard_win()   # (FAST/SLOW 범위는 사용자가 정하는 값이라 그대로)
        m = self.active_mode() or cfg.get("mode")
        cfg["calib_ms"] = round(self.calib_for(m), 1)
        self.update_zero()

    def switch_gmode(self, new):
        """게임 모드(프리스타일·래더 …)는 프리셋: 판정 타이밍·출력 타이밍·영점(공통 + 버튼 전용)을 모드마다 따로 기억.
        프리셋 사용 중이면 지금 모드의 값을 저장하고 새 모드 값을 불러온다. [기본]일 때는 고른 모드만 기억(값은 그대로)."""
        old = self.cur_preset()
        self.cfg["game_mode"] = new
        if self.preset_on():
            self._swap_preset(old, new)
        return old

    def set_preset_on(self, on):
        """[기본] ↔ [프리셋 사용] 바꾸기: 지금 값을 지금 묶음에 저장하고 바뀐 쪽 값을 불러온다. 바뀌었으면 True"""
        on = bool(on)
        if on == self.preset_on():
            return False
        old = self.cur_preset()
        self.cfg["preset_on"] = on
        self._swap_preset(old, self.cur_preset())
        return True

    @staticmethod
    def skip_text(want, cur):
        return "방금 곡은 %s 모드라 %s 영점 보정에 안 들어가요 (넣으려면 게임 모드 칸을 %s 쪽으로 바꿔 주세요)" % (want, cur, want)

    def gmode_hint(self, rec):
        """결과 화면으로 안 게임 모드와 지금 프리셋이 다르면 바꿔 달라는 글 (프리셋 사용 중일 때만). 없으면 ''"""
        if not rec or not self.preset_on():
            return ""
        want, cur = rec.get("gmode"), self.cfg.get("game_mode") or GAME_MODES[0]
        if not want or want == cur:
            return ""
        return "\n" + self.skip_text(want, cur)

    def set_calib(self, v, m=None):
        """영점 보정값 바꾸기: 지금 버튼이 '따로 쓰기'면 그 버튼 값, 아니면 공통값에 저장하고 바로 적용"""
        v = round(float(v), 1)
        m = m or self.active_mode() or self.cfg.get("mode")
        if self.calib_split_on(m):
            self.cfg.setdefault("calib_btn", {})[m] = v
        else:
            self.cfg["calib_common"] = v
        self.cfg["calib_ms"] = v
        lb, env = self.calib_label(m), self.cfg.setdefault("zero_env", {})
        if not self._same_env({"env": env.get(lb)}):      # 화면이 바뀐 뒤 새로 넣은 값: 예전 화면에서 맞췄다는 표시는 지움
            (self.cfg.get("zero_ok") or {}).pop(lb, None)
        env[lb] = self._env_now()

    def clear_calib(self):
        """[보정 해제(0)]: 맞췄다는 표시도 같이 지움"""
        self.set_calib(0.0)
        lb = self.calib_label(self.active_mode() or self.cfg.get("mode"))
        for k in ("zero_ok", "zero_env"):
            (self.cfg.get(k) or {}).pop(lb, None)

    def sync_calib(self):
        """지금 버튼 모드에 맞는 영점으로 맞춤 (모드가 바뀌었을 때). 바꿨으면 True"""
        m = self.active_mode()
        if m is None:
            return False
        v = round(self.calib_for(m), 1)
        if abs(v - float(self.cfg.get("calib_ms", 0.0))) > 0.05:
            self.cfg["calib_ms"] = v
            return True
        return False

    def zero_for(self, m):
        """버튼 m에 맞는 영점 추천: 따로 쓰는 버튼은 그 버튼 곡들로, 아니면 공통(따로 안 쓰는 버튼 곡들)"""
        if self.calib_split_on(m):
            return (getattr(self, "zero_btn", {}) or {}).get(m)
        return self.zero

    def after_zero(self, r):
        """영점을 마지막으로 새로 맞춘 때부터 친 곡인가. 그 전의 곡은 새로 맞춘 값을 예전 값 쪽으로 끌고 가므로 추천에 안 씀 (목록에는 남음)"""
        return float(r.get("ts", 0.0)) >= float((self.cfg.get("zero_from") or {}).get(self.calib_label(r.get("mode")), 0.0))

    def _new_zero(self, m):
        """[영점 조절하기]로 잰 값을 쓰기로 함: 이제부터 추천은 그 측정을 시작한 때부터 친 곡으로만"""
        self.cfg.setdefault("zero_from", {})[self.calib_label(m)] = float((self.cfg.get("zero_run") or {}).get("start", 0.0))
        self.update_zero()

    def update_zero(self):
        # 영점(기기 지연)은 판정 종류와 상관없으니 노멀·하드·맥스 곡을 같이 쓰되, 곡마다 그 곡의 100% 범위로 계산
        # (사용자 설정 범위로 친 곡은 게임 범위를 몰라서 뺌)
        # 게임 모드도 프리셋이라, 지금 게임 모드에서 친 곡만 (래더·버서스는 결과 화면이 없어 보통 비어 있음)
        # [기본]이면 모든 게임 모드 곡을 같이 (곡마다 그 곡의 100% 범위로 계산하니 섞어도 됨)
        g = self.cfg.get("game_mode") or GAME_MODES[0]
        pre = self.preset_on()
        normal = [r for r in self.results if r.get("use", True) and r.get("judge", "normal") in ("normal", "hard", "max")
                  and (not pre or (r.get("gmode") or GAME_MODES[0]) == g) and self.count_ok(r) and self._same_env(r)
                  and self.after_zero(r)]
        # 공통 영점: '따로 쓰기'를 켠 버튼의 곡은 뺌
        use = [r for r in normal if not self.calib_split_on(r.get("mode"))][-30:]
        self.zero = self._fit_songs("공통", use) if use else None
        if self.zero is not None:
            self.zero["n"] = len(use)
        # 버튼별 (따로 쓰기 여부와 상관없이 비교용으로 늘 계산)
        self.zero_btn = {}
        for m in self.BTN_MODES:
            rs = [r for r in normal if r.get("mode") == m][-30:]
            if not rs:
                continue
            z = self._fit_songs(m, rs)
            if z is not None:
                z["n"] = len(rs)
                self.zero_btn[m] = z

    def _env_now(self):
        """지금 화면 환경 = 마지막으로 친 곡의 것. 전용 전체 화면은 게임에서 나오면 바탕 화면 값으로 바뀌므로 지금 물어보면 틀림.
        아직 친 곡이 없으면 지금 화면 (화면 갱신마다 불리므로 3초에 한 번만 물어봄)"""
        for r in reversed(self.results):
            if r.get("env"):
                return r["env"]
        n, v = getattr(self, "_env_memo", (-1e18, None))
        now = time.monotonic()
        if now - n > 3.0:
            v = display_env(self.cfg)
            self._env_memo = (now, v)
        return v

    def _same_env(self, r):
        """지금과 같은 화면(해상도·주사율)에서 친 곡인가. 화면이 바뀌면 영점도 달라지므로 옛 곡을 섞지 않는다 (모르면 같은 것으로 봄)"""
        return env_eq(r.get("env"), self._env_now()) if r.get("env") else True

    def _fit_songs(self, name, rs):
        """fit_zero와 같은 값. 곡 목록이 지난번과 같으면 다시 계산하지 않음 (곡이 끝나면 방금 친 버튼의 목록만 바뀜)"""
        lam = self.break_rate() if any(r.get("score") is not None and r.get("non100") is None for r in rs) else None
        key = (lam, tuple((id(r), r.get("judge"), r.get("win"), r.get("non100")) for r in rs))
        memo = self.__dict__.setdefault("_fit_memo", {})
        if name not in memo or memo[name][0] != key:
            memo[name] = (key, fit_zero([self._zero_item(r) for r in rs]), rs)     # rs를 붙잡아 id가 재사용되지 않게
        z = memo[name][1]
        return dict(z) if z is not None else None

    def _zero_item(self, r):
        """영점 추천에 넣을 곡 하나: (e0, 게임 100% 아닌 개수, 게임 글자, 그 곡의 100% 범위[, 래더 점수])"""
        w = self._rec_win(r)
        if r.get("score") is not None and r.get("non100") is None:
            return (np.array(r["e0"]), None, r.get("lab"), w,
                    {"score": r["score"], "N": r.get("N"), "lam": self.break_rate()})
        return (np.array(r["e0"]), r["non100"], r.get("lab"), w)

    def predicted_out(self, rec, calib=None):
        """이 곡 기록에서 영점 보정 calib일 때 분석기의 범위 밖 개수"""
        cb = float(self.cfg.get("calib_ms", 0.0)) if calib is None else calib
        W = self._rec_win(rec)
        e = np.array(rec["e0"]) + cb
        return int((np.abs(e) > W).sum())

    # ------------------------------------------------------------ 영점 조절하기 (v0.6.2)
    # 버튼을 누른 뒤에 친 곡만 모아 1판부터 추천을 보여 주고, 맞는 범위가 ±1.5ms 안으로 좁아지면 '이제 안 바꿔도 돼요'.
    # 추천은 결과 화면을 읽은 뒤에만 계산(곡 중 부하 없음). 적용은 사용자가 [보정 적용]을 눌러야만 (자동 영점 없음).
    ZERO_DONE_HALF = 1.5       # 이만큼 좁아지면 영점 추천을 끝냄
    ZERO_NEXT_HALF = 3.0       # 이만큼 좁아지면 튜토리얼에서 [다음]으로 갈 수 있음 (영점은 계속 잼)
    ZERO_OK_HALF = 2.0         # 영점 조절 밖에서 추천을 넣었을 때 '맞춤'으로 적는 폭
    HARD_TIP_SD = 12.0

    def zero_run_on(self):
        return bool(self.cfg.get("zero_run"))

    def start_zero_run(self):
        self.cfg["zero_run"] = {"start": time.time()}
        self._zspan_a = self._pc() * 1000.0
        self.suggest = None

    def stop_zero_run(self):
        """[그만두기]: 지금 영점 그대로. 범위가 충분히 좁고 지금 값이 그 안이면 '맞춤'으로 기록"""
        if self.zero_run_on():
            # 영점을 맞추느라 일부러 빠르게·늦게 친 동안: 판정 타이밍 추천과 습관에서 뺌 (_in_zero)
            a = getattr(self, "_zspan_a", None)      # 지난번에 켜 둔 채 끈 것이면 언제부터 일부러 어긋나게 쳤는지 모름: 아무것도 안 뺌
            if a is not None:
                self._zspans = getattr(self, "_zspans", []) + [(a, self._pc() * 1000.0)]
            self._zspan_a = None
            st = self.zero_run_state()
            if st.get("near") and st.get("inside"):
                self._new_zero(st["mode"])
                self.mark_zero_ok(st["mode"])
        self.cfg.pop("zero_run", None)
        self._check_zero()

    def zero_rest(self):
        """영점은 계속 재지만 일부러 어긋나게 치는 것은 끝남: 이제부터 친 판은 판정 타이밍 추천·자동 중점·오답노트에 들어감"""
        if self.zero_run_on():
            self.cfg["zero_run"]["rest"] = True
        if self.zero_busy():
            self._zspans = getattr(self, "_zspans", []) + [(self._zspan_a, self._pc() * 1000.0)]
            self._zspan_a = None

    def zero_resume(self):
        """영점 화면으로 돌아옴: 다시 일부러 어긋나게 칠 수 있음"""
        if self.zero_run_on() and not self.zero_busy():
            self.cfg["zero_run"].pop("rest", None)
            self._zspan_a = self._pc() * 1000.0
            return True
        return False

    def zero_resting(self):
        """튜토리얼에서 추천 영점을 넣고 넘어간 뒤 조용히 더 모으는 중"""
        return self.zero_run_on() and bool(self.cfg["zero_run"].get("rest"))

    def zero_note(self, st=None):
        """영점을 재는 동안의 알림. 조용히 모으는 중이면 ±1.5 안으로 좁아졌을 때만"""
        st = st or self.zero_run_state()
        if not self.zero_resting():
            return self.zero_run_text(st)
        if not st.get("done"):
            return ""
        return "추천 영점은 %+.1f ms(±%.1f)이에요" % (st["best"], st["half"]) + (
            "\n지금 영점과 같아요. [끝내기]를 누르면 돼요" if abs(st["cur"] - st["best"]) < 0.05 else
            "\n지금은 %+.1f이에요. [보정 적용]을 누르면 추천값으로 바뀌고 끝나요" % st["cur"])

    def zero_busy(self):
        """이번에 켠 뒤로 [영점 조절하기]를 눌러 지금 맞추는 중인가 (지난번에 켜 둔 채 끈 것은 아님)"""
        return self.zero_run_on() and getattr(self, "_zspan_a", None) is not None

    def _in_zero(self, t):
        """영점을 맞추던 동안의 시각인가 (끝난 것만)"""
        return any(a <= t <= b for a, b in getattr(self, "_zspans", []))

    def _zero_songs(self, m, since=None):
        """영점 추천에 쓸 곡 (update_zero와 같은 기준: 판정 종류·프리셋·버튼별 따로 쓰기). since를 주면 그 뒤에 친 곡만"""
        g = self.cfg.get("game_mode") or GAME_MODES[0]
        pre = self.preset_on()
        rs = [r for r in self.results if r.get("use", True) and r.get("judge", "normal") in ("normal", "hard", "max")
              and (not pre or (r.get("gmode") or GAME_MODES[0]) == g) and self.count_ok(r) and self._same_env(r)
              and (self.after_zero(r) if since is None else float(r.get("ts", 0.0)) >= since)]
        if self.calib_split_on(m):
            return [r for r in rs if r.get("mode") == m]
        return [r for r in rs if not self.calib_split_on(r.get("mode"))]

    def zero_run_state(self, m=None):
        """영점 조절 중 상태: n(모은 곡), best·lo·hi(맞는 범위), half(±), done(±1.5ms 안), near(±3ms 안), cur(지금 영점), inside, amb"""
        m = m or self.active_mode() or self.cfg.get("mode")
        run = self.cfg.get("zero_run") or {}
        cur = round(self.calib_for(m), 1)
        # 화면 갱신마다 불리므로 결과가 새로 들어오거나 영점·모드가 바뀔 때만 다시 계산 (치는 중 부하 없음)
        key = (len(self.results), self.results[-1].get("ts") if self.results else None, cur, m,
               self.cur_preset(), run.get("start"), bool(self.calib_split_on(m)), self._env_now(),
               tuple(bool(r.get("use", True)) for r in self.results))     # 영점 창에서 곡을 빼고 넣은 것도 반영
        if getattr(self, "_zrun_key", None) == key:
            return dict(self._zrun_val)
        st = self._zero_run_calc(m, run, cur)
        self._zrun_key, self._zrun_val = key, st
        return dict(st)

    def _zero_run_calc(self, m, run, cur):
        rs = self._zero_songs(m, float(run.get("start", 0.0)))
        st = {"n": len(rs), "cur": cur, "mode": m}
        last = self.results[-1] if self.results else None
        g = self.cfg.get("game_mode") or GAME_MODES[0]
        if last and self.preset_on() and float(last.get("ts", 0.0)) >= float(run.get("start", 0.0)) \
                and (last.get("gmode") or GAME_MODES[0]) != g:
            st["skip"] = self.skip_text(last["gmode"], g)      # 방금 곡이 다른 게임 모드라 빠졌음을 알림 (말없이 0판으로 남던 문제)
        if not rs:
            return st
        z = fit_zero([self._zero_item(r) for r in rs])
        if z is None:
            return st
        half = (z["hi"] - z["lo"]) / 2.0
        st.update(best=round(z["best"], 1), lo=z["lo"], hi=z["hi"], half=half, amb=z.get("ambiguous"), edge=z.get("edge"), at_end=z.get("at_end"),
                  inside=z["lo"] <= cur <= z["hi"])
        sure = not st["amb"] and not st["edge"] and not st["at_end"]
        st["done"], st["near"] = half <= self.ZERO_DONE_HALF and sure, half <= self.ZERO_NEXT_HALF and sure
        # 하드 판정 안내: 판정 경계가 흔들림의 2배쯤일 때 추천이 가장 빨리 모인다 (시뮬레이션: 흔들림 12ms보다 작으면
        # 하드(±20.83)가, 크면 노멀(±41.67)이 빠름). 그래서 흔들림이 작은데 노멀로 치고 있을 때만 하드를 권함
        e = np.concatenate([np.asarray(r["e0"], float) for r in rs])
        e = e[np.abs(e - np.median(e)) < 100]
        sd = float(1.4826 * np.median(np.abs(e - np.median(e)))) if len(e) else 99.0
        st["sd"] = round(sd, 1)
        st["hard_tip"] = sd < self.HARD_TIP_SD and any(r.get("judge", "normal") == "normal" for r in rs[-3:])
        return st

    @staticmethod
    def zero_run_text(st):
        """영점 조절 중 안내 (짧게 두 줄: 길면 막대가 아래 핵심 숫자를 밀어냄). 게임 오차 = 분석기 오차(영점 전) + 영점 이므로
        추천 영점이 지금보다 크면 분석기가 게임보다 FAST 쪽으로 재고 있는 것 → 영점을 올림"""
        n = st.get("n", 0)
        if st.get("skip"):
            return st["skip"] + "\n" + Session.zero_run_text({k: v for k, v in st.items() if k != "skip"})
        if n == 0:
            return "영점 조절 중 · 쉬운 곡을 빠르게 한 판·늦게 한 판, 또는 어려운 곡 두 판 개박살 내기. 결과 화면까지 봐 주세요"
        if "best" not in st:
            return "영점 조절 중 · %d판째 · 아직 계산할 노트가 모자라요" % n
        if st.get("at_end"):
            return ("영점 조절 중 · %d판째 · 맞는 값이 %+.0f ms보다 더 %s에 있을 수 있어요\n"
                    "게임의 판정 종류(노멀·하드)와 판정 타이밍을 디맥냥이에도 똑같이 넣었는지 확인해 주세요. 맞는데도 그러면 게임의 초당 프레임 제한을 V Sync에서 Unlimit로 바꾸고 다시 해 보세요") % (
                        n, st["best"], "위" if st["best"] > 0 else "아래")
        head = "영점 조절 %d판째 · 지금 %+.1f → 추천 %+.1f (±%.1f)" % (n, st["cur"], st["best"], st["half"])
        if st.get("amb"):
            return head + "\nFAST 쪽·SLOW 쪽 값이 비슷하게 맞아서 아직 못 정했어요. 한두 판 더 쳐 주세요"
        cur = st["cur"]
        if st["done"] and st["inside"]:
            return head + "\n지금 영점 %+.1f도 맞는 범위 안이에요. 이제 안 바꿔도 돼요 ([그만두기] = 지금 값으로 끝)" % cur
        if st["inside"]:
            return head + "\n지금 영점 %+.1f도 맞는 범위 안이라 아직 안 바꿔도 돼요. 더 치면 범위가 좁아져요" % cur
        if st["done"]:
            tail = "[보정 적용]을 누르면 끝나요"
        else:
            tail = "범위가 ±%.1f ms 안으로 좁아지면 끝나요" % Session.ZERO_DONE_HALF
            if st.get("hard_tip"):
                tail += " · 흔들림이 ±%.0f ms로 작은 편이라 하드 판정으로 치면 더 빨리 모여요" % st["sd"]
        return head + "\n" + tail

    def apply_zero_run(self):
        """[보정 적용]: 추천값을 지금 영점으로. 범위가 충분히 좁으면 '맞춤'으로 기록하고 조절을 끝냄. 반환: 상태 dict"""
        st = self.zero_run_state()
        if "best" not in st or st.get("amb") or st.get("at_end"):
            return st
        self.log_zero(st["cur"], st["best"], "영점 조절 %d판 (±%.1f)" % (st["n"], st["half"]), st["mode"])
        self.set_calib(st["best"], st["mode"])
        self._new_zero(st["mode"])
        if st["done"]:
            self.mark_zero_ok(st["mode"])
            self.stop_zero_run()
        elif st.get("near"):
            self.mark_zero_ok(st["mode"])
        return st

    def log_zero(self, old, new, how, m=None):
        """영점을 추천값으로 바꿀 때마다 날짜·묶음·값을 남김 (최근 50개). 언제 얼마나 바뀌었는지 보려고"""
        m = m or self.active_mode() or self.cfg.get("mode")
        h = self.cfg.setdefault("zero_hist", [])
        h.append({"when": time.strftime("%Y-%m-%d %H:%M"), "label": self.calib_label(m), "from": round(float(old), 1),
                  "to": round(float(new), 1), "how": how, "env": display_env(self.cfg)})
        del h[:-50]

    def mark_zero_ok(self, m=None):
        m = m or self.active_mode() or self.cfg.get("mode")
        self.cfg.setdefault("zero_ok", {})[self.calib_label(m)] = time.strftime("%m-%d")
        self.cfg.setdefault("zero_env", {})[self.calib_label(m)] = self._env_now()

    def zero_status(self, m=None):
        """짧은 영점 상태: '영점 맞추는 중 (N판)' / '영점 맞춤 (날짜)' / '영점 다시 맞추기 (화면이 바뀜)' / '영점 안 맞춤'"""
        m = m or self.active_mode() or self.cfg.get("mode")
        if self.zero_run_on() and not self.zero_resting():
            return "영점 맞추는 중 (%d판)" % len(self._zero_songs(m, float(self.cfg["zero_run"].get("start", 0.0))))
        d = (self.cfg.get("zero_ok") or {}).get(self.calib_label(m))
        if d and not self._same_env({"env": (self.cfg.get("zero_env") or {}).get(self.calib_label(m))}):
            return "영점 다시 맞추기 (화면이 바뀜)"
        return ("영점 맞춤 (%s)" % d) if d else "영점 안 맞춤"

    def zero_known(self, m=None):
        """판정 타이밍을 얼마로 바꾸라고 말해도 되는가: 영점을 맞췄거나 직접 넣었고 그 뒤로 화면이 그대로일 때,
        또는 지금 화면에서 친 세 곡 이상이 지금 영점이 맞다고 할 때 (영점이 원래 0인 사람)"""
        m = m or self.active_mode() or self.cfg.get("mode")
        z = self.zero_for(m)
        if (z is not None and z.get("n", 0) >= 3 and not z.get("ambiguous") and not z.get("edge")
                and z["lo"] <= float(self.cfg.get("calib_ms", 0.0)) <= z["hi"]):
            return True
        lb = self.calib_label(m)
        if not self._same_env({"env": (self.cfg.get("zero_env") or {}).get(lb)}):
            return False
        return bool((self.cfg.get("zero_ok") or {}).get(lb)) or abs(float(self.cfg.get("calib_ms", 0.0))) > 1e-9

    def _check_zero(self):
        """결과 화면 3곡 이상 모였고, 지금 영점 보정이 95% 범위 밖이면 추천 알림"""
        z = self.zero_for(self.active_mode())
        if self.zero_run_on() or z is None or z.get("n", 0) < 3 or not self.results or float(self.results[-1].get("ts", 0.0)) <= self._zero_dismissed:
            self.suggest = None
            return
        if z.get("ambiguous") or z.get("edge"):       # (edge: 맞는 값이 찾는 범위 밖일 수 있음 = 못 구한 것) FAST 쪽 값과 SLOW 쪽 값이 비슷하게 맞음: 곡이 더 모일 때까지 추천 안 함
            self.suggest = None
            return
        cb = float(self.cfg.get("calib_ms", 0.0))
        if z["lo"] <= cb <= z["hi"]:
            self.suggest = None
            return
        self.suggest = (round(z["best"], 1), z["lo"], z["hi"], z["n"])

    # ------------------------------------------------------------ 그래프용
    SONG_GAP_MS = 6000.0
    SUSPECT_MS = 50.0

    def _mark(self, t):
        """곡이 끝나거나 시작된 표시 (쉬는 구간과 가르는 데 씀)"""
        self._marks = (getattr(self, "_marks", []) + [float(t)])[-60:]

    def _mark_start(self, t):
        self._mark(t)
        st = getattr(self, "_starts", [])
        st.append(float(t))
        self._starts = st[-60:]

    def _cut_restart(self, g, m, tot):
        """빠른 재시작(판정선이 안 사라져 곡 시작으로 안 잡힘)으로 앞에 붙은 버린 판을 뗀다: 화면에서 본 도달만으로"""
        try:
            from .coach import collect
            lo = g[0] - 9000.0
            arrs = collect(self.raw[-150000:], lo, g[1], LANES_OF.get(m, 6), live=True)[0]
            wp = [float(r[2]) for r in self.raw[-150000:] if r[1] == "wipe" and float(r[2]) >= lo]
            s0 = restart_start([x for x in _from_begin(arrs, g[0] + 1000.0) if x[0] <= g[1] + 500.0], wp, tot)
        except Exception:
            log_error("재시작 찾기")
            return g
        if s0 is None:
            return g
        hits = [h for h in g[2] if h[0] >= s0 - 500.0]
        self.log("recut", round(s0, 2), len(g[2]), len(hits))
        return (s0 - 1000.0, g[1], hits) if len(hits) >= 30 else g

    def _cut_to_game(self, hits, vals):
        """재시작(리트라이)으로 여러 판이 6초 안에 이어지면 한 곡으로 묶인다 (PUPA 4판 → 노트 3.5배).
        곡 시작 지점(판정선이 다시 나타남·키로 되살림)마다 '거기서부터의 기록 수'를 게임 판정 합계와 비교해
        가장 맞는 지점부터를 이번 곡으로 쓴다. 미션처럼 여러 곡이 한 결과면 처음부터가 가장 맞아 그대로."""
        tot = sum(int(v) for v in vals)
        t0 = _restart_cut(hits, getattr(self, "_starts", []), tot)
        best = hits if t0 is None else [h for h in hits if h[0] >= t0]
        if best is not hits:
            self.log("cut", round(best[0][0], 2), len(hits), len(best), tot)
        return best

    @staticmethod
    def count_ok(r):
        """영점 추천에 써도 되는 기록인지 (노트 수): 분석기 기록이 게임 판정 합계보다 10% 넘게 많거나
        15% 넘게 적으면 가짜 노트가 섞였거나 곡 일부만 잡힌 것 → 개수 맞추기 계산에서 뺀다 (예전 기록에도 적용)"""
        g = r.get("game")
        if not g or r.get("ladder"):
            return True
        tot = float(sum(g))
        return tot <= 0 or 0.85 * tot <= float(r.get("n", tot)) <= 1.10 * tot

    @staticmethod
    def read_ok(r):
        """노트를 제대로 읽은 판인가 (통계·판정 타이밍 추천용). BREAK는 기록에 안 들어가니 빼고 견줌: 많이 놓친 사람의 판은 덜 읽은 판이 아님"""
        g = r.get("game")
        if not g or r.get("ladder"):
            return True
        g = [int(v) for v in g]
        tot = float(sum(g))
        return tot <= 0 or 0.85 * (tot - _rsum(g)[2]) <= float(r.get("n", tot)) <= 1.10 * tot

    def _last_song_hits(self, t=None):
        """마지막 곡의 (시작, 끝, 확실한 기록들): 실제로 키를 눌러 짝지어진 기록이 6초 넘게 끊긴 곳을 곡 경계로 본다.
        (곡이 끝나고 결과 화면으로 넘어갈 때 전환 그림이 노트처럼 잠깐 잡혀도 키를 안 누르니 곡으로 안 잡힘)
        경계는 신뢰도와 상관없이 짝지어진 기록 전체로 정한다 — 롱노트만 이어지는 구간(머리가 안 보여 신뢰도 0.3)이
        6초 넘으면 곡이 둘로 잘려 결과 기록에 곡 뒷부분만 들어가던 문제(v0.3.56) 때문."""
        hs = self.all_hits()
        hs = hs if t is None else [h for h in hs if h[0] <= t]
        rt, tot = getattr(self, "_song_tot", (-1e18, 0))        # 마지막 노트 뒤에 읽은 게임 결과가 있으면 그 합계
        g = last_song(hs, getattr(self, "_marks", []), self.SONG_GAP_MS, tot if hs and hs[-1][0] <= rt else 0,
                      getattr(self, "_res_marks", []), self._seen(hs[-1][1]) if hs else None)
        if g is None:
            return None
        return g[0][0] - 1000.0, g[-1][0], [h for h in g if h[4] >= 1.0]

    def _song_mode(self, g):
        """그 곡을 실제로 친 버튼. 곡이 끝난 뒤 메뉴·결과 화면 그림에 자동 판별이 바뀌어 있을 수 있어 지금 버튼으로 정하지 않음"""
        ms = [h[1] for h in g[2]] if g else []
        return max(set(ms), key=ms.count) if ms else self.active_mode()

    def song_fs(self):
        """요약 칸용 '이번 곡' FAST/SLOW 개수: 마지막 곡(6초 넘게 끊긴 곳에서 나눔)의 확실한 기록만.
        다음 곡을 치기 시작하면 새 곡으로 넘어가 0부터 다시 센다. 반환 (FAST, SLOW, 노트 수, 예상 점수 dict) 또는 None"""
        # 인디케이터와 같은 스레드에서 0.5초마다 불리므로 가볍게: 전체 기록이 아니라 끝부분만 보고,
        # 새 기록이 없으면(결과·선곡 화면) 지난 값을 그대로 쓴다
        m = self.active_mode()
        cur = self.matchers[m].hits if m is not None else []
        js = float(self.cfg.get("judge_setting_ms", 0))
        cb = float(self.cfg.get("calib_ms", 0.0))
        fs = self.fs_range()
        key = (len(self.past), len(cur), cur[-1][0] if cur else None, m, js, cb, fs, self.seg_start,
               getattr(self, "_f5_t", None), getattr(self, "_last_result_t", None), len(self.results),
               float(self.cfg.get("window_ms", 125.0 / 3.0)))
        if getattr(self, "_song_fs_key", None) == key:
            return self._song_fs_val
        TAIL = 6000                                  # 한 곡 노트 수보다 넉넉히
        tail = self.past[-TAIL:]
        if m is not None:
            tail = tail + [(h[0], m, h[1], h[2], h[3]) for h in cur[-TAIL:] if h[0] >= self.seg_start]
        g = last_song(self._after_f5(tail), getattr(self, "_marks", []), self.SONG_GAP_MS)
        val = None
        if g:
            e = np.array([h[3] for h in g if h[4] >= 1.0], dtype=float)
            if len(e):
                j = e + js + cb
                sc = judge_score(j, float(self.cfg.get("window_ms", 125.0 / 3.0)))
                r = self.results[-1] if self.results else None
                if (r and r.get("game") and r.get("start") is not None and getattr(self, "_last_result_t", -1e18) >= g[-1][0]
                        and g[0][0] - 3000.0 <= r["start"] <= g[-1][0]):       # 결과 화면을 읽었으면 짐작(BREAK를 모름) 대신 게임 숫자로
                    if abs(self._rec_win(r) - key[-1]) < 0.05:
                        real = score_from_counts(r["game"])
                        sc = dict(real, real=True) if real else sc
                    else:                    # 게임에서 친 판정과 다른 판정을 골라 봄 (노멀로 치고 하드를 누름): 그 판정이었다면 몇 %일지. BREAK 수는 게임 것
                        sc = judge_score(j, key[-1], int(r["game"][-1]))
                val = (int((j < -fs).sum()), int((j > fs).sum()), len(j), sc)
        self._song_fs_key, self._song_fs_val = key, val
        return val

    def song_window(self, now=None):
        """그래프로 보여줄 곡의 (시작, 끝): 지금 치는 곡이 있으면 그것, 없으면 결과 화면으로 끝난 곡"""
        g = self._last_song_hits()
        if self.song_end is not None and (g is None or g[1] <= self.song_end[1] + 1.0 or len(g[2]) < 30):
            return self.song_end
        if g is None or len(g[2]) < 10:
            return None
        return g[0], g[1]

    def flow_points(self):
        """곡 흐름 그래프: [(곡 시작부터 초, 판정 기준 오차)]"""
        w = self.song_window()
        if w is None:
            return [], None
        c = self._center()
        pts = [((h[0] - w[0]) / 1000.0, h[3] - c) for h in self.all_hits() if h[4] >= 1.0 and w[0] <= h[0] <= w[1] + 1]
        return pts, (w[1] - w[0]) / 1000.0

    def pattern_bands(self):
        """곡 흐름 아래 패턴 띠: 결과 화면으로 끝난 곡의 오답노트 분석(coach_last)이 있을 때만 (플레이 중엔 계산 안 함)"""
        cl = getattr(self, "coach_last", None)
        w = self.song_window()
        if not cl or w is None or self.song_end is None or w != self.song_end:
            return None
        rep = cl[0]
        t0 = rep.get("t0") if rep else None
        if t0 is None or not (w[0] - 3000.0 <= t0 <= w[0] + 8000.0):
            return None
        key = (id(rep), w, self.cfg.get("fs_ms"), self.cfg.get("window_ms"))
        if getattr(self, "_bands_key", None) != key:
            from . import coach
            fs = float(self.cfg.get("fs_ms") or self.cfg.get("window_ms") or 125.0 / 3.0)
            self._bands_key, self._bands_val = key, coach.pattern_bands(rep, w[0], fs)
        return self._bands_val

    def density(self, bin_s=1.0):
        """밀도 그래프: 초당 노트 수 배열 (지금 모드의 레인 수 기준 도달)"""
        w = self.song_window()
        if w is None:
            return None
        m = self.active_mode()
        lanes = LANES_OF.get(m, 6) if m else 6
        ts = np.array([t for t, l in self.arr_log if l == lanes and w[0] - 500 <= t <= w[1] + 500])
        if len(ts) < 10:
            return None
        dur = max(1.0, (w[1] - w[0]) / 1000.0)
        nb = int(np.ceil(dur / bin_s)) + 1
        h, _ = np.histogram((ts - w[0]) / 1000.0, bins=nb, range=(0, nb * bin_s))
        return h / bin_s

    def flash_side(self, m, ch):
        """FAST/SLOW 글자를 띄울 쪽: 왼손 키 → 'L', 오른손 키 → 'R'"""
        g = self.cfg["modes"].get(m, {}).get("groups", {}).get(ch, "")
        if "왼" in g:
            return "L"
        if "오른" in g:
            return "R"
        if ch in ("SL", "TL"):
            return "L"
        if ch in ("SR", "TR"):
            return "R"
        keys = self.cfg["modes"].get(m, {}).get("keymap", {}).get(ch)
        if isinstance(keys, list) and len(keys) > 1:          # 5B 가운데: 실제로 누른 키로 판단
            kid = self._last_kid.get((m, ch))
            return "L" if kid is None or kid == keys[0] else "R"
        try:
            return "L" if int(ch[1:]) <= LANES_OF[m] / 2.0 else "R"
        except (ValueError, KeyError):
            return "L"

    # ------------------------------------------------------------ 인디케이터에 찍을 목록
    # 한 번 누르면 선 하나. [누른 시각, 노트 도달 시각, 누른 순간 찍은 오차, 확정 오차(아직이면 None), 노트 번호]
    # 예전에는 매 ms마다 기록 전체에서 다시 뽑아 '노트 도달 시각' 순으로 줄 세우고 맨 뒤를 메인(굵은 선)으로 그렸다.
    # 그래서 동시치기처럼 도달 시각이 거의 같은 노트는, 확정하면서 0.몇 ms만 다듬어져도 순서가 뒤집혀
    # 새로 누른 게 없는데 메인이 다른 노트 자리로 옮겨 갔다 (기록 3판에서 1,093번). → 누른 순서로 두고 바뀐 것만 고친다.
    DISP_MAX = 600

    def _disp_add(self, press, ta, e, nid, final=False):
        d = self.disp
        it = [press, ta, e, e if final else None, nid, self.auto_off()]
        i = len(d)
        while i > 0 and d[i - 1][0] > press:       # 거의 늘 맨 뒤 (늦게 확정된 옛 입력만 제자리에 끼움)
            i -= 1
        d.insert(i, it)
        if len(d) > self.DISP_MAX:
            del d[:len(d) - self.DISP_MAX // 2]
        self.disp_rev += 1

    def _disp_final(self, h):
        """확정된 기록 h = (도달, 채널, 오차, 신뢰도, 노트 번호)를 표시 목록에 반영"""
        ta, e, nid = h[0], h[2], (h[4] if len(h) > 4 else None)
        press, ok = ta + e, h[3] >= 1.0
        found = None
        for i in range(len(self.disp) - 1, -1, -1):
            it = self.disp[i]
            if it[0] < press - 1000.0:
                break
            same = abs(it[0] - press) < 1.0 and (nid is None or it[4] == nid or it[3] is None and it[4] not in self._disp_new)
            if same and (found is None or it[4] == nid):
                found = i
                if it[4] == nid:
                    break
        # 같은 노트에 다른 누름이 먼저 찍혀 있으면(짝이 바뀜) 그 선은 지운다
        if nid is not None:
            for i in range(len(self.disp) - 1, -1, -1):
                it = self.disp[i]
                if it[0] < press - 1000.0:
                    break
                if it[4] == nid and i != found and it[3] is None:
                    del self.disp[i]
                    if found is not None and i < found:
                        found -= 1
                    self.disp_rev += 1
        if found is None:
            if ok:
                self._disp_add(press, ta, e, nid, final=True)
            return
        it = self.disp[found]
        if not ok:
            del self.disp[found]
            self.disp_rev += 1
            return
        if it[3] is None or it[3] != e:
            it[1], it[3], it[4] = ta, e, nid
            self.disp_rev += 1

    def recent_presses(self, since):
        """since 이후에 누른 것 (오래된 것부터). 뒤에서부터 보므로 화면에 남은 개수만큼만 봄"""
        d = self.disp
        i = len(d)
        while i > 0 and d[i - 1][0] >= since:
            i -= 1
        return d[i:]

    def _final_nids(self, mt):
        return {h[4] for h in mt.hits[-300:]}

    def _instant(self, kid, t):
        """키를 누른 순간: 그 레인에서 판정 중심이 가장 가까운 노트를 (예상 도달 시각으로) 찾아 바로 기록"""
        m = self.active_mode()
        if m is None:
            return
        ch = self.key_to_ch[m].get(kid)
        if ch is None:
            return
        mt = self.matchers[m]
        lanes = LANES_OF[m]
        c = self._center()
        W, WE = self.match_windows()
        taken = self._final_nids(mt) | set(self.instant.keys())
        cand = {}
        for nid, (pch, tp) in self.pred.get(lanes, {}).items():
            if pch == ch:
                cand[nid] = tp
        for a in mt.arrivals.get(ch, []):
            if a[4] is not None and a[1] >= 1.0:
                cand[a[4]] = a[0]                       # 실제 도달을 이미 알면 그 값
        best, bd = None, 1e9
        for nid, ta in cand.items():
            if nid in taken:
                continue
            dd = t - (ta + c)
            if dd > W or -dd > WE:
                continue
            d = abs(dd)
            if d < bd or (d == bd and best is not None and ta < cand[best]):
                best, bd = nid, d
        if best is None:
            # 8B: 이 키 채널에 노트가 없으면, 사이드↔트리거가 바뀌어 잡힌 반대쪽 노트(SWAP_MS 안)인지 본다
            # (Matcher._swap_press와 같은 규칙. 곡이 끝나야 고치던 것을 누르는 순간 인디케이터에 바로 반영)
            alt = mt.SIDE_SWAP.get(ch) if m == "8B" else None
            if alt is None:
                return
            ac = {nid: tp for nid, (pch, tp) in self.pred.get(lanes, {}).items() if pch == alt}
            for a in mt.arrivals.get(alt, []):
                if a[4] is not None and a[1] >= 1.0:
                    ac[a[4]] = a[0]
            for nid, ta in ac.items():
                if nid in taken:
                    continue
                d = abs(t - (ta + c))
                if d <= mt.SWAP_MS and d < bd:
                    best, bd = nid, d
            if best is None:
                return
            cand, nch = ac, alt
        else:
            nch = ch
        ta = cand[best]
        if nch != ch:
            # 바꿔 짝지은 예상은 따로 둔다: 그 노트 채널 키를 나중에 누르면 그쪽이 평소처럼 이 노트를 가져가게
            # (확정 때 Matcher가 실제로 바꿔 짝지었을 때만 이 기록으로 FAST/SLOW 글자를 띄움)
            self._inst_swap[best] = (ta, m, ch, t - ta, 1.0, t)
            if len(self._inst_swap) > 300:
                self._inst_swap = dict(list(self._inst_swap.items())[-100:])
            self.log("instsw", ch, best, round(t - (ta + c), 1))
            return
        self.instant[best] = (ta, m, ch, t - ta, 1.0, t)
        self._disp_add(t, ta, t - ta, best)
        self.last_instant_t = t
        self.long_ch[ch] = best in self._long_nids or any(
            a[4] == best and a[2] for a in mt.arrivals.get(nch, []))
        j0 = t - (ta + c)
        j = j0 + self.auto_off()
        fs = self.flash_range()
        from_arrival = any(a[4] == best and a[1] >= 1.0 for a in mt.arrivals.get(nch, []))
        reliable = from_arrival or best in self.pred_ok.get(lanes, ())
        self.log("inst", ch, best, round(j0, 1), int(from_arrival), int(reliable))
        self._inst_rel[best] = reliable
        if len(self._inst_rel) > 3000:
            self._inst_rel = dict(list(self._inst_rel.items())[-1000:])
        # FAST/SLOW 글자: 스크롤을 실제로 보고 있는 중의 예상(오차 1~2ms)이면 누르는 순간 바로 띄우고,
        # 짐작으로 이어가던 구간의 예상이면 노트 도달이 확인될 때까지 기다린다 (퍼펙트인데 FAST가 뜨는 일 방지).
        mode = self.cfg.get("indicator", {}).get("flash_mode", "auto")
        if (reliable or mode == "instant") and mode != "confirmed":
            if best not in self._flashed and abs(j) > fs:
                f = ("fast" if j < 0 else "slow", t, j, self.flash_side(m, ch))
                self.flashes.append(f)
                self.disp_rev += 1
                self._flashed.add(best)
                self._inst_flash[best] = f

    # ------------------------------------------------------------ 곡 시작 되살림
    # 곡이 끝나 판정선이 사라지면 캡처는 화면에 잡히는 것을 노트로 치지 않는다 (결과·전환 화면 그림).
    # 다음 곡 시작은 '기억한 판정선 모양이 다시 보임'으로 알아내는데, 곡마다 배경(BGA)이 비치거나 기어가 바뀌면
    # 모양이 안 맞아 곡 앞부분 노트가 통째로 버려졌다 (인디케이터가 곡 시작을 못 잡음).
    # → 버린 확실한 도달이 그 레인의 게임 키 입력과 박자 맞게(±60ms) 여러 개 겹치면 곡을 치고 있는 것: 되살린다.
    # 예전에는 '3초에 4개'만 봐서, 1초에 노트 하나인 곡은 다 잡아 놓고도 16초를 버렸다 (AURORA 4B, 12-27 16:33).
    # 기록 425판: 서로 다른 키 입력 2개로도 헛시작 0번. 1개면 결과 화면 직전에 2번 → 첫 노트는 표시만 하고(_garr_show) 시작은 2개부터
    REOPEN_RULES = ((2, 10000.0), (4, 3000.0))     # (키 입력과 맞은 버린 도달 수, 최근 이만큼 ms 안에서)
    REOPEN_FRAC = 0.5          # 그리고 그동안 버린 도달의 절반 이상
    REOPEN_TOL = 60.0
    GARR_KEEP = 10000.0
    _garr_sig = None

    def on_garr(self, lanes, ch, t, conf, is_long, nid=None):
        """캡처가 '곡 끝' 상태라서 버린 확실한 도달. 되살림 직후(명령이 캡처에 닿기 전)면 그냥 받는다."""
        if t - self._reopen_t < 2000.0 and t >= self._reopen_t - 3000.0:
            self.on_arrival(lanes, ch, t, conf, is_long, nid)
            return
        self.log("garr", lanes, ch, round(t, 2), round(float(conf), 2), int(bool(is_long)), nid)
        self._garr.append((t, lanes, ch, conf, is_long, nid))
        while self._garr and t - self._garr[0][0] > self.GARR_KEEP:
            self._garr.pop(0)

    def _garr_hits(self, span=3000.0):
        """버린 도달 (최근 span ms)과, 그 하나하나에 맞는 같은 레인 키 입력 (누른 시각, 키) 또는 None. 가장 많이 맞는 버튼으로"""
        if not self._garr:
            return [], []
        last = self._garr[-1][0]
        win = [g for g in self._garr if last - g[0] <= span]
        c, tol, keys, best = self._center(), self.REOPEN_TOL, list(self._gkeys), [None] * len(win)
        for m in (self.candidates if getattr(self, "auto", False) else list(self.matchers)):
            k2c, chs = self.key_to_ch.get(m, {}), mode_channels(m)
            hit = [min((k for k in keys if abs(k[0] - g[0] - c) <= tol and k2c.get(k[1]) == g[2]),
                       key=lambda k: abs(k[0] - g[0] - c), default=None) if LANES_OF[m] == g[1] and g[2] in chs else None for g in win]
            if self._garr_n(hit) > self._garr_n(best):
                best = hit
        return win, best

    @staticmethod
    def _garr_n(hit):
        """서로 다른 키 입력이 몇 개나 맞았는지 (한 번 누른 것이 화면 그림 여러 개와 겹쳐도 하나)"""
        return len({k for k in hit if k is not None})

    def _garr_show(self, win, hit):
        """곡 시작을 확인하는 동안에도 노트에 맞게 누른 것은 인디케이터에 바로 찍는다 (표시만: 기록·통계·버튼 판별에는 안 들어감)"""
        for g, k in zip(win, hit):
            if k is not None and not any(it[0] == k[0] for it in reversed(self.disp[-20:])):
                self._disp_add(k[0], g[0], k[0] - g[0], g[5], final=True)

    def check_reopen(self, now):
        """버린 도달이 키 입력과 맞으면 그 도달들을 되살려 넣고 True (본체가 캡처에 'reopen'을 보낸다)."""
        if not self._garr or not self._gkeys or self.paused:
            return False
        sig = (self._garr[-1][0], len(self._garr), self._gkeys[-1])
        if sig == self._garr_sig:                 # 새 도달도 새 키 입력도 없음 (매 ms 불림)
            return False
        self._garr_sig = sig
        for need, span in self.REOPEN_RULES:
            win, hit = self._garr_hits(span)
            if span == self.GARR_KEEP:
                self._garr_show(win, hit)
            best = self._garr_n(hit)
            if best >= need and best >= self.REOPEN_FRAC * len(win):
                break
        else:
            return False
        i = next(i for i, k in enumerate(hit) if k is not None)
        self._garr = win = win[i:]                # 처음 맞은 노트부터: 그 앞은 선곡·전환 화면 그림일 수 있음
        last = win[-1][0]
        self.log("reopen", round(last, 2), best, len(win))
        self._mark_start(win[0][0])
        self._reopen_t = last
        self._auto_new_seg(win[0][0])
        self._replay_garr()
        return True

    def on_songstart(self, t, kind=None):
        self.log("songstart", round(t, 2), kind)
        self._mark_start(t)
        if kind != "keys":
            self._auto_new_seg(t)                # (keys는 check_reopen에서 이미 새 곡으로 시작함)
        self._end_t = None
        if kind == "reopen":
            # 도달이 1.5초 넘게 꾸준히 나와 캡처가 스스로 다시 받기 시작함: 그동안 버린 도달도 되살림
            self._reopen_t = t
            self._garr = [g for g in self._garr if t - g[0] <= 4000.0]
            self._replay_garr()
        elif kind == "judge":
            # 판정선이 다시 보이기 바로 전에 지나간 첫 노트들 (판정선은 이펙트·시작 화면에 가려 노트보다 늦게 보일 수 있음).
            # 곡이 시작된 것은 이미 확실하므로 개수는 안 따지고, 키 입력과 절반 넘게 맞을 때만 (결과·전환 화면 그림이 섞이지 않게)
            win, hit = self._garr_hits()
            n = self._garr_n(hit)
            self._garr = win if n and n >= self.REOPEN_FRAC * len(win) else []
            if self._garr:
                self.log("regarr", n, len(win))
            self._replay_garr()
        else:
            self._garr = []

    def _replay_garr(self):
        g, self._garr = sorted(self._garr, key=lambda x: x[0]), []
        if not g:
            return
        new = getattr(self, "auto", False)
        if new:                                  # 방금 새로 시작해 비어 있음: 그때 누른 키도 같이 넣어야 '놓침'이 안 됨
            old = []
            for r in reversed(self.raw):
                if r[0] < g[0][0] - 1000.0:
                    break
                if r[1] == "key" and r[4] >= g[0][0] - 500.0:
                    old.append(r)
            for r in reversed(old):
                for m, mt in self.matchers.items():
                    mt.on_key(r[2], bool(r[3]), r[4], self.key_to_ch[m].get(r[2]))
        for t, lanes, ch, conf, is_long, nid in g:
            self.on_arrival(lanes, ch, t, conf, is_long, nid)
        if new:
            for m, mt in self.matchers.items():
                mt.center, (mt.W, mt.WE) = self._center(), self.match_windows()
                mt.fs = self.fs_range()
                mt.resolve(self._pc() * 1000.0)
                self._hit_idx[m], self._ev_idx[m] = len(mt.hits), len(mt.events)      # 지나간 노트라 글자는 띄우지 않음

    def on_arrival(self, lanes, ch, t, conf, is_long, nid=None):
        self.log("arr", lanes, ch, round(t, 2), round(float(conf), 2), int(bool(is_long)), nid)   # 기록엔 잡은 그대로
        t = t + self._aoff(lanes, ch)
        if conf > 0.0:
            self.arr_log.append((t, lanes))
            if len(self.arr_log) > 40000:
                del self.arr_log[:10000]
        if conf >= 1.0:
            if self._last_arr is not None and t - self._last_arr > 4000.0:
                self.song_t0 = self._last_arr + 1000.0     # 새 곡: 변속 횟수를 새로 셈
            if self._last_arr is None or t > self._last_arr:
                self._last_arr = t
        if self.paused:
            return
        if conf >= 1.0:
            if ch[0] == "L":
                self._no_key += 1
            elif self._no_key > 0:           # 곡에서는 레인 노트가 늘 더 많음. 게임 메뉴 그림은 거의 사이드로 읽혀 거짓 안내가 떴음 (2026-12-31)
                self._no_key -= 1
            self._bl_arr += 1
        if conf <= 0.0:
            # 3프레임 이상 일정하게 움직인 적 없는 것 = 노트가 아님 (FAST/SLOW 글자 등).
            # 짝짓기에 넣으면 진짜 노트의 입력을 가로채므로 버린다.
            return
        if conf >= 1.0 and lanes == 6 and ch[0] in "TS" and self.auto:
            self._t_sure[(ch, nid)] = t          # 확실하게 잡힌 트리거·사이드 노트 (tick에서 실제로 쳤는지 봄)
        for m, mt in self.matchers.items():
            if LANES_OF[m] == lanes and ch in mode_channels(m):
                mt.on_arrival(ch, t, conf, is_long, nid)
        if conf >= 1.0:
            self._diag_arrival(ch, t)

    # ------------------------------------------------------------ 8B 진단 저장 ([설정] 탭, 기본 꺼짐)
    # 사이드(주황) 노트 때문에 가짜 노트가 생기거나 사이드 노트를 놓친 것으로 보이는 순간의 기어 화면을 PC에 저장
    # (앱 폴더 dumps/ 안 dump_<시각>_fake.npz / _sidemiss.npz). 인터넷으로 보내지 않음.
    DIAG_COVER = {"L1": "TL", "L2": "TL", "L3": "TL", "L4": "TR", "L5": "TR", "L6": "TR"}

    def _diag_on(self):
        return bool(self.cfg.get("diag_8b")) and self.active_mode() == "8B" and "8B" in self.matchers

    def _diag_arrival(self, ch, t):
        if not self._diag_on():
            return
        if ch in ("TL", "TR"):
            self._diag_side[ch].append(t)
        cv = self.DIAG_COVER.get(ch)
        if cv is None:
            return
        mt = self.matchers["8B"]
        side = mt._held.get(cv) is not None or any(abs(p - t) < 150.0 for p in self._diag_prs[cv])
        if side:
            self._diag_pend.append((t + 250.0, "fake", ch, t))

    def _diag_key(self, kid, t):
        if not self._diag_on():
            return
        ch = self.key_to_ch["8B"].get(kid)
        if ch is None:
            return
        self._diag_prs[ch].append(t)
        if ch in ("TL", "TR") and self._last_arr is not None and t - self._last_arr < 2000.0:
            self._diag_pend.append((t + 350.0, "sidemiss", ch, t))

    def _diag_check(self, now):
        if not self._diag_pend:
            return
        keep = []
        mt = self.matchers.get("8B")
        for item in self._diag_pend:
            at, kind, ch, t = item
            if now < at:
                keep.append(item)
                continue
            if mt is None or now - at > 1500.0:
                continue
            bad = False
            if kind == "fake":      # 그 레인 키는 안 눌렀는데 노트가 생김
                bad = not any(abs(p - t) < 150.0 for p in self._diag_prs[ch])
            else:                    # 사이드 키를 눌렀는데 사이드 노트가 안 잡힘
                c = mt.center
                bad = not any(abs(a + c - t) < 150.0 for a in self._diag_side[ch])
            if bad and now - self._diag_last > 1500.0:
                self._diag_last = now
                ta = t if kind == "fake" else t - mt.center
                self.log("diag", kind, ch, round(ta, 2))
                self.dump_requests.append((ta, kind))
        self._diag_pend = keep

    def on_vchg(self, lanes, t, v0, v1):
        """화면 노트 속도가 바뀜(변속) — 상태줄 표시·진단 기록용"""
        self.log("vchg", lanes, round(t, 2), round(float(v0), 4), round(float(v1), 4))
        self.vchg.append((t, lanes, v0, v1))
        if len(self.vchg) > 500:
            self.vchg = self.vchg[-300:]

    def speed_changes(self):
        """지금 곡에서 감지된 변속 횟수와 속도 범위 (지금 모드의 레인 수 기준)"""
        m = self.active_mode()
        lanes = LANES_OF.get(m, 6) if m else 6
        ev = [e for e in self.vchg if e[1] == lanes and e[0] >= self.song_t0]
        if not ev:
            return 0, None
        vs = [e[2] for e in ev] + [e[3] for e in ev]
        return len(ev), (min(vs), max(vs))

    def _new_matcher(self):
        mt = Matcher(float(self.cfg.get("match_window_ms", 150)), float(self.cfg.get("chatter_ms", 25)),
                     float(self.cfg.get("match_early_ms", 190)))
        mt.old_track = self.old_track
        return mt

    def auto_off(self):
        """자동 중점이 인디케이터 표시에 더하는 값 (ms). 꺼져 있으면 0. 짝짓기·기록·통계·추천에는 쓰지 않음"""
        return self.autoc.off(self._center()) if self.cfg.get("auto_center") else 0.0

    def _center(self):
        return -(float(self.cfg.get("judge_setting_ms", 0)) + float(self.cfg.get("calib_ms", 0.0)))

    def match_windows(self):
        """키 입력과 노트를 짝지을 최대 거리 (늦은 쪽, 이른 쪽).
        게임이 판정해 주는 범위 끝 ≈ MAX 10% 끝 = 100% 범위 + 9단계(한 단계 = 0.4 x 100% 범위) = 4.6 x 100% 범위.
        노멀(41.67)이면 191.7 → 실측 값(늦은 쪽 150, 이른 쪽 190) 그대로, 하드(20.83)면 95.8까지만 짝지음.
        (하드에서 게임이 무시하는 헛친 키를 노트에 짝지어 'FAST 160ms'처럼 크게 튄 글자가 뜨던 문제)"""
        lim = 4.6 * float(self.cfg.get("window_ms", 125.0 / 3.0))
        return (min(float(self.cfg.get("match_window_ms", 150)), lim),
                min(float(self.cfg.get("match_early_ms", 190)), lim))

    def tick(self):
        now = self._pc() * 1000.0
        o_ = int(self.cfg.get("output_setting_ms", 0))
        if o_ != self.out_hist[-1][1]:
            self.out_hist.append((now, o_))
        c = self._center()
        fw = float(self.cfg.get("window_ms", 42))
        fs, frs = self.flash_range(), self.fs_range()
        mw, mwe = self.match_windows()
        for mt in self.matchers.values():
            mt.center = c
            mt.fast_win = fw
            mt.fs, mt.ev_fs = frs, fs
            mt.W, mt.WE = mw, mwe
            mt.resolve(now)
        # 6B·8B 가리기: 확실하게 잡힌 트리거를 트리거 키로 쳤으면 8B 쪽, 사이드를 6B 사이드 키로 쳤으면 6B 쪽 증거.
        # 이 곡에서 모은 증거가 많은 쪽으로 정함 (보이기만 한 것은 안 침: 곡 시작 그림이 트리거처럼 잡히는 6B 곡이 있음.
        # 그전 노트도 6B·8B 양쪽이 다 받고 있어서 기록은 안 빠짐)
        if self.auto:
            n0 = len(self._ev68)
            for mm, c0 in (("8B", "T"), ("6B", "S")):
                mt = self.matchers.get(mm)
                if mt is None:
                    continue
                i0 = self._i68[mm][1] if mm in self._i68 and self._i68[mm][0] is mt else 0
                for h in mt.hits[i0:]:
                    if h[1][0] != c0 or len(h) < 5 or (h[1], h[4]) not in self._t_sure:
                        continue
                    # 8B에서 사이드와 트리거가 같이 나오면 같은 키가 사이드에도 맞아 보이므로, 옆에 확실한 트리거가 있으면 안 침
                    if c0 == "S" and any(k[0] == "T" + h[1][1] and abs(ta - h[0]) < mw + mwe
                                         for k, ta in self._t_sure.items()):
                        continue
                    self._ev68.append((h[0], c0))
                self._i68[mm] = (mt, len(mt.hits))
            if len(self._ev68) != n0:
                self._set68()
        # 인디케이터 반짝임: 지금 모드의 FAST/SLOW 이벤트만
        m = self.active_mode()
        if m is not None:
            mt = self.matchers[m]
            # 누르는 순간 예상(즉시값)과 확정값이 50ms 넘게 다르면 둘 중 하나가 크게 틀린 것 → 그 노트는 믿지 않음
            # (FAST/SLOW 표시 안 함, 신뢰도 0.3으로 내려 통계·인디케이터에서 뺌). 정상이면 차이는 수 ms.
            for i in range(self._hit_idx.get(m, 0), len(mt.hits)):
                h = mt.hits[i]
                nid = h[4] if len(h) > 4 else None
                iv = self.instant.get(nid) if nid is not None else None
                if (iv is not None and iv[1] == m and h[3] >= 1.0 and abs(h[0] + h[2] - iv[5]) < 3.0
                        and abs(h[2] - iv[3]) > self.SUSPECT_MS):         # 같은 키 입력인데 노트 도달 시각만 크게 다름
                    mt.hits[i] = (h[0], h[1], h[2], 0.3) + tuple(h[4:])
                    self._suspect.add(nid)
                    self.log("suspect", h[1], nid, round(iv[3] - c, 1), round(h[2] - c, 1), round(h[0], 2))
            h1 = self._hit_idx.get(m, 0)
            if h1 < len(mt.hits):
                self._disp_new = {h[4] for h in mt.hits[h1:] if len(h) > 4}   # 이번에 같이 확정된 노트들
                for h in mt.hits[h1:]:
                    self._disp_final(h)
            i0 = self._ev_idx.get(m, 0)
            press_of = {h[4]: h[0] + h[2] for h in mt.hits[self._hit_idx.get(m, 0):] if len(h) > 4}
            ao, evs = self.auto_off(), mt.events[i0:]
            if self.cfg.get("auto_center"):          # FAST/SLOW를 옮긴 가운데 기준으로 다시 고름
                evs = [("fast" if h[2] - c + ao < 0 else "slow", h[1], now, h[2] - c + ao, h[4])
                       for h in mt.hits[h1:] if len(h) > 4 and h[3] >= 1.0 and abs(h[2] - c + ao) > fs]
            for ev in evs:
                nid = ev[4] if len(ev) > 4 else None
                if nid is not None and (nid in self._flashed or nid in self._suspect):
                    continue
                # 확정 때 처음 뜨는 FAST/SLOW 글자는, 누르는 순간 같은 키 입력이 이 노트에 짝지어졌고 값도 비슷할 때만.
                # 누를 때는 다른 노트(또는 아무 노트도 아님)였는데 나중에 이 노트로 짝지어진 것 = 짝을 잘못 지은 경우가 대부분
                # (8B 실측: 이런 글자 10개 중 게임도 FAST/SLOW였던 건 2개, 'SLOW 127ms'처럼 크게 튀는 헛글자의 원인)
                if nid is not None:
                    iv = self.instant.get(nid)
                    pt = press_of.get(nid)
                    if (iv is None or pt is None or abs(iv[5] - pt) >= 3.0) and nid in self._inst_swap:
                        iv = self._inst_swap.pop(nid)      # 8B 사이드↔트리거 바꿔 짝지은 노트
                    if (iv is None or iv[1] != m or pt is None or abs(iv[5] - pt) >= 3.0
                            or abs((iv[3] - c + ao) - ev[3]) > 15.0):
                        self._flashed.add(nid)
                        self.log("noflash", ev[0], ev[1], nid, round(ev[3], 1),
                                 None if iv is None else round(iv[3] - c, 1))
                        continue
                if nid is not None:
                    self._flashed.add(nid)
                self.flashes.append((ev[0], ev[2], ev[3], self.flash_side(m, ev[1])))
                self.disp_rev += 1
                self.log("flash", ev[0], ev[1], nid, round(ev[3], 1))
            self._ev_idx[m] = len(mt.events)
            # 누르는 순간 '믿을 만한' 예상과 확정값이 10ms 넘게 다르면: 원인 진단용 화면 저장 요청
            for h in mt.hits[self._hit_idx.get(m, 0):]:
                nid = h[4] if len(h) > 4 else None
                iv = self.instant.get(nid) if nid is not None else None
                if iv is not None and self._inst_rel.get(nid) and abs(h[2] - iv[3]) > 10.0:
                    self.log("mismatch", h[1], nid, round(iv[3] - c - 0, 1), round(h[2] - c, 1), round(h[0], 2))
                    self.dump_requests.append(h[0])
            # 누르는 순간 띄운 글자가 확정값으로 보니 범위 안이면 바로 지운다
            if self._inst_flash:
                h0 = self._hit_idx.get(m, 0)
                js_c = ao - self._center()
                for h in mt.hits[h0:]:
                    f = self._inst_flash.pop(h[4], None) if len(h) > 4 else None
                    if f is not None and (abs(h[2] + js_c) <= fs or h[4] in self._suspect):
                        self.flashes = [x for x in self.flashes if x is not f]
                        self.disp_rev += 1
                        self.log("unflash", h[1], h[4], round(h[2] + js_c, 1))
                if len(self._inst_flash) > 200:
                    self._inst_flash = dict(list(self._inst_flash.items())[-50:])
            if self.cfg.get("auto_center") and not self.zero_busy():        # 영점 맞추느라 일부러 어긋나게 친 것은 안 모음
                for h in mt.hits[self._hit_idx.get(m, 0):]:
                    if h[3] >= 1.0:
                        self.autoc.add(h[2], c, fw)
            self._hit_idx[m] = len(mt.hits)
            if len(self.flashes) > 50:
                self.flashes = self.flashes[-50:]
        self._link_fstext(now)
        self._check_zero()
        try:
            self._diag_check(now)
        except Exception:
            log_error("진단용 화면 저장")
        # 오래된 즉시 기록 정리
        if self.instant and now - self._inst_clean > 500.0:      # 0.5초마다 (예전엔 매 ms마다 목록을 새로 만들었음)
            self._inst_clean = now
            self.instant = {k: v for k, v in self.instant.items() if now - v[5] < 6000}
            if self._inst_swap:
                self._inst_swap = {k: v for k, v in self._inst_swap.items() if now - v[5] < 6000}
        if len(self._flashed) > 2000:
            self._flashed = _newest(self._flashed, 500)
        if len(self._suspect) > 2000:
            self._suspect = _newest(self._suspect, 500)

    def flash_range(self):
        """글자를 띄울지 볼 가장 좁은 범위: FAST/SLOW 범위보다 좁은 판정(하드·맥스)을 고른 글자·숫자도 놓치지 않게. 무엇을 띄울지는 IndModel이 고름"""
        from .ind_state import limits
        fs = self.fs_range()
        return min([fs] + [x for x in limits(self.cfg, fs) if x is not None])

    def fs_range(self):
        v = self.cfg.get("fs_ms")
        return float(v) if v not in (None, "") else float(self.cfg.get("window_ms", 42))

    # ------------------------------------------------------------ 상태
    def active_mode(self):
        if not getattr(self, "auto", False):
            return self.candidates[0]
        n = self.lanes_guess
        if n == 6:
            return "8B" if self._is8() else "6B"
        if n in (4, 5):
            return {4: "4B", 5: "5B"}[n]
        m = self.cfg.get("mode")                 # 판별 전: 지난번(고른) 모드
        return m if m in self.matchers else next(iter(self.matchers))

    def _is8(self):
        """6레인일 때 8B인지. 직접 고른 버튼이 6B·8B면 증거가 나오기 전까지는 고른 대로"""
        if self.live and not self._ev68 and not self.cfg.get("auto_mode") and self.cfg.get("mode") in ("6B", "8B"):
            return self.cfg["mode"] == "8B"
        return self.seg_trigger

    def _set68(self):
        """모은 증거로 6B·8B를 정함"""
        a = sum(1 for e in self._ev68 if e[1] == "T")
        new = a > 0 and a >= len(self._ev68) - a
        if new == self.seg_trigger and self.cfg.get("mode") == ("8B" if new else "6B"):
            return
        self.seg_trigger = new
        self.log("is8" if new else "is6")
        if self.lanes_guess == 6:
            self.cfg["mode"] = "8B" if new else "6B"

    def on_lanes(self, n, t):
        """캡처가 내려오는 노트로 레인 수를 알아냄 (6레인은 트리거를 쳐 보기 전에는 6B). 다른 레인 수의 matcher는 버림"""
        if not self.auto:
            return None
        self.unsure = n is None
        if n is None:
            self.log("nolanes")
            return self.cfg.get("mode")          # 모드마다 받던 것은 그대로 둠: 나중에 알아내면 그때 고름
        if self.lanes_guess is not None and n != self.lanes_guess:
            self._ev68 = []
            self._t_sure.clear()                 # 레인 수가 바뀌면 노트 번호를 새로 셈
            self._flush_seg()                    # 버튼이 바뀜: 앞 버튼으로 친 기록을 먼저 옮겨 둠 (안 하면 방금 친 판이 통째로 사라짐)
        self.lanes_guess = n
        if n != 6:
            self.seg_trigger = False
        self.log("lanes", n)
        keep = {m: mt for m, mt in self.matchers.items() if LANES_OF[m] == n}
        if not keep:                             # 곡 중간에 바로잡음: 새로 받기 시작
            keep = {m: self._new_matcher() for m in MODES if LANES_OF[m] == n}
            for m in keep:
                self._hit_idx.pop(m, None)
                self._ev_idx.pop(m, None)
        self.matchers = keep
        self._take_sides(n)
        m = self.active_mode()
        self.cfg["mode"] = m
        return m

    def _take_sides(self, n):
        """레인 노트가 나오기 전에는 레인 수를 모르므로 캡처가 앞 곡의 레인 수로 보고 있다. 그동안 온 사이드·트리거는 어느 레인 수로
        보든 같은 노트인데 레인 수가 달라 버려졌다 (小緋縅 8B: 첫 4노트) → 이번 곡 것은 이 레인 수의 노트로 고쳐 키와 함께 다시 넣는다"""
        i, now = len(self.raw), self._pc() * 1000.0
        while i > 0 and now - self.raw[i - 1][0] < 30000.0 and self.raw[i - 1][1] not in ("seg", "reset", "songstart", "songend", "result"):
            i -= 1
        has = set().union(*(mode_channels(m) for m in self.matchers if LANES_OF.get(m, 6) == n))     # 4·5·6B에는 트리거가 없음
        old = [j for j in range(i, len(self.raw)) if self.raw[j][1] == "arr" and self.raw[j][2] != n
               and self.raw[j][3][0] in "TS" and self.raw[j][3] in has and self.raw[j][5] >= 1.0 and self.raw[j][4] >= self.seg_start]
        if not old:
            return
        for j in old:                            # 기록도 고쳐 두면 곡 끝 정리·다시 보기가 그대로 맞음
            r = self.raw[j]                      # 노트 번호는 음수로: 레인 수가 바뀌면 번호를 새로 세므로, 그대로 두면 같은 번호의 새 노트가 이미 친 것으로 보임
            self.raw[j] = r[:2] + (n,) + r[3:7] + (None if r[7] is None else -1 - r[7],) + r[8:]
        c = self._center()
        for m in list(self.matchers):
            mt = self._new_matcher()
            mt.center, (mt.W, mt.WE) = c, self.match_windows()
            mt.fs = self.fs_range()
            for r in self.raw[i:]:
                if r[1] == "key":
                    mt.on_key(r[2], bool(r[3]), r[4], self.key_to_ch[m].get(r[2]))
                elif r[1] == "arr" and r[2] == n and r[5] > 0 and r[3] in mode_channels(m):
                    mt.on_arrival(r[3], r[4] + self._aoff(n, r[3]), r[5], bool(r[6]), r[7])
                    if r[5] >= 1.0 and n == 6 and r[3][0] in "TS":
                        self._t_sure[(r[3], r[7])] = r[4]
                mt.resolve(r[0])
            self.matchers[m] = mt
            self._hit_idx[m], self._ev_idx[m] = len(mt.hits), len(mt.events)      # 지나간 노트라 글자는 띄우지 않음

    def _flush_seg(self):
        """지금 버튼으로 친 기록을 past로 옮김 (matcher를 버리기 전에)"""
        m = self.active_mode()
        if m in self.matchers:
            mt = self.matchers[m]
            mt.center = self._center()
            mt.resolve(self._pc() * 1000.0 + 1e6)
            self.past += self._seg_hits(m)
            for ch, c in mt.missed.items():
                self.past_missed[ch] += c

    def _auto_new_seg(self, t):
        """자동 판별: 새 곡이 시작됨 → 지금까지(지난 곡) 기록은 past로, 모든 모드로 다시 받기 시작"""
        if not getattr(self, "auto", False):
            return
        self._flush_seg()
        self.log("seg", round(t, 2))
        self.matchers = {mm: self._new_matcher() for mm in self.candidates}
        self.seg_start = t - 5000.0              # 되살리는 버린 도달(최대 4초 전)도 이번 곡으로
        self._t_sure.clear()
        self._ev68 = []
        self.unsure = False
        self.lanes_guess = None                  # 시작할 때마다 새로 봄 (앞 곡이 8B였다고 6B를 8B로 보지 않게)
        self.seg_trigger = False
        self._hit_idx = {}
        self._ev_idx = {}

    def _seg_hits(self, m):
        return [(h[0], m, h[1], h[2], h[3]) for h in self.matchers[m].hits if h[0] >= self.seg_start]

    def all_hits(self):
        m = self.active_mode()
        cur = self._seg_hits(m) if m is not None else []
        return self.past + cur

    def display_hits(self):
        """확정 기록 + 누르는 순간 기록 중 아직 확정 안 된 것"""
        m = self.active_mode()
        if m is None:
            return self.past
        mt = self.matchers[m]
        fin = self._final_nids(mt)
        extra = [v[:5] for k, v in self.instant.items() if k not in fin and v[1] == m]
        out = self.all_hits() + extra
        if extra:
            out.sort(key=lambda h: h[0])
        return out

    def missed(self):
        out = defaultdict(int, self.past_missed)
        m = self.active_mode()
        if m is not None:
            for ch, c in self.matchers[m].missed.items():
                out[ch] += c
        return out

    # ------------------------------------------------------------ 통계
    PLAY_GAP_MS = 3000.0

    def playing(self):
        """곡을 치는 중인지: 키와 짝지어진 마지막 노트가 3초 안이면 치는 중 (그동안은 무거운 추천 계산을 쉼).
        노트 도달만으로 보면 결과 화면의 움직이는 그림을 노트로 잡아 '치는 중'이 계속되는 일이 있어서,
        실제로 키를 눌러 짝지어진 기록으로 본다. 결과 화면을 읽은 뒤면 치는 중이 아님."""
        return self.in_song(self.PLAY_GAP_MS)

    def in_song(self, gap=15000.0):
        """곡 중인지 (UI용): 결과 화면을 읽은 뒤 키와 짝지어진 기록이 있고, 마지막 기록이 15초 안.
        곡 중간 쉬는 구간(몇 초)에서도 곡 중으로 봐서, 그래프·표·통계를 곡이 끝날 때(결과 화면)까지 안 그린다."""
        m = self.active_mode()
        mt = self.matchers.get(m) if m is not None else None
        if mt is None or not mt.hits:
            return False
        last = mt.hits[-1][0]
        if getattr(self, "_last_result_t", -1e18) >= last:
            return False
        return self._pc() * 1000.0 - last < gap

    def stats(self):
        """0.5초마다 불림: 기록·설정이 그대로면 지난 계산을 그대로 씀 (메인 스레드 부하 줄이기)"""
        cfg = self.cfg
        # 바뀐 게 있는지는 기록 전체를 훑지 않고 개수·마지막 기록만으로 (0.5초마다 불리므로)
        m = self.active_mode()
        cur = self.matchers[m].hits if m is not None else []
        mi = self.missed()
        key = (len(self.past), len(cur), cur[-1][0] if cur else None, cur[-1][2] if cur else None,
               self.past[-1][0] if self.past else None, self.seg_start,
               cfg.get("judge_setting_ms"), cfg.get("output_setting_ms"), cfg.get("window_ms"), cfg.get("calib_ms"),
               self.fs_range(), cfg.get("measure"), m, len(mi), sum(mi.values()),
               getattr(self, "_f5_t", None), len(getattr(self, "_zspans", [])), len(getattr(self, "_off", ())), len(self.out_hist), self.playing())
        if getattr(self, "_stats_key", None) == key:
            return self._stats_val
        self._stats_key = key
        play = key[-1]
        hits = [h for h in self.all_hits() if h[4] >= 1.0]
        if getattr(self, "_zspans", None):                # 영점을 맞추느라 일부러 어긋나게 친 판은 내 버릇이 아님
            hits = [h for h in hits if not self._in_zero(h[0])]
        for a, b in getattr(self, "_off", ()):            # 노트를 다 못 읽은 판
            hits = [h for h in hits if not a <= h[0] <= b]
        # 치는 중에는 무거운 추천 계산(판정 타이밍을 1ms씩 다 바꿔 보는 것)만 쉬고, 곡이 끝나면 다시 계산
        out = self._stats(hits, rec=not play)
        o = out["overall"]
        if play and o.get("n"):
            last = getattr(self, "_rec_last", None) or {}
            for k_, v_ in (("best_setting", int(cfg.get("judge_setting_ms", 0))), ("in_best", o.get("in_now", 0.0)),
                           ("rate_best", o.get("rate_now", 0.0)), ("margin_early", 0.0), ("margin_late", 0.0)):
                o[k_] = last.get(k_, v_)
            o["rec_stale"] = True
        elif o.get("n"):
            self._rec_last = {k_: o[k_] for k_ in ("best_setting", "in_best", "rate_best", "margin_early", "margin_late")
                              if k_ in o}
        # 이 곡(마지막 곡)만의 추천: 곡이 끝난 뒤에만 계산 (치는 중에는 None)
        out["song"] = None
        if not play:
            g = self._last_song_hits()
            gh = self._after_f5(list(g[2])) if g is not None and not self._in_zero(g[1]) else []
            if len(gh) >= 50:
                sh = self._ear_adjust(gh)
                e_ = np.array([h[3] for h in sh], dtype=float)
                out["song"] = summarize(e_, float(cfg.get("judge_setting_ms", 0)), float(cfg.get("window_ms", 42)),
                                        float(cfg.get("calib_ms", 0.0)), self.fs_range())
        self._stats_val = out
        return self._stats_val

    def _stats(self, hits, rec=True):
        cfg = self.cfg
        hits = self._ear_adjust(hits)
        js = float(cfg.get("judge_setting_ms", 0))
        win = float(cfg.get("window_ms", 42))
        b = float(cfg.get("calib_ms", 0.0))
        fs = self.fs_range()
        e = np.array([h[3] for h in hits], dtype=float)
        out = {"overall": summarize(e, js, win, b, fs, rec=rec), "groups": [], "channels": [],
               "hist": histogram(e + js + b, win=win) if len(e) else None, "mode": self.active_mode()}
        # 그룹별/채널별
        by_g, by_c = defaultdict(list), defaultdict(list)
        for t, m, ch, ee, c in hits:
            g = cfg["modes"][m]["groups"].get(ch, "기타")
            by_g[g].append(ee)
            by_c[(m, ch)].append(ee)
        for g, v in by_g.items():
            out["groups"].append((g, summarize(np.array(v), js, win, b, fs, rec=False)))
        miss = self.missed()
        for (m, ch), v in sorted(by_c.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            keys = cfg["modes"][m]["keymap"].get(ch, [])
            out["channels"].append((m, ch, keys, summarize(np.array(v), js, win, b, fs, rec=False), miss.get(ch, 0)))
        out["chatter"] = dict(self.chatter)
        return out

    def _ear_adjust(self, hits):
        """귀판정 측정: 출력 타이밍을 바꾸면 소리가 옮겨져 그 뒤 기록이 통째로 밀린다.
        바꾸기 전 기록을 '지금 출력값이었다면'으로 옮겨서 섞는다 (그래야 추천값을 적용한 순간 추천이 따라 움직이지 않음).
        출력 +x 는 소리에 맞춰 치는 시각을 x ms 앞당기는 것으로 본다 (추천식 '출력 = 지금 출력 − 판정 쪽 어긋남'과 같은 방향)."""
        if self.cfg.get("measure", "eye") != "ear" or len(self.out_hist) < 2 or not hits:
            return hits
        ts = np.array([t for t, _ in self.out_hist])
        vs = np.array([v for _, v in self.out_hist], dtype=float)
        th = np.array([h[0] for h in hits])
        oh = vs[np.searchsorted(ts, th, side="right") - 1]
        d = vs[-1] - oh
        if not d.any():
            return hits
        return [(h[0], h[1], h[2], h[3] - dd, h[4]) if dd else h for h, dd in zip(hits, d)]


    def export_raw(self, path):
        """진단용: 키 입력 / 노트 도달 / 게임 글자 원본 + 설정 요약"""
        import json
        from .config import TRACK_VER
        keys = {k: v for k, v in self.cfg.items() if k not in ("colors", "record_dir")}
        keys["track_ver"] = TRACK_VER
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["#cfg", json.dumps(keys, ensure_ascii=False)])
            w.writerow(["#colors", json.dumps(self.cfg.get("colors", {}), ensure_ascii=False)])
            for ev in self.raw:
                w.writerow(ev)

    def export_csv(self, path):
        js = float(self.cfg.get("judge_setting_ms", 0)) + float(self.cfg.get("calib_ms", 0.0))
        fs = self.fs_range()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            # 뒤 두 칸(v0.6.2): 그 노트의 FAST/SLOW 표시와 그때 쓴 FAST/SLOW 범위 (나중에 봐도 어떤 기준인지 알게)
            w.writerow(["시각(ms)", "모드", "채널", "그룹", "화면기준 오차(ms, +=빨리)", "판정기준 오차(ms, +=빨리)", "신뢰도",
                        "FAST/SLOW", "FAST/SLOW 범위(ms)"])
            for t, m, ch, e, c in self.all_hits():
                g = self.cfg["modes"][m]["groups"].get(ch, "")
                j = e + js
                w.writerow([round(t, 2), m, ch, g, round(0.0 - e, 2), round(0.0 - j, 2), c,
                            "FAST" if j < -fs else "SLOW" if j > fs else "", round(fs, 2)])


def _results_path():
    import os
    from .config import app_dir
    return os.path.join(app_dir(), "results.json")


RESULTS_MSGS = FILE_MSGS      # 기록 파일 문제 알림 (본체가 상태줄에 띄움)


def load_results():
    d = load_json(_results_path(), lambda x: isinstance(x, list)) or []
    return [r for r in d if isinstance(r, dict) and "e0" in r and "non100" in r]


_SAVE = {"n": 0, "done": 0, "lock": threading.Lock()}


def save_results_later(rs):
    """창이 멈추지 않게 따로 저장. 프로그램을 바로 꺼도 저장이 끝난 뒤에 꺼진다(daemon 아님)"""
    _SAVE["n"] += 1
    th = threading.Thread(target=_write_results, args=(_SAVE["n"], list(rs)))
    th.start()
    return th


def _write_results(n, rs):
    with _SAVE["lock"]:
        if n < _SAVE["done"]:                    # 그사이 더 새것이 저장됨 → 옛것으로 덮지 않음
            return True
        ok = save_json(_results_path(), rs)
        if ok:
            _SAVE["done"] = n
        return ok


# ------------------------------------------------------------ 저장한 기록 다시 보기
class SongView:
    """불러온 기록의 곡 하나 — 그래프 그리기에 필요한 것만 (Session과 같은 이름의 메서드)"""

    def __init__(self, song, cfg):
        self.s = song
        self.cfg = cfg
        self.song_end = (song["start"], song["end"])
        self._rep, self._lock = None, threading.Lock()

    def song_window(self, now=None):
        return self.song_end

    def flow_points(self):
        c = -(self.s["js"] + self.s["calib"])
        t0 = self.s["start"]
        pts = [((h[0] - t0) / 1000.0, h[3] - c) for h in self.s["hits"]]
        return pts, (self.s["end"] - t0) / 1000.0

    def density(self, bin_s=1.0):
        t0, t1 = self.s["start"], self.s["end"]
        ts = np.array([t for t in self.s["arr"] if t0 - 500 <= t <= t1 + 500])
        if len(ts) < 10:
            return None
        dur = max(1.0, (t1 - t0) / 1000.0)
        nb = int(np.ceil(dur / bin_s)) + 1
        h, _ = np.histogram((ts - t0) / 1000.0, bins=nb, range=(0, nb * bin_s))
        return h / bin_s

    def report(self):
        """오답노트 보고서. 한 번만 만들어 패턴 띠·오답노트·리플레이가 같이 쓴다 (0.5초쯤 걸려 화면 스레드에서 부르지 않는다)"""
        from . import coach
        with self._lock:
            if self._rep is None:
                self._rep = (coach.from_song(self.s, self.cfg),)
            return self._rep[0]

    def pattern_bands(self):
        if not hasattr(self, "_bands"):
            b = None
            try:
                from . import coach
                rep = self.report()
                fs = float(self.cfg.get("fs_ms") or self.cfg.get("window_ms") or 125.0 / 3.0)
                b = coach.pattern_bands(rep, self.s["start"], fs) if rep else None
            except Exception:
                pass
            self._bands = b
        return self._bands

    def judge_errors(self):
        c = -(self.s["js"] + self.s["calib"])
        return np.array([h[3] - c for h in self.s["hits"]])

    def table(self):
        """그래프 탭의 표와 오차 분포 (Session._stats와 같은 모양). 놓침·채터는 이 기록만으로 똑같이 셀 수 없어 None"""
        if not hasattr(self, "_table"):
            c, js, b = self.cfg, self.s["js"], self.s["calib"]
            win = float(c.get("window_ms") or 125.0 / 3.0)
            fs = float(c.get("fs_ms") or win)
            by_g, by_c = defaultdict(list), defaultdict(list)
            for h in self.s["hits"]:
                by_g[c["modes"][h[1]]["groups"].get(h[2], "기타")].append(h[3])
                by_c[(h[1], h[2])].append(h[3])

            def su(v):
                return summarize(np.array(v, dtype=float), js, win, b, fs, rec=False)
            self._table = {"groups": [(g, su(v)) for g, v in by_g.items()], "chatter": {},
                           "channels": [(m, ch, c["modes"][m]["keymap"].get(ch, []), su(v), None) for (m, ch), v in sorted(by_c.items())],
                           "hist": histogram(self.judge_errors(), win=win)}
        return self._table


RESTART_GAP = 1500.0         # 재시작하면 첫 노트까지 적어도 이만큼(ms) 빔


def _chords(arrs, tol=12.0):
    """도달 [(시각, 채널)] → 동시치기 묶음 [(시각, (레인 노트 수, 트리거 수, 사이드 수), 채널들)]"""
    out = []
    for t, c in arrs:
        if out and t - out[-1][0] <= tol:
            out[-1][1].append(c)
        else:
            out.append((t, [c]))
    return [(t, tuple(sum(1 for c in cs if c[0] == k) for k in "LTS"), cs) for t, cs in out]


def _same_begin(P, Q, n, need, lanes=False):
    """묶음 P와 Q가 같은 채보의 처음인가: 앞 n묶음의 간격과 묶음 모양(노트 수·종류)이 need 비율 넘게 같음.
    레인은 랜덤 옵션이면 판마다 섞이므로 그대로 같을 필요는 없고, lanes=True면 자리바꿈 하나로 설명되는지만 본다.
    첫 묶음을 한쪽에서 놓쳤을 수도 있어 앞 3묶음까지 맞춰 봄"""
    best = 0
    for i in range(min(3, len(P))):
        for j in range(min(3, len(Q))):
            if i and j or max(i, j) >= n:
                continue
            q = {}
            for t, k, cs in Q[j:j + 2 * n + 4]:
                q[round((t - Q[j][0]) / 15.0)] = (t - Q[j][0], k, cs)
            ok, to = 0, {}                                   # to: 앞판 레인 → 새 판에서 그 레인일 수 있는 것들
            for t, k, cs in P[i:n]:
                d = t - P[i][0]
                b = round(d / 15.0)
                z = next((q[z] for z in (b, b - 1, b + 1) if z in q and abs(q[z][0] - d) <= 15.0 and q[z][1] == k), None)
                if z is not None:
                    ok += 1
                    for c in cs:
                        to[c] = to.get(c, set(z[2])) & set(z[2])
            if not lanes or all(to.values()):
                best = max(best, ok)
    return best >= need * n


def restart_start(arrs, wipes, tot=0):
    """곡 하나로 묶인 도달 [(시각, 채널)]에서 마지막 재시작 뒤 첫 노트의 시각. 재시작이 없으면 None.
    재시작 = 1.5초 넘게 비었다가 채보가 처음부터 똑같이 다시 나옴. 그리고
      (가) 그 사이에 보이던 노트가 한꺼번에 사라진 것(wipes)을 봤거나
      (나) 앞판 전체가 8묶음 이상이고 레인 자리까지 같음 (노트가 안 보이는 순간에 재시작해 사라짐을 못 본 경우)
    키 입력은 쓰지 않는다 (못 친 판에서도 같은 답).
    tot(게임 결과의 노트 합계)는 자를 곳을 고르는 데는 안 쓰고 거부권만 가진다: 자른 뒤 도달 수가 합계에서 더 멀어지면 안 자름
    (처음 악구가 쉬었다가 똑같이 되풀이되는 곡). 합계를 모르면 말릴 것이 없으므로 (가)이고 앞판이 8묶음 이상일 때만 자른다"""
    A = sorted((x[0], x[1]) for x in arrs)
    cut = [i for i in range(1, len(A)) if A[i][0] - A[i - 1][0] > RESTART_GAP]
    ends = cut + [len(A)]

    def wiped(i):
        # 사라질 때 이미 가림선 아래에 있던 노트는 그 뒤에도 도달로 나옴 (느린 배속이면 0.5초까지)
        return i < len(A) and any(A[i - 1][0] - 600.0 < w < A[i][0] for w in wipes)
    st = 0
    for b, e in zip(cut, ends[1:]):
        P = _chords(A[st:b])
        w = wiped(b)
        Q = _chords(A[b:e] if wiped(e) else A[b:])       # 새 판도 곧 다시 재시작했으면 거기까지만 견줌
        lim = 16 if w else 200
        n = min(len(P), len(Q), lim)
        if n < min(len(P), lim) and not wiped(e):        # 뒤가 앞보다 짧게 끝남: 처음부터 다시 나온 것인지 알 수 없음
            continue
        if _same_begin(P, Q, n, 0.8 if w else 0.93, not w) and (w or tot > 0) and (n >= 8 or w and tot > 0):
            st = b
    if st and tot > 0 and abs(len(A) - st - tot) > abs(len(A) - tot):
        return None
    return A[st][0] if st else None


def _lane_seq(hs, k=16):
    """앞에서부터 k개 노트의 레인 순서 (동시치기 묶음 안은 레인 이름순 — 같은 박자 노트의 잡힌 순서 차이 무시)"""
    out, grp, t0 = [], [], None
    for h in hs[:k]:
        if t0 is not None and h[0] - t0 >= Matcher.PHANTOM_MS:
            out += sorted(grp)
            grp = []
        if not grp:
            t0 = h[0]
        grp.append(str(h[2]))
    return out + sorted(grp)


def _is_restart(hs, s0):
    """s0 앞부분이 버린 판인지: 재시작하면 곡 처음부터 다시 나오므로 앞부분과 s0 뒤가 같은 레인 순서로 시작한다"""
    a = [h for h in hs if h[0] < s0 - 1500.0]
    b = [h for h in hs if h[0] >= s0 - 1500.0]
    return len(a) >= 16 and len(b) >= 16 and _lane_seq(a) == _lane_seq(b)


def _restart_cut(hits, starts, tot):
    """재시작으로 묶인 앞판을 어디서 자를지: 곡 시작 지점(starts)과 2.5초 넘게 끊긴 곳마다 '거기서부터 노트 수'를
    게임 판정 합계 tot와 견줘 가장 맞는 곳의 시각. 자를 필요가 없으면 None"""
    if tot <= 0 or not hits:
        return None
    ts = [h[0] for h in hits]
    # 재시작이 판정선 사라짐 없이 바로 이어지면 시작 표시가 안 남으므로, 2.5초 넘게 끊긴 곳도 후보로
    cand = [s for s in starts if ts[0] < s < ts[-1]] + [b for a, b in zip(ts, ts[1:]) if b - a > 2500.0]
    off = not (0.85 * tot <= len(ts) <= 1.10 * tot)

    def err(n):
        return abs(np.log(max(n, 1) / tot))
    best, best_e = None, err(len(ts))
    for s0 in cand:
        n = sum(1 for t in ts if t >= s0 - 1500.0)
        if n < 100:
            continue
        # 노트 수가 크게 어긋났거나(예: PUPA 4판), 앞부분이 곡 처음과 똑같이 시작하는 버린 판이면
        # (결투장 8B: 10초 치고 재시작 → +9.7%라 10% 안이어서 안 잘리던 것)
        if (off and err(n) < best_e - 0.05) or (err(n) <= best_e and _is_restart(hits, s0)):
            best, best_e = s0 - 1500.0, err(n)
    return best


def _from_begin(arrs, t0):
    """도달 목록에서 첫 짝 t0이 든 묶음의 처음부터 (4초 넘게 끊긴 곳보다 앞은 다른 곡): 첫 노트들을 못 쳤어도 채보 처음을 봄"""
    i = next((k for k, x in enumerate(arrs) if x[0] >= t0 - 1.0), len(arrs))
    while 0 < i < len(arrs) and arrs[i][0] - arrs[i - 1][0] <= 4000.0:
        i -= 1
    return arrs[i:]


def _trim_restart(sg, arr_all, wipes):
    """기록 보기용 _cut_restart"""
    s0 = restart_start(_from_begin([x for x in arr_all if x[0] <= sg["end"] + 500.0], sg["hits"][0][0]), wipes,
                       sum(int(v) for v in sg["result"] or ()))
    if s0 is None:
        return
    hits = [h for h in sg["hits"] if h[0] >= s0 - 500.0]
    if len(hits) < 30:
        return
    sg["hits"], sg["start"], sg["n"], sg["trimmed"] = hits, s0 - 1000.0, len(hits), True
    for k in ("arr", "vchg"):
        sg[k] = [t for t in sg[k] if t >= s0 - 500.0]
    for k in ("arrs", "arrs_low", "keys"):
        sg[k] = [x for x in sg[k] if x[0] >= s0 - 500.0]


def _trim_song(sg, starts):
    """기록 보기용: 곡 하나에 결과 화면 판정 합계보다 노트가 훨씬 많으면(재시작이 몇 초 만에 이어져 묶임)
    곡 시작 지점(기록에 남은 곡 시작 · 2.5초 넘게 끊긴 곳)마다 '거기서부터 노트 수'를 합계와 비교해 가장 맞는 곳부터만 남긴다"""
    r = sg.get("result")
    hits = sg["hits"]
    if not r or len(hits) < 100:
        return
    a0 = _restart_cut(hits, starts, sum(int(v) for v in r))
    if a0 is None:
        return
    sg["hits"] = [h for h in hits if h[0] >= a0]
    sg["start"] = sg["hits"][0][0] - 1000.0
    sg["n"] = len(sg["hits"])
    for k in ("arr", "vchg"):
        if k in sg:
            sg[k] = [t for t in sg[k] if t >= a0 - 1000.0]
    for k in ("arrs", "arrs_low", "keys"):
        if k in sg:
            sg[k] = [x for x in sg[k] if x[0] >= a0 - 1000.0]
    sg["trimmed"] = True


def replay_raw(path):
    """[CSV 저장] 때 만든 _raw.csv를 다시 흘려 넣어 곡별 기록을 만든다.
    반환: (설정, [곡 dict: start, end, hits, arr, result, mode, js, calib, n])"""
    import json
    from . import config as C
    rows = list(csv.reader(open(path, encoding="utf-8-sig")))
    if not rows or rows[0][0] != "#cfg":
        raise ValueError("디맥냥이 진단 기록(_raw.csv)이 아니에요")
    head = json.loads(rows[0][1])
    cfg = C._merge(C.DEFAULTS, head)
    cfg["auto_mode"] = bool(head.get("auto_mode"))      # 이 칸이 없던 때의 기록은 적힌 버튼 그대로
    track_ver = int(cfg.pop("track_ver", 1))       # 예전 기록에는 없음 = 1
    clock = [0.0]
    songs = []
    res_rows = []
    lres_rows = []
    starts, wipes, marks = [], [], []            # marks: 곡이 끝나거나 시작된 표시
    ses = Session.__new__(Session)
    ses._pc = lambda: clock[0] / 1000.0      # 이 세션만 기록 속 시각으로 (프로그램의 시계는 그대로 → 다른 스레드에서 불러도 됨)
    ses.old_track = track_ver < 2
    ses.results = []
    ses.zero = None
    ses.zero_btn = {}
    ses._zero_dismissed = -1.0
    Session.__init__(ses, cfg)
    if track_ver < 3 and not head.get("precise") and not (head.get("precise_8b") and head.get("mode") in ("6B", "8B")):
        ses.old_offsets = Session.OLD_OFFSETS
    arr_all = []
    arr_full, key_all, vch_all, arr_low = [], [], [], []     # 코치(채보 다시 만들기)용: (도달, 채널, 롱노트, 레인 수) / 키 / 변속

    def harvest():
        for _ in range(3):
            clock[0] += 500.0
            ses.tick()
        m = ses.active_mode()
        gs = []
        for g in split_songs(ses.all_hits(), Session.SONG_GAP_MS):
            tot = next((sum(v) for rt, v in res_rows if g[-1][0] <= rt < g[-1][0] + 120000.0), 0)
            j = _join(gs[-1], g, tot, lambda a, b, ln=LANES_OF.get(g[0][1], 6): sum(1 for x in arr_full if x[3] == ln and a <= x[0] <= b)) if gs and _same_song(gs[-1], g, marks, res=[rt for rt, _ in res_rows] if tot > 0 else None) else None
            if j is not None:
                gs[-1] = j
            else:
                gs.append(g)
        for g in gs:
            g = [h for h in g if h[4] >= 1.0]
            if len(g) < 30:
                continue
            songs.append({"start": g[0][0] - 1000.0, "end": g[-1][0], "hits": g, "mode": g[0][1] or m,
                          "arr": [t for t in arr_all if g[0][0] - 2000 <= t <= g[-1][0] + 1000],
                          "js": float(cfg.get("judge_setting_ms", 0)), "calib": float(cfg.get("calib_ms", 0.0)),
                          "result": None, "n": len(g)})
            sg = songs[-1]
            sg["track_ver"] = track_ver
            ln = LANES_OF.get(sg["mode"], 6)
            a0, a1 = g[0][0] - 1500.0, g[-1][0] + 500.0
            sg["arrs"] = [(t, c, lg) for t, c, lg, n_ in arr_full if n_ == ln and a0 <= t <= a1]
            sg["keys"] = [k for k in key_all if a0 - 500 <= k[0] <= a1 + 500]
            sg["arrs_low"] = [(t, c, lg) for t, c, lg, n_ in arr_low if n_ == ln and a0 <= t <= a1]
            # 키로 확인돼 살아난 노트(예전 기록의 쉬기 직전 노트 등)는 노트 목록으로 옮김
            ok_ = {(h[2], round(h[0], 2)) for h in g}
            up = [x for x in sg["arrs_low"] if (x[1], round(x[0], 2)) in ok_]
            if up:
                sg["arrs"] = sorted(sg["arrs"] + up)
                sg["arrs_low"] = [x for x in sg["arrs_low"] if (x[1], round(x[0], 2)) not in ok_]
            sg["vchg"] = [t for t, n_ in vch_all if n_ == ln and a0 <= t <= a1]

    n = 0
    for r in rows[2:]:
        if len(r) < 2:
            continue
        try:
            t = float(r[0])
        except ValueError:
            continue
        clock[0] = t
        k = r[1]
        if k in ("songend", "songstart", "reopen", "result"):
            try:
                marks.append(t if k == "result" else float(r[2]))
            except (ValueError, IndexError):
                pass
        if k == "reset":
            harvest()
            ses.reset()
        elif k == "arr":
            conf = float(r[5])
            ta_ = float(r[4]) + ses._aoff(int(r[2]), r[3])     # 레인별 도달 치우침 고침 (측정 세션과 같게)
            if conf > 0:
                arr_all.append(ta_)
            if conf >= 1.0:
                arr_full.append((ta_, r[3], r[6] == "1", int(r[2])))
            elif conf > 0:
                arr_low.append((ta_, r[3], r[6] == "1", int(r[2])))
            ses.on_arrival(int(r[2]), r[3], float(r[4]), conf, r[6] == "1", r[7] if len(r) > 7 else None)
        elif k == "key":
            ses.on_key(r[2], r[3] == "1", float(r[4]))
            key_all.append((float(r[4]), r[2], r[3] == "1"))
        elif k == "vchg":
            try:
                vch_all.append((float(r[3]), int(r[2])))
            except (ValueError, IndexError):
                pass
        elif k == "wipe":
            wipes.append(float(r[2]))
        elif k == "cut":                          # 대기 화면 그림을 노트로 읽은 것 (on_cut)
            c_ = float(r[2])
            ses.on_cut(c_)
            for L_ in (arr_all, arr_full, arr_low):
                L_[:] = [x for x in L_ if (x if L_ is arr_all else x[0]) <= c_]
        elif k == "result":
            res_rows.append((t, [int(x) for x in r[2:14]]))
        elif k in ("songstart", "reopen"):        # 곡 시작 지점 (재시작으로 여러 판이 묶였을 때 자르는 데 씀)
            try:
                starts.append(float(r[2]))
            except (ValueError, IndexError):
                pass
        elif k == "lresult":
            if int(r[2]) > 0 and (len(r) < 5 or r[4] == "L"):    # 내 점수(왼쪽)만 (예전 형식: 점수, 라운드)
                lres_rows.append((t, int(r[2])))
        n += 1
        if n % 50 == 0:
            ses.tick()
    harvest()
    # 결과 화면 숫자는 그 직전에 끝난 곡에 붙인다
    for t, vals in res_rows:
        cand = [sg for sg in songs if sg["end"] <= t and t - sg["end"] < 120000.0 and sg["result"] is None]
        if cand:
            max(cand, key=lambda sg: sg["end"])["result"] = vals
    for sg in songs:                         # 화면에서 본 재시작부터 자르고
        ln = LANES_OF.get(sg["mode"], 6)
        _trim_restart(sg, sorted(x[:2] for x in arr_full if x[3] == ln), wipes)
    for sg in songs:                         # 재시작으로 여러 판이 한 곡으로 묶였으면 게임 판정 합계에 맞는 마지막 판만
        _trim_song(sg, starts)
    for t, sc in lres_rows:                  # 래더: 점수만
        cand = [sg for sg in songs if sg["end"] <= t and t - sg["end"] < 120000.0 and sg["result"] is None
                and sg.get("lscore") is None]
        if cand:
            max(cand, key=lambda sg: sg["end"])["lscore"] = sc
    songs.sort(key=lambda sg: sg["start"])
    return cfg, songs


def env_eq(a, b):
    """화면 환경 글자 둘이 같은가. 모르면 같은 것으로. 주사율은 144가 143으로 읽히기도 해서 1까지는 같은 것"""
    if not a or not b or a == b:
        return True
    (ra, _, ha), (rb, _, hb) = str(a).partition("@"), str(b).partition("@")
    try:
        return ra == rb and abs(int(ha) - int(hb)) <= 1
    except ValueError:
        return False


def display_env(cfg=None):
    """게임 화면 모니터의 해상도·주사율 문자열 (예: '1920x1080@144'). 윈도우가 아니거나 못 읽으면 None.
    결과 화면을 읽은 뒤에만 불리므로 플레이 중 부하 없음"""
    import sys
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes as wt

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32), ("DeviceString", wt.WCHAR * 128),
                        ("StateFlags", wt.DWORD), ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128)]

        class DEVMODEW(ctypes.Structure):
            _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                        ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                        ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                        ("dmDisplayOrientation", wt.DWORD), ("dmDisplayFixedOutput", wt.DWORD),
                        ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                        ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", wt.WCHAR * 32),
                        ("dmLogPixels", wt.WORD), ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD),
                        ("dmPelsHeight", wt.DWORD), ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD),
                        ("dmICMMethod", wt.DWORD), ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD),
                        ("dmDitherType", wt.DWORD), ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD),
                        ("dmPanningWidth", wt.DWORD), ("dmPanningHeight", wt.DWORD)]
        u = ctypes.windll.user32
        want = int((cfg or {}).get("monitor", 0) or 0)
        names, i, prim = [], 0, None
        while True:                                   # 바탕화면에 붙은 모니터만, 순서대로
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not u.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            if dd.StateFlags & 0x1:                   # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
                names.append(dd.DeviceName)
                if dd.StateFlags & 0x4:               # DISPLAY_DEVICE_PRIMARY_DEVICE
                    prim = dd.DeviceName
            i += 1
        # 0번 = 주 모니터 (첫 번째 이름이 주 모니터가 아닌 PC가 있음). None을 주면 윈도우가 지금 화면을 알려 줌
        dev = prim if want == 0 else names[want] if 0 <= want < len(names) else None
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not u.EnumDisplaySettingsW(dev, -1, ctypes.byref(dm)):    # ENUM_CURRENT_SETTINGS
            return None
        return "%dx%d@%d" % (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency)
    except Exception:
        return None
