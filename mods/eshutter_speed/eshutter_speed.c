/* EShutterSpeed (SMOD v2 + SMNU submenu) -- ILCE-7C FW 2.03 (a7c_203)
 *
 * Unlocks electronic shutter speeds above 1/4000 s (1/8000 s default, 1/16000 s,
 * 1/25000 s selectable) strictly when Electronic / Silent Shutter is active:
 *   ([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)
 *
 * Silent Mode submenu (cfg[1]):
 *   0 = Manual     : User controls Silent Shooting manually.
 *   1 = Auto On    : Automatically enables Silent Shooting on ON and restores
 *                    Off on OFF (if originally Off). Default.
 *   2 = Hybrid M+E : Keeps Mechanical/EFCS up to 1/4000 s and switches
 *                    Silent Shooting ON when > 1/4000 s is needed (overexposed
 *                    at >= 1/4000 s or dial-up pulse at 1/4000 s), reverting to
 *                    Mechanical/EFCS after >= 1.05 s at <= 1/2000 s.
 *
 * RAM-only patch in av-cam.bin (ORIL 0x64588400, size 0x000CA5C4):
 *   - 256-byte executable code cave at PA 0x035c6600 (VA 0x635c6600)
 *   - 5 aligned 32-bit branch hooks at GetTvMax and the 4 BK4 ceiling readers
 *   - Zero BK4 RAM words mutated (Mechanical / EFCS / CWB stay strictly 0x1C00)
 *   - MlBusApi ("BUS1") H01 KEY_POWER_OFF (0x15010012) listener restores stock
 *     bytes on shutdown; es_off() stops worker/restores Silent, restores all 5
 *     sites, waits 10 ms, and zeroes the cave.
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

#define ES_STATE_MAGIC      0x31535345u /* "ESS1" */
#define ES_BUS_OWNER        0x31535345u
#define MLV2_BUS_API_MAGIC  0x31535542u /* "BUS1" */
#define MLV2_SHIM_MAGIC     0x4853324du /* "M2SH" */
#define MLV2_SHIM_SLOT_OFF  0x2800u
#define MLV2_BUS_CAP_EV     (1u << 0)
#define MLV2_BUS_CAP_VIEW   (1u << 4)
#define MLV2_EVT_PASS       0
#define MLV2_KEY_POWER_OFF  0x15010012u

#define ES_KEY_S1_PRESS     0x15010022u
#define ES_KEY_S1_REL       0x15010021u
#define ES_KEY_S2_PRESS     0x15010032u
#define ES_KEY_S2_REL       0x15010031u
#define ES_KEY_DIAL_CW      0x1507003au
#define ES_KEY_DIAL_CCW     0x1507003bu
#define ES_KEY_WHEEL_CW     0x1507004au
#define ES_KEY_WHEEL_CCW    0x1507004bu

/* ILCE-7C FW 2.03 (a7c_203) verified offsets & LiroSeq PA page */
#define LIROSEQ_PA_PAGE           0x044B6000u
#define LIRO_OFF_SILENT           0x41Cu
#define LIRO_OFF_HOTSHOE          0x5B8u
#define LIRO_OFF_EXTSTROBE        0x5C0u
#define LIRO_OFF_CWB              0x8F4u

#define VIEW_SET_SILENT_UI_OFF    0x006D75CBu /* Thumb entry: int (*)(void *, int) 1=OFF, 2=ON */
#define LIBOBJ_DS_READ_OFF        0x0012E611u /* Thumb entry: void (*)(int id, void *buf) */
#define LIBOBJ_PTHREAD_CREATE_OFF 0x0010C600u /* ARM PLT */
#define LIBOBJ_PTHREAD_DETACH_OFF 0x00109FECu /* ARM PLT */
#define LIBOBJ_USLEEP_OFF         0x0010FB50u /* ARM PLT */

#define DM_DATAID_SHUTTER   1
#define DM_DATAID_MM        2

#define ES_SILENT_MANUAL    0u
#define ES_SILENT_AUTO_ON   1u
#define ES_SILENT_HYBRID    2u

#define ES_HYBRID_POLL_US     150000u
#define ES_HYBRID_COOLDOWN_MS 1500u
#define ES_HYBRID_DIAL_WIN_MS 500u
#define ES_HYBRID_OVER_TICKS  2u
#define ES_HYBRID_LOW_TICKS   7u

#define ES_ERR_NONE         0u
#define ES_ERR_ORIL         1u
#define ES_ERR_CAVE         2u
#define ES_ERR_SITE_BASE    3u
#define ES_ERR_WRITE_CAVE   10u
#define ES_ERR_WRITE_HOOK   11u
#define ES_ERR_DEVMEM       12u
#define ES_ERR_MMAP         13u

typedef int (*es_bus_ev_cb_t)(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user);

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
    void    *render_subscribe;
    void    *render_unsubscribe;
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
} es_bus_api_t;

_Static_assert(__builtin_offsetof(es_shim_state_t, bus_api_magic) == 0x34u, "ShimState ABI");
_Static_assert(__builtin_offsetof(es_shim_state_t, bus_api) == 0x38u, "ShimState ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, query_live_view) == 0x3cu, "MlBusApi ABI");
_Static_assert(__builtin_offsetof(es_bus_api_t, cleanup_owner) == 0x54u, "MlBusApi ABI");

struct es_state {
    uint32_t magic;
    uint8_t  cfg[4];        /* +4: cfg[0]=Max Speed (0/1/2), cfg[1]=Silent Mode (0/1/2) */
    uint32_t active;
    uint32_t last_err;
    uint32_t tv_max;
    uint32_t bus_api_va;
    int32_t  bus_ev_handle;
    uint32_t view_base;
    uint32_t libobj_base;
    uint32_t apply_count;
    uint32_t off_count;
    uint32_t poweroff_count;
    uint32_t saved_silent_off;
    uint32_t hybrid_owns_silent;
    volatile uint32_t worker_run;
    volatile uint32_t worker_alive;
    volatile uint32_t s1_held;
    volatile uint32_t dial_pulse_ms;
    uint32_t last_switch_ms;
    uint32_t over_ticks;
    uint32_t low_ticks;
    uint32_t hybrid_on_count;
    uint32_t hybrid_off_count;
    uint32_t auto_on_count;
    uint32_t auto_off_count;
    uint32_t last_silent_mode;
    uint32_t reserved[6];
};

_Static_assert(sizeof(struct es_state) == 128u, "state size must match --bss 128");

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

static uint32_t tv_for_cfg(uint8_t cfg0) {
    if (cfg0 == 2u) return ES_TV_1_25000;
    if (cfg0 == 1u) return ES_TV_1_16000;
    return ES_TV_1_8000;
}

static int is_valid_tv(uint32_t v) {
    return v == ES_TV_1_8000 || v == ES_TV_1_16000 || v == ES_TV_1_25000;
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
    for (uint32_t i = 0u; i < 63u; i++) {
        if (cave[i] != ES_CAVE_WORDS[i]) return 0;
    }
    return is_valid_tv(cave[63]);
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
    if (cave[62] == ES_CAVE_MAGIC) {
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
    for (uint32_t i = 0u; i < 63u; i++) {
        cave[i] = ES_CAVE_WORDS[i];
    }
    cave[63] = tv_max;
    __asm__ volatile("dsb" ::: "memory");
    int cave_ok = (cave[63] == tv_max);
    for (uint32_t i = 0u; i < 63u && cave_ok; i++) {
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
            if (st->view_base >= 0x00100000u && st->libobj_base >= 0x00100000u) {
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
            (void)parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = parse_hex(line + p, &n3);
            if (n3 <= 0 || pgoff != 0u || lo < 0x00100000u || (lo & 3u) != 0u) continue;
            if (libtestcmd_base == 0u && path_ends_with(line, cur_len, "/libtestcmd.so")) {
                libtestcmd_base = lo;
            } else if (st->view_base == 0u && path_ends_with(line, cur_len, "/viewUnified2.so")) {
                st->view_base = lo;
            } else if (st->libobj_base == 0u && path_ends_with(line, cur_len, "/libObj.so")) {
                st->libobj_base = lo;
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

static int es_read_liro_silent(void) {
    long fd = sc3(5 /* open */, (long)"/dev/mem", 0 | 04010000 /* O_RDONLY | O_SYNC */, 0);
    if (fd < 0) return -1;
    volatile uint32_t *pg = map_pa_page_ro(fd, LIROSEQ_PA_PAGE);
    int val = -1;
    if (pg) {
        val = (int)(pg[LIRO_OFF_SILENT >> 2] != 0u);
        unmap_pa_page(pg);
    }
    sc3(6 /* close */, fd, 0, 0);
    return val;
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
    uint32_t live_view_ok,
    uint32_t now_ms
) {
    if (silent == 0u && st->hybrid_owns_silent) {
        st->hybrid_owns_silent = 0u;
    }

    int cooldown_ok = (!st->hybrid_on_count && !st->hybrid_off_count) ||
                      ((now_ms - st->last_switch_ms) >= ES_HYBRID_COOLDOWN_MS);

    if (!live_view_ok || st->s1_held) {
        st->over_ticks = 0u;
        st->low_ticks = 0u;
        return 0;
    }

    if (silent == 0u) {
        st->low_ticks = 0u;
        if (flash_active || cwb || !ss_valid || ss_num == 0xFFFFu) {
            st->over_ticks = 0u;
            return 0;
        }
        uint32_t dp = st->dial_pulse_ms;
        int dial_recent = (dp != 0u && (now_ms - dp) < ES_HYBRID_DIAL_WIN_MS);
        if (ss_num == 1u && ss_den >= 4000u && mm_ev > 0) {
            st->over_ticks++;
        } else {
            st->over_ticks = 0u;
        }
        if (cooldown_ok &&
            (st->over_ticks >= ES_HYBRID_OVER_TICKS || (ss_num == 1u && ss_den == 4000u && dial_recent))) {
            st->over_ticks = 0u;
            st->dial_pulse_ms = 0u;
            return 1;
        }
        return 0;
    }

    st->over_ticks = 0u;
    if (!st->hybrid_owns_silent) {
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

        uint32_t silent = (liro[LIRO_OFF_SILENT >> 2] != 0u) ? 1u : 0u;
        uint32_t flash_active = (liro[LIRO_OFF_HOTSHOE >> 2] != 0u || liro[LIRO_OFF_EXTSTROBE >> 2] != 0u) ? 1u : 0u;
        uint32_t cwb = (liro[LIRO_OFF_CWB >> 2] != 0u) ? 1u : 0u;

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
            (int32_t)(int8_t)mm[7], flash_active, cwb, live_view_ok, now_ms);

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

static void es_stop_silent_mode(volatile struct es_state *st) {
    if (st->worker_run || st->worker_alive) {
        st->worker_run = 0u;
        for (uint32_t i = 0u; i < 25u && st->worker_alive; i++) {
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
    if (st->saved_silent_off) {
        if (es_set_silent_ui(st, 0) == 0) {
            st->auto_off_count++;
            write_log("es_auto_off", st->tv_max, 0u, st->active);
        }
        st->saved_silent_off = 0u;
    }
}

static void es_apply_silent_mode(volatile struct es_state *st, uint8_t mode) {
    st->last_silent_mode = mode;
    if (mode == ES_SILENT_AUTO_ON) {
        int cur = es_read_liro_silent();
        if (cur == 0) {
            if (es_set_silent_ui(st, 1) == 0) {
                st->saved_silent_off = 1u;
                st->auto_on_count++;
                write_log("es_auto_on", st->tv_max, 0u, st->active);
            }
        }
    } else if (mode == ES_SILENT_HYBRID) {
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
            if (pt_create(&tid, (void *)0, es_hybrid_worker, (void *)0) == 0) {
                (void)pt_detach(tid);
            } else {
                st->worker_run = 0u;
            }
        }
    }
}

static uint32_t do_restore_with_devmem(volatile struct es_state *st) {
    long fd = sc3(5 /* open */, (long)"/dev/mem", 2 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) return ES_ERR_DEVMEM;
    uint32_t err = es_restore_mem(fd);
    sc3(6 /* close */, fd, 0, 0);
    st->last_err = err;
    if (err == ES_ERR_NONE) {
        st->active = 0u;
    }
    return err;
}

static int es_bus_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr;
    (void)ev;
    (void)notify;
    (void)user;
    volatile struct es_state *st = ST;
    if (event_id == MLV2_KEY_POWER_OFF) {
        st->worker_run = 0u;
        if (st->active) {
            uint32_t err = do_restore_with_devmem(st);
            st->poweroff_count++;
            write_log("es_pwroff", st->tv_max, err, st->active);
        }
    } else if (event_id == ES_KEY_S1_PRESS || event_id == ES_KEY_S2_PRESS) {
        st->s1_held = 1u;
    } else if (event_id == ES_KEY_S1_REL || event_id == ES_KEY_S2_REL) {
        st->s1_held = 0u;
    } else if (event_id == ES_KEY_DIAL_CW || event_id == ES_KEY_DIAL_CCW ||
               event_id == ES_KEY_WHEEL_CW || event_id == ES_KEY_WHEEL_CCW) {
        st->dial_pulse_ms = es_now_ms();
    }
    return MLV2_EVT_PASS;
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
    if (bus && (bus->caps & MLV2_BUS_CAP_VIEW) && bus->query_live_view) {
        (void)bus->query_live_view();
    }
    es_apply_silent_mode(st, st->cfg[1]);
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
        write_log("es_cfg", tv, ES_ERR_NONE, 0u);
        return 0;
    }

    long fd = sc3(5 /* open */, (long)"/dev/mem", 2 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) {
        st->last_err = ES_ERR_DEVMEM;
        write_log("es_cfg", tv, st->last_err, st->active);
        return -1;
    }
    uint32_t err = ES_ERR_NONE;
    volatile uint32_t *p0 = map_pa_page(fd, AVCAM_PHYS_BASE, &err);
    if (p0) {
        if (!check_oril(p0)) {
            err = ES_ERR_ORIL;
        } else {
            volatile uint32_t *cave = p0 + ((ES_CAVE_PA - AVCAM_PHYS_BASE) >> 2);
            if (cave[62] != ES_CAVE_MAGIC) {
                err = ES_ERR_CAVE;
            } else {
                cave[63] = tv;
                __asm__ volatile("dsb" ::: "memory");
                if (cave[63] != tv) err = ES_ERR_WRITE_CAVE;
            }
        }
        unmap_pa_page(p0);
    }
    sc3(6 /* close */, fd, 0, 0);
    st->last_err = err;
    if (err == ES_ERR_NONE && st->cfg[1] != (uint8_t)st->last_silent_mode) {
        (void)es_discover_runtime(st);
        es_stop_silent_mode(st);
        es_apply_silent_mode(st, st->cfg[1]);
    }
    write_log("es_cfg", tv, err, st->active);
    return (err == ES_ERR_NONE) ? 0 : -1;
}

__attribute__((visibility("default")))
int es_off(void) {
    volatile struct es_state *st = ST;
    es_stop_silent_mode(st);
    if (st->bus_ev_handle > 0) {
        es_bus_api_t *bus = es_discover_runtime(st);
        if (bus && bus->cleanup_owner) {
            bus->cleanup_owner(ES_BUS_OWNER);
        }
        st->bus_ev_handle = 0;
    }
    uint32_t err = do_restore_with_devmem(st);
    st->off_count++;
    write_log("es_off", st->tv_max, err, st->active);
    return (err == ES_ERR_NONE) ? 0 : -1;
}
