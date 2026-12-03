"""Record the racing monitor losslessly (HEVC lossless on NVENC) as reference footage for encoder
tests: every setting is then scored against exactly what the pilot saw on the monitor.

    python scripts/record_reference.py --seconds 30 --out work/ref.hevc

Writes the stream plus work/ref.times (present time of each frame, ms). Part of Shramko Goggles
Link (AGPL-3.0-or-later).
"""
import argparse
import sys
import time
from fractions import Fraction
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'eyepiece-pc'))
import av  # noqa: E402
import ddacap  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--display', type=int, default=0)
    p.add_argument('--seconds', type=int, default=30)
    p.add_argument('--delay', type=int, default=0, help='seconds to wait before recording')
    p.add_argument('--out', default=str(REPO / 'work' / 'ref.hevc'))
    a = p.parse_args()
    cap = ddacap.DDACapture(a.display)
    cc = av.CodecContext.create('hevc_nvenc', 'w')
    cc.width, cc.height, cc.pix_fmt = cap.width, cap.height, 'bgra'
    cc.time_base, cc.framerate = Fraction(1, 1000), Fraction(100, 1)
    cc.gop_size, cc.max_b_frames = 300, 0
    cc.options = {'preset': 'p1', 'tune': 'lossless', 'profile': 'rext', 'bf': '0'}
    try:
        cc.open()
    except av.error.FFmpegError:
        cc = av.CodecContext.create('hevc_nvenc', 'w')
        cc.width, cc.height, cc.pix_fmt = cap.width, cap.height, 'bgra'
        cc.time_base, cc.framerate = Fraction(1, 1000), Fraction(100, 1)
        cc.gop_size, cc.max_b_frames = 300, 0
        cc.options = {'preset': 'p1', 'tune': 'lossless', 'bf': '0'}
        cc.open()
    if a.delay:
        time.sleep(a.delay)
    out = open(a.out, 'wb')
    times = open(str(Path(a.out).with_suffix('.times')), 'w')
    n, size, t_end = 0, 0, time.perf_counter() + a.seconds
    print('RECORDING %d s' % a.seconds, flush=True)
    while time.perf_counter() < t_end:
        fr = av.VideoFrame(cap.width, cap.height, 'bgra')
        pl = fr.planes[0]
        got = cap.grab(100, into=(pl.buffer_ptr, pl.line_size))
        if not got:
            continue
        fr.pts = int(got[1] * 1000)
        for pkt in cc.encode(fr):
            out.write(bytes(pkt))
            size += pkt.size
        times.write('%.3f\n' % (got[1] * 1000))
        n += 1
    for pkt in cc.encode(None):
        out.write(bytes(pkt))
    out.close()
    times.close()
    cap.close()
    print('DONE: %d frames (%.0f/s), %.0f MB, missed presents %d'
          % (n, n / a.seconds, size / 1e6, cap.stats['missed']), flush=True)


if __name__ == '__main__':
    main()
