"""Goggles frame cap for simulators, only while the goggles app runs.

The goggles show 100 pictures per second. A sim that renders e.g. 240 fps on a 165 Hz monitor is
grabbed unevenly (some steps 6 ms, some 12 ms), which judders in the goggles; capped at exactly
100 fps every step is 10 ms. On a 240 Hz monitor, though, a 100 fps cap judders the other way.
So the cap is set when the goggles app starts and the pilot's own value is put back when it
closes (normal exit, Ctrl+C, closing the window). If the app died anyway, the next start puts the
old value back first. A sim reads its settings at launch: start (or restart) it after the
goggles app.

Every game on an NVIDIA graphics card: the driver's global "Max Frame Rate" (nvcap.py), so any
sim (Velocidrone, Liftoff, TRYP, The Zone, Uncrashed, DCL, ...) is covered with no list. A game
with its own NVIDIA profile limit keeps that.
On top of that (and for AMD/Intel cards) the sims' own settings files, which cap inside the game:
  Unreal (GameUserSettings.ini FrameRateLimit): Uncrashed, TRYP FPV, DCL - The Game,
    FPV Kamikaze Drone
  Godot (settings.cfg fps_limit): The Zone
  Liftoff (Config/System.xml LimitFramerate): only switches Liftoff's own limiter on; its slider
    must be set to 100 once in the game.
Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import json
import os
import re
from pathlib import Path

GOGGLES_FPS = 100


class _Rule:
    """How one settings key is read and written. `pattern` has one group: the value."""

    def __init__(self, pattern, capped, is_capped):
        self.pattern, self.capped, self.is_capped = pattern, capped, is_capped


def _num_is(v):
    try:
        return abs(float(v) - GOGGLES_FPS) < 0.01
    except ValueError:
        return False


RULES = {
    'FrameRateLimit': _Rule(r'^FrameRateLimit=(.*)$', '%d.000000' % GOGGLES_FPS, _num_is),
    'fps_limit': _Rule(r'^fps_limit=(.*)$', '"%d"' % GOGGLES_FPS, lambda v: _num_is(v.strip('"'))),
    'LimitFramerate': _Rule(r'<LimitFramerate>(.*?)</LimitFramerate>', 'True', lambda v: v == 'True'),
}


def _local():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home())))


def _roaming():
    return Path(os.environ.get('APPDATA', str(Path.home())))


def sims():
    """[(name, settings path, process name, key)] for every known sim installed on this PC."""
    found = []
    unreal = (('Uncrashed', 'Uncrashed', 'Uncrashed'), ('TRYP FPV', 'TrypFPV', 'TrypFPV'),
              ('DCL - The Game', 'DCGame', 'DCGame'),
              ('FPV Kamikaze Drone', 'FPVKamikazeDrone', 'FPVKamikazeDrone'))
    for name, folder, process in unreal:
        for sub in ('WindowsNoEditor', 'Windows'):
            p = _local() / folder / 'Saved' / 'Config' / sub / 'GameUserSettings.ini'
            if p.exists():
                found.append((name, p, process, 'FrameRateLimit'))
    p = _roaming() / 'Godot' / 'app_userdata' / 'The Zone' / 'settings.cfg'
    if p.exists():
        found.append(('The Zone', p, 'thezone', 'fps_limit'))
    p = _local().parent / 'LocalLow' / 'LuGus Studios' / 'Liftoff' / 'Config' / 'System.xml'
    if p.exists():
        found.append(('Liftoff', p, 'Liftoff', 'LimitFramerate'))
    return found


def _state_file():
    return _local() / 'ShramkoGogglesLink' / 'simcaps.json'


def _get(text, key):
    m = re.search(RULES[key].pattern, text, re.M)
    return m.group(1).strip() if m else None


def _set(path, key, value):
    raw = Path(path).read_bytes()
    text = raw.decode('utf-8', errors='replace')
    m = re.search(RULES[key].pattern, text, re.M)
    if not m:
        return False
    new = text[:m.start(1)] + value + text[m.end(1):]
    Path(path).write_bytes(new.encode('utf-8'))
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
        if key == 'nvidia':
            try:
                import nvcap
                nvcap.set_limit(value)
                log('%s: frame limit back to your setting (%s).' % (name, 'driver default' if value is None
                                                                     else value or 'off'))
            except Exception as e:  # noqa: BLE001
                log('%s: could not put the frame limit back (%s)' % (name, e))
            continue
        try:
            if key in RULES and Path(path).exists() and _set(path, key, value):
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
    try:
        import nvcap
        old = nvcap.get_limit()
        if old != GOGGLES_FPS:
            nvcap.set_limit(GOGGLES_FPS)
            saved['nvidia:global'] = ('NVIDIA (all games)', 'nvidia', old)
            changed.append('NVIDIA (all games)')
            log('All games (NVIDIA Max Frame Rate): %d fps while this app runs (yours: %s). '
                'Start or restart the sim after this app.'
                % (GOGGLES_FPS, 'driver default' if old is None else old or 'off'))
    except Exception as e:  # noqa: BLE001
        log('NVIDIA frame limit not available (%s); set your sim to 100 fps.' % e)
    for name, path, process, key in sims():
        rule = RULES[key]
        try:
            old = _get(path.read_text(encoding='utf-8', errors='replace'), key)
        except OSError:
            continue
        if old is None or rule.is_capped(old):
            continue
        try:
            ok = _set(path, key, rule.capped)
        except OSError as e:
            log('%s: could not set the frame limit (%s)' % (name, e))
            continue
        if ok:
            saved[str(path)] = (name, key, old)
            changed.append(name)
            note = (' Restart %s so it takes effect.' % name) if running(process) else ''
            if key == 'LimitFramerate':
                note += ' (Liftoff: set its frame limit slider to 100 once in the game.)'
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
