"""Summarise a --latency-log CSV: p50/p95/p99 per stage, frame pacing and drops.

    python scripts/latency_report.py work/baseline-desktop.csv [--skip-seconds 5] [--md]

Stages (milliseconds):
  out>send    ffmpeg wrote the first byte of the access unit -> sent on the socket
  net         sent -> fully received by the goggles' bridge (adb forward + USB)
  recv>shown  received -> decoded and handed to the display (goggles clock)
  total       out>send + net + recv>shown
Pacing ("frame gap"): PC send-time interval between consecutive frames the goggles
displayed. A steady 100 fps is 10.0 ms with a small p99; a frame the goggles dropped
shows up as a 20 ms gap.

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import argparse
import csv
import math
import sys


def pct(vals, q):
    if not vals:
        return float('nan')
    vals = sorted(vals)
    return vals[max(0, min(len(vals) - 1, math.ceil(q / 100.0 * len(vals)) - 1))]


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('csv')
    p.add_argument('--skip-seconds', type=float, default=5.0, help='ignore the start (encoder warm-up)')
    p.add_argument('--md', action='store_true', help='print one Markdown table row')
    a = p.parse_args(argv)
    with open(a.csv, encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    if not rows:
        sys.exit('no rows')
    t0 = int(rows[0]['pts'])
    rows = [r for r in rows if int(r['pts']) - t0 >= a.skip_seconds * 1e6]

    def col(name):
        return [int(r[name]) / 1000.0 for r in rows if r[name] not in ('', None)]

    stages = [('out>send', col('out_send_us')), ('net', col('transport_us')),
              ('recv>shown', col('recv_shown_us')), ('total', col('total_us'))]
    pts = [int(r['pts']) for r in rows]
    gaps = [(b - a_) / 1000.0 for a_, b in zip(pts, pts[1:])]
    seconds = (pts[-1] - pts[0]) / 1e6 if len(pts) > 1 else 0
    dropped = int(rows[-1]['dropped']) - int(rows[0]['dropped']) if rows else 0
    late = sum(1 for g in gaps if g > 15.0)
    qmax = max(int(r['queue_depth']) for r in rows)
    sizes = [int(r['size']) for r in rows]
    keys = [int(r['size']) for r in rows if r['key'] == '1']

    if a.md:
        cells = ['%.1f / %.1f / %.1f' % (pct(v, 50), pct(v, 95), pct(v, 99)) for _, v in stages]
        print('| %s | %.1f fps | %d | %d | %d | %s |'
              % (' | '.join(cells), len(rows) / seconds if seconds else 0, dropped, late, qmax,
                 '%.1f / %.1f' % (pct(gaps, 50), pct(gaps, 99))))
        return
    print('%s: %d frames shown over %.1f s (%.1f fps), goggles drops %d, gaps >15 ms %d, max queue %d'
          % (a.csv, len(rows), seconds, len(rows) / seconds if seconds else 0, dropped, late, qmax))
    print('%-11s %8s %8s %8s %8s %8s' % ('ms', 'min', 'p50', 'p95', 'p99', 'max'))
    for name, v in stages:
        if v:
            print('%-11s %8.2f %8.2f %8.2f %8.2f %8.2f' % (name, min(v), pct(v, 50), pct(v, 95), pct(v, 99), max(v)))
    print('%-11s %8.2f %8.2f %8.2f %8.2f %8.2f' % ('frame gap', min(gaps), pct(gaps, 50), pct(gaps, 95),
                                                  pct(gaps, 99), max(gaps)))
    print('AU size: mean %.0f kB, IDR mean %.0f kB (%d IDRs)'
          % (sum(sizes) / len(sizes) / 1000, (sum(keys) / len(keys) / 1000) if keys else 0, len(keys)))


if __name__ == '__main__':
    main()
