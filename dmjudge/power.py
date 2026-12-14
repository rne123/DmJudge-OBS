"""윈도우 전원 절약이 분석기를 느리게 만들지 않게.

윈도우 11(일부 10)은 화면 뒤에 있는 프로세스를 '효율 모드'로 돌리거나(CPU를 느린 쪽으로),
창이 안 보이는 프로세스의 타이머 정밀도(timeBeginPeriod 1ms)를 무시한다.
게임이 맨 앞에 있는 동안 분석기는 늘 '뒤'라서 바로 그 대상이 된다 → 이 프로세스만 예외로 해 달라고 알린다.
게임이나 다른 프로그램은 건드리지 않는다. 지원하지 않는 윈도우에서는 아무 일도 하지 않는다.
"""
from __future__ import annotations


def no_throttle():
    try:
        import ctypes
        from ctypes import wintypes as wt

        class PPTS(ctypes.Structure):          # PROCESS_POWER_THROTTLING_STATE
            _fields_ = [("Version", wt.ULONG), ("ControlMask", wt.ULONG), ("StateMask", wt.ULONG)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetProcessInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        k32.SetProcessInformation.restype = wt.BOOL
        k32.GetCurrentProcess.restype = wt.HANDLE
        h = k32.GetCurrentProcess()
        EXECUTION_SPEED, IGNORE_TIMER_RESOLUTION = 0x1, 0x4
        ProcessPowerThrottling = 4
        # ControlMask에 넣고 StateMask에서 빼면 '조절하지 마라'
        for mask in (EXECUTION_SPEED | IGNORE_TIMER_RESOLUTION, EXECUTION_SPEED):   # 옛 윈도우는 뒤 플래그를 모름
            st = PPTS(1, mask, 0)
            if k32.SetProcessInformation(h, ProcessPowerThrottling, ctypes.byref(st), ctypes.sizeof(st)):
                return True
    except Exception:
        pass
    return False
