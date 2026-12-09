/* RecipeLab: Direct 1:1 port of voxivoid/recipe-lab-sony-pmca (77 recipes, 12 brands)
 * for Sony A7 III (ILCE-7M3 FW 4.04) Mod Loader v2 (SMOD v2 + ACTION + RLC1).
 *
 * Activated from MENU -> Mods -> Recipe Lab:
 * - Closes MENU automatically back to Live View.
 * - Left / Right : previous / next recipe (applies live via native viewUnified2 APIs).
 * - Up / Down    : jump to previous / next Brand Group (Sony, Fuji Sim, Kodak, ...).
 * - Center       : lock chosen recipe & disarm key capture (recipe persists across reboot).
 * - MENU         : disarm key capture & open MENU normally.
 * - Draws the shared a7_banner.h card (brand, n / 77, recipe name) on OSD_A (0x22A80000) & OSD_B (0x22B16000),
 *   and on another 640x480 OSD buffer when VPH ch53 scans one (a7_picker_common.h, E0869).
 * - Preset key (default C1): reopens the carousel from live view while the mod stays ON. In the open carousel
 *   C1 / C2 / C3 / AEL choose the preset key (the current one closes it, like Center); Trash sets it OFF.
 * - Picture Profile PP1..PP10 active: nothing is applied, a red card asks for PP Off (E0869).
 */
#include <stdint.h>
#include "recipe_lab_data.h"
#include "a7_banner.h"

#define RL_MAGIC        0x524c4142u /* "RLAB" */

/* Event IDs (verified on ILCE-7M3 4.04) */
/* Key event IDs, ILCE-7M3 4.04: the d-pad block is 0x62..0xa2 (suffix 2 = press, 1 = release).
 * Observed in sony-a7m3 QEMU running stock 4.04 (Enter->0x62, Up->0x72, Down->0x82, Right->0x92,
 * Left unmatched by the old table) and backed by the eMMC image: 0x...52 occurs 89 times, while
 * 0x...62/82/92/a2 occur 5-6k times each. The old table (0x52..0x92, MENU 0x102) was one row low.
 * MENU is 0x15010112 (confirmed in QEMU: menu_disarm). core.bin's post_menu_key() posts
 * 0x15010102 after an action starts; the hook retags that one post to 0x15010112. */
#define KEY_ENTER_PRESS 0x15010062u
#define KEY_ENTER_REL   0x15010061u
#define KEY_UP_PRESS    0x15010072u
#define KEY_UP_REL      0x15010071u
#define KEY_DOWN_PRESS  0x15010082u
#define KEY_DOWN_REL    0x15010081u
#define KEY_RIGHT_PRESS 0x15010092u
#define KEY_RIGHT_REL   0x15010091u
#define KEY_LEFT_PRESS  0x150100a2u
#define KEY_LEFT_REL    0x150100a1u
#define KEY_MENU_EVENT  0x15010112u
#define KEY_CORE_MENU_POST 0x15010102u

/* A7 III 4.04 OSD geometry (E0793: 640x480 RGBA4444, pitch 0x500) */
#define OSD_W           640u
#define OSD_H           480u
#define OSD_BYTES       (OSD_W * OSD_H * 2u) /* 0x96000 */
#define OSD_A_PA        0x22a80000u
#define OSD_B_PA        0x22b16000u
#include "a7_picker_common.h"

/* Reference addresses in reference_layout_ilce7m3.txt (viewUnified2.so base = 0x1436c000).
 * Every word in vu_api falls inside viewUnified2.so's reference range, so pack_mod_v2.py
 * emits RLC1 entries and core.bin relocates them at load time against /proc/self/maps.
 *
 * NOTE: PLT entries in viewUnified2.so are ARM mode (bit 0 = 0).
 *       Internal functions (ParamInt_ctor, getModelSingleton) are Thumb mode (bit 0 = 1).
 */
#define VU_REF_BASE     0x1436c000u

typedef void *(*fn_new_t)(uint32_t size);
typedef void  (*fn_plist_ctor_t)(void *self, uint32_t flag);
typedef void  (*fn_plist_add_t)(void *self, uint32_t key, void *param);
typedef void  (*fn_pint_ctor_t)(void *self, int32_t val);
typedef int   (*fn_req_exec_t)(const char *model, uint32_t cmd_id, void *plist);
typedef void *(*fn_get_model_t)(void);
typedef int   (*fn_model_set_t)(void *model, uint32_t item_id, uint32_t val);

struct vu_api_table {
    uint32_t op_new;            /* +0x15867c ARM PLT _Znwj */
    uint32_t plist_ctor;        /* +0x15d230 ARM PLT ParamList::ParamList(int) */
    uint32_t plist_add;         /* +0x15c7b8 ARM PLT ParamList::add(ulong, ParamBase*) */
    uint32_t req_exec;          /* +0x15aa58 ARM PLT CmnViewModelIfWrapper::requestModelExecute */
    uint32_t pint_ctor;         /* +0x1617cd Thumb   ParamInt::ParamInt(int) */
    uint32_t get_model;         /* +0x161951 Thumb   getModelSingleton() */
    uint32_t model_name;        /* +0x63fc55 rodata  "@M00B" */
    uint32_t bmu_inst;          /* +0x15c808 ARM PLT CmnViewBigModelUtil::getInstance() */
    uint32_t bmu_view;          /* +0x15ac80 ARM PLT CmnViewBigModelUtil::getRecViewFromDial(bool) */
    uint32_t bkup_read;         /* +0x159c54 ARM PLT BackupManager::Bkup_Read(int, void*) */
    uint32_t bkup_attr;         /* +0x158758 ARM PLT BackupManager::Bkup_Read_Setting_Attr(int, int, void*) */
};

extern const struct vu_api_table rl_vu_api __attribute__((visibility("hidden")));

struct rl_state {
    uint32_t magic;
    uint32_t armed;
    uint32_t skip_first_menu;
    uint32_t swallow_enter_rel;
    uint32_t idx;
    uint32_t osd_a;
    uint32_t osd_b;
    uint32_t osd_mapped;
    uint32_t keeper;      /* 1 while the banner keeper thread runs */
    uint32_t kstack;      /* keeper thread stack (mmap'd once, 64 KiB) */
    uint32_t idle;        /* keeper ticks (50 ms) since the last d-pad press while armed */
    uint32_t mode_evt;    /* first 0x11012xxx (dial position) event seen since on(); a different one = dial turned */
    uint32_t evt_n;       /* armed-event trace: distinct IDs logged since on() */
    uint32_t evt_seen[128]; /* armed-event trace: those IDs (each logged once, max EVT_TRACE_MAX) */
    /* E0869 (appended: the offsets above are used by the Unicorn test) */
    uint32_t hk;          /* preset key: 0 = default (A7K_DEFAULT), else A7K_* + 1 */
    uint32_t hk_down;     /* candidate-key presses swallowed whose releases are still due */
    uint32_t away;        /* A7K_AWAY_* bits while the carousel is closed */
    uint32_t hk_msg;      /* 1 = caption shows the preset key until the next d-pad press */
    uint32_t pp_block;    /* 1 = Picture Profile active: warning card, nothing applied */
    uint32_t pp_raw;      /* last a7_pp_read() value */
    uint32_t applied;     /* 1 = this ON session changed a camera setting (OFF then restores the factory look) */
    a7_scan_t scan;       /* VPH ch53 follower */
    /* C4 long press (appended after scan, whose offset the Unicorn test uses) */
    uint32_t c4_down;     /* 1 = a C4 press passed to the camera, its release still due */
    uint32_t c4_t0;       /* a7k_now_ms() of that press */
    uint32_t c1_ph;       /* C1 double press phase (a7k_c1_double) */
    uint32_t c1_t0;       /* a7k_now_ms() of the first C1 press */
    uint32_t dial_grace;  /* a7k_now_ms() | 1 of the last C1 double press (0 = none): screen-return grace */
};

_Static_assert(sizeof(struct rl_state) <= 768, "rl_state must fit --bss 768 (build script)");
extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define RL_STATE ((volatile struct rl_state *)__smod_bss)

extern uint32_t rl_original_event_push(void *mgr, void *ev, uint32_t notify)
    __attribute__((visibility("hidden")));
/* clone(CLONE_VM|FS|FILES|SIGHAND|THREAD|SYSVSEM) running entry() on stack_top (trampoline .S). */
extern long rl_spawn_thread(void (*entry)(void), uint32_t stack_top)
    __attribute__((visibility("hidden")));

/* ---------------- Freestanding Linux ARM syscalls ---------------- */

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

static void log_raw(const char *buf, int n) {
    int fd = (int)sc3(5, (long)"/tmp_bt/mods/recipe_lab.log", 0x441, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)buf, n);
        sc3(6, fd, 0, 0);
    }
}

static void log_line(const char *tag, uint32_t v) {
    char buf[48];
    int n = 0;
    while (tag[n] && n < 24) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        unsigned d = (v >> s) & 0xfu;
        buf[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
    }
    buf[n++] = '\n';
    log_raw(buf, n);
}

/* ---------------- OSD buffer discovery (/proc/self/maps + /dev/mem fallback) ---------------- */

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

static void find_osd_maps(volatile struct rl_state *s) {
    /* Re-find the camera's OSD maps on every call: switching to movie and back can unmap/move them,
     * and a cached address then points at nothing (crash on OFF after a movie round trip, 2026-12-07).
     * Our own /dev/mem maps stay valid and are kept. */
    if (!(s->osd_mapped & 1u)) s->osd_a = 0u;
    if (!(s->osd_mapped & 2u)) s->osd_b = 0u;
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd >= 0) {
        char buf[2048];
        int fill = 0;
        for (;;) {
            int r = (int)sc3(3, fd, (long)(buf + fill), (long)(sizeof(buf) - 1u - (unsigned)fill));
            if (r <= 0) break;
            fill += r;
            buf[fill] = '\0';
            int pos = 0;
            for (int i = 0; i < fill; i++) {
                if (buf[i] != '\n') continue;
                buf[i] = '\0';
                const char *line = buf + pos;
                int n1 = 0;
                uint32_t lo = parse_hex(line, &n1);
                if (n1 > 0 && line[n1] == '-') {
                    for (int k = n1; line[k]; k++) {
                        if (line[k] == '2' && line[k+1] == '2' && line[k+2] == 'a' &&
                            line[k+3] == '8' && line[k+4] == '0' && line[k+5] == '0' &&
                            line[k+6] == '0' && line[k+7] == '0') s->osd_a = lo;
                        if (line[k] == '2' && line[k+1] == '2' && line[k+2] == 'b' &&
                            line[k+3] == '1' && line[k+4] == '6' && line[k+5] == '0' &&
                            line[k+6] == '0' && line[k+7] == '0') s->osd_b = lo;
                    }
                }
                pos = i + 1;
            }
            if (pos == 0 && fill == (int)sizeof(buf) - 1) fill = 0;
            else {
                int rem = fill - pos;
                for (int i = 0; i < rem; i++) buf[i] = buf[pos + i];
                fill = rem;
            }
        }
        sc3(6, fd, 0, 0);
    }
    /* Fallback: map A7 III 4.04 OSD_A / OSD_B via /dev/mem if not already mapped in im.elf */
    if (!s->osd_a || !s->osd_b) {
        int mfd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
        if (mfd >= 0) {
            if (!s->osd_a) {
                long m = sc6(192, 0, (long)OSD_BYTES, 3, 1, mfd, (long)(OSD_A_PA >> 12));
                if (!(m < 0 && m > -4096)) { s->osd_a = (uint32_t)m; s->osd_mapped |= 1u; }
            }
            if (!s->osd_b) {
                long m = sc6(192, 0, (long)OSD_BYTES, 3, 1, mfd, (long)(OSD_B_PA >> 12));
                if (!(m < 0 && m > -4096)) { s->osd_b = (uint32_t)m; s->osd_mapped |= 2u; }
            }
            sc3(6, mfd, 0, 0);
        }
    }
}

/* ---------------- Native A7 III 4.04 Recipe Applier ---------------- */

static void *make_param_int(const volatile struct vu_api_table *api, int32_t val) {
    fn_new_t op_new = (fn_new_t)(uintptr_t)api->op_new;
    fn_pint_ctor_t pint_ctor = (fn_pint_ctor_t)(uintptr_t)api->pint_ctor;
    void *p = op_new(0x14u);
    if (p) pint_ctor(p, val);
    return p;
}

static void *make_param_list(const volatile struct vu_api_table *api) {
    fn_new_t op_new = (fn_new_t)(uintptr_t)api->op_new;
    fn_plist_ctor_t plist_ctor = (fn_plist_ctor_t)(uintptr_t)api->plist_ctor;
    void *pl = op_new(0x14u);
    if (pl) plist_ctor(pl, 0u);
    return pl;
}

/* Returns the requestModelExecute results (diagnostics, E0867): bits 0-7 Picture Effect, 8-15 Creative
 * Style, 16-23 White Balance (0xff = not sent). */
static uint32_t apply_recipe(uint32_t idx) {
    uint32_t rc = 0x00ffffffu;
    if (idx >= RL_NUM_RECIPES) return rc;
    const RecipeEntry *r = &RL_RECIPES[idx];
    const volatile struct vu_api_table *api = &rl_vu_api;
    fn_plist_add_t plist_add = (fn_plist_add_t)(uintptr_t)api->plist_add;
    fn_req_exec_t req_exec = (fn_req_exec_t)(uintptr_t)api->req_exec;
    fn_get_model_t get_model = (fn_get_model_t)(uintptr_t)api->get_model;
    const char *mname = (const char *)(uintptr_t)api->model_name;

    /* 1. Picture Effect (cmd 0x5b, key 0x2b4): always set (0 = Off for Creative Style recipes) */
    {
        void *pl = make_param_list(api);
        if (pl) {
            void *p_pe = make_param_int(api, (int32_t)r->pe);
            if (p_pe) plist_add(pl, 0x2b4u, p_pe);
            rc = (rc & ~0xffu) | ((uint32_t)req_exec(mname, 0x5bu, pl) & 0xffu);
        }
    }

    /* 2. Creative Style (cmd 0x26): 0x17f=style, 0x182=con, 0x185=sat, 0x188=sharp */
    {
        void *pl = make_param_list(api);
        if (pl) {
            int32_t sat = (r->style == 6u || r->style == 14u) ? 0 : (int32_t)r->sat;
            void *p_st = make_param_int(api, (int32_t)r->style);
            void *p_cn = make_param_int(api, (int32_t)r->con);
            void *p_sa = make_param_int(api, sat);
            void *p_sh = make_param_int(api, (int32_t)r->sharp);
            if (p_st) plist_add(pl, 0x17fu, p_st);
            if (p_cn) plist_add(pl, 0x182u, p_cn);
            if (p_sa) plist_add(pl, 0x185u, p_sa);
            if (p_sh) plist_add(pl, 0x188u, p_sh);
            rc = (rc & ~0xff00u) | (((uint32_t)req_exec(mname, 0x26u, pl) & 0xffu) << 8);
        }
    }

    /* 3. White Balance (cmd 0x12): 0x136=mode, 0x13f=kelvin/100, 0x139=ab, 0x13c=-gm */
    if (r->wb_mode != 0u) {
        void *pl = make_param_list(api);
        if (pl) {
            void *p_md = make_param_int(api, (int32_t)r->wb_mode);
            void *p_ab = make_param_int(api, (int32_t)r->ab);
            void *p_gm = make_param_int(api, -(int32_t)r->gm);
            if (p_md) plist_add(pl, 0x136u, p_md);
            if (r->wb_mode == 14u && r->kelvin100 >= 25u && r->kelvin100 <= 99u) {
                void *p_k = make_param_int(api, (int32_t)r->kelvin100);
                if (p_k) plist_add(pl, 0x13fu, p_k);
            }
            if (p_ab) plist_add(pl, 0x139u, p_ab);
            if (p_gm) plist_add(pl, 0x13cu, p_gm);
            rc = (rc & ~0xff0000u) | (((uint32_t)req_exec(mname, 0x12u, pl) & 0xffu) << 16);
        }
    }

    /* 4. DRO (Model->vtable[+0x44](0x27, val)): 0=Off, 1=Auto, 2..6=Lv1..Lv5 */
    {
        void *model = get_model();
        if (model) {
            uint32_t *vt = *(uint32_t **)model;
            if (vt && vt[0x44u / 4u]) {
                fn_model_set_t mset = (fn_model_set_t)(uintptr_t)vt[0x44u / 4u];
                uint32_t dro_val = (r->dro == 0u) ? 0u : (r->dro == 6u ? 1u : (uint32_t)r->dro + 1u);
                mset(model, 0x27u, dro_val);
            }
        }
    }
    return rc;
}

/* Picture Profile active? Logs the raw read (E0869). Read-only. */
static int pp_check(volatile struct rl_state *s) {
    const volatile struct vu_api_table *api = &rl_vu_api;
    uint32_t raw = a7_pp_read(api->bmu_inst, api->bmu_view, api->bkup_read, api->bkup_attr);
    s->pp_raw = raw;
    log_line("pp", raw);
    return a7_pp_active(raw);
}

/* ---------------- OSD banner (shared a7_banner.h card) ---------------- */

/* Banner rows of this OSD map still mapped in this process? msync(MS_ASYNC) (144 on ARM EABI) returns
 * -ENOMEM only when part of the range is not mapped (camera 2026-12-07: mincore rejected the live map, so
 * no banner). Any other error means "cannot tell" and counts as mapped (the pre-check behaviour). */
static long osd_chk(uint32_t addr) {
    uint32_t lo = (addr + A7B_ROW0_BYTES) & ~0xfffu;
    uint32_t hi = (addr + A7B_ROW1_BYTES - 1u) & ~0xfffu;
    return sc3(144, (long)lo, (long)(hi - lo + 0x1000u), 1 /* MS_ASYNC */);
}

static int osd_ok(uint32_t addr) {
    return addr && osd_chk(addr) != -12;
}

static void paint_banner(uint32_t addr, const a7_banner_t *b) {
    if (!osd_ok(addr)) return;
    if (b) a7_banner_draw((volatile uint16_t *)addr, b);
    else a7_banner_clear((volatile uint16_t *)addr);
}

static int append_uint(char *buf, int n, uint32_t v) {
    char tmp[10];
    int k = 0;
    do {
        uint32_t q = 0;
        while (v >= 10u) { v -= 10u; q++; }
        tmp[k++] = (char)('0' + (int)v);
        v = q;
    } while (v && k < 10);
    while (k > 0) buf[n++] = tmp[--k];
    return n;
}

static void paint_all(volatile struct rl_state *s, const a7_banner_t *b) {
    paint_banner(s->osd_a, b);
    paint_banner(s->osd_b, b);
    for (uint32_t i = 0u; i < 2u; i++) paint_banner(a7s_live(&s->scan, i), b);
}

static void draw_banner(volatile struct rl_state *s) {
    if (s->pp_block) {
        /* Fields assigned one by one: a constant initialiser with two string pointers would be emitted
         * as a relocated .data.rel.ro object. */
        a7_banner_t w;
        w.caption = A7PP_MSG_CAP;
        __asm__("" : "+m"(w));
        w.name = A7PP_MSG_NAME;
        w.pos = 0u;
        w.total = 0u;
        w.accent = A7B_RED;
        paint_all(s, &w);
        return;
    }
    if (s->idx >= RL_NUM_RECIPES) return;
    const RecipeEntry *r = &RL_RECIPES[s->idx];
    const char *grp = RL_GROUP_NAMES[r->group];
    char cap[48];
    int n = 0;
    const char *t = "RECIPE LAB \x04 ";
    for (int i = 0; t[i]; i++) cap[n++] = t[i];
    for (int i = 0; grp[i] && i < 12; i++) {
        char c = grp[i];
        cap[n++] = (c >= 'a' && c <= 'z') ? (char)(c - 32) : c;
    }
    cap[n++] = ' '; cap[n++] = '\x04'; cap[n++] = ' ';
    n = append_uint(cap, n, s->idx + 1u);
    cap[n++] = ' '; cap[n++] = '/'; cap[n++] = ' ';
    n = append_uint(cap, n, RL_NUM_RECIPES);
    cap[n] = '\0';
    if (s->hk_msg) {
        const char *h = "PRESET KEY \x04 ";
        n = 0;
        for (int i = 0; h[i]; i++) cap[n++] = h[i];
        n = a7k_name_put(cap, n, a7k_eff(s->hk));
        cap[n] = '\0';
    }
    a7_banner_t b = { cap, r->name, s->idx + 1u, RL_NUM_RECIPES, A7B_ORANGE };
    paint_all(s, &b);
}

static void clear_banner(volatile struct rl_state *s) {
    paint_all(s, 0);
}

/* Video diagnostics (E0867, read-only): logs every device mapping of this process ("map " + the
 * /proc/self/maps line) so a movie-mode log shows which OSD planes the camera uses there. */
#define MAPS_DIAG_MAX 48
static void maps_diag(void) {
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return;
    char buf[1024];
    int fill = 0, logged = 0;
    for (;;) {
        int r = (int)sc3(3, fd, (long)(buf + fill), (long)(sizeof(buf) - 1u - (unsigned)fill));
        if (r <= 0) break;
        fill += r;
        int pos = 0;
        for (int i = 0; i < fill; i++) {
            if (buf[i] != '\n') continue;
            int dev = 0;
            for (int k = pos; k + 4 < i; k++)
                if (buf[k] == '/' && buf[k+1] == 'd' && buf[k+2] == 'e' && buf[k+3] == 'v' && buf[k+4] == '/') { dev = 1; break; }
            if (dev && logged < MAPS_DIAG_MAX) {
                char line[120];
                int m = 0;
                line[m++] = 'm'; line[m++] = 'a'; line[m++] = 'p'; line[m++] = ' ';
                for (int k = pos; k <= i && m < (int)sizeof(line) - 1; k++) line[m++] = buf[k];
                if (line[m - 1] != '\n') line[m++] = '\n';
                log_raw(line, m);
                logged++;
            }
            pos = i + 1;
        }
        if (pos == 0) fill = 0;
        else {
            int rem = fill - pos;
            for (int i = 0; i < rem; i++) buf[i] = buf[pos + i];
            fill = rem;
        }
    }
    sc3(6, fd, 0, 0);
}

/* ---------------- Banner keeper thread ----------------
 * On the shooting screen the camera repaints its OSD plane a few seconds after every key
 * (measured in QEMU on 4.04: the banner survives ~2-3 s at 0x22a80000, then is wiped), so a
 * banner drawn only from the key handler disappears. While armed, a small thread checks four
 * edge pixels every 50 ms and redraws the banner only when the camera has painted over it.
 * It exits as soon as the mod is disarmed (lock, MENU, OFF); off() waits for it. */
#define KEEPER_STACK    0x10000u
#define KEEPER_POLL_NS  50000000L

static int banner_intact(uint32_t addr) {
    if (!osd_ok(addr)) return 1;
    return a7_banner_intact((volatile const uint16_t *)addr);
}

/* Auto-lock: while armed, a key press the mod does not use, or AUTOLOCK_TICKS keeper ticks (~10 s) without a
 * d-pad press, locks the current look (same as Enter: banner off, look kept). The armed state crashed the
 * camera in M mode (HANDOFF 4.17); locked never did. */
#define AUTOLOCK_TICKS 200u
#define PP_MSG_TICKS   80u   /* the Picture Profile warning stays ~4 s */
#define EVT_TRACE_MAX 128u
static void auto_lock(volatile struct rl_state *s, const char *why, uint32_t v) {
    if (!s->armed) return;
    s->armed = 0u;
    s->skip_first_menu = 0u;
    s->hk_msg = 0u;
    clear_banner(s);
    log_line(why, v);
}

static int keeper_should_run(volatile struct rl_state *s) {
    return s->magic == RL_MAGIC && s->armed;
}

static void rl_keeper(void) {
    volatile struct rl_state *s = RL_STATE;
    uint32_t all[2] = {0xffffffffu, 0xffffffffu};
    sc6(175, 0 /* SIG_BLOCK */, (long)all, 0, 8, 0, 0); /* process signals never land on this thread */
    for (;;) {
        while (keeper_should_run(s)) {
            a7s_poll(&s->scan);
            if (!banner_intact(s->osd_a) || !banner_intact(s->osd_b) ||
                !banner_intact(a7s_live(&s->scan, 0)) || !banner_intact(a7s_live(&s->scan, 1))) {
                draw_banner(s);
                if (!keeper_should_run(s)) clear_banner(s); /* disarmed while drawing */
            }
            long ts[2] = {0, KEEPER_POLL_NS};
            sc3(162, (long)ts, 0, 0);
            if (keeper_should_run(s)) {
                ++s->idle;
                if (s->idle % 20u == 0u) log_line("sec", s->idle / 20u);   /* trace timing marker, ~1 s */
                if (s->pp_block && s->idle >= PP_MSG_TICKS) auto_lock(s, "pp_msg_end", s->pp_raw);
                if (s->idle >= AUTOLOCK_TICKS) auto_lock(s, "autolock_idle", s->idx);
            }
        }
        s->keeper = 0u;
        __sync_synchronize();
        /* Re-armed between the loop test and the store above: keep running unless a new keeper took over. */
        if (!keeper_should_run(s) || !__sync_bool_compare_and_swap(&s->keeper, 0u, 1u)) break;
    }
}

static void keeper_start(volatile struct rl_state *s) {
    if (!s->osd_a && !s->osd_b && !s->scan.xva[0] && !s->scan.xva[1]) return;
    if (!s->kstack) {
        long m = sc6(192, 0, (long)KEEPER_STACK, 3 /* RW */, 0x22 /* PRIVATE|ANON */, -1, 0);
        if (m < 0 && m > -4096) { log_line("keeper_nomem", (uint32_t)(-m)); return; }
        s->kstack = (uint32_t)m;
    }
    if (!__sync_bool_compare_and_swap(&s->keeper, 0u, 1u)) return; /* already running */
    long tid = rl_spawn_thread(rl_keeper, (s->kstack + KEEPER_STACK - 16u) & ~7u);
    if (tid < 0) { s->keeper = 0u; log_line("keeper_err", (uint32_t)(-tid)); return; }
    log_line("keeper_on", (uint32_t)tid);
}

static void keeper_wait(volatile struct rl_state *s) {
    for (int i = 0; i < 40 && s->keeper; i++) {   /* <= 400 ms; the thread polls every 50 ms */
        long ts[2] = {0, 10000000L};
        sc3(162, (long)ts, 0, 0);
    }
}

/* ---------------- EventManager::push hook & lifecycle ---------------- */

/* Open the carousel from live view (preset key) without touching any setting: OK keeps the recipe as today.
 * With a Picture Profile active it shows the warning card instead. */
static void open_picker(volatile struct rl_state *s, uint32_t why) {
    s->skip_first_menu = 0u;
    s->idle = 0u;
    s->mode_evt = 0u;
    s->away = 0u;
    s->hk_msg = 0u;
    find_osd_maps(s);
    a7s_poll(&s->scan);
    s->pp_block = (uint32_t)pp_check(s);
    __sync_synchronize();
    s->armed = 1u;
    draw_banner(s);
    keeper_start(s);
    log_line(s->pp_block ? "hk_open_pp" : "hk_open", why);
}

/* Candidate keys (C1/C2/C3/AEL/Fn) while the carousel is open. Returns 1 = swallow. */
static int picker_key(volatile struct rl_state *s, uint32_t kc, uint32_t id) {
    if ((kc & 0xfu) == 2u) {                      /* release: ours only if we swallowed its press */
        if (!s->hk_down) return 0;
        s->hk_down--;
        return 1;
    }
    if (s->hk_down) {                             /* second id of the same press (C1 pushes two) */
        if (s->hk_down < 4u) s->hk_down++;
        return 1;
    }
    s->hk_down = 1u;
    uint32_t k = kc >> 4;
    if (k == A7K_C1 && a7k_eff(s->hk) != A7K_C1) k = A7K_C1D;   /* C1 in the carousel = C1 DOBLE */
    if (s->pp_block) { auto_lock(s, "pp_msg_key", id); return 1; }
    if (k == A7K_FN) {
        s->hk = A7K_OFF + 1u;
    } else if (k == a7k_eff(s->hk)) {
        s->armed = 0u;                            /* the preset key closes the carousel, like Center */
        s->skip_first_menu = 0u;
        s->hk_msg = 0u;
        clear_banner(s);
        log_line("hk_close", s->idx);
        return 1;
    } else {
        s->hk = k + 1u;
    }
    s->hk_msg = 1u;
    draw_banner(s);
    log_line("hk_set", a7k_eff(s->hk));
    return 1;
}

uint32_t rl_event_push(void *mgr, void *ev, uint32_t notify) {
    volatile struct rl_state *s = RL_STATE;
    if (s->magic == RL_MAGIC && ev) {
        uint32_t id = *(const volatile uint32_t *)((uintptr_t)ev + 4u);
        if (s->evt_n < EVT_TRACE_MAX) {
            /* Diagnostic: the first time each event ID is seen while armed (finds the mode-dial ID
             * among the camera's steady background events). */
            uint32_t k = 0u;
            while (k < s->evt_n && s->evt_seen[k] != id) k++;
            if (k == s->evt_n) {
                s->evt_seen[k] = id;
                s->evt_n = k + 1u;
                log_line("evt", id);
            }
        }
        uint32_t kc = a7k_decode(id);
        if (!kc && (id & 0xffff000fu) == 0x15010002u) {   /* another key: no press pending */
            s->hk_down = 0u;
            s->c4_down = 0u;
            if (s->c1_ph < 3u) s->c1_ph = 0u;
        }
        if (s->c1_ph >= 3u && (kc >> 4) == A7K_C1) {
            /* rest of a C1 double press: first release -> half-press release, the other ids swallowed */
            uint32_t r = a7k_c1_double(&s->c1_ph, &s->c1_t0, kc);
            if (r == 3u) {
                *(volatile uint32_t *)((uintptr_t)ev + 4u) = A7K_HALF_REL;
                return rl_original_event_push(mgr, ev, notify);
            }
            if (r == 4u) return 0u;
            return rl_original_event_push(mgr, ev, notify);
        }
        if (!s->armed) {
            if (s->swallow_enter_rel && id == KEY_ENTER_REL) {
                s->swallow_enter_rel = 0u;
                return 0u;
            }
            if (kc && s->hk_down) {                   /* rest of a press we swallowed */
                if ((kc & 0xfu) == 2u) s->hk_down--;
                else if (s->hk_down < 4u) s->hk_down++;
                return 0u;
            }
            uint32_t hk = a7k_eff(s->hk);
            if (hk == A7K_C1D && !s->away) {
                /* C1 twice: the 1st press keeps its stock action, the 2nd becomes a half-press (back to the
                 * viewfinder from the screen the 1st one opened) and opens the carousel */
                uint32_t r = a7k_c1_double(&s->c1_ph, &s->c1_t0, kc);
                if (r == 2u) {
                    *(volatile uint32_t *)((uintptr_t)ev + 4u) = A7K_HALF_PRESS;
                    open_picker(s, id);
                    /* Leaving the screen the 1st press opened posts several 0x11012xxx (QEMU p28f after the
                     * Fn menu: 0x11012001, 0x11012008, 0x11012009): for A7K_DIAL_GRACE_MS they only move the
                     * baseline. A real dial turn still posts 0x15070050 first, which locks. */
                    s->mode_evt = 0u;
                    s->dial_grace = a7k_now_ms() | 1u;
                    log_line("c1_double", s->idx);
                    return rl_original_event_push(mgr, ev, notify);
                }
                if (r) return rl_original_event_push(mgr, ev, notify);
            }
            if (hk == A7K_C4L && !s->away) {
                /* C4 held: the press reaches the camera, the release opens the carousel after A7K_HOLD_MS */
                uint32_t r = a7k_c4_hold(&s->c4_down, &s->c4_t0, kc);
                if (r == 2u) {
                    open_picker(s, id);
                    return 0u;
                }
                if (r == 1u) return rl_original_event_push(mgr, ev, notify);
            }
            if (kc == ((hk << 4) | 1u) && hk != A7K_OFF && hk != A7K_FN && hk != A7K_C4L && !s->away) {
                s->hk_down = 1u;
                open_picker(s, id);
                return 0u;
            }
            s->away = a7k_track_away(s->away, id);
            return rl_original_event_push(mgr, ev, notify);
        }
        if ((id & 0xfffff000u) == 0x11012000u) {
            /* Mode dial (camera log 2026-12-07): every arm posts one 0x11012xxx (M: 0x11012002); turning the
             * dial posts a different one right after 0x15070050. Switching to movie while armed restarted
             * the camera, so a changed dial position locks at once. */
            if (!s->mode_evt || (s->dial_grace && a7k_now_ms() - (s->dial_grace & ~1u) < A7K_DIAL_GRACE_MS))
                s->mode_evt = id;
            else if (id != s->mode_evt) auto_lock(s, "autolock_dial", id);
        } else if (id == 0x15070050u) {
            /* First event of a mode-dial turn, before the 0x11012xxx position event. */
            auto_lock(s, "autolock_dial", id);
        }
        if (!s->armed) return rl_original_event_push(mgr, ev, notify);
        if (id == KEY_LEFT_PRESS || id == KEY_RIGHT_PRESS || id == KEY_UP_PRESS || id == KEY_DOWN_PRESS)
            s->idle = 0u;
        if (id == KEY_CORE_MENU_POST && s->skip_first_menu) {
            /* core.bin posts 0x15010102 right after starting the action to close MENU, but the
             * A7 III 4.04 MENU key is 0x15010112. Retag only that first post (skip_first_menu is
             * set by on() and the core posts synchronously after it); later 0x15010102 events are
             * a real C4 press (candidate key C4 LARGO in the carousel). Never a disarm. */
            *(volatile uint32_t *)((uintptr_t)ev + 4u) = KEY_MENU_EVENT;
            log_line("menu_close", s->idx);
            s->skip_first_menu = 0u;
            return rl_original_event_push(mgr, ev, notify);
        }
        if (id == KEY_CORE_MENU_POST) s->skip_first_menu = 0u;   /* a real C4 press: candidate key below */
        if (id == KEY_MENU_EVENT) {
            s->skip_first_menu = 0u;
            s->armed = 0u;
            clear_banner(s);
            s->away = A7K_AWAY_MENU;                  /* MENU is opening: the preset key acts as stock there */
            log_line("menu_disarm", s->idx);
            return rl_original_event_push(mgr, ev, notify);
        }
        if (kc) {
            if (picker_key(s, kc, id)) return 0u;
            return rl_original_event_push(mgr, ev, notify);
        }
        if (s->pp_block) {
            /* Warning card: Center or the d-pad only dismiss it (nothing is applied); any other key press
             * dismisses it and reaches the camera. */
            if (id == KEY_ENTER_PRESS || id == KEY_LEFT_PRESS || id == KEY_RIGHT_PRESS ||
                id == KEY_UP_PRESS || id == KEY_DOWN_PRESS) {
                auto_lock(s, "pp_msg_key", id);
                if (id == KEY_ENTER_PRESS) s->swallow_enter_rel = 1u;
                return 0u;
            }
            if ((id & 0xffff000fu) == 0x15010002u) {
                auto_lock(s, "pp_msg_key", id);
                s->away = a7k_track_away(0u, id);
            }
            return rl_original_event_push(mgr, ev, notify);
        }
        if (id == KEY_LEFT_PRESS) {
            s->skip_first_menu = 0u;
            s->hk_msg = 0u;
            s->idx = (s->idx == 0u) ? (RL_NUM_RECIPES - 1u) : (s->idx - 1u);
            apply_recipe(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("recipe", s->idx);
            return 0u;
        }
        if (id == KEY_RIGHT_PRESS) {
            s->skip_first_menu = 0u;
            s->hk_msg = 0u;
            s->idx = (s->idx + 1u >= RL_NUM_RECIPES) ? 0u : (s->idx + 1u);
            apply_recipe(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("recipe", s->idx);
            return 0u;
        }
        if (id == KEY_UP_PRESS) {
            s->skip_first_menu = 0u;
            s->hk_msg = 0u;
            uint32_t g = RL_RECIPES[s->idx].group;
            g = (g == 0u) ? (RL_NUM_GROUPS - 1u) : (g - 1u);
            s->idx = RL_GROUP_START[g];
            apply_recipe(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("group_prev", s->idx);
            return 0u;
        }
        if (id == KEY_DOWN_PRESS) {
            s->skip_first_menu = 0u;
            s->hk_msg = 0u;
            uint32_t g = RL_RECIPES[s->idx].group;
            g = (g + 1u >= RL_NUM_GROUPS) ? 0u : (g + 1u);
            s->idx = RL_GROUP_START[g];
            apply_recipe(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("group_next", s->idx);
            return 0u;
        }
        if (id == KEY_LEFT_REL || id == KEY_RIGHT_REL ||
            id == KEY_UP_REL || id == KEY_DOWN_REL) {
            return 0u;
        }
        if (id == KEY_ENTER_PRESS) {
            s->armed = 0u;
            s->hk_msg = 0u;
            s->swallow_enter_rel = 1u;
            clear_banner(s);
            log_line("lock", s->idx);
            return 0u;
        }
        if (id == 0x15070300u || id == 0x15070190u) {
            draw_banner(s);
        }
        if ((id & 0xffff000fu) == 0x15010002u) {
            /* Any other key press while armed (dials, shutter, REC, other buttons): lock and pass it on.
             * Playback / MENU-like keys leave live view: the preset key acts as stock there. */
            auto_lock(s, "autolock_key", id);
            s->away = a7k_track_away(0u, id);
        }
    }
    return rl_original_event_push(mgr, ev, notify);
}

void rl_life(int on) {
    volatile struct rl_state *s = RL_STATE;
    if (!on) {
        uint32_t was_armed = s->armed;
        s->armed = 0u;
        keeper_wait(s);
        if (was_armed) {
            /* Locked mods already cleared their banner; only an armed one draws, and then re-find the
             * maps first so a stale address is never written. */
            find_osd_maps(s);
            clear_banner(s);
        }
        /* Back to the camera's factory look on OFF (user choice 2026-12-08): recipe 0 "FACTORY (ST)" =
         * Standard 0/0/0, Auto WB, Picture Effect Off, DRO Auto. The chosen recipe idx is kept for the next ON.
         * Only when this ON session applied a recipe: a session blocked by a Picture Profile changed nothing,
         * so OFF must not reset the user's WB / DRO either (E0869). */
        if (s->applied) apply_recipe(0u);
        s->applied = 0u;
        s->hk_down = 0u;
        log_line("rl_off", s->idx);
        return;
    }
    /* Default to Classic Chrome (idx 11) on first launch; keep last chosen recipe on re-arm */
    uint32_t init_idx = (s->magic == RL_MAGIC && s->idx < RL_NUM_RECIPES) ? s->idx : 11u;
    s->magic = 0u;
    __sync_synchronize();
    s->armed = 1u;
    s->skip_first_menu = 1u;
    s->swallow_enter_rel = 0u;
    s->idx = init_idx;
    s->idle = 0u;
    s->evt_n = 0u;
    s->mode_evt = 0u;
    s->hk_down = 0u;
    s->hk_msg = 0u;
    s->away = 0u;
    find_osd_maps(s);
    log_line("osd", (s->osd_a & 0xfffff000u) | (s->osd_mapped & 3u)); /* map address; bits 0-1 = own /dev/mem maps */
    log_line("osd_chk", s->osd_a ? (uint32_t)osd_chk(s->osd_a) : 0xffffffffu);
    maps_diag();
    a7s_poll(&s->scan);
    log_line("hk", a7k_eff(s->hk));
    s->pp_block = (uint32_t)pp_check(s);
    if (s->pp_block) {
        log_line("pp_block", s->pp_raw);               /* nothing applied, the setting is not touched */
    } else {
        log_line("apply_rc", apply_recipe(s->idx));
        s->applied = 1u;
    }
    draw_banner(s);
    __sync_synchronize();
    s->magic = RL_MAGIC;
    __sync_synchronize();
    keeper_start(s);
    log_line("rl_on", (s->idx << 16) | (s->osd_a ? 1u : 0u));
    __sync_synchronize();
}
