/* Fuji recipe IPC: the 32-byte state file shared by FilmSimulations.mod (producer) and
 * FilmPost.mod / StillDetail.mod (consumers).
 *
 * LOCKED LAYOUT (single source of truth; both mods include this header, never a copy):
 *
 *   Offset  Size  Type            Field               Semantics
 *   0x00    4     uint32 LE       magic               0x31435246 "FRC1"
 *   0x04    4     uint32 LE       seq                 publication counter, never 0, +1 per publish
 *   0x08    4     uint32 LE       slot_idx            Live Picker slot, 0 = Stock (Off), < 21
 *   0x0C    4     uint8[4]        film_post_cfg       packed FilmPost cfg (see FRS_CFG_* below)
 *   0x10    1     int8            sharpness_step      StillDetail step, [-8, +8], 0 = neutral
 *   0x11    1     int8            nr_step             StillDetail step, [-8, +8], 0 = neutral
 *   0x12    1     int8            clarity_step        StillDetail step, [-8, +8], 0 = neutral
 *   0x13    9     uint8[9]        reserved            MUST be zero; unknown extensions fail closed
 *   0x1C    4     uint32 LE       check               FNV-1a 32 over bytes 0x00..0x1B
 *   total  32
 *
 * Evidence for the field list: MASTER_PLAN.md §4.2 D1 + §M4 item 4 and
 * dossiers/05_deep_read_audit_and_plan_gaps.md "Gap S5", which name exactly
 * `magic`, `seq`, `slot_idx`, `film_post_cfg[4]`, `sharpness_step`, `nr_step`, `clarity_step`
 * and a 32-byte `/tmp_bt/mods/fuji_recipe_state.bin`. The evidence does NOT define a checksum or
 * the padding; this header adds the FNV-1a `check` over the documented fields and reserves the
 * remaining 9 bytes as zero-only padding so no field ever overlaps. The `int8` step widths are
 * this header's choice inside the evidence's unspecified `*_step` width; UNKNOWN widths are not
 * guessed, they are fixed here as signed bytes and validated.
 *
 * ATOMICITY CONTRACT
 * ------------------
 * The guest kernel is a 32-bit ARM Linux (no 64-bit atomics are assumed). No guest atomic
 * primitive for this file is defined in the evidence, so the contract is POSIX file semantics:
 *   1. the producer writes the whole 32-byte record with ONE `write(2)` to
 *      `<path>.tmp<pid>` (opened O_WRONLY|O_CREAT|O_TRUNC), then `fsync(2)`, then `close(2)`;
 *   2. it publishes with ONE `rename(2)` of `<path>.tmp<pid>` over `<path>`, which atomically
 *      replaces the directory entry (POSIX.1 `rename`): a reader that re-opens the path sees
 *      either the complete old record or the complete new record, never a mix;
 *   3. the reader opens `<path>`, reads exactly 32 bytes with ONE `read(2)`, closes, and then
 *      validates magic + ranges + reserved-zero + FNV-1a. Any short read, unknown magic,
 *      out-of-range field, non-zero reserved byte or checksum mismatch fails closed: the
 *      consumer keeps its manual configuration and changes nothing;
 *   4. every step is checked: a failed `write`, `fsync` or `close` unlinks the temporary file and
 *      returns -1 WITHOUT renaming, so a record that may be short or not durable is never
 *      published and the previous record stays in force.
 * `seq` additionally lets a consumer detect a duplicate/older publication when it tracks the
 * last seen value; a value of 0 is invalid. The producer derives `seq` from the record it is
 * replacing (old seq + 1), so a fresh boot that cannot read the file publishes seq 1.
 *
 * Residual concurrency invariant (deliberately NOT claimed as fixed): the `.tmp<pid>` name makes
 * two publishers unable to rename each other's temporary file, but the read-old-seq / +1 / rename
 * pair is still not atomic across simultaneous publishers, so two of them can publish the same
 * `seq` and the later rename wins. The design (MASTER_PLAN §4.2 D1) is ONE producer per boot: the
 * Photo picker and the Movie picker are mutually exclusive through this same state file. A
 * multi-producer future needs an exclusive lock or a compare-and-swap on `seq`, which the evidence
 * does not define and this header does not invent.
 *
 * Fail-closed boundaries (deliberately not guessed):
 *   - `slot_idx` is bounded by FRS_MAX_SLOTS (21 = LIVE_MAX_LOOKS 20 + Stock). A consumer that
 *     knows a smaller slot count must also reject higher values itself.
 *   - `film_post_cfg[3]` values 3 and 4 are the existing diagnostic modes (probe-only / no-write)
 *     already implemented by FilmPost's SMNU; they are accepted because the manual path defines
 *     them. Nothing else is accepted.
 *   - `sharpness_step`/`nr_step`/`clarity_step` semantics belong to StillDetail, which is not in
 *     this round; the header only bounds and transports them.
 *
 * FEATURE CLAIM: the 32-byte record, the five Fuji grain modes (`frs_grain_index`,
 * `fuji_grain[4]`) and this publish/validate contract are host-verifiable end to end in Unicorn
 * and wired to `struct live_payload::film_post_cfg` (`LIVE_PUBLISH_FILM_POST_CFG = 1` in
 * `film_sim_live_template.c`). The FilmPost consumer defaults to Manual (`FP_FOLLOW_FILMSIM`)
 * until Follow mode is selected.
 *
 * No libc: every helper is `static inline` and issues ARM EABI syscalls directly, so the header
 * can be compiled into both freestanding mods.
 */
#ifndef FUJI_RECIPE_STATE_H
#define FUJI_RECIPE_STATE_H

#include <stdint.h>

#define FRS_MAGIC 0x31435246u /* "FRC1" */
#define FRS_SIZE 32u
#define FRS_PATH_MAX 64u
#define FRS_DEFAULT_PATH "/tmp_bt/mods/fuji_recipe_state.bin"
/* LIVE_MAX_LOOKS (20) + Stock (Off); keep in step with film_sim_live_payload.h. */
#define FRS_MAX_SLOTS 21u
#define FRS_STEP_MIN (-8)
#define FRS_STEP_MAX 8

/* film_post_cfg[0] Halation. Same enumeration as FilmPost's SMNU (0..3 presets, 4 = Off), so the
 * Fuji default is the documented `Halation = Off (4)`. */
#define FRS_HALATION_35MM 0u
#define FRS_HALATION_35MM_NOREMJET 1u
#define FRS_HALATION_16MM 2u
#define FRS_HALATION_8MM_NOREMJET 3u
#define FRS_HALATION_OFF 4u

/* film_post_cfg[1] Halation mix. */
#define FRS_HAL_MIX_100 0u
#define FRS_HAL_MIX_75 1u
#define FRS_HAL_MIX_50 2u
#define FRS_HAL_MIX_125 3u

/* film_post_cfg[2] Fujifilm's five discrete grain modes (dossier 05 "Gap S6"): Off plus
 * Weak/Strong x Small/Large. Values 1..4 index the consumer's `fuji_grain[4]` table. */
#define FRS_GRAIN_OFF 0u
#define FRS_GRAIN_WEAK_SMALL 1u
#define FRS_GRAIN_WEAK_LARGE 2u
#define FRS_GRAIN_STRONG_SMALL 3u
#define FRS_GRAIN_STRONG_LARGE 4u
#define FRS_GRAIN_MODE_COUNT 5u

/* film_post_cfg[3] JPEG quality. 3/4 are FilmPost's existing diagnostic modes. */
#define FRS_QUALITY_HIGH 0u
#define FRS_QUALITY_VERY_HIGH 1u
#define FRS_QUALITY_MEDIUM 2u
#define FRS_QUALITY_PROBE 3u
#define FRS_QUALITY_DRY 4u

struct frs_state {
    uint32_t magic;
    uint32_t seq;
    uint32_t slot_idx;
    uint8_t film_post_cfg[4];
    int8_t sharpness_step;
    int8_t nr_step;
    int8_t clarity_step;
    uint8_t reserved[9];
    uint32_t check;
};
/* The E9245 precedent: the build must fail, not silently repack, if the wire layout drifts. */
_Static_assert(sizeof(struct frs_state) == FRS_SIZE, "the IPC record is exactly 32 bytes");

static inline uint32_t frs_fnv1a(const uint8_t *p, uint32_t n) {
    uint32_t h = 2166136261u;
    for (uint32_t i = 0; i < n; i++) {
        h ^= (uint32_t)p[i];
        h *= 16777619u;
    }
    return h;
}

static inline int frs_cfg_valid(const uint8_t cfg[4]) {
    if (!cfg) return 0;
    if (cfg[0] > FRS_HALATION_OFF) return 0;
    if (cfg[1] > FRS_HAL_MIX_125) return 0;
    if (cfg[2] >= FRS_GRAIN_MODE_COUNT) return 0;
    if (cfg[3] > FRS_QUALITY_DRY) return 0;
    return 1;
}

/* Map a 5-mode Fuji grain value to the consumer's `fuji_grain[4]` index, or -1 for Off. */
static inline int frs_grain_index(uint32_t mode) {
    if (mode <= FRS_GRAIN_OFF || mode >= FRS_GRAIN_MODE_COUNT) return -1;
    return (int)mode - 1;
}

/* The shipped Feed default: Fuji recipes have no halation and no grain unless requested. */
static inline void frs_default_cfg(uint8_t cfg[4]) {
    cfg[0] = FRS_HALATION_OFF;
    cfg[1] = FRS_HAL_MIX_100;
    cfg[2] = FRS_GRAIN_OFF;
    cfg[3] = FRS_QUALITY_HIGH;
}

static inline int frs_step_valid(int v) {
    return v >= FRS_STEP_MIN && v <= FRS_STEP_MAX;
}

static inline int frs_pack(struct frs_state *st, uint32_t seq, uint32_t slot_idx,
                           const uint8_t cfg[4]) {
    if (!st || !cfg || seq == 0u || slot_idx >= FRS_MAX_SLOTS || !frs_cfg_valid(cfg)) return -1;
    st->magic = FRS_MAGIC;
    st->seq = seq;
    st->slot_idx = slot_idx;
    for (int i = 0; i < 4; i++) st->film_post_cfg[i] = cfg[i];
    st->sharpness_step = 0;
    st->nr_step = 0;
    st->clarity_step = 0;
    for (int i = 0; i < 9; i++) st->reserved[i] = 0u;
    st->check = frs_fnv1a((const uint8_t *)st, 28u);
    return 0;
}

/* Validate `buf` (32 bytes) into `out`. Returns 0 on success, a negative reason otherwise.
 * Every unknown or inconsistent field fails closed. */
static inline int frs_parse(const uint8_t *buf, struct frs_state *out) {
    if (!buf || !out) return -1;
    /* The union guarantees the struct alignment even when the caller's buffer is a byte array. */
    union {
        struct frs_state st;
        uint8_t b[FRS_SIZE];
    } u;
    for (uint32_t i = 0; i < FRS_SIZE; i++) u.b[i] = buf[i];
    const struct frs_state *st = &u.st;
    if (st->magic != FRS_MAGIC) return -2;
    if (st->seq == 0u) return -3;
    if (st->slot_idx >= FRS_MAX_SLOTS) return -4;
    if (!frs_cfg_valid(st->film_post_cfg)) return -5;
    if (!frs_step_valid(st->sharpness_step) || !frs_step_valid(st->nr_step) ||
        !frs_step_valid(st->clarity_step)) return -6;
    for (int i = 0; i < 9; i++) {
        if (st->reserved[i] != 0u) return -7;
    }
    if (st->check != frs_fnv1a((const uint8_t *)st, 28u)) return -8;
    uint8_t *dst = (uint8_t *)out;
    for (uint32_t i = 0; i < FRS_SIZE; i++) dst[i] = u.b[i];
    return 0;
}

/* ---- Freestanding ARM EABI syscall helpers (no libc) ---- */
static inline long frs_sc1(long n, long a) {
    register long r0 __asm__("r0") = a;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7) : "memory");
    return r0;
}

static inline long frs_sc2(long n, long a, long b) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r7) : "memory");
    return r0;
}

static inline long frs_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

/* Read + validate the record. Returns 0 on success; any failure is fail-closed. */
static inline int frs_load(const char *path, struct frs_state *out) {
    if (!path || !path[0] || !out) return -1;
    long fd = frs_sc3(5 /* open */, (long)path, 0 /* O_RDONLY */, 0);
    if (fd < 0) return -1;
    uint8_t buf[FRS_SIZE + 1u];
    long n = frs_sc3(3 /* read */, fd, (long)buf, (long)(FRS_SIZE + 1u));
    frs_sc3(6 /* close */, fd, 0, 0);
    if (n != (long)FRS_SIZE) return -1;
    return frs_parse(buf, out);
}

/* Append `v` in decimal without division instructions (__aeabi_uidivmod); returns 1..10 bytes. */
static inline uint32_t frs_dec(char *dst, uint32_t v) {
    static const uint32_t p10[10] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u, 1u
    };
    uint32_t n = 0;
    int started = 0;
    for (int i = 0; i < 10; i++) {
        uint32_t base = p10[i];
        uint32_t d = 0;
        while (v >= base) {
            v -= base;
            d++;
        }
        if (d != 0u || started || i == 9) {
            dst[n++] = (char)('0' + d);
            started = 1;
        }
    }
    return n;
}

/* Publish one record atomically (one 32-byte write to `<path>.tmp<pid>` + fsync + close + rename).
 * Returns 0 on success. On any failure -1 is returned, the previous published record is left
 * untouched, and the temporary file is removed: a failed write, fsync or close never renames. */
static inline int frs_publish(const char *path, uint32_t slot_idx, const uint8_t cfg[4]) {
    if (!path || !path[0] || slot_idx >= FRS_MAX_SLOTS || !frs_cfg_valid(cfg)) return -1;
    uint32_t len = 0;
    while (path[len] && len < FRS_PATH_MAX) len++;
    /* Keep the previous path bound (FRS_PATH_MAX - 5); the buffer also holds ".tmp", up to 10 pid
     * digits and the NUL. */
    if (len == 0u || len > FRS_PATH_MAX - 5u) return -1;
    char tmp[FRS_PATH_MAX + 16u];
    for (uint32_t i = 0; i < len; i++) tmp[i] = path[i];
    tmp[len] = '.'; tmp[len + 1u] = 't'; tmp[len + 2u] = 'm'; tmp[len + 3u] = 'p';
    /* Per-process name: concurrent publishers (even ones racing on the same path) cannot write
     * into or rename each other's temporary file. See the residual single-producer invariant in
     * the ATOMICITY CONTRACT above: this fixes tmp-name collisions, not the seq race. */
    long tid = frs_sc1(224 /* gettid */, 0);
    if (tid <= 0) tid = frs_sc1(20 /* getpid */, 0);
    uint32_t plen = frs_dec(tmp + len + 4u, tid > 0 ? (uint32_t)tid : 0u);
    tmp[len + 4u + plen] = '\0';

    uint32_t seq = 1u;
    struct frs_state prev;
    if (frs_load(path, &prev) == 0) {
        seq = prev.seq + 1u;
        if (seq == 0u) seq = 1u;
    }
    struct frs_state st;
    if (frs_pack(&st, seq, slot_idx, cfg) != 0) return -1;

    long fd = frs_sc3(5 /* open */, (long)tmp, 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
    if (fd < 0) return -1;
    long w = frs_sc3(4 /* write */, fd, (long)&st, (long)FRS_SIZE);
    long fs = frs_sc1(118 /* fsync */, fd);
    long cl = frs_sc3(6 /* close */, fd, 0, 0);
    if (w != (long)FRS_SIZE || fs != 0 || cl != 0) {
        frs_sc1(10 /* unlink */, (long)tmp);
        return -1;
    }
    if (frs_sc2(38 /* rename */, (long)tmp, (long)path) != 0) {
        frs_sc1(10 /* unlink */, (long)tmp);
        return -1;
    }
    return 0;
}

#endif /* FUJI_RECIPE_STATE_H */
