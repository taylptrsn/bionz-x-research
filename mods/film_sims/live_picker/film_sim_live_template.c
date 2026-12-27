/* Live Picker SMOD v2 template: Live-View Film Simulation cycler for ILCE-6400 and ILCE-6100.
 * Author: Taylor Peterson (taylptrsn)
 *
 * Same behaviour as film_sim_live.c, but the body's physical addresses, the look names and every
 * table live in one `struct live_payload` in `.rodata.live_payload`. The host packer
 * (`bionz-preset::smod_v2::emit_live_smod_v2`) clones the compiled `.mod` skeleton and writes the
 * payload, so the portable app emits `FilmSimulations.mod` with no compiler involved.
 *
 * Activated from MENU -> Mods -> FilmSimulations:
 * - hooks `event_push`, closes MENU and stays armed in Live View;
 * - Left/Up and Right/Down cycle Stock + up to 20 looks live in ISP RAM
 *   (EC, FC, A0, A1, B2, RefAdr[0] 3D LUT and CC_TUNING_PA);
 * - draws a compact translucent pill banner on OSD_A and OSD_B;
 * - Center (ENTER) locks the chosen look and disarms key capture;
 * - MENU and the power lever disarm; the lever also restores Stock (Off) before the guest's own
 *   shutdown handling runs (E9256);
 * - Playback disarms and clears the banner without restoring Stock (the look persists across
 *   playback) and re-arms with the look re-applied on the shooting return (E9276).
 *
 * The payload is read through `const volatile` pointers: it is `const`, so without the qualifier GCC
 * folds this template's zero initializer and every address becomes 0.
 */
#include <stdint.h>
#include "film_sim_live_payload.h"
#include "../liro_cc/bionz_cc_install.h"
#include "../liro_cc/bionz_cc_blob.h"

/* Freestanding helpers needed by GCC 13 (-Os / libgcc _dvmd_lnx.o). */
void *memset(void *dst, int c, unsigned int n) {
    unsigned char *p = (unsigned char *)dst;
    while (n--) *p++ = (unsigned char)c;
    return dst;
}
int raise(int sig) {
    (void)sig;
    return 0;
}
#include "../include/fuji_recipe_state.h"

/* This file carries two containers built from the same shared source:
 *   - the photo Live Picker (`film_sim_live_payload.h` + `bionz-preset`'s payload rewriter),
 *     packed as `FilmSimulations.mod`;
 *   - the movie movie-CC container (`movie_payload_generated.h`, emitted by
 *     `bionz-cli pack --mode movie`), packed as `MovieFilmSims.mod` with a hook record on the
 *     av-cam CC dispatcher (BM-3.5).
 * A `-DLIVE_MOVIE` build compiles only the branch at the end of this file; the photo build ignores
 * it, so the committed photo skeleton stays byte-for-byte reproducible. */
#ifndef LIVE_MOVIE

#define LIVE_MAGIC 0x46534c31u /* "FSL1" */

#define KEY_ENTER_PRESS 0x15010052u
#define KEY_ENTER_REL   0x15010051u
#define KEY_UP_PRESS    0x15010062u
#define KEY_UP_REL      0x15010061u
#define KEY_DOWN_PRESS  0x15010072u
#define KEY_DOWN_REL    0x15010071u
#define KEY_RIGHT_PRESS 0x15010082u
#define KEY_RIGHT_REL   0x15010081u
#define KEY_LEFT_PRESS  0x15010092u
#define KEY_LEFT_REL    0x15010091u
#define KEY_MENU_EVENT  0x15010102u
/* E9256: in the E0785 media boot the power lever pushed 0x15010012, the only `EventManager::push`
 * id exclusive to the lever window across 2,525 pushes; no release id followed it (the lever
 * latches). */
#define KEY_POWER_OFF   0x15010012u
/* E9276: the front Playback key pushed 0x150100E2 (press) / 0x150100E1 (release) in all 12
 * transition windows of 3 media boots, and the shooting return pushed 0x150702A2, the only
 * app-level (`0x15xxxxxx`) id exclusive to the exit window. Playback entry must keep the look
 * applied, so it disarms without a stock restore; the return re-applies the look. The Mode Dial
 * has no emulator input surface (E9276), so no id exists for it. */
#define KEY_PLAYBACK        0x150100D2u
#define KEY_PLAYBACK_REL    0x150100D1u
#define KEY_PLAYBACK_RETURN 0x150702A2u
#define KEY_S1_PRESS        0x15010022u
#define KEY_S2_PRESS        0x15010032u

/* Stock PC Remote (054C:0D2B) EventManager::push ids (verified identical in a7c_203 and
 * a7m3_404 viewUnified2.so, matching a6400 CtrlCode2InputKey 0xD2C9/0xD2CD-0xD2D0/0xD2D9):
 * opt-in 3-knock lockstep protocol with zero effect unless armed. */
#define KEY_REMOTE_FEL_PRESS   0x15080042u /* PTP 0x9207 0xD2C9 */
#define KEY_REMOTE_FEL_REL     0x15080041u
#define KEY_REMOTE_UP_PRESS    0x150801A2u /* PTP 0x9207 0xD2CD */
#define KEY_REMOTE_UP_REL      0x150801A1u
#define KEY_REMOTE_DOWN_PRESS  0x150801B2u /* PTP 0x9207 0xD2CE */
#define KEY_REMOTE_DOWN_REL    0x150801B1u
#define KEY_REMOTE_LEFT_PRESS  0x150801C2u /* PTP 0x9207 0xD2CF */
#define KEY_REMOTE_LEFT_REL    0x150801C1u
#define KEY_REMOTE_RIGHT_PRESS 0x150801D2u /* PTP 0x9207 0xD2D0 */
#define KEY_REMOTE_RIGHT_REL   0x150801D1u
#define KEY_REMOTE_AWBL_PRESS       0x15080202u /* PTP 0x9207 0xD2D9 */
#define KEY_REMOTE_AWBL_REL         0x15080201u
#define KEY_REMOTE_FOCUS_NEAR_PRESS 0x15080252u /* PTP 0x9207 0xD2D7 (popup-free knock/reset) */
#define KEY_REMOTE_FOCUS_NEAR_REL   0x15080251u
#define KEY_REMOTE_FOCUS_FAR_PRESS  0x15080262u /* PTP 0x9207 0xD2D8 (popup-free step +1) */
#define KEY_REMOTE_FOCUS_FAR_REL    0x15080261u
#define REMOTE_KNOCK_WIN_MS    2000u
#define REMOTE_IDLE_MAX_MS     60000u
#define KEY_HOLD_ARM_MS        550u   /* long-press CENTER to open ribbon without touch */
#define KEY_IDLE_LOCK_MS       8000u  /* auto-lock & collapse key-armed ribbon when idle */

#define LIVE_TOUCH_CB_PATH  "/tmp_bt/mods/.live_touch_cb"
#define LIVE_TOUCH_MAGIC    0x4C565443u /* "LVTC" */

/* Mod Loader v2 MlBusApi ("BUS1") ABI mirror (must match tools/native_camera/mlv2/mlv2.h). */
#define MLV2_SHIM_MAGIC     0x4853324du /* "M2SH" */
#define MLV2_BUS_API_MAGIC  0x31535542u /* "BUS1" */
#define MLV2_BUS_CAP_EV     (1u << 0)
#define MLV2_BUS_CAP_RENDER (1u << 1)
#define MLV2_BUS_CAP_PPF    (1u << 2)
#define MLV2_BUS_CAP_TOUCH  (1u << 3)
#define MLV2_BUS_CAP_VIEW   (1u << 4)
#define MLV2_BUS_CAP_UXC    (1u << 5)
#define MLV2_EVT_PASS       0
#define MLV2_EVT_SWALLOW    1
#define MLV2_RENDER_BEFORE  0u
#define MLV2_SHIM_SLOT_OFF  0x2800u

/* Phase 3B Hybrid Native .uxc HUD Badge constants (E9905 + mods/film_sims/uxc/filmsim_hud_patch.json). */

typedef int      (*fs_bus_ev_cb_t)(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user);
typedef void     (*fs_bus_render_cb_t)(void *cmd, const void *records, int count, uint32_t phase, void *user);
typedef void     (*fs_bus_ppf_cb_t)(void *job, void *user);
typedef uint32_t (*fs_bus_touch_cb_t)(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry, void *user);
typedef int      (*fs_bus_uxc_cb_t)(const char *uxc_name, void *buf, uint32_t *size_inout, void *user);

typedef struct fs_oril_info {
    uint8_t  valid;
    uint8_t  pad[3];
    uint32_t oril_b8;
    uint32_t oril_bc;
    uint32_t oril_aux48;
} fs_oril_info_t;

typedef struct fs_shim_state {
    uint32_t magic;
    uint32_t core_fnv;
    uint32_t core_base;
    uint32_t core_loads;
    void    *ctx;
    void    *before_set_root;
    void    *after_refresh;
    void    *before_enter;
    uint32_t layout_magic;
    uint32_t view_bias;
    uint32_t testcmd_bias;
    uint32_t ui_api_magic;
    void    *ui_api;
    uint32_t bus_api_magic;
    void    *bus_api;
} fs_shim_state_t;

typedef struct fs_bus_api {
    uint32_t magic;
    uint32_t version;
    uint32_t caps;
    uint32_t reserved0;
    int      (*ev_subscribe)(uint32_t owner, int8_t prio, fs_bus_ev_cb_t cb, void *user);
    int      (*ev_unsubscribe)(int handle);
    int      (*push_event)(uint32_t event_id, uint8_t type, uint8_t flag);
    int      (*render_subscribe)(uint32_t owner, uint8_t phase, int8_t prio, fs_bus_render_cb_t cb, void *user);
    int      (*render_unsubscribe)(int handle);
    int      (*ppf_subscribe)(uint32_t owner, int8_t prio, fs_bus_ppf_cb_t cb, void *user);
    int      (*ppf_unsubscribe)(int handle);
    int      (*touch_subscribe)(uint32_t owner, int8_t prio, fs_bus_touch_cb_t cb, void *user);
    int      (*touch_unsubscribe)(int handle);
    uint32_t (*touch_dispatch)(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry);
    int      (*get_oril_info)(fs_oril_info_t *out);
    int      (*query_live_view)(void);
    void    *(*get_widget)(uint32_t group_id, uint32_t layout_id, uint32_t widget_id, uint32_t *err_out);
    int      (*set_label_text)(void *label, const char *text);
    int      (*set_widget_mode)(void *widget, int mode);
    int      (*uxc_register_override)(uint32_t owner, const char *uxc_name, fs_bus_uxc_cb_t cb, void *user);
    int      (*uxc_unregister_override)(int handle);
    uint32_t (*cleanup_owner)(uint32_t owner);
} fs_bus_api_t;
_Static_assert(__builtin_offsetof(fs_shim_state_t, bus_api_magic) == 0x34u, "ShimState.bus_api_magic ABI");
_Static_assert(__builtin_offsetof(fs_shim_state_t, bus_api) == 0x38u, "ShimState.bus_api ABI");
_Static_assert(__builtin_offsetof(fs_bus_api_t, cleanup_owner) == 0x54u, "MlBusApi ABI");

/* `armed` carries two meanings in one u32:
 *   LIVE_ARMED (1)                = key capture & ribbon visible;
 *   LIVE_DISARMED_BY_PLAYBACK (2) = disarmed by Playback, waiting for KEY_PLAYBACK_RETURN. */
#define LIVE_ARMED 1u
#define LIVE_DISARMED_BY_PLAYBACK 2u

#define LIVE_PIPE_STD      0u
#define LIVE_PIPE_PP8      1u
#define LIVE_PIPE_OTHER_PP 2u

#define LIVE_PIPE_OVR_AUTO 0u
#define LIVE_PIPE_OVR_STD  1u
#define LIVE_PIPE_OVR_PP8  2u

#define PP_GAMMA_SLOG3       12u
#define PP_COLOR_SGAMUT3CINE 11u
#define CC_MODE_A0           0u
#define CC_MODE_A1           1u
#define CC_MODE_A4           4u
#define CC_MODE_B2           17u
#define CC_MODE_SGAMUT3CINE  23u

#define OSD_W 640u
#define OSD_H 480u
/* Measured HUD-free Live View zone (x=68..568, y=188..286): clears left AF/Drive column
 * (x=0..63), right Metering/WB/DRO/Style column (x=576..639), Movie CH1/CH2 audio meters
 * (x=76..312, y=292..340), REC timer (y=350..418), bottom dials/exposure strip (y=382..479),
 * and top shooting status bar (y=0..84). */
#define RIBBON_X 68u
#define RIBBON_Y 188u
#define RIBBON_W 500u
#define RIBBON_H 98u
/* Bottom-left persistent button (x=6, y=434, h=38):
 *   - Before a look is selected (idx == 0): wider high-contrast forefront button (w=128,
 *     x=6..134) so users immediately spot "[FS] FILM SIM" / "[P8] S-LOG3".
 *   - After a look is selected (idx > 0): contracts to a compact pill (w=68, x=6..74) showing
 *     "<num> <3-letter code>" (e.g. "3 CCH", "6 ETE"), completely uncovering Stills shutter speed
 *     (x=78+) and sitting well below Movie CH1/CH2 (y=292..340) and REC 0:01 (y=350..424). */
#define BADGE_X         6u
#define BADGE_Y         434u
#define BADGE_FULL_W    128u
#define BADGE_COMPACT_W 68u
#define BADGE_H         38u
#define LIVE_INTRO_FRAMES 20u

/* Every /dev/mem write goes through one 4 KiB mapping. The addresses the payload carries are the
 * LIRO/ISP RAM image the bundled `av-cam.bin` maps at PA 0x035C6000, so a write outside
 * [0x035C6000, 0x05000000) can only be an unset or mis-packed address: physical page 0 and
 * device/SRAM pages abort, and Sony's exception monitor turns that abort into a warm reboot
 * (E0647). Refuse instead. */
#define PA_MIN 0x035C6000u
#define PA_MAX 0x05000000u
#define ORIL_BASE 0x035C6000u
#define ORIL_OFF_B8 0xB8u
#define ORIL_OFF_BC 0xBCu

static int pa_in_range(uint32_t pa) {
    return pa >= PA_MIN && pa < PA_MAX;
}

struct live_state {
    uint32_t magic;
    char status[16];
    uint32_t armed;
    uint32_t skip_first_menu;
    uint32_t swallow_enter_rel;
    uint32_t idx;
    uint32_t osd_a;
    uint32_t osd_b;
    /* BM-7.3: the CC_TUNING word exactly as it read on the first arm, restored verbatim on
     * Stock (Off) instead of a hardcoded 0xFFFF bypass. Captured once: a re-arm with a look
     * still applied would otherwise save the look's own CC word as "stock". These two fields
     * end the struct at 48 bytes, the size the loader reserves (`--bss 48`). */
    uint16_t cc_stock;
    uint16_t cc_stock_valid;
    /* LVT1 multi-target index written by MLV2 TGT1 into __smod_bss + 48 before on() runs. */
    uint32_t target_idx;
    uint8_t bank_idx;
    uint8_t lock;
    uint8_t grain_override;     /* 0 = recipe default, 1..5 = Off..Strong Large */
    uint8_t hal_override;       /* 0 = recipe default, 1..4 = Off/35mm/NoRemjet/16mm */
    uint8_t peek_stock;         /* 1 = Hold-to-Compare Stock (Off) preview active */
    uint8_t touch_cb_registered;
    uint8_t menu_hidden;        /* 1 while Sony MENU is open */
    uint8_t pre_playback_armed; /* 1 if ribbon was open before Playback */
    uint32_t idle_ticks;
    uint8_t osd_dirty;          /* bit 0 = osd_a, bit 1 = osd_b */
    uint8_t render_hook_seen;   /* 1 once live_render_hook has run */
    uint16_t log_count;
    uint8_t active_pipe;        /* LIVE_PIPE_STD / LIVE_PIPE_PP8 / LIVE_PIPE_OTHER_PP */
    uint8_t dirty_std;          /* 1 if Standard tables were modified */
    uint8_t dirty_pp8;          /* 1 if PP8 tables were modified */
    uint8_t movie_cc_stock_valid;
    uint8_t movie_cc_stock_b0;
    uint8_t movie_cc_stock_b2;
    uint8_t std_idx;            /* remembered look slot for PP Off */
    uint8_t pp8_idx;            /* remembered look slot for PP8 S-Log3 */
    uint32_t pipe_poll_div;     /* frame divider for ~1 Hz pipeline poll */
    uint32_t last_render_pa;    /* non-matching record PA observed in live_render_hook */
    uint8_t pipe_override;      /* 0 = Auto (live PP read), 1 = Force STD, 2 = Force PP8 */
    uint8_t remote_ctrl;        /* PC Remote lockstep: 0 = off (stock pass-through), 1 = armed */
    uint8_t remote_knock_cnt;   /* consecutive knock presses within REMOTE_KNOCK_WIN_MS */
    uint8_t worker_running;     /* 1 while test_worker_fn thread is active */
    uint32_t remote_knock_ms;   /* CLOCK_MONOTONIC ms of last knock / remote command */
    uint32_t test_stack_va;     /* cached 4 KiB mmap stack for test_worker_fn */
};
_Static_assert(sizeof(struct live_state) == 96, "live_state header stays 96 bytes");

#define LIVE_MAX_VIEW_IDS 16u
#define LIVE_MAX_BLOCK_IDS 24u
#define LIVE_MAX_DYN_OSD 4u

struct live_ext {
    uint32_t dyn_osd_pa[LIVE_MAX_DYN_OSD];
    uint32_t dyn_osd_va[LIVE_MAX_DYN_OSD];
    uint8_t  view_ids_ready;
    uint8_t  n_live_views;
    uint8_t  n_block_views;
    uint8_t  n_block_core;     /* count of MENU/PB block views before non-menu overlay/USB entries */
    int32_t  live_view_ids[LIVE_MAX_VIEW_IDS];
    int32_t  block_view_ids[LIVE_MAX_BLOCK_IDS];
    uint32_t ppf_painted_pa;
    uint32_t ppf_last_src_pa;
    uint16_t intro_frames;
    uint8_t  intro_shrunk;
    uint8_t  tiled_drawn_mask; /* bit0=badge, bit1=wide_tail, bit2=ribbon, bit3=std_chips */
    uint8_t  dyn_osd_need_map;
    uint8_t  ppf_logged_mask;  /* bit0=stills ppf_hit, bit1=dyn ppf_hit, bit2=lcc_failed, bit3=vm_blk */
    uint8_t  ppf_hook_seen;
    uint8_t  movie_lut_flip;   /* toggles 0x00 <-> 0x80 so Create3DLUT repacks RefAdr[0] on every switch */
    uint32_t verify_due_ms;    /* F6: CLOCK_MONOTONIC ms deadline (0 = none) */
    uint32_t test_due_ms;      /* F1: next poll_ms (idle) or step_ms (active) */
    uint16_t test_period_ms;   /* F1: dwell ms per look step (default 3000) */
    uint8_t  test_flags;       /* F1/F6: low nibble=test_active, high nibble=verify_retries */
    uint8_t  test_step_idx;    /* F1: current slot index in test sweep */
    /* MlBusApi ("BUS1") session handles and Phase 3B hybrid native .uxc HUD badge state. */
    uint32_t bus_api_va;
    int32_t  ev_hdl;
    int32_t  render_hdl;
    int32_t  ppf_hdl;
    int32_t  touch_hdl;
    uint8_t  bus_subscribed;
    /* Non-touch modal picker state (long-press CENTER arm, MENU cancel/revert, idle auto-lock). */
    uint8_t  enter_hold_fired;
    uint8_t  armed_by_key;
    uint8_t  pre_arm_idx;
    uint32_t enter_down_ms;
    uint32_t last_nav_ms;
    uint8_t  bus_pad[12];
};
_Static_assert(sizeof(struct live_state) + sizeof(struct live_ext) <= 384, "state + ext fits 384-byte bss");

extern volatile uint32_t live_p_view_mgr_slot __attribute__((visibility("hidden")));
extern volatile uint32_t live_id_gen_get_slot __attribute__((visibility("hidden")));
extern volatile uint32_t live_pa_to_va_slot __attribute__((visibility("hidden")));

static volatile struct live_ext *live_ext_ptr(volatile struct live_state *s) {
    return (volatile struct live_ext *)((volatile uint8_t *)s + sizeof(struct live_state));
}

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wmissing-field-initializers"
__attribute__((section(".rodata.live_payload"), used, aligned(4)))
static const struct live_payload live_payload = { LIVE_PAYLOAD_MAGIC };
#pragma GCC diagnostic pop

#define LP ((const volatile struct live_payload *)&live_payload)

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));

static volatile struct live_state *live_state_ptr(void) {
    uint32_t off = LP->bss_rel_off;
    if (off != 0u && (off & 3u) == 0u &&
        off >= (uint32_t)sizeof(struct live_payload) && off <= 1024u * 1024u) {
        return (volatile struct live_state *)((const volatile uint8_t *)LP + off);
    }
    return (volatile struct live_state *)__smod_bss;
}
#define LIVE_STATE (live_state_ptr())

static void live_lock(volatile struct live_state *s) {
    while (__atomic_exchange_n(&s->lock, 1u, __ATOMIC_ACQ_REL) != 0u) {
        /* Yield CPU (ARM EABI SYS_sched_yield = 158) to prevent RT priority-inversion livelock
         * when a higher-priority event thread contends while /dev/mem or OSD writes run. */
        register long r7 __asm__("r7") = 158;
        __asm__ volatile("svc #0" : : "r"(r7) : "r0", "memory");
    }
}

static int live_trylock(volatile struct live_state *s) {
    return __atomic_exchange_n(&s->lock, 1u, __ATOMIC_ACQ_REL) == 0u;
}

static void live_unlock(volatile struct live_state *s) {
    __atomic_store_n(&s->lock, 0u, __ATOMIC_RELEASE);
}

enum live_nav_key {
    LK_NONE = 0,
    LK_ENTER_PRESS,
    LK_ENTER_REL,
    LK_UP_PRESS,
    LK_UP_REL,
    LK_DOWN_PRESS,
    LK_DOWN_REL,
    LK_RIGHT_PRESS,
    LK_RIGHT_REL,
    LK_LEFT_PRESS,
    LK_LEFT_REL,
    LK_MENU_EVENT,
};

static uint32_t active_oril_b8(const volatile struct live_state *s) {
    if (LP->tgt_magic == LIVE_TARGETS_MAGIC && LP->n_targets > 0u && LP->n_targets <= LIVE_MAX_TARGETS && s->target_idx < LP->n_targets) {
        return LP->targets[s->target_idx].oril_b8;
    }
    return LP->oril_b8;
}

static enum live_nav_key classify_nav_key(uint32_t oril_b8, uint32_t id) {
    if (oril_b8 == 0x64696C80u) { /* ILCE-7M3 FW 4.04 */
        switch (id) {
            case 0x15010062u: return LK_ENTER_PRESS;
            case 0x15010061u: return LK_ENTER_REL;
            case 0x15010072u: return LK_UP_PRESS;
            case 0x15010071u: return LK_UP_REL;
            case 0x15010082u: return LK_DOWN_PRESS;
            case 0x15010081u: return LK_DOWN_REL;
            case 0x15010092u: return LK_RIGHT_PRESS;
            case 0x15010091u: return LK_RIGHT_REL;
            case 0x150100a2u: return LK_LEFT_PRESS;
            case 0x150100a1u: return LK_LEFT_REL;
            case 0x15010112u: return LK_MENU_EVENT;
            default: return LK_NONE;
        }
    }
    if (oril_b8 == 0x64588400u) { /* ILCE-7C FW 2.03 */
        switch (id) {
            case 0x15010042u: return LK_ENTER_PRESS;
            case 0x15010041u: return LK_ENTER_REL;
            case 0x15010052u: return LK_UP_PRESS;
            case 0x15010051u: return LK_UP_REL;
            case 0x15010062u: return LK_DOWN_PRESS;
            case 0x15010061u: return LK_DOWN_REL;
            case 0x15010072u: return LK_RIGHT_PRESS;
            case 0x15010071u: return LK_RIGHT_REL;
            case 0x15010082u: return LK_LEFT_PRESS;
            case 0x15010081u: return LK_LEFT_REL;
            case 0x150100f2u: return LK_MENU_EVENT;
            default: return LK_NONE;
        }
    }
    switch (id) {
        case KEY_ENTER_PRESS: return LK_ENTER_PRESS;
        case KEY_ENTER_REL:   return LK_ENTER_REL;
        case KEY_UP_PRESS:    return LK_UP_PRESS;
        case KEY_UP_REL:      return LK_UP_REL;
        case KEY_DOWN_PRESS:  return LK_DOWN_PRESS;
        case KEY_DOWN_REL:    return LK_DOWN_REL;
        case KEY_RIGHT_PRESS: return LK_RIGHT_PRESS;
        case KEY_RIGHT_REL:   return LK_RIGHT_REL;
        case KEY_LEFT_PRESS:  return LK_LEFT_PRESS;
        case KEY_LEFT_REL:    return LK_LEFT_REL;
        case KEY_MENU_EVENT:  return LK_MENU_EVENT;
        default:              return LK_NONE;
    }
}

static int is_remote_ctrl_event(uint32_t id) {
    switch (id) {
        case KEY_REMOTE_FEL_PRESS:
        case KEY_REMOTE_FEL_REL:
        case KEY_REMOTE_UP_PRESS:
        case KEY_REMOTE_UP_REL:
        case KEY_REMOTE_DOWN_PRESS:
        case KEY_REMOTE_DOWN_REL:
        case KEY_REMOTE_LEFT_PRESS:
        case KEY_REMOTE_LEFT_REL:
        case KEY_REMOTE_RIGHT_PRESS:
        case KEY_REMOTE_RIGHT_REL:
        case KEY_REMOTE_AWBL_PRESS:
        case KEY_REMOTE_AWBL_REL:
        case KEY_REMOTE_FOCUS_NEAR_PRESS:
        case KEY_REMOTE_FOCUS_NEAR_REL:
        case KEY_REMOTE_FOCUS_FAR_PRESS:
        case KEY_REMOTE_FOCUS_FAR_REL:
            return 1;
        default:
            return 0;
    }
}

static int is_picker_event(const volatile struct live_state *s, uint32_t id) {
    if (classify_nav_key(active_oril_b8(s), id) != LK_NONE) return 1;
    if (is_remote_ctrl_event(id)) return 1;
    switch (id) {
        case KEY_POWER_OFF:
        case KEY_PLAYBACK:
        case KEY_PLAYBACK_RETURN:
        case KEY_S1_PRESS:
        case KEY_S2_PRESS:
        case 0x15070300u:
        case 0x15070190u:
            return 1;
        default:
            return 0;
    }
}

extern uint32_t live_original_event_push(void *mgr, void *ev, uint32_t notify)
    __attribute__((visibility("hidden")));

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

static uint32_t mono_ms(void); /* defined below; used for log timestamps */

static void log_line(const char *tag, uint32_t v) {
    char buf[48];
    int n = 0;
    uint32_t ms = mono_ms();
    for (int s2 = 28; s2 >= 0; s2 -= 4) {
        unsigned d = (ms >> s2) & 0xfu;
        buf[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
    }
    buf[n++] = ' ';
    const volatile char *t = (const volatile char *)tag;
    while (*t && n < 40) buf[n++] = (char)*t++;
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        unsigned d = (v >> s) & 0xfu;
        buf[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
    }
    buf[n++] = '\n';
    volatile struct live_state *s = LIVE_STATE;
    if (__atomic_load_n(&s->log_count, __ATOMIC_RELAXED) >= 4096u) return;
    if (__atomic_fetch_add(&s->log_count, 1u, __ATOMIC_RELAXED) >= 4096u) return;
    int fd = (int)sc3(5, (long)LP->log_path, 0x441, 0644);
    if (fd >= 0) {
        /* Cross-session size cap (the in-BSS line counter resets at every ON): truncate by
         * real file size, WiFiSync pattern. */
        if (sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */) >= 65536) {
            static const char note[] = "[log] truncated at 64 KiB\n";
            sc3(6, fd, 0, 0);
            fd = (int)sc3(5, (long)LP->log_path, 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
            if (fd >= 0) sc3(4, fd, (long)note, (int)sizeof(note) - 1);
        }
        if (fd >= 0) {
            sc3(4, fd, (long)buf, n);
            sc3(6, fd, 0, 0);
        }
    }
}

static uint32_t parse_hex(const char *p, int *len) {
    uint32_t v = 0;
    int i = 0;
    for (;;) {
        char c = p[i];
        uint32_t d;
        if (c >= '0' && c <= '9') d = (uint32_t)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (uint32_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (uint32_t)(c - 'A' + 10);
        else break;
        v = (v << 4) | d;
        i++;
    }
    *len = i;
    return v;
}

static fs_bus_api_t *live_cached_bus(const volatile struct live_state *s) {
    const volatile struct live_ext *ext =
        (const volatile struct live_ext *)((const volatile uint8_t *)s + sizeof(struct live_state));
    uint32_t va = ext->bus_api_va;
    if (va < 0x00100000u || (va & 3u) != 0u) return (fs_bus_api_t *)0;
    fs_bus_api_t *b = (fs_bus_api_t *)(uintptr_t)va;
    if (b->magic != MLV2_BUS_API_MAGIC || b->version < 1u) return (fs_bus_api_t *)0;
    return b;
}

static int path_ends_with(const char *s, int len, const char *suf) {
    int slen = 0;
    while (suf[slen]) slen++;
    if (len < slen) return 0;
    for (int i = 0; i < slen; i++) {
        if (s[len - slen + i] != suf[i]) return 0;
    }
    return 1;
}

/* Discover MlBusApi* from /proc/self/maps (libtestcmd.so base + 0x2800 -> ShimState** -> bus_api). */
static fs_bus_api_t *live_discover_bus(volatile struct live_ext *ext) {
    if (ext->bus_api_va >= 0x00100000u && (ext->bus_api_va & 3u) == 0u) {
        fs_bus_api_t *cached = (fs_bus_api_t *)(uintptr_t)ext->bus_api_va;
        if (cached->magic == MLV2_BUS_API_MAGIC && cached->version >= 1u) return cached;
    }
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return (fs_bus_api_t *)0;
    char rbuf[512];
    char line[192];
    int llen = 0;
    uint32_t libtestcmd_base = 0u;
    for (;;) {
        int r = (int)sc3(3, fd, (long)rbuf, (long)sizeof(rbuf));
        if (r <= 0) break;
        for (int i = 0; i < r; i++) {
            char ch = rbuf[i];
            if (ch != '\n') {
                if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                continue;
            }
            line[llen] = '\0';
            int cur_len = llen;
            llen = 0;
            if (libtestcmd_base != 0u) continue;
            int n1 = 0, n2 = 0, n3 = 0;
            uint32_t lo = parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            (void)parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            while (line[p] && line[p] != ' ') p++; /* perms */
            while (line[p] == ' ') p++;
            uint32_t pgoff = parse_hex(line + p, &n3);
            if (n3 <= 0 || pgoff != 0u) continue;
            if (path_ends_with(line, cur_len, "/libtestcmd.so")) {
                libtestcmd_base = lo;
            }
        }
    }
    sc3(6, fd, 0, 0);
    if (libtestcmd_base < 0x00100000u || (libtestcmd_base & 3u) != 0u) return (fs_bus_api_t *)0;
    uint32_t shim_va = *(const volatile uint32_t *)(uintptr_t)(libtestcmd_base + MLV2_SHIM_SLOT_OFF);
    if (shim_va < 0x00100000u || (shim_va & 3u) != 0u) return (fs_bus_api_t *)0;
    const volatile fs_shim_state_t *sh = (const volatile fs_shim_state_t *)(uintptr_t)shim_va;
    if (sh->magic != MLV2_SHIM_MAGIC || sh->bus_api_magic != MLV2_BUS_API_MAGIC) return (fs_bus_api_t *)0;
    uint32_t bus_va = (uint32_t)(uintptr_t)sh->bus_api;
    if (bus_va < 0x00100000u || (bus_va & 3u) != 0u) return (fs_bus_api_t *)0;
    fs_bus_api_t *bus = (fs_bus_api_t *)(uintptr_t)bus_va;
    if (bus->magic != MLV2_BUS_API_MAGIC || bus->version < 1u || !bus->ev_subscribe) return (fs_bus_api_t *)0;
    ext->bus_api_va = bus_va;
    return bus;
}

static int is_universal_payload(void) {
    return LP->tgt_magic == LIVE_TARGETS_MAGIC && LP->n_targets > 0u;
}

static const volatile struct live_target_desc *active_target(const volatile struct live_state *s) {
    if (!is_universal_payload()) return 0;
    if (s->target_idx >= LP->n_targets || s->target_idx >= LIVE_MAX_TARGETS) return 0;
    return &LP->targets[s->target_idx];
}

static const volatile struct live_sensor_bank *active_ext_bank(const volatile struct live_state *s) {
    if (!is_universal_payload()) return 0;
    if (s->bank_idx == 0u || s->bank_idx >= LP->n_banks || s->bank_idx >= LIVE_MAX_BANKS) return 0;
    uint32_t off = LP->bank_off[s->bank_idx];
    uint32_t bank_sz = (uint32_t)sizeof(struct live_sensor_bank);
    if (!off || (off & 3u) != 0u || off < (uint32_t)sizeof(struct live_payload)) return 0;
    if (off > 1024u * 1024u - bank_sz) return 0;
    if (LP->bss_rel_off != 0u && off + bank_sz > LP->bss_rel_off) return 0;
    return (const volatile struct live_sensor_bank *)((const volatile uint8_t *)LP + off);
}

static uint32_t active_osd_a_pa(const volatile struct live_state *s) {
    const volatile struct live_target_desc *t = active_target(s);
    return t ? t->osd_a_pa : LP->osd_a_pa;
}

static uint32_t active_osd_b_pa(const volatile struct live_state *s) {
    const volatile struct live_target_desc *t = active_target(s);
    return t ? t->osd_b_pa : LP->osd_b_pa;
}

static uint32_t active_cc_tuning_pa(const volatile struct live_state *s) {
    const volatile struct live_target_desc *t = active_target(s);
    return t ? t->cc_tuning_pa : LP->cc_tuning_pa;
}

static int active_ec_is_u16(const volatile struct live_state *s) {
    if (is_universal_payload()) {
        if (s->target_idx >= LP->n_targets || s->target_idx >= LIVE_MAX_TARGETS) return 0;
        return LP->tgt_ec_is_u16[s->target_idx] != 0u;
    }
    return LP->ec_is_u16 != 0u;
}

static const volatile struct live_movie_target_desc *active_movie_target(
    const volatile struct live_state *s) {
    if (LP->movie_magic != LIVE_MOVIE_MAGIC) return 0;
    if (is_universal_payload()) {
        if (s->target_idx >= LP->n_targets || s->target_idx >= LIVE_MAX_TARGETS) return 0;
        return &LP->movie_targets[s->target_idx];
    }
    return &LP->movie_targets[0];
}

typedef int32_t (*id_gen_fn_t)(const char *);

static void add_view_id(id_gen_fn_t fn, volatile int32_t *arr, volatile uint8_t *cnt,
                        uint32_t cap, const char *name) {
    uint32_t n = *cnt;
    if (n >= cap) return;
    int32_t id = fn(name);
    if (id > 0) {
        arr[n] = id;
        *cnt = (uint8_t)(n + 1u);
    }
}

static void init_view_ids(volatile struct live_state *s) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    if (ext->view_ids_ready) return;
    uint32_t pvm = live_p_view_mgr_slot;
    uint32_t ig = live_id_gen_get_slot;
    if (pvm < 0x00100000u || (pvm & 3u) != 0u || ig < 0x00100000u || (ig & 1u) == 0u) return;
    id_gen_fn_t fn = (id_gen_fn_t)(uintptr_t)ig;
    ext->n_live_views = 0u;
    ext->n_block_views = 0u;
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STLREC");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_AUTO");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_CLASSIC");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_PNTL");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_SCN");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_SMILE_AUTO");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_SMILE_CLASSIC");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/STL_REC_SMILE_SCN");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/MOVIE_REC_PATCH");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/MOV_REC_PATCH");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/MOVIE_EXP_MODE");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/MOTIONVIDEO");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/INTERVALSHOOT");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/PANORAMA_STL");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/CONT_PRIORITY_EXP_MODE");
    add_view_id(fn, ext->live_view_ids, &ext->n_live_views, LIVE_MAX_VIEW_IDS, "view/IRSHOOTING");

    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/GLOBAL_MENU");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/SETTINGMENUX");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/BASE_MENU");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/_KMENU");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/FNMENU");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/QUICK_NAVI");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/SINGLEPB");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/SINGLEPB_4K");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/INDEX_PLAYBACK");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/MOVIEPB");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/ZOOM_PB");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/OPEN_PLAYBACK");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/PANORAMAPB");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/3DPB");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/PLAYING_MEDIA");
    ext->n_block_core = ext->n_block_views;
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/MODE_DIAL_GUIDE");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/DRIVE_MODE");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/CAMERA_AF_MODE");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/COMMON_DEDICATED_SCREEN_BASE");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/EXECUTECONFIRMDLG");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/FOCUSMODE");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/USBAUTO");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/USBMASSSTORAGE");
    add_view_id(fn, ext->block_view_ids, &ext->n_block_views, LIVE_MAX_BLOCK_IDS, "view/USBMTP");
    ext->view_ids_ready = 1u;
}

static int query_live_view_state(volatile struct live_state *s) {
    fs_bus_api_t *bus = live_cached_bus(s);
    if (bus && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
        int blv = bus->query_live_view();
        if (blv >= 0) return blv;
    }
    volatile struct live_ext *ext = live_ext_ptr(s);
    if (!ext->view_ids_ready || ext->n_live_views == 0u) return -1;
    uint32_t pvm = live_p_view_mgr_slot;
    if (pvm < 0x00100000u || (pvm & 3u) != 0u) return -1;
    uint32_t vm = *(const volatile uint32_t *)(uintptr_t)pvm;
    if (vm < 0x00100000u || (vm & 3u) != 0u) return -1;
    int32_t count = *(const volatile int32_t *)(uintptr_t)vm;
    uint32_t slots = *(const volatile uint32_t *)(uintptr_t)(vm + 0x20u);
    if (count <= 0 || count > 64 || slots < 0x00100000u || (slots & 3u) != 0u) return -1;
    /* Topmost category wins: live view counts only when no block (menu/playback/USB-mode) view
     * sits above it in the stack. USB transport views are block views only in that positional
     * sense: during USB-connected Live View (PC Remote) they sit BELOW the live view and must
     * not hide the badge — the p2 regression blocked on their mere presence, and the patched1
     * last-nonnull rule blocked whenever any neutral view sat above the live view. */
    int32_t last_live_idx = -1;
    int32_t last_block_idx = -1;
    uint32_t last_block_b = 0u;
    int32_t last_block_vid = 0;
    int has_any = 0;
    for (int32_t i = 0; i < count; i++) {
        uint32_t slot = slots + (uint32_t)i * 16u;
        uint32_t view_ptr = *(const volatile uint32_t *)(uintptr_t)(slot + 4u);
        if (!view_ptr) continue;
        has_any = 1;
        int32_t vid = *(const volatile int32_t *)(uintptr_t)(slot + 8u);
        for (uint32_t b = 0; b < ext->n_block_views; b++) {
            if (vid == ext->block_view_ids[b]) {
                last_block_idx = i;
                last_block_b = b;
                last_block_vid = vid;
                break;
            }
        }
        for (uint32_t l = 0; l < ext->n_live_views; l++) {
            if (vid == ext->live_view_ids[l]) {
                last_live_idx = i;
                break;
            }
        }
    }
    if (last_live_idx >= 0 && last_live_idx > last_block_idx) return 1;
    if (s->remote_ctrl != 0u && has_any && last_block_idx < 0) return 1;
    /* One-shot diagnostic when a non-menu/non-playback block view overrides an active live view
     * (packed: block_index<<16 | block_slot<<8 | live_slot, plus the raw view ID). */
    if (last_live_idx >= 0 && last_block_idx >= last_live_idx &&
        last_block_b >= (uint32_t)ext->n_block_core &&
        (ext->ppf_logged_mask & 0x08u) == 0u) {
        ext->ppf_logged_mask |= 0x08u;
        log_line("vm_blk", (last_block_b << 16) |
                           (((uint32_t)last_block_idx & 0xffu) << 8) |
                           ((uint32_t)last_live_idx & 0xffu));
        log_line("vm_blk_vid", (uint32_t)last_block_vid);
    }
    return 0;
}

/* Canonical Live-View-only gate: the selection banner and corner pill may ONLY appear or accept
 * touch/key interaction when ViewManager confirms Live View (lv == 1), or on legacy builds without
 * ViewManager hooks (lv < 0) only while not in MENU/Playback (!menu_hidden). */
static int is_live_view_active(volatile struct live_state *s, int check_menu_flag) {
    if (s->armed == LIVE_DISARMED_BY_PLAYBACK) return 0;
    int lv = query_live_view_state(s);
    if (lv == 0) return 0;
    if (check_menu_flag && lv < 0 && s->menu_hidden) return 0;
    return 1;
}

/* msync(MS_ASYNC) probe: returns 0 only when the page is mapped (the Recipe Lab osd_ok pattern,
 * 144 = SYS_msync on ARM EABI). Used by the find_osd_maps fast path below. */
static int osd_map_alive(uint32_t addr) {
    return addr != 0u && sc3(144, (long)(addr & ~0xfffu), 4096, 1 /* MS_ASYNC */) == 0;
}

/* The OSD framebuffers are found by their mapping base (for example 0x23a80000), which the
 * target profile carries, plus any dynamic 640x480 RGBA4444 PA observed in render_hook.
 * Scan into locals and commit at the end so concurrent live_render_hook never observes a
 * transient zero VA mid-scan. */
static void find_osd_maps(volatile struct live_state *s) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint32_t new_a = 0u;
    uint32_t new_b = 0u;
    uint32_t new_d[LIVE_MAX_DYN_OSD] = { 0u, 0u, 0u, 0u };
    uint32_t dyn[LIVE_MAX_DYN_OSD];
    int any_dyn = 0;
    for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
        dyn[k] = ext->dyn_osd_pa[k];
        if (dyn[k] != 0u) any_dyn = 1;
    }
    uint32_t osd_a_pa = active_osd_a_pa(s);
    uint32_t osd_b_pa = active_osd_b_pa(s);
    if (osd_a_pa == 0u && osd_b_pa == 0u && !any_dyn) {
        s->osd_a = 0u;
        s->osd_b = 0u;
        for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) ext->dyn_osd_va[k] = 0u;
        ext->dyn_osd_need_map = 0u;
        return;
    }
    /* Fast path (thread-contention audit 2026-12-08): every caller holds live_lock, and the full
     * scan below used to run on *every* draw (render_all_targets) during armed navigation —
     * the dominant part of the lock hold that stalls MenuTouchFull's input thread behind a
     * preset switch. If the cached VA presence exactly matches the expected plane set (static
     * PAs from the target + dynamic PAs observed by the render hook) and every cached VA still
     * probes mapped, the cache is current and the scan is skipped. Sony unmapping a plane fails
     * the probe and falls through to the scan; the render hook sets dyn_osd_need_map on every
     * PA change it observes, which also forces the scan. Residual window (unchanged from the
     * always-scan behaviour): a plane remapped to a new PA at the *same* VA between this probe
     * and the draw that follows — the scan commits locals the same way, so the window is the
     * same shape, just entered via the probe instead of the scan. */
    if (!ext->dyn_osd_need_map) {
        int cached = ((osd_a_pa == 0u) == (s->osd_a == 0u)) && ((osd_b_pa == 0u) == (s->osd_b == 0u));
        for (uint32_t k = 0u; cached && k < LIVE_MAX_DYN_OSD; k++) {
            if ((dyn[k] == 0u) != (ext->dyn_osd_va[k] == 0u)) cached = 0;
        }
        if (cached) {
            int ok = 1;
            if (s->osd_a && !osd_map_alive(s->osd_a)) ok = 0;
            if (s->osd_b && !osd_map_alive(s->osd_b)) ok = 0;
            for (uint32_t k = 0u; ok && k < LIVE_MAX_DYN_OSD; k++) {
                if (ext->dyn_osd_va[k] && !osd_map_alive(ext->dyn_osd_va[k])) ok = 0;
            }
            if (ok) return;
        }
    }
    /* Never call dmp_allocator_convert_into_logical (live_pa_to_va_slot) on cached dyn_osd_pa:
     * Sony's dmp_allocator.c:388 asserts (e == MA_ErrNone) and aborts im.elf if a cached Video
     * OSD PA was freed during a mode/USB transition. Resolve via /proc/self/maps pgoff only. */
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return;
    char rbuf[512];
    char line[192];
    int llen = 0;
    const uint32_t min_osd_bytes = OSD_W * OSD_H * 2u;
    for (;;) {
        int r = (int)sc3(3, fd, (long)rbuf, (long)sizeof(rbuf));
        if (r <= 0) break;
        for (int i = 0; i < r; i++) {
            char ch = rbuf[i];
            if (ch != '\n') {
                if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                continue;
            }
            line[llen] = '\0';
            llen = 0;
            int n1 = 0, n2 = 0, n3 = 0;
            uint32_t lo = parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            uint32_t hi = parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ' || hi <= lo || (hi - lo) < min_osd_bytes) continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            const char *perms = line + p;
            int plen = 0;
            while (perms[plen] && perms[plen] != ' ') plen++;
            if (plen < 2 || perms[1] != 'w') continue;
            p += plen;
            while (line[p] == ' ') p++;
            uint32_t pgoff = parse_hex(line + p, &n3);
            if (n3 <= 0 || (line[p + n3] != ' ' && line[p + n3] != '\t' && line[p + n3] != '\0')) continue;
            if (osd_a_pa != 0u && pgoff == osd_a_pa) new_a = lo;
            if (osd_b_pa != 0u && pgoff == osd_b_pa) new_b = lo;
            for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
                if (dyn[k] != 0u && pgoff == dyn[k]) new_d[k] = lo;
            }
        }
    }
    sc3(6, fd, 0, 0);
    s->osd_a = new_a;
    s->osd_b = new_b;
    for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
        ext->dyn_osd_va[k] = new_d[k];
    }
    ext->dyn_osd_need_map = 0u;
}

/* ---------------- Single-page /dev/mem ISP writers ---------------- */

/* Write `n` elements of `sz` bytes at `pa`. Start and end must both lie inside the ISP image, and
 * every page the range touches is mapped before the first byte is stored, so a failed second
 * mmap2 leaves the table untouched instead of torn. A table is far smaller than one page, so a
 * range spans at most two pages; anything wider is a mis-packed address and is refused. */
/* A refused write logs one `write_fail <pa>` line and stores nothing (the callers keep running so
 * the other tables still apply). */
static void write_fail(uint32_t pa) {
    log_line("write_fail", pa);
}

static void write_table(int fd, uint32_t pa, int n, int sz, const volatile void *src) {
    if (!pa_in_range(pa) || n <= 0 || sz <= 0) {
        write_fail(pa);
        return;
    }
    uint32_t total = (uint32_t)n * (uint32_t)sz;
    if (total > PA_MAX - pa) {
        write_fail(pa);
        return;
    }
    uint32_t page0 = pa >> 12;
    if (((pa + total - 1u) >> 12) - page0 > 1u) {
        write_fail(pa);
        return;
    }
    uint32_t first = 4096u - (pa & 0xfffu);
    if (first > total) first = total;
    long m0 = sc6(192, 0, 4096, 3, 1, fd, (long)page0);
    if (m0 < 0 && m0 > -4096) {
        write_fail(pa);
        return;
    }
    long m1 = 0;
    if (first < total) {
        m1 = sc6(192, 0, 4096, 3, 1, fd, (long)(page0 + 1u));
        if (m1 < 0 && m1 > -4096) {
            sc3(91, m0, 4096, 0);
            write_fail(pa);
            return;
        }
    }
    uint32_t off0 = pa & 0xfffu;
    if (sz == 4 && (pa & 3u) == 0u) {
        const volatile uint32_t *from32 = (const volatile uint32_t *)src;
        volatile uint32_t *dst0 = (volatile uint32_t *)(m0 + off0);
        uint32_t n0 = first >> 2;
        uint32_t nt = total >> 2;
        for (uint32_t i = 0; i < n0; i++) dst0[i] = from32 ? from32[i] : 0u;
        if (first < total) {
            volatile uint32_t *dst1 = (volatile uint32_t *)m1;
            for (uint32_t i = n0; i < nt; i++) dst1[i - n0] = from32 ? from32[i] : 0u;
        }
    } else if (sz == 2 && (pa & 1u) == 0u) {
        const volatile uint16_t *from16 = (const volatile uint16_t *)src;
        volatile uint16_t *dst0 = (volatile uint16_t *)(m0 + off0);
        uint32_t n0 = first >> 1;
        uint32_t nt = total >> 1;
        for (uint32_t i = 0; i < n0; i++) dst0[i] = from16 ? from16[i] : 0u;
        if (first < total) {
            volatile uint16_t *dst1 = (volatile uint16_t *)m1;
            for (uint32_t i = n0; i < nt; i++) dst1[i - n0] = from16 ? from16[i] : 0u;
        }
    } else {
        const volatile uint8_t *from = (const volatile uint8_t *)src;
        volatile uint8_t *dst0 = (volatile uint8_t *)(m0 + off0);
        for (uint32_t i = 0; i < first; i++) dst0[i] = from ? from[i] : 0u;
        if (first < total) {
            volatile uint8_t *dst1 = (volatile uint8_t *)m1;
            for (uint32_t i = first; i < total; i++) dst1[i - first] = from ? from[i] : 0u;
        }
    }
    if (first < total) {
        __asm__ volatile("dsb" ::: "memory");
        sc3(91, m1, 4096, 0);
    }
    __asm__ volatile("dsb" ::: "memory");
    sc3(91, m0, 4096, 0);
}

/* Mandatory ORIL header preflight: the payload carries the two header words of the target
 * `av-cam.bin` (PA 0x035C6000 + 0xB8/0xBC). A mismatch means the running LIRO image is not the
 * one the packer compiled the addresses for, so no table write is safe. A payload that carries
 * neither word predates the preflight fields; it is accepted so older skeletons keep working. */
/* Diagnostic for the oril_mismatch log line (out-param): the B8 word actually read from the
 * camera, or a stage sentinel when the read itself failed (0xFFFFFFFE = /dev/mem open,
 * 0xFFFFFFFD = mmap, 0xFFFFFFFC = no active target descriptor). B8 identifies the running
 * sub-build (e.g. ILCE-6400 8.2.6.0 = 0x644F1000 vs 8.2.5.7 = 0x644D3380), which is the first
 * thing support needs when a user reports "loads but never arms". */
struct oril_diag {
    uint32_t code;    /* actual B8 word read, or stage sentinel (0xFFFFFFFC/E/D) */
    uint32_t bc;      /* actual BC word read (0 if read did not complete) */
    uint32_t want_b8; /* target descriptor expected B8 */
    uint32_t want_bc; /* target descriptor expected BC */
};

static int oril_header_ok(const volatile struct live_state *s, struct oril_diag *diag) {
    if (diag) { diag->code = 0u; diag->bc = 0u; diag->want_b8 = 0u; diag->want_bc = 0u; }
    uint32_t want_b8 = LP->oril_b8;
    uint32_t want_bc = LP->oril_bc;
    if (is_universal_payload()) {
        const volatile struct live_target_desc *t = active_target(s);
        if (!t || (t->oril_b8 == 0u && t->oril_bc == 0u)) {
            if (diag) diag->code = 0xFFFFFFFCu;
            return 0;
        }
        want_b8 = t->oril_b8;
        want_bc = t->oril_bc;
    } else if (want_b8 == 0u && want_bc == 0u) {
        /* A skeleton packed before the ORIL fields existed: say so instead of passing silently. */
        log_line("oril_skip", 0u);
        return 1;
    }
    if (diag) { diag->want_b8 = want_b8; diag->want_bc = want_bc; }
    fs_bus_api_t *bus = live_cached_bus(s);
    if (bus && bus->get_oril_info) {
        fs_oril_info_t oi;
        oi.valid = 0u; oi.oril_b8 = 0u; oi.oril_bc = 0u; oi.oril_aux48 = 0u;
        if (bus->get_oril_info(&oi) == 0 && oi.valid) {
            if (diag) { diag->code = oi.oril_b8; diag->bc = oi.oril_bc; }
            return (oi.oril_b8 == want_b8) && (oi.oril_bc == want_bc);
        }
    }
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101000, 0);
    if (fd < 0) { if (diag) diag->code = 0xFFFFFFFEu; return 0; }
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(ORIL_BASE >> 12));
    int ok = 0;
    if (!(m < 0 && m > -4096)) {
        uint32_t b8 = *(volatile uint32_t *)(m + ORIL_OFF_B8);
        uint32_t bc = *(volatile uint32_t *)(m + ORIL_OFF_BC);
        if (diag) { diag->code = b8; diag->bc = bc; }
        ok = (b8 == want_b8) && (bc == want_bc);
        sc3(91, m, 4096, 0);
    } else if (diag) {
        diag->code = 0xFFFFFFFDu;
    }
    sc3(6, fd, 0, 0);
    return ok;
}

/* BM-7.3: read the live CC_TUNING word once, before any Fuji look is applied, so Stock (Off)
 * can restore the value the camera itself had instead of a hardcoded bypass. Returns 1 and
 * stores the word on success; a failed map or a mis-packed address leaves it unread (0). */
static int read_cc_tuning(const volatile struct live_state *s, volatile uint16_t *out) {
    uint32_t pa = active_cc_tuning_pa(s);
    if (!pa_in_range(pa) || (pa & 0xfffu) > 0xffeu || pa > PA_MAX - 2u) return 0;
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101000, 0);
    if (fd < 0) return 0;
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(pa >> 12));
    int ok = 0;
    if (!(m < 0 && m > -4096)) {
        *out = *(volatile uint16_t *)(m + (pa & 0xfffu));
        ok = 1;
        sc3(91, m, 4096, 0);
    }
    sc3(6, fd, 0, 0);
    return ok;
}

static int read_u32_fd(int fd, uint32_t pa, uint32_t *out) {
    if (!pa_in_range(pa) || (pa & 3u) != 0u || (pa & 0xfffu) > 0xffcu || pa > PA_MAX - 4u) return 0;
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(pa >> 12));
    if (m < 0 && m > -4096) return 0;
    *out = *(volatile uint32_t *)(m + (pa & 0xfffu));
    sc3(91, m, 4096, 0);
    return 1;
}

static int read_u8_fd(int fd, uint32_t pa, uint8_t *out) {
    if (!pa_in_range(pa) || pa >= PA_MAX) return 0;
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(pa >> 12));
    if (m < 0 && m > -4096) return 0;
    *out = *(volatile uint8_t *)(m + (pa & 0xfffu));
    sc3(91, m, 4096, 0);
    return 1;
}

static int read_movie_lutmode(uint32_t pa, volatile uint8_t *b0, volatile uint8_t *b2) {
    if (!pa_in_range(pa) || (pa & 0xfffu) > 0xffdu || pa > PA_MAX - 3u) return 0;
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101000, 0);
    if (fd < 0) return 0;
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(pa >> 12));
    int ok = 0;
    if (!(m < 0 && m > -4096)) {
        uint32_t off = pa & 0xfffu;
        *b0 = *(volatile uint8_t *)(m + off);
        *b2 = *(volatile uint8_t *)(m + off + 2u);
        ok = 1;
        sc3(91, m, 4096, 0);
    }
    sc3(6, fd, 0, 0);
    return ok;
}

static void write_movie_lutmode(int fd, uint32_t pa, uint8_t b0, uint8_t b2) {
    if (!pa_in_range(pa) || (pa & 0xfffu) > 0xffdu || pa > PA_MAX - 3u) return;
    long m = sc6(192, 0, 4096, 3, 1, fd, (long)(pa >> 12));
    if (m < 0 && m > -4096) return;
    uint32_t off = pa & 0xfffu;
    *(volatile uint8_t *)(m + off) = b0;
    *(volatile uint8_t *)(m + off + 2u) = b2;
    __asm__ volatile("dsb" ::: "memory");
    sc3(91, m, 4096, 0);
}

static int has_pp8_target(const volatile struct live_state *s) {
    const volatile struct live_movie_target_desc *mt = active_movie_target(s);
    return mt && pa_in_range(mt->record31_ec_pa) && pa_in_range(mt->color_b8_pa) &&
           pa_in_range(mt->movie_cc_pa);
}

static uint8_t read_hw_pipeline(const volatile struct live_state *s, uint32_t *raw_out) {
    if (raw_out) *raw_out = 0xffffffffu;
    const volatile struct live_movie_target_desc *mt = active_movie_target(s);
    if (!mt || !pa_in_range(mt->pp_mode_pa) || !pa_in_range(mt->pp_color_mode_pa) ||
        !pa_in_range(mt->pp_gamma_type_pa) || !pa_in_range(mt->record31_ec_pa) ||
        !pa_in_range(mt->color_b8_pa) || !pa_in_range(mt->movie_cc_pa)) {
        return LIVE_PIPE_STD;
    }
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101000, 0);
    if (fd < 0) return s->active_pipe <= LIVE_PIPE_OTHER_PP ? s->active_pipe : LIVE_PIPE_STD;
    uint32_t pp_mode = 0u, pp_color = 0u;
    uint8_t pp_gamma = 0u;
    int ok = 0;
    uint32_t pg = mt->pp_mode_pa >> 12;
    if ((mt->pp_color_mode_pa >> 12) == pg && (mt->pp_gamma_type_pa >> 12) == pg &&
        (mt->pp_mode_pa & 3u) == 0u && (mt->pp_color_mode_pa & 3u) == 0u) {
        long m = sc6(192, 0, 4096, 1, 1, fd, (long)pg);
        if (!(m < 0 && m > -4096)) {
            pp_mode = *(volatile uint32_t *)(m + (mt->pp_mode_pa & 0xfffu));
            pp_color = *(volatile uint32_t *)(m + (mt->pp_color_mode_pa & 0xfffu));
            pp_gamma = *(volatile uint8_t *)(m + (mt->pp_gamma_type_pa & 0xfffu));
            sc3(91, m, 4096, 0);
            ok = 1;
        }
    } else {
        ok = read_u32_fd(fd, mt->pp_mode_pa, &pp_mode) &&
             read_u32_fd(fd, mt->pp_color_mode_pa, &pp_color) &&
             read_u8_fd(fd, mt->pp_gamma_type_pa, &pp_gamma);
    }
    sc3(6, fd, 0, 0);
    if (!ok) return s->active_pipe <= LIVE_PIPE_OTHER_PP ? s->active_pipe : LIVE_PIPE_STD;
    if (raw_out) {
        *raw_out = ((pp_mode & 0xffffu) << 16) | ((pp_color & 0xffu) << 8) | (uint32_t)pp_gamma;
    }
    if (pp_mode == 0u) return LIVE_PIPE_STD;
    if (pp_gamma == PP_GAMMA_SLOG3 && pp_color == PP_COLOR_SGAMUT3CINE) return LIVE_PIPE_PP8;
    return LIVE_PIPE_OTHER_PP;
}

static uint8_t detect_hw_pipeline(const volatile struct live_state *s) {
    return read_hw_pipeline(s, 0);
}

static uint8_t detect_pipeline(const volatile struct live_state *s) {
    if (s->pipe_override == LIVE_PIPE_OVR_STD) return LIVE_PIPE_STD;
    if (s->pipe_override == LIVE_PIPE_OVR_PP8) return has_pp8_target(s) ? LIVE_PIPE_PP8 : LIVE_PIPE_STD;
    return detect_hw_pipeline(s);
}

static void write_movie_lutmode_active(int fd, volatile struct live_state *s, uint32_t pa) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint8_t lm = ext->movie_lut_flip ? 0x80u : 0x00u;
    ext->movie_lut_flip ^= 0x80u;
    write_movie_lutmode(fd, pa, lm, lm);
}

static void write_cc_buf(int fd, uint32_t idx_pa, uint32_t copy2_pa, const volatile int16_t *mat) {
    int16_t strided[18];
    for (int r = 0; r < 3; r++) {
        strided[r * 6 + 0] = mat[r * 3 + 0];
        strided[r * 6 + 1] = mat[r * 3 + 1];
        strided[r * 6 + 2] = mat[r * 3 + 2];
        strided[r * 6 + 3] = 0;
        strided[r * 6 + 4] = 0;
        strided[r * 6 + 5] = 0;
    }
    if (idx_pa >= 0xd4u && pa_in_range(idx_pa - 0xd4u)) {
        write_table(fd, idx_pa - 0xd4u, 18, 2, strided);
    }
    write_table(fd, idx_pa + 0x50u, 9, 2, mat);
    write_table(fd, copy2_pa, 9, 2, mat);
}

static void write_cc_double_buf(int fd, const volatile struct live_movie_target_desc *mt,
                                uint8_t active_buf, const volatile int16_t *mat0,
                                const volatile int16_t *mat1) {
    uint32_t a_idx = active_buf ? mt->cc_out1_idx_pa : mt->cc_out0_idx_pa;
    uint32_t a_cp2 = active_buf ? mt->cc_out1_copy2_pa : mt->cc_out0_copy2_pa;
    uint32_t i_idx = active_buf ? mt->cc_out0_idx_pa : mt->cc_out1_idx_pa;
    uint32_t i_cp2 = active_buf ? mt->cc_out0_copy2_pa : mt->cc_out1_copy2_pa;
    const volatile int16_t *a_mat = active_buf ? mat1 : mat0;
    const volatile int16_t *i_mat = active_buf ? mat0 : mat1;
    /* Race-free double-buffer update: inactive -> active -> inactive. */
    if (i_mat) write_cc_buf(fd, i_idx, i_cp2, i_mat);
    if (a_mat) write_cc_buf(fd, a_idx, a_cp2, a_mat);
    if (i_mat) write_cc_buf(fd, i_idx, i_cp2, i_mat);
}

static uint8_t read_cc_active_buf(int fd, const volatile struct live_movie_target_desc *mt) {
    uint8_t active_buf = 0u;
    if (pa_in_range(mt->cc_buf_idx_pa)) {
        uint8_t b = 0u;
        if (read_u8_fd(fd, mt->cc_buf_idx_pa, &b)) active_buf = b & 1u;
    }
    return active_buf;
}

static int cc_pair_valid(const volatile struct live_movie_target_desc *mt) {
    return mt && pa_in_range(mt->cc_out0_idx_pa) && pa_in_range(mt->cc_out0_copy2_pa) &&
           pa_in_range(mt->cc_out1_idx_pa) && pa_in_range(mt->cc_out1_copy2_pa);
}

#define A7C_COLOR_B8_PA 0x044DFC6Eu
static const int16_t b6_stock_a7c[9] = {1229, -50, -155, -17, 1060, -19, 35, -209, 1198};

static void write_b8_and_live_cc(int fd, const volatile struct live_movie_target_desc *mt,
                                 const volatile int16_t *mat) {
    write_table(fd, mt->color_b8_pa, 9, 2, mat);
    if (mt->color_b8_pa == A7C_COLOR_B8_PA) {
        /* ILCE-7C FW 2.03: the live S-Gamut3.Cine cc_out relaxes toward B-table slot 6
         * (color_b8_pa - 2*18), not slot 8. Drive that slot too; stock restores its original. */
        write_table(fd, mt->color_b8_pa - 36u, 9, 2, mat == LP->b8_stock ? b6_stock_a7c : mat);
    }
    if (!cc_pair_valid(mt)) return;
    uint8_t idx0 = 0xffu, idx1 = 0xffu;
    if (!read_u8_fd(fd, mt->cc_out0_idx_pa, &idx0)) idx0 = 0xffu;
    if (!read_u8_fd(fd, mt->cc_out1_idx_pa, &idx1)) idx1 = 0xffu;
    const volatile int16_t *m0 = (idx0 == CC_MODE_SGAMUT3CINE) ? mat : 0;
    const volatile int16_t *m1 = (idx1 == CC_MODE_SGAMUT3CINE) ? mat : 0;
    if (!m0 && !m1) {
        log_line("cc_b8_miss", ((uint32_t)read_cc_active_buf(fd, mt) << 16) | ((uint32_t)idx1 << 8) | (uint32_t)idx0);
        return;
    }
    write_cc_double_buf(fd, mt, read_cc_active_buf(fd, mt), m0, m1);
    log_line("cc_b8_live", ((uint32_t)(m1 != 0) << 1) | (uint32_t)(m0 != 0));
}

static const volatile int16_t *std_mat_for_cc_idx(uint8_t idx, const volatile int16_t *a0,
                                                   const volatile int16_t *a1,
                                                   const volatile int16_t *b2) {
    if (idx == CC_MODE_A0 || idx == CC_MODE_A4) return a0;
    if (idx == CC_MODE_A1) return a1;
    if (idx == CC_MODE_B2) return b2;
    return 0;
}

static void write_std_live_cc(int fd, const volatile struct live_movie_target_desc *mt, uint32_t a0_src_pa,
                              const volatile int16_t *a0, const volatile int16_t *a1,
                              const volatile int16_t *b2) {
    if (!cc_pair_valid(mt)) return;
    uint8_t idx0 = 0xffu, idx1 = 0xffu;
    if (!read_u8_fd(fd, mt->cc_out0_idx_pa, &idx0)) idx0 = 0xffu;
    if (!read_u8_fd(fd, mt->cc_out1_idx_pa, &idx1)) idx1 = 0xffu;
    const volatile int16_t *m0 = std_mat_for_cc_idx(idx0, a0, a1, b2);
    const volatile int16_t *m1 = std_mat_for_cc_idx(idx1, a0, a1, b2);
    if (!m0 && !m1) {
        log_line("cc_std_miss", ((uint32_t)read_cc_active_buf(fd, mt) << 16) | ((uint32_t)idx1 << 8) | (uint32_t)idx0);
        return;
    }
    write_cc_double_buf(fd, mt, read_cc_active_buf(fd, mt), m0, m1);
    /* Movie Standard (cc idx 4) is derived from A-table slot 4: update the source slot too. */
    const volatile int16_t *a4_m = (m0 && idx0 == CC_MODE_A4) ? m0 : ((m1 && idx1 == CC_MODE_A4) ? m1 : 0);
    if (a4_m && a0_src_pa) write_table(fd, a0_src_pa + 4u * 18u, 9, 2, a4_m);
    log_line("cc_std_live", ((uint32_t)idx1 << 8) | (uint32_t)idx0);
}

/* BM-7.2 host-side CC recompute check. The evidence (E0505:1551, dossier 06 BM-7.2) does not
 * define an explicit ISP recompute strobe, so none is invented. Instead every preset application
 * re-reads the CC_TUNING word it just wrote: `cc_verify_ok` means the write landed in the mapped
 * ISP page, `cc_recompute_stale` means it did not (the live view would still show the old word).
 * Whether the live-view pipeline consumes the tables per frame or only after an ISP-side
 * recompute stays unverified until a QEMU `pmemsave` capture decides it (recorded boundary). */
static void verify_cc_write(const volatile struct live_state *s, uint16_t want) {
    uint16_t got = 0u;
    if (!read_cc_tuning(s, &got)) {
        log_line("cc_verify_fail", active_cc_tuning_pa(s));
        return;
    }
    if (got == want) {
        log_line("cc_verify_ok", (uint32_t)want);
    } else {
        log_line("cc_recompute_stale", ((uint32_t)got << 16) | (uint32_t)want);
    }
}


#define FILM_TEST_FLAG_PATH "/tmp_bt/mods/filmsim_test"
#define TEST_ACTIVE(ext)   ((uint8_t)((ext)->test_flags & 0x0Fu))
#define VERIFY_RETRIES(ext) ((uint8_t)(((ext)->test_flags >> 4) & 0x0Fu))
#define SET_TEST_ACTIVE(ext, v) do { (ext)->test_flags = (uint8_t)(((ext)->test_flags & 0xF0u) | ((v) & 0x0Fu)); } while (0)
#define SET_VERIFY_RETRIES(ext, v) do { (ext)->test_flags = (uint8_t)(((ext)->test_flags & 0x0Fu) | (((v) & 0x0Fu) << 4)); } while (0)

struct k_timespec {
    int32_t tv_sec;
    int32_t tv_nsec;
};

static uint32_t mono_ms(void) {
    struct k_timespec ts = {0, 0};
    if (sc3(263, 1, (long)&ts, 0) != 0) return 1u; /* CLOCK_MONOTONIC = 1 */
    uint32_t ms = (uint32_t)ts.tv_sec * 1000u + (uint32_t)(ts.tv_nsec / 1000000);
    return ms ? ms : 1u;
}

static uint32_t pack_i16_pair(const volatile int16_t *m) {
    return ((uint32_t)(uint16_t)m[0]) | (((uint32_t)(uint16_t)m[1]) << 16);
}

static void schedule_drift_check(volatile struct live_state *s, uint8_t reset_retry) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint32_t due = mono_ms() + 1000u;
    ext->verify_due_ms = due ? due : 1u;
    if (reset_retry) SET_VERIFY_RETRIES(ext, 0u);
}

static void apply_preset(uint32_t idx);
static void draw_corner_badge(volatile struct live_state *s);

static void check_register_drift(volatile struct live_state *s) {
    if (s->active_pipe == LIVE_PIPE_OTHER_PP) return;
    const volatile struct live_target_desc *tgt = active_target(s);
    if (is_universal_payload() && !tgt) return;
    const volatile struct live_sensor_bank *eb = active_ext_bank(s);
    if (s->bank_idx != 0u && !eb) return;
    const volatile struct live_movie_target_desc *mt = active_movie_target(s);
    volatile struct live_ext *ext = live_ext_ptr(s);

    int fd = (int)sc3(5, (long)"/dev/mem", 0x101000, 0);
    if (fd < 0) return;

    int drift = 0;
    uint32_t idx = s->idx;
    if (s->active_pipe == LIVE_PIPE_PP8) {
        if (mt && pa_in_range(mt->color_b8_pa)) {
            const volatile int16_t *want = (idx == 0u) ? LP->b8_stock : LP->b8[idx - 1u];
            uint32_t check_pa = mt->color_b8_pa;
            if (check_pa == A7C_COLOR_B8_PA) check_pa -= 36u;
            uint32_t got = 0u;
            const volatile int16_t *want_src = (mt->color_b8_pa == A7C_COLOR_B8_PA && idx == 0u) ? b6_stock_a7c : want;
            if (read_u32_fd(fd, check_pa, &got) && got != pack_i16_pair(want_src)) drift = 1;
            if (!drift && cc_pair_valid(mt)) {
                uint8_t idx0 = 0xffu;
                if (read_u8_fd(fd, mt->cc_out0_idx_pa, &idx0) && idx0 == CC_MODE_SGAMUT3CINE) {
                    if (read_u32_fd(fd, mt->cc_out0_copy2_pa, &got) && got != pack_i16_pair(want)) drift = 1;
                }
            }
        }
    } else {
        uint32_t a0_pa = tgt ? tgt->color_a0_pa : LP->color_a0_pa;
        const volatile int16_t *a0_st = eb ? eb->a0_stock : LP->a0_stock;
        const volatile int16_t *a1_st = eb ? eb->a1_stock : LP->a1_stock;
        const volatile int16_t *b2_st = eb ? eb->b2_stock : LP->b2_stock;
        const volatile int16_t *a0_w = (idx == 0u) ? a0_st : (eb ? eb->a0[idx - 1u] : LP->a0[idx - 1u]);
        const volatile int16_t *a1_w = (idx == 0u) ? a1_st : (eb ? eb->a1[idx - 1u] : LP->a1[idx - 1u]);
        const volatile int16_t *b2_w = (idx == 0u) ? b2_st : (eb ? eb->b2[idx - 1u] : LP->b2[idx - 1u]);
        uint32_t got = 0u;
        if (pa_in_range(a0_pa) && read_u32_fd(fd, a0_pa, &got) && got != pack_i16_pair(a0_w)) drift = 1;
        if (!drift && cc_pair_valid(mt)) {
            uint8_t idx0 = 0xffu;
            if (read_u8_fd(fd, mt->cc_out0_idx_pa, &idx0)) {
                const volatile int16_t *cw = std_mat_for_cc_idx(idx0, a0_w, a1_w, b2_w);
                if (cw && read_u32_fd(fd, mt->cc_out0_copy2_pa, &got) && got != pack_i16_pair(cw)) drift = 1;
            }
        }
    }
    sc3(6, fd, 0, 0);

    uint32_t tag = ((uint32_t)s->active_pipe << 8) | (idx & 0xffu);
    if (!drift) {
        if (VERIFY_RETRIES(ext) == 0u) {
            log_line("drift_ok", tag);
        }
        if (idx != 0u) {
            uint32_t due = mono_ms() + 2000u;
            ext->verify_due_ms = due ? due : 1u;
        }
    } else if (VERIFY_RETRIES(ext) == 0u) {
        uint8_t next_retry = (uint8_t)(VERIFY_RETRIES(ext) + 1u);
        log_line("drift_fix", tag);
        apply_preset(idx);
        SET_VERIFY_RETRIES(ext, next_retry);
    } else {
        log_line("drift_fail", tag);
    }
}

static void stop_test_mode(volatile struct live_state *s, const char *reason, uint32_t arg) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    if (!TEST_ACTIVE(ext)) return;
    SET_TEST_ACTIVE(ext, 0u);
    ext->test_due_ms = mono_ms() + 1000u;
    sc3(10, (long)FILM_TEST_FLAG_PATH, 0, 0);
    s->idx = 0u;
    s->peek_stock = 0u;
    apply_preset(0u);
    draw_corner_badge(s);
    log_line(reason, arg);
}

static uint16_t parse_u16_dec_at(const char *buf, int len, int *pos, uint16_t fallback,
                                   uint16_t lo, uint16_t hi) {
    uint32_t val = 0u;
    int seen = 0;
    int i = pos ? *pos : 0;
    for (; i < len; i++) {
        char c = buf[i];
        if (c >= '0' && c <= '9') {
            val = val * 10u + (uint32_t)(c - '0');
            seen = 1;
        } else if (seen) {
            break;
        }
    }
    if (pos) *pos = i;
    if (!seen) return fallback;
    if (val < lo) val = lo;
    if (val > hi) val = hi;
    return (uint16_t)val;
}


static int ml_clone_test(void (*fn)(void), uint32_t stack_top, volatile uint8_t *running_flag) {
    register int r0 __asm__("r0") = 0x00050F00; /* CLONE_VM|FS|FILES|SIGHAND|THREAD|SYSVSEM */
    register int r1 __asm__("r1") = (int)stack_top;
    register int r2 __asm__("r2") = 0;
    register int r3 __asm__("r3") = 0;
    register int r4 __asm__("r4") = (int)fn;
    register int r5 __asm__("r5") = (int)running_flag;
    register int r7 __asm__("r7") = 120; /* SYS_clone */
    __asm__ volatile(
        "svc #0\n\t"
        "cmp r0, #0\n\t"
        "bne 1f\n\t"
        "mov r0, r4\n\t"
        "blx r0\n\t"
        "dmb\n\t"
        "movs r0, #0\n\t"
        "strb r0, [r5]\n\t"
        "movs r7, #1\n\t"
        "svc #0\n\t"
        "1:\n\t"
        : "+r"(r0)
        : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7)
        : "memory", "lr", "cc");
    return r0;
}

static void tick_test_mode(volatile struct live_state *s);
static void draw_banner(volatile struct live_state *s);

static int tick_key_modal(volatile struct live_state *s, int redraw) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint32_t now_ms = mono_ms();
    if (s->armed == 0u && !s->menu_hidden &&
        ext->enter_down_ms != 0u && !ext->enter_hold_fired &&
        (uint32_t)(now_ms - ext->enter_down_ms) >= KEY_HOLD_ARM_MS) {
        ext->enter_hold_fired = 1u;
        ext->enter_down_ms = 0u;
        ext->armed_by_key = 1u;
        ext->pre_arm_idx = (uint8_t)s->idx;
        ext->last_nav_ms = now_ms;
        s->armed = LIVE_ARMED;
        s->swallow_enter_rel = 1u;
        s->skip_first_menu = 0u;
        s->peek_stock = 0u;
        if (redraw) {
            find_osd_maps(s);
            draw_banner(s);
        }
        log_line("hold_arm", s->idx);
        return 1;
    }
    if (s->armed == LIVE_ARMED && ext->armed_by_key && ext->last_nav_ms != 0u &&
        (uint32_t)(now_ms - ext->last_nav_ms) >= KEY_IDLE_LOCK_MS) {
        s->armed = 0u;
        ext->armed_by_key = 0u;
        ext->enter_down_ms = 0u;
        ext->enter_hold_fired = 0u;
        ext->last_nav_ms = 0u;
        if (s->peek_stock) {
            s->peek_stock = 0u;
            apply_preset(s->idx);
        }
        if (redraw) {
            draw_corner_badge(s);
        }
        log_line("idle_lock", s->idx);
        return 1;
    }
    return 0;
}

static void test_worker_fn(void) {
    int sched_prm = 0;
    uint32_t cpu_mask = 0x3u; /* CPUs 0..1 only (stay off av-cam CPUs 2..3) */
    sc3(156, 0, 0, (long)&sched_prm); /* SYS_sched_setscheduler(0, SCHED_OTHER, {0}) */
    sc3(241, 0, 4, (long)&cpu_mask);  /* SYS_sched_setaffinity */
    struct k_timespec req = {0, 50000000}; /* 50 ms (0x02FAF080, outside lib ranges) */
    volatile struct live_state *s = LIVE_STATE;
    for (;;) {
        sc3(162, (long)&req, 0, 0); /* SYS_nanosleep */
        if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) != LIVE_MAGIC) break;
        volatile struct live_ext *ext = live_ext_ptr(s);
        if (!TEST_ACTIVE(ext) && ext->enter_down_ms == 0u && ext->armed_by_key == 0u) break;
        live_lock(s);
        if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) == LIVE_MAGIC) {
            int lv = query_live_view_state(s);
            if (!s->menu_hidden && lv != 0) {
                if (TEST_ACTIVE(ext) && s->armed == 0u) {
                    tick_test_mode(s);
                }
                if (ext->enter_down_ms != 0u || ext->armed_by_key != 0u) {
                    tick_key_modal(s, 1);
                }
            }
        }
        int keep = (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) == LIVE_MAGIC) &&
                   (TEST_ACTIVE(ext) != 0u || ext->enter_down_ms != 0u || ext->armed_by_key != 0u);
        live_unlock(s);
        if (!keep) break;
    }
}

static void spawn_test_worker(volatile struct live_state *s) {
    if (__atomic_load_n(&s->worker_running, __ATOMIC_ACQUIRE) != 0u) return;
    uint32_t stk = s->test_stack_va;
    if (stk == 0u) {
        /* 4 KiB anonymous RW stack; MAP_PRIVATE|MAP_ANONYMOUS = 0x22 (kept once for safe reuse) */
        long m = sc6(192, 0, 4096, 3, 0x22, -1, 0);
        if (m < 0 && m > -4096) return;
        stk = (uint32_t)m;
        s->test_stack_va = stk;
    }
    __atomic_store_n(&s->worker_running, 1u, __ATOMIC_RELEASE);
    if (ml_clone_test(test_worker_fn, stk + 4088u, &s->worker_running) < 0) {
        __atomic_store_n(&s->worker_running, 0u, __ATOMIC_RELEASE);
    }
}

static void poll_test_flag(volatile struct live_state *s, uint32_t now_ms) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    int fd = (int)sc3(5, (long)FILM_TEST_FLAG_PATH, 0, 0);
    if (fd < 0) return;
    char buf[32];
    int n = (int)sc3(3, fd, (long)buf, 31);
    sc3(6, fd, 0, 0);
    if (n < 0) n = 0;
    buf[n] = '\0';
    if (buf[0] == 's' || buf[0] == '0') {
        stop_test_mode(s, "test_stop", 0u);
        return;
    }
    if (!TEST_ACTIVE(ext) && LP->n_presets >= 2u) {
        int pos = 0;
        /* Accepts ms directly (>= 1000) or legacy ticks (< 1000, scaled as ~33 ms/tick). */
        uint16_t raw_p = parse_u16_dec_at(buf, n, &pos, 3000u, 30u, 30000u);
        uint16_t period_ms = (raw_p < 1000u) ? (uint16_t)(raw_p * 33u) : raw_p;
        if (period_ms < 1000u) period_ms = 1000u;
        uint16_t raw_d = parse_u16_dec_at(buf, n, &pos, 0u, 0u, 60000u);
        uint32_t delay_ms = (raw_d > 0u && raw_d < 1000u) ? (uint32_t)raw_d * 33u : (uint32_t)raw_d;
        ext->test_period_ms = period_ms;
        ext->test_step_idx = 0u;
        if (delay_ms > 0u) {
            SET_TEST_ACTIVE(ext, 2u);
            ext->test_due_ms = now_ms + delay_ms;
            log_line("test_delay", delay_ms);
        } else {
            SET_TEST_ACTIVE(ext, 1u);
            ext->test_due_ms = now_ms + period_ms;
            s->idx = 0u;
            s->peek_stock = 0u;
            apply_preset(0u);
            draw_corner_badge(s);
            log_line("test_start", period_ms);
            log_line("test_step", 0u);
        }
        spawn_test_worker(s);
    }
}

static void tick_test_mode(volatile struct live_state *s) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint32_t now_ms = mono_ms();
    if (ext->verify_due_ms != 0u && (int32_t)(now_ms - ext->verify_due_ms) >= 0) {
        ext->verify_due_ms = 0u;
        check_register_drift(s);
    }
    uint8_t ta = TEST_ACTIVE(ext);
    if (ta == 0u) {
        if (ext->test_due_ms == 0u || (int32_t)(now_ms - ext->test_due_ms) >= 0) {
            ext->test_due_ms = now_ms + 1000u;
            poll_test_flag(s, now_ms);
        }
        return;
    }
    if ((int32_t)(now_ms - ext->test_due_ms) < 0) return;
    if (ta == 2u) {
        SET_TEST_ACTIVE(ext, 1u);
        ext->test_due_ms = now_ms + ext->test_period_ms;
        ext->test_step_idx = 0u;
        s->idx = 0u;
        s->peek_stock = 0u;
        apply_preset(0u);
        draw_corner_badge(s);
        log_line("test_start", ext->test_period_ms);
        log_line("test_step", 0u);
        return;
    }
    ext->test_due_ms = now_ms + ext->test_period_ms;
    uint32_t next_idx = (uint32_t)ext->test_step_idx + 1u;
    if (next_idx < LP->n_presets) {
        ext->test_step_idx = (uint8_t)next_idx;
        s->idx = next_idx;
        s->peek_stock = 0u;
        apply_preset(next_idx);
        draw_corner_badge(s);
        log_line("test_step", next_idx);
    } else {
        stop_test_mode(s, "test_done", 0u);
    }
}

/* IPC producer (M4): publishes `LP->film_post_cfg[slot]` to `/tmp_bt/mods/fuji_recipe_state.bin`
 * (falling back to `frs_default_cfg` `{4,0,0,0}` when all four bytes are zero) on every
 * `apply_preset`. Packed from `[film_post]` in `intent/recipe.toml` by `bionz-preset::smod_v2`.
 *
 * Failure stays silent and fail-closed: the preset still applies in ISP RAM and FilmPost keeps its
 * manual SMNU configuration (its consumer defaults to Manual, `film_post_mod.c`). */
#define LIVE_PUBLISH_FILM_POST_CFG 1

static void publish_state(volatile struct live_state *s, uint32_t slot) {
#if LIVE_PUBLISH_FILM_POST_CFG
    if (slot >= LIVE_MAX_SLOTS) return;
    uint8_t cfg[4];
    cfg[0] = LP->film_post_cfg[slot][0];
    cfg[1] = LP->film_post_cfg[slot][1];
    cfg[2] = LP->film_post_cfg[slot][2];
    cfg[3] = LP->film_post_cfg[slot][3];
    if ((cfg[0] | cfg[1] | cfg[2] | cfg[3]) == 0u) {
        frs_default_cfg(cfg);
    }
    if (s->hal_override > 0u && s->hal_override <= 4u) {
        static const uint8_t hal_map[5] = { 4u, 4u, 0u, 1u, 2u };
        cfg[0] = hal_map[s->hal_override];
    }
    if (s->grain_override > 0u && s->grain_override <= 5u) {
        cfg[2] = (uint8_t)(s->grain_override - 1u);
    }
    if (frs_publish(FRS_DEFAULT_PATH, slot, cfg) == 0) {
        log_line("frs_pub", slot);
    }
#else
    (void)s;
    (void)slot;
#endif
}

static void write_refadr(int fd, uint32_t refadr0_pa, uint32_t cc_tuning_pa,
                         int on, const volatile uint8_t *lut, uint16_t cc_off) {
    static const uint16_t cc_enable = 0x0000u;
    if (on && lut) {
        write_table(fd, refadr0_pa, 1215, 1, lut);
        write_table(fd, cc_tuning_pa, 1, 2, &cc_enable);
    } else {
        write_table(fd, cc_tuning_pa, 1, 2, &cc_off);
        write_table(fd, refadr0_pa, 1215, 1, 0);
    }
}

static void update_status(volatile struct live_state *s, uint32_t idx) {
    const volatile char *src = (idx == 0u) ? (const volatile char *)"Off" : LP->names[idx];
    int i = 0;
    for (; src[i] && i < 15; i++) s->status[i] = src[i];
    s->status[i] = '\0';
}

static void write_owner_marker(char owner) {
    int ofd = (int)sc3(5, (long)"/tmp_bt/mods/refadr_owner.bin", 0x241, 0644);
    if (ofd >= 0) {
        sc3(4, ofd, (long)&owner, 1);
        sc3(6, ofd, 0, 0);
    }
}

static void write_ec_table(int fd, uint32_t pa, int is_u16, const volatile uint32_t *src) {
    if (!is_u16) {
        write_table(fd, pa, 96, 4, src);
        return;
    }
    uint16_t tmp[96];
    for (int i = 0; i < 96; i++) {
        uint32_t v = src[i];
        if (v > 0xffffu) {
            write_fail(pa);
            return;
        }
        tmp[i] = (uint16_t)v;
    }
    write_table(fd, pa, 96, 2, tmp);
}

static void write_std_stock_tables(int fd, volatile struct live_state *s) {
    const volatile struct live_target_desc *tgt = active_target(s);
    const volatile struct live_sensor_bank *eb = active_ext_bank(s);
    uint32_t ec_pa = tgt ? tgt->ec_gamma_pa : LP->ec_gamma_pa;
    uint32_t fc_pa = tgt ? tgt->fc_gamma_pa : LP->fc_gamma_pa;
    uint32_t a0_pa = tgt ? tgt->color_a0_pa : LP->color_a0_pa;
    uint32_t a1_pa = tgt ? tgt->color_a1_pa : LP->color_a1_pa;
    uint32_t b2_pa = tgt ? tgt->color_b2_pa : LP->color_b2_pa;
    uint32_t cc_pa = tgt ? tgt->cc_tuning_pa : LP->cc_tuning_pa;
    uint32_t ref_pa = tgt ? tgt->refadr0_pa : LP->refadr0_pa;
    uint16_t cc_off = s->cc_stock_valid ? s->cc_stock : 0xffffu;
    const volatile int16_t *a0_st = eb ? eb->a0_stock : LP->a0_stock;
    const volatile int16_t *a1_st = eb ? eb->a1_stock : LP->a1_stock;
    const volatile int16_t *b2_st = eb ? eb->b2_stock : LP->b2_stock;
    write_ec_table(fd, ec_pa, active_ec_is_u16(s), eb ? eb->ec_stock : LP->ec_stock);
    write_table(fd, fc_pa, 96, 2, eb ? eb->fc_stock : LP->fc_stock);
    write_table(fd, a0_pa, 9, 2, a0_st);
    write_table(fd, a1_pa, 9, 2, a1_st);
    write_table(fd, b2_pa, 9, 2, b2_st);
    write_refadr(fd, ref_pa, cc_pa, 0, 0, cc_off);
    const volatile struct live_movie_target_desc *mt = active_movie_target(s);
    write_std_live_cc(fd, mt, a0_pa, a0_st, a1_st, b2_st);
    if (mt && pa_in_range(mt->movie_cc_pa) && s->movie_cc_stock_valid) {
        write_movie_lutmode(fd, mt->movie_cc_pa, s->movie_cc_stock_b0, s->movie_cc_stock_b2);
    }
    s->dirty_std = 0u;
}

static void restore_std_tables(int fd, volatile struct live_state *s) {
    if (!s->dirty_std) return;
    write_std_stock_tables(fd, s);
}

static void restore_pp8_tables(int fd, volatile struct live_state *s) {
    if (!s->dirty_pp8) return;
    const volatile struct live_target_desc *tgt = active_target(s);
    const volatile struct live_movie_target_desc *mt = active_movie_target(s);
    uint32_t ref_pa = tgt ? tgt->refadr0_pa : LP->refadr0_pa;
    if (mt && pa_in_range(mt->record31_ec_pa) && pa_in_range(mt->color_b8_pa) &&
        pa_in_range(mt->movie_cc_pa)) {
        if (s->movie_cc_stock_valid) {
            write_movie_lutmode(fd, mt->movie_cc_pa, s->movie_cc_stock_b0, s->movie_cc_stock_b2);
        }
        write_table(fd, ref_pa, 1215, 1, 0);
        write_ec_table(fd, mt->record31_ec_pa, active_ec_is_u16(s), LP->slog3_ec_stock);
        write_b8_and_live_cc(fd, mt, LP->b8_stock);
    }
    s->dirty_pp8 = 0u;
}


/* ---------------- Optional LCC1 4-Stage LIRO CC Backend ---------------- */
static const volatile struct live_liro_cc_target_desc *active_liro_cc_target(
    const volatile struct live_state *s) {
    if (LP->liro_cc_magic != LIVE_LIRO_CC_MAGIC) return 0;
    uint32_t ti = s->target_idx;
    if (ti >= LIVE_MAX_TARGETS) return 0;
    const volatile struct live_liro_cc_target_desc *lc = &LP->liro_cc_targets[ti];
    if (!lc->shm_pa || !lc->code_pa || !lc->vtable_a_pa || !lc->vtable_b_pa) return 0;
    return lc;
}

static int lcc_phys_rw(int fd, uint32_t pa, void *buf, uint32_t len, int is_write) {
    uint8_t *p = (uint8_t *)buf;
    uint32_t done = 0u;
    while (done < len) {
        uint32_t cur = pa + done;
        uint32_t page = cur & ~0xfffu;
        uint32_t off = cur - page;
        uint32_t chunk = 4096u - off;
        if (chunk > len - done) chunk = len - done;
        long m = sc6(192, 0, 4096, is_write ? 3 : 1, 1, fd, (long)(page >> 12));
        if (m < 0 && m > -4096) return -1;
        volatile uint8_t *v = (volatile uint8_t *)(uintptr_t)(m + (long)off);
        for (uint32_t i = 0u; i < chunk; i++) {
            if (is_write) v[i] = p[done + i];
            else p[done + i] = v[i];
        }
        sc3(91, m, 4096, 0);
        done += chunk;
    }
    return 0;
}

static int lcc_ensure_installed(int fd, const volatile struct live_liro_cc_target_desc *lc) {
    if (lc->shm_pa < BIONZ_CC_GUARD_BYTES || lc->code_pa < lc->shm_pa + 0x4000u ||
        lc->ec_dir_va < 0x60000000u) return -15;
    uint32_t magic = 0u;
    if (lcc_phys_rw(fd, lc->shm_pa, &magic, 4u, 0) != 0) return -1;
    uint32_t vt_a[8], vt_b[24], ec_dir[72];
    if (lcc_phys_rw(fd, lc->vtable_a_pa, vt_a, sizeof(vt_a), 0) != 0) return -2;
    if (lcc_phys_rw(fd, lc->vtable_b_pa, vt_b, sizeof(vt_b), 0) != 0) return -3;
    uint32_t code_vma = 0x60000000u + lc->code_pa;
    uint32_t cap0 = code_vma + BIONZ_CC_CAP_THUNK0_OFF + 1u;
    uint32_t live0 = code_vma + BIONZ_CC_LIVE_THUNK0_OFF + 1u;
    if (magic == BIONZ_CC_SHM_MAGIC && vt_a[0] == cap0 && vt_b[2] == live0) return 0;
    if (vt_a[0] != lc->orig_cap0 || vt_b[2] != lc->orig_live0) return -4;
    if (lcc_phys_rw(fd, lc->ec_dir_va - 0x60000000u, ec_dir, sizeof(ec_dir), 0) != 0) return -5;
    if (ec_dir[0] != lc->orig_ec0) return -6;
    /* Verify free 32 KiB window + 64 KiB guards hold boot fill */
    uint32_t buf[64];
    for (uint32_t pa = lc->shm_pa - BIONZ_CC_GUARD_BYTES;
         pa < lc->code_pa + 0x4000u + BIONZ_CC_GUARD_BYTES; pa += sizeof(buf)) {
        if (lcc_phys_rw(fd, pa, buf, sizeof(buf), 0) != 0) return -7;
        for (uint32_t i = 0u; i < 64u; i++) {
            if (!bionz_cc_word_is_fill(buf[i])) return -8;
        }
    }
    memset(buf, 0, sizeof(buf));
    for (uint32_t off = 0u; off < 0x4000u; off += sizeof(buf)) {
        if (lcc_phys_rw(fd, lc->shm_pa + off, buf, sizeof(buf), 1) != 0) return -9;
    }
    uint8_t blob[BIONZ_CC_BLOB_SIZE];
    for (uint32_t i = 0u; i < BIONZ_CC_BLOB_SIZE; i++) blob[i] = BIONZ_CC_BLOB[i];
    uint32_t shm_vma = 0x60000000u + lc->shm_pa;
    for (uint32_t i = 0u; i < 4u; i++) {
        blob[8u + i] = (uint8_t)((code_vma >> (i * 8u)) & 0xffu);
        blob[12u + i] = (uint8_t)((shm_vma >> (i * 8u)) & 0xffu);
    }
    if (lcc_phys_rw(fd, lc->code_pa, blob, sizeof(blob), 1) != 0) return -10;
    bionz_cc_desc_t desc;
    memset(&desc, 0, sizeof(desc));
    desc.coord_out_ptr_off = 0x64u; desc.off_lut_en = 0x0Cu; desc.off_lut_blend_y = 0x0Du;
    desc.off_lut_blend_c = 0x0Eu; desc.off_lut_mode_flag = 0x0Fu; desc.off_lut_bypass_hi = 0x10u;
    desc.off_lut_ptr = 0x14u; desc.off_lut_write_flag = 0x18u; desc.off_coef8 = 0x36u;
    desc.off_mat3x3 = 0x50u; desc.ec_dir_cnt = 72u; desc.ec_dir_va = lc->ec_dir_va;
    uint32_t orig_cap[7] = { vt_a[0], vt_a[1], vt_a[2], vt_a[3], vt_a[5], vt_a[6], vt_a[7] };
    uint32_t orig_live[11] = { vt_b[2], vt_b[3], vt_b[4], vt_b[6], vt_b[8], vt_b[10], vt_b[11], vt_b[16], vt_b[17], vt_b[22], vt_b[1] };
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, desc), &desc, sizeof(desc), 1) != 0) return -16;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, orig_cap_fn), orig_cap, sizeof(orig_cap), 1) != 0) return -17;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, orig_live_fn), orig_live, sizeof(orig_live), 1) != 0) return -18;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, orig_ec_dir), ec_dir, sizeof(ec_dir), 1) != 0) return -19;
    uint32_t hdr[5] = { BIONZ_CC_SHM_MAGIC, BIONZ_CC_PROTO_VER, BIONZ_CC_MODE_BYPASS, 0u, 0u };
    if (lcc_phys_rw(fd, lc->shm_pa, hdr, sizeof(hdr), 1) != 0) return -20;
    /* Readback verify code blob AND SHM header + desc before patching VTables */
    uint8_t back[BIONZ_CC_BLOB_SIZE];
    if (lcc_phys_rw(fd, lc->code_pa, back, sizeof(back), 0) != 0) return -11;
    for (uint32_t i = 0u; i < BIONZ_CC_BLOB_SIZE; i++) if (back[i] != blob[i]) return -12;
    uint32_t hdr_rb[5];
    bionz_cc_desc_t desc_rb;
    if (lcc_phys_rw(fd, lc->shm_pa, hdr_rb, sizeof(hdr_rb), 0) != 0) return -21;
    for (uint32_t i = 0u; i < 5u; i++) if (hdr_rb[i] != hdr[i]) return -22;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, desc), &desc_rb, sizeof(desc_rb), 0) != 0) return -23;
    const uint8_t *da = (const uint8_t *)&desc, *db = (const uint8_t *)&desc_rb;
    for (uint32_t i = 0u; i < (uint32_t)sizeof(desc); i++) if (da[i] != db[i]) return -24;
    vt_a[0] = cap0; vt_a[1] = cap0 + 8u; vt_a[2] = cap0 + 16u; vt_a[3] = cap0 + 24u;
    vt_a[5] = cap0 + 32u; vt_a[6] = cap0 + 40u; vt_a[7] = cap0 + 48u;
    vt_b[1] = live0 + 80u; vt_b[2] = live0; vt_b[3] = live0 + 8u; vt_b[4] = live0 + 16u;
    vt_b[5] = live0 + 16u; vt_b[6] = live0 + 24u; vt_b[7] = live0 + 16u; vt_b[8] = live0 + 32u;
    vt_b[9] = live0 + 32u; vt_b[10] = live0 + 40u; vt_b[11] = live0 + 48u; vt_b[16] = live0 + 56u;
    vt_b[17] = live0 + 64u; vt_b[18] = live0 + 40u; vt_b[19] = live0 + 8u; vt_b[21] = live0 + 16u;
    vt_b[22] = live0 + 72u;
    if (lcc_phys_rw(fd, lc->vtable_a_pa, vt_a, sizeof(vt_a), 1) != 0) return -13;
    if (lcc_phys_rw(fd, lc->vtable_b_pa, vt_b, sizeof(vt_b), 1) != 0) return -14;
    log_line("lcc_installed", lc->shm_pa);
    return 0;
}

static void lcc_set_bypass(int fd, const volatile struct live_liro_cc_target_desc *lc) {
    uint32_t magic = 0u;
    if (lcc_phys_rw(fd, lc->shm_pa, &magic, 4u, 0) != 0 || magic != BIONZ_CC_SHM_MAGIC) return;
    uint32_t mode = BIONZ_CC_MODE_BYPASS;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, mode), &mode, 4u, 1) != 0) {
        log_line("lcc_err", 25u);
    }
}

/* Negative-cache bit in ext->ppf_logged_mask: once lcc_ensure_installed fails (e.g. non-fill
 * tail RAM or transient /dev/mem mmap error), skip re-scanning ~160 KiB under live_lock for
 * the rest of this ON session; cleared by reset_live_runtime() on the next live_life(1). */
#define LIVE_EXT_LCC_FAILED 0x04u

static void lcc_publish_slot(int fd, volatile struct live_state *s,
                             const volatile struct live_liro_cc_target_desc *lc,
                             const volatile int16_t *mat, const volatile int16_t *coef8,
                             const volatile uint32_t *ec_y, int ec_u16,
                             const volatile uint8_t *refadr_lut) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    if (ext->ppf_logged_mask & LIVE_EXT_LCC_FAILED) return;
    int lcc_rc = lcc_ensure_installed(fd, lc);
    if (lcc_rc != 0) {
        ext->ppf_logged_mask |= LIVE_EXT_LCC_FAILED;
        log_line("lcc_err", (uint32_t)(-lcc_rc));
        return;
    }
    uint32_t cur_bank = 0u, cur_gen = 0u;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, active_bank), &cur_bank, 4u, 0) != 0) return;
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, generation), &cur_gen, 4u, 0) != 0) return;
    uint32_t next_bank = (cur_bank ^ 1u) & 1u;
    uint32_t next_gen = cur_gen + 1u;
    if (!next_gen) next_gen = 1u;
    bionz_cc_bank_t bank;
    memset(&bank, 0, sizeof(bank));
    bank.generation = next_gen;
    bank.ch_mask = BIONZ_CC_CH_MATRIX;
    for (uint32_t i = 0u; i < 9u; i++) {
        bank.photo_mat3x3[i] = mat[i];
        bank.live_mat3x3[i] = mat[i];
    }
    /* Leave coord_out+0x36 coef8 untouched until live stock coef8 encoding/scale
     * is calibrated; small RefAdr-derived values near 0 desaturated ETERNA/ProNeg on a7c. */
    (void)coef8;
    if (ec_y && ec_u16) {
        static const uint16_t k_exps[9] = { 3u, 2u, 3u, 3u, 3u, 3u, 4u, 4u, 4u };
        for (uint32_t i = 0u; i < 96u; i++) {
            uint32_t v = ec_y[i];
            uint16_t u = (uint16_t)(v > 65535u ? 65535u : v);
            bank.ec_sub0.y[i] = u;
            bank.ec_sub1.y[i] = u;
        }
        for (uint32_t i = 0u; i < 9u; i++) {
            bank.ec_sub0.exps[i] = k_exps[i];
            bank.ec_sub1.exps[i] = k_exps[i];
        }
        bank.ec_sub0.bit_depth = 7u; bank.ec_sub0.flag1 = 1u; bank.ec_sub0.flag2 = 1u;
        bank.ec_sub1.bit_depth = 7u; bank.ec_sub1.flag1 = 0u; bank.ec_sub1.flag2 = 1u;
        bank.ch_mask |= BIONZ_CC_CH_GAMMA96;
    }
    /* Leave coord_out->lut_ptr to Sony's Create3DLUT (driven by write_refadr) until
     * hardware 405x32 Create3DLUT word packing is verified; raw RefAdr int8 deltas
     * packed as 7-bit unsigned scrambled LUT chroma on live a7c_203. */
    (void)refadr_lut;
    uint32_t bpa = lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, banks) + next_bank * (uint32_t)sizeof(bank);
    if (lcc_phys_rw(fd, bpa, &bank, sizeof(bank), 1) != 0) return;
    uint32_t ctrl[3] = { BIONZ_CC_MODE_ACTIVE, next_bank, next_gen };
    if (lcc_phys_rw(fd, lc->shm_pa + __builtin_offsetof(bionz_cc_shm_t, mode), ctrl, sizeof(ctrl), 1) != 0) {
        log_line("lcc_err", 26u);
    }
}

static void restore_all_stock(volatile struct live_state *s) {
    if (LP->n_presets < 2u || LP->n_presets > (uint32_t)LIVE_MAX_SLOTS) return;
    const volatile struct live_target_desc *tgt = active_target(s);
    if (is_universal_payload() && !tgt) return;
    const volatile struct live_sensor_bank *eb = active_ext_bank(s);
    if (s->bank_idx != 0u && !eb) return;
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
    if (fd < 0) return;
    update_status(s, 0u);
    publish_state(s, 0u);
    s->dirty_std = 1u; /* force clean Standard table + RefAdr[0] restore on Stock / Power Off */
    const volatile struct live_liro_cc_target_desc *lc = active_liro_cc_target(s);
    if (lc) lcc_set_bypass(fd, lc);
    restore_std_tables(fd, s);
    restore_pp8_tables(fd, s);
    sc3(6, fd, 0, 0);
}

static void apply_preset(uint32_t idx) {
    /* Slot 0 is "Stock (Off)": fewer than two entries means there is nothing to cycle, and more
     * than the arrays hold would read past the payload. */
    if (LP->n_presets < 2u || LP->n_presets > (uint32_t)LIVE_MAX_SLOTS) return;
    if (idx >= LP->n_presets) return;
    volatile struct live_state *s = LIVE_STATE;
    const volatile struct live_target_desc *tgt = active_target(s);
    if (is_universal_payload() && !tgt) return;
    const volatile struct live_sensor_bank *eb = active_ext_bank(s);
    if (s->bank_idx != 0u && !eb) return;

    if (s->active_pipe == LIVE_PIPE_OTHER_PP) {
        const volatile struct live_liro_cc_target_desc *lc = active_liro_cc_target(s);
        if (s->dirty_std || s->dirty_pp8 || lc) {
            int rfd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
            if (rfd >= 0) {
                if (lc) lcc_set_bypass(rfd, lc);
                restore_std_tables(rfd, s);
                restore_pp8_tables(rfd, s);
                sc3(6, rfd, 0, 0);
            }
        }
        update_status(s, 0u);
        publish_state(s, 0u);
        return;
    }

    uint32_t ref_pa = tgt ? tgt->refadr0_pa : LP->refadr0_pa;
    if (s->active_pipe == LIVE_PIPE_PP8) {
        const volatile struct live_movie_target_desc *mt = active_movie_target(s);
        if (!mt || !pa_in_range(mt->record31_ec_pa) || !pa_in_range(mt->color_b8_pa) ||
            !pa_in_range(mt->movie_cc_pa)) {
            return;
        }
        if (!s->peek_stock) s->pp8_idx = (uint8_t)idx;
        update_status(s, idx);
        publish_state(s, idx);
        if (idx == 0u && !s->dirty_pp8 && !s->dirty_std) {
            return;
        }
        int fd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
        if (fd < 0) return;
        restore_std_tables(fd, s);
        write_owner_marker('M');
        const volatile struct live_liro_cc_target_desc *lc = active_liro_cc_target(s);
        if (idx == 0u) {
            if (lc) lcc_set_bypass(fd, lc);
            if (s->movie_cc_stock_valid) {
                write_movie_lutmode(fd, mt->movie_cc_pa, s->movie_cc_stock_b0, s->movie_cc_stock_b2);
            }
            write_table(fd, ref_pa, 1215, 1, 0);
            write_ec_table(fd, mt->record31_ec_pa, active_ec_is_u16(s), LP->slog3_ec_stock);
            write_b8_and_live_cc(fd, mt, LP->b8_stock);
            s->dirty_pp8 = 0u;
        } else {
            uint32_t p = idx - 1u;
            static const int16_t zero_coef8[8] = {0, 0, 0, 0, 0, 0, 0, 0};
            write_ec_table(fd, mt->record31_ec_pa, active_ec_is_u16(s), LP->slog3_ec[p]);
            write_b8_and_live_cc(fd, mt, LP->b8[p]);
            const volatile uint8_t *slog3_lut = LP->slog3_lut_enabled[p] ? LP->slog3_refadr[p] : 0;
            if (lc) lcc_publish_slot(fd, s, lc, LP->b8[p], zero_coef8, LP->slog3_ec[p], active_ec_is_u16(s), slog3_lut);
            if (LP->slog3_lut_enabled[p]) {
                write_table(fd, ref_pa, 1215, 1, LP->slog3_refadr[p]);
                write_movie_lutmode_active(fd, s, mt->movie_cc_pa);
            } else {
                if (s->movie_cc_stock_valid) {
                    write_movie_lutmode(fd, mt->movie_cc_pa, s->movie_cc_stock_b0, s->movie_cc_stock_b2);
                }
                write_table(fd, ref_pa, 1215, 1, 0);
            }
            s->dirty_pp8 = 1u;
        }
        sc3(6, fd, 0, 0);
        schedule_drift_check(s, 1u);
        return;
    }

    /* LIVE_PIPE_STD: Photo (PP Off) and Movie Standard (PP Off). */
    uint16_t cc_off = s->cc_stock_valid ? s->cc_stock : 0xffffu;
    uint16_t cc_want = cc_off;
    if (!s->peek_stock) s->std_idx = (uint8_t)idx;
    update_status(s, idx);
    /* M4: atomically publish this slot's packed `film_post_cfg` for Follow-mode consumers. */
    publish_state(s, idx);
    if (idx == 0u && !s->dirty_std && !s->dirty_pp8) {
        return;
    }
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
    if (fd < 0) return;
    restore_pp8_tables(fd, s);
    write_owner_marker('P');

    uint32_t ec_pa = tgt ? tgt->ec_gamma_pa : LP->ec_gamma_pa;
    uint32_t fc_pa = tgt ? tgt->fc_gamma_pa : LP->fc_gamma_pa;
    uint32_t a0_pa = tgt ? tgt->color_a0_pa : LP->color_a0_pa;
    uint32_t a1_pa = tgt ? tgt->color_a1_pa : LP->color_a1_pa;
    uint32_t b2_pa = tgt ? tgt->color_b2_pa : LP->color_b2_pa;
    uint32_t cc_pa = tgt ? tgt->cc_tuning_pa : LP->cc_tuning_pa;
    const volatile struct live_movie_target_desc *mt = active_movie_target(s);
    const volatile struct live_liro_cc_target_desc *lc = active_liro_cc_target(s);
    if (idx == 0u) {
        if (lc) lcc_set_bypass(fd, lc);
        write_std_stock_tables(fd, s);
    } else {
        uint32_t p = idx - 1u;
        const volatile int16_t *a0_sim = eb ? eb->a0[p] : LP->a0[p];
        const volatile int16_t *a1_sim = eb ? eb->a1[p] : LP->a1[p];
        const volatile int16_t *b2_sim = eb ? eb->b2[p] : LP->b2[p];
        write_ec_table(fd, ec_pa, active_ec_is_u16(s), eb ? eb->ec[p] : LP->ec[p]);
        write_table(fd, fc_pa, 96, 2, eb ? eb->fc[p] : LP->fc[p]);
        write_table(fd, a0_pa, 9, 2, a0_sim);
        write_table(fd, a1_pa, 9, 2, a1_sim);
        write_table(fd, b2_pa, 9, 2, b2_sim);
        write_std_live_cc(fd, mt, a0_pa, a0_sim, a1_sim, b2_sim);
        int8_t li = LP->lut_idx[idx];
        int refadr_on = (li >= 0 && (uint32_t)li < (uint32_t)LIVE_MAX_LOOKS) ? 1 : 0;
        const volatile uint8_t *lut_ptr = refadr_on ? (eb ? eb->refadr[li] : LP->refadr[li]) : 0;
        if (lc) lcc_publish_slot(fd, s, lc, a0_sim, LP->liro_coef8[p], eb ? eb->ec[p] : LP->ec[p], active_ec_is_u16(s), lut_ptr);
        write_refadr(fd, ref_pa, cc_pa, refadr_on, lut_ptr, cc_off);
        if (mt && pa_in_range(mt->movie_cc_pa)) {
            if (refadr_on) {
                write_movie_lutmode_active(fd, s, mt->movie_cc_pa);
            } else if (s->movie_cc_stock_valid) {
                write_movie_lutmode(fd, mt->movie_cc_pa, s->movie_cc_stock_b0, s->movie_cc_stock_b2);
            }
        }
        cc_want = refadr_on ? 0u : cc_off;
        s->dirty_std = 1u;
    }
    sc3(6, fd, 0, 0);
    verify_cc_write(s, cc_want);
    schedule_drift_check(s, 1u);
}

static int sync_pipeline(volatile struct live_state *s, int apply_on_change) {
    uint8_t np = detect_pipeline(s);
    if (np == s->active_pipe) return 0;
    if (s->active_pipe == LIVE_PIPE_STD && s->idx < LP->n_presets) {
        s->std_idx = (uint8_t)s->idx;
    } else if (s->active_pipe == LIVE_PIPE_PP8 && s->idx < LP->n_presets) {
        s->pp8_idx = (uint8_t)s->idx;
    }
    {
        const volatile struct live_liro_cc_target_desc *lc = active_liro_cc_target(s);
        if (s->dirty_std || s->dirty_pp8 || lc) {
            int fd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
            if (fd >= 0) {
                if (lc) lcc_set_bypass(fd, lc);
                restore_std_tables(fd, s);
                restore_pp8_tables(fd, s);
                sc3(6, fd, 0, 0);
            }
        }
    }
    s->active_pipe = np;
    s->peek_stock = 0u;
    if (np == LIVE_PIPE_STD) {
        s->idx = (s->std_idx < LP->n_presets) ? s->std_idx : 0u;
    } else if (np == LIVE_PIPE_PP8) {
        s->idx = (s->pp8_idx < LP->n_presets) ? s->pp8_idx : 0u;
    }
    log_line("pipe_switch", ((uint32_t)np << 16) | s->idx);
    if (apply_on_change && np != LIVE_PIPE_OTHER_PP &&
        (s->idx != 0u || s->dirty_std || s->dirty_pp8)) {
        apply_preset(s->idx);
    } else if (np == LIVE_PIPE_OTHER_PP || s->idx == 0u) {
        update_status(s, s->idx);
    }
    return 1;
}

/* ---------------- Compact 5x7 uppercase/symbol font & OSD banner ---------------- */

/* 26 letters, 10 digits, then space, &, (, ), /, :, <, >, +, -, . (47 rows). One named object so
 * the packer can exclude it from the RLC1 relocation scan: the glyph bytes are data, and a run of
 * them can otherwise look like a library address (four of them did before this was named). */
__attribute__((section(".rodata.live_font"), used, aligned(4)))
static const uint8_t live_font[47][5] = {
    /* A-Z */
    {0x7e,0x11,0x11,0x11,0x7e}, {0x7f,0x49,0x49,0x49,0x36},
    {0x3e,0x41,0x41,0x41,0x22}, {0x7f,0x41,0x41,0x22,0x1c},
    {0x7f,0x49,0x49,0x49,0x41}, {0x7f,0x09,0x09,0x09,0x01},
    {0x3e,0x41,0x49,0x49,0x7a}, {0x7f,0x08,0x08,0x08,0x7f},
    {0x00,0x41,0x7f,0x41,0x00}, {0x20,0x40,0x41,0x3f,0x01},
    {0x7f,0x08,0x14,0x22,0x41}, {0x7f,0x40,0x40,0x40,0x40},
    {0x7f,0x02,0x0c,0x02,0x7f}, {0x7f,0x04,0x08,0x10,0x7f},
    {0x3e,0x41,0x41,0x41,0x3e}, {0x7f,0x09,0x09,0x09,0x06},
    {0x3e,0x41,0x51,0x21,0x5e}, {0x7f,0x09,0x19,0x29,0x46},
    {0x46,0x49,0x49,0x49,0x31}, {0x01,0x01,0x7f,0x01,0x01},
    {0x3f,0x40,0x40,0x40,0x3f}, {0x1f,0x20,0x40,0x20,0x1f},
    {0x3f,0x40,0x38,0x40,0x3f}, {0x63,0x14,0x08,0x14,0x63},
    {0x07,0x08,0x70,0x08,0x07}, {0x61,0x51,0x49,0x45,0x43},
    /* 0-9 */
    {0x3e,0x51,0x49,0x45,0x3e}, {0x00,0x42,0x7f,0x40,0x00},
    {0x42,0x61,0x51,0x49,0x46}, {0x21,0x41,0x45,0x4b,0x31},
    {0x18,0x14,0x12,0x7f,0x10}, {0x27,0x45,0x45,0x45,0x39},
    {0x3c,0x4a,0x49,0x49,0x30}, {0x01,0x71,0x09,0x05,0x03},
    {0x36,0x49,0x49,0x49,0x36}, {0x06,0x49,0x49,0x29,0x1e},
    /* space, &, (, ), /, :, <, >, +, -, . */
    {0x00,0x00,0x00,0x00,0x00}, {0x36,0x49,0x55,0x22,0x50},
    {0x00,0x1c,0x22,0x41,0x00}, {0x00,0x41,0x22,0x1c,0x00},
    {0x20,0x10,0x08,0x04,0x02}, {0x00,0x36,0x36,0x00,0x00},
    {0x08,0x14,0x22,0x41,0x00}, {0x41,0x22,0x14,0x08,0x00},
    /* '+' is a 5-wide bar at row 3 crossed by a 5-tall bar at column 2; '-' is row 3 only;
     * '.' is the bottom-centre pixel at (column 2, row 6). */
    {0x08,0x08,0x3e,0x08,0x08}, {0x08,0x08,0x08,0x08,0x08},
    {0x00,0x00,0x40,0x00,0x00},
};

/* ASCII -> font row for the punctuation glyphs, with 0 meaning "not punctuation". A data table
 * instead of a switch: clang otherwise turns the if-chain into a pointer switch table whose
 * R_ARM_ABS32 entries the SMOD v2 reloc checker rejects (the font bytes are data, not code). */
__attribute__((section(".rodata.live_font_index"), used, aligned(4)))
static const uint8_t glyph_punct[128] = {
    ['&'] = 37, ['('] = 38, [')'] = 39, ['/'] = 40, [':'] = 41,
    ['<'] = 42, ['>'] = 43, ['+'] = 44, ['-'] = 45, ['.'] = 46,
};

static const uint8_t *glyph5x7(char c) {
    uint32_t idx = 36u; /* space */
    if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
    if (c >= 'A' && c <= 'Z') {
        idx = (uint32_t)(c - 'A');
    } else if (c >= '0' && c <= '9') {
        idx = 26u + (uint32_t)(c - '0');
    } else {
        uint32_t u = (uint8_t)c;
        if (u < 128u && glyph_punct[u] != 0u) idx = glyph_punct[u];
    }
    return live_font[idx];
}

struct osd_canvas {
    volatile uint16_t *fb16;
    volatile uint32_t *fb32;
    uint8_t tiled;
    uint8_t flip;
    uint8_t fmt32;
};

static inline void osd_put_px(const struct osd_canvas *cv, uint32_t x, uint32_t y, uint16_t col) {
    if (x >= OSD_W || y >= OSD_H) return;
    if (!cv->tiled) {
        cv->fb16[y * OSD_W + x] = col;
        return;
    }
    uint32_t sy = cv->flip ? (OSD_H - 1u - y) : y;
    uint32_t lx = x & 7u;
    uint32_t ly = sy & 7u;
    uint32_t m = (lx & 1u) | ((ly & 1u) << 1)
               | ((lx & 2u) << 1) | ((ly & 2u) << 2)
               | ((lx & 4u) << 2) | ((ly & 4u) << 3);
    uint32_t idx = (((sy >> 3) * (OSD_W >> 3) + (x >> 3)) << 6) | m;
    if (cv->fmt32) {
        uint32_t r = ((col >> 12) & 0xfu) * 0x11u;
        uint32_t g = ((col >>  8) & 0xfu) * 0x11u;
        uint32_t b = ((col >>  4) & 0xfu) * 0x11u;
        uint32_t a = ( col        & 0xfu) * 0x11u;
        cv->fb32[idx] = (r << 24) | (g << 16) | (b << 8) | a;
    } else {
        cv->fb16[idx] = col;
    }
}

static void osd_clear_rect(const struct osd_canvas *cv, uint32_t x0, uint32_t y0,
                           uint32_t w, uint32_t h) {
    if (x0 >= OSD_W || y0 >= OSD_H) return;
    if (w > OSD_W - x0) w = OSD_W - x0;
    if (h > OSD_H - y0) h = OSD_H - y0;
    if (w == 0u || h == 0u) return;
    if (!cv->tiled && (x0 & 1u) == 0u && (w & 1u) == 0u) {
        for (uint32_t y = y0; y < y0 + h; y++) {
            volatile uint32_t *row32 = (volatile uint32_t *)(cv->fb16 + y * OSD_W + x0);
            for (uint32_t i = 0u; i < (w >> 1); i++) {
                row32[i] = 0u;
            }
        }
        return;
    }
    if (!cv->tiled) {
        for (uint32_t y = y0; y < y0 + h; y++) {
            for (uint32_t x = x0; x < x0 + w; x++) {
                cv->fb16[y * OSD_W + x] = 0u;
            }
        }
        return;
    }
    uint32_t x1 = x0 + w;
    uint32_t y1 = y0 + h;
    uint32_t sy0 = cv->flip ? (OSD_H - y1) : y0;
    uint32_t sy1 = cv->flip ? (OSD_H - y0) : y1;
    uint32_t ty0 = sy0 >> 3;
    uint32_t ty1 = (sy1 - 1u) >> 3;
    uint32_t tx0 = x0 >> 3;
    uint32_t tx1 = (x1 - 1u) >> 3;
    for (uint32_t ty = ty0; ty <= ty1; ty++) {
        uint32_t by0 = ty << 3;
        for (uint32_t tx = tx0; tx <= tx1; tx++) {
            uint32_t bx0 = tx << 3;
            uint32_t tile_base = (ty * (OSD_W >> 3) + tx) << 6;
            if (bx0 >= x0 && bx0 + 8u <= x1 && by0 >= sy0 && by0 + 8u <= sy1) {
                uint32_t words = cv->fmt32 ? 64u : 32u;
                volatile uint32_t *dst = cv->fmt32
                    ? (cv->fb32 + tile_base)
                    : (volatile uint32_t *)(cv->fb16 + tile_base);
                for (uint32_t i = 0u; i < words; i++) dst[i] = 0u;
            } else {
                uint32_t lx0 = (x0 > bx0) ? (x0 - bx0) : 0u;
                uint32_t lx1 = (x1 < bx0 + 8u) ? (x1 - bx0) : 8u;
                uint32_t ly0 = (sy0 > by0) ? (sy0 - by0) : 0u;
                uint32_t ly1 = (sy1 < by0 + 8u) ? (sy1 - by0) : 8u;
                for (uint32_t ly = ly0; ly < ly1; ly++) {
                    uint32_t my = ((ly & 1u) << 1) | ((ly & 2u) << 2) | ((ly & 4u) << 3);
                    for (uint32_t lx = lx0; lx < lx1; lx++) {
                        uint32_t mx = (lx & 1u) | ((lx & 2u) << 1) | ((lx & 4u) << 2);
                        uint32_t idx = tile_base | mx | my;
                        if (cv->fmt32) cv->fb32[idx] = 0u;
                        else cv->fb16[idx] = 0u;
                    }
                }
            }
        }
    }
}

/* 16:9-compensated typography: the 640x480 (4:3) OSD plane stretches 1.333x horizontally on the
 * widescreen rear LCD. `draw_char_tall` renders 5x14 (7px advance) with a 1px dark drop-shadow;
 * `draw_char_hero` renders 8x21 (column widths [2,1,2,1,2] x 3px rows, 10px advance) so vertical
 * and horizontal strokes match in physical thickness on the 16:9 panel. */
static void draw_char_tall(const struct osd_canvas *cv, uint32_t x, uint32_t y, char c, uint16_t col) {
    const uint8_t *g = glyph5x7(c);
    for (uint32_t cx = 0; cx < 5u; cx++) {
        uint8_t bits = g[cx];
        for (uint32_t ry = 0; ry < 7u; ry++) {
            if (!((bits >> ry) & 1u)) continue;
            uint32_t px = x + cx;
            uint32_t py = y + ry * 2u;
            osd_put_px(cv, px + 1u, py + 1u, 0x000Du);
            osd_put_px(cv, px + 1u, py + 2u, 0x000Du);
        }
    }
    for (uint32_t cx = 0; cx < 5u; cx++) {
        uint8_t bits = g[cx];
        for (uint32_t ry = 0; ry < 7u; ry++) {
            if (!((bits >> ry) & 1u)) continue;
            uint32_t px = x + cx;
            uint32_t py = y + ry * 2u;
            osd_put_px(cv, px, py, col);
            osd_put_px(cv, px, py + 1u, col);
        }
    }
}

static void draw_char_hero(const struct osd_canvas *cv, uint32_t x, uint32_t y, char c, uint16_t col) {
    const uint8_t *g = glyph5x7(c);
    for (uint32_t cx = 0; cx < 5u; cx++) {
        uint8_t bits = g[cx];
        uint32_t ox = cx + ((cx + 1u) >> 1);
        uint32_t cw = (cx & 1u) ? 1u : 2u;
        for (uint32_t ry = 0; ry < 7u; ry++) {
            if (!((bits >> ry) & 1u)) continue;
            uint32_t py = y + ry * 3u;
            for (uint32_t dy = 0; dy < 3u; dy++) {
                for (uint32_t dx = 0; dx < cw; dx++) {
                    osd_put_px(cv, x + ox + dx + 1u, py + dy + 1u, 0x000Eu);
                }
            }
        }
    }
    for (uint32_t cx = 0; cx < 5u; cx++) {
        uint8_t bits = g[cx];
        uint32_t ox = cx + ((cx + 1u) >> 1);
        uint32_t cw = (cx & 1u) ? 1u : 2u;
        for (uint32_t ry = 0; ry < 7u; ry++) {
            if (!((bits >> ry) & 1u)) continue;
            uint32_t py = y + ry * 3u;
            for (uint32_t dy = 0; dy < 3u; dy++) {
                for (uint32_t dx = 0; dx < cw; dx++) {
                    osd_put_px(cv, x + ox + dx, py + dy, col);
                }
            }
        }
    }
}

static void draw_text_tall(const struct osd_canvas *cv, uint32_t x, uint32_t y, uint32_t max_w,
                           const char *text, uint16_t col) {
    for (uint32_t i = 0; text[i] && i * 7u + 6u <= max_w; i++) {
        draw_char_tall(cv, x + i * 7u, y, text[i], col);
    }
}

static void draw_text_hero_clip(const struct osd_canvas *cv, uint32_t x, uint32_t y, uint32_t max_w,
                                const char *text, uint16_t col) {
    for (uint32_t i = 0; text[i] && i * 10u + 9u <= max_w; i++) {
        draw_char_hero(cv, x + i * 10u, y, text[i], col);
    }
}

static uint32_t str_len_max(const char *s, uint32_t cap) {
    uint32_t n = 0u;
    while (n < cap && s[n]) n++;
    return n;
}

static void draw_text_tall_center(const struct osd_canvas *cv, uint32_t x0, uint32_t w, uint32_t y,
                                  const char *text, uint16_t col) {
    uint32_t max_chars = (w > 8u) ? ((w - 8u) / 7u) : 1u;
    uint32_t len = str_len_max(text, max_chars);
    uint32_t tw = len ? (len * 7u - 1u) : 0u;
    uint32_t tx = x0 + (w > tw ? (w - tw) / 2u : 4u);
    draw_text_tall(cv, tx, y, w - 6u, text, col);
}

/* 5 category RGBA4444 themes (0xRGBA): [0]=fill, [1]=border, [2]=top_accent, [3]=text. */
static void cat_palette(uint32_t cat, uint16_t out[4]) {
    if (cat == 1u) {        /* B&W / Monochrome */
        out[0] = 0x111Eu; out[1] = 0xFFFFu; out[2] = 0xEEEFu; out[3] = 0xFFFFu;
    } else if (cat == 2u) { /* Fuji Classic (warm amber/gold) */
        out[0] = 0x321Eu; out[1] = 0xFA2Fu; out[2] = 0xFC4Fu; out[3] = 0xFFFFu;
    } else if (cat == 3u) { /* Fuji Modern / Cinema (cool teal/cyan) */
        out[0] = 0x123Eu; out[1] = 0x3CDFu; out[2] = 0x6EFFu; out[3] = 0xFFFFu;
    } else if (cat == 4u) { /* Analog Film (copper/terracotta) */
        out[0] = 0x311Eu; out[1] = 0xF73Fu; out[2] = 0xF95Fu; out[3] = 0xFFFFu;
    } else {                /* Stock (Off) */
        out[0] = 0x222Du; out[1] = 0xAAAFu; out[2] = 0xCCCFu; out[3] = 0xFFFFu;
    }
}

static uint32_t slot_cat(uint32_t idx) {
    if (idx == 0u || idx >= (uint32_t)LIVE_MAX_SLOTS) return 0u;
    uint8_t c = LP->categories[idx];
    return c <= 4u ? (uint32_t)c : 2u;
}

static void draw_chamfer_box(const struct osd_canvas *cv, uint32_t x0, uint32_t y0,
                             uint32_t w, uint32_t h, uint16_t fill,
                             uint16_t border, uint16_t accent, int top_bar) {
    if (w < 6u || h < 4u) return;
    for (uint32_t dy = 0; dy < h; dy++) {
        uint32_t y = y0 + dy;
        if (dy == 0u || dy + 1u == h) {
            for (uint32_t dx = 2u; dx + 2u < w; dx++) osd_put_px(cv, x0 + dx, y, border);
        } else if (dy == 1u || dy + 2u == h) {
            uint16_t ic = (top_bar && dy == 1u) ? accent : fill;
            osd_put_px(cv, x0 + 1u, y, border);
            for (uint32_t dx = 2u; dx + 2u < w; dx++) osd_put_px(cv, x0 + dx, y, ic);
            osd_put_px(cv, x0 + w - 2u, y, border);
        } else {
            uint16_t ic = (top_bar && dy <= 3u) ? accent : fill;
            osd_put_px(cv, x0, y, border);
            for (uint32_t dx = 1u; dx + 1u < w; dx++) osd_put_px(cv, x0 + dx, y, ic);
            osd_put_px(cv, x0 + w - 1u, y, border);
        }
    }
}

static void copy_slot_name(uint32_t idx, char *buf, uint32_t cap) {
    const volatile char *src = (idx == 0u) ? (const volatile char *)"STOCK (OFF)" : LP->names[idx];
    uint32_t i = 0u;
    for (; i + 1u < cap && src[i]; i++) buf[i] = src[i];
    buf[i] = '\0';
}

static void clear_ribbon_region(const struct osd_canvas *cv) {
    osd_clear_rect(cv, RIBBON_X, RIBBON_Y, RIBBON_W, RIBBON_H);
    osd_clear_rect(cv, BADGE_X, BADGE_Y, BADGE_FULL_W, BADGE_H);
}

static void clear_badge_tail(volatile uint16_t *fb) {
    if (!fb) return;
    struct osd_canvas cv = { fb, (volatile uint32_t *)fb, 0u, 0u, 0u };
    osd_clear_rect(&cv, BADGE_X + BADGE_COMPACT_W, BADGE_Y,
                   BADGE_FULL_W - BADGE_COMPACT_W, BADGE_H);
}

static char upper_ch(char c) {
    return (c >= 'a' && c <= 'z') ? (char)(c - ('a' - 'A')) : c;
}

/* Build a 3-char uppercase abbreviation from a preset name:
 *   - 3+ words ("Eterna Bleach Bypass") -> initials ("EBB")
 *   - 2 words  ("Classic Chrome", "Gold 200") -> w1[0] + w2[0..1] ("CCH", "G20")
 *   - 1 word   ("Acros", "ETERNA") -> w1[0..2] ("ACR", "ETE") */
static void make_short_code(const volatile char *src, char out[4]) {
    char w[3][8];
    uint32_t wlen[3] = {0u, 0u, 0u};
    uint32_t nw = 0u;
    int in_w = 0;
    for (uint32_t i = 0u; i < 16u && src[i]; i++) {
        char c = src[i];
        if (c == ' ' || c == '-' || c == '_') {
            in_w = 0;
            continue;
        }
        if (!in_w) {
            if (nw >= 3u) break;
            in_w = 1;
            nw++;
        }
        uint32_t wi = nw - 1u;
        if (wlen[wi] < 7u) w[wi][wlen[wi]++] = upper_ch(c);
    }
    uint32_t n = 0u;
    if (nw >= 3u) {
        out[n++] = w[0][0];
        out[n++] = w[1][0];
        out[n++] = w[2][0];
    } else if (nw == 2u) {
        out[n++] = w[0][0];
        if (wlen[1] >= 1u) out[n++] = w[1][0];
        if (wlen[1] >= 2u) out[n++] = w[1][1];
        else if (wlen[0] >= 2u) out[n++] = w[0][1];
    } else if (nw == 1u) {
        for (uint32_t j = 0u; j < wlen[0] && n < 3u; j++) out[n++] = w[0][j];
    }
    if (n == 0u) {
        out[0] = 'F'; out[1] = 'S'; out[2] = '\0';
    } else {
        out[n] = '\0';
    }
}

static void draw_corner_pill(const struct osd_canvas *cv, uint32_t idx, uint8_t pipe, uint16_t intro_frames) {
    uint16_t pal[4];
    cat_palette(slot_cat(idx), pal);
    /* Force full opacity (alpha 0xF) on the bottom-left pill so it always sits cleanly
     * in the forefront of the GUI without underlying HUD elements bleeding through. */
    uint16_t fill = (uint16_t)((pal[0] & 0xFFF0u) | 0x000Fu);

    if (pipe == LIVE_PIPE_OTHER_PP) {
        draw_chamfer_box(cv, BADGE_X, BADGE_Y, BADGE_COMPACT_W, BADGE_H,
                         0x210Fu, 0xFA2Fu, 0xFC4Fu, 1);
        draw_text_tall_center(cv, BADGE_X, BADGE_COMPACT_W, BADGE_Y + 13u, "PP BYP", 0xFFFFu);
        return;
    }

    if (idx == 0u && intro_frames < LIVE_INTRO_FRAMES) {
        /* Prominent forefront button during initial intro window before selecting a profile:
         * wide, bright high-contrast border + filled tag chip, auto-shrinking to compact 68x38
         * after LIVE_INTRO_FRAMES frames. */
        uint16_t bdr = (pipe == LIVE_PIPE_PP8) ? 0x3CDFu : 0xFC4Fu;
        uint16_t acc = (pipe == LIVE_PIPE_PP8) ? 0x6EFFu : 0xFE6Fu;
        uint16_t tag_fill = (pipe == LIVE_PIPE_PP8) ? 0x3CDFu : 0xFA2Fu;
        uint16_t tag_txt = 0x000Fu;
        const char *tag = (pipe == LIVE_PIPE_PP8) ? "P8" : "FS";
        const char *msg = (pipe == LIVE_PIPE_PP8) ? "S-LOG3" : "FILM SIM";
        draw_chamfer_box(cv, BADGE_X, BADGE_Y, BADGE_FULL_W, BADGE_H,
                         0x112Fu, bdr, acc, 1);
        draw_chamfer_box(cv, BADGE_X + 5u, BADGE_Y + 7u, 28u, 25u,
                         tag_fill, acc, acc, 0);
        draw_text_tall_center(cv, BADGE_X + 5u, 28u, BADGE_Y + 13u, tag, tag_txt);
        draw_text_tall(cv, BADGE_X + 39u, BADGE_Y + 13u, BADGE_FULL_W - 44u, msg, 0xFFFFu);
        return;
    }

    /* Compact contracted pill: "<idx> <3-letter abbr>" or "0 FS"/"0 P8" inside 68x38. */
    uint16_t bdr = (pipe == LIVE_PIPE_PP8) ? 0x3CDFu : pal[1];
    uint16_t acc = (pipe == LIVE_PIPE_PP8) ? 0x6EFFu : pal[2];
    if (pipe == LIVE_PIPE_PP8) fill = 0x123Fu;
    char lbl[10];
    if (idx == 0u) {
        const char *tag = (pipe == LIVE_PIPE_PP8) ? "0 P8" : "0 FS";
        uint32_t i = 0u;
        for (; tag[i] && i < 8u; i++) lbl[i] = tag[i];
        lbl[i] = '\0';
    } else {
        char code[4];
        make_short_code(LP->names[idx], code);
        uint32_t pos = 0u;
        if (idx >= 10u) {
            lbl[pos++] = (char)('0' + (idx / 10u));
            lbl[pos++] = (char)('0' + (idx % 10u));
        } else {
            lbl[pos++] = (char)('0' + idx);
        }
        lbl[pos++] = ' ';
        for (uint32_t i = 0u; code[i] && pos < 8u; i++) lbl[pos++] = code[i];
        lbl[pos] = '\0';
    }
    draw_chamfer_box(cv, BADGE_X, BADGE_Y, BADGE_COMPACT_W, BADGE_H,
                     fill, bdr, acc, 1);
    draw_text_tall_center(cv, BADGE_X, BADGE_COMPACT_W, BADGE_Y + 13u, lbl, 0xFFFFu);
}

static void draw_pipe_chip(const struct osd_canvas *cv, const volatile struct live_state *s,
                           uint8_t pipe, uint8_t ovr) {
    if (!has_pp8_target(s)) return;
    uint16_t fill, border, accent;
    const char *lbl;
    if (pipe == LIVE_PIPE_PP8) {
        fill = 0x124Eu;
        border = ovr ? 0xFFFFu : 0x3CDFu;
        accent = 0x6EFFu;
        lbl = (ovr == LIVE_PIPE_OVR_PP8) ? "M:PP8" : "A:PP8";
    } else if (pipe == LIVE_PIPE_OTHER_PP) {
        fill = 0x210Eu;
        border = 0xFA2Fu;
        accent = 0xFC4Fu;
        lbl = "A:BYP";
    } else {
        fill = ovr ? 0x234Eu : 0x112Du;
        border = ovr ? 0xFFFFu : 0xAAAFu;
        accent = 0xCCCFu;
        lbl = (ovr == LIVE_PIPE_OVR_STD) ? "M:STD" : "A:STD";
    }
    draw_chamfer_box(cv, 76u, 193u, 68u, 24u, fill, border, accent, 0);
    draw_text_tall_center(cv, 76u, 68u, 198u, lbl, 0xFFFFu);
}

static void draw_calibration_banner(const struct osd_canvas *cv, uint32_t idx, uint32_t n) {
    const uint32_t bx = 190u, by = 216u, bw = 260u, bh = 48u;
    draw_chamfer_box(cv, bx, by, bw, bh, 0x123Eu, 0x3CDFu, 0x6EFFu, 1);
    draw_text_tall_center(cv, bx, bw, by + 8u, "CALIBRATION TEST RUNNING", 0x6EFFu);
    char line[36];
    const char *pfx = "LOOK ";
    uint32_t pos = 0u;
    for (uint32_t i = 0u; pfx[i]; i++) line[pos++] = pfx[i];
    if (idx >= 10u) line[pos++] = (char)('0' + (idx / 10u));
    line[pos++] = (char)('0' + (idx % 10u));
    line[pos++] = '/';
    uint32_t tot = (n > 0u) ? (n - 1u) : 0u;
    if (tot >= 10u) line[pos++] = (char)('0' + (tot / 10u));
    line[pos++] = (char)('0' + (tot % 10u));
    line[pos++] = ':';
    line[pos++] = ' ';
    char nm[16];
    copy_slot_name(idx, nm, sizeof(nm));
    for (uint32_t i = 0u; nm[i] && pos + 1u < (uint32_t)sizeof(line); i++) line[pos++] = nm[i];
    line[pos] = '\0';
    draw_text_tall_center(cv, bx, bw, by + 26u, line, 0xFFFFu);
}

static void render_ribbon_to_canvas(const struct osd_canvas *cv, volatile struct live_state *s, int mode) {
    /* mode: 0 = full ribbon, 1 = clear all, 2 = clear ribbon + draw corner pill, 3 = corner pill only */
    if (!cv->fb16) return;
    uint32_t n = LP->n_presets;
    if (n < 2u || n > (uint32_t)LIVE_MAX_SLOTS) return;
    uint32_t idx = s->idx;
    if (idx >= n) return;
    uint8_t pipe = s->active_pipe;
    uint8_t ovr = s->pipe_override;
    uint8_t peek = s->peek_stock;
    uint8_t go = s->grain_override < 6u ? s->grain_override : 0u;
    uint8_t ho = s->hal_override < 5u ? s->hal_override : 0u;
    uint16_t intro_frames = live_ext_ptr(s)->intro_frames;
    int cal_active = (s->remote_ctrl != 0u || TEST_ACTIVE(live_ext_ptr(s)) == 1u);
    if (mode == 3) {
        draw_corner_pill(cv, idx, pipe, intro_frames);
        if (cal_active) draw_calibration_banner(cv, idx, n);
        return;
    }
    if (mode == 1 || mode == 2 || pipe == LIVE_PIPE_OTHER_PP) {
        clear_ribbon_region(cv);
    }
    if (mode == 1) return;

    if (mode == 2) {
        draw_corner_pill(cv, idx, pipe, intro_frames);
        if (cal_active) draw_calibration_banner(cv, idx, n);
        return;
    }

    if (pipe == LIVE_PIPE_OTHER_PP) {
        draw_pipe_chip(cv, s, pipe, ovr);
        draw_chamfer_box(cv, 200u, 222u, 236u, 44u, 0x210Eu, 0xFA2Fu, 0xFC4Fu, 1);
        draw_text_tall_center(cv, 200u, 236u, 229u, "PP BYPASS (OTHER PP)", 0xFFFFu);
        draw_text_tall_center(cv, 200u, 236u, 247u, "TAP A:BYP FOR S-LOG3", 0xFD8Fu);
        return;
    }

    uint32_t cur = peek ? 0u : idx;
    uint32_t prev = (idx == 0u) ? (n - 1u) : (idx - 1u);
    uint32_t next = (idx + 1u >= n) ? 0u : (idx + 1u);

    /* Row 2: Left & right neighbor cards (y=226..262), center active hero card (y=222..266) */
    uint16_t pal_l[4], pal_c[4], pal_r[4];
    cat_palette(slot_cat(prev), pal_l);
    cat_palette(slot_cat(cur), pal_c);
    cat_palette(slot_cat(next), pal_r);

    char name_l[18], name_c[18], name_r[18];
    copy_slot_name(prev, name_l, sizeof(name_l));
    copy_slot_name(cur, name_c, sizeof(name_c));
    copy_slot_name(next, name_r, sizeof(name_r));

    draw_chamfer_box(cv, 76u, 226u, 118u, 36u, 0x112Du, pal_l[1], pal_l[2], 1);
    draw_text_tall_center(cv, 76u, 118u, 238u, name_l, 0xDDDFu);

    draw_chamfer_box(cv, 200u, 222u, 236u, 44u, pal_c[0], pal_c[1], pal_c[2], 1);
    uint32_t clen = str_len_max(name_c, 16u);
    uint32_t tw = clen ? (clen * 10u - 2u) : 0u;
    uint32_t cx = 200u + (236u > tw ? (236u - tw) / 2u : 6u);
    draw_text_hero_clip(cv, cx, 235u, 224u, name_c, pal_c[3]);

    draw_chamfer_box(cv, 442u, 226u, 118u, 36u, 0x112Du, pal_r[1], pal_r[2], 1);
    draw_text_tall_center(cv, 442u, 118u, 238u, name_r, 0xDDDFu);

    /* Row 1: Top Quick-Chip Bar (y=193..217) */
    draw_pipe_chip(cv, s, pipe, ovr);
    if (pipe == LIVE_PIPE_PP8) {
        draw_chamfer_box(cv, 152u, 193u, 112u, 24u, 0x123Eu, 0x3CDFu, 0x6EFFu, 0);
        draw_text_tall_center(cv, 152u, 112u, 198u, "PP8 S-LOG3", 0xFFFFu);
    } else {
        static const char g_lbl[6][8] = { "GRN:REC", "GRN:OFF", "GRN:W-S", "GRN:W-L", "GRN:S-S", "GRN:S-L" };
        static const char h_lbl[5][8] = { "HAL:REC", "HAL:OFF", "HAL:35M", "HAL:REM", "HAL:16M" };
        draw_chamfer_box(cv, 152u, 193u, 84u, 24u, go ? 0x234Eu : 0x112Du, pal_c[1], pal_c[2], 0);
        draw_text_tall_center(cv, 152u, 84u, 198u, g_lbl[go], 0xFFFFu);
        draw_chamfer_box(cv, 244u, 193u, 84u, 24u, ho ? 0x234Eu : 0x112Du, pal_c[1], pal_c[2], 0);
        draw_text_tall_center(cv, 244u, 84u, 198u, h_lbl[ho], 0xFFFFu);
    }
    draw_chamfer_box(cv, 496u, 193u, 64u, 24u, peek ? 0xFA2Fu : 0x112Du,
                     peek ? 0xFFFFu : 0xEEEFu, 0xFFFFu, 0);
    draw_text_tall_center(cv, 496u, 64u, 198u, peek ? "STK" : "A/B", peek ? 0x000Fu : 0xFFFFu);

    /* Row 3: 5-Category Segmented Jump Bar at y=271..281 (x=242, 274, 306, 338, 370; w=24) */
    uint32_t active_cat = slot_cat(cur);
    for (uint32_t c = 0; c < 5u; c++) {
        uint16_t dpal[4];
        cat_palette(c, dpal);
        uint32_t dx0 = 242u + c * 32u;
        uint16_t dfill = (c == active_cat) ? dpal[2] : 0x223Cu;
        uint16_t dbdr = (c == active_cat) ? 0xFFFFu : dpal[1];
        draw_chamfer_box(cv, dx0, 271u, 24u, 10u, dfill, dbdr, dpal[2], 0);
    }
}

static void render_ribbon_to(uint32_t addr, volatile struct live_state *s, int mode) {
    if (!addr) return;
    struct osd_canvas cv = {
        (volatile uint16_t *)(uintptr_t)addr,
        (volatile uint32_t *)(uintptr_t)addr,
        0u, 0u, 0u,
    };
    render_ribbon_to_canvas(&cv, s, mode);
}

static void render_all_targets(volatile struct live_state *s, int mode) {
    /* Refresh /proc/self/maps before writing from event/touch handlers so mode transitions
     * that unmap Stills OSD A/B or Video dynamic planes can never dereference a stale VA. */
    find_osd_maps(s);
    volatile struct live_ext *ext = live_ext_ptr(s);
    if (s->osd_a) render_ribbon_to(s->osd_a, s, mode);
    if (s->osd_b) render_ribbon_to(s->osd_b, s, mode);
    for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
        uint32_t va = ext->dyn_osd_va[k];
        if (!va || va == s->osd_a || va == s->osd_b) continue;
        int dup = 0;
        for (uint32_t j = 0u; j < k; j++) {
            if (ext->dyn_osd_va[j] == va) {
                dup = 1;
                break;
            }
        }
        if (!dup) render_ribbon_to(va, s, mode);
    }
    /* Do not call live_pa_to_va_slot on cached ext->ppf_painted_pa (asserts MA_ErrNone if freed). */
    __asm__ volatile("dsb" ::: "memory");
    s->osd_dirty = 0u;
}

static void draw_banner(volatile struct live_state *s) {
    if (!is_live_view_active(s, 1)) return;
    render_all_targets(s, 0);
}

static void draw_corner_badge(volatile struct live_state *s) {
    if (!is_live_view_active(s, 1)) return;
    render_all_targets(s, 2);
}

static void clear_banner(volatile struct live_state *s) {
    render_all_targets(s, 1);
}

extern void live_original_render_end(void *cmd, const void *records, int count)
    __attribute__((visibility("hidden")));
extern uint32_t live_original_ppf_submit(void *job)
    __attribute__((visibility("hidden")));

static void live_ppf_body(void *job) {
    volatile struct live_state *s = LIVE_STATE;
    if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) != LIVE_MAGIC ||
        (uintptr_t)job < 0x00100000u || (((uintptr_t)job & 3u) != 0u)) {
        return;
    }
    uint32_t pa_to_va_fn = live_pa_to_va_slot;
    if (pa_to_va_fn < 0x00100000u || (pa_to_va_fn & 1u) == 0u) {
        return;
    }
    const volatile uint32_t *j = (const volatile uint32_t *)job;
    uint32_t src_pa = j[0];
    uint32_t dst_pa = j[1];
    uint32_t flags  = j[5];
    uint32_t in_w   = j[6];
    uint32_t in_h   = j[7];
    uint32_t out_w  = j[8];
    uint32_t out_h  = j[9];
    uint32_t ifmt   = (flags >> 8) & 7u;
    uint32_t ofmt   = (flags >> 12) & 7u;
    if ((flags & 0x0Au) != 0u || in_w != OSD_W || in_h != OSD_H ||
        out_w != OSD_W || out_h != OSD_H || src_pa == 0u || dst_pa == 0u ||
        ofmt != 4u || (ifmt != 4u && ifmt != 0u)) {
        return;
    }
    if (!live_trylock(s)) {
        return;
    }
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint32_t pa_a = active_osd_a_pa(s);
    uint32_t pa_b = active_osd_b_pa(s);
    int is_stills = (dst_pa == pa_a || dst_pa == pa_b);
    int is_dyn = 0;
    if (!is_stills) {
        for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
            if (ext->dyn_osd_pa[k] == dst_pa) {
                is_dyn = 1;
                break;
            }
        }
    }
    if (!is_stills && !is_dyn) {
        live_unlock(s);
        return;
    }
    int lv = query_live_view_state(s);
    uint32_t armed = s->armed;
    int allow = (armed != LIVE_DISARMED_BY_PLAYBACK) &&
                ((lv == 1) || (lv < 0 && !s->menu_hidden));
    uint32_t n_presets = LP->n_presets;
    if (!allow || n_presets < 2u || n_presets > (uint32_t)LIVE_MAX_SLOTS || s->idx >= n_presets) {
        ext->tiled_drawn_mask = 0u;
        live_unlock(s);
        return;
    }
    if (armed == 0u && !s->menu_hidden && lv == 1) {
        tick_test_mode(s);
    }
    if (tick_key_modal(s, 0)) {
        armed = s->armed;
    }
    int cal_active = (s->remote_ctrl != 0u || TEST_ACTIVE(ext) == 1u);
    int mode = (armed == LIVE_ARMED) ? 0 : 3;
    uint32_t src_va = ((uint32_t (*)(uint32_t))(uintptr_t)pa_to_va_fn)(src_pa);
    if (src_va < 0x00100000u || (src_va & 3u) != 0u) {
        live_unlock(s);
        return;
    }
    struct osd_canvas cv = {
        (volatile uint16_t *)(uintptr_t)src_va,
        (volatile uint32_t *)(uintptr_t)src_va,
        1u,
        (uint8_t)(flags & 1u),
        (uint8_t)(ifmt == 0u),
    };
    if (src_pa != ext->ppf_last_src_pa) {
        ext->ppf_last_src_pa = src_pa;
        ext->tiled_drawn_mask = 0u;
    }
    if (armed == 0u && !s->menu_hidden && s->idx == 0u && ext->intro_frames < LIVE_INTRO_FRAMES) {
        ext->intro_frames++;
    }
    int wide_badge = (mode == 3 && s->idx == 0u && ext->intro_frames < LIVE_INTRO_FRAMES &&
                      s->active_pipe != LIVE_PIPE_OTHER_PP);
    if ((ext->tiled_drawn_mask & 4u) && mode != 0 && !cal_active) {
        osd_clear_rect(&cv, RIBBON_X, RIBBON_Y, RIBBON_W, RIBBON_H);
        ext->tiled_drawn_mask &= (uint8_t)~0x0Cu;
    }
    if (mode == 0 && s->active_pipe == LIVE_PIPE_PP8 && (ext->tiled_drawn_mask & 8u)) {
        osd_clear_rect(&cv, 264u, 193u, 64u, 24u);
        ext->tiled_drawn_mask &= (uint8_t)~0x08u;
    }
    if ((ext->tiled_drawn_mask & 2u) && !wide_badge) {
        osd_clear_rect(&cv, BADGE_X + BADGE_COMPACT_W, BADGE_Y,
                       BADGE_FULL_W - BADGE_COMPACT_W, BADGE_H);
        ext->tiled_drawn_mask &= (uint8_t)~0x02u;
    }
    if (mode == 0 && (ext->tiled_drawn_mask & 1u)) {
        osd_clear_rect(&cv, BADGE_X, BADGE_Y, BADGE_FULL_W, BADGE_H);
        ext->tiled_drawn_mask &= (uint8_t)~0x03u;
    }
    render_ribbon_to_canvas(&cv, s, mode);
    if (mode == 0) {
        ext->tiled_drawn_mask = (uint8_t)(4u | (s->active_pipe == LIVE_PIPE_STD ? 8u : 0u));
    } else {
        ext->tiled_drawn_mask = (uint8_t)(1u | (wide_badge ? 2u : 0u) | (cal_active ? 4u : 0u));
    }
    __asm__ volatile("dsb" ::: "memory");
    ext->ppf_painted_pa = dst_pa;
    ext->ppf_hook_seen = 1u;
    uint8_t lbit = is_stills ? 1u : 2u;
    if ((ext->ppf_logged_mask & lbit) == 0u) {
        ext->ppf_logged_mask |= lbit;
        log_line("ppf_hit", dst_pa);
    }
    live_unlock(s);
}

__attribute__((section(".text.arri_life"), used))
uint32_t live_ppf_hook(void *job) {
    live_ppf_body(job);
    return live_original_ppf_submit(job);
}

__attribute__((section(".text.arri_life"), used))
void live_bus_ppf_cb(void *job, void *user) {
    (void)user;
    live_ppf_body(job);
}

static void live_render_body(void *cmd, const void *records, int count) {
    (void)cmd;
    volatile struct live_state *s = LIVE_STATE;
    uint32_t pas[4];
    int n_pas = 0;
    if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) != LIVE_MAGIC) return;
    s->render_hook_seen = 1u;
    if ((uintptr_t)records >= 0x00100000u && (((uintptr_t)records & 3u) == 0u) && count > 0) {
        int lim = count > 8 ? 8 : count;
        for (int i = 0; i < lim && n_pas < 4; i++) {
            uintptr_t rec = (uintptr_t)records + (uint32_t)i * 32u;
            /* SetData_Image_SizeV (+8) and SetData_Image_SizeH (+10) carry the source
             * OSD surface dimensions (640x480); +4/+6 are the scaled display target box,
             * which shrinks to a 16:9 letterbox in Video mode. */
            uint16_t src_h = *(const volatile uint16_t *)(rec + 8u);
            uint16_t src_w = *(const volatile uint16_t *)(rec + 10u);
            int16_t  rec_fmt = *(const volatile int16_t *)(rec + 12u);
            uint32_t pa = *(const volatile uint32_t *)(rec + 20u);
            if (rec_fmt == 2 && src_w == (uint16_t)OSD_W && src_h == (uint16_t)OSD_H && pa != 0u) {
                pas[n_pas++] = pa;
            }
        }
    }
    /* Paint BEFORE original render_end so our overlay + dsb are committed in RAM
     * before Sony submits the buffer to osd_pin / VPH display scanout. */
    if (n_pas > 0 && live_trylock(s)) {
        int lv = query_live_view_state(s);
        uint32_t armed = s->armed;
        int allow = (armed != LIVE_DISARMED_BY_PLAYBACK) &&
                    ((lv == 1) || (lv < 0 && !s->menu_hidden));
        uint32_t n_presets = LP->n_presets;
        volatile struct live_ext *ext = live_ext_ptr(s);
        if (allow && n_presets >= 2u && n_presets <= (uint32_t)LIVE_MAX_SLOTS && s->idx < n_presets) {
            if (tick_key_modal(s, 0)) {
                armed = s->armed;
            }
            int mode = (armed == LIVE_ARMED) ? 0 : 3;
            uint32_t pa_a = active_osd_a_pa(s);
            uint32_t pa_b = active_osd_b_pa(s);
            uint32_t va_a = s->osd_a;
            uint32_t va_b = s->osd_b;
            int did_linear = 0;
            int intro_counted = 0;
            for (int i = 0; i < n_pas; i++) {
                uint32_t pa = pas[i];
                uint32_t target_va = 0u;
                uint8_t buf_bit = 0u;
                if (pa == pa_a || pa == pa_b) {
                    for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
                        ext->dyn_osd_pa[k] = 0u;
                        ext->dyn_osd_va[k] = 0u;
                    }
                    ext->dyn_osd_need_map = 0u;
                    target_va = (pa == pa_a) ? va_a : va_b;
                    buf_bit = (pa == pa_a) ? 1u : 2u;
                } else {
                    int found = -1;
                    for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
                        if (ext->dyn_osd_pa[k] == pa) {
                            found = (int)k;
                            break;
                        }
                    }
                    if (found >= 0 && ext->dyn_osd_va[found]) {
                        if (s->osd_a || s->osd_b) {
                            s->osd_a = 0u;
                            s->osd_b = 0u;
                        }
                        target_va = ext->dyn_osd_va[found];
                        buf_bit = (uint8_t)(4u << (uint32_t)found);
                    } else {
                        s->osd_a = 0u;
                        s->osd_b = 0u;
                        if (found < 0) {
                            uint32_t slot = 0u;
                            while (slot < LIVE_MAX_DYN_OSD && ext->dyn_osd_pa[slot] != 0u) slot++;
                            if (slot >= LIVE_MAX_DYN_OSD) slot = 0u;
                            ext->dyn_osd_pa[slot] = pa;
                            ext->dyn_osd_va[slot] = 0u;
                        }
                        ext->dyn_osd_need_map = 1u;
                        s->last_render_pa = pa;
                    }
                }
                if (ext->ppf_painted_pa == pa) {
                    ext->ppf_painted_pa = 0u;
                    continue;
                }
                if (target_va) {
                    if (!intro_counted) {
                        if (armed == 0u && !s->menu_hidden && s->idx == 0u &&
                            ext->intro_frames < LIVE_INTRO_FRAMES) {
                            ext->intro_frames++;
                        }
                        intro_counted = 1;
                    }
                    int intro_done = (armed == 0u && !s->menu_hidden && s->idx == 0u &&
                                      ext->intro_frames >= LIVE_INTRO_FRAMES);
                    if (intro_done && (ext->intro_shrunk & buf_bit) == 0u) {
                        clear_badge_tail((volatile uint16_t *)target_va);
                        ext->intro_shrunk |= buf_bit;
                    }
                    render_ribbon_to(target_va, s, mode);
                    did_linear = 1;
                }
            }
            if (did_linear) {
                __asm__ volatile("dsb" ::: "memory");
            }
        }
        live_unlock(s);
    }
}

__attribute__((section(".text.arri_life"), used))
void live_render_hook(void *cmd, const void *records, int count) {
    live_render_body(cmd, records, count);
    live_original_render_end(cmd, records, count);
}

__attribute__((section(".text.arri_life"), used))
void live_bus_render_cb(void *cmd, const void *records, int count, uint32_t phase, void *user) {
    (void)user;
    if (phase == MLV2_RENDER_BEFORE) live_render_body(cmd, records, count);
}

static void jump_to_category(volatile struct live_state *s, uint32_t cat) {
    if (LP->n_presets < 2u || LP->n_presets > (uint32_t)LIVE_MAX_SLOTS) return;
    if (cat == 0u) {
        s->idx = 0u;
        return;
    }
    for (uint32_t i = 1u; i < LP->n_presets; i++) {
        if (slot_cat(i) == cat) {
            s->idx = i;
            return;
        }
    }
}

static void jump_category_dir(volatile struct live_state *s, int dir) {
    uint32_t cur_cat = slot_cat(s->idx);
    for (uint32_t step = 1u; step <= 5u; step++) {
        uint32_t next_cat = (dir >= 0) ? ((cur_cat + step) % 5u) : ((cur_cat + 5u - step) % 5u);
        if (next_cat == 0u) {
            s->idx = 0u;
            return;
        }
        for (uint32_t i = 1u; i < LP->n_presets; i++) {
            if (slot_cat(i) == next_cat) {
                s->idx = i;
                return;
            }
        }
    }
}

static void publish_touch_cb(int enable);
uint32_t live_touch_dispatch(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry);

/* Opt-in PC Remote lockstep controller:
 *   - Disarmed (`remote_ctrl == 0`): every event passes through to Sony untouched unless 3 rapid
 *     knocks of KEY_REMOTE_UP (0xD2CD) or KEY_REMOTE_FEL (0xD2C9) arrive within 2 s, which arms
 *     lockstep and applies clean Stock (idx 0).
 *   - Armed (`remote_ctrl == 1`): swallows handled remote events (returns 1) so Sony shows no UI
 *     toasts; UP/FEL resets to Stock + resyncs pipeline, RIGHT/AWBL steps +1, LEFT steps -1, DOWN
 *     disarms + restores Stock. Auto-disarms after 60 s idle or on MENU/Playback/Power. */
static int handle_remote_ctrl_event(volatile struct live_state *s, uint32_t id) {
    volatile struct live_ext *ext = live_ext_ptr(s);
    uint32_t now_ms = mono_ms();
    if (s->remote_ctrl != 0u && (uint32_t)(now_ms - s->remote_knock_ms) >= REMOTE_IDLE_MAX_MS) {
        s->remote_ctrl = 0u;
        s->remote_knock_cnt = 0u;
    }
    if (s->remote_ctrl == 0u) {
        if (id == KEY_REMOTE_UP_PRESS || id == KEY_REMOTE_FOCUS_NEAR_PRESS || id == KEY_REMOTE_FEL_PRESS) {
            if (s->remote_knock_cnt == 0u ||
                (uint32_t)(now_ms - s->remote_knock_ms) > REMOTE_KNOCK_WIN_MS) {
                s->remote_knock_cnt = 1u;
            } else {
                s->remote_knock_cnt++;
            }
            s->remote_knock_ms = now_ms;
            if (s->remote_knock_cnt >= 3u) {
                s->remote_ctrl = 1u;
                s->remote_knock_cnt = 0u;
                s->menu_hidden = 0u;
                if (TEST_ACTIVE(ext) != 0u) stop_test_mode(s, "rc_stop_f1", 0u);
                s->armed = 0u;
                s->peek_stock = 0u;
                find_osd_maps(s);
                sync_pipeline(s, 0);
                s->idx = 0u;
                apply_preset(0u);
                draw_corner_badge(s);
                log_line("rc_arm", s->active_pipe);
                return 1;
            }
        }
        return 0;
    }
    s->remote_knock_ms = now_ms;
    if (id == KEY_REMOTE_FEL_REL || id == KEY_REMOTE_UP_REL || id == KEY_REMOTE_DOWN_REL ||
        id == KEY_REMOTE_LEFT_REL || id == KEY_REMOTE_RIGHT_REL || id == KEY_REMOTE_AWBL_REL ||
        id == KEY_REMOTE_FOCUS_NEAR_REL || id == KEY_REMOTE_FOCUS_FAR_REL) {
        return 1;
    }
    if (ext->verify_due_ms != 0u && (int32_t)(now_ms - ext->verify_due_ms) >= 0) {
        ext->verify_due_ms = 0u;
        check_register_drift(s);
    }
    if (id == KEY_REMOTE_UP_PRESS || id == KEY_REMOTE_FOCUS_NEAR_PRESS || id == KEY_REMOTE_FEL_PRESS) {
        s->armed = 0u;
        s->peek_stock = 0u;
        find_osd_maps(s);
        sync_pipeline(s, 0);
        s->idx = 0u;
        apply_preset(0u);
        draw_corner_badge(s);
        log_line("rc_stock", s->active_pipe);
        return 1;
    }
    if (id == KEY_REMOTE_RIGHT_PRESS || id == KEY_REMOTE_AWBL_PRESS || id == KEY_REMOTE_FOCUS_FAR_PRESS) {
        sync_pipeline(s, 0);
        if (s->active_pipe != LIVE_PIPE_OTHER_PP &&
            LP->n_presets >= 2u && LP->n_presets <= (uint32_t)LIVE_MAX_SLOTS) {
            s->armed = 0u;
            s->peek_stock = 0u;
            s->idx = (s->idx + 1u >= LP->n_presets) ? 0u : (s->idx + 1u);
            apply_preset(s->idx);
            if (!s->osd_a && !s->osd_b) find_osd_maps(s);
            draw_corner_badge(s);
            log_line("rc_step", s->idx);
        }
        return 1;
    }
    if (id == KEY_REMOTE_LEFT_PRESS) {
        sync_pipeline(s, 0);
        if (s->active_pipe != LIVE_PIPE_OTHER_PP &&
            LP->n_presets >= 2u && LP->n_presets <= (uint32_t)LIVE_MAX_SLOTS) {
            s->armed = 0u;
            s->peek_stock = 0u;
            s->idx = (s->idx == 0u) ? (LP->n_presets - 1u) : (s->idx - 1u);
            apply_preset(s->idx);
            if (!s->osd_a && !s->osd_b) find_osd_maps(s);
            draw_corner_badge(s);
            log_line("rc_prev", s->idx);
        }
        return 1;
    }
    if (id == KEY_REMOTE_DOWN_PRESS) {
        s->remote_ctrl = 0u;
        s->remote_knock_cnt = 0u;
        s->armed = 0u;
        s->peek_stock = 0u;
        s->idx = 0u;
        apply_preset(0u);
        draw_corner_badge(s);
        log_line("rc_disarm", 0u);
        return 1;
    }
    return 0;
}

static int live_handle_event(uint32_t id) {
    volatile struct live_state *s = LIVE_STATE;
    if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) == LIVE_MAGIC) {
        enum live_nav_key nav = classify_nav_key(active_oril_b8(s), id);
        if (!is_picker_event(s, id)) {
            return MLV2_EVT_PASS;
        }
        live_lock(s);
        if (s->magic != LIVE_MAGIC) {
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        /* BM-7.4 power-off half (E9256, H01): restore stock even when locked/MENU-exited/playback
         * if a non-stock look is still applied in ISP RAM. */
        if (id == KEY_POWER_OFF) {
            s->remote_ctrl = 0u;
            s->remote_knock_cnt = 0u;
            stop_test_mode(s, "test_abort", id);
            if (s->armed != 0u || s->idx != 0u || s->dirty_std || s->dirty_pp8) {
                uint32_t prev_idx = s->idx;
                s->armed = 0u;
                s->menu_hidden = 0u;
                s->pre_playback_armed = 0u;
                s->idx = 0u;
                s->peek_stock = 0u;
                {
                    volatile struct live_ext *ext_p = live_ext_ptr(s);
                    ext_p->enter_down_ms = 0u;
                    ext_p->enter_hold_fired = 0u;
                    ext_p->armed_by_key = 0u;
                    ext_p->last_nav_ms = 0u;
                }
                s->pipe_override = LIVE_PIPE_OVR_AUTO;
                clear_banner(s);
                publish_touch_cb(0);
                restore_all_stock(s);
                log_line("power_off_disarm", prev_idx);
            }
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        volatile struct live_ext *ext = live_ext_ptr(s);
        int lv = query_live_view_state(s);
        if (lv == 0) {
            s->remote_ctrl = 0u;
            s->remote_knock_cnt = 0u;
            ext->enter_down_ms = 0u;
            ext->enter_hold_fired = 0u;
            ext->armed_by_key = 0u;
            ext->last_nav_ms = 0u;
            if (s->armed == LIVE_ARMED) {
                s->armed = 0u;
                if (s->peek_stock) {
                    s->peek_stock = 0u;
                    if (s->idx != 0u || s->dirty_std || s->dirty_pp8) apply_preset(s->idx);
                }
            }
            if (!s->menu_hidden) {
                s->menu_hidden = 1u;
                ext->ppf_painted_pa = 0u;
                clear_banner(s);
                log_line("vm_hide", s->idx);
            }
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        if (lv == 1) {
            if (s->menu_hidden) {
                s->menu_hidden = 0u;
                find_osd_maps(s);
                if (sync_pipeline(s, s->idx != 0u ? 1 : 0)) {
                    log_line("vm_pipe", s->active_pipe);
                } else if (s->idx != 0u && s->active_pipe != LIVE_PIPE_OTHER_PP) {
                    schedule_drift_check(s, 0u);
                }
                if (s->armed == LIVE_ARMED) {
                    draw_banner(s);
                } else if (s->armed == 0u) {
                    draw_corner_badge(s);
                }
                log_line("vm_show", s->idx);
            } else if (ext->dyn_osd_need_map) {
                find_osd_maps(s);
            }
        }
        if (s->armed != LIVE_DISARMED_BY_PLAYBACK &&
            is_remote_ctrl_event(id)) {
            int swallow = handle_remote_ctrl_event(s, id);
            live_unlock(s);
            return swallow ? MLV2_EVT_SWALLOW : MLV2_EVT_PASS;
        }
        if (s->armed != LIVE_DISARMED_BY_PLAYBACK && !s->menu_hidden &&
            (id == 0x15070300u || id == 0x15070190u)) {
            int any_va = (s->osd_a || s->osd_b);
            for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD && !any_va; k++) {
                if (ext->dyn_osd_va[k]) any_va = 1;
            }
            if (!any_va || ext->dyn_osd_need_map || s->last_render_pa != 0u) {
                find_osd_maps(s);
            }
        }
        if (s->armed != LIVE_ARMED) {
            /* BM-7.4 Playback half (E9276): only a Playback disarm leaves the marker (bit 1 of
             * `armed`), and only Sony's dedicated KEY_PLAYBACK_RETURN event re-arms it so a
             * stale `lv == 1` transition frame right after KEY_PLAYBACK cannot re-arm prematurely. */
            if (s->armed == LIVE_DISARMED_BY_PLAYBACK && id == KEY_PLAYBACK_RETURN) {
                s->armed = s->pre_playback_armed ? LIVE_ARMED : 0u;
                s->menu_hidden = 0u;
                s->skip_first_menu = 0u;
                s->peek_stock = 0u;
                find_osd_maps(s);
                sync_pipeline(s, 0);
                if (s->idx != 0u || s->dirty_std || s->dirty_pp8) apply_preset(s->idx);
                if (s->armed == LIVE_ARMED) {
                    draw_banner(s);
                } else {
                    draw_corner_badge(s);
                }
                log_line("playback_rearm", s->idx);
                live_unlock(s);
                return MLV2_EVT_PASS;
            }
            if (s->armed == 0u && s->menu_hidden &&
                (nav == LK_MENU_EVENT || id == KEY_S1_PRESS || id == KEY_S2_PRESS || id == KEY_PLAYBACK_RETURN)) {
                s->menu_hidden = 0u;
                find_osd_maps(s);
                if (sync_pipeline(s, s->idx != 0u ? 1 : 0)) {
                    log_line("menu_pipe", s->active_pipe);
                }
                draw_corner_badge(s);
                log_line("menu_return", s->idx);
                live_unlock(s);
                return MLV2_EVT_PASS;
            }
            if (s->armed == 0u && !s->menu_hidden && nav == LK_MENU_EVENT) {
                volatile struct live_ext *ext_m = live_ext_ptr(s);
                s->remote_ctrl = 0u;
                s->remote_knock_cnt = 0u;
                ext_m->enter_down_ms = 0u;
                ext_m->enter_hold_fired = 0u;
                if (TEST_ACTIVE(ext_m) == 1u) stop_test_mode(s, "test_abort", id);
                s->menu_hidden = 1u;
                clear_banner(s);
                log_line("menu_disarm", s->idx);
                live_unlock(s);
                return MLV2_EVT_PASS;
            }
            if (s->armed == 0u && !s->menu_hidden && id == KEY_PLAYBACK) {
                s->remote_ctrl = 0u;
                s->remote_knock_cnt = 0u;
                ext->enter_down_ms = 0u;
                ext->enter_hold_fired = 0u;
                stop_test_mode(s, "test_abort", id);
                s->pre_playback_armed = 0u;
                s->armed = LIVE_DISARMED_BY_PLAYBACK;
                clear_banner(s);
                log_line("playback_disarm", s->idx);
                live_unlock(s);
                return MLV2_EVT_PASS;
            }
            if (s->armed == 0u && !s->menu_hidden) {
                tick_test_mode(s);
            }
            if (s->armed == 0u && !s->menu_hidden &&
                (id == 0x15070300u || id == 0x15070190u)) {
                uint32_t now_ms = mono_ms();
                if (tick_key_modal(s, 1)) {
                    live_unlock(s);
                    return MLV2_EVT_PASS;
                }
                if (s->remote_ctrl != 0u &&
                    (uint32_t)(now_ms - s->remote_knock_ms) >= REMOTE_IDLE_MAX_MS) {
                    s->remote_ctrl = 0u;
                    s->remote_knock_cnt = 0u;
                    draw_corner_badge(s);
                    log_line("rc_timeout", 0u);
                }
                s->pipe_poll_div++;
                if (s->pipe_poll_div >= 4u) {
                    s->pipe_poll_div = 0u;
                    if (sync_pipeline(s, 1)) {
                        find_osd_maps(s);
                        draw_corner_badge(s);
                    }
                }
                if (s->last_render_pa) {
                    log_line("osd_other_pa", s->last_render_pa);
                    s->last_render_pa = 0u;
                }
                if (s->idx == 0u && !ext->ppf_hook_seen) {
                    if (ext->intro_frames < LIVE_INTRO_FRAMES) ext->intro_frames++;
                    if (ext->intro_frames >= LIVE_INTRO_FRAMES && ext->intro_shrunk != 0x0Fu) {
                        ext->intro_shrunk = 0x0Fu;
                        find_osd_maps(s);
                        if (s->osd_a) clear_badge_tail((volatile uint16_t *)s->osd_a);
                        if (s->osd_b) clear_badge_tail((volatile uint16_t *)s->osd_b);
                        for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
                            if (ext->dyn_osd_va[k]) clear_badge_tail((volatile uint16_t *)ext->dyn_osd_va[k]);
                        }
                        render_all_targets(s, 3);
                    }
                }
                if (!s->render_hook_seen) {
                    render_all_targets(s, 3);
                }
            }
            if (s->armed == 0u && !s->menu_hidden && nav == LK_ENTER_PRESS) {
                if (ext->enter_down_ms == 0u) {
                    ext->enter_down_ms = mono_ms();
                    ext->enter_hold_fired = 0u;
                    spawn_test_worker(s);
                }
            }
            if (nav == LK_ENTER_REL) {
                if (s->armed == 0u && !s->menu_hidden &&
                    ext->enter_down_ms != 0u && !ext->enter_hold_fired &&
                    (uint32_t)(mono_ms() - ext->enter_down_ms) >= KEY_HOLD_ARM_MS) {
                    ext->enter_down_ms = 0u;
                    ext->enter_hold_fired = 0u;
                    ext->armed_by_key = 1u;
                    ext->pre_arm_idx = (uint8_t)s->idx;
                    ext->last_nav_ms = mono_ms();
                    s->armed = LIVE_ARMED;
                    s->swallow_enter_rel = 0u;
                    s->skip_first_menu = 0u;
                    s->peek_stock = 0u;
                    find_osd_maps(s);
                    draw_banner(s);
                    log_line("hold_arm", s->idx);
                    spawn_test_worker(s);
                    live_unlock(s);
                    return MLV2_EVT_SWALLOW;
                }
                ext->enter_down_ms = 0u;
                if (ext->enter_hold_fired || s->swallow_enter_rel) {
                    ext->enter_hold_fired = 0u;
                    s->swallow_enter_rel = 0u;
                    live_unlock(s);
                    return MLV2_EVT_SWALLOW;
                }
            }
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        if (id == KEY_S1_PRESS || id == KEY_S2_PRESS) {
            s->armed = 0u;
            s->menu_hidden = 0u;
            ext->armed_by_key = 0u;
            ext->enter_down_ms = 0u;
            ext->enter_hold_fired = 0u;
            ext->last_nav_ms = 0u;
            if (s->peek_stock) {
                s->peek_stock = 0u;
                apply_preset(s->idx);
            }
            draw_corner_badge(s);
            log_line("s2_hide", s->idx);
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        if (nav == LK_MENU_EVENT) {
            if (s->skip_first_menu) {
                s->skip_first_menu = 0u;
                live_unlock(s);
                return MLV2_EVT_PASS;
            }
            if (ext->armed_by_key) {
                uint32_t revert_idx = ext->pre_arm_idx;
                s->armed = 0u;
                ext->armed_by_key = 0u;
                ext->enter_down_ms = 0u;
                ext->enter_hold_fired = 0u;
                ext->last_nav_ms = 0u;
                s->peek_stock = 0u;
                if (revert_idx < LP->n_presets && revert_idx != s->idx) {
                    s->idx = revert_idx;
                    apply_preset(s->idx);
                } else if (s->idx != 0u || s->dirty_std || s->dirty_pp8) {
                    apply_preset(s->idx);
                }
                draw_corner_badge(s);
                log_line("cancel_revert", s->idx);
                live_unlock(s);
                return MLV2_EVT_SWALLOW;
            }
            s->armed = 0u;
            s->menu_hidden = 1u;
            if (s->peek_stock) {
                s->peek_stock = 0u;
                apply_preset(s->idx);
            }
            clear_banner(s);
            log_line("menu_disarm", s->idx);
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        if (id == KEY_PLAYBACK) {
            s->pre_playback_armed = 1u;
            s->armed = LIVE_DISARMED_BY_PLAYBACK;
            ext->armed_by_key = 0u;
            ext->enter_down_ms = 0u;
            ext->enter_hold_fired = 0u;
            ext->last_nav_ms = 0u;
            if (s->peek_stock) {
                s->peek_stock = 0u;
                apply_preset(s->idx);
            }
            clear_banner(s);
            log_line("playback_disarm", s->idx);
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        if (nav == LK_LEFT_PRESS || nav == LK_RIGHT_PRESS) {
            ext->last_nav_ms = mono_ms();
            if (s->active_pipe != LIVE_PIPE_OTHER_PP &&
                LP->n_presets >= 2u && LP->n_presets <= (uint32_t)LIVE_MAX_SLOTS) {
                s->skip_first_menu = 0u;
                s->peek_stock = 0u;
                s->idx = (nav == LK_LEFT_PRESS)
                    ? ((s->idx == 0u) ? (LP->n_presets - 1u) : (s->idx - 1u))
                    : ((s->idx + 1u >= LP->n_presets) ? 0u : (s->idx + 1u));
                apply_preset(s->idx);
                draw_banner(s);
                log_line("preset", s->idx);
            }
            live_unlock(s);
            return MLV2_EVT_SWALLOW;
        }
        if (nav == LK_UP_PRESS || nav == LK_DOWN_PRESS) {
            ext->last_nav_ms = mono_ms();
            if (s->active_pipe != LIVE_PIPE_OTHER_PP &&
                LP->n_presets >= 2u && LP->n_presets <= (uint32_t)LIVE_MAX_SLOTS) {
                s->skip_first_menu = 0u;
                s->peek_stock = 0u;
                jump_category_dir(s, nav == LK_DOWN_PRESS ? 1 : -1);
                apply_preset(s->idx);
                draw_banner(s);
                log_line("preset_cat", s->idx);
            }
            live_unlock(s);
            return MLV2_EVT_SWALLOW;
        }
        if (nav == LK_LEFT_REL || nav == LK_RIGHT_REL ||
            nav == LK_UP_REL || nav == LK_DOWN_REL) {
            live_unlock(s);
            return MLV2_EVT_SWALLOW;
        }
        if (nav == LK_ENTER_PRESS) {
            s->armed = 0u;
            s->swallow_enter_rel = 1u;
            ext->armed_by_key = 0u;
            ext->enter_down_ms = 0u;
            ext->enter_hold_fired = 0u;
            ext->last_nav_ms = 0u;
            if (s->peek_stock) {
                s->peek_stock = 0u;
                apply_preset(s->idx);
            }
            draw_corner_badge(s);
            log_line("lock", s->idx);
            live_unlock(s);
            return MLV2_EVT_SWALLOW;
        }
        if (nav == LK_ENTER_REL) {
            ext->enter_down_ms = 0u;
            if (ext->enter_hold_fired || s->swallow_enter_rel) {
                ext->enter_hold_fired = 0u;
                s->swallow_enter_rel = 0u;
                live_unlock(s);
                return MLV2_EVT_SWALLOW;
            }
            live_unlock(s);
            return MLV2_EVT_PASS;
        }
        if (id == 0x15070300u || id == 0x15070190u) {
            if (tick_key_modal(s, 1)) {
                live_unlock(s);
                return MLV2_EVT_PASS;
            }
            s->pipe_poll_div++;
            if (s->pipe_poll_div >= 4u) {
                s->pipe_poll_div = 0u;
                if (sync_pipeline(s, 1)) {
                    find_osd_maps(s);
                    draw_banner(s);
                }
            }
            if (s->last_render_pa) {
                log_line("osd_other_pa", s->last_render_pa);
                s->last_render_pa = 0u;
            }
            if (!s->render_hook_seen) {
                draw_banner(s);
            }
        }
        live_unlock(s);
    }
    return MLV2_EVT_PASS;
}

__attribute__((section(".text.arri_life"), used))
int live_bus_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify; (void)user;
    return live_handle_event(event_id);
}

__attribute__((section(".text.arri_life"), used))
uint32_t live_event_push(void *mgr, void *ev, uint32_t notify) {
    if (ev) {
        uint32_t id = *(const volatile uint32_t *)((uintptr_t)ev + 4u);
        if (live_handle_event(id) == MLV2_EVT_SWALLOW) return 0u;
    }
    return live_original_event_push(mgr, ev, notify);
}

static void reset_live_runtime(volatile struct live_state *s, volatile struct live_ext *ext) {
    s->pipe_poll_div = 0u;
    s->last_render_pa = 0u;
    s->pre_playback_armed = 0u;
    s->skip_first_menu = 0u;
    s->swallow_enter_rel = 0u;
    s->peek_stock = 0u;
    s->grain_override = 0u;
    s->hal_override = 0u;
    s->remote_ctrl = 0u;
    s->remote_knock_cnt = 0u;
    s->remote_knock_ms = 0u;
    ext->intro_frames = 0u;
    ext->intro_shrunk = 0u;
    ext->ppf_painted_pa = 0u;
    ext->ppf_last_src_pa = 0u;
    ext->tiled_drawn_mask = 0u;
    ext->dyn_osd_need_map = 0u;
    ext->ppf_logged_mask = 0u;
    ext->ppf_hook_seen = 0u;
    ext->verify_due_ms = 0u;
    ext->test_due_ms = 0u;
    ext->test_flags = 0u;
    ext->enter_hold_fired = 0u;
    ext->armed_by_key = 0u;
    ext->pre_arm_idx = 0u;
    ext->enter_down_ms = 0u;
    ext->last_nav_ms = 0u;
    for (uint32_t k = 0u; k < LIVE_MAX_DYN_OSD; k++) {
        ext->dyn_osd_pa[k] = 0u;
        ext->dyn_osd_va[k] = 0u;
    }
}

static uint32_t live_mod_base(void) {
    /* First function in .text.arri_life sits at offset 0 of the loader's page-aligned SMOD v2 mapping. */
    return ((uint32_t)(uintptr_t)&live_ppf_hook) & ~0xfffu;
}

__attribute__((section(".text.arri_life"), used))
uint32_t live_bus_touch_cb(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry, void *user) {
    (void)user;
    return live_touch_dispatch(kind, px, py, rx, ry);
}

static void live_bus_unsubscribe_all(volatile struct live_ext *ext) {
    uint32_t va = ext->bus_api_va;
    if (va >= 0x00100000u && (va & 3u) == 0u) {
        fs_bus_api_t *bus = (fs_bus_api_t *)(uintptr_t)va;
        if (bus->magic == MLV2_BUS_API_MAGIC) {
            if (ext->ev_hdl > 0 && bus->ev_unsubscribe) bus->ev_unsubscribe(ext->ev_hdl);
            if (ext->render_hdl > 0 && bus->render_unsubscribe) bus->render_unsubscribe(ext->render_hdl);
            if (ext->ppf_hdl > 0 && bus->ppf_unsubscribe) bus->ppf_unsubscribe(ext->ppf_hdl);
            if (ext->touch_hdl > 0 && bus->touch_unsubscribe) bus->touch_unsubscribe(ext->touch_hdl);
        }
    }
    ext->ev_hdl = 0;
    ext->render_hdl = 0;
    ext->ppf_hdl = 0;
    ext->touch_hdl = 0;
    ext->bus_subscribed = 0u;
}

static int live_bus_subscribe_all(volatile struct live_ext *ext, fs_bus_api_t *bus) {
    if (ext->bus_subscribed) return 1;
    uint32_t owner = live_mod_base();
    if (!(bus->caps & MLV2_BUS_CAP_EV) || !bus->ev_subscribe) {
        log_line("bus_ev_err", 0u);
        return 0;
    }
    int eh = bus->ev_subscribe(owner, -10, live_bus_ev_cb, (void *)0);
    if (eh <= 0) {
        log_line("bus_ev_err", (uint32_t)eh);
        return 0;
    }
    ext->ev_hdl = eh;
    if ((bus->caps & MLV2_BUS_CAP_RENDER) && bus->render_subscribe) {
        int rh = bus->render_subscribe(owner, MLV2_RENDER_BEFORE, 0, live_bus_render_cb, (void *)0);
        if (rh > 0) ext->render_hdl = rh;
    }
    if ((bus->caps & MLV2_BUS_CAP_PPF) && bus->ppf_subscribe) {
        int ph = bus->ppf_subscribe(owner, 0, live_bus_ppf_cb, (void *)0);
        if (ph > 0) ext->ppf_hdl = ph;
    }
    if ((bus->caps & MLV2_BUS_CAP_TOUCH) && bus->touch_subscribe) {
        int th = bus->touch_subscribe(owner, -10, live_bus_touch_cb, (void *)0);
        if (th > 0) {
            ext->touch_hdl = th;
            publish_touch_cb(0); /* clean any legacy file; touch flows in memory via MlBusApi */
        }
    }
    ext->bus_subscribed = 1u;
    log_line("bus_ok", bus->caps);
    return 1;
}

__attribute__((section(".text.arri_life"), used)) void live_life(int on) {
    volatile struct live_state *s = LIVE_STATE;
    volatile struct live_ext *ext = live_ext_ptr(s);
    live_lock(s);
    if (!on) {
        if (s->magic == LIVE_MAGIC) {
            /* OFF snapshot for support reports: pipe | menu_hidden<<2 | peek<<3 | armed<<4 |
             * target_idx<<8 | bank<<12 | (live_view+1)<<16 — captured before the reset below. */
            uint32_t off_state = (uint32_t)s->active_pipe
                | ((uint32_t)s->menu_hidden << 2) | ((uint32_t)s->peek_stock << 3)
                | ((uint32_t)s->armed << 4)
                | ((s->target_idx & 0xFu) << 8) | ((s->bank_idx & 3u) << 12)
                | ((uint32_t)(query_live_view_state(s) + 1) << 16);
            __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
            s->armed = 0u;
            s->idx = 0u;
            s->std_idx = 0u;
            s->pp8_idx = 0u;
            s->pipe_override = LIVE_PIPE_OVR_AUTO;
            reset_live_runtime(s, ext);
            sc3(10, (long)FILM_TEST_FLAG_PATH, 0, 0);
            if (__atomic_load_n(&s->worker_running, __ATOMIC_ACQUIRE) != 0u) {
                live_unlock(s);
                struct k_timespec req = {0, 1000000}; /* 1 ms */
                for (int i = 0; i < 120; i++) {
                    if (__atomic_load_n(&s->worker_running, __ATOMIC_ACQUIRE) == 0u) break;
                    sc3(162, (long)&req, 0, 0);
                }
                live_lock(s);
            }

            clear_banner(s);
            live_bus_unsubscribe_all(ext);
            publish_touch_cb(0);
            restore_all_stock(s);
            log_line("live_off", 0u);
            log_line("off_state", off_state);
        }
        live_unlock(s);
        return;
    }
    if (LP->n_presets < 2u || LP->n_presets > (uint32_t)LIVE_MAX_SLOTS) {
        __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
        log_line("n_presets", LP->n_presets);
        live_unlock(s);
        return;
    }
    if (is_universal_payload()) {
        const volatile struct live_target_desc *t = active_target(s);
        if (!t || t->bank_idx >= LP->n_banks || t->bank_idx >= LIVE_MAX_BANKS ||
            (t->bank_idx != 0u && LP->bank_off[t->bank_idx] == 0u)) {
            __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
            log_line("tgt_bad", s->target_idx);
            live_unlock(s);
            return;
        }
        s->bank_idx = (uint8_t)t->bank_idx;
    } else {
        s->bank_idx = 0u;
    }
    fs_bus_api_t *bus = live_discover_bus(ext);
    if (!bus) {
        __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
        log_line("bus_missing", 0u);
        live_unlock(s);
        return;
    }
    struct oril_diag od;
    if (!oril_header_ok(s, &od)) {
        __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
        log_line("oril_mismatch", od.code);
        log_line("oril_bc", od.bc);
        log_line("oril_want_b8", od.want_b8);
        log_line("oril_want_bc", od.want_bc);
        log_line("oril_tgt", s->target_idx);
        live_unlock(s);
        return;
    }
    /* Arm identity for support: the ORIL word actually read (sub-build discriminator) and,
     * on universal payloads, the loader-selected target/bank. */
    if (od.code != 0u) log_line("oril_id", od.code);
    if (is_universal_payload())
        log_line("tgt", (s->target_idx << 8) | (uint32_t)s->bank_idx);
    if (s->magic != LIVE_MAGIC) {
        if (read_cc_tuning(s, &s->cc_stock)) {
            s->cc_stock_valid = 1u;
        } else {
            s->cc_stock = 0xffffu;
            s->cc_stock_valid = 0u;
            log_line("cc_stock_unread", active_cc_tuning_pa(s));
        }
        const volatile struct live_movie_target_desc *mt = active_movie_target(s);
        if (mt && pa_in_range(mt->movie_cc_pa)) {
            if (read_movie_lutmode(mt->movie_cc_pa, &s->movie_cc_stock_b0, &s->movie_cc_stock_b2)) {
                s->movie_cc_stock_valid = 1u;
            } else {
                s->movie_cc_stock_b0 = 0xffu;
                s->movie_cc_stock_b2 = 0xffu;
                s->movie_cc_stock_valid = 0u;
            }
        }
        s->std_idx = (on == 2) ? 0u : 1u;
        s->pp8_idx = (on == 2) ? 0u : 1u;
        s->dirty_std = 0u;
        s->dirty_pp8 = 0u;
        s->pipe_override = LIVE_PIPE_OVR_AUTO;
    }
    if (!live_bus_subscribe_all(ext, bus)) {
        __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
        live_unlock(s);
        return;
    }
    uint8_t np = detect_pipeline(s);
    if (!(bus->caps & MLV2_BUS_CAP_VIEW) || !bus->query_live_view || bus->query_live_view() < 0) init_view_ids(s);
    if (on == 2) {
        int lv = query_live_view_state(s);
        __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
        s->armed = 0u;
        s->active_pipe = np;
        s->menu_hidden = (lv == 1) ? 0u : 1u;
        s->osd_dirty = 0u;
        s->render_hook_seen = 0u;
        s->idx = 0u;
        reset_live_runtime(s, ext);
        update_status(s, 0u);
        find_osd_maps(s);
        if (ext->touch_hdl <= 0) publish_touch_cb(1);
        __atomic_store_n(&s->magic, LIVE_MAGIC, __ATOMIC_RELEASE);
        log_line("live_auto", ((uint32_t)np << 24));
        live_unlock(s);
        return;
    }
    uint32_t init_idx = (np == LIVE_PIPE_PP8) ? s->pp8_idx : s->std_idx;
    if (init_idx == 0u || init_idx >= LP->n_presets) init_idx = 1u;
    __atomic_store_n(&s->magic, 0u, __ATOMIC_RELEASE);
    s->armed = LIVE_ARMED;
    s->active_pipe = np;
    s->menu_hidden = 0u;
    s->osd_dirty = 3u;
    s->render_hook_seen = 0u;
    s->idx = init_idx;
    reset_live_runtime(s, ext);
    s->skip_first_menu = 1u;
    find_osd_maps(s);
    apply_preset(s->idx);
    draw_banner(s);
    if (ext->touch_hdl <= 0) publish_touch_cb(1);
    __atomic_store_n(&s->magic, LIVE_MAGIC, __ATOMIC_RELEASE);
    log_line("live_on", ((uint32_t)np << 24) | (s->idx << 16) |
             (uint32_t)(LP->lut_idx[s->idx] >= 0 && LP->lut_idx[s->idx] < LIVE_MAX_LOOKS ? 1u : 0u));
    live_unlock(s);
}

/* Clean ON/OFF lifecycle entry for universal FilmSimulations.mod (FLAG_AUTO_ON | FLAG_TARGETS):
 * both AUTO_ON and manual MENU -> Mods ON start in silent collapsed-badge mode (live_life(2),
 * Stock idx=0, zero ISP writes until the user picks a look); OFF runs live_life(0) to clear the
 * HUD badge/ribbon, unlink .live_touch_cb, and restore all Photo + Movie ISP tables. */
__attribute__((section(".text.arri_life"), used)) void live_mod_toggle(int on) {
    live_life(on ? 2 : 0);
}

__attribute__((section(".text.arri_life"), used))
uint32_t live_touch_dispatch(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry) {
    volatile struct live_state *s = LIVE_STATE;
    if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) != LIVE_MAGIC) return 0u;
    if (!is_live_view_active(s, 0)) return 0u;

    if (px < 0 || py < 0 || rx < 0 || ry < 0 ||
        px > 2048 || py > 2048 || rx > 2048 || ry > 2048) {
        return 0u;
    }
    volatile struct live_ext *ext = live_ext_ptr(s);
    int32_t badge_hit_x = (s->idx == 0u && ext->intro_frames < LIVE_INTRO_FRAMES && s->active_pipe != LIVE_PIPE_OTHER_PP) ? 140 : 84;
    if (kind == 0u) {
        if (s->armed == LIVE_ARMED) {
            return (px >= 64 && px <= 572 && py >= 184 && py <= 290) ? 1u : 0u;
        }
        if (s->remote_ctrl != 0u || TEST_ACTIVE(ext) != 0u) return 0u;
        if (px >= 0 && px <= badge_hit_x && py >= 426 && py <= 479) return 1u;
        return 0u;
    }

    live_lock(s);
    if (__atomic_load_n(&s->magic, __ATOMIC_ACQUIRE) != LIVE_MAGIC || !is_live_view_active(s, 0) ||
        s->remote_ctrl != 0u || TEST_ACTIVE(ext) != 0u) {
        if (s->armed == LIVE_ARMED) {
            s->armed = 0u;
            clear_banner(s);
        }
        live_unlock(s);
        return 0u;
    }
    if (s->menu_hidden) {
        s->menu_hidden = 0u;
        find_osd_maps(s);
    }

    int32_t dx = rx - px;
    int32_t dy = ry - py;
    if (s->armed == 0u) {
        if ((px >= 0 && px <= badge_hit_x && py >= 426 && py <= 479) ||
            (py >= 426 && dy <= -32)) {
            s->armed = LIVE_ARMED;
            s->menu_hidden = 0u;
            s->skip_first_menu = 0u;
            s->peek_stock = 0u;
            ext->armed_by_key = 0u;
            ext->enter_down_ms = 0u;
            ext->enter_hold_fired = 0u;
            ext->last_nav_ms = 0u;
            find_osd_maps(s);
            sync_pipeline(s, 1);
            draw_banner(s);
            log_line("touch_summon", s->idx);
            live_unlock(s);
            return 1u;
        }
        live_unlock(s);
        return 0u;
    }

    if (sync_pipeline(s, 1)) {
        draw_banner(s);
        live_unlock(s);
        return 1u;
    }

    uint32_t n = LP->n_presets;
    if (n < 2u || n > (uint32_t)LIVE_MAX_SLOTS) {
        live_unlock(s);
        return 0u;
    }
    int adx = dx < 0 ? -dx : dx;
    int ady = dy < 0 ? -dy : dy;
    if (ady >= 28 && ady > adx && dy > 0) {
        s->armed = 0u;
        ext->armed_by_key = 0u;
        ext->last_nav_ms = 0u;
        if (s->peek_stock) {
            s->peek_stock = 0u;
            apply_preset(s->idx);
        }
        draw_corner_badge(s);
        log_line("touch_hide", s->idx);
        live_unlock(s);
        return 1u;
    }
    if (ext->armed_by_key) {
        ext->last_nav_ms = mono_ms();
    }
    if (has_pp8_target(s) && adx < 24 && ry >= 188 && ry <= 220 && rx >= 72 && rx <= 148) {
        uint8_t hw = detect_hw_pipeline(s);
        if (s->active_pipe == LIVE_PIPE_PP8) {
            s->pipe_override = (hw == LIVE_PIPE_STD) ? LIVE_PIPE_OVR_AUTO : LIVE_PIPE_OVR_STD;
        } else {
            s->pipe_override = (hw == LIVE_PIPE_PP8) ? LIVE_PIPE_OVR_AUTO : LIVE_PIPE_OVR_PP8;
        }
        sync_pipeline(s, 1);
        draw_banner(s);
        log_line("touch_pipe", ((uint32_t)s->pipe_override << 8) | s->active_pipe);
        live_unlock(s);
        return 1u;
    }
    if (s->active_pipe == LIVE_PIPE_OTHER_PP) {
        if (ry >= 221 && ry <= 268 && rx >= 200 && rx <= 436) {
            s->armed = 0u;
            ext->armed_by_key = 0u;
            ext->last_nav_ms = 0u;
            draw_corner_badge(s);
            log_line("touch_lock", s->idx);
        }
        live_unlock(s);
        return 1u;
    }
    if (adx >= 24 && adx >= ady) {
        s->peek_stock = 0u;
        s->idx = (dx < 0) ? ((s->idx + 1u >= n) ? 0u : (s->idx + 1u))
                          : ((s->idx == 0u) ? (n - 1u) : (s->idx - 1u));
        apply_preset(s->idx);
        draw_banner(s);
        log_line("touch_swipe", s->idx);
        live_unlock(s);
        return 1u;
    }

    if (ry >= 188 && ry <= 220) {
        if (s->active_pipe == LIVE_PIPE_STD && rx >= 150 && rx <= 238) {
            s->grain_override = (uint8_t)((s->grain_override + 1u) % 6u);
            publish_state(s, s->idx);
            draw_banner(s);
            log_line("touch_grain", s->grain_override);
        } else if (s->active_pipe == LIVE_PIPE_STD && rx >= 242 && rx <= 330) {
            s->hal_override = (uint8_t)((s->hal_override + 1u) % 5u);
            publish_state(s, s->idx);
            draw_banner(s);
            log_line("touch_hal", s->hal_override);
        } else if (rx >= 492 && rx <= 564) {
            s->peek_stock = s->peek_stock ? 0u : 1u;
            apply_preset(s->peek_stock ? 0u : s->idx);
            draw_banner(s);
            log_line("touch_peek", s->peek_stock);
        }
    } else if (ry >= 221 && ry <= 268) {
        if (rx >= 72 && rx <= 196) {
            s->peek_stock = 0u;
            s->idx = (s->idx == 0u) ? (n - 1u) : (s->idx - 1u);
            apply_preset(s->idx);
            draw_banner(s);
            log_line("touch_prev", s->idx);
        } else if (rx >= 440 && rx <= 564) {
            s->peek_stock = 0u;
            s->idx = (s->idx + 1u >= n) ? 0u : (s->idx + 1u);
            apply_preset(s->idx);
            draw_banner(s);
            log_line("touch_next", s->idx);
        } else if (rx >= 200 && rx <= 436) {
            s->armed = 0u;
            ext->armed_by_key = 0u;
            ext->last_nav_ms = 0u;
            if (s->peek_stock) {
                s->peek_stock = 0u;
                apply_preset(s->idx);
            }
            draw_corner_badge(s);
            log_line("touch_lock", s->idx);
        }
    } else if (ry >= 269 && ry <= 286) {
        for (uint32_t c = 0; c < 5u; c++) {
            int32_t dx0 = (int32_t)(238u + c * 32u);
            if (rx >= dx0 && rx <= dx0 + 30) {
                s->peek_stock = 0u;
                jump_to_category(s, c);
                apply_preset(s->idx);
                draw_banner(s);
                log_line("touch_cat", (c << 16) | s->idx);
                break;
            }
        }
    }
    live_unlock(s);
    return 1u;
}

static void publish_touch_cb(int enable) {
    if (!enable) {
        sc3(10, (long)LIVE_TOUCH_CB_PATH, 0, 0); /* unlink */
        return;
    }
    uint32_t rec[3];
    rec[0] = LIVE_TOUCH_MAGIC;
    rec[1] = (uint32_t)(uintptr_t)&live_touch_dispatch;
    uint32_t h = 2166136261u;
    const uint8_t *b = (const uint8_t *)rec;
    for (uint32_t i = 0; i < 8u; i++) {
        h ^= b[i];
        h *= 16777619u;
    }
    rec[2] = h;
    int fd = (int)sc3(5, (long)LIVE_TOUCH_CB_PATH, 0x241, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)rec, 12);
        sc3(6, fd, 0, 0);
    }
}

#endif /* !LIVE_MOVIE */

#ifdef LIVE_MOVIE
/* ---------------- Movie container (BM-3.5) ----------------
 *
 * `movie_payload_generated.h` is written by `bionz-cli pack --target a6400_8257 --mode movie`
 * and is the whole payload contract:
 *   MOVIE_EC_PA / MOVIE_CC_PA / COLOR_B8_PA       physical writes (the dispatcher hands the
 *                                                 color record to its handlers, E9252)
 *   MOVIE_CC_DISPATCH_VA / MOVIE_CC_HOOK_ORIG     the 12-byte patch site and its stock bytes
 *   MOVIE_CC_HOOK_RESUME                          +12, an instruction boundary (E9275)
 *   MOVIE_CC_CTX_OFF                              r1 + 0x0c is the active `cc_out` (E9256)
 *   MOVIE_NAMES / MOVIE_EC / COLOR_B8             per-look tables (BM-3.2 consumes them)
 *
 * This container only installs a pass-through probe: it forwards the dispatcher's first handler
 * by absolute address (the stock `bl` at +6 is PC-relative, so replaying it from the mod would
 * call the wrong target, E9256/E9275), resumes at +12, and records the first MOVIE_NOTE_LIMIT
 * dispatches with the context and the resolved `cc_out`. It does not apply the look tables yet;
 * their write timing is BM-3.2 work. An unknown or out-of-range look count fails closed: the
 * lifecycle leaves the state magic at zero and the hook forwards without logging.
 *
 * The hook is installed by the loader only after the dispatcher still holds
 * MOVIE_CC_HOOK_ORIG (the core's `targets_original` check), so the prologue identity is verified
 * before any byte is patched. */
#include "movie_payload_generated.h"

#define MOVIE_STATE_MAGIC 0x4D564C31u /* "MVC1" */
#define MOVIE_NOTE_LIMIT 8u
#define MOVIE_LOG_PATH "/tmp_bt/mods/movie_film_sims.log"

struct movie_state {
    uint32_t magic;
    uint32_t dispatches;
};
_Static_assert(sizeof(struct movie_state) == 8, "the loader reserves 8 bytes of bss");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define MV_STATE ((volatile struct movie_state *)__smod_bss)

/* Replay of the dispatcher prologue: the first `bl` is called at its absolute address. */
extern uint32_t movie_original_cc(uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3)
    __attribute__((visibility("hidden")));

static long movie_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void movie_log(const char *tag, uint32_t v) {
    char buf[48];
    int n = 0;
    while (tag[n] && n < 24) {
        buf[n] = tag[n];
        n++;
    }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        unsigned d = (v >> s) & 0xfu;
        buf[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
    }
    buf[n++] = '\n';
    int fd = (int)movie_sc3(5, (long)MOVIE_LOG_PATH, 0x441, 0644);
    if (fd >= 0) {
        movie_sc3(4, fd, (long)buf, n);
        movie_sc3(6, fd, 0, 0);
    }
}

/* Lifecycle: validate the payload shape, arm the dispatch probe. */
__attribute__((section(".text.arri_life"), used)) void movie_life(int on) {
    volatile struct movie_state *s = MV_STATE;
    if (!on) {
        s->magic = 0u;
        return;
    }
    uint32_t n = MOVIE_N_LOOKS;
    if (n < 1u || n > (uint32_t)MOVIE_LOOK_CAP) {
        s->magic = 0u;
        movie_log("n_looks", n);
        return;
    }
    s->magic = MOVIE_STATE_MAGIC;
    /* Keep the emitted per-look tables in the container (BM-3.2 consumes them). The empty asm
     * makes the addresses live without executing anything; without it the unused const arrays are
     * dropped and the container would ship no payload. */
    __asm__ volatile("" : : "r"(MOVIE_EC), "r"(COLOR_B8), "r"(MOVIE_EC_STOCK),
                     "r"(COLOR_B8_STOCK), "r"(MOVIE_NAMES), "r"(MOVIE_LUT_IDX));
    movie_log("movie_on", (n << 16) | (uint32_t)MOVIE_N_SLOTS);
}

/* Dispatcher entry hook: reproduce the frame setup, call the stock handler absolutely, resume at
 * +12, and log the first few calls. `a1` is the dispatcher context (`r1`); `r1 + MOVIE_CC_CTX_OFF`
 * is the active output record (E9256). The returned value is the stock function's own return. */
__attribute__((section(".text.arri_life"), used))
uint32_t movie_cc_hook(uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3) {
    volatile struct movie_state *s = MV_STATE;
    uint32_t n = s->dispatches;
    if (s->magic == MOVIE_STATE_MAGIC && n < MOVIE_NOTE_LIMIT &&
        a1 >= 0x00100000u && (a1 & 3u) == 0u && a1 <= 0xffffffffu - (uint32_t)MOVIE_CC_CTX_OFF) {
        uint32_t ctx = a1;
        uint32_t cc = *(const volatile uint32_t *)(uintptr_t)(ctx + (uint32_t)MOVIE_CC_CTX_OFF);
        movie_log("ccdispatch", ctx);
        movie_log("ccout", cc);
        s->dispatches = n + 1u;
    }
    return movie_original_cc(a0, a1, a2, a3);
}

#endif /* LIVE_MOVIE */
