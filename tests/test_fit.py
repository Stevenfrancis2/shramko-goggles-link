"""Any monitor fits the goggles' 1920x1080 picture: aspect kept, centred, even sizes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
from ddacap import fit_rect  # noqa: E402


def test_16_9_fills():
    assert fit_rect(3840, 2160, 1920, 1080) == (0, 0, 1920, 1080)
    assert fit_rect(2560, 1440, 1920, 1080) == (0, 0, 1920, 1080)


def test_ultrawide_bars_top_bottom():
    l, t, r, b = fit_rect(3440, 1440, 1920, 1080)
    assert (l, r) == (0, 1920) and t > 0 and b - t == 1920 * 1440 // 3440 // 2 * 2 and t + b <= 1080 + 1


def test_16_10_bars_left_right():
    l, t, r, b = fit_rect(1920, 1200, 1920, 1080)
    assert (t, b) == (0, 1080) and l > 0 and r - l == 1728


def _gpu_scale(rgb, kind):
    """Run a ddacap scaler on an image on this PC's graphics card; returns the 1920x1080 RGB result."""
    import ctypes
    import numpy as np
    import ddacap
    from ddacap import _call, _hr, HRESULT, D3D11_TEXTURE2D_DESC, D3D11_MAPPED_SUBRESOURCE
    h, w = rgb.shape[:2]
    bgra = np.dstack([rgb[:, :, 2], rgb[:, :, 1], rgb[:, :, 0], np.full((h, w), 255, np.uint8)]).copy()
    dev, ctx, lv = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_uint()
    _hr(ctypes.windll.d3d11.D3D11CreateDevice(None, 1, None, 0x800, None, 0, 7, ctypes.byref(dev),
                                              ctypes.byref(lv), ctypes.byref(ctx)), 'device')
    init = (ctypes.c_void_p * 3)(bgra.ctypes.data, w * 4, 0)
    tex, stg = ctypes.c_void_p(), ctypes.c_void_p()
    td = D3D11_TEXTURE2D_DESC(w, h, 1, 1, 87, 1, 0, 0, 0x28, 0, 0)
    _hr(_call(dev, 5, HRESULT, ctypes.byref(td), ctypes.byref(init), ctypes.byref(tex)), 'tex')
    sc = ddacap.make_scaler(dev, ctx, w, h, 1920, 1080, kind)
    td2 = D3D11_TEXTURE2D_DESC(1920, 1080, 1, 1, sc.dst_format, 1, 0, 3, 0, 0x20000, 0)
    _hr(_call(dev, 5, HRESULT, ctypes.byref(td2), None, ctypes.byref(stg)), 'staging')
    sc.run(tex)
    _call(ctx, 47, None, stg, sc.dst)
    m = D3D11_MAPPED_SUBRESOURCE()
    _hr(_call(ctx, 14, HRESULT, stg, 0, 1, 0, ctypes.byref(m)), 'map')
    a = np.ctypeslib.as_array(ctypes.cast(m.pData, ctypes.POINTER(ctypes.c_uint8)), shape=(1080, m.RowPitch))
    out = a[:, :1920 * 4].reshape(1080, 1920, 4)[:, :, 2::-1].copy()
    _call(ctx, 15, None, stg, 0)
    sc.close()
    for p in (stg, tex, ctx, dev):
        ddacap._release(p)
    return out, type(sc).__name__


def test_gpu_lanczos_colours_and_bars():
    """The default scaler is the Lanczos shader, keeps colours (BGRA byte order) and draws bars."""
    import os
    import pytest
    np = pytest.importorskip('numpy')
    if os.name != 'nt':
        pytest.skip('Windows only')
    img = np.zeros((1440, 3440, 3), np.uint8)
    img[:, :] = (200, 100, 30)                                   # orange-ish, R != B
    try:
        out, name = _gpu_scale(img, None)
    except OSError as e:
        pytest.skip('no Direct3D 11 device: %s' % e)
    assert name == '_LanczosScaler'
    l, t, r, b = fit_rect(3440, 1440, 1920, 1080)
    centre = out[540, 960].astype(int)
    assert abs(centre - (200, 100, 30)).max() <= 1
    assert out[: t - 1].max() == 0 and out[b + 1:].max() == 0  # black bars top and bottom
