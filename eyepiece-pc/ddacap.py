"""Desktop Duplication screen grab in pure Python (ctypes, no extra packages, Windows 8+).

Unlike ffmpeg's ddagrab (which polls on a timer and was measured to queue 26-190 ms of pictures
in front of the encoder), this blocks in AcquireNextFrame: Windows wakes it the moment a new
picture is on the monitor, it is copied out once, and the caller encodes it right away.

    cap = DDACapture(output_idx=0)
    while True:
        got = cap.grab(timeout_ms=50)          # None = screen unchanged
        if got:
            bgra, present_qpc_s = got          # numpy (H, W, 4) view, valid until the next grab()

DDACapture(i, fit=(1920, 1080)): a monitor of any other size (4K, 1440p, ultrawide) is scaled on
the GPU (D3D11 video processor, aspect kept, black bars if needed) before it is copied out, so
the picture handed out is always fit-sized. width/height are then the fitted size; src_width /
src_height the monitor's.

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import ctypes
from ctypes import wintypes as W
import uuid

import numpy as np

HRESULT = ctypes.c_long
DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027
DXGI_ERROR_ACCESS_LOST = 0x887A0026
DXGI_ERROR_NOT_FOUND = 0x887A0002


class GUID(ctypes.Structure):
    _fields_ = [('b', ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, s):
        g = cls()
        ctypes.memmove(g.b, uuid.UUID(s).bytes_le, 16)
        return g


IID_IDXGIFactory1 = GUID.of('770aae78-f26f-4dba-a829-253c83d1b387')
IID_IDXGIOutput1 = GUID.of('00cddea8-939b-4b83-a340-a685226666cc')
IID_ID3D11Texture2D = GUID.of('6f15aaf2-d208-4e89-9ab4-489535d34f9c')
IID_ID3D11VideoDevice = GUID.of('10ec4d5b-975a-4689-b9e4-d0aac30fe333')
IID_ID3D11VideoContext = GUID.of('61f21c45-3c0e-4a74-9cea-67100d9ad5e4')


class DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [('DeviceName', W.WCHAR * 32), ('Desktop', W.RECT), ('Attached', W.BOOL),
                ('Rotation', ctypes.c_uint), ('Monitor', W.HMONITOR)]


class DXGI_OUTDUPL_FRAME_INFO(ctypes.Structure):
    _fields_ = [('LastPresentTime', ctypes.c_longlong), ('LastMouseUpdateTime', ctypes.c_longlong),
                ('AccumulatedFrames', ctypes.c_uint), ('RectsCoalesced', W.BOOL),
                ('ProtectedContentMaskedOut', W.BOOL), ('PointerX', ctypes.c_long),
                ('PointerY', ctypes.c_long), ('PointerVisible', W.BOOL),
                ('TotalMetadataBufferSize', ctypes.c_uint), ('PointerShapeBufferSize', ctypes.c_uint)]


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [('Width', ctypes.c_uint), ('Height', ctypes.c_uint), ('MipLevels', ctypes.c_uint),
                ('ArraySize', ctypes.c_uint), ('Format', ctypes.c_uint), ('SampleCount', ctypes.c_uint),
                ('SampleQuality', ctypes.c_uint), ('Usage', ctypes.c_uint), ('BindFlags', ctypes.c_uint),
                ('CPUAccessFlags', ctypes.c_uint), ('MiscFlags', ctypes.c_uint)]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [('pData', ctypes.c_void_p), ('RowPitch', ctypes.c_uint), ('DepthPitch', ctypes.c_uint)]


def _call(obj, index, restype, *args):
    """Call COM method `index` of the interface pointer `obj` (c_void_p)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    argtypes = [ctypes.c_void_p] + [ctypes.c_uint if isinstance(a, int) else ctypes.c_void_p
                                    for a in args]
    args = [a if isinstance(a, int) or a is None or isinstance(a, ctypes.c_void_p)
            else ctypes.cast(a, ctypes.c_void_p) for a in args]
    fn = ctypes.WINFUNCTYPE(restype, *argtypes)(vtbl[index])
    return fn(obj, *args)


def _hr(r, what):
    if r is not None and r < 0:
        raise OSError('%s failed: 0x%08X' % (what, r & 0xFFFFFFFF))


def _release(p):
    if p and p.value:
        _call(p, 2, ctypes.c_ulong)
        p.value = None


class _VPStream(ctypes.Structure):          # D3D11_VIDEO_PROCESSOR_STREAM
    _fields_ = [('Enable', W.BOOL), ('OutputIndex', ctypes.c_uint), ('InputFrameOrField', ctypes.c_uint),
                ('PastFrames', ctypes.c_uint), ('FutureFrames', ctypes.c_uint),
                ('ppPastSurfaces', ctypes.c_void_p), ('pInputSurface', ctypes.c_void_p),
                ('ppFutureSurfaces', ctypes.c_void_p), ('ppPastSurfacesRight', ctypes.c_void_p),
                ('pInputSurfaceRight', ctypes.c_void_p), ('ppFutureSurfacesRight', ctypes.c_void_p)]


def fit_rect(sw, sh, ow, oh):
    """Where a sw x sh picture lands inside ow x oh, aspect kept, centred: (l, t, r, b)."""
    if sw * oh >= sh * ow:                  # wider than the output: bars top and bottom
        h = (ow * sh // sw) & ~1
        t = ((oh - h) // 2) & ~1
        return 0, t, ow, t + h
    w = (oh * sw // sh) & ~1
    l = ((ow - w) // 2) & ~1
    return l, 0, l + w, oh


class _Scaler:
    """GPU scale of the duplicated monitor picture into an ow x oh BGRA texture."""

    def __init__(self, device, ctx, sw, sh, ow, oh):
        self.ctx = ctx
        self.vdev, self.vctx = ctypes.c_void_p(), ctypes.c_void_p()
        _hr(_call(device, 0, HRESULT, ctypes.byref(IID_ID3D11VideoDevice), ctypes.byref(self.vdev)),
            'ID3D11VideoDevice')
        _hr(_call(ctx, 0, HRESULT, ctypes.byref(IID_ID3D11VideoContext), ctypes.byref(self.vctx)),
            'ID3D11VideoContext')
        # D3D11_VIDEO_PROCESSOR_CONTENT_DESC: progressive, in rate, in size, out rate, out size, usage
        cd = (ctypes.c_uint * 11)(0, 100, 1, sw, sh, 100, 1, ow, oh, 0, 0)
        self.enum, self.vp = ctypes.c_void_p(), ctypes.c_void_p()
        _hr(_call(self.vdev, 10, HRESULT, ctypes.byref(cd), ctypes.byref(self.enum)),
            'CreateVideoProcessorEnumerator')
        _hr(_call(self.vdev, 4, HRESULT, self.enum, 0, ctypes.byref(self.vp)), 'CreateVideoProcessor')
        # own copy of the monitor picture (duplication textures can't always take a view)
        self.src, self.dst = ctypes.c_void_p(), ctypes.c_void_p()
        td = D3D11_TEXTURE2D_DESC(sw, sh, 1, 1, 87, 1, 0, 0, 0x28, 0, 0)      # RT | SRV
        _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.src)), 'CreateTexture2D src')
        td = D3D11_TEXTURE2D_DESC(ow, oh, 1, 1, 87, 1, 0, 0, 0x20, 0, 0)      # RT
        _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.dst)), 'CreateTexture2D dst')
        self.iview, self.oview = ctypes.c_void_p(), ctypes.c_void_p()
        ivd = (ctypes.c_uint * 4)(0, 1, 0, 0)          # FourCC 0, TEXTURE2D, mip 0, slice 0
        _hr(_call(self.vdev, 8, HRESULT, self.src, self.enum, ctypes.byref(ivd), ctypes.byref(self.iview)),
            'CreateVideoProcessorInputView')
        ovd = (ctypes.c_uint * 4)(1, 0, 0, 0)          # TEXTURE2D, mip 0
        _hr(_call(self.vdev, 9, HRESULT, self.dst, self.enum, ctypes.byref(ovd), ctypes.byref(self.oview)),
            'CreateVideoProcessorOutputView')
        _call(self.vctx, 37, None, self.vp, 0, 0)        # SetStreamAutoProcessingMode off
        self.dest = W.RECT(*fit_rect(sw, sh, ow, oh))
        _call(self.vctx, 31, None, self.vp, 0, 1, ctypes.byref(self.dest))      # SetStreamDestRect
        self.stream = _VPStream(Enable=1, pInputSurface=self.iview.value)

    def run(self, tex):
        """Scale the monitor texture `tex` into self.dst."""
        _call(self.ctx, 47, None, self.src, tex)                                # CopyResource
        _hr(_call(self.vctx, 53, HRESULT, self.vp, self.oview, 0, 1, ctypes.byref(self.stream)),
            'VideoProcessorBlt')

    def close(self):
        for p in (self.oview, self.iview, self.dst, self.src, self.vp, self.enum, self.vctx, self.vdev):
            _release(p)


class DDACapture:
    def __init__(self, output_idx=0, fit=None):
        self.output_idx = output_idx
        self.fit = fit
        self.scaler = None
        self.dupl = ctypes.c_void_p()
        self.staging = ctypes.c_void_p()
        self._held = False
        self.stats = dict(acquired=0, missed=0, timeouts=0)
        self._open()

    def _open(self):
        dxgi, d3d11 = ctypes.windll.dxgi, ctypes.windll.d3d11
        fac = ctypes.c_void_p()
        _hr(dxgi.CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory1), ctypes.byref(fac)), 'CreateDXGIFactory1')
        # outputs numbered like ffmpeg's ddagrab output_idx: across adapters in order
        want, n, found = self.output_idx, 0, None
        ai = 0
        while found is None:
            ad = ctypes.c_void_p()
            if _call(fac, 12, HRESULT, ai, ctypes.byref(ad)) < 0:          # EnumAdapters1
                break
            oi = 0
            while True:
                out = ctypes.c_void_p()
                if _call(ad, 7, HRESULT, oi, ctypes.byref(out)) < 0:       # EnumOutputs
                    break
                if n == want:
                    found = (ad, out)
                    break
                _release(out)
                n += 1
                oi += 1
            if found is None:
                _release(ad)
            ai += 1
        _release(fac)
        if found is None:
            raise OSError('no monitor %d' % want)
        ad, out = found
        desc = DXGI_OUTPUT_DESC()
        _call(out, 7, HRESULT, ctypes.byref(desc))
        self.name = desc.DeviceName
        self.left, self.top = desc.Desktop.left, desc.Desktop.top
        self.width = self.src_width = desc.Desktop.right - desc.Desktop.left
        self.height = self.src_height = desc.Desktop.bottom - desc.Desktop.top
        scale = bool(self.fit) and tuple(self.fit) != (self.width, self.height)
        self.device, self.ctx = ctypes.c_void_p(), ctypes.c_void_p()
        level = ctypes.c_uint()
        flags = 0x800 if scale else 0                   # D3D11_CREATE_DEVICE_VIDEO_SUPPORT
        _hr(d3d11.D3D11CreateDevice(ad, 0, None, flags, None, 0, 7, ctypes.byref(self.device),
                                    ctypes.byref(level), ctypes.byref(self.ctx)), 'D3D11CreateDevice')
        out1 = ctypes.c_void_p()
        _hr(_call(out, 0, HRESULT, ctypes.byref(IID_IDXGIOutput1), ctypes.byref(out1)), 'IDXGIOutput1')
        _hr(_call(out1, 22, HRESULT, self.device, ctypes.byref(self.dupl)), 'DuplicateOutput')
        for p in (out1, out, ad):
            _release(p)
        if scale:
            self.scaler = _Scaler(self.device, self.ctx, self.width, self.height, *self.fit)
            self.width, self.height = self.fit
        td = D3D11_TEXTURE2D_DESC(self.width, self.height, 1, 1, 87, 1, 0, 3, 0, 0x20000, 0)
        _hr(_call(self.device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.staging)),
            'CreateTexture2D')
        self.info = DXGI_OUTDUPL_FRAME_INFO()
        self.frame = np.empty((self.height, self.width, 4), np.uint8)
        self.qpc_freq = ctypes.c_longlong()
        ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(self.qpc_freq))

    def close(self):
        if self._held:
            _call(self.dupl, 14, HRESULT)
            self._held = False
        if self.scaler:
            self.scaler.close()
            self.scaler = None
        for p in (self.staging, self.dupl, self.ctx, self.device):
            _release(p)

    def reopen(self):
        """Start over after a mode change (a game going fullscreen, a resolution switch, a UAC
        prompt). Windows refuses capture for a moment then (E_ACCESSDENIED and similar): keep
        trying from grab() instead of failing. Returns True when capture runs again."""
        self.close()
        try:
            self._open()
            self._broken = False
        except OSError:
            self._broken = True
            for p in (self.staging, self.dupl, self.ctx, self.device):
                _release(p)
        return not self._broken

    def grab(self, timeout_ms=50, into=None):
        """Wait for the next new picture. Returns (bgra ndarray, present time in perf_counter
        seconds) or None if the screen did not change within timeout_ms.
        into=(address, linesize): copy the picture straight there instead (one memory copy);
        the first element of the result is then None."""
        if getattr(self, '_broken', False):                                 # capture lost: retry
            import time
            time.sleep(timeout_ms / 1000)
            self.stats['reopens'] = self.stats.get('reopens', 0) + 1
            self.reopen()
            return None
        if self._held:
            _call(self.dupl, 14, HRESULT)                                   # ReleaseFrame
            self._held = False
        res = ctypes.c_void_p()
        r = _call(self.dupl, 8, HRESULT, timeout_ms, ctypes.byref(self.info), ctypes.byref(res))
        if (r & 0xFFFFFFFF) == DXGI_ERROR_WAIT_TIMEOUT:
            self.stats['timeouts'] += 1
            return None
        if r < 0:
            # ACCESS_LOST (mode change, fullscreen switch), INVALID_CALL, ...: start the capture over
            self.stats['reopens'] = self.stats.get('reopens', 0) + 1
            self.reopen()
            return None
        self._held = True
        self.stats['acquired'] += 1
        if self.info.AccumulatedFrames > 1:
            self.stats['missed'] += self.info.AccumulatedFrames - 1
        if self.info.LastPresentTime == 0:                                  # only the mouse moved
            _release(res)
            return None
        tex = ctypes.c_void_p()
        _hr(_call(res, 0, HRESULT, ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex)), 'Texture2D')
        _release(res)
        try:
            if self.scaler:
                self.scaler.run(tex)
                _call(self.ctx, 47, None, self.staging, self.scaler.dst)        # CopyResource
            else:
                _call(self.ctx, 47, None, self.staging, tex)                    # CopyResource
        except OSError:                                                     # device lost mid-switch
            _release(tex)
            self.stats['reopens'] = self.stats.get('reopens', 0) + 1
            self.reopen()
            return None
        _release(tex)
        m = D3D11_MAPPED_SUBRESOURCE()
        _hr(_call(self.ctx, 14, HRESULT, self.staging, 0, 1, 0, ctypes.byref(m)), 'Map')
        try:
            if into is not None:
                dst, line = into
                row = self.width * 4
                if line == m.RowPitch:
                    ctypes.memmove(dst, m.pData, row * self.height)
                else:
                    for y in range(self.height):
                        ctypes.memmove(dst + y * line, m.pData + y * m.RowPitch, row)
                return None, self.info.LastPresentTime / self.qpc_freq.value
            src = np.ctypeslib.as_array(ctypes.cast(m.pData, ctypes.POINTER(ctypes.c_uint8)),
                                        shape=(self.height, m.RowPitch))
            self.frame[:] = src[:, :self.width * 4].reshape(self.height, self.width, 4)
        finally:
            _call(self.ctx, 15, None, self.staging, 0)                      # Unmap
            # release the duplication frame now: Windows can prepare the next one meanwhile
            _call(self.dupl, 14, HRESULT)
            self._held = False
        return self.frame, self.info.LastPresentTime / self.qpc_freq.value
