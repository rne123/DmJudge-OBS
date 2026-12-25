"""인디케이터에 '무엇을 그릴지' 계산 (그리는 곳과 무관).

게임 위 오버레이(indicator.py)와 OBS 브라우저 소스(obs_server.py)가 같은 계산을 쓴다.
indicator.py가 없는 OBS판에서도 이 파일만으로 동작한다.
"""
from __future__ import annotations

import math
import time

# zone_frac: 가운데 띠(FAST/SLOW 범위)가 막대 반쪽에서 차지하는 비율 (고정 → 모양이 항상 같음)
# render: "alpha"(반투명, 기본) / "classic"(예전 방식), strength: 전체 진하기, density: 분포 곡선
DEFAULTS = {"enabled": True, "y_frac": 0.45, "zone_frac": 0.416, "seconds": 3.0,
            "width_frac": 0.45, "height": 58, "x": None, "y": None,
            "render": "alpha", "strength": 1.0, "density": True, "bg_alpha": 0.0,
            "flash_sec": 1.5, "text_scale": 1.0, "swap_colors": False,
            "bar": True}   # 막대 / FAST·SLOW 글자 / 모든 노트 ms

FS_MODES = ("off", "fs", "win")            # FAST/SLOW 글자: 표기 안 함 / 패슬 범위 밖 / 100% 범위 밖
MS_MODES = ("off", "all", "up", "fs", "win")     # ms 숫자: 표기 안 함 / 모든 노트 / 모든 노트(색은 한 단계 위 판정 기준) / 패슬 범위 밖만 / 100% 범위 밖만


def opts_of(cfg):
    d = dict(DEFAULTS)
    d.update(cfg.get("indicator", {}))
    return d


def bar_range(cfg, fs):
    """막대 양끝 ±ms = FAST/SLOW 범위 ÷ 띠 비율 (범위를 바꾸면 양끝이 자동으로 따라감)"""
    return float(fs) / max(0.1, min(0.9, float(opts_of(cfg)["zone_frac"])))


def modes_of(o):
    """(FAST/SLOW 글자 방식, ms 방식). 예전 설정(fs_text, ms_all, fs_label_win)도 그대로 읽어 옮김."""
    fm, mm = o.get("fs_mode"), o.get("ms_mode")
    if fm not in FS_MODES:
        fm = "off" if not o.get("fs_text", True) else ("win" if o.get("fs_label_win") else "fs")
    if mm not in MS_MODES:
        mm = "all" if o.get("ms_all") else ("fs" if o.get("fs_text", True) else "off")
    return fm, mm


def upper_win(cfg):
    """한 단계 위 판정의 100% 범위: 노멀이면 하드, 하드면 맥스. 맥스는 위가 없어 맥스 그대로"""
    p, n = cfg.get("fs_presets") or {}, 125.0 / 3.0
    win = float(cfg.get("window_ms", 42))
    up = [w for w in (float(p.get("hard", round(n / 2, 2))), float(p.get("max", round(n / 4, 2)))) if w < win - 0.5]
    return max(up) if up else win


def side_w(o):
    """막대 양옆 FAST/SLOW 글자 자리의 폭(px, 한쪽). 글자를 안 띄우거나 막대가 없으면 0"""
    if not o.get("bar", True) or modes_of(o)[0] == "off":
        return 0
    from .ind_render import text_mask, text_px
    P = text_px(o)
    return max(text_mask(t, P).shape[1] for t in ("FAST", "SLOW")) + 4


class IndModel:
    """세션 기록에서 지금 그릴 내용(점, 글자)을 계산. 다시 그릴 필요가 없으면 None.

    메인(굵은 선) = 가장 나중에 '누른' 것. 한 번 찍히면 다음 입력이 올 때까지 그 자리에서 움직이지 않는다.
    확정하면서 다듬어진 값(보통 1ms 이하)은 지난 선으로 넘어갈 때 반영한다."""

    REDRAW_MS = 33.0          # 흐려지는 효과만 있을 때 다시 그리는 간격
    CHORD_ARR_MS = 10.0       # 노트 도달이 이만큼 안이면 동시치기 → 함께 메인으로
    CHORD_PRESS_MS = 45.0     # (그리고 누른 시각 차이가 이만큼 안)
    # 아래 화살표 = 최근 노트 20개의 평균. 이지투온 영상(60프레임)에서 잰 방식 그대로 (보이는 모양일 뿐, 판정과 상관없음)
    AVG_N = 20
    AVG_TAU = 75.0            # 1/60초마다 남은 거리의 20%씩 다가감 = 약 0.17초에 90%
    MOVE_MS = 10.0            # 누른 순간 값이 이보다 크게 틀렸을 때만 메인을 옮김 (실측 6,700번 중 0번)

    def __init__(self, track_latency=False, slide_ms=0.0):
        self._last_sig = None
        self._last_draw = 0.0
        self._last_chk = -1e9
        self._rev = None
        self._flash_on = False
        self._avg = 0.0           # 화살표가 지금 있는 자리 (ms)
        self._a1 = 0.0            # 화살표가 갈 자리
        self._at = 0.0            # 화살표를 마지막으로 움직인 시각
        self.slide_ms = slide_ms  # 화살표가 움직이는 동안 화살표만 다시 그리는 간격 (0 = 따로 안 그림)
        self._ms_lab = None
        self._seen_t = None
        self.track_latency = track_latency     # 누른 순간 → 화면 표시 지연 기록 (한 곳에서만)

    def invalidate(self):
        self._last_sig = None
        self._last_chk = -1e9

    def idle(self, ses):
        """새로 찍을 것도, 흐려짐을 다시 그릴 때도 아님 → 아무 계산도 하지 않아도 됨 (매 ms 불리므로 먼저 확인)"""
        now = time.perf_counter() * 1000.0
        return ses.disp_rev == self._rev and now - self._last_chk < self.REDRAW_MS and not self._slide_due(now)

    def _slide_due(self, now):
        return self.slide_ms > 0 and self._avg != self._a1 and now - self._at >= self.slide_ms

    def _slide(self, now):
        """아래 화살표를 갈 자리로 조금 옮긴다. 새 노트가 없으면 그 자리에 멈춰 있음"""
        d = (self._a1 - self._avg) * math.exp(-max(0.0, now - self._at) / self.AVG_TAU)
        self._avg = self._a1 if abs(d) < 0.1 else self._a1 - d
        self._at = now

    def _aim(self, ses, js):
        """화살표가 갈 자리 = 이번 곡 최근 노트 20개의 평균"""
        es = [it[2] if it[3] is None else it[3] for it in ses.disp[-self.AVG_N:] if it[1] > ses.song_t0]
        if es:
            m = sum(es) / len(es) + js
            if abs(m - self._a1) > 0.05:
                self._a1 = m

    def frame(self, cfg, ses, force=False, moving=False):
        if not force and not moving and self.idle(ses):
            return None
        o = opts_of(cfg)
        now = time.perf_counter() * 1000.0
        if not force and not moving and ses.disp_rev == self._rev and now - self._last_chk < self.REDRAW_MS:
            self._slide(now)            # 새로 찍을 것은 없고 화살표만 움직이는 중 → 화살표만 다시 그림
            return {"arrow": True, "avg": self._avg}
        self._last_chk, self._rev = now, ses.disp_rev
        js = float(cfg.get("judge_setting_ms", 0)) + float(cfg.get("calib_ms", 0.0))
        win = float(cfg.get("window_ms", 42))
        span = float(o["seconds"]) * 1000.0
        FL = max(0.2, float(o.get("flash_sec", 1.5))) * 1000.0   # 글자 표시 시간 (사용자 설정)
        look = max(span, FL)
        fs = ses.fs_range()
        fm, mm = modes_of(o)
        if mm == "up":                       # 모든 노트 ms와 같고, 숫자에 색이 붙는 기준만 다름
            mm, o["ms_col"] = "all", upper_win(cfg)
        lab_lim = None if fm == "off" else (max(fs, win) if fm == "win" else fs)   # FAST/SLOW 글자가 뜨는 기준
        ms_lim = None if mm in ("off", "all") else (max(fs, win) if mm == "win" else fs)  # ms 숫자가 뜨는 기준
        items = ses.recent_presses(now - look)
        vis = []                                                # [(오차, 누른 뒤 경과)] 오래된 것부터
        last = lab_new = None                                   # 가장 최근 노트 / 가장 최근의 범위 밖 노트
        n_main = 0                                              # vis 뒤쪽 몇 개가 메인인지 (동시치기면 여러 개)
        if items:
            top = items[-1]
            k = len(items) - 1
            while k > 0 and top[0] - items[k - 1][0] <= self.CHORD_PRESS_MS \
                    and abs(top[1] - items[k - 1][1]) <= self.CHORD_ARR_MS:
                k -= 1
            for i, it in enumerate(items):
                e = it[2]
                if it[3] is not None and (i < k or abs(it[3] - it[2]) > self.MOVE_MS):
                    e = it[3]
                j, age = e + js, max(0.0, now - it[0])
                if lab_lim is not None and abs(j) > lab_lim:
                    lab_new = ("fast" if j < 0 else "slow", it[0])
                if age <= span:
                    vis.append((j, age))
                    n_main += i >= k
            last = (j, age)
        newest_t = items[-1][0] if vis else None
        if mm != "all" or (last is not None and last[1] >= FL):
            last = None
        # 모든 노트 ms: FAST/SLOW는 다음 FAST/SLOW가 나올 때까지 유지 (노트가 멈추면 숫자와 같이 사라짐)
        if last is None:
            self._ms_lab = None
        else:
            if lab_new is not None and (self._ms_lab is None or lab_new[1] >= self._ms_lab[1]):
                self._ms_lab = lab_new
            # FAST/SLOW 글자는 다음 노트가 와도 남아 있되, 자기가 뜬 뒤 "ms 글자 초"가 지나면 사라짐
            lab, lab_age = None, None
            if self._ms_lab is not None:
                lab_age = now - self._ms_lab[1]
                if lab_age < FL:
                    lab = self._ms_lab[0]
                else:
                    lab_age = None
            last = (last[0], last[1], lab, lab_age)
        fl = [(f[0], now - f[1], f[2] if len(f) > 2 else None,
               f[3] if len(f) > 3 else ("L" if f[0] == "fast" else "R"))
              for f in ses.flashes if 0 <= now - f[1] < FL]
        # 모든 노트 ms가 아니면: 범위 밖으로 친 노트마다 손 쪽에 잠깐 (글자·숫자는 각자 기준을 넘을 때만)
        from .ind_render import flash_parts
        fl2 = []
        for x in fl:
            jv = x[2]
            show_lab = lab_lim is not None and (jv is None or abs(jv) > lab_lim)
            show_ms = ms_lim is not None and jv is not None and abs(jv) > ms_lim
            if show_lab or show_ms:
                # (…, 붙인 글자(막대 없을 때), 옆에 띄울 FAST/SLOW, 위에 띄울 ms)
                fl2.append(x[:4] + (flash_parts(x[0], jv, show_lab, show_ms), flash_parts(x[0], jv, show_lab, False),
                                    flash_parts(x[0], jv, False, show_ms)))
        fl = fl2
        # 왼손에서 난 것은 왼쪽, 오른손은 오른쪽에. 같은 쪽에서는 가장 최근 것만 (겹치지 않게)
        side_last = {}
        for x in fl:
            if x[3] not in side_last or x[1] < side_last[x[3]][1]:
                side_last[x[3]] = x
        fl = list(side_last.values())
        if mm == "all":
            if o.get("bar", True):      # 모든 노트 ms: 숫자는 막대 위 하나, FAST/SLOW는 친 손 쪽 옆에
                fl = [x[:4] + (x[5], x[5], "") for x in fl if x[5]]
                if last is not None:
                    last = (last[0], last[1], None, None)
            else:                       # 막대가 없으면 FAST/SLOW를 숫자 옆에 붙여 보여줌
                fl = []
        # 새 노트가 찍혔는지만 비교 (경과 시간은 넣지 않음 → 흐려지는 효과는 33ms마다만 다시 그림)
        sig = (len(vis), n_main, newest_t, vis[-1][0] if vis else None, ses.disp_rev, len(fl), js, win, fs, o.get("ms_col"), o["zone_frac"], o["seconds"],
               last[0] if last else None, last[2] if last else None, o.get("bar", True), fm, mm,
               o.get("fade", "weak"), o.get("text_fade", "end"),
               o.get("text_scale", 1.0), o.get("swap_colors", False))
        # 점이 있으면 흐려지는 효과 때문에 계속 다시 그린다 (없을 때는 한 번만)
        busy = bool(vis) or bool(fl) or self._flash_on or last is not None or self._avg != self._a1
        if not force and not moving and sig == self._last_sig and (not busy or now - self._last_draw < self.REDRAW_MS):
            return None
        self._flash_on = bool(fl) or last is not None
        if moving and not force and now - self._last_draw < 100:
            return None
        self._slide(now)
        self._aim(ses, js)
        self._last_sig = sig
        self._last_draw = now
        if self.track_latency:
            lt = ses.last_instant_t
            if lt is not None and lt != self._seen_t:
                self._seen_t = lt
                ses.lat.append(now - lt)
                if len(ses.lat) > 200:
                    del ses.lat[:100]
        return {"vis": vis, "R": bar_range(cfg, fs), "fs": fs, "win": win, "fl": fl, "o": o,
                "FL": FL, "last": last, "span": span, "n_main": n_main, "avg": self._avg}
