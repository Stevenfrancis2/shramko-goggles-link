"""Keyframes on request: the goggles ask (EP_KEYREQ) -> next frame is a keyframe, and the regular
ones are spaced 10 s apart instead of 1 s. Goggles that never ask keep the 1 s keyframes."""
import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
import ep_protocol as ep  # noqa: E402


def test_keyreq_message_parses():
    rd = ep.Reader()
    msgs = list(rd.feed(ep._HDR.pack(ord('E'), ord('P'), ep.EP_KEYREQ, 0, 0)))
    assert msgs == [(ep.EP_KEYREQ, 0, b'')]


def _keys(n_frames, ask_at=()):
    directenc = pytest.importorskip('directenc')
    try:
        src = directenc.PacedTestSource(0, 100, 20, 1, codec='hevc')
    except Exception as e:  # noqa: BLE001
        pytest.skip('no NVENC here: %s' % e)
    keys, stop = [], threading.Event()
    try:
        for i, (au, key, t) in enumerate(src.frames(stop)):
            keys.append(key)
            if i in ask_at:
                src.request_key()
            if len(keys) >= n_frames:
                stop.set()
                break
    finally:
        src.close()
    return [i for i, k in enumerate(keys) if k]


@pytest.mark.skipif(os.name != 'nt', reason='NVENC test source is Windows-only')
def test_regular_keyframes_without_requests():
    assert _keys(130) == [0, 100]


@pytest.mark.skipif(os.name != 'nt', reason='NVENC test source is Windows-only')
def test_requested_keyframe_and_long_period():
    assert _keys(130, ask_at=(5,)) == [0, 6]
