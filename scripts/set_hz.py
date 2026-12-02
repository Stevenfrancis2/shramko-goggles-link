import ctypes, sys
from ctypes import wintypes
class DEVMODE(ctypes.Structure):
    _fields_ = [('dmDeviceName', wintypes.WCHAR*32), ('dmSpecVersion', wintypes.WORD), ('dmDriverVersion', wintypes.WORD),
        ('dmSize', wintypes.WORD), ('dmDriverExtra', wintypes.WORD), ('dmFields', wintypes.DWORD),
        ('dmPositionX', ctypes.c_long), ('dmPositionY', ctypes.c_long), ('dmDisplayOrientation', wintypes.DWORD),
        ('dmDisplayFixedOutput', wintypes.DWORD), ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short),
        ('dmYResolution', ctypes.c_short), ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short),
        ('dmFormName', wintypes.WCHAR*32), ('dmLogPixels', wintypes.WORD), ('dmBitsPerPel', wintypes.DWORD),
        ('dmPelsWidth', wintypes.DWORD), ('dmPelsHeight', wintypes.DWORD), ('dmDisplayFlags', wintypes.DWORD),
        ('dmDisplayFrequency', wintypes.DWORD)]
dev, hz = chr(92) * 2 + '.' + chr(92) + sys.argv[1], int(sys.argv[2])
u = ctypes.windll.user32
dm = DEVMODE(); dm.dmSize = ctypes.sizeof(DEVMODE)
u.EnumDisplaySettingsW(dev, -1, ctypes.byref(dm))
print('before: %dx%d @ %d Hz at (%d,%d)' % (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency, dm.dmPositionX, dm.dmPositionY))
dm.dmDisplayFrequency = hz
dm.dmFields = 0x400000   # DM_DISPLAYFREQUENCY
r = u.ChangeDisplaySettingsExW(dev, ctypes.byref(dm), None, 0x1, None)   # CDS_UPDATEREGISTRY
u.EnumDisplaySettingsW(dev, -1, ctypes.byref(dm))
print('result %d; now: %dx%d @ %d Hz at (%d,%d)' % (r, dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency, dm.dmPositionX, dm.dmPositionY))
