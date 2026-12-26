"""기록 저장: 곡이 끝나고 결과 화면을 읽으면 그 화면(PNG)과 그 곡만의 진단 기록(_raw.csv)을 자동으로 저장한다.

- 플레이 중에는 아무것도 하지 않는다. 결과 화면 숫자가 확정된 뒤, 별도 스레드에서 한 번만 돈다.
- 곡 이름: 결과 화면의 제목·작곡가 글자를 Windows 기본 OCR(Windows.Media.Ocr)로 읽고 songs.py로 수록곡 DB와 맞춘다.
  · 추가 설치 없음: Windows PowerShell 5.1에서 WinRT OCR을 부른다. 게임 프로세스·메모리는 건드리지 않는다.
  · 확실하지 않으면 파일 이름 앞에 '확인필요_'를 붙이고 가장 비슷한 후보 이름을 쓴다.
- 난이도: 결과 화면 제목 아래 배지(NORMAL/HARD/MAXIMUM/SC)의 글자 폭과 색으로 판별한다.
- 버튼: 분석기가 판별한 모드(4B/5B/6B/8B)를 쓴다.
- 저장 이름: 제목_6B_SC_20261125_2001.jpg / 같은 이름_raw.csv ([기록 불러오기]로 다시 열 수 있음)
"""
from __future__ import annotations

import bisect
import csv
import json
import os
import subprocess
import tempfile
import time

import cv2
import numpy as np

from . import songs
from .result_ocr import to_1080


# ------------------------------------------------------------ 난이도 배지
def difficulty(g):
    """1080p 결과 화면 → 'NM'/'HD'/'MX'/'SC' 또는 None.
    배지 안 글자 폭(SC 18 · HARD 45 · NORMAL 69 · MAXIMUM 83px)으로 고르고, 색 계열(NM·HD 노랑~주황 / SC·MX 자홍~빨강)이 맞을 때만."""
    b = g[86:104, 709:799]
    hsv = cv2.cvtColor(b, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 1] > 120) & (hsv[..., 2] > 150)
    if m.sum() < 40:
        return None
    cols = np.where(m.sum(0) >= 2)[0]
    if not len(cols):
        return None
    w = int(cols.max() - cols.min() + 1)
    h = float(np.median(hsv[m][:, 0]))
    warm = h <= 35            # 노랑~주황
    pink = 145 <= h <= 179    # 자홍~빨강
    if 10 <= w <= 30 and pink:
        return "SC"
    if 35 <= w <= 56 and warm:
        return "HD"
    if 58 <= w <= 76 and warm:
        return "NM"
    if 77 <= w <= 92 and pink:
        return "MX"
    return None


def difficulty_open(g):
    """오픈매치 결과 화면(점수 아래 '8B TUNES' 띠 오른쪽 칸)의 난이도. 실제 화면으로 본 것은 SC뿐이라 나머지는 None"""
    hsv = cv2.cvtColor(g[842:859, 462:515], cv2.COLOR_BGR2HSV)
    m = (hsv[..., 1] > 120) & (hsv[..., 2] > 150)
    cols = np.where(m.sum(0) >= 2)[0]
    if m.sum() < 40 or not len(cols):
        return None
    w, h = int(cols.max() - cols.min() + 1), float(np.median(hsv[m][:, 0]))
    return "SC" if 15 <= w <= 30 and 145 <= h <= 165 else None


# ------------------------------------------------------------ 글자 영역 (OCR에 넘길 그림)
TITLE_ROI = (10, 52, 772, 1500)              # 일반 결과 화면: 맨 위 가운데
MISSION_TITLE_ROI = (292, 358, 155, 760)      # 미션 결과 화면: 왼쪽 'UniVerse MISSION' 아래 큰 글자 = 미션 이름 (곡 제목 아님)


def title_masked(g, roi_=TITLE_ROI):
    """제목(흰 글자)만 남긴 검은 글자/흰 바탕, 3배 확대"""
    y0, y1, x0, x1 = roi_
    roi = g[y0:y1, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] > 185) & (hsv[..., 1] < 70)).astype(np.uint8) * 255
    cols = np.where(m.sum(0) > 0)[0]
    if len(cols):
        m = m[:, :min(m.shape[1], cols.max() + 12)]
    m = cv2.resize(255 - m, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(m, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)


def _gray(roi):
    r = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    r = cv2.normalize(r, None, 0, 255, cv2.NORM_MINMAX)
    r = cv2.resize(255 - r, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(r, 20, 20, 20, 20, cv2.BORDER_REPLICATE)


def title_gray(g, roi_=TITLE_ROI):
    y0, y1, x0, x1 = roi_
    return _gray(g[y0:y1, x0:x1])


def composer_gray(g):
    """작곡가(회색 작은 글씨)는 배경에 따라 밝기가 달라 색으로 거르지 않고 명암만 늘린다"""
    return _gray(g[47:71, 772:1300])


# ------------------------------------------------------------ Windows OCR (PowerShell → WinRT)
_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) {
  $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op))
  $task.Wait(-1) | Out-Null
  $task.Result
}
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$engines = @()
foreach ($tag in @('ko', 'en-US', 'en', 'ja')) {
  try {
    $lang = New-Object Windows.Globalization.Language $tag
    if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
      $e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
      if ($e -ne $null) { $engines += ,@($tag, $e) }
    }
  } catch {}
}
if ($engines.Count -eq 0) {
  $e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
  if ($e -ne $null) { $engines += ,@('user', $e) }
}
$out = @()
foreach ($p in $env:DMJUDGE_OCR.Split('|')) {
  $f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
  $s = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bmp = Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $texts = @()
  foreach ($pair in $engines) {
    try {
      $r = Await ($pair[1].RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
      $texts += ($r.Lines | ForEach-Object { $_.Text }) -join ' '
    } catch { $texts += '' }
  }
  $s.Dispose()
  $out += ,@($texts)
}
ConvertTo-Json -InputObject @($out) -Compress -Depth 4
"""


def ocr_windows(images, timeout=20.0):
    """그림 목록 → 그림마다 [언어별 글자...]. 실패하면 None (Windows가 아니거나 OCR 언어가 없을 때)"""
    if os.name != "nt":
        return None
    tmp = tempfile.mkdtemp(prefix="dmjudge_ocr_")
    paths = []
    try:
        for i, im in enumerate(images):
            p = os.path.join(tmp, "t%d.png" % i)
            cv2.imwrite(p, im)
            paths.append(p)
        # 명령 글을 그대로 넘김 (스크립트 파일을 만들지 않으므로 실행 정책을 건너뛰는 옵션이 필요 없음)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS], capture_output=True,
                           timeout=timeout, env=dict(os.environ, DMJUDGE_OCR="|".join(paths)),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = r.stdout.decode("utf-8", "replace").strip().lstrip("﻿")
        if not out:
            return None
        d = json.loads(out)
        # PowerShell은 원소가 하나인 배열을 풀어 버리기도 해서 모양을 맞춘다
        if isinstance(d, str):
            d = [[d]]
        return [[x] if isinstance(x, str) else list(x or []) for x in d]
    except Exception:
        return None
    finally:
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass


def ladder_title_img(g, bar_y):
    """래더 대기 화면: ROUND 띠 바로 아래 흰 칸의 곡 제목(검은 글자) — 명암만 늘려 3배 확대"""
    y0, y1 = bar_y + 30, bar_y + 55
    r = cv2.cvtColor(g[y0:y1, 800:1120], cv2.COLOR_BGR2GRAY)
    r = cv2.normalize(r, None, 0, 255, cv2.NORM_MINMAX)
    r = cv2.resize(r, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(r, 20, 20, 20, 20, cv2.BORDER_REPLICATE)


def _best_song(titles, comp, button, diff):
    """읽은 글자마다 곡 목록과 맞춰 (확실한 곡, 가장 비슷한 후보). 언어·그림마다 읽은 글자 중 가장 잘 맞는 것"""
    best, cand = None, None
    for t in titles:
        b = songs.best(t, comp, button, diff)
        if b is not None and (best is None or b[1] > best[1]):
            best = b
        m = songs.match(t, comp, button, diff, 1)
        if m and (cand is None or m[0][1] > cand[1]):
            cand = m[0]
    return best, cand


def identify_ladder(g, button, bar_y, ocr=ocr_windows):
    """래더 대기 화면 → identify와 같은 dict (난이도는 안 읽음)"""
    info = {"diff": None, "title": None, "song": None, "sure": False, "texts": None, "ladder": True}
    im = ladder_title_img(g, bar_y)
    res = ocr([im, 255 - im])
    if not res or len(res) < 2:
        return info
    titles = [t for t in res[0] + res[1] if t and t.strip()]
    info["texts"] = (titles, [])
    best, cand = _best_song(titles, None, button, None)
    if best is not None:
        info.update(song=best[0], title=best[0]["name"], sure=True)
    elif cand is not None and cand[1] >= 0.5:
        info.update(song=cand[0], title=cand[0]["name"])
    elif titles:
        info["title"] = max(titles, key=len)
    return info


def identify(g, button, ocr=ocr_windows):
    """1080p 결과 화면 → {"diff", "title", "song", "sure", "texts"}.
    sure=False면 song은 가장 비슷한 후보(없을 수도 있음)."""
    from .result_ocr import read_mission, read_open, read
    mission = read_mission(g, need_1080=False) is not None     # 미션 결과 화면: 제목 위치가 다르고 난이도 배지·작곡가가 없음
    # 오픈매치 결과 화면: 제목·작곡가 자리는 일반 결과 화면과 같고 난이도 자리만 다름
    opened = not mission and read(g, need_1080=False) is None and read_open(g, need_1080=False) is not None
    diff = None if mission else difficulty_open(g) if opened else difficulty(g)
    info = {"diff": diff, "title": None, "song": None, "sure": False, "texts": None, "mission": mission}
    roi_ = MISSION_TITLE_ROI if mission else TITLE_ROI
    res = ocr([title_masked(g, roi_), title_gray(g, roi_), composer_gray(g)])
    if not res or len(res) < 3:
        return info
    titles = [t for t in res[0] + res[1] if t and t.strip()]
    comps = [t for t in res[2] if t and t.strip()]
    info["texts"] = (titles, comps)
    if mission:                              # 미션 결과 화면엔 곡 제목이 없고 미션 이름만 있음 → 곡 목록과 맞추지 않음
        if titles:
            info.update(title="미션_" + max(titles, key=len).strip(), sure=True)
        return info
    comp = max(comps, key=len) if comps else None
    best, cand = _best_song(titles, comp, button, diff)
    if best is not None:
        info.update(song=best[0], title=best[0]["name"], sure=True)
    elif cand is not None and cand[1] >= 0.5:
        info.update(song=cand[0], title=cand[0]["name"])
    elif comp and songs.by_composer(comp, button, diff) is not None:
        # 제목 글자가 어느 곡과도 안 맞는데(일본어·한자 제목) 작곡가가 한 곡과만 딱 맞으면 그 곡으로 (v0.6.2)
        b = songs.by_composer(comp, button, diff)
        info.update(song=b[0], title=b[0]["name"], sure=b[1] >= 0.95)
    elif titles:
        info["title"] = max(titles, key=len)
    return info


# ------------------------------------------------------------ 재킷 그림으로 곡 찾기
def _jacket(g):
    """1080p 결과 화면 제목 왼쪽의 재킷 그림 (밝기를 맞춘 24x24)"""
    a = cv2.resize(g[17:71, 708:764], (24, 24), interpolation=cv2.INTER_AREA).astype(float)
    return (a - a.mean()) / (a.std() + 1e-6)


def by_jacket(g, d):
    """기록 폴더 d에 이름이 확실하게 저장된 사진 중 재킷이 같은 곡의 이름 (없으면 None).
    제목이 알림창 등에 가려도 재킷은 보인다. 사진 253장으로 잰 닮은 정도: 같은 곡 0.997 이상, 다른 곡 0.68 이하"""
    a, seen = _jacket(g), set()
    try:
        names = sorted((n for n in os.listdir(d) if n.lower().endswith((".jpg", ".png"))), reverse=True)
    except OSError:
        return None
    for n in names:
        p = n[:-4].rsplit("_", 4)                            # 곡이름_8B_SC_날짜_시각
        if len(p) != 5 or p[1] not in ("4B", "5B", "6B", "8B") or p[2] == "래더" or n.startswith("확인필요_") or p[0] in seen:
            continue
        try:
            im = cv2.imdecode(np.fromfile(os.path.join(d, n), np.uint8), cv2.IMREAD_COLOR)
            if im is None:
                continue
            seen.add(p[0])
            time.sleep(0.02)                     # 다음 곡을 치는 중일 수 있어 천천히 (이름은 급하지 않음)
            if float((a * _jacket(to_1080(im))).mean()) > 0.985:
                return p[0]
        except Exception:
            continue
    return None


# ------------------------------------------------------------ 곡 하나만의 진단 기록
def raw_slice(raw, t0, t1, back=True):
    """세션 원본 기록(raw)에서 곡 하나 부분만 잘라낸다. [기록 불러오기]가 곡을 다시 만들 수 있게
    곡 시작 직전의 마지막 'seg'(곡 바뀜)부터, 레인 판별('lanes')이 조각 안에 없으면 직전 것을 앞에 붙인다."""
    if not raw:
        return []
    at = lambda r: r[0]
    i0 = bisect.bisect_left(raw, t0, key=at)
    i1 = bisect.bisect_right(raw, t1, key=at)
    lo = bisect.bisect_left(raw, t0 - 60000.0, key=at)
    for j in range(i0 - 1, lo - 1, -1) if back else ():     # 곡 시작 전 1분 안의 마지막 곡 바뀜부터
        if raw[j][1] in ("seg", "reset"):
            i0 = j
            break
    out = list(raw[i0:i1])
    if not any(r[1] == "lanes" for r in out):
        for j in range(i0 - 1, max(-1, i0 - 200000), -1):
            if raw[j][1] == "lanes":
                out.insert(0, (out[0][0] if out else raw[j][0],) + tuple(raw[j][1:]))
                break
            if raw[j][1] == "reset":
                break
    return out


def write_raw(path, cfg, rows):
    from .config import TRACK_VER
    keys = {k: v for k, v in cfg.items() if k not in ("colors",)}
    keys["track_ver"] = TRACK_VER
    tmp = path + ".tmp"                      # 다 쓴 뒤 이름을 붙임: 쓰다가 꺼져도 반쪽 기록이 진짜처럼 남지 않음
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["#cfg", json.dumps(keys, ensure_ascii=False)])
        w.writerow(["#colors", json.dumps(cfg.get("colors", {}), ensure_ascii=False)])
        for ev in rows:
            w.writerow(ev)
    os.replace(tmp, path)


def record_dir(cfg):
    from .config import app_dir
    d = (cfg.get("record_dir") or "").strip()
    return d if d else os.path.join(app_dir(), "기록")


def _write_new(cfg, rows, name):
    """새 기록 파일을 쓴다. 정해 둔 폴더에 못 쓰면(USB를 뺌, 권한 없음) 프로그램 옆 기본 폴더에. 반환: 파일 이름(확장자 없음)"""
    from .config import FILE_MSGS, log_error
    ds = [record_dir(cfg)]
    if record_dir({}) != ds[0]:
        ds.append(record_dir({}))
    for d in ds:
        try:
            os.makedirs(d, exist_ok=True)
            base = _unique(os.path.join(d, name))
            write_raw(base + "_raw.csv", cfg, rows)
        except OSError:
            if d == ds[-1]:
                raise
            log_error("기록 폴더")
            continue
        if d != ds[0]:
            FILE_MSGS.append("정해 둔 기록 폴더에 쓸 수 없어서 프로그램 옆 '기록' 폴더에 저장했어요")
        return base


def when_of(name):
    """자동 저장한 기록의 파일 이름에 적힌 때 (초). 다른 이름이면 None"""
    import re
    m = re.search(r"_(\d{8})_(\d{4})(?:_\d+)?_raw\.csv$", name)
    try:
        return time.mktime(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M")) if m else None
    except ValueError:
        return None


def list_songs(folder):
    """기록 폴더의 곡들, 새것부터: [(파일 이름, 보여 줄 글)]. 파일 이름만 보고 내용은 읽지 않음"""
    import re
    out = []
    try:
        es = list(os.scandir(folder))
    except OSError:
        return out
    for e in es:
        if not e.name.endswith("_raw.csv"):
            continue
        b = e.name[:-8]
        m = re.match(r"(.*)_(\dB|모드모름)_([^_]+)_(\d{8})_(\d{4})(?:_(\d+))?$", b)
        if m:
            nm, btn, lv, day, hm, k = m.groups()
            w = ["%s-%s %s:%s" % (day[4:6], day[6:], hm[:2], hm[2:])]              # 긴 곡 이름이 잘려도 구별되게 날짜부터
            bl = " ".join(([btn] if btn != "모드모름" else []) + ([lv] if lv not in ("결과못읽음", "난이도모름") else []))
            w += ([bl] if bl else []) + ["이름 모름" if "곡이름모름" in nm else nm]
            out.append((day + hm, int(k or 1), e.name, " · ".join(w)))
        else:                                       # 직접 저장한 기록 등
            t = time.localtime(e.stat().st_mtime)
            out.append((time.strftime("%Y%m%d%H%M", t), 1, e.name, "%s · %s" % (time.strftime("%m-%d %H:%M", t), b)))
    out.sort(key=lambda x: x[:2], reverse=True)
    return [x[2:] for x in out]


def _unique(base):
    p, k = base, 2
    while os.path.exists(p + ".jpg") or os.path.exists(p + ".png") or os.path.exists(p + "_raw.csv"):
        p = "%s_%d" % (base, k)
        k += 1
    return p


def blank_cover(frame, cover, monitor=0):
    """분석기 창(항상 위)이 결과 화면 제목 위에 겹치면 그 부분을 검게 지운 사본 (글자 인식용, 저장하는 사진은 원본).
    창 좌표는 화면 좌표라서 첫 번째 모니터(0번)일 때만 그대로 맞는다."""
    if not cover or int(monitor or 0) != 0:
        return frame
    x, y, w, h = [int(v) for v in cover[:4]]
    H, W = frame.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return frame
    out = frame.copy()
    out[y0:y1, x0:x1] = 0
    return out


def save_unread(rows, cfg, button):
    """결과 화면을 못 읽은 판의 기록만 저장 (사진·곡 이름 없음). 반환: 저장한 파일 경로"""
    return _write_new(cfg, rows, "_".join(["확인필요_곡이름모름", button or "모드모름", "결과못읽음",
                                           time.strftime("%Y%m%d_%H%M")])) + "_raw.csv"


def store(frame, rows, cfg, button, when=None):
    """결과를 읽은 판을 곡 이름 없이 바로 저장 (기록 먼저, 그다음 사진). 이름은 name_song이 나중에 붙인다.
    반환: 파일 이름(확장자 없음). 사진만 못 쓴 것은 기록 저장을 막지 않는다"""
    from .config import log_error
    stamp = time.strftime("%Y%m%d_%H%M", time.localtime(when or time.time()))
    base = _write_new(cfg, rows, "_".join(["확인필요_곡이름모름", button or "모드모름", "난이도모름", stamp]))
    try:
        # JPG 품질 92: PNG(약 1.4MB)의 1/4쯤(300KB대), 숫자·글자 읽기는 PNG와 똑같이 됨 (85로 낮추면 결과 화면 숫자를 못 읽는 경우가 있음)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if ok:
            with open(base + ".jpg", "wb") as f:      # 한글 경로도 되게 (cv2.imwrite는 한글 경로에서 실패)
                f.write(buf.tobytes())
    except Exception:
        log_error("결과 사진 저장")
    return base


def _move(base, new):
    """기록과 사진의 이름을 같이 바꿈. 하나라도 안 되면 둘 다 원래 이름으로"""
    os.rename(base + "_raw.csv", new + "_raw.csv")
    try:
        os.rename(base + ".jpg", new + ".jpg")
    except FileNotFoundError:
        pass
    except OSError:
        os.rename(new + "_raw.csv", base + "_raw.csv")
        raise


def name_song(base, frame, cfg, button, when=None, ocr=ocr_windows, cover=None, ladder=None):
    """store로 저장해 둔 판의 곡 이름을 읽어 파일 이름을 바꾼다. 반환: (파일 이름(확장자 없음), 정보 dict)
    ladder: 래더 대기 화면에서 읽은 {"score", "round", "bar_y"} (결과 화면 대신 이 화면을 저장)"""
    g = to_1080(blank_cover(frame, cover, cfg.get("monitor", 0)))
    info = identify_ladder(g, button, ladder["bar_y"], ocr) if ladder else identify(g, button, ocr)
    d = os.path.dirname(base)
    if not info["sure"] and not info.get("mission") and not info.get("ladder"):
        known = by_jacket(g, d)
        if known:
            s = songs.best(known, None, button, info["diff"])
            info.update(title=known, song=s[0] if s else None, sure=True)
    title = info["title"] or "곡이름모름"
    name = _name(title)
    if not info["sure"]:
        name = "확인필요_" + name
    stamp = time.strftime("%Y%m%d_%H%M", time.localtime(when or time.time()))
    if info.get("mission"):                   # 미션_미션이름_6B_날짜
        parts = [name, button or "모드모름", stamp]
    elif info.get("ladder"):                  # 곡이름_4B_래더_날짜
        parts = [name, button or "모드모름", "래더", stamp]
    else:
        parts = [name, button or "모드모름", info["diff"] or "난이도모름", stamp]
    new = os.path.join(d, "_".join(parts))
    if new != base:
        new = _unique(new)
        _move(base, new)
    _level(info, button)
    return new, info


def _name(title):
    n = songs.safe_filename(title)
    return n[:60].rstrip() if len(n) > 60 else n


def _level(info, button):
    if info.get("song") is not None and info["diff"] and button:
        pi = songs.pattern_info(info["song"], button, info["diff"])
        if pi:
            info["level"], info["floor"], info["tags"] = pi


def retitle(frame, base, button, cfg, stamp, ocr=ocr_windows, cover=None):
    """같은 결과 화면을 나중에 다시 찍은 것으로 곡 이름만 다시 읽어, 확실하면 저장해 둔 두 파일의 이름을 바꾼다.
    반환: (파일 이름, 정보). 아직도 확실하지 않으면 정보의 sure가 False이고 파일은 그대로"""
    g = to_1080(blank_cover(frame, cover, cfg.get("monitor", 0)))
    info = identify(g, button, ocr)
    if not info["sure"] or info.get("mission"):
        info["sure"] = False
        return base, info
    new = _unique(os.path.join(os.path.dirname(base), "_".join(
        [_name(info["title"]), button or "모드모름", info["diff"] or "난이도모름", stamp])))
    _move(base, new)
    _level(info, button)
    return new, info
