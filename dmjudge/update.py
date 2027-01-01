"""새 버전 확인과 자동 업데이트 (공개 저장소의 파일을 내려받기만 함. 기록·설정·키 입력은 보내지 않음)

순서: 저장소의 version.json을 읽어 새 버전인지 봄 → 전체 파일을 _update\\new에 받아 하나하나 해시로 확인 → 새 파일들만으로
켜지는지 따로 시험 → 프로그램을 끄면서 바꿔 넣음(finish) → 다시 켬.
지금 파일은 _update\\old에 남겨서 되돌릴 수 있음. 바꾸다 멈추면(정전 등) 다음에 켤 때 저절로 되돌림(startup).
새 버전이 두 번 이어서 제대로 안 켜져도 되돌림. 기록·설정 파일은 이름으로 막아 두어 절대 건드리지 않음(safe).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

VERSION = "1.0.4"
MAX_BYTES = 40 * 1024 * 1024
_BUSY = ("check", "down", "test")


def repo():
    from .edition import is_clean, is_obs
    return "DmJudge-Pure" if is_clean() else "DmJudge-OBS" if is_obs() else "DmJudge"


def info_url():
    return "https://raw.githubusercontent.com/rne123/%s/main/version.json" % repo()


def info_url2():
    """info_url이 안 될 때"""
    return "https://api.github.com/repos/rne123/%s/contents/version.json?ref=main" % repo()


def page_url():
    """[깃허브로 가기]: 저장소 첫 화면"""
    return "https://github.com/rne123/%s" % repo()


def history():
    """README.md의 '업데이트 내역' → [("h", "v0.8.1") / ("t", 글)]. 파일이 없으면 빈 목록"""
    try:
        with open(os.path.join(root(), "README.md"), encoding="utf-8-sig") as f:
            t = f.read()
    except (OSError, ValueError):
        return []
    out, on = [], False
    for s in t.splitlines():
        s = s.rstrip()
        if s.startswith("## "):
            on = s[3:].strip() == "업데이트 내역"
        elif on and s.startswith("### "):
            out.append(("h", s[4:].strip()))
        elif on and s.strip() and not s.strip().startswith("<"):
            s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s).replace("**", "").replace("`", "")      # 굵은 글씨·링크 표시 빼기
            out.append(("t", re.sub(r"^(\s*)[-*] ", lambda m: m.group(1) + "• ", s)))
    return out


def zip_url():
    return "https://codeload.github.com/rne123/%s/zip/refs/heads/main" % repo()


def root():
    try:
        from .config import app_dir
        return app_dir()
    except Exception:                        # 바꾸다 멈춰서 config.py가 깨져 있어도 되돌릴 수 있게
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def work(*p):
    return os.path.join(root(), "_update", *p)


def num(v):
    """'0.7.1' → (0, 7, 1). 모양이 다르면 None"""
    return tuple(int(x) for x in v.split(".")) if isinstance(v, str) and re.fullmatch(r"\d+(\.\d+){1,3}", v) else None


def newer(a, b):
    a, b = num(a), num(b)
    return a is not None and b is not None and a > b


def digest(b):
    """줄바꿈 방식(CRLF/LF)이 달라도 같은 값"""
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()


_KEEP_FILES = {"config.json", "results.json", "songdb_user.json", "chartdb_user.json", "coach_history.json", "chart_report.txt", "error_log.txt", "capture_crash.log"}
_KEEP_DIRS = {"dumps", "_update", "__pycache__", ".venv", ".git"}


def safe(p):
    """바꿔도 되는 파일 이름인지: 이 폴더 안의 프로그램 파일만. 사용자의 기록·설정과 폴더 밖은 안 됨"""
    if not isinstance(p, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)*", p):
        return False
    q = p.lower().split("/")
    if any(x.strip(".") == "" or x.endswith(".") or x in _KEEP_DIRS for x in q):
        return False
    return q[-1] not in _KEEP_FILES and not q[-1].endswith((".csv", ".bak", ".pyc", ".npz")) and ".broken_" not in q[-1]


class Cut(ConnectionError):
    """인터넷에서 받지 못함. why: 실패 화면에 보일 까닭"""

    def __init__(self, why, more=""):
        super().__init__("%s %s" % (why, more))
        self.why = why


W_CERT, W_SLOW, W_NAME, W_CUT, W_SHUT = ("까닭: 인증서를 확인하지 못했어요", "까닭: 응답이 너무 늦어요", "까닭: 인터넷 주소를 찾지 못했어요",
                                         "까닭: 중간에 연결이 끊겼어요", "까닭: 서버에 연결하지 못했어요")


def reason(e):
    """실패 화면에 보일 까닭 한 줄 (제보 사진만 보고도 원인을 알 수 있게)"""
    import http.client
    import socket
    import ssl
    import urllib.error
    import zipfile
    if isinstance(e, Cut):
        return e.why
    if isinstance(e, urllib.error.HTTPError):
        return "까닭: 서버가 오류 %d번을 보냈어요" % e.code
    if isinstance(e, urllib.error.URLError) and isinstance(e.reason, Exception):
        e = e.reason
    if isinstance(e, ssl.SSLCertVerificationError):
        return W_CERT
    if isinstance(e, TimeoutError):
        return W_SLOW
    if isinstance(e, socket.gaierror):
        return W_NAME
    if isinstance(e, (ConnectionResetError, ConnectionAbortedError, http.client.HTTPException, ssl.SSLError)):
        return W_CUT
    if isinstance(e, (ConnectionError, urllib.error.URLError)) or getattr(e, "winerror", None) in (10013, 10051, 10065):
        return W_SHUT
    if isinstance(e, zipfile.BadZipFile):
        return "까닭: 받은 파일이 깨졌어요"
    if isinstance(e, subprocess.TimeoutExpired):
        return "까닭: 새 버전을 시험하는 데 너무 오래 걸렸어요"
    if isinstance(e, OSError):
        return "까닭: 파일을 쓰지 못했어요 (%s)" % (getattr(e, "winerror", None) or e.errno or type(e).__name__)
    return "까닭: %s" % type(e).__name__


def _curl(url, limit, step=None, data=None, ctype=""):
    """윈도우에 들어 있는 curl로 받음: 인증서를 윈도우가 직접 확인해서, 파이썬이 인증서를 못 찾는 PC에서도 될 수 있음.
    data가 있으면 보냄(의견 보내기). 그때는 받은 내용 끝에 "\n마지막 주소"를 붙여 돌려줌"""
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    if not os.path.isfile(exe):
        raise Cut(W_SHUT, "no curl")
    a = [exe, "-q", "-sSfL", "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "12", "-Y", "1", "-y", "20", "--max-time", "600",
         "-A", "DmJudge-update"] + (["-H", "Accept: application/vnd.github.raw"] if "//api." in url else [])
    a += (["-H", "Content-Type: " + ctype, "--data-binary", "@-", "-w", "\\n%{url_effective}"] if data is not None else []) + [url]
    p = subprocess.Popen(a, stdin=subprocess.DEVNULL if data is None else subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=0x08000000)
    out = bytearray()
    try:
        if data is not None:
            try:
                p.stdin.write(data)                            # curl은 다 읽은 뒤에 보내기 시작함
                p.stdin.close()
            except OSError:
                pass                                           # 먼저 끝남: 까닭은 아래 끝값으로
        while True:
            b = p.stdout.read(65536)
            if not b:
                break
            out += b
            if len(out) > limit:
                raise ValueError("파일이 너무 커요")
            if step:
                step(len(out))
        err = p.stderr.read().decode("utf-8", "replace")[-300:]
        rc = p.wait(timeout=10)
    finally:
        if p.poll() is None:
            p.kill()
        p.stdout.close()
        p.stderr.close()
    if rc:
        m = re.search(r"error: (\d{3})", err) if rc == 22 else None
        if m:
            raise Cut("까닭: 서버가 오류 %d번을 보냈어요" % int(m.group(1)))
        raise Cut({6: W_NAME, 28: W_SLOW, 35: W_CERT, 60: W_CERT, 77: W_CERT, 18: W_CUT, 56: W_CUT}.get(rc, W_SHUT), "curl %d %s" % (rc, err))
    return bytes(out)


def _get(url, limit, step=None):
    import urllib.request
    h = {"User-Agent": "DmJudge-update", "Accept": "application/vnd.github.raw"} if "//api." in url else {"User-Agent": "DmJudge-update"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=12) as r:
        out, n = bytearray(), r.headers.get("Content-Length")
        while True:
            b = r.read(65536)
            if not b:
                if n and n.isdigit() and len(out) < int(n):      # 덜 받고 끊긴 것: 다 받은 줄 알고 넘어가지 않게
                    raise Cut(W_CUT, "%d / %s" % (len(out), n))
                return bytes(out)
            out += b
            if len(out) > limit:
                raise ValueError("파일이 너무 커요")
            if step:
                step(len(out))


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(p + ".tmp", p)


def _drop(*names):
    for n in names:
        p = work(n)
        try:
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        except OSError:
            pass


def _move(src, dst):
    """한 파일을 바꿔 넣음 (백신 등이 잠깐 잡고 있으면 조금 기다렸다 다시)"""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    for k in range(20):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if k == 19:
                raise
            time.sleep(0.1)


# ---------------------------------------------------------------- 받기 (따로 도는 스레드에서)
def _first(*ways):
    """차례로 해 보고 처음 된 것. 모두 안 되면 첫 오류(나머지는 오류 기록에 같이 남김). 인터넷 오류일 때만 다음으로 넘어감"""
    import http.client
    bad = []
    for i, f in enumerate(ways):
        try:
            return f()
        except (OSError, http.client.HTTPException) as e:     # URLError·끊김·시간 초과는 모두 OSError
            bad.append(e)
            if i < len(ways) - 1:
                time.sleep(1.0)
    if hasattr(bad[0], "add_note"):
        for e in bad[1:]:
            bad[0].add_note("then: %s %s" % (type(e).__name__, str(e)[:200]))
    raise bad[0]


def tag_url(ver, p):
    """그 버전으로 올린 파일 하나 (버전 태그라서 나중에 안 바뀜)"""
    return "https://raw.githubusercontent.com/rne123/%s/v%s/%s" % (repo(), ver, p)


def one_by_one(d, step=None):
    """압축 파일을 못 받을 때(그 주소만 막히거나 끊기는 곳이 있음, 2026-12-30 제보): 파일을 하나씩 받아 같은 모양의 압축으로 만듦.
    맞는 파일인지는 unpack이 똑같이 확인함"""
    import io
    import zipfile
    out, n = io.BytesIO(), 0
    v = d["version"]
    with zipfile.ZipFile(out, "w") as z:
        for p in ["version.json"] + sorted(d["files"]):
            if p != "version.json" and not safe(p):
                raise Mixed(p)
            u = tag_url(v, p)
            b = _first(lambda: _get(u, MAX_BYTES), lambda: _get(u, MAX_BYTES), lambda: _curl(u, MAX_BYTES))
            n += len(b)
            if n > MAX_BYTES * 2:
                raise ValueError("파일이 너무 커요")
            z.writestr("x/" + p, b)
            if step:
                step(n)
    return out.getvalue()


def fetch_info():
    """저장소의 최신 버전 정보"""
    u = info_url()
    d = json.loads(_first(lambda: _get(u, 200000), lambda: _get(u, 200000), lambda: _curl(u, 200000), lambda: _get(info_url2(), 200000)).decode("utf-8"))
    if num(d.get("version")) is None:
        raise ValueError("버전 정보를 읽지 못했어요")
    return d


class Parts(Exception):
    """새 버전에 다른 부품이 필요함: 지금 켜져 있는 프로그램의 부품을 바꾸다 실패하면 둘 다 못 쓰게 되므로 새로 받게 함"""


class Mixed(Exception):
    """받은 파일이 버전 정보와 다름 (올리는 중이거나 받다가 깨짐)"""


def unpack(blob):
    """받은 압축을 확인하며 _update\\new에 풂. 반환: 버전 정보. 하나라도 다르면 아무것도 바꾸지 않고 Mixed"""
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = {}
        for i in z.infolist():
            if not i.is_dir() and "/" in i.filename:
                names[i.filename.split("/", 1)[1]] = i
        if "version.json" not in names or names["version.json"].file_size > 200000:
            raise Mixed("version.json")
        d = json.loads(z.read(names["version.json"]).decode("utf-8"))
        files = d.get("files")
        if not isinstance(files, dict) or "main.py" not in files or "dmjudge/update.py" not in files or not newer(d.get("version"), VERSION):
            raise Mixed("version")
        bad = [p for p in files if not safe(p) or p not in names]
        if bad or sum(names[p].file_size for p in files) > MAX_BYTES * 2:
            raise Mixed(str(bad[:3]))
        _drop("new", "ready.json")
        for p, h in files.items():
            b = z.read(names[p])
            if digest(b) != h:
                raise Mixed(p)
            if p.lower().endswith(".bat") and b"\r\n" not in b:
                b = b.replace(b"\n", b"\r\n")                 # 배치 파일은 줄바꿈이 CRLF여야 함
            q = work("new", *p.split("/"))
            os.makedirs(os.path.dirname(q), exist_ok=True)
            with open(q, "wb") as f:
                f.write(b)
    return d


def _run(args, cwd, timeout):
    p = subprocess.run([sys.executable] + args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=timeout, creationflags=0x08000000 | 0x4000)      # 창 없이, 우선순위 낮게
    return p.returncode, p.stdout.decode("utf-8", "replace")[-1500:]


def try_new():
    """새 파일들만으로 프로그램이 불러와지는지 따로 켜서 봄. 부품은 건드리지 않음"""
    try:
        with open(os.path.join(root(), "requirements.txt"), "rb") as f:
            old = digest(f.read())
    except OSError:
        old = None
    q = work("new", "requirements.txt")
    if os.path.exists(q):
        with open(q, "rb") as f:
            same = digest(f.read()) == old
        if not same:
            rc, out = _run(["-m", "pip", "install", "--dry-run", "--disable-pip-version-check", "-r", q], work("new"), 300)
            if rc or "Would install" in out:
                raise Parts(out)
    code = ("import sys,os;sys.path.insert(0,os.getcwd());import importlib,main;"
            "[importlib.import_module('dmjudge.'+f[:-3]) for f in sorted(os.listdir('dmjudge')) if f.endswith('.py') and f[0]!='_']")
    rc, out = _run(["-B", "-c", code], work("new"), 90)
    if rc:
        raise RuntimeError("새 버전이 켜지지 않음\n" + out)


# ---------------------------------------------------------------- 바꿔 넣기 (프로그램을 끄면서, 자식 프로세스가 모두 끝난 뒤)
def _restore(j):
    """_update\\old에 남긴 파일로 되돌림. j: 바꾼 파일 목록 (added: 전에는 없던 파일)"""
    for p in j["files"]:
        if not safe(p):
            continue
        dst = os.path.join(root(), *p.split("/"))
        if p in j["added"]:
            if os.path.exists(dst):
                os.remove(dst)
            continue
        tmp = work("tmp")
        shutil.copy2(work("old", *p.split("/")), tmp)
        _move(tmp, dst)
    shutil.rmtree(os.path.join(root(), "dmjudge", "__pycache__"), ignore_errors=True)


def apply_new():
    """_update\\new를 넣음. 하나라도 실패하면 모두 되돌림"""
    r = _load(work("ready.json"))
    if not r:
        return None
    files = [p for p in r["files"] if safe(p)]
    j = {"from": VERSION, "to": r["version"], "files": files, "added": []}
    try:
        _drop("old", "old.json")
        for p in files:
            src = os.path.join(root(), *p.split("/"))
            if os.path.exists(src):
                q = work("old", *p.split("/"))
                os.makedirs(os.path.dirname(q), exist_ok=True)
                shutil.copy2(src, q)
                with open(q, "rb+") as f:                     # 정전이 나도 되돌릴 파일이 비어 있지 않게 디스크까지 씀
                    os.fsync(f.fileno())
            else:
                j["added"].append(p)
        _save(work("journal.json"), j)                        # 여기부터 멈추면 다음에 켤 때 되돌림
        for p in files:
            _move(work("new", *p.split("/")), os.path.join(root(), *p.split("/")))
        shutil.rmtree(os.path.join(root(), "dmjudge", "__pycache__"), ignore_errors=True)
        _save(work("old.json"), j)
        _save(work("trial.json"), {"n": 0})
        _save(work("result.json"), {"ok": True, "to": r["version"]})
        _drop("journal.json")
    except Exception as e:
        from .config import log_error
        log_error("업데이트")
        if os.path.exists(work("journal.json")):
            try:
                _restore(j)
            except Exception:
                log_error("업데이트 되돌리기")                 # 파일이 아직 잡혀 있음: 다시 켤 때 startup이 이어서 되돌림
                return True
            _drop("journal.json")
        _drop("old", "old.json", "trial.json", "new", "ready.json")       # 먼저 지움: 디스크가 가득 찼으면 자리가 나야 결과를 적음
        try:
            _save(work("result.json"), {"ok": False, "why": str(e)[:200]})
        except OSError:
            pass
    _drop("new", "ready.json")
    return True


def back_info():
    """되돌릴 수 있는 이전 버전 (없으면 None)"""
    j = _load(work("old.json"))
    return j if j and j.get("to") == VERSION and os.path.isdir(work("old")) else None


def go_back(j, why="back"):
    """이전 버전으로"""
    _save(work("journal.json"), j)
    _restore(j)
    _save(work("result.json"), {"ok": True, "to": j["from"], why: True, "bad": j["to"]})
    _drop("journal.json", "old", "old.json", "trial.json")


def startup():
    """켜자마자 (창을 만들기 전, 하나만 켜졌는지 확인한 뒤). True: 파일을 되돌렸으니 새로 켜야 함"""
    try:
        if not os.path.isdir(work()):
            return False
        j = _load(work("journal.json"))
        if j:                                                  # 바꾸다가 멈췄음
            _restore(j)
            _save(work("result.json"), {"ok": False, "why": "바꾸는 중에 꺼졌어요"})
            _drop("journal.json", "old", "old.json", "trial.json", "new", "ready.json")
            return True
        t = _load(work("trial.json"))
        if t:
            if t["n"] >= 2 and back_info():                    # 새 버전이 두 번 이어서 제대로 안 켜짐
                go_back(back_info(), "auto")
                return True
            _save(work("trial.json"), {"n": t["n"] + 1})
    except Exception:
        from .config import log_error
        log_error("업데이트 확인")
    return False


def works():
    """새 버전이 잘 켜졌음 (창이 뜨고 잠깐 돌았거나, 사용자가 창을 닫음)"""
    if os.path.exists(work("trial.json")):
        _drop("trial.json")


def relaunch():
    subprocess.Popen([sys.executable, os.path.join(root(), "main.py")], cwd=root(), close_fds=True)


# ---------------------------------------------------------------- 창에서 쓰는 상태
class Updater:
    """state: idle / check / latest / new / down / test / ready / error. 일은 스레드에서, 창은 상태만 봄"""

    def __init__(self, cfg):
        self.cfg, self.state, self.info, self.why, self.pct, self.at = cfg, "idle", None, "", 0, 0.0
        self.code = ""                                         # 실패한 까닭 한 줄 (reason)
        self.todo = None                                       # 끄면서 할 일: "new" / "back"
        r = _load(work("result.json"))
        self.result = r
        if r:
            _drop("result.json")

    @property
    def busy(self):
        return self.state in _BUSY

    @property
    def dot(self):
        """새 버전으로 실제로 바꿀 때까지 늘 켜 둠: 종을 눌러도, 업데이트가 실패해도, 이전 버전으로 되돌렸어도 (2026-12-30 사용자 요청)"""
        return bool(self.info) and self.state != "latest"

    def _go(self, state, fn):
        if self.busy or self.state == "ready":
            return
        self.state, self.why, self.code, self.pct = state, "", "", 0

        def run():
            try:
                fn()
            except Exception as e:
                import http.client
                import ssl
                import urllib.error
                import zipfile
                if state == "check" and self.info:             # 새 버전이 있는 것은 이미 앎: 다시 확인하다 끊긴 것은 업데이트 실패가 아님
                    self.state = "new"
                    return
                net = isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, ssl.SSLError, zipfile.BadZipFile))
                self.code = "" if isinstance(e, (Mixed, Parts)) else reason(e)
                if isinstance(e, Mixed):
                    self.why = "새 버전이 아직 다 올라오지 않았어요. 잠시 뒤에 다시 해 주세요."
                elif isinstance(e, Parts):
                    self.why = "이번 버전은 필요한 부품이 달라서 새로 받아야 해요. [깃허브로 가기]에서 받아 주세요."
                elif net and state == "down":                  # 버전 정보는 받았는데 파일을 못 받음
                    from .config import log_error
                    log_error("업데이트 받기")
                    self.why = "새 버전 파일을 받지 못했어요. 잠시 뒤에 다시 해 보고, 계속 안 되면 [깃허브로 가기]에서 받아 주세요."
                elif net:
                    self.why = "새 버전 정보를 받지 못했어요. 인터넷 연결을 확인하고 다시 해 주세요."
                else:
                    from .config import log_error
                    log_error("업데이트")
                    self.why = "업데이트하지 못했어요. 지금 버전은 그대로예요."
                self.state = "error"
        threading.Thread(target=run, daemon=True).start()

    def check(self):
        def fn():
            self.at = time.time()
            d = fetch_info()
            self.info = d if newer(d["version"], VERSION) else None
            self.state = "new" if self.info else "latest"
        self._go("check", fn)

    def get(self):
        """새 버전을 받아서 시험까지. 다 되면 ready"""
        def fn():
            size = max(1, int(self.info.get("bytes") or 1))

            def step(n):
                self.pct = min(99, int(100 * n / size))
            z = zip_url()
            blob = _first(lambda: _get(z, MAX_BYTES, step), lambda: _get(z, MAX_BYTES, step), lambda: _curl(z, MAX_BYTES, step), lambda: one_by_one(self.info, step))
            d = unpack(blob)
            self.state = "test"
            try_new()
            _save(work("ready.json"), {"version": d["version"], "files": list(d["files"])})
            self.todo, self.state = "new", "ready"
        self._go("down", fn)

    def back(self):
        if back_info() and not self.busy:
            self.todo, self.state = "back", "ready"

    def finish(self):
        """프로그램이 다 끝난 뒤 (main). True: 다시 켜야 함"""
        if self.todo == "new":
            return bool(apply_new())
        if self.todo == "back":
            j = back_info()
            if j:
                go_back(j)
            return True
        return False
