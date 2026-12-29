/* RemoteKeypad: SMOD v2 wrap of the MrpwDeviceManager port (ILCE-7C FW 2.03).
 *
 * Author / contributor: taylptrsn
 *
 * Status: ILCE-7C FW 2.03 offline / Unicorn-verified only (not run on a camera).
 * The cave payload (mrpw_c2k.S) and patch generator (gen_patch_mrpw.py) are
 * the proven kpguard_mrpw tool's (E2600009); this mod is its dynamic loader:
 * no static hook records (libInfraRemote.so is only mapped in PC Remote USB
 * sessions), EXC1 group 3 (incompatible with PrismLink's Mrpw hooks; group 1 = Arrivederci/
 * S-Log3 Ext, group 2 = StillsIQ (Astro.mod)).
 *
 * Mechanism: a worker polls /proc/self/maps ~1 Hz for libInfraRemote.so.
 * When it appears: verify the stock words at ControlDevice (0x691d8c) and
 * MakeSupportedCodeListFromBoard (0x6930be) and that the RX page-tail cave
 * (0x81ae68) is still zero, mprotect the three pages RWX, write the cave
 * payload then the two hook words, dsb, restore RX, read back. On unmap the
 * patches vanish with the mapping and the worker reinstalls on reappear.
 * OFF restores the stock words (verified ours first) and zeroes the cave.
 * The dispatcher posts only its 13 verified body-input codes; the reserved
 * remote index 0x2E (KEY_REMOTE_FORMAT 0x1A00002E) is never mapped.
 */
#include <stdint.h>
#include "kp_mrpw_patch.h"   /* generated: MRPW_CAVE_NEW, stock/new hook words */

#define RK_OFF_PTHREAD_CREATE  0x0010C600u /* libObj.so PLT file VAs */
#define RK_OFF_PTHREAD_DETACH  0x00109FECu
#define RK_OFF_PTHREAD_JOIN    0x00109CA8u
#define RK_OFF_USLEEP          0x0010FB50u

#define RK_JOIN_POLLS          50u /* 50 x 10 ms = 500 ms bounded join */
#define RK_PAGE_MASK           0xFFFFF000u

#define RK_ERR_NONE            0u
#define RK_ERR_NO_BASE         1u
#define RK_ERR_STOCK           2u
#define RK_ERR_THREAD          3u
#define RK_ERR_WRITE           4u

struct rk_state {
    uint32_t libobj_base;       /* +0 */
    uint32_t remote_base;       /* +4 installed base, 0 = not installed */
    volatile uint32_t running;        /* +8 */
    volatile uint32_t worker_active;  /* +12 */
    volatile uint32_t gen;            /* +16 */
    uint32_t worker_tid;              /* +20 */
    volatile uint32_t installs;       /* +24 */
    uint32_t last_err;                /* +28 */
};
_Static_assert(sizeof(struct rk_state) == 32u, "state size must match --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
#define ST ((volatile struct rk_state *)__smod_bss)

static long rk_sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static int rk_usleep(uint32_t us) {
    volatile struct rk_state *st = ST;
    if (!st->libobj_base) return -1;
    typedef int (*usleep_fn_t)(uint32_t);
    usleep_fn_t fn = (usleep_fn_t)(uintptr_t)(st->libobj_base + RK_OFF_USLEEP);
    return fn(us);
}

static uint32_t rk_parse_hex(const char *s, int *n) {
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

static int rk_ends_with(const char *line, int len, const char *suffix) {
    int sl = 0;
    while (suffix[sl]) sl++;
    if (len < sl) return 0;
    for (int i = 0; i < sl; i++) {
        if (line[len - sl + i] != suffix[i]) return 0;
    }
    return 1;
}

/* First mapping (file offset 0) of `suffix` in /proc/self/maps, 0 if absent. */
static uint32_t rk_find_lib(const char *suffix) {
    long fd = rk_sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    char rbuf[512];
    char line[192];
    int llen = 0;
    uint32_t found = 0u;
    if (fd < 0) return 0u;
    for (;;) {
        long r = rk_sc3(3 /* read */, fd, (long)rbuf, (long)sizeof(rbuf));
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
            uint32_t lo = rk_parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            (void)rk_parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = rk_parse_hex(line + p, &n3);
            if (found == 0u && n3 > 0 && pgoff == 0u && lo >= 0x00100000u &&
                rk_ends_with(line, cur_len, suffix))
                found = lo;
        }
    }
    rk_sc3(6 /* close */, fd, 0, 0);
    return found;
}

static int rk_words_eq(const volatile uint8_t *p, const uint8_t *want, uint32_t n) {
    uint32_t i;
    for (i = 0; i < n; i++) {
        if (p[i] != want[i]) return 0;
    }
    return 1;
}

static int rk_mprotect(uint32_t addr, uint32_t prot) {
    long r = rk_sc3(125 /* SYS_mprotect */, (long)(addr & RK_PAGE_MASK), 4096, (long)prot);
    return (r < 0 && r > -4096) ? -1 : 0;
}

static void rk_dsb(void) {
    __asm__ volatile("dsb sy" ::: "memory");
}

/* Verify stock sites + zero cave, then install. 0 ok, -1 refused/failed. */
static int rk_install(uint32_t base) {
    volatile uint8_t *cave = (volatile uint8_t *)(uintptr_t)(base + MRPW_CAVE_AT);
    volatile uint8_t *ctrl = (volatile uint8_t *)(uintptr_t)(base + MRPW_CTRL_AT);
    volatile uint8_t *adv = (volatile uint8_t *)(uintptr_t)(base + MRPW_ADV_AT);
    uint32_t i;
    if (!rk_words_eq(ctrl, MRPW_CTRL_STOCK, 4u) || !rk_words_eq(adv, MRPW_ADV_STOCK, 4u))
        return -1;
    for (i = 0; i < MRPW_CAVE_SIZE; i++) {
        if (cave[i] != 0u) return -1;   /* someone else's cave: refuse */
    }
    if (rk_mprotect(base + MRPW_CAVE_AT, 7u) != 0 ||
        rk_mprotect(base + MRPW_CTRL_AT, 7u) != 0 ||
        rk_mprotect(base + MRPW_ADV_AT, 7u) != 0)
        return -1;
    for (i = 0; i < MRPW_CAVE_SIZE; i++) cave[i] = MRPW_CAVE_NEW[i];
    for (i = 0; i < 4u; i++) ctrl[i] = MRPW_CTRL_NEW[i];
    for (i = 0; i < 4u; i++) adv[i] = MRPW_ADV_NEW[i];
    rk_dsb();
    (void)rk_mprotect(base + MRPW_CAVE_AT, 5u);
    (void)rk_mprotect(base + MRPW_CTRL_AT, 5u);
    (void)rk_mprotect(base + MRPW_ADV_AT, 5u);
    if (!rk_words_eq(ctrl, MRPW_CTRL_NEW, 4u) || !rk_words_eq(adv, MRPW_ADV_NEW, 4u) ||
        !rk_words_eq(cave, MRPW_CAVE_NEW, MRPW_CAVE_SIZE))
        return -1;
    return 0;
}

/* Restore stock hook words + zeroed cave; only when our words are in place. */
static int rk_uninstall(uint32_t base) {
    volatile uint8_t *cave = (volatile uint8_t *)(uintptr_t)(base + MRPW_CAVE_AT);
    volatile uint8_t *ctrl = (volatile uint8_t *)(uintptr_t)(base + MRPW_CTRL_AT);
    volatile uint8_t *adv = (volatile uint8_t *)(uintptr_t)(base + MRPW_ADV_AT);
    uint32_t i;
    if (!rk_words_eq(ctrl, MRPW_CTRL_NEW, 4u) || !rk_words_eq(adv, MRPW_ADV_NEW, 4u))
        return -1;
    if (rk_mprotect(base + MRPW_CAVE_AT, 7u) != 0 ||
        rk_mprotect(base + MRPW_CTRL_AT, 7u) != 0 ||
        rk_mprotect(base + MRPW_ADV_AT, 7u) != 0)
        return -1;
    for (i = 0; i < 4u; i++) ctrl[i] = MRPW_CTRL_STOCK[i];
    for (i = 0; i < 4u; i++) adv[i] = MRPW_ADV_STOCK[i];
    for (i = 0; i < MRPW_CAVE_SIZE; i++) cave[i] = 0u;
    rk_dsb();
    (void)rk_mprotect(base + MRPW_CAVE_AT, 5u);
    (void)rk_mprotect(base + MRPW_CTRL_AT, 5u);
    (void)rk_mprotect(base + MRPW_ADV_AT, 5u);
    return (!rk_words_eq(ctrl, MRPW_CTRL_STOCK, 4u) || !rk_words_eq(adv, MRPW_ADV_STOCK, 4u)) ? -1 : 0;
}

static void *rk_worker(void *arg) {
    (void)arg;
    volatile struct rk_state *st = ST;
    uint32_t gen0 = st->gen;
    while (st->running && st->gen == gen0) {
        uint32_t base = rk_find_lib("/libInfraRemote.so");
        if (base == 0u) {
            st->remote_base = 0u;    /* unmapped: patches gone with the mapping */
        } else if (st->remote_base == base &&
                   !rk_words_eq((volatile uint8_t *)(uintptr_t)(base + MRPW_CTRL_AT),
                                MRPW_CTRL_NEW, 4u)) {
            st->remote_base = 0u;    /* remapped at the same base with stock bytes */
        }
        if (base != 0u && st->remote_base != base) {
            if (rk_install(base) == 0) {
                st->remote_base = base;
                st->installs++;
                st->last_err = RK_ERR_NONE;
            } else {
                st->last_err = RK_ERR_STOCK;
                st->remote_base = 0u;
            }
        }
        (void)rk_usleep(1000000u);   /* ~1 Hz poll */
    }
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

__attribute__((visibility("default")))
int rk_on(int on) {
    volatile struct rk_state *st = ST;
    uint32_t tid = 0u;
    typedef int (*create_fn_t)(uint32_t *, void *, void *(*)(void *), void *);
    (void)on;
    if (st->worker_active || st->running) return 0;
    if (!st->libobj_base) st->libobj_base = rk_find_lib("/libObj.so");
    if (!st->libobj_base) { st->last_err = RK_ERR_NO_BASE; return -1; }
    __atomic_store_n(&st->running, 1u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 1u, __ATOMIC_RELEASE);
    if (((create_fn_t)(uintptr_t)(st->libobj_base + RK_OFF_PTHREAD_CREATE))(&tid, (void *)0, rk_worker, (void *)0) != 0 || tid == 0u) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
        st->last_err = RK_ERR_THREAD;
        return -1;
    }
    st->worker_tid = tid;
    st->last_err = RK_ERR_NONE;
    return 0;
}

__attribute__((visibility("default")))
int rk_off(int on) {
    volatile struct rk_state *st = ST;
    typedef int (*join_fn_t)(uint32_t, void **);
    typedef int (*detach_fn_t)(uint32_t);
    (void)on;
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    st->gen++;
    if (st->worker_active) {
        for (uint32_t i = 0; i < RK_JOIN_POLLS && st->worker_active; i++)
            (void)rk_usleep(10000u);
    }
    if (st->worker_tid) {
        if (st->libobj_base && !st->worker_active)
            (void)((join_fn_t)(uintptr_t)(st->libobj_base + RK_OFF_PTHREAD_JOIN))(st->worker_tid, (void **)0);
        else if (st->libobj_base)
            (void)((detach_fn_t)(uintptr_t)(st->libobj_base + RK_OFF_PTHREAD_DETACH))(st->worker_tid);
        st->worker_tid = 0u;
    }
    if (st->remote_base && rk_find_lib("/libInfraRemote.so") == st->remote_base) {
        if (rk_uninstall(st->remote_base) != 0) st->last_err = RK_ERR_WRITE;
    }
    st->remote_base = 0u;
    return 0;
}
