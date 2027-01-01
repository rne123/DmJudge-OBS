"""[의견 보내기]: 사용자가 쓴 글을 만든 사람의 구글 폼으로 보냄. [보내기]를 눌렀을 때만, 쓴 글과 버전, 직접 넣은 사진, 켠 사람만 오류 기록을 보냄.
기록·설정·키 입력은 보내지 않고 화면을 저절로 찍어 보내지도 않음. 답장받을 곳은 안 쓰면 빈칸 그대로 감(익명). 모인 글은 구글 폼의 [응답]에서 봄."""
from __future__ import annotations

FORM = "1FAIpQLSfN5IGwpoDBXlD3SMCgNttwL9SGTNMg2P5f_Q46TgqrfLqLFg"      # 구글 폼 주소의 /d/e/ 뒤 글자
ENTRY = {"text": "entry.1598035909", "who": "entry.1207967218", "ver": "entry.1079556125"}      # 폼 칸 번호 (entry.숫자)
MAX = 3000
LOG_MAX = 4000                # 오류 기록은 최근 것부터 이만큼 (글자)
# 사진 받는 곳: 만든 사람의 구글 앱스 스크립트 주소(…/exec). 폼은 로그인 없이는 파일을 못 받아서 사진만 여기로 보냄. 비어 있으면 사진 칸이 안 보임
PIC_URL = "https://script.google.com/macros/s/AKfycbyu5FbGP3cn32vjd5gEtj_fxuu4zC4SODfOsfya3vu0B0-dw5k74z1FTjqP2IJ9-G7s/exec"
PIC_SIDE, PIC_BYTES = 3840, 4_000_000      # 긴 쪽 픽셀, 보내는 파일 크기 한도


def url():
    return "https://docs.google.com/forms/d/e/%s/formResponse" % FORM


def version():
    from . import edition, update
    return "v%s %s" % (update.VERSION, edition.name())


def pack(im):
    """PIL 그림 → 보낼 JPEG. 새로 저장하므로 사진에 붙은 정보(찍은 곳·기기)는 빠짐"""
    import io
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((PIC_SIDE, PIC_SIDE), Image.LANCZOS)
    while True:
        for q in (92, 80, 60):
            b = io.BytesIO()
            im.save(b, "JPEG", quality=q)
            if b.tell() <= PIC_BYTES:
                return b.getvalue()
        im = im.resize((max(1, im.width // 2), max(1, im.height // 2)), Image.LANCZOS)      # 그래도 크면 절반으로


def _post(u, data, ctype, timeout):
    """보내고 (마지막 주소, 받은 내용). 인증서를 못 찾은 것은 아직 아무것도 안 보낸 때라 윈도우 curl로 한 번 더.
    다른 실패는 이미 갔을 수도 있어서 저절로 다시 보내지 않음 (같은 글이 두 번 가지 않게)"""
    import http.client
    import ssl
    import urllib.error
    import urllib.request
    from . import update as U
    try:
        with urllib.request.urlopen(urllib.request.Request(u, data, {"User-Agent": "DmJudge", "Content-Type": ctype}), timeout=timeout) as r:
            return (r.geturl() if r.status == 200 else ""), r.read(4000)
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ssl.SSLCertVerificationError):
            raise
    except http.client.HTTPException as e:
        raise U.Cut(U.W_CUT, type(e).__name__)
    b, _, end = U._curl(u, 2_000_000, data=data, ctype=ctype).rpartition(b"\n")
    return end.decode("ascii", "replace"), b[:4000]


def send_pic(jpg):
    """사진을 보내고 만든 사람만 열 수 있는 드라이브 주소를 받음. 안 되면 OSError"""
    import base64
    import json
    from .update import Cut
    b = _post(PIC_URL, json.dumps({"pic": base64.b64encode(jpg).decode("ascii")}).encode("ascii"), "application/json", 60)[1]
    try:
        u = json.loads(b.decode("utf-8")).get("url", "")
    except (ValueError, AttributeError):
        u = ""
    if not isinstance(u, str) or not u.startswith("https://drive.google.com/"):
        raise Cut("까닭: 사진 받는 곳이 받지 않았어요")
    return u


def error_log():
    """error_log.txt의 뒷부분 (가장 최근 오류들). 없거나 비었으면 "". 윈도우 사용자 이름이 든 경로는 ~ 로 바꿈"""
    import os
    from .config import app_dir, hide_home
    try:
        with open(os.path.join(app_dir(), "error_log.txt"), "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - 4 * LOG_MAX))
            t = hide_home(f.read().decode("utf-8", "ignore").replace("\r\n", "\n")).strip()
    except OSError:
        return ""
    if len(t) <= LOG_MAX:
        return t
    t = t[-LOG_MAX:]
    i = t.find("\n[2")                                   # 잘린 첫 오류는 빼고 온전한 것부터
    return t[i + 1:] if i >= 0 else t


def fresh_log():
    """지금 버전에서 난 오류가 기록에 있는지 (이미 고친 옛 버전의 오류뿐이면 같이 보낼지 묻지 않음)"""
    import re
    return bool(re.search(r"^\[2[^\n]*" + re.escape("· " + version()), error_log(), re.M))


def _ok(s):
    """반쪽만 남은 이모지 때문에 보내기가 멈추지 않게"""
    return s.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def body(text, who="", pic="", log="", limit=MAX):
    """보낼 내용 전부 (이것 말고는 아무것도 안 보냄). pic = 먼저 보낸 사진의 주소, log = [오류 기록도 같이 보내기]를 켰을 때만"""
    return {ENTRY["text"]: _ok(text.strip()[:limit]) + ("\n\n[사진] " + pic if pic else "") + ("\n\n[오류 기록]\n" + log if log else ""), ENTRY["who"]: _ok(who.strip()[:100]), ENTRY["ver"]: version()}


def send(text, who="", pic="", log="", limit=MAX):
    """보내고 구글이 받았는지 확인. 안 되면 OSError"""
    import urllib.parse
    from .update import Cut
    b = urllib.parse.urlencode(body(text, who, pic, log, limit)).encode("ascii")
    u = _post(url(), b, "application/x-www-form-urlencoded", 15)[0]      # 칸이 안 맞으면 400 → HTTPError(OSError)
    if "formResponse" not in u:                                   # 폼을 닫아 두면 closedform, 로그인을 요구하면 다른 주소로 감
        raise Cut("까닭: 의견 받는 곳이 닫혀 있어요")
