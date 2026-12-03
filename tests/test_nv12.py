"""GPU NV12 conversion gives the same YUV as NVENC's own BGRA conversion (BT.601 limited,
measured: red -> 81/90/240), on both paths (1080p monitor, scaled monitor), and the encoded stream
keeps the same colour labels."""
import ctypes
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Direct3D 11 is Windows-only')

NVENC = {(0, 0, 0): (16, 128, 128), (255, 255, 255): (235, 128, 128), (255, 0, 0): (81, 90, 240),
         (0, 255, 0): (145, 54, 34), (0, 0, 255): (41, 240, 110), (128, 128, 128): (126, 128, 128),
         (200, 100, 30): (121, 82, 177)}


def _device():
    dev, ctx, lv = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_uint()
    r = ctypes.windll.d3d11.D3D11CreateDevice(None, 1, None, 0x800, None, 0, 7, ctypes.byref(dev),
                                              ctypes.byref(lv), ctypes.byref(ctx))
    if r < 0:
        pytest.skip('no Direct3D 11 device')
    return dev, ctx


def _texture(dev, rgb, w, h):
    import numpy as np
    from ddacap import _call, _hr, HRESULT, D3D11_TEXTURE2D_DESC
    img = np.zeros((h, w, 4), np.uint8)
    img[:, :] = (rgb[2], rgb[1], rgb[0], 255)
    init = (ctypes.c_void_p * 3)(img.ctypes.data, w * 4, 0)
    tex = ctypes.c_void_p()
    td = D3D11_TEXTURE2D_DESC(w, h, 1, 1, 87, 1, 0, 0, 0x28, 0, 0)
    _hr(_call(dev, 5, HRESULT, ctypes.byref(td), ctypes.byref(init), ctypes.byref(tex)), 'tex')
    return tex, img


def _convert(rgb, scaled):
    import numpy as np
    import ddacap
    dev, ctx = _device()
    w, h = (3840, 2160) if scaled else (1920, 1080)
    tex, keep = _texture(dev, rgb, w, h)
    sc = ddacap.make_scaler(dev, ctx, w, h, 1920, 1080, 'lanczos3') if scaled else None
    nv = ddacap._NV12(dev, ctx, 1920, 1080, sc.dst if sc else None)
    if sc:
        sc.run(tex)
    nv.run(None if sc else tex)
    y = np.zeros((1080, 1920), np.uint8)
    uv = np.zeros((540, 1920), np.uint8)
    nv.read(((y.ctypes.data, 1920), (uv.ctypes.data, 1920)))
    nv.close()
    if sc:
        sc.close()
    return int(y[540, 960]), int(uv[270, 960]), int(uv[270, 961])


@pytest.mark.parametrize('scaled', [False, True])
def test_same_yuv_as_nvenc(scaled):
    for rgb, want in NVENC.items():
        got = _convert(rgb, scaled)
        assert max(abs(a - b) for a, b in zip(got, want)) <= 1, (rgb, got, want)


def test_stream_colour_labels_unchanged(tmp_path):
    """nv12 + colorspace 5 / range 1 labels the stream like NVENC does for bgra input."""
    av = pytest.importorskip('av')
    path = str(tmp_path / 'c.hevc')
    for pix in ('bgra', 'nv12'):
        out = av.open(path, 'w', format='hevc')
        try:
            st = out.add_stream('hevc_nvenc', rate=100)
        except Exception as e:  # noqa: BLE001
            pytest.skip('no NVENC: %s' % e)
        st.width, st.height, st.pix_fmt = 256, 128, pix
        if pix == 'nv12':
            st.codec_context.colorspace, st.codec_context.color_range = 5, 1
        st.options = {'preset': 'p1', 'bf': '0'}
        f = av.VideoFrame(256, 128, pix)
        f.pts = 0
        for pk in list(st.encode(f)) + list(st.encode()):
            out.mux(pk)
        out.close()
        cc = av.open(path).streams.video[0].codec_context
        assert (cc.colorspace, cc.color_range) == (5, 1), pix


def test_direct_source_encodes_nv12_frames():
    """DirectSource with a capture that hands out NV12 (like ddacap with nv12=True): the encoder
    is opened for nv12 and produces decodable 1080p HEVC."""
    pytest.importorskip('av')
    import threading
    import time
    import directenc

    class _Cap:
        format = 'nv12'
        width, height = 1920, 1080

        def __init__(self):
            self.n = 0

        def grab(self, timeout_ms=50, into=None):
            time.sleep(0.01)
            (y, yl), (uv, uvl) = into
            ctypes.memset(y, 16 + self.n % 200, yl * 1080)
            ctypes.memset(uv, 128, uvl * 540)
            self.n += 1
            return None, time.perf_counter()

        def close(self):
            pass

    class _Src(directenc.DirectSource):
        def _open_capture(self, display):
            return _Cap()
    try:
        src = _Src(0, 100, 20, 1, codec='hevc')
    except Exception as e:  # noqa: BLE001
        pytest.skip('no NVENC: %s' % e)
    assert src.pix == 'nv12'
    stop, aus = threading.Event(), []
    for au, key, t in src.frames(stop):
        aus.append(au)
        if len(aus) >= 20:
            stop.set()
            break
    src.close()
    assert len(aus) == 20 and aus[0].startswith(b'\x00\x00\x00\x01')
