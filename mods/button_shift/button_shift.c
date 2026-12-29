/* ButtonShift.mod (SMOD v2 + 7-row SMNU, pure BUS1 v3) -- ILCE-7C FW 2.03 (a7c_203)
 * Author / contributor: taylptrsn
 *
 * Unified opt-in button/dial remapping for ILCE-7C FW 2.03:
 *   - Top REC (Stills): Stock REC | Pure Shift | Shift+TapREC | Latch MyDial | Tap FilmSim
 *   - Trash/C (LV):     Stock | Hold C (350 ms) | Tap C LV (yields to QuickDrawer Glove Hold C)
 *   - My Dial virtual-dial latch, amber Z3 shelf pill + shrinking 5 s bar + 2 px top accent
 *   - EV Dial M-Fix intercept of 0x15060030 with ui_drain-marshaled +0x54aeb4 Soft-Hold @0
 *   - Low-priority (ev +40) rear-wheel / L-R bag-bump lock
 *
 * Safety / fail-closed boundaries:
 *   - AUTO_ON = 0; every SMNU row defaults to 0 (100% stock until opted in).
 *   - All +0x54aeb4 calls happen strictly inside BUS1 ui_drain (ui_tid), never ev/render.
 *   - AppWidgetBase::beepPlay has no verified A7C beep ID; 5s+Beep logs bs_beep_skip
 *     and never calls an unproven firmware function.
 *   - My Dial / EV remap track local step telemetry only; no unverified camera setter is
 *     guessed. No /dev/mem access is performed by this mod.
 *
 * Log: /tmp_bt/mods/button_shift.log (<= 8 KiB)
 * Verification: ILCE-7C FW 2.03 offline / Unicorn-verified only (physical test pending).
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

#define BS_MAGIC        0x46545342u /* "BSTF" */
#define BS_MAX_OSD_MAPS 8u
#define BS_LOG_PATH     "/tmp_bt/mods/button_shift.log"
#define BS_LOG_MAX      8192
#define BS_UI_API_MAGIC 0x31304955u /* "UI01" */

/* RGBA4444: R[15:12] G[11:8] B[7:4] A[3:0] */
#define BS_AMBER        0xFB0Eu
#define BS_AMBER_HI     0xFB0Fu
#define BS_SHELF_BG     0x110Eu
#define BS_SHELF_BORDER 0xFB0Eu
#define BS_TEXT         0xFFFFu

#define BS_KEY_S1_P     0x15010022u
#define BS_KEY_S1_R     0x15010021u
#define BS_KEY_S2_P     0x15010032u
#define BS_KEY_S2_R     0x15010031u
#define BS_KEY_LEFT_P   0x15010082u
#define BS_KEY_LEFT_R   0x15010081u
#define BS_KEY_RIGHT_P  0x15010072u
#define BS_KEY_RIGHT_R  0x15010071u
#define BS_KEY_PLAY_P   0x150100D2u
#define BS_KEY_PLAY_R   0x150100D1u
#define BS_KEY_MENU_P   0x150100F2u
#define BS_KEY_MENU_R   0x150100F1u
#define BS_KEY_FN_P     0x15010102u
#define BS_KEY_FN_R     0x15010101u
#define BS_KEY_TRASH_P  0x150100E2u
#define BS_KEY_TRASH_R  0x150100E1u
#define BS_KEY_REC_P    0x150104C2u
#define BS_KEY_REC_R    0x150104C1u
#define BS_KEY_MODE     0x15070050u
#define BS_KEY_WHEEL_CW 0x1507004Au
#define BS_KEY_WHEEL_CCW 0x1507004Bu
#define BS_KEY_DIAL_CW  0x1507003Au
#define BS_KEY_DIAL_CCW 0x1507003Bu
#define BS_KEY_EV_DIAL  0x15060030u

#define BS_GLOVE_WINDOW 350u
#define BS_BAR_MS       5000u
#define BS_TAP_MAX_MS   250u
#define BS_VIEW_EV_STATUS_OFF 0x0054AEB4u /* Thumb entry at +1: 0x0054AEB5 */

typedef struct {
    uint32_t magic;                 /* +0x00 */
    uint8_t  cfg[8];                /* +0x04: SMNU config (bss off 4) */
    uint32_t self_base;             /* +0x0C */
    uint32_t bus_api_va;            /* +0x10 */
    uint32_t ui_api_va;             /* +0x14 */
    uint32_t view_base;             /* +0x18 */
    int32_t  ev_h;                  /* +0x1C */
    int32_t  lock_h;                /* +0x20 */
    int32_t  rnd_h;                 /* +0x24 */
    int32_t  drain_h;               /* +0x28 */
    volatile uint32_t active;       /* +0x2C */
    uint32_t owner_self;            /* +0x30 */
    volatile uint32_t my_on;        /* +0x34 */
    uint32_t my_func;               /* +0x38 */
    int32_t  my_step;               /* +0x3C */
    uint32_t my_started_ms;         /* +0x40 */
    uint32_t my_until_ms;           /* +0x44 */
    uint32_t my_latch;              /* +0x48 */
    uint32_t my_timeout_ms;         /* +0x4C */
    uint32_t my_beep_pending;       /* +0x50 */
    uint32_t c_claim;               /* +0x54 */
    uint32_t c_fired;               /* +0x58 */
    uint32_t c_press_ms;            /* +0x5C */
    uint32_t rec_hold;              /* +0x60 */
    uint32_t rec_tick;              /* +0x64 */
    uint32_t rec_press_ms;          /* +0x68 */
    uint32_t s1_held;               /* +0x6C */
    uint32_t rec_busy;              /* +0x70 */
    volatile uint32_t ev_knob_pos;  /* +0x74 */
    volatile uint32_t ev_probe_req; /* +0x78 */
    volatile uint32_t ev_force_hold;/* +0x7C */
    volatile uint32_t ev_soft_hold; /* +0x80 */
    uint32_t ev_warn;               /* +0x84 */
    uint32_t ev_swallow_count;      /* +0x88 */
    uint32_t ev_hold_count;         /* +0x8C */
    uint32_t ev_bomb_path;          /* +0x90 */
    uint32_t ev_steps;              /* +0x94 */
    uint32_t lock_hits;             /* +0x98 */
    uint32_t render_hits;           /* +0x9C */
    uint32_t draw_px;               /* +0xA0 */
    uint32_t bad_cfg;               /* +0xA4 */
    uint32_t osd_map_count;         /* +0xA8 */
    uint32_t osd_map_pa[BS_MAX_OSD_MAPS]; /* +0xAC */
    uint32_t osd_map_va[BS_MAX_OSD_MAPS]; /* +0xCC */
    uint32_t osd_map_sz[BS_MAX_OSD_MAPS]; /* +0xEC */
} BsState;

_Static_assert(__builtin_offsetof(BsState, cfg) == 4u, "SMNU cfg offset must be 4");
_Static_assert(sizeof(BsState) <= 1024u, "fits --bss 1024");

__attribute__((section(".text.arri_life"), noinline, used, visibility("hidden")))
static void bs_base_marker(void) {
    __asm__ volatile("" ::: "memory");
}

static inline long bs_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static uint32_t bs_self_base(void) {
    uint32_t a = (uint32_t)(uintptr_t)&bs_base_marker;
    return a & ~0xFFFu;
}

static void bs_memset(void *dst, uint8_t v, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    while (n--) *d++ = v;
}

static uint32_t bs_now_ms(void) {
    uint32_t ts[2];
    ts[0] = 0u; ts[1] = 0u;
    if (bs_sc3(263 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)ts, 0) < 0)
        return 1u;
    uint32_t ms = ts[0] * 1000u + (uint32_t)(((uint64_t)ts[1] * 4295ULL) >> 32);
    return ms ? ms : 1u;
}

static void bs_log(const char *tag, uint32_t val) {
    char buf[56];
    uint32_t n = 0u;
    while (tag[n] && n < 28u) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        uint32_t nib = (val >> s) & 0xFu;
        buf[n++] = (char)(nib < 10u ? ('0' + nib) : ('a' + (nib - 10u)));
    }
    buf[n++] = '\n';
    long fd = bs_sc3(5 /* open */, (long)BS_LOG_PATH,
                     01 | 0100 | 02000 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        long sz = bs_sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
        if (sz >= BS_LOG_MAX) {
            bs_sc3(6 /* close */, fd, 0, 0);
            fd = bs_sc3(5 /* open */, (long)BS_LOG_PATH,
                        01 | 0100 | 01000 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
        }
        if (fd >= 0) {
            bs_sc3(4 /* write */, fd, (long)buf, (long)n);
            bs_sc3(6 /* close */, fd, 0, 0);
        }
    }
}

static BsState *bs_state(void) {
    uint32_t ptr;
    __asm__ volatile(
        ".align 2\n"
        "adr %0, 3f\n"
        "b 2f\n"
        "3:\n"
        ".word _bs_bss_end - 3b\n"
        "2:\n"
        : "=r"(ptr)
    );
    uint32_t rel = *(const volatile uint32_t *)ptr;
    return (BsState *)(ptr + rel);
}

/* ---- runtime discovery ---- */
static int bs_is_hex(char c, uint32_t *v) {
    if (c >= '0' && c <= '9') { *v = (uint32_t)(c - '0'); return 1; }
    if (c >= 'a' && c <= 'f') { *v = (uint32_t)(c - 'a' + 10); return 1; }
    if (c >= 'A' && c <= 'F') { *v = (uint32_t)(c - 'A' + 10); return 1; }
    return 0;
}

static int bs_parse_hex(const char *s, int *pos, int len, uint32_t *out) {
    uint32_t v = 0u, d = 0u;
    int got = 0;
    while (*pos < len && bs_is_hex(s[*pos], &d)) {
        v = (v << 4) | d;
        (*pos)++;
        got = 1;
    }
    if (got) *out = v;
    return got;
}

static int bs_contains(const char *s, int len, const char *needle) {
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

static uint32_t bs_maps_find_lib(const char *needle) {
    long fd = bs_sc3(5 /* open */, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return 0u;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t found = 0u;
    long n;
    while (!found && (n = bs_sc3(3 /* read */, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (bs_contains(line, lpos, needle) && bs_contains(line, lpos, "r-xp") &&
                    bs_contains(line, lpos, "00000000")) {
                    int p = 0;
                    uint32_t lo = 0u;
                    if (bs_parse_hex(line, &p, lpos, &lo) && lo) {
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
    bs_sc3(6 /* close */, fd, 0, 0);
    return found;
}

static void bs_probe_osd_maps(BsState *st) {
    long fd = bs_sc3(5 /* open */, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t cnt = 0u;
    long n;
    while ((n = bs_sc3(3 /* read */, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (cnt < BS_MAX_OSD_MAPS && bs_contains(line, lpos, "/dev/stream") &&
                    bs_contains(line, lpos, "rw-s")) {
                    int p = 0;
                    uint32_t lo = 0u, hi = 0u, off = 0u;
                    if (bs_parse_hex(line, &p, lpos, &lo) && p < lpos && line[p++] == '-' &&
                        bs_parse_hex(line, &p, lpos, &hi) && hi > lo) {
                        while (p < lpos && line[p] == ' ') p++;
                        while (p < lpos && line[p] != ' ') p++;
                        while (p < lpos && line[p] == ' ') p++;
                        if (bs_parse_hex(line, &p, lpos, &off)) {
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
    bs_sc3(6 /* close */, fd, 0, 0);
    st->osd_map_count = cnt;
}

static void bs_discover(BsState *st) {
    uint32_t tc = bs_maps_find_lib("/libtestcmd.so");
    st->view_base = bs_maps_find_lib("/viewUnified2.so");
    if (!tc) return;
    uint32_t slot = *(volatile uint32_t *)(uintptr_t)(tc + 0x2800u);
    if (slot < 0x00100000u || (slot & 3u) != 0u) return;
    ShimState *s = (ShimState *)(uintptr_t)slot;
    if (s->magic != MLV2_SHIM_MAGIC) return;
    if (s->bus_api_magic == MLV2_BUS_API_MAGIC && s->bus_api) {
        MlBusApi *bus = (MlBusApi *)s->bus_api;
        if (bus->magic == MLV2_BUS_API_MAGIC) st->bus_api_va = (uint32_t)(uintptr_t)bus;
    }
    if (s->ui_api_magic == BS_UI_API_MAGIC && s->ui_api) {
        st->ui_api_va = (uint32_t)(uintptr_t)s->ui_api;
    }
}

/* ---- BUS1 UI API helpers (optional; gated) ---- */
static int bs_ui_find_mod(BsState *st, const char *name, MlUiApi **out_api) {
    MlUiApi *api = (MlUiApi *)(uintptr_t)st->ui_api_va;
    if (!api || api->magic != BS_UI_API_MAGIC || !api->get_mod) return -1;
    uint32_t n = api->mod_count;
    if (n > 64u) n = 64u;
    MlUiModInfo info;
    for (uint32_t i = 0; i < n; i++) {
        bs_memset(&info, 0, sizeof(info));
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

static int bs_ui_toggle(BsState *st, const char *name) {
    MlUiApi *api = (MlUiApi *)0;
    int idx = bs_ui_find_mod(st, name, &api);
    if (idx < 0 || !api || !api->toggle_mod) return 0;
    (void)api->toggle_mod((uint32_t)idx);
    return 1;
}

/* ---- modal lock helpers ---- */
static uint32_t bs_modal_owner(BsState *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || !bus->modal_get_owner) return 0u;
    return bus->modal_get_owner();
}

static int bs_modal_foreign(BsState *st) {
    uint32_t o = bs_modal_owner(st);
    return (o != 0u && o != st->self_base) ? 1 : 0;
}

static int bs_modal_acquire(BsState *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || !bus->modal_try_acquire) return 0;
    if (st->owner_self) return 1;
    uint32_t o = bus->modal_get_owner ? bus->modal_get_owner() : 0u;
    if (o == st->self_base) { st->owner_self = 1u; return 1; }
    if (o != 0u) return 0;
    if (bus->modal_try_acquire(st->self_base) != 1) return 0;
    st->owner_self = 1u;
    return 1;
}

static void bs_modal_release(BsState *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (bus && bus->modal_release) (void)bus->modal_release(st->self_base);
    st->owner_self = 0u;
}

static int bs_live_ok(BsState *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || !bus->query_live_view || bus->query_live_view() != 1) return 0;
    if (bus->version >= 3u) {
        if (bus->query_fn_menu && bus->query_fn_menu()) return 0;
        if (bus->query_classic_disp && bus->query_classic_disp()) return 0;
    }
    return 1;
}

static uint32_t bs_timeout_for_cfg(uint8_t hold_cfg) {
    if (hold_cfg == 0u) return 3000u;
    if (hold_cfg == 1u) return 5000u;
    if (hold_cfg == 2u) return 10000u;
    if (hold_cfg == 4u) return 5000u;
    return 0u; /* Latch */
}

static void bs_disable_my(BsState *st, const char *tag) {
    if (!st->my_on && !st->owner_self) return;
    st->my_on = 0u;
    st->my_step = 0;
    st->my_beep_pending = 0u;
    if (st->owner_self) bs_modal_release(st);
    bs_log(tag, st->my_func);
}

static int bs_enable_my(BsState *st, uint8_t func, int need_modal) {
    if (need_modal && !bs_modal_acquire(st)) {
        bs_log("bs_my_busy", bs_modal_owner(st));
        return 0;
    }
    uint32_t now = bs_now_ms();
    uint8_t h = st->cfg[3];
    st->my_on = 1u;
    st->my_func = func;
    st->my_step = 0;
    st->my_started_ms = now;
    st->my_latch = (h == 3u) ? 1u : 0u;
    st->my_timeout_ms = bs_timeout_for_cfg(h);
    st->my_until_ms = st->my_latch ? 0u : (now + st->my_timeout_ms);
    st->my_beep_pending = (h == 4u) ? 1u : 0u;
    if (st->my_beep_pending) {
        /* beepPlay (+0x14cd1e) has no verified A7C beep ID: fail closed, never guess. */
        bs_log("bs_beep_skip", 0x14CD1Eu);
        st->my_beep_pending = 0u;
    }
    bs_log("bs_my_on", (uint32_t)func | (st->cfg[3] << 8));
    return 1;
}

static void bs_my_tick(BsState *st, int delta) {
    st->my_step = (int32_t)((uint32_t)st->my_step + (delta > 0 ? 1u : 0xFFFFFFFFu));
    bs_log("bs_my_tick", (uint32_t)st->my_step);
}

/* ---- EV bomb guard helpers ---- */
static void bs_arm_bomb(BsState *st, uint32_t path) {
    st->ev_bomb_path = path;
    st->ev_force_hold = 1u;
    st->ev_probe_req = 1u;
    bs_log("bs_ev_bomb", path);
}

/* ---- drawing ---- */
static inline void bs_put(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                          uint32_t x, uint32_t y, uint16_t col) {
    if (x >= w || y >= h) return;
    volatile uint16_t *p = (volatile uint16_t *)(uintptr_t)(va + y * stride) + x;
    *p = col;
}

static void bs_fill(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                    uint32_t x0, uint32_t y0, uint32_t rw, uint32_t rh, uint16_t col) {
    uint32_t x1 = x0 + rw, y1 = y0 + rh;
    if (x1 > w) x1 = w;
    if (y1 > h) y1 = h;
    for (uint32_t y = y0; y < y1; y++) {
        volatile uint16_t *row = (volatile uint16_t *)(uintptr_t)(va + y * stride);
        for (uint32_t x = x0; x < x1; x++) row[x] = col;
    }
}

static uint8_t bs_glyph_row(char c, uint32_t row) {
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
        { '+', 0x00,0x04,0x04,0x1F,0x04,0x04,0x00 }, { '-', 0x00,0x00,0x00,0x1F,0x00,0x00,0x00 },
        { ' ', 0x00,0x00,0x00,0x00,0x00,0x00,0x00 }, { '.', 0x00,0x00,0x00,0x00,0x00,0x0C,0x0C },
    };
    if (row >= 7u) return 0u;
    for (uint32_t i = 0; i < 40u; i++) {
        if (glyphs[i][0] == (uint8_t)c) return glyphs[i][1u + row];
    }
    return 0u;
}

static void bs_text2x(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                      uint32_t x, uint32_t y, const char *s, uint32_t max_chars, uint16_t col) {
    for (uint32_t ci = 0; ci < max_chars && s[ci]; ci++) {
        char ch = s[ci];
        if (ch >= 'a' && ch <= 'z') ch = (char)(ch - 'a' + 'A');
        uint32_t cx = x + ci * 12u;
        for (uint32_t gr = 0; gr < 7u; gr++) {
            uint8_t bits = bs_glyph_row(ch, gr);
            if (!bits) continue;
            for (uint32_t gc = 0; gc < 5u; gc++) {
                if (bits & (uint8_t)(0x10u >> gc)) {
                    uint32_t px = cx + gc * 2u;
                    uint32_t py = y + gr * 2u;
                    bs_put(va, stride, w, h, px, py, col);
                    bs_put(va, stride, w, h, px + 1u, py, col);
                    bs_put(va, stride, w, h, px, py + 1u, col);
                    bs_put(va, stride, w, h, px + 1u, py + 1u, col);
                }
            }
        }
    }
}

static void bs_draw_label(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                          uint32_t x, uint32_t y, uint32_t func) {
    char b[10];
    b[0] = 'M'; b[1] = 'Y'; b[2] = ' ';
    uint32_t n = 3u;
    if (func == 0u) {
        b[3] = 'I'; b[4] = 'S'; b[5] = 'O'; n = 6u;
    } else if (func == 1u) {
        b[3] = 'A'; b[4] = 'P'; b[5] = 'E'; b[6] = 'R'; b[7] = 'T'; n = 8u;
    } else if (func == 2u) {
        b[3] = 'S'; b[4] = 'H'; b[5] = 'U'; b[6] = 'T'; n = 7u;
    } else if (func == 3u) {
        b[3] = 'W'; b[4] = 'B'; n = 5u;
    } else {
        b[3] = 'D'; b[4] = 'I'; b[5] = 'A'; b[6] = 'L'; n = 7u;
    }
    b[n] = 0;
    bs_text2x(va, stride, w, h, x, y, b, 8u, BS_TEXT);
}

static void bs_draw_shelf(BsState *st, uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                          uint32_t dev) {
    uint32_t dx, dy, dw, dh;
    if (dev == 2u) { dx = 282u; dy = 428u; dw = 120u; dh = 24u; }
    else           { dx = 176u; dy = 396u; dw = 200u; dh = 22u; }
    bs_fill(va, stride, w, h, dx, dy, dw, dh, BS_SHELF_BG);
    /* Amber perimeter, then 2 px amber top accent on top of it. */
    for (uint32_t x = dx; x < dx + dw; x++) {
        bs_put(va, stride, w, h, x, dy + dh - 1u, BS_SHELF_BORDER);
    }
    for (uint32_t y = dy; y < dy + dh; y++) {
        bs_put(va, stride, w, h, dx, y, BS_SHELF_BORDER);
        bs_put(va, stride, w, h, dx + dw - 1u, y, BS_SHELF_BORDER);
    }
    for (uint32_t t = 0u; t < 2u; t++) {
        for (uint32_t x = dx; x < dx + dw; x++) bs_put(va, stride, w, h, x, dy + t, BS_AMBER_HI);
    }
    uint32_t label_y = dy + 5u;
    bs_draw_label(va, stride, w, h, dx + 5u, label_y, st->my_func);
    /* Shrinking 5 s bar at the bottom of the shelf. */
    uint32_t now = bs_now_ms();
    uint32_t elapsed = (now >= st->my_started_ms) ? (now - st->my_started_ms) : 0u;
    uint32_t remaining = (elapsed >= BS_BAR_MS) ? 0u : (BS_BAR_MS - elapsed);
    uint32_t inner = dw - 6u;
    /* 210 / 2^20 ~= 1/5000; max 200*5000*210 = 210,000,000 fits uint32. */
    uint32_t fill = (inner * remaining * 210u) >> 20;
    uint32_t by = dy + dh - 5u;
    for (uint32_t x = dx + 3u; x < dx + 3u + inner; x++) {
        uint16_t col = (x < dx + 3u + fill) ? BS_AMBER_HI : 0x3310u;
        bs_put(va, stride, w, h, x, by, col);
        bs_put(va, stride, w, h, x, by + 1u, col);
        bs_put(va, stride, w, h, x, by + 2u, col);
    }
    st->draw_px += dw * dh;
}

/* ---- lifecycle helpers ---- */
static void bs_handle_pending_claims(BsState *st, uint32_t now) {
    if (st->c_claim && !st->c_fired && st->cfg[1] == 1u &&
        (now - st->c_press_ms) >= BS_GLOVE_WINDOW && !st->s1_held) {
        if (bs_modal_foreign(st)) {
            st->c_claim = 0u;
            bs_log("bs_c_yield", bs_modal_owner(st));
        } else if (bs_enable_my(st, st->cfg[2], 1)) {
            st->c_fired = 1u;
            bs_log("bs_c_hold", now - st->c_press_ms);
        } else {
            st->c_claim = 0u;
        }
    }
    if (st->my_on && !st->my_latch && st->my_until_ms != 0u &&
        (int32_t)(st->my_until_ms - now) <= 0) {
        bs_disable_my(st, "bs_my_timeout");
    }
    if (st->my_on && bs_modal_foreign(st)) {
        bs_disable_my(st, "bs_my_preempt");
    }
}

__attribute__((visibility("default")))
void bs_cfg(int idx) {
    (void)idx;
    BsState *st = bs_state();
    if (st->magic != BS_MAGIC) return;
    static const uint8_t counts[7] = { 5u, 3u, 4u, 5u, 5u, 2u, 3u };
    for (int i = 0; i < 7; i++) {
        if (st->cfg[i] >= counts[i]) { st->cfg[i] = 0u; st->bad_cfg++; }
    }
    if (st->cfg[1] != 1u) {
        st->c_claim = 0u;
        st->c_fired = 0u;
    }
    if (st->cfg[4] != 0u) {
        bs_arm_bomb(st, 2u); /* M-Fixed -> Auto ISO / config path */
    } else {
        st->ev_force_hold = 0u;
        st->ev_soft_hold = 0u;
        st->ev_warn = 0u;
    }
    if (st->my_on) {
        st->my_func = st->cfg[2];
        if (st->cfg[3] == 3u) st->my_latch = 1u;
    }
    bs_log("bs_cfg", st->cfg[0] | ((uint32_t)st->cfg[1] << 8) |
                    ((uint32_t)st->cfg[2] << 16) | ((uint32_t)st->cfg[3] << 24));
    bs_log("bs_cfg2", st->cfg[4] | ((uint32_t)st->cfg[5] << 8) |
                     ((uint32_t)st->cfg[6] << 16));
}

/* ---- EV callback (priority -40) ---- */
static int bs_ev_cb(uint32_t eid, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    BsState *st = (BsState *)user;
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    uint32_t now = bs_now_ms();

    bs_handle_pending_claims(st, now);

    if (eid == MLV2_KEY_POWER_OFF) {
        if (st->my_on || st->owner_self) bs_disable_my(st, "bs_my_off");
        st->c_claim = 0u; st->c_fired = 0u;
        st->rec_hold = 0u; st->rec_tick = 0u;
        st->s1_held = 0u; st->rec_busy = 0u;
        bs_arm_bomb(st, 4u); /* sref / wake path */
        return MLV2_EVT_PASS; /* H01: never swallow */
    }

    if (eid == BS_KEY_S1_P) {
        st->s1_held = 1u;
        if (st->my_on) bs_disable_my(st, "bs_my_s1");
        st->c_claim = 0u; st->rec_hold = 0u;
        return MLV2_EVT_PASS;
    }
    if (eid == BS_KEY_S1_R) { st->s1_held = 0u; return MLV2_EVT_PASS; }
    if (eid == BS_KEY_S2_P) { st->rec_busy = 1u; return MLV2_EVT_PASS; }
    if (eid == BS_KEY_S2_R) { st->rec_busy = 0u; return MLV2_EVT_PASS; }

    if (eid == BS_KEY_MENU_P && st->cfg[4] != 0u) {
        bs_arm_bomb(st, 3u); /* MR exit / menu transition path */
    }
    if (eid == BS_KEY_MENU_P || eid == BS_KEY_MENU_R ||
        eid == BS_KEY_PLAY_P || eid == BS_KEY_PLAY_R ||
        eid == BS_KEY_FN_P || eid == BS_KEY_FN_R) {
        if (st->my_on) bs_disable_my(st, "bs_my_key");
        st->c_claim = 0u;
        st->rec_hold = 0u; st->rec_tick = 0u;
        return MLV2_EVT_PASS;
    }

    /* Mode Dial is one of the four exposure-bomb paths. */
    if (eid == BS_KEY_MODE) {
        if (st->cfg[4] != 0u) bs_arm_bomb(st, 1u);
        return MLV2_EVT_PASS;
    }

    /* EV Dial 0x15060030: swallow only when explicitly remapped (cfg[4] != 0). */
    if (eid == BS_KEY_EV_DIAL) {
        if (st->cfg[4] == 0u) return MLV2_EVT_PASS;
        st->ev_probe_req = 1u;
        if (st->ev_soft_hold && st->cfg[5] == 0u) {
            st->ev_hold_count++;
            bs_log("bs_ev_hold", st->ev_knob_pos);
            return MLV2_EVT_SWALLOW;
        }
        st->ev_swallow_count++;
        st->ev_steps++;
        bs_log("bs_ev_remap", st->cfg[4] | (st->ev_soft_hold << 8));
        return MLV2_EVT_SWALLOW;
    }

    /* Top REC (Stills) 5-way enum. */
    uint8_t top_mode = st->cfg[0];
    if (eid == BS_KEY_REC_P && top_mode != 0u) {
        st->c_claim = 0u;
        st->rec_hold = 1u;
        st->rec_tick = 0u;
        st->rec_press_ms = now;
        return MLV2_EVT_SWALLOW;
    }
    if ((eid == BS_KEY_WHEEL_CW || eid == BS_KEY_WHEEL_CCW) && st->rec_hold) {
        st->rec_tick = 1u;
        bs_my_tick(st, (eid == BS_KEY_WHEEL_CW) ? 1 : -1);
        return MLV2_EVT_SWALLOW;
    }
    if (eid == BS_KEY_REC_R && st->rec_hold) {
        uint32_t held_ms = now - st->rec_press_ms;
        uint32_t ticks = st->rec_tick;
        st->rec_hold = 0u;
        st->rec_tick = 0u;
        if (top_mode == 1u) { /* Pure Shift: 0-tick release = safe NO-OP */
            bs_log("bs_rec_up", ticks);
        } else if (top_mode == 2u) { /* Shift+TapREC */
            if (!ticks && held_ms < BS_TAP_MAX_MS) {
                if (bus && bus->push_event) {
                    (void)bus->push_event(BS_KEY_REC_P, 0u, 0u);
                    (void)bus->push_event(BS_KEY_REC_R, 0u, 0u);
                }
                bs_log("bs_rec_tap", held_ms);
            } else {
                bs_log("bs_rec_hold", ticks);
            }
        } else if (top_mode == 3u) { /* Latch MyDial (tap) */
            if (!ticks && held_ms < BS_TAP_MAX_MS) {
                if (st->my_on) bs_disable_my(st, "bs_my_rec_off");
                else (void)bs_enable_my(st, st->cfg[2], 1);
            } else {
                bs_log("bs_rec_hold", ticks);
            }
        } else if (top_mode == 4u) { /* Tap FilmSim */
            if (!ticks && held_ms < BS_TAP_MAX_MS) {
                if (bs_ui_toggle(st, "Film Simulations")) bs_log("bs_film_tap", 1u);
                else bs_log("bs_film_skip", 1u);
            } else {
                bs_log("bs_rec_hold", ticks);
            }
        }
        return MLV2_EVT_SWALLOW;
    }

    /* Trash/C (LV) 3-way coordinated enum. */
    if (eid == BS_KEY_TRASH_P && st->cfg[1] != 0u) {
        if (bs_modal_foreign(st)) {
            bs_log("bs_c_yield", bs_modal_owner(st));
            return MLV2_EVT_PASS;
        }
        if (st->cfg[1] == 1u) { /* Hold C (350 ms) -> My Dial */
            if (!st->c_claim) {
                st->c_claim = 1u;
                st->c_fired = 0u;
                st->c_press_ms = now;
                bs_log("bs_c_arm", 1u);
            }
            return MLV2_EVT_PASS; /* tap stays stock; release swallowed only if fired */
        }
        if (st->cfg[1] == 2u) { /* Tap C LV -> My Dial */
            if (st->my_on) bs_disable_my(st, "bs_c_tap_off");
            else (void)bs_enable_my(st, st->cfg[2], 1);
            return MLV2_EVT_SWALLOW;
        }
    }
    if (eid == BS_KEY_TRASH_R) {
        if (st->c_claim) {
            uint32_t fired = st->c_fired;
            st->c_claim = 0u;
            st->c_fired = 0u;
            if (fired || st->cfg[1] == 2u) return MLV2_EVT_SWALLOW;
            if (st->my_on) return MLV2_EVT_PASS;
            return MLV2_EVT_PASS;
        }
        if (st->cfg[1] == 2u && st->my_on) return MLV2_EVT_SWALLOW;
    }

    /* My Dial is active: consume wheel / dial ticks locally. */
    if (st->my_on) {
        if (bs_modal_foreign(st)) {
            bs_disable_my(st, "bs_my_preempt");
            return MLV2_EVT_PASS;
        }
        if (eid == BS_KEY_WHEEL_CW || eid == BS_KEY_DIAL_CW) {
            bs_my_tick(st, 1);
            return MLV2_EVT_SWALLOW;
        }
        if (eid == BS_KEY_WHEEL_CCW || eid == BS_KEY_DIAL_CCW) {
            bs_my_tick(st, -1);
            return MLV2_EVT_SWALLOW;
        }
        return MLV2_EVT_PASS;
    }

    return MLV2_EVT_PASS;
}

/* ---- low-priority wheel / L-R lock (ev +40) ---- */
static int bs_lock_cb(uint32_t eid, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    BsState *st = (BsState *)user;
    if (!st->active || st->cfg[6] == 0u) return MLV2_EVT_PASS;
    if (!bs_live_ok(st)) return MLV2_EVT_PASS;
    int hit = 0;
    if (eid == BS_KEY_WHEEL_CW || eid == BS_KEY_WHEEL_CCW) hit = 1;
    if (st->cfg[6] == 2u) {
        if (eid == BS_KEY_LEFT_P || eid == BS_KEY_LEFT_R ||
            eid == BS_KEY_RIGHT_P || eid == BS_KEY_RIGHT_R) hit = 1;
    }
    if (!hit) return MLV2_EVT_PASS;
    st->lock_hits++;
    if ((st->lock_hits & 0x1Fu) == 1u) bs_log("bs_lock", st->lock_hits);
    return MLV2_EVT_SWALLOW;
}

/* ---- ui_drain: only place allowed to call viewUnified2 +0x54aeb4 ---- */
static void bs_drain_cb(void *user) {
    BsState *st = (BsState *)user;
    if (!st->active || st->cfg[4] == 0u) {
        st->ev_probe_req = 0u;
        st->ev_force_hold = 0u;
        st->ev_soft_hold = 0u;
        return;
    }
    if (!st->ev_probe_req && !st->ev_force_hold) return;
    st->ev_probe_req = 0u;
    int32_t res;
    if (st->view_base >= 0x00100000u) {
        typedef int32_t (*ev_status_fn_t)(void);
        ev_status_fn_t fn = (ev_status_fn_t)(uintptr_t)(st->view_base + BS_VIEW_EV_STATUS_OFF + 1u);
        res = fn();
    } else {
        res = 0; /* fail-closed: no view base */
    }
    st->ev_knob_pos = (uint32_t)res;
    if (res == 0) {
        if (st->ev_force_hold) {
            st->ev_force_hold = 0u;
            bs_log("bs_ev_zero", st->ev_knob_pos);
        }
        if (st->ev_soft_hold) {
            st->ev_soft_hold = 0u;
            bs_log("bs_ev_release", st->ev_knob_pos);
        }
        if (st->ev_warn) {
            st->ev_warn = 0u;
        }
    } else if (st->ev_force_hold) {
        if (st->cfg[5] == 0u) {
            st->ev_soft_hold = 1u;
            bs_log("bs_ev_soft_hold", st->ev_knob_pos);
        } else {
            st->ev_warn = 1u;
            bs_log("bs_ev_warn", st->ev_knob_pos);
        }
    }
}

/* ---- render callback (priority -20; My Dial shelf / timer polling) ---- */
static void bs_render_cb(void *cmd, const void *records, int count, uint32_t phase, void *user) {
    (void)cmd;
    if (phase != MLV2_RENDER_BEFORE) return;
    BsState *st = (BsState *)user;
    if (!st->active) return;
    uint32_t now = bs_now_ms();
    bs_handle_pending_claims(st, now);
    if (!st->my_on) return;
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || st->s1_held) return;
    if (!bs_live_ok(st)) return;
    if ((uint32_t)records < 0x00100000u || (((uint32_t)records & 3u) != 0u) || count <= 0) return;
    uint32_t dev = (bus->version >= 3u && bus->query_panel_dev) ? (uint32_t)bus->query_panel_dev() : 1u;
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
        for (uint32_t k = 0; k < st->osd_map_count && k < BS_MAX_OSD_MAPS; k++) {
            uint32_t mpa = st->osd_map_pa[k], msz = st->osd_map_sz[k];
            if (pa >= mpa && (pa - mpa) <= msz && need <= msz - (pa - mpa)) {
                va = st->osd_map_va[k] + (pa - mpa);
                break;
            }
        }
        if (!va) continue;
        uint32_t stride = (uint32_t)src_w * 2u;
        st->render_hits++;
        bs_draw_shelf(st, va, stride, src_w, src_h, dev);
        __asm__ volatile("dsb" ::: "memory");
    }
}

/* ---- lifecycle ---- */
__attribute__((visibility("default")))
void bs_on(int arg) {
    (void)arg;
    BsState *st = bs_state();
    uint8_t saved_cfg[8];
    for (int i = 0; i < 8; i++) saved_cfg[i] = st->cfg[i];
    bs_memset(st, 0, sizeof(*st));
    for (int i = 0; i < 8; i++) st->cfg[i] = saved_cfg[i];
    st->magic = BS_MAGIC;
    st->self_base = bs_self_base();
    st->ev_h = -1; st->lock_h = -1; st->rnd_h = -1; st->drain_h = -1;
    bs_discover(st);
    bs_probe_osd_maps(st);
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (bus && bus->ev_subscribe) {
        st->ev_h = bus->ev_subscribe(st->self_base, -40, bs_ev_cb, st);
        st->lock_h = bus->ev_subscribe(st->self_base, 40, bs_lock_cb, st);
    }
    if (bus && bus->render_subscribe)
        st->rnd_h = bus->render_subscribe(st->self_base, MLV2_RENDER_BEFORE, -20, bs_render_cb, st);
    if (bus && bus->version >= 3u && (bus->caps & MLV2_BUS_CAP_UI_DISPATCH) && bus->ui_drain_register)
        st->drain_h = bus->ui_drain_register(st->self_base, bs_drain_cb, st);
    st->active = 1u;
    bs_log("bs_on", st->drain_h >= 0 ? 1u : 0u);
    bs_log("bs_bus", bus ? bus->caps : 0u);
}

__attribute__((visibility("default")))
void bs_off(int arg) {
    (void)arg;
    BsState *st = bs_state();
    st->active = 0u;
    if (st->my_on || st->owner_self) bs_disable_my(st, "bs_my_off");
    st->c_claim = 0u; st->c_fired = 0u;
    st->rec_hold = 0u; st->rec_tick = 0u;
    if (st->owner_self) bs_modal_release(st);
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (bus) {
        if (st->ev_h >= 0 && bus->ev_unsubscribe) (void)bus->ev_unsubscribe(st->ev_h);
        if (st->lock_h >= 0 && bus->ev_unsubscribe) (void)bus->ev_unsubscribe(st->lock_h);
        if (st->rnd_h >= 0 && bus->render_unsubscribe) (void)bus->render_unsubscribe(st->rnd_h);
        if (st->drain_h >= 0 && bus->ui_drain_unregister) (void)bus->ui_drain_unregister(st->drain_h);
    }
    st->ev_h = st->lock_h = st->rnd_h = st->drain_h = -1;
    bs_log("bs_off", st->render_hits);
}
