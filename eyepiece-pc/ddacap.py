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
    """GPU scale with the D3D11 video processor (driver's own filter) into an ow x oh BGRA texture."""
    dst_format = 87                                  # DXGI_FORMAT_B8G8R8A8_UNORM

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


_LANCZOS_HLSL = r"""
Texture2D<float4> src : register(t0);
RWTexture2D<unorm float4> dst : register(u0);
static const float PI = 3.14159265;
float lw(float x) {
    x = abs(x);
    if (x < 1e-4) return 1.0;
    if (x >= A) return 0.0;
    float px = PI * x;
    return A * sin(px) * sin(px / A) / (px * px);
}
[numthreads(16, 16, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    if (id.x >= OW || id.y >= OH) return;
    if (id.x < DL || id.x >= DL + DW || id.y < DT || id.y >= DT + DH) {
        dst[id.xy] = float4(0, 0, 0, 1);
        return;
    }
    float sx = (float)SW / DW, sy = (float)SH / DH;
    float cx = (id.x - DL + 0.5) * sx - 0.5, cy = (id.y - DT + 0.5) * sy - 0.5;
    float fx = max(sx, 1.0), fy = max(sy, 1.0);
    int x0 = (int)floor(cx - A * fx) + 1, x1 = (int)floor(cx + A * fx);
    int y0 = (int)floor(cy - A * fy) + 1, y1 = (int)floor(cy + A * fy);
    float3 c = 0;
    float ws = 0;
    for (int y = y0; y <= y1; y++) {
        float wy = lw((y - cy) / fy);
        int yy = clamp(y, 0, SH - 1);
        for (int x = x0; x <= x1; x++) {
            float w = wy * lw((x - cx) / fx);
            c += w * src.Load(int3(clamp(x, 0, SW - 1), yy, 0)).rgb;
            ws += w;
        }
    }
    c = saturate(c / ws);
    dst[id.xy] = float4(c.b, c.g, c.r, 1);   // RGBA8 texture holding BGRA bytes
}
"""


def _compile_cs(source, defines):
    """HLSL -> cs_5_0 bytecode with d3dcompiler_47.dll (part of Windows)."""
    comp = ctypes.WinDLL('d3dcompiler_47.dll')
    text = ''.join('#define %s %s\n' % kv for kv in defines.items()) + source
    data = text.encode('ascii')
    code, err = ctypes.c_void_p(), ctypes.c_void_p()
    r = comp.D3DCompile(data, ctypes.c_size_t(len(data)), None, None, None, b'main', b'cs_5_0',
                        ctypes.c_uint(1 << 14), 0, ctypes.byref(code), ctypes.byref(err))  # OPTIMIZATION_LEVEL3
    if r < 0:
        msg = ''
        if err.value:
            msg = ctypes.string_at(_call(err, 3, ctypes.c_void_p), _call(err, 4, ctypes.c_size_t)).decode('ascii', 'replace')
            _release(err)
        raise OSError('D3DCompile failed: 0x%08X %s' % (r & 0xFFFFFFFF, msg[:300]))
    if err.value:
        _release(err)
    return code


class _LanczosScaler:
    """GPU scale with a Lanczos compute shader (sharper than the video processor, no aliasing),
    into an ow x oh texture whose bytes are BGRA (format R8G8B8A8: storable from a shader)."""
    dst_format = 28                                  # DXGI_FORMAT_R8G8B8A8_UNORM

    def __init__(self, device, ctx, sw, sh, ow, oh, lobes=2):
        self.ctx = ctx
        self.ow, self.oh = ow, oh
        l, t, r, b = fit_rect(sw, sh, ow, oh)
        blob = _compile_cs(_LANCZOS_HLSL, dict(SW=sw, SH=sh, OW=ow, OH=oh, DL=l, DT=t, DW=r - l, DH=b - t,
                                               A='%d.0' % lobes))
        self.cs = ctypes.c_void_p()
        try:
            _hr(_call(device, 18, HRESULT, ctypes.c_void_p(_call(blob, 3, ctypes.c_void_p)),
                      ctypes.c_void_p(_call(blob, 4, ctypes.c_size_t)), None, ctypes.byref(self.cs)),
                'CreateComputeShader')
        finally:
            _release(blob)
        self.src, self.dst = ctypes.c_void_p(), ctypes.c_void_p()
        td = D3D11_TEXTURE2D_DESC(sw, sh, 1, 1, 87, 1, 0, 0, 0x08, 0, 0)      # SRV
        _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.src)), 'CreateTexture2D src')
        td = D3D11_TEXTURE2D_DESC(ow, oh, 1, 1, 28, 1, 0, 0, 0x88, 0, 0)      # UAV | SRV
        _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.dst)), 'CreateTexture2D dst')
        self.srv, self.uav = ctypes.c_void_p(), ctypes.c_void_p()
        _hr(_call(device, 7, HRESULT, self.src, None, ctypes.byref(self.srv)), 'CreateShaderResourceView')
        _hr(_call(device, 8, HRESULT, self.dst, None, ctypes.byref(self.uav)), 'CreateUnorderedAccessView')
        self.ctex, self.csrv, self.cb = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        td = D3D11_TEXTURE2D_DESC(CURSOR_MAX, CURSOR_MAX, 1, 1, 87, 1, 0, 0, 0x08, 0, 0)
        _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.ctex)), 'cursor texture')
        _hr(_call(device, 7, HRESULT, self.ctex, None, ctypes.byref(self.csrv)), 'cursor SRV')
        bd = (ctypes.c_uint * 6)(ctypes.sizeof(_CursorCB), 0, 4, 0, 0, 0)    # D3D11_BUFFER_DESC
        _hr(_call(device, 3, HRESULT, bd, None, ctypes.byref(self.cb)), 'cursor cbuffer')
        self._cbs = (ctypes.c_void_p * 1)(self.cb.value)
        self.cur = _CursorCB()
        self.cur.cp[:] = [0.0, 0.0, 1.0, 1.0]
        self._cur_dirty = True
        self._srvs = (ctypes.c_void_p * 2)(self.srv.value, self.csrv.value)
        self._uavs = (ctypes.c_void_p * 1)(self.uav.value)
        self._none = (ctypes.c_void_p * 1)(None)
        self._counts = (ctypes.c_uint * 1)(0xFFFFFFFF)

    def run(self, tex):
        c = self.ctx
        _call(c, 47, None, self.src, tex)                                       # CopyResource
        _call(c, 69, None, self.cs, None, 0)                                    # CSSetShader
        _call(c, 67, None, 0, 1, self._srvs)                                    # CSSetShaderResources
        _call(c, 68, None, 0, 1, self._uavs, self._counts)                      # CSSetUnorderedAccessViews
        _call(c, 41, None, (self.ow + 15) // 16, (self.oh + 15) // 16, 1)       # Dispatch
        _call(c, 68, None, 0, 1, self._none, self._counts)                      # unbind
        _call(c, 67, None, 0, 1, self._none)

    def close(self):
        for p in (self.uav, self.srv, self.dst, self.src, self.cs):
            _release(p)


_NV12_HLSL = r"""
Texture2D<float4> src : register(t0);
Texture2D<float4> curs : register(t1);
RWTexture2D<unorm float> ty : register(u0);
RWTexture2D<unorm float2> tuv : register(u1);
cbuffer C : register(b0) { float4 cp; int4 ci; };   // cp: picture offset, source px per output px
                                                    // ci: pointer top-left (source px), w, h (0: hidden)
float3 rgb(uint2 p) {
    float4 c = src.Load(int3(p, 0));
    float3 o = SWAP ? c.bgr : c.rgb;
    if (ci.z > 0) {                                 // mouse pointer, drawn like Windows draws it
        int2 k = int2(floor((float2(p) + 0.5 - cp.xy) * cp.zw)) - ci.xy;
        if (k.x >= 0 && k.y >= 0 && k.x < ci.z && k.y < ci.w) {
            float4 m = curs.Load(int3(k, 0));
            o = lerp(o, m.rgb, m.a);
        }
    }
    return o;
}
float luma(float3 c) { return (16.0 + 65.481 * c.r + 128.553 * c.g + 24.966 * c.b) / 255.0; }
[numthreads(8, 8, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    if (id.x >= W / 2 || id.y >= H / 2) return;
    uint2 p = id.xy * 2;
    float3 a = rgb(p), b = rgb(p + uint2(1, 0)), c = rgb(p + uint2(0, 1)), d = rgb(p + uint2(1, 1));
    ty[p] = luma(a);
    ty[p + uint2(1, 0)] = luma(b);
    ty[p + uint2(0, 1)] = luma(c);
    ty[p + uint2(1, 1)] = luma(d);
    float3 m = (a + b + c + d) * 0.25;
    tuv[id.xy] = float2((128.0 - 37.797 * m.r - 74.203 * m.g + 112.0 * m.b) / 255.0,
                        (128.0 + 112.0 * m.r - 93.786 * m.g - 18.214 * m.b) / 255.0);
}
"""

CURSOR_MAX = 256


class DXGI_OUTDUPL_POINTER_SHAPE_INFO(ctypes.Structure):
    _fields_ = [('Type', ctypes.c_uint), ('Width', ctypes.c_uint), ('Height', ctypes.c_uint),
                ('Pitch', ctypes.c_uint), ('HotSpotX', ctypes.c_long), ('HotSpotY', ctypes.c_long)]


class _CursorCB(ctypes.Structure):
    _fields_ = [('cp', ctypes.c_float * 4), ('ci', ctypes.c_int * 4)]


def pointer_to_bgra(kind, w, h, pitch, buf):
    """Windows pointer shape -> (h, w, 4) BGRA with straight alpha.
    kind 1 monochrome (AND mask over XOR mask, 1 bit each), 2 colour (BGRA),
    4 masked colour (alpha 0: draw the colour, 0xFF: XOR with the screen).
    XOR / invert pixels can't be done exactly here: they are drawn black (or their colour)."""
    data = np.frombuffer(bytes(buf), np.uint8)
    if kind == 1:
        h //= 2
        bits = np.unpackbits(data[:pitch * h * 2].reshape(h * 2, pitch), axis=1)[:, :w]
        a_m, x_m = bits[:h], bits[h:]
        out = np.zeros((h, w, 4), np.uint8)
        white = (a_m == 0) & (x_m == 1)
        black = (a_m == 0) & (x_m == 0)
        inv = (a_m == 1) & (x_m == 1)
        out[white] = (255, 255, 255, 255)
        out[black | inv] = (0, 0, 0, 255)
        return out
    px = data[:pitch * h].reshape(h, pitch)[:, :w * 4].reshape(h, w, 4).copy()
    if kind == 2:
        return px
    # masked colour
    xor = px[:, :, 3] == 0xFF
    out = px.copy()
    out[:, :, 3] = 255
    blank = xor & (px[:, :, :3].max(axis=2) == 0)            # XOR with 0: screen unchanged
    out[blank] = 0
    inv = xor & (px[:, :, :3].min(axis=2) == 255)            # XOR with white: invert -> black
    out[inv] = (0, 0, 0, 255)
    return out


class _NV12:
    """GPU colour conversion to NV12 (the encoder's own format), BT.601 limited range: the same
    numbers NVENC produces from BGRA input (measured), so colours don't change. Halves the
    readback (3 MB instead of 8) and saves the encoder its conversion: ~1 ms per frame.
    Input: `tex` (a texture with a shader view: the Lanczos output, BGRA bytes in RGBA8), or the
    monitor picture itself (`tex` None: copied into our own texture each frame)."""

    def __init__(self, device, ctx, w, h, tex=None):
        self.ctx, self.w, self.h = ctx, w, h
        blob = _compile_cs(_NV12_HLSL, dict(W=w, H=h, SWAP=1 if tex is not None else 0))
        self.cs = ctypes.c_void_p()
        try:
            _hr(_call(device, 18, HRESULT, ctypes.c_void_p(_call(blob, 3, ctypes.c_void_p)),
                      ctypes.c_void_p(_call(blob, 4, ctypes.c_size_t)), None, ctypes.byref(self.cs)),
                'CreateComputeShader nv12')
        finally:
            _release(blob)
        self.copy = ctypes.c_void_p()
        if tex is None:                                 # own copy of the monitor picture
            td = D3D11_TEXTURE2D_DESC(w, h, 1, 1, 87, 1, 0, 0, 0x08, 0, 0)
            _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.copy)), 'nv12 copy')
            tex = self.copy
        self.y, self.uv, self.sy, self.suv = (ctypes.c_void_p() for _ in range(4))
        for t, (tw, th, fmt, bind, usage, cpu) in ((self.y, (w, h, 61, 0x80, 0, 0)),
                                                   (self.uv, (w // 2, h // 2, 49, 0x80, 0, 0)),
                                                   (self.sy, (w, h, 61, 0, 3, 0x20000)),
                                                   (self.suv, (w // 2, h // 2, 49, 0, 3, 0x20000))):
            td = D3D11_TEXTURE2D_DESC(tw, th, 1, 1, fmt, 1, 0, usage, bind, cpu, 0)
            _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(t)), 'nv12 texture')
        self.srv, self.uy, self.uuv = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        _hr(_call(device, 7, HRESULT, tex, None, ctypes.byref(self.srv)), 'nv12 SRV')
        _hr(_call(device, 8, HRESULT, self.y, None, ctypes.byref(self.uy)), 'nv12 UAV y')
        _hr(_call(device, 8, HRESULT, self.uv, None, ctypes.byref(self.uuv)), 'nv12 UAV uv')
        self.ctex, self.csrv, self.cb = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        td = D3D11_TEXTURE2D_DESC(CURSOR_MAX, CURSOR_MAX, 1, 1, 87, 1, 0, 0, 0x08, 0, 0)
        _hr(_call(device, 5, HRESULT, ctypes.byref(td), None, ctypes.byref(self.ctex)), 'cursor texture')
        _hr(_call(device, 7, HRESULT, self.ctex, None, ctypes.byref(self.csrv)), 'cursor SRV')
        bd = (ctypes.c_uint * 6)(ctypes.sizeof(_CursorCB), 0, 4, 0, 0, 0)    # D3D11_BUFFER_DESC
        _hr(_call(device, 3, HRESULT, bd, None, ctypes.byref(self.cb)), 'cursor cbuffer')
        self._cbs = (ctypes.c_void_p * 1)(self.cb.value)
        self.cur = _CursorCB()
        self.cur.cp[:] = [0.0, 0.0, 1.0, 1.0]
        self._cur_dirty = True
        self._srvs = (ctypes.c_void_p * 2)(self.srv.value, self.csrv.value)
        self._uavs = (ctypes.c_void_p * 2)(self.uy.value, self.uuv.value)
        self._none = (ctypes.c_void_p * 2)(None, None)
        self._counts = (ctypes.c_uint * 2)(0xFFFFFFFF, 0xFFFFFFFF)

    def set_mapping(self, off_x, off_y, inv_x, inv_y):
        """Output pixel -> source (monitor) pixel: src = (out - off) * inv."""
        self.cur.cp[:] = [off_x, off_y, inv_x, inv_y]
        self._cur_dirty = True

    def set_pointer(self, x, y, visible, size=None):
        """Pointer top-left in monitor pixels; size (w, h) after a new shape."""
        w, h = size if size else (self.cur.ci[2] or self._shape[0], self.cur.ci[3] or self._shape[1])
        if not visible:
            w = h = 0
        new = [int(x), int(y), int(w), int(h)]
        if list(self.cur.ci) != new:
            self.cur.ci[:] = new
            self._cur_dirty = True

    _shape = (0, 0)

    def set_shape(self, bgra):
        """New pointer picture: (h, w, 4) BGRA with alpha, up to CURSOR_MAX square."""
        h, w = min(bgra.shape[0], CURSOR_MAX), min(bgra.shape[1], CURSOR_MAX)
        buf = np.zeros((CURSOR_MAX, CURSOR_MAX, 4), np.uint8)
        buf[:h, :w] = bgra[:h, :w]
        _call(self.ctx, 48, None, self.ctex, 0, None, buf.ctypes.data_as(ctypes.c_void_p),
              CURSOR_MAX * 4, 0)                                            # UpdateSubresource
        self._shape = (w, h)
        if self.cur.ci[2]:
            self.cur.ci[2], self.cur.ci[3] = w, h
            self._cur_dirty = True

    def run(self, monitor_tex=None, fresh=True):
        """Convert (the monitor picture `monitor_tex` when built without `tex`) and queue the
        copies to the CPU-readable textures. fresh=False: same picture as last time (only the
        pointer moved), so the copy is skipped."""
        c = self.ctx
        if self.copy.value and fresh:
            _call(c, 47, None, self.copy, monitor_tex)                          # CopyResource
        if self._cur_dirty:
            _call(c, 48, None, self.cb, 0, None, ctypes.byref(self.cur), 0, 0)
            self._cur_dirty = False
        _call(c, 69, None, self.cs, None, 0)                                    # CSSetShader
        _call(c, 71, None, 0, 1, self._cbs)                                     # CSSetConstantBuffers
        _call(c, 67, None, 0, 2, self._srvs)                                    # CSSetShaderResources
        _call(c, 68, None, 0, 2, self._uavs, self._counts)                      # CSSetUnorderedAccessViews
        _call(c, 41, None, (self.w // 2 + 7) // 8, (self.h // 2 + 7) // 8, 1)  # Dispatch
        _call(c, 68, None, 0, 2, self._none, self._counts)
        _call(c, 67, None, 0, 2, self._none)
        _call(c, 47, None, self.sy, self.y)
        _call(c, 47, None, self.suv, self.uv)

    def read(self, into):
        """Copy the converted picture into ((y address, y linesize), (uv address, uv linesize))."""
        for stg, (dst, line), row, rows in ((self.sy, into[0], self.w, self.h),
                                            (self.suv, into[1], self.w, self.h // 2)):
            m = D3D11_MAPPED_SUBRESOURCE()
            _hr(_call(self.ctx, 14, HRESULT, stg, 0, 1, 0, ctypes.byref(m)), 'Map nv12')
            try:
                if line == m.RowPitch:
                    ctypes.memmove(dst, m.pData, row * rows)
                else:
                    for y in range(rows):
                        ctypes.memmove(dst + y * line, m.pData + y * m.RowPitch, row)
            finally:
                _call(self.ctx, 15, None, stg, 0)

    def close(self):
        for p in (self.cb, self.csrv, self.ctex,
                  self.uuv, self.uy, self.srv, self.suv, self.sy, self.uv, self.y, self.copy, self.cs):
            _release(p)


def make_scaler(device, ctx, sw, sh, ow, oh, kind=None):
    """kind: 'lanczos3' (default, sharpest without aliasing), 'lanczos' (2 lobes) or 'vp' (video processor).
    SHRAMKO_SCALER overrides. Falls back to the video processor if the shader can't be made."""
    import os
    kind = os.environ.get('SHRAMKO_SCALER', kind or 'lanczos3')
    if kind.startswith('lanczos'):
        try:
            return _LanczosScaler(device, ctx, sw, sh, ow, oh, lobes=3 if kind == 'lanczos3' else 2)
        except OSError:
            pass
    return _Scaler(device, ctx, sw, sh, ow, oh)


class DDACapture:
    def __init__(self, output_idx=0, fit=None, nv12=False):
        self.output_idx = output_idx
        self.fit = fit
        self.want_nv12 = nv12
        self.scaler = None
        self.nv12 = None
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
            self.scaler = make_scaler(self.device, self.ctx, self.width, self.height, *self.fit)
            self.width, self.height = self.fit
        if self.want_nv12 and not isinstance(self.scaler, _Scaler):
            try:
                self.nv12 = _NV12(self.device, self.ctx, self.width, self.height,
                                  self.scaler.dst if self.scaler else None)
            except OSError:
                self.nv12 = None                        # BGRA as before
        if self.nv12 and self.scaler:
            l, t, r, b = fit_rect(self.src_width, self.src_height, self.width, self.height)
            self.nv12.set_mapping(l, t, self.src_width / (r - l), self.src_height / (b - t))
        self._have_frame = False
        self._shape_buf = ctypes.create_string_buffer(CURSOR_MAX * CURSOR_MAX * 4 * 2)
        self.format = 'nv12' if self.nv12 else 'bgra'
        fmt = self.scaler.dst_format if self.scaler else 87   # bytes are BGRA either way
        td = D3D11_TEXTURE2D_DESC(self.width, self.height, 1, 1, fmt, 1, 0, 3, 0, 0x20000, 0)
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
        if self.nv12:
            self.nv12.close()
            self.nv12 = None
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

    def _pointer(self):
        """Take the mouse pointer's position / shape from this frame (Windows hands it over apart
        from the picture). True if what the goggles should show changed."""
        info, changed = self.info, False
        if info.PointerShapeBufferSize:
            si, need = DXGI_OUTDUPL_POINTER_SHAPE_INFO(), ctypes.c_uint()
            n = min(info.PointerShapeBufferSize, len(self._shape_buf))
            if _call(self.dupl, 11, HRESULT, n, self._shape_buf, ctypes.byref(need),
                     ctypes.byref(si)) >= 0 and si.Width and si.Height:
                try:
                    bgra = pointer_to_bgra(si.Type, si.Width, si.Height, si.Pitch,
                                           self._shape_buf.raw[:si.Pitch * si.Height])
                    self.nv12.set_shape(bgra)
                    self._pshape = bgra.shape[1], bgra.shape[0]
                    changed = True
                except (ValueError, OSError):
                    pass
        if info.LastMouseUpdateTime:
            size = getattr(self, '_pshape', None)
            if size:
                before = list(self.nv12.cur.ci)
                self.nv12.set_pointer(info.PointerX, info.PointerY, info.PointerVisible, size)
                changed = changed or list(self.nv12.cur.ci) != before
        return changed

    def grab(self, timeout_ms=50, into=None):
        """Wait for the next new picture. Returns (bgra ndarray, present time in perf_counter
        seconds) or None if the screen did not change within timeout_ms.
        into=(address, linesize): copy the picture straight there instead (one memory copy);
        the first element of the result is then None. With nv12 (self.format == 'nv12'):
        into=((y address, linesize), (uv address, linesize)), required."""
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
        moved = self.nv12 is not None and self._pointer()
        if self.info.LastPresentTime == 0:                                  # only the mouse moved
            _release(res)
            if not (moved and self._have_frame):
                return None
            try:                                                            # redraw the last picture
                self.nv12.run(None, fresh=False)                            # with the pointer moved
                self.nv12.read(into)
            except OSError:
                self.stats['reopens'] = self.stats.get('reopens', 0) + 1
                self.reopen()
                return None
            finally:
                if self._held:
                    _call(self.dupl, 14, HRESULT)
                    self._held = False
            self.stats['pointer_frames'] = self.stats.get('pointer_frames', 0) + 1
            return None, self.info.LastMouseUpdateTime / self.qpc_freq.value
        tex = ctypes.c_void_p()
        _hr(_call(res, 0, HRESULT, ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex)), 'Texture2D')
        _release(res)
        try:
            if self.scaler:
                self.scaler.run(tex)
            if self.nv12:
                self.nv12.run(None if self.scaler else tex)
            elif self.scaler:
                _call(self.ctx, 47, None, self.staging, self.scaler.dst)        # CopyResource
            else:
                _call(self.ctx, 47, None, self.staging, tex)                    # CopyResource
        except OSError:                                                     # device lost mid-switch
            _release(tex)
            self.stats['reopens'] = self.stats.get('reopens', 0) + 1
            self.reopen()
            return None
        _release(tex)
        if self.nv12:
            self._have_frame = True
            try:
                self.nv12.read(into)
            finally:
                _call(self.dupl, 14, HRESULT)                               # ReleaseFrame
                self._held = False
            return None, self.info.LastPresentTime / self.qpc_freq.value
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
