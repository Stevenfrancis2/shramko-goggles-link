"""Unit tests for eyepiece-pc/latency.py (clock sync + per-stage latency).

Run: python -X utf8 -m pytest tests/test_latency.py  (or python -X utf8 tests/test_latency.py)
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'eyepiece-pc'))

import latency as lat


class ClockSyncTest(unittest.TestCase):
    def test_keeps_minimum_rtt_sample(self):
        c = lat.ClockSync()
        true_off = 5_000_000
        # symmetric 1 ms path: exact offset
        c.add(1000, 1000 + 500 + true_off, 2000)
        # slow sample, PING queued behind video for 30 ms one way: biased offset
        c.add(10_000, 10_000 + 30_000 + true_off, 41_000)
        off, rtt = c.best()
        self.assertEqual(rtt, 1000)
        self.assertEqual(off, true_off)

    def test_window_forgets_old_samples(self):
        c = lat.ClockSync(window=2)
        c.add(0, 100, 10)            # best but old
        c.add(100, 400, 300)
        c.add(500, 800, 700)
        self.assertEqual(c.best()[1], 200)

    def test_negative_rtt_ignored(self):
        c = lat.ClockSync()
        c.add(100, 0, 50)
        self.assertEqual(c.best(), (None, None))


class LatencyStatsTest(unittest.TestCase):
    def frame(self, pts, t_recv, t_shown, q=0, dropped=0):
        return dict(pts=pts, t_recv=t_recv, t_shown=t_shown, decode_us=4000, convert_us=0,
                    queue_depth=q, dropped=dropped)

    def test_stage_split(self):
        s = lat.LatencyStats()
        off = 1_000_000_000
        s.on_pong(0, 500 + off, 1000)                  # offset = off exactly
        s.on_sent(pts=20_000, t_out=10_000, t_send=20_000, size=1234, key=True)
        rec = s.on_frame(self.frame(20_000, 23_000 + off, 30_000 + off, q=1))
        self.assertEqual(rec['out_send_us'], 10_000)
        self.assertEqual(rec['transport_us'], 3_000)
        self.assertEqual(rec['recv_shown_us'], 7_000)
        self.assertEqual(rec['total_us'], 20_000)
        self.assertEqual(rec['key'], 1)

    def test_unknown_pts_counted_not_crashing(self):
        s = lat.LatencyStats()
        self.assertIsNone(s.on_frame(self.frame(99, 1, 2)))
        self.assertEqual(s.unmatched, 1)

    def test_no_clock_yet_leaves_cross_clock_stages_empty(self):
        s = lat.LatencyStats()
        s.on_sent(5, 1, 5, 10, False)
        rec = s.on_frame(self.frame(5, 100, 400))
        self.assertIsNone(rec['transport_us'])
        self.assertIsNone(rec['total_us'])
        self.assertEqual(rec['recv_shown_us'], 300)

    def test_summary_percentiles_and_status_line(self):
        s = lat.LatencyStats()
        s.on_pong(0, 0, 0)
        for i in range(1, 101):
            s.on_sent(i * 10_000, i * 10_000, i * 10_000, 100, False)
            s.on_frame(self.frame(i * 10_000, i * 10_000 + 1000, i * 10_000 + i * 100))
        sm = s.summary()
        self.assertEqual(sm['n'], 100)
        self.assertAlmostEqual(sm['total'][0], 5.0)       # p50 of 0.1..10 ms
        self.assertAlmostEqual(sm['total'][2], 9.9)
        self.assertIn('latency ms p50/p95/p99', s.status_line())

    def test_csv(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), 'lat.csv')
        s = lat.LatencyStats(csv_path=path)
        s.on_pong(0, 0, 0)
        s.on_sent(7, 1, 7, 10, True)
        s.on_frame(self.frame(7, 9, 20))
        s.close()
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0].split(','), list(lat.LatencyStats.FIELDS))
        self.assertEqual(len(lines), 2)

    def test_percentile(self):
        self.assertIsNone(lat.percentile([], 50))
        self.assertEqual(lat.percentile([1, 2, 3, 4], 50), 2)
        self.assertEqual(lat.percentile([1, 2, 3, 4], 100), 4)


if __name__ == '__main__':
    unittest.main()
