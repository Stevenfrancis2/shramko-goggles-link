"""A screen-grab/encoder error must restart the capture, not count as 'goggles lost' (which
reinstalls the receiver); a dead connection must still count as lost."""
import socket
import sys
import threading
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
import eyepiece_pc  # noqa: E402
import directenc  # noqa: E402


def _server():
    srv = socket.socket()
    srv.bind(('127.0.0.1', 0))
    srv.listen(1)
    got = {}

    def accept():
        c, _ = srv.accept()
        got['c'] = c
        try:
            while c.recv(65536):
                pass
        except OSError:
            pass
    threading.Thread(target=accept, daemon=True).start()
    return srv, got


def _args(port):
    return types.SimpleNamespace(host='127.0.0.1', port=port, headtrack=False, opentrack_port=0,
                                 on_goggles_log=None, latency_log=None, source='desktop', display=0,
                                 mbit=0, keyframe_seconds=1, codec='hevc', frames=0, blind_seconds=99,
                                 on_picture=lambda *a: None, on_stats=lambda *a: None)


class _FailingSource:
    def __init__(self, *a, **k):
        pass

    def request_key(self):
        pass

    def frames(self, stop):
        yield b'\x00\x00\x00\x01\x46\x01', True, 0.0
        raise OSError('AcquireNextFrame failed: 0x887A0001')

    def close(self):
        pass


def test_capture_error_is_not_goggles_lost(monkeypatch):
    srv, _ = _server()
    monkeypatch.setattr(directenc, 'DirectSource', _FailingSource)
    r = eyepiece_pc.session(_args(srv.getsockname()[1]), None, 'direct', 'h264_nvenc', 100)
    assert r['reason'] == 'ended' and 'capture' in r['err']
    srv.close()


def test_dead_connection_is_lost(monkeypatch):
    srv, got = _server()

    class _Src(_FailingSource):
        def frames(self, stop):
            import time
            for _ in range(200):
                if 'c' in got:
                    got['c'].close()                 # the goggles go away
                time.sleep(0.01)
                yield b'\x00' * 200000, False, 0.0
    monkeypatch.setattr(directenc, 'DirectSource', _Src)
    r = eyepiece_pc.session(_args(srv.getsockname()[1]), None, 'direct', 'h264_nvenc', 100)
    assert r['reason'] == 'lost'
    srv.close()
