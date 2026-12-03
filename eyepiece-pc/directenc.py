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
    (needs Windows, PyAV with h264_nvenc and numpy). Any monitor size: other than 1920x1080 it
    is scaled on the graphics card (ddacap fit)."""
    try:
        import av
        import numpy  # noqa: F401
        import ddacap
        av.codec.Codec('h264_nvenc', 'w')
    except Exception as e:  # noqa: BLE001
        return 'needs PyAV with NVIDIA encoding (%s)' % e
    try:
        cap = ddacap.DDACapture(display, fit=(WIDTH, HEIGHT))
        cap.close()
    except Exception as e:  # noqa: BLE001
        return 'screen grab failed (%s)' % e
    return ''


class DirectSource:
    def __init__(self, display=0, fps=100, mbit=60, keyframe_s=1, max_fps=None, preset='p1', codec='h264'):
        import av
        self.av = av
        self.cap = self._open_capture(display)
        self.fps = fps
        self.max_fps = max_fps or fps
        self.period = fps * keyframe_s          # regular keyframes while the goggles never ask
        self.period_asked = fps * 10            # once they ask for keyframes: a safety net only
        self.keyreqs = 0
        self._want_key = False
        bitrate = int(mbit * 1_000_000)
        self.codec = codec
        cc = av.CodecContext.create('hevc_nvenc' if codec == 'hevc' else 'h264_nvenc', 'w')
        cc.width, cc.height = WIDTH, HEIGHT
        # nv12: our shader converts on the graphics card (ddacap), ~1 ms less per frame than
        # bgra, where NVENC converts. Same BT.601 limited-range result and stream labels.
        self.pix = getattr(self.cap, 'format', 'bgra')
        cc.pix_fmt = self.pix
        if self.pix == 'nv12':
            cc.colorspace = 5                   # BT.470BG (= BT.601), what NVENC writes for bgra
            cc.color_range = 1                  # limited ("tv")
        cc.time_base = Fraction(1, 1000)        # pts in ms of present time
        cc.framerate = Fraction(fps, 1)
        cc.bit_rate = bitrate
        cc.gop_size = max(self.period, self.period_asked)   # keyframes are forced below
        cc.max_b_frames = 0
        cc.options = {
            # p1: fastest (encode 2.4 ms; p4 measured +1 ms on the goggles).
            # VBR capped at the old CBR rate (same maxrate + VBV): a hard frame is exactly
            # as big as before (same quality in fast motion), an easy one is smaller and crosses
            # the cable sooner (about 0.045 ms per kB). CBR padded every frame to mbit/fps.
            'preset': preset, 'tune': 'ull', 'rc': 'vbr', 'zerolatency': '1', 'delay': '0',
            'profile': 'main' if codec == 'hevc' else 'high', 'level': '5.1', 'maxrate': str(bitrate),
            'bufsize': str(max(bitrate * 2 // fps, 200_000)), 'refs': '1', 'forced-idr': '1',
            'aud': '1', 'bf': '0',
        }
        if codec == 'hevc':
            cc.options = {k: v for k, v in cc.options.items() if k != 'level'}   # hevc_nvenc: auto
        cc.open()
        self.cc = cc
        self.stats = dict(thinned=0, queued_max=0)
        self.timing = []
        boost_process()

    def _open_capture(self, display):
        import ddacap
        return ddacap.DDACapture(display, fit=(WIDTH, HEIGHT), nv12=True)

    def request_key(self):
        """The goggles' decoder waits for a keyframe: make the next frame one (any thread)."""
        self.keyreqs += 1
        self._want_key = True

    def close(self):
        try:
            self.cap.close()
        except Exception:  # noqa: BLE001
            pass

    def _worker(self, q, stop):
        """Grab + encode thread: never waits for the socket. Runs with Windows' multimedia
        scheduling ("Capture" task, high priority) so the game can't push it back."""
        _boost_thread()
        av = self.av
        n = 0
        last_t = None
        tokens = 1.5                           # never faster than the goggles on average
        last_key = -10 ** 9
        try:
            while not stop.is_set():
                if getattr(self.cap, 'format', 'bgra') != self.pix:
                    raise OSError('screen grab format changed (%s)' % self.cap.format)  # new session
                frame = av.VideoFrame(WIDTH, HEIGHT, self.pix)
                if self.pix == 'nv12':
                    p0, p1 = frame.planes[0], frame.planes[1]
                    into = ((p0.buffer_ptr, p0.line_size), (p1.buffer_ptr, p1.line_size))
                else:
                    into = (frame.planes[0].buffer_ptr, frame.planes[0].line_size)
                got = self.cap.grab(timeout_ms=100, into=into)
                if got is None:
                    continue
                t_present = got[1]
                t_got = time.perf_counter()
                # token bucket on the real present times: an uncapped game (140 fps on a 100 Hz
                # monitor) is thinned to max_fps; a 100 Hz picture with jitter passes untouched
                if last_t is not None:
                    tokens = min(1.5, tokens + (t_present - last_t) * self.max_fps)
                last_t = t_present
                if tokens < 1:
                    self.stats['thinned'] += 1
                    continue
                tokens -= 1
                frame.pts = int(t_present * 1000)
                period = self.period_asked if self.keyreqs else self.period
                if self._want_key or n - last_key >= period:
                    self._want_key = False
                    frame.pict_type = av.video.frame.PictureType.I
                    last_key = n
                n += 1
                for pkt in self.cc.encode(frame):
                    q.put((bytes(pkt), bool(pkt.is_keyframe), t_present))
                self.timing.append((t_got - t_present, time.perf_counter() - t_got))
                if len(self.timing) > 2000:
                    del self.timing[:1000]
        except Exception as e:  # noqa: BLE001
            q.put(e)
        finally:
            q.put(None)

    def frames(self, stop=None):
        """Yield (access unit bytes, is_keyframe, present time perf_counter s) until stop."""
        import queue
        import threading
        stop = stop or threading.Event()
        own = threading.Event()
        q = queue.Queue()
        th = threading.Thread(target=self._worker, args=(q, own), daemon=True, name='direct-capture')
        th.start()
        try:
            while not stop.is_set():
                try:
                    item = q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                self.stats['queued_max'] = max(self.stats['queued_max'], q.qsize())
                yield item
        finally:
            own.set()
            th.join(timeout=1)


class _PacedCapture:
    """Stand-in for DDACapture: a moving picture presented at exactly `fps` by the PC clock, like
    a sim capped at 100 fps. For tests (display sync, pacing) without a game on screen."""
    width, height = WIDTH, HEIGHT

    def __init__(self, fps=100):
        import numpy as np
        self.np = np
        self.period = 1.0 / fps
        self.t_next = time.perf_counter() + self.period
        self.n = 0
        self.stats = dict(acquired=0, missed=0, timeouts=0)
        x = np.arange(WIDTH, dtype=np.uint16)
        self.ramp = ((x * 255) // WIDTH).astype(np.uint8)

    def grab(self, timeout_ms=50, into=None):
        import ctypes
        while True:                                   # sleep, then spin the last 1.5 ms
            left = self.t_next - time.perf_counter()
            if left <= 0:
                break
            time.sleep(left - 0.0015) if left > 0.002 else None
        t = self.t_next
        self.t_next += self.period
        if time.perf_counter() - t > 5 * self.period:  # fell far behind: restart the clock
            self.t_next = time.perf_counter() + self.period
        ptr, stride = into
        buf = (ctypes.c_uint8 * (stride * HEIGHT)).from_address(ptr)
        img = self.np.frombuffer(buf, dtype=self.np.uint8).reshape(HEIGHT, stride)[:, :WIDTH * 4]
        img = img.reshape(HEIGHT, WIDTH, 4)
        shift = (self.n * 16) % WIDTH                  # a bar sweeping across, 1600 px/s
        img[:, :, 0] = self.np.roll(self.ramp, shift)
        img[:, :, 1] = 40
        img[:, :, 2] = self.np.roll(self.ramp[::-1], shift)
        img[:, :, 3] = 255
        img[:, max(0, shift - 40):shift, :3] = 255
        self.n += 1
        self.stats['acquired'] += 1
        return img, t

    def close(self):
        pass


class PacedTestSource(DirectSource):
    """DirectSource with the paced test picture instead of the screen."""
    def _open_capture(self, display):
        return _PacedCapture(100)


def _boost_thread():
    """Windows: MMCSS 'Capture' task at high priority + 1 ms timer. Best effort."""
    try:
        import ctypes
        ctypes.windll.winmm.timeBeginPeriod(1)
        idx = ctypes.c_ulong(0)
        h = ctypes.windll.avrt.AvSetMmThreadCharacteristicsW('Capture', ctypes.byref(idx))
        if h:
            ctypes.windll.avrt.AvSetMmThreadPriority(ctypes.c_void_p(h), 2)    # AVRT_PRIORITY_HIGH
        else:
            ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 2)
    except Exception:  # noqa: BLE001
        pass


def boost_process():
    """Windows: above-normal process priority so a busy game doesn't starve the stream."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x8000)
    except Exception:  # noqa: BLE001
        pass
