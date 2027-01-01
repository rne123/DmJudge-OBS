"""설정 파일(config.json) 읽기/쓰기. exe 옆에 저장된다."""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
import time

from .tracker import DEFAULT_COLORS

MODES = ["4B", "5B", "6B", "8B"]


def mode_channels(mode):
    n = {"4B": 4, "5B": 5, "6B": 6, "8B": 6}[mode]
    ch = ["L%d" % (i + 1) for i in range(n)]
    if mode == "8B":
        ch += ["TL", "TR"]
    return ch + ["SL", "SR"]
CH_LABEL = {
    "L1": "레인 1", "L2": "레인 2", "L3": "레인 3", "L4": "레인 4", "L5": "레인 5", "L6": "레인 6",
    "TL": "트리거 왼쪽", "TR": "트리거 오른쪽", "SL": "사이드 왼쪽", "SR": "사이드 오른쪽",
}

DEFAULTS = {
    "monitor": 0,
    "lanes": 6,
    "geometry": None,            # 보정 도구로 지정: x0, x1, top, occl_y, judge_y (화면 픽셀)
    "big_effects": False,        # 판정 이펙트가 큰 스킨: 추적 한계선을 영역 높이 30%까지 올림
    "colors": DEFAULT_COLORS,
    "detail_view": False,        # 자세히 보기 (출력 타이밍·FAST/SLOW 범위·버튼별 영점·귀판정 측정) (v0.6.2)
    "auto_mode": True,           # 4/5/6/8B 자동 판별 (새로 설치한 사람 기본. 튜토리얼을 건너뛰면 4B로 굳던 것)
    "preset_on": False,          # [기본] 설정 한 벌 / [프리셋 사용] 게임 모드마다 따로 (v0.6.1)
    "mode": "4B",                # 4B / 5B / 6B / 8B (자동 판별은 v0.6.1에서 없앰: 고른 모드 하나만 분석)
    "modes": {                   # 모드별: 채널 → 키 목록(스캔코드, e = 확장키), 손 그룹
        "4B": {"lanes": 4,
               "keymap": {"L1": ["20"], "L2": ["21"], "L3": ["4B"], "L4": ["4C"],   # D F Num4 Num5
                          "SL": ["39"], "SR": ["4E"]},                               # Space, Num+
               "groups": {"L1": "왼손", "L2": "왼손", "L3": "오른손", "L4": "오른손",
                          "SL": "사이드", "SR": "사이드"}},
        "5B": {"lanes": 5,
               "keymap": {"L1": ["1F"], "L2": ["20"], "L3": ["21", "4B"], "L4": ["4C"], "L5": ["4D"],  # S D (F/Num4) Num5 Num6
                          "SL": ["39"], "SR": ["52"]},                               # Space, Num0
               "groups": {"L1": "왼손", "L2": "왼손", "L3": "가운데", "L4": "오른손", "L5": "오른손",
                          "SL": "사이드", "SR": "사이드"}},
        "6B": {"lanes": 6,
               "keymap": {"L1": ["1F"], "L2": ["20"], "L3": ["21"], "L4": ["4B"], "L5": ["4C"], "L6": ["4D"],
                          "SL": ["39"], "SR": ["52"]},                               # Space, Num0
               "groups": {"L1": "왼손", "L2": "왼손", "L3": "왼손", "L4": "오른손", "L5": "오른손",
                          "L6": "오른손", "SL": "사이드", "SR": "사이드"}},
        "8B": {"lanes": 6,
               "keymap": {"L1": ["1F"], "L2": ["20"], "L3": ["21"], "L4": ["4B"], "L5": ["4C"], "L6": ["4D"],
                          "TL": ["39"], "TR": ["4De"],                               # Space, →
                          "SL": ["3A"], "SR": ["4E"]},                               # CapsLock, Num+
               "groups": {"L1": "왼손", "L2": "왼손", "L3": "왼손", "L4": "오른손", "L5": "오른손",
                          "L6": "오른손", "TL": "트리거", "TR": "트리거", "SL": "사이드", "SR": "사이드"}},
    },
    "judge_setting_ms": 0,       # 게임의 판정 타이밍 설정값
    "output_setting_ms": 0,      # 게임의 노트 출력 타이밍 설정값
    "ear_keep": None,            # 귀판정 유지: 출력 = 판정 + 이 값으로 묶어 둠 (None: 안 묶음)
    "window_ms": 41.67,          # MAX 100% 범위 (±) = 2.5/60초 (사용자 결과 화면으로 확인)
    "fs_ms": 41.67,              # FAST/SLOW 범위 (±ms). 이 밖이면 FAST/SLOW로 세고 인디케이터가 반짝임
    "cat_notes": False,          # 고양이 노트 스킨이면 켜기 (레인 노트의 기준 자리가 그림 한가운데가 아니라 발 쪽)
    "dark_notes": False,         # 어두운/반투명 노트 스킨이면 켜기 (밝기 기준을 낮춤)
    "fade_in": 0,                # 게임 이펙터: 0 안 씀 / 1 FADE IN (켰을 때만 fade.py로 추적)
    "auto_center": False,        # 자동 중점: 인디케이터 가운데를 내가 치는 자리로 옮김 (autocenter.py)
    "update_check": True,        # 새 버전이 나왔는지 깃허브에서 확인 (켤 때와 5분마다, 치는 중에는 안 함. 곡 목록은 켤 때와 하루마다)
    "wide_rgb": None,            # 게임에서 바꾼 사이드·트리거 색 {"S": [r, g, b], "T": [r, g, b]} (없으면 게임 기본 색)
    "calib_ms": 0.0,             # 영점 보정값 ([게임 결과로 보정]에서 설정)
    "calib_split": {},           # 버튼별 영점 따로 쓰기 {"4B": True, ...}: 켠 버튼은 calib_btn 값, 나머지는 calib_common
    "calib_btn": {},             # 버튼별 영점 값 {"4B": 6.5, ...}
    "match_window_ms": 150,      # 키 입력과 노트를 짝지을 최대 거리 (게임은 ±127ms 입력도 SLOW로 판정함)
    "match_early_ms": 190,       # 일찍 친 쪽 최대 거리 (실측: 게임은 약 -185ms까지 FAST로 받음)
    "match_v": 5,
    "capture_bias_ms": 0.0,      # 캡처 지연 보정(고급)
    "chatter_ms": 25,
    "cap_rate": 144,             # [초당 캡처]: 1초에 많아야 이만큼만 읽음
    "diag_8b": False,            # [진단용 화면 저장]: 인디케이터가 잘못 본 것 같은 순간의 기어 화면을 dumps 폴더에 저장 (기본 꺼짐)
    "record_save": True,         # [기록 저장]: 곡이 끝나면 결과 화면 PNG + 그 곡 _raw.csv를 자동 저장
    "record_dir": "",            # 비우면 프로그램 폴더의 '기록' 폴더
    "measure": "eye",            # eye(눈판정) / ear(귀판정)
    "focus_only": True,          # 게임 창(DJMAX RESPECT V) 또는 분석기 창이 맨 앞일 때만 키 기록
    "chart_report": True,        # 곡이 끝나면 채보의 모양을 chart_report.txt에 모음 (보내는 것은 [채보 제보하기]를 누를 때만)
    "ui": {"alpha": 0.92, "geometry": "", "theme": "다크 골드", "lang": "ko", "note_colors": {}},     # topmost 기본: 일반판 켜짐 / OBS판 꺼짐 (ui.py)
    "indicator": {               # 기어 위 EARLY/LATE 인디케이터
        "enabled": True,
        "y_frac": 0.45,          # 판정선에서 위로 플레이 영역 높이의 몇 % 지점
        "zone_frac": 0.416,      # 가운데 띠(FAST/SLOW 범위)의 길이 비율 (고정). 양끝 ±ms = 범위 ÷ 이 값
        "seconds": 3.0,          # 최근 몇 초 동안 친 노트만 표시
        "width_frac": 0.45,      # 플레이 영역 폭 대비 막대 폭
        "height": 58,
        "style_v": 2,
    },
}


GEAR_POS = ("왼쪽", "가운데", "오른쪽")


def switch_gear_pos(cfg, new):
    """기어 위치(왼쪽·가운데·오른쪽)를 바꾼다: 지금 영역 보정을 그 위치 몫으로 저장하고, 새 위치에 저장된 것을 불러온다.
    새 위치를 보정한 적이 없으면 지금 영역을 게임 화면 폭의 1/3만큼 옆으로 옮겨 쓴다
    (1080p에서 기어 가운데 x 710~1211 → 왼쪽 70~571 / 오른쪽 1350~1851).
    인디케이터를 끌어서 옮겨 둔 위치도 같은 만큼 옮긴다. 반환: 옮긴 거리(px)"""
    old = cfg.get("gear_pos") or "가운데"
    if new == old or new not in GEAR_POS:
        return 0
    g = cfg.get("geometry")
    by = cfg.setdefault("geometry_by_pos", {})
    if g:
        by[old] = dict(g)
    cfg["gear_pos"] = new
    if not g:
        return 0
    if by.get(new):
        ng = dict(by[new])
    else:
        k = GEAR_POS.index(new) - GEAR_POS.index(old)
        d = k * 640.0 * (float(g["x1"]) - float(g["x0"])) / 500.48       # 기어 폭(1080p에서 500.48)으로 화면 배율을 앎 → 21:9 화면에서도 맞음
        ng = dict(g, x0=round(float(g["x0"]) + d, 2), x1=round(float(g["x1"]) + d, 2))
    dx = (float(ng["x0"]) + float(ng["x1"]) - float(g["x0"]) - float(g["x1"])) / 2.0
    cfg["geometry"] = ng
    io = cfg.get("indicator") or {}
    if io.get("x") is not None:
        io["x"] = round(float(io["x"]) + dx, 1)
    return dx


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


_ERR = {}                    # 이미 남긴 오류 → 횟수


def hide_home(txt):
    """오류 글을 이슈에 올려도 윈도우 사용자 이름이 안 보이게: 내 폴더 경로를 ~ 로"""
    import re
    h = os.path.expanduser("~")
    if len(h) > 3:
        for p in (h.replace("\\", "\\\\"), h, h.replace("\\", "/")):
            txt = re.sub(re.escape(p), "~", txt, flags=re.I)
    return txt


def _stamp(where):
    """오류 기록의 첫 줄: 언제 · 어느 버전에서 · 무엇이 (버전이 없으면 이미 고친 오류인지 알 수 없음)"""
    try:
        from .feedback import version
        v = version()
    except Exception:
        v = "v?"
    return "[%s] %s · %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), where, v)


def log_error(where, tb=None):
    """오류를 error_log.txt에 남긴다. 같은 오류는 한 번만(횟수는 셈), 종류도 30개까지만 → 매 ms 나는 오류로 파일이 커지지 않게"""
    import traceback
    txt = hide_home(tb or traceback.format_exc())
    k = _ERR.get(txt, 0)
    _ERR[txt] = k + 1
    if k or len(_ERR) > 30:
        return False
    try:
        with open(os.path.join(app_dir(), "error_log.txt"), "a", encoding="utf-8") as f:
            f.write("%s\n%s\n" % (_stamp(where), txt))
    except Exception:
        pass
    return True


_NOTES = {}


def log_note(where, txt):
    """오류는 아니지만 까닭을 찾는 데 필요한 것(노트·키를 못 읽은 판의 개수)을 error_log.txt에. 켤 때마다 종류별로 20번까지"""
    _NOTES[where] = _NOTES.get(where, 0) + 1
    if _NOTES[where] > 20:
        return
    try:
        with open(os.path.join(app_dir(), "error_log.txt"), "a", encoding="utf-8") as f:
            f.write("%s\n%s\n\n" % (_stamp(where), txt))
    except Exception:
        pass


def crash_tail():
    """방금 죽은 캡처가 capture_crash.log에 남긴 줄들 (어느 코드에서 죽었는지). 오래된 것이면 "" """
    p = os.path.join(app_dir(), "capture_crash.log")
    try:
        if time.time() - os.path.getmtime(p) > 60.0:
            return ""
        with open(p, "rb") as f:
            t = f.read()[-200000:].decode("utf-8", "ignore").replace("\r\n", "\n")
        return t[max(0, t.rfind("Windows fatal exception")):][:1200].strip()
    except OSError:
        return ""


LOCKED = set()               # 사본으로 켠 파일: 옛 내용으로 원래 파일을 덮어쓰지 않게 이번에는 저장하지 않음
SAVE_BAD = {}                # 지금 저장이 안 되고 있는 파일 {이름: True}: 다시 저장되면 빠짐 (화면 위 빨간 막대)
FILE_MSGS = []               # 파일 문제 알림 (본체가 상태줄에 띄움)
_FILE_LOCK = threading.RLock()


def load_json(p, ok=lambda d: True):
    """사용자 자료 읽기. 없으면 None. 깨졌으면 그 파일은 옆에 옮겨 두고(.broken_날짜) 지난번에 멀쩡히 읽은 사본(.bak)을 쓴다.
    (예전에는 깨진 파일을 빈 값으로 읽고 바로 덮어써서 설정·오답노트 기록이 통째로 사라졌음)"""
    nm = os.path.basename(p)
    with _FILE_LOCK:
        if not os.path.exists(p):
            return None
        raw, why = None, "다른 프로그램이 잡고 있음"
        for _ in range(40):                      # 백신·동기화 프로그램이 잠깐 잡고 있을 수 있음
            try:
                with open(p, "rb") as f:
                    raw = f.read()
                break
            except OSError:
                time.sleep(0.05)
        if raw is not None:
            try:
                d = json.loads(raw.decode("utf-8-sig"))
                if not ok(d):
                    raise ValueError("형식이 다름")
                threading.Thread(target=_keep_copy, args=(p + ".bak", raw)).start()
                return d
            except ValueError as e:
                why = "%s (%d바이트)" % (e, len(raw))
        log_error("파일 읽기 " + nm, why)            # 안내는 화면에만 떴음: 제보로 받은 기록에서도 보이게
        if raw is None:                          # 깨진 게 아니라 다른 프로그램이 잡고 있음: 사본으로 켜고 원래 파일은 건드리지 않음
            try:
                with open(p + ".bak", "rb") as f:
                    d = json.loads(f.read().decode("utf-8-sig"))
                if ok(d):
                    LOCKED.add(os.path.abspath(p))
                    FILE_MSGS.append("%s 파일을 다른 프로그램이 쓰고 있어서 지난번 사본으로 켰어요. 디맥냥이를 다시 켜 주세요 (그전까지 바꾼 것은 저장하지 않아요)" % nm)
                    return d
            except (OSError, ValueError):
                pass
        # 깨졌거나 끝내 못 읽음: 원본은 지우지 않고 옮겨 둠
        kept = ""
        try:
            bad = p + time.strftime(".broken_%Y%m%d_%H%M%S")
            os.replace(p, bad)
            kept = " (원래 파일은 %s 로 남겨 둠)" % os.path.basename(bad)
        except OSError:
            LOCKED.add(os.path.abspath(p))       # 옮겨 두지 못함: 덮어써서 없애지 않게 이번에는 저장하지 않음
        try:
            with open(p + ".bak", "rb") as f:
                raw = f.read()
            d = json.loads(raw.decode("utf-8-sig"))
            if ok(d):
                if os.path.abspath(p) not in LOCKED:
                    _replace_with(p, raw)        # 되살린 내용을 제자리에도 (안 그러면 다음에 켤 때 '파일 없음'이 됨)
                FILE_MSGS.append("%s 파일이 깨져서 지난번 사본으로 되살렸어요%s" % (nm, kept))
                return d
        except (OSError, ValueError):
            pass
        FILE_MSGS.append("%s 파일이 깨졌고 사본도 없어서 새로 시작해요%s" % (nm, kept))
        return None


_BAK_LOCK = threading.Lock()


def _keep_copy(p, raw):
    """멀쩡히 읽은 내용을 사본으로. 디스크에 쓰느라 창이 늦게 뜨지 않게 따로 씀 (daemon이 아니라 바로 꺼도 다 쓰고 끝남)"""
    with _BAK_LOCK:
        try:
            _replace_with(p, raw)
        except OSError:
            pass


def _replace_with(p, raw):
    """임시 파일에 다 쓴 뒤 바꿔치기: 저장 도중 꺼져도 예전 파일은 멀쩡하다. 내용이 이미 같으면 쓰지 않는다"""
    try:
        if os.path.getsize(p) == len(raw):
            with open(p, "rb") as f:
                if f.read() == raw:
                    return
    except OSError:
        pass
    tmp = p + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        for k in range(12):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:              # 다른 프로그램이 잠깐 잡고 있음
                if k == 11:
                    raise
                time.sleep(0.05)
    except OSError:
        try:
            os.remove(tmp)                       # 디스크가 가득 찼을 때 반쪽 파일을 남기지 않음
        except OSError:
            pass
        raise


def save_json(p, d, indent=None):
    """사용자 자료 저장. 실패해도 프로그램은 계속 돌고 상태줄로 알린다. 반환: 성공 여부"""
    try:
        with _FILE_LOCK:
            if os.path.abspath(p) in LOCKED:
                if not isinstance(d, list):
                    return False
                with open(p, "rb") as f:             # 곡 기록은 원래 파일 뒤에 새 곡만 붙임
                    was = json.loads(f.read().decode("utf-8-sig"))
                d = was + [x for x in d if x not in was]
            if isinstance(d, list) and indent is None:     # 곡 기록(몇 MB): 하나씩 글로 바꿔야 그동안 창이 안 멈춤 (나온 글은 같음)
                txt = "[" + ", ".join([json.dumps(x, ensure_ascii=False) for x in d]) + "]"
            else:
                txt = json.dumps(d, ensure_ascii=False, indent=indent)
            _replace_with(p, txt.encode("utf-8"))
        SAVE_BAD.pop(os.path.basename(p), None)
        return True
    except Exception:
        log_error("저장 " + os.path.basename(p))
        SAVE_BAD[os.path.basename(p)] = True
        FILE_MSGS.append("%s 파일을 저장하지 못했어요. 디스크에 남은 공간이 있는지, 디맥냥이 폴더에 쓸 수 있는지 봐 주세요." % os.path.basename(p))
        return False


DUMP_MAX = 40                # 진단용 화면은 모두 합쳐 이만큼만 (하나 약 8MB): 켜 둔 채 잊어도 디스크를 채우지 않게


def dump_room():
    """dumps 폴더에 더 저장할 수 있는 진단용 화면 수. 지우는 것은 사람이 함 (옛 파일도 아직 안 보낸 자료일 수 있음)"""
    try:
        n = sum(1 for x in os.listdir(os.path.join(app_dir(), "dumps")) if x.startswith("dump_") and x.endswith(".npz"))
    except OSError:
        n = 0
    return max(0, DUMP_MAX - n)


def config_path():
    return os.path.join(app_dir(), "config.json")


# 노트 인식 세대: 기록(_raw.csv) 첫 줄에 적는다. 2부터는 겹친 트리거 색을 레인 노트로 읽지 않으므로(R23)
# 곡 끝 정리(coach.prune_side_fakes)가 '키를 안 눌렀으니 가짜'라는 추측을 쓰지 않는다
# 3부터는 트리거·사이드 노트의 두께를 제대로 재므로 레인마다 ms를 더하던 보정(session.OLD_OFFSETS)을 쓰지 않는다
TRACK_VER = 3


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _sane(base, d):
    """설정값의 종류가 기본값과 다르면(숫자 자리에 글자나 null 등: 손으로 고치다 틀림) 그 값만 버림 → 기본값으로 켜짐.
    예전에는 값 하나 때문에 프로그램이 아예 안 켜졌음"""
    def kind(v):
        return "수" if isinstance(v, (bool, int, float)) else type(v).__name__

    def bad(v):                                  # NaN·무한대: 100% 범위가 무한대면 다 100%인 가짜 만점이 나옴
        return isinstance(v, float) and (v != v or abs(v) == float("inf"))
    return {k: (_sane(base.get(k) or {}, v) if isinstance(v, dict) and isinstance(base.get(k, {}), dict) else v) for k, v in d.items()
            if not bad(v) and (base.get(k) is None or kind(v) == kind(base[k]))}


def load():
    data = load_json(config_path(), lambda d: isinstance(d, dict))
    if data is None and not os.path.exists(config_path()):      # 처음 켬: 윈도우 언어로 시작 (쓰던 사람의 언어는 안 바꿈)
        from . import lang
        data = {"ui": {"lang": lang.system()}}
        return _merge(DEFAULTS, data)
    data = data or {}
    data = _sane(DEFAULTS, data)
    # v0.3.0의 자동 영점이 바꿔 놓은 보정값은 되돌린다 (기능 제거)
    if "auto_zero" in data:
        if data.get("auto_zero"):
            data["calib_ms"] = 0.0
        data.pop("auto_zero", None)
    data.pop("fs_text", None)
    data.pop("fs_seek", None)
    # 예전 캡처 방식(v0.4.6에서 없앰)으로 쓰던 설정: 새 방식의 영점으로 옮기고 키는 지움
    if data.get("capture_thread", True) is False:
        v = (data.get("calib_by_capture") or {}).get("thread")
        if v is not None:
            data["calib_ms"] = data["calib_common"] = float(v)
    data.pop("capture_thread", None)
    data.pop("calib_by_capture", None)
    # v0.6.1: 게임 모드 프리셋을 [기본] / [프리셋 사용]으로 나눔. 예전에 게임 모드를 바꿔 쓴 적이 있으면(프리셋이 2개 이상
    # 저장됐거나 프리스타일이 아닌 모드를 고른 상태) 프리셋 사용으로 그대로 이어 가고, 아니면 기본
    if data and "preset_on" not in data:
        gp = data.get("gmode_presets") or {}
        data["preset_on"] = bool(len(gp) >= 2 or (data.get("game_mode") or "프리스타일") != "프리스타일")
    # v0.6.2: 간단히/자세히 보기. 원래 쓰던 사람은 지금처럼 다 보이게(자세히), 새로 설치하면 간단히
    if data and "detail_view" not in data:
        data["detail_view"] = True
    # 예전 자동 판별 설정(mode = "auto")은 v0.6.2부터 auto_mode 켜기 + 지난 모드 4B로
    if data.get("mode") == "auto":
        data["auto_mode"] = True
    if data.get("mode") not in MODES:
        data["mode"] = "4B"
    if data.get("match_v", 1) < 2:
        # v0.3.22: 게임이 ±100ms 넘는 입력도 판정하는 것이 확인됨 → 짝짓기 범위 확대
        if float(data.get("match_window_ms", 100)) <= 100:
            data["match_window_ms"] = 150
        data["match_v"] = 2
    if data.get("match_v", 1) < 3:
        data["match_early_ms"] = 190
        data["match_v"] = 3
    if data.get("match_v", 1) < 4:
        # v0.3.28: MAX 100% 범위 = 41.67 (2.5/60초). 결과 화면 등급 경계로 확인. 41.6으로 두었던 것만 바꿈
        for k in ("window_ms", "fs_ms"):
            if abs(float(data.get(k, 41.67)) - 41.6) < 0.05:
                data[k] = 41.67
        data["match_v"] = 4
    if data.get("match_v", 1) < 5:
        # v0.3.29: 범위 칸이 소수 한 자리로 저장해 41.67 → 41.7이 되던 것 되돌림
        for k in ("window_ms", "fs_ms"):
            if abs(float(data.get(k, 41.67)) - 41.7) < 0.005:
                data[k] = 41.67
        data["match_v"] = 5
    col = data.get("colors")
    if isinstance(col, dict) and col.get("colors_v", 1) < 2:
        # v0.3.5: 다양한 노트 스킨 대응 기본값으로 갱신
        col.update({"lane_frac": 0.45, "gap_frac": 0.35, "colors_v": 2})
    if data.get("cap_rate") == 18:          # [초당 캡처] 18은 없앰: 가장 가까운 36으로
        data["cap_rate"] = 36
    ind = data.get("indicator")
    if isinstance(ind, dict) and ind.get("style_v", 1) < 2:
        ind.update({"width_frac": 0.45, "height": 58, "style_v": 2})
    if isinstance(ind, dict):
        ind.pop("range_ms", None)
    return _merge(DEFAULTS, data)


def save(cfg):
    return save_json(config_path(), cfg, indent=2)
