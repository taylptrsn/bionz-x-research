/* FocusZoom.mod — EVF Lever 4: 1-Tap / Auto-Cancel Focus Magnifier Punch-In
 * Author / contributor: taylptrsn
 *
 * Pure BUS1 v3, zero-hook, zero-/dev/mem, zero-RLC1, ALIGN(8) mod for Sony ILCE-7C FW 2.03.
 * Verification status: ILCE-7C FW 2.03 only — offline / Unicorn-verified (physical camera test pending).
 *
 * Skips Sony's 2-press focus-magnifier dance by injecting KEY_REMOTE_FOCUS_MAGNIFIER
 * (0x15080192 / 0x15080191, local code 0x1a000020) pairs on ui_tid via BUS1 v3 ui_drain_register() +
 * push_event(MLV2_UI_DRAIN_EVENT), and optionally auto-cancels back to 1x on S2 or S1 release.
 *
 * SMNU (5/8 rows, AUTO_ON = 0):
 *   0. Trigger:       Trash/C Tap | Top REC (Still) | AF-ON Dbl-Tap | Off
 *   1. Zoom Mode:     5.9x->11.7x->1x | 5.9x <-> 1x | 11.7x <-> 1x
 *   2. Auto-Cancel:   On S2 Release | On S1 Release | Off
 *   3. Display Gate:  LCD + EVF | EVF Only
 *   4. Reset on MENU: On | Off
 *
 * Log: /tmp_bt/mods/focus_zoom.log (capped at 8 KiB)
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

#define FZ_MAGIC          0x4D5A4346u /* "FCZM" */
#define FZ_LOG_PATH       "/tmp_bt/mods/focus_zoom.log"
#define FZ_LOG_MAX        8192
#define FZ_AFON_DBL_MS    400u

/* Raw ARM Linux syscall numbers */
#define SYS_READ          3
#define SYS_WRITE         4
#define SYS_OPEN          5
#define SYS_CLOSE         6
#define SYS_LSEEK         19
#define SYS_CLOCK_GETTIME 263

#define CLOCK_MONOTONIC   1

/* Verified ILCE-7C FW 2.03 EventManager IDs */
#define FZ_KEY_ZOOM_PRESS 0x15080192u /* KEY_REMOTE_FOCUS_MAGNIFIER (0x1a000020) */
#define FZ_KEY_ZOOM_REL   0x15080191u
#define FZ_KEY_DEL_PRESS  0x150100e2u
#define FZ_KEY_DEL_REL    0x150100e1u
#define FZ_KEY_REC_PRESS  0x150104c2u
#define FZ_KEY_REC_REL    0x150104c1u
#define FZ_KEY_AFON_PRESS 0x150103b2u
#define FZ_KEY_AFON_REL   0x150103b1u

#define FZ_KEY_S1_PRESS_A 0x15010022u
#define FZ_KEY_S1_PRESS_B 0x15010232u
#define FZ_KEY_S1_PRESS_C 0x15010292u
#define FZ_KEY_S1_REL_A   0x15010021u
#define FZ_KEY_S1_REL_B   0x15010231u
#define FZ_KEY_S1_REL_C   0x15010291u
#define FZ_KEY_S2_PRESS   0x15010032u
#define FZ_KEY_S2_REL     0x15010031u

#define FZ_KEY_MENU_PRESS 0x150100f2u
#define FZ_KEY_PLAY_PRESS 0x150100d2u

/* BUS1 event subscription priority (-128 highest .. +127 lowest) */
#define FZ_EV_PRIO        (-35)

struct fz_timespec {
    int32_t tv_sec;
    int32_t tv_nsec;
};

typedef struct {
    uint32_t magic;                /* +0x00 */
    uint8_t  cfg[8];               /* +0x04: SMNU config (submenu-bss-off = 4) */
    uint32_t self_base;            /* +0x0C */
    uint32_t bus_api_va;           /* +0x10 */
    volatile int32_t  ev_h;        /* +0x14 */
    volatile int32_t  drain_h;     /* +0x18 */
    volatile uint32_t active;      /* +0x1C */
    volatile uint32_t zoom_stage;  /* +0x20: 0=1x, 1=5.9x, 2=11.7x */
    volatile uint32_t pending_pairs;        /* +0x24 */
    volatile uint32_t pending_cancel;       /* +0x28 */
    volatile uint32_t pending_target_stage; /* +0x2C */
    volatile uint32_t swallow_rel_id;       /* +0x30 */
    volatile uint32_t last_afon_ms;         /* +0x34 */
    volatile uint32_t last_afon_valid;      /* +0x38 */
    volatile uint32_t punch_cnt;            /* +0x3C */
    volatile uint32_t cancel_cnt;           /* +0x40 */
    volatile uint32_t last_err;             /* +0x44 */
} FocusZoomState;

static inline long fz_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void fz_memset(void *dst, uint8_t v, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    while (n--) *d++ = v;
}

static uint32_t fz_self_base(void) {
    uint32_t pc;
    __asm__ volatile("adr %0, 1f\n1:\n" : "=r"(pc));
    return pc & ~0xFFFu;
}

/* Locate FocusZoomState in .bss immediately following the mod image (packed with --bss 256). */
__attribute__((noinline))
static FocusZoomState *fz_bss(void) {
    uint32_t ptr;
    __asm__ volatile(
        ".align 2\n"
        "adr %0, 3f\n"
        "b 2f\n"
        "3:\n"
        ".word _fz_bss_end - 3b\n"
        "2:\n"
        : "=r"(ptr)
    );
    uint32_t rel = *(const volatile uint32_t *)ptr;
    return (FocusZoomState *)(ptr + rel);
}

static uint32_t fz_div_u32(uint32_t num, uint32_t den) {
    uint32_t q = 0u, bit = 1u;
    if (!den) return 0u;
    while (den <= num && (den & 0x80000000u) == 0u) {
        den <<= 1;
        bit <<= 1;
    }
    while (bit) {
        if (num >= den) {
            num -= den;
            q |= bit;
        }
        den >>= 1;
        bit >>= 1;
    }
    return q;
}

static uint32_t fz_now_ms(void) {
    struct fz_timespec ts;
    ts.tv_sec = 0;
    ts.tv_nsec = 0;
    if (fz_sc3(SYS_CLOCK_GETTIME, CLOCK_MONOTONIC, (long)&ts, 0) != 0) {
        return 0u;
    }
    uint32_t sec_ms = (uint32_t)ts.tv_sec * 1000u;
    uint32_t ns_ms = fz_div_u32((uint32_t)ts.tv_nsec, 1000000u);
    return sec_ms + ns_ms;
}

static void fz_log(const char *tag, uint32_t val) {
    char buf[48];
    uint32_t n = 0u;
    while (tag[n] && n < 24u) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        uint32_t nib = (val >> s) & 0xFu;
        buf[n++] = (char)(nib < 10u ? ('0' + nib) : ('a' + (nib - 10u)));
    }
    buf[n++] = '\n';
    long fd = fz_sc3(SYS_OPEN, (long)FZ_LOG_PATH,
                     01 | 0100 | 02000 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        long sz = fz_sc3(SYS_LSEEK, fd, 0, 2 /* SEEK_END */);
        if (sz >= FZ_LOG_MAX) {
            fz_sc3(SYS_CLOSE, fd, 0, 0);
            fd = fz_sc3(SYS_OPEN, (long)FZ_LOG_PATH,
                        01 | 0100 | 01000 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
        }
        if (fd >= 0) {
            fz_sc3(SYS_WRITE, fd, (long)buf, (long)n);
            fz_sc3(SYS_CLOSE, fd, 0, 0);
        }
    }
}

static int fz_is_hex(char c, uint32_t *v) {
    if (c >= '0' && c <= '9') { *v = (uint32_t)(c - '0'); return 1; }
    if (c >= 'a' && c <= 'f') { *v = (uint32_t)(c - 'a' + 10); return 1; }
    if (c >= 'A' && c <= 'F') { *v = (uint32_t)(c - 'A' + 10); return 1; }
    return 0;
}

static int fz_parse_hex(const char *s, int *pos, int len, uint32_t *out) {
    uint32_t v = 0u, d = 0u;
    int got = 0;
    while (*pos < len && fz_is_hex(s[*pos], &d)) {
        v = (v << 4) | d;
        (*pos)++;
        got = 1;
    }
    if (got) *out = v;
    return got;
}

static int fz_contains(const char *s, int len, const char *needle) {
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

static uint32_t fz_maps_find_lib(const char *needle) {
    long fd = fz_sc3(SYS_OPEN, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return 0u;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t found = 0u;
    long n;
    while (!found && (n = fz_sc3(SYS_READ, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (fz_contains(line, lpos, needle) && fz_contains(line, lpos, "r-xp")) {
                    int p = 0;
                    uint32_t lo = 0u;
                    if (fz_parse_hex(line, &p, lpos, &lo) && lo) {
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
    fz_sc3(SYS_CLOSE, fd, 0, 0);
    return found;
}

static void fz_reset_state(FocusZoomState *st) {
    st->zoom_stage = 0u;
    st->pending_pairs = 0u;
    st->pending_cancel = 0u;
    st->pending_target_stage = 0u;
    st->swallow_rel_id = 0u;
    st->last_afon_ms = 0u;
    st->last_afon_valid = 0u;
}

static void fz_push_zoom_pairs(MlBusApi *bus, uint32_t pairs) {
    for (uint32_t i = 0u; i < pairs; i++) {
        bus->push_event(FZ_KEY_ZOOM_PRESS, 4u, 1u);
        bus->push_event(FZ_KEY_ZOOM_REL, 4u, 1u);
    }
}

/* Runs strictly on ui_tid via BUS1 v3 ui_drain_register(). */
static void fz_ui_drain_cb(void *user) {
    FocusZoomState *st = (FocusZoomState *)user;
    if (!st || !st->active) return;
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (!bus || !bus->push_event || !bus->query_live_view) return;

    if (st->pending_cancel) {
        st->pending_cancel = 0u;
        uint32_t stage = st->zoom_stage;
        if (stage > 0u && bus->query_live_view() == 0) {
            uint32_t pairs = (stage == 1u) ? 2u : 1u;
            fz_push_zoom_pairs(bus, pairs);
            st->zoom_stage = 0u;
            st->cancel_cnt++;
            fz_log("fz_can", pairs);
        } else {
            st->zoom_stage = 0u;
        }
        return;
    }

    uint32_t pairs = st->pending_pairs;
    if (pairs > 0u) {
        uint32_t tgt = st->pending_target_stage;
        st->pending_pairs = 0u;
        st->pending_target_stage = 0u;
        fz_push_zoom_pairs(bus, pairs);
        st->zoom_stage = tgt;
        st->punch_cnt++;
        fz_log("fz_zom", (pairs << 8) | (tgt & 0xFFu));
    }
}

static int fz_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    FocusZoomState *st = (FocusZoomState *)user;
    if (!st || !st->active) return MLV2_EVT_PASS;

    /* H01: POWER_OFF is never swallowable; clear all pending state and pass through. */
    if (event_id == MLV2_KEY_POWER_OFF) {
        fz_reset_state(st);
        return MLV2_EVT_PASS;
    }

    /* Always pass internal ui_drain wakeups and injected/physical zoom keys. */
    if (event_id == MLV2_UI_DRAIN_EVENT ||
        event_id == FZ_KEY_ZOOM_PRESS || event_id == FZ_KEY_ZOOM_REL) {
        return MLV2_EVT_PASS;
    }

    /* Consume matching release event for a previously swallowed trigger press. */
    if (st->swallow_rel_id != 0u && event_id == st->swallow_rel_id) {
        st->swallow_rel_id = 0u;
        return MLV2_EVT_SWALLOW;
    }

    if (event_id == FZ_KEY_MENU_PRESS || event_id == FZ_KEY_PLAY_PRESS) {
        if (st->cfg[4] == 0u) {
            fz_reset_state(st);
        }
        return MLV2_EVT_PASS;
    }

    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (!bus || !bus->query_live_view || !bus->push_event) return MLV2_EVT_PASS;

    int lv = bus->query_live_view();

    /* Resync zoom_stage whenever Live View is back (e.g. external timeout or exit). */
    if (lv == 1 && st->pending_pairs == 0u && st->pending_cancel == 0u) {
        st->zoom_stage = 0u;
    }

    /* Passive auto-cancel on S2 or S1 release (never swallow S1/S2). */
    if (st->zoom_stage > 0u && lv == 0 && st->pending_cancel == 0u) {
        int want_cancel = 0;
        if (st->cfg[2] == 0u && event_id == FZ_KEY_S2_REL) {
            want_cancel = 1;
        } else if (st->cfg[2] == 1u &&
                   (event_id == FZ_KEY_S1_REL_A || event_id == FZ_KEY_S1_REL_B ||
                    event_id == FZ_KEY_S1_REL_C)) {
            want_cancel = 1;
        }
        if (want_cancel) {
            st->pending_pairs = 0u;
            st->pending_target_stage = 0u;
            st->pending_cancel = 1u;
            bus->push_event(MLV2_UI_DRAIN_EVENT, 4u, 3u);
            return MLV2_EVT_PASS;
        }
    }

    /* Trigger gates */
    uint8_t trig = st->cfg[0];
    if (trig >= 3u) return MLV2_EVT_PASS; /* Off */

    /* Require clean non-modal, non-capture, non-Fn, non-classic-disp state. */
    if (bus->modal_get_owner && bus->modal_get_owner() != 0u) return MLV2_EVT_PASS;
    if (bus->capture_get_owner && bus->capture_get_owner() != 0u) return MLV2_EVT_PASS;
    if (bus->query_fn_menu && bus->query_fn_menu() != 0) return MLV2_EVT_PASS;
    if (bus->query_classic_disp && bus->query_classic_disp() != 0) return MLV2_EVT_PASS;

    /* Display gate: EVF Only requires panel_dev == 2. */
    if (st->cfg[3] == 1u) {
        if (!bus->query_panel_dev || bus->query_panel_dev() != 2) return MLV2_EVT_PASS;
    }

    /* Require Live View (punch-in from 1x) or currently zoomed (cycle/exit). */
    if (lv != 1 && st->zoom_stage == 0u) return MLV2_EVT_PASS;

    uint32_t match_rel = 0u;
    if (trig == 0u && event_id == FZ_KEY_DEL_PRESS) {
        match_rel = FZ_KEY_DEL_REL;
    } else if (trig == 1u && event_id == FZ_KEY_REC_PRESS) {
        match_rel = FZ_KEY_REC_REL;
    } else if (trig == 2u && event_id == FZ_KEY_AFON_PRESS) {
        uint32_t now = fz_now_ms();
        if (st->last_afon_valid && (uint32_t)(now - st->last_afon_ms) <= FZ_AFON_DBL_MS) {
            st->last_afon_valid = 0u;
            match_rel = FZ_KEY_AFON_REL;
        } else {
            st->last_afon_ms = now;
            st->last_afon_valid = 1u;
            return MLV2_EVT_PASS;
        }
    } else {
        return MLV2_EVT_PASS;
    }

    /* Compute zoom press/release pair count & next stage. */
    uint8_t mode = st->cfg[1];
    uint32_t stage = st->zoom_stage;
    uint32_t pairs = 0u;
    uint32_t tgt = 0u;

    if (stage == 0u) {
        if (mode == 2u) { /* 11.7x <-> 1x */
            pairs = 3u;
            tgt = 2u;
        } else {          /* 5.9x->11.7x->1x or 5.9x <-> 1x */
            pairs = 2u;
            tgt = 1u;
        }
    } else if (stage == 1u) {
        if (mode == 0u) { /* 5.9x -> 11.7x */
            pairs = 1u;
            tgt = 2u;
        } else {          /* 5.9x -> 1x */
            pairs = 2u;
            tgt = 0u;
        }
    } else {              /* 11.7x -> 1x */
        pairs = 1u;
        tgt = 0u;
    }

    st->swallow_rel_id = match_rel;
    st->pending_cancel = 0u;
    st->pending_target_stage = tgt;
    st->pending_pairs = pairs;
    bus->push_event(MLV2_UI_DRAIN_EVENT, 4u, 3u);
    return MLV2_EVT_SWALLOW;
}

__attribute__((visibility("default")))
void fz_cfg(int reason) {
    (void)reason; /* core.c always passes 2 (not sub_idx) */
    FocusZoomState *st = fz_bss();
    if (st->cfg[0] >= 3u) {
        fz_reset_state(st);
    }
    fz_log("fz_cfg",
           ((uint32_t)st->cfg[0] << 24) | ((uint32_t)st->cfg[1] << 16) |
               ((uint32_t)st->cfg[2] << 8) | st->cfg[3]);
}

__attribute__((visibility("default")))
void fz_on(int arg) {
    (void)arg;
    FocusZoomState *st = fz_bss();
    uint8_t saved_cfg[8];
    for (int i = 0; i < 8; i++) saved_cfg[i] = st->cfg[i];
    fz_memset(st, 0, sizeof(*st));
    for (int i = 0; i < 8; i++) st->cfg[i] = saved_cfg[i];
    st->magic = FZ_MAGIC;
    st->self_base = fz_self_base();
    st->ev_h = -1;
    st->drain_h = -1;

    uint32_t tc = fz_maps_find_lib("/libtestcmd.so");
    if (tc) {
        uint32_t slot = *(volatile uint32_t *)(tc + 0x2800u);
        if (slot >= 0x100000u) {
            ShimState *s = (ShimState *)slot;
            if (s->magic == MLV2_SHIM_MAGIC && s->bus_api_magic == MLV2_BUS_API_MAGIC) {
                st->bus_api_va = (uint32_t)s->bus_api;
            }
        }
    }

    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (!bus || bus->magic != MLV2_BUS_API_MAGIC || bus->version < 3u ||
        !(bus->caps & MLV2_BUS_CAP_EV) || !(bus->caps & MLV2_BUS_CAP_UI_DISPATCH) ||
        !bus->ev_subscribe || !bus->ui_drain_register || !bus->push_event ||
        !bus->query_live_view) {
        st->last_err = 1u;
        fz_log("fz_nob", bus ? bus->version : 0u);
        return;
    }

    st->ev_h = bus->ev_subscribe(st->self_base, FZ_EV_PRIO, fz_ev_cb, st);
    st->drain_h = bus->ui_drain_register(st->self_base, fz_ui_drain_cb, st);
    if (st->ev_h <= 0 || st->drain_h <= 0) {
        if (st->ev_h > 0 && bus->ev_unsubscribe) bus->ev_unsubscribe(st->ev_h);
        if (st->drain_h > 0 && bus->ui_drain_unregister) bus->ui_drain_unregister(st->drain_h);
        st->ev_h = -1;
        st->drain_h = -1;
        st->last_err = 2u;
        fz_log("fz_sub", 2u);
        return;
    }

    st->active = 1u;
    fz_log("fz_on", bus->caps);
}

__attribute__((visibility("default")))
void fz_off(int arg) {
    (void)arg;
    FocusZoomState *st = fz_bss();
    st->active = 0u;
    fz_reset_state(st);
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (bus) {
        if (st->ev_h > 0 && bus->ev_unsubscribe) bus->ev_unsubscribe(st->ev_h);
        if (st->drain_h > 0 && bus->ui_drain_unregister) bus->ui_drain_unregister(st->drain_h);
    }
    st->ev_h = -1;
    st->drain_h = -1;
    fz_log("fz_off", st->punch_cnt);
}
