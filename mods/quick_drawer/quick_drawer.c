/* QuickDrawer.mod (SMOD v2 + 6-row SMNU, pure BUS1 v3) -- ILCE-7C FW 2.03 (a7c_203)
 * Author / contributor: taylptrsn
 *
 * Interactive Z7 overlay drawer for ILCE-7C FW 2.03:
 *   - Fn Double-Tap (350/500/650 ms, default 500 ms; 1st press stays stock ViewFnMenu)
 *   - 3-pose bezel swipe via BUS1 v3 raw_input_subscribe (Auto 3-Pose | Right Only | Off),
 *     gated fail-closed on query_panel_dev()==1, >=500 ms EVF->LCD holdoff, open panel,
 *     live view and RAW_INPUT+BKUP_OVR v3 capability (old/partial cores disabled)
 *   - Glove Hold C (500 ms, coordinated with ButtonShift via early modal_owner claim)
 *   - 2x4 Page 1/Page 2 tiles, modal_owner ownership, 12 s idle auto-close
 *   - opt-in 3-Domain Split observer (ui_drain marshaled, frozen while REC/S1/S2 active)
 *
 * Deliberately fail-closed/offline-verified:
 *   - @M00B / Eye-AF / APS-C tiles stay hidden (no A7C firmware proof)
 *   - IBIS mm and CIZ have no verified A7C BKID/model mapping and never write unverified data
 *   - Profiles / Capture Arm use BUS1 UI API only when present, otherwise local state only
 *
 * Log: /tmp_bt/mods/quick_drawer.log (<= 8 KiB)
 * Verification: ILCE-7C FW 2.03 offline / Unicorn-verified only (physical test pending).
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

#define QD_MAGIC        0x44575155u /* "QUWD" */
#define QD_MAX_OSD_MAPS 8u
#define QD_LOG_PATH     "/tmp_bt/mods/quick_drawer.log"
#define QD_LOG_MAX      8192

/* Sony RGBA4444 little-endian: [15:12]=R [11:8]=G [7:4]=B [3:0]=A */
#define QD_BG           0x112Eu /* alpha 0xE */
#define QD_BG_HEADER    0x224Fu
#define QD_TILE_BG      0x223Eu
#define QD_TILE_SEL     0x336Fu
#define QD_BORDER       0x88AFu
#define QD_TEXT         0xFFFFu
#define QD_TEXT_DIM     0xCCCFu
#define QD_ACCENT       0xFF2Fu
#define QD_ALPHA_MASK   0x000Fu

/* ILCE-7C FW 2.03 key event IDs (verified in EShutterSpeed/CineHUD) */
#define QD_KEY_S1_P_A   0x15010022u
#define QD_KEY_S1_R_A   0x15010021u
#define QD_KEY_S1_P_B   0x15010232u
#define QD_KEY_S1_R_B   0x15010231u
#define QD_KEY_S1_P_C   0x15010292u
#define QD_KEY_S1_R_C   0x15010291u
#define QD_KEY_S2_P     0x15010032u
#define QD_KEY_S2_R     0x15010031u
#define QD_KEY_CENTER_P 0x15010042u
#define QD_KEY_CENTER_R 0x15010041u
#define QD_KEY_UP_P     0x15010052u
#define QD_KEY_UP_R     0x15010051u
#define QD_KEY_DOWN_P   0x15010062u
#define QD_KEY_DOWN_R   0x15010061u
#define QD_KEY_RIGHT_P  0x15010072u
#define QD_KEY_RIGHT_R  0x15010071u
#define QD_KEY_LEFT_P   0x15010082u
#define QD_KEY_LEFT_R   0x15010081u
#define QD_KEY_PLAY_P   0x150100D2u
#define QD_KEY_PLAY_R   0x150100D1u
#define QD_KEY_FN_P     0x15010102u
#define QD_KEY_FN_R     0x15010101u
#define QD_KEY_MENU_P   0x150100F2u
#define QD_KEY_MENU_R   0x150100F1u
#define QD_KEY_TRASH_P  0x150100E2u
#define QD_KEY_TRASH_R  0x150100E1u
#define QD_KEY_REC_P    0x150104C2u
#define QD_KEY_REC_R    0x150104C1u
#define QD_KEY_MODE     0x15070050u
#define QD_KEY_WHEEL_CW 0x1507004Au
#define QD_KEY_WHEEL_CCW 0x1507004Bu
#define QD_KEY_DIAL_CW  0x1507003Au
#define QD_KEY_DIAL_CCW 0x1507003Bu
#define QD_HINGE_A      0x15070400u
#define QD_HINGE_B      0x15070410u
#define QD_HINGE_CLOSE  0x15070420u
#define QD_HINGE_C      0x15070430u

#define QD_BKID_OUTPUT_AUTO 0x01070795u
#define QD_BKID_OUTPUT_MON  0x010708E0u
#define QD_UI_API_MAGIC     0x31304955u /* "UI01" */

#define QD_TIMEOUT_MS       12000u
#define QD_LCD_HOLDOFF_MS   500u
#define QD_GLOVE_MS         500u
#define QD_SWIPE_DIST       72
#define QD_SWIPE_MAX_MS     350u

typedef struct {
    uint32_t magic;               /* +0x00 */
    uint8_t  cfg[8];              /* +0x04: SMNU config (bss off 4) */
    uint32_t self_base;           /* +0x0C */
    uint32_t bus_api_va;          /* +0x10 */
    uint32_t ui_api_va;           /* +0x14 */
    int32_t  ev_h;                /* +0x18 */
    int32_t  rnd_h;               /* +0x1C */
    int32_t  raw_h;               /* +0x20 */
    int32_t  touch_h;             /* +0x24 */
    int32_t  drain_h;             /* +0x28 */
    volatile uint32_t active;     /* +0x2C */
    volatile uint32_t open;       /* +0x30 */
    uint32_t page;                /* +0x34 */
    uint32_t saved_page;          /* +0x38 */
    uint32_t pose;                /* +0x3C: 0 right / 1 left / 2 closed */
    uint32_t sel;                 /* +0x40: selected tile 0..7 */
    uint32_t opened_ms;           /* +0x44 */
    uint32_t last_input_ms;       /* +0x48 */
    uint32_t fn_arm;              /* +0x4C */
    uint32_t fn_press_ms;         /* +0x50 */
    uint32_t c_claim;             /* +0x54 */
    uint32_t c_fired;             /* +0x58 */
    uint32_t c_press_ms;          /* +0x5C */
    uint32_t swipe_track;         /* +0x60 */
    int32_t  swipe_x0;            /* +0x64 */
    int32_t  swipe_y0;            /* +0x68 */
    uint32_t swipe_ms;            /* +0x6C */
    uint32_t swipe_edge;          /* +0x70: 1 right, 2 left */
    uint32_t s1_held;             /* +0x74 */
    uint32_t s2_held;             /* +0x78 */
    uint32_t rec_busy;            /* +0x7C */
    uint32_t last_panel_dev;      /* +0x80 */
    uint32_t lcd_hold_until_ms;   /* +0x84 */
    uint32_t render_hits;         /* +0x88 */
    uint32_t draw_px;             /* +0x8C */
    uint32_t osd_map_count;       /* +0x90 */
    uint32_t tile_state[8];       /* +0x94..0xB3 */
    uint32_t ibis_mm;             /* +0xB4 */
    uint32_t domain_state;        /* +0xB8 */
    uint32_t domain_pending;      /* +0xBC */
    uint32_t domain_applied;      /* +0xC0 */
    uint32_t profile;             /* +0xC4 */
    uint32_t wheel_lock;          /* +0xC8 */
    uint32_t flag_180;            /* +0xCC */
    uint32_t red_tally;           /* +0xD0 */
    uint32_t capture_arm;         /* +0xD4 */
    uint32_t has_m00b;            /* +0xD8: always 0 until PR 2.1 proof */
    uint32_t bad_cfg;             /* +0xDC */
    uint32_t log_count;           /* +0xE0 */
    uint32_t osd_map_pa[QD_MAX_OSD_MAPS]; /* +0xE4 */
    uint32_t osd_map_va[QD_MAX_OSD_MAPS]; /* +0x104 */
    uint32_t osd_map_sz[QD_MAX_OSD_MAPS]; /* +0x124 */
} QdState;

_Static_assert(__builtin_offsetof(QdState, cfg) == 4u, "SMNU cfg offset must be 4");
_Static_assert(__builtin_offsetof(QdState, osd_map_pa) == 0xE4u, "state layout");
_Static_assert(sizeof(QdState) <= 1024u, "fits --bss 1024");

/* Place this marker first in .text.arri_life so its address is the load base. */
__attribute__((section(".text.arri_life"), noinline, used, visibility("hidden")))
static void qd_base_marker(void) {
    __asm__ volatile("" ::: "memory");
}

static inline long qd_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static uint32_t qd_self_base(void) {
    uint32_t a = (uint32_t)(uintptr_t)&qd_base_marker;
    return a & ~0xFFFu;
}

static void qd_memset(void *dst, uint8_t v, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    while (n--) *d++ = v;
}

static uint32_t qd_now_ms(void) {
    uint32_t ts[2];
    ts[0] = 0u;
    ts[1] = 0u;
    if (qd_sc3(263 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)ts, 0) < 0)
        return 1u;
    uint32_t ms = ts[0] * 1000u + (uint32_t)(((uint64_t)ts[1] * 4295ULL) >> 32);
    return ms ? ms : 1u;
}

static void qd_log(const char *tag, uint32_t val) {
    char buf[56];
    uint32_t n = 0u;
    while (tag[n] && n < 28u) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        uint32_t nib = (val >> s) & 0xFu;
        buf[n++] = (char)(nib < 10u ? ('0' + nib) : ('a' + (nib - 10u)));
    }
    buf[n++] = '\n';
    long fd = qd_sc3(5 /* open */, (long)QD_LOG_PATH,
                     01 | 0100 | 02000 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        long sz = qd_sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
        if (sz >= QD_LOG_MAX) {
            qd_sc3(6 /* close */, fd, 0, 0);
            fd = qd_sc3(5 /* open */, (long)QD_LOG_PATH,
                        01 | 0100 | 01000 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
        }
        if (fd >= 0) {
            qd_sc3(4 /* write */, fd, (long)buf, (long)n);
            qd_sc3(6 /* close */, fd, 0, 0);
        }
    }
}

static QdState *qd_state(void) {
    uint32_t ptr;
    __asm__ volatile(
        ".align 2\n"
        "adr %0, 3f\n"
        "b 2f\n"
        "3:\n"
        ".word _qd_bss_end - 3b\n"
        "2:\n"
        : "=r"(ptr)
    );
    uint32_t rel = *(const volatile uint32_t *)ptr;
    return (QdState *)(ptr + rel);
}

__attribute__((visibility("default")))
void qd_cfg(int idx) {
    (void)idx;
    QdState *st = qd_state();
    if (st->magic != QD_MAGIC) return;
    /* Sanitize option indices to the SMNU option counts. */
    static const uint8_t counts[8] = { 4u, 3u, 2u, 2u, 3u, 2u, 1u, 1u };
    for (int i = 0; i < 6; i++) {
        if (st->cfg[i] >= counts[i]) st->cfg[i] = 0u;
    }
    if (st->cfg[2] == 0u && st->c_claim && !st->c_fired) {
        st->c_claim = 0u;
        MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
        if (bus && bus->modal_release) (void)bus->modal_release(st->self_base);
    }
    if (st->cfg[1] == 2u) st->swipe_track = 0u;
    qd_log("qd_cfg", st->cfg[0] | ((uint32_t)st->cfg[1] << 8) |
                    ((uint32_t)st->cfg[2] << 16) | ((uint32_t)st->cfg[3] << 24));
}

/* ---- runtime discovery ---- */
static int qd_is_hex(char c, uint32_t *v) {
    if (c >= '0' && c <= '9') { *v = (uint32_t)(c - '0'); return 1; }
    if (c >= 'a' && c <= 'f') { *v = (uint32_t)(c - 'a' + 10); return 1; }
    if (c >= 'A' && c <= 'F') { *v = (uint32_t)(c - 'A' + 10); return 1; }
    return 0;
}

static int qd_parse_hex(const char *s, int *pos, int len, uint32_t *out) {
    uint32_t v = 0u, d = 0u;
    int got = 0;
    while (*pos < len && qd_is_hex(s[*pos], &d)) {
        v = (v << 4) | d;
        (*pos)++;
        got = 1;
    }
    if (got) *out = v;
    return got;
}

static int qd_contains(const char *s, int len, const char *needle) {
    uint32_t nl = 0u;
    while (needle[nl]) nl++;
    if (nl == 0u || len < (int)nl) return 0;
    for (int i = 0; i <= len - (int)nl; i++) {
        uint32_t k = 0u;
        while (k < nl && s[i + (int)k] == needle[k]) k++;
        if (k == nl) return 1;
    }
    return 0;
}

static uint32_t qd_maps_find_lib(const char *needle) {
    long fd = qd_sc3(5 /* open */, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return 0u;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t found = 0u;
    long n;
    while (!found && (n = qd_sc3(3 /* read */, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (qd_contains(line, lpos, needle) && qd_contains(line, lpos, "r-xp")) {
                    int p = 0;
                    uint32_t lo = 0u;
                    if (qd_parse_hex(line, &p, lpos, &lo) && lo) {
                        found = lo;
                        break;
                    }
                }
                lpos = 0;
            } else if (lpos < (int)sizeof(line) - 1) {
                line[lpos++] = c;
            }
        }
    }
    qd_sc3(6 /* close */, fd, 0, 0);
    return found;
}

static void qd_probe_osd_maps(QdState *st) {
    long fd = qd_sc3(5 /* open */, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t cnt = 0u;
    long n;
    while ((n = qd_sc3(3 /* read */, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (cnt < QD_MAX_OSD_MAPS && qd_contains(line, lpos, "/dev/stream") &&
                    qd_contains(line, lpos, "rw-s")) {
                    int p = 0;
                    uint32_t lo = 0u, hi = 0u, off = 0u;
                    if (qd_parse_hex(line, &p, lpos, &lo) && p < lpos && line[p++] == '-' &&
                        qd_parse_hex(line, &p, lpos, &hi) && hi > lo) {
                        while (p < lpos && line[p] == ' ') p++;
                        while (p < lpos && line[p] != ' ') p++;
                        while (p < lpos && line[p] == ' ') p++;
                        if (qd_parse_hex(line, &p, lpos, &off)) {
                            st->osd_map_va[cnt] = lo;
                            st->osd_map_pa[cnt] = off;
                            st->osd_map_sz[cnt] = hi - lo;
                            cnt++;
                        }
                    }
                }
                lpos = 0;
            } else if (lpos < (int)sizeof(line) - 1) {
                line[lpos++] = c;
            }
        }
    }
    qd_sc3(6 /* close */, fd, 0, 0);
    st->osd_map_count = cnt;
}

static void qd_discover(QdState *st) {
    uint32_t tc = qd_maps_find_lib("/libtestcmd.so");
    if (!tc) return;
    uint32_t slot = *(volatile uint32_t *)(uintptr_t)(tc + 0x2800u);
    if (slot < 0x00100000u || (slot & 3u) != 0u) return;
    ShimState *s = (ShimState *)(uintptr_t)slot;
    if (s->magic != MLV2_SHIM_MAGIC) return;
    if (s->bus_api_magic == MLV2_BUS_API_MAGIC && s->bus_api) {
        MlBusApi *bus = (MlBusApi *)s->bus_api;
        if (bus->magic == MLV2_BUS_API_MAGIC) st->bus_api_va = (uint32_t)(uintptr_t)bus;
    }
    if (s->ui_api_magic == QD_UI_API_MAGIC && s->ui_api) {
        st->ui_api_va = (uint32_t)(uintptr_t)s->ui_api;
    }
}

/* ---- BUS1 UI API helpers (optional; gated) ---- */
static int qd_ui_find_mod(QdState *st, const char *name, MlUiApi **out_api) {
    MlUiApi *api = (MlUiApi *)(uintptr_t)st->ui_api_va;
    if (!api || api->magic != QD_UI_API_MAGIC || !api->get_mod) return -1;
    uint32_t n = api->mod_count;
    if (n > 64u) n = 64u;
    MlUiModInfo info;
    for (uint32_t i = 0; i < n; i++) {
        qd_memset(&info, 0, sizeof(info));
        if (api->get_mod(i, &info) != 0) continue;
        int eq = 1;
        for (uint32_t k = 0; k < 31u; k++) {
            char a = info.name[k], b = name[k];
            if (a != b) { eq = 0; break; }
            if (a == 0) break;
        }
        if (eq) { *out_api = api; return (int)i; }
    }
    return -1;
}

static int qd_ui_toggle(QdState *st, const char *name) {
    MlUiApi *api = (MlUiApi *)0;
    int idx = qd_ui_find_mod(st, name, &api);
    if (idx < 0 || !api || !api->toggle_mod) return 0;
    (void)api->toggle_mod((uint32_t)idx);
    return 1;
}

static int qd_ui_set_sub(QdState *st, const char *name, uint32_t sub_idx, uint8_t val) {
    MlUiApi *api = (MlUiApi *)0;
    int idx = qd_ui_find_mod(st, name, &api);
    if (idx < 0 || !api || !api->set_sub_val) return 0;
    return (api->set_sub_val((uint32_t)idx, sub_idx, val) == 0) ? 1 : 0;
}

/* ---- BKUP RAM override helpers (only when BUS1 v3 BKUP_OVR capability is present) ---- */
static int qd_bkup_ok(QdState *st, MlBusApi **out) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || bus->version < 3u || !(bus->caps & MLV2_BUS_CAP_BKUP_OVR) ||
        !bus->bkup_ovr_set || !bus->bkup_ovr_clear) return 0;
    *out = bus;
    return 1;
}

static void qd_apply_output(QdState *st, uint32_t mode) {
    MlBusApi *bus = (MlBusApi *)0;
    if (!qd_bkup_ok(st, &bus)) {
        qd_log("qd_out_nobkup", mode);
        return;
    }
    uint8_t v795 = 0u, v8e0 = 2u;
    if (mode == 1u) { v795 = 1u; v8e0 = 2u; }       /* LCD / Monitor */
    else if (mode == 2u) { v795 = 1u; v8e0 = 1u; }  /* EVF / Finder */
    uint32_t id1 = QD_BKID_OUTPUT_AUTO, id2 = QD_BKID_OUTPUT_MON;
    (void)bus->bkup_ovr_set(st->self_base, id1, &v795, 1u, MLV2_BKUP_OVR_BLOCK_WRITE);
    (void)bus->bkup_ovr_set(st->self_base, id2, &v8e0, 1u, MLV2_BKUP_OVR_BLOCK_WRITE);
    qd_log("qd_out_set", mode);
}

/* ---- drawing ---- */
typedef struct {
    uint32_t x, y, w, h;
} QdRect;

static inline void qd_put(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                          uint32_t x, uint32_t y, uint16_t col) {
    if (x >= w || y >= h) return;
    volatile uint16_t *p = (volatile uint16_t *)(uintptr_t)(va + y * stride) + x;
    *p = col;
}

static void qd_fill(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                    uint32_t x0, uint32_t y0, uint32_t rw, uint32_t rh, uint16_t col) {
    uint32_t x1 = x0 + rw, y1 = y0 + rh;
    if (x1 > w) x1 = w;
    if (y1 > h) y1 = h;
    for (uint32_t y = y0; y < y1; y++) {
        volatile uint16_t *row = (volatile uint16_t *)(uintptr_t)(va + y * stride);
        for (uint32_t x = x0; x < x1; x++) row[x] = col;
    }
}

static void qd_border(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                      uint32_t x0, uint32_t y0, uint32_t rw, uint32_t rh, uint16_t col) {
    for (uint32_t x = x0; x < x0 + rw; x++) {
        qd_put(va, stride, w, h, x, y0, col);
        qd_put(va, stride, w, h, x, y0 + rh - 1u, col);
    }
    for (uint32_t y = y0; y < y0 + rh; y++) {
        qd_put(va, stride, w, h, x0, y, col);
        qd_put(va, stride, w, h, x0 + rw - 1u, y, col);
    }
}

static uint8_t qd_glyph_row(char c, uint32_t row) {
    static const uint8_t glyphs[40][8] = {
        { '0', 0x0E,0x11,0x13,0x15,0x19,0x11,0x0E }, { '1', 0x04,0x0C,0x04,0x04,0x04,0x04,0x0E },
        { '2', 0x0E,0x11,0x01,0x06,0x08,0x10,0x1F }, { '3', 0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E },
        { '4', 0x02,0x06,0x0A,0x12,0x1F,0x02,0x02 }, { '5', 0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E },
        { '6', 0x06,0x08,0x10,0x1E,0x11,0x11,0x0E }, { '7', 0x1F,0x01,0x02,0x04,0x08,0x08,0x08 },
        { '8', 0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E }, { '9', 0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C },
        { 'A', 0x0E,0x11,0x11,0x1F,0x11,0x11,0x11 }, { 'B', 0x1E,0x11,0x11,0x1E,0x11,0x11,0x1E },
        { 'C', 0x0E,0x11,0x10,0x10,0x10,0x11,0x0E }, { 'D', 0x1C,0x12,0x11,0x11,0x11,0x12,0x1C },
        { 'E', 0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F }, { 'F', 0x1F,0x10,0x10,0x1E,0x10,0x10,0x10 },
        { 'G', 0x0E,0x11,0x10,0x17,0x11,0x11,0x0F }, { 'H', 0x11,0x11,0x11,0x1F,0x11,0x11,0x11 },
        { 'I', 0x0E,0x04,0x04,0x04,0x04,0x04,0x0E }, { 'J', 0x07,0x02,0x02,0x02,0x02,0x12,0x0C },
        { 'K', 0x11,0x12,0x14,0x18,0x14,0x12,0x11 }, { 'L', 0x10,0x10,0x10,0x10,0x10,0x10,0x1F },
        { 'M', 0x11,0x1B,0x15,0x15,0x11,0x11,0x11 }, { 'N', 0x11,0x19,0x15,0x13,0x11,0x11,0x11 },
        { 'O', 0x0E,0x11,0x11,0x11,0x11,0x11,0x0E }, { 'P', 0x1E,0x11,0x11,0x1E,0x10,0x10,0x10 },
        { 'Q', 0x0E,0x11,0x11,0x11,0x15,0x12,0x0D }, { 'R', 0x1E,0x11,0x11,0x1E,0x14,0x12,0x11 },
        { 'S', 0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E }, { 'T', 0x1F,0x04,0x04,0x04,0x04,0x04,0x04 },
        { 'U', 0x11,0x11,0x11,0x11,0x11,0x11,0x0E }, { 'V', 0x11,0x11,0x11,0x11,0x0A,0x0A,0x04 },
        { 'W', 0x11,0x11,0x11,0x15,0x15,0x1B,0x11 }, { 'X', 0x11,0x11,0x0A,0x04,0x0A,0x11,0x11 },
        { 'Y', 0x11,0x11,0x0A,0x04,0x04,0x04,0x04 }, { 'Z', 0x1F,0x01,0x02,0x04,0x08,0x10,0x1F },
        { '-', 0x00,0x00,0x00,0x1F,0x00,0x00,0x00 }, { '/', 0x01,0x01,0x02,0x04,0x08,0x10,0x10 },
        { ' ', 0x00,0x00,0x00,0x00,0x00,0x00,0x00 }, { '.', 0x00,0x00,0x00,0x00,0x00,0x0C,0x0C },
    };
    if (row >= 7u) return 0u;
    for (uint32_t i = 0; i < 40u; i++) {
        if (glyphs[i][0] == (uint8_t)c) return glyphs[i][1u + row];
    }
    return 0u;
}

static void qd_text(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                    uint32_t x, uint32_t y, const char *s, uint32_t max_chars, uint16_t col) {
    for (uint32_t ci = 0; ci < max_chars && s[ci]; ci++) {
        char ch = s[ci];
        if (ch >= 'a' && ch <= 'z') ch = (char)(ch - 'a' + 'A');
        uint32_t cx = x + ci * 12u;
        if (cx + 10u > x + max_chars * 12u) break;
        for (uint32_t gr = 0; gr < 7u; gr++) {
            uint8_t bits = qd_glyph_row(ch, gr);
            if (!bits) continue;
            for (uint32_t gc = 0; gc < 5u; gc++) {
                if (bits & (uint8_t)(0x10u >> gc)) {
                    uint32_t px = cx + gc * 2u;
                    uint32_t py = y + gr * 2u;
                    qd_put(va, stride, w, h, px, py, col);
                    qd_put(va, stride, w, h, px + 1u, py, col);
                    qd_put(va, stride, w, h, px, py + 1u, col);
                    qd_put(va, stride, w, h, px + 1u, py + 1u, col);
                }
            }
        }
    }
}

static void qd_layout(const QdState *st, QdRect *out) {
    out->w = 280u; out->h = 344u; out->y = 76u;
    out->x = (st->pose == 1u) ? 36u : 320u;
}

static void qd_tile_rect(const QdRect *r, uint32_t idx, QdRect *t) {
    uint32_t col = idx & 1u;
    uint32_t row = idx >> 1;
    t->x = r->x + 8u + col * 134u;
    t->y = r->y + 40u + row * 74u;
    t->w = 130u;
    t->h = 70u;
}

static const char qd_l1[16][12] = {
    "DISPLAY","IBIS MM","ISOMINSS","CIZ ZOOM","EYE-AF","APS-C","FRAMELINES","SCOPE",
    "PROFILE","PROFILE","PROFILE","3-DOMAIN","WHEEL","180-LOCK","RED TALLY","CAPTURE"
};
static const char qd_words[13][12] = {
    "AUTO","LCD","EVF","LOCK","ON","OFF","STILLS","CINEMA","ASTRO","ARM","L","R","P"
};

static void qd_copy12(char *dst, const char *src) {
    for (int i = 0; i < 11; i++) {
        dst[i] = src[i];
        if (!src[i]) break;
    }
    dst[11] = 0;
}

static const char *qd_tile_line1(const QdState *st, uint32_t page, uint32_t idx) {
    (void)st;
    uint32_t p = page ? 1u : 0u;
    uint32_t i = idx & 7u;
    return qd_l1[p * 8u + i];
}

static void qd_tile_line2(const QdState *st, uint32_t page, uint32_t idx, char out[12]) {
    uint32_t w = 5u; /* OFF */
    if (page == 0u) {
        if (idx == 0u) w = (st->tile_state[0] == 0u) ? 0u : ((st->tile_state[0] == 1u) ? 1u : 2u);
        else if (idx == 1u) w = 3u;
        else if (idx == 2u) w = st->tile_state[2] ? 4u : 5u;
        else if (idx == 3u) w = 3u;
        else if (idx == 4u) w = 3u;
        else if (idx == 5u) w = 3u;
        else if (idx == 6u) w = st->tile_state[6] ? 4u : 5u;
        else w = st->tile_state[7] ? 4u : 5u;
    } else {
        if (idx == 0u) w = 6u;
        else if (idx == 1u) w = 7u;
        else if (idx == 2u) w = 8u;
        else if (idx == 3u) w = st->cfg[3] ? 4u : 5u;
        else if (idx == 4u) w = st->wheel_lock ? 3u : 5u;
        else if (idx == 5u) w = st->flag_180 ? 0u : 5u;
        else if (idx == 6u) w = st->red_tally ? 4u : 5u;
        else w = st->capture_arm ? 9u : 5u;
    }
    qd_copy12(out, qd_words[w]);
}

static void qd_draw_drawer(QdState *st, uint32_t va, uint32_t stride, uint32_t w, uint32_t h) {
    QdRect r;
    qd_layout(st, &r);
    qd_fill(va, stride, w, h, r.x, r.y, r.w, r.h, QD_BG);
    qd_border(va, stride, w, h, r.x, r.y, r.w, r.h, QD_BORDER);
    qd_border(va, stride, w, h, r.x + 2u, r.y + 2u, r.w - 4u, r.h - 4u, QD_TILE_SEL);
    qd_fill(va, stride, w, h, r.x + 2u, r.y + 2u, r.w - 4u, 30u, QD_BG_HEADER);
    qd_text(va, stride, w, h, r.x + 8u, r.y + 10u, "MENU", 4u, QD_TEXT);
    char pg[4];
    pg[0] = (char)('1' + (st->page & 1u));
    pg[1] = '/'; pg[2] = '2'; pg[3] = 0;
    qd_text(va, stride, w, h, r.x + 116u, r.y + 10u, pg, 3u, QD_TEXT);
    qd_text(va, stride, w, h, r.x + 252u, r.y + 10u, "X", 1u, QD_ACCENT);

    for (uint32_t idx = 0; idx < 8u; idx++) {
        if (st->page == 0u && (idx == 4u || idx == 5u) && !st->has_m00b) continue;
        QdRect t;
        qd_tile_rect(&r, idx, &t);
        uint16_t bg = (idx == st->sel) ? QD_TILE_SEL : QD_TILE_BG;
        qd_fill(va, stride, w, h, t.x, t.y, t.w, t.h, bg);
        qd_border(va, stride, w, h, t.x, t.y, t.w, t.h,
                  (idx == st->sel) ? QD_ACCENT : QD_BORDER);
        qd_text(va, stride, w, h, t.x + 7u, t.y + 12u, qd_tile_line1(st, st->page, idx), 10u, QD_TEXT);
        char l2[12];
        qd_tile_line2(st, st->page, idx, l2);
        qd_text(va, stride, w, h, t.x + 7u, t.y + 40u, l2, 10u, QD_TEXT_DIM);
    }
    qd_border(va, stride, w, h, r.x + 8u, r.y + r.h - 14u, r.w - 16u, 6u, QD_ACCENT);
}

/* ---- modal lifecycle ---- */
static int qd_bus_live(const MlBusApi *bus) {
    if (!bus || !bus->query_live_view) return 0;
    return bus->query_live_view() == 1;
}

static int qd_gate_clear(const QdState *st, const MlBusApi *bus) {
    if (!bus || !qd_bus_live(bus)) return 0;
    if (bus->version >= 3u) {
        if (bus->query_fn_menu && bus->query_fn_menu()) return 0;
        if (bus->query_classic_disp && bus->query_classic_disp()) return 0;
    }
    if (st->s1_held) return 0;
    return 1;
}

/* local movrec approximation: rec_busy (Top REC/Video) or s2 held */
static int qd_recording(const QdState *st) {
    return (st->rec_busy != 0u || st->s2_held != 0u) ? 1 : 0;
}

static void qd_close(QdState *st) {
    if (!st->open && !st->c_claim) return;
    st->open = 0u;
    st->swipe_track = 0u;
    st->c_claim = 0u;
    st->c_fired = 0u;
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (bus && bus->modal_release) (void)bus->modal_release(st->self_base);
    qd_log("qd_close", st->render_hits);
}

static int qd_open(QdState *st, uint32_t pose, int already_owned) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || !bus->modal_try_acquire || !bus->modal_get_owner) return 0;
    if (st->open) return 1;
    if (!qd_bus_live(bus)) return 0;
    uint32_t owner = bus->modal_get_owner();
    if (!already_owned) {
        if (owner != 0u) return 0;
        if (bus->modal_try_acquire(st->self_base) != 1) return 0;
    } else if (owner != st->self_base) {
        return 0;
    }
    uint32_t now = qd_now_ms();
    st->open = 1u;
    st->pose = (pose > 1u) ? 0u : pose;
    st->page = st->cfg[5] ? (st->saved_page & 1u) : 0u;
    st->sel = 0u;
    st->opened_ms = now;
    st->last_input_ms = now;
    st->swipe_track = 0u;
    st->fn_arm = 0u;
    qd_log("qd_open", st->pose | (st->page << 8));
    return 1;
}

static void qd_auto_close_maybe(QdState *st, int is_action, int is_adjuster) {
    if (!st->open) return;
    uint8_t mode = st->cfg[4];
    if (mode == 2u) return; /* Manual */
    if (mode == 1u) { qd_close(st); return; } /* Always */
    if (is_action && !is_adjuster) qd_close(st); /* Actions */
}

/* ---- tile actions ---- */
static void qd_tap_tile(QdState *st, uint32_t idx) {
    st->sel = idx;
    int action = 0, adjuster = 0;
    if (st->page == 0u) {
        if (idx == 0u) { /* Display Auto/LCD/EVF */
            adjuster = 1;
            st->tile_state[0] = (st->tile_state[0] + 1u) % 3u;
            qd_apply_output(st, st->tile_state[0]);
            qd_log("qd_tile_disp", st->tile_state[0]);
        } else if (idx == 1u) { /* IBIS mm: unverified mapping -> fail closed */
            adjuster = 1;
            qd_log("qd_tile_ibis", 0u);
        } else if (idx == 2u) { /* IsoMinSS */
            adjuster = 1;
            if (!qd_ui_toggle(st, "ISO Min SS")) {
                st->tile_state[2] = st->tile_state[2] ? 0u : 1u;
                qd_log("qd_tile_iso_local", st->tile_state[2]);
            } else {
                st->tile_state[2] = st->tile_state[2] ? 0u : 1u;
                qd_log("qd_tile_iso_ui", st->tile_state[2]);
            }
        } else if (idx == 3u) { /* CIZ Zoom: no verified A7C command */
            action = 1;
            qd_log("qd_tile_ciz", 0u);
        } else if (idx == 4u || idx == 5u) {
            qd_log("qd_tile_hidden", idx);
        } else if (idx == 6u) { /* Framelines -> CineHUD row 0 */
            action = 1;
            st->tile_state[6] = st->tile_state[6] ? 0u : 1u;
            if (!qd_ui_set_sub(st, "CineHUD", 0u, (uint8_t)st->tile_state[6])) {
                qd_log("qd_tile_fl_local", st->tile_state[6]);
            } else {
                qd_log("qd_tile_fl_ui", st->tile_state[6]);
            }
        } else { /* Scope -> CineHUD row 4 */
            action = 1;
            st->tile_state[7] = st->tile_state[7] ? 0u : 1u;
            if (!qd_ui_set_sub(st, "CineHUD", 4u, st->tile_state[7] ? 1u : 0u)) {
                qd_log("qd_tile_scope_local", st->tile_state[7]);
            } else {
                qd_log("qd_tile_scope_ui", st->tile_state[7]);
            }
        }
    } else {
        if (idx <= 2u) { /* Mod profiles: local selection, external apply fail-closed */
            action = 1;
            st->profile = idx;
            qd_log("qd_profile", idx);
        } else if (idx == 3u) { /* 3-Domain Auto-Split */
            adjuster = 1;
            st->cfg[3] = st->cfg[3] ? 0u : 1u;
            st->domain_pending = 0u;
            qd_log("qd_split", st->cfg[3]);
        } else if (idx == 4u) { /* Wheel Lock -> ButtonShift row 6 */
            action = 1;
            st->wheel_lock = st->wheel_lock ? 0u : 1u;
            if (!qd_ui_set_sub(st, "ButtonShift", 6u, st->wheel_lock ? 1u : 0u))
                qd_log("qd_wheel_local", st->wheel_lock);
        } else if (idx == 5u) { /* 180 Lock -> E-Shutter Speed cfg[1] = 0 / 2 */
            action = 1;
            st->flag_180 = st->flag_180 ? 0u : 1u;
            if (!qd_ui_set_sub(st, "E-Shutter Speed", 1u, st->flag_180 ? 2u : 0u))
                qd_log("qd_180_local", st->flag_180);
        } else if (idx == 6u) { /* Red Tally -> CineHUD row 2 */
            action = 1;
            st->red_tally = st->red_tally ? 0u : 1u;
            if (!qd_ui_set_sub(st, "CineHUD", 2u, st->red_tally ? 1u : 0u))
                qd_log("qd_tally_local", st->red_tally);
        } else { /* Capture Arm -> Focus Bracket/Capture Tools toggle if UI API present */
            action = 1;
            st->capture_arm = st->capture_arm ? 0u : 1u;
            if (!qd_ui_toggle(st, "Focus Bracket")) {
                if (!qd_ui_toggle(st, "Capture Tools"))
                    qd_log("qd_capture_local", st->capture_arm);
            }
        }
    }
    qd_auto_close_maybe(st, action, adjuster);
}

static int qd_tap_at(QdState *st, int32_t px, int32_t py) {
    if (!st->open) return 0;
    st->last_input_ms = qd_now_ms();
    QdRect r;
    qd_layout(st, &r);
    if (px < (int32_t)r.x || py < (int32_t)r.y ||
        px >= (int32_t)(r.x + r.w) || py >= (int32_t)(r.y + r.h)) {
        qd_close(st);
        return 1;
    }
    uint32_t lx = (uint32_t)(px - (int32_t)r.x);
    uint32_t ly = (uint32_t)(py - (int32_t)r.y);
    if (ly < 34u) {
        if (lx < 98u) { /* [MENU] header button */
            MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
            qd_close(st);
            if (bus && bus->push_event) (void)bus->push_event(QD_KEY_MENU_P, 0u, 0u);
            qd_log("qd_menu", 1u);
            return 1;
        }
        if (lx >= 244u) { /* x */
            qd_close(st);
            qd_log("qd_x", 1u);
            return 1;
        }
        /* Page indicator region toggles page */
        st->page ^= 1u;
        st->saved_page = st->page;
        st->sel = 0u;
        return 1;
    }
    for (uint32_t idx = 0; idx < 8u; idx++) {
        if (st->page == 0u && (idx == 4u || idx == 5u) && !st->has_m00b) continue;
        QdRect t;
        qd_tile_rect(&r, idx, &t);
        if (px >= (int32_t)t.x && px < (int32_t)(t.x + t.w) &&
            py >= (int32_t)t.y && py < (int32_t)(t.y + t.h)) {
            qd_tap_tile(st, idx);
            return 1;
        }
    }
    return 1; /* modal consumes taps within panel dead space */
}

/* ---- nav helpers ---- */
static void qd_nav_move(QdState *st, int dx, int dy) {
    uint32_t idx = st->sel & 7u;
    if (dx) {
        if ((idx & 1u) == 0u && dx > 0) idx++;
        else if ((idx & 1u) == 1u && dx < 0) idx--;
    }
    if (dy) {
        if (dy < 0) idx = (idx >= 2u) ? (idx - 2u) : idx;
        else idx = (idx <= 5u) ? (idx + 2u) : idx;
    }
    st->sel = idx & 7u;
}

/* ---- BUS1 callbacks ---- */
static int qd_modal_nav_event(uint32_t eid) {
    return eid == QD_KEY_CENTER_P || eid == QD_KEY_CENTER_R ||
           eid == QD_KEY_UP_P || eid == QD_KEY_UP_R ||
           eid == QD_KEY_DOWN_P || eid == QD_KEY_DOWN_R ||
           eid == QD_KEY_LEFT_P || eid == QD_KEY_LEFT_R ||
           eid == QD_KEY_RIGHT_P || eid == QD_KEY_RIGHT_R ||
           eid == QD_KEY_WHEEL_CW || eid == QD_KEY_WHEEL_CCW ||
           eid == QD_KEY_DIAL_CW || eid == QD_KEY_DIAL_CCW;
}

static int qd_ev_cb(uint32_t eid, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    QdState *st = (QdState *)user;
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    uint32_t now = qd_now_ms();

    if (eid == MLV2_KEY_POWER_OFF) {
        st->open = 0u;
        st->c_claim = 0u; st->c_fired = 0u;
        st->fn_arm = 0u; st->s1_held = 0u; st->s2_held = 0u; st->rec_busy = 0u;
        st->swipe_track = 0u;
        return MLV2_EVT_PASS;
    }

    /* Glove Hold C timer (also polled from render). */
    if (st->c_claim && !st->open && !st->c_fired && st->cfg[2] != 0u &&
        (now - st->c_press_ms) >= QD_GLOVE_MS && !st->s1_held) {
        if (qd_open(st, st->pose, 1)) {
            st->c_fired = 1u;
            qd_log("qd_glove_open", now - st->c_press_ms);
        }
    }

    if (st->open) {
        if (bus && bus->modal_get_owner && bus->modal_get_owner() != st->self_base) {
            st->open = 0u; st->c_claim = 0u; st->c_fired = 0u;
            return MLV2_EVT_PASS;
        }
        if ((now - st->last_input_ms) >= QD_TIMEOUT_MS) {
            qd_close(st);
            qd_log("qd_idle_close", now);
            return MLV2_EVT_PASS;
        }
        if (eid == QD_KEY_TRASH_R && st->c_fired) {
            st->c_claim = 0u;
            st->c_fired = 0u;
            return MLV2_EVT_SWALLOW;
        }
        if (eid == QD_KEY_S1_P_A || eid == QD_KEY_S1_P_B || eid == QD_KEY_S1_P_C ||
            eid == QD_KEY_MENU_P || eid == QD_KEY_MENU_R ||
            eid == QD_KEY_PLAY_P || eid == QD_KEY_PLAY_R ||
            eid == QD_KEY_REC_P || eid == QD_KEY_REC_R ||
            eid == QD_KEY_FN_P || eid == QD_KEY_FN_R) {
            if (eid == QD_KEY_REC_P) st->rec_busy = 1u;
            if (eid == QD_KEY_REC_R) st->rec_busy = 0u;
            qd_close(st);
            return MLV2_EVT_PASS;
        }
        if (qd_modal_nav_event(eid)) {
            st->last_input_ms = now;
            if (eid == QD_KEY_CENTER_P) {
                qd_tap_tile(st, st->sel & 7u);
            } else if (eid == QD_KEY_UP_P || eid == QD_KEY_DOWN_P ||
                       eid == QD_KEY_LEFT_P || eid == QD_KEY_RIGHT_P) {
                int dx = (eid == QD_KEY_LEFT_P) ? -1 : ((eid == QD_KEY_RIGHT_P) ? 1 : 0);
                int dy = (eid == QD_KEY_UP_P) ? -1 : ((eid == QD_KEY_DOWN_P) ? 1 : 0);
                qd_nav_move(st, dx, dy);
            } else if (eid == QD_KEY_WHEEL_CW || eid == QD_KEY_DIAL_CW) {
                st->page ^= 1u; st->saved_page = st->page; st->sel = 0u;
            } else if (eid == QD_KEY_WHEEL_CCW || eid == QD_KEY_DIAL_CCW) {
                st->page ^= 1u; st->saved_page = st->page; st->sel = 0u;
            }
            return MLV2_EVT_SWALLOW;
        }
        /* Any other event while open updates idle timer and passes. */
        st->last_input_ms = now;
        return MLV2_EVT_PASS;
    }

    /* Closed-state trigger handling. */
    if (eid == QD_KEY_TRASH_R && st->c_claim) {
        if (st->c_fired) {
            st->c_claim = 0u; st->c_fired = 0u;
            return MLV2_EVT_SWALLOW;
        }
        st->c_claim = 0u;
        if (bus && bus->modal_release) (void)bus->modal_release(st->self_base);
        return MLV2_EVT_PASS;
    }
    if (eid == QD_KEY_TRASH_P && st->cfg[2] != 0u && !st->c_claim) {
        if (bus && bus->modal_get_owner && bus->modal_get_owner() == 0u &&
            bus->modal_try_acquire && bus->modal_try_acquire(st->self_base) == 1) {
            st->c_claim = 1u; st->c_fired = 0u; st->c_press_ms = now;
            qd_log("qd_glove_arm", 0u);
        }
        return MLV2_EVT_PASS;
    }

    /* Track S1/S2/REC for freeze + close-on-S1. */
    if (eid == QD_KEY_S1_P_A || eid == QD_KEY_S1_P_B || eid == QD_KEY_S1_P_C) st->s1_held = 1u;
    else if (eid == QD_KEY_S1_R_A || eid == QD_KEY_S1_R_B || eid == QD_KEY_S1_R_C) st->s1_held = 0u;
    if (eid == QD_KEY_S2_P) st->s2_held = 1u;
    else if (eid == QD_KEY_S2_R) st->s2_held = 0u;
    if (eid == QD_KEY_REC_P) st->rec_busy = 1u;
    else if (eid == QD_KEY_REC_R) st->rec_busy = 0u;

    /* Fn double-tap state machine. */
    if (eid == QD_KEY_FN_P) {
        if (st->cfg[0] == 0u) { st->fn_arm = 0u; return MLV2_EVT_PASS; }
        uint32_t window = (st->cfg[0] == 1u) ? 350u : ((st->cfg[0] == 2u) ? 500u : 650u);
        if (st->fn_arm && (now - st->fn_press_ms) <= window) {
            st->fn_arm = 0u;
            if (qd_gate_clear(st, bus) || (bus && qd_bus_live(bus))) {
                (void)qd_open(st, st->pose == 1u ? 1u : 0u, 0);
            }
            return MLV2_EVT_PASS;
        }
        if (qd_gate_clear(st, bus) && bus && bus->modal_get_owner &&
            bus->modal_get_owner() == 0u && !qd_recording(st)) {
            st->fn_arm = 1u;
            st->fn_press_ms = now;
        } else {
            st->fn_arm = 0u;
        }
        return MLV2_EVT_PASS;
    }
    if (eid == QD_KEY_FN_R) return MLV2_EVT_PASS;

    /* Any other non-Fn event cancels the pending second Fn tap. */
    if (st->fn_arm) st->fn_arm = 0u;

    /* Glove Hold C claim cancel on other input (e.g. S1/MENU). */
    if (st->c_claim && !st->c_fired && eid != QD_KEY_TRASH_P && eid != QD_KEY_TRASH_R) {
        st->c_claim = 0u;
        if (bus && bus->modal_release) (void)bus->modal_release(st->self_base);
    }

    /* Passive 3-Domain mode-dial observer. */
    if (eid == QD_KEY_MODE && st->cfg[3] != 0u && !qd_recording(st) && !st->s1_held) {
        uint32_t next = st->domain_state;
        next = (next == 0u) ? 1u : ((next == 1u) ? 2u : 0u);
        st->domain_state = next;
        st->domain_pending = 1u;
        qd_log("qd_domain", next);
    }

    /* Hinge pose tracking (0x15070400..30). */
    if (eid == QD_HINGE_CLOSE) st->pose = 2u;
    else if (eid == QD_HINGE_B) st->pose = 1u;
    else if (eid == QD_HINGE_A || eid == QD_HINGE_C) st->pose = 0u;

    return MLV2_EVT_PASS;
}

static int qd_is_touch_code(uint32_t code) {
    return (code >= 0x11013001u && code <= 0x11013004u) ||
           code == 0x000F69B5u || code == 0x000F69B6u ||
           code == 0x06000001u || code == 0x06000081u;
}

static int qd_raw_cb(void *mgr, void *ev, uint32_t a2, void *user) {
    (void)mgr; (void)a2;
    QdState *st = (QdState *)user;
    uint32_t ep = (uint32_t)(uintptr_t)ev;
    if (ep < 0x00100000u || (ep & 3u) != 0u) return MLV2_EVT_PASS;
    const volatile uint32_t *e = (const volatile uint32_t *)(uintptr_t)ep;
    uint32_t code = e[0];
    uint32_t packed = e[1];
    uint32_t status = e[2];
    if (!code) return MLV2_EVT_PASS;
    if (st->fn_arm) st->fn_arm = 0u; /* raw input is intervening input */
    if (!qd_is_touch_code(code)) return MLV2_EVT_PASS;

    int32_t x = (int32_t)(int16_t)(packed >> 16);
    int32_t y = (int32_t)(int16_t)(packed & 0xFFFFu);
    uint32_t now = qd_now_ms();
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus) return MLV2_EVT_PASS;

    if (st->open) {
        if (bus->modal_get_owner && bus->modal_get_owner() != st->self_base) {
            st->open = 0u;
            return MLV2_EVT_PASS;
        }
        /* Swipe back toward free edge closes. */
        if (status == 1u) {
            uint32_t allowed = 0u;
            if (st->cfg[1] != 2u) {
                if (st->pose == 1u) {
                    if (x >= 0 && x <= 43 && y >= 80 && y <= 400) allowed = 2u;
                } else if (st->pose == 0u) {
                    if (x >= 596 && x <= 639 && y >= 80 && y <= 400) allowed = 1u;
                }
            }
            if (allowed) {
                st->swipe_track = 1u; st->swipe_edge = allowed;
                st->swipe_x0 = x; st->swipe_y0 = y; st->swipe_ms = now;
            } else {
                st->swipe_track = 0u;
            }
        } else if (status == 0u && st->swipe_track) {
            int32_t dx = x - st->swipe_x0;
            int32_t dy = y - st->swipe_y0;
            uint32_t dt = now - st->swipe_ms;
            uint32_t edge = st->swipe_edge;
            st->swipe_track = 0u;
            int32_t adx = dx < 0 ? -dx : dx;
            int32_t ady = dy < 0 ? -dy : dy;
            if (dt <= QD_SWIPE_MAX_MS && adx >= QD_SWIPE_DIST && adx >= 2 * ady) {
                int back = (edge == 1u) ? (dx >= QD_SWIPE_DIST) : (dx <= -QD_SWIPE_DIST);
                if (back) {
                    qd_close(st);
                    qd_log("qd_swipe_close", (uint32_t)dx);
                    return MLV2_EVT_SWALLOW;
                }
            }
        }
        return MLV2_EVT_PASS;
    }

    /* Update panel-device transition holdoff (EVF -> LCD >= 500 ms). */
    if (bus->version >= 3u && bus->query_panel_dev) {
        int dev = bus->query_panel_dev();
        if (dev != (int)st->last_panel_dev) {
            if (st->last_panel_dev == 2u && dev == 1)
                st->lcd_hold_until_ms = now + QD_LCD_HOLDOFF_MS;
            st->last_panel_dev = (uint32_t)dev;
        }
    }

    uint32_t edge_allowed = (st->cfg[1] == 1u) ? 1u : ((st->pose == 1u) ? 2u : 1u);
    int gates = (st->cfg[1] != 2u) && bus->version >= 3u &&
                (bus->caps & MLV2_BUS_CAP_RAW_INPUT) &&
                (bus->caps & MLV2_BUS_CAP_BKUP_OVR) && /* v3/full core required */
                bus->query_panel_dev && bus->query_panel_dev() == 1 &&
                st->pose != 2u && /* closed inward */
                (int32_t)(st->lcd_hold_until_ms - now) <= 0 &&
                qd_bus_live(bus) &&
                !(bus->query_fn_menu && bus->query_fn_menu()) &&
                !(bus->query_classic_disp && bus->query_classic_disp());

    if (status == 1u) {
        uint32_t edge = 0u;
        if (x >= 596 && x <= 639 && y >= 80 && y <= 400) edge = 1u;
        else if (x >= 0 && x <= 43 && y >= 80 && y <= 400) edge = 2u;
        if (gates && edge && edge == edge_allowed) {
            st->swipe_track = 1u; st->swipe_edge = edge;
            st->swipe_x0 = x; st->swipe_y0 = y; st->swipe_ms = now;
        } else {
            st->swipe_track = 0u;
        }
        return MLV2_EVT_PASS;
    }
    if (status == 0u && st->swipe_track) {
        uint32_t edge = st->swipe_edge;
        int32_t dx = x - st->swipe_x0;
        int32_t dy = y - st->swipe_y0;
        uint32_t dt = now - st->swipe_ms;
        st->swipe_track = 0u;
        int32_t adx = dx < 0 ? -dx : dx;
        int32_t ady = dy < 0 ? -dy : dy;
        if (gates && edge == edge_allowed &&
            dt <= QD_SWIPE_MAX_MS && adx >= QD_SWIPE_DIST && adx >= 2 * ady) {
            int open_ok = (edge == 1u) ? (dx <= -QD_SWIPE_DIST) : (dx >= QD_SWIPE_DIST);
            if (open_ok) {
                uint32_t pose = (edge == 2u) ? 1u : 0u;
                if (qd_open(st, pose, 0)) {
                    qd_log("qd_swipe_open", (uint32_t)dx);
                    return MLV2_EVT_SWALLOW;
                }
            }
        }
    }
    return MLV2_EVT_PASS;
}

static uint32_t qd_touch_cb(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry, void *user) {
    (void)rx; (void)ry;
    QdState *st = (QdState *)user;
    if (!st->open) return 0u;
    if (kind == 0u) {
        (void)qd_tap_at(st, px, py);
    } else {
        st->last_input_ms = qd_now_ms();
    }
    return 1u; /* consume all modal taps, including outside dismiss & y=426..479 */
}

static void qd_drain_cb(void *user) {
    QdState *st = (QdState *)user;
    if (st->cfg[3] == 0u) { st->domain_pending = 0u; return; }
    if (!st->domain_pending) return;
    if (st->rec_busy || st->s1_held || st->s2_held) return; /* frozen while recording/held */
    st->domain_applied = st->domain_state;
    st->domain_pending = 0u;
    qd_log("qd_domain_apply", st->domain_applied);
}

static void qd_render_cb(void *cmd, const void *records, int count, uint32_t phase, void *user) {
    (void)cmd;
    if (phase != MLV2_RENDER_BEFORE) return;
    QdState *st = (QdState *)user;
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    uint32_t now = qd_now_ms();

    /* Poll Glove Hold C timeout and 12 s idle while no event arrives. */
    if (st->c_claim && !st->open && !st->c_fired && st->cfg[2] != 0u &&
        (now - st->c_press_ms) >= QD_GLOVE_MS && !st->s1_held) {
        if (qd_open(st, st->pose, 1)) { st->c_fired = 1u; qd_log("qd_glove_open", now - st->c_press_ms); }
    }
    if (st->open && (now - st->last_input_ms) >= QD_TIMEOUT_MS) {
        qd_close(st);
        qd_log("qd_idle_close", now);
    }

    if (!st->active || !st->open) return;
    if (!bus || !qd_bus_live(bus)) return;
    if (bus->version >= 3u) {
        if (bus->query_fn_menu && bus->query_fn_menu()) return;
        if (bus->query_classic_disp && bus->query_classic_disp()) return;
    }
    if (st->s1_held) return;
    if (bus->modal_get_owner && bus->modal_get_owner() != st->self_base) {
        st->open = 0u;
        return;
    }
    if ((uint32_t)records < 0x00100000u || (((uint32_t)records & 3u) != 0u) || count <= 0) return;

    int lim = count > 8 ? 8 : count;
    for (int i = 0; i < lim; i++) {
        uint32_t rec = (uint32_t)records + (uint32_t)i * 32u;
        uint16_t src_h = *(const volatile uint16_t *)(rec + 8u);
        uint16_t src_w = *(const volatile uint16_t *)(rec + 10u);
        int16_t rec_fmt = *(const volatile int16_t *)(rec + 12u);
        uint32_t pa = *(const volatile uint32_t *)(rec + 20u);
        if (rec_fmt != 2 || src_w < 640u || src_w > 1280u || src_h < 480u || src_h > 1024u || !pa) continue;
        uint32_t need = (uint32_t)src_w * (uint32_t)src_h * 2u;
        uint32_t va = 0u;
        for (uint32_t k = 0; k < st->osd_map_count && k < QD_MAX_OSD_MAPS; k++) {
            uint32_t mpa = st->osd_map_pa[k], msz = st->osd_map_sz[k];
            if (pa >= mpa && (pa - mpa) <= msz && need <= msz - (pa - mpa)) {
                va = st->osd_map_va[k] + (pa - mpa);
                break;
            }
        }
        if (!va) continue;
        uint32_t stride = (uint32_t)src_w * 2u;
        st->render_hits++;
        qd_draw_drawer(st, va, stride, src_w, src_h);
        __asm__ volatile("dsb" ::: "memory");
    }
}

/* ---- lifecycle ---- */
__attribute__((visibility("default")))
void qd_on(int arg) {
    (void)arg;
    QdState *st = qd_state();
    uint8_t saved_cfg[8];
    for (int i = 0; i < 8; i++) saved_cfg[i] = st->cfg[i];
    qd_memset(st, 0, sizeof(*st));
    for (int i = 0; i < 8; i++) st->cfg[i] = saved_cfg[i];
    st->magic = QD_MAGIC;
    st->self_base = qd_self_base();
    st->ev_h = -1; st->rnd_h = -1; st->raw_h = -1; st->touch_h = -1; st->drain_h = -1;
    st->pose = 0u;
    st->last_panel_dev = 1u;
    qd_discover(st);
    qd_probe_osd_maps(st);
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (bus && bus->ev_subscribe)
        st->ev_h = bus->ev_subscribe(st->self_base, -60, qd_ev_cb, st);
    if (bus && bus->render_subscribe)
        st->rnd_h = bus->render_subscribe(st->self_base, MLV2_RENDER_BEFORE, 60, qd_render_cb, st);
    if (bus && bus->version >= 3u && (bus->caps & MLV2_BUS_CAP_RAW_INPUT) && bus->raw_input_subscribe)
        st->raw_h = bus->raw_input_subscribe(st->self_base, -60, qd_raw_cb, st);
    if (bus && bus->touch_subscribe)
        st->touch_h = bus->touch_subscribe(st->self_base, -60, qd_touch_cb, st);
    if (bus && bus->version >= 3u && (bus->caps & MLV2_BUS_CAP_UI_DISPATCH) && bus->ui_drain_register)
        st->drain_h = bus->ui_drain_register(st->self_base, qd_drain_cb, st);
    st->active = 1u;
    qd_log("qd_on", st->raw_h >= 0 ? 1u : 0u);
    qd_log("qd_bus", bus ? bus->caps : 0u);
}

__attribute__((visibility("default")))
void qd_off(int arg) {
    (void)arg;
    QdState *st = qd_state();
    st->active = 0u;
    if (st->open || st->c_claim) {
        st->open = 0u; st->c_claim = 0u; st->c_fired = 0u;
    }
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (bus) {
        if (bus->modal_release) (void)bus->modal_release(st->self_base);
        if (bus->bkup_ovr_clear) (void)bus->bkup_ovr_clear(st->self_base, 0u);
        if (st->ev_h >= 0 && bus->ev_unsubscribe) (void)bus->ev_unsubscribe(st->ev_h);
        if (st->rnd_h >= 0 && bus->render_unsubscribe) (void)bus->render_unsubscribe(st->rnd_h);
        if (st->raw_h >= 0 && bus->raw_input_unsubscribe) (void)bus->raw_input_unsubscribe(st->raw_h);
        if (st->touch_h >= 0 && bus->touch_unsubscribe) (void)bus->touch_unsubscribe(st->touch_h);
        if (st->drain_h >= 0 && bus->ui_drain_unregister) (void)bus->ui_drain_unregister(st->drain_h);
    }
    st->ev_h = st->rnd_h = st->raw_h = st->touch_h = st->drain_h = -1;
    qd_log("qd_off", st->render_hits);
}
