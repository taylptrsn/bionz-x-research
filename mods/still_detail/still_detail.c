/* StillDetail (SMOD v2 + SMNU, no RLC1, zero embedded table) -- ILCE-7C FW 2.03
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 (also safe-fail-closed on any body whose
 * /usr/sabin/dcv_psf_table_still.bin does not match the 57,848-byte E0679 layout).
 *
 * Dynamically reads /usr/sabin/dcv_psf_table_still.bin on ON, logs its exact
 * size and FNV-1a 32 hash, scales every zone kernel using shift-only arithmetic
 * (50% = 1/2, 75% = 3/4, 87.5% = 7/8) with rounding folded into centre tap 38,
 * writes /tmp_bt/mods/still_detail/dcv_psf_table_still.bin (tmpfs), and bind-mounts
 * it over /usr/sabin/dcv_psf_table_still.bin. On OFF, detaches the bind mount.
 *
 * SMNU submenu (1 item, live-reconfigurable):
 *   0. Strength: Natural 75% | Soft 50% | Subtle 87.5%
 *
 * Diagnostics log: /tmp_bt/mods/still_detail.log
 */
#include <stdint.h>

#define SD_SRC_PATH     "/tmp_bt/mods/still_detail/dcv_psf_table_still.bin"
#define SD_DST_PATH     "/usr/sabin/dcv_psf_table_still.bin"
#define SD_DIR_MODS     "/tmp_bt/mods"
#define SD_DIR_STAGE    "/tmp_bt/mods/still_detail"
#define SD_LOG_PATH     "/tmp_bt/mods/still_detail.log"

#define SD_EXPECTED_LEN 57848u
#define SD_DATA_OFF     248u
#define SD_GROUPS       360u    /* 6 axis x 3 ch x 20 zones */
#define SD_ZONE_HALFS   80u     /* 77 active (11x7) + 3 zero pad */
#define SD_ACTIVE_TAPS  77u
#define SD_CENTER_TAP   38u
#define SD_CHUNK_SZ     1024u

#define SD_SYS_READ     3
#define SD_SYS_WRITE    4
#define SD_SYS_OPEN     5
#define SD_SYS_CLOSE    6
#define SD_SYS_MOUNT    21
#define SD_SYS_MKDIR    39
#define SD_SYS_UMOUNT2  52

#define SD_O_RDONLY     0
#define SD_O_WRONLY_CR  (1 | 0x40 | 0x200) /* O_WRONLY | O_CREAT | O_TRUNC */
#define SD_O_LOG        (1 | 0x40 | 0x400) /* O_WRONLY | O_CREAT | O_APPEND */
#define SD_MS_BIND      4096u
#define SD_MNT_DETACH   2u

struct sd_state {
    uint8_t  cfg_strength;  /* +0x00: 0=75% (3/4), 1=50% (1/2), 2=87.5% (7/8) */
    uint8_t  pad[3];
    uint32_t enabled;       /* +0x04 */
    uint32_t mounted;       /* +0x08 */
    uint32_t stock_size;    /* +0x0c */
    uint32_t stock_fnv;     /* +0x10 */
    uint32_t out_fnv;       /* +0x14 */
    int32_t  last_rc;       /* +0x18 */
    uint32_t reserved;      /* +0x1c */
};

_Static_assert(sizeof(struct sd_state) == 32u, "state size must match --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define SD_ST ((volatile struct sd_state *)__smod_bss)

static inline long sd_sc3(long nr, long a, long b, long c) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static inline long sd_sc5(long nr, long a, long b, long c, long d, long e) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4) : "memory");
    return r0;
}

static inline uint32_t fnv1a_step(uint32_t h, const uint8_t *buf, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        h ^= (uint32_t)buf[i];
        h *= 0x01000193u;
    }
    return h;
}

static char *put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *put_hex8(char *p, uint32_t v) {
    static const char hx[] = "0123456789abcdef";
    for (int i = 28; i >= 0; i -= 4) *p++ = hx[(v >> i) & 0xfu];
    return p;
}

static void sd_log(const char *tag, uint32_t sz, uint32_t sfnv, uint32_t ofnv, uint32_t cfg, int32_t rc) {
    char buf[96];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " sz=");
    p = put_hex8(p, sz);
    p = put_str(p, " sfnv=");
    p = put_hex8(p, sfnv);
    p = put_str(p, " ofnv=");
    p = put_hex8(p, ofnv);
    p = put_str(p, " c=");
    p = put_hex8(p, cfg);
    p = put_str(p, " rc=");
    p = put_hex8(p, (uint32_t)rc);
    *p++ = '\n';
    long fd = sd_sc3(SD_SYS_OPEN, (long)SD_LOG_PATH, SD_O_LOG, 0644);
    if (fd >= 0) {
        (void)sd_sc3(SD_SYS_WRITE, fd, (long)buf, (long)(p - buf));
        (void)sd_sc3(SD_SYS_CLOSE, fd, 0, 0);
    }
}

static int16_t scale_tap(int32_t v, uint32_t num, uint32_t shift) {
    int32_t half = 1 << (shift - 1u);
    int32_t neg = (v < 0);
    uint32_t av = neg ? (uint32_t)(-v) : (uint32_t)v;
    uint32_t q = (av * num + (uint32_t)half) >> shift;
    int32_t r = neg ? -(int32_t)q : (int32_t)q;
    if (r > 32767) r = 32767;
    if (r < -32768) r = -32768;
    return (int16_t)r;
}

static void sd_log_hdr(const uint8_t *hdr, const int16_t *z0) {
    uint16_t zx = (uint16_t)(hdr[0x40] | (hdr[0x41] << 8));
    uint16_t zy = (uint16_t)(hdr[0x42] | (hdr[0x43] << 8));
    uint16_t kw = (uint16_t)(hdr[0x4c] | (hdr[0x4d] << 8));
    uint16_t kh = (uint16_t)(hdr[0x4e] | (hdr[0x4f] << 8));
    uint16_t st = (uint16_t)(hdr[0x54] | (hdr[0x55] << 8));
    char buf[128];
    char *p = buf;
    p = put_str(p, "sd_hdr id=");
    for (int i = 0; i < 6; i++) {
        uint8_t ch = hdr[i];
        *p++ = (ch >= 32 && ch < 127) ? (char)ch : '.';
    }
    p = put_str(p, " z=");
    p = put_hex8(p, ((uint32_t)zx << 16) | zy);
    p = put_str(p, " k=");
    p = put_hex8(p, ((uint32_t)kw << 16) | kh);
    p = put_str(p, " st=");
    p = put_hex8(p, st);
    p = put_str(p, " c38=");
    p = put_hex8(p, (uint32_t)(int32_t)z0[38]);
    p = put_str(p, " l37=");
    p = put_hex8(p, (uint32_t)(int32_t)z0[37]);
    *p++ = '\n';
    long fd = sd_sc3(SD_SYS_OPEN, (long)SD_LOG_PATH, SD_O_LOG, 0644);
    if (fd >= 0) {
        (void)sd_sc3(SD_SYS_WRITE, fd, (long)buf, (long)(p - buf));
        (void)sd_sc3(SD_SYS_CLOSE, fd, 0, 0);
    }
}

static int write_all(long fd, const uint8_t *buf, uint32_t n) {
    uint32_t off = 0;
    while (off < n) {
        long w = sd_sc3(SD_SYS_WRITE, fd, (long)(buf + off), (long)(n - off));
        if (w <= 0) return w < 0 ? (int)w : -5;
        off += (uint32_t)w;
    }
    return 0;
}

static int read_exact(long fd, uint8_t *buf, uint32_t n) {
    uint32_t off = 0;
    while (off < n) {
        long r = sd_sc3(SD_SYS_READ, fd, (long)(buf + off), (long)(n - off));
        if (r < 0) return (int)r;
        if (r == 0) break;
        off += (uint32_t)r;
    }
    return (int)off;
}

static int sd_apply(const char *tag) {
    uint32_t cfg = SD_ST->cfg_strength;
    uint32_t num = (cfg == 1u) ? 1u : (cfg == 2u) ? 7u : 3u;
    uint32_t shift = (cfg == 1u) ? 1u : (cfg == 2u) ? 3u : 2u;

    /* If already mounted, detach first so we always read stock bytes. */
    if (SD_ST->mounted) {
        (void)sd_sc3(SD_SYS_UMOUNT2, (long)SD_DST_PATH, (long)SD_MNT_DETACH, 0);
        SD_ST->mounted = 0u;
    }

    long rfd = sd_sc3(SD_SYS_OPEN, (long)SD_DST_PATH, SD_O_RDONLY, 0);
    if (rfd < 0) {
        SD_ST->last_rc = (int32_t)rfd;
        sd_log(tag, 0u, 0u, 0u, cfg, (int32_t)rfd);
        return (int)rfd;
    }

    /* Pass 1: measure exact size and stock FNV-1a 32 in 1 KiB chunks. */
    uint8_t chunk[SD_CHUNK_SZ];
    uint32_t total = 0u;
    uint32_t sfnv = 0x811c9dc5u;
    for (;;) {
        long r = sd_sc3(SD_SYS_READ, rfd, (long)chunk, (long)SD_CHUNK_SZ);
        if (r < 0) {
            (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
            SD_ST->last_rc = (int32_t)r;
            sd_log(tag, total, sfnv, 0u, cfg, (int32_t)r);
            return (int)r;
        }
        if (r == 0) break;
        total += (uint32_t)r;
        sfnv = fnv1a_step(sfnv, chunk, (uint32_t)r);
    }
    (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
    SD_ST->stock_size = total;
    SD_ST->stock_fnv = sfnv;

    if (total != SD_EXPECTED_LEN) {
        SD_ST->last_rc = -22; /* -EINVAL: unknown table size (fail closed) */
        sd_log(tag, total, sfnv, 0u, cfg, -22);
        return -22;
    }

    (void)sd_sc3(SD_SYS_MKDIR, (long)SD_DIR_MODS, 0755, 0);
    (void)sd_sc3(SD_SYS_MKDIR, (long)SD_DIR_STAGE, 0755, 0);

    rfd = sd_sc3(SD_SYS_OPEN, (long)SD_DST_PATH, SD_O_RDONLY, 0);
    if (rfd < 0) {
        SD_ST->last_rc = (int32_t)rfd;
        sd_log(tag, total, sfnv, 0u, cfg, (int32_t)rfd);
        return (int)rfd;
    }
    long wfd = sd_sc3(SD_SYS_OPEN, (long)SD_SRC_PATH, SD_O_WRONLY_CR, 0644);
    if (wfd < 0) {
        (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
        SD_ST->last_rc = (int32_t)wfd;
        sd_log(tag, total, sfnv, 0u, cfg, (int32_t)wfd);
        return (int)wfd;
    }

    uint32_t ofnv = 0x811c9dc5u;
    int rc = read_exact(rfd, chunk, SD_DATA_OFF);
    if (rc != (int)SD_DATA_OFF) {
        (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
        (void)sd_sc3(SD_SYS_CLOSE, wfd, 0, 0);
        SD_ST->last_rc = -5;
        sd_log(tag, total, sfnv, 0u, cfg, -5);
        return -5;
    }
    ofnv = fnv1a_step(ofnv, chunk, SD_DATA_OFF);
    rc = write_all(wfd, chunk, SD_DATA_OFF);
    if (rc != 0) {
        (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
        (void)sd_sc3(SD_SYS_CLOSE, wfd, 0, 0);
        SD_ST->last_rc = rc;
        sd_log(tag, total, sfnv, ofnv, cfg, rc);
        return rc;
    }

    int16_t zone[SD_ZONE_HALFS];
    for (uint32_t g = 0; g < SD_GROUPS; g++) {
        rc = read_exact(rfd, (uint8_t *)zone, SD_ZONE_HALFS * 2u);
        if (rc != (int)(SD_ZONE_HALFS * 2u)) {
            (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
            (void)sd_sc3(SD_SYS_CLOSE, wfd, 0, 0);
            SD_ST->last_rc = -5;
            sd_log(tag, total, sfnv, ofnv, cfg, -5);
            return -5;
        }
        if (g == 0u) {
            sd_log_hdr(chunk, zone);
        }
        int32_t orig_sum = 0;
        int32_t new_sum = 0;
        for (uint32_t t = 0; t < SD_ACTIVE_TAPS; t++) {
            orig_sum += (int32_t)zone[t];
            zone[t] = scale_tap((int32_t)zone[t], num, shift);
            new_sum += (int32_t)zone[t];
        }
        int32_t target_sum = (int32_t)scale_tap(orig_sum, num, shift);
        int32_t err = target_sum - new_sum;
        int32_t cval = (int32_t)zone[SD_CENTER_TAP] + err;
        if (cval > 32767) cval = 32767;
        if (cval < -32768) cval = -32768;
        zone[SD_CENTER_TAP] = (int16_t)cval;

        ofnv = fnv1a_step(ofnv, (const uint8_t *)zone, SD_ZONE_HALFS * 2u);
        rc = write_all(wfd, (const uint8_t *)zone, SD_ZONE_HALFS * 2u);
        if (rc != 0) {
            (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
            (void)sd_sc3(SD_SYS_CLOSE, wfd, 0, 0);
            SD_ST->last_rc = rc;
            sd_log(tag, total, sfnv, ofnv, cfg, rc);
            return rc;
        }
    }
    (void)sd_sc3(SD_SYS_CLOSE, rfd, 0, 0);
    (void)sd_sc3(SD_SYS_CLOSE, wfd, 0, 0);
    SD_ST->out_fnv = ofnv;

    long mnt = sd_sc5(SD_SYS_MOUNT, (long)SD_SRC_PATH, (long)SD_DST_PATH, 0, (long)SD_MS_BIND, 0);
    if (mnt == 0) {
        SD_ST->mounted = 1u;
    }
    SD_ST->last_rc = (int32_t)mnt;
    sd_log(tag, total, sfnv, ofnv, cfg, (int32_t)mnt);
    return (int)mnt;
}

__attribute__((visibility("default"))) int sd_on(void) {
    SD_ST->enabled = 1u;
    return sd_apply("sd_on ");
}

__attribute__((visibility("default"))) int sd_cfg_changed(void) {
    if (!SD_ST->enabled) return 0;
    return sd_apply("sd_cfg");
}

__attribute__((visibility("default"))) int sd_off(void) {
    SD_ST->enabled = 0u;
    long um = sd_sc3(SD_SYS_UMOUNT2, (long)SD_DST_PATH, (long)SD_MNT_DETACH, 0);
    if (um == 0) SD_ST->mounted = 0u;
    SD_ST->last_rc = (int32_t)um;
    sd_log("sd_off", SD_ST->stock_size, SD_ST->stock_fnv, SD_ST->out_fnv, SD_ST->cfg_strength, (int32_t)um);
    return (int)um;
}
