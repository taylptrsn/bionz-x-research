/* LVQ+: SMOD v2 PC Remote live-view JPEG quality for Sony ILCE-7C FW 2.03.
 *
 * Author / contributor: taylptrsn
 *
 * Status: ILCE-7C FW 2.03 offline / Unicorn-verified only (not run on a camera).
 * Wrap of mods/liveview_quality/lvqguard.c (ILCE-6400, E0826) for FW 2.03
 * (target constants from lvq_targets.h / E0839).
 *
 * Mechanism (data-only, no hooks): the worker verifies the ORIL header and
 * classifies av-cam's PC Remote live-view JPEG object (PA 0x0444FF58) before
 * every write. In stock state it raises the rate-controller ratio 5 -> 6
 * (word +0x28 byte +0x2B) and the quality-index cap 40 -> 80 (word +0x244),
 * then reads back and rolls back on any mismatch. A USB reconnect re-runs
 * JPEG open and reloads stock values, so while ON the worker re-applies
 * about once a second whenever the object reads stock again. Unknown object
 * state (live view not open, another mode) is never written.
 * OFF restores the stock words from the current object state.
 * Writes go through /dev/mem O_RDWR|O_SYNC single 4 KiB mmap windows with
 * dsb + readback, the EShutterSpeed ORIL-page pattern. Nothing is written
 * to a file, Backup or NAND; a reboot reloads av-cam from flash.
 */
#include <stdint.h>

#define LVQ_AVCAM_PHYS_BASE   0x035C6000u
#define LVQ_ORIL_MAGIC_0      0xEA00000Au
#define LVQ_ORIL_MAGIC_1      0x4C49524Fu
#define LVQ_ORIL_VERSION      0x00000004u
#define LVQ_ORIL_DATA_VA_EXP  0x64588400u
#define LVQ_ORIL_DATA_SZ_EXP  0x000CA5C4u

#define LVQ_OBJ_PA            0x0444FF58u
#define LVQ_OBJ_VTBL_EXP      0x645B6178u
#define LVQ_W28_PA            (LVQ_OBJ_PA + 0x28u)
#define LVQ_W2C_PA            (LVQ_OBJ_PA + 0x2Cu)
#define LVQ_W30_PA            (LVQ_OBJ_PA + 0x30u)
#define LVQ_W244_PA           (LVQ_OBJ_PA + 0x244u)
#define LVQ_RATIO_STOCK       5u
#define LVQ_RATIO_LVQ         6u
#define LVQ_MAXQ_STOCK        40u
#define LVQ_MAXQ_LVQ          80u
#define LVQ_MINQ_STOCK        5u

/* libObj.so PLT file VAs (runtime = libobj_base + VA), as in EShutterSpeed */
#define LVQ_OFF_PTHREAD_CREATE 0x0010C600u
#define LVQ_OFF_PTHREAD_DETACH 0x00109FECu
#define LVQ_OFF_PTHREAD_JOIN   0x00109CA8u
#define LVQ_OFF_USLEEP         0x0010FB50u

#define LVQ_JOIN_POLLS         50u /* 50 x 10 ms = 500 ms bounded join */

#define LVQ_ERR_NONE           0u
#define LVQ_ERR_NO_BASE        1u
#define LVQ_ERR_OPEN           2u
#define LVQ_ERR_ORIL           3u
#define LVQ_ERR_THREAD         4u
#define LVQ_ERR_WRITE          5u

struct lvq_state {
    uint32_t libobj_base;       /* +0 */
    int32_t  memfd;             /* +4 */
    volatile uint32_t running;        /* +8 */
    volatile uint32_t worker_active;  /* +12 */
    volatile uint32_t gen;            /* +16 */
    uint32_t worker_tid;              /* +20 */
    volatile uint32_t applies;        /* +24 */
    uint32_t last_err;                /* +28 */
};
_Static_assert(sizeof(struct lvq_state) == 32u, "state size must match --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
#define ST ((volatile struct lvq_state *)__smod_bss)

static long lvq_sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long lvq_sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f, r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static int lvq_usleep(uint32_t us) {
    volatile struct lvq_state *st = ST;
    if (!st->libobj_base) return -1;
    typedef int (*usleep_fn_t)(uint32_t);
    usleep_fn_t fn = (usleep_fn_t)(uintptr_t)(st->libobj_base + LVQ_OFF_USLEEP);
    return fn(us);
}

static uint32_t lvq_parse_hex(const char *s, int *n) {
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

static int lvq_ends_with(const char *line, int len, const char *suffix) {
    int sl = 0;
    while (suffix[sl]) sl++;
    if (len < sl) return 0;
    for (int i = 0; i < sl; i++) {
        if (line[len - sl + i] != suffix[i]) return 0;
    }
    return 1;
}

/* libObj.so runtime base from /proc/self/maps (first mapping, offset 0). */
static uint32_t lvq_find_libobj(void) {
    long fd = lvq_sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    char rbuf[512];
    char line[192];
    int llen = 0;
    uint32_t found = 0u;
    if (fd < 0) return 0u;
    for (;;) {
        long r = lvq_sc3(3 /* read */, fd, (long)rbuf, (long)sizeof(rbuf));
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
            uint32_t lo = lvq_parse_hex(line, &n1);
            if (n1 <= 0 || line[n1] != '-') continue;
            (void)lvq_parse_hex(line + n1 + 1, &n2);
            if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
            int p = n1 + 1 + n2;
            while (line[p] == ' ') p++;
            while (line[p] && line[p] != ' ') p++;
            while (line[p] == ' ') p++;
            uint32_t pgoff = lvq_parse_hex(line + p, &n3);
            if (found == 0u && n3 > 0 && pgoff == 0u && lo >= 0x00100000u &&
                lvq_ends_with(line, cur_len, "/libObj.so"))
                found = lo;
        }
    }
    lvq_sc3(6 /* close */, fd, 0, 0);
    return found;
}

/* ---- guarded single-page /dev/mem access (EShutterSpeed ORIL pattern) ---- */
static int lvq_rd32(uint32_t pa, uint32_t *out) {
    volatile struct lvq_state *st = ST;
    long page;
    if (st->memfd <= 0) return -1;
    page = lvq_sc6(192 /* mmap2 */, 0, 4096, 1 /* PROT_READ */, 1 /* MAP_PRIVATE */,
                   st->memfd, (long)(pa >> 12));
    if (page < 0 && page > -4096) return -1;
    *out = *(const volatile uint32_t *)((uint32_t)page + (pa & 0xFFFu));
    (void)lvq_sc3(91 /* munmap */, page, 4096, 0);
    return 0;
}

static int lvq_wr32(uint32_t pa, uint32_t v) {
    volatile struct lvq_state *st = ST;
    long page;
    uint32_t back;
    if (st->memfd <= 0) return -1;
    page = lvq_sc6(192 /* mmap2 */, 0, 4096, 3 /* PROT_READ|WRITE */, 1 /* MAP_PRIVATE */,
                   st->memfd, (long)(pa >> 12));
    if (page < 0 && page > -4096) return -1;
    volatile uint32_t *p = (volatile uint32_t *)((uint32_t)page + (pa & 0xFFFu));
    *p = v;
    __asm__ volatile("dsb sy" ::: "memory");
    back = *p;
    (void)lvq_sc3(91 /* munmap */, page, 4096, 0);
    return back == v ? 0 : -1;
}

static int lvq_oril_ok(void) {
    uint32_t w0, w1, w2, wb8, wbc;
    if (lvq_rd32(LVQ_AVCAM_PHYS_BASE, &w0) | lvq_rd32(LVQ_AVCAM_PHYS_BASE + 4u, &w1) |
        lvq_rd32(LVQ_AVCAM_PHYS_BASE + 8u, &w2) | lvq_rd32(LVQ_AVCAM_PHYS_BASE + 0xB8u, &wb8) |
        lvq_rd32(LVQ_AVCAM_PHYS_BASE + 0xBCu, &wbc))
        return 0;
    return w0 == LVQ_ORIL_MAGIC_0 && w1 == LVQ_ORIL_MAGIC_1 && w2 == LVQ_ORIL_VERSION &&
           wb8 == LVQ_ORIL_DATA_VA_EXP && wbc == LVQ_ORIL_DATA_SZ_EXP;
}

struct lvq_snap {
    uint32_t vt, w28, w2c, w30, w244;
};

static int lvq_snap_read(struct lvq_snap *s) {
    return lvq_rd32(LVQ_OBJ_PA, &s->vt) | lvq_rd32(LVQ_W28_PA, &s->w28) |
           lvq_rd32(LVQ_W2C_PA, &s->w2c) | lvq_rd32(LVQ_W30_PA, &s->w30) |
           lvq_rd32(LVQ_W244_PA, &s->w244);
}

/* 0 stock, 1 LVQ+, -1 unknown (refuse to write) */
static int lvq_classify(const struct lvq_snap *s) {
    uint32_t ratio = s->w28 >> 24, maxq = s->w244 & 0xFFFFu, minq = s->w244 >> 16;
    if (s->vt != LVQ_OBJ_VTBL_EXP || (s->w2c & 0xFFFFu) != 0x400u || (s->w2c >> 16) != 0 ||
        s->w30 != 0x100u || minq != LVQ_MINQ_STOCK)
        return -1;
    if (ratio == LVQ_RATIO_STOCK && maxq == LVQ_MAXQ_STOCK) return 0;
    if (ratio == LVQ_RATIO_LVQ && maxq == LVQ_MAXQ_LVQ) return 1;
    return -1;
}

static int lvq_write_state(const struct lvq_snap *cur, int want_lvq) {
    uint32_t n28 = (cur->w28 & 0x00FFFFFFu) | ((want_lvq ? LVQ_RATIO_LVQ : LVQ_RATIO_STOCK) << 24);
    uint32_t n244 = (cur->w244 & 0xFFFF0000u) | (want_lvq ? LVQ_MAXQ_LVQ : LVQ_MAXQ_STOCK);
    if (lvq_wr32(LVQ_W244_PA, n244) != 0) return -1;
    if (lvq_wr32(LVQ_W28_PA, n28) != 0) {
        (void)lvq_wr32(LVQ_W244_PA, cur->w244); /* roll the first word back */
        return -1;
    }
    return 0;
}

/* One worker cycle: LVQ+ whenever the object reads stock (e.g. right after
 * a USB reconnect re-ran JPEG open). Unknown state is left untouched. */
static void lvq_apply_cycle(void) {
    volatile struct lvq_state *st = ST;
    struct lvq_snap s;
    int k;
    if (lvq_snap_read(&s) != 0) return;
    k = lvq_classify(&s);
    if (k != 0) return; /* already LVQ+ (1) or unknown (-1): no write */
    if (lvq_write_state(&s, 1) != 0) {
        st->last_err = LVQ_ERR_WRITE;
        return;
    }
    {
        struct lvq_snap a;
        if (lvq_snap_read(&a) != 0 || lvq_classify(&a) != 1) {
            (void)lvq_write_state(&s, 0); /* did not hold: roll back to stock */
            st->last_err = LVQ_ERR_WRITE;
            return;
        }
    }
    st->applies++;
    st->last_err = LVQ_ERR_NONE;
}

static void *lvq_worker(void *arg) {
    (void)arg;
    volatile struct lvq_state *st = ST;
    uint32_t gen0 = st->gen;
    while (st->running && st->gen == gen0) {
        lvq_apply_cycle();
        (void)lvq_usleep(1000000u); /* ~1 Hz re-apply (SET_PATH resets) */
    }
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

__attribute__((visibility("default")))
int lvq_on(int on) {
    volatile struct lvq_state *st = ST;
    uint32_t tid = 0u;
    typedef int (*create_fn_t)(uint32_t *, void *, void *(*)(void *), void *);
    (void)on;
    if (st->worker_active || st->running) return 0;
    if (!st->libobj_base) st->libobj_base = lvq_find_libobj();
    if (!st->libobj_base) { st->last_err = LVQ_ERR_NO_BASE; return -1; }
    if (st->memfd <= 0) {   /* bss-zeroed 0 or closed -1: (re)open */
        /* O_RDWR | O_SYNC, as lvqguard (02 | 04010000 octal) */
        long fd = lvq_sc3(5 /* open */, (long)"/dev/mem", 02 | 0x101000, 0);
        if (fd < 0) { st->last_err = LVQ_ERR_OPEN; return -1; }
        st->memfd = (int32_t)fd;
    }
    if (!lvq_oril_ok()) { st->last_err = LVQ_ERR_ORIL; return -1; }
    __atomic_store_n(&st->running, 1u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->worker_active, 1u, __ATOMIC_RELEASE);
    if (((create_fn_t)(uintptr_t)(st->libobj_base + LVQ_OFF_PTHREAD_CREATE))(&tid, (void *)0, lvq_worker, (void *)0) != 0 || tid == 0u) {
        __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&st->worker_active, 0u, __ATOMIC_RELEASE);
        st->last_err = LVQ_ERR_THREAD;
        return -1;
    }
    st->worker_tid = tid;
    st->last_err = LVQ_ERR_NONE;
    return 0;
}

__attribute__((visibility("default")))
int lvq_off(int on) {
    volatile struct lvq_state *st = ST;
    typedef int (*join_fn_t)(uint32_t, void **);
    typedef int (*detach_fn_t)(uint32_t);
    (void)on;
    __atomic_store_n(&st->running, 0u, __ATOMIC_RELEASE);
    st->gen++;
    if (st->worker_active) {
        for (uint32_t i = 0; i < LVQ_JOIN_POLLS && st->worker_active; i++)
            (void)lvq_usleep(10000u);
    }
    if (st->worker_tid) {
        if (st->libobj_base && !st->worker_active)
            (void)((join_fn_t)(uintptr_t)(st->libobj_base + LVQ_OFF_PTHREAD_JOIN))(st->worker_tid, (void **)0);
        else if (st->libobj_base)
            (void)((detach_fn_t)(uintptr_t)(st->libobj_base + LVQ_OFF_PTHREAD_DETACH))(st->worker_tid);
        st->worker_tid = 0u;
    }
    if (st->memfd > 0 && lvq_oril_ok()) {
        struct lvq_snap s;
        if (lvq_snap_read(&s) == 0 && lvq_classify(&s) == 1)
            (void)lvq_write_state(&s, 0); /* stock restored */
    }
    if (st->memfd > 0) {
        (void)lvq_sc3(6 /* close */, st->memfd, 0, 0);
        st->memfd = -1;
    }
    return 0;
}
