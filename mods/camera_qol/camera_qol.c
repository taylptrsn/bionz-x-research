/* CameraQoL.mod — Consolidated Always-On QoL Bundle for Sony ILCE-7C FW 2.03
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (bundle offline / Unicorn-verified; all 5
 * components individually physical-verified in E2600016–E2600031).
 *
 * Consolidates 5 set-and-forget mods into 1 Tab 7 entry (8/8 SMOD hooks, 6/8 SMNU rows):
 *   0. UI PerfFix:     Crisp (Default) | Snappy | Aggressive | Stock   (7 libObj.so hooks + WS 60 fps)
 *   1. UXC Anims:      On (Default) | Off                              (PerfFix v2.1 GOT redirect)
 *   2. LRU Cache:      16 (Default) | 24 | 8 (Stock)                   (LruBump libObj.so +0x0085ed00)
 *   3. Rear LCD 60fps: On (Default) | Off                              (BUS1 v3 bkup_ovrs 0x01071489)
 *   4. ISO Min SS:     Off | 1/250 s | 1/500 s | 1/1000 s | 1/8000 s | 1/25600 s
 *   5. Silent Unlock:  On (Default) | Off                              (ExcMgr hook + DefInh + strobe gate)
 *
 * Log: /tmp_bt/mods/camera_qol.log (capped at 8 KiB)
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

#define QOL_LOG_PATH         "/tmp_bt/mods/camera_qol.log"
#define QOL_LOG_MAX          8192
#define QOL_MAPS_PATH        "/proc/self/maps"

#define SYS_READ             3
#define SYS_WRITE            4
#define SYS_OPEN             5
#define SYS_CLOSE            6
#define SYS_LSEEK            19
#define SYS_MUNMAP           91
#define SYS_MPROTECT         125
#define SYS_MMAP2            192
#define NR_CACHEFLUSH        0x0f0002

#define O_RDONLY             0
#define O_LOG_APP            (1 | 0x40 | 0x400) /* O_WRONLY|O_CREAT|O_APPEND */
#define O_LOG_TRUNC          (1 | 0x40 | 0x200) /* O_WRONLY|O_CREAT|O_TRUNC  */
#define O_DEV_RW             (2 | 04010000)     /* O_RDWR|O_SYNC */
#define PROT_R               1
#define PROT_RW              (1 | 2)
#define PROT_RX              (1 | 4)
#define PROT_RWX             (1 | 2 | 4)

/* PerfFix v2.1 constants (ILCE-7C FW 2.03) */
#define PF_ANIM_CNT_OFF      0x170u
#define PF_ANIM_SANITY       0x1000u
#define PF_GRID_INTERP_OFF   0x364u
#define PF_FLOAT_0_50        0x3f000000u
#define PF_FLOAT_0_65        0x3f266666u
#define PF_FLOAT_0_85        0x3f59999au
#define PF_FLOAT_1_00        0x3f800000u
#define PF_WS_FRAMESTEP_OFF  0x480u
#define PF_OFF_SET_DUR_FN    0x005ee495u
#define PF_GOT_LIBOBJ_DUR    0x013d4014u
#define PF_GOT_VU2_DUR       0x00b854a4u
#define PF_PLT0_LIBOBJ       0x00107e0cu
#define PF_PLT0_VU2          0x00180d2cu
#define PF_UXC_FLOOR_MS      16u
#define PF_UXC_SANITY_MS     10000u

/* LruBump constants (ILCE-7C FW 2.03) */
#define LB_OFF_LRU_CMP7      0x0085ed00u
#define LB_STOCK_CMP_R3_7    0x2b07u
#define LB_NEXT_BLS_1C       0xd90bu

/* RearLcd60fps via BUS1 v3 bkup_ovrs */
#define BK4_LCD_EE_FPS       0x01071489u

/* IsoMinSS constants (ILCE-7C FW 2.03) */
#define AVCAM_PHYS_BASE      0x035C6000u
#define ORIL_MAGIC_0         0xEA00000Au
#define ORIL_MAGIC_1         0x4C49524Fu
#define ORIL_VERSION         4u
#define ORIL_A7C203_VA       0x64588400u
#define ORIL_A7C203_SZ       0x000CA5C4u
#define A7C203_AE_MODE_PA    0x044B393Cu
#define A7C203_LIRO_MODE_PA  0x044B6450u

/* SilentShutterUnlock constants (ILCE-7C FW 2.03) */
#define SILENT_STROBE_OFF    0x00b4de34u /* libObj.so +0x00b4de34 (0x06865e34 - 0x05d18000) */
#define DEF_INH_WORDS_PER_FEAT        200u
#define DEF_INH_TBL_OFF               0x00021e98u /* libSysDef.so +0x21e98 (0x05692e98 - 0x05671000) */
#define FEAT_SILENT_SHUTTER           0x0832u
#define PARAM_SILENT_SHUTTER_MODE     0x9983u
#define PARAM_EXC_SILENT_SHUTTER_MODE 0xa013u
#define PARAM_EXPOSURE_MODE           0x95c8u
#define PARAM_MANUAL_EXPOSURE_MODE    0x95bdu
#define PARAM_PSEUDO_REC_MODE         0x963fu
#define PARAM_SCENE_SELECT            0x9813u
#define PARAM_CAMERA_RECORDING_MODE   0x9b7fu
#define PARAM_EXC_SHOOT_MODE          0xc00du
#define PARAM_EXC_MODE_DIAL           0xc0f1u
#define PARAM_PP_MODE                 0x9a53u
#define PARAM_PP_SUB_FIRST            0x9673u
#define PARAM_PP_SUB_LAST             0x9691u
#define PARAM_PP_CC_FIRST             0x9a47u
#define PARAM_PP_CC_LAST              0x9a52u
#define PARAM_PICTURE_EFFECT          0x9754u
#define PARAM_PICTURE_EFFECT_GAMMA    0x9a19u
#define PARAM_DRO_LEVEL               0x95cbu
#define PARAM_HDR_LEVEL               0x95ceu
#define PARAM_AUTO_HDR                0x9818u
#define PARAM_ISO_SPEED_RATE          0x951eu
#define PARAM_MULTI_FRAME_NR          0x9811u
#define PARAM_MULTI_SHOT_NR_LEVEL     0x9989u
#define PARAM_MULTI_FRAME_NR_LEVEL    0x9999u

struct camera_qol_state {
    uint8_t  cfg[8];             /* +0x00: SMNU config (cfg[0..5] used) */
    uint32_t enabled;            /* +0x08 */
    uint32_t self_base;          /* +0x0C */
    uint32_t libobj_base;        /* +0x10 */
    uint32_t vu2_base;           /* +0x14 */
    uint32_t tc_base;            /* +0x18 */
    uint32_t bus_api_va;         /* +0x1C */
    uint32_t sysdef_base;        /* +0x20 */
    uint32_t silent_res_va;      /* +0x24: runtime libObj.so +0x00c8bd8d */

    /* PerfFix v2.1 */
    uint32_t pf_kr_max0;
    uint32_t pf_kr_maxr;
    uint32_t pf_anim_mode;       /* 0=3x, 1=5x, 2=stock */
    uint32_t pf_scroll_target;   /* float bits, 0=stock */
    uint32_t pf_ws_patched;
    uint32_t pf_ws_orig_step;
    uint32_t pf_got_patched_mask;
    uint32_t pf_got_orig_dur;
    uint32_t pf_got_libobj_slot;
    uint32_t pf_got_vu2_slot;
    uint32_t pf_got_orig_lib_word;
    uint32_t pf_got_orig_vu2_word;
    uint32_t pf_kr_calls;
    uint32_t pf_anim_tuned;
    uint32_t pf_grid_tuned;
    uint32_t pf_uxc_scaled;

    /* LruBump */
    uint32_t lb_patched;
    uint32_t lb_orig_half;
    uint32_t lb_cur_half;

    /* RearLcd60fps */
    uint32_t lcd60_active;

    /* IsoMinSS */
    uint32_t ms_saved_valid;
    uint32_t ms_saved_mode;
    uint32_t ms_saved_denom;
    uint16_t ms_saved_numer;
    uint16_t ms_pad;
    uint32_t ms_saved2_valid;
    uint32_t ms_saved2_mode;
    uint32_t ms_saved2_denom;
    uint16_t ms_saved2_numer;
    uint16_t ms_pad2;

    /* SilentShutterUnlock */
    uint32_t su_inh_patched;
    uint32_t su_inh_cleared;
    uint32_t su_gate_code;
    uint32_t su_bypass_count;
    uint32_t su_saved_silent[13];
    uint32_t su_saved_mode[3];
};

_Static_assert(sizeof(struct camera_qol_state) <= 256u, "state must fit --bss 256");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define QOL_STATE ((volatile struct camera_qol_state *)__smod_bss)

/* Trampoline exports */
typedef void (*pf_set_dur_fn_t)(void *self, uint32_t ms);
extern void *pf_get_widget_system(void) __attribute__((visibility("hidden")));
extern uint32_t pf_orig_set_key_repeat(int key_code, int stop, int repeat0, int repeat) __attribute__((visibility("hidden")));
extern void pf_orig_start_animate(void *self, int flag) __attribute__((visibility("hidden")));
extern void pf_orig_init_animate(void *self, int enable, uint32_t target, uint32_t frames) __attribute__((visibility("hidden")));
extern void pf_orig_flex_req_anim(void *self, uint32_t pt, uint32_t a, uint32_t b, uint32_t c, uint32_t d) __attribute__((visibility("hidden")));
extern void pf_orig_grid_scroll_dir(void *self, uint32_t dir, uint32_t mode, uint32_t step, uint32_t anim, uint32_t fval) __attribute__((visibility("hidden")));
extern void pf_orig_grid_set_area_pos(void *self, int pos, uint32_t foff, uint32_t anim) __attribute__((visibility("hidden")));
extern void pf_orig_grid_scroll_iib(void *self, int x, int y, uint32_t anim) __attribute__((visibility("hidden")));
extern uint32_t silent_orig_check(void *self, uint32_t src_param, uint32_t src_val, uint32_t dst_param, uint32_t dst_val, uint32_t *out_buf, uint32_t resume_va) __attribute__((visibility("hidden")));
extern volatile uint32_t *silent_get_inh_ref_tbl(void) __attribute__((visibility("hidden")));
extern volatile uint16_t *silent_get_strobe_gate(void) __attribute__((visibility("hidden")));

static inline long q_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static inline long q_sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static void q_cacheflush(uint32_t start, uint32_t end) {
    q_sc3(NR_CACHEFLUSH, (long)start, (long)end, 0);
}

static uint32_t q_self_base(void) {
    uint32_t pc;
    __asm__ volatile("adr %0, 1f\n1:\n" : "=r"(pc));
    return pc & ~0xfffu;
}

static char *q_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *q_hex8(char *p, uint32_t v) {
    for (int i = 28; i >= 0; i -= 4) {
        uint32_t d = (v >> i) & 0xfu;
        *p++ = (char)(d < 10u ? ('0' + d) : ('a' + d - 10u));
    }
    return p;
}

static void q_log(const char *tag, uint32_t a, uint32_t b) {
    char buf[96];
    char *p = buf;
    p = q_str(p, tag);
    p = q_str(p, " a=");
    p = q_hex8(p, a);
    p = q_str(p, " b=");
    p = q_hex8(p, b);
    *p++ = '\n';
    long fd = q_sc3(SYS_OPEN, (long)QOL_LOG_PATH, O_LOG_APP, 0644);
    if (fd >= 0) {
        if (q_sc3(SYS_LSEEK, fd, 0, 2) >= QOL_LOG_MAX) {
            q_sc3(SYS_CLOSE, fd, 0, 0);
            fd = q_sc3(SYS_OPEN, (long)QOL_LOG_PATH, O_LOG_TRUNC, 0644);
        }
        if (fd >= 0) {
            q_sc3(SYS_WRITE, fd, (long)buf, (long)(p - buf));
            q_sc3(SYS_CLOSE, fd, 0, 0);
        }
    }
}

/* ---- /proc/self/maps lookup ---- */
static int q_hex(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int q_contains(const char *line, int len, const char *needle) {
    int nl = 0;
    while (needle[nl]) nl++;
    for (int i = 0; i + nl <= len; i++) {
        int ok = 1;
        for (int j = 0; j < nl; j++) {
            if (line[i + j] != needle[j]) { ok = 0; break; }
        }
        if (ok) return 1;
    }
    return 0;
}

static uint32_t q_parse_base(const char *line, int llen) {
    uint32_t val = 0u;
    int dcnt = 0;
    for (int k = 0; k < llen && k < 8; k++) {
        int d = q_hex(line[k]);
        if (d < 0) break;
        val = (val << 4) | (uint32_t)d;
        dcnt++;
    }
    return (dcnt >= 4 && val >= 0x00100000u) ? val : 0u;
}

static void q_discover_bases(volatile struct camera_qol_state *st) {
    st->libobj_base = 0u;
    st->vu2_base = 0u;
    st->tc_base = 0u;
    st->sysdef_base = 0u;
    st->bus_api_va = 0u;
    long fd = q_sc3(SYS_OPEN, (long)QOL_MAPS_PATH, O_RDONLY, 0);
    if (fd >= 0) {
        char buf[512], line[256];
        int llen = 0;
        long nr;
        while ((nr = q_sc3(SYS_READ, fd, (long)buf, sizeof(buf))) > 0) {
            for (long i = 0; i < nr; i++) {
                char ch = buf[i];
                if (ch == '\n') {
                    if (llen > 20 && q_contains(line, llen, "r-xp")) {
                        if (!st->libobj_base && q_contains(line, llen, "libObj.so"))
                            st->libobj_base = q_parse_base(line, llen);
                        else if (!st->vu2_base && q_contains(line, llen, "viewUnified2.so"))
                            st->vu2_base = q_parse_base(line, llen);
                        else if (!st->tc_base && q_contains(line, llen, "libtestcmd.so"))
                            st->tc_base = q_parse_base(line, llen);
                        else if (!st->sysdef_base && q_contains(line, llen, "libSysDef.so"))
                            st->sysdef_base = q_parse_base(line, llen);
                    }
                    llen = 0;
                } else if (llen < (int)sizeof(line) - 1) {
                    line[llen++] = ch;
                }
            }
        }
        q_sc3(SYS_CLOSE, fd, 0, 0);
    }
    if (st->libobj_base) st->silent_res_va = st->libobj_base + 0x00c8bd8du;
    if (st->tc_base) {
        uint32_t slot = *(const volatile uint32_t *)(uintptr_t)(st->tc_base + 0x2800u);
        if (slot >= 0x00100000u) {
            ShimState *ss = (ShimState *)(uintptr_t)slot;
            if (ss->magic == MLV2_SHIM_MAGIC && ss->bus_api_magic == MLV2_BUS_API_MAGIC) {
                st->bus_api_va = (uint32_t)(uintptr_t)ss->bus_api;
            }
        }
    }
}

/* ---- 1. PerfFix v2.1 ---- */
__attribute__((visibility("default")))
void pf_got_set_duration_time(void *self, uint32_t ms) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u && st->cfg[1] == 0u && ms > 0u && ms < PF_UXC_SANITY_MS) {
        uint32_t scaled = (st->pf_anim_mode == 1u)
            ? ((ms * 52429u) >> 18)   /* ms / 5 */
            : ((ms * 43691u) >> 17);  /* ms / 3 */
        if (scaled < PF_UXC_FLOOR_MS) scaled = PF_UXC_FLOOR_MS;
        if (scaled < ms) {
            ms = scaled;
            st->pf_uxc_scaled++;
        }
    }
    pf_set_dur_fn_t orig = (pf_set_dur_fn_t)(uintptr_t)st->pf_got_orig_dur;
    if (orig) orig(self, ms);
}

static int q_write_got(uint32_t slot_va, uint32_t value) {
    uint32_t page = slot_va & ~0xfffu;
    if (q_sc3(SYS_MPROTECT, (long)page, 4096, PROT_RW) != 0) return 0;
    *(volatile uint32_t *)(uintptr_t)slot_va = value;
    __asm__ volatile("dsb sy" ::: "memory");
    return 1;
}

static void pf_resolve(volatile struct camera_qol_state *st) {
    uint8_t p = st->cfg[0];
    if (p == 1u) { /* Snappy */
        st->pf_kr_max0 = 45u; st->pf_kr_maxr = 18u;
        st->pf_anim_mode = 1u; st->pf_scroll_target = PF_FLOAT_0_85;
    } else if (p == 2u) { /* Aggressive */
        st->pf_kr_max0 = 45u; st->pf_kr_maxr = 18u;
        st->pf_anim_mode = 1u; st->pf_scroll_target = PF_FLOAT_1_00;
    } else if (p == 3u) { /* Stock */
        st->pf_kr_max0 = 0u; st->pf_kr_maxr = 0u;
        st->pf_anim_mode = 2u; st->pf_scroll_target = 0u;
    } else { /* Crisp (Default) */
        st->pf_kr_max0 = 60u; st->pf_kr_maxr = 25u;
        st->pf_anim_mode = 0u; st->pf_scroll_target = PF_FLOAT_0_65;
    }
}

static void pf_apply_ws(volatile struct camera_qol_state *st, int restore) {
    void *ws = pf_get_widget_system();
    if (!ws) return;
    volatile uint32_t *step = (volatile uint32_t *)((uintptr_t)ws + PF_WS_FRAMESTEP_OFF);
    if (restore) {
        if (st->pf_ws_patched) {
            *step = st->pf_ws_orig_step;
            st->pf_ws_patched = 0u;
        }
        return;
    }
    if (!st->pf_ws_patched) {
        st->pf_ws_orig_step = *step;
        st->pf_ws_patched = 1u;
    }
    *step = (st->cfg[0] == 3u) ? st->pf_ws_orig_step : 0u;
}

static void pf_apply_got(volatile struct camera_qol_state *st, int enable) {
    if (!enable) {
        if ((st->pf_got_patched_mask & 1u) && st->pf_got_libobj_slot)
            q_write_got(st->pf_got_libobj_slot, st->pf_got_orig_lib_word);
        if ((st->pf_got_patched_mask & 2u) && st->pf_got_vu2_slot)
            q_write_got(st->pf_got_vu2_slot, st->pf_got_orig_vu2_word);
        st->pf_got_patched_mask = 0u;
        return;
    }
    if (st->pf_got_patched_mask || !st->libobj_base) return;
    uint32_t want_orig = st->libobj_base + PF_OFF_SET_DUR_FN;
    uint32_t hook_va = (uint32_t)(uintptr_t)&pf_got_set_duration_time;
    st->pf_got_orig_dur = want_orig;

    uint32_t s_lib = st->libobj_base + PF_GOT_LIBOBJ_DUR;
    uint32_t cur_lib = *(volatile uint32_t *)(uintptr_t)s_lib;
    if (cur_lib == want_orig || cur_lib == st->libobj_base + PF_PLT0_LIBOBJ) {
        st->pf_got_orig_lib_word = cur_lib;
        if (q_write_got(s_lib, hook_va)) {
            st->pf_got_libobj_slot = s_lib;
            st->pf_got_patched_mask |= 1u;
        }
    }
    if (st->vu2_base) {
        uint32_t s_vu2 = st->vu2_base + PF_GOT_VU2_DUR;
        uint32_t cur_vu2 = *(volatile uint32_t *)(uintptr_t)s_vu2;
        if (cur_vu2 == want_orig || cur_vu2 == st->vu2_base + PF_PLT0_VU2) {
            st->pf_got_orig_vu2_word = cur_vu2;
            if (q_write_got(s_vu2, hook_va)) {
                st->pf_got_vu2_slot = s_vu2;
                st->pf_got_patched_mask |= 2u;
            }
        }
    }
}

static uint32_t pf_shorten(uint32_t cur, uint32_t mode) {
    if (mode == 1u) {
        uint32_t t = (cur * 52429u) >> 18;
        if (t < 1u) t = 1u;
        if (t > 2u) t = 2u;
        return t;
    }
    uint32_t t = (cur * 43691u) >> 17;
    if (t < 2u) t = 2u;
    if (t > 4u) t = 4u;
    return t;
}

static void pf_tune_anim(void *self, volatile struct camera_qol_state *st) {
    if (!self || st->pf_anim_mode == 2u) return;
    uint32_t cap = (st->pf_anim_mode == 1u) ? 2u : 4u;
    volatile uint32_t *f = (volatile uint32_t *)((uintptr_t)self + PF_ANIM_CNT_OFF);
    uint32_t cur = *f;
    if (cur > cap && cur < PF_ANIM_SANITY) {
        *f = pf_shorten(cur, st->pf_anim_mode);
        st->pf_anim_tuned++;
    }
}

static void pf_boost_grid(void *self, volatile struct camera_qol_state *st) {
    if (!self || !st->pf_scroll_target) return;
    volatile uint32_t *r = (volatile uint32_t *)((uintptr_t)self + PF_GRID_INTERP_OFF);
    uint32_t cur = *r;
    if (cur > 0u && cur < PF_FLOAT_0_50) {
        *r = st->pf_scroll_target;
        st->pf_grid_tuned++;
    }
}

__attribute__((visibility("default")))
uint32_t pf_hook_set_key_repeat(int key_code, int stop, int repeat0, int repeat) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && stop == 0 && st->cfg[0] != 3u && st->pf_kr_max0) {
        st->pf_kr_calls++;
        if (repeat0 > (int)st->pf_kr_max0) repeat0 = (int)st->pf_kr_max0;
        if (repeat > (int)st->pf_kr_maxr) repeat = (int)st->pf_kr_maxr;
    }
    return pf_orig_set_key_repeat(key_code, stop, repeat0, repeat);
}

__attribute__((visibility("default")))
void pf_hook_start_animate(void *self, int flag) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u) pf_tune_anim(self, st);
    pf_orig_start_animate(self, flag);
}

__attribute__((visibility("default")))
void pf_hook_init_animate(void *self, int enable, uint32_t target, uint32_t frames) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u && st->pf_anim_mode != 2u) {
        uint32_t cap = (st->pf_anim_mode == 1u) ? 2u : 4u;
        if (frames > cap && frames < PF_ANIM_SANITY) {
            frames = pf_shorten(frames, st->pf_anim_mode);
            st->pf_anim_tuned++;
        }
    }
    pf_orig_init_animate(self, enable, target, frames);
}

__attribute__((visibility("default")))
void pf_hook_flex_req_anim(void *self, uint32_t pt, uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u) pf_tune_anim(self, st);
    pf_orig_flex_req_anim(self, pt, a, b, c, d);
}

__attribute__((visibility("default")))
void pf_hook_grid_scroll_dir(void *self, uint32_t dir, uint32_t mode, uint32_t step, uint32_t anim, uint32_t fval) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u) pf_boost_grid(self, st);
    pf_orig_grid_scroll_dir(self, dir, mode, step, anim, fval);
}

__attribute__((visibility("default")))
void pf_hook_grid_set_area_pos(void *self, int pos, uint32_t foff, uint32_t anim) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u) pf_boost_grid(self, st);
    pf_orig_grid_set_area_pos(self, pos, foff, anim);
}

__attribute__((visibility("default")))
void pf_hook_grid_scroll_iib(void *self, int x, int y, uint32_t anim) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[0] != 3u) pf_boost_grid(self, st);
    pf_orig_grid_scroll_iib(self, x, y, anim);
}

/* ---- 2. LruBump ---- */
static void lb_write_half(uint32_t addr, uint16_t half) {
    uint32_t page = addr & ~0xfffu;
    if (q_sc3(SYS_MPROTECT, (long)page, 4096, PROT_RWX) != 0) return;
    *(volatile uint16_t *)(uintptr_t)addr = half;
    __asm__ volatile("dsb sy" ::: "memory");
    q_cacheflush(addr & ~3u, (addr + 7u) & ~3u);
    __asm__ volatile("isb" ::: "memory");
    q_sc3(SYS_MPROTECT, (long)page, 4096, PROT_RX);
}

static void lb_apply(volatile struct camera_qol_state *st, int restore) {
    if (!st->libobj_base) return;
    uint32_t addr = st->libobj_base + LB_OFF_LRU_CMP7;
    if (restore) {
        if (st->lb_patched) {
            lb_write_half(addr, (uint16_t)st->lb_orig_half);
            st->lb_cur_half = st->lb_orig_half;
            st->lb_patched = 0u;
        }
        return;
    }
    if (!st->lb_patched) {
        uint16_t cur = *(volatile uint16_t *)(uintptr_t)addr;
        uint16_t nxt = *(volatile uint16_t *)(uintptr_t)(addr + 2u);
        if (cur != LB_STOCK_CMP_R3_7 || nxt != LB_NEXT_BLS_1C) return;
        st->lb_orig_half = cur;
        st->lb_patched = 1u;
    }
    uint16_t want = (st->cfg[2] == 0u) ? 0x2b0fu : (st->cfg[2] == 1u ? 0x2b17u : 0x2b07u);
    lb_write_half(addr, want);
    st->lb_cur_half = want;
}

/* ---- 3. RearLcd60fps (BUS1 v3 bkup_ovrs) ---- */
static void lcd60_apply(volatile struct camera_qol_state *st, int enable) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus || bus->version < 3u || !(bus->caps & MLV2_BUS_CAP_BKUP_OVR)) return;
    if (enable && st->cfg[3] == 0u) {
        if (bus->bkup_ovr_set) {
            uint8_t v = 0x01u;
            if (bus->bkup_ovr_set(st->self_base, BK4_LCD_EE_FPS, &v, 1u, 0u) >= 0) {
                st->lcd60_active = 1u;
            }
        }
    } else if (st->lcd60_active) {
        if (bus->bkup_ovr_clear) bus->bkup_ovr_clear(st->self_base, BK4_LCD_EE_FPS);
        st->lcd60_active = 0u;
    }
}

/* ---- 4. IsoMinSS (ORIL-guarded single-page RO/RW /dev/mem) ---- */
static uint32_t ms_denom(uint8_t idx) {
    switch (idx) {
    case 1u: return 250u;
    case 2u: return 500u;
    case 3u: return 1000u;
    case 4u: return 8000u;
    case 5u: return 25600u;
    default: return 0u;
    }
}

static volatile uint8_t *ms_map(long fd, uint32_t pa, int prot) {
    long r = q_sc6(SYS_MMAP2, 0, 4096, prot, 1, fd, (long)(pa >> 12));
    if (r < 0 && r >= -4095) return (volatile uint8_t *)0;
    return (volatile uint8_t *)r;
}

static void ms_rw_one(long fd, uint32_t pa, int enable, uint32_t denom,
                      volatile uint32_t *sv_valid, volatile uint32_t *sv_mode,
                      volatile uint32_t *sv_denom, volatile uint16_t *sv_numer) {
    volatile uint8_t *pg = ms_map(fd, pa, PROT_RW);
    if (!pg) return;
    volatile uint32_t *pm = (volatile uint32_t *)(pg + (pa & 0xfffu));
    volatile uint32_t *pd = (volatile uint32_t *)(pg + ((pa + 4u) & 0xfffu));
    volatile uint32_t *pn = (volatile uint32_t *)(pg + ((pa + 8u) & 0xfffu));
    if (enable) {
        if (!*sv_valid) {
            *sv_mode = *pm;
            *sv_denom = *pd;
            *sv_numer = (uint16_t)(*pn & 0xffffu);
            *sv_valid = 1u;
        }
        *pm = 0u;
        *pd = denom;
        *pn = (*pn & 0xffff0000u) | 1u;
    } else if (*sv_valid) {
        *pm = *sv_mode;
        *pd = *sv_denom;
        *pn = (*pn & 0xffff0000u) | (uint32_t)(*sv_numer);
        *sv_valid = 0u;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    q_sc3(SYS_MUNMAP, (long)pg, 4096, 0);
}

static void ms_apply(volatile struct camera_qol_state *st, int force_off) {
    uint32_t denom = force_off ? 0u : ms_denom(st->cfg[4]);
    int enable = (denom != 0u);
    if (!enable && !st->ms_saved_valid && !st->ms_saved2_valid) return;
    long fd = q_sc3(SYS_OPEN, (long)"/dev/mem", O_DEV_RW, 0);
    if (fd < 0) return;
    volatile uint8_t *hp = ms_map(fd, AVCAM_PHYS_BASE, PROT_R);
    int ok = 0;
    if (hp) {
        volatile const uint32_t *h = (volatile const uint32_t *)hp;
        ok = (h[0] == ORIL_MAGIC_0 && h[1] == ORIL_MAGIC_1 && h[2] == ORIL_VERSION &&
              h[0xB8u / 4u] == ORIL_A7C203_VA && h[0xBCu / 4u] == ORIL_A7C203_SZ);
        q_sc3(SYS_MUNMAP, (long)hp, 4096, 0);
    }
    if (ok) {
        ms_rw_one(fd, A7C203_AE_MODE_PA, enable, denom,
                  &st->ms_saved_valid, &st->ms_saved_mode, &st->ms_saved_denom, &st->ms_saved_numer);
        ms_rw_one(fd, A7C203_LIRO_MODE_PA, enable, denom,
                  &st->ms_saved2_valid, &st->ms_saved2_mode, &st->ms_saved2_denom, &st->ms_saved2_numer);
    }
    q_sc3(SYS_CLOSE, fd, 0, 0);
}

/* ---- 5. SilentShutterUnlock ---- */
struct qol_feat_range { uint16_t lo, hi; };
static const uint16_t SILENT_FACTORS[5] = { 0x0a83u, 0x0de2u, 0x114fu, 0x1296u, 0x13bbu };
static const struct qol_feat_range UNLOCK_FEAT_RANGES[13] = {
    {0x00b6u, 0x00b6u}, {0x00b8u, 0x00c4u}, {0x0180u, 0x0182u}, {0x0184u, 0x0187u},
    {0x036du, 0x0376u}, {0x0379u, 0x0379u}, {0x037bu, 0x0387u}, {0x03e8u, 0x03e9u},
    {0x041bu, 0x041fu}, {0x0509u, 0x050au}, {0x0769u, 0x0769u}, {0x076bu, 0x076bu},
    {0x07a2u, 0x07b7u},
};
static const struct qol_feat_range SILENT_MODE_FACTOR_RANGES[6] = {
    {0x094bu, 0x0962u}, {0x0967u, 0x0968u}, {0x0b1fu, 0x0b4bu},
    {0x0b8bu, 0x0b8bu}, {0x0b8du, 0x0b8du}, {0x0cdbu, 0x0ce1u},
};

static void su_patch_inh(volatile struct camera_qol_state *st) {
    if (st->su_inh_patched || !st->sysdef_base) return;
    volatile uint32_t *tbl = (volatile uint32_t *)(uintptr_t)(st->sysdef_base + DEF_INH_TBL_OFF);
    uint32_t cleared = 0u, idx = 0u, midx = 0u;
    for (uint32_t i = 0u; i < 13u; i++) st->su_saved_silent[i] = 0u;
    for (uint32_t i = 0u; i < 3u; i++) st->su_saved_mode[i] = 0u;
    for (uint32_t r = 0u; r < 13u; r++) {
        for (uint32_t feat = UNLOCK_FEAT_RANGES[r].lo; feat <= UNLOCK_FEAT_RANGES[r].hi; feat++) {
            for (uint32_t f = 0u; f < 5u; f++) {
                uint32_t fac = SILENT_FACTORS[f];
                uint32_t mask = 1u << (fac & 31u);
                volatile uint32_t *cell = tbl + feat * DEF_INH_WORDS_PER_FEAT + (fac >> 5);
                if ((*cell & mask) != 0u) {
                    st->su_saved_silent[idx >> 5] |= (1u << (idx & 31u));
                    *cell &= ~mask;
                    cleared++;
                }
                idx++;
            }
        }
    }
    for (uint32_t r = 0u; r < 6u; r++) {
        for (uint32_t fac = SILENT_MODE_FACTOR_RANGES[r].lo; fac <= SILENT_MODE_FACTOR_RANGES[r].hi; fac++) {
            uint32_t mask = 1u << (fac & 31u);
            volatile uint32_t *cell = tbl + (uint32_t)FEAT_SILENT_SHUTTER * DEF_INH_WORDS_PER_FEAT + (fac >> 5);
            if ((*cell & mask) != 0u) {
                st->su_saved_mode[midx >> 5] |= (1u << (midx & 31u));
                *cell &= ~mask;
                cleared++;
            }
            midx++;
        }
    }
    st->su_inh_cleared = cleared;
    st->su_inh_patched = 1u;
}

static void su_restore_inh(volatile struct camera_qol_state *st) {
    if (!st->su_inh_patched || !st->sysdef_base) return;
    volatile uint32_t *tbl = (volatile uint32_t *)(uintptr_t)(st->sysdef_base + DEF_INH_TBL_OFF);
    uint32_t idx = 0u, midx = 0u;
    for (uint32_t r = 0u; r < 13u; r++) {
        for (uint32_t feat = UNLOCK_FEAT_RANGES[r].lo; feat <= UNLOCK_FEAT_RANGES[r].hi; feat++) {
            for (uint32_t f = 0u; f < 5u; f++) {
                if (st->su_saved_silent[idx >> 5] & (1u << (idx & 31u))) {
                    uint32_t fac = SILENT_FACTORS[f];
                    tbl[feat * DEF_INH_WORDS_PER_FEAT + (fac >> 5)] |= (1u << (fac & 31u));
                }
                idx++;
            }
        }
    }
    for (uint32_t r = 0u; r < 6u; r++) {
        for (uint32_t fac = SILENT_MODE_FACTOR_RANGES[r].lo; fac <= SILENT_MODE_FACTOR_RANGES[r].hi; fac++) {
            if (st->su_saved_mode[midx >> 5] & (1u << (midx & 31u))) {
                tbl[(uint32_t)FEAT_SILENT_SHUTTER * DEF_INH_WORDS_PER_FEAT + (fac >> 5)] |= (1u << (fac & 31u));
            }
            midx++;
        }
    }
    st->su_inh_cleared = 0u;
    st->su_inh_patched = 0u;
}

static uint32_t su_strobe_gate_swap(volatile struct camera_qol_state *st, int enable) {
    if (!st->libobj_base) return 'x';
    volatile uint16_t *p = (volatile uint16_t *)(uintptr_t)(st->libobj_base + SILENT_STROBE_OFF);
    if (!(p[-3] == 0xf240u && p[-2] == 0x4351u && p[-1] == 0x4298u &&
          p[1] == 0xf242u && p[2] == 0x33e6u && p[6] == 0x21abu)) return 'x';
    uint16_t from = enable ? 0xd003u : 0xe00au;
    uint16_t to   = enable ? 0xe00au : 0xd003u;
    if (p[0] == to) return 'a';
    if (p[0] != from) return 'x';
    uint32_t va = (uint32_t)(uintptr_t)p;
    uint32_t page = va & ~4095u;
    if (q_sc3(SYS_MPROTECT, (long)page, 4096, PROT_RWX) < 0) return 'p';
    p[0] = to;
    __asm__ volatile("dsb" ::: "memory");
    q_cacheflush(va, va + 4u);
    q_sc3(SYS_MPROTECT, (long)page, 4096, PROT_RX);
    return (p[0] == to) ? 'w' : 'v';
}

static void su_apply(volatile struct camera_qol_state *st, int enable) {
    if (enable && st->cfg[5] == 0u) {
        su_patch_inh(st);
        st->su_gate_code = su_strobe_gate_swap(st, 1);
    } else {
        su_restore_inh(st);
        st->su_gate_code = su_strobe_gate_swap(st, 0);
    }
}

static inline int is_silent_param(uint32_t p) {
    return (p == PARAM_SILENT_SHUTTER_MODE) || (p == PARAM_EXC_SILENT_SHUTTER_MODE);
}

static inline int is_unlocked_target(uint32_t p) {
    if (p == PARAM_PP_MODE || (p >= PARAM_PP_SUB_FIRST && p <= PARAM_PP_SUB_LAST) ||
        (p >= PARAM_PP_CC_FIRST && p <= PARAM_PP_CC_LAST)) return 1;
    if (p == PARAM_PICTURE_EFFECT || p == PARAM_PICTURE_EFFECT_GAMMA) return 1;
    if (p == PARAM_HDR_LEVEL || p == PARAM_AUTO_HDR || p == PARAM_DRO_LEVEL) return 1;
    if (p == PARAM_ISO_SPEED_RATE || p == PARAM_MULTI_FRAME_NR ||
        p == PARAM_MULTI_SHOT_NR_LEVEL || p == PARAM_MULTI_FRAME_NR_LEVEL) return 1;
    if (p == PARAM_EXPOSURE_MODE || p == PARAM_MANUAL_EXPOSURE_MODE ||
        p == PARAM_PSEUDO_REC_MODE || p == PARAM_SCENE_SELECT ||
        p == PARAM_CAMERA_RECORDING_MODE || p == PARAM_EXC_SHOOT_MODE ||
        p == PARAM_EXC_MODE_DIAL) return 1;
    if ((p >= 0x956eu && p <= 0x9571u) || (p >= 0x95f7u && p <= 0x95fcu) ||
        (p >= 0x95ffu && p <= 0x9604u) || (p >= 0x96f0u && p <= 0x96f2u) ||
        (p == 0x972au) || (p >= 0x972cu && p <= 0x972fu) ||
        (p >= 0x978fu && p <= 0x9791u) || (p >= 0x9925u && p <= 0x9927u) ||
        (p >= 0x9f62u && p <= 0x9f64u)) return 1;
    return 0;
}

__attribute__((visibility("default")))
uint32_t silent_unlock_hook(void *self, uint32_t src_param, uint32_t src_val,
                            uint32_t dst_param, uint32_t dst_val, uint32_t *out_buf) {
    volatile struct camera_qol_state *st = QOL_STATE;
    if (st->enabled && st->cfg[5] == 0u) {
        if ((is_silent_param(src_param) && is_unlocked_target(dst_param)) ||
            (is_unlocked_target(src_param) && is_silent_param(dst_param))) {
            st->su_bypass_count++;
            return 0u;
        }
    }
    return silent_orig_check(self, src_param, src_val, dst_param, dst_val, out_buf, st->silent_res_va);
}

/* ---- Lifecycle entry points ---- */
__attribute__((visibility("default")))
int qol_on(void) {
    volatile struct camera_qol_state *st = QOL_STATE;
    st->self_base = q_self_base();
    q_discover_bases(st);
    pf_resolve(st);
    pf_apply_ws(st, 0);
    pf_apply_got(st, (st->cfg[0] != 3u && st->cfg[1] == 0u));
    lb_apply(st, 0);
    lcd60_apply(st, 1);
    ms_apply(st, 0);
    su_apply(st, 1);
    st->enabled = 1u;
    __sync_synchronize();
    q_log("qol_on", st->pf_got_patched_mask | (st->lcd60_active << 4) | (st->lb_patched << 5),
          st->su_inh_cleared);
    return 0;
}

__attribute__((visibility("default")))
int qol_cfg_changed(int idx) {
    volatile struct camera_qol_state *st = QOL_STATE;
    pf_resolve(st);
    if (!st->enabled) return 0;
    if (idx == 0 || idx == 1) {
        pf_apply_ws(st, 0);
        pf_apply_got(st, (st->cfg[0] != 3u && st->cfg[1] == 0u));
    } else if (idx == 2) {
        lb_apply(st, 0);
    } else if (idx == 3) {
        lcd60_apply(st, 1);
    } else if (idx == 4) {
        ms_apply(st, 0);
    } else if (idx == 5) {
        su_apply(st, 1);
    }
    q_log("qol_cfg", (uint32_t)idx, st->cfg[idx & 7]);
    return 0;
}

__attribute__((visibility("default")))
int qol_off(void) {
    volatile struct camera_qol_state *st = QOL_STATE;
    st->enabled = 0u;
    su_apply(st, 0);
    ms_apply(st, 1);
    lcd60_apply(st, 0);
    lb_apply(st, 1);
    pf_apply_got(st, 0);
    pf_apply_ws(st, 1);
    __sync_synchronize();
    q_log("qol_off", st->pf_kr_calls, st->su_bypass_count);
    return 0;
}
