"""디맥 판정 분석기 - 실행 진입점 (Windows)."""
import multiprocessing as mp
import os
import threading
import time
from collections import deque

# numpy가 켜질 때 프로세스마다 계산용 스레드 자리로 메모리 370MB를 예약하던 것을 막음 (큰 행렬 계산이 없어 결과·속도는 같음)
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def only_one():
    """같은 폴더의 디맥냥이가 이미 켜져 있으면 False. 두 개를 켜면 나중에 저장한 쪽이 다른 쪽 곡 기록을 지운다"""
    try:
        import ctypes
        import hashlib
        import os
        from dmjudge.config import app_dir
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        nm = hashlib.md5(os.path.normcase(os.path.abspath(app_dir())).encode("utf-8")).hexdigest()
        only_one.name = nm
        k32.OpenMutexW.restype = ctypes.c_void_p
        k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        end = time.time() + 20.0
        while True:
            only_one.handle = k32.CreateMutexW(None, 0, "Local\\DmJudge_" + nm)      # 프로그램이 끝날 때까지 잡아 둠
            if ctypes.get_last_error() != 183:          # ERROR_ALREADY_EXISTS
                return True
            k32.CloseHandle(only_one.handle)
            # 앞에 켠 것이 저장하며 꺼지는 중이면 오류를 띄우지 않고 다 꺼질 때까지 기다렸다가 켬
            h = k32.OpenMutexW(0x100000, 0, "Local\\DmJudgeClosing_" + nm)
            if h:
                k32.CloseHandle(h)
                only_one.waited = True
            elif not getattr(only_one, "waited", False):
                return False
            else:                                       # 방금 다 꺼졌거나, 그사이 다른 것이 켜짐: 한 번만 더 봄
                only_one.waited = False
            if time.time() > end:
                return False
            time.sleep(0.05)
    except Exception:
        return True


def mark_closing():
    """끄는 중이라고 알림: 이때 새로 켠 쪽은 기다린다 (only_one)"""
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        mark_closing.handle = k32.CreateMutexW(None, 0, "Local\\DmJudgeClosing_" + only_one.name)
    except Exception:
        pass


def free_one():
    """다시 켤 때: 새로 켜지는 쪽이 '이미 켜져 있음'으로 보지 않게 놓아 줌"""
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle(only_one.handle)
    except Exception:
        pass


def save_unread_pics(pics):
    """결과를 끝내 못 읽은 판의 화면(JPEG)들을 dumps\\unread_*.jpg로. 이 이름의 옛 파일은 최근 18장만 남김"""
    import glob
    from dmjudge.config import app_dir
    from dmjudge.config import log_error
    try:
        d = os.path.join(app_dir(), "dumps")
        os.makedirs(d, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for i, b in enumerate(pics):
            with open(os.path.join(d, "unread_%s_%d.jpg" % (stamp, i)), "wb") as f:
                f.write(b)
        for p in sorted(glob.glob(os.path.join(d, "unread_*.jpg")))[:-18]:
            os.remove(p)
    except OSError as e:
        log_error("못 읽은 화면 저장", str(e))


def main():
    if not only_one():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "디맥냥이가 이미 켜져 있어요. 작업 표시줄에서 찾아 주세요.\n"
                                         "(두 개를 켜면 곡 기록이 서로 지워질 수 있어서 하나만 켜져요)", "디맥냥이", 0x40)
        return
    from dmjudge import update
    if update.startup():                 # 업데이트가 중간에 멈췄거나 새 버전이 안 켜져서 이전 버전으로 되돌림 → 새로 켬
        free_one()
        update.relaunch()
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 고해상도 화면에서 좌표 어긋남 방지
    except Exception:
        pass
    try:
        import ctypes
        # 타이머 정밀도 1ms (기본 15.6ms면 화면 갱신이 최대 15ms 늦어짐) + 우선순위 '보통보다 높음'
        ctypes.windll.winmm.timeBeginPeriod(1)
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x8000)
    except Exception:
        pass
    from dmjudge.power import no_throttle
    no_throttle()                        # 윈도우 11 효율 모드·타이머 제한에서 빼 달라고 (게임이 앞에 있어도 제 속도)
    import tkinter as tk
    from tkinter import messagebox

    from dmjudge import config as C
    from dmjudge.config import log_error
    from dmjudge.session import Session, RESULTS_MSGS
    from dmjudge.ui import App
    from dmjudge.keys_win import key_process_main
    from dmjudge.capture import capture_process_main, grab_fullscreen, fs_key

    cfg = C.load()
    C.save(cfg)
    ses = Session(cfg)
    key_q, cap_q, cmd_q = mp.Queue(), mp.Queue(), mp.Queue()
    cmd_q.cancel_join_thread()               # 캡처가 안 읽은 명령이 남으면 끌 때 끝없이 기다려 '이미 켜져 있어요'가 뜨던 것: 버리고 끝냄
    key_stop, cap_stop = mp.Event(), mp.Event()
    procs = {"key": None, "cap": None}
    nid_base = [-10000000]
    fs_seen, fs_last = [0], [None]           # 이번 곡에서 읽은 게임 글자 수, 자리 찾기에 넘긴 마지막 글자
    unread_t = [0.0]
    ses.autosave = True

    def let_listen():
        """끄는 중: 소식을 받는 스레드가 메인 스레드의 대답(dm_wake)을 기다리고 있으면 놓아 줌.
        안 그러면 그 스레드는 여기를, 여기는 그 스레드가 넘겨줄 'bye'를 기다려 제한 시간(2~5초)까지 멈췄음"""
        try:
            while root.tk.dooneevent(2 | 8):     # 기다리지 않음 | 다른 스레드의 부름만 (단추·타이머는 건드리지 않음)
                pass
        except Exception:
            pass

    def wait_end(p, sec):
        """프로세스가 끝나기를 기다림 (끄는 중이면 소식 받는 스레드를 막지 않으면서)"""
        end = time.time() + sec
        while closing[0] and p.is_alive() and time.time() < end:
            let_listen()
            p.join(timeout=0.01)
        p.join(timeout=max(0.0, end - time.time()))

    class Ctrl:
        def save_cfg(self):
            C.save(cfg)

        def start_capture(self):
            if not cfg.get("geometry"):
                app.set_status(msg="'영역 보정'으로 플레이 영역과 판정선을 먼저 지정해 주세요.")
                return
            cap_stop.clear()
            nid_base[0] += 10000000              # 다시 켤 때마다 노트 번호가 앞과 겹치지 않게
            p = mp.Process(target=capture_process_main, args=(cap_q, cap_stop, cfg, cmd_q, nid_base[0]), daemon=True)
            p.start()
            procs["cap"] = p
            cap_new[0] = True                    # 새 캡처는 아무것도 모름: 곡 끝을 기다리던 중인지와 창 위치를 step에서 알려 줌

        def stop_capture(self):
            p = procs.get("cap")
            if p is not None:
                cap_stop.set()
                wait_end(p, 3)
                if p.is_alive():
                    p.terminate()
                    p.join(timeout=1)
            procs["cap"] = None

        def restart_capture(self):
            self.stop_capture()
            self.start_capture()

        def calibrate(self):
            from dmjudge.calibrate import run_calibration
            self.stop_capture()
            root.withdraw()
            ind.close()                      # 보정 화면에 인디케이터가 찍히지 않게
            try:
                time.sleep(0.3)
                g = run_calibration(cfg, lambda: grab_fullscreen(cfg.get("monitor", 0)))
                if g:
                    cfg["geometry"] = g
                    cfg.setdefault("geometry_by_pos", {})[cfg.get("gear_pos") or "가운데"] = dict(g)
                    C.save(cfg)
                    app.set_status(msg="")
            except Exception as e:
                messagebox.showerror("영역 보정", "보정 중 오류: %r" % (e,))
            finally:
                root.deiconify()
                ind.update(force=True)
                self.start_capture()

        def preview(self):
            from dmjudge.calibrate import run_preview
            self.stop_capture()
            try:
                run_preview(cfg)
            except Exception as e:
                messagebox.showerror("미리보기", "오류: %r" % (e,))
            finally:
                self.start_capture()

        # ---- 튜토리얼: 한 판 치는 동안 기어 위치·영역·노트 모양을 스스로 찾기 (그때만 따로 프로세스를 하나 켬)
        auto = None                              # (프로세스, 멈춤 신호, 명령 큐, 친 노트 넘김 여부)

        def start_auto(self):
            from dmjudge.autoset import auto_process_main
            self.stop_auto()
            stop, cq = mp.Event(), mp.Queue()
            cq.cancel_join_thread()
            p = mp.Process(target=auto_process_main, args=(cap_q, stop, cfg, cq), daemon=True)
            p.start()
            self.auto = (p, stop, cq)

        def stop_auto(self):
            a, self.auto = self.auto, None
            if a is not None:
                a[1].set()
                a[0].join(timeout=2)
                if a[0].is_alive():
                    a[0].terminate()
                    a[0].join(timeout=1)

        def auto_send(self, *m):
            if self.auto is not None:
                self.auto[2].put(m)

        def set_geometry(self, g, pos=None):
            """영역을 바꾸고 캡처를 다시 켬. 이 영역에서 게임 FAST/SLOW 글자 자리를 아직 모르면 이번 곡에서 찾게 함"""
            if pos and pos != (cfg.get("gear_pos") or "가운데"):
                C.switch_gear_pos(cfg, pos)      # 앞 위치의 영역을 보관하고, 옮겨 둔 인디케이터도 같은 만큼 옮김
            cfg["geometry"] = dict(g)
            cfg.pop("judge_shape", None)         # 다시 맞춤 = 기어를 바꿨을 수 있음: 판정선 모양도 새로 배움
            cfg.setdefault("geometry_by_pos", {})[cfg.get("gear_pos") or "가운데"] = dict(g)
            if (cfg.get("fs_pos") or {}).get("key") != fs_key(cfg):
                cfg["fs_seek"] = True
            C.save(cfg)
            ind.update(force=True)
            self.restart_capture()

        ended = False

        def shutdown(self):
            if self.ended:                       # 창을 닫을 때 이미 정리함
                return
            self.ended = True
            mark_closing()
            closing[0] = True                    # (창이 닫힌 뒤 메인 스레드를 깨우려 하면 소식 하나에 1초씩 멈춤)
            self.stop_auto()
            had = procs.get("cap") is not None
            self.stop_capture()                  # 읽어 둔 결과가 있으면 끝나면서 보냄 → 그것부터 저장
            end = time.time() + 2.0
            while had and time.time() < end and not any(m[0] == "bye" for m in list(cap_in)):
                let_listen()
                time.sleep(0.01)
            for m in list(cap_in):
                if m[0] == "result":
                    try:
                        ses.on_result(m[1], m[2], opened=bool(m[4]))
                        if m[3] is not None and cfg.get("record_save"):
                            ses.save_record(m[3], m[2], cover=m[5])
                    except Exception:
                        log_error("결과 처리")
            if cfg.get("record_save"):
                try:
                    ses.check_unread(time.perf_counter() * 1000.0, close=True)       # 아직 저장 안 된 판
                except Exception:
                    log_error("기록 저장")
            ind.close()
            obs.close()
            key_stop.set()
            p = procs.get("key")
            if p is not None:
                wait_end(p, 2)
                if p.is_alive():
                    p.terminate()
                    p.join(timeout=1)

    root = tk.Tk()

    def tk_error(et, ev, tb):
        """버튼·창에서 난 오류: 예전엔 바로가기로 켜면 흔적 없이 사라졌음"""
        import traceback
        if log_error("창", "".join(traceback.format_exception(et, ev, tb))):
            try:
                app.set_status(msg="오류가 나서 error_log.txt에 남겼어요: %r" % (ev,))
            except Exception:
                pass
    root.report_callback_exception = tk_error
    ctrl = Ctrl()
    app = App(root, cfg, ses, ctrl)
    from dmjudge.edition import is_obs
    from dmjudge.obs_server import ObsIndicator
    overlay = None
    if not is_obs():                     # 안전판(OBS판)에는 indicator.py(게임 위에 띄우는 창)가 아예 없음
        from dmjudge.indicator import Indicator
        overlay = Indicator(root, cfg, ses)
        overlay.on_save = ctrl.save_cfg
        overlay.on_moved = app.schedule_restart
    obs = ObsIndicator(cfg, ses, track_latency=overlay is None)   # OBS 브라우저 소스
    app.indicator = overlay
    app.obs = obs
    if not cfg.get("geometry") and "tut" not in cfg:      # 처음 켠 사람: 튜토리얼부터
        root.after(500, lambda: app.tut or app.on_tutorial())

    cap_new, closing = [False], [False]

    class Inds:
        """게임 위 오버레이(일반판만) + OBS 브라우저 소스를 한꺼번에"""

        def update(self, force=False):
            err = None
            if overlay is not None:
                try:
                    overlay.update(force)
                except Exception as e:
                    err = e
            obs.update(force)
            if err is not None:
                raise err

        def close(self):
            if overlay is not None:
                overlay.close()

    ind = Inds()

    import os
    focus_only = mp.Value("b", 1 if cfg.get("focus_only", True) else 0)
    ctrl.focus_only = focus_only

    def start_keys():
        kp = mp.Process(target=key_process_main, args=(key_q, key_stop, focus_only, os.getpid()), daemon=True)
        kp.start()
        procs["key"] = kp
    start_keys()
    key_at = [time.time(), 1.0]                # 마지막으로 켠 시각, 다음에 다시 켤 때까지 기다릴 시간(초)

    def key_watch():
        """키 입력 담당 프로그램이 꺼졌으면 다시 켠다 (예전엔 꺼져도 몰라서 화면엔 '정상'인데 키가 안 잡혔음)"""
        p = procs.get("key")
        now = time.time()
        if p is None or p.is_alive():
            if now - key_at[0] > 60.0:
                key_at[1] = 1.0
            return
        app.set_status(keys="꺼짐")
        if now - key_at[0] < key_at[1]:
            return
        ses.log("keydead", p.exitcode)
        for mt in ses.matchers.values():       # 꺼진 동안 뗀 키를 '계속 누르는 중'으로 보지 않게
            mt._held.clear()
        key_at[0], key_at[1] = now, min(30.0, key_at[1] * 2)
        start_keys()
        app.set_status(msg="키 입력이 꺼져서 다시 켰어요.")

    def key_timer():
        """0.25초마다 (측정 반복 1ms와 따로). 다시 켜는 데 그보다 오래 걸려서 더 자주 봐도 나아지는 게 없음"""
        try:
            key_watch()
        except Exception:
            log_error("키 감시")
        finally:
            try:
                root.after(250, key_timer)
            except tk.TclError:                # 창을 닫는 중
                pass
    root.after(250, key_timer)
    ctrl.start_capture()

    last_refresh = [0.0]
    rec_sent = [bool(cfg.get("record_save"))]
    cover_sent = [None, 0.0]
    cap_stage = ["", 0.0]   # 결과 화면용 전체 캡처 단계 (full = dxcam 전체, gdi = GDI) 와 그 시각
    cap_hb = [0.0]          # 캡처 프로세스가 마지막으로 살아 있다고 알린 때           # (마지막으로 캡처에 알린 분석기 창 위치, 알린 시각)
    diag_sent = [bool(cfg.get("diag_8b"))]

    # 화면 캡처가 끊기면(게임 창 전환·전체 화면 전환·해상도 변경·모니터 절전·UAC 창 등에서 Desktop Duplication이
    # DXGI 오류를 냄) 캡처 프로세스가 끝나 버려, 앱을 다시 켜기 전까지 아무것도 안 잡히던 문제 → 잠깐 뒤 새로 연결
    cap_retry = {"n": 0, "at": None, "hist": []}

    def cap_retry_later(msg):
        now = time.time()
        h = [x for x in cap_retry["hist"] if now - x < 60.0] + [now]
        cap_retry["hist"] = h
        delay = 1.5 if len(h) <= 5 else 10.0            # 1분 안에 계속 끊기면 천천히 다시 시도
        cap_retry["at"] = now + delay
        cap_retry["n"] += 1
        ses.log("capretry", cap_retry["n"], msg[:120].replace("\n", " "))

    def cap_retry_tick():
        at = cap_retry["at"]
        if at is None or time.time() < at:
            return
        cap_retry["at"] = None
        if not cfg.get("geometry"):
            return
        app.set_status(msg="화면 캡처가 끊겨서 다시 연결하는 중… (%d번째)" % cap_retry["n"])
        try:
            ctrl.restart_capture()
        except Exception as e:
            app.set_status(msg="캡처 다시 연결 실패: %r" % (e,))

    def poll():
        """10ms마다 (시간이 지나면 할 일). 키·캡처 소식은 listen이 오는 즉시 깨워서 처리한다.
        안에서 무슨 오류가 나도 다음 차례는 꼭 예약한다 (예전엔 오류 한 번이면 측정이 영영 멎었음)"""
        try:
            run_step()
        finally:
            try:
                root.after(10, poll)
            except tk.TclError:                # 창을 닫는 중
                pass

    # 예전에는 1ms마다 소식이 왔는지 물어봐서 아무 일이 없어도 CPU 코어를 0.5개 넘게 썼다 (2026-12-24 실측).
    # 이제 기다리는 스레드가 소식을 받는 순간 메인 스레드를 깨운다 → 쉬는 동안은 CPU를 거의 안 쓰고, 다음 확인을 기다리지도 않음
    key_in, cap_in = deque(), deque()
    in_step = [False]

    def listen(src, dst):
        while True:
            try:
                dst.append(src.get())
            except Exception:
                time.sleep(0.01)
                continue
            if closing[0]:
                continue
            try:
                root.tk.call("dm_wake")        # 메인 스레드에서 wake()를 부르고 끝날 때까지 기다림
            except Exception:                  # 창을 닫는 중 등: 받은 것은 남아 있으므로 poll이 처리
                time.sleep(0.01)

    def wake():
        if key_in or cap_in:                   # 앞 차례에서 이미 처리했으면 할 일이 없음
            run_step()

    def run_step():
        if closing[0]:                         # 끄는 중: 남은 소식은 shutdown이 처리
            return
        if in_step[0]:                         # 처리 도중에 다시 불림 → 지금 도는 차례나 다음 poll이 처리
            return
        in_step[0] = True
        try:
            step()
        except Exception as e:
            if log_error("측정"):
                try:
                    ses.log("error", repr(e)[:300])
                    app.set_status(msg="측정 중 오류가 나서 error_log.txt에 남기고 계속해요: %r" % (e,))
                except Exception:
                    pass
        finally:
            in_step[0] = False

    def step():
        pressed = False
        try:
            while True:
                m = key_in.popleft()
                if m[0] == "key":
                    _, kid, down, t = m
                    if down and ctrl.auto is not None:
                        ctrl.auto_send("key", kid, t)
                    if not app.key_event(kid, down, t):
                        ses.on_key(kid, down, t)
                        pressed = pressed or bool(down)
                elif m[0] == "info":
                    app.set_status(keys="정상")
                elif m[0] == "focus":
                    app.set_status(keys="정상" if m[1] else "게임 창 밖 (키 무시 중)")
                elif m[0] == "error":
                    app.set_status(keys="오류", msg=m[1])
                    try:
                        ses.log("error", str(m[1])[:1500].replace("\n", " | "))
                    except Exception:
                        pass
        except IndexError:
            pass
        if pressed:
            # 누른 순간의 기록은 이미 만들어졌으니 캡처 메시지 처리보다 먼저 바로 그린다
            try:
                ind.update()
            except Exception as e:
                log_error("인디케이터")
                app.set_status(msg="인디케이터 오류: %r" % (e,))
        try:
            while True:
                if not cap_in:                   # (예전엔 처리 중에 난 IndexError도 '더 없음'으로 보고 조용히 넘어갔음)
                    break
                m = cap_in.popleft()
                if m[0] == "arr":
                    ses.on_arrival(m[1], m[2], m[3], m[4], m[5], m[6] if len(m) > 6 else None)
                elif m[0] == "pred":
                    ses.on_pred(m[1], m[2])
                elif m[0] == "fstext":
                    ses.on_fstext(m[1], m[2])
                    fs_seen[0] += 1
                elif m[0] == "fspos":              # 게임 글자 자리를 찾음 (False = 글자가 안 뜨는 설정인 듯): 저장하고 다시 안 찾음
                    cfg["fs_pos"] = {"key": fs_key(cfg), "pos": m[1] or None}
                    cfg.pop("fs_seek", None)
                    C.save(cfg)
                elif m[0] == "upics":              # 결과를 못 읽은 판의 화면: 이유를 보려고 dumps에 남김 (최근 18장만)
                    save_unread_pics(m[1])
                elif m[0] == "jline":              # 판정선 모양을 배움: 저장하고 다음부터는 이것을 씀
                    cfg["judge_shape"] = m[1]
                    C.save(cfg)
                elif m[0] == "auto":               # 튜토리얼 자동 맞추기 소식
                    if m[1] == "error":
                        log_error("자동 맞추기", str(m[2]))
                    if app.tut is not None:
                        app.tut.on_auto(m[1], m[2])
                elif m[0] == "result":
                    try:
                        rec = ses.on_result(m[1], m[2], opened=len(m) > 4 and bool(m[4]))
                    except Exception:
                        log_error("결과 처리")
                        rec = None
                    if len(m) > 3 and m[3] is not None and cfg.get("record_save"):      # 안내 글보다 먼저: 거기서 오류가 나도 기록은 남음
                        ses.save_record(m[3], m[2], cover=m[5])
                    if rec is not None:
                        # 100% 아닌 노트가 있었는데 게임 글자를 하나도 못 읽음 → 다음 곡에서 한 번만 자리를 찾는다
                        if fs_seen[0] == 0 and rec["non100"] > 0 and (cfg.get("fs_pos") or {}).get("key") != fs_key(cfg):
                            cfg["fs_seek"] = True
                            cmd_q.put(("fsseek",))
                        fs_seen[0] = 0
                        z = ses.zero
                        zt = ("  · 영점 보정 추천 %+.1f (%d곡)" % (z["best"], z["n"])) if z and z.get("n", 0) >= 3 else \
                             ("  · 영점 추천까지 %d곡 더" % (3 - len(ses.results))) if len(ses.results) < 3 else ""
                        if ses.zero_run_on():          # 영점 조절 중: 이번 판까지의 추천 (자세한 안내는 위 막대)
                            zt = "  · " + ses.zero_run_text(ses.zero_run_state()).split("\n")[0]
                        mt = "  · 미션 곡(하드 판정)으로 저장" if rec.get("mission") else ""
                        if rec.get("excl"):
                            mt += "  · 분석기가 잡은 노트가 게임보다 %s(%s) 이 곡은 영점 추천에서 뺐어요" % (
                                "적어서" if "-" in rec["excl"] else "많아서", rec["excl"])
                        if rec.get("judge_set"):
                            jn = {"normal": "노멀", "hard": "하드", "max": "맥스"}
                            mt += "  · 게임 결과로 보니 %s 판정이라 %s(±%.2f)로 저장 (설정은 %s)" % (
                                jn.get(rec["judge"], rec["judge"]), jn.get(rec["judge"], rec["judge"]), rec["win"],
                                jn.get(rec["judge_set"], rec["judge_set"]))
                        kh = ses.key_hint(rec)
                        if not kh:
                            cfg["keys_ok"] = True       # 체크리스트 ③: 곡 끝 키 확인에 걸린 게 없음
                        for h_ in (ses.mode_hint(), ses.sync_hint(rec), ses.env_hint(rec)):   # 곡 끝 안내 (v0.6.2)
                            if h_:
                                kh = (kh + "\n" + h_) if kh else h_
                        app.set_status(msg="결과 화면 읽음: MAX 100%% %d · 100%% 아님 %d · BREAK %d  (분석기 범위 밖 %d)%s%s%s%s" % (
                            rec["game"][0], rec["non100"], rec["brk"], ses.predicted_out(rec), zt, mt,
                            ses.gmode_hint(rec), ("\n" + kh) if kh else ""))
                        app.on_song_end()
                    ctrl.auto_send("over")
                    if app.tut is not None:
                        app.tut.on_result(rec)
                elif m[0] == "title":              # 곡 이름을 못 읽은 결과 화면을 다시 찍은 것
                    ses.retitle(m[1], cover=m[2])
                elif m[0] == "judge":              # 래더·버서스 플레이 화면의 판정 종류 띠
                    msg = ses.on_judge(m[1], m[2])
                    if msg:
                        app.sync_window_setting()
                        app.set_status(msg=msg)
                elif m[0] == "lresult":            # 래더: 대기 화면의 라운드 점수
                    try:
                        rec = ses.on_ladder_result(m[1], m[2])
                    except Exception:
                        log_error("래더 결과 처리")
                        rec = None
                    if len(m) > 3 and m[3] is not None and cfg.get("record_save"):
                        ses.save_record(m[3], m[2], cover=m[5], ladder=m[1])
                    if rec is not None:
                        z = ses.zero
                        zt = ("  · 영점 보정 추천 %+.1f (%d곡)" % (z["best"], z["n"])) if z and z.get("n", 0) >= 3 else ""
                        if ses.zero_run_on():
                            zt = "  · " + ses.zero_run_text(ses.zero_run_state()).split("\n")[0]
                        app.set_status(msg="래더 %d라운드 점수 읽음: %s점 (분석기 예상 %s점)%s  · 래더 곡으로 저장%s" % (
                            rec["round"], format(rec["score"], ","),
                            format(ses.predicted_score(rec) or 0, ","), zt, ses.gmode_hint(rec)) + (
                            ("\n" + ses.key_hint()) if ses.key_hint() else ""))
                        app.on_song_end()
                elif m[0] == "cstage":
                    cap_stage[0], cap_stage[1] = m[1], time.perf_counter()
                elif m[0] == "hb":                 # 캡처 프로세스 살아 있음
                    cap_hb[0] = time.perf_counter()
                elif m[0] == "caphang":            # 캡처 장치가 멈춤 → 캡처를 다시 시작
                    ses.log("caphang", m[1], m[2])
                    cap_hb[0] = time.perf_counter()
                    app.set_status(msg="화면 캡처가 멈춰서 다시 시작했어요.")
                    root.after(300, ctrl.restart_capture)
                elif m[0] == "rhid":               # 분석기 창이 결과 숫자 자리를 가려서 못 읽는 중
                    ses.log("rhid", m[2])
                    app.set_status(msg="분석기 창이 결과 화면의 %s 숫자를 가려서 못 읽고 있어요. 결과 화면이 떠 있는 동안 "
                                       "창을 %s으로 옮기면 바로 읽어요." % (m[2], "왼쪽" if m[2] == "오른쪽" else "오른쪽"))
                elif m[0] == "rstat":
                    ses.log("rstat", *m[1:])
                elif m[0] == "rfail":              # 곡을 쳤는데 2분 동안 결과 화면을 못 읽음
                    ses.log("rfail", m[2])
                    app.set_status(msg="방금 곡은 결과 화면을 못 읽었어요 (중간에 나갔다면 괜찮아요). [기록 저장]이 켜져 있으면 "
                                       "플레이 기록은 저장돼 있어요. 결과 화면은 디맥을 "
                                       "보더리스 창(또는 전체 화면)으로 켜야 읽어요. 창 모드이거나 분석기 창이 결과 숫자를 "
                                       "가리면 못 읽고, 그러면 영점 추천도 안 나와요.")
                elif m[0] == "lanes":              # 자동 판별: 곡 초반에 레인 수가 정해짐
                    md = ses.on_lanes(m[1], m[2])
                    if md:
                        app._paint_mode()
                        app.set_status(msg=("자동 판별: %s" % md) if m[1] is not None else
                                       "자동 판별: 레인 수를 못 정해서 지난 모드(%s)로 분석해요" % md)
                elif m[0] == "songend":
                    ses.on_songend(m[1])          # 기록만 (곡 끝 처리는 결과 화면을 읽었을 때만)
                elif m[0] == "songstart":
                    ses.on_songstart(m[1], m[2] if len(m) > 2 else None)
                elif m[0] == "garr":               # '곡 끝' 상태라 캡처가 버린 도달 (키 입력과 맞으면 곡 시작)
                    ses.on_garr(m[1], m[2], m[3], m[4], m[5], m[6] if len(m) > 6 else None)
                elif m[0] == "wipe":               # 보이던 노트가 한꺼번에 사라짐: 기록만 (곡 끝에 재시작인지 봄)
                    ses.log("wipe", round(m[1], 2))
                elif m[0] == "jump":               # 화면이 멈칫했다가 따라잡음: 기록만
                    ses.log("jump", round(m[1], 2))
                elif m[0] == "vchg":
                    ses.on_vchg(m[1], m[2], m[3], m[4])
                elif m[0] == "cap":
                    fps = m[1]
                    sk = m[5] if len(m) > 5 else 0
                    app.set_status(fps=fps, speed=m[2], proc=m[4] if len(m) > 4 else 0.0,
                                   skip=(sk / (fps * 0.5)) if fps > 0 else 0.0)
                    ses.log("cap", round(fps, 1), round(m[4] if len(m) > 4 else 0.0, 2), sk, *m[6:8])
                elif m[0] == "error":
                    app.set_status(msg=m[1][:300])
                    if m[1].startswith("캡처 오류") or m[1].startswith("화면 캡처 장치"):
                        cap_retry_later(m[1])
                elif m[0] == "info":
                    if cap_retry["n"] and cap_retry["at"] is None:
                        app.set_status(msg="화면 캡처가 끊겨서 다시 연결했어요 (%d번째)" % cap_retry["n"])
                    else:
                        app.set_status(msg="")
        except Exception as e:                   # 이 소식 하나만 버리고, 아래의 측정·저장은 계속
            if log_error("소식 처리"):
                app.set_status(msg="측정 중 오류가 나서 error_log.txt에 남기고 계속해요: %r" % (e,))
        try:
            if ses._garr and ses.check_reopen(time.perf_counter() * 1000.0):
                cmd_q.put(("reopen", ses._reopen_t))
        except Exception:
            log_error("곡 시작 되살림")
        cap_retry_tick()
        try:
            ses.tick()
        except Exception:                        # 측정에서 오류가 되풀이돼도 저장은 되게
            log_error("측정")
        if cfg.get("record_save") and time.perf_counter() - unread_t[0] > 1.0:      # 결과를 못 읽어도 기록은 남게
            unread_t[0] = time.perf_counter()
            try:
                ses.check_unread(unread_t[0] * 1000.0)
            except Exception:
                log_error("기록 저장")
        if cfg.get("fs_seek") and ses.flashes and ses.flashes[-1] is not fs_last[0]:      # 자리 찾는 곡: 범위 밖으로 친 순간을 알림
            fs_last[0] = ses.flashes[-1]
            cmd_q.put(("fsgrab", fs_last[0][1]))
        if getattr(ses, "title_ask", None):
            ses.title_ask = None
            cmd_q.put(("title",))
        msgs = getattr(ses, "record_msgs", None)
        while msgs:
            app.set_status(msg=msgs.pop(0))
        while RESULTS_MSGS:
            app.set_status(msg=RESULTS_MSGS.pop(0))
        nowc = time.perf_counter()
        # 캡처 프로세스가 통째로 멈춤(1초마다 오는 신호가 8초 넘게 없음) → 다시 시작
        pc = procs.get("cap")
        if pc is not None and cap_hb[0] and nowc - cap_hb[0] > 8.0 and pc.is_alive():
            cap_hb[0] = nowc
            ses.log("caphang", "proc", 8)
            app.set_status(msg="화면 캡처가 멈춰서 다시 시작했어요.")
            root.after(10, ctrl.restart_capture)
        # 캡처 프로세스가 오류 메시지도 없이 아예 꺼짐 (2026-12-15 진단용 화면 저장 중 Nihilism 끝에서 실제로 일어남:
        # 그 뒤로 화면을 못 봐서 두 곡의 결과 화면을 못 읽음) → 종료 코드를 남기고 다시 시작
        elif pc is not None and cap_hb[0] and nowc - cap_hb[0] > 2.0 and not pc.is_alive() and cap_retry["at"] is None:
            cap_hb[0] = nowc
            st_age = round(nowc - cap_stage[1], 2) if cap_stage[1] else None
            ses.log("capdead", pc.exitcode, cap_stage[0], st_age)      # 어느 단계에서 죽었는지 (full/gdi, 몇 초 전)
            app.set_status(msg="화면 캡처가 꺼져서 다시 시작했어요 (코드 %s)." % (pc.exitcode,))
            root.after(10, ctrl.restart_capture)
        if cap_new[0]:                         # 캡처를 (어떤 이유로든) 새로 켬
            cap_new[0] = False
            cover_sent[:] = [None, 0.0]
            if ses.awaiting_result():          # 치던 중이거나 결과 화면을 아직 못 읽었으면 이어서 찾게
                cmd_q.put(("resultwatch",))
        if nowc - cover_sent[1] > 1.0:                         # 분석기 창 위치를 캡처에 알림 (결과 숫자를 가리는지)
            cover_sent[1] = nowc
            try:
                rc = app.window_rect() if int(cfg.get("monitor", 0) or 0) == 0 else None
                if rc is not None:
                    rc = tuple(int(v) for v in rc) + (app.root.winfo_screenwidth(), app.root.winfo_screenheight())
                if rc != cover_sent[0]:
                    cover_sent[0] = rc
                    cmd_q.put(("rcover", rc))
            except Exception:
                pass
        if bool(cfg.get("record_save")) != rec_sent[0]:      # [기록 저장] 켜고 끈 것을 캡처 프로세스에 알림
            rec_sent[0] = bool(cfg.get("record_save"))
            try:
                cmd_q.put(("recsave", rec_sent[0]))
            except Exception:
                pass
        if bool(cfg.get("diag_8b")) != diag_sent[0]:          # [진단용 화면 저장] 켜고 끄기를 캡처 프로세스에 알림
            diag_sent[0] = bool(cfg.get("diag_8b"))
            try:
                cmd_q.put(("dumpmax", 40) if diag_sent[0] else ("dumpoff",))
            except Exception:
                pass
        if ses.dump_requests and not cfg.get("diag_8b"):
            ses.dump_requests = []
        if ses.dump_requests:
            for tq in ses.dump_requests:
                try:
                    cmd_q.put(("dump",) + (tuple(tq) if isinstance(tq, tuple) else (tq,)))
                except Exception:
                    pass
            ses.dump_requests = []
        try:
            ind.update()
        except Exception as e:
            log_error("인디케이터")
            app.set_status(msg="인디케이터 오류: %r" % (e,))
        now = time.time()
        if now - last_refresh[0] > 0.5:
            last_refresh[0] = now
            try:
                app.refresh()
                if app.tut is not None:
                    app.tut.tick()
            except Exception as e:  # 표시 오류가 측정을 멈추지 않게
                log_error("표시")
                app.set_status(msg="표시 오류: %r" % (e,))

    root.tk.createcommand("dm_wake", wake)
    root.after(100, poll)
    for src, dst in ((key_q, key_in), (cap_q, cap_in)):
        threading.Thread(target=listen, args=(src, dst), daemon=True).start()
    root.after(5000, update.works)
    root.mainloop()
    update.works()
    # 끝낼 때 자식 프로세스(캡처·키 입력)가 남아 있으면 exe 임시 폴더를 못 지워
    # "Failed to remove temporary directory" 경고가 뜬다 → 전부 확실히 정리
    try:
        ctrl.shutdown()
    except Exception:
        pass
    for p in mp.active_children():
        try:
            p.terminate()
            p.join(timeout=1)
        except Exception:
            pass
    if app.upd.finish():                 # 새 버전으로 바꾸거나 이전 버전으로 되돌린 뒤 다시 켬
        free_one()
        update.relaunch()


def _run_logged():
    """바로가기(pythonw)로 실행하면 오류가 화면에 안 보이므로, 오류가 나면 error_log.txt에 남기고 알림창을 띄운다."""
    try:
        main()
    except Exception:
        import ctypes
        import os
        import traceback
        txt = traceback.format_exc()
        try:
            from dmjudge.config import app_dir
            path = os.path.join(app_dir(), "error_log.txt")
            with open(path, "a", encoding="utf-8") as f:        # 앞서 남긴 오류를 지우지 않게 덧붙임
                f.write("[%s] 종료\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), txt))
        except Exception:
            path = None
        try:
            ctypes.windll.user32.MessageBoxW(
                None, "오류로 종료됐어요.\n\n" + txt[-1500:] +
                ("\n\n자세한 내용: " + path if path else "") +
                "\n\nGitHub Issues에 이 내용을 올려 주세요.", "DmJudge 오류", 0x10)
        except Exception:
            pass
        raise


if __name__ == "__main__":
    mp.freeze_support()
    _run_logged()
