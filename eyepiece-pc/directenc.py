"""Direct capture + encode: Desktop Duplication (ddacap) -> NVENC through PyAV, in this process.

No ffmpeg command line, no pipe, no timer polling: each new monitor picture is encoded the moment
Windows presents it, and the access unit comes back as bytes. Measured on an RTX 5070 Ti:
see docs/LATENCY.md (finding 19).

    src = DirectSource(display=0, fps=100, mbit=60, keyframe_s=1)
    for au, key, t_present in src.frames():   # Annex-B access unit, AUD + SPS/PPS before each IDR
        ...

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
from fractions import Fraction
import time

WIDTH, HEIGHT = 1920, 1080


def available(display=0):
    """'' when this PC can use the direct path on this monitor, else the reason it can't
    (needs Windows, PyAV with h264_nvenc, numpy, and a 1920x1080 monitor)."""
    try:
        import av
        import numpy  # noqa: F401
        import ddacap
        av.codec.Codec('h264_nvenc', 'w')
    except Exception as e:  # noqa: BLE001
        return 'needs PyAV with NVIDIA encoding (%s)' % e
    try:
        cap = ddacap.DDACapture(display)
        size = (cap.width, cap.height)
        cap.close()
    except Exception as e:  # noqa: BLE001
        return 'screen grab failed (%s)' % e
    if size != (WIDTH, HEIGHT):
        return 'monitor is %dx%d, needs 1920x1080' % size
    return ''


class DirectSource:
    def __init__(self, display=0, fps=100, mbit=60, keyframe_s=1, max_fps=None):
        import av
        import ddacap
        self.av = av
        self.cap = ddacap.DDACapture(display)
        if (self.cap.width, self.cap.height) != (WIDTH, HEIGHT):
            raise OSError('direct path needs a 1920x1080 monitor (this one is %dx%d)'
                          % (self.cap.width, self.cap.height))
        self.fps = fps
        self.max_fps = max_fps or fps
        self.period = fps * keyframe_s
        bitrate = int(mbit * 1_000_000)
        cc = av.CodecContext.create('h264_nvenc', 'w')
        cc.width, cc.height = WIDTH, HEIGHT
        cc.pix_fmt = 'bgra'                     # NVENC converts to YUV on the graphics card
        cc.time_base = Fraction(1, 1000)        # pts in ms of present time
        cc.framerate = Fraction(fps, 1)
        cc.bit_rate = bitrate
        cc.gop_size = self.period
        cc.max_b_frames = 0
        cc.options = {
            'preset': 'p1', 'tune': 'ull', 'rc': 'cbr', 'zerolatency': '1', 'delay': '0',
            'profile': 'high', 'level': '5.1', 'maxrate': str(bitrate),
            'bufsize': str(max(bitrate * 2 // fps, 200_000)), 'refs': '1', 'forced-idr': '1',
            'aud': '1', 'bf': '0',
        }
        cc.open()
        self.cc = cc

    def close(self):
        try:
            self.cap.close()
        except Exception:  # noqa: BLE001
            pass

    def frames(self, stop=None):
        """Yield (access unit bytes, is_keyframe, present time perf_counter s) forever."""
        av = self.av
        n = 0
        last_t = None
        tokens = 1.5                           # never faster than the goggles on average
        last_key = -10 ** 9
        while not (stop and stop.is_set()):
            frame = av.VideoFrame(WIDTH, HEIGHT, 'bgra')
            plane = frame.planes[0]
            got = self.cap.grab(timeout_ms=100, into=(plane.buffer_ptr, plane.line_size))
            if got is None:
                continue
            t_present = got[1]
            # token bucket on the real present times: an uncapped game (140 fps on a 100 Hz
            # monitor) is thinned to max_fps; a 100 Hz picture with jitter passes untouched
            if last_t is not None:
                tokens = min(1.5, tokens + (t_present - last_t) * self.max_fps)
            last_t = t_present
            if tokens < 1:
                continue
            tokens -= 1
            frame.pts = int(t_present * 1000)
            if n - last_key >= self.period:
                frame.pict_type = av.video.frame.PictureType.I
                last_key = n
            n += 1
            for pkt in self.cc.encode(frame):
                yield bytes(pkt), bool(pkt.is_keyframe), t_present
