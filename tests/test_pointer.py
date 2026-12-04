"""The mouse pointer is drawn into the goggles picture (Windows hands it over apart from the
screen image), at the right place on both paths, and Windows' three pointer formats convert."""
import ctypes
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
import ddacap  # noqa: E402

from test_nv12 import _device, _texture  # noqa: E402


def test_monochrome_shape():
    w, h, pitch = 8, 2, 1
    and_m = bytes([0b11110000, 0b00001111])          # 1 = keep screen
    xor_m = bytes([0b11001100, 0b00110011])
    out = ddacap.pointer_to_bgra(1, w, h * 2, pitch, and_m + xor_m)
    assert out.shape == (2, 8, 4)
    assert tuple(out[0, 0]) == (0, 0, 0, 255)          # and 1 xor 1: invert -> black
    assert out[0, 2, 3] == 0                           # and 1 xor 0: transparent
    assert tuple(out[0, 4]) == (255, 255, 255, 255)    # and 0 xor 1: white
    assert tuple(out[0, 6]) == (0, 0, 0, 255)          # and 0 xor 0: black


def test_colour_and_masked_shape():
    px = np.array([[[10, 20, 30, 128], [0, 0, 0, 0]]], np.uint8)
    out = ddacap.pointer_to_bgra(2, 2, 1, 8, px.tobytes())
    assert tuple(out[0, 0]) == (10, 20, 30, 128)
    m = np.array([[[10, 20, 30, 0], [0, 0, 0, 255], [255, 255, 255, 255]]], np.uint8)
    out = ddacap.pointer_to_bgra(4, 3, 1, 12, m.tobytes())
    assert tuple(out[0, 0]) == (10, 20, 30, 255)
    assert out[0, 1, 3] == 0
    assert tuple(out[0, 2]) == (0, 0, 0, 255)


@pytest.mark.skipif(os.name != 'nt', reason='Direct3D 11 is Windows-only')
@pytest.mark.parametrize('scaled', [False, True])
def test_pointer_drawn_on_gpu(scaled):
    dev, ctx = _device()
    w, h = (3840, 2160) if scaled else (1920, 1080)
    tex, keep = _texture(dev, (0, 0, 0), w, h)
    sc = ddacap.make_scaler(dev, ctx, w, h, 1920, 1080, 'lanczos3') if scaled else None
    nv = ddacap._NV12(dev, ctx, 1920, 1080, sc.dst if sc else None)
    if sc:
        nv.set_mapping(0, 0, 2.0, 2.0)
    shape = np.zeros((32, 32, 4), np.uint8)
    shape[:, :] = (255, 255, 255, 255)                 # white 32x32 square
    nv.set_shape(shape)
    nv.set_pointer(1000, 600, True, (32, 32))           # monitor pixels
    if sc:
        sc.run(tex)
    y = np.zeros((1080, 1920), np.uint8)
    uv = np.zeros((540, 1920), np.uint8)
    into = ((y.ctypes.data, 1920), (uv.ctypes.data, 1920))
    nv.run(None if sc else tex)
    nv.read(into)
    s = 2 if scaled else 1
    x0, y0 = 1000 // s, 600 // s
    assert y[y0 + 4, x0 + 4] >= 230                    # pointer there
    assert y[y0 - 4, x0 - 4] <= 20                     # screen around it unchanged
    assert y[y0 + 32 // s + 4, x0 + 4] <= 20
    nv.set_pointer(200, 100, True)                     # move only: no new screen copy
    nv.run(None, fresh=False)
    nv.read(into)
    assert y[100 // s + 4, 200 // s + 4] >= 230 and y[y0 + 4, x0 + 4] <= 20
    nv.set_pointer(200, 100, False)                    # hidden
    nv.run(None, fresh=False)
    nv.read(into)
    assert y[100 // s + 4, 200 // s + 4] <= 20
    nv.close()
    if sc:
        sc.close()
