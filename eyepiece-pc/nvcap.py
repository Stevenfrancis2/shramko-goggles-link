"""NVIDIA driver frame limit ("Max Frame Rate" in the NVIDIA Control Panel) for every game.

Works for any sim on an NVIDIA GPU, no per-game files: the global driver profile gets
Max Frame Rate = 100 while the goggles app runs, and the pilot's own value comes back when it
closes (or at the next start, if the app died). A game whose own NVIDIA profile sets a limit
keeps that one. Talks to nvapi64.dll (part of the NVIDIA driver) through ctypes.
Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import ctypes
import os

FRL_V3 = 0x10835002          # "Max Frame Rate" in the Control Panel (Frame Rate Limiter V3)
_SETTING_SIZE = 0x3020       # NVDRS_SETTING_V1
_IDS = {                     # name: (interface id, number of arguments)
    'Initialize': (0x0150E828, 0), 'CreateSession': (0x0694D52E, 1), 'LoadSettings': (0x375DBD6B, 1),
    'GetCurrentGlobalProfile': (0x617BFF9F, 2), 'GetSetting': (0x73BF8338, 4),
    'SetSetting': (0x577DD202, 3), 'DeleteProfileSetting': (0xE4A26362, 3),
    'SaveSettings': (0xFCBC7E14, 1), 'DestroySession': (0xDAD9CFF8, 1),
}
NOT_SET = None


class NvapiError(OSError):
    pass


class _Api:
    def __init__(self):
        if os.name != 'nt':
            raise NvapiError('not Windows')
        try:
            dll = ctypes.WinDLL('nvapi64.dll')
        except OSError as e:
            raise NvapiError('no NVIDIA driver (%s)' % e)
        q = dll.nvapi_QueryInterface
        q.restype, q.argtypes = ctypes.c_void_p, [ctypes.c_uint32]
        self.f = {}
        for name, (fid, nargs) in _IDS.items():
            ptr = q(fid)
            if not ptr:
                raise NvapiError('nvapi has no %s' % name)
            self.f[name] = ctypes.CFUNCTYPE(ctypes.c_int, *([ctypes.c_void_p] * nargs))(ptr)
        self.call('Initialize')

    def call(self, name, *args, ok=(0,)):
        r = self.f[name](*args)
        if r not in ok:
            raise NvapiError('NvAPI_%s failed (%d)' % (name, r))
        return r


class _Session:
    def __enter__(self):
        self.api = _Api()
        self.h = ctypes.c_void_p()
        self.api.call('CreateSession', ctypes.byref(self.h))
        self.api.call('LoadSettings', self.h)
        self.profile = ctypes.c_void_p()
        self.api.call('GetCurrentGlobalProfile', self.h, ctypes.byref(self.profile))
        return self

    def __exit__(self, *exc):
        self.api.call('DestroySession', self.h, ok=range(-1000, 1))

    def get(self, sid):
        """The global profile's own value of `sid`, or NOT_SET (driver default)."""
        buf = (ctypes.c_uint8 * _SETTING_SIZE)()
        ctypes.c_uint32.from_buffer(buf, 0).value = _SETTING_SIZE | (1 << 16)
        r = self.api.call('GetSetting', self.h, self.profile, sid, buf, ok=(0, -160))
        if r != 0:                                  # -160: NVAPI_SETTING_NOT_FOUND
            return NOT_SET
        location = ctypes.c_uint32.from_buffer(buf, 4108).value
        if location != 0:                           # inherited, not the global profile's own
            return NOT_SET
        return ctypes.c_uint32.from_buffer(buf, 8220).value

    def set(self, sid, value):
        buf = (ctypes.c_uint8 * _SETTING_SIZE)()
        ctypes.c_uint32.from_buffer(buf, 0).value = _SETTING_SIZE | (1 << 16)
        ctypes.c_uint32.from_buffer(buf, 4100).value = sid
        ctypes.c_uint32.from_buffer(buf, 4104).value = 0            # NVDRS_DWORD_TYPE
        ctypes.c_uint32.from_buffer(buf, 8220).value = value
        self.api.call('SetSetting', self.h, self.profile, buf)

    def delete(self, sid):
        self.api.call('DeleteProfileSetting', self.h, self.profile, sid, ok=(0, -160))

    def save(self):
        self.api.call('SaveSettings', self.h)


def get_limit():
    """Current global Max Frame Rate: an int (0 = off) or NOT_SET."""
    with _Session() as s:
        return s.get(FRL_V3)


def set_limit(value):
    """Set the global Max Frame Rate to `value` fps, or back to the driver default with NOT_SET."""
    with _Session() as s:
        if value is NOT_SET:
            s.delete(FRL_V3)
        else:
            s.set(FRL_V3, int(value))
        s.save()


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1:
        set_limit(NOT_SET if sys.argv[1] == 'default' else int(sys.argv[1]))
    print('global Max Frame Rate:', get_limit())
