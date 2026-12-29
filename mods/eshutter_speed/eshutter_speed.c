/* EShutterSpeed v3 (SMOD v2 + SMNU 8-row submenu) -- ILCE-7C FW 2.03 (a7c_203)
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
 * 8-row SMNU submenu (cfg[0..7] at __smod_bss + 4):
 *   cfg[0] Max E-Shutter: 0=1/8000 s, 1=1/16000 s, 2=1/25000 s, 3=Stock (1/4000)
 *   cfg[1] Var. Shutter:  0=Off, 1=On (Live Tune), 2=180 Auto (worker FPS read,
 *                         fail-closed), 3=1/50.0 (50Hz), 4=1/100.0 (50Hz), 5=1/120.0 (60Hz)
 *   cfg[2] Auto Silent:   0=On (default), 1=Off (Warn VS MECH!)
 *   cfg[3] Fine Step:     0=0.1 Fine, 1=0.5 Medium, 2=Exact 1H
 *   cfg[4] Live HUD/Key:  0=Menu+Dpad (DN=Tune, UP=Scan), 1=Menu Only, 2=HUD Off
 *   cfg[5] Dial Sync:     0=On (Harmonic), 1=Off
 *   cfg[6] Auto Scan:     0=Off, 1=Ready 1 Oct, 2=Ready +-10%, 3=Run 1 Oct, 4=Run +-10%
 *   cfg[7] Bokeh Guard:   0=Off, 1=<=f/2.0, 2=<=f/2.8 (Av via worker ds_read(0))
 *
 * RAM-only patch in av-cam.bin (ORIL 0x64588400, size 0x000CA5C4):
 *   - 640-byte executable code cave at PA 0x035c6600 (VA 0x635c6600, v4)
 *   - Single-word parameter block at cave+0x26C (var_us_q8) / cave+0x270 (var_tv_q8)
 *   - 16 aligned 32-bit Thumb-2 hooks (Sites 1-5 ceiling, Sites 6-11 S2 Var. Shutter,
 *     Sites 12-16 Live View EE SVR/SHR solver, delta_Tv, and tv_to_us_32 callers)
 *   - es_off() stops the worker, unsubscribes MlBusApi, clears HUD, disarms var_us_q8=0
 *     and tv_max=ES_TV_1_4000, restores all 16 hook sites in reverse order, and waits 10 ms.
 *     Cave code is kept intact because Linux /dev/mem writes do not invalidate RTOS I-cache.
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
#define MLV2_RENDER_BEFORE  0u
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
#define ES_KEY_PLAYBACK     0x150100D2u
#define ES_KEY_FN_PRESS     0x15010102u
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
#define HUD_X                     76u
#define HUD_Y                     434u
#define HUD_W                     140u
#define HUD_H                     38u

#define VIEW_SET_SILENT_UI_OFF    0x006D75CBu /* Thumb entry: int (*)(void *, int) 1=OFF, 2=ON */
#define LIBOBJ_DS_READ_OFF        0x0012E611u /* Thumb entry: void (*)(int id, void *buf) */
#define LIBOBJ_BKUP_READ_OFF      0x00168141u /* Thumb entry: int (*)(int id, void *buf) */
#define LIBOBJ_PTHREAD_CREATE_OFF 0x0010C600u /* ARM PLT */
#define LIBOBJ_PTHREAD_DETACH_OFF 0x00109FECu /* ARM PLT */
#define LIBOBJ_USLEEP_OFF         0x0010FB50u /* ARM PLT */

#define DM_DATAID_AV        0
#define DM_DATAID_SHUTTER   1
#define DM_DATAID_MM        2

/* Movie recording setting BK4 IDs read by viewUnified2.so +0x006AEF89 / +0x006AD9D0.
 * 0x01071459 is a 1-byte frame-rate code; literal nominal fps values are accepted
 * and any other byte fails closed (see es_180_denom_x1000_from_code). */
#define BKID_MOVIE_FPS_1459 0x01071459

/* Verified ILCE-7C FW 2.03 av-cam.bin live double-buffered 9x11 AE OPD linear luma ring
 * (EC_DetectGetIDT 0x63bf7d42 -> getter 0x63b80844, verified on physical silicon):
 *   - PA 0x0447CB38: uint32_t active slot index (0 or 1, flips every sensor VD)
 *   - PA 0x0447AAA4: uint32_t[2] VA pointers (0x64494E04 / 0x64495668 -> PA 0x04494E04 / 0x04495668)
 *   - Layout: 9 rows x 11 cols, row stride 0x84 (132 B), cell stride 12 B (+4 w1, +8 w2 uint32 sums) */
#define AE_RING_IDX_PA            0x0447CB38u
#define AE_RING_PTRS_PA           0x0447AAA4u
#define AE_RING_VA_MIN            0x635C6000u
#define AE_RING_VA_MAX            0x648C0000u
#define AE_RING_ROW_STRIDE        0x84u
#define AE_RING_CELL_STRIDE       12u
#define AE_RING_SLOT_BYTES        (9u * AE_RING_ROW_STRIDE)

#define ES_HYBRID_POLL_US       150000u
#define ES_HYBRID_COOLDOWN_MS   1500u
#define ES_HYBRID_DIAL_MIN_MS   100u
#define ES_HYBRID_DIAL_WIN_MS   500u
#define ES_HYBRID_OVER_TICKS    2u
#define ES_HYBRID_LOW_TICKS     7u
#define ES_HYBRID_MAX_FAILS     3u
#define ES_DOWN_HOLD_MS         600u
#define ES_UP_HOLD_MS           600u
#define ES_DIAL_SYNC_WIN_MS     800u

#define ES_SCAN_ROWS            9u
#define ES_SCAN_COLS            11u
#define ES_SCAN_MIN_VALID_ROWS  5u
#define ES_SCAN_RAW_MIN         64u
#define ES_SCAN_RAW_MAX         0x0FFFFFFFu
#define ES_SCAN_STAGE1_N        15u
#define ES_SCAN_STAGE1_EXT_N    6u
#define ES_SCAN_STAGE1_MAX      21u
#define ES_SCAN_STAGE1_START    7u
#define ES_SCAN_POLL_US         10000u
#define ES_SCAN_SLOW_MS         3500u
#define ES_SCAN_LOCK_MS         2500u
#define ES_SCAN_OK_MS           1500u
/* Scores are per-row mean-centered L1 in Q12 stops (1/4096 EV; 48 ~= 0.012 EV ~= 0.8% contrast). */
#define ES_SCAN_DROP_MIN_Q12    48u
#define ES_SCAN_SLOW_MIN_Q12    160u
#define ES_SCAN_REF_CLEAN_Q12   96u
#define ES_SCAN_DRIFT_MIN_Q12   160u
#define ES_SCAN_TLV_MIN_US      7500u
#define ES_SCAN_TLV_MAX_US      50000u
#define ES_SCAN_FAST_N          7u
#define ES_SCAN_FAST_START      3u

#define ES_VAR_DENOM_MIN_X1000  2000u     /* 1/2.0 s */
#define ES_VAR_DENOM_DEF_X1000  100000u   /* 1/100.0 s */
#define ES_VAR_1H_Q8_IMX410     4530u     /* 17.695 us in 1/256 us units */

#define ES_ERR_NONE         0u
#define ES_ERR_ORIL         1u
#define ES_ERR_CAVE         2u
#define ES_ERR_SITE_BASE    3u
#define ES_ERR_WRITE_CAVE   32u
#define ES_ERR_WRITE_HOOK   33u
#define ES_ERR_DEVMEM       34u
#define ES_ERR_MMAP         35u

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
    void    *ui_drain_register;     /* +0x58 (BUS1 v2) */
    void    *ui_drain_unregister;   /* +0x5C (BUS1 v2) */
    void    *raw_input_subscribe;   /* +0x60 (BUS1 v3) */
    void    *raw_input_unsubscribe; /* +0x64 (BUS1 v3) */
    void    *bkup_ovr_set;          /* +0x68 (BUS1 v3) */
    void    *bkup_ovr_clear;        /* +0x6C (BUS1 v3) */
    void    *modal_try_acquire;     /* +0x70 (BUS1 v3) */
    void    *modal_release;         /* +0x74 (BUS1 v3) */
    void    *modal_get_owner;       /* +0x78 (BUS1 v3) */
    void    *capture_try_acquire;   /* +0x7C (BUS1 v3) */
    void    *capture_release;       /* +0x80 (BUS1 v3) */
    uint32_t (*capture_get_owner)(void); /* +0x84 (BUS1 v3) */
    void    *query_panel_dev;       /* +0x88 (BUS1 v3) */
    void    *query_classic_disp;    /* +0x8C (BUS1 v3) */
    void    *query_fn_menu;         /* +0x90 (BUS1 v3) */
} es_bus_api_t;

_Static_assert(__builtin_offsetof(es_shim_state_t, bus_api_magic) == 0x34u, "ShimState ABI");
_Static_assert(__builtin_offsetof(es_shim_state_t, bus_api) == 0x38u, "ShimState ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, query_live_view) == 0x3cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, cleanup_owner) == 0x54u, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, capture_get_owner) == 0x84u, "MlBusApi v3 ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, query_fn_menu) == 0x90u, "MlBusApi v3 ABI");

struct es_state {
    uint32_t magic;                 /* +0x00 */
    uint8_t  cfg[8];                /* +0x04: [0]=max_ss, [1]=var_mode, [2]=auto_silent, [3]=step, [4]=hud_key, [5]=dial_sync, [6]=auto_scan, [7]=scan_range */
    uint32_t active;                /* +0x0C */
    uint32_t last_err;              /* +0x10 */
    uint32_t tv_max;                /* +0x14 */
    uint32_t bus_api_va;            /* +0x18 */
    int32_t  bus_ev_handle;         /* +0x1C */
    uint32_t view_base;             /* +0x20 */
    uint32_t libobj_base;           /* +0x24 */
    uint32_t apply_count;           /* +0x28 */
    uint32_t off_count;             /* +0x2C */
    uint32_t poweroff_count;        /* +0x30 */
    uint32_t skip_first_menu;       /* +0x34 */
    uint32_t hybrid_owns_silent;    /* +0x38 */
    volatile uint32_t worker_run;   /* +0x3C (60) */
    volatile uint32_t worker_alive; /* +0x40 (64) */
    volatile uint32_t s1_held;      /* +0x44 (68) */
    volatile uint32_t dial_pulse_ms;/* +0x48 (72) */
    uint32_t last_switch_ms;        /* +0x4C (76) */
    uint32_t over_ticks;            /* +0x50 (80) */
    uint32_t low_ticks;             /* +0x54 (84) */
    uint32_t hybrid_on_count;       /* +0x58 (88) */
    uint32_t hybrid_off_count;      /* +0x5C (92) */
    /* Variable Shutter state */
    volatile uint32_t var_enabled;     /* +0x60 (96) */
    volatile uint32_t var_armed;       /* +0x64 (100) */
    volatile uint32_t var_denom_x1000; /* +0x68 (104): display/telemetry shadow of var_us_q8_lo */
    uint32_t var_us_q8_lo;             /* +0x6C (108): canonical exposure time in 1/256 us */
    uint32_t var_base_us_q8;           /* +0x70 (112): canonical harmonic anchor in 1/256 us */
    uint32_t var_tv_q8;                /* +0x74 (116) */
    uint32_t hyb_fail_count;           /* +0x78 (120): consecutive blocked es_hyb_on attempts */
    uint32_t down_press_ms;            /* +0x7C (124) */
    uint32_t swallow_enter_rel;        /* +0x80 (128) */
    uint32_t in_movie_cached;          /* +0x84 (132) */
    uint32_t in_elec_cached;           /* +0x88 (136) */
    int32_t  bus_render_handle;        /* +0x8C (140) */
    int32_t  bus_ppf_handle;           /* +0x90 (144) */
    uint32_t osd_a;                    /* +0x94 (148) */
    uint32_t osd_b;                    /* +0x98 (152) */
    uint32_t hud_dirty;                /* +0x9C (156) */
    uint32_t var_update_count;         /* +0xA0 (160) */
    uint32_t var_last_cfg1;            /* +0xA4 (164) */
    uint32_t hud_was_drawn;            /* +0xA8 (168) */
    uint32_t var_base_denom_x1000;      /* +0xAC (172): harmonic anchor */
    uint32_t last_dial_ss_den;          /* +0xB0 (176): last DM_DATAID_SHUTTER denom */
    volatile uint32_t scan_req;         /* +0xB4 (180): 1 = pending one-shot Auto Scan */
    volatile uint32_t scan_running;     /* +0xB8 (184): 1 = Auto Scan in progress */
    uint32_t scan_best_denom;           /* +0xBC (188) */
    uint32_t scan_best_score;           /* +0xC0 (192) */
    uint32_t scan_start_score;          /* +0xC4 (196) */
    uint32_t scan_count;                /* +0xC8 (200) */
    uint32_t dial_sync_count;           /* +0xCC (204) */
    uint32_t up_press_ms;               /* +0xD0 (208): hold UP >= 600ms while armed */
    uint32_t last_cfg6;                 /* +0xD4 (212): edge-detect Auto Scan Run Once */
    uint32_t scan_slow_until_ms;        /* +0xD8 (216): VS SLOW! HUD warning deadline */
    volatile uint32_t scan_progress;    /* +0xDC (220): (done << 8) | total while scanning */
    uint32_t scan_result_until_ms;      /* +0xE0 (224): LOCK / OK flash deadline */
    uint32_t scan_result_kind;          /* +0xE4 (228): 0=none, 1=LOCK (green), 2=OK (slate) */
    uint32_t swallow_down_rel;          /* +0xE8 (232): swallow release after Hold-DOWN auto-arm */
    uint32_t fps_us_q8_180;             /* +0xEC (236): cached 180 Auto shutter us_q8, 0=unknown */
    uint32_t av_f100;                   /* +0xF0 (240): last valid Av F-number x100 (ds_read(0)) */
    uint32_t bokeh_active;              /* +0xF4 (244): 1=Bokeh Guard violation (EFCS/mech) */
    uint32_t fps_raw_code;              /* +0xF8 (248): last raw BKID 0x01071459 FPS byte */
    uint32_t reserved0;                 /* +0xFC (252) */
};

_Static_assert(sizeof(struct es_state) == 256u, "state size must match --bss 256");
_Static_assert(__builtin_offsetof(struct es_state, var_base_denom_x1000) == 0xACu, "var_base offset");
_Static_assert(__builtin_offsetof(struct es_state, scan_req) == 0xB4u, "scan_req offset");
_Static_assert(__builtin_offsetof(struct es_state, dial_sync_count) == 0xCCu, "dial_sync_count offset");
_Static_assert(__builtin_offsetof(struct es_state, scan_slow_until_ms) == 0xD8u, "scan_slow_until_ms offset");
_Static_assert(__builtin_offsetof(struct es_state, scan_progress) == 0xDCu, "scan_progress offset");
_Static_assert(__builtin_offsetof(struct es_state, scan_result_until_ms) == 0xE0u, "scan_result_until_ms offset");

extern uint32_t __smod_bss[] __attribute__((visibility("hidden")));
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

static uint64_t es_now_us(void) {
    uint32_t ts[2];
    ts[0] = 0u;
    ts[1] = 0u;
    if (sc3(263 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)ts, 0) < 0) {
        return 0ULL;
    }
    return (uint64_t)ts[0] * 1000000ULL + (uint64_t)(((uint64_t)ts[1] * 4294967ULL) >> 32);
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

/* Exact round(256 * log2(1 + k/32)) for k = 0..32 (LUT error <= 1.23 Q8 ~= 0.0048 EV) */
static const uint16_t ES_LOG2_Q8_LUT[33] = {
      0u,  11u,  22u,  33u,  44u,  54u,  63u,  73u,
     82u,  92u, 100u, 109u, 118u, 126u, 134u, 142u,
    150u, 157u, 165u, 172u, 179u, 186u, 193u, 200u,
    207u, 213u, 220u, 226u, 232u, 238u, 244u, 250u,
    256u
};

static uint32_t es_log2_q8_u32(uint32_t x) {
    if (x == 0u) return 0u;
    uint32_t e = 31u - (uint32_t)__builtin_clz(x);
    /* Normalise mantissa to 1.xxx in bit 10..0 */
    uint32_t norm = (e >= 10u) ? (x >> (e - 10u)) : (x << (10u - e));
    uint32_t frac = norm & 0x3FFu; /* 10-bit fractional part */
    uint32_t idx = frac >> 5;      /* 0..31 */
    uint32_t rem = frac & 31u;
    uint32_t v0 = ES_LOG2_Q8_LUT[idx];
    uint32_t v1 = ES_LOG2_Q8_LUT[idx + 1u];
    uint32_t interp = v0 + (((v1 - v0) * rem + 16u) >> 5);
    return (e << 8) + interp;
}

/* Convert canonical us_q8 (1/256 us) directly to Sony Q8.8 APEX Tv:
 * Tv(T) = 0x1000 + 256 * log2(1 s / T) = 0x1000 + 256*log2(256e6) - log2_q8(us_q8),
 * where 256 * log2(256,000,000) = 7150.48 -> 7150. */
static uint32_t es_us_q8_to_tv_q8(uint32_t us_q8) {
    if (us_q8 == 0u) return 0x1F00u;
    int32_t tv = 0x1000 + 7150 - (int32_t)es_log2_q8_u32(us_q8);
    if (tv < 0x1000) tv = 0x1000;
    if (tv > 0x1F00) tv = 0x1F00;
    return (uint32_t)tv;
}

static uint32_t es_var_us_q8_for_denom(uint32_t denom_x1000) {
    if (denom_x1000 == 0u) denom_x1000 = 1u;
    uint64_t u = es_udiv64_32(256000000000ULL + (uint64_t)(denom_x1000 >> 1), denom_x1000);
    return (u > 0xFFFFFFFFULL) ? 0xFFFFFFFFu : (uint32_t)u;
}

static uint32_t es_us_q8_to_denom(uint32_t us_q8) {
    if (us_q8 == 0u) return ES_VAR_DENOM_MIN_X1000;
    uint64_t d = es_udiv64_32(256000000000ULL + (uint64_t)(us_q8 >> 1), us_q8);
    return (d > 0xFFFFFFFFULL) ? 0xFFFFFFFFu : (uint32_t)d;
}

#define ES_VAR_US_Q8_MAX 128000000u /* 1/2.0 s */

static const struct {
    uint32_t tv;
    uint32_t max_d;
    uint32_t min_us;
} ES_CFG0_LUT[4] = {
    { ES_TV_1_8000,   8000000u, 32000u }, /* 0: 1/8000 s default */
    { ES_TV_1_16000, 16000000u, 16000u }, /* 1: 1/16000 s */
    { ES_TV_1_25000, 25000000u, 10240u }, /* 2: 1/25000 s */
    { ES_TV_1_4000,   4000000u, 64000u }, /* 3: Stock 1/4000 s */
};

static uint32_t es_cfg0_idx(uint8_t cfg0) {
    return (cfg0 < 4u) ? (uint32_t)cfg0 : 0u;
}

static uint32_t max_denom_for_cfg0(uint8_t cfg0) { return ES_CFG0_LUT[es_cfg0_idx(cfg0)].max_d; }
static uint32_t min_us_q8_for_cfg0(uint8_t cfg0) { return ES_CFG0_LUT[es_cfg0_idx(cfg0)].min_us; }
static uint32_t tv_for_cfg(uint8_t cfg0) { return ES_CFG0_LUT[es_cfg0_idx(cfg0)].tv; }

static int is_valid_tv(uint32_t v) {
    return v == ES_TV_1_4000 || v == ES_TV_1_8000 ||
           v == ES_TV_1_16000 || v == ES_TV_1_25000;
}

/* 180 Auto: decode movie frame-rate code -> 180-degree shutter denominator (1/1000 s).
 * Accepts literal nominal fps codes; 23.976/29.97/59.94/119.88 (/1.001) families map to
 * exact half-frame periods. Unknown values return 0 and fail closed (stock shutter). */
static uint32_t es_180_denom_x1000_from_code(uint32_t code) {
    if (code == 23u || code == 24u) return 47952u;    /* 23.976p -> 1/47.952 s */
    if (code == 25u) return 50000u;                   /* 25.00p  -> 1/50.000 s */
    if (code == 29u || code == 30u) return 59940u;    /* 29.97p  -> 1/59.940 s */
    if (code == 50u) return 100000u;                  /* 50.00p  -> 1/100.000 s */
    if (code == 59u || code == 60u) return 119880u;   /* 59.94p  -> 1/119.880 s */
    if (code == 100u) return 200000u;                 /* 100p    -> 1/200.000 s */
    if (code == 119u || code == 120u) return 239760u; /* 119.88p -> 1/239.760 s */
    return 0u;
}

static uint32_t es_180_us_q8_from_code(uint32_t code) {
    uint32_t d = es_180_denom_x1000_from_code(code);
    return d ? es_var_us_q8_for_denom(d) : 0u;
}

static uint32_t var_preset_us_q8(uint8_t cfg1) {
    if (cfg1 == 3u) return 5120000u; /* 1/50.0 (50 Hz) */
    if (cfg1 == 4u) return 2560000u; /* 1/100.0 (50 Hz) */
    if (cfg1 == 5u) return 2133333u; /* 1/120.0 (60 Hz) */
    return 0u;
}

static uint32_t es_clamp_denom(uint32_t d, uint8_t cfg0) {
    uint32_t max_d = max_denom_for_cfg0(cfg0);
    if (d < ES_VAR_DENOM_MIN_X1000) d = ES_VAR_DENOM_MIN_X1000;
    if (d > max_d) d = max_d;
    return d;
}

static uint32_t es_clamp_us_q8(uint32_t us_q8, uint8_t cfg0) {
    uint32_t min_us = min_us_q8_for_cfg0(cfg0);
    if (us_q8 < min_us) us_q8 = min_us;
    if (us_q8 > ES_VAR_US_Q8_MAX) us_q8 = ES_VAR_US_Q8_MAX;
    return us_q8;
}

static uint32_t es_cur_var_us_q8(const volatile struct es_state *st) {
    uint8_t cfg0 = st->cfg[0];
    uint32_t u = st->var_us_q8_lo ? st->var_us_q8_lo : es_var_us_q8_for_denom(st->var_denom_x1000);
    return es_clamp_us_q8(u, cfg0);
}

static int es_valid_va(uint32_t va) {
    return (va >= 0x00100000u && (va & 3u) == 0u);
}

static long es_open_devmem(int rw) {
    long flags = (rw ? 2 : 0) | 04010000 /* O_SYNC */;
    return sc3(5 /* open */, (long)"/dev/mem", flags, 0);
}

static void es_set_var_us_q8(volatile struct es_state *st, uint32_t us_q8, int anchor_base) {
    uint32_t cu = es_clamp_us_q8(us_q8, st->cfg[0]);
    uint32_t cd = es_clamp_denom(es_us_q8_to_denom(cu), st->cfg[0]);
    st->var_us_q8_lo = cu;
    st->var_denom_x1000 = cd;
    if (anchor_base) {
        st->var_base_us_q8 = cu;
        st->var_base_denom_x1000 = cd;
    }
}

static void es_set_var_denom(volatile struct es_state *st, uint32_t d, int anchor_base) {
    uint32_t cd = es_clamp_denom(d, st->cfg[0]);
    uint32_t cu = es_clamp_us_q8(es_var_us_q8_for_denom(cd), st->cfg[0]);
    st->var_us_q8_lo = cu;
    st->var_denom_x1000 = cd;
    if (anchor_base) {
        st->var_base_us_q8 = cu;
        st->var_base_denom_x1000 = cd;
    }
}

static void es_step_var(volatile struct es_state *st, int dir) {
    uint8_t step_mode = st->cfg[3];
    uint8_t cfg0 = st->cfg[0];
    uint32_t cur_us = es_cur_var_us_q8(st);

    if (step_mode == 2u) {
        /* Exact 1H line step using canonical us_q8 (zero round-trip drift, never stalls). */
        uint32_t new_us = (dir > 0)
                              ? ((cur_us > ES_VAR_1H_Q8_IMX410) ? (cur_us - ES_VAR_1H_Q8_IMX410) : 0u)
                              : (cur_us + ES_VAR_1H_Q8_IMX410);
        es_set_var_us_q8(st, new_us, 1);
        return;
    }

    uint32_t d = es_clamp_denom(st->var_denom_x1000, cfg0);
    uint32_t step = (step_mode == 1u) ? 500u : 100u;

    uint32_t cand_d = (dir > 0) ? es_clamp_denom(d + step, cfg0)
                                : es_clamp_denom((d > step) ? (d - step) : ES_VAR_DENOM_MIN_X1000, cfg0);
    uint32_t cand_us = es_clamp_us_q8(es_var_us_q8_for_denom(cand_d), cfg0);
    uint32_t diff_us = (cand_us > cur_us) ? (cand_us - cur_us) : (cur_us - cand_us);
    if (cand_d != d && diff_us < (ES_VAR_1H_Q8_IMX410 >> 1)) {
        /* 0.5H floor prevents dead clicks at fast shutters while preserving 0.1 steps near 1/100 s.
         * Medium mode steps by 5H so it stays faster than Fine at high shutter speeds. */
        uint32_t h_step = (step_mode == 1u) ? (5u * ES_VAR_1H_Q8_IMX410) : ES_VAR_1H_Q8_IMX410;
        uint32_t new_us = (dir > 0)
                              ? ((cur_us > h_step) ? (cur_us - h_step) : 0u)
                              : (cur_us + h_step);
        es_set_var_us_q8(st, new_us, 1);
    } else {
        es_set_var_denom(st, cand_d, 1);
    }
}

/* Exact time-domain octave shift (UP = faster = us/2, DOWN = slower = us*2). */
static uint32_t es_harmonic_us_q8(uint32_t us_q8, int up, uint8_t cfg0) {
    uint32_t nu;
    if (up) {
        nu = us_q8 >> 1;
    } else {
        nu = (us_q8 >= (ES_VAR_US_Q8_MAX >> 1)) ? ES_VAR_US_Q8_MAX : (us_q8 << 1);
    }
    return es_clamp_us_q8(nu, cfg0);
}

/* Exact subharmonic period multiplication (cand_us = base_us * k, k=1..16, zero division). */
static uint32_t es_harmonic_sync_us_q8(uint32_t base_us, uint32_t dial_us, uint8_t cfg0) {
    uint32_t min_us = min_us_q8_for_cfg0(cfg0);
    base_us = es_clamp_us_q8(base_us, cfg0);
    dial_us = es_clamp_us_q8(dial_us, cfg0);

    uint32_t best_cand = base_us;
    uint64_t best_diff = 1ULL;
    uint64_t best_mn = 0ULL;

    for (uint32_t k = 1u; k <= 16u; k++) {
        uint64_t cand64 = (uint64_t)base_us * (uint64_t)k;
        if (cand64 < (uint64_t)min_us || cand64 > (uint64_t)ES_VAR_US_Q8_MAX) continue;
        uint64_t mn = (cand64 < (uint64_t)dial_us) ? cand64 : (uint64_t)dial_us;
        uint64_t mx = (cand64 < (uint64_t)dial_us) ? (uint64_t)dial_us : cand64;
        uint64_t diff = mx - mn;
        /* Exact EV distance comparison via cross-multiplication (zero division). */
        if (best_mn == 0ULL || (diff * best_mn) < (best_diff * mn)) {
            best_diff = diff;
            best_mn = mn;
            best_cand = (uint32_t)cand64;
        }
    }

    return best_cand;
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
        long sz = sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
        if (sz >= 8192) {
            sc3(6 /* close */, fd, 0, 0);
            fd = sc3(5 /* open */, (long)"/tmp_bt/mods/eshutter_speed.log",
                     01 | 0100 | 01000 /* O_WRONLY | O_CREAT | O_TRUNC */, 0644);
        }
        if (fd >= 0) {
            sc3(4 /* write */, fd, (long)buf, (long)(p - buf));
            sc3(6 /* close */, fd, 0, 0);
        }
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

static void unmap_pa_page(const volatile uint32_t *base) {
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

static uint32_t es_restore_mem(long mem_fd) {
    uint32_t err = ES_ERR_NONE;
    volatile uint32_t *p0 = map_pa_page(mem_fd, AVCAM_PHYS_BASE, &err);
    if (!p0) return err;
    int oril_ok = check_oril(p0);
    if (oril_ok) {
        volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
        if (cave[ES_CAVE_IDX_MAGIC] == ES_CAVE_MAGIC) {
            /* Disarm cave to 100% stock pass-through before restoring hook sites.
             * Cave Sites 6 & 9 read .L_var_tv_q8 PC-rel only when var_us_q8 != 0. */
            cave[ES_CAVE_IDX_VAR_US_Q8] = 0u;
            cave[ES_CAVE_IDX_TV_MAX] = ES_TV_1_4000;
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

    /* Do NOT zero the cave code while av-cam is live: Linux /dev/mem writes do not
     * invalidate the separate RTOS core's I-cache, so a hot cached BL cave at a
     * 60 fps Live View site (Sites 12-16) would jump into zeroes and warm-reboot.
     * With var_us_q8=0 and tv_max=0x1C00, the intact cave is a pure stock pass-through
     * and check_cave_clean_or_ours() accepts it cleanly on re-enable. */
    sleep_10ms();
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
    cave[ES_CAVE_IDX_VAR_US_Q8] = 0u;
    cave[ES_CAVE_IDX_VAR_TV_Q8] = 0u;
    cave[ES_CAVE_IDX_TV_MAX] = tv_max;
    __asm__ volatile("dsb" ::: "memory");
    int cave_ok = (cave[ES_CAVE_IDX_TV_MAX] == tv_max &&
                   cave[ES_CAVE_IDX_MAGIC] == ES_CAVE_MAGIC &&
                   cave[ES_CAVE_IDX_VERSION] == ES_CAVE_VERSION);
    for (uint32_t i = 0u; i < ES_CAVE_CODE_WORDS && cave_ok; i++) {
        if (cave[i] != ES_CAVE_WORDS[i]) cave_ok = 0;
    }
    if (!cave_ok) {
        cave[ES_CAVE_IDX_VAR_US_Q8] = 0u;
        cave[ES_CAVE_IDX_TV_MAX] = ES_TV_1_4000;
        __asm__ volatile("dsb" ::: "memory");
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
    long fd = es_open_devmem(1);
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
                /* Single-word update for Variable Shutter: write tv_q8, dsb, then us_q8. */
                if (!st->var_enabled) {
                    cave[ES_CAVE_IDX_VAR_US_Q8] = 0u;
                    __asm__ volatile("dsb" ::: "memory");
                } else {
                    uint32_t us_lo = es_cur_var_us_q8(st);
                    uint32_t tv_q8 = es_us_q8_to_tv_q8(us_lo);

                    cave[ES_CAVE_IDX_VAR_TV_Q8] = tv_q8;
                    __asm__ volatile("dsb" ::: "memory");
                    cave[ES_CAVE_IDX_VAR_US_Q8] = us_lo;
                    __asm__ volatile("dsb" ::: "memory");

                    if (cave[ES_CAVE_IDX_VAR_US_Q8] != us_lo) {
                        err = ES_ERR_WRITE_CAVE;
                    } else {
                        st->var_us_q8_lo = us_lo;
                        st->var_tv_q8 = tv_q8;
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
    if (es_valid_va(st->bus_api_va)) {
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
            int perm_pos = p;
            int perm_w = (line[perm_pos] && line[perm_pos + 1] == 'w') ? 1 : 0;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = parse_hex(line + p, &n3);
            if (n3 <= 0 || !es_valid_va(lo) || hi <= lo) continue;
            if (pgoff == OSD_A_PA && perm_w && (hi - lo) >= min_osd) {
                st->osd_a = lo;
            } else if (pgoff == OSD_B_PA && perm_w && (hi - lo) >= min_osd) {
                st->osd_b = lo;
            } else if (pgoff == 0u) {
                if (libtestcmd_base == 0u && path_ends_with(line, cur_len, "/libtestcmd.so") &&
                    (hi - lo) >= (MLV2_SHIM_SLOT_OFF + 4u)) {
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
    if (!es_valid_va(libtestcmd_base)) return (es_bus_api_t *)0;
    uint32_t shim_va = *(const volatile uint32_t *)(uintptr_t)(libtestcmd_base + MLV2_SHIM_SLOT_OFF);
    if (!es_valid_va(shim_va)) return (es_bus_api_t *)0;
    const volatile es_shim_state_t *sh = (const volatile es_shim_state_t *)(uintptr_t)shim_va;
    if (sh->magic != MLV2_SHIM_MAGIC || sh->bus_api_magic != MLV2_BUS_API_MAGIC) return (es_bus_api_t *)0;
    uint32_t bus_va = (uint32_t)(uintptr_t)sh->bus_api;
    if (!es_valid_va(bus_va)) return (es_bus_api_t *)0;
    es_bus_api_t *bus = (es_bus_api_t *)(uintptr_t)bus_va;
    if (bus->magic != MLV2_BUS_API_MAGIC || bus->version < 1u || !bus->ev_subscribe) return (es_bus_api_t *)0;
    st->bus_api_va = bus_va;
    return bus;
}

/* Compact 5x7 font table (26x8 B) for Variable Shutter HUD pill */
static uint8_t es_glyph_row(char c, uint32_t row) {
    static const uint8_t glyphs[26][8] = {
        { '0', 0x0E,0x11,0x13,0x15,0x19,0x11,0x0E },
        { '1', 0x04,0x0C,0x04,0x04,0x04,0x04,0x0E },
        { '2', 0x0E,0x11,0x01,0x06,0x08,0x10,0x1F },
        { '3', 0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E },
        { '4', 0x02,0x06,0x0A,0x12,0x1F,0x02,0x02 },
        { '5', 0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E },
        { '6', 0x06,0x08,0x10,0x1E,0x11,0x11,0x0E },
        { '7', 0x1F,0x01,0x02,0x04,0x08,0x08,0x08 },
        { '8', 0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E },
        { '9', 0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C },
        { '.', 0x00,0x00,0x00,0x00,0x00,0x0C,0x0C },
        { '/', 0x01,0x01,0x02,0x04,0x08,0x10,0x10 },
        { '!', 0x04,0x04,0x04,0x04,0x04,0x00,0x04 },
        { 'A', 0x0E,0x11,0x11,0x1F,0x11,0x11,0x11 },
        { 'C', 0x0E,0x11,0x10,0x10,0x10,0x11,0x0E },
        { 'E', 0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F },
        { 'H', 0x11,0x11,0x11,0x1F,0x11,0x11,0x11 },
        { 'K', 0x11,0x12,0x14,0x18,0x14,0x12,0x11 },
        { 'L', 0x10,0x10,0x10,0x10,0x10,0x10,0x1F },
        { 'M', 0x11,0x1B,0x15,0x15,0x11,0x11,0x11 },
        { 'N', 0x11,0x19,0x15,0x13,0x11,0x11,0x11 },
        { 'O', 0x0E,0x11,0x11,0x11,0x11,0x11,0x0E },
        { 'S', 0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E },
        { 'T', 0x1F,0x04,0x04,0x04,0x04,0x04,0x04 },
        { 'U', 0x11,0x11,0x11,0x11,0x11,0x11,0x0E },
        { 'W', 0x11,0x11,0x11,0x15,0x15,0x1B,0x11 },
    };
    if (row >= 7u) return 0u;
    for (uint32_t i = 0u; i < 26u; i++) {
        if (glyphs[i][0] == (uint8_t)c) return glyphs[i][1u + row];
    }
    return 0u;
}

static void hud_draw_rect(volatile uint16_t *fb, uint32_t x0, uint32_t y0, uint32_t w, uint32_t h, uint16_t col) {
    for (uint32_t y = y0; y < y0 + h && y < OSD_H; y++) {
        volatile uint16_t *row = fb + y * OSD_W;
        for (uint32_t x = x0; x < x0 + w && x < OSD_W; x++) {
            row[x] = col;
        }
    }
}

static int es_slow_warn_active(const volatile struct es_state *st) {
    if (st->scan_running || st->scan_slow_until_ms == 0u) return 0;
    return ((int32_t)(st->scan_slow_until_ms - es_now_ms()) > 0) ? 1 : 0;
}

static uint32_t es_result_flash_active(const volatile struct es_state *st) {
    if (st->scan_running || st->scan_result_kind == 0u || st->scan_result_until_ms == 0u) return 0u;
    return ((int32_t)(st->scan_result_until_ms - es_now_ms()) > 0) ? st->scan_result_kind : 0u;
}

static void es_format_hud_snap(
    uint32_t scanning,
    int slow_warn,
    uint32_t in_movie,
    uint32_t in_elec,
    uint32_t var_denom_x1000,
    uint32_t var_armed,
    uint32_t result_kind,
    char *main_out,
    char *sub_out
) {
    char *p = main_out;
    sub_out[0] = '\0';
    if (scanning) {
        p = put_str(p, "SCAN...");
        *p = '\0';
        return;
    }
    if (slow_warn) {
        p = put_str(p, "SLOW!");
        *p = '\0';
        return;
    }
    if (!in_movie && !in_elec) {
        p = put_str(p, "MECH!");
        *p = '\0';
        return;
    }
    uint32_t whole = es_udiv32(var_denom_x1000, 1000u);
    uint32_t frac = es_udiv32(var_denom_x1000 - whole * 1000u, 100u); /* 1 decimal digit */
    *p++ = '1';
    *p++ = '/';
    p = put_uint(p, whole);
    *p++ = '.';
    *p++ = (char)('0' + frac);
    *p = '\0';
    if (var_armed) {
        char *sp = put_str(sub_out, "TUNE OK");
        *sp = '\0';
    } else if (result_kind == 1u) {
        char *sp = put_str(sub_out, "LOCK");
        *sp = '\0';
    } else if (result_kind == 2u) {
        char *sp = put_str(sub_out, "OK");
        *sp = '\0';
    }
}

static uint32_t es_strlen(const char *s) {
    uint32_t n = 0u;
    while (s[n]) n++;
    return n;
}

static void es_render_hud_to(volatile uint16_t *fb, const volatile struct es_state *st, int show) {
    if (!fb) return;
    if (!show) {
        if (st->hud_was_drawn) {
            hud_draw_rect(fb, HUD_X, HUD_Y, HUD_W, HUD_H, 0x0000u);
        }
        return;
    }
    /* Snapshot HUD fields once per render call so concurrent updates cannot tear text/color. */
    uint32_t scanning = st->scan_running;
    int slow_warn = es_slow_warn_active(st);
    uint32_t in_movie = st->in_movie_cached;
    uint32_t in_elec = st->in_elec_cached;
    uint32_t var_armed = st->var_armed;
    uint32_t var_denom = st->var_denom_x1000;
    uint32_t prog = st->scan_progress;
    uint32_t rk = es_result_flash_active(st);

    /* Sony ILCE-7C OSD is RGBA4444: R[15:12] G[11:8] B[7:4] A[3:0].
     * Opaque fills cleanly replace the stock bottom-left shutter slot (x=76..215, y=434..471),
     * matching the adjacent Film Sims 0 FS badge (0x222F) with zero overlap. */
    uint16_t bg = 0x222Fu; /* opaque dark charcoal (matches native 0 FS pill) */
    uint16_t fg = 0xFFFFu; /* opaque white */
    uint16_t br = 0x888Fu; /* opaque grey border */
    if (scanning) {
        bg = 0x048Fu; /* active cyan/teal scan pill */
        fg = 0xFFFFu;
        br = 0x0FFFu;
    } else if (slow_warn || (!in_movie && !in_elec)) {
        bg = 0x820Fu; /* amber-red warning */
        fg = 0xFE0Fu;
        br = 0xFA0Fu;
    } else if (var_armed) {
        bg = 0xA60Fu; /* active amber pill */
        fg = 0x000Fu; /* opaque dark ink */
        br = 0xFE0Fu;
    } else if (rk == 1u) {
        bg = 0x162Fu; /* green lock confirmation flash */
        fg = 0xFFFFu;
        br = 0x4F6Fu;
    } else if (rk == 2u) {
        bg = 0x222Fu; /* neutral OK flash with brighter border */
        fg = 0xFFFFu;
        br = 0xBBBFu;
    }
    char main_txt[20];
    char sub_txt[16];
    es_format_hud_snap(scanning, slow_warn, in_movie, in_elec, var_denom, var_armed, rk, main_txt, sub_txt);
    uint32_t main_len = es_strlen(main_txt);
    uint32_t sub_len = es_strlen(sub_txt);
    uint32_t main_px_w = (main_len > 0u) ? (main_len * 12u - 2u) : 0u;
    uint32_t main_x0 = (main_px_w + 4u < HUD_W) ? ((HUD_W - main_px_w) >> 1) : 2u;
    uint32_t main_y0 = (sub_len > 0u || scanning) ? 6u : 12u;
    uint32_t sub_px_w = (sub_len > 0u) ? (sub_len * 6u - 1u) : 0u;
    uint32_t sub_x0 = (sub_px_w + 4u < HUD_W) ? ((HUD_W - sub_px_w) >> 1) : 2u;
    uint32_t sub_y0 = 25u;

    uint32_t bar_w = HUD_W - 8u;
    uint32_t fill_w = 0u;
    if (scanning) {
        uint32_t done = prog >> 8;
        uint32_t total = prog & 0xFFu;
        if (total > 0u && done > 0u) {
            if (done > total) done = total;
            fill_w = es_udiv32(done * bar_w, total);
        }
    }

    /* Single-pass row compositing eliminates border/bg/text overdraw flicker
     * when writing directly to live ch53 scanout buffers. */
    uint16_t rowbuf[HUD_W];
    for (uint32_t ry = 0u; ry < HUD_H; ry++) {
        uint32_t y = HUD_Y + ry;
        if (y >= OSD_H) break;
        if (ry == 0u || ry == HUD_H - 1u) {
            for (uint32_t rx = 0u; rx < HUD_W; rx++) rowbuf[rx] = br;
        } else {
            rowbuf[0] = br;
            for (uint32_t rx = 1u; rx < HUD_W - 1u; rx++) rowbuf[rx] = bg;
            rowbuf[HUD_W - 1u] = br;
        }
        if (ry >= main_y0 && ry < main_y0 + 14u) {
            uint32_t gr = (ry - main_y0) >> 1;
            uint32_t tx = main_x0;
            const char *s = main_txt;
            while (*s && tx + 10u <= HUD_W - 1u) {
                uint8_t bits = es_glyph_row(*s++, gr);
                for (uint32_t c = 0u; c < 5u; c++) {
                    if (bits & (1u << (4u - c))) {
                        rowbuf[tx + c * 2u] = fg;
                        rowbuf[tx + c * 2u + 1u] = fg;
                    }
                }
                tx += 12u;
            }
        }
        if (sub_len > 0u && ry >= sub_y0 && ry < sub_y0 + 7u) {
            uint32_t gr = ry - sub_y0;
            uint32_t tx = sub_x0;
            const char *s = sub_txt;
            while (*s && tx + 5u <= HUD_W - 1u) {
                uint8_t bits = es_glyph_row(*s++, gr);
                for (uint32_t c = 0u; c < 5u; c++) {
                    if (bits & (1u << (4u - c))) rowbuf[tx + c] = fg;
                }
                tx += 6u;
            }
        }
        if (scanning && ry >= HUD_H - 6u && ry < HUD_H - 3u) {
            for (uint32_t i = 0u; i < bar_w; i++) {
                rowbuf[4u + i] = (i < fill_w) ? 0x0FFFu : 0x024Fu;
            }
        }
        volatile uint16_t *dst = fb + y * OSD_W + HUD_X;
        for (uint32_t rx = 0u; rx < HUD_W && (HUD_X + rx) < OSD_W; rx++) {
            dst[rx] = rowbuf[rx];
        }
    }
}

static int es_query_lv(const volatile struct es_state *st);
static uint32_t es_capture_owned(const volatile struct es_state *st);

static void es_render_hud_all(volatile struct es_state *st) {
    int show = (st->var_enabled && st->cfg[4] != 2u && es_query_lv(st)) ? 1 : 0;
    if (!show && !st->hud_was_drawn) {
        st->hud_dirty = 0u;
        return;
    }
    if (st->osd_a) es_render_hud_to((volatile uint16_t *)(uintptr_t)st->osd_a, st, show);
    if (st->osd_b) es_render_hud_to((volatile uint16_t *)(uintptr_t)st->osd_b, st, show);
    st->hud_was_drawn = (uint32_t)show;
    st->hud_dirty = 0u;
}

static void es_bus_render_cb(void *cmd, const void *records, int count, uint8_t phase, void *user) {
    (void)cmd;
    (void)records;
    (void)count;
    (void)user;
    if (phase != MLV2_RENDER_BEFORE) return;
    volatile struct es_state *st = ST;
    if (!st->active || (!st->var_enabled && !st->hud_was_drawn)) return;
    es_render_hud_all(st);
}

static void es_bus_ppf_cb(void *job, uint8_t phase, void *user) {
    (void)job;
    (void)phase;
    (void)user;
    volatile struct es_state *st = ST;
    if (!st->active || !st->hud_dirty) return;
    if (!st->var_enabled && !st->hud_was_drawn) {
        st->hud_dirty = 0u;
        return;
    }
    es_render_hud_all(st);
}

static int es_set_silent_ui(volatile struct es_state *st, int on) {
    if (!es_valid_va(st->view_base)) return -1;
    typedef int (*set_silent_fn_t)(void *, int);
    set_silent_fn_t fn = (set_silent_fn_t)(uintptr_t)(st->view_base + VIEW_SET_SILENT_UI_OFF);
    (void)fn((void *)0, on ? 2 : 1);
    return 0;
}

/* Bokeh Guard (cfg[7]): block auto-Silent / revert hybrid-owned Silent when the
 * aperture is wide open and shutter speed exceeds 1/1000 s. Returns:
 *   0 = no block, 1 = violation (force EFCS/mechanical), 2 = Av invalid (fail closed). */
static uint32_t es_bokeh_violation(
    const volatile struct es_state *st,
    uint32_t ss_num,
    uint32_t ss_den,
    uint32_t ss_valid
) {
    uint8_t g = st->cfg[7];
    if (g == 0u) return 0u;
    uint32_t thr = (g == 1u) ? 200u : 280u;
    int fast_var = 0;
    if (st->var_enabled) {
        uint32_t us = es_cur_var_us_q8(st);
        fast_var = (us != 0u && us < 256000u) ? 1 : 0; /* faster than 1/1000 s */
    }
    int fast_dial = (ss_valid && ss_num == 1u && ss_den > 1000u && ss_den <= 25000u) ? 1 : 0;
    if (st->av_f100 == 0u) return 2u; /* fail closed: unknown Av blocks hybrid auto-Silent */
    if (st->av_f100 <= thr && (fast_var || fast_dial)) return 1u;
    return 0u;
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
    uint32_t now_ms,
    uint32_t bokeh_block
) {
    /* Never call SetSilentUI in Movie/S&Q or while Movie REC is active */
    if (in_movie) {
        st->over_ticks = 0u;
        st->low_ticks = 0u;
        st->hyb_fail_count = 0u;
        return 0;
    }

    if (silent != 0u) {
        st->hyb_fail_count = 0u;
    }

    int cooldown_ok = (!st->hybrid_on_count && !st->hybrid_off_count) ||
                      ((now_ms - st->last_switch_ms) >= ES_HYBRID_COOLDOWN_MS);

    /* Only treat silent==0 as a manual user turn-off after cooldown, so async
     * requestModelExecute propagation (>150 ms) cannot clear hybrid_owns_silent. */
    if (silent == 0u && st->hybrid_owns_silent && cooldown_ok) {
        st->hybrid_owns_silent = 0u;
        if (st->hyb_fail_count < ES_HYBRID_MAX_FAILS) {
            st->hyb_fail_count++;
        }
    }

    /* Bokeh Guard: never auto-enable Silent (and revert our own hybrid Silent)
     * when Av is wide open at > 1/1000 s; fail closed when Av is unreadable. */
    if (bokeh_block != 0u) {
        st->over_ticks = 0u;
        st->low_ticks = 0u;
        if (st->hybrid_owns_silent) return -1;
        return 0;
    }

    if (!live_view_ok || st->s1_held) {
        st->over_ticks = 0u;
        st->low_ticks = 0u;
        return 0;
    }

    /* When Max E-Shutter is Stock (1/4000), Hybrid auto-ON is not needed unless Auto Silent is on for Var. Shutter */
    if (silent == 0u) {
        st->low_ticks = 0u;
        if (st->hyb_fail_count >= ES_HYBRID_MAX_FAILS) {
            st->over_ticks = 0u;
            return 0;
        }
        if (st->var_enabled && st->cfg[2] == 0u && !flash_active && !cwb && ss_num != 0xFFFFu) {
            if (cooldown_ok) {
                st->over_ticks = 0u;
                st->dial_pulse_ms = 0u;
                return 1;
            }
            return 0;
        }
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
    if (flash_active && st->hybrid_owns_silent) {
        st->low_ticks = 0u;
        return -1;
    }
    /* Allow hybrid_owns_silent to revert when dialing BULB even if var_enabled == 1. */
    int is_bulb = (ss_valid && ss_num == 0xFFFFu);
    if (!st->hybrid_owns_silent || (st->var_enabled && !is_bulb)) {
        st->low_ticks = 0u;
        return 0;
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

static int es_dial_sync_step(
    volatile struct es_state *st,
    uint32_t ss_num,
    uint32_t ss_den,
    uint32_t ss_valid,
    uint32_t movrec,
    uint32_t live_view_ok,
    uint32_t now_ms
) {
    if (!ss_valid || ss_num == 0u || ss_num == 0xFFFFu || ss_den == 0u || ss_den > 25000u) return 0;
    uint32_t ss_key = (ss_num << 16) | ss_den;
    if (st->last_dial_ss_den == 0u) {
        st->last_dial_ss_den = ss_key;
        return 0;
    }
    if (ss_key == st->last_dial_ss_den) return 0;
    st->last_dial_ss_den = ss_key;
    st->hyb_fail_count = 0u;

    if (!st->var_enabled || st->var_armed || st->scan_running || st->cfg[5] != 0u) return 0;
    if (!live_view_ok || st->s1_held || movrec != 0u) return 0;
    if (st->dial_pulse_ms == 0u || (now_ms - st->dial_pulse_ms) > ES_DIAL_SYNC_WIN_MS) return 0;

    uint64_t dial_us64 = es_udiv64_32(256000000ULL * (uint64_t)ss_num + (uint64_t)(ss_den >> 1), ss_den);
    uint32_t dial_us = (dial_us64 > ES_VAR_US_Q8_MAX) ? ES_VAR_US_Q8_MAX : (uint32_t)dial_us64;
    uint32_t base_us = st->var_base_us_q8 ? st->var_base_us_q8 : st->var_us_q8_lo;
    uint32_t snapped_us = es_harmonic_sync_us_q8(base_us, dial_us, st->cfg[0]);
    if (snapped_us != st->var_us_q8_lo) {
        es_set_var_us_q8(st, snapped_us, 0);
        (void)es_commit_cave_params(st);
        st->dial_sync_count++;
        es_render_hud_all(st);
        write_log("es_hsync", st->var_denom_x1000, 0u, st->active);
        return 1;
    }
    return 0;
}

typedef struct {
    const volatile uint32_t *pg_idx;
    const volatile uint32_t *pg_lo;
    const volatile uint32_t *pg_hi;
    uint32_t pg_lo_pa;
    uint32_t slot_pa[2];
} es_ae_ring_t;

static void es_ae_ring_close(es_ae_ring_t *ring) {
    if (ring->pg_hi) unmap_pa_page(ring->pg_hi);
    if (ring->pg_lo) unmap_pa_page(ring->pg_lo);
    if (ring->pg_idx) unmap_pa_page(ring->pg_idx);
    ring->pg_hi = (const volatile uint32_t *)0;
    ring->pg_lo = (const volatile uint32_t *)0;
    ring->pg_idx = (const volatile uint32_t *)0;
}

static int es_ae_ring_open(long mem_fd, es_ae_ring_t *ring) {
    ring->pg_idx = (const volatile uint32_t *)0;
    ring->pg_lo = (const volatile uint32_t *)0;
    ring->pg_hi = (const volatile uint32_t *)0;
    ring->pg_lo_pa = 0u;
    ring->slot_pa[0] = 0u;
    ring->slot_pa[1] = 0u;

    const volatile uint32_t *pg_ptrs = map_pa_page_ro(mem_fd, AE_RING_PTRS_PA);
    if (!pg_ptrs) return -1;
    uint32_t p_idx = (AE_RING_PTRS_PA & 4095u) >> 2;
    uint32_t va0 = pg_ptrs[p_idx];
    uint32_t va1 = pg_ptrs[p_idx + 1u];
    unmap_pa_page(pg_ptrs);

    if (va0 < AE_RING_VA_MIN || va0 > AE_RING_VA_MAX - AE_RING_SLOT_BYTES || (va0 & 3u) != 0u ||
        va1 < AE_RING_VA_MIN || va1 > AE_RING_VA_MAX - AE_RING_SLOT_BYTES || (va1 & 3u) != 0u ||
        va0 == va1) {
        write_log("es_ae_va", va0, va1, 1u);
        return -1;
    }

    uint32_t pa0 = va0 - 0x60000000u;
    uint32_t pa1 = va1 - 0x60000000u;
    uint32_t min_pa = (pa0 < pa1) ? pa0 : pa1;
    uint32_t max_end = ((pa0 > pa1) ? pa0 : pa1) + AE_RING_SLOT_BYTES;
    uint32_t lo_pa = min_pa & ~4095u;
    if (max_end > lo_pa + 8192u) {
        write_log("es_ae_sp", pa0, pa1, 1u);
        return -1;
    }

    ring->pg_idx = map_pa_page_ro(mem_fd, AE_RING_IDX_PA);
    ring->pg_lo = map_pa_page_ro(mem_fd, lo_pa);
    if (!ring->pg_idx || !ring->pg_lo) {
        es_ae_ring_close(ring);
        return -1;
    }
    if (max_end > lo_pa + 4096u) {
        ring->pg_hi = map_pa_page_ro(mem_fd, lo_pa + 4096u);
        if (!ring->pg_hi) {
            es_ae_ring_close(ring);
            return -1;
        }
    }
    ring->pg_lo_pa = lo_pa;
    ring->slot_pa[0] = pa0;
    ring->slot_pa[1] = pa1;
    return 0;
}

static uint32_t es_ae_read_u32(const es_ae_ring_t *ring, uint32_t pa) {
    uint32_t rel = pa - ring->pg_lo_pa;
    if (rel < 4096u) return ring->pg_lo[rel >> 2];
    return ring->pg_hi[(rel - 4096u) >> 2];
}

static int es_sample_ae_rows(const es_ae_ring_t *ring, uint32_t raw_out[ES_SCAN_ROWS]) {
    uint32_t idx_off = (AE_RING_IDX_PA & 4095u) >> 2;
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        uint32_t idx = ring->pg_idx[idx_off];
        __asm__ volatile("dmb" ::: "memory");
        if (idx > 1u) {
            write_log("es_ae_ix", idx, 0u, 1u);
            return -1;
        }
        uint32_t base = ring->slot_pa[idx];
        for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
            uint32_t row_pa = base + r * AE_RING_ROW_STRIDE;
            uint32_t sum = 0u;
            for (uint32_t c = 0u; c < ES_SCAN_COLS; c++) {
                uint32_t w2 = es_ae_read_u32(ring, row_pa + c * AE_RING_CELL_STRIDE + 8u);
                if (sum <= 0xFFFFFFFFu - w2) sum += w2;
                else sum = 0xFFFFFFFFu;
            }
            raw_out[r] = sum;
        }
        __asm__ volatile("dmb" ::: "memory");
        if (ring->pg_idx[idx_off] == idx) {
            return 0;
        }
    }
    return -1;
}

static int es_rows_to_log_q8(
    const uint32_t raw[ES_SCAN_ROWS],
    int16_t prof_out[ES_SCAN_ROWS],
    uint16_t *mask_out
) {
    int32_t lg[ES_SCAN_ROWS];
    uint16_t mask = 0u;
    uint32_t cnt = 0u;
    uint32_t sum = 0u;
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
        uint32_t v = raw[r];
        if (v >= ES_SCAN_RAW_MIN && v <= ES_SCAN_RAW_MAX) {
            uint32_t lv = es_log2_q8_u32(v);
            lg[r] = (int32_t)lv;
            sum += lv;
            mask |= (uint16_t)(1u << r);
            cnt++;
        } else {
            lg[r] = 0;
        }
    }
    if (cnt < ES_SCAN_MIN_VALID_ROWS) {
        *mask_out = 0u;
        return -1;
    }
    int32_t mu = (int32_t)es_udiv32(sum + (cnt >> 1), cnt);
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
        prof_out[r] = (mask & (1u << r)) ? (int16_t)(lg[r] - mu) : 0;
    }
    *mask_out = mask;
    return 0;
}

/* Per-row mean-centered L1 distance in Q12 stops (1/4096 EV per row). */
static uint32_t es_l1_q12(
    const int16_t a[ES_SCAN_ROWS],
    uint16_t ma,
    const int16_t b[ES_SCAN_ROWS],
    uint16_t mb
) {
    uint16_t m = ma & mb;
    uint32_t cnt = 0u;
    int32_t sum_d = 0;
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
        if (m & (1u << r)) {
            sum_d += (int32_t)b[r] - (int32_t)a[r];
            cnt++;
        }
    }
    if (cnt < ES_SCAN_MIN_VALID_ROWS) return 0xFFFFFFFFu;
    uint32_t abs_sum_d = (uint32_t)(sum_d >= 0 ? sum_d : -sum_d);
    int32_t dc = (int32_t)es_udiv32(abs_sum_d + (cnt >> 1), cnt);
    if (sum_d < 0) dc = -dc;
    uint32_t err = 0u;
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
        if (m & (1u << r)) {
            int32_t d = ((int32_t)b[r] - (int32_t)a[r]) - dc;
            err += (uint32_t)(d >= 0 ? d : -d);
        }
    }
    return es_udiv32(err * 16u + (cnt >> 1), cnt);
}

static int es_wait_ae_flips(
    volatile struct es_state *st,
    const volatile uint32_t *liro,
    const es_ae_ring_t *ring,
    int (*usleep_fn)(uint32_t),
    uint32_t n_flips,
    uint32_t min_polls,
    uint32_t poll_us,
    int *aborted_out
) {
    uint32_t idx_off = (AE_RING_IDX_PA & 4095u) >> 2;
    uint32_t last_idx = ring->pg_idx[idx_off];
    uint32_t flips = 0u;
    uint32_t per_flip_polls = es_udiv32(80000u, poll_us);
    if (per_flip_polls < 8u) per_flip_polls = 8u;
    uint32_t max_polls = n_flips * per_flip_polls;
    if (max_polls < min_polls + 4u) max_polls = min_polls + 4u;
    for (uint32_t p = 0u; p < max_polls; p++) {
        (void)usleep_fn(poll_us);
        uint32_t movrec = liro[LIRO_OFF_MOVREC >> 2];
        uint32_t stlmov = liro[LIRO_OFF_STLMOV >> 2];
        uint32_t silent = liro[LIRO_OFF_SILENT >> 2];
        uint32_t stype = liro[LIRO_OFF_STYPE >> 2];
        uint32_t cwb = liro[LIRO_OFF_CWB >> 2];
        uint32_t in_movie = (((stlmov - 1u) <= 2u) || (movrec == 1u)) ? 1u : 0u;
        uint32_t in_elec = (silent != 0u || stype == 2u) ? 1u : 0u;
        if (st->s1_held || !st->worker_run || !st->active || !st->scan_req ||
            movrec == 1u || cwb != 0u || (!in_movie && !in_elec)) {
            *aborted_out = 1;
            return -1;
        }
        uint32_t cur = ring->pg_idx[idx_off];
        if (cur <= 1u && cur != last_idx) {
            last_idx = cur;
            flips++;
        }
        if (flips >= n_flips && (p + 1u) >= min_polls) {
            return 0;
        }
    }
    return -1;
}

static int es_capture_candidate_us(
    volatile struct es_state *st,
    const volatile uint32_t *liro,
    const es_ae_ring_t *ring,
    int (*usleep_fn)(uint32_t),
    uint32_t cand_us_q8,
    uint32_t *etemp_out,
    int16_t avg_prof_out[ES_SCAN_ROWS],
    uint16_t *mask_out,
    int *aborted_out
) {
    es_set_var_us_q8(st, cand_us_q8, 0);
    (void)es_commit_cave_params(st);
    /* Wait 4 sensor-VD flips and >= 50 ms so 2-3 frame ISP exposure pipeline lag settles cleanly. */
    if (es_wait_ae_flips(st, liro, ring, usleep_fn, 4u, 5u, ES_SCAN_POLL_US, aborted_out) != 0) {
        return -1;
    }

    uint32_t raw[3][ES_SCAN_ROWS];
    int16_t lp[3][ES_SCAN_ROWS];
    uint16_t mk[3];

    for (uint32_t f = 0u; f < 3u; f++) {
        if (f > 0u) {
            if (es_wait_ae_flips(st, liro, ring, usleep_fn, 1u, 1u, ES_SCAN_POLL_US, aborted_out) != 0) {
                return -1;
            }
        }
        if (es_sample_ae_rows(ring, raw[f]) != 0) {
            return -1;
        }
        if (es_rows_to_log_q8(raw[f], lp[f], &mk[f]) != 0) {
            return -1;
        }
    }

    int same01 = 1;
    int same12 = 1;
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
        if (raw[0][r] != raw[1][r]) same01 = 0;
        if (raw[1][r] != raw[2][r]) same12 = 0;
    }
    if (same01 && same12) {
        return -1; /* stale frozen buffer: never falsely lock on E_temp == 0 */
    }

    uint32_t et01 = same01 ? 0xFFFFFFFFu : es_l1_q12(lp[0], mk[0], lp[1], mk[1]);
    uint32_t et12 = same12 ? 0xFFFFFFFFu : es_l1_q12(lp[1], mk[1], lp[2], mk[2]);
    if (et01 == 0xFFFFFFFFu && et12 == 0xFFFFFFFFu) {
        return -1;
    }
    uint32_t p_a = (et01 <= et12) ? 0u : 1u;
    uint32_t p_b = p_a + 1u;
    *etemp_out = (et01 <= et12) ? et01 : et12;
    uint16_t cm = mk[p_a] & mk[p_b];
    *mask_out = cm;

    /* Average only the winning min-diff pair so a single-frame jolt cannot smear the profile. */
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) {
        avg_prof_out[r] = (cm & (1u << r)) ? (int16_t)(((int32_t)lp[p_a][r] + (int32_t)lp[p_b][r]) >> 1) : 0;
    }
    return 0;
}

static void es_dump_scan_esd2(
    uint32_t s1_n,
    uint32_t start_us,
    uint32_t best_us,
    uint32_t ref_us,
    uint32_t ref_et,
    uint32_t score_mode,
    const int16_t ref_prof[ES_SCAN_ROWS],
    const uint32_t cands_us[ES_SCAN_STAGE1_MAX],
    const uint32_t etemps[ES_SCAN_STAGE1_MAX],
    const uint32_t estats[ES_SCAN_STAGE1_MAX],
    const uint8_t valid[ES_SCAN_STAGE1_MAX],
    const uint16_t t_pms[ES_SCAN_STAGE1_MAX],
    const int16_t profs[ES_SCAN_STAGE1_MAX][ES_SCAN_ROWS]
) {
    long fd = sc3(5 /* open */, (long)"/tmp_bt/mods/eshutter_scan.bin",
                  01 | 0100 | 01000 /* O_WRONLY | O_CREAT | O_TRUNC */, 0644);
    if (fd < 0) return;

    struct {
        uint32_t magic;      /* "ESD2" = 0x32445345 */
        uint32_t s1_n;
        uint32_t start_us;
        uint32_t best_us;
        uint32_t ref_us;
        uint32_t ref_et;
        uint32_t score_mode; /* 0=temp_only, 1=temp+ref */
        uint32_t rows;       /* 9 */
        int16_t  ref_prof[ES_SCAN_ROWS];
        uint16_t pad;
    } hdr __attribute__((aligned(8)));
    hdr.magic = 0x32445345u;
    hdr.s1_n = s1_n;
    hdr.start_us = start_us;
    hdr.best_us = best_us;
    hdr.ref_us = ref_us;
    hdr.ref_et = ref_et;
    hdr.score_mode = score_mode;
    hdr.rows = ES_SCAN_ROWS;
    hdr.pad = 0u;
    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) hdr.ref_prof[r] = ref_prof[r];
    (void)sc3(4 /* write */, fd, (long)&hdr, (long)sizeof(hdr));

    struct {
        uint32_t cand_us;
        uint32_t etemp;
        uint32_t estat;
        uint32_t valid_t_pm;
        int16_t  prof[ES_SCAN_ROWS];
        uint16_t pad;
    } rec __attribute__((aligned(8)));
    rec.pad = 0u;
    for (uint32_t i = 0u; i < s1_n; i++) {
        rec.cand_us = cands_us[i];
        rec.etemp = etemps[i];
        rec.estat = estats[i];
        rec.valid_t_pm = ((uint32_t)valid[i] << 16) | (uint32_t)t_pms[i];
        for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) rec.prof[r] = profs[i][r];
        (void)sc3(4 /* write */, fd, (long)&rec, (long)sizeof(rec));
    }
    sc3(6 /* close */, fd, 0, 0);
}

/* Nearest-null tie-breaker restricted to NON-WALL LOCAL MINIMA within +12% of min_sc.
 * Read via volatile pointer so GCC cannot fuse scores[i]/scores[i+1] into a
 * 4-mod-8 Thumb-2 LDRD (Cortex-A5 alignment fault on ILCE-7C silicon, E2600006). */
static uint32_t es_pick_best_valley(
    const uint32_t scores[ES_SCAN_STAGE1_MAX],
    const uint8_t valid[ES_SCAN_STAGE1_MAX],
    const uint16_t t_pms[ES_SCAN_STAGE1_MAX],
    uint32_t n,
    uint32_t start_idx,
    int *found_out
) {
    const volatile uint32_t *vscores = scores;
    uint32_t min_sc = 0xFFFFFFFFu;
    for (uint32_t i = 0u; i < n; i++) {
        if (!valid[i]) continue;
        uint32_t sc = vscores[i];
        if (sc < min_sc) min_sc = sc;
    }
    uint32_t best_i = start_idx;
    uint32_t best_dist = 0xFFFFFFFFu;
    int found = 0;
    for (uint32_t i = 0u; i < n; i++) {
        if (!valid[i]) continue;
        uint32_t sc_cur = vscores[i];
        int left_ok = (i == 0u || !valid[i - 1u] || sc_cur <= vscores[i - 1u]);
        int right_ok = (i == n - 1u || !valid[i + 1u] || sc_cur <= vscores[i + 1u]);
        if (!left_ok || !right_ok) continue;
        if ((uint64_t)sc_cur * 100ULL > (uint64_t)min_sc * 112ULL + 1200ULL) continue;
        /* Reject strictly monotonic boundary walls when residual is not yet clean (< 96 Q12). */
        if (sc_cur >= ES_SCAN_REF_CLEAN_Q12) {
            if (i == n - 1u && i >= 2u && valid[i - 1u] && valid[i - 2u] &&
                sc_cur < vscores[i - 1u] && vscores[i - 1u] < vscores[i - 2u]) {
                continue;
            }
            if (i == 0u && n >= 3u && valid[1u] && valid[2u] &&
                sc_cur < vscores[1u] && vscores[1u] < vscores[2u]) {
                continue;
            }
        }
        int32_t dt = (int32_t)t_pms[i] - 1000;
        uint32_t dist = (uint32_t)(dt >= 0 ? dt : -dt);
        if (dist < best_dist) {
            best_dist = dist;
            best_i = i;
            found = 1;
        }
    }
    *found_out = found;
    return best_i;
}

static uint32_t es_score_candidate(
    uint32_t etemp,
    const int16_t prof[ES_SCAN_ROWS],
    uint16_t mask,
    uint32_t score_mode,
    const int16_t ref_prof[ES_SCAN_ROWS],
    uint16_t ref_mask,
    uint32_t *estat_out
) {
    uint32_t es = 0u;
    if (score_mode == 1u) {
        es = es_l1_q12(prof, mask, ref_prof, ref_mask);
        if (estat_out) *estat_out = es;
        return (es == 0xFFFFFFFFu) ? 0xFFFFFFFFu : (etemp + es);
    }
    if (estat_out) *estat_out = 0u;
    return etemp;
}

static uint32_t es_score_and_pick_stage1(
    uint32_t s1_n,
    uint32_t s1_start,
    int ref_ok,
    uint32_t ref_et,
    const int16_t ref_prof[ES_SCAN_ROWS],
    uint16_t ref_mask,
    const int16_t profs[ES_SCAN_STAGE1_MAX][ES_SCAN_ROWS],
    const uint16_t masks[ES_SCAN_STAGE1_MAX],
    const uint32_t etemps[ES_SCAN_STAGE1_MAX],
    const uint8_t valid[ES_SCAN_STAGE1_MAX],
    const uint16_t t_pms[ES_SCAN_STAGE1_MAX],
    uint32_t estats[ES_SCAN_STAGE1_MAX],
    uint32_t scores[ES_SCAN_STAGE1_MAX],
    uint32_t *score_mode_out,
    int *found_valley_out
) {
    /* 2-mode physics estimator (Pass 8A/9):
     *  (a) >= 2 valid candidates with etemp >= 160 Q12 -> Mode 0 (pure E_temp)
     *  (b) Else clean T_lv ref (<= 96 Q12) AND >= 3 comparable E_stat values
     *      with min_es < 160 or (max_es - min_es) >= 160 -> Mode 1 (E_temp + E_stat)
     *  (c) Else -> Mode 0 (pure E_temp) */
    uint32_t high_et_cnt = 0u;
    for (uint32_t i = 0u; i < s1_n; i++) {
        if (valid[i] && etemps[i] >= ES_SCAN_DRIFT_MIN_Q12) high_et_cnt++;
    }
    uint32_t score_mode = 0u;
    if (high_et_cnt < 2u && ref_ok && ref_et <= ES_SCAN_REF_CLEAN_Q12) {
        uint32_t es_valid_cnt = 0u;
        uint32_t min_es = 0xFFFFFFFFu;
        uint32_t max_es = 0u;
        for (uint32_t i = 0u; i < s1_n; i++) {
            if (!valid[i]) continue;
            uint32_t es = es_l1_q12(profs[i], masks[i], ref_prof, ref_mask);
            if (es != 0xFFFFFFFFu) {
                es_valid_cnt++;
                if (es < min_es) min_es = es;
                if (es > max_es) max_es = es;
            }
        }
        if (es_valid_cnt >= 3u && (min_es < ES_SCAN_DRIFT_MIN_Q12 || (max_es - min_es) >= ES_SCAN_DRIFT_MIN_Q12)) {
            score_mode = 1u;
        }
    }
    *score_mode_out = score_mode;
    for (uint32_t i = 0u; i < s1_n; i++) {
        if (!valid[i]) continue;
        scores[i] = es_score_candidate(etemps[i], profs[i], masks[i], score_mode,
                                       ref_prof, ref_mask, &estats[i]);
    }
    return es_pick_best_valley(scores, valid, t_pms, s1_n, s1_start, found_valley_out);
}

static void es_eval_fine_cands(
    volatile struct es_state *st,
    const volatile uint32_t *liro,
    const es_ae_ring_t *ring,
    int (*usleep_fn)(uint32_t),
    const uint32_t *cands_us,
    uint32_t n_cands,
    uint32_t score_mode,
    const int16_t ref_prof[ES_SCAN_ROWS],
    uint16_t ref_mask,
    uint32_t *best_us_io,
    uint32_t *best_score_io,
    uint32_t *done_steps_io,
    uint32_t total_steps,
    int *aborted_io
) {
    int16_t tmp_prof[ES_SCAN_ROWS];
    uint32_t prev_us = *best_us_io;
    for (uint32_t i = 0u; i < n_cands; i++) {
        uint32_t cu = cands_us[i];
        if (cu != prev_us && cu != *best_us_io) {
            prev_us = cu;
            uint32_t et = 0u;
            uint16_t mk = 0u;
            if (es_capture_candidate_us(st, liro, ring, usleep_fn, cu, &et, tmp_prof, &mk, aborted_io) == 0) {
                uint32_t sc = es_score_candidate(et, tmp_prof, mk, score_mode, ref_prof, ref_mask, (uint32_t *)0);
                if (sc < *best_score_io) {
                    *best_score_io = sc;
                    *best_us_io = cu;
                }
            }
        }
        (*done_steps_io)++;
        st->scan_progress = ((*done_steps_io) << 8) | total_steps;
        es_render_hud_all(st);
        if (*aborted_io) break;
    }
}

static void es_run_auto_scan(
    volatile struct es_state *st,
    long mem_fd,
    const volatile uint32_t *liro,
    int (*usleep_fn)(uint32_t)
) {
    /* Monotonic T-spaced 1-octave sweep (0.667T..1.333T => exact 2.0x span; index 7 = 1.000T) */
    static const uint16_t full_t_pm[ES_SCAN_STAGE1_N] = {
        667u, 715u, 762u, 810u, 857u, 905u, 952u, 1000u,
        1048u, 1095u, 1143u, 1190u, 1238u, 1286u, 1333u
    };
    static const uint16_t ext_t_pm[ES_SCAN_STAGE1_EXT_N] = {
        1450u, 1580u, 1720u, 1880u, 2050u, 2250u
    };
    static const uint16_t full_s2_pm[8] = {
        966u, 978u, 988u, 995u, 1005u, 1012u, 1022u, 1034u
    };
    static const int8_t full_s3_h[6] = { -3, -2, -1, 1, 2, 3 };

    /* Fast +-10% local sweep (cfg[6] == 2 or 4): 7 + 2 + 2 = 11 candidates */
    static const uint16_t fast_t_pm[ES_SCAN_FAST_N] = {
        909u, 938u, 968u, 1000u, 1034u, 1071u, 1111u
    };
    static const uint16_t fast_s2_pm[2] = { 985u, 1015u };
    static const int8_t fast_s3_h[2] = { -1, 1 };

    int fast_mode = (st->cfg[6] == 2u || st->cfg[6] == 4u) ? 1 : 0;
    uint32_t s1_n = fast_mode ? ES_SCAN_FAST_N : ES_SCAN_STAGE1_N;
    uint32_t s1_start = fast_mode ? ES_SCAN_FAST_START : ES_SCAN_STAGE1_START;
    uint32_t s2_n = fast_mode ? 2u : 8u;
    uint32_t s3_n = fast_mode ? 2u : 6u;
    const uint16_t *stage1_t_pm = fast_mode ? fast_t_pm : full_t_pm;
    const uint16_t *stage2_t_pm = fast_mode ? fast_s2_pm : full_s2_pm;
    const int8_t *stage3_h_steps = fast_mode ? fast_s3_h : full_s3_h;
    uint32_t total_steps = s1_n + s2_n + s3_n;
    uint32_t done_steps = 0u;

    st->scan_slow_until_ms = 0u;
    st->scan_result_until_ms = 0u;
    st->scan_result_kind = 0u;
    st->scan_progress = total_steps;
    st->scan_running = 1u;
    st->var_armed = 0u;
    es_render_hud_all(st);

    es_ae_ring_t ring;
    uint32_t start_us = es_cur_var_us_q8(st);
    uint32_t best_us = start_us;
    uint32_t best_score = 0xFFFFFFFFu;
    uint32_t start_score = 0xFFFFFFFFu;
    uint32_t min_et = 0xFFFFFFFFu;
    uint32_t ref_us = 0u;
    uint32_t ref_et = 0xFFFFFFFFu;
    uint16_t ref_mask = 0u;
    int16_t ref_prof[ES_SCAN_ROWS];
    int ref_ok = 0;
    uint32_t score_mode = 0u; /* 0=temp_only, 1=temp+T_lv_ref */
    int found_valley = 0;
    int aborted = 0;
    uint32_t valid_cnt = 0u;

    int16_t profs[ES_SCAN_STAGE1_MAX][ES_SCAN_ROWS];
    uint16_t masks[ES_SCAN_STAGE1_MAX];
    uint32_t etemps[ES_SCAN_STAGE1_MAX];
    uint32_t estats[ES_SCAN_STAGE1_MAX];
    uint32_t scores[ES_SCAN_STAGE1_MAX];
    uint32_t cands_us[ES_SCAN_STAGE1_MAX];
    uint16_t t_pms[ES_SCAN_STAGE1_MAX];
    uint8_t valid[ES_SCAN_STAGE1_MAX];

    for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) ref_prof[r] = 0;
    for (uint32_t i = 0u; i < ES_SCAN_STAGE1_MAX; i++) {
        valid[i] = 0u;
        masks[i] = 0u;
        etemps[i] = 0xFFFFFFFFu;
        estats[i] = 0u;
        scores[i] = 0xFFFFFFFFu;
        cands_us[i] = start_us;
        t_pms[i] = (i < s1_n) ? stage1_t_pm[i] : 1000u;
        for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) profs[i][r] = 0;
    }

    if (es_ae_ring_open(mem_fd, &ring) != 0) {
        aborted = 1;
    } else {
        /* Step 0: Measure live sensor frame period T_lv from 4 consecutive AE-ring VD flips
         * (1 ms poll => +-0.25 ms worst-case per frame) and capture one 360-deg reference profile at
         * T_ref = T_lv (exact sinc(k)=0 null for every stationary flicker harmonic f_L = k * f_lv). */
        if (es_wait_ae_flips(st, liro, &ring, usleep_fn, 1u, 1u, 1000u, &aborted) == 0) {
            uint64_t t0 = es_now_us();
            if (es_wait_ae_flips(st, liro, &ring, usleep_fn, 4u, 1u, 1000u, &aborted) == 0) {
                uint64_t t1 = es_now_us();
                uint32_t t_lv_us = (t1 > t0) ? (uint32_t)es_udiv64_32(t1 - t0 + 2ULL, 4u) : 16683u;
                if (t_lv_us < ES_SCAN_TLV_MIN_US) t_lv_us = ES_SCAN_TLV_MIN_US;
                if (t_lv_us > ES_SCAN_TLV_MAX_US) t_lv_us = ES_SCAN_TLV_MAX_US;
                ref_us = es_clamp_us_q8(t_lv_us << 8, st->cfg[0]);
                if (es_capture_candidate_us(st, liro, &ring, usleep_fn, ref_us,
                                            &ref_et, ref_prof, &ref_mask, &aborted) == 0) {
                    ref_ok = 1;
                }
            }
        }

        /* Stage 1: Pure time-domain T-spaced sweep (skipping duplicate clamped candidates) */
        if (!aborted) {
            uint32_t prev_us = 0u;
            for (uint32_t i = 0u; i < s1_n; i++) {
                uint32_t cand_us = es_clamp_us_q8(
                    (uint32_t)es_udiv64_32((uint64_t)start_us * (uint64_t)t_pms[i] + 500ULL, 1000u),
                    st->cfg[0]);
                cands_us[i] = cand_us;
                if (i > 0u && cand_us == prev_us) {
                    /* Duplicate clamped ceiling/floor: reuse prior sample without burning settle time */
                    if (valid[i - 1u]) {
                        valid[i] = 1u;
                        valid_cnt++;
                        etemps[i] = etemps[i - 1u];
                        masks[i] = masks[i - 1u];
                        for (uint32_t r = 0u; r < ES_SCAN_ROWS; r++) profs[i][r] = profs[i - 1u][r];
                    }
                } else {
                    prev_us = cand_us;
                    if (es_capture_candidate_us(st, liro, &ring, usleep_fn, cand_us,
                                                &etemps[i], profs[i], &masks[i], &aborted) == 0) {
                        valid[i] = 1u;
                        valid_cnt++;
                        if (etemps[i] < min_et) min_et = etemps[i];
                    }
                }
                done_steps++;
                st->scan_progress = (done_steps << 8) | total_steps;
                es_render_hud_all(st);
                if (aborted) break;
            }
        }

        if (!aborted && valid_cnt >= 3u && valid[s1_start]) {
            uint32_t best_i = es_score_and_pick_stage1(
                s1_n, s1_start, ref_ok, ref_et, ref_prof, ref_mask,
                profs, masks, etemps, valid, t_pms, estats, scores,
                &score_mode, &found_valley);

            /* If slow edge is still monotonically dropping in full mode, extend slower up to 2.25x T. */
            const volatile uint32_t *vscores = scores;
            if (!fast_mode && !found_valley && s1_n >= 3u &&
                valid[s1_n - 1u] && valid[s1_n - 3u] &&
                vscores[s1_n - 1u] < vscores[s1_n - 3u]) {
                total_steps += ES_SCAN_STAGE1_EXT_N;
                uint32_t prev_us = cands_us[s1_n - 1u];
                for (uint32_t k = 0u; k < ES_SCAN_STAGE1_EXT_N; k++) {
                    uint32_t idx = s1_n;
                    t_pms[idx] = ext_t_pm[k];
                    uint32_t cand_us = es_clamp_us_q8(
                        (uint32_t)es_udiv64_32((uint64_t)start_us * (uint64_t)t_pms[idx] + 500ULL, 1000u),
                        st->cfg[0]);
                    cands_us[idx] = cand_us;
                    if (cand_us != prev_us) {
                        prev_us = cand_us;
                        if (es_capture_candidate_us(st, liro, &ring, usleep_fn, cand_us,
                                                    &etemps[idx], profs[idx], &masks[idx], &aborted) == 0) {
                            valid[idx] = 1u;
                            valid_cnt++;
                            if (etemps[idx] < min_et) min_et = etemps[idx];
                        }
                    }
                    s1_n++;
                    done_steps++;
                    st->scan_progress = (done_steps << 8) | total_steps;
                    es_render_hud_all(st);
                    if (aborted) break;
                }
                if (!aborted) {
                    best_i = es_score_and_pick_stage1(
                        s1_n, s1_start, ref_ok, ref_et, ref_prof, ref_mask,
                        profs, masks, etemps, valid, t_pms, estats, scores,
                        &score_mode, &found_valley);
                }
            }

            if (!aborted) {
                start_score = scores[s1_start];
                best_us = cands_us[best_i];
                best_score = scores[best_i];

                if (found_valley) {
                    /* Stage 2: tight fine T-steps around Stage 1 valley bottom in pure us_q8.
                     * When the valley came from the wider extended sweep (best_i >= 15),
                     * span Stage 2 dynamically across [cands_us[best_i - 1], cands_us[best_i + 1]]. */
                    uint32_t fine_cands[8];
                    uint32_t c1_us = best_us;
                    if (best_i >= ES_SCAN_STAGE1_N) {
                        uint32_t lo_us = cands_us[best_i - 1u];
                        uint32_t hi_us = (best_i + 1u < s1_n)
                                             ? cands_us[best_i + 1u]
                                             : es_clamp_us_q8(
                                                   (uint32_t)es_udiv64_32((uint64_t)c1_us * 109ULL + 50ULL, 100u),
                                                   st->cfg[0]);
                        uint32_t span = (hi_us > lo_us) ? (hi_us - lo_us) : 0u;
                        for (uint32_t i = 0u; i < s2_n; i++) {
                            uint32_t cu = lo_us + (uint32_t)es_udiv64_32(
                                                      (uint64_t)span * (uint64_t)(i + 1u),
                                                      s2_n + 1u);
                            fine_cands[i] = es_clamp_us_q8(cu, st->cfg[0]);
                        }
                    } else {
                        for (uint32_t i = 0u; i < s2_n; i++) {
                            fine_cands[i] = es_clamp_us_q8(
                                (uint32_t)es_udiv64_32((uint64_t)c1_us * (uint64_t)stage2_t_pm[i] + 500ULL, 1000u),
                                st->cfg[0]);
                        }
                    }
                    es_eval_fine_cands(st, liro, &ring, usleep_fn, fine_cands, s2_n,
                                       score_mode, ref_prof, ref_mask,
                                       &best_us, &best_score, &done_steps, total_steps, &aborted);

                    /* Stage 3: exact 1H/2H line steps directly in us_q8 (zero denom round-trip!) */
                    if (!aborted) {
                        uint32_t c2_us = best_us;
                        int32_t h_mult = (c2_us > 1706667u) ? 2 : 1; /* > 1/150 s => 2H, else 1H */
                        for (uint32_t i = 0u; i < s3_n; i++) {
                            int64_t delta = (int64_t)((int32_t)stage3_h_steps[i] * h_mult) *
                                            (int64_t)ES_VAR_1H_Q8_IMX410;
                            int64_t cand64 = (int64_t)c2_us + delta;
                            uint32_t cu = (cand64 < 10240LL) ? 10240u
                                                             : ((cand64 > (int64_t)ES_VAR_US_Q8_MAX)
                                                                    ? ES_VAR_US_Q8_MAX
                                                                    : (uint32_t)cand64);
                            fine_cands[i] = es_clamp_us_q8(cu, st->cfg[0]);
                        }
                        es_eval_fine_cands(st, liro, &ring, usleep_fn, fine_cands, s3_n,
                                           score_mode, ref_prof, ref_mask,
                                           &best_us, &best_score, &done_steps, total_steps, &aborted);
                    }
                }
            }
        }
        es_ae_ring_close(&ring);
    }

    /* Noise-calibrated lock gate: require >= 30% drop, drop >= max(48 Q12, noise floor),
     * and residual < 4 * ES_SCAN_SLOW_MIN_Q12 (640 Q12) to prevent false LOCK on severe banding. */
    uint32_t noise_q12 = (ref_ok && ref_et < min_et) ? ref_et : min_et;
    if (noise_q12 == 0xFFFFFFFFu) noise_q12 = 0u;
    uint32_t drop_floor = (noise_q12 > ES_SCAN_DROP_MIN_Q12) ? noise_q12 : ES_SCAN_DROP_MIN_Q12;
    int lock_ok = (found_valley && best_score != 0xFFFFFFFFu && start_score != 0xFFFFFFFFu &&
                   start_score > best_score &&
                   best_score < (4u * ES_SCAN_SLOW_MIN_Q12) &&
                   (start_score - best_score) >= drop_floor &&
                   (uint64_t)best_score * 100ULL < (uint64_t)start_score * 70ULL);

    if (aborted || best_score == 0xFFFFFFFFu || start_score == 0xFFFFFFFFu) {
        es_set_var_us_q8(st, start_us, 0);
        (void)es_commit_cave_params(st);
        write_log("es_scan_abort", st->var_denom_x1000, 0u, st->active);
    } else {
        uint32_t final_us = start_us;
        const char *tag = "es_scan_keep";
        if (lock_ok) {
            final_us = best_us;
            st->scan_result_kind = 1u; /* green LOCK flash */
            st->scan_result_until_ms = es_now_ms() + ES_SCAN_LOCK_MS;
            tag = "es_scan_ok";
        } else if ((min_et >= ES_SCAN_SLOW_MIN_Q12 && min_et != 0xFFFFFFFFu) ||
                   (!found_valley && start_score >= ES_SCAN_SLOW_MIN_Q12) ||
                   (start_score >= ES_SCAN_SLOW_MIN_Q12 && best_score >= ES_SCAN_SLOW_MIN_Q12)) {
            st->scan_slow_until_ms = es_now_ms() + ES_SCAN_SLOW_MS;
            tag = "es_scan_slow";
        } else if (start_score < ES_SCAN_SLOW_MIN_Q12) {
            st->scan_result_kind = 2u; /* slate OK flash only when genuinely clean */
            st->scan_result_until_ms = es_now_ms() + ES_SCAN_OK_MS;
        } else {
            st->scan_result_kind = 0u;
        }
        es_set_var_us_q8(st, final_us, 1);
        st->scan_best_denom = st->var_denom_x1000;
        st->scan_best_score = best_score;
        st->scan_start_score = start_score;
        st->scan_count++;
        (void)es_commit_cave_params(st);
        write_log(tag, st->var_denom_x1000, 0u, st->active);
    }

    /* Keep last_cfg6 synced to cfg[6] so core.c's subs[6]==1 shadow never re-triggers
     * Auto Scan on subsequent unrelated menu edits until row 6 toggles back to Ready (0). */
    st->last_cfg6 = st->cfg[6];
    st->scan_progress = 0u;
    st->scan_running = 0u;
    st->scan_req = 0u;
    st->var_armed = 0u;
    st->hud_dirty = 1u;
    es_render_hud_all(st);

    if (!aborted && valid_cnt > 0u) {
        es_dump_scan_esd2(s1_n, start_us, best_us, ref_us, ref_et, score_mode, ref_prof,
                          cands_us, etemps, estats, valid, t_pms, profs);
    }
}

static void es_arm_live_tune(volatile struct es_state *st, int from_hold_down) {
    st->var_armed = 1u;
    st->down_press_ms = 0u;
    st->up_press_ms = 0u;
    if (from_hold_down) {
        st->swallow_down_rel = 1u;
    }
    st->hud_dirty = 1u;
    es_render_hud_all(st);
}

static void es_trigger_auto_scan(volatile struct es_state *st) {
    st->scan_req = 1u;
    st->var_armed = 0u;
    st->scan_slow_until_ms = 0u;
    st->scan_result_until_ms = 0u;
    st->scan_result_kind = 0u;
    st->down_press_ms = 0u;
    st->up_press_ms = 0u;
    st->hud_dirty = 1u;
    es_render_hud_all(st);
}

static void *es_hybrid_worker(void *arg) {
    (void)arg;
    volatile struct es_state *st = ST;
    st->worker_alive = 1u;

    if (!es_valid_va(st->libobj_base) || !es_valid_va(st->view_base)) {
        st->worker_alive = 0u;
        return (void *)0;
    }

    long mem_fd = es_open_devmem(0);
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
    typedef int (*bkup_read_fn_t)(int, void *);
    typedef int (*usleep_fn_t)(uint32_t);
    ds_read_fn_t ds_read = (ds_read_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_DS_READ_OFF);
    bkup_read_fn_t bkup_read = (bkup_read_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_BKUP_READ_OFF);
    usleep_fn_t usleep_fn = (usleep_fn_t)(uintptr_t)(st->libobj_base + LIBOBJ_USLEEP_OFF);
    uint32_t scan_wait_ticks = 0u;
    uint32_t osd_retry_ticks = 0u;

    while (st->worker_run && st->active) {
        (void)usleep_fn(ES_HYBRID_POLL_US);
        if (!st->worker_run || !st->active) break;

        if (st->osd_a == 0u || st->osd_b == 0u) {
            if (osd_retry_ticks == 0u) {
                uint32_t prev_a = st->osd_a;
                uint32_t prev_b = st->osd_b;
                (void)es_discover_runtime(st);
                if (st->osd_a != prev_a || st->osd_b != prev_b) {
                    st->hud_dirty = 1u;
                    es_render_hud_all(st);
                }
                osd_retry_ticks = 6u; /* retry ~1 Hz while /dev/stream OSD VMAs aren't mapped yet */
            } else {
                osd_retry_ticks--;
            }
        }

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
        uint8_t av[32];
        for (uint32_t i = 0u; i < 32u; i++) av[i] = 0u;

        ds_read(DM_DATAID_SHUTTER, ss);
        ds_read(DM_DATAID_MM, mm);
        ds_read(DM_DATAID_AV, av);
        uint32_t av_valid = ((uint32_t)av[0x0Au] | ((uint32_t)av[0x0Bu] << 8)) != 0u;
        uint32_t av_f100 = (uint32_t)av[0] | ((uint32_t)av[1] << 8);
        st->av_f100 = (av_valid && av_f100 >= 50u && av_f100 <= 9000u) ? av_f100 : 0u;

        uint32_t cap_owned = es_capture_owned(st);

        /* 180 Auto (cfg[1] == 2): read BKID 0x01071459 fps byte on the worker only;
         * decode /1.001-aware half-frame period, or fail closed to stock shutter. */
        if (st->cfg[1] == 2u && !cap_owned) {
            uint8_t fps_b = 0u;
            int rc = bkup_read((int)BKID_MOVIE_FPS_1459, (void *)&fps_b);
            uint32_t code = (rc >= 0) ? (uint32_t)fps_b : 0u;
            uint32_t us180 = es_180_us_q8_from_code(code);
            st->fps_raw_code = code;
            st->fps_us_q8_180 = us180;
            if (us180 != 0u) {
                uint32_t cu = es_clamp_us_q8(us180, st->cfg[0]);
                if (!st->var_enabled) {
                    es_set_var_us_q8(st, cu, 1);
                    st->var_enabled = 1u;
                    st->var_armed = 0u;
                    (void)es_commit_cave_params(st);
                    es_render_hud_all(st);
                    write_log("es_180_on", st->var_denom_x1000, 0u, st->active);
                } else if (!st->var_armed && st->var_us_q8_lo != cu) {
                    es_set_var_us_q8(st, cu, 1);
                    (void)es_commit_cave_params(st);
                    es_render_hud_all(st);
                    write_log("es_180_ok", st->var_denom_x1000, 0u, st->active);
                }
            } else if (st->var_enabled) {
                st->var_enabled = 0u;
                st->var_armed = 0u;
                (void)es_commit_cave_params(st);
                es_render_hud_all(st);
                write_log("es_180_fail", code, 0u, st->active);
            }
        }

        uint32_t live_view_ok = es_query_lv(st) ? 1u : 0u;
        if (!live_view_ok) {
            st->down_press_ms = 0u;
            st->up_press_ms = 0u;
        }

        uint32_t now_ms = es_now_ms();
        uint32_t hud_expire = 0u;
        if (st->scan_slow_until_ms != 0u && !st->scan_running &&
            (int32_t)(st->scan_slow_until_ms - now_ms) <= 0) {
            st->scan_slow_until_ms = 0u;
            hud_expire = 1u;
        }
        if (st->scan_result_until_ms != 0u && !st->scan_running &&
            (int32_t)(st->scan_result_until_ms - now_ms) <= 0) {
            st->scan_result_until_ms = 0u;
            st->scan_result_kind = 0u;
            hud_expire = 1u;
        }
        if (hud_expire) {
            st->hud_dirty = 1u;
            es_render_hud_all(st);
        }

        uint32_t bokeh_block = es_bokeh_violation(st, (uint32_t)ss[0], (uint32_t)ss[1], (uint32_t)(ss[7] == 1u));
        st->bokeh_active = (bokeh_block == 1u) ? 1u : 0u;

        /* Active 0.6s hold-key timer in worker tick so Hold DOWN / Hold UP fire while held. */
        if (!cap_owned && st->var_enabled && live_view_ok && !st->s1_held && !st->scan_running) {
            uint32_t dp = st->down_press_ms;
            uint32_t up = st->up_press_ms;
            if (!st->var_armed && st->cfg[4] == 0u && dp != 0u && (now_ms - dp) >= ES_DOWN_HOLD_MS) {
                es_arm_live_tune(st, 1);
            } else if (st->cfg[6] != 0u && up != 0u && (st->var_armed || st->cfg[4] == 0u) &&
                       (now_ms - up) >= ES_UP_HOLD_MS) {
                es_trigger_auto_scan(st);
            }
        }
        if (!cap_owned) {
            (void)es_dial_sync_step(
                st, (uint32_t)ss[0], (uint32_t)ss[1], (uint32_t)(ss[7] == 1u),
                movrec, live_view_ok, now_ms);
        }

        int act = 0;
        if (!cap_owned) {
            act = es_hybrid_step(
                st, silent, (uint32_t)ss[0], (uint32_t)ss[1], (uint32_t)(ss[7] == 1u),
                (int32_t)(int8_t)mm[7], flash_active, cwb, in_movie, live_view_ok, now_ms,
                bokeh_block);
        }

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

        if (st->scan_req && !cap_owned) {
            if (st->s1_held || movrec != 0u || !st->var_enabled) {
                st->scan_req = 0u;
                st->last_cfg6 = st->cfg[6];
                scan_wait_ticks = 0u;
                write_log("es_scan_abort", st->var_denom_x1000, 0u, st->active);
            } else if (live_view_ok && cwb == 0u) {
                if (in_movie || in_elec) {
                    scan_wait_ticks = 0u;
                    es_run_auto_scan(st, mem_fd, liro, usleep_fn);
                } else if (st->cfg[2] == 0u && !flash_active && scan_wait_ticks < 20u) {
                    scan_wait_ticks++;
                } else {
                    st->scan_req = 0u;
                    st->last_cfg6 = st->cfg[6];
                    scan_wait_ticks = 0u;
                    write_log("es_scan_mech", st->var_denom_x1000, 0u, st->active);
                }
            }
        } else {
            scan_wait_ticks = 0u;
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
        for (uint32_t i = 0u; i < 100u && st->worker_alive; i++) {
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
    st->last_dial_ss_den = 0u;
    st->scan_running = 0u;
    st->up_press_ms = 0u;
    st->av_f100 = 0u;
    st->bokeh_active = 0u;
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
            es_set_var_denom(st, (uint32_t)ss[1] * 1000u, 1);
            return;
        }
    }
    uint32_t seed = (st->var_denom_x1000 < ES_VAR_DENOM_MIN_X1000) ? ES_VAR_DENOM_DEF_X1000 : st->var_denom_x1000;
    es_set_var_denom(st, seed, 1);
}

static void es_apply_var_cfg(volatile struct es_state *st, uint8_t cfg1, int from_cfg) {
    if (cfg1 == 0u) {
        st->var_enabled = 0u;
        st->var_armed = 0u;
        st->skip_first_menu = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
    } else if (cfg1 == 1u) {
        if (!st->var_enabled || st->var_last_cfg1 != 1u) {
            es_seed_var_from_camera(st);
        }
        st->var_enabled = 1u;
        if (from_cfg && st->cfg[4] != 2u) {
            st->var_armed = 1u;
            st->skip_first_menu = 1u;
        } else {
            st->var_armed = 0u;
            st->skip_first_menu = 0u;
        }
    } else if (cfg1 == 2u) {
        /* 180 Auto: apply cached worker FPS decode if present; otherwise stay fail-closed
         * (stock shutter) until the worker reads a valid BKID 0x01071459 code. */
        st->var_armed = 0u;
        st->skip_first_menu = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        if (st->fps_us_q8_180 != 0u) {
            es_set_var_us_q8(st, st->fps_us_q8_180, 1);
            st->var_enabled = 1u;
        } else {
            st->var_enabled = 0u;
        }
    } else {
        uint32_t pu = var_preset_us_q8(cfg1);
        if (pu != 0u) {
            es_set_var_us_q8(st, pu, 1);
        }
        st->var_enabled = 1u;
        st->var_armed = 0u;
        st->skip_first_menu = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
    }
    st->var_last_cfg1 = cfg1;
    st->hyb_fail_count = 0u;

    /* Edge-trigger Auto Scan when row 6 switches into Run 1 Oct (3) or Run +-10% (4). */
    uint8_t c6 = st->cfg[6];
    int run_now = (c6 == 3u || c6 == 4u) ? 1 : 0;
    int was_run = (st->last_cfg6 == 3u || st->last_cfg6 == 4u) ? 1 : 0;
    if (run_now && !was_run) {
        if (!st->var_enabled) {
            es_seed_var_from_camera(st);
            st->var_enabled = 1u;
        }
        st->scan_req = 1u;
        st->var_armed = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
    }
    st->last_cfg6 = c6;
}

static int es_query_lv(const volatile struct es_state *st) {
    if (es_valid_va(st->bus_api_va)) {
        es_bus_api_t *bus = (es_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == MLV2_BUS_API_MAGIC && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
            return bus->query_live_view() != 0;
        }
    }
    return 1;
}

static uint32_t es_capture_owned(const volatile struct es_state *st) {
    if (es_valid_va(st->bus_api_va)) {
        es_bus_api_t *bus = (es_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == MLV2_BUS_API_MAGIC && bus->version >= 3u && bus->capture_get_owner) {
            return bus->capture_get_owner() != 0u;
        }
    }
    return 0u;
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
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        if (st->scan_running) st->scan_req = 0u;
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
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        if (st->scan_running) st->scan_req = 0u;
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
    if (st->swallow_down_rel && event_id == ES_KEY_DOWN_REL) {
        st->swallow_down_rel = 0u;
        return MLV2_EVT_SWALLOW;
    }

    if (!st->var_armed) {
        /* While Auto Scan is running, CENTER/MENU/PLAYBACK cancel immediately */
        if (st->scan_running) {
            if (event_id == ES_KEY_ENTER_PRESS) {
                st->scan_req = 0u;
                st->swallow_enter_rel = 1u;
                return MLV2_EVT_SWALLOW;
            }
            if (event_id == ES_KEY_MENU_EVENT || event_id == ES_KEY_PLAYBACK || event_id == ES_KEY_FN_PRESS) {
                st->scan_req = 0u;
                st->down_press_ms = 0u;
                st->up_press_ms = 0u;
                return MLV2_EVT_PASS;
            }
        }
        /* Unconditionally clear hold timers on REL or MENU/PLAYBACK/Fn. */
        if (event_id == ES_KEY_MENU_EVENT || event_id == ES_KEY_PLAYBACK || event_id == ES_KEY_FN_PRESS) {
            st->down_press_ms = 0u;
            st->up_press_ms = 0u;
            return MLV2_EVT_PASS;
        }
        /* When cfg[4] == 0 (Menu+Dpad): Hold DOWN (0.6s) arms Live Tune, Hold UP (0.6s) runs Auto Scan */
        if (event_id == ES_KEY_DOWN_REL) {
            uint32_t dp = st->down_press_ms;
            st->down_press_ms = 0u;
            if (st->cfg[4] == 0u && es_query_lv(st) && !st->s1_held && !st->scan_running &&
                dp != 0u && (es_now_ms() - dp) >= ES_DOWN_HOLD_MS) {
                es_arm_live_tune(st, 0);
                return MLV2_EVT_SWALLOW;
            }
            return MLV2_EVT_PASS;
        }
        if (event_id == ES_KEY_UP_REL) {
            uint32_t up = st->up_press_ms;
            st->up_press_ms = 0u;
            if (st->cfg[4] == 0u && st->cfg[6] != 0u && es_query_lv(st) && !st->s1_held && !st->scan_running &&
                up != 0u && (es_now_ms() - up) >= ES_UP_HOLD_MS) {
                es_trigger_auto_scan(st);
                return MLV2_EVT_SWALLOW;
            }
            return MLV2_EVT_PASS;
        }
        if (st->cfg[4] == 0u && es_query_lv(st) && !st->s1_held && !st->scan_running) {
            if (event_id == ES_KEY_DOWN_PRESS) {
                if (st->down_press_ms == 0u) {
                    st->down_press_ms = es_now_ms();
                } else if ((es_now_ms() - st->down_press_ms) >= ES_DOWN_HOLD_MS) {
                    es_arm_live_tune(st, 1);
                    return MLV2_EVT_SWALLOW;
                }
            } else if (event_id == ES_KEY_UP_PRESS) {
                if (st->up_press_ms == 0u) {
                    st->up_press_ms = es_now_ms();
                } else if (st->cfg[6] != 0u && (es_now_ms() - st->up_press_ms) >= ES_UP_HOLD_MS) {
                    es_trigger_auto_scan(st);
                    return MLV2_EVT_SWALLOW;
                }
            }
        }
        if (event_id == ES_KEY_DIAL_CW || event_id == ES_KEY_DIAL_CCW ||
            event_id == ES_KEY_WHEEL_CW || event_id == ES_KEY_WHEEL_CCW) {
            st->dial_pulse_ms = es_now_ms();
        }
        return MLV2_EVT_PASS;
    }

    /* Variable Shutter Live Tune is armed */
    if (event_id == ES_KEY_MENU_EVENT) {
        if (st->skip_first_menu) {
            st->skip_first_menu = 0u;
            return MLV2_EVT_PASS;
        }
        st->var_armed = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        st->hud_dirty = 1u;
        return MLV2_EVT_PASS;
    }
    if (event_id == ES_KEY_PLAYBACK || event_id == ES_KEY_FN_PRESS) {
        st->var_armed = 0u;
        st->skip_first_menu = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        st->hud_dirty = 1u;
        return MLV2_EVT_PASS;
    }
    if (!es_query_lv(st)) {
        /* While exiting MENU -> Mods with skip_first_menu still set, stay armed. */
        if (st->skip_first_menu) {
            return MLV2_EVT_PASS;
        }
        st->var_armed = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        st->hud_dirty = 1u;
        return MLV2_EVT_PASS;
    }
    st->skip_first_menu = 0u;

    if (event_id == ES_KEY_ENTER_PRESS) {
        st->var_armed = 0u;
        st->down_press_ms = 0u;
        st->up_press_ms = 0u;
        st->swallow_enter_rel = 1u;
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }

    if (event_id == ES_KEY_RIGHT_PRESS || event_id == ES_KEY_DIAL_CW || event_id == ES_KEY_WHEEL_CW) {
        st->scan_slow_until_ms = 0u;
        es_step_var(st, 1);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_LEFT_PRESS || event_id == ES_KEY_DIAL_CCW || event_id == ES_KEY_WHEEL_CCW) {
        st->scan_slow_until_ms = 0u;
        es_step_var(st, -1);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_UP_PRESS) {
        uint32_t now_ms = es_now_ms();
        if (st->up_press_ms == 0u) {
            st->up_press_ms = now_ms;
        } else if (st->cfg[6] != 0u && (now_ms - st->up_press_ms) >= ES_UP_HOLD_MS) {
            es_trigger_auto_scan(st);
        }
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_UP_REL) {
        if (st->up_press_ms != 0u) {
            uint32_t now_ms = es_now_ms();
            if (st->cfg[6] != 0u && (now_ms - st->up_press_ms) >= ES_UP_HOLD_MS) {
                es_trigger_auto_scan(st);
            } else {
                es_set_var_us_q8(st, es_harmonic_us_q8(st->var_us_q8_lo, 1, st->cfg[0]), 1);
                (void)es_commit_cave_params(st);
                st->up_press_ms = 0u;
                es_render_hud_all(st);
            }
        }
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_DOWN_PRESS) {
        /* Swallow key-repeat DOWN presses immediately after Hold-DOWN auto-arm. */
        if (st->swallow_down_rel) {
            return MLV2_EVT_SWALLOW;
        }
        es_set_var_us_q8(st, es_harmonic_us_q8(st->var_us_q8_lo, 0, st->cfg[0]), 1);
        (void)es_commit_cave_params(st);
        es_render_hud_all(st);
        return MLV2_EVT_SWALLOW;
    }
    if (event_id == ES_KEY_RIGHT_REL || event_id == ES_KEY_LEFT_REL ||
        event_id == ES_KEY_DOWN_REL) {
        return MLV2_EVT_SWALLOW;
    }

    return MLV2_EVT_PASS;
}

static uint32_t do_restore_with_devmem(volatile struct es_state *st) {
    long fd = es_open_devmem(1);
    if (fd < 0) return ES_ERR_DEVMEM;
    uint32_t err = es_restore_mem(fd);
    sc3(6 /* close */, fd, 0, 0);
    st->last_err = err;
    if (err == ES_ERR_NONE) {
        st->active = 0u;
        st->hyb_fail_count = 0u;
    }
    return err;
}

__attribute__((visibility("default")))
int es_on(void) {
    volatile struct es_state *st = ST;
    st->magic = ES_STATE_MAGIC;
    uint32_t tv = tv_for_cfg(st->cfg[0]);
    st->tv_max = tv;

    long fd = es_open_devmem(1);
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
        int h = bus->ev_subscribe(ES_BUS_OWNER, -20, es_bus_ev_cb, (void *)0);
        if (h > 0) st->bus_ev_handle = h;
    }
    if (bus && st->bus_render_handle <= 0 && (bus->caps & MLV2_BUS_CAP_RENDER) && bus->render_subscribe) {
        int rh = bus->render_subscribe(ES_BUS_OWNER, MLV2_RENDER_BEFORE, 10, es_bus_render_cb, (void *)0);
        if (rh > 0) st->bus_render_handle = rh;
    }
    if (bus && st->bus_ppf_handle <= 0 && (bus->caps & MLV2_BUS_CAP_PPF) && bus->ppf_subscribe) {
        int ph = bus->ppf_subscribe(ES_BUS_OWNER, 10, es_bus_ppf_cb, (void *)0);
        if (ph > 0) st->bus_ppf_handle = ph;
    }
    if (bus && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
        (void)bus->query_live_view();
    }

    /* Do not fire Auto Scan merely from stale persisted cfg[6]==1 on mod enable. */
    st->last_cfg6 = st->cfg[6];
    es_apply_var_cfg(st, st->cfg[1], 0);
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

    if (st->scan_running) {
        st->scan_req = 0u;
        for (uint32_t i = 0u; i < 50u && st->scan_running; i++) {
            sleep_10ms();
        }
    }

    es_apply_var_cfg(st, st->cfg[1], 1);
    if (st->var_enabled) {
        uint32_t cu = es_clamp_us_q8(st->var_us_q8_lo, st->cfg[0]);
        if (cu != st->var_us_q8_lo) {
            es_set_var_us_q8(st, cu, 0);
        }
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
    st->scan_req = 0u;
    st->scan_slow_until_ms = 0u;
    st->scan_result_until_ms = 0u;
    st->scan_result_kind = 0u;
    st->scan_progress = 0u;
    st->down_press_ms = 0u;
    st->up_press_ms = 0u;
    st->swallow_enter_rel = 0u;
    st->swallow_down_rel = 0u;
    st->skip_first_menu = 0u;
    st->bokeh_active = 0u;
    st->av_f100 = 0u;
    es_stop_worker(st);
    if (st->bus_ev_handle > 0 || st->bus_render_handle > 0 || st->bus_ppf_handle > 0) {
        es_bus_api_t *bus = es_discover_runtime(st);
        if (bus && bus->cleanup_owner) {
            bus->cleanup_owner(ES_BUS_OWNER);
        } else if (bus) {
            if (st->bus_ev_handle > 0 && bus->ev_unsubscribe) bus->ev_unsubscribe(st->bus_ev_handle);
            if (st->bus_render_handle > 0 && bus->render_unsubscribe) bus->render_unsubscribe(st->bus_render_handle);
            if (st->bus_ppf_handle > 0 && bus->ppf_unsubscribe) bus->ppf_unsubscribe(st->bus_ppf_handle);
        }
        st->bus_ev_handle = 0;
        st->bus_render_handle = 0;
        st->bus_ppf_handle = 0;
    }
    es_render_hud_all(st);
    uint32_t err = do_restore_with_devmem(st);
    st->off_count++;
    write_log("es_off", st->tv_max, err, st->active);
    return (err == ES_ERR_NONE) ? 0 : -1;
}
