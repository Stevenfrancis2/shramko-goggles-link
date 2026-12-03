"""Pick the monitor to race on and put it on its fastest refresh rate (Windows).

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""


def racing_display():
    """(index, Windows device name) of the first 1920x1080 monitor (the goggles' size), else (0, None)."""
    import ddacap
    for i in range(8):
        try:
            c = ddacap.DDACapture(i)
        except OSError:
            break
        size, name = (c.width, c.height), c.name
        c.close()
        if size == (1920, 1080):
            return i, name
    return 0, None


def max_refresh(device):
    """Put the monitor on its highest refresh rate at 1920x1080. Desktop Duplication only hands
    over a game frame at the monitor's next refresh: 165 Hz waits at most 6 ms, 100 Hz up to 10
    (measured: total p95 20.5 -> 12.9 ms, docs/LATENCY.md finding 21). Returns (before, after)."""
    import ctypes
    from ctypes import wintypes as W

    class DEVMODE(ctypes.Structure):
        _fields_ = [('name', W.WCHAR * 32), ('spec', W.WORD), ('drv', W.WORD), ('size', W.WORD),
                    ('extra', W.WORD), ('fields', W.DWORD), ('x', ctypes.c_long), ('y', ctypes.c_long),
                    ('orient', W.DWORD), ('fixed', W.DWORD), ('color', ctypes.c_short),
                    ('duplex', ctypes.c_short), ('yres', ctypes.c_short), ('tt', ctypes.c_short),
                    ('collate', ctypes.c_short), ('form', W.WCHAR * 32), ('logpix', W.WORD),
                    ('bpp', W.DWORD), ('w', W.DWORD), ('h', W.DWORD), ('flags', W.DWORD), ('hz', W.DWORD)]
    u = ctypes.windll.user32
    cur = DEVMODE(); cur.size = ctypes.sizeof(DEVMODE)
    u.EnumDisplaySettingsW(device, -1, ctypes.byref(cur))
    best, i, m = cur.hz, 0, DEVMODE()
    m.size = ctypes.sizeof(DEVMODE)
    while u.EnumDisplaySettingsW(device, i, ctypes.byref(m)):
        if (m.w, m.h) == (cur.w, cur.h) and m.hz > best:
            best = m.hz
        i += 1
    if best > cur.hz:
        before = cur.hz
        cur.hz, cur.fields = best, 0x400000                       # DM_DISPLAYFREQUENCY
        u.ChangeDisplaySettingsExW(device, ctypes.byref(cur), None, 0x1, None)
        return before, best
    return cur.hz, cur.hz
