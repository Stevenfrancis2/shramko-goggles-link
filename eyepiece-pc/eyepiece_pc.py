"""eyepiece-pc: stream the Windows desktop into DJI Goggles 3 (Eyepiece receiver).

Screen capture -> H.264 1080p -> Annex-B access units -> Eyepiece protocol over TCP
(adb-forwarded to the goggles). Head pose coming back is forwarded to opentrack (UDP 4242).

It works on any PC, not only on the one it was written on:
  - the encoder is picked by trying them for real: NVIDIA (h264_nvenc), AMD (h264_amf),
    Intel (h264_qsv), then software x264 which needs no particular graphics card;
  - the screen grabber is picked the same way: Desktop Duplication (ddagrab), then GDI;
  - a choice only counts once the goggles report frames on their display; if they do not,
    the next encoder is tried;
  - when the capture stops (resolution change, a game taking the screen, the lock screen)
    the stream is started again instead of ending.

Usage:
    python eyepiece_pc.py                      # desktop -> 127.0.0.1:42420
    python eyepiece_pc.py --source test        # synthetic moving pattern
    python eyepiece_pc.py --encoder libx264 --capture gdigrab

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import argparse
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'orchestrator'))
import ep_protocol as ep  # noqa: E402
import latency as lat  # noqa: E402
from annexb import AccessUnitSplitter, is_idr  # noqa: E402
from flvdemux import FlvDemuxer  # noqa: E402
from _paths import bundled_exe  # noqa: E402

WIDTH, HEIGHT = 1920, 1080
IS_MAC = sys.platform == 'darwin'
ALL_ENCODERS = ['h264_nvenc', 'h264_amf', 'h264_qsv', 'h264_videotoolbox', 'libx264']
ALL_CAPTURES = ['ddagrab', 'gdigrab', 'avfoundation', 'direct']
# macOS: Apple's hardware encoder (VideoToolbox) first, then the processor. Screen via AVFoundation.
ENCODERS = ['h264_videotoolbox', 'libx264'] if IS_MAC else ['h264_nvenc', 'h264_amf', 'h264_qsv', 'libx264']
ENCODER_NAMES = {'h264_nvenc': 'NVIDIA', 'h264_amf': 'AMD', 'h264_qsv': 'Intel',
                 'h264_videotoolbox': 'Apple VideoToolbox', 'libx264': 'processor (x264)'}
CAPTURES = ['avfoundation'] if IS_MAC else ['ddagrab', 'gdigrab']
SOFTWARE_FPS = 60          # x264 on the processor: 60 frames per second is what most PCs keep up with
FFMPEG_CANDIDATES = [
    bundled_exe('ffmpeg.exe'),        # frozen build: ffmpeg.exe next to the app; None in dev
    os.environ.get('SHRAMKO_FFMPEG', ''),
    r'C:\Program Files\Shutter Encoder\Library\ffmpeg.exe',
    r'C:\ffmpeg\bin\ffmpeg.exe',
    '/opt/homebrew/bin/ffmpeg',       # macOS, Homebrew on Apple Silicon
    '/usr/local/bin/ffmpeg',          # macOS, Homebrew on Intel
]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class StreamError(RuntimeError):
    """The stream could not be started with any encoder / grabber."""


class GogglesLost(RuntimeError):
    """The connection to the goggles ended (unplugged, switched off)."""


def find_ffmpeg(explicit=None):
    for c in [explicit] + FFMPEG_CANDIDATES:
        if c and Path(c).is_file() and Path(c).stat().st_size > 0:
            return str(Path(c))
    w = shutil.which('ffmpeg')
    if w and Path(w).stat().st_size > 0:
        return w
    raise SystemExit('ffmpeg not found; set SHRAMKO_FFMPEG')


def _encoder_args(encoder, fps, mbit, keyframe_s):
    """Encoder settings the goggles' hardware decoder accepts.

    1 reference frame, no B-frames, real IDRs on a fixed period (the receiver waits for an IDR
    before decoding), an access unit delimiter before each picture, constant bitrate, low latency.
    """
    bitrate = mbit * 1_000_000
    vbv = max(bitrate * 2 // fps, 200_000)
    period = fps * keyframe_s
    rate = ['-b:v', str(bitrate), '-maxrate', str(bitrate), '-bufsize', str(vbv)]
    gop = ['-g', str(period), '-force_key_frames', 'expr:not(mod(n,%d))' % period]
    if encoder == 'h264_nvenc':
        return (['-c:v', 'h264_nvenc', '-preset', 'p1', '-tune', 'ull', '-rc', 'cbr', '-zerolatency', '1',
                 '-delay', '0', '-profile:v', 'high', '-level:v', '5.1'] + rate +
                ['-bf', '0', '-refs', '1', '-forced-idr', '1', '-aud', '1'] + gop)
    if encoder == 'h264_amf':
        return (['-c:v', 'h264_amf', '-usage', 'ultralowlatency', '-quality', 'speed', '-rc', 'cbr',
                 '-latency', '1', '-profile:v', 'high', '-level', '5.1'] + rate +
                ['-bf', '0', '-refs', '1', '-forced_idr', '1', '-aud', '1', '-header_spacing', str(period)] + gop)
    if encoder == 'h264_qsv':
        return (['-c:v', 'h264_qsv', '-preset', 'veryfast', '-async_depth', '1', '-look_ahead', '0',
                 '-low_delay_brc', '1', '-profile:v', 'high'] + rate +
                ['-bf', '0', '-refs', '1', '-forced_idr', '1', '-aud', '1', '-idr_interval', '0'] + gop)
    if encoder == 'h264_videotoolbox':
        # MAC PORT - UNTESTED ON GOGGLES. The goggles' decoder wants 1 reference frame, no B-frames,
        # one slice per frame and an AUD before each picture. VideoToolbox does no B-frames with -bf 0;
        # max_ref_frames needs FFmpeg 6.1+; the AUD is added by the h264_metadata bitstream filter.
        # If the goggles stay blind with this encoder, the launcher falls back to libx264 by itself.
        return (['-c:v', 'h264_videotoolbox', '-realtime', '1', '-prio_speed', '1', '-allow_sw', '0',
                 '-constant_bit_rate', '1', '-profile:v', 'high', '-level:v', '5.1'] + rate +
                ['-bf', '0', '-max_ref_frames', '1', '-bsf:v', 'h264_metadata=aud=insert'] + gop)
    if encoder == 'libx264':
        x264 = ('aud=1:keyint=%d:min-keyint=%d:scenecut=0:ref=1:bframes=0:nal-hrd=cbr:force-cfr=1:'
                'repeat-headers=1' % (period, period))
        return (['-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency', '-pix_fmt', 'yuv420p',
                 '-profile:v', 'high', '-level:v', '5.1'] + rate + ['-x264-params', x264] + gop)
    raise ValueError('unknown encoder %r' % encoder)


def rate_gate(fps, depth=1.5):
    """ffmpeg select expression: pass screen pictures as they come but never more than `fps` per
    second on average (token bucket, `depth` frames deep). ddagrab stamps a picture when its 240 Hz
    poll picks it up (+-4 ms), so a 100 Hz screen arrives 6..14 ms apart; a fixed minimum gap of
    95% of a frame dropped a third of the real frames (64 fps on the goggles, measured)."""
    return (r"st(0\,min(%g\,ld(0)+(t-ld(1))*%d))*0+st(1\,t)*0+"
            r"if(gte(ld(0)\,1)\,st(0\,ld(0)-1)*0+1\,0)" % (depth, fps))


def encoder_command(ffmpeg, source, fps, mbit, display, keyframe_s, frames=0,
                    encoder='h264_nvenc', capture='ddagrab', out='pipe:1', zoom=1.0, capture_rate=0, container='h264',
                    pacing='cfr', gpu_direct=False):
    """Full ffmpeg command: grab the screen, fit it into 1920x1080, encode, write raw H.264.

    container: 'h264' = raw Annex-B (each frame is released only when the next one starts, one frame
    of delay); 'flv' = every frame is length-framed, so it is forwarded as soon as ffmpeg writes it
    (flvdemux.FlvDemuxer rebuilds the AUD and SPS/PPS the goggles need).
    pacing: 'passthrough' = ddagrab dup_frames=0 and no rate conversion: each new screen picture is
    sent as it appears (a 100 Hz monitor gives at most 100/s; a still screen sends nothing new).
    'cfr' = ffmpeg's output -r fps (every captured frame is downloaded and scaled on the
    processor first, then thinned to fps); 'gpu' = an fps filter right after ddagrab picks the
    frames while they are still on the graphics card, so only fps frames a second are downloaded
    and scaled (ddagrab only; other grabbers keep 'cfr').
    gpu_direct: the captured screen is already 1920x1080, so the Desktop Duplication texture goes
    straight into NVENC (colour conversion inside the encoder): no download to the processor, no
    scale. Only for ddagrab + h264_nvenc; the caller checks the screen size (ddagrab_size).
    capture_rate: how often ddagrab polls the screen (0 = same as fps). Desktop Duplication only
    hands over a new picture when the screen changed, aligned to the monitor's refresh; polling at
    exactly the output rate on a high-refresh monitor misses about a third of them (measured:
    100 fps content on a 239 Hz monitor, framerate=100 -> 67 new frames/s, framerate=240 -> 97).
    """
    # zoom > 1 crops a centred region (W/zoom x H/zoom) and scales it back up to fill the
    # goggles, so the Mac's screen looks bigger inside them. zoom = 1 is the whole screen.
    crop = '' if zoom <= 1.0 else 'crop=iw/%g:ih/%g,' % (zoom, zoom)
    fit = (crop + 'scale=%d:%d:force_original_aspect_ratio=decrease:flags=bicubic,'
           'pad=%d:%d:(ow-iw)/2:(oh-ih)/2,format=nv12' % (WIDTH, HEIGHT, WIDTH, HEIGHT))
    cmd = [ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error']
    if source == 'test':
        cmd += ['-re', '-f', 'lavfi', '-i', 'testsrc2=size=%dx%d:rate=%d' % (WIDTH, HEIGHT, fps),
                '-vf', 'format=nv12']
    elif capture == 'avfoundation':
        # macOS screen grab. Needs Screen Recording permission for Terminal (System Settings >
        # Privacy & Security > Screen Recording). `display` picks the screen: 0 = main display.
        cmd += ['-f', 'avfoundation', '-capture_cursor', '1', '-framerate', str(fps),
                '-pixel_format', 'nv12', '-i', 'Capture screen %d:none' % display, '-vf', fit]
    elif capture == 'gdigrab':
        cmd += ['-f', 'gdigrab', '-framerate', str(fps), '-draw_mouse', '1', '-i', 'desktop', '-vf', fit]
    else:
        cmd += ['-f', 'lavfi', '-i', 'ddagrab=output_idx=%d:framerate=%d:draw_mouse=1%s'
                % (display, capture_rate or fps, ':dup_frames=0' if pacing == 'passthrough' else ''),
                ]
        pre = ''
        if pacing == 'gpu':
            pre = 'fps=%d,' % fps
        elif pacing == 'passthrough':
            pre = "select='%s'," % rate_gate(fps)
        vf = pre + ('' if gpu_direct else 'hwdownload,format=bgra,' + fit)
        if vf.endswith(','):
            vf = vf[:-1]
        if vf:
            cmd += ['-vf', vf]
    if pacing in ('gpu', 'passthrough') and source != 'test' and capture == 'ddagrab':
        # frames go through as the screen produces them; the encoder then sees ddagrab's poll rate
        # (240), which H.264 level 5.1 refuses at 1080p, so declare 5.2 (stream otherwise identical)
        cmd += ['-fps_mode', 'passthrough', '-an']
        # CBR budgets bitrate / frame rate per frame; the encoder thinks the rate is the poll rate,
        # so scale the bitrate up to keep mbit/fps per frame (actual rate ~ mbit at fps frames/s)
        poll = capture_rate or fps
        enc = _encoder_args(encoder, poll, max(1, round(mbit * poll / fps)), keyframe_s)
        enc = ['5.2' if a == '5.1' else a for a in enc]
        gop = fps * keyframe_s          # keyframe period in frames really sent, not poll ticks
        enc = [str(gop) if (i and enc[i - 1] == '-g') else
               ('expr:not(mod(n,%d))' % gop if (i and enc[i - 1] == '-force_key_frames') else a)
               for i, a in enumerate(enc)]
    else:
        cmd += ['-r', str(fps), '-fps_mode', 'cfr', '-an']
        enc = _encoder_args(encoder, fps, mbit, keyframe_s)
    cmd += enc
    cmd += ['-flush_packets', '1']
    if frames:
        cmd += ['-frames:v', str(frames)]
    if out == 'null':
        return cmd + ['-f', 'null', '-']
    if container == 'flv':
        return cmd + ['-flvflags', 'no_duration_filesize', '-f', 'flv', out]
    return cmd + ['-f', 'h264', out]


def ddagrab_size(ffmpeg, display):
    """(width, height) of the monitor ddagrab captures, or None."""
    try:
        r = subprocess.run([ffmpeg, '-hide_banner', '-nostdin', '-v', 'verbose', '-f', 'lavfi', '-i',
                            'ddagrab=output_idx=%d' % display, '-frames:v', '1', '-f', 'null', '-'],
                           capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    import re
    m = re.search(rb'Opened dxgi output \d+ with dimensions (\d+)x(\d+)', r.stderr or b'')
    return (int(m.group(1)), int(m.group(2))) if m else None


def monitor_refresh(size):
    """Refresh rate (Hz) of the one attached monitor with this resolution, or None (Windows only)."""
    if os.name != 'nt' or not size:
        return None
    import ctypes
    from ctypes import wintypes

    class DEVMODE(ctypes.Structure):
        _fields_ = [('dmDeviceName', wintypes.WCHAR * 32), ('dmSpecVersion', wintypes.WORD),
                    ('dmDriverVersion', wintypes.WORD), ('dmSize', wintypes.WORD), ('dmDriverExtra', wintypes.WORD),
                    ('dmFields', wintypes.DWORD), ('dmPositionX', ctypes.c_long), ('dmPositionY', ctypes.c_long),
                    ('dmDisplayOrientation', wintypes.DWORD), ('dmDisplayFixedOutput', wintypes.DWORD),
                    ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short), ('dmYResolution', ctypes.c_short),
                    ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short), ('dmFormName', wintypes.WCHAR * 32),
                    ('dmLogPixels', wintypes.WORD), ('dmBitsPerPel', wintypes.DWORD), ('dmPelsWidth', wintypes.DWORD),
                    ('dmPelsHeight', wintypes.DWORD), ('dmDisplayFlags', wintypes.DWORD),
                    ('dmDisplayFrequency', wintypes.DWORD)]

    class DISPLAY_DEVICE(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('DeviceName', wintypes.WCHAR * 32), ('DeviceString', wintypes.WCHAR * 128),
                    ('StateFlags', wintypes.DWORD), ('DeviceID', wintypes.WCHAR * 128),
                    ('DeviceKey', wintypes.WCHAR * 128)]
    try:
        u = ctypes.windll.user32
        rates, i = [], 0
        while True:
            dd = DISPLAY_DEVICE()
            dd.cb = ctypes.sizeof(dd)
            if not u.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            i += 1
            if not dd.StateFlags & 1:                 # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
                continue
            dm = DEVMODE()
            dm.dmSize = ctypes.sizeof(DEVMODE)
            if u.EnumDisplaySettingsW(dd.DeviceName, -1, ctypes.byref(dm)) and                     (dm.dmPelsWidth, dm.dmPelsHeight) == tuple(size):
                rates.append(dm.dmDisplayFrequency)
        return rates[0] if len(rates) == 1 else None
    except Exception:  # noqa: BLE001 - only a hint for choosing the pacing
        return None


def apply_low_latency(args, ffmpeg, capture, encoder, fps, log=print):
    """--low-latency: the settings measured best on Goggles 3 (docs/LATENCY.md), picked per monitor."""
    if not getattr(args, 'low_latency', False) or args.source == 'test' or capture != 'ddagrab':
        return
    args.container = 'flv'
    args.capture_rate = args.capture_rate or 240
    if not getattr(args, '_mbit_set', False) and encoder == 'h264_nvenc':
        args.mbit = 60
    size = ddagrab_size(ffmpeg, args.display)
    hz = monitor_refresh(size)
    args.pacing = 'passthrough' if hz == fps else 'cfr'
    # --gpu-direct is NOT part of it: with a game loading the GPU, frames queued up inside ffmpeg
    # (50-100 ms measured, 1-2 s felt in Uncrashed); the processor path stayed within 13 ms.
    log('Low latency: %s monitor at %s Hz -> %s%s' % (
        '%dx%d' % size if size else 'unknown', hz or '?',
        'each new picture sent as it appears' if args.pacing == 'passthrough'
        else 'evened out to %d fps (set this monitor to %d Hz for the smoothest picture)' % (fps, fps),
        '' if size == (WIDTH, HEIGHT) else '; scaled to 1920x1080 on the processor'))


def use_gpu_direct(args, ffmpeg, capture, encoder):
    """--gpu-direct is honoured only where it is valid: ddagrab, NVENC, no zoom, a 1920x1080 screen."""
    if not getattr(args, 'gpu_direct', False) or args.source == 'test':
        return False
    if capture != 'ddagrab' or encoder != 'h264_nvenc' or getattr(args, 'zoom', 1.0) > 1.0:
        return False
    return ddagrab_size(ffmpeg, args.display) == (WIDTH, HEIGHT)


def probe(ffmpeg, source, capture, encoder, fps, display):
    """Encode a few real frames with this grabber + encoder. Returns (ok, last error lines)."""
    cmd = encoder_command(ffmpeg, source, fps, 20, display, 1, frames=6, encoder=encoder, capture=capture,
                          out='null')
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=25, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return False, 'no frames within 25 s'
    except OSError as e:
        return False, str(e)
    err = (r.stderr or b'').decode('utf-8', 'replace').strip()
    return r.returncode == 0, ' | '.join(err.splitlines()[-3:])


def working_pipelines(ffmpeg, source, display, want_encoder=None, want_capture=None, log=print):
    """Yield (capture, encoder) pairs that really produce frames on this PC, best first."""
    encoders = [want_encoder] if want_encoder else ENCODERS
    captures = [want_capture] if want_capture else CAPTURES
    if source == 'test':
        captures = ['test']
    found = False
    # direct (Desktop Duplication -> NVENC in this process) first: measured 5 ms from the screen
    # to the encoded frame against 26+ ms for ffmpeg's ddagrab. ffmpeg grabbers stay as fallback.
    if (want_capture in (None, 'direct') and source != 'test' and os.name == 'nt'
            and want_encoder in (None, 'h264_nvenc')):
        import directenc
        why = directenc.available(display)
        log('  try direct   + h264_nvenc: %s' % ('ok' if not why else 'no (%s)' % why))
        if not why:
            found = True
            yield 'direct', 'h264_nvenc'
    if want_capture == 'direct' and source == 'test' and os.name == 'nt':
        found = True
        yield 'direct', 'h264_nvenc'            # paced 100 fps test picture (directenc.PacedTestSource)
        return
    if want_capture == 'direct':
        return
    for capture in captures:
        for encoder in encoders:
            fps = SOFTWARE_FPS if encoder == 'libx264' else 100
            ok, err = probe(ffmpeg, source, capture, encoder, fps, display)
            log('  try %-8s + %-10s: %s' % (capture, encoder, 'ok' if ok else 'no (%s)' % (err[:160] or 'failed')))
            if ok:
                found = True
                yield capture, encoder
        if found and not want_capture:
            return          # the first grabber that works is enough; the second is only a fallback


class OpentrackForwarder:
    """Send yaw/pitch/roll to opentrack's 'UDP over network' input (6 doubles)."""

    def __init__(self, port):
        self.addr = ('127.0.0.1', port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if port else None

    def send(self, pose):
        if self.sock:
            pkt = struct.pack('<6d', 0.0, 0.0, 0.0, pose['yaw'], pose['pitch'], pose['roll'])
            self.sock.sendto(pkt, self.addr)


def reader_loop(sock, stats, opentrack, stop, on_log):
    rd = ep.Reader()
    sock.settimeout(0.5)
    while not stop.is_set():
        try:
            data = sock.recv(65536)
        except socket.timeout:
            continue
        except OSError:
            break
        if not data:
            break
        for mtype, _flags, payload in rd.feed(data):
            if mtype == ep.EP_POSE:
                pose = ep.parse_pose(payload)
                stats['pose'] = pose
                opentrack.send(pose)
            elif mtype == ep.EP_FRAME:
                fr = ep.parse_frame(payload)
                stats['shown'] += 1
                stats['dropped'] = fr['dropped']
                stats['decode_us'] = fr['decode_us']
                if stats.get('lat'):
                    stats['lat'].on_frame(fr)
            elif mtype == ep.EP_PONG and len(payload) >= 16:
                t_pc, t_dev = struct.unpack_from('<QQ', payload)
                if stats.get('lat'):
                    stats['lat'].on_pong(t_pc, t_dev)
            elif mtype == ep.EP_INFO:
                stats['info'] = ep.parse_info(payload)
            elif mtype == ep.EP_KEYREQ:
                stats['keyreq'] = stats.get('keyreq', 0) + 1
                if stats.get('on_keyreq'):
                    stats['on_keyreq']()
            elif mtype == ep.EP_LOG:
                line = payload.decode('utf-8', 'replace').rstrip()
                stats['goggles_log'].append(line)
                del stats['goggles_log'][:-200]
                if on_log:
                    on_log(line)
    stats['lost'] = True
    stop.set()


def ping_loop(sock, send_lock, stop, period=0.5):
    """EP_PING every `period` s; the goggles' EP_PONG gives the clock offset (latency.ClockSync)."""
    while not stop.is_set():
        try:
            with send_lock:
                sock.sendall(ep.ping_msg(lat.now_us()))
        except OSError:
            break
        stop.wait(period)


class LatencyFlasher(threading.Thread):
    """--latency-test: a borderless, always-on-top full-screen window that switches between
    white and black every `frames` frames, for filming the monitor and the goggles' lens side by
    side with a high-speed camera (glass-to-glass latency = time between the two flips)."""

    def __init__(self, frames, fps, log=print):
        super().__init__(daemon=True)
        self.period = frames / float(fps)
        self.log = log
        self.flips = 0

    def run(self):
        try:
            import tkinter as tk
        except ImportError as e:
            self.log('latency test: tkinter not available (%s)' % e)
            return
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        root.geometry('%dx%d+0+0' % (root.winfo_screenwidth(), root.winfo_screenheight()))
        root.configure(bg='black', cursor='none')
        root.bind('<Escape>', lambda _e: root.destroy())
        t0 = time.perf_counter()
        state = [False]

        def tick():
            state[0] = not state[0]
            root.configure(bg='white' if state[0] else 'black')
            self.flips += 1
            nxt = t0 + (self.flips + 1) * self.period          # no drift: scheduled from t0
            root.after(max(1, int((nxt - time.perf_counter()) * 1000)), tick)
        root.after(int(self.period * 1000), tick)
        self.log('latency test: screen flips white/black every %.0f ms (Esc closes the box)'
                 % (self.period * 1000))
        root.mainloop()


def _ep_codec(args, capture):
    """Eyepiece codec id: HEVC only on the direct path with --codec hevc."""
    if capture == 'direct' and getattr(args, 'codec', 'h264') == 'hevc':
        return ep.EP_CODEC_HEVC
    return ep.EP_CODEC_H264


class _LinkError(OSError):
    """The connection to the goggles failed (as opposed to the screen grab or the encoder)."""


class _SessionDone(Exception):
    """The direct capture loop ended normally."""


def session(args, ffmpeg, capture, encoder, fps):
    """One connection to the goggles with one grabber + encoder.

    Returns a dict: reason ('lost' = goggles gone, 'ended' = ffmpeg stopped, 'blind' = the
    goggles never displayed a frame), shown, sent, seconds, err.
    """
    cmd = None if capture == 'direct' else encoder_command(
                          ffmpeg, args.source, fps, args.mbit, args.display, args.keyframe_seconds,
                          frames=args.frames, encoder=encoder, capture=capture,
                          zoom=getattr(args, 'zoom', 1.0), capture_rate=getattr(args, 'capture_rate', 0),
                          container=getattr(args, 'container', 'h264'),
                          pacing=getattr(args, 'pacing', 'cfr'),
                          gpu_direct=getattr(args, '_gpu_direct', False))
    try:
        sock = socket.create_connection((args.host, args.port), timeout=10)
    except OSError as e:
        raise GogglesLost('cannot reach the receiver in the goggles (%s)' % e)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.settimeout(None)
    stats = dict(sent=0, keys=0, bytes=0, shown=0, dropped=0, decode_us=0, pose=None, info=None,
                 goggles_log=[], lost=False,
                 lat=lat.LatencyStats(window=fps * 10, csv_path=getattr(args, 'latency_log', None)))
    stop = threading.Event()
    send_lock = threading.Lock()
    result = dict(reason='ended', shown=0, sent=0, seconds=0.0, err='')
    proc = None
    try:
        try:
            with send_lock:
                sock.sendall(ep.stream_msg(WIDTH, HEIGHT, fps, codec=_ep_codec(args, capture)))
                if args.headtrack:
                    sock.sendall(ep.ctrl_msg(ep.EP_OP_HEADTRACK, 1))
        except OSError as e:
            raise _LinkError(e)
        opentrack = OpentrackForwarder(args.opentrack_port)
        t = threading.Thread(target=reader_loop, args=(sock, stats, opentrack, stop, args.on_goggles_log),
                             daemon=True)
        t.start()
        threading.Thread(target=ping_loop, args=(sock, send_lock, stop), daemon=True).start()
        t0 = time.monotonic()
        state = dict(last=t0, confirmed=False, last_pts=0)

        def send_au(au, key, t_out):
            key = bool(key)
            # pts = send time on the PC clock (unique, increasing). The goggles echo it in
            # EP_FRAME, which is how each displayed frame is matched to its PC stamps.
            pts = max(lat.now_us(), state['last_pts'] + 1)
            state['last_pts'] = pts
            stats['lat'].on_sent(pts, t_out, pts, len(au), key)
            try:
                with send_lock:
                    sock.sendall(ep.video_msg(au, pts, key, codec=_ep_codec(args, capture)))
            except OSError as e:
                raise _LinkError(e)
            stats['sent'] += 1
            stats['keys'] += key
            stats['bytes'] += len(au)

        def housekeeping():
            """Picture confirmation, blind check, status lines. False = stop this session."""
            now = time.monotonic()
            if not state['confirmed'] and stats['shown'] >= 30:
                state['confirmed'] = True
                args.on_picture(capture, encoder, fps, stats)
            if not state['confirmed'] and now - t0 > args.blind_seconds and stats['sent'] > fps * 3:
                result['reason'] = 'blind'
                return False
            if now - state['last'] >= 3:
                dt = now - state['last']
                line = ("send %5.1f fps avg | %5.1f Mbit/s | keys %d | shown %d dropped %d decode %dus"
                        % (stats['sent'] / max(now - t0, 1e-6), stats['bytes'] * 8 / dt / 1e6, stats['keys'],
                           stats['shown'], stats['dropped'], stats['decode_us']))
                args.on_stats(line)
                args.on_stats(stats['lat'].status_line())
                stats['bytes'] = 0
                state['last'] = now
            return True

        if capture == 'direct':
            # in-process Desktop Duplication -> NVENC; t_out = when Windows presented the picture,
            # so the log's out>send column covers capture + encode
            import directenc
            codec = getattr(args, 'codec', 'h264')
            # HEVC 80 Mbit/s: on the hardest 3 s of a real Uncrashed flight +1.3 dB PSNR against
            # H.264 60 (37.3 -> 38.5 mean, worst 5% 33.5 -> 34.6) for +1.2 ms on the cable
            # (docs/LATENCY.md, finding 23)
            cls = directenc.PacedTestSource if args.source == 'test' else directenc.DirectSource
            src = cls(args.display, fps, args.mbit or (80 if codec == 'hevc' else 60),
                      args.keyframe_seconds, codec=codec)
            # goggles that ask for keyframes get one at once, and the regular ones only every
            # 10 s (a keyframe is ~5x a normal frame: +3.4 ms once a second, docs finding 30)
            stats['on_keyreq'] = src.request_key
            try:
                for au, key, t_present in src.frames(stop):
                    send_au(au, key, int(t_present * 1e6))
                    if not housekeeping() or (args.frames and stats['sent'] >= args.frames):
                        break
            finally:
                src.close()
            raise _SessionDone()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                creationflags=NO_WINDOW)
        if getattr(args, 'container', 'h264') == 'flv':
            splitter = FlvDemuxer()

            def units(chunk):
                return splitter.feed(chunk)
        else:
            splitter = AccessUnitSplitter()

            def units(chunk):
                return [(au, is_idr(au)) for au in splitter.feed(chunk)]
        t_au_start = None       # when the first byte of the AU held in the splitter came from ffmpeg
        while not stop.is_set():
            chunk = proc.stdout.read(1 << 16)
            if not chunk:
                break
            t_chunk = lat.now_us()
            if t_au_start is None:
                t_au_start = t_chunk
            for i, (au, key) in enumerate(units(chunk)):
                send_au(au, key, t_au_start if i == 0 else t_chunk)
            t_au_start = t_chunk if splitter.buf else None
            if not housekeeping():
                break
    except _SessionDone:
        pass
    except _LinkError as e:
        stats['lost'] = True
        result['err'] = str(e)
    except OSError as e:
        # the screen grab or the encoder failed (e.g. a game switching the screen mode): start
        # the capture again over the same goggles; only a dead connection means reinstalling
        if stats['lost']:                  # the goggles were already gone: that's the cause
            result['err'] = str(e)
        else:
            result['err'] = 'capture: %s' % e
            result['capture_failed'] = True     # decided before our own close() below
    finally:
        result['seconds'] = time.monotonic() - (locals().get('t0') or time.monotonic())
        if proc is not None:
            proc.kill()
            try:
                result['err'] = (result['err'] + ' ' +
                                 proc.stderr.read().decode('utf-8', 'replace').strip()[-800:]).strip()
            except OSError:
                pass
        stop.set()
        stats['lat'].close()
        try:
            sock.close()
        except OSError:
            pass
    result['shown'], result['sent'] = stats['shown'], stats['sent']
    result['goggles_log'] = stats['goggles_log'][-12:]
    if stats['lost'] and result['reason'] != 'blind' and not result.get('capture_failed'):
        result['reason'] = 'lost'
    return result


def run(args, log=print):
    """Keep the picture in the goggles: pick a working pipeline, restart it when capture stops."""
    ffmpeg = find_ffmpeg(args.ffmpeg)
    if getattr(args, 'latency_test', 0):
        LatencyFlasher(args.latency_test, args.fps or 100, log=log).start()
    log('Choosing how to grab and encode the screen on this PC...')
    pipelines = working_pipelines(ffmpeg, args.source, args.display, args.encoder, args.capture, log=log)
    total = dict(sent=0, shown=0, sessions=0)
    tried = []
    for capture, encoder in pipelines:
        fps = args.fps or (SOFTWARE_FPS if encoder == 'libx264' else 100)
        tried.append('%s+%s' % (capture, encoder))
        if capture != 'direct':
            apply_low_latency(args, ffmpeg, capture, encoder, fps, log=log)
            args._gpu_direct = use_gpu_direct(args, ffmpeg, capture, encoder)
        else:
            args._gpu_direct = False
        log('Streaming with %s (%s), %d frames per second%s.' % (ENCODER_NAMES.get(encoder, encoder), capture, fps,
            ', screen goes straight into the encoder (1080p, no processor copy)' if args._gpu_direct else ''))
        quick_fails = 0
        while True:
            r = session(args, ffmpeg, capture, encoder, fps)
            total['sent'] += r['sent']
            total['shown'] += r['shown']
            total['sessions'] += 1
            if args.frames:
                return total
            if r['reason'] == 'lost':
                raise GogglesLost('the goggles stopped answering (%s)' % (r['err'][:200] or 'connection closed'))
            if r['reason'] == 'blind':
                log('The goggles received %d frames but showed none with this encoder - trying the next one.'
                    % r['sent'])
                for line in r['goggles_log'][-4:]:
                    log('  [goggles] ' + line)
                break
            # ffmpeg stopped by itself
            if r['shown'] >= 30:
                quick_fails = 0
                log('Screen capture stopped (%s). Starting it again...'
                    % ((r['err'].splitlines() or ['no message'])[-1][:160]))
            else:
                quick_fails += 1
                log('Capture ended after %d frames (%s).' % (r['sent'], r['err'][-300:] or 'no message'))
                if quick_fails >= 3:
                    break
            time.sleep(1.0)
    raise StreamError('could not get a picture into the goggles with any encoder (tried: %s)'
                      % (', '.join(tried) or 'none worked on this PC'))


def utf8_line_output():
    """Print any text (the goggles' log has arrows and such) and flush each line."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
        except Exception:  # noqa: BLE001 - not a TextIOWrapper (embedded console, a tee, etc.)
            pass


def parse_args(argv=None):
    p = argparse.ArgumentParser(description='Stream the PC screen into DJI Goggles 3 (Eyepiece).')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=ep.EP_PORT)
    p.add_argument('--source', choices=('desktop', 'test'), default='desktop')
    p.add_argument('--display', type=int, default=0, help='monitor index (ddagrab on Windows, avfoundation screen on macOS)')
    p.add_argument('--zoom', type=float, default=1.0,
                   help='zoom into the centre of the screen so it looks bigger in the goggles '
                        '(1 = whole screen, 1.5 = 1.5x, 2 = half the screen filling the view)')
    p.add_argument('--fps', type=int, default=0, choices=(0, 60, 75, 90, 100, 120),
                   help='0 = automatic (100 on a graphics card encoder, 60 on the processor)')
    p.add_argument('--codec', choices=('h264', 'hevc'), default='hevc',
                   help='video format on the direct path (default hevc at 80 Mbit/s: sharper in fast motion)')
    p.add_argument('--mbit', type=int, default=None, help='bitrate (default 40; 60 with --low-latency on NVIDIA)')
    p.add_argument('--low-latency', action='store_true',
                   help='lowest delay and steadiest frame rate (measured, see docs/LATENCY.md): FLV hand-over, '
                        '240 Hz screen polling, passthrough on a 100 Hz monitor, GPU-only on a 1080p monitor')
    p.add_argument('--keyframe-seconds', type=int, default=1)
    p.add_argument('--frames', type=int, default=0, help='stop after N frames (testing)')
    p.add_argument('--headtrack', action='store_true', help='ask goggles for head pose')
    p.add_argument('--opentrack-port', type=int, default=4242, help='0 disables')
    p.add_argument('--encoder', choices=ALL_ENCODERS, default=os.environ.get('SHRAMKO_ENCODER') or None,
                   help='force one encoder instead of trying them in order')
    p.add_argument('--capture', choices=ALL_CAPTURES, default=os.environ.get('SHRAMKO_CAPTURE') or None,
                   help='force one screen grabber')
    p.add_argument('--blind-seconds', type=float, default=10.0,
                   help='give up on an encoder when the goggles show nothing for this long')
    p.add_argument('--container', choices=('h264', 'flv'), default='h264',
                   help='how ffmpeg hands frames over: h264 = raw stream (one frame of delay), '
                        'flv = framed, each frame forwarded at once')
    p.add_argument('--gpu-direct', action='store_true',
                   help='when the captured monitor is 1920x1080 (NVIDIA): send the screen straight into the '
                        'encoder, no copy to the processor and no scaling')
    p.add_argument('--pacing', choices=('cfr', 'gpu', 'passthrough'), default='cfr',
                   help='cfr = thin frames to --fps after the processor scale; gpu = pick them on the '
                        'graphics card before it (ddagrab); passthrough = send every new screen picture as '
                        'it appears, no duplicates (for a monitor set to the goggles rate, 100 Hz)')
    p.add_argument('--capture-rate', type=int, default=0, metavar='HZ',
                   help='how often to poll the screen with ddagrab (0 = same as --fps); the output stays at --fps')
    p.add_argument('--latency-log', metavar='CSV',
                   help='write one line per displayed frame with its stage latencies (microseconds)')
    p.add_argument('--latency-test', type=int, default=0, metavar='N',
                   help='flash the whole screen white/black every N frames, for filming the monitor and '
                        'the goggles with a high-speed camera (glass-to-glass latency)')
    p.add_argument('--ffmpeg')
    p.add_argument('--quiet', action='store_true')
    args = p.parse_args(argv)
    args._mbit_set = args.mbit is not None
    if args.mbit is None:
        args.mbit = 40
    args.on_stats = print
    args.on_goggles_log = None if args.quiet else (lambda line: print('[goggles]', line))
    args.on_picture = lambda capture, encoder, fps, stats: print(
        'PICTURE IN GOGGLES: %d frames displayed (%s + %s, %d fps)' % (stats['shown'], capture, encoder, fps))
    return args


def main(argv=None):
    utf8_line_output()
    args = parse_args(argv)
    total = run(args)
    print('done: sent %d frames, goggles displayed %d' % (total['sent'], total['shown']))


if __name__ == '__main__':
    main()
