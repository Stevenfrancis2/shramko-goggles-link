"""Picture check without eyes: send test frames to the goggles and read the decoded picture back.

The receiver in the goggles can write what its hardware decoder produced into a buffer
(/data/local/tmp/fb_shared, option -O fb). This script encodes a test pattern with the chosen
encoder, sends the first frames, waits, pulls that buffer over adb and saves it as PNG. If the
PNG shows the complete test pattern, the goggles decode that encoder's stream correctly.

    python scripts/roundtrip_frame.py libx264 out_dir     (also h264_nvenc, h264_amf, h264_qsv)

The goggles must already be in service mode with the receiver installed (run the launcher once).
The normal stream has to be stopped first; start the launcher again afterwards.
Checked 2026-11-29 on DJI Goggles 3 fw 01.00.1400: h264_nvenc and libx264 (17 slices per frame)
both come back as the full, correct picture.

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'eyepiece-pc'))
sys.path.insert(0, str(REPO / 'orchestrator'))
import deploy_goggles3 as deploy  # noqa: E402
import ep_protocol as ep  # noqa: E402
import eyepiece_pc  # noqa: E402
from annexb import AccessUnitSplitter, is_idr  # noqa: E402
from flvdemux import FlvDemuxer  # noqa: E402

BRIDGE = deploy.BRIDGE_REMOTE
W, H = eyepiece_pc.WIDTH, eyepiece_pc.HEIGHT


def main():
    encoder = sys.argv[1] if len(sys.argv) > 1 else 'libx264'
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else '.').resolve()
    container = sys.argv[3] if len(sys.argv) > 3 else 'h264'      # 'flv' = the FlvDemuxer path
    out_dir.mkdir(parents=True, exist_ok=True)
    ff = eyepiece_pc.find_ffmpeg()
    adb = deploy.Adb(deploy.find_adb())
    if not adb.find_goggles():
        raise SystemExit('goggles not in service mode: run the launcher once first')
    adb.shell('busybox pkill -9 eyepiece_bridge; sleep 1; rm -f /data/local/tmp/eyepiece.lock; '
              'setsid sh -c "exec %s -D hw -O fb -l /data/local/tmp/eyepiece_fb.log" </dev/null >/dev/null 2>&1 &'
              % BRIDGE)
    time.sleep(3)
    adb.forward(deploy.EP_PORT)
    fps = 60
    h264 = out_dir / ('roundtrip-%s.%s' % (encoder, container))
    cmd = eyepiece_pc.encoder_command(ff, 'test', fps, 40, 0, 1, frames=3, encoder=encoder, capture='test',
                                      out=str(h264), container=container)
    cmd = [c for c in cmd if c != '-re']
    cmd.insert(1, '-y')
    subprocess.run(cmd, check=True)
    if container == 'flv':
        aus = [au for au, _key in FlvDemuxer().feed(h264.read_bytes())]
    else:
        sp = AccessUnitSplitter()
        aus = list(sp.feed(h264.read_bytes())) + list(sp.flush())
    first, slices, i = aus[0], 0, 0
    while True:
        j = first.find(b'\x00\x00\x01', i)
        if j < 0:
            break
        slices += (first[j + 3] & 0x1F) in (1, 5)
        i = j + 3
    print('%s/%s: %d access units, %d slice(s) in the first frame' % (encoder, container, len(aus), slices))
    s = socket.create_connection(('127.0.0.1', deploy.EP_PORT), timeout=10)
    s.sendall(ep.stream_msg(W, H, fps))
    for a in aus:
        s.sendall(ep.video_msg(a, int(time.monotonic() * 1e6), is_idr(a)))
        time.sleep(0.5)
    time.sleep(8)                                   # the buffer path is slow with the hardware decoder
    raw = adb.exec_out('cat /data/local/tmp/fb_shared')
    s.close()
    hdr = len(raw) - W * H * 4 * 2
    if hdr < 0:
        raise SystemExit('unexpected buffer size %d' % len(raw))
    for b in (0, 1):
        png = out_dir / ('roundtrip-%s-%s-buf%d.png' % (encoder, container, b))
        subprocess.run([ff, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'bgra',
                        '-video_size', '%dx%d' % (W, H), '-i', 'pipe:0', '-frames:v', '1', str(png)],
                       input=raw[hdr + b * W * H * 4: hdr + (b + 1) * W * H * 4], check=True)
        print('wrote', png)
    print(adb.shell('tail -4 /data/local/tmp/eyepiece_fb.log'))


if __name__ == '__main__':
    main()
