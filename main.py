"""디맥 판정 분석기 - 실행 진입점 (Windows)."""
import multiprocessing as mp
import queue
import time


def set_capture_exclude(root, on):
    """분석기 창을 화면 캡처(dxcam·GDI·녹화)에서 빼거나(on) 되돌림. 윈도우 10 2004 이상만 됨. 반환: 성공 여부"""
    try:
        import ctypes
        u32 = ctypes.windll.user32
        try:
            hwnd = int(root.wm_frame(), 16)           # 제목 표시줄까지 포함한 바깥 창
        except Exception:
            u32.GetParent.restype = ctypes.c_void_p
            hwnd = u32.GetParent(ctypes.c_void_p(root.winfo_id())) or root.winfo_id()
        u32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        return bool(u32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), 0x11 if on else 0x0))
    except Exception:
        return False


_ERR = {"seen": {}, "n": 0}


def log_error(where, tb=None):
    """오류를 error_log.txt에 남긴다. 같은 오류는 한 번만(횟수는 셈), 종류도 30개까지만 → 매 ms 나는 오류로 파일이 커지지 않게"""
    import traceback
    txt = tb or traceback.format_exc()
    _ERR["n"] += 1
    k = _ERR["seen"].get(txt, 0)
    _ERR["seen"][txt] = k + 1
    if k or len(_ERR["seen"]) > 30:
        return False
    try:
        import os
        from dmjudge.config import app_dir
        with open(os.path.join(app_dir(), "error_log.txt"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), where, txt))
    except Exception:
        pass
    return True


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
        only_one.handle = k32.CreateMutexW(None, 0, "Local\\DmJudge_" + nm)      # 프로그램이 끝날 때까지 잡아 둠
        return ctypes.get_last_error() != 183           # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def main():
    if not only_one():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "디맥냥이가 이미 켜져 있어요. 작업 표시줄에서 찾아 주세요.\n"
                                         "(두 개를 켜면 곡 기록이 서로 지워질 수 있어서 하나만 켜져요)", "디맥냥이", 0x40)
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
    from dmjudge.session import Session, RESULTS_MSGS
    from dmjudge.ui import App
    from dmjudge.keys_win import key_process_main
    from dmjudge.capture import capture_process_main, grab_fullscreen

    cfg = C.load()
    C.save(cfg)
    ses = Session(cfg)
    key_q, cap_q, cmd_q = mp.Queue(), mp.Queue(), mp.Queue()
    key_stop, cap_stop = mp.Event(), mp.Event()
    procs = {"key": None, "cap": None}
    nid_base = [-10000000]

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

        def stop_capture(self):
            p = procs.get("cap")
            if p is not None:
                cap_stop.set()
                p.join(timeout=3)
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

        def shutdown(self):
            ind.close()
            obs.close()
            self.stop_capture()
            key_stop.set()
            p = procs.get("key")
            if p is not None:
                p.join(timeout=2)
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
        """1ms마다. 안에서 무슨 오류가 나도 다음 차례는 꼭 예약한다 (예전엔 오류 한 번이면 측정이 영영 멎었음)"""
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
            try:
                root.after(1, poll)
            except tk.TclError:                # 창을 닫는 중
                pass

    def step():
        pressed = False
        try:
            while True:
                m = key_q.get_nowait()
                if m[0] == "key":
                    _, kid, down, t = m
                    if not app.key_event(kid, down):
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
        except queue.Empty:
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
                m = cap_q.get_nowait()
                if m[0] == "arr":
                    ses.on_arrival(m[1], m[2], m[3], m[4], m[5], m[6] if len(m) > 6 else None)
                elif m[0] == "pred":
                    ses.on_pred(m[1], m[2])
                elif m[0] == "fstext":
                    ses.on_fstext(m[1], m[2])
                elif m[0] == "result":
                    rec = ses.on_result(m[1], m[2])
                    if rec is not None:
                        z = ses.zero
                        zt = ("  · 영점 보정 추천 %+.1f (%d곡)" % (z["best"], z["n"])) if z and z.get("n", 0) >= 3 else \
                             ("  · 영점 추천까지 %d곡 더" % (3 - len(ses.results))) if len(ses.results) < 3 else ""
                        if ses.zero_run_on():          # 영점 조절 중: 이번 판까지의 추천 (자세한 안내는 위 막대)
                            zt = "  · " + ses.zero_run_text(ses.zero_run_state()).split("\n")[0]
                        mt = "  · 미션 곡(하드 판정)으로 저장" if rec.get("mission") else ""
                        if rec.get("excl"):
                            mt += "  · 분석기가 잡은 노트가 게임보다 많아서(%s) 이 곡은 영점 추천에서 뺐어요" % rec["excl"]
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
                    if len(m) > 3 and m[3] is not None and cfg.get("record_save"):
                        ses.save_record(m[3], m[2], cover=app.window_rect())
                elif m[0] == "judge":              # 래더·버서스 플레이 화면의 판정 종류 띠
                    msg = ses.on_judge(m[1], m[2])
                    if msg:
                        app.sync_window_setting()
                        app.set_status(msg=msg)
                elif m[0] == "lresult":            # 래더: 대기 화면의 라운드 점수
                    rec = ses.on_ladder_result(m[1], m[2])
                    if rec is not None:
                        z = ses.zero
                        zt = ("  · 영점 보정 추천 %+.1f (%d곡)" % (z["best"], z["n"])) if z and z.get("n", 0) >= 3 else ""
                        if ses.zero_run_on():
                            zt = "  · " + ses.zero_run_text(ses.zero_run_state()).split("\n")[0]
                        app.set_status(msg="래더 %d라운드 점수 읽음: %s점 (%s쪽, 분석기 예상 %s점)%s  · 래더 곡으로 저장%s" % (
                            rec["round"], format(rec["score"], ","), "왼" if rec.get("side") == "L" else "오른",
                            format(ses.predicted_score(rec) or 0, ","), zt, ses.gmode_hint(rec)) + (
                            ("\n" + ses.key_hint()) if ses.key_hint() else ""))
                        app.on_song_end()
                    if len(m) > 3 and m[3] is not None and cfg.get("record_save"):
                        ses.save_record(m[3], m[2], cover=app.window_rect(), ladder=m[1])
                elif m[0] == "rpeek":              # 결과 숫자를 읽는 순간: 분석기 창이 숫자를 가리므로 잠깐 투명하게
                    try:
                        app.root.attributes("-alpha", 0.0)
                        app.root.after(650, lambda: app.root.attributes(
                            "-alpha", float(cfg["ui"].get("alpha", 0.92))))
                    except Exception:
                        pass
                elif m[0] == "cstage":
                    cap_stage[0], cap_stage[1] = m[1], time.perf_counter()
                elif m[0] == "hb":                 # 캡처 프로세스 살아 있음
                    cap_hb[0] = time.perf_counter()
                elif m[0] == "caphang":            # 캡처 장치가 멈춤 → 캡처를 다시 시작
                    ses.log("caphang", m[1], m[2])
                    cap_hb[0] = time.perf_counter()
                    app.set_status(msg="화면 캡처가 멈춰서 다시 시작했어요.")
                    root.after(300, ctrl.restart_capture)
                elif m[0] == "rexcl":              # 결과 화면을 읽는 동안만 분석기 창을 화면 캡처에서 뺌 (깜빡임 없음)
                    ok = set_capture_exclude(app.root, bool(m[1]))
                    if m[1]:
                        ses.log("rexcl", int(ok))
                        try:
                            cmd_q.put(("rexcl_ok", ok))
                        except Exception:
                            pass
                elif m[0] == "rhid":               # 미션 결과 화면인데 분석기 창이 오른쪽 숫자를 가림
                    ses.log("rhid")
                    app.set_status(msg="분석기 창이 미션 결과 숫자(오른쪽 원 둘레)를 가려서 못 읽고 있어요. "
                                       "결과 화면에 있는 동안 창을 왼쪽으로 옮기면 바로 읽어요. 미션을 칠 땐 창을 왼쪽에 두세요.")
                elif m[0] == "rfail":              # 곡을 쳤는데 2분 동안 결과 화면을 못 읽음
                    ses.log("rfail", m[2])
                    app.set_status(msg="방금 곡은 결과 화면을 못 읽었어요 (중간에 나갔다면 괜찮아요). 결과 화면은 디맥을 "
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
        except queue.Empty:
            pass
        try:
            if ses._garr and ses.check_reopen(time.perf_counter() * 1000.0):
                cmd_q.put(("reopen", ses._reopen_t))
        except Exception:
            pass
        cap_retry_tick()
        ses.tick()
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
            try:
                set_capture_exclude(app.root, False)                  # 결과 읽기 중 빼 둔 분석기 창을 되돌림
            except Exception:
                pass
            root.after(10, ctrl.restart_capture)
            if ses.in_song(gap=120000.0):                              # 곡 끝 결과 화면을 아직 못 읽었으면 새 캡처가 이어서 찾게
                root.after(2500, lambda: cmd_q.put(("resultwatch",)))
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
            except Exception as e:  # 표시 오류가 측정을 멈추지 않게
                log_error("표시")
                app.set_status(msg="표시 오류: %r" % (e,))

    root.after(100, poll)
    root.mainloop()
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
            with open(path, "w", encoding="utf-8") as f:
                f.write(txt)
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
