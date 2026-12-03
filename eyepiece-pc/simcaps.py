"""Goggles frame cap for simulators, only while the goggles app runs.

The goggles show 100 pictures per second. A sim that renders e.g. 240 fps on a 165 Hz monitor is
grabbed unevenly (some steps 6 ms, some 12 ms), which judders in the goggles; capped at exactly
100 fps every step is 10 ms. On a 240 Hz monitor, though, a 100 fps cap judders the other way.
So the cap is set when the goggles app starts and the pilot's own value is put back when it
closes (normal exit, Ctrl+C, closing the window). If the app died anyway, the next start puts the
old value back first. The sim reads its settings at launch: start (or restart) the sim after the
goggles app.

Known sims: Uncrashed (Unreal, GameUserSettings.ini FrameRateLimit).
Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import json
import os
import re
from pathlib import Path

GOGGLES_FPS = 100


def _local():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home())))


def sims():
    """[(name, ini path, process name, key)] for every known sim installed on this PC."""
    found = []
    for folder in ('WindowsNoEditor', 'Windows'):
        p = _local() / 'Uncrashed' / 'Saved' / 'Config' / folder / 'GameUserSettings.ini'
        if p.exists():
            found.append(('Uncrashed', p, 'Uncrashed', 'FrameRateLimit'))
    return found


def _state_file():
    return _local() / 'ShramkoGogglesLink' / 'simcaps.json'


def _get(text, key):
    m = re.search(r'^%s=(.*)$' % re.escape(key), text, re.M)
    return m.group(1).strip() if m else None


def _set(path, key, value):
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    if _get(text, key) is None:
        return False
    new = re.sub(r'^%s=.*$' % re.escape(key), '%s=%s' % (key, value), text, count=1, flags=re.M)
    Path(path).write_text(new, encoding='utf-8')
    return True


def running(process):
    """True when a process whose name starts with `process` runs (Windows tasklist)."""
    try:
        import subprocess
        out = subprocess.run(['tasklist', '/fo', 'csv', '/nh'], capture_output=True, text=True,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10).stdout
        return any(line.lower().startswith('"%s' % process.lower()) for line in out.splitlines())
    except Exception:  # noqa: BLE001
        return False


def restore(log=print):
    """Put back every value apply() changed (also left over from a crashed run)."""
    sf = _state_file()
    if not sf.exists():
        return
    try:
        saved = json.loads(sf.read_text(encoding='utf-8'))
    except ValueError:
        saved = {}
    for path, (name, key, value) in saved.items():
        try:
            if Path(path).exists() and _set(path, key, value):
                log('%s: frame limit back to your setting (%s).' % (name, value))
        except OSError as e:
            log('%s: could not put the frame limit back (%s)' % (name, e))
    try:
        sf.unlink()
    except OSError:
        pass


def apply(log=print):
    """Cap every known sim at the goggles' rate until restore(). Returns the sims changed."""
    restore(log=lambda *_: None)
    saved, changed = {}, []
    for name, path, process, key in sims():
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        old = _get(text, key)
        if old is None:
            continue
        try:
            if abs(float(old) - GOGGLES_FPS) < 0.01:
                continue
        except ValueError:
            pass
        if _set(path, key, '%d.000000' % GOGGLES_FPS):
            saved[str(path)] = (name, key, old)
            changed.append(name)
            note = (' Restart %s so it takes effect.' % name) if running(process) else ''
            log('%s: frame limit %d fps for the goggles while this app runs (yours: %s).%s'
                % (name, GOGGLES_FPS, old, note))
    if saved:
        _state_file().parent.mkdir(parents=True, exist_ok=True)
        _state_file().write_text(json.dumps(saved), encoding='utf-8')
    return changed


def restore_on_exit(log=print):
    """Run restore() at normal exit and when the console window is closed (Windows)."""
    import atexit
    atexit.register(restore, log)
    if os.name == 'nt':
        try:
            import ctypes
            handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def handler(event):            # 0 Ctrl+C, 1 Ctrl+Break, 2 close, 5 logoff, 6 shutdown
                if event in (2, 5, 6):
                    restore(log=lambda *_: None)
                return 0
            restore_on_exit._h = handler_type(handler)          # keep a reference
            ctypes.windll.kernel32.SetConsoleCtrlHandler(restore_on_exit._h, 1)
        except Exception:  # noqa: BLE001
            pass
