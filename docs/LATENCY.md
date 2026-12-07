# Latency

Work on the `low-latency` branch: the goal is the lowest glass-to-glass latency with a steady
frame rate for racing simulators. Every change gets a row here, measured the same way.

## How it is measured

**Telemetry (every frame, automatic).** The sender sends `EP_PING` every 500 ms. The goggles
answer with `EP_PONG`, and the PC↔goggles clock offset is taken from the ping with the
smallest round trip (`eyepiece-pc/latency.py`). The goggles already report every displayed frame
with `EP_FRAME` (pts echoed, `t_recv`, `t_shown`, `queue_depth`, `dropped`). Each frame is then
split into:

| Stage | From → to | Clock |
|---|---|---|
| out>send | ffmpeg wrote the first byte of the access unit → sent on the socket. This includes the raw Annex-B splitter holding frame N until frame N+1's AUD arrives. | PC |
| net | sent → fully received by the bridge on the goggles (socket, `adb forward`, USB) | PC → goggles (offset) |
| recv>shown | received → decoded by the VC8000D and handed to the display | goggles |
| total | sum of the three | |

Not in `total`: the time inside ffmpeg (capture, scale, encode) before it writes the frame, and
the display's latch and scanout after `t_shown`. The camera test covers both.

**Camera (glass to glass).** `--latency-test N` puts a borderless, always-on-top window over the
screen that turns white and black every N frames. Film the monitor and the goggles' lens
side by side with a 240 fps phone camera. The latency is the number of camera frames between a
flip on the monitor and the same flip in the goggles, times 4.17 ms.

**Running it.**

```
python shramko_goggles_link.py --once --frames=12000 --latency-log=work/run.csv
python scripts/latency_report.py work/run.csv          # full table
python scripts/latency_report.py work/run.csv --md     # one row for the table below
```

The status line shows the same p50/p95/p99 values every 3 s, and the launcher's log keeps them.
`latency_report.py` skips the first 5 s (encoder warm-up).

"Frame gap" is the interval on the PC clock between consecutive frames that the goggles displayed.
A steady 100 fps is 10.0 ms with a small p99.

## Test setup

- PC: Windows 11 Pro (build 26300), RTX 5070 Ti (driver 610.88), monitor **3840x2160 @ 239 Hz**,
  ffmpeg 7.1.1 (gyan.dev essentials).
- Goggles: DJI Goggles 3, firmware 01.00.1400. Receiver from `goggles-mods/dist` (natartos PR #5
  @ f51ba1d), started by `deploy_goggles3.py` with default flags.
- Pipeline: `ddagrab` + `h264_nvenc`, 100 fps, 40 Mbit/s, IDR every 1 s, raw `-f h264` and the
  `AccessUnitSplitter`.
- Rows 5-9: second monitor 1920x1080, switched from 165 to 100 Hz; the test picture plays in a
  borderless window on it. Rows 0-4: the 4K monitor at 239 Hz.
- Content: row 0 is the Windows desktop (mostly static), 115 s. From row 0b on: FFmpeg's
  `testsrc2` at 100 fps full screen via `ffplay` (stands in for a sim capped at 100 fps), 60 s per
  run, ffmpeg 7.1.1 for encoding. Script: `scripts/latency_ab.ps1`.

## Results

All values in ms as p50 / p95 / p99. Drops = frames the bridge dropped during the measured
window. Gaps >15 ms = frames that came more than 1.5 frame periods after the previous one.

| # | Change | out>send | net | recv>shown | total | shown fps | drops | gaps >15 ms | max queue | frame gap p50 / p99 | glass-to-glass (camera) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | Baseline (v1.2.0 pipeline), desktop, 2026-12-02 | 5.0 / 31.6 / 37.0 | 4.4 / 8.1 / 10.4 | 3.3 / 6.2 / 8.8 | 15.0 / 39.2 / 46.1 | 99.1 | 92 | 3154 of 11386 | 14 | 5.1 / 37.2 | not filmed yet |
| 0b | Baseline (v1.2.0 pipeline), **moving test picture** (reference for the rows below) | 8.4 / 21.0 / 35.3 | 3.6 / 5.6 / 7.3 | 3.4 / 5.1 / 6.2 | 15.5 / 27.6 / 42.4 | 100.0 | 0 | 1460 of 5485 | 1 | 8.5 / 35.5 | not filmed yet |
| 1 | `--capture-rate 240`: ddagrab polls at 240 Hz, output stays 100 fps cfr | 8.7 / 17.8 / 21.8 | 3.4 / 4.1 / 5.0 | 3.3 / 3.8 / 4.4 | 15.4 / 24.7 / 28.7 | 100.0 | 0 | 588 of 5499 | 0 | 8.8 / 21.9 | not filmed yet |
| 2 | row 1 + `--container flv`: FlvDemuxer, each frame forwarded the moment ffmpeg writes it | 0.1 / 0.1 / 0.2 | 3.5 / 4.9 / 5.8 | 3.3 / 4.0 / 5.2 | 6.9 / 8.7 / 9.9 | 100.0 fps | 0 | 868 of 5499 | 1 | 9.3 / 21.9 | not filmed yet |
| 3 | row 2 + `--mbit 60` (sharper picture, mean frame 75 kB instead of 50) | 0.1 / 0.3 / 0.3 | 4.4 / 5.4 / 6.5 | 3.7 / 4.2 / 5.1 | 8.3 / 9.7 / 10.8 | 100.0 fps | 0 | 564 of 5503 | 0 | 9.2 / 19.9 | not filmed yet |
| 4 | row 3 + `--pacing gpu` (fps filter before the download), 4K monitor | 0.1 / 0.2 / 0.3 | 4.5 / 6.1 / 7.8 | 3.7 / 4.5 / 5.8 | 8.3 / 10.4 / 12.6 | 100.1 fps | 0 | 568 | 1 | 9.8 / 22.6 | not filmed yet |
| 5 | row 3 on the **second monitor, 1920x1080 @ 100 Hz** (`--display 1`) | 0.1 / 0.3 / 0.3 | 4.6 / 6.6 / 10.6 | 3.8 / 5.2 / 6.9 | 8.6 / 11.3 / 16.8 | 100.0 fps | 0 | 857 | 1 | 10.4 / 24.0 | not filmed yet |
| 6 | row 5 + `--gpu-direct` (screen straight into NVENC), still cfr | 0.1 / 0.2 / 0.3 | 4.6 / 25.4 / 33.0 | 3.9 / 18.4 / 25.6 | 8.7 / 41.1 / 52.4 | 99.9 fps | 2 | 1176 | 3 | 9.6 / 31.3 | not filmed yet |
| 7 | row 5 + `--pacing passthrough` (each new screen picture sent as it appears). Bitrate bug: 31 kB frames | 0.0 / 0.1 / 0.1 | 2.6 / 3.2 / 3.9 | 3.0 / 3.5 / 4.2 | 5.7 / 6.6 / 7.8 | 92.3 fps | 0 | 169 | 1 | 10.8 / 17.3 | not filmed yet |
| 8 | row 7 + `--gpu-direct`. Same bitrate bug | 0.0 / 0.1 / 0.1 | 2.6 / 3.1 / 4.1 | 3.0 / 3.6 / 4.2 | 5.7 / 6.5 / 7.9 | 94.4 fps | 0 | 128 | 1 | 10.6 / 17.6 | not filmed yet |
| 9 | **`--low-latency`** on the 100 Hz 1080p monitor: rows 2+3+8, bitrate fixed (75 kB frames) | 0.1 / 0.1 / 0.2 | 4.2 / 5.1 / 6.4 | 3.7 / 4.3 / 5.2 | 8.1 / 9.3 / 10.7 | 93.6 fps | 0 | 156 | 1 | 10.7 / 17.0 | not filmed yet |
| 10 | Sim session (Uncrashed, uncapped about 139 fps) with row 9 + the 95% rate gate: felt worse than the original. Measured afterwards with the moving picture on monitor 2: **64 fps** on the goggles | 0.1 / 0.2 / 0.3 | 4.3 / 5.0 / 6.2 | 3.7 / 4.2 / 4.7 | 8.2 / 9.2 / 10.3 | 63.9 fps | 0 | 1264 | 1 | 13.7 / 26.0 | not filmed yet |
| 11 | row 10 with the token-bucket rate gate (`rate_gate`, 100/s average, 1.5 frames deep) | 0.1 / 0.3 / 0.3 | 4.4 / 5.2 / 6.5 | 3.8 / 4.3 / 5.3 | 8.3 / 9.5 / 10.8 | 91.7 fps | 0 | 124 | 1 | 11.3 / 19.0 | not filmed yet |
| 12 | row 11, test picture at 200 fps on the 100 Hz monitor (like an uncapped game) | 0.1 / 0.2 / 0.3 | 4.4 / 5.3 / 6.5 | 3.8 / 4.3 / 5.3 | 8.3 / 9.5 / 10.8 | 89.5 fps | 0 | 166 | 1 | 11.6 / 21.5 | not filmed yet |
| 12b | original pipeline (no flags), same 200 fps picture, for comparison | 12.0 / 22.9 / 36.0 | 3.7 / 6.5 / 8.5 | 3.5 / 5.6 / 7.0 | 18.2 / 29.9 / 43.3 | 100.0 fps | 0 | 690 | 1 | 12.1 / 36.1 | not filmed yet |

Other baseline values: clock-sync ping RTT 2.2 ms. Mean access unit 50 kB, IDR 77 kB.
Worst single frame: total 747 ms, net 739 ms (one transport stall). Bridge drop counter
over the whole session: 291.

## What the baseline shows

1. **Frames leave ffmpeg in bursts, not every 10 ms.** That is the stutter. The gaps between
   frames jump around, for example 1.6, 23.6, 34.3, 1.7, 16.7, 4.4 ms. More than a quarter of all
   frames came more than 15 ms after the previous one, even though the average is 100 fps. On a
   4K 239 Hz monitor, every frame is pulled to the CPU at 3840x2160 (`hwdownload`, about
   33 MB/frame, 3.3 GB/s) and scaled to 1080p with bicubic on the CPU. ffmpeg's `-r 100 -fps_mode
   cfr` then fills the holes with duplicates, in bursts. **Step 1.2 (keep capture and scaling on
   the GPU) and step 1.4 (frame pacing) target this first.**
2. **The splitter delay is real and follows the next gap.** out>send for frame N equals the gap
   to frame N+1, because frame N is released only when N+1's AUD arrives. Its p95 is 31.6 ms
   today. The FLV demuxer (step 1.1) removes it.
3. **Transport is small but has a tail.** The p50 is 4.4 ms and the p99 is 10.4 ms, with one stall
   of 0.74 s. Look at this again after the bursts are gone, because bursts of 50 kB frames queue
   behind each other in adb.
4. **The goggles side is fast.** recv>shown p50 is 3.3 ms and the decode queue's p99 is 1. The
   one spike to 14 queued frames happened at the burst/IDR flush. The display returned every frame
   (`reclaimed (display drops) 0`).

## Findings after row 0

5. **The capture misses frames, and the CPU isn't the reason.** Desktop Duplication only hands
   over a picture when the screen has changed, aligned to the monitor's refresh. ddagrab polling at
   exactly 100 Hz on a 239 Hz monitor got 67 new frames/s out of 100 fps content, even with no
   CPU work at all (4K straight into NVENC). Polling at 240 Hz got 97/s. ffmpeg's `-r 100 cfr`
   filled the gaps with duplicates, in bursts. A static desktop makes it look even worse, so
   from row 0b on the measurements use moving content.
6. **The CPU path still costs time, but it isn't the stutter.** The all-GPU paths don't work on this
   ffmpeg/driver: `hwmap=derive_device=cuda` from D3D11 is not implemented in 7.1 or 9.1
   (error -40), and `scale_d3d11` (ffmpeg 9.1) fails to set up its output frames (NV12 with
   `BIND_VIDEO_ENCODER`) on the RTX 5070 Ti. Keeping the CPU scale for now. The native helper
   (step 3) is the way to get a GPU-only path.
7. **FLV removes the splitter hold completely.** out>send dropped from p95 17.8 ms to 0.15 ms,
   and the measured total from p50/p95/p99 15.4/24.7/28.7 to 6.9/8.7/9.9 ms. The goggles' decoder
   accepts the rebuilt access units: `roundtrip_frame.py h264_nvenc work/rt flv` read back a
   complete, correct picture. The late-frame count (868) now shows ffmpeg's own output timing
   directly, because the splitter no longer evens it out. Frame pacing is next.
8. **60 Mbit/s costs about 1 ms.** Compared with 40 Mbit/s, transport p50 goes from 3.5 to
   4.5 ms and total p50/p99 from 6.9/9.9 to 8.3/10.8 ms, with 0 drops. That's worth it for a
   visibly sharper picture in fast motion, so 60 Mbit/s is the planned `--low-latency` default on
   NVIDIA.
9. **Picking frames on the GPU first doesn't help** (row 4: 568 late frames vs 564). The
   processor scale isn't what causes the late frames.
10. **The late frames come from forcing exactly 100 fps.** Desktop Duplication timestamps wander
    between 8 and 14 ms even on a 100 Hz monitor. `-r 100 cfr` maps them onto 10 ms slots, so
    some slots get two pictures (one dropped) and the next none (a duplicate). Even a 100 Hz
    monitor alone doesn't fix it (row 5: 857). Passthrough sends each new picture as it appears
    (row 7: 169, total p99 7.8 ms). It needs a monitor at the goggles' rate. On a 240 Hz monitor
    it would send up to 240 fps, which is more than the panel can show.
11. **Passthrough needs two fixes in the encoder settings.** Without `-r`, NVENC takes ddagrab's
    poll rate (240) as the frame rate: level 5.1 refuses that at 1080p (so 5.2 is declared), and
    CBR gives each frame bitrate/240 (31 kB). The bitrate is scaled by poll/fps, so each frame gets
    the full 60 Mbit/100 budget (row 9: 75 kB). The goggles decode level 5.2 streams: every
    frame of rows 7-9 was displayed.
12. **`--gpu-direct` only pays off with passthrough.** With cfr (row 6) it was worse, because the
    rate conversion sent bursts that queued in adb. With passthrough (row 8) it matches or beats
    the processor path and uses no CPU at all.
13. **What's left:** about 6% late frames in rows 7-9, and that's the test player: on its own it
    shows only about 94 of 100 pictures a second (measured on the screen). A sim capped at 100 fps
    is the real test.

14. **The racing session felt worse because `--low-latency` showed only 64 fps.** The rate gate from
    finding 10 dropped a picture that came less than 95% of a frame period after the last one.
    ddagrab stamps a picture when its 240 Hz poll picks it up (+-4 ms), so a steady 100 Hz screen
    arrives 6 to 14 ms apart, and a third of the real pictures were thrown away (row 10). None of
    the latency columns showed it; only shown fps and the gap columns did. The gate is now a token
    bucket (`rate_gate`): at most 100 pictures per second on average, 1.5 deep. Offline, a 100, 144
    and 240 fps source all come out at 96-100/s. On the goggles: 91.7 fps (row 11), the same as
    with no gate at all (91.3), so the gate no longer drops real pictures.
15. **The goggles' display adds 6 ms and does not queue.** Bridge `-M` (push to the refresh that
    latches the frame): p50 5.5-6.9, p95 10.5-11.0, max 11-13 ms in every mode, which is half a
    refresh plus about 1 ms. The display timestamp (`EYEPIECE_DISP_TS`) is not making the panel hold
    frames, so it stays `keep`. Add these 6 ms to every "total" above to get encoder-to-panel.
16. **Display variable refresh (`-Q`) is refused on this firmware:** `duss_hal_display_qsync_set`
    returns -1009, so the panel can't be made to wait for a frame. The panel runs at the source
    rate (refresh interval p50 10.01 ms with a 100 Hz monitor).
17. **Remaining 4-10% missing pictures are on the capture side**, not the link: ddagrab on its own
    gets 94-96 new pictures per second from the test player on the 100 Hz monitor, whatever the
    poll rate (240, 500, 1000).

18. **`--low-latency` is broken: about 190 ms of hidden delay before the encoder.** Felt in the
    sim ("way behind"), then measured with `scripts/screen_clock_latency.py`: a strip on the
    captured monitor shows the PC clock as 16 black/white blocks, the sender's exact ffmpeg command
    encodes the screen, and the clock is read back out of the decoded frames. Screen to decoded
    frame, ms p50/p95/p99, Uncrashed running on the 100 Hz monitor:

    | capture | p50 | p95 | p99 | fps |
    |---|---|---|---|---|
    | cfr, poll 100 (original grab), FLV | 26-28 | 40-43 | 56-58 | 85-88 |
    | cfr, poll 240 | 97 | 140 | 148 | 85 |
    | passthrough, poll 240 (`--low-latency`) | 187 | 199 | 200 | 86 |
    | passthrough, poll 100 | 32 | 68 | 107 | 51 |

    Polling ddagrab faster than the monitor's refresh builds a queue in front of the encoder;
    `-thread_queue_size 1` doesn't change it (188 ms). Every number in rows 1-12 starts at the
    encoder's output, so none of them could see it. Findings 5, 10 and 14 are wrong about what
    helps: the 240 Hz poll looked better only because it was measured from the wrong place.
    Until the capture is fixed, use the original grab with the FLV hand-over:
    `--container flv --mbit 60` (no `--low-latency`).

19. **Direct capture fixes it** (`--capture direct`, now tried first). `eyepiece-pc/ddacap.py`
    drives Desktop Duplication with ctypes and blocks in `AcquireNextFrame`, so it wakes the moment
    Windows presents a picture; `eyepiece-pc/directenc.py` copies it once into a PyAV frame and
    encodes it with `h264_nvenc` in the same process (BGRA in, colour conversion on the card).
    No ffmpeg command line, no pipe, no timer. Present time comes from Windows (QPC), so the
    sender's out>send column now covers capture + encode:

    | | present->encoded | present->handed to goggles display (total) | fps |
    |---|---|---|---|
    | ffmpeg ddagrab, original grab | 26-31 (clock strip) | about 40 | 85-88 |
    | direct, bench (25 s) | 5.0 / 6.6 (p50/p95) | 12.4 / 15.4 / 16.4 | 75 (screen-limited) |
    | direct, 4 min of flying Uncrashed | 5.5 / 12.1 / 13.2 | 13.4 / 19.6 / 21.6 | 81 average, 0 drops |

    Add the goggles' display (6-9 ms push to latch). Pilot: "way better than earlier ... nearly
    good". Still to do: why only about 81 new pictures/s in flight (game frame rate or missed
    presents), the p95 jump of capture+encode under game load, adb transport (4.5 ms).

20. **Grab + encode on its own high-priority thread** (MMCSS "Capture", 1 ms timer): present to
    encoded p50 5.0 -> 4.0 ms (grab 1.6 + NVENC 2.4, the encode is flat). On the goggles:
    96.5 fps, total p50/p95/p99 11.7 / 20.5 / 21.2 ms.
21. **Run the captured monitor at its highest refresh (165 Hz), not at the goggles' 100.**
    Windows hands a game frame to Desktop Duplication only at the next refresh, so at 100 Hz
    that wait was up to 10 ms (present->grabbed p95 10.4). At 165 Hz it is at most 6 ms, and the
    token bucket still sends 100/s. Uncapped Uncrashed, 20 s on the goggles:

    | monitor | fps | gaps >15 ms | out>send p50/p95/p99 | total p50/p95/p99 |
    |---|---|---|---|---|
    | 100 Hz | 96.5 | 245 | 4.2 / 13.1 / 13.4 | 11.7 / 20.5 / 21.2 |
    | 165 Hz | **100.0** | **0** | 4.0 / 4.6 / 5.1 | **11.5 / 12.9 / 14.1** |

    `scripts/set_hz.py DISPLAY1 165` sets it.

22. **Encoder: p1 preset, VBR capped at the old CBR rate.** p4 costs +1 ms on the goggles
    (encode 3.1 vs 2.4 ms). CBR padded every frame to mbit/fps (75 kB at 60 Mbit/s), and the cable
    costs about 0.045 ms per kB (40/60/80 Mbit: net p50 3.3/4.5/5.1 ms). VBR with
    maxrate = bitrate and the same VBV keeps a hard frame exactly as big as before and sends easy
    frames small. VBR with a quality target (`cq 19`) is out: its IDRs grew to 460 kB, a 28 ms
    hitch every second. 15 s, uncapped Uncrashed, 165 Hz monitor, on the goggles:

    | encoder | mean / IDR kB | net p50/p99 | total p50/p95/p99 |
    |---|---|---|---|
    | p1 CBR | 75 / 109 | 4.5 / 6.4 | 11.5 / 12.9 / 14.1 |
    | p4 CBR | 75 / 111 | 4.3 / 6.2 | 12.4 / 13.8 / 14.7 |
    | p1 VBR cq 19 | 5 / 460 | 1.5 / 12.4 | 8.1 / 9.7 / 28.4 |
    | **p1 VBR capped** | 19 / 113 | 2.2 / 5.0 | **8.8 / 9.7 / 12.1** |

23. **Fast flying is bit-limited: HEVC 80 Mbit/s is the new direct default.** 60 s of a real
    Uncrashed flight (sharp turns, close to objects) recorded losslessly at the monitor
    (`scripts/record_reference.py`); frame timing from the game is even even there (98% of frames
    9-11 ms apart). Every setting scored on the hardest 3 s (300 frames) against that recording:

    | setting | PSNR mean | worst 5% | frame kB p95 | cable p95 |
    |---|---|---|---|---|
    | H.264 60 (old default) | 37.25 | 33.45 | 84 | 3.8 ms |
    | H.264 60 + qmax 22/26 | 37.25 | 33.45 | 84 | 3.8 ms (no effect: maxrate binds) |
    | H.264 60 + spatial AQ | 36.55 | 32.79 | 84 | 3.8 ms (worse) |
    | HEVC 60 | 37.68 | 34.00 | 85 | 3.8 ms |
    | H.264 80 | 38.11 | 34.32 | 113 | 5.1 ms |
    | **HEVC 80 (new default)** | **38.51** | **34.64** | 112 | 5.1 ms |
    | H.264 100 | 38.77 | 35.05 | 139 | 6.3 ms |
    | HEVC 100 | 39.17 | 35.50 | 139 | 6.3 ms |

    The static-scene 44 dB from earlier hid this: in fast close flight the picture is 7 dB worse.
    Live on the goggles with HEVC 80: 99 fps, 0 drops, total p50/p95/p99 10.8/12.9/14.1 ms
    (H.264 60 was 10.4/12.3/13.3). `--codec h264` and `--mbit` still override.
24. **Display judder: the game's 100 fps and the goggles' 100 Hz panel drift against each other.**
    Bridge `-M` in 3 s windows: push->latch p50 walks 2.8 -> 9.4 -> 7.2 -> 4.5 ms, so the phase
    slides through a whole refresh every few tens of seconds. Near the edge, frames miss their refresh:
    refresh interval p95 20 ms, max 30 ms (a picture held twice, the next one skipped) in those
    windows, 10.8-12.5 ms in the others. Likely part of the "dizzy near objects" feel. qsync is
    refused (finding 16), so the fix has to be on the PC: pace the frames to the goggles' refresh.
25. **"Two bridges" on deploy came from deleting `eyepiece.lock`.** The bridge's take-over
    (newest asks the old one to exit) relies on that lock; deploy step 6 and two scripts removed it,
    so a second start (e.g. the launcher re-deploying while another sender ran) collided
    ("Address already in use"), and on its way out the loser stopped head tracking and truncated
    the log. The lock is no longer deleted.
26. **Display sync (genlock) on the goggles: the panel follows the PC.** `libduml_hal.so` has
    `duss_hal_display_timing_detail_get/set` (u32 struct: clk kHz, hdisp, hsync start/end, htotal,
    0, vdisp, vsync start/end, vtotal). Stock: 237600 kHz, 2135 x 1112 = 100.0792 Hz. `dsync_init`
    and qsync return -1009, but detail_set works live (~0.05 ms): one long refresh (~27 ms), then
    the new rate, with the phase moved back ~2.7 ms (+-0.7) whatever the moment of the call. Pairs
    near stock step the rate by ~20-40 ppm (e.g. 2131 x 1115 = 99.9973 Hz, the PC's 100 fps in the
    goggles' clock). The bridge (`goggles-mods/bridge/genlock.inc`) measures push->latch of every
    frame (1 s circular means), fits the slide to get the PC's rate, sets the closest pair, and
    moves the phase (one more change) when frames land outside 3.6-8.0 ms before the refresh.
    Stock timing is put back on exit; nothing is stored, nothing in /system. Test-pattern stream
    paced at exactly 100 Hz on the PC, 8 min (`display_latency.py --source test`):
    - before: push->latch walks 3-11 ms; every ~12 s a burst of 20-30 ms refreshes (repeat+skip).
    - after: locked in ~50 s (5 changes), then none for 7 min; push->latch p50 4.9-7.5 ms;
      refresh interval p95 10.3-10.7 ms in all 139 windows after lock (0 above 12 ms). Single
      20 ms intervals remain in about a quarter of the 3 s windows: the Python test source's own
      jitter on the PC, not drift. End to end: total p50/p95/p99 9.1/11.4/12.0 ms.
    `EYEPIECE_GENLOCK=0` on the bridge turns it off.
27. **Any monitor on the direct path: GPU scale.** Desktop Duplication -> own copy -> D3D11 video
    processor (`VideoProcessorBlt`, vtable 53) -> 1920x1080 BGRA -> staging. 4K (3840x2160) monitor,
    4 s: present -> picture ready p50/p95/p99 1.26/3.76/4.06 ms scaled, against 2.86/7.94/8.71 ms
    copying the full 4K picture out; present -> encoded HEVC 80 frame 5.1/5.7/6.8 ms, the same as
    a 1080p monitor. Aspect kept (ultrawide/16:10 get bars).
28. **One frame cap for every sim: the NVIDIA driver.** Global profile setting 0x10835002 (Frame
    Rate Limiter V3, the Control Panel's "Max Frame Rate") through nvapi DRS, set to 100 while the
    app runs and put back on exit. TRYP FPV with its own limit at 0: about 1350 screen updates/s
    without, about 107/s with it (the rest of the desktop adds a few). Read by the game at launch.
29. **Sharper non-1080p monitors: Lanczos-3 compute shader instead of the video processor.**
    Fixed 4K test image (HUD text, thin lines, zone plate) against a CPU Lanczos-3 reference:
    | scaler | PSNR vs reference | sharpness (ref 99.5) | GPU per 4K frame |
    |---|---|---|---|
    | D3D11 video processor (1.4.x) | 22.5 dB | 122.9 (aliasing: false stripes) | 0.26 ms |
    | Lanczos-2 shader | 30.8 dB | 91.5 (a bit soft) | 0.27 ms |
    | **Lanczos-3 shader (new default)** | **53.3 dB** | 99.6 | 0.51 ms |
    The video processor's extra "sharpness" is aliasing: stripes that are not in the picture, which
    crawl in motion and cost encoder bits. The shader is compiled at start with d3dcompiler_47
    (part of Windows); if that fails the video processor is used. `SHRAMKO_SCALER=vp` forces it.
30. **Keyframes only when the goggles need one.** A real flight (`fly-3`, 220k frames, keyframe every
    1 s): keyframes 71 kB against 13 kB, cable p50 4.4 vs 2.2 ms, total p50 12.4 vs 9.0 ms: a
    3.4 ms hitch once a second (and a sharpness "pulse" under the rate cap). The bridge only needs
    a keyframe at start, after a queue overflow or a decode error, and it knows when (g_need_key).
    Now it says so (`EP_KEYREQ` 0x86, at most 5/s while it waits) and the PC makes the next frame
    a keyframe; regular keyframes then come every 10 s only. A bridge that never asks keeps the
    1 s keyframes. Recovery after an overflow: next frame instead of up to 1 s.
31. **NV12 on the graphics card: about 1 ms less per frame.** NVENC fed BGRA converts to YUV
    itself; measured on solid colours it is BT.601 limited range (red -> Y 81, U 90, V 240),
    stream labelled bt470bg/tv. A compute shader now does the same maths (2x2 chroma average)
    after the scaler or on the 1080p picture, and NV12 goes to the encoder. Synthetic 1080p
    frames: readback 0.67 -> 0.32 ms (8 -> 3 MB), encode 2.11 -> 1.46 ms (p50). Colours equal to
    NVENC's within 1 code value on both paths (tests/test_nv12.py), labels unchanged. If the
    shader can't be made, BGRA as before.

## `--low-latency` (what it picks)

| Monitor that is captured | Hand-over | Screen polling | Pacing | Scale | Bitrate (NVIDIA) |
|---|---|---|---|---|---|
| refresh = 100 Hz | FLV | 240 Hz | passthrough + `rate_gate` (max 100/s) | processor | 60 Mbit/s |
| any other refresh rate | FLV | 240 Hz | cfr 100 fps | processor | 60 Mbit/s |

`--gpu-direct` is left out (it built up a 50-100 ms backlog in the sim, see the commit log).

Encoder output to goggles decode, ms p50/p95/p99, moving picture on monitor 2 (row 11):
**8.3 / 9.5 / 10.8**, 0 drops. Plus 6 ms on the goggles' display (finding 15).
Original pipeline on the same picture (row 12b): 18.2 / 29.9 / 43.3, with frames arriving in bursts.
Not the default yet: it becomes the default after a racing-sim session and the camera test.

## 32. Mouse pointer in the direct (NV12) path — 1.5.1

Desktop Duplication hands over the pointer apart from the picture, so 1.5.0's direct path
showed no mouse in the goggles. Now the pointer shape (GetFramePointerShape; monochrome, colour
and masked-colour types converted to BGRA+alpha) goes into a 256x256 texture, and the NV12 shader
blends it in at its monitor position (mapped through the scaler's fit rectangle). A mouse move on
a still screen re-runs only the shader on the last picture (no new copy), so the pointer moves
smoothly even on menus. Cost: one texture lookup per pixel inside a small rectangle, unmeasurable.
Tests: tests/test_pointer.py (shape formats, position on the 1080p and the 4K path, move, hide).

## 33. Goggles get their own screen back when the PC app closes — 1.5.2

Closing the PC app left the bridge running on the goggles (waiting screen on VIDEO0, DJI's GUI
hidden), so DJI's screen and Real View (double-tap) stayed blocked until a reboot. Now the bridge
starts with `-X 30` (quits after 30 s with no PC connected; tested on the goggles with -X 8: exits,
log "no PC for 8 s") and the app sends it SIGTERM on exit (window closed too). Real View *while*
streaming is separate: still covered by the bridge, being investigated.

## 34. A sim left open when the app closes gets its own frame limit back — 1.5.3

Seen live: Uncrashed was still open when the app closed. restore() wrote the pilot's
FrameRateLimit=0, but the game keeps settings in memory and saved 100 again (changing resolution,
quitting). The next app start then read 100 as the pilot's own value. Now restore() checks
whether the sim runs: if so, a hidden helper (PowerShell, plain .NET calls, no modules) waits for
the sim to close and writes the value back ~3 s later, and the value stays noted in simcaps.json
so the next start still knows it. Tested: helper waits while the process runs, writes 4 s after
it ends; CRLF kept (.NET's `$` doesn't match before `\r`: pattern ends `(?=\r?$)`).
Also found: an old per-game NVIDIA profile (Max Frame Rate 100 on uncrashed-win64-shipping.exe,
set by hand on 2026-12-02) capped the game whatever the app did; removed. The app itself only ever
touches the global profile.
35. **Display sync in real flights: off by default (1.5.4).** A real Uncrashed session on 1.5.3
    (2026-12-07, ~11 min, goggles log): the PC's frame times jitter far more than the paced test
    pattern of finding 26, the phase fit kept reading "not steady" (R 0.3-0.5) and genlock moved the
    panel timing 29 times, sometimes twice within 6 s. Each change is one long refresh (~27 ms): the
    pilot felt it as stutter and lag ("unraceable"). The bridge now starts with EYEPIECE_GENLOCK=0;
    SHRAMKO_GENLOCK=1 on the PC turns it back on for tests. Upstream draft PR #172 needs this result.
