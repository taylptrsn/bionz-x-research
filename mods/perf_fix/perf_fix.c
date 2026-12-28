/* PerfFix v2: SMOD v2 RAM-only UI-pacing mod for Sony ILCE-7C FW 2.03 / ILCE-6400 2.00.
 *
 * Author / contributor: taylptrsn
 *
 * SMNU submenu (4 items, live-reconfigurable via pf_cfg_changed):
 *   0. Profile:       Crisp (Default) | Snappy | Aggressive | Custom
 *   1. Key Repeat:    Fast (60/25) | Faster (45/18) | Stock
 *   2. Anim Speed:    3x (2-4f) | 5x (1-2f) | Stock  (strict >= 1-frame floor)
 *   3. Scroll & Step: 60fps + 0.65 | 60fps + 0.85 | 60fps + 1.0 | Stock
 *
 * Diagnostics log (on ON / CFG / OFF only, zero hot-path I/O):
 *   /tmp_bt/mods/perf_fix.log
 */
#include <stdint.h>

#define PF_ANIM_CNT_OFF    0x170u
#define PF_ANIM_SANITY     0x1000u

#define PF_GRID_INTERP_OFF 0x364u
#define PF_FLOAT_0_50      0x3f000000u
#define PF_FLOAT_0_65      0x3f266666u
#define PF_FLOAT_0_85      0x3f59999au
#define PF_FLOAT_1_00      0x3f800000u

#define PF_WS_FRAMESTEP_OFF 0x480u

/* Submenu profiles & option values */
#define PF_PROF_CRISP      0u
#define PF_PROF_SNAPPY     1u
#define PF_PROF_AGGRESSIVE 2u
#define PF_PROF_CUSTOM     3u

#define PF_KR_FAST         0u  /* repeat0 <= 60, repeat <= 25 */
#define PF_KR_FASTER       1u  /* repeat0 <= 45, repeat <= 18 */
#define PF_KR_STOCK        2u

#define PF_ANIM_3X         0u  /* cur/3, clamp [2, 4] */
#define PF_ANIM_5X         1u  /* cur/5, clamp [1, 2] */
#define PF_ANIM_STOCK      2u

#define PF_SCR_065         0u  /* 60fps + 0.65f */
#define PF_SCR_085         1u  /* 60fps + 0.85f */
#define PF_SCR_100         2u  /* 60fps + 1.00f */
#define PF_SCR_STOCK       3u

#define PF_LOG_PATH        "/tmp_bt/mods/perf_fix.log"
#define PF_SYS_WRITE       4
#define PF_SYS_OPEN        5
#define PF_SYS_CLOSE       6
#define PF_O_LOG           (1 | 0x40 | 0x400) /* O_WRONLY | O_CREAT | O_APPEND */

/* First 4 bytes are SMNU config (bss_cfg_off = 0). Total size = 40 bytes (--bss 40). */
struct perf_fix_state {
    uint8_t  cfg_profile;
    uint8_t  cfg_key_repeat;
    uint8_t  cfg_anim;
    uint8_t  cfg_scroll;
    uint32_t enabled;
    uint32_t key_repeat_calls;
    uint32_t key_repeat_clamped;
    uint32_t anim_tuned;
    uint32_t grid_tuned;
    uint32_t ws_patched;
    uint32_t ws_orig_step;
    uint32_t active_kr;
    uint32_t active_anim;
    uint32_t active_scroll;
};

_Static_assert(sizeof(struct perf_fix_state) == 44u, "state size must match --bss 44");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define PF_STATE ((volatile struct perf_fix_state *)__smod_bss)

extern void *pf_get_widget_system(void) __attribute__((visibility("hidden")));
extern uint32_t pf_orig_set_key_repeat(int key_code, int stop, int repeat0, int repeat)
    __attribute__((visibility("hidden")));
extern void pf_orig_start_animate(void *self, int flag)
    __attribute__((visibility("hidden")));
extern void pf_orig_init_animate(void *self, int enable, uint32_t target, uint32_t frames)
    __attribute__((visibility("hidden")));
extern void pf_orig_flex_req_anim(void *self, uint32_t pt, uint32_t a, uint32_t b,
                                  uint32_t c, uint32_t d)
    __attribute__((visibility("hidden")));
extern void pf_orig_grid_scroll_dir(void *self, uint32_t dir, uint32_t mode, uint32_t step,
                                    uint32_t anim, uint32_t fval)
    __attribute__((visibility("hidden")));
extern void pf_orig_grid_set_area_pos(void *self, int pos, uint32_t foff, uint32_t anim)
    __attribute__((visibility("hidden")));
extern void pf_orig_grid_scroll_iib(void *self, int x, int y, uint32_t anim)
    __attribute__((visibility("hidden")));

/* ---- Minimal ARM EABI syscalls for bounded lifecycle logging ---- */
static inline int pf_sc3(int nr, int a, int b, int c) {
    register int r7 __asm__("r7") = nr;
    register int r0 __asm__("r0") = a;
    register int r1 __asm__("r1") = b;
    register int r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static char *pf_put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *pf_put_hex8(char *p, uint32_t v) {
    static const char hex[] = "0123456789abcdef";
    for (int i = 7; i >= 0; i--) {
        *p++ = hex[(v >> (i * 4)) & 0xfu];
    }
    return p;
}

static char *pf_put_cfg4(char *p, volatile struct perf_fix_state *st) {
    *p++ = (char)('0' + (st->cfg_profile & 7u));
    *p++ = (char)('0' + (st->cfg_key_repeat & 7u));
    *p++ = (char)('0' + (st->cfg_anim & 7u));
    *p++ = (char)('0' + (st->cfg_scroll & 7u));
    return p;
}

static void pf_log_buf(const char *buf, int len) {
    int fd = pf_sc3(PF_SYS_OPEN, (int)(uintptr_t)PF_LOG_PATH, PF_O_LOG, 0644);
    if (fd >= 0) {
        (void)pf_sc3(PF_SYS_WRITE, fd, (int)(uintptr_t)buf, len);
        (void)pf_sc3(PF_SYS_CLOSE, fd, 0, 0);
    }
}

static void pf_log_on(volatile struct perf_fix_state *st, uint32_t ws_new) {
    char buf[96];
    char *p = buf;
    p = pf_put_str(p, "pf_on  cfg=");
    p = pf_put_cfg4(p, st);
    p = pf_put_str(p, " ws_orig=");
    p = pf_put_hex8(p, st->ws_orig_step);
    p = pf_put_str(p, " ws_new=");
    p = pf_put_hex8(p, ws_new);
    *p++ = '\n';
    pf_log_buf(buf, (int)(p - buf));
}

static void pf_log_cfg(volatile struct perf_fix_state *st, uint32_t ws_step) {
    char buf[80];
    char *p = buf;
    p = pf_put_str(p, "pf_cfg cfg=");
    p = pf_put_cfg4(p, st);
    p = pf_put_str(p, " ws_step=");
    p = pf_put_hex8(p, ws_step);
    *p++ = '\n';
    pf_log_buf(buf, (int)(p - buf));
}

static void pf_log_off(volatile struct perf_fix_state *st, uint32_t ws_rst) {
    char buf[128];
    char *p = buf;
    p = pf_put_str(p, "pf_off kr_call=");
    p = pf_put_hex8(p, st->key_repeat_calls);
    p = pf_put_str(p, " kr_clmp=");
    p = pf_put_hex8(p, st->key_repeat_clamped);
    p = pf_put_str(p, " anim=");
    p = pf_put_hex8(p, st->anim_tuned);
    p = pf_put_str(p, " grid=");
    p = pf_put_hex8(p, st->grid_tuned);
    p = pf_put_str(p, " ws_rst=");
    p = pf_put_hex8(p, ws_rst);
    *p++ = '\n';
    pf_log_buf(buf, (int)(p - buf));
}

/* ---- Profile resolution & WidgetSystem frame-step apply/restore ---- */
static void pf_resolve_cfg(volatile struct perf_fix_state *st) {
    uint32_t prof = st->cfg_profile;
    if (prof == PF_PROF_CRISP) {
        st->active_kr = PF_KR_FAST;
        st->active_anim = PF_ANIM_3X;
        st->active_scroll = PF_SCR_065;
    } else if (prof == PF_PROF_SNAPPY) {
        st->active_kr = PF_KR_FASTER;
        st->active_anim = PF_ANIM_5X;
        st->active_scroll = PF_SCR_085;
    } else if (prof == PF_PROF_AGGRESSIVE) {
        st->active_kr = PF_KR_FASTER;
        st->active_anim = PF_ANIM_5X;
        st->active_scroll = PF_SCR_100;
    } else {
        st->active_kr = st->cfg_key_repeat;
        st->active_anim = st->cfg_anim;
        st->active_scroll = st->cfg_scroll;
    }
}

static uint32_t pf_apply_ws_step(volatile struct perf_fix_state *st) {
    void *ws = pf_get_widget_system();
    if (!ws) return 0xffffffffu;
    volatile uint32_t *step = (volatile uint32_t *)((uintptr_t)ws + PF_WS_FRAMESTEP_OFF);
    if (!st->ws_patched) {
        st->ws_orig_step = *step;
        st->ws_patched = 1u;
    }
    uint32_t want = (st->active_scroll == PF_SCR_STOCK) ? st->ws_orig_step : 0u;
    *step = want;
    return want;
}

static uint32_t pf_restore_ws_step(volatile struct perf_fix_state *st) {
    uint32_t rst = 0xffffffffu;
    if (st->ws_patched) {
        void *ws = pf_get_widget_system();
        if (ws) {
            volatile uint32_t *step = (volatile uint32_t *)((uintptr_t)ws + PF_WS_FRAMESTEP_OFF);
            *step = st->ws_orig_step;
            rst = st->ws_orig_step;
        }
        st->ws_patched = 0u;
    }
    return rst;
}

/* ---- Integer-only, division-free animation & scroll helpers ---- */
static uint32_t shorten_frames(uint32_t cur, uint32_t mode) {
    if (mode == PF_ANIM_5X) {
        /* Exact cur / 5 for cur < 4096: (cur * 52429) >> 18 */
        uint32_t target = (cur * 52429u) >> 18;
        if (target < 1u) target = 1u; /* hard >= 1-frame floor */
        if (target > 2u) target = 2u;
        return target;
    }
    /* PF_ANIM_3X: exact cur / 3 for cur < 4096: (cur * 43691) >> 17 */
    uint32_t target = (cur * 43691u) >> 17;
    if (target < 2u) target = 2u;     /* hard >= 1-frame floor */
    if (target > 4u) target = 4u;
    return target;
}

static void tune_anim_frames(void *self, volatile struct perf_fix_state *st) {
    if (!self) return;
    uint32_t mode = st->active_anim;
    if (mode == PF_ANIM_STOCK) return;
    uint32_t cap = (mode == PF_ANIM_5X) ? 2u : 4u;
    volatile uint32_t *frames = (volatile uint32_t *)((uintptr_t)self + PF_ANIM_CNT_OFF);
    uint32_t cur = *frames;
    if (cur > cap && cur < PF_ANIM_SANITY) {
        *frames = shorten_frames(cur, mode);
        st->anim_tuned++;
    }
}

static void boost_grid_interp(void *self, volatile struct perf_fix_state *st) {
    if (!self) return;
    uint32_t mode = st->active_scroll;
    if (mode == PF_SCR_STOCK) return;
    uint32_t target = PF_FLOAT_0_65;
    if (mode == PF_SCR_085) target = PF_FLOAT_0_85;
    else if (mode == PF_SCR_100) target = PF_FLOAT_1_00;
    volatile uint32_t *rate = (volatile uint32_t *)((uintptr_t)self + PF_GRID_INTERP_OFF);
    uint32_t cur = *rate;
    if (cur > 0u && cur < PF_FLOAT_0_50) {
        *rate = target;
        st->grid_tuned++;
    }
}

__attribute__((visibility("default")))
int perf_on(void) {
    volatile struct perf_fix_state *st = PF_STATE;
    st->key_repeat_calls = 0u;
    st->key_repeat_clamped = 0u;
    st->anim_tuned = 0u;
    st->grid_tuned = 0u;
    pf_resolve_cfg(st);
    uint32_t ws_new = pf_apply_ws_step(st);
    st->enabled = 1u;
    pf_log_on(st, ws_new);
    return 0;
}

__attribute__((visibility("default")))
int pf_cfg_changed(void) {
    volatile struct perf_fix_state *st = PF_STATE;
    pf_resolve_cfg(st);
    if (st->enabled) {
        uint32_t ws_step = pf_apply_ws_step(st);
        pf_log_cfg(st, ws_step);
    }
    return 0;
}

__attribute__((visibility("default")))
int perf_off(void) {
    volatile struct perf_fix_state *st = PF_STATE;
    st->enabled = 0u;
    uint32_t ws_rst = pf_restore_ws_step(st);
    pf_log_off(st, ws_rst);
    return 0;
}

__attribute__((visibility("default")))
uint32_t pf_hook_set_key_repeat(int key_code, int stop, int repeat0, int repeat) {
    volatile struct perf_fix_state *st = PF_STATE;
    st->key_repeat_calls++;
    if (st->enabled && stop == 0 && st->active_kr != PF_KR_STOCK) {
        int max0 = (st->active_kr == PF_KR_FASTER) ? 45 : 60;
        int maxr = (st->active_kr == PF_KR_FASTER) ? 18 : 25;
        int changed = 0;
        if (repeat0 > max0) {
            repeat0 = max0;
            changed = 1;
        }
        if (repeat > maxr) {
            repeat = maxr;
            changed = 1;
        }
        if (changed) {
            st->key_repeat_clamped++;
        }
    }
    return pf_orig_set_key_repeat(key_code, stop, repeat0, repeat);
}

__attribute__((visibility("default")))
void pf_hook_start_animate(void *self, int flag) {
    volatile struct perf_fix_state *st = PF_STATE;
    if (st->enabled) {
        tune_anim_frames(self, st);
    }
    pf_orig_start_animate(self, flag);
}

__attribute__((visibility("default")))
void pf_hook_init_animate(void *self, int enable, uint32_t target, uint32_t frames) {
    volatile struct perf_fix_state *st = PF_STATE;
    if (st->enabled && st->active_anim != PF_ANIM_STOCK) {
        uint32_t cap = (st->active_anim == PF_ANIM_5X) ? 2u : 4u;
        if (frames > cap && frames < PF_ANIM_SANITY) {
            frames = shorten_frames(frames, st->active_anim);
            st->anim_tuned++;
        }
    }
    pf_orig_init_animate(self, enable, target, frames);
}

__attribute__((visibility("default")))
void pf_hook_flex_req_anim(void *self, uint32_t pt, uint32_t a, uint32_t b,
                           uint32_t c, uint32_t d) {
    volatile struct perf_fix_state *st = PF_STATE;
    if (st->enabled) {
        tune_anim_frames(self, st);
    }
    pf_orig_flex_req_anim(self, pt, a, b, c, d);
}

__attribute__((visibility("default")))
void pf_hook_grid_scroll_dir(void *self, uint32_t dir, uint32_t mode, uint32_t step,
                             uint32_t anim, uint32_t fval) {
    volatile struct perf_fix_state *st = PF_STATE;
    if (st->enabled) {
        boost_grid_interp(self, st);
    }
    pf_orig_grid_scroll_dir(self, dir, mode, step, anim, fval);
}

__attribute__((visibility("default")))
void pf_hook_grid_set_area_pos(void *self, int pos, uint32_t foff, uint32_t anim) {
    volatile struct perf_fix_state *st = PF_STATE;
    if (st->enabled) {
        boost_grid_interp(self, st);
    }
    pf_orig_grid_set_area_pos(self, pos, foff, anim);
}

__attribute__((visibility("default")))
void pf_hook_grid_scroll_iib(void *self, int x, int y, uint32_t anim) {
    volatile struct perf_fix_state *st = PF_STATE;
    if (st->enabled) {
        boost_grid_interp(self, st);
    }
    pf_orig_grid_scroll_iib(self, x, y, anim);
}
