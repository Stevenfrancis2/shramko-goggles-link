"""Absolute capture -> encoder-output latency on the PC (the one stage the sender's log can't see).

ddagrab stamps each picture with the time Windows presented it (QPC based); with -copyts that
stamp survives into the FLV tag timestamp (ms). Python's perf_counter is QPC too, so
    now_when_ffmpeg_writes_the_tag - tag_timestamp
is the time from the screen picture to ffmpeg handing the encoded frame out.

    python scripts/capture_latency.py --display 0 --seconds 15 [--pacing passthrough|cfr] [--extra "-x y"]

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'eyepiece-pc'))
import eyepiece_pc as ep  # noqa: E402


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q / 100.0 * len(v)))]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--display', type=int, default=0)
    p.add_argument('--seconds', type=int, default=15)
    p.add_argument('--pacing', default='passthrough')
    p.add_argument('--capture-rate', type=int, default=240)
    p.add_argument('--mbit', type=int, default=60)
    p.add_argument('--extra', default='', help='extra ffmpeg args inserted before the output')
    p.add_argument('--input-extra', default='', help='extra ffmpeg args inserted before -i')
    a = p.parse_args()
    ff = os.environ.get('SHRAMKO_FFMPEG') or 'ffmpeg'
    cmd = ep.encoder_command(ff, 'desktop', 100, a.mbit, a.display, 1, container='flv',
                             capture_rate=a.capture_rate, pacing=a.pacing)
    cmd.insert(1, '-copyts')
    if a.input_extra:
        i = cmd.index('-f')
        cmd[i:i] = a.input_extra.split()
    if a.extra:
        i = len(cmd) - 4
        cmd[i:i] = a.extra.split()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    f = proc.stdout
    f.read(13)                                   # FLV header + first PreviousTagSize
    lat, t_end = [], time.perf_counter() + a.seconds
    first_ts = None
    while time.perf_counter() < t_end:
        h = f.read(11)
        if len(h) < 11:
            break
        now_ms = time.perf_counter() * 1000.0
        size = int.from_bytes(h[1:4], 'big')
        ts = int.from_bytes(h[4:7], 'big') | (h[7] << 24)
        f.read(size + 4)
        if h[0] != 9:
            continue
        if first_ts is None:
            first_ts = ts
        lat.append(now_ms - ts)
    proc.kill()
    if len(lat) < 20:
        sys.exit('too few frames (%d); is the screen moving?' % len(lat))
    lat = lat[10:]
    print('frames %d (%.1f/s)  first tag ts %d ms, perf_counter %.0f ms'
          % (len(lat), len(lat) / a.seconds, first_ts, time.perf_counter() * 1000))
    print('capture->ffmpeg out ms: min %.1f p50 %.1f p95 %.1f p99 %.1f max %.1f'
          % (min(lat), pct(lat, 50), pct(lat, 95), pct(lat, 99), max(lat)))
    base = min(lat)
    print('lat-min per second:', ' '.join('%.0f' % (pct(lat[i:i + 100], 50) - base) for i in range(0, len(lat), 100)))
    print('drift over the run (last 50 p50 - first 50 p50): %.1f ms'
          % (pct(lat[-50:], 50) - pct(lat[:50], 50)))


if __name__ == '__main__':
    main()
