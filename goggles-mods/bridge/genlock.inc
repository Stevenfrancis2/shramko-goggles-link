/* SPDX-License-Identifier: AGPL-3.0-or-later
 * genlock: make the goggles' panel refresh at the PC's frame rate, with each frame arriving a
 * fixed time before the refresh that shows it (Shramko Goggles Link, SteFPV racing build).
 * Included by dispout.c.
 *
 * Why: the panel free-runs at 237.6 MHz / (2135 x 1112) = 100.079 Hz while the PC sends 100.000
 * frames/s by its own clock, so the frame-to-refresh phase slides a whole refresh every ~12 s and
 * each crossing shows frames twice / skips them (judder). Variable refresh (qsync) and
 * frame-triggered scanout (dsync) are refused by this firmware (-1009), but the panel timing
 * (htotal/vtotal via duss_hal_display_timing_detail_set) can be changed at runtime.
 *
 * Measured on the goggles (docs/LATENCY.md, finding 26):
 *   - each timing change restarts the panel's frame: one long refresh (~20 ms), so the timing is
 *     changed rarely, never nudged continuously;
 *   - a change does not restart the refreshes at the call: it moves the phase back by a nearly
 *     fixed amount (~2.7 ms, the long refresh), whatever the moment of the call;
 *   - htotal/vtotal pairs near stock give rates in ~20 ppm steps;
 *   - a hitch on the PC (a sim's long frame) moves the PC's phase, so the phase is watched.
 * Loop: measure the phase slide (push->latch of every frame, 1 s circular means) -> PC rate in the
 * goggles' clock (segments pooled, longer ones weigh much more) -> keep the panel on the pair
 * closest to that rate. When the phase sits outside the window [lo, lo + 4.4] (frames arriving too
 * close to the refresh -> repeats/skips, or waiting too long) for two windows in a row, change the
 * timing once (phase -2.7 ms, measured and learned), measure, repeat. Stock timing comes back on
 * exit (a dji_glasses restart resets it too). Nothing is stored. EYEPIECE_GENLOCK=0 turns it off,
 * EYEPIECE_GENLOCK=<ms> sets the low end of the window (default 3.6: frames need ~2.5 ms).
 */
#include <math.h>

#define GL_WIN_US     1000000      /* phase window                                     */
#define GL_SETTLE_US  1500000      /* ignore this long after a timing change           */
#define GL_MIN_WIN    8            /* windows needed for a slope                       */
#define GL_HIST       240          /* windows kept per segment                         */
#define GL_MIN_GAP_US 20000000     /* no correction more often than this               */

typedef struct {
    int on, state;                 /* 0 measure, 2 locked, 3 PC rate out of range        */
    double target;                 /* ms push->latch                                     */
    uint8_t base[64], cur[64];
    uint32_t clk_khz, h0, v0, h, v;
    double sc, ss; int wn; uint64_t w_start;
    double ht[GL_HIST], hp[GL_HIST]; int hn; double unwrapped, last; int have_last;
    uint64_t t_change, t_status;
    double f_seg;                  /* PC rate from the current segment                   */
    double pool_f, pool_w;         /* PC rate pooled over finished segments               */
    double shift;                  /* phase moves back this much per timing change (ms)   */
    double before;                 /* phase when the last change was asked for            */
    int calibrate, bad;
    int pending, changes;
} genlock_t;

static genlock_t G;
static void *g_gl_disp;            /* VOP 0, for restore on exit/crash                   */
static int (*gl_get)(void *disp, void *buf);
static int (*gl_set)(void *disp, void *buf);

static double gl_fps(uint32_t h, uint32_t v) { return G.clk_khz * 1000.0 / ((double)h * v); }
static double gl_period_ms(void) { return 1000.0 / gl_fps(G.h, G.v); }

static double gl_wrap(double x, double p) {          /* into (-p/2, p/2] */
    while (x > p / 2) x -= p;
    while (x <= -p / 2) x += p;
    return x;
}

static void gl_init(void *hal, void *disp) {
    memset(&G, 0, sizeof G);
    const char *e = getenv("EYEPIECE_GENLOCK");
    if (e && !strcmp(e, "0")) { vlog("genlock: off (EYEPIECE_GENLOCK=0)"); return; }
    G.target = e ? atof(e) : 3.6;                   /* window low end; high end + 4.4 */
    if (G.target < 1.0 || G.target > 6.0) G.target = 3.6;
    *(void **)&gl_get = dlsym(hal, "duss_hal_display_timing_detail_get");
    *(void **)&gl_set = dlsym(hal, "duss_hal_display_timing_detail_set");
    if (!gl_get || !gl_set) { vlog("genlock: timing calls missing, off"); return; }
    int r = gl_get(disp, G.base);
    uint32_t *u = (uint32_t *)G.base;
    /* layout (seen with timing_detail_get): clk kHz, hdisp, hsync_start, hsync_end, htotal,
     * hskew, vdisp, vsync_start, vsync_end, vtotal */
    if (r || u[1] != 1920 || u[6] != 1080 || u[0] < 100000 || u[0] > 400000 ||
        u[4] < 2000 || u[4] > 2300 || u[9] < 1090 || u[9] > 1200) {
        vlog("genlock: unexpected panel timing (r %d: %u %u %u %u), off", r, u[0], u[1], u[4], u[9]);
        return;
    }
    G.clk_khz = u[0]; G.h = u[4]; G.v = u[9];
    memcpy(G.cur, G.base, sizeof G.cur);
    /* Goggles 3 panel (seeya 0.49"): stock is 2135 x 1112. A bridge killed hard leaves a matched
     * timing behind; take stock as the reference and as what to restore. */
    if (u[0] == 237600 && abs((int)u[4] - 2135) <= 15 && abs((int)u[9] - 1112) <= 10) {
        if (u[4] != 2135 || u[9] != 1112) G.changes = 1;     /* restore on exit even if unchanged */
        u[4] = 2135; u[9] = 1112;
    }
    G.h0 = u[4]; G.v0 = u[9];
    G.shift = 2.7;
    g_gl_disp = disp;
    G.on = 1;
    G.t_change = now_us();
    vlog("genlock: on, panel %ux%u total @ %u kHz = %.4f Hz, frames %.1f-%.1f ms before refresh",
         G.h0, G.v0, G.clk_khz, gl_fps(G.h0, G.v0), G.target, G.target + 4.4);
}

/* timing closest to fps, in a small range around stock (porch changes only) */
static void gl_pick(double fps, uint32_t *bh, uint32_t *bv) {
    double best = 1e9;
    for (uint32_t h = G.h0 - 8; h <= G.h0 + 12; h++)
        for (uint32_t v = G.v0 - 2; v <= G.v0 + 6; v++) {
            double d = fabs(gl_fps(h, v) - fps);
            if (d < best) { best = d; *bh = h; *bv = v; }
        }
}

/* best PC rate: finished segments pooled with the current one, weight ~ windows^3 */
static double gl_rate(void) {
    double w = G.hn >= GL_MIN_WIN ? pow((double)G.hn, 3) : 0;
    if (G.pool_w + w <= 0) return 0;
    return (G.pool_f * G.pool_w + G.f_seg * w) / (G.pool_w + w);
}

static void gl_request(const char *why, double phase) {
    double f = gl_rate();
    uint32_t h = G.h, v = G.v;
    if (f > 0) gl_pick(f, &h, &v);
    if (G.hn >= GL_MIN_WIN) {                      /* this segment's estimate joins the pool */
        double w = pow((double)G.hn, 3);
        G.pool_f = (G.pool_f * G.pool_w + G.f_seg * w) / (G.pool_w + w);
        G.pool_w += w;
    }
    uint32_t *u = (uint32_t *)G.cur;
    u[4] = h; u[9] = v;
    vlog("genlock: %s (phase %.2f ms): %ux%u -> %ux%u (%.4f -> %.4f Hz), PC %.4f Hz", why, phase,
         G.h, G.v, h, v, gl_fps(G.h, G.v), gl_fps(h, v), f);
    G.before = phase;
    G.h = h; G.v = v;
    G.pending = 1;
}

static void gl_reset_history(uint64_t t) {
    G.hn = 0; G.have_last = 0; G.unwrapped = 0; G.t_change = t; G.wn = 0; G.sc = G.ss = 0;
}

/* slope of the unwrapped phase in ms per s (least squares) */
static int gl_slope(double *s) {
    if (G.hn < GL_MIN_WIN) return 0;
    double mt = 0, mp = 0, num = 0, den = 0;
    for (int i = 0; i < G.hn; i++) { mt += G.ht[i]; mp += G.hp[i]; }
    mt /= G.hn; mp /= G.hn;
    for (int i = 0; i < G.hn; i++) {
        num += (G.ht[i] - mt) * (G.hp[i] - mp);
        den += (G.ht[i] - mt) * (G.ht[i] - mt);
    }
    if (den <= 0) return 0;
    *s = num / den;
    return 1;
}

/* one finished window: phase = circular mean of push->latch (ms), conc = how steady (0..1) */
static void gl_window(uint64_t t, double phase, double conc) {
    double P = gl_period_ms();
    if (conc < 0.6) {                                /* not a steady ~100 fps stream */
        if (G.hn) vlog("genlock: phase not steady (R %.2f), measuring again", conc);
        gl_reset_history(t); G.t_change = t - GL_SETTLE_US;
        return;
    }
    if (G.calibrate) {                               /* how far the last change moved the phase */
        double meas = fmod(G.before - phase + 4 * P, P);
        G.shift = fmod(G.shift + 0.3 * gl_wrap(meas - G.shift, P) + 2 * P, P);
        G.calibrate = 0;
    }
    if (G.have_last) G.unwrapped += gl_wrap(phase - G.last, P);
    else G.unwrapped = phase;
    G.last = phase; G.have_last = 1;
    if (G.hn == GL_HIST) {
        memmove(G.ht, G.ht + 1, (GL_HIST - 1) * sizeof(double));
        memmove(G.hp, G.hp + 1, (GL_HIST - 1) * sizeof(double));
        G.hn--;
    }
    G.ht[G.hn] = t / 1e6; G.hp[G.hn] = G.unwrapped; G.hn++;
    double s = 0;
    int have = gl_slope(&s);
    double fp = gl_fps(G.h, G.v);
    /* lat changes by (Tp - Ts) per frame: slide = (fs / fp - 1) * 1000 ms per s */
    if (have) G.f_seg = fp * (1 + s / 1000.0);
    int out = !(phase >= G.target && phase <= G.target + 4.4);   /* outside the window */
    G.bad = out ? G.bad + 1 : 0;
    if (t - G.t_status > 10000000) {
        G.t_status = t;
        vlog("genlock: state %d, phase %.2f ms%s (R %.2f), slide %+.3f ms/s, panel %.4f Hz, "
             "PC %.4f Hz, shift %.2f, changes %d", G.state, phase, out ? " OUT" : "", conc, s, fp, gl_rate(),
             G.shift, G.changes);
    }
    double f = gl_rate();
    if (G.state == 0 && !have) return;               /* first: learn the PC's rate */
    if (f > 0 && fabs(f / gl_fps(G.h0, G.v0) - 1) > 0.004) {
        if (G.state != 3) vlog("genlock: PC rate %.3f Hz too far from the panel's, timing left alone", f);
        G.state = 3;
        return;
    }
    if (G.state == 3) G.state = 0;
    if (G.state == 0) {
        gl_request("match", phase);
        G.state = 2;
    } else if (G.bad >= 2 && conc >= 0.8) {
        gl_request("move phase", phase);
        G.bad = 0;
    } else if (G.hn >= 30 && t - G.t_change > GL_MIN_GAP_US && fabs(s) > 0.02) {
        /* still sliding > 0.02 ms/s (1.2 ms a minute) after 30 s: switch only to a pair that is
         * clearly better; neighbouring pairs are ~20-40 ppm apart and the estimate has noise */
        uint32_t h = G.h, v = G.v;
        gl_pick(f, &h, &v);
        if ((h != G.h || v != G.v) && fabs(gl_fps(h, v) - f) < 0.5 * fabs(fp - f)) gl_request("rate", phase);
    }
}

/* every latched frame (called under o->mu): lat_us = push -> refresh that latched it */
static void gl_sample(uint64_t t, uint32_t lat_us) {
    if (!G.on || G.pending) return;
    if (t < G.t_change + GL_SETTLE_US) return;
    double P = gl_period_ms(), l = lat_us / 1000.0;
    if (l > 3 * P) return;                           /* stall, not a phase */
    double a = 2 * M_PI * fmod(l, P) / P;
    if (!G.wn) G.w_start = t;
    G.sc += cos(a); G.ss += sin(a); G.wn++;
    if (t - G.w_start >= GL_WIN_US) {
        double conc = sqrt(G.sc * G.sc + G.ss * G.ss) / G.wn;
        double ph = atan2(G.ss, G.sc);
        if (ph < 0) ph += 2 * M_PI;
        int n = G.wn;
        G.wn = 0; G.sc = G.ss = 0;
        if (n >= 30) gl_window(t, ph * P / (2 * M_PI), conc);
    }
}

/* from the push thread, right after a frame was pushed (never from the display callback) */
static void gl_apply(uint64_t t_push) {
    (void)t_push;
    if (!G.on || !G.pending) return;
    int r = gl_set(g_gl_disp, G.cur);
    G.pending = 0; G.changes++;
    G.calibrate = 1;
    gl_reset_history(now_us());
    if (r) { vlog("genlock: timing_detail_set -> %d, off", r); G.on = 0; }
}

static void dispout_timing_restore(void) {
    void *d = g_gl_disp;
    if (!d || !gl_set) return;
    g_gl_disp = NULL;
    if (G.changes) gl_set(d, G.base);
}
