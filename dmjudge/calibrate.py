"""플레이 영역 / 판정선 지정 도구 + 실시간 인식 미리보기 (OpenCV 창).
OpenCV 창 제목은 한글이 깨지므로 제목은 짧은 영어로 두고, 안내는 한글을 그림으로 그려 화면 위에 붙인다 (v0.6.2).
"""
from __future__ import annotations

import time

import cv2
import numpy as np



def _closed(win):
    """창 오른쪽 위 X로 닫았는지 (OpenCV는 X를 눌러도 루프가 계속 그리면 창을 다시 만든다)"""
    try:
        return cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1
    except cv2.error:
        return True


def _destroy(win):
    """창을 확실히 닫는다 (destroyWindow 뒤에 이벤트를 몇 번 처리해야 실제로 사라짐)"""
    try:
        cv2.destroyWindow(win)
    except cv2.error:
        pass
    for _ in range(5):
        cv2.waitKey(1)

def _select(win, view):
    """영역 끌기. cv2.selectROI는 X로 닫아도 창을 다시 만들어서 직접 받음. 반환 (x, y, w, h) 또는 None (X·Esc·C = 취소)"""
    st = {"a": None, "b": None, "on": False}
    H, W = view.shape[:2]

    def mouse(ev, x, y, flags, _):
        p = (min(max(x, 0), W - 1), min(max(y, 0), H - 1))
        if ev == cv2.EVENT_LBUTTONDOWN:
            st.update(a=p, b=p, on=True)
        elif st["on"] and ev in (cv2.EVENT_MOUSEMOVE, cv2.EVENT_LBUTTONUP):
            st.update(b=p, on=ev == cv2.EVENT_MOUSEMOVE)
    cv2.imshow(win, view)
    cv2.setMouseCallback(win, mouse)
    cv2.waitKey(1)
    old = None
    while True:
        k = cv2.waitKey(20)
        if _closed(win) or (k != -1 and k & 0xFF in (27, ord("c"), ord("C"))):
            return None
        a, b = st["a"], st["b"]
        if a and k != -1 and k & 0xFF in (13, 10, 32):
            return min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]), abs(a[1] - b[1])
        if a and (a, b) != old:
            old = (a, b)
            d = view.copy()
            cv2.rectangle(d, a, b, (0, 255, 0), 2)
            cv2.imshow(win, d)


def _banner(lines, width, px=17):
    """한글 안내 줄들을 그린 띠 (BGR). 인디케이터와 같은 글꼴 (맑은 고딕, PIL 없으면 OpenCV 글꼴)"""
    from .ind_render import text_mask
    masks = [text_mask(t, px, False) for t in lines]
    lh = max([m.shape[0] for m in masks] + [px]) + 6
    h = lh * len(lines) + 8
    out = np.full((h, max(1, width), 3), (40, 30, 24), np.uint8)
    for i, m in enumerate(masks):
        y0, x0 = 5 + i * lh, 8
        mh, mw = m.shape[0], min(m.shape[1], width - x0)
        if mw <= 0:
            continue
        a = m[:mh, :mw, None]
        reg = out[y0:y0 + mh, x0:x0 + mw].astype(np.float32)
        col = np.array((120, 230, 255) if i == 0 else (235, 235, 235), np.float32)
        out[y0:y0 + mh, x0:x0 + mw] = (reg * (1 - a) + col * a).astype(np.uint8)
    return out


def _with_banner(img, lines):
    """이미지 위에 안내 띠를 붙임. 반환: (붙인 이미지, 띠 높이)"""
    try:
        b = _banner(lines, img.shape[1])
    except Exception:
        return img, 0
    return np.concatenate([b, img], 0), b.shape[0]


def read_note_colors(img):
    """게임 설정(PLAY HUD SETTINGS)의 노트 색 화면에서 오른쪽 미리보기의 사이드·트리거 색을 읽음.
    반환 {"S": [r, g, b], "T": [r, g, b], "hue": {"S": [처음, 끝], "T": [처음, 끝]}} 또는 None (그 화면이 아님).
    hue: 한 노트 안에서 색이 변하므로(기본 트리거는 분홍~빨강) 색상의 범위도 잼. 자리는 1080 높이 화면에서 잰 값, 좌우로는 어디에 있어도 됨"""
    k = img.shape[0] / 1080.0

    def cut(y0, y1):
        a = img[int(y0 * k):max(int(y0 * k) + 1, int(y1 * k))]
        if abs(k - 1.0) > 1e-3:
            a = cv2.resize(a, (int(round(a.shape[1] / k)), a.shape[0]), interpolation=cv2.INTER_NEAREST)
        return a, cv2.cvtColor(a, cv2.COLOR_BGR2HSV).astype(np.int16)

    def off(h, ref):
        return (h - ref + 90) % 180 - 90

    def same(ln, x0, x1, ref=None):
        """x0~x1이 비슷한 색으로 찼는지. 반환: 가운데 색상 (옅은 색이면 -1) 또는 None"""
        q = ln[1][0, x0:x1]
        if (q[:, 2] >= 40).mean() < 0.97:
            return None
        if np.median(q[:, 1]) < 80:                       # 흰색·회색에 가까운 색: 색상은 뜻이 없음
            return -1 if (q[:, 1] < 100).mean() >= 0.97 and np.ptp(np.percentile(q[:, 2], (3, 97))) < 110 and ref in (None, -1) else None
        if ref == -1:
            return None
        if ref is None:
            m = int(q[len(q) // 2, 0])
            ref = (m + int(np.median(off(q[:, 0], m)))) % 180
        return ref if ((np.abs(off(q[:, 0], ref)) <= 14) & (q[:, 1] >= 60)).mean() >= 0.97 else None

    def look(y0, y1, x0, x1, ref):
        a, h = (z[:, x0:x1].reshape(-1, 3) for z in cut(y0, y1))
        v = h[:, 2]
        rgb = [int(round(float(x))) for x in np.median(a[v >= np.percentile(v, 85)], 0)[::-1]]
        if ref < 0:
            return rgb, None
        lo, hi = np.percentile(off(h[h[:, 1] >= 60][:, 0], ref), (1, 99))
        return rgb, [int(np.floor(ref + lo)) % 180, int(np.ceil(ref + hi)) % 180]
    mid, up, dn, tr, over, under, gap = (cut(y, y) for y in (307, 272, 342, 640, 250, 362, 612))
    hit = []                                          # 이어서 맞는 자리들 → 그 가운데가 정확한 자리 (테두리 색이 섞이지 않게)
    for x in range(0, mid[0].shape[1] - 480, 2):
        if hit and x - hit[-1][0] > 2:
            break
        s = same(mid, x + 8, x + 232)
        if s is None or any(same(ln, a, b, s) is None for ln, a, b in ((mid, x + 248, x + 472), (up, x + 8, x + 232), (dn, x + 248, x + 472))):
            continue
        t = same(tr, x + 248, x + 456)
        if t is None or any(same(ln, x + 248, x + 456, r) is not None for ln, r in ((over, s), (under, s), (gap, t))):
            continue
        hit.append((x, s, t))
    if not hit:
        return None
    x, s, t = hit[len(hit) // 2]
    (sc, sh), (tc, th) = look(272, 342, x + 12, x + 228, s), look(632, 648, x + 252, x + 452, t)
    return {"S": sc, "T": tc, "hue": {k_: h for k_, h in (("S", sh), ("T", th)) if h}}


CAL_TIPS1 = ["① 플레이 영역을 마우스로 드래그하세요",
             "가로: 1번 레인 왼쪽 끝 ~ 마지막 레인 오른쪽 끝  ·  세로: 노트가 내려오는 맨 위 ~ 판정선",
             "게임은 노트가 없는 화면(곡 고르기·일시정지 등)을 띄워 두세요  ·  Enter = 확인,  C 또는 창 닫기 = 취소"]
CAL_TIPS2 = ["② 선 맞추기  ·  Enter = 저장,  Esc 또는 창 닫기 = 취소",
             "빨간 선 = 판정선 정중앙: W 위로 / S 아래로 (Shift = 5배),  A = 자동 찾기 (노란 판정선만)",
             "보라 선 = 추적 한계선 (판정 이펙트에 가려 노트를 더 못 따라가는 곳): E 위로 / D 아래로"]


def _fit(img, max_w=1500, max_h=850):
    h, w = img.shape[:2]
    s = min(max_w / w, max_h / h, 1.0)
    return s


def auto_judge_line(img, x0, x1, top, bottom, thick=0.0):
    """영역 아래쪽 30%에서 가로로 길게 밝고 채도 있는 띠(판정선)를 찾아 중앙 y를 반환. thick(px)보다 얇으면 가려진 것으로 보고 None"""
    y_from = int(top + (bottom - top) * 0.7)
    y_to = min(img.shape[0] - 1, int(bottom + (bottom - top) * 0.1))
    reg = img[y_from:y_to, int(x0):int(x1)]
    hsv = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
    H = hsv[..., 0]
    score = ((hsv[..., 2] > 200) & (hsv[..., 1] > 70) & (H >= 22) & (H <= 40)).mean(1)   # 밝은 노란 판정선
    on = score > 0.8          # 화면 폭 거의 전체가 노란 줄 (노트·그림자 제외)
    best, bl = None, 0
    y = 0
    while y < len(on):
        if on[y]:
            s = y
            while y < len(on) and on[y]:
                y += 1
            if y - s > bl:
                best, bl = (s, y - 1), y - s
        y += 1
    if best is None or bl < thick:
        return None
    return y_from + (best[0] + best[1]) / 2.0


def run_calibration(cfg, grab_fn):
    """반환: geometry dict 또는 None(취소)"""
    img = grab_fn()
    if img is None:
        return None
    s = _fit(img)
    view = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    view, bh = _with_banner(view, CAL_TIPS1)
    win = "dmjudge - area 1/2"
    cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
    r = _select(win, view)
    _destroy(win)
    if r is None or r[2] < 20 or r[3] < 50:
        return None
    rx, ry, rw, rh = r
    if ry < bh:                       # 안내 띠 위에서부터 끌었으면 화면 시작까지 잘라냄
        rh, ry = rh - (bh - ry), bh
    if rh < 50:
        return None
    x0, top, w, h = [v / s for v in (rx, ry - bh, rw, rh)]
    x1, bottom = x0 + w, top + h
    jy = auto_judge_line(img, x0, x1, top, bottom) or bottom
    occ = jy - (jy - top) * 0.17

    win2 = "dmjudge - area 2/2"
    shown2 = False
    cv2.namedWindow(win2, cv2.WINDOW_AUTOSIZE)
    result = None
    while True:
        pad = 40
        ya, yb = int(max(0, top - pad)), int(min(img.shape[0], jy + 120))
        xa, xb = int(max(0, x0 - pad)), int(min(img.shape[1], x1 + pad))
        crop = img[ya:yb, xa:xb].copy()
        sc = min(1.0, 820 / crop.shape[0])
        disp = cv2.resize(crop, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
        def Y(y): return int((y - ya) * sc)
        def X(x): return int((x - xa) * sc)
        cv2.rectangle(disp, (X(x0), Y(top)), (X(x1), Y(jy)), (0, 255, 0), 1)
        cv2.line(disp, (X(x0) - 15, Y(occ)), (X(x1) + 15, Y(occ)), (255, 0, 255), 1)
        cv2.line(disp, (X(x0) - 15, Y(jy)), (X(x1) + 15, Y(jy)), (0, 0, 255), 1)
        # 판정선 확대
        zy0, zy1 = int(jy - 25), int(jy + 25)
        z = img[max(0, zy0):zy1, int(x0):int(x1)].copy()
        if z.size:
            zf = max(2.0, min(6.0, 420.0 / max(1, z.shape[1]) * 2))
            # 가운데 부분만 크게 (판정선 두께를 보기 위함)
            zw = int(420 / zf)
            cx = z.shape[1] // 2
            z = z[:, max(0, cx - zw // 2): cx + zw // 2]
            z = cv2.resize(z, None, fx=zf, fy=zf, interpolation=cv2.INTER_NEAREST)
            cy = int((jy - max(0, zy0)) * zf)
            cv2.line(z, (0, cy), (z.shape[1], cy), (0, 0, 255), 1)
            zz = np.zeros((disp.shape[0], z.shape[1] + 10, 3), np.uint8)
            zz[:min(z.shape[0], zz.shape[0]), 10:] = z[:zz.shape[0]]
            disp = np.concatenate([disp, zz], 1)
        txt = "judge y=%.1f  limit y=%.1f" % (jy, occ)
        cv2.putText(disp, txt, (8, disp.shape[0] - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
        disp, _ = _with_banner(disp, CAL_TIPS2)
        if shown2 and _closed(win2):        # X로 닫음 = 취소
            break
        cv2.imshow(win2, disp)
        shown2 = True
        k = cv2.waitKeyEx(30)
        if k == -1:
            continue
        ch = k & 0xFF
        if ch == 27:
            break
        if ch in (13, 10):
            result = {"x0": float(x0), "x1": float(x1), "top": float(top),
                      "occl_y": float(occ), "judge_y": float(jy)}
            break
        step = 5 if chr(ch).isupper() else 1
        c = chr(ch).lower()
        if c == "w":
            jy -= step * 0.5
        elif c == "s":
            jy += step * 0.5
        elif c == "e":
            occ -= step
        elif c == "d":
            occ += step
        elif c == "a":
            jy = auto_judge_line(img, x0, x1, top, bottom) or jy
    _destroy(win2)
    return result


def run_preview(cfg, seconds=600):
    """실시간 인식 미리보기: 초록=레인 노트, 주황=트리거, 하늘=사이드, 빨강선=판정선 정중앙"""
    import dxcam
    from .capture import _region_and_geom, colors_of
    from .tracker import NoteTracker

    region, geom = _region_and_geom(cfg)
    cam = dxcam.create(output_idx=int(cfg.get("monitor", 0)), output_color="BGR")
    mode = cfg.get("mode")
    lanes = int(cfg["modes"][mode]["lanes"]) if mode in cfg.get("modes", {}) else 6
    tr = NoteTracker(geom, colors_of(cfg), lanes=lanes)
    win = "dmjudge preview"
    tips = ["미리보기  ·  Esc / Q / 창 닫기 = 끝",
            "초록 테두리 = 레인 노트 인식, 주황 = 트리거, 하늘 = 사이드, 빨간 칸 = 판정선 도달 (회색 = 덜 확실)"]
    cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
    t_end = time.time() + seconds
    flashes = []
    k = 0
    while time.time() < t_end:
        f = cam.grab(region=region)
        if f is None:
            if cv2.waitKey(1) == 27 or (k > 0 and _closed(win)):
                break
            time.sleep(0.002)
            continue
        t = time.perf_counter() * 1000
        k += 1
        blobs = tr.detect(f)
        for ch, ta, conf, lg in tr.update(f, t):
            flashes.append((t, ch, conf))
        d = f.copy()
        x0, x1 = int(geom["x0"]), int(geom["x1"])
        lw = (x1 - x0) / tr.nl
        for ch, tp, bt, ct, cb in blobs:
            if ch.startswith("L"):
                i = int(ch[1:]) - 1
                xa, xb, col = int(x0 + lw * i), int(x0 + lw * (i + 1)), (0, 255, 0)
            else:
                half = 0 if ch.endswith("L") else 1
                xa = x0 if half == 0 else (x0 + x1) // 2
                xb = (x0 + x1) // 2 if half == 0 else x1
                col = (0, 140, 255) if ch.startswith("T") else (255, 255, 0)
            cv2.rectangle(d, (xa + 2, tp), (xb - 2, bt), col, 1)
        cv2.line(d, (x0, int(geom["occl_y"])), (x1, int(geom["occl_y"])), (255, 0, 255), 1)
        cv2.line(d, (x0, int(round(geom["judge_y"]))), (x1, int(round(geom["judge_y"]))), (0, 0, 255), 1)
        flashes = [x for x in flashes if t - x[0] < 150]
        for ft, ch, conf in flashes:
            if ch.startswith("L"):
                i = int(ch[1:]) - 1
                xa, xb = int(x0 + lw * i), int(x0 + lw * (i + 1))
            else:
                xa, xb = (x0, (x0 + x1) // 2) if ch.endswith("L") else ((x0 + x1) // 2, x1)
            jy = int(round(geom["judge_y"]))
            cv2.rectangle(d, (xa + 3, jy - 4), (xb - 3, jy + 4), (0, 0, 255) if conf >= 1 else (128, 128, 128), -1)
        info = "lanes:%d  speed:%.3f px/ms  head:%.0fpx" % (tr.nl, tr.speed or 0, tr.head_h)
        cv2.putText(d, info, (5, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
        if k > 1 and _closed(win):          # X로 닫음
            break
        d, _ = _with_banner(d, tips)
        cv2.imshow(win, d)
        if cv2.waitKey(1) in (27, ord("q")):
            break
    _destroy(win)
    try:
        del cam
    except Exception:
        pass
