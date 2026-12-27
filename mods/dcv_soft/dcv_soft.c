/* DCV Soft (SMOD v2, plain ON/OFF) -- ILCE-6400 FW 2.00 public updater (8.2.5.7)
 *
 * Halves the movie deconvolution ("sharpening") kernels that Sony's Movie ISP parameter calculation
 * loads from /usr/sabin (loader 0x6395C414, only caller 0x6397149C in job_YC_MovItp_CalcParam_Sync;
 * file chosen per mode: dcv_psf_table_movie.bin, _movie_4k.bin or _movie_bayer.bin).
 *
 * ON : for each of the three movie tables, reads the stock file (exact size + FNV-1a 32 of the retail
 *      8.2.5.7 file), scales every tap of every zone record by GAIN_NUM/GAIN_DEN with the corrected
 *      layout (data at byte 144; 9x9 tables: 63 zones x 84 int16, centre tap 40; Bayer table: 3 groups x
 *      63 zones x 48 int16, centre taps 22/12), rounds half away from zero and folds the rounding error
 *      into the centre tap so each zone sum scales exactly. Header and pads are unchanged. The result
 *      must hash to the value the host generator (tools/research/dcv_psf_table.py) produces; only then
 *      it is written to /tmp_bt/mods/dcv_soft/ (tmpfs) and bind-mounted over the /usr/sabin file.
 *      The staging directory must be a real directory (lstat, not a link); a staging file must be absent
 *      or a regular file and is opened with O_NOFOLLOW, so a stale link is refused, never followed.
 * OFF: detaches a /usr/sabin path only when this mod's own staging file is what is mounted there
 *      (same st_dev/st_ino through stat64, so this also works after a lost BSS state); another actor's
 *      mount is left alone even when its bytes equal the corrected table. Every detach is checked.
 * RAM-only: tmpfs files and kernel mounts; nothing is written to flash, /setting or Backup RAM, and no
 * av-cam memory is touched. A power cycle removes the mounts.
 * Sony reloads the file when its Movie parameter calculation runs (E0609); enter Movie mode after ON.
 * Log: /tmp_bt/mods/dcv_soft.log "DCV_ON g=N/D mov=C 4k=C bay=C"
 *   m mounted, a already active (own mount), x stock file not recognised (left alone), r read,
 *   f a foreign mount shows the corrected bytes (not ours: left alone), d staging directory missing or
 *     not a real directory (nothing written), w staging file refused or write error,
 *   v generated or visible content verify failed and the rollback detach completed (nothing left
 *     mounted), k visible content verify failed and the rollback detach FAILED (own mount may remain),
 *   e ON: mount error / OFF: detach error (own mount remains),
 *   OFF: u unmounted, s already stock.
 */
#include <stdint.h>

#ifndef GAIN_NUM
#define GAIN_NUM 1
#endif
#ifndef GAIN_DEN
#define GAIN_DEN 2
#endif
/* FNV-1a 32 of the scaled tables for GAIN_NUM/GAIN_DEN = 1/2 (host generator) */
#ifndef CORR_FNV_MOV
#define CORR_FNV_MOV 0x6d9baa01u
#endif
#ifndef CORR_FNV_4K
#define CORR_FNV_4K 0x3c2f6e07u
#endif
#ifndef CORR_FNV_BAY
#define CORR_FNV_BAY 0x4ed6a75fu
#endif

#define STATE_MAGIC 0x56434453u /* "SDCV" */
#define DATA_OFF 144u
#define BUF_SZ 0x5000u

struct dcv_bss_state {
    uint32_t magic;
    uint32_t active_mask;
    uint32_t apply_count;
    uint32_t last_codes;
};

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define ST ((struct dcv_bss_state *)__smod_bss)

static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long sc5(long n, long a, long b, long c, long d, long e) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7) : "memory");
    return r0;
}

static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static const char *dst_path(int i) {
    return i == 0 ? "/usr/sabin/dcv_psf_table_movie.bin"
         : i == 1 ? "/usr/sabin/dcv_psf_table_movie_4k.bin"
                  : "/usr/sabin/dcv_psf_table_movie_bayer.bin";
}

static const char *src_path(int i) {
    return i == 0 ? "/tmp_bt/mods/dcv_soft/dcv_psf_table_movie.bin"
         : i == 1 ? "/tmp_bt/mods/dcv_soft/dcv_psf_table_movie_4k.bin"
                  : "/tmp_bt/mods/dcv_soft/dcv_psf_table_movie_bayer.bin";
}

static uint32_t want_size(int i) { return i == 2 ? 18288u : 10728u; }

static uint32_t stock_fnv(int i) { return i == 0 ? 0xc895f1e0u : i == 1 ? 0xf7a5de6eu : 0x3075f916u; }

#if defined(DCV_UNIVERSAL) || (GAIN_NUM == 1 && GAIN_DEN == 2)
#define DCV_HAVE_FF_FNV 1
/* Full-frame (ILCE-7C FW 2.03 / ILCE-7M3 4.04) FNV-1a 32 for GAIN_NUM/GAIN_DEN = 1/2 (from cine422.c) */
static uint32_t stock_fnv_ff(int i) { return i == 0 ? 0x05db01e5u : i == 1 ? 0x60f4c3eau : 0x4c57e1cfu; }
static uint32_t corr_fnv_ff(int i) { return i == 0 ? 0x156f910cu : i == 1 ? 0x5d72d40eu : 0x37046986u; }
#endif

static uint32_t corr_fnv(int i) { return i == 0 ? CORR_FNV_MOV : i == 1 ? CORR_FNV_4K : CORR_FNV_BAY; }

static int is_stock_fnv(int i, uint32_t h) {
    if (h == stock_fnv(i)) return 1;
#ifdef DCV_HAVE_FF_FNV
    if (h == stock_fnv_ff(i)) return 1;
#endif
    return 0;
}

static int is_corr_fnv(int i, uint32_t h) {
    if (h == corr_fnv(i)) return 1;
#ifdef DCV_HAVE_FF_FNV
    if (h == corr_fnv_ff(i)) return 1;
#endif
    return 0;
}

static uint32_t corr_for_stock(int i, uint32_t h) {
    if (h == stock_fnv(i)) return corr_fnv(i);
#ifdef DCV_HAVE_FF_FNV
    if (h == stock_fnv_ff(i)) return corr_fnv_ff(i);
#endif
    return 0u;
}

static uint32_t fnv1a(const uint8_t *p, uint32_t n) {
    uint32_t h = 0x811C9DC5u;
    for (uint32_t i = 0; i < n; i++) h = (h ^ p[i]) * 0x01000193u;
    return h;
}

/* reads exactly want bytes (file must be exactly that long); 0 ok */
static int read_file(const char *path, uint8_t *buf, uint32_t want) {
    long fd = sc3(5 /* open */, (long)path, 0 /* O_RDONLY */, 0);
    if (fd < 0) return -1;
    uint32_t pos = 0;
    int rc = 0;
    for (;;) {
        long r = sc3(3 /* read */, fd, (long)(buf + pos), (long)(BUF_SZ - pos));
        if (r < 0) { rc = -1; break; }
        if (r == 0) break;
        pos += (uint32_t)r;
        if (pos >= BUF_SZ) { rc = -1; break; }
    }
    sc3(6 /* close */, fd, 0, 0);
    return (rc == 0 && pos == want) ? 0 : -1;
}

/* struct stat64 (ARM EABI, 104 B): st_dev u64 @0, st_mode u32 @16, st_ino u64 @96 */
#define S_IFMT 0170000u
#define S_IFREG 0100000u
#define S_IFDIR 0040000u
#define O_NOFOLLOW_ARM 0100000 /* ARM value */

static int stat_of(long nr, long arg, uint32_t *mode, uint32_t id[4]) {
    uint32_t st[26];
    if (sc3(nr, arg, (long)st, 0) < 0) return -1;
    if (mode) *mode = st[4];
    if (id) { id[0] = st[0]; id[1] = st[1]; id[2] = st[24]; id[3] = st[25]; }
    return 0;
}

/* 1 when the file visible at dst is this mod's staging file (bind mount of src): same st_dev/st_ino */
static int own_mount(int i) {
    uint32_t a[4], b[4];
    if (stat_of(195 /* stat64 */, (long)src_path(i), 0, a)) return 0;
    if (stat_of(195 /* stat64 */, (long)dst_path(i), 0, b)) return 0;
    return a[0] == b[0] && a[1] == b[1] && a[2] == b[2] && a[3] == b[3];
}

static int staging_dir_ok(void) {
    long r = sc3(39 /* mkdir */, (long)"/tmp_bt/mods/dcv_soft", 0755, 0);
    if (r < 0 && r != -17 /* EEXIST */) return 0;
    uint32_t mode;
    if (stat_of(196 /* lstat64 */, (long)"/tmp_bt/mods/dcv_soft", &mode, 0)) return 0;
    return (mode & S_IFMT) == S_IFDIR;
}

static int write_file(const char *path, const uint8_t *buf, uint32_t len) {
    uint32_t mode;
    if (stat_of(196 /* lstat64 */, (long)path, &mode, 0) == 0 && (mode & S_IFMT) != S_IFREG) return -1;
    long fd = sc3(5 /* open */, (long)path, 01 | 0100 | 01000 | O_NOFOLLOW_ARM /* O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW */,
                  0644);
    if (fd < 0) return -1;
    if (stat_of(197 /* fstat64 */, fd, &mode, 0) || (mode & S_IFMT) != S_IFREG) {
        sc3(6 /* close */, fd, 0, 0);
        return -1;
    }
    uint32_t pos = 0;
    int rc = 0;
    while (pos < len) {
        long w = sc3(4 /* write */, fd, (long)(buf + pos), (long)(len - pos));
        if (w <= 0) { rc = -1; break; }
        pos += (uint32_t)w;
    }
    sc3(6 /* close */, fd, 0, 0);
    return rc;
}

static int32_t rnd_ratio(int32_t v) {
    uint32_t a = (uint32_t)(v < 0 ? -v : v) * (uint32_t)(GAIN_NUM * 2) + (uint32_t)GAIN_DEN;
    int32_t q = (int32_t)(a / (uint32_t)(2 * GAIN_DEN));
    return v < 0 ? -q : q;
}

static int16_t rd16(const uint8_t *p) { return (int16_t)(uint16_t)(p[0] | (p[1] << 8)); }

static void wr16(uint8_t *p, int32_t v) {
    p[0] = (uint8_t)(v & 0xff);
    p[1] = (uint8_t)((v >> 8) & 0xff);
}

static int scale_record(uint8_t *rec, uint32_t n, uint32_t centre) {
    int32_t sum = 0, out_sum = 0;
    for (uint32_t k = 0; k < n; k++) {
        int32_t v = rd16(rec + 2 * k);
        int32_t s = rnd_ratio(v);
        sum += v;
        out_sum += s;
        wr16(rec + 2 * k, s);
    }
    int32_t c = rd16(rec + 2 * centre) + rnd_ratio(sum) - out_sum;
    if (c < -32768 || c > 32767) return -1;
    wr16(rec + 2 * centre, c);
    return 0;
}

static int scale_table(uint8_t *buf, int i) {
    if (i < 2) {
        for (uint32_t z = 0; z < 63u; z++)
            if (scale_record(buf + DATA_OFF + z * 168u, 84u, 40u)) return -1;
    } else {
        for (uint32_t g = 0; g < 3u; g++)
            for (uint32_t z = 0; z < 63u; z++)
                if (scale_record(buf + DATA_OFF + g * 6048u + z * 96u, 48u, g ? 12u : 22u)) return -1;
    }
    return 0;
}

static int visible_fnv(int i, uint8_t *buf, uint32_t *h) {
    if (read_file(dst_path(i), buf, want_size(i))) return -1;
    *h = fnv1a(buf, want_size(i));
    return 0;
}

static char on_one(int i, uint8_t *buf, int dir_ok) {
    uint32_t h;
    if (visible_fnv(i, buf, &h)) return 'r';
    if (is_corr_fnv(i, h)) {
        if (!own_mount(i)) return 'f';
        ST->active_mask |= 1u << i;
        return 'a';
    }
    uint32_t exp_corr = corr_for_stock(i, h);
    if (!exp_corr) return 'x';
    if (scale_table(buf, i) || fnv1a(buf, want_size(i)) != exp_corr) return 'v';
    if (!dir_ok) return 'd';
    if (write_file(src_path(i), buf, want_size(i))) return 'w';
    if (sc5(21 /* mount */, (long)src_path(i), (long)dst_path(i), 0, 4096 /* MS_BIND */, 0) < 0) return 'e';
    if (visible_fnv(i, buf, &h) || h != exp_corr || !own_mount(i)) {
        if (sc3(52 /* umount2 */, (long)dst_path(i), 2 /* MNT_DETACH */, 0) < 0) {
            ST->active_mask |= 1u << i;
            return 'k';
        }
        return 'v';
    }
    ST->active_mask |= 1u << i;
    return 'm';
}

static char off_one(int i, uint8_t *buf) {
    uint32_t h;
    if (visible_fnv(i, buf, &h)) return 'r';
    if (is_stock_fnv(i, h)) { ST->active_mask &= ~(1u << i); return 's'; }
    if (!own_mount(i)) return is_corr_fnv(i, h) ? 'f' : 'x';
    if (sc3(52 /* umount2 */, (long)dst_path(i), 2 /* MNT_DETACH */, 0) < 0) return 'e';
    ST->active_mask &= ~(1u << i);
    if (visible_fnv(i, buf, &h) || !is_stock_fnv(i, h)) return 'v';
    return 'u';
}

static void dcv_apply(int on) {
    if (ST->magic != STATE_MAGIC) {
        ST->magic = STATE_MAGIC;
        ST->active_mask = 0u;
        ST->apply_count = 0u;
        ST->last_codes = 0u;
    }
    long buf = sc6(192 /* mmap2 */, 0, BUF_SZ, 3 /* RW */, 0x22 /* MAP_PRIVATE|MAP_ANONYMOUS */, -1, 0);
    char c0 = 'o', c1 = 'o', c2 = 'o';
    if (!(buf < 0 && buf > -4096)) {
        int dir_ok = on ? staging_dir_ok() : 0;
        uint8_t *b = (uint8_t *)buf;
        c0 = on ? on_one(0, b, dir_ok) : off_one(0, b);
        c1 = on ? on_one(1, b, dir_ok) : off_one(1, b);
        c2 = on ? on_one(2, b, dir_ok) : off_one(2, b);
        sc3(91 /* munmap */, buf, BUF_SZ, 0);
    }
    char line[32];
    const char *tmpl = "DCV_ON  g=?/? mov=? 4k=? bay=?\n";
    for (int k = 0; k < 31; k++) line[k] = tmpl[k];
    if (!on) { line[4] = 'O'; line[5] = 'F'; line[6] = 'F'; }
    line[10] = (char)('0' + GAIN_NUM % 10);
    line[12] = (char)('0' + GAIN_DEN % 10);
    line[18] = c0;
    line[23] = c1;
    line[29] = c2;
    ST->apply_count++;
    ST->last_codes = (uint32_t)(uint8_t)c0 | ((uint32_t)(uint8_t)c1 << 8) | ((uint32_t)(uint8_t)c2 << 16);
    long fd = sc3(5, (long)"/tmp_bt/mods/dcv_soft.log", 01 | 0100 | 02000 | O_NOFOLLOW_ARM, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)line, 31);
        sc3(6, fd, 0, 0);
    }
}

__attribute__((visibility("default"))) void dcv_on(int reason) {
    (void)reason;
    dcv_apply(1);
}

__attribute__((visibility("default"))) void dcv_off(int reason) {
    (void)reason;
    dcv_apply(0);
}
