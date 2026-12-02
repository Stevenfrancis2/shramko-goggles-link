"""Measure what happens on the goggles AFTER decoding: restart the bridge with display metrics (-M)
and a display-timestamp mode, stream for N seconds, then read the bridge's push->latch report.

    python scripts/display_latency.py --ts keep --seconds 30 -- --display=1
    python scripts/display_latency.py --ts now  --seconds 30 -- --display=1 --low-latency

push->latch = time from handing a decoded frame to the display until the refresh that shows it.
Together with the sender's latency log (ffmpeg out -> shown) this covers everything from the
encoder to the goggles' panel. Root stays temporary; nothing is written outside /data/local/tmp.

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'orchestrator'))
import deploy_goggles3 as deploy  # noqa: E402

LOG = '/data/local/tmp/eyepiece.log'


def restart_bridge(adb, ts, extra):
    adb.shell('busybox pkill -9 eyepiece_bridge; sleep 1; rm -f /data/local/tmp/eyepiece.lock %s; '
              'setsid sh -c "%s" </dev/null >/dev/null 2>&1 &'
              % (LOG, deploy.bridge_command(('-M ' + extra).strip(), ts)))
    time.sleep(3)
    adb.forward(deploy.EP_PORT)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--ts', choices=('keep', 'zero', 'now'), default='keep')
    p.add_argument('--seconds', type=int, default=30)
    p.add_argument('--bridge-args', default='', help='extra bridge flags, e.g. "-F 4"')
    p.add_argument('--name', default='disp')
    p.add_argument('sender', nargs='*')
    a = p.parse_args()
    adb = deploy.Adb(deploy.find_adb())
    restart_bridge(adb, a.ts, a.bridge_args)
    csv = REPO / 'work' / ('%s.csv' % a.name)
    cmd = [sys.executable, '-X', 'utf8', str(REPO / 'eyepiece-pc' / 'eyepiece_pc.py'), '--quiet',
           '--frames', str(a.seconds * 100), '--latency-log', str(csv)] + a.sender
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        proc.wait(timeout=a.seconds + 40)
    except subprocess.TimeoutExpired:
        proc.kill()
    log = adb.shell('grep -a "dispout" %s | tail -12; echo; grep -a "hwdec:" %s | tail -3' % (LOG, LOG))
    print('== ts=%s bridge=%r sender=%s' % (a.ts, a.bridge_args, ' '.join(a.sender)))
    print(log.strip())
    r = subprocess.run([sys.executable, str(REPO / 'scripts' / 'latency_report.py'), str(csv)],
                       capture_output=True, text=True)
    print('\n'.join(r.stdout.splitlines()[:6]))


if __name__ == '__main__':
    main()
