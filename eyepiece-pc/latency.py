"""Latency telemetry for eyepiece-pc: PC <-> goggles clock sync and per-stage timings.

The goggles answer every EP_PING with EP_PONG (t_pc_us echoed, t_dev_us = goggles
CLOCK_MONOTONIC) and report every displayed frame with EP_FRAME (pts echoed, t_recv,
t_shown, decode_us, convert_us, queue_depth, dropped). With the clock offset
(goggles clock - PC clock) estimated NTP-style from the minimum-RTT ping, every frame
splits into:

    out   -> send   time the access unit waited on the PC after ffmpeg wrote its first byte
                    (includes the one-frame hold of the raw Annex-B splitter)
    send  -> recv   transport: socket, adb forward, USB, bridge read (goggles t_recv)
    recv  -> shown  queue + hardware decode + publish (both goggles clock, exact)
    total           send -> shown, plus out -> send

The goggles' t_shown is when the frame was handed to the display, not when photons
leave the panel; the scanout/latch on top is what the camera test (--latency-test) adds.

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import collections
import math
import threading
import time


def now_us():
    """PC clock for all latency stamps: QueryPerformanceCounter on Windows, 1 us steps."""
    return time.perf_counter_ns() // 1000


def percentile(sorted_vals, q):
    """Nearest-rank percentile of an already sorted list (q in 0..100)."""
    if not sorted_vals:
        return None
    k = max(0, min(len(sorted_vals) - 1, math.ceil(q / 100.0 * len(sorted_vals)) - 1))
    return sorted_vals[k]


class ClockSync:
    """Goggles-minus-PC clock offset from ping/pong, keeping the minimum-RTT sample.

    The PING rides the same TCP stream as the video, so most samples are delayed by
    the access units queued ahead of it; the one with the smallest round trip is the
    least delayed, and its midpoint is the best estimate. Only the last `window`
    samples count, so slow drift between the two clocks is followed.
    """

    def __init__(self, window=20):
        self.samples = collections.deque(maxlen=window)   # (rtt_us, offset_us)
        self.lock = threading.Lock()

    def add(self, t_pc_sent, t_dev, t_pc_recv):
        rtt = t_pc_recv - t_pc_sent
        if rtt < 0:
            return
        offset = t_dev - (t_pc_sent + t_pc_recv) // 2
        with self.lock:
            self.samples.append((rtt, offset))

    def best(self):
        """(offset_us, rtt_us) of the minimum-RTT sample, or (None, None)."""
        with self.lock:
            if not self.samples:
                return None, None
            rtt, off = min(self.samples)
            return off, rtt


class LatencyStats:
    """Per-frame latency records and the rolling summary printed in the status line."""

    FIELDS = ('pts', 'out_send_us', 'transport_us', 'recv_shown_us', 'decode_us', 'convert_us',
              'total_us', 'queue_depth', 'dropped', 'size', 'key')

    def __init__(self, window=1000, csv_path=None):
        self.clock = ClockSync()
        self.pending = {}                    # pts -> (t_out, t_send, size, key)
        self.recent = collections.deque(maxlen=window)
        self.lock = threading.Lock()
        self.dropped = 0
        self.max_queue = 0
        self.unmatched = 0
        self.csv = None
        if csv_path:
            self.csv = open(csv_path, 'w', encoding='utf-8', newline='')
            self.csv.write(','.join(self.FIELDS) + '\n')

    def close(self):
        if self.csv:
            self.csv.close()
            self.csv = None

    def on_sent(self, pts, t_out, t_send, size, key):
        with self.lock:
            self.pending[pts] = (t_out, t_send, size, key)
            if len(self.pending) > 4096:      # frames the goggles never reported (dropped)
                for k in sorted(self.pending)[:2048]:
                    del self.pending[k]

    def on_pong(self, t_pc_sent, t_dev, t_pc_recv=None):
        self.clock.add(t_pc_sent, t_dev, now_us() if t_pc_recv is None else t_pc_recv)

    def on_frame(self, fr):
        """fr = ep_protocol.parse_frame(...). Returns the record dict, or None."""
        with self.lock:
            sent = self.pending.pop(fr['pts'], None)
        self.dropped = fr['dropped']
        self.max_queue = max(self.max_queue, fr['queue_depth'])
        if sent is None:
            self.unmatched += 1
            return None
        t_out, t_send, size, key = sent
        off, _ = self.clock.best()
        rec = dict(pts=fr['pts'], out_send_us=t_send - t_out,
                   recv_shown_us=(fr['t_shown'] - fr['t_recv']) if fr['t_recv'] else None,
                   decode_us=fr['decode_us'], convert_us=fr['convert_us'],
                   queue_depth=fr['queue_depth'], dropped=fr['dropped'], size=size, key=int(bool(key)),
                   transport_us=None, total_us=None)
        if off is not None and fr['t_recv']:
            rec['transport_us'] = fr['t_recv'] - off - t_send
        if off is not None and fr['t_shown']:
            rec['total_us'] = fr['t_shown'] - off - t_out
        with self.lock:
            self.recent.append(rec)
        if self.csv:
            self.csv.write(','.join('' if rec[f] is None else str(rec[f]) for f in self.FIELDS) + '\n')
        return rec

    def summary(self):
        """Dict of p50/p95/p99 per stage (ms) over the recent window."""
        with self.lock:
            recs = list(self.recent)
        out = dict(n=len(recs), dropped=self.dropped, max_queue=self.max_queue)
        off, rtt = self.clock.best()
        out['rtt_ms'] = None if rtt is None else rtt / 1000.0
        for f in ('out_send_us', 'transport_us', 'recv_shown_us', 'total_us'):
            vals = sorted(r[f] for r in recs if r[f] is not None)
            out[f[:-3]] = tuple(None if v is None else v / 1000.0
                                for v in (percentile(vals, 50), percentile(vals, 95), percentile(vals, 99)))
        q = sorted(r['queue_depth'] for r in recs)
        out['queue_p99'] = percentile(q, 99)
        return out

    def status_line(self):
        s = self.summary()
        if not s['n']:
            return 'latency: waiting for frame reports'

        def trio(t):
            return '/'.join('-' if v is None else '%.1f' % v for v in t)
        return ('latency ms p50/p95/p99: total %s | out>send %s | net %s | recv>shown %s | '
                'q99 %s max %d | rtt %s'
                % (trio(s['total']), trio(s['out_send']), trio(s['transport']), trio(s['recv_shown']),
                   s['queue_p99'], s['max_queue'],
                   '-' if s['rtt_ms'] is None else '%.1f' % s['rtt_ms']))
