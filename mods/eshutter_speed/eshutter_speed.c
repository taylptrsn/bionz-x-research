/* EShutterSpeed v2 (SMOD v2 + SMNU 4-row submenu) -- ILCE-7C FW 2.03 (a7c_203)
 *
 * 1) Extended Electronic Shutter Ceiling (Sites 1-5):
 *    Unlocks electronic shutter speeds above 1/4000 s (1/8000 s default, 1/16000 s,
 *    1/25000 s, or Stock 1/4000 s) strictly when Electronic / Silent Shutter is active:
 *      ([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)
 *
 * 2) Variable Shutter Speed / High-Frequency Anti-Flicker (Sites 6-11):
 *    Fractional electronic shutter control in 1/256 us time domain with exact
 *    nearest-line rounding (+/-0.5H ~= +/-8.8 us on IMX410) and cinema presets
 *    (1/48.0, 1/47.95, 1/100.0, 1/120.0) across BOTH:
 *      - Silent / Electronic Stills (Live View EE + full 24 MP S2 capture)
 *      - Movie / S&Q (Movie EE standby + Movie REC, incl. red REC from Still dial)
 *    Mechanical / EFCS stills remain 100% stock; zero BK4 RAM words mutated.
 *
 * 4-row SMNU submenu (cfg[0..3] at __smod_bss + 4):
 *   cfg[0] Max E-Shutter: 0=1/8000 s, 1=1/16000 s, 2=1/25000 s, 3=Stock (1/4000)
 *   cfg[1] Var. Shutter:  0=Off, 1=On (Live Tune), 2=1/48.0 (24p), 3=1/47.95 (23.98),
 *                         4=1/100.0 (50Hz), 5=1/120.0 (60Hz)
 *   cfg[2] Fine Step:     0=0.1 Fine, 1=0.5 Medium, 2=Exact 1H
 *   cfg[3] Live HUD/Key:  0=Menu + Hold DN, 1=Menu Only, 2=HUD Off
 *
 * RAM-only patch in av-cam.bin (ORIL 0x64588400, size 0x000CA5C4):
 *   - 512-byte executable code cave at PA 0x035c6600 (VA 0x635c6600)
 *   - Lock-free double-buffered ping-pong slot selector at cave+0x1F0
 *   - 11 aligned 32-bit Thumb-2 hooks (Sites 1-5 ceiling, Sites 6-11 Var. Shutter)
 *   - es_off() stops the worker, unsubscribes MlBusApi, disables var_ctrl,
 *     restores all 11 hook sites in reverse order, waits 10 ms, and zeroes the cave.
 *
 * Log: /tmp_bt/mods/eshutter_speed.log
 */
#include <stdint.h>
#include "cave_a7c_203_bytes.h"

#define AVCAM_PHYS_BASE     0x035C6000u
#define ORIL_MAGIC_0        0xEA00000Au
#define ORIL_MAGIC_1        0x4C49524Fu /* "ORIL" */
#define ORIL_VERSION        0x00000004u
#define ORIL_DATA_VA_EXP    0x64588400u /* ILCE-7C 2.03 av-cam.bin 0c77df57... */
#define ORIL_DATA_SZ_EXP    0x000CA5C4u

#define ES_STATE_MAGIC      0x32535345u /* "ESS2" */
#define ES_BUS_OWNER        0x32535345u
#define MLV2_BUS_API_MAGIC  0x31535542u /* "BUS1" */
#define MLV2_SHIM_MAGIC     0x4853324du /* "M2SH" */
#define MLV2_SHIM_SLOT_OFF  0x2800u
#define MLV2_BUS_CAP_EV     (1u << 0)
#define MLV2_BUS_CAP_RENDER (1u << 1)
#define MLV2_BUS_CAP_PPF    (1u << 2)
#define MLV2_BUS_CAP_VIEW   (1u << 4)
#define MLV2_RENDER_AFTER   1u
#define MLV2_EVT_PASS       0
#define MLV2_EVT_SWALLOW    1
#define MLV2_KEY_POWER_OFF  0x15010012u

/* Verified ILCE-7C FW 2.03 (a7c_203) event IDs */
#define ES_KEY_S1_PRESS     0x15010022u
#define ES_KEY_S1_REL       0x15010021u
#define ES_KEY_S2_PRESS     0x15010032u
#define ES_KEY_S2_REL       0x15010031u
#define ES_KEY_ENTER_PRESS  0x15010042u
#define ES_KEY_ENTER_REL    0x15010041u
#define ES_KEY_UP_PRESS     0x15010052u
#define ES_KEY_UP_REL       0x15010051u
#define ES_KEY_DOWN_PRESS   0x15010062u
#define ES_KEY_DOWN_REL     0x15010061u
#define ES_KEY_RIGHT_PRESS  0x15010072u
#define ES_KEY_RIGHT_REL    0x15010071u
#define ES_KEY_LEFT_PRESS   0x15010082u
#define ES_KEY_LEFT_REL     0x15010081u
#define ES_KEY_PLAYBACK     0x150100E2u
#define ES_KEY_MENU_EVENT   0x150100F2u
#define ES_KEY_DIAL_CW      0x1507003Au
#define ES_KEY_DIAL_CCW     0x1507003Bu
#define ES_KEY_WHEEL_CW     0x1507004Au
#define ES_KEY_WHEEL_CCW    0x1507004Bu

/* ILCE-7C FW 2.03 (a7c_203) verified offsets & LiroSeq PA page */
#define LIROSEQ_PA_PAGE           0x044B6000u
#define LIRO_OFF_MOVREC           0x264u
#define LIRO_OFF_STLMOV           0x290u
#define LIRO_OFF_SILENT           0x41Cu
#define LIRO_OFF_STYPE            0x420u
#define LIRO_OFF_HOTSHOE          0x5B8u
#define LIRO_OFF_EXTSTROBE        0x5C0u
#define LIRO_OFF_CWB              0x8F4u

#define OSD_A_PA                  0x22AB2000u
#define OSD_B_PA                  0x22B48000u
#define OSD_W                     640u
#define OSD_H                     480u
#define HUD_X                     212u
#define HUD_Y                     92u
#define HUD_W                     216u
#define HUD_H                     20u

#define VIEW_SET_SILENT_UI_OFF    0x006D75CBu /* Thumb entry: int (*)(void *, int) 1=OFF, 2=ON */
#define LIBOBJ_DS_READ_OFF        0x0012E611u /* Thumb entry: void (*)(int id, void *buf) */
#define LIBOBJ_PTHREAD_CREATE_OFF 0x0010C600u /* ARM PLT */
#define LIBOBJ_PTHREAD_DETACH_OFF 0x00109FECu /* ARM PLT */
#define LIBOBJ_USLEEP_OFF         0x0010FB50u /* ARM PLT */

#define DM_DATAID_SHUTTER   1
#define DM_DATAID_MM        2

#define ES_HYBRID_POLL_US       150000u
#define ES_HYBRID_COOLDOWN_MS   1500u
#define ES_HYBRID_DIAL_MIN_MS   100u
#define ES_HYBRID_DIAL_WIN_MS   500u
#define ES_HYBRID_OVER_TICKS    2u
#define ES_HYBRID_LOW_TICKS     7u
#define ES_DOWN_HOLD_MS         600u

#define ES_VAR_DENOM_MIN_X1000  2000u     /* 1/2.0 s */
#define ES_VAR_DENOM_DEF_X1000  100000u   /* 1/100.0 s */
#define ES_VAR_1H_Q8_IMX410     4530u     /* 17.695 us in 1/256 us units */

#define ES_ERR_NONE         0u
#define ES_ERR_ORIL         1u
#define ES_ERR_CAVE         2u
#define ES_ERR_SITE_BASE    3u
#define ES_ERR_WRITE_CAVE   16u
#define ES_ERR_WRITE_HOOK   17u
#define ES_ERR_DEVMEM       18u
#define ES_ERR_MMAP         19u

typedef int (*es_bus_ev_cb_t)(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user);
typedef void (*es_bus_render_cb_t)(void *cmd, const void *records, int count, uint8_t phase, void *user);
typedef void (*es_bus_ppf_cb_t)(void *job, uint8_t phase, void *user);

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t view_base;
    uint32_t view_diff;
    uint32_t testcmd_base;
    uint32_t shim_addr;
    uint32_t shim_diff;
    uint32_t core_base;
    uint32_t core_size;
    uint32_t core_state;
    uint32_t core_ready;
    uint32_t hook_hits;
    uint32_t last_err;
    uint32_t bus_api_magic;
    void    *bus_api;
} es_shim_state_t;

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t caps;
    uint32_t reserved0;
    int      (*ev_subscribe)(uint32_t owner, int8_t prio, es_bus_ev_cb_t cb, void *user);
    int      (*ev_unsubscribe)(int handle);
    int      (*push_event)(uint32_t event_id, uint8_t type, uint8_t flag);
    int      (*render_subscribe)(uint32_t owner, uint8_t phase, int8_t prio, es_bus_render_cb_t cb, void *user);
    int      (*render_unsubscribe)(int handle);
    int      (*ppf_subscribe)(uint32_t owner, int8_t prio, es_bus_ppf_cb_t cb, void *user);
    int      (*ppf_unsubscribe)(int handle);
    void    *touch_subscribe;
    void    *touch_unsubscribe;
    void    *touch_dispatch;
    void    *get_oril_info;
    int      (*query_live_view)(void);
    void    *get_widget;
    void    *set_label_text;
    void    *set_widget_mode;
    void    *uxc_register_override;
    void    *uxc_unregister_override;
    uint32_t (*cleanup_owner)(uint32_t owner);
} es_bus_api_t;

_Static_assert(__builtin_offsetof(es_shim_state_t, bus_api_magic) == 0x34u, "ShimState ABI");
_Static_assert(__builtin_offsetof(es_shim_state_t, bus_api) == 0x38u, "ShimState ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, query_live_view) == 0x3cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, cleanup_owner) == 0x54u, "MlBusApi ABI");

struct es_state {
    uint32_t magic;                 /* +0x00 */
    uint8_t  cfg[4];                /* +0x04: [0]=max_ss, [1]=var_mode, [2]=step, [3]=hud_key */
    uint32_t active;                /* +0x08 */
    uint32_t last_err;              /* +0x0C */
    uint32_t tv_max;                /* +0x10 */
    uint32_t bus_api_va;            /* +0x14 */
    int32_t  bus_ev_handle;         /* +0x18 */
    uint32_t view_base;             /* +0x1C */
    uint32_t libobj_base;           /* +0x20 */
    uint32_t apply_count;           /* +0x24 */
    uint32_t off_count;             /* +0x28 */
    uint32_t poweroff_count;        /* +0x2C */
    uint32_t reserved_pad0;         /* +0x30 */
    uint32_t hybrid_owns_silent;    /* +0x34 */
    volatile uint32_t worker_run;   /* +0x38 (56) */
    volatile uint32_t worker_alive; /* +0x3C (60) */
    volatile uint32_t s1_held;      /* +0x40 (64) */
    volatile uint32_t dial_pulse_ms;/* +0x44 (68) */
    uint32_t last_switch_ms;        /* +0x48 (72) */
    uint32_t over_ticks;            /* +0x4C (76) */
    uint32_t low_ticks;             /* +0x50 (80) */
    uint32_t hybrid_on_count;       /* +0x54 (84) */
    uint32_t hybrid_off_count;      /* +0x58 (88) */
    /* Variable Shutter state */
    volatile uint32_t var_enabled;     /* +0x5C (92) */
    volatile uint32_t var_armed;       /* +0x60 (96) */
    volatile uint32_t var_denom_x1000; /* +0x64 (100) */
    uint32_t var_us_q8_lo;             /* +0x68 (104) */
    uint32_t var_us_q8_hi;             /* +0x6C (108) */
    uint32_t var_tv_q8;                /* +0x70 (112) */
    uint32_t var_ctrl_shadow;          /* +0x74 (116) */
    uint32_t down_press_ms;            /* +0x78 (120) */
    uint32_t swallow_enter_rel;        /* +0x7C (124) */
    uint32_t in_movie_cached;          /* +0x80 (128) */
    uint32_t in_elec_cached;           /* +0x84 (132) */
    int32_t  bus_render_handle;        /* +0x88 (136) */
    int32_t  bus_ppf_handle;           /* +0x8C (140) */
    uint32_t osd_a;                    /* +0x90 (144) */
    uint32_t osd_b;                    /* +0x94 (148) */
    uint32_t hud_dirty;                /* +0x98 (152) */
    uint32_t var_update_count;         /* +0x9C (156) */
    uint32_t var_last_cfg1;            /* +0xA0 (160) */
    uint32_t hud_was_drawn;            /* +0xA4 (164) */
    uint32_t reserved[22];             /* +0xA8..0xFF */
};

_Static_assert(sizeof(struct es_state) == 256u, "state size must match --bss 256");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define ST ((volatile struct es_state *)__smod_bss)

static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static void sleep_10ms(void) {
    uint32_t ts[2];
    ts[0] = 0u;
    ts[1] = 10000000u;
    sc3(162 /* nanosleep */, (long)ts, 0, 0);
}

static uint32_t es_now_ms(void) {
    uint32_t ts[2];
    ts[0] = 0u;
    ts[1] = 0u;
    if (sc3(263 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)ts, 0) < 0) {
        return 1u;
    }
    uint32_t ms = ts[0] * 1000u + (uint32_t)(((uint64_t)ts[1] * 4295ULL) >> 32);
    return ms ? ms : 1u;
}

/* Zero-libgcc integer helpers (avoid __aeabi_uidiv / __aeabi_uldivmod) */
static uint32_t es_udiv32(uint32_t num, uint32_t den) {
    if (den == 0u) return 0u;
    uint32_t q = 0u;
    uint32_t r = 0u;
    for (int i = 31; i >= 0; i--) {
        r = (r << 1) | ((num >> i) & 1u);
        if (r >= den) {
            r -= den;
            q |= (1u << i);
        }
    }
    return q;
}

static uint64_t es_udiv64_32(uint64_t num, uint32_t den) {
    if (den == 0u) return 0ULL;
    uint64_t q = 0ULL;
    uint64_t r = 0ULL;
    uint64_t d = (uint64_t)den;
    for (int i = 63; i >= 0; i--) {
        r = (r << 1) | ((num >> i) & 1ULL);
        if (r >= d) {
            r -= d;
            q |= (1ULL << i);
        }
    }
    return q;
}

/* log2(1 + k/32) * 256, rounded to nearest integer (k = 0..32) */
static const uint16_t ES_LOG2_Q8_LUT[33] = {
      0u,  11u,  22u,  33u,  43u,  54u,  64u,  74u,
     83u,  93u, 102u, 111u, 120u, 129u, 138u, 146u,
    155u, 163u, 171u, 179u, 187u, 194u, 202u, 209u,
    216u, 223u, 230u, 237u, 243u, 250u, 256u, 256u,
    256u
};

static uint32_t es_log2_q8_u32(uint32_t x) {
    if (x == 0u) return 0u;
    uint32_t e = 31u - (uint32_t)__builtin_clz(x);
    /* Normalise mantissa to 1.xxx in bit 20..0 */
    uint32_t norm = (e >= 10u) ? (x >> (e - 10u)) : (x << (10u - e));
    uint32_t frac = norm & 0x3FFu; /* 10-bit fractional part */
    uint32_t idx = frac >> 5;      /* 0..31 */
    uint32_t rem = frac & 31u;
    uint32_t v0 = ES_LOG2_Q8_LUT[idx];
    uint32_t v1 = ES_LOG2_Q8_LUT[idx + 1u];
    uint32_t interp = v0 + (((v1 - v0) * rem + 16u) >> 5);
    return (e << 8) + interp;
}

/* Convert denominator_x1000 (e.g. 100300 for 1/100.3 s) to Sony Q8.8 Tv.
 * Anchor verified against av-cam.bin: 1/4000 s -> 0x1C00, 1/8000 s -> 0x1D00,
 * 1/1000 s -> 0x1A00, 1/1 s -> 0x1000. So Tv(1/D) = 0x1000 + log2(D) * 256. */
static uint32_t es_denom_to_tv_q8(uint32_t denom_x1000) {
    if (denom_x1000 < 1000u) denom_x1000 = 1000u;
    uint32_t l_d = es_log2_q8_u32(denom_x1000);
    /* log2(1000) * 256 = 2551.24 */
    int32_t tv = 0x1000 + (int32_t)l_d - 2551;
    if (tv < 0x1000) tv = 0x1000;
    if (tv > 0x1F00) tv = 0x1F00;
    return (uint32_t)tv;
}

static uint64_t es_var_us_q8_for_denom(uint32_t denom_x1000) {
    return es_udiv64_32(256000000000ULL + (uint64_t)(denom_x1000 >> 1), denom_x1000);
}

static uint32_t max_denom_for_cfg0(uint8_t cfg0) {
    if (cfg0 == 2u) return 25000000u; /* 1/25000 s */
    if (cfg0 == 1u) return 16000000u; /* 1/16000 s */
    if (cfg0 == 3u) return 4000000u;  /* Stock 1/4000 s */
    return 8000000u;                  /* 1/8000 s default */
}

static uint32_t tv_for_cfg(uint8_t cfg0) {
    if (cfg0 == 2u) return ES_TV_1_25000;
    if (cfg0 == 1u) return ES_TV_1_16000;
    if (cfg0 == 3u) return ES_TV_1_4000;
    return ES_TV_1_8000;
}

static int is_valid_tv(uint32_t v) {
    return v == ES_TV_1_4000 || v == ES_TV_1_8000 ||
           v == ES_TV_1_16000 || v == ES_TV_1_25000;
}

static uint32_t var_preset_denom(uint8_t cfg1) {
    if (cfg1 == 2u) return 48000u;   /* 1/48.0 (24p 180 deg) */
    if (cfg1 == 3u) return 47952u;   /* 1/47.952 (23.976p 180 deg) */
    if (cfg1 == 4u) return 100000u;  /* 1/100.0 (50 Hz) */
    if (cfg1 == 5u) return 120000u;  /* 1/120.0 (60 Hz) */
    return 0u;
}

static uint32_t es_clamp_denom(uint32_t d, uint8_t cfg0) {
    uint32_t max_d = max_denom_for_cfg0(cfg0);
    if (d < ES_VAR_DENOM_MIN_X1000) d = ES_VAR_DENOM_MIN_X1000;
    if (d > max_d) d = max_d;
    return d;
}

static uint32_t es_step_denom(uint32_t denom_x1000, int dir, uint8_t step_mode, uint8_t cfg0) {
    if (step_mode == 2u) {
        /* Exact 1H line step (IMX410 17.695 us = 4530 in 1/256 us units) */
        uint64_t us_q8 = es_var_us_q8_for_denom(denom_x1000);
        if (dir > 0) {
            us_q8 = (us_q8 > (uint64_t)ES_VAR_1H_Q8_IMX410 + 10000ULL)
                        ? (us_q8 - (uint64_t)ES_VAR_1H_Q8_IMX410)
                        : 10000ULL;
        } else {
            us_q8 += (uint64_t)ES_VAR_1H_Q8_IMX410;
        }
        uint32_t us_lo = (us_q8 > 0xFFFFFFFFULL) ? 0xFFFFFFFFu : (uint32_t)us_q8;
        uint32_t nd = (uint32_t)es_udiv64_32(256000000000ULL + (uint64_t)(us_lo >> 1), us_lo);
        return es_clamp_denom(nd, cfg0);
    }

    uint32_t step;
    if (denom_x1000 < 200000u)      step = 100u;   /* +/- 0.1 */
    else if (denom_x1000 < 500000u) step = 200u;   /* +/- 0.2 */
    else if (denom_x1000 < 1000000u) step = 500u;  /* +/- 0.5 */
    else if (denom_x1000 < 2500000u) step = 1000u; /* +/- 1.0 */
    else step = es_udiv32(denom_x1000, 1000u);     /* ~0.1% */

    if (step_mode == 1u) {
        step *= 5u;
    }

    uint32_t nd = denom_x1000;
    if (dir > 0) {
        nd = denom_x1000 + step;
    } else {
        nd = (denom_x1000 > step) ? (denom_x1000 - step) : ES_VAR_DENOM_MIN_X1000;
    }
    return es_clamp_denom(nd, cfg0);
}

static uint32_t es_harmonic_denom(uint32_t denom_x1000, int up, uint8_t cfg0) {
    uint32_t nd = up ? (denom_x1000 << 1) : (denom_x1000 >> 1);
    return es_clamp_denom(nd, cfg0);
}

static char *put_str(char *dst, const char *s) {
    while (*s) *dst++ = *s++;
    return dst;
}

static char *put_hex(char *dst, uint32_t v) {
    for (int i = 28; i >= 0; i -= 4) {
        uint32_t n = (v >> i) & 0xFu;
        *dst++ = (char)(n < 10u ? ('0' + n) : ('a' + n - 10u));
    }
    return dst;
}

static char *put_uint(char *dst, uint32_t v) {
    char tmp[12];
    int n = 0;
    if (v == 0u) {
        *dst++ = '0';
        return dst;
    }
    while (v > 0u) {
        uint32_t q = es_udiv32(v, 10u);
        uint32_t rem = v - q * 10u;
        tmp[n++] = (char)('0' + rem);
        v = q;
    }
    while (n > 0) {
        *dst++ = tmp[--n];
    }
    return dst;
}

static void write_log(const char *tag, uint32_t tv, uint32_t err, uint32_t active) {
    char buf[96];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " active=");
    *p++ = active ? '1' : '0';
    p = put_str(p, " tv=0x");
    p = put_hex(p, tv);
    p = put_str(p, " err=0x");
    p = put_hex(p, err);
    *p++ = '\n';

    long fd = sc3(5 /* open */, (long)"/tmp_bt/mods/eshutter_speed.log",
                  01 | 0100 | 02000 /* O_WRONLY | O_CREAT | O_APPEND */, 0644);
    if (fd >= 0) {
        sc3(4 /* write */, fd, (long)buf, (long)(p - buf));
        sc3(6 /* close */, fd, 0, 0);
    }
}

static volatile uint32_t *map_pa_page_prot(long mem_fd, uint32_t pa, long prot, uint32_t *err_out) {
    uint32_t page = pa & ~4095u;
    long r = sc6(192 /* mmap2 */, 0, 4096, prot, 1 /* MAP_SHARED */, mem_fd, (long)(page >> 12));
    if ((unsigned long)r >= 0xFFFFF000UL) {
        if (err_out) *err_out = ES_ERR_MMAP;
        return (volatile uint32_t *)0;
    }
    return (volatile uint32_t *)(uintptr_t)r;
}

static volatile uint32_t *map_pa_page(long mem_fd, uint32_t pa, uint32_t *err_out) {
    return map_pa_page_prot(mem_fd, pa, 3 /* PROT_READ | PROT_WRITE */, err_out);
}

static volatile uint32_t *map_pa_page_ro(long mem_fd, uint32_t pa) {
    return map_pa_page_prot(mem_fd, pa, 1 /* PROT_READ */, (uint32_t *)0);
}

static void unmap_pa_page(volatile uint32_t *base) {
    if (base) {
        sc3(91 /* munmap */, (long)base, 4096, 0);
    }
}

static int check_oril(const volatile uint32_t *p0) {
    return p0[0] == ORIL_MAGIC_0 &&
           p0[1] == ORIL_MAGIC_1 &&
           p0[2] == ORIL_VERSION &&
           p0[0xB8u / 4u] == ORIL_DATA_VA_EXP &&
           p0[0xBCu / 4u] == ORIL_DATA_SZ_EXP;
}

static int check_cave_clean_or_ours(const volatile uint32_t *p0) {
    const volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
    int all_zero = 1;
    for (uint32_t i = 0u; i < ES_CAVE_WORDS_COUNT; i++) {
        if (cave[i] != 0u) {
            all_zero = 0;
            break;
        }
    }
    if (all_zero) return 1;
    for (uint32_t i = 0u; i < ES_CAVE_CODE_WORDS; i++) {
        if (cave[i] != ES_CAVE_WORDS[i]) return 0;
    }
    if (cave[ES_CAVE_IDX_VERSION] != ES_CAVE_VERSION) return 0;
    if (cave[ES_CAVE_IDX_MAGIC] != ES_CAVE_MAGIC) return 0;
    if (cave[ES_CAVE_IDX_VAR_CTRL] > 2u) return 0;
    return is_valid_tv(cave[ES_CAVE_IDX_TV_MAX]);
}

static uint32_t es_preflight(long mem_fd) {
    uint32_t err = ES_ERR_NONE;
    volatile uint32_t *p0 = map_pa_page(mem_fd, AVCAM_PHYS_BASE, &err);
    if (!p0) return err;
    int oril_ok = check_oril(p0);
    int cave_ok = oril_ok ? check_cave_clean_or_ours(p0) : 0;
    unmap_pa_page(p0);
    if (!oril_ok) return ES_ERR_ORIL;
    if (!cave_ok) return ES_ERR_CAVE;

    for (uint32_t i = 0u; i < ES_HOOK_COUNT; i++) {
        uint32_t pa = ES_HOOK_SITES[i].pa;
        volatile uint32_t *pg = map_pa_page(mem_fd, pa, &err);
        if (!pg) return err;
        uint32_t idx = (pa & 4095u) >> 2;
        uint32_t prev_w = pg[idx - 1u];
        uint32_t cur_w = pg[idx];
        uint32_t next_w = pg[idx + 1u];
        unmap_pa_page(pg);
        if (prev_w != ES_HOOK_SITES[i].prev_word || next_w != ES_HOOK_SITES[i].next_word) {
            return ES_ERR_SITE_BASE + i;
        }
        if (cur_w != ES_HOOK_SITES[i].stock_word && cur_w != ES_HOOK_SITES[i].patch_word) {
            return ES_ERR_SITE_BASE + i;
        }
    }
    return ES_ERR_NONE;
}

static void zero_cave(volatile uint32_t *p0) {
    volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
    for (uint32_t i = 0u; i < ES_CAVE_WORDS_COUNT; i++) {
        cave[i] = 0u;
    }
    __asm__ volatile("dsb" ::: "memory");
}

static uint32_t es_restore_mem(long mem_fd) {
    uint32_t err = ES_ERR_NONE;
    volatile uint32_t *p0 = map_pa_page(mem_fd, AVCAM_PHYS_BASE, &err);
    if (!p0) return err;
    int oril_ok = check_oril(p0);
    if (oril_ok) {
        volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
        if (cave[ES_CAVE_IDX_MAGIC] == ES_CAVE_MAGIC) {
            cave[ES_CAVE_IDX_VAR_CTRL] = 0u;
            __asm__ volatile("dsb" ::: "memory");
        }
    }
    unmap_pa_page(p0);
    if (!oril_ok) return ES_ERR_ORIL;

    for (int i = (int)ES_HOOK_COUNT - 1; i >= 0; i--) {
        uint32_t pa = ES_HOOK_SITES[i].pa;
        volatile uint32_t *pg = map_pa_page(mem_fd, pa, &err);
        if (!pg) return err;
        uint32_t idx = (pa & 4095u) >> 2;
        if (pg[idx - 1u] == ES_HOOK_SITES[i].prev_word &&
            pg[idx + 1u] == ES_HOOK_SITES[i].next_word &&
            pg[idx] == ES_HOOK_SITES[i].patch_word) {
            pg[idx] = ES_HOOK_SITES[i].stock_word;
            __asm__ volatile("dsb" ::: "memory");
            if (pg[idx] != ES_HOOK_SITES[i].stock_word) {
                unmap_pa_page(pg);
                return ES_ERR_WRITE_HOOK;
            }
        }
        unmap_pa_page(pg);
    }

    sleep_10ms();

    p0 = map_pa_page(mem_fd, AVCAM_PHYS_BASE, &err);
    if (!p0) return err;
    volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
    if (cave[ES_CAVE_IDX_MAGIC] == ES_CAVE_MAGIC) {
        zero_cave(p0);
    }
    unmap_pa_page(p0);
    return ES_ERR_NONE;
}

static uint32_t es_apply_mem(long mem_fd, uint32_t tv_max) {
    uint32_t err = es_preflight(mem_fd);
    if (err != ES_ERR_NONE) return err;

    volatile uint32_t *p0 = map_pa_page(mem_fd, AVCAM_PHYS_BASE, &err);
    if (!p0) return err;
    volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
    for (uint32_t i = 0u; i < ES_CAVE_WORDS_COUNT; i++) {
        cave[i] = ES_CAVE_WORDS[i];
    }
    cave[ES_CAVE_IDX_VAR_CTRL] = 0u;
    cave[ES_CAVE_IDX_TV_MAX] = tv_max;
    __asm__ volatile("dsb" ::: "memory");
    int cave_ok = (cave[ES_CAVE_IDX_TV_MAX] == tv_max &&
                   cave[ES_CAVE_IDX_MAGIC] == ES_CAVE_MAGIC &&
                   cave[ES_CAVE_IDX_VERSION] == ES_CAVE_VERSION);
    for (uint32_t i = 0u; i < ES_CAVE_CODE_WORDS && cave_ok; i++) {
        if (cave[i] != ES_CAVE_WORDS[i]) cave_ok = 0;
    }
    if (!cave_ok) {
        zero_cave(p0);
        unmap_pa_page(p0);
        return ES_ERR_WRITE_CAVE;
    }
    unmap_pa_page(p0);

    for (uint32_t i = 0u; i < ES_HOOK_COUNT; i++) {
        uint32_t pa = ES_HOOK_SITES[i].pa;
        volatile uint32_t *pg = map_pa_page(mem_fd, pa, &err);
        if (!pg) {
            es_restore_mem(mem_fd);
            return err;
        }
        uint32_t idx = (pa & 4095u) >> 2;
        pg[idx] = ES_HOOK_SITES[i].patch_word;
        __asm__ volatile("dsb" ::: "memory");
        uint32_t rb = pg[idx];
        unmap_pa_page(pg);
        if (rb != ES_HOOK_SITES[i].patch_word) {
            es_restore_mem(mem_fd);
            return ES_ERR_WRITE_HOOK;
        }
    }
    return ES_ERR_NONE;
}

static uint32_t es_commit_cave_params(volatile struct es_state *st) {
    if (!st->active) return ES_ERR_NONE;
    long fd = sc3(5 /* open */, (long)"/dev/mem", 2 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) return ES_ERR_DEVMEM;

    uint32_t err = ES_ERR_NONE;
    volatile uint32_t *p0 = map_pa_page(fd, AVCAM_PHYS_BASE, &err);
    if (p0) {
        if (!check_oril(p0)) {
            err = ES_ERR_ORIL;
        } else {
            volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
            if (cave[ES_CAVE_IDX_MAGIC] != ES_CAVE_MAGIC ||
                cave[ES_CAVE_IDX_VERSION] != ES_CAVE_VERSION) {
                err = ES_ERR_CAVE;
            } else {
                /* Update max e-shutter ceiling */
                cave[ES_CAVE_IDX_TV_MAX] = st->tv_max;
                /* Lock-free ping-pong update for Variable Shutter */
                if (!st->var_enabled) {
                    cave[ES_CAVE_IDX_VAR_CTRL] = 0u;
                    __asm__ volatile("dsb" ::: "memory");
                    st->var_ctrl_shadow = 0u;
                } else {
                    uint32_t cur_ctrl = cave[ES_CAVE_IDX_VAR_CTRL];
                    uint32_t next_ctrl = (cur_ctrl == 1u) ? 2u : 1u;
                    uint32_t slot_idx = (next_ctrl == 2u) ? ES_CAVE_IDX_SLOT1 : ES_CAVE_IDX_SLOT0;
                    uint64_t us_q8 = es_var_us_q8_for_denom(st->var_denom_x1000);
                    uint32_t us_lo = (uint32_t)(us_q8 & 0xFFFFFFFFULL);
                    uint32_t us_hi = (uint32_t)(us_q8 >> 32);
                    uint32_t tv_q8 = es_denom_to_tv_q8(st->var_denom_x1000);

                    cave[slot_idx + 0u] = us_lo;
                    cave[slot_idx + 1u] = us_hi;
                    cave[slot_idx + 2u] = tv_q8;
                    cave[slot_idx + 3u] = 0u;
                    __asm__ volatile("dsb" ::: "memory");
                    cave[ES_CAVE_IDX_VAR_CTRL] = next_ctrl;
                    __asm__ volatile("dsb" ::: "memory");

                    if (cave[ES_CAVE_IDX_VAR_CTRL] != next_ctrl) {
                        err = ES_ERR_WRITE_CAVE;
                    } else {
                        st->var_us_q8_lo = us_lo;
                        st->var_us_q8_hi = us_hi;
                        st->var_tv_q8 = tv_q8;
                        st->var_ctrl_shadow = next_ctrl;
                        st->var_update_count++;
                    }
                }
                if (err == ES_ERR_NONE && cave[ES_CAVE_IDX_TV_MAX] != st->tv_max) {
                    err = ES_ERR_WRITE_CAVE;
                }
            }
        }
        unmap_pa_page(p0);
    }
    sc3(6 /* close */, fd, 0, 0);
    st->last_err = err;
    st->hud_dirty = 1u;
    return err;
}

static uint32_t parse_hex(const char *s, int *len_out) {
    uint32_t v = 0u;
    int n = 0;
    while (s[n]) {
        char c = s[n];
        uint32_t d;
        if (c >= '0' && c <= '9') d = (uint32_t)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (uint32_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (uint32_t)(c - 'A' + 10);
        else break;
        v = (v << 4) | d;
        n++;
    }
    *len_out = n;
    return v;
}

static int path_ends_with(const char *line, int len, const char *suffix) {
    int slen = 0;
    while (suffix[slen]) slen++;
    if (len < slen) return 0;
    for (int i = 0; i < slen; i++) {
        if (line[len - slen + i] != suffix[i]) return 0;
    }
    return 1;
}

static es_bus_api_t *es_discover_runtime(volatile struct es_state *st) {
    es_bus_api_t *cached = (es_bus_api_t *)0;
    if (st->bus_api_va >= 0x00100000u && (st->bus_api_va & 3u) == 0u) {
        es_bus_api_t *b = (es_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (b->magic == MLV2_BUS_API_MAGIC && b->version >= 1u) {
            cached = b;
            if (st->view_base >= 0x00100000u && st->libobj_base >= 0x00100000u &&
                st->osd_a != 0u && st->osd_b != 0u) {
                return cached;
            }
        }
    }

    long fd = sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return cached;

    char rbuf[512];
    char line[192];
    int llen = 0;
    uint32_t libtestcmd_base = 0u;
    const uint32_t min_osd = OSD_W * OSD_H * 2u;
    for (;;) {
        long r = sc3(3 /* read */, fd, (long)rbuf, (long)sizeof(rbuf));
        if (r <= 0) break;
        for (long i = 0; i < r; i++) {
            char ch = rbuf[i];
            if (ch != '\n') {
                if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                continue;
            }
            line[llen] = '\0';
            int cur_len = llen;
            llen = 0;
            int n1 = 0, n2 = 0, n3 = 0;
            uint32_t lo = parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            uint32_t hi = parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = parse_hex(line + p, &n3);
            if (n3 <= 0 || lo < 0x00100000u || (lo & 3u) != 0u) continue;
            if (pgoff == OSD_A_PA && hi > lo && (hi - lo) >= min_osd) {
                st->osd_a = lo;
            } else if (pgoff == OSD_B_PA && hi > lo && (hi - lo) >= min_osd) {
                st->osd_b = lo;
            } else if (pgoff == 0u) {
                if (libtestcmd_base == 0u && path_ends_with(line, cur_len, "/libtestcmd.so")) {
                    libtestcmd_base = lo;
                } else if (st->view_base == 0u && path_ends_with(line, cur_len, "/viewUnified2.so")) {
                    st->view_base = lo;
                } else if (st->libobj_base == 0u && path_ends_with(line, cur_len, "/libObj.so")) {
                    st->libobj_base = lo;
                }
            }
        }
    }
    sc3(6 /* close */, fd, 0, 0);

    if (cached) return cached;
    if (libtestcmd_base < 0x00100000u || (libtestcmd_base & 3u) != 0u) return (es_bus_api_t *)0;
    uint32_t shim_va = *(const volatile uint32_t *)(uintptr_t)(libtestcmd_base + MLV2_SHIM_SLOT_OFF);
    if (shim_va < 0x00100000u || (shim_va & 3u) != 0u) return (es_bus_api_t *)0;
    const volatile es_shim_state_t *sh = (const volatile es_shim_state_t *)(uintptr_t)shim_va;
    if (sh->magic != MLV2_SHIM_MAGIC || sh->bus_api_magic != MLV2_BUS_API_MAGIC) return (es_bus_api_t *)0;
    uint32_t bus_va = (uint32_t)(uintptr_t)sh->bus_api;
    if (bus_va < 0x00100000u || (bus_va & 3u) != 0u) return (es_bus_api_t *)0;
    es_bus_api_t *bus = (es_bus_api_t *)(uintptr_t)bus_va;
    if (bus->magic != MLV2_BUS_API_MAGIC || bus->version < 1u || !bus->ev_subscribe) return (es_bus_api_t *)0;
    st->bus_api_va = bus_va;
    return bus;
}

/* Compact 5x7 font subset for Variable Shutter HUD pill */
static uint8_t es_glyph_row(char c, uint32_t row) {
    switch (c) {
        case '0': { static const uint8_t g[7] = {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}; return g[row]; }
        case '1': { static const uint8_t g[7] = {0x04,0x0C,0x04,0x04,0x04,0x04,0x0E}; return g[row]; }
        case '2': { static const uint8_t g[7] = {0x0E,0x11,0x01,0x06,0x08,0x10,0x1F}; return g[row]; }
        case '3': { static const uint8_t g[7] = {0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E}; return g[row]; }
        case '4': { static const uint8_t g[7] = {0x02,0x06,0x0A,0x12,0x1F,0x02,0x02}; return g[row]; }
        case '5': { static const uint8_t g[7] = {0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E}; return g[row]; }
        case '6': { static const uint8_t g[7] = {0x06,0x08,0x10,0x1E,0x11,0x11,0x0E}; return g[row]; }
        case '7': { static const uint8_t g[7] = {0x1F,0x01,0x02,0x04,0x08,0x08,0x08}; return g[row]; }
        case '8': { static const uint8_t g[7] = {0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E}; return g[row]; }
        case '9': { static const uint8_t g[7] = {0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C}; return g[row]; }
        case '.': { static const uint8_t g[7] = {0x00,0x00,0x00,0x00,0x00,0x0C,0x0C}; return g[row]; }
        case '/': { static const uint8_t g[7] = {0x01,0x01,0x02,0x04,0x08,0x10,0x10}; return g[row]; }
        case '!': { static const uint8_t g[7] = {0x04,0x04,0x04,0x04,0x04,0x00,0x04}; return g[row]; }
        case 'C': { static const uint8_t g[7] = {0x0E,0x11,0x10,0x10,0x10,0x11,0x0E}; return g[row]; }
        case 'E': { static const uint8_t g[7] = {0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F}; return g[row]; }
        case 'H': { static const uint8_t g[7] = {0x11,0x11,0x11,0x1F,0x11,0x11,0x11}; return g[row]; }
        case 'K': { static const uint8_t g[7] = {0x11,0x12,0x14,0x18,0x14,0x12,0x11}; return g[row]; }
        case 'M': { static const uint8_t g[7] = {0x11,0x1B,0x15,0x15,0x11,0x11,0x11}; return g[row]; }
        case 'O': { static const uint8_t g[7] = {0x0E,0x11,0x11,0x11,0x11,0x11,0x0E}; return g[row]; }
        case 'S': { static const uint8_t g[7] = {0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E}; return g[row]; }
        case 'T': { static const uint8_t g[7] = {0x1F,0x04,0x04,0x04,0x04,0x04,0x04}; return g[row]; }
        case 'U': { static const uint8_t g[7] = {0x11,0x11,0x11,0x11,0x11,0x11,0x0E}; return g[row]; }
        case 'V': { static const uint8_t g[7] = {0x11,0x11,0x11,0x11,0x11,0x0A,0x04}; return g[row]; }
        case 'X': { static const uint8_t g[7] = {0x11,0x11,0x0A,0x04,0x0A,0x11,0x11}; return g[row]; }
        default:  return 0u;
    }
}

static void hud_draw_rect(volatile uint16_t *fb, uint32_t x0, uint32_t y0, uint32_t w, uint32_t h, uint16_t col) {
    for (uint32_t y = y0; y < y0 + h && y < OSD_H; y++) {
        volatile uint16_t *row = fb + y * OSD_W;
        for (uint32_t x = x0; x < x0 + w && x < OSD_W; x++) {
            row[x] = col;
        }
    }
}

static void hud_draw_text(volatile uint16_t *fb, uint32_t x0, uint32_t y0, const char *s, uint16_t fg) {
    uint32_t x = x0;
    while (*s && x + 6u <= OSD_W) {
        char ch = *s++;
        for (uint32_t r = 0u; r < 7u; r++) {
            uint8_t bits = es_glyph_row(ch, r);
            volatile uint16_t *row = fb + (y0 + r) * OSD_W;
            for (uint32_t c = 0u; c < 5u; c++) {
                if (bits & (1u << (4u - c))) {
                    row[x + c] = fg;
                }
            }
        }
        x += 6u;
    }
}

static void es_format_hud(const volatile struct es_state *st, char *out) {
    char *p = out;
    p = put_str(p, "VS ");
    if (!st->in_movie_cached && !st->in_elec_cached) {
        p = put_str(p, "MECH!");
        *p = '\0';
        return;
    }
    uint32_t d = st->var_denom_x1000;
    uint32_t whole = es_udiv32(d, 1000u);
    uint32_t frac = es_udiv32(d - whole * 1000u, 100u); /* 1 decimal digit */
    *p++ = '1';
    *p++ = '/';
    p = put_uint(p, whole);
    *p++ = '.';
    *p++ = (char)('0' + frac);
    if (st->var_armed) {
        p = put_str(p, "  TUNE OK");
    }
    *p = '\0';
}

static void es_render_hud_to(volatile uint16_t *fb, const volatile struct es_state *st) {
    if (!fb) return;
    if (!st->var_enabled || st->cfg[3] == 2u) {
        if (st->hud_was_drawn) {
            hud_draw_rect(fb, HUD_X, HUD_Y, HUD_W, HUD_H, 0x0000u);
        }
        return;
    }
    uint16_t bg = 0xB111u; /* translucent dark slate RGBA4444 */
    uint16_t fg = 0xFFFFu; /* white */
    uint16_t br = 0xF888u; /* border */
    if (!st->in_movie_cached && !st->in_elec_cached) {
        bg = 0xC820u; /* amber-red warning */
        fg = 0xFFE0u;
        br = 0xFFA0u;
    } else if (st->var_armed) {
        bg = 0xDA60u; /* active amber pill */
        fg = 0xF000u; /* dark ink */
        br = 0xFFE0u;
    }
    hud_draw_rect(fb, HUD_X, HUD_Y, HUD_W, HUD_H, br);
    hud_draw_rect(fb, HUD_X + 1u, HUD_Y + 1u, HUD_W - 2u, HUD_H - 2u, bg);
    char txt[36];
    es_format_hud(st, txt);
    hud_draw_text(fb, HUD_X + 8u, HUD_Y + 6u, txt, fg);
}

static void es_render_hud_all(volatile struct es_state *st) {
    if (st->osd_a) es_render_hud_to((volatile uint16_t *)(uintptr_t)st->osd_a, st);
    if (st->osd_b) es_render_hud_to((volatile uint16_t *)(uintptr_t)st->osd_b, st);
    st->hud_was_drawn = (st->var_enabled && st->cfg[3] != 2u) ? 1u : 0u;
    st->hud_dirty = 0u;
}

static void es_bus_render_cb(void *cmd, const void *records, int count, uint8_t phase, void *user) {
    (void)cmd;
    (void)records;
    (void)count;
    (void)user;
    if (phase != MLV2_RENDER_AFTER) return;
    volatile struct es_state *st = ST;
    if (!st->active || (!st->var_enabled && !st->hud_was_drawn)) return;
    es_render_hud_all(st);
}

static void es_bus_ppf_cb(void *job, uint8_t phase, void *user) {
    (void)job;
    (void)phase;
    (void)user;
    volatile struct es_state *st = ST;
    if (!st->active || (!st->var_enabled && !st->hud_was_drawn)) return;
    es_render_hud_all(st);
}

static int es_set_silent_ui(volatile struct es_state *st, int on) {
    if (st->view_base < 0x00100000u || (st->view_base & 3u) != 0u) return -1;
    typedef int (*set_silent_fn_t)(void *, int);
    set_silent_fn_t fn = (set_silent_fn_t)(uintptr_t)(st->view_base + VIEW_SET_SILENT_UI_OFF);
    (void)fn((void *)0, on ? 2 : 1);
    return 0;
}

static int es_hybrid_step(
    volatile struct es_state *st,
    uint32_t silent,
    uint32_t ss_num,
    uint32_t ss_den,
    uint32_t ss_valid,
    int32_t mm_ev,
    uint32_t flash_active,
    uint32_t cwb,
    uint32_t in_movie,
    uint32_t live_view_ok,
    uint32_t now_ms
) {
    /* Never call SetSilentUI in Movie/S&Q or while Movie REC is active */
    if (in_movie) {
        st->over_ticks = 0u;
        st->low_ticks = 0u;
        return 0;
    }

    int cooldown_ok = (!st->hybrid_on_count && !st->hybrid_off_count) ||
                      ((now_ms - st->last_switch_ms) >= ES_HYBRID_COOLDOWN_MS);

    /* Only treat silent==0 as a manual user turn-off after cooldown, so async
     * requestModelExecute propagation (>150 ms) cannot clear hybrid_owns_silent. */
    if (silent == 0u && st->hybrid_owns_silent && cooldown_ok) {
        st->hybrid_owns_silent = 0u;
    }

    if (!live_view_ok || st->s1_held) {
        st->over_ticks = 0u;
        st->low_ticks = 0u;
        return 0;
    }

    /* When Max E-Shutter is Stock (1/4000), Hybrid auto-ON is not needed */
    if (silent == 0u) {
        st->low_ticks = 0u;
        if (st->tv_max <= ES_TV_1_4000 || flash_active || cwb || !ss_valid || ss_num == 0xFFFFu) {
            st->over_ticks = 0u;
            return 0;
        }
        if (ss_num > 1u || (ss_num == 1u && ss_den < 4000u)) {
            st->dial_pulse_ms = 0u;
        }
        uint32_t dp = st->dial_pulse_ms;
        uint32_t dp_age = dp ? (now_ms - dp) : 0u;
        int dial_settled = (dp != 0u && dp_age >= ES_HYBRID_DIAL_MIN_MS && dp_age < ES_HYBRID_DIAL_WIN_MS);
        if (ss_num == 1u && ss_den >= 4000u && mm_ev > 0) {
            st->over_ticks++;
        } else {
            st->over_ticks = 0u;
        }
        if (cooldown_ok &&
            (st->over_ticks >= ES_HYBRID_OVER_TICKS || (ss_num == 1u && ss_den == 4000u && dial_settled))) {
            st->over_ticks = 0u;
            st->dial_pulse_ms = 0u;
            return 1;
        }
        return 0;
    }

    st->over_ticks = 0u;
    /* Do not auto-revert Silent=On while Variable Shutter is active in Stills mode */
    if (!st->hybrid_owns_silent || st->var_enabled) {
        st->low_ticks = 0u;
        return 0;
    }

    if (flash_active) {
        st->low_ticks = 0u;
        return -1;
    }

    int is_slow = (ss_valid && (ss_num == 0xFFFFu || ss_num > 1u || (ss_num == 1u && ss_den <= 2000u)));
    if (is_slow) {
        st->low_ticks++;
    } else {
        st->low_ticks = 0u;
    }
    if (cooldown_ok && st->low_ticks >= ES_HYBRID_LOW_TICKS) {
        st->low_ticks = 0u;
        return -1;
    }
    return 0;
}

static void *es_hybrid_worker(void *arg) {
    (void)arg;
    volatile struct es_state *st = ST;
    st->worker_alive = 1u;

    if (st->libobj_base < 0x00100000u || st->view_base < 0x00100000u) {
        st->worker_alive = 0u;
        return (void *)0;
    }

    long mem_fd = sc3(5 /* open */, (long)"/dev/mem", 0 | 04010000 /* O_RDONLY | O_SYNC */, 0);
    if (mem_fd < 0) {
        st->worker_alive = 0u;
        return (void *)0;
    }
    volatile uint32_t *liro = map_pa_page_ro(mem_fd, LIROSEQ_PA_PAGE);
    if (!liro) {
        sc3(6 /* close */, mem_fd, 0, 0);
        st->worker_alive = 0u;
        return (void *)0;
    }

    typedef void (*ds_read_fn_t)(int, void *);
    typedef int (*usleep_fn_t)(uint32_t);
    ds_read_fn_t ds_read = (ds_read_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_DS_READ_OFF);
    usleep_fn_t usleep_fn = (usleep_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_USLEEP_OFF);

    while (st->worker_run && st->active) {
        (void)usleep_fn(ES_HYBRID_POLL_US);
        if (!st->worker_run || !st->active) break;

        uint32_t movrec = liro[LIRO_OFF_MOVREC >> 2];
        uint32_t stlmov = liro[LIRO_OFF_STLMOV >> 2];
        uint32_t silent = (liro[LIRO_OFF_SILENT >> 2] != 0u) ? 1u : 0u;
        uint32_t stype = liro[LIRO_OFF_STYPE >> 2];
        uint32_t flash_active = (liro[LIRO_OFF_HOTSHOE >> 2] != 0u || liro[LIRO_OFF_EXTSTROBE >> 2] != 0u) ? 1u : 0u;
        uint32_t cwb = (liro[LIRO_OFF_CWB >> 2] != 0u) ? 1u : 0u;

        uint32_t in_movie = (((stlmov - 1u) <= 2u) || (movrec == 1u)) ? 1u : 0u;
        uint32_t in_elec = (silent != 0u || stype == 2u) ? 1u : 0u;
        st->in_movie_cached = in_movie;
        st->in_elec_cached = in_elec;

        uint16_t ss[16];
        for (uint32_t i = 0u; i < 16u; i++) ss[i] = 0u;
        uint8_t mm[32];
        for (uint32_t i = 0u; i < 32u; i++) mm[i] = 0u;

        ds_read(DM_DATAID_SHUTTER, ss);
        ds_read(DM_DATAID_MM, mm);

        uint32_t live_view_ok = 1u;
        if (st->bus_api_va >= 0x00100000u && (st->bus_api_va & 3u) == 0u) {
            es_bus_api_t *bus = (es_bus_api_t *)(uintptr_t)st->bus_api_va;
            if (bus->magic == MLV2_BUS_API_MAGIC && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
                int lv = bus->query_live_view();
                live_view_ok = (lv != 0) ? 1u : 0u;
            }
        }

        uint32_t now_ms = es_now_ms();
        int act = es_hybrid_step(
            st, silent, (uint32_t)ss[0], (uint32_t)ss[1], (uint32_t)(ss[7] == 1u),
            (int32_t)(int8_t)mm[7], flash_active, cwb, in_movie, live_view_ok, now_ms);

        if (act == 1) {
            if (es_set_silent_ui(st, 1) == 0) {
                st->hybrid_owns_silent = 1u;
                st->last_switch_ms = es_now_ms();
                st->hybrid_on_count++;
                write_log("es_hyb_on", st->tv_max, 0u, st->active);
            }
        } else if (act == -1) {
            if (es_set_silent_ui(st, 0) == 0) {
                st->hybrid_owns_silent = 0u;
                st->last_switch_ms = es_now_ms();
                st->hybrid_off_count++;
                write_log("es_hyb_off", st->tv_max, 0u, st->active);
            }
        }
    }

    unmap_pa_page(liro);
    sc3(6 /* close */, mem_fd, 0, 0);
    st->worker_alive = 0u;
    return (void *)0;
}

static void es_stop_worker(volatile struct es_state *st) {
    if (st->worker_run || st->worker_alive) {
        st->worker_run = 0u;
        for (uint32_t i = 0u; i < 40u && st->worker_alive; i++) {
            sleep_10ms();
        }
    }
    if (st->hybrid_owns_silent) {
        if (es_set_silent_ui(st, 0) == 0) {
            st->hybrid_off_count++;
            write_log("es_hyb_rst", st->tv_max, 0u, st->active);
        }
        st->hybrid_owns_silent = 0u;
    }
}

static void es_start_worker(volatile struct es_state *st) {
    st->over_ticks = 0u;
    st->low_ticks = 0u;
    st->hybrid_owns_silent = 0u;
    st->last_switch_ms = 0u;
    st->s1_held = 0u;
    st->dial_pulse_ms = 0u;
    if (st->view_base >= 0x00100000u && st->libobj_base >= 0x00100000u && !st->worker_alive) {
        typedef int (*pthread_create_fn_t)(uint32_t *, void *, void *(*)(void *), void *);
        typedef int (*pthread_detach_fn_t)(uint32_t);
        pthread_create_fn_t pt_create =
            (pthread_create_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_PTHREAD_CREATE_OFF);
        pthread_detach_fn_t pt_detach =
            (pthread_detach_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_PTHREAD_DETACH_OFF);
        uint32_t tid = 0u;
        st->worker_run = 1u;
        st->worker_alive = 1u;
        if (pt_create(&tid, (void *)0, es_hybrid_worker, (void *)0) == 0) {
            (void)pt_detach(tid);
        } else {
            st->worker_run = 0u;
            st->worker_alive = 0u;
        }
    }
}

static void es_seed_var_from_camera(volatile struct es_state *st) {
    if (st->libobj_base >= 0x00100000u) {
        typedef void (*ds_read_fn_t)(int, void *);
        ds_read_fn_t ds_read = (ds_read_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_DS_READ_OFF);
        uint16_t ss[16];
        for (uint32_t i = 0u; i < 16u; i++) ss[i] = 0u;
        ds_read(DM_DATAID_SHUTTER, ss);
        if (ss[7] == 1u && ss[0] == 1u && ss[1] >= 2u && ss[1] <= 25000u) {
            st->var_denom_x1000 = es_clamp_denom((uint32_t)ss[1] * 1000u, st->cfg[0]);
            return;
        }
    }
    if (st->var_denom_x1000 < ES_VAR_DENOM_MIN_X1000) {
        st->var_denom_x1000 = ES_VAR_DENOM_DEF_X1000;
    }
    st->var_denom_x1000 = es_clamp_denom(st->var_denom_x1000, st->cfg[0]);
}

static void es_apply_var_cfg(volatile struct es_state *st, uint8_t cfg1) {
    if (cfg1 == 0u) {
        st->var_enabled = 0u;
        st->var_armed = 0u;
        st->down_press_ms = 0u;
    } else if (cfg1 == 1u) {
        if (!st->var_enabled || st->var_last_cfg1 != 1u) {
            es_seed_var_from_camera(st);
        }
        st->var_enabled = 1u;
        st->var_armed = 1u;
    } else {
        uint32_t pd = var_preset_denom(cfg1);
        if (pd != 0u) {
            st->var_denom_x1000 = es_clamp_denom(pd, st->cfg[0]);
        }
        st->var_enabled = 1u;
        st->var_armed = 0u;
    }
    st->var_last_cfg1 = cfg1;
}

static int es_query_lv(const volatile struct es_state *st) {
    if (st->bus_api_va >= 0x00100000u && (st->bus_api_va & 3u) == 0u) {
        es_bus_api_t *bus = (es_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == MLV2_BUS_API_MAGIC && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
            return bus->query_live_view() != 0;
        }
    }
    return 1;
}

static int es_bus_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr;
    (void)ev;
    (void)notify;
    (void)user;
    volatile struct es_state *st = ST;

    if (event_id == MLV2_KEY_POWER_OFF) {
        /* Never swallow H01; do not unpatch mid-session on a7c_203. */
        st->poweroff_count++;
        return MLV2_EVT_PASS;
    }
    if (event_id == ES_KEY_S1_PRESS) {
        st->s1_held |= 1u;
        if (st->var_armed) {
            st->var_armed = 0u;
            st->hud_dirty = 1u;
        }
        return MLV2_EVT_PASS;
    }
    if (event_id == ES_KEY_S1_REL) {
        st->s1_held &= ~1u;
        return MLV2_EVT_PASS;
    }
    if (event_id == ES_KEY_S2_PRESS) {
        st->s1_held |= 2u;
        if (st->var_armed) {
            st->var_armed = 0u;
            st->hud_dirty = 1u;
        }
        return MLV2_EVT_PASS;
    }
    if (event_id == ES_KEY_S2_REL) {
        st->s1_held &= ~2u;
        return MLV2_EVT_PASS;
    }

    if (!st->var_enabled) {
        if (event_id == ES_KEY_DIAL_CW || event_id == ES_KEY_DIAL_CCW ||
            event_id == ES_KEY_WHEEL_CW || event_id == ES_KEY_WHEEL_CCW) {
            st->dial_pulse_ms = es_now_ms();
        }
        return MLV2_EVT_PASS;
    }

    if (st->swallow_enter_rel && event_id == ES_KEY_ENTER_REL) {
        st->swallow_enter_rel = 0u;
        return MLV2_EVT_SWALLOW;
    }

    if (!st->var_armed) {
        /* Long-press DOWN (600 ms) re-arms Live Tune when cfg[3] == 0 (Menu + Hold DN) */
        if (st->cfg[3] == 0u && es_query_lv(st) && !st->s1_held) {
            if (event_id == ES_KEY_DOWN_PRESS) {
                if (st->down_press_ms == 0u) {
                    st->down_press_ms = es_now_ms();
                } else if ((es_now_ms() - st->down_press_ms) >= ES_DOWN_HOLD_MS) {
                    st->var_armed = 1u;
                    st->down_press_ms = 0u;
                    st->hud_dirty = 1u;
                    es_render_hud_all(st);
                    return MLV2_EVT_SWALLOW;
                }
            } else if (event_id == ES_KEY_DOWN_REL) {
                if (st->down_press_ms != 0u && (es_now_ms() - st->down_press_ms) >= ES_DOWN_HOLD_MS) {
                    st->var_armed = 1u;
                    st->down_press_ms = 0u;
                    st->hud_dirty = 1u;
                    es_render_hud_all(st);
                    return MLV2_EVT_SWALLOW;
                }
                st->down_press_ms = 0u;
            }
        }
        if (event_id == ES_KEY_DIAL_CW || event_id == ES_KEY_DIAL_CCW ||
            event_id == ES_KEY_WHEEL_CW || event_id == ES_KEY_WHEEL_CCW) {
            st->dial_pulse_ms = es_now_ms();
        }
        return MLV2_EVT_PASS;
    }

    /* Variable Shutter Live Tune is armed */
    if (!es_query_lv(st) || event_id == ES_KEY_MENU_EVENT || event_id == ES_KEY_PLAYBACK) {
        st->var_armed = 0u;
        st->hud_dirty = 1u;
        return MLV2_EVT_PASS;
    }

    if (event_id == ES_KEY_ENTER_PRESS) {
        st->var_armed = 0u;
        st->swallow_enter_rel = 1u;
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }

    if (event_id == ES_KEY_RIGHT_PRESS || event_id == ES_KEY_DIAL_CW || event_id == ES_KEY_WHEEL_CW) {
        st->var_denom_x1000 = es_step_denom(st->var_denom_x1000, 1, st->cfg[2], st->cfg[0]);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_LEFT_PRESS || event_id == ES_KEY_DIAL_CCW || event_id == ES_KEY_WHEEL_CCW) {
        st->var_denom_x1000 = es_step_denom(st->var_denom_x1000, -1, st->cfg[2], st->cfg[0]);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_UP_PRESS) {
        st->var_denom_x1000 = es_harmonic_denom(st->var_denom_x1000, 1, st->cfg[0]);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_DOWN_PRESS) {
        st->var_denom_x1000 = es_harmonic_denom(st->var_denom_x1000, 0, st->cfg[0]);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_RIGHT_REL || event_id == ES_KEY_LEFT_REL ||
        event_id == ES_KEY_UP_REL || event_id == ES_KEY_DOWN_REL) {
        return MLV2_EVT_SWALLOW;
    }

    return MLV2_EVT_PASS;
}

static uint32_t do_restore_with_devmem(volatile struct es_state *st) {
    long fd = sc3(5 /* open */, (long)"/dev/mem", 2 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) return ES_ERR_DEVMEM;
    uint32_t err = es_restore_mem(fd);
    sc3(6 /* close */, fd, 0, 0);
    st->last_err = err;
    if (err == ES_ERR_NONE) {
        st->active = 0u;
        st->var_ctrl_shadow = 0u;
    }
    return err;
}

__attribute__((visibility("default")))
int es_on(void) {
    volatile struct es_state *st = ST;
    st->magic = ES_STATE_MAGIC;
    uint32_t tv = tv_for_cfg(st->cfg[0]);
    st->tv_max = tv;

    long fd = sc3(5 /* open */, (long)"/dev/mem", 2 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) {
        st->last_err = ES_ERR_DEVMEM;
        write_log("es_on", tv, st->last_err, st->active);
        return -1;
    }
    uint32_t err = es_apply_mem(fd, tv);
    sc3(6 /* close */, fd, 0, 0);

    st->last_err = err;
    if (err != ES_ERR_NONE) {
        write_log("es_on", tv, err, st->active);
        return -1;
    }

    st->active = 1u;
    st->apply_count++;

    es_bus_api_t *bus = es_discover_runtime(st);
    if (bus && st->bus_ev_handle <= 0 && (bus->caps & MLV2_BUS_CAP_EV)) {
        int h = bus->ev_subscribe(ES_BUS_OWNER, -100, es_bus_ev_cb, (void *)0);
        if (h > 0) st->bus_ev_handle = h;
    }
    if (bus && st->bus_render_handle <= 0 && (bus->caps & MLV2_BUS_CAP_RENDER) && bus->render_subscribe) {
        int rh = bus->render_subscribe(ES_BUS_OWNER, MLV2_RENDER_AFTER, 10, es_bus_render_cb, (void *)0);
        if (rh > 0) st->bus_render_handle = rh;
    }
    if (bus && st->bus_ppf_handle <= 0 && (bus->caps & MLV2_BUS_CAP_PPF) && bus->ppf_subscribe) {
        int ph = bus->ppf_subscribe(ES_BUS_OWNER, 10, es_bus_ppf_cb, (void *)0);
        if (ph > 0) st->bus_ppf_handle = ph;
    }
    if (bus && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
        (void)bus->query_live_view();
    }

    es_apply_var_cfg(st, st->cfg[1]);
    if (st->var_enabled) {
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
    }
    es_start_worker(st);
    write_log("es_on", tv, err, st->active);
    return 0;
}

__attribute__((visibility("default")))
int es_cfg(int reason) {
    (void)reason;
    volatile struct es_state *st = ST;
    uint32_t tv = tv_for_cfg(st->cfg[0]);
    st->tv_max = tv;

    if (!st->active) {
        return es_on();
    }

    es_apply_var_cfg(st, st->cfg[1]);
    if (st->var_enabled) {
        st->var_denom_x1000 = es_clamp_denom(st->var_denom_x1000, st->cfg[0]);
    }
    uint32_t err = es_commit_cave_params(st);
    es_render_hud_all(st);
    write_log("es_cfg", tv, err, st->active);
    return (err == ES_ERR_NONE) ? 0 : -1;
}

__attribute__((visibility("default")))
int es_off(void) {
    volatile struct es_state *st = ST;
    st->var_enabled = 0u;
    st->var_armed = 0u;
    es_render_hud_all(st);
    es_stop_worker(st);
    if (st->bus_ev_handle > 0 || st->bus_render_handle > 0 || st->bus_ppf_handle > 0) {
        es_bus_api_t *bus = es_discover_runtime(st);
        if (bus && bus->cleanup_owner) {
            bus->cleanup_owner(ES_BUS_OWNER);
        }
        st->bus_ev_handle = 0;
        st->bus_render_handle = 0;
        st->bus_ppf_handle = 0;
    }
    uint32_t err = do_restore_with_devmem(st);
    st->off_count++;
    write_log("es_off", st->tv_max, err, st->active);
    return (err == ES_ERR_NONE) ? 0 : -1;
}
