/* FocusBracket: SMOD v2 + BUS1 v3 focus bracketing for Sony ILCE-7C FW 2.03.
 *
 * Author / contributor: taylptrsn
 *
 * Status: ILCE-7C FW 2.03 offline / Unicorn-verified only (not run on a camera).
 *
 * Mechanism:
 *   - fb_on() arms the mod: it discovers libObj.so / viewUnified2.so runtime
 *     bases and the BUS1 MlBusApi from /proc/self/maps (same pattern as
 *     EShutterSpeed), acquires the BUS1 capture_owner lock (freezing the
 *     EShutterSpeed hybrid worker and WiFiSync capture paths), and subscribes
 *     ev (-90), ui_drain, and render (BEFORE, +20) on BUS1 v3.
 *   - A user S2 press (EventManager 0x15010032) seen by the ev callback starts
 *     the bracket worker; that press is frame 1 (stock camera shoots it), the
 *     worker posts S2 press/release (35 ms pulse) for frames 2..N via
 *     EventManager::push, steps focus between frames with
 *     MWF::ObjIf::IssueCommandSync (0x3100, 0x6530) PARAMID_STEP_FOCUS_DIR
 *     0x9c40 = 0x68c near / 0x68d far, and waits for each save to complete via
 *     the WriteStillComp hook (libObj.so file VA 0x90be24) with a bounded
 *     25 s timeout per frame (250 x 100 ms polls, spec PR 3.2 bound).
 *   - Exp Smooth (SMNU row 4) AE-locks through
 *     CmnViewModelWrpCameraAel::setAel (viewUnified2.so +0x49f638), marshaled
 *     strictly on ui_tid via ui_drain (setAel allocates with _Znwj).
 *     setAel(0) is queued on every exit path (finish, MENU/PLAY dispose,
 *     fb_off, POWER_OFF).
 *   - fb_off() is bounded: it bumps the session generation, polls the worker
 *     for <= 500 ms, then joins (or detaches a generation-guarded worker).
 *
 * Deferred (documented, fail-safe): Cont-drive refusal needs a verified
 * drive-mode property read, which is not yet resolved for FW 2.03; arm
 * therefore relies on capture_owner + the 35 ms S2 pulse. PR 2.1 RE slice
 * owns that property proof.
 *
 * Log: none (state is inspectable via __smod_bss; last_err kept in state).
 */
#include <stdint.h>

/* ---- ILCE-7C FW 2.03 libObj.so file VAs (runtime = libobj_base + VA) ---- */
#define FB_OFF_GET_OBJ_HANDLE   0x003C786Fu /* Thumb thunk -> getter tail (spec-resolved) */
#define FB_OFF_OBJMSG_CTOR      0x0010B304u /* PLT: MWF::ObjMsg::ObjMsg(uint, uint) */
#define FB_OFF_OBJMSG_DTOR      0x0010AAE4u /* PLT: MWF::ObjMsg::~ObjMsg() */
#define FB_OFF_OBJMSG_ADDPARAM  0x0010E404u /* PLT: ObjMsg::AddParam(uint, Param const *) */
#define FB_OFF_PARAM_INT_CTOR   0x0010BE84u /* PLT: ParamStd_Template<int>::ctor(int) */
#define FB_OFF_PARAM_INT_DTOR   0x0010A424u /* PLT: ParamStd_Template<int>::dtor() */
#define FB_OFF_ISSUE_CMD_SYNC   0x0010BA48u /* PLT: MWF::ObjIf::IssueCommandSync */
#define FB_OFF_PTHREAD_CREATE   0x0010C600u /* PLT (matches EShutterSpeed) */
#define FB_OFF_PTHREAD_DETACH   0x00109FECu /* PLT (matches EShutterSpeed) */
#define FB_OFF_PTHREAD_JOIN     0x00109CA8u /* PLT */
#define FB_OFF_USLEEP           0x0010FB50u /* PLT (matches EShutterSpeed) */
#define FB_OFF_ZNWJ             0x00108C44u /* PLT: operator new(uint) */
#define FB_OFF_EVENT_CTOR       0x008A02E9u /* Thumb T: Event::Event(uint, uchar, uchar) */
#define FB_OFF_EVENT_PUSH       0x008A1895u /* Thumb T: EventManager::push(Event *, bool) */
#define FB_OFF_G_PEVTMGR        0x0148D210u /* BSS: g_pEvtMgr */
/* WriteStillComp hook (file VA; ref runtime VA = 0x05d18000 + VA, RLC1-relocated) */
#define FB_WRITE_STILL_REF      0x06623E24u /* 0x05d18000 + 0x90be24 */
#define FB_WRITE_STILL_PROLOGUE "2de9f04f0d46f5498fb00446"

/* ---- ILCE-7C FW 2.03 viewUnified2.so file VA ---- */
#define FB_OFF_SET_AEL          0x0049F639u /* Thumb T: CmnViewModelWrpCameraAel::setAel(int) */

/* ---- EventManager IDs (ILCE-7C FW 2.03) ---- */
#define FB_KEY_S2_PRESS         0x15010032u
#define FB_KEY_S2_RELEASE       0x15010031u
#define FB_KEY_MENU             0x150100F0u
#define FB_KEY_MENU_REL         0x150100F2u
#define FB_KEY_PLAY             0x150100D0u
#define FB_KEY_PLAY_REL         0x150100D2u
#define FB_KEY_POWER_OFF        0x15010012u

#define FB_OBJID_CAMERA         8u
#define FB_MSG_CAT_CAMERA       0x3100u
#define FB_MSG_ID_STEP_FOCUS    0x6530u
#define FB_PARAM_STEP_DIR       0x9C40u
#define FB_VAL_STEP_NEAR        0x68Cu
#define FB_VAL_STEP_FAR         0x68Du

#define FB_BUS_OWNER            0x46534231u /* unique per-mod BUS1 owner token */
#define FB_BUS_API_MAGIC        0x31535542u /* "BUS1" */
#define FB_SHIM_MAGIC           0x4853324Du /* "M2SH" */
#define FB_SHIM_SLOT_OFF        0x2800u     /* libtestcmd.so base + off -> ShimState* */
#define FB_RENDER_BEFORE        0u

#define FB_OSD_W                640u
#define FB_OSD_H                480u
#define FB_OSD_A_PA             0x22AB2000u
#define FB_OSD_B_PA             0x22B48000u
#define FB_HUD_X                216u
#define FB_HUD_Y                434u
#define FB_HUD_W                104u
#define FB_HUD_H                26u

#define FB_SAVE_TIMEOUT_POLLS   250u /* 250 x 100 ms = 25 s */
#define FB_JOIN_POLLS           50u  /* 50 x 10 ms = 500 ms bounded join */
#define FB_S2_PULSE_US          35000u

#define FB_ERR_NONE             0u
#define FB_ERR_NO_BASES         1u
#define FB_ERR_NO_BUS           2u
#define FB_ERR_CAPTURE_BUSY     3u
#define FB_ERR_THREAD           4u

typedef int (*fb_bus_ev_cb_t)(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user);
typedef void (*fb_bus_render_cb_t)(void *cmd, const void *records, int count, uint8_t phase, void *user);
typedef void (*fb_bus_ui_drain_cb_t)(void *user);

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t caps;
    uint32_t reserved0;
    int      (*ev_subscribe)(uint32_t owner, int8_t prio, fb_bus_ev_cb_t cb, void *user);
    int      (*ev_unsubscribe)(int handle);
    int      (*push_event)(uint32_t event_id, uint8_t type, uint8_t flag);
    int      (*render_subscribe)(uint32_t owner, uint8_t phase, int8_t prio, fb_bus_render_cb_t cb, void *user);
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
    int      (*ui_drain_register)(uint32_t owner, fb_bus_ui_drain_cb_t cb, void *user);
    int      (*ui_drain_unregister)(int handle);
    void    *raw_input_subscribe;
    void    *raw_input_unsubscribe;
    int      (*bkup_ovr_set)(uint32_t owner, uint32_t bk4_id, const void *data, uint8_t len, uint8_t flags);
    int      (*bkup_ovr_clear)(uint32_t owner, uint32_t bk4_id);
    int      (*modal_try_acquire)(uint32_t owner);
    int      (*modal_release)(uint32_t owner);
    uint32_t (*modal_get_owner)(void);
    int      (*capture_try_acquire)(uint32_t owner);
    int      (*capture_release)(uint32_t owner);
    uint32_t (*capture_get_owner)(void);
    int      (*query_panel_dev)(void);
    int      (*query_classic_disp)(void);
    int      (*query_fn_menu)(void);
} fb_bus_api_t;

_Static_assert(__builtin_offsetof(fb_bus_api_t, query_live_view) == 0x3Cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(fb_bus_api_t, cleanup_owner) == 0x54u, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(fb_bus_api_t, ui_drain_register) == 0x58u, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(fb_bus_api_t, capture_try_acquire) == 0x7Cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(fb_bus_api_t, capture_release) == 0x80u, "MlBusApi ABI");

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
} fb_shim_state_t;

_Static_assert(__builtin_offsetof(fb_shim_state_t, bus_api_magic) == 0x34u, "ShimState ABI");
_Static_assert(__builtin_offsetof(fb_shim_state_t, bus_api) == 0x38u, "ShimState ABI");

struct fb_state {
    uint8_t  cfg[8];            /* SMNU bss_off 0; loader writes per-row indices as bytes */
    uint32_t libobj_base;
    uint32_t view_base;
    uint32_t bus_api_va;
    uint32_t osd_a;
    uint32_t osd_b;
    int32_t  ev_h;
    int32_t  drain_h;
    int32_t  render_h;
    volatile uint32_t armed;
    volatile uint32_t running;
    volatile uint32_t worker_active;
    volatile uint32_t save_seq;
    volatile uint32_t shots_done;
    volatile uint32_t steps_done;
    volatile uint32_t gen;      /* session generation; bumped on off/abort */
    volatile uint32_t pending_ael;
    volatile uint32_t applied_ael;
    uint32_t worker_tid;
    uint32_t capture_held;
    uint32_t shots_total;
    uint32_t hud_was_drawn;
    uint32_t last_err;
};
_Static_assert(sizeof(struct fb_state) == 96u, "state size must match --bss 96");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
#define ST ((volatile struct fb_state *)__smod_bss)

/* ---- raw syscalls (same shape as EShutterSpeed) ---- */
static long fb_sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static int fb_usleep(uint32_t us) {
    volatile struct fb_state *st = ST;
    if (!st->libobj_base) return -1;
    typedef int (*usleep_fn_t)(uint32_t);
    usleep_fn_t fn = (usleep_fn_t)(uintptr_t)(st->libobj_base + FB_OFF_USLEEP);
    return fn(us);
}

static uint32_t fb_parse_hex(const char *s, int *n) {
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

static int fb_path_ends_with(const char *line, int len, const char *suffix) {
    int sl = 0;
    while (suffix[sl]) sl++;
    if (len < sl) return 0;
    for (int i = 0; i < sl; i++) {
        if (line[len - sl + i] != suffix[i]) return 0;
    }
    return 1;
}

static int fb_valid_va(uint32_t va) {
    return va >= 0x00100000u && (va & 3u) == 0u;
}

/* Discover runtime bases + BUS1 API from /proc/self/maps (EShutterSpeed pattern). */
static fb_bus_api_t *fb_discover(volatile struct fb_state *st) {
    long fd = fb_sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return (fb_bus_api_t *)0;
    char rbuf[512];
    char line[192];
    int llen = 0;
    uint32_t libtestcmd_base = 0u;
    const uint32_t min_osd = FB_OSD_W * FB_OSD_H * 2u;
    for (;;) {
        long r = fb_sc3(3 /* read */, fd, (long)rbuf, (long)sizeof(rbuf));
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
            uint32_t lo = fb_parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            uint32_t hi = fb_parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            int perm_w = (line[p] && line[p + 1] == 'w') ? 1 : 0;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = fb_parse_hex(line + p, &n3);
            if (n3 <= 0 || !fb_valid_va(lo) || hi <= lo) continue;
            if (pgoff == FB_OSD_A_PA && perm_w && (hi - lo) >= min_osd) {
                st->osd_a = lo;
            } else if (pgoff == FB_OSD_B_PA && perm_w && (hi - lo) >= min_osd) {
                st->osd_b = lo;
            } else if (pgoff == 0u) {
                if (libtestcmd_base == 0u && fb_path_ends_with(line, cur_len, "/libtestcmd.so") &&
                    (hi - lo) >= (FB_SHIM_SLOT_OFF + 4u)) {
                    libtestcmd_base = lo;
                } else if (st->view_base == 0u && fb_path_ends_with(line, cur_len, "/viewUnified2.so")) {
                    st->view_base = lo;
                } else if (st->libobj_base == 0u && fb_path_ends_with(line, cur_len, "/libObj.so")) {
                    st->libobj_base = lo;
                }
            }
        }
    }
    fb_sc3(6 /* close */, fd, 0, 0);

    if (!fb_valid_va(libtestcmd_base)) return (fb_bus_api_t *)0;
    uint32_t shim_va = *(const volatile uint32_t *)(uintptr_t)(libtestcmd_base + FB_SHIM_SLOT_OFF);
    if (!fb_valid_va(shim_va)) return (fb_bus_api_t *)0;
    const volatile fb_shim_state_t *sh = (const volatile fb_shim_state_t *)(uintptr_t)shim_va;
    if (sh->magic != FB_SHIM_MAGIC || sh->bus_api_magic != FB_BUS_API_MAGIC) return (fb_bus_api_t *)0;
    uint32_t bus_va = (uint32_t)(uintptr_t)sh->bus_api;
    if (!fb_valid_va(bus_va)) return (fb_bus_api_t *)0;
    fb_bus_api_t *bus = (fb_bus_api_t *)(uintptr_t)bus_va;
    if (bus->magic != FB_BUS_API_MAGIC || bus->version < 1u || !bus->ev_subscribe) return (fb_bus_api_t *)0;
    st->bus_api_va = bus_va;
    return bus;
}

static fb_bus_api_t *fb_bus(void) {
    volatile struct fb_state *st = ST;
    if (st->bus_api_va && fb_valid_va(st->bus_api_va)) {
        fb_bus_api_t *bus = (fb_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == FB_BUS_API_MAGIC && bus->version >= 3u) return bus;
    }
    return fb_discover(st);
}

/* ---- libObj call helpers (all fail-safe on missing base) ---- */
#define FB_LIBOBJ_FN(st, off, type) ((type)(uintptr_t)((st)->libobj_base + (off)))

static void fb_post_key_event(uint32_t ev_id) {
    volatile struct fb_state *st = ST;
    if (!st->libobj_base) return;
    void *volatile *slot = (void *volatile *)(uintptr_t)(st->libobj_base + FB_OFF_G_PEVTMGR);
    void *mgr = *slot;
    if (!mgr) return;
    typedef void *(*new_fn_t)(uint32_t);
    typedef void (*ctor_fn_t)(void *, uint32_t, uint8_t, uint8_t);
    typedef void (*push_fn_t)(void *, void *, int);
    void *ev = FB_LIBOBJ_FN(st, FB_OFF_ZNWJ, new_fn_t)(0x28u);
    if (!ev) return;
    FB_LIBOBJ_FN(st, FB_OFF_EVENT_CTOR, ctor_fn_t)(ev, ev_id, 4u, 1u);
    FB_LIBOBJ_FN(st, FB_OFF_EVENT_PUSH, push_fn_t)(mgr, ev, 1);
}

static int fb_step_focus_once(int far) {
    volatile struct fb_state *st = ST;
    if (!st->libobj_base) return -1;
    typedef void *(*get_handle_fn_t)(uint32_t);
    typedef void (*objmsg_ctor_fn_t)(void *, uint32_t, uint32_t);
    typedef void (*objmsg_dtor_fn_t)(void *);
    typedef void (*addparam_fn_t)(void *, uint32_t, const void *);
    typedef void (*param_ctor_fn_t)(void *, int32_t);
    typedef void (*param_dtor_fn_t)(void *);
    typedef int (*issue_fn_t)(void *, void *, void *);
    void *cam = FB_LIBOBJ_FN(st, FB_OFF_GET_OBJ_HANDLE, get_handle_fn_t)(FB_OBJID_CAMERA);
    if (!cam) return -1;
    uint32_t cmd[4];
    uint32_t reply[4];
    uint32_t param[4];
    FB_LIBOBJ_FN(st, FB_OFF_OBJMSG_CTOR, objmsg_ctor_fn_t)(cmd, FB_MSG_CAT_CAMERA, FB_MSG_ID_STEP_FOCUS);
    FB_LIBOBJ_FN(st, FB_OFF_OBJMSG_CTOR, objmsg_ctor_fn_t)(reply, 0u, 0u);
    FB_LIBOBJ_FN(st, FB_OFF_PARAM_INT_CTOR, param_ctor_fn_t)(param, far ? (int32_t)FB_VAL_STEP_FAR : (int32_t)FB_VAL_STEP_NEAR);
    FB_LIBOBJ_FN(st, FB_OFF_OBJMSG_ADDPARAM, addparam_fn_t)(cmd, FB_PARAM_STEP_DIR, param);
    FB_LIBOBJ_FN(st, FB_OFF_PARAM_INT_DTOR, param_dtor_fn_t)(param);
    int rc = FB_LIBOBJ_FN(st, FB_OFF_ISSUE_CMD_SYNC, issue_fn_t)(cam, cmd, reply);
    FB_LIBOBJ_FN(st, FB_OFF_OBJMSG_DTOR, objmsg_dtor_fn_t)(reply);
    FB_LIBOBJ_FN(st, FB_OFF_OBJMSG_DTOR, objmsg_dtor_fn_t)(cmd);
    st->steps_done++;
    return rc;
}

static uint32_t fb_map_step_width(uint32_t idx) {
    switch (idx) {
        case 0: return 1u;
        case 1: return 2u;
        case 2: return 4u;
        case 3: return 6u;
        case 4: return 8u;
        case 5: return 10u;
        default: return 4u;
    }
}

static uint32_t fb_map_shots(uint32_t idx) {
    switch (idx) {
        case 0: return 5u;
        case 1: return 15u;
        case 2: return 35u;
        case 3: return 40u;
        case 4: return 60u;
        case 5: return 100u;
        default: return 35u;
    }
}

static uint32_t fb_map_interval_ms(uint32_t idx) {
    switch (idx) {
        case 0: return 0u;
        case 1: return 1000u;
        case 2: return 2000u;
        case 3: return 3000u;
        case 4: return 5000u;
        case 5: return 10000u;
        default: return 0u;
    }
}

static int fb_seq_alive(volatile struct fb_state *st, uint32_t gen0) {
    return st->running && st->gen == gen0;
}

/* BUS1 capture_owner helpers. Core semantics (core.c bus_capture_try_acquire):
 * returns 1 when acquired (or already owner), 0 when held by another owner. */
static int fb_capture_acquire(volatile struct fb_state *st) {
    if (st->capture_held) return 0;
    fb_bus_api_t *bus = fb_bus();
    if (!bus || bus->version < 3u || !bus->capture_try_acquire) return -1;
    if (bus->capture_try_acquire(FB_BUS_OWNER) != 1) return -1;
    st->capture_held = 1u;
    return 0;
}

static void fb_capture_release(volatile struct fb_state *st) {
    uint32_t was = __atomic_exchange_n((uint32_t *)(void *)&st->capture_held, 0u, __ATOMIC_ACQ_REL);
    if (!was) return;
    if (st->bus_api_va && fb_valid_va(st->bus_api_va)) {
        fb_bus_api_t *bus = (fb_bus_api_t *)(uintptr_t)st->bus_api_va;
        if (bus->magic == FB_BUS_API_MAGIC && bus->version >= 3u && bus->capture_release) {
            (void)bus->capture_release(FB_BUS_OWNER);
        }
    }
}

static void *fb_worker(void *arg) {
    (void)arg;
    volatile struct fb_state *st = ST;
    uint32_t gen0 = st->gen;
    uint32_t mode = st->cfg[0];
    uint32_t exp_smooth = st->cfg[4] ? 1u : 0u;
    uint32_t step_w, shots, order, interval_ms;
    if (mode == 0u) {
        step_w = 8u; shots = 5u; order = 0u; interval_ms = 0u;
    } else if (mode == 1u) {
        step_w = 2u; shots = 40u; order = st->cfg[3] ? 1u : 0u; interval_ms = 1000u;
    } else {
        step_w = fb_map_step_width(st->cfg[1]);
        shots = fb_map_shots(st->cfg[2]);
        order = st->cfg[3] ? 1u : 0u;
        interval_ms = fb_map_interval_ms(st->cfg[5]);
    }
    st->shots_total = shots;
    if (exp_smooth) st->pending_ael = 1u;

    for (uint32_t i = 0; i < shots; i++) {
        if (!fb_seq_alive(st, gen0)) break;
        if (i > 0u) {
            /* Frame 1 is the user's own S2 press that started this worker. */
            fb_post_key_event(FB_KEY_S2_PRESS);
            fb_usleep(FB_S2_PULSE_US);
            fb_post_key_event(FB_KEY_S2_RELEASE);
            if (!fb_seq_alive(st, gen0)) break;
        }
        uint32_t prev_seq = __atomic_load_n(&st->save_seq, __ATOMIC_ACQUIRE);
        for (uint32_t w = 0; w < FB_SAVE_TIMEOUT_POLLS; w++) {
            if (__atomic_load_n(&st->save_seq, __ATOMIC_ACQUIRE) != prev_seq) break;
            if (!fb_seq_alive(st, gen0)) break;
            fb_usleep(100000u);
        }
        if (!fb_seq_alive(st, gen0)) break;
        st->shots_done = i + 1u;
        if (i + 1u >= shots) break;

        if (interval_ms > 0u) {
            uint32_t chunks = interval_ms / 100u;
            for (uint32_t c = 0; c < chunks; c++) {
                if (!fb_seq_alive(st, gen0)) break;
                fb_usleep(100000u);
            }
            if (!fb_seq_alive(st, gen0)) break;
        }

        if (order == 0u) {
            for (uint32_t s = 0; s < step_w; s++) {
                if (!fb_seq_alive(st, gen0)) break;
                if (fb_step_focus_once(1) != 0) break;
                fb_usleep(40000u);
            }
        } else {
            int far = (i & 1u) ? 1 : 0;
            uint32_t n = (i + 1u) * step_w;
            for (uint32_t s = 0; s < n; s++) {
                if (!fb_seq_alive(st, gen0)) break;
                if (fb_step_focus_once(far) != 0) break;
                fb_usleep(40000u);
            }
        }
    }

    if (exp_smooth) st->pending_ael = 0u;
    fb_capture_release(st);
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

static int fb_start_worker(volatile struct fb_state *st) {
    if (st->worker_active || st->running) return -1;
    if (st->worker_tid) {
        typedef int (*join_fn_t)(uint32_t, void **);
        FB_LIBOBJ_FN(st, FB_OFF_PTHREAD_JOIN, join_fn_t)(st->worker_tid, (void **)0);
        st->worker_tid = 0u;
    }
    if (fb_capture_acquire(st) != 0) { st->last_err = FB_ERR_CAPTURE_BUSY; return -1; }
    st->shots_done = 0u;
    st->steps_done = 0u;
    __atomic_store_n(&st->running, 1u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 1u, __ATOMIC_RELEASE);
    typedef int (*create_fn_t)(uint32_t *, void *, void *(*)(void *), void *);
    uint32_t tid = 0u;
    if (FB_LIBOBJ_FN(st, FB_OFF_PTHREAD_CREATE, create_fn_t)(&tid, (void *)0, fb_worker, (void *)0) != 0 || tid == 0u) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
        st->last_err = FB_ERR_THREAD;
        fb_capture_release(st);
        return -1;
    }
    st->worker_tid = tid;
    return 0;
}

/* ---- BUS1 callbacks ---- */
static void fb_ui_drain_cb(void *user) {
    (void)user;
    volatile struct fb_state *st = ST;
    uint32_t want = st->pending_ael;
    if (want == st->applied_ael || !st->view_base) return;
    typedef void (*set_ael_fn_t)(int);
    set_ael_fn_t fn = (set_ael_fn_t)(uintptr_t)(st->view_base + FB_OFF_SET_AEL);
    fn(want ? 1 : 0);
    st->applied_ael = want;
}

static int fb_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify; (void)user;
    volatile struct fb_state *st = ST;
    if (event_id == FB_KEY_POWER_OFF) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        st->gen++;
        st->armed = 0u;
        st->pending_ael = 0u;
        if (!st->worker_active) fb_capture_release(st);
        return 0; /* MLV2_EVT_PASS; POWER_OFF is unswallowable regardless */
    }
    if (!st->armed && !st->running) return 0;
    if (event_id == FB_KEY_MENU || event_id == FB_KEY_MENU_REL ||
        event_id == FB_KEY_PLAY || event_id == FB_KEY_PLAY_REL) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        st->gen++;
        st->armed = 0u;
        st->pending_ael = 0u;
        if (!st->worker_active) fb_capture_release(st);
        return 0;
    }
    if (event_id == FB_KEY_S2_PRESS && st->armed && !st->running && !st->worker_active) {
        (void)fb_start_worker(st);
    }
    return 0;
}

/* ---- progress HUD (direct OSD framebuffer pill, EShutterSpeed pattern) ---- */
static uint8_t fb_glyph_row(char c, uint32_t row) {
    static const uint8_t glyphs[16][7] = {
        {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}, /* F */
        {0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E}, /* B */
        {0x0E,0x11,0x11,0x1F,0x11,0x11,0x11}, /* A */
        {0x1E,0x11,0x11,0x1E,0x14,0x12,0x11}, /* R */
        {0x11,0x1B,0x15,0x13,0x11,0x11,0x11}, /* M */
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
        {0x01,0x01,0x02,0x04,0x08,0x10,0x10}, /* / */
    };
    if (row >= 7u) return 0u;
    int idx = -1;
    if (c == 'F') idx = 0;
    else if (c == 'B') idx = 1;
    else if (c == 'A') idx = 2;
    else if (c == 'R') idx = 3;
    else if (c == 'M') idx = 4;
    else if (c >= '0' && c <= '9') idx = 5 + (c - '0');
    else if (c == '/') idx = 15;
    if (idx < 0) return 0u;
    return glyphs[idx][row];
}

static void fb_hud_rect(volatile uint16_t *fb, uint32_t x0, uint32_t y0, uint32_t w, uint32_t h, uint16_t col) {
    for (uint32_t y = y0; y < y0 + h && y < FB_OSD_H; y++) {
        volatile uint16_t *row = fb + y * FB_OSD_W;
        for (uint32_t x = x0; x < x0 + w && x < FB_OSD_W; x++) {
            row[x] = col;
        }
    }
}

static void fb_hud_text(volatile uint16_t *fb, uint32_t x0, uint32_t y0, const char *s, uint16_t col) {
    uint32_t cx = x0;
    while (*s && cx + 10u < FB_HUD_X + FB_HUD_W) {
        char ch = *s++;
        if (ch != ' ') {
            for (uint32_t gr = 0; gr < 7u; gr++) {
                uint8_t bits = fb_glyph_row(ch, gr);
                for (uint32_t gc = 0; gc < 5u; gc++) {
                    if (!(bits & (uint8_t)(0x10u >> gc))) continue;
                    for (uint32_t dy = 0; dy < 2u; dy++) {
                        for (uint32_t dx = 0; dx < 2u; dx++) {
                            uint32_t x = cx + gc * 2u + dx;
                            uint32_t y = y0 + gr * 2u + dy;
                            if (x < FB_OSD_W && y < FB_OSD_H) fb[y * FB_OSD_W + x] = col;
                        }
                    }
                }
            }
        }
        cx += 12u;
    }
}

static void fb_hud_draw_to(volatile uint16_t *fb, volatile struct fb_state *st, int show) {
    if (!fb) return;
    if (!show) {
        if (st->hud_was_drawn) fb_hud_rect(fb, FB_HUD_X, FB_HUD_Y, FB_HUD_W, FB_HUD_H, 0x0000u);
        return;
    }
    uint16_t bg = 0x222Fu;
    uint16_t fg = 0xFFFFu;
    uint16_t br = 0x888Fu;
    if (st->running) { bg = 0x048Fu; br = 0x0FFFu; }
    fb_hud_rect(fb, FB_HUD_X, FB_HUD_Y, FB_HUD_W, FB_HUD_H, bg);
    fb_hud_rect(fb, FB_HUD_X, FB_HUD_Y, FB_HUD_W, 2u, br);
    fb_hud_rect(fb, FB_HUD_X, FB_HUD_Y + FB_HUD_H - 2u, FB_HUD_W, 2u, br);
    fb_hud_rect(fb, FB_HUD_X, FB_HUD_Y, 2u, FB_HUD_H, br);
    fb_hud_rect(fb, FB_HUD_X + FB_HUD_W - 2u, FB_HUD_Y, 2u, FB_HUD_H, br);
    char txt[16];
    uint32_t n = 0;
    const char *pfx = "FB ";
    while (pfx[n]) { txt[n] = pfx[n]; n++; }
    if (!st->running && !st->worker_active) {
        const char *arm = "ARM";
        uint32_t k = 0;
        while (arm[k] && n < 15u) txt[n++] = arm[k++];
    } else {
        uint32_t vals[2];
        vals[0] = st->shots_done;
        vals[1] = st->shots_total ? st->shots_total : 1u;
        for (uint32_t k = 0; k < 2u; k++) {
            /* decimal via subtraction (no division helpers on Cortex-A5) */
            uint32_t v = vals[k];
            uint32_t d100 = 0u;
            uint32_t d10 = 0u;
            while (v >= 100u) { v -= 100u; d100++; }
            while (v >= 10u) { v -= 10u; d10++; }
            if (d100 && n < 15u) txt[n++] = (char)('0' + d100);
            if ((d100 || d10) && n < 15u) txt[n++] = (char)('0' + d10);
            if (n < 15u) txt[n++] = (char)('0' + v);
            if (k == 0u && n < 15u) txt[n++] = '/';
        }
    }
    txt[n] = '\0';
    fb_hud_text(fb, FB_HUD_X + 6u, FB_HUD_Y + 6u, txt, fg);
    st->hud_was_drawn = 1u;
}

static void fb_render_cb(void *cmd, const void *records, int count, uint8_t phase, void *user) {
    (void)cmd; (void)records; (void)count; (void)user;
    if (phase != FB_RENDER_BEFORE) return;
    volatile struct fb_state *st = ST;
    int show = (st->armed || st->running || st->worker_active) ? 1 : 0;
    if (!show && !st->hud_was_drawn) return;
    if (st->osd_a) fb_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_a, st, show);
    if (st->osd_b) fb_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_b, st, show);
    if (!show) st->hud_was_drawn = 0u;
}

__attribute__((used)) void fb_mark_saved(void) {
    volatile struct fb_state *st = ST;
    __atomic_add_fetch(&st->save_seq, 1u, __ATOMIC_SEQ_CST);
}

/* WriteStillComp trampoline: replays the libObj.so +0x90be24 prologue
 * (push.w {r4-r11, lr}; mov r5, r1; ldr r1, [pc, #0x3d4]; sub sp, #0x3c;
 *  mov r4, r0; add r1, pc [skipped: r1 pre-resolved]; add r7, sp, #0x10)
 * and resumes at libObj.so +0x90be34. Words below are reference VAs
 * (0x05d18000-based) relocated by RLC1 at load time. */
__attribute__((naked, used)) void fb_write_still_hook(void) {
    __asm__ volatile (
        "push {r0, r1, r2, r3, r12, lr}\n"  /* 6 regs = 24 B: keep 8-byte AAPCS alignment */
        "bl fb_mark_saved\n"
        "pop {r0, r1, r2, r3, r12, lr}\n"
        "stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, fp, lr}\n"
        "mov r5, r1\n"
        "ldr r1, 1f\n"            /* pre-resolved: (0x90be34 + word@0x90c200) -> ref VA */
        "sub sp, #60\n"
        "mov r4, r0\n"
        "add r7, sp, #16\n"       /* replay 0x90be32 so we resume at 0x90be34 */
        "ldr pc, 2f\n"
        ".align 2\n"
        "1: .word %c0\n"
        "2: .word %c1\n"
        : : "i"(0x06D684B0u), "i"(0x06623E35u)
    );
}

__attribute__((visibility("default")))
int fb_on(int on) {
    (void)on;
    volatile struct fb_state *st = ST;
    if (st->worker_active || st->running) return 0;
    fb_bus_api_t *bus = fb_discover(st);
    if (!st->libobj_base) { st->last_err = FB_ERR_NO_BASES; return -1; }
    if (!bus || bus->version < 3u || !bus->capture_try_acquire || !bus->ui_drain_register) {
        st->last_err = FB_ERR_NO_BUS;
        return -1;
    }
    if (fb_capture_acquire(st) != 0) {
        st->last_err = FB_ERR_CAPTURE_BUSY;
        return -1;
    }
    if (st->ev_h <= 0 && bus->ev_subscribe) {
        int h = bus->ev_subscribe(FB_BUS_OWNER, -90, fb_ev_cb, (void *)0);
        if (h > 0) st->ev_h = h;
    }
    if (st->drain_h <= 0 && bus->ui_drain_register) {
        int h = bus->ui_drain_register(FB_BUS_OWNER, fb_ui_drain_cb, (void *)0);
        if (h > 0) st->drain_h = h;
    }
    if (st->render_h <= 0 && bus->render_subscribe) {
        int h = bus->render_subscribe(FB_BUS_OWNER, FB_RENDER_BEFORE, 20, fb_render_cb, (void *)0);
        if (h > 0) st->render_h = h;
    }
    st->pending_ael = 0u;
    st->armed = 1u;
    st->last_err = FB_ERR_NONE;
    return 0;
}

__attribute__((visibility("default")))
int fb_off(int on) {
    (void)on;
    volatile struct fb_state *st = ST;
    st->armed = 0u;
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    st->gen++;
    st->pending_ael = 0u;
    if (st->worker_active) {
        for (uint32_t i = 0; i < FB_JOIN_POLLS && st->worker_active; i++) {
            (void)fb_usleep(10000u);
        }
    }
    if (st->worker_tid) {
        typedef int (*join_fn_t)(uint32_t, void **);
        typedef int (*detach_fn_t)(uint32_t);
        if (st->libobj_base && !st->worker_active) {
            (void)FB_LIBOBJ_FN(st, FB_OFF_PTHREAD_JOIN, join_fn_t)(st->worker_tid, (void **)0);
        } else if (st->libobj_base) {
            (void)FB_LIBOBJ_FN(st, FB_OFF_PTHREAD_DETACH, detach_fn_t)(st->worker_tid);
        }
        st->worker_tid = 0u;
    }
    fb_capture_release(st);
    fb_bus_api_t *bus = fb_bus();
    if (bus && bus->cleanup_owner) (void)bus->cleanup_owner(FB_BUS_OWNER);
    st->ev_h = 0;
    st->drain_h = 0;
    st->render_h = 0;
    if (st->osd_a) fb_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_a, st, 0);
    if (st->osd_b) fb_hud_draw_to((volatile uint16_t *)(uintptr_t)st->osd_b, st, 0);
    st->hud_was_drawn = 0u;
    return 0;
}

__attribute__((visibility("default")))
int fb_cfg_changed(int reason) {
    (void)reason;
    /* SMNU indices live directly in st->cfg (bss_off 0); worker reads them at start. */
    return 0;
}
