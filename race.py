"""Race launcher: finds the 1920x1080 monitor and streams it to the goggles with the direct grab.

    double-click RACE.cmd   (or: .venv\\Scripts\\python.exe race.py)

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'eyepiece-pc'))
os.environ.setdefault('SHRAMKO_ADB', str(ROOT / 'platform-tools' / 'adb.exe'))
ff = Path(r'C:\Program Files\ffmpeg\ffmpeg-7.1.1-essentials_build\bin\ffmpeg.exe')
if ff.exists():
    os.environ.setdefault('SHRAMKO_FFMPEG', str(ff))


from racing import racing_display, max_refresh  # noqa: E402


if __name__ == '__main__':
    d, name, size = racing_display()
    if name:
        before, after = max_refresh(name)
        print('Racing monitor: screen %d (%dx%d), %d Hz%s' % (
            d, size[0], size[1], after,
            '' if before == after else ' (was %d; highest rate = shortest wait)' % before))
    sys.argv = [str(ROOT / 'shramko_goggles_link.py'), '--display=%d' % d] + sys.argv[1:]
    sys.path.insert(0, str(ROOT))
    import runpy
    runpy.run_path(str(ROOT / 'shramko_goggles_link.py'), run_name='__main__')
