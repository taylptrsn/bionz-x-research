/* CaptureTools: SMOD v2 + BUS1 v3 bulb timer & intervalometer for ILCE-7C FW 2.03.
 *
 * Author / contributor: taylptrsn
 *
 * Status: ILCE-7C FW 2.03 offline / Unicorn-verified only (not run on a camera).
 *
 * Mechanism:
 *   - ct_on() arms the mod (AUTO_ON = 0): discovers libObj.so runtime base and
 *     the BUS1 MlBusApi from /proc/self/maps, subscribes ev (prio -90) and
 *     render (BEFORE, prio +20) for the progress pill. capture_owner is taken
 *     when a sequence starts and released when it ends (same owner contract as
 *     FocusBracket; freezes the EShutterSpeed hybrid worker / WiFiSync).
 *   - The S2 press that starts a sequence is swallowed (MLV2_EVT_SWALLOW) so
 *     the triggering finger press does not record a blip frame; the worker
 *     posts its own S2 press/release events via EventManager::push.
 *     Bulb Timer holds the virtual press for the programmed duration
 *     (10 s .. 10 min, in 100 ms abort-checked chunks) and always posts the
 *     release on exit (finish, MENU/PLAY abort, POWER_OFF path, fb_off).
 *     Intervalometer pulses S2 (35 ms) per frame with the programmed interval.
 *   - MENU / PLAY abort + disarm; POWER_OFF aborts (worker still posts the
 *     bulb release before exiting when generation allows).
 *   - ct_off() is bounded like FocusBracket (<= 500 ms poll, join or detach a
 *     generation-guarded worker), releases capture_owner, cleans up BUS1 subs.
 *
 * Deferred (documented): APO (auto-power-off) defeat via a BUS1 bkup override
 * needs a verified FW 2.03 Auto Power Off BK4 id (PR 2.1 RE slice); until then
 * long bulb exposures rely on the open shutter and interval gaps rely on the
 * worker's own activity. No unverified BKID is written.
 *
 * Log: none (state inspectable via __smod_bss; last_err kept in state).
 */
#include <stdint.h>

/* ---- ILCE-7C FW 2.03 libObj.so file VAs (runtime = libobj_base + VA) ---- */
#define CT_OFF_PTHREAD_CREATE   0x0010C600u /* PLT (matches EShutterSpeed) */
#define CT_OFF_PTHREAD_DETACH   0x00109FECu /* PLT */
#define CT_OFF_PTHREAD_JOIN     0x00109CA8u /* PLT */
#define CT_OFF_USLEEP           0x0010FB50u /* PLT */
#define CT_OFF_ZNWJ             0x00108C44u /* PLT: operator new(uint) */
#define CT_OFF_EVENT_CTOR       0x008A02E9u /* Thumb T: Event::Event(uint, uchar, uchar) */
#define CT_OFF_EVENT_PUSH       0x008A1895u /* Thumb T: EventManager::push(Event *, bool) */
#define CT_OFF_G_PEVTMGR        0x0148D210u /* BSS: g_pEvtMgr */

/* ---- EventManager IDs (ILCE-7C FW 2.03) ---- */
#define CT_KEY_S2_PRESS         0x15010032u
#define CT_KEY_S2_RELEASE       0x15010031u
#define CT_KEY_MENU             0x150100F0u
#define CT_KEY_MENU_REL         0x150100F2u
#define CT_KEY_PLAY             0x150100D0u
#define CT_KEY_PLAY_REL         0x150100D2u
#define CT_KEY_POWER_OFF        0x15010012u

#define CT_BUS_OWNER            0x46544331u /* unique per-mod BUS1 owner token */
#define CT_BUS_API_MAGIC        0x31535542u /* "BUS1" */
#define CT_SHIM_MAGIC           0x4853324Du /* "M2SH" */
#define CT_SHIM_SLOT_OFF        0x2800u
#define CT_RENDER_BEFORE        0u
#define CT_EVT_PASS             0
#define CT_EVT_SWALLOW          1

#define CT_OSD_W                640u
#define CT_OSD_H                480u
#define CT_OSD_A_PA             0x22AB2000u
#define CT_OSD_B_PA             0x22B48000u
#define CT_HUD_X                216u
#define CT_HUD_Y                434u
#define CT_HUD_W                104u
#define CT_HUD_H                26u

#define CT_JOIN_POLLS           50u /* 50 x 10 ms = 500 ms bounded join */
#define CT_S2_PULSE_US          35000u
#define CT_TOOL_OFF             0u
#define CT_TOOL_BULB            1u
#define CT_TOOL_INTERVAL        2u

#define CT_ERR_NONE             0u
#define CT_ERR_NO_BASE          1u
#define CT_ERR_NO_BUS           2u
#define CT_ERR_CAPTURE_BUSY     3u
#define CT_ERR_THREAD           4u
#define CT_ERR_TOOL_OFF         5u

typedef int (*ct_bus_ev_cb_t)(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user);
typedef void (*ct_bus_render_cb_t)(void *cmd, const void *records, int count, uint8_t phase, void *user);

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t caps;
    uint32_t reserved0;
    int      (*ev_subscribe)(uint32_t owner, int8_t prio, ct_bus_ev_cb_t cb, void *user);
    int      (*ev_unsubscribe)(int handle);
    int      (*push_event)(uint32_t event_id, uint8_t type, uint8_t flag);
    int      (*render_subscribe)(uint32_t owner, uint8_t phase, int8_t prio, ct_bus_render_cb_t cb, void *user);
    int      (*render_unsubscribe)(int handle);
    void    *ppf_subscribe;
    void    *ppf_unsubscribe;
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
    void     *ui_drain_register;
    void     *ui_drain_unregister;
    void     *raw_input_subscribe;
    void     *raw_input_unsubscribe;
    void     *bkup_ovr_set;
    void     *bkup_ovr_clear;
    void     *modal_try_acquire;
    void     *modal_release;
    void     *modal_get_owner;
    int      (*capture_try_acquire)(uint32_t owner);
    int      (*capture_release)(uint32_t owner);
    uint32_t (*capture_get_owner)(void);
    void     *query_panel_dev;
    void     *query_classic_disp;
    void     *query_fn_menu;
} ct_bus_api_t;

_Static_assert(__builtin_offsetof(ct_bus_api_t, query_live_view) == 0x3Cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(ct_bus_api_t, cleanup_owner) == 0x54u, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(ct_bus_api_t, capture_try_acquire) == 0x7Cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(ct_bus_api_t, capture_release) == 0x80u, "MlBusApi ABI");

typedef struct {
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
} ct_shim_state_t;

_Static_assert(__builtin_offsetof(ct_shim_state_t, bus_api_magic) == 0x34u, "ShimState ABI");
_Static_assert(__builtin_offsetof(ct_shim_state_t, bus_api) == 0x38u, "ShimState ABI");

struct ct_state {
    uint8_t  cfg[8];            /* SMNU bss_off 0; loader writes per-row indices as bytes */
    uint32_t libobj_base;       /* +8 */
    uint32_t bus_api_va;        /* +12 */
    uint32_t osd_a;             /* +16 */
    uint32_t osd_b;             /* +20 */
    int32_t  ev_h;              /* +24 */
    int32_t  render_h;          /* +28 */
    volatile uint32_t armed;          /* +32 */
    volatile uint32_t running;        /* +36 */
    volatile uint32_t worker_active;  /* +40 */
    volatile uint32_t shots_done;     /* +44 */
    volatile uint32_t gen;            /* +48 */
    uint32_t worker_tid;              /* +52 */
    uint32_t capture_held;            /* +56 */
    volatile uint32_t bulb_holding;   /* +60 */
    volatile uint32_t remain_s;       /* +64 */
    volatile uint32_t total_s;        /* +68 */
    volatile uint32_t shots_total;    /* +72 (0 = continuous) */
    uint32_t hud_was_drawn;           /* +76 */
    uint32_t last_err;                /* +80 */
};
_Static_assert(sizeof(struct ct_state) == 84u, "state size must match --bss 84");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
#define ST ((volatile struct ct_state *)__smod_bss)

static long ct_sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static int ct_usleep(uint32_t us) {
    volatile struct ct_state *st = ST;
    if (!st->libobj_base) return -1;
    typedef int (*usleep_fn_t)(uint32_t);
    usleep_fn_t fn = (usleep_fn_t)(uintptr_t)(st->libobj_base + CT_OFF_USLEEP);
    return fn(us);
}

static uint32_t ct_parse_hex(const char *s, int *n) {
    uint32_t v = 0;
    int i = 0;
    while (s[i] && ((s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f') || (s[i] >= 'A' && s[i] <= 'F'))) {
        char ch = s[i];
        uint32_t d = (ch <= '9') ? (uint32_t)(ch - '0') : (uint32_t)((ch | 32) - 'a' + 10);
        v = (v << 4) | d;
        i++;
    }
    *n = i;
    return v;
}

static int ct_path_ends_with(const char *line, int len, const char *suffix) {
    int sl = 0;
    while (suffix[sl]) sl++;
    if (len < sl) return 0;
    for (int i = 0; i < sl; i++) {
        if (line[len - sl + i] != suffix[i]) return 0;
    }
    return 1;
}

static int ct_valid_va(uint32_t va) {
    return va >= 0x00100000u && (va & 3u) == 0u;
}

static ct_bus_api_t *ct_discover(volatile struct ct_state *st) {
    long fd = ct_sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return (ct_bus_api_t *)0;
    char rbuf[512];
    char line[192];
    int llen = 0;
    uint32_t libtestcmd_base = 0u;
    const uint32_t min_osd = CT_OSD_W * CT_OSD_H * 2u;
    for (;;) {
        long r = ct_sc3(3 /* read */, fd, (long)rbuf, (long)sizeof(rbuf));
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
            uint32_t lo = ct_parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            uint32_t hi = ct_parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            int perm_w = (line[p] && line[p + 1] == 'w') ? 1 : 0;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = ct_parse_hex(line + p, &n3);
            if (n3 <= 0 || !ct_valid_va(lo) || hi <= lo) continue;
            if (pgoff == CT_OSD_A_PA && perm_w && (hi - lo) >= min_osd) {
                st->osd_a = lo;
            } else if (pgoff == CT_OSD_B_PA && perm_w && (hi - lo) >= min_osd) {
                st->osd_b = lo;
            } else if (pgoff == 0u) {
                if (libtestcmd_base == 0u && ct_path_ends_with(line, cur_len, "/libtestcmd.so") &&
                    (hi - lo) >= (CT_SHIM_SLOT_OFF + 4u)) {
                    libtestcmd_base = lo;
                } else if (st->libobj_base == 0u && ct_path_ends_with(line, cur_len, "/libObj.so")) {
                    st->libobj_base = lo;
                }
            }
        }
    }
    ct_sc3(6 /* close */, fd, 0, 0);

    if (!ct_valid_va(libtestcmd_base)) return (ct_bus_api_t *)0;
    uint32_t shim_va = *(const volatile uint32_t *)(uintptr_t)(libtestcmd_base + CT_SHIM_SLOT_OFF);
    if (!ct_valid_va(shim_va)) return (ct_bus_api_t *)0;
    const volatile ct_shim_state_t *sh = (const volatile ct_shim_state_t *)(uintptr_t)shim_va;
    if (sh->magic != CT_SHIM_MAGIC || sh->bus_api_magic != CT_BUS_API_MAGIC) return (ct_bus_api_t *)0;
    uint32_t bus_va = (uint32_t)(uintptr_t)sh->bus_api;
    if (!ct_valid_va(bus_va)) return (ct_bus_api_t *)0;
    ct_bus_api_t *bus = (ct_bus_api_t *)(uintptr_t)bus_va;
    if (bus->magic != CT_BUS_API_MAGIC || bus->version < 1u || !bus->ev_subscribe) return (ct_bus_api_t *)0;
    st->bus_api_va = bus_va;
    return bus;
}

static ct_bus_api_t *ct_bus(void) {
    volatile struct ct_state *st = ST;
    if (st->bus_api_va && ct_valid_va(st->bus_api_va)) {
        ct_bus_api_t *bus = (ct_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == CT_BUS_API_MAGIC && bus->version >= 3u) return bus;
    }
    return ct_discover(st);
}

#define CT_LIBOBJ_FN(st, off, type) ((type)(uintptr_t)((st)->libobj_base + (off)))

static void ct_post_key_event(uint32_t ev_id) {
    volatile struct ct_state *st = ST;
    if (!st->libobj_base) return;
    void *volatile *slot = (void *volatile *)(uintptr_t)(st->libobj_base + CT_OFF_G_PEVTMGR);
    void *mgr = *slot;
    if (!mgr) return;
    typedef void *(*new_fn_t)(uint32_t);
    typedef void (*ctor_fn_t)(void *, uint32_t, uint8_t, uint8_t);
    typedef void (*push_fn_t)(void *, void *, int);
    void *ev = CT_LIBOBJ_FN(st, CT_OFF_ZNWJ, new_fn_t)(0x28u);
    if (!ev) return;
    CT_LIBOBJ_FN(st, CT_OFF_EVENT_CTOR, ctor_fn_t)(ev, ev_id, 4u, 1u);
    CT_LIBOBJ_FN(st, CT_OFF_EVENT_PUSH, push_fn_t)(mgr, ev, 1);
}

static uint32_t ct_map_bulb_s(uint32_t idx) {
    switch (idx) {
        case 0: return 10u;
        case 1: return 30u;
        case 2: return 60u;
        case 3: return 120u;
        case 4: return 300u;
        case 5: return 600u;
        default: return 30u;
    }
}

static uint32_t ct_map_interval_s(uint32_t idx) {
    switch (idx) {
        case 0: return 1u;
        case 1: return 2u;
        case 2: return 5u;
        case 3: return 10u;
        case 4: return 30u;
        case 5: return 60u;
        default: return 5u;
    }
}

static uint32_t ct_map_shots(uint32_t idx) {
    switch (idx) {
        case 0: return 5u;
        case 1: return 10u;
        case 2: return 25u;
        case 3: return 50u;
        case 4: return 100u;
        case 5: return 0u; /* continuous until abort */
        default: return 5u;
    }
}

static int ct_seq_alive(volatile struct ct_state *st, uint32_t gen0) {
    return st->running && st->gen == gen0;
}

/* BUS1 capture_owner helpers. Core semantics (core.c bus_capture_try_acquire):
 * returns 1 when acquired (or already owner), 0 when held by another owner. */
static void ct_capture_release(volatile struct ct_state *st) {
    uint32_t was = __atomic_exchange_n((uint32_t *)(void *)&st->capture_held, 0u, __ATOMIC_ACQ_REL);
    if (!was) return;
    if (st->bus_api_va && ct_valid_va(st->bus_api_va)) {
        ct_bus_api_t *bus = (ct_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == CT_BUS_API_MAGIC && bus->version >= 3u && bus->capture_release) {
            (void)bus->capture_release(CT_BUS_OWNER);
        }
    }
}

/* sleep_ms in 100 ms abort-checked chunks; returns 0 if aborted. */
static int ct_sleep_ms(volatile struct ct_state *st, uint32_t gen0, uint32_t ms) {
    uint32_t chunks = ms / 100u;
    for (uint32_t c = 0; c < chunks; c++) {
        if (!ct_seq_alive(st, gen0)) return 0;
        ct_usleep(100000u);
    }
    return ct_seq_alive(st, gen0) ? 1 : 0;
}

static void *ct_worker(void *arg) {
    (void)arg;
    volatile struct ct_state *st = ST;
    uint32_t gen0 = st->gen;
    uint32_t tool = st->cfg[0];

    if (tool == CT_TOOL_BULB) {
        uint32_t total = ct_map_bulb_s(st->cfg[1]);
        st->total_s = total;
        st->remain_s = total;
        st->shots_total = 1u;
        ct_post_key_event(CT_KEY_S2_PRESS);
        st->bulb_holding = 1u;
        while (st->remain_s > 0u && ct_seq_alive(st, gen0)) {
            ct_usleep(1000000u); /* 1 s chunks; remain_s updated per second */
            if (st->remain_s > 0u) st->remain_s--;
        }
        if (st->bulb_holding) {
            ct_post_key_event(CT_KEY_S2_RELEASE);
            st->bulb_holding = 0u;
        }
        if (ct_seq_alive(st, gen0)) st->shots_done = 1u;
    } else if (tool == CT_TOOL_INTERVAL) {
        uint32_t interval_s = ct_map_interval_s(st->cfg[2]);
        uint32_t shots = ct_map_shots(st->cfg[3]);
        st->shots_total = shots;
        st->total_s = interval_s;
        uint32_t i = 0u;
        while (ct_seq_alive(st, gen0)) {
            ct_post_key_event(CT_KEY_S2_PRESS);
            ct_usleep(CT_S2_PULSE_US);
            ct_post_key_event(CT_KEY_S2_RELEASE);
            if (!ct_seq_alive(st, gen0)) break;
            i++;
            st->shots_done = i;
            if (shots != 0u && i >= shots) break;
            if (!ct_sleep_ms(st, gen0, interval_s * 1000u)) break;
        }
    }

    ct_capture_release(st);
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

static int ct_start_worker(volatile struct ct_state *st) {
    if (st->cfg[0] == CT_TOOL_OFF) { st->last_err = CT_ERR_TOOL_OFF; return -1; }
    if (st->worker_active || st->running) return -1;
    if (st->worker_tid) {
        typedef int (*join_fn_t)(uint32_t, void **);
        CT_LIBOBJ_FN(st, CT_OFF_PTHREAD_JOIN, join_fn_t)(st->worker_tid, (void **)0);
        st->worker_tid = 0u;
    }
    /* capture_owner is taken for the duration of the sequence */
    ct_bus_api_t *bus = ct_bus();
    if (!bus || bus->version < 3u || !bus->capture_try_acquire) { st->last_err = CT_ERR_NO_BUS; return -1; }
    if (!st->capture_held) {
        if (bus->capture_try_acquire(CT_BUS_OWNER) != 1) { st->last_err = CT_ERR_CAPTURE_BUSY; return -1; }
        st->capture_held = 1u;
    }
    st->shots_done = 0u;
    st->bulb_holding = 0u;
    st->remain_s = 0u;
    __atomic_store_n(&st->running, 1u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 1u, __ATOMIC_RELEASE);
    typedef int (*create_fn_t)(uint32_t *, void *, void *(*)(void *), void *);
    uint32_t tid = 0u;
    if (CT_LIBOBJ_FN(st, CT_OFF_PTHREAD_CREATE, create_fn_t)(&tid, (void *)0, ct_worker, (void *)0) != 0 || tid == 0u) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
        st->last_err = CT_ERR_THREAD;
        ct_capture_release(st);
        return -1;
    }
    st->worker_tid = tid;
    return 0;
}

static void ct_worker_exited_release(volatile struct ct_state *st) {
    /* Called from ev/off when the worker has been generation-invalidated:
     * if the worker is gone and a bulb hold is still flagged, release it. */
    if (!st->worker_active && st->bulb_holding) {
        ct_post_key_event(CT_KEY_S2_RELEASE);
        st->bulb_holding = 0u;
    }
}

static int ct_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify; (void)user;
    volatile struct ct_state *st = ST;
    if (event_id == CT_KEY_POWER_OFF) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        st->gen++;
        st->armed = 0u;
        return CT_EVT_PASS;
    }
    if (!st->armed && !st->running) return CT_EVT_PASS;
    if (event_id == CT_KEY_MENU || event_id == CT_KEY_MENU_REL ||
        event_id == CT_KEY_PLAY || event_id == CT_KEY_PLAY_REL) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        st->gen++;
        st->armed = 0u;
        return CT_EVT_PASS;
    }
    if (event_id == CT_KEY_S2_PRESS && st->armed && !st->running && !st->worker_active) {
        if (ct_start_worker(st) == 0) return CT_EVT_SWALLOW;
        return CT_EVT_PASS;
    }
    if (event_id == CT_KEY_S2_RELEASE && st->running && st->bulb_holding && st->cfg[0] == CT_TOOL_BULB) {
        /* The worker owns the release of a virtual bulb hold. */
        return CT_EVT_SWALLOW;
    }
    return CT_EVT_PASS;
}

/* ---- progress HUD (direct OSD framebuffer pill) ---- */
static uint8_t ct_glyph_row(char c, uint32_t row) {
    static const uint8_t glyphs[17][7] = {
        {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}, /* C */
        {0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E}, /* T */
        {0x0E,0x11,0x11,0x1F,0x11,0x11,0x11}, /* A */
        {0x11,0x11,0x11,0x11,0x11,0x11,0x11}, /* I */
        {0x11,0x1B,0x15,0x13,0x11,0x11,0x11}, /* M */
        {0x1E,0x11,0x11,0x1E,0x14,0x12,0x11}, /* R */
        {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}, /* 0 */
        {0x04,0x0C,0x04,0x04,0x04,0x04,0x0E}, /* 1 */
        {0x0E,0x11,0x01,0x02,0x04,0x08,0x10}, /* 2 */
        {0x0E,0x11,0x01,0x06,0x01,0x11,0x0E}, /* 3 */
        {0x12,0x12,0x12,0x1F,0x02,0x02,0x02}, /* 4 */
        {0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E}, /* 5 */
        {0x0E,0x10,0x10,0x1E,0x11,0x11,0x0E}, /* 6 */
        {0x1F,0x01,0x02,0x04,0x04,0x04,0x04}, /* 7 */
        {0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E}, /* 8 */
        {0x0E,0x11,0x11,0x0F,0x01,0x01,0x0E}, /* 9 */
        {0x00,0x04,0x04,0x00,0x04,0x04,0x00}, /* : */
    };
    if (row >= 7u) return 0u;
    int idx = -1;
    if (c == 'C') idx = 0;
    else if (c == 'T') idx = 1;
    else if (c == 'A') idx = 2;
    else if (c == 'I') idx = 3;
    else if (c == 'M') idx = 4;
    else if (c == 'R') idx = 5;
    else if (c >= '0' && c <= '9') idx = 6 + (c - '0');
    else if (c == ':') idx = 16;
    if (idx < 0) return 0u;
    return glyphs[idx][row];
}

static void ct_hud_rect(volatile uint16_t *fb, uint32_t x0, uint32_t y0, uint32_t w, uint32_t h, uint16_t col) {
    for (uint32_t y = y0; y < y0 + h && y < CT_OSD_H; y++) {
        volatile uint16_t *row = fb + y * CT_OSD_W;
        for (uint32_t x = x0; x < x0 + w && x < CT_OSD_W; x++) {
            row[x] = col;
        }
    }
}

static void ct_hud_text(volatile uint16_t *fb, uint32_t x0, uint32_t y0, const char *s, uint16_t col) {
    uint32_t cx = x0;
    while (*s && cx + 10u < CT_HUD_X + CT_HUD_W) {
        char ch = *s++;
        if (ch != ' ') {
            for (uint32_t gr = 0; gr < 7u; gr++) {
                uint8_t bits = ct_glyph_row(ch, gr);
                for (uint32_t gc = 0; gc < 5u; gc++) {
                    if (!(bits & (uint8_t)(0x10u >> gc))) continue;
                    for (uint32_t dy = 0; dy < 2u; dy++) {
                        for (uint32_t dx = 0; dx < 2u; dx++) {
                            uint32_t x = cx + gc * 2u + dx;
                            uint32_t y = y0 + gr * 2u + dy;
                            if (x < CT_OSD_W && y < CT_OSD_H) fb[y * CT_OSD_W + x] = col;
                        }
                    }
                }
            }
        }
        cx += 12u;
    }
}

static uint32_t ct_append_u32(char *txt, uint32_t n, uint32_t v) {
    uint32_t d100 = 0u;
    uint32_t d10 = 0u;
    while (v >= 100u) { v -= 100u; d100++; }
    while (v >= 10u) { v -= 10u; d10++; }
    if (d100 && n < 15u) txt[n++] = (char)('0' + d100);
    if ((d100 || d10) && n < 15u) txt[n++] = (char)('0' + d10);
    if (n < 15u) txt[n++] = (char)('0' + v);
    return n;
}

static void ct_hud_draw_to(volatile uint16_t *fb, volatile struct ct_state *st, int show) {
    if (!fb) return;
    if (!show) {
        if (st->hud_was_drawn) ct_hud_rect(fb, CT_HUD_X, CT_HUD_Y, CT_HUD_W, CT_HUD_H, 0x0000u);
        return;
    }
    uint16_t bg = 0x222Fu;
    uint16_t fg = 0xFFFFu;
    uint16_t br = 0x888Fu;
    if (st->running) { bg = 0x048Fu; br = 0x0FFFu; }
    ct_hud_rect(fb, CT_HUD_X, CT_HUD_Y, CT_HUD_W, CT_HUD_H, bg);
    ct_hud_rect(fb, CT_HUD_X, CT_HUD_Y, CT_HUD_W, 2u, br);
    ct_hud_rect(fb, CT_HUD_X, CT_HUD_Y + CT_HUD_H - 2u, CT_HUD_W, 2u, br);
    ct_hud_rect(fb, CT_HUD_X, CT_HUD_Y, 2u, CT_HUD_H, br);
    ct_hud_rect(fb, CT_HUD_X + CT_HUD_W - 2u, CT_HUD_Y, 2u, CT_HUD_H, br);
    char txt[16];
    uint32_t n = 0;
    txt[n++] = 'C';
    txt[n++] = 'T';
    txt[n++] = ' ';
    if (!st->running && !st->worker_active) {
        const char *arm = "ARM";
        uint32_t k = 0;
        while (arm[k] && n < 15u) txt[n++] = arm[k++];
    } else if (st->cfg[0] == CT_TOOL_BULB) {
        uint32_t rem = st->remain_s;
        uint32_t mm = 0u;
        while (rem >= 60u) { rem -= 60u; mm++; }
        n = ct_append_u32(txt, n, mm);
        if (n < 15u) txt[n++] = ':';
        if (rem < 10u && n < 15u) txt[n++] = '0';
        n = ct_append_u32(txt, n, rem);
    } else {
        n = ct_append_u32(txt, n, st->shots_done);
        if (st->shots_total) {
            if (n < 15u) txt[n++] = '/';
            n = ct_append_u32(txt, n, st->shots_total);
        }
    }
    txt[n] = '\0';
    ct_hud_text(fb, CT_HUD_X + 6u, CT_HUD_Y + 6u, txt, fg);
    st->hud_was_drawn = 1u;
}

static void ct_render_cb(void *cmd, const void *records, int count, uint8_t phase, void *user) {
    (void)cmd; (void)records; (void)count; (void)user;
    if (phase != CT_RENDER_BEFORE) return;
    volatile struct ct_state *st = ST;
    int show = (st->armed || st->running || st->worker_active) ? 1 : 0;
    if (!show && !st->hud_was_drawn) return;
    if (st->osd_a) ct_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_a, st, show);
    if (st->osd_b) ct_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_b, st, show);
    if (!show) st->hud_was_drawn = 0u;
}

__attribute__((visibility("default")))
int ct_on(int on) {
    (void)on;
    volatile struct ct_state *st = ST;
    if (st->running || st->worker_active) return 0;
    ct_bus_api_t *bus = ct_discover(st);
    if (!st->libobj_base) { st->last_err = CT_ERR_NO_BASE; return -1; }
    if (!bus || bus->version < 3u || !bus->ev_subscribe || !bus->capture_try_acquire) {
        st->last_err = CT_ERR_NO_BUS;
        return -1;
    }
    if (st->ev_h <= 0 && bus->ev_subscribe) {
        int h = bus->ev_subscribe(CT_BUS_OWNER, -90, ct_ev_cb, (void *)0);
        if (h > 0) st->ev_h = h;
    }
    if (st->render_h <= 0 && bus->render_subscribe) {
        int h = bus->render_subscribe(CT_BUS_OWNER, CT_RENDER_BEFORE, 20, ct_render_cb, (void *)0);
        if (h > 0) st->render_h = h;
    }
    st->armed = 1u;
    st->last_err = CT_ERR_NONE;
    return 0;
}

__attribute__((visibility("default")))
int ct_off(int on) {
    (void)on;
    volatile struct ct_state *st = ST;
    st->armed = 0u;
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    st->gen++;
    if (st->worker_active) {
        for (uint32_t i = 0; i < CT_JOIN_POLLS && st->worker_active; i++) {
            (void)ct_usleep(10000u);
        }
    }
    if (st->worker_tid) {
        typedef int (*join_fn_t)(uint32_t, void **);
        typedef int (*detach_fn_t)(uint32_t);
        if (st->libobj_base && !st->worker_active) {
            (void)CT_LIBOBJ_FN(st, CT_OFF_PTHREAD_JOIN, join_fn_t)(st->worker_tid, (void **)0);
        } else if (st->libobj_base) {
            (void)CT_LIBOBJ_FN(st, CT_OFF_PTHREAD_DETACH, detach_fn_t)(st->worker_tid);
        }
        st->worker_tid = 0u;
    }
    ct_worker_exited_release(st);
    ct_capture_release(st);
    ct_bus_api_t *bus = ct_bus();
    if (bus && bus->cleanup_owner) (void)bus->cleanup_owner(CT_BUS_OWNER);
    st->ev_h = 0;
    st->render_h = 0;
    if (st->osd_a) ct_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_a, st, 0);
    if (st->osd_b) ct_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_b, st, 0);
    st->hud_was_drawn = 0u;
    return 0;
}

__attribute__((visibility("default")))
int ct_cfg_changed(int reason) {
    (void)reason;
    return 0;
}
