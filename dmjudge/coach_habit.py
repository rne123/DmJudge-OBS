"""누적 습관: 곡마다 잰 값을 쌓아 두고, 여러 곡에서 꾸준히 나오는 버릇만 찾아 조언 (2026-12-26)

재는 것 = 어디서(패턴·버튼·손·자리) × 어떻게(빠름/늦음, 들쭉날쭉, 놓침, 크게 벗어남, 들어갈 때, 이어질수록, 순서 뒤바뀜, 뭉개짐).
곡 하나의 값은 채보와 그날 상태에 따라 다르므로, 노트 수가 아니라 '곡끼리 얼마나 다른가'를 오차로 본다.
그래서 몇 곡에서만 크게 나온 것은 빠지고, 여러 곡에서 같은 쪽으로 나온 것만 남는다."""
import math
from collections import defaultdict

import numpy as np

from .coach_text import PAT_TEXT, _OUT_CTX_TEXT

MIN_SONGS = 5         # 이만큼은 쌓여야 습관이라고 말함
Z = 3.5               # 우연이 아니라고 볼 확실성 (약 1/2000)
MS = 3.0              # 이보다 작은 치우침은 고칠 거리로 안 봄 (여러 곡 합쳐 보기와 같은 값)
RATIO = 1.5           # 놓침·크게 벗어남·순서: 다른 노트보다 이만큼은 많아야
WIDE = math.log(1.2)  # 들쭉날쭉: 다른 노트보다 흔들림이 1.2배는 넘어야
RECENT = 10           # 요즘 곡에서도 그런지 볼 곡 수
FLOW = ("stair", "trill", "stream", "drrr", "pillstream", "dstair", "laser", "burger")     # 덩어리로 이어지는 패턴
OLD_MS = ("chord_lane_", "chord_lr", "hold_", "long_press", "jack_drift", "burst", "hand", "lane_")   # 곡 요약에 전부터 있던 값 중 쓰는 것


# ------------------------------------------------------------------ 곡 하나에서 재기
def _runs(xs, gap=250.0):
    out = []
    for x in xs:
        if out and x["t"] - out[-1][-1]["t"] <= gap:
            out[-1].append(x)
        else:
            out.append([x])
    return out


def measure(rep):
    """보고서 → {"ms": {이름: [평균 차이 ms, 개수]}, "sd": {이름: [흔들림 비율의 로그, 개수]},
    "rt": {이름: [일어난 수, 볼 수 있던 수, 예상 수]}}. ms는 + = 늦게"""
    from . import coach
    notes = sorted(rep.get("notes") or [], key=lambda x: x["t"])
    ms, sds, rt = {}, {}, {}
    res = {"ms": ms, "sd": sds, "rt": rt}
    hit = [x for x in notes if x["e"] is not None]
    if len(hit) < 30:
        return res
    win = float(rep["win"])
    pat = {id(x): coach._note_pat(x)[1] for x in notes}
    side = {id(x): coach._side(x) for x in notes}
    mid = float(np.mean([x["e"] for x in hit]))
    by = defaultdict(list)
    for x in hit:
        by[x["ch"]].append(x["e"])
    off = {c: float(np.mean(v)) if len(v) >= 30 else mid for c, v in by.items()}      # 버튼마다의 평소 치우침
    y = {id(x): x["e"] - off[x["ch"]] for x in hit}                                  # 그걸 뺀 값: 패턴 비교에 버튼 버릇이 안 섞이게

    def put(k, v, least=5):
        if len(v) >= least:
            ms[k] = [round(float(np.mean(v)), 2), len(v)]

    def wide(k, a, b, least=20):
        if len(a) >= least and len(b) >= least:
            sds[k] = [round(math.log(max(1.0, coach._stats(a)["sd"]) / max(1.0, coach._stats(b)["sd"])), 3), len(a)]

    P = defaultdict(list)
    for x in notes:
        P[pat[id(x)]].append(x)
    for p, xs in P.items():
        v = [y[id(x)] for x in xs if id(x) in y]
        o = [y[id(x)] for x in hit if pat[id(x)] != p]
        if p != "single" and len(v) >= 8 and len(o) >= 30:
            mo = float(np.mean(o))
            put("tm|" + p, [a - mo for a in v], 8)
            wide("sd|" + p, v, o)
            mp = float(np.mean(v))
            for f, q in (("lane", lambda x: x["ch"]), ("side", lambda x: side[id(x)])):      # 그 패턴 안에서 어느 버튼·손이
                g = defaultdict(list)
                for x in xs:
                    if id(x) in y:
                        g[q(x)].append(y[id(x)])
                if len(g) > 1:
                    for k, w in g.items():
                        if f == "lane" or k in ("왼손", "오른손"):
                            put("tm|%s|%s|%s" % (p, f, k), [a - mp for a in w], 8)
        if p in FLOW:                                                            # 들어갈 때 · 이어질수록
            ent, run_ = [], []
            for r in _runs(xs):
                w = [y.get(id(x)) for x in r]
                if len(r) < 4 or sum(a is not None for a in w) < 4:
                    continue
                b = [a for a in w[1:] if a is not None]
                if w[0] is not None:
                    ent.append(w[0] - float(np.mean(b)))
                if len(b) >= 7:
                    run_.append(float(np.mean(b[-3:]) - np.mean(b[:3])))
            put("in|" + p, ent, 3)
            put("go|" + p, run_)
    # 순서 뒤바뀜 · 뭉개짐: 옆 레인으로 이어지는 노트 (평소 흔들림만으로 일어날 수를 빼고 봄)
    E = np.array([x["e"] for x in hit], float)
    rnd = np.random.RandomState(0)
    dif = np.sort(np.concatenate([E - E[rnd.permutation(len(E))] for _ in range(8)]))
    cdf = lambda v: float(np.searchsorted(dif, v)) / len(dif)
    for p in ("stair", "stream", "drrr"):
        f, c, n, ef, ec = 0, 0, 0, 0.0, 0.0
        for r in _runs(P.get(p, [])):
            for a, b in zip(r, r[1:]):
                g = b["t"] - a["t"]
                if a["e"] is None or b["e"] is None or g <= coach.CHORD_TOL or a["ch"] == b["ch"]:
                    continue
                d = g + b["e"] - a["e"]
                n, f, c = n + 1, f + (d < 0), c + (0 <= d < 0.35 * g)
                pf = cdf(-g)
                ef, ec = ef + pf, ec + cdf(-0.65 * g) - pf
        if n >= 10:
            rt["flip|" + p], rt["mash|" + p] = [int(f), n, round(ef, 3)], [int(c), n, round(ec, 3)]
    # 계단: 꺾이는 노트, 손마다 방향
    st = P.get("stair", [])
    turn = [x for x in st if "turn" in x["tags"]]
    flat = [y[id(x)] for x in st if id(x) in y and "turn" not in x["tags"]]
    if len(flat) >= 10:
        put("tm|turn", [y[id(x)] - float(np.mean(flat)) for x in turn if id(x) in y], 3)
        for h in ("왼손", "오른손"):
            for s, nm in ((1, "오른쪽"), (-1, "왼쪽")):
                put("dir|%s|%s" % (h, nm), [y[id(x)] - float(np.mean(flat)) for x in st
                                            if id(x) in y and side[id(x)] == h and (x.get("sd") or 0) * s > 0], 5)
    # 자리: 쉰 뒤 · 빠른 덩어리 처음/끝 · 변속 · 섞인 박자 · 빽빽한 곳
    rest = [x for x in notes if x.get("bp") is not None and x["bp"] >= 1.0]
    spot = {"rest": rest, "run_in": [x for x in notes if x.get("fn") and not x.get("fp")],
            "run_out": [x for x in notes if x.get("fp") and not x.get("fn")]}
    for t in ("bpm", "mixed", "burst", "axis"):
        spot[t] = [x for x in notes if t in x["tags"]]
    ym = float(np.mean(list(y.values())))
    for k, xs in spot.items():
        v, ids = [y[id(x)] for x in xs if id(x) in y], {id(x) for x in xs}
        if k != "burst":                                                         # 빽빽한 곳의 빠름/늦음은 전부터 재던 값으로
            put("tm|@" + k, [a - ym for a in v], 5)
        wide("sd|@" + k, v, [a for i, a in y.items() if i not in ids])
    # 버튼·손마다 들쭉날쭉
    for c in by:
        wide("sd|lane|" + c, [y[id(x)] for x in hit if x["ch"] == c], [y[id(x)] for x in hit if x["ch"] != c])
    hs = {h: [y[id(x)] for x in hit if side[id(x)] == h] for h in ("왼손", "오른손")}
    wide("sd|side|왼손", hs["왼손"], hs["오른손"], 50)
    # 곡의 처음·뒤, 실수 뒤
    if len(hit) >= 200:
        e = np.array([y[id(x)] for x in hit])
        k = len(e) // 3
        wide("sd|@start", list(e[:40]), list(e[40:]))
        wide("sd|@end", list(e[-k:]), list(e[:k]))
        ms["tm|@end"] = [round(float(e[-k:].mean() - e[:k].mean()), 2), k]
        bad = [i for i, x in enumerate(notes) if x["e"] is None or abs(x.get("er", x["e"])) > win]
        bs = set(bad)
        af = {j for i in bad for j in range(i + 1, i + 7)} - bs
        be = {j for i in bad for j in range(i - 6, i)} - bs
        af, be = af - be, be - af
        a = [abs(y[id(x)]) for i, x in enumerate(notes) if i in af and id(x) in y]
        b = [abs(y[id(x)]) for i, x in enumerate(notes) if i in be and id(x) in y]
        if len(a) >= 10 and len(b) >= 10:
            sds["sd|@after"] = [round(math.log(max(0.5, float(np.mean(a))) / max(0.5, float(np.mean(b)))), 3), len(a)]
    ms["tm|@all"] = [round(mid, 2), len(hit)]

    # 놓침 (분석기 놓침을 믿을 수 있는 곡만) · 크게 벗어남(100% 밖)
    first = [r[0] for r in _runs(st) if len(r) >= 5]
    groups = {"turn": turn, "in_stair": first}
    groups.update({"@" + k: v for k, v in spot.items()})
    for x in notes:
        p, c = pat[id(x)], x["ch"]
        for k in (p, "lane|" + c) + ((p + "|lane|" + c,) if p != "single" else ()):
            groups.setdefault(k, []).append(x)
    far = lambda x: x["e"] is not None and abs(x.get("er", x["e"])) > win
    what = [("out", hit, far)] + ([("miss", notes, lambda x: x["e"] is None)] if coach.miss_trust(rep) else [])
    for w, base, is_ in what:
        rate = {None: sum(map(is_, base)) / len(base)}
        for k, xs in groups.items():
            xs = xs if w == "miss" else [x for x in xs if x["e"] is not None]
            if not xs:
                continue
            a, r0 = sum(map(is_, xs)), rate[None]
            if k.count("|") == 2:                                                # 패턴 안의 버튼은 그 패턴의 비율과 비교
                q = k.split("|")[0]
                r0 = max(r0, rate.setdefault(q, sum(map(is_, groups[q])) / max(1, len(groups[q]))))
            if k.count("|") < 2 or len(xs) >= 10:
                rt["%s|%s" % (w, k)] = [int(a), len(xs), round(len(xs) * r0, 3)]
    return res


# ------------------------------------------------------------------ 여러 곡 합치기
def _tq(nu, z=Z):
    """곡 수가 적을 때 더 엄격하게: 정규분포 z와 같은 확률의 t 값"""
    return z + (z ** 3 + z) / (4.0 * nu) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96.0 * nu ** 2)


def _mean_test(v, least):
    """[(값, 개수)] → 평균 (작거나 꾸준하지 않으면 None)"""
    if len(v) < MIN_SONGS:
        return None
    d, n = np.array([a for a, _ in v], float), np.array([b for _, b in v], float)
    w = n / (n + np.median(n))                               # 노트가 아주 많은 한 곡이 다 정하지 않게
    m = float((w * d).sum() / w.sum())
    se = math.sqrt(float((w ** 2 * (d - m) ** 2).sum()) * len(v) / (len(v) - 1)) / float(w.sum())
    if abs(m) < least or abs(m) < _tq(len(v) - 1) * se:
        return None
    r = v[-RECENT:]
    now = float(np.average([a for a, _ in r], weights=[b for _, b in r]))
    return m if now * m > 0 and abs(now) >= 0.5 * abs(m) else None      # 요즘은 안 그러면 뺌


def _rate_test(v):
    """[(일어난 수, 볼 수 있던 수, 예상)] → (모두, 볼 수 있던 수, 예상) 또는 None"""
    from .coach import _pois_sf
    v = [x for x in v if x[1] > 0]
    k, n, ex = (float(sum(x[i] for x in v)) for i in range(3))
    if len(v) < MIN_SONGS or k < 5 or sum(x[0] > 0 for x in v) < 4 or k < RATIO * ex or k - ex < 0.1 * len(v):
        return None
    r = np.array([x[0] - x[2] for x in v], float)
    se = math.sqrt(float(((r - r.mean()) ** 2).sum()) * len(r) / (len(r) - 1))
    if r.sum() < 2.5 * se or _pois_sf(int(k), max(1e-6, ex)) > 1.0 / 2000:
        return None
    c = v[-RECENT:]
    return (int(k), int(n), ex) if sum(x[0] for x in c) >= sum(x[2] for x in c) else None


def songs(hist, mode):
    """습관 값을 재 둔 같은 버튼 곡들"""
    return [h for h in hist or [] if h.get("mode") == mode and h.get("hb")]


def _gather(hist, mode):
    H = songs(hist, mode)
    V = {"ms": defaultdict(list), "sd": defaultdict(list), "rt": defaultdict(list)}
    for h in H:
        for k, v in (h.get("ms") or {}).items():             # [차이, 오차, 개수]
            if k.startswith(OLD_MS):
                V["ms"][k].append((v[0], v[2]))
        for t in V:
            for k, v in ((h.get("hb") or {}).get(t) or {}).items():
                V[t][k].append(tuple(v))
    return H, V


def find(hist, mode, cfg=None):
    """쌓인 기록 → 습관 [{"id", "group", "title", "why", "todo", "score"}] (고치면 이득이 큰 순서). score = 곡마다 덜 틀릴 노트 수쯤"""
    from . import coach
    H, V = _gather(hist, mode)
    if len(H) < MIN_SONGS:
        return []
    sd0 = float(np.median([h["sd"] for h in H]))
    po = lambda m, s: coach._pout(m, s, 20.8)                 # 하드 판정이라면 밖으로 나갈 비율
    out = []

    def add(id_, t, why, score):
        if t and t[2]:
            out.append(dict(id=id_, group=t[0], title=t[1], why=why, todo=t[2], score=score))
    for k, v in V["ms"].items():
        m = _mean_test(v, MS)
        if m is None:
            continue
        n = sum(b for _, b in v)
        add(k, _ms_text(k, m, mode, cfg), "%d곡 중 %d곡에서 · 평균 %.1f ms %s" % (
            len(v), sum(a * m > 0 for a, _ in v), abs(m), "늦게" if m > 0 else "빨리"), (po(m, sd0) - po(0.0, sd0)) * n / len(H))
    for k, v in V["sd"].items():
        m = _mean_test(v, WIDE)
        if m is None or (m < 0 and k != "sd|side|왼손"):
            continue
        add(k, _sd_text(k, m, mode, cfg), "%d곡 중 %d곡에서 · 흔들림이 다른 노트의 %.1f배" % (len(v), sum(a * m > 0 for a, _ in v), math.exp(abs(m))),
            (po(0.0, sd0 * math.exp(abs(m))) - po(0.0, sd0)) * sum(b for _, b in v) / len(H))
    for k, v in V["rt"].items():
        r = _rate_test(v)
        if not r:
            continue
        a, n, ex = r
        w = k.split("|")[0]
        why = ("%s칸 중 %d번 (%d곡 중 %d곡)" % (format(n, ","), a, len(v), sum(x[0] > 0 for x in v)) if w in ("flip", "mash") else
               "%d곡에서 %d번 · 다른 노트보다 %s 많음" % (len(v), a, "%.1f배" % (a / ex) if ex >= 1 else "훨씬"))
        add(k, _rt_text(k, mode, cfg), why, (a - ex) / len(H) * (3.0 if w == "miss" else 1.0))
    out.sort(key=lambda x: -x["score"])
    return out


def short(F, n=5):
    """첫 화면에 보일 것: 같은 이야기를 여러 번 하지 않게 묶음마다 하나 (그다음 두 번째 것들)"""
    seen, a, b = defaultdict(int), [], []
    for x in F:
        seen[x["group"]] += 1
        (a if seen[x["group"]] == 1 else b if seen[x["group"]] == 2 else []).append(x)
    return (a + b)[:n]


# ------------------------------------------------------------------ 글
SPOT = {"rest": "쉬었다 들어가는 첫 노트", "run_in": "빠른 구간 첫 노트", "run_out": "빠른 구간 마지막 노트", "bpm": "변속 직후",
        "mixed": "박자가 섞인 곳", "burst": "빽빽한 구간", "axis": "축 연타", "start": "곡 시작 부분", "end": "곡 후반", "after": "실수한 직후"}
SLOW = "이 부분만 연습 모드에서 느린 속도로 반복하세요."


def _pn(p):
    from .coach import PAT_SHORT
    return {"turn": "계단이 꺾이는 곳", "in_stair": "계단 첫 노트"}.get(p) or PAT_SHORT.get(p, p)


def _group(p):
    return {"turn": "계단", "in_stair": "계단", "chord2": "동치", "chord3": "동치", "pill": "알약", "pillstream": "알약"}.get(p, _pn(p))


def _who(f, k, mode, cfg):
    from .coach import lane_label
    return k if f == "side" else lane_label(mode, k, cfg)


def _pt(p, late):
    return PAT_TEXT.get(p, PAT_TEXT["stream"])["late" if late else "early"][1]


def _spot_todo(k, late):
    if k in _OUT_CTX_TEXT:
        return _OUT_CTX_TEXT[k]["late" if late else "early"][1]
    if k in PAT_TEXT:
        return _pt(k, late)
    return {"burst": ["비슷하게 빽빽하지만 쉬운 곡에서 정확히 치는 연습을 하세요."], "start": ["첫 곡 전에 쉬운 곡으로 손을 풀고, 첫 노트 전부터 박자를 세세요."],
            "end": ["후반에 힘이 들어가면 손목을 풀고, 긴 곡은 쉬었다 치세요."], "after": ["틀린 노트는 버리고 바로 다음 박자만 보세요."]}.get(k, [SLOW])


def _ms_text(k, m, mode, cfg):
    """→ (묶음, 제목, 할 일들)"""
    from . import coach
    late = m > 0
    lb, no = ("늦게", "늦음") if late else ("빨리", "빠름")
    q = k.split("|")
    if q[0] == "in":
        return _group(q[1]), "%s에 %s 들어감" % (_pn(q[1]), lb), (
            ["보이고 나서 손을 내지 말고, 첫 노트를 박자로 맞춰 들어가세요."] if late else
            ["첫 노트를 덮치지 말고 판정선에 닿을 때 누르세요. 첫 노트가 맞으면 나머지는 따라와요."])
    if q[0] == "go":
        return _group(q[1]), "%s 뒤로 갈수록 %s" % (coach.josa(_pn(q[1]), "이가"), "밀림" if late else "빨라짐"), (
            ["뒤로 갈수록 힘이 들어가요. 짧게 끊어서 힘을 뺀 채 끝까지 가는 연습을 하세요."] if late else
            ["뒤로 갈수록 달려요. 박자를 세면서 마지막 노트까지 같은 간격으로 치세요."])
    if q[0] == "dir":
        return "계단", "%s으로 %s으로 가는 계단이 %s" % (q[1], q[2], no), ["%s만으로 %s 방향 계단을 느리게, 간격을 똑같이 치는 연습을 하세요." % (q[1], q[2])]
    if q[0] == "tm":
        if q[1] == "@all":
            return "영점", "모든 노트를 고르게 %s 침" % lb, ["손 버릇이 아니라 설정일 수 있어요. [판정선]의 판정 타이밍 추천을 확인하세요."]
        if q[1] == "@end":
            return "곡 후반", "곡 후반으로 갈수록 %s" % ("밀림" if late else "빨라짐"), _spot_todo("end", late)
        if q[1][0] == "@":
            return SPOT[q[1][1:]], "%s에서 %s 침" % (SPOT[q[1][1:]], lb), _spot_todo(q[1][1:], late)
        if q[1] == "turn":
            return "계단", "계단이 꺾이는 노트를 %s 침" % lb, _pt("turn", late)
        if len(q) == 4:
            w = _who(q[2], q[3], mode, cfg)
            return _group(q[1]), "%s에서 %s 너무 %s" % (_pn(q[1]), coach.josa(w, "이가"), no), (
                ["%s만으로 같은 리듬을 느리게 치면서 늦는 만큼 미리 준비하세요." % w] if late else
                ["%s 먼저 튀어나가요. 느린 속도에서 다른 노트를 기다렸다 치는 연습을 하세요." % coach.josa(w, "이가")])
        return _group(q[1]), "%s %s 침" % (coach.josa(_pn(q[1]), "을를"), lb), _pt(q[1], late)
    ti, _, todo = coach._mname(k, m, mode, cfg)
    g = "동치" if k.startswith("chord") else "버튼 " + k[5:] if k.startswith("lane_") else "손" if k == "hand" else "롱잡" if k.startswith("hold") else \
        "빽빽한 구간" if k == "burst" else "연타"
    return g, ti.replace("일찍", "빨리"), todo


def _sd_text(k, m, mode, cfg):
    q = k.split("|")
    if q[1] == "side":
        h = "왼손" if m > 0 else "오른손"
        return "손", "%s이 더 들쭉날쭉함" % h, ["%s만 쓰는 쉬운 패턴을 일정한 간격으로 치는 연습을 하세요." % h]
    if q[1] == "lane":
        w = _who("lane", q[2], mode, cfg)
        return "버튼 " + q[2], "%s 판정이 들쭉날쭉함" % w, ["이 버튼이 섞인 패턴을 느리게, 같은 간격으로 연습하세요."]
    if q[1][0] == "@":
        return SPOT[q[1][1:]], "%s에서 판정이 들쭉날쭉함" % SPOT[q[1][1:]], _spot_todo(q[1][1:], True)
    return _group(q[1]), "%s에서 판정이 들쭉날쭉함" % _pn(q[1]), ["이 패턴이 많은 쉬운 곡에서 정확히 치는 연습을 하세요."]


def _rt_text(k, mode, cfg):
    q = k.split("|")
    if q[0] == "flip":
        return _group(q[1]), "%s 순서대로 못 침" % _obj(q[1]), ["손을 한 번에 쓸어내리지 말고, 손가락 하나하나를 세면서 느리게 치세요."]
    if q[0] == "mash":
        return _group(q[1]), "%s 동시치기처럼 뭉갬" % _obj(q[1]), ["노트 사이 간격이 들리도록 하나씩 끊어 치세요."]
    did = "자주 놓침" if q[0] == "miss" else "자주 크게 벗어남"
    if q[1] == "single":
        return None                                          # 패턴 밖 노트는 고칠 거리가 없음
    if q[1] == "lane":
        w = _who("lane", q[2], mode, cfg)
        return "버튼 " + q[2], "%s에서 %s" % (w, did), ["키가 걸리거나 덜 눌리지 않는지 먼저 보고, 이 버튼이 섞인 패턴을 느리게 연습하세요."]
    if q[1][0] == "@":
        return SPOT[q[1][1:]], "%s에서 %s" % (SPOT[q[1][1:]], did), _spot_todo(q[1][1:], True)
    if len(q) == 4:
        return _group(q[1]), "%s에서 %s %s" % (_pn(q[1]), _who("lane", q[3], mode, cfg), did), [SLOW]
    return _group(q[1]), "%s에서 %s" % (_pn(q[1]), did), [SLOW]


def _obj(p):
    from .coach import josa
    return josa(_pn(p), "을를")


def lines(hist, mode, cfg=None, full=False):
    """오답노트에 넣을 글. 첫 화면은 5개까지 할 일 하나씩, 자세히는 모두"""
    H = songs(hist, mode)
    L = [("h", "내 습관 · %s %d곡" % (mode, len(H)))]
    if len(H) < MIN_SONGS:
        return L + [("p", "%s %d곡만 더 치면 습관을 알려 드려요." % (mode, MIN_SONGS - len(H)))]
    F = find(hist, mode, cfg)
    if not F:
        return L + [("p", "여러 곡에서 꾸준히 되풀이되는 버릇은 안 보여요.")]
    for i, x in enumerate(F if full else short(F)):
        L.append(("t", "%d. %s" % (i + 1, x["title"])))
        L.append(("k", "기록", x["why"]))
        for j, d in enumerate(x["todo"] if full else x["todo"][:1]):
            L.append(("k", "이렇게 고치기" if j == 0 else "", d))
    return L
