"""Ground-truth screen -> encoded-frame latency, independent of any ffmpeg timestamp.

A small always-on-top strip in the top-left corner of the captured monitor shows the PC clock
(perf_counter ms, 16 bits) as 16 black/white blocks. The sender's exact ffmpeg command grabs and
encodes the screen; a second ffmpeg decodes the stream and crops the strip; this script reads the
clock back out of each decoded frame and compares it with the time now.
    latency = now - clock_in_the_frame
covers: window drawn -> DWM -> Desktop Duplication -> filters -> NVENC -> FLV -> decode of the
strip (the decode adds about 1-2 ms). Same overhead in every mode, so modes compare fairly.

    python scripts/screen_clock_latency.py --display 0 --mode low      (sender --low-latency)
    python scripts/screen_clock_latency.py --display 0 --mode orig     (original capture: cfr, poll 100)
    python scripts/screen_clock_latency.py --display 0 --pacing passthrough --capture-rate 100

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'eyepiece-pc'))
import eyepiece_pc as ep  # noqa: E402

BITS, BLOCK = 16, 16
W, H = BITS * BLOCK, BLOCK

MODES = {'orig': ('cfr', 100, 40), 'low': ('passthrough', 240, 60)}


def now_ms():
    return int(time.perf_counter() * 1000)


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q / 100.0 * len(v)))]


def reader(proc, out, stop):
    n = W * H
    while not stop.is_set():
        buf = proc.stdout.read(n)
        if len(buf) < n:
            break
        t = now_ms()
        row = buf[(H // 2) * W:(H // 2 + 1) * W]
        code = 0
        for i in range(BITS):
            if row[i * BLOCK + BLOCK // 2] > 128:
                code |= 1 << i
        out.append((t - code) & 0xFFFF)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--display', type=int, default=0)
    p.add_argument('--left', type=int, default=0, help='screen x of the captured monitor')
    p.add_argument('--top', type=int, default=0, help='screen y of the captured monitor')
    p.add_argument('--seconds', type=int, default=12)
    p.add_argument('--mode', choices=sorted(MODES), default=None)
    p.add_argument('--pacing', default='passthrough')
    p.add_argument('--capture-rate', type=int, default=240)
    p.add_argument('--mbit', type=int, default=60)
    p.add_argument('--input-extra', default='', help='ffmpeg options put before the grab input')
    p.add_argument('--direct', action='store_true', help='measure eyepiece-pc/directenc.py instead of ffmpeg')
    p.add_argument('--ffmpeg', default='', help='ffmpeg.exe to use for the sender command')
    a = p.parse_args()
    if a.mode:
        a.pacing, a.capture_rate, a.mbit = MODES[a.mode]
    ff = os.environ.get('SHRAMKO_FFMPEG') or 'ffmpeg'
    enc = ep.encoder_command(a.ffmpeg or ff, 'desktop', 100, a.mbit, a.display, 1, container='flv',
                             capture_rate=a.capture_rate, pacing=a.pacing)
    if a.input_extra:
        i = enc.index('-f')
        enc[i:i] = a.input_extra.split()
    dec = [ff, '-hide_banner', '-loglevel', 'error', '-flags', 'low_delay', '-fflags', 'nobuffer',
           '-probesize', '32', '-analyzeduration', '0', '-threads', '1', '-f', 'flv', '-i', 'pipe:0',
           '-vf', 'crop=%d:%d:0:0,format=gray' % (W, H), '-fps_mode', 'passthrough',
           '-f', 'rawvideo', 'pipe:1']

    import tkinter as tk
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    root.geometry('%dx%d+%d+%d' % (W, H, a.left, a.top))
    cv = tk.Canvas(root, width=W, height=H, highlightthickness=0, bg='black')
    cv.pack()
    rects = [cv.create_rectangle(i * BLOCK, 0, (i + 1) * BLOCK, H, width=0, fill='black')
             for i in range(BITS)]
    last = [-1]

    def tick():
        code = now_ms() & 0xFFFF
        if code != last[0]:
            changed = code ^ (last[0] if last[0] >= 0 else ~code)
            for i in range(BITS):
                if changed >> i & 1:
                    cv.itemconfigure(rects[i], fill='white' if code >> i & 1 else 'black')
            last[0] = code
            cv.update_idletasks()
        root.after(1, tick)

    tick()
    root.update()
    time.sleep(0.5)
    lat, stop = [], threading.Event()
    if a.direct:
        import av
        import directenc
        src = directenc.DirectSource(a.display)
        dcc = av.CodecContext.create('h264', 'r')
        dcc.flags |= av.codec.context.Flags.low_delay
        dcc.thread_count = 1

        def feed():
            for au, _key, _t in src.frames(stop):
                for fr in dcc.decode(av.Packet(au)):
                    t = now_ms()
                    y = fr.to_ndarray(format='gray')[H // 2, :W]
                    code = 0
                    for i in range(BITS):
                        if y[i * BLOCK + BLOCK // 2] > 128:
                            code |= 1 << i
                    lat.append((t - code) & 0xFFFF)
        threading.Thread(target=feed, daemon=True).start()
        p_enc = p_dec = None
    else:
        p_enc = subprocess.Popen(enc, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        p_dec = subprocess.Popen(dec, stdin=p_enc.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        p_enc.stdout.close()
    if p_dec:
        threading.Thread(target=reader, args=(p_dec, lat, stop), daemon=True).start()
    t_end = time.time() + a.seconds
    while time.time() < t_end:
        root.update()
        time.sleep(0.001)
    stop.set()
    for pr in (p_enc, p_dec):
        if pr:
            pr.kill()
    root.destroy()
    lat = [x for x in lat[30:] if x < 5000]
    if len(lat) < 20:
        sys.exit('too few frames (%d)' % len(lat))
    if a.direct:
        a.pacing, a.capture_rate = 'DIRECT', 0
    print('pacing %s poll %d: frames %d (%.0f/s)  screen->decoded ms: min %d p50 %d p95 %d p99 %d max %d'
          % (a.pacing, a.capture_rate, len(lat), len(lat) / (a.seconds - 0.3), min(lat), pct(lat, 50),
             pct(lat, 95), pct(lat, 99), max(lat)))
    print('  per second p50:', ' '.join(str(pct(lat[i:i + 90], 50)) for i in range(0, len(lat), 90)))


if __name__ == '__main__':
    main()
