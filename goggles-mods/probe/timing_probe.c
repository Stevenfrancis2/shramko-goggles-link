// SPDX-License-Identifier: AGPL-3.0-or-later
/* timing_probe: read (and optionally nudge) the goggles' panel timing through DJI's display HAL.
 * Runtime only: nothing is written to flash; a reboot restores the stock timing.
 *   timing_probe get                 hexdump timing_get / timing_detail_get
 *   timing_probe set OFF VAL         timing_detail_get, write u32 VAL at byte OFF, timing_detail_set
 * Part of Shramko Goggles Link (AGPL-3.0-or-later). */
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static int (*device_open)(const char *, void *, void **);
static int (*display_open)(void *, void **, uint8_t);
static int (*display_close)(void *);
static int (*timing_get)(void *, void *);
static int (*detail_get)(void *, void *);
static int (*detail_set)(void *, void *);

static void dump(const char *t, const uint8_t *b, int n) {
    int end = n;
    while (end > 0 && b[end - 1] == 0xAA) end--;
    printf("%s (%d bytes changed region):\n", t, end);
    for (int i = 0; i < end; i += 16) {
        printf("  %03x:", i);
        for (int j = i; j < i + 16 && j < end; j++) printf(" %02x", b[j]);
        printf("  |");
        for (int j = i; j < i + 16 && j < end; j += 4) printf(" %u", *(const uint32_t *)(b + j));
        printf("\n");
    }
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    void *h = dlopen("libduml_hal.so", RTLD_NOW | RTLD_GLOBAL);
    if (!h) { printf("dlopen: %s\n", dlerror()); return 1; }
    *(void **)&device_open = dlsym(h, "duss_hal_device_open");
    *(void **)&display_open = dlsym(h, "duss_hal_display_open");
    *(void **)&display_close = dlsym(h, "duss_hal_display_close");
    *(void **)&timing_get = dlsym(h, "duss_hal_display_timing_get");
    *(void **)&detail_get = dlsym(h, "duss_hal_display_timing_detail_get");
    *(void **)&detail_set = dlsym(h, "duss_hal_display_timing_detail_set");
    if (!device_open || !display_open || !detail_get || !detail_set) { printf("missing symbols\n"); return 1; }
    typedef struct { const char *name; void *attach; void *detach; void *priv; } hal_dev_t;
    int (*initialize)(hal_dev_t *) = dlsym(h, "duss_hal_initialize");
    static hal_dev_t devs[2];
    devs[0] = (hal_dev_t){ "/dev/dji_display", dlsym(h, "duss_hal_attach_disp"), dlsym(h, "duss_hal_detach_disp"), NULL };
    if (!initialize || !devs[0].attach) { printf("no initialize/attach_disp\n"); return 1; }
    int ri = initialize(devs);
    if (ri) { printf("initialize %d\n", ri); return 1; }
    uint32_t zero = 0; void *dev = NULL, *disp = NULL;
    int r = device_open("/dev/dji_display", &zero, &dev);
    if (r) { printf("device_open %d\n", r); return 1; }
    int vop = getenv("VOP") ? atoi(getenv("VOP")) : 0;
    r = display_open(dev, &disp, (uint8_t)vop);
    if (r) { printf("display_open %d\n", r); return 1; }
    static uint8_t a[4096], b[4096];
    memset(a, 0xAA, sizeof a); memset(b, 0xAA, sizeof b);
    printf("opened disp=%p\n", disp);
    if (getenv("TG") && timing_get) { r = timing_get(disp, a); printf("timing_get -> %d\n", r); if (!r) dump("timing", a, 512); }
    r = detail_get(disp, b); printf("timing_detail_get -> %d\n", r);
    if (!r) dump("detail", b, 512);
    if (argc >= 4 && !strcmp(argv[1], "set") && !r) {
        int off = (int)strtol(argv[2], NULL, 0); uint32_t val = (uint32_t)strtoul(argv[3], NULL, 0);
        uint32_t old; memcpy(&old, b + off, 4);
        memcpy(b + off, &val, 4);
        r = detail_set(disp, b);
        printf("set u32 @0x%x: %u -> %u : timing_detail_set -> %d\n", off, old, val, r);
    }
    if (argc >= 5 && !strcmp(argv[1], "toggle") && !r) {   /* toggle OFF A B N: alternate every second */
        int off = (int)strtol(argv[2], NULL, 0); uint32_t va = strtoul(argv[3], NULL, 0), vb = strtoul(argv[4], NULL, 0);
        int n = argc > 5 ? atoi(argv[5]) : 10;
        for (int i = 0; i < 2 * n; i++) {
            uint32_t v = (i & 1) ? va : vb; memcpy(b + off, &v, 4);
            struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
            int rr = detail_set(disp, b);
            clock_gettime(CLOCK_MONOTONIC, &t1);
            printf("set %u -> %d in %.2f ms\n", v, rr, (t1.tv_sec - t0.tv_sec) * 1e3 + (t1.tv_nsec - t0.tv_nsec) / 1e6);
            sleep(1);
        }
    }
    if (argc >= 4 && !strcmp(argv[1], "dsync")) {          /* dsync MODE LINES: init, report, deinit */
        int (*dinit)(void *, void *, int) = dlsym(h, "duss_hal_display_dsync_init");
        int (*ddeinit)(void *) = dlsym(h, "duss_hal_display_dsync_deinit");
        uint8_t cfg[32] = {0}; cfg[0] = (uint8_t)atoi(argv[2]);
        int rr = dinit ? dinit(disp, cfg, atoi(argv[3])) : -9999;
        printf("dsync_init mode %d lines %d -> %d\n", cfg[0], atoi(argv[3]), rr);
        if (!rr && ddeinit) { sleep(2); printf("dsync_deinit -> %d\n", ddeinit(disp)); }
    }
    if (getenv("CLOSE")) display_close(disp);
    return 0;
}
