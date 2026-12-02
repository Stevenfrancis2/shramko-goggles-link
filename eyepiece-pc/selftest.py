"""Loopback self-test for eyepiece-pc, no goggles needed.

Starts a fake Eyepiece receiver on 127.0.0.1, runs the real sender against
it, checks the protocol (STREAM first, then VIDEO with keyframe flags that
match IDRs), writes the received Annex-B stream to a file and decodes it with
ffmpeg/ffprobe to prove it is a valid 1920x1080 H.264 stream.

    python selftest.py                 # synthetic pattern, 300 frames
    python selftest.py --source desktop
"""
import argparse
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ep_protocol as ep  # noqa: E402
from annexb import is_idr  # noqa: E402
import eyepiece_pc  # noqa: E402


class FakeReceiver(threading.Thread):
    def __init__(self, out_path):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.out_path = out_path
        self.result = dict(first_type=None, stream=None, video=0, keys=0, key_mismatch=0, bytes=0, pings=0)

    def run(self):
        conn, _ = self.srv.accept()
        rd = ep.Reader()
        with open(self.out_path, 'wb') as out:
            # send an INFO like the real bridge does
            info = ep._INFO.pack(ep.EP_VERSION, 1920, 1080, 2, 0, 0)
            conn.sendall(ep.header(ep.EP_INFO, len(info)) + info)
            while True:
                try:
                    data = conn.recv(1 << 20)
                except OSError:
                    break           # sender closed at end of run; expected
                if not data:
                    break
                for mtype, flags, payload in rd.feed(data):
                    if self.result['first_type'] is None:
                        self.result['first_type'] = mtype
                    if mtype == ep.EP_STREAM:
                        w, h, codec, fps, _ = ep._STREAM.unpack(payload)
                        self.result['stream'] = dict(w=w, h=h, codec=codec, fps=fps)
                    elif mtype == ep.EP_PING:
                        self.result['pings'] += 1
                        pong = payload[:8] + ep.struct.pack('<Q', time.monotonic_ns() // 1000)
                        conn.sendall(ep.header(ep.EP_PONG, len(pong)) + pong)
                    elif mtype == ep.EP_VIDEO:
                        au = payload[ep._VIDEO.size:]
                        key = bool(flags & ep.EP_FLAG_KEY)
                        self.result['video'] += 1
                        self.result['keys'] += key
                        self.result['key_mismatch'] += key != is_idr(au)
                        self.result['bytes'] += len(au)
                        out.write(au)
                        # acknowledge display like the bridge (ep_frame_t, pts echoed)
                        pts = ep._VIDEO.unpack_from(payload)[0]
                        t = time.monotonic_ns() // 1000
                        fr = ep._FRAME.pack(pts, t, t + 3000, 3000, 0, 0, 0)
                        try:
                            conn.sendall(ep.header(ep.EP_FRAME, len(fr)) + fr)
                        except OSError:
                            pass
        conn.close()


def probe(ffmpeg, path):
    ffprobe = str(Path(ffmpeg).with_name('ffprobe.exe' if sys.platform == 'win32' else 'ffprobe'))
    if not Path(ffprobe).is_file():
        import shutil
        ffprobe = shutil.which('ffprobe') or ffprobe
    if Path(ffprobe).is_file():
        r = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'v:0', '-count_frames',
                            '-show_entries', 'stream=codec_name,profile,width,height,refs,has_b_frames,nb_read_frames',
                            '-of', 'json', str(path)], capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)['streams'][0]
    # fallback: decode with ffmpeg and count frames
    r = subprocess.run([ffmpeg, '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                       capture_output=True, text=True)
    return dict(decode_returncode=r.returncode, decode_errors=r.stderr.strip()[-500:])


def _latency_rows(path):
    """Frames in the latency CSV that have a send->shown total (needs a pong)."""
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except OSError:
        return 0
    i = lines[0].split(',').index('total_us')
    return sum(1 for ln in lines[1:] if ln.split(',')[i])


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--source', default='test', choices=('test', 'desktop'))
    p.add_argument('--frames', type=int, default=300)
    p.add_argument('--fps', type=int, default=100)
    p.add_argument('--encoder', default=None, help='force one encoder (e.g. h264_videotoolbox, libx264)')
    p.add_argument('--capture', default=None, help='force one screen grabber (e.g. avfoundation)')
    p.add_argument('--container', default='h264', choices=('h264', 'flv'))
    a = p.parse_args()
    out = HERE.parent / 'work' / 'selftest.h264'
    out.parent.mkdir(parents=True, exist_ok=True)
    lat_csv = out.with_name('selftest-latency.csv')
    rx = FakeReceiver(out)
    rx.start()
    stats = eyepiece_pc.run(argparse.Namespace(
        host='127.0.0.1', port=rx.port, source=a.source, display=0, fps=a.fps, mbit=40,
        keyframe_seconds=1, frames=a.frames, headtrack=False, opentrack_port=0,
        ffmpeg=None, quiet=True, encoder=a.encoder, capture=a.capture,
        blind_seconds=10.0, on_stats=lambda *_: None, on_goggles_log=None, latency_log=str(lat_csv), container=a.container,
        on_picture=lambda *_: None))
    rx.join(timeout=10)
    r = rx.result
    pr = probe(eyepiece_pc.find_ffmpeg(), out)
    checks = {
        'STREAM sent first': r['first_type'] == ep.EP_STREAM,
        'STREAM is 1920x1080 h264': r['stream'] == dict(w=1920, h=1080, codec=0, fps=a.fps),
        'all frames arrived': r['video'] == stats['sent'] and r['video'] >= a.frames * 0.95,
        'keyframes present': r['keys'] >= 1,
        'keyframe flag == IDR': r['key_mismatch'] == 0,
        'decodes as 1920x1080': pr.get('width') == 1920 and pr.get('height') == 1080,
        'no B-frames': str(pr.get('has_b_frames', '0')) == '0',
        'latency telemetry (pings + per-frame rows)': r['pings'] >= 1 and _latency_rows(lat_csv) >= a.frames * 0.9,
    }
    print(json.dumps(dict(receiver=r, probe=pr), indent=1))
    for k, v in checks.items():
        print(('PASS ' if v else 'FAIL ') + k)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == '__main__':
    main()
