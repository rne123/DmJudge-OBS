"""어떤 판인지: indicator.py(게임 위에 띄우는 창)가 들어 있으면 일반판, 없으면 OBS판. practice.py까지 있으면 개인용.

OBS판에는 게임 화면 위에 창을 띄우는 코드 자체가 없다. 인디케이터는 OBS 브라우저 소스로만 볼 수 있다.
"""
import functools
import os


@functools.lru_cache(maxsize=None)            # 켜져 있는 동안 안 바뀜 (그릴 때마다 파일을 찾아보지 않게)
def _has(f):
    return os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), f))


def is_obs():
    return not _has("indicator.py")


def is_personal():
    return _has("practice.py")


def name():
    return "개인용" if is_personal() else "OBS판" if is_obs() else "일반판"
