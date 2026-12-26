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

VERSION = "0.7.7"
MAX_BYTES = 40 * 1024 * 1024
_BUSY = ("check", "down", "test")


def repo():
    from .edition import is_obs
    return "DmJudge-OBS" if is_obs() else "DmJudge"


def info_url():
    return "https://raw.githubusercontent.com/rne123/%s/main/version.json" % repo()


def page_url():
    """[깃허브로 가기]: 저장소 첫 화면"""
    return "https://github.com/rne123/%s" % repo()


def zip_url():
    return "https://codeload.github.com/rne123/%s/zip/refs/heads/main" % repo()


def root():
    from .config import app_dir
    return app_dir()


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


_KEEP_FILES = {"config.json", "results.json", "songdb_user.json", "coach_history.json", "error_log.txt", "capture_crash.log"}
_KEEP_DIRS = {"dumps", "_update", "__pycache__", ".venv", ".git"}


def safe(p):
    """바꿔도 되는 파일 이름인지: 이 폴더 안의 프로그램 파일만. 사용자의 기록·설정과 폴더 밖은 안 됨"""
    if not isinstance(p, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)*", p):
        return False
    q = p.lower().split("/")
    if any(x.strip(".") == "" or x.endswith(".") or x in _KEEP_DIRS for x in q):
        return False
    return q[-1] not in _KEEP_FILES and not q[-1].endswith((".csv", ".bak", ".pyc", ".npz")) and ".broken_" not in q[-1]


def _get(url, limit, step=None):
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DmJudge-update"}), timeout=12) as r:
        out = bytearray()
        while True:
            b = r.read(65536)
            if not b:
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
def fetch_info():
    """저장소의 최신 버전 정보"""
    d = json.loads(_get(info_url(), 200000).decode("utf-8"))
    if num(d.get("version")) is None:
        raise ValueError("버전 정보를 읽지 못했어요")
    return d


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
    """새 파일들만으로 프로그램이 불러와지는지 따로 켜서 봄 (새로 필요한 부품이 있으면 먼저 설치)"""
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
            rc, out = _run(["-m", "pip", "install", "--disable-pip-version-check", "-r", q], work("new"), 600)
            if rc:
                raise RuntimeError("부품 설치 실패\n" + out)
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
        _drop("old", "old.json", "trial.json")
        _save(work("result.json"), {"ok": False, "why": str(e)[:200]})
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
        self.todo = None                                       # 끄면서 할 일: "new" / "back"
        r = _load(work("result.json"))
        self.result = r
        if r:
            _drop("result.json")
            if r.get("bad"):
                cfg["update_skip"] = r["bad"]                  # 되돌린 버전은 빨간 점으로 다시 권하지 않음

    @property
    def busy(self):
        return self.state in _BUSY

    @property
    def dot(self):
        return bool(self.info) and self.info["version"] != self.cfg.get("update_skip") and self.state != "latest"

    def _go(self, state, fn):
        if self.busy or self.state == "ready":
            return
        self.state, self.why, self.pct = state, "", 0

        def run():
            try:
                fn()
            except Exception as e:
                import urllib.error
                if isinstance(e, Mixed):
                    self.why = "새 버전이 아직 다 올라오지 않았어요. 잠시 뒤에 다시 해 주세요."
                elif isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)):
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
            blob = _get(zip_url(), MAX_BYTES, step)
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
