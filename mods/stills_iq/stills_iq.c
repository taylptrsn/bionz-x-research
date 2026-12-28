/* StillsIQ: unified Tier 1/2 camera-side stills IQ mod (SMOD v2 + SMNU, no RLC1)
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 * SD filename: STILLSIQ.MOD (AUTO_ON=0, ALIGN(8)).
 *
 * Combines four verified camera-side controls in one module with:
 *   - Single 4 KiB /dev/mem mmap of PA 0x037b1000 covering all 4 IMX410 sites
 *   - Single dsb sy barrier per state transition
 *   - One clean OFF restore (all 4 Thumb-2 sites + Still Detail MNT_DETACH)
 *
 * Submenu (SMNU, 4 items, live-reconfigurable):
 *   0. DualGain     : Auto (OPD) | Stock | Force HCG | Force LCG
 *      Sites: PA 0x037b12b6 (b3 78), 0x037b1d60 (b3 79), 0x037b1e46 (b2 79)
 *   1. ETTR Margin  : -0.5 EV | -1.0 EV | 0.0 EV
 *      Uses 9x11 linear AE OPD ring (PA 0x0447cb38 + 0x04494e04/0x04495668)
 *      with VD-atomic idx double-read and sqrt(2) = 1.4140625x (<0.0002 EV err).
 *      NOTE: SIQ_CEIL_00_EV (65535) and hysteresis (16384/32768) await clipped-ARW2
 *      calibration once PC Remote shutter latch (0xD2C1/0xD2C2) is cleared.
 *   2. Readout      : Auto (Stock) | Force 1H2H (14b) | Force 1H1H (12b)
 *      Site: PA 0x037b1e4e (b2 7a -> 02 22 / 01 22); defaults to Auto (Stock)
 *      pending Silent-shutter ARW2 LSB/shadow-noise A/B confirmation on IMX410.
 *   3. Still Detail : Stock | Natural 75% | Soft 50% | Subtle 87.5%
 *      Zero-blob MS_BIND on /usr/sabin/dcv_psf_table_still.bin
 *      (verified E2600042: 57,848 B, IMX157, z=5x4, k=11x7, st=1600, FNV 0x550a9864).
 *
 * Diagnostics log: /tmp_bt/mods/stills_iq.log
 */
#include <stdint.h>

/* ---- 9x11 linear AE OPD ring (physically verified E2600040) ---- */
#define SIQ_IDX_PAGE_PA     0x0447c000u
#define SIQ_IDX_OFF         0xb38u
#define SIQ_BUF_PAGE_PA     0x04494000u
#define SIQ_BUF_MAP_LEN     8192u
#define SIQ_BUF0_OFF        0x0e04u
#define SIQ_BUF1_OFF        0x1668u
#define SIQ_OPD_ROWS        9u
#define SIQ_OPD_COLS        11u
#define SIQ_ROW_STRIDE      0x84u
#define SIQ_CELL_STRIDE     12u
#define SIQ_CELL_W2_OFF     8u

/* Uncalibrated until clipped-ARW2 sweep runs (tracked in E2600042/E2600043). */
#define SIQ_HCG_MAX_W2      16384u
#define SIQ_LCG_MIN_W2      32768u
#define SIQ_CEIL_M05_EV     46341u
#define SIQ_CEIL_M10_EV     32768u
#define SIQ_CEIL_00_EV      65535u

/* ---- Single 4 KiB page PA 0x037b1000: DualGain + Readout14b ---- */
#define SIQ_IMX_PAGE_PA     0x037b1000u
#define SIQ_OFF_S1          0x2b6u      /* SetReadZ Mconv */
#define SIQ_OFF_S2          0xd60u      /* SetRead  Mconv */
#define SIQ_OFF_S3          0xe46u      /* SetRead  bit-3 */
#define SIQ_OFF_AD          0xe4eu      /* SetRead  ADnum (bits [7:5]) */

#define SIQ_S1_STOCK        0x78b3u
#define SIQ_S1_CTX1         0xf884u
#define SIQ_S1_CTX2         0x3418u
#define SIQ_S1_HCG          0x2301u
#define SIQ_S1_LCG          0x2300u

#define SIQ_S2_STOCK        0x79b3u
#define SIQ_S2_CTX1         0xf8d4u
#define SIQ_S2_CTX2         0x0284u
#define SIQ_S2_HCG          0x2301u
#define SIQ_S2_LCG          0x2300u

#define SIQ_S3_STOCK        0x79b2u
#define SIQ_S3_CTX1         0x2300u
#define SIQ_S3_CTX2         0xf362u
#define SIQ_S3_HCG          0x2201u
#define SIQ_S3_LCG          0x2200u

#define SIQ_AD_STOCK        0x7ab2u     /* b2 7a: ldrb r2, [r6, #0xa] */
#define SIQ_AD_PRE_CTX      0x03c3u     /* c3 03 */
#define SIQ_AD_POST_CTX     0xf36fu     /* 6f f3 */
#define SIQ_AD_1H2H         0x2202u     /* 02 22: movs r2, #2 */
#define SIQ_AD_1H1H         0x2201u     /* 01 22: movs r2, #1 */

/* ---- Still Detail MS_BIND table (physically verified E2600042) ---- */
#define SIQ_SD_SRC_PATH     "/tmp_bt/mods/stills_iq/dcv_psf_table_still.bin"
#define SIQ_SD_DST_PATH     "/usr/sabin/dcv_psf_table_still.bin"
#define SIQ_DIR_MODS        "/tmp_bt/mods"
#define SIQ_DIR_STAGE       "/tmp_bt/mods/stills_iq"
#define SIQ_SD_EXPECTED_LEN 57848u
#define SIQ_SD_STOCK_FNV    0x550a9864u
#define SIQ_SD_DATA_OFF     248u
#define SIQ_SD_GROUPS       360u
#define SIQ_SD_ZONE_HALFS   80u
#define SIQ_SD_ACTIVE_TAPS  77u
#define SIQ_SD_CENTER_TAP   38u
#define SIQ_SD_CHUNK_SZ     1024u

/* ---- Submenu enums ---- */
#define SIQ_CFG_DG_AUTO     0u
#define SIQ_CFG_DG_STOCK    1u
#define SIQ_CFG_DG_HCG      2u
#define SIQ_CFG_DG_LCG      3u

#define SIQ_CFG_RO_STOCK    0u
#define SIQ_CFG_RO_1H2H     1u
#define SIQ_CFG_RO_1H1H     2u

#define SIQ_CFG_SD_STOCK    0u
#define SIQ_CFG_SD_NAT75    1u
#define SIQ_CFG_SD_SOFT50   2u
#define SIQ_CFG_SD_SUB875   3u

#define SIQ_M_STOCK         0u
#define SIQ_M_HCG           1u
#define SIQ_M_LCG           2u

/* ---- Linux ARM EABI syscalls ---- */
#define SIQ_SYS_READ        3
#define SIQ_SYS_WRITE       4
#define SIQ_SYS_OPEN        5
#define SIQ_SYS_CLOSE       6
#define SIQ_SYS_MOUNT       21
#define SIQ_SYS_MKDIR       39
#define SIQ_SYS_UMOUNT2     52
#define SIQ_SYS_MUNMAP      91
#define SIQ_SYS_MMAP2       192

#define SIQ_O_RDONLY        0
#define SIQ_O_RDONLY_SYNC   (0 | 04010000)
#define SIQ_O_RDWR_SYNC     (02 | 04010000)
#define SIQ_O_WRONLY_CR     (1 | 0x40 | 0x200)
#define SIQ_O_LOG           (1 | 0x40 | 0x400)
#define SIQ_PROT_R          1
#define SIQ_PROT_RW         (1 | 2)
#define SIQ_MAP_SHARED      1
#define SIQ_MS_BIND         4096u
#define SIQ_MNT_DETACH      2u

#define SIQ_LOG_PATH        "/tmp_bt/mods/stills_iq.log"
#define SIQ_DEVMEM_PATH     "/dev/mem"

struct stills_iq_state {
    uint8_t  cfg_dg;        /* +0x00: item 0 */
    uint8_t  cfg_margin;    /* +0x01: item 1 */
    uint8_t  cfg_readout;   /* +0x02: item 2 */
    uint8_t  cfg_detail;    /* +0x03: item 3 */
    uint32_t enabled;       /* +0x04 */
    uint32_t cur_dg;        /* +0x08: 0=stock, 1=HCG, 2=LCG */
    uint32_t cur_ad;        /* +0x0c: halfword at PA 0x037b1e4e */
    uint32_t sd_mounted;    /* +0x10 */
    uint32_t sd_out_fnv;    /* +0x14 */
    uint32_t last_max_w2;   /* +0x18 */
    int32_t  last_ev10;     /* +0x1c */
    uint32_t last_err;      /* +0x20 */
    uint32_t last_sd_rc;    /* +0x24 */
};

_Static_assert(sizeof(struct stills_iq_state) == 40u, "state size must match --bss 40");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define SIQ_ST ((volatile struct stills_iq_state *)__smod_bss)

static inline long siq_sc3(long nr, long a, long b, long c) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static inline long siq_sc5(long nr, long a, long b, long c, long d, long e) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4) : "memory");
    return r0;
}

static inline long siq_sc6(long nr, long a, long b, long c, long d, long e, long f) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    register long r5 __asm__("r5") = f;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory");
    return r0;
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

static void siq_log(const char *tag, uint32_t max_w2, uint32_t ev10,
                    uint32_t dg, uint32_t ad, uint32_t sd_rc, uint32_t err) {
    char buf[128];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " w2=");
    p = put_hex8(p, max_w2);
    p = put_str(p, " ev=");
    p = put_hex8(p, ev10);
    p = put_str(p, " dg=");
    p = put_hex8(p, dg);
    p = put_str(p, " ad=");
    p = put_hex8(p, ad);
    p = put_str(p, " sd=");
    p = put_hex8(p, sd_rc);
    p = put_str(p, " err=");
    p = put_hex8(p, err);
    *p++ = '\n';
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_LOG_PATH, SIQ_O_LOG, 0644);
    if (fd >= 0) {
        (void)siq_sc3(SIQ_SYS_WRITE, fd, (long)(uintptr_t)buf, (long)(p - buf));
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    }
}

static inline uint32_t fnv1a_step(uint32_t h, const uint8_t *buf, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        h ^= (uint32_t)buf[i];
        h *= 0x01000193u;
    }
    return h;
}

static int32_t siq_headroom_ev10(uint32_t ceil_w2, uint32_t val_w2) {
    if (val_w2 == 0u) return 50;
    int32_t ev10 = 0;
    if (val_w2 <= ceil_w2) {
        uint32_t v = val_w2;
        while ((v << 1) <= ceil_w2 && ev10 < 50) {
            v <<= 1;
            ev10 += 10;
        }
        if (ev10 < 50) {
            uint32_t half_step = v + (((v >> 2) * 424u) >> 8);
            if (half_step <= ceil_w2) ev10 += 5;
        }
    } else {
        uint32_t c = ceil_w2;
        while ((c << 1) < val_w2 && ev10 > -50) {
            c <<= 1;
            ev10 -= 10;
        }
        if (ev10 > -50) {
            uint32_t half_step = c + (((c >> 2) * 424u) >> 8);
            ev10 -= (val_w2 > half_step) ? 10 : 5;
        }
    }
    return ev10;
}

static uint32_t siq_margin_ceil(uint8_t cfg_margin) {
    if (cfg_margin == 1u) return SIQ_CEIL_M10_EV;
    if (cfg_margin == 2u) return SIQ_CEIL_00_EV;
    return SIQ_CEIL_M05_EV;
}

static int siq_read_opd(long fd, uint32_t *out_max) {
    long m_idx = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_IDX_PAGE_PA >> 12));
    if (m_idx < 0 && m_idx >= -4095) return 1;
    long m_buf = siq_sc6(SIQ_SYS_MMAP2, 0, SIQ_BUF_MAP_LEN, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_BUF_PAGE_PA >> 12));
    if (m_buf < 0 && m_buf >= -4095) {
        (void)siq_sc3(SIQ_SYS_MUNMAP, m_idx, 4096, 0);
        return 2;
    }
    volatile uint32_t *idx_p = (volatile uint32_t *)((volatile uint8_t *)(uintptr_t)m_idx + SIQ_IDX_OFF);
    uint32_t max_w2 = 0u;
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        uint32_t idx = *idx_p & 1u;
        volatile uint8_t *base = (volatile uint8_t *)(uintptr_t)m_buf + (idx ? SIQ_BUF1_OFF : SIQ_BUF0_OFF);
        max_w2 = 0u;
        for (uint32_t r = 0u; r < SIQ_OPD_ROWS; r++) {
            volatile uint8_t *row = base + r * SIQ_ROW_STRIDE;
            for (uint32_t c = 0u; c < SIQ_OPD_COLS; c++) {
                uint32_t w2 = *(volatile uint32_t *)(row + c * SIQ_CELL_STRIDE + SIQ_CELL_W2_OFF);
                if (w2 > max_w2) max_w2 = w2;
            }
        }
        if ((*idx_p & 1u) == idx) break;
    }
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_buf, SIQ_BUF_MAP_LEN, 0);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_idx, 4096, 0);
    *out_max = max_w2;
    return 0;
}

static uint32_t siq_choose_dg(uint8_t cfg_dg, uint32_t cur_dg, uint32_t max_w2) {
    if (cfg_dg == SIQ_CFG_DG_HCG) return SIQ_M_HCG;
    if (cfg_dg == SIQ_CFG_DG_LCG) return SIQ_M_LCG;
    if (cfg_dg == SIQ_CFG_DG_STOCK) return SIQ_M_STOCK;
    if (max_w2 < SIQ_HCG_MAX_W2) return SIQ_M_HCG;
    if (max_w2 > SIQ_LCG_MIN_W2) return SIQ_M_LCG;
    return cur_dg;
}

static int siq_site_ok(uint16_t h0, uint16_t h1, uint16_t h2,
                       uint16_t stock, uint16_t a, uint16_t b,
                       uint16_t ctx1, uint16_t ctx2) {
    if (h1 != ctx1 || h2 != ctx2) return 0;
    return (h0 == stock || h0 == a || h0 == b);
}

/* Single 4 KiB mmap of PA 0x037b1000, single dsb sy covering all 4 IMX410 sites. */
static int siq_write_imx_page(long fd, uint32_t dg_mode, uint8_t cfg_ro, uint32_t *out_ad) {
    long m = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_RW, SIQ_MAP_SHARED, fd, (long)(SIQ_IMX_PAGE_PA >> 12));
    if (m < 0 && m >= -4095) return 3;
    volatile uint8_t *page = (volatile uint8_t *)(uintptr_t)m;
    volatile uint16_t *p1 = (volatile uint16_t *)(page + SIQ_OFF_S1);
    volatile uint16_t *p2 = (volatile uint16_t *)(page + SIQ_OFF_S2);
    volatile uint16_t *p3 = (volatile uint16_t *)(page + SIQ_OFF_S3);
    volatile uint16_t *pa = (volatile uint16_t *)(page + SIQ_OFF_AD);

    int ok = siq_site_ok(p1[0], p1[1], p1[2], SIQ_S1_STOCK, SIQ_S1_HCG, SIQ_S1_LCG, SIQ_S1_CTX1, SIQ_S1_CTX2) &&
             siq_site_ok(p2[0], p2[1], p2[2], SIQ_S2_STOCK, SIQ_S2_HCG, SIQ_S2_LCG, SIQ_S2_CTX1, SIQ_S2_CTX2) &&
             siq_site_ok(p3[0], p3[1], p3[2], SIQ_S3_STOCK, SIQ_S3_HCG, SIQ_S3_LCG, SIQ_S3_CTX1, SIQ_S3_CTX2) &&
             (pa[-1] == SIQ_AD_PRE_CTX && pa[1] == SIQ_AD_POST_CTX &&
              (pa[0] == SIQ_AD_STOCK || pa[0] == SIQ_AD_1H2H || pa[0] == SIQ_AD_1H1H));
    if (!ok) {
        (void)siq_sc3(SIQ_SYS_MUNMAP, m, 4096, 0);
        return 4;
    }

    uint16_t w1 = SIQ_S1_STOCK, w2 = SIQ_S2_STOCK, w3 = SIQ_S3_STOCK;
    if (dg_mode == SIQ_M_HCG) {
        w1 = SIQ_S1_HCG; w2 = SIQ_S2_HCG; w3 = SIQ_S3_HCG;
    } else if (dg_mode == SIQ_M_LCG) {
        w1 = SIQ_S1_LCG; w2 = SIQ_S2_LCG; w3 = SIQ_S3_LCG;
    }
    uint16_t wa = (cfg_ro == SIQ_CFG_RO_1H2H) ? SIQ_AD_1H2H
                : (cfg_ro == SIQ_CFG_RO_1H1H) ? SIQ_AD_1H1H
                : SIQ_AD_STOCK;

    p1[0] = w1;
    p2[0] = w2;
    p3[0] = w3;
    pa[0] = wa;
    __asm__ volatile("dsb sy" ::: "memory");

    int bad = (p1[0] != w1 || p2[0] != w2 || p3[0] != w3 || pa[0] != wa) ? 5 : 0;
    *out_ad = (uint32_t)pa[0];
    (void)siq_sc3(SIQ_SYS_MUNMAP, m, 4096, 0);
    return bad;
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

static int read_exact(long fd, uint8_t *buf, uint32_t n) {
    uint32_t off = 0;
    while (off < n) {
        long r = siq_sc3(SIQ_SYS_READ, fd, (long)(uintptr_t)(buf + off), (long)(n - off));
        if (r < 0) return (int)r;
        if (r == 0) break;
        off += (uint32_t)r;
    }
    return (int)off;
}

static int write_all(long fd, const uint8_t *buf, uint32_t n) {
    uint32_t off = 0;
    while (off < n) {
        long w = siq_sc3(SIQ_SYS_WRITE, fd, (long)(uintptr_t)(buf + off), (long)(n - off));
        if (w <= 0) return w < 0 ? (int)w : -5;
        off += (uint32_t)w;
    }
    return 0;
}

static int siq_sd_detach(volatile struct stills_iq_state *st) {
    if (!st->sd_mounted) return 0;
    long um = siq_sc3(SIQ_SYS_UMOUNT2, (long)(uintptr_t)SIQ_SD_DST_PATH, (long)SIQ_MNT_DETACH, 0);
    if (um == 0) st->sd_mounted = 0u;
    st->last_sd_rc = (uint32_t)um;
    return (int)um;
}

static int siq_sd_apply(volatile struct stills_iq_state *st, uint8_t cfg_sd) {
    if (st->sd_mounted) {
        (void)siq_sd_detach(st);
    }
    if (cfg_sd == SIQ_CFG_SD_STOCK) {
        st->last_sd_rc = 0u;
        return 0;
    }
    uint32_t num = (cfg_sd == SIQ_CFG_SD_SOFT50) ? 1u
                 : (cfg_sd == SIQ_CFG_SD_SUB875) ? 7u : 3u;
    uint32_t shift = (cfg_sd == SIQ_CFG_SD_SOFT50) ? 1u
                   : (cfg_sd == SIQ_CFG_SD_SUB875) ? 3u : 2u;

    /* Pass 1: verify exact stock size (57,848 B) and FNV-1a 32 (0x550a9864). */
    long rfd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_SD_DST_PATH, SIQ_O_RDONLY, 0);
    if (rfd < 0) return (int)rfd;
    uint8_t chunk[SIQ_SD_CHUNK_SZ];
    uint32_t total = 0u, sfnv = 0x811c9dc5u;
    for (;;) {
        long r = siq_sc3(SIQ_SYS_READ, rfd, (long)(uintptr_t)chunk, (long)SIQ_SD_CHUNK_SZ);
        if (r < 0) { (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0); return (int)r; }
        if (r == 0) break;
        total += (uint32_t)r;
        sfnv = fnv1a_step(sfnv, chunk, (uint32_t)r);
    }
    (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
    if (total != SIQ_SD_EXPECTED_LEN || sfnv != SIQ_SD_STOCK_FNV) return -22;

    /* Pass 2: verify header geometry and write scaled table to tmpfs. */
    (void)siq_sc3(SIQ_SYS_MKDIR, (long)(uintptr_t)SIQ_DIR_MODS, 0755, 0);
    (void)siq_sc3(SIQ_SYS_MKDIR, (long)(uintptr_t)SIQ_DIR_STAGE, 0755, 0);
    rfd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_SD_DST_PATH, SIQ_O_RDONLY, 0);
    if (rfd < 0) return (int)rfd;
    if (read_exact(rfd, chunk, SIQ_SD_DATA_OFF) != (int)SIQ_SD_DATA_OFF) {
        (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
        return -5;
    }
    uint16_t zx = (uint16_t)(chunk[0x40] | (chunk[0x41] << 8));
    uint16_t zy = (uint16_t)(chunk[0x42] | (chunk[0x43] << 8));
    uint16_t kw = (uint16_t)(chunk[0x4c] | (chunk[0x4d] << 8));
    uint16_t kh = (uint16_t)(chunk[0x4e] | (chunk[0x4f] << 8));
    uint16_t stride = (uint16_t)(chunk[0x54] | (chunk[0x55] << 8));
    if (zx != 5u || zy != 4u || kw != 11u || kh != 7u || stride != 1600u) {
        (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
        return -22;
    }
    long wfd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_SD_SRC_PATH, SIQ_O_WRONLY_CR, 0644);
    if (wfd < 0) { (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0); return (int)wfd; }

    uint32_t ofnv = fnv1a_step(0x811c9dc5u, chunk, SIQ_SD_DATA_OFF);
    int rc = write_all(wfd, chunk, SIQ_SD_DATA_OFF);
    int16_t zone[SIQ_SD_ZONE_HALFS];
    for (uint32_t g = 0u; g < SIQ_SD_GROUPS && rc == 0; g++) {
        if (read_exact(rfd, (uint8_t *)zone, SIQ_SD_ZONE_HALFS * 2u) != (int)(SIQ_SD_ZONE_HALFS * 2u)) {
            rc = -5;
            break;
        }
        int32_t osum = 0, nsum = 0;
        for (uint32_t t = 0u; t < SIQ_SD_ACTIVE_TAPS; t++) {
            osum += (int32_t)zone[t];
            zone[t] = scale_tap((int32_t)zone[t], num, shift);
            nsum += (int32_t)zone[t];
        }
        int32_t cval = (int32_t)zone[SIQ_SD_CENTER_TAP] + ((int32_t)scale_tap(osum, num, shift) - nsum);
        if (cval > 32767) cval = 32767;
        if (cval < -32768) cval = -32768;
        zone[SIQ_SD_CENTER_TAP] = (int16_t)cval;
        ofnv = fnv1a_step(ofnv, (const uint8_t *)zone, SIQ_SD_ZONE_HALFS * 2u);
        rc = write_all(wfd, (const uint8_t *)zone, SIQ_SD_ZONE_HALFS * 2u);
    }
    (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
    (void)siq_sc3(SIQ_SYS_CLOSE, wfd, 0, 0);
    if (rc != 0) return rc;
    st->sd_out_fnv = ofnv;

    long mnt = siq_sc5(SIQ_SYS_MOUNT, (long)(uintptr_t)SIQ_SD_SRC_PATH,
                       (long)(uintptr_t)SIQ_SD_DST_PATH, 0, (long)SIQ_MS_BIND, 0);
    if (mnt == 0) st->sd_mounted = 1u;
    st->last_sd_rc = (uint32_t)mnt;
    return (int)mnt;
}

static int siq_evaluate(volatile struct stills_iq_state *st, const char *tag) {
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->last_err = 10u;
        siq_log(tag, 0u, 0u, st->cur_dg, st->cur_ad, st->last_sd_rc, 10u);
        return -1;
    }
    uint32_t max_w2 = 0u;
    int rerr = siq_read_opd(fd, &max_w2);
    if (rerr != 0) {
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
        st->last_err = (uint32_t)rerr;
        siq_log(tag, 0u, 0u, st->cur_dg, st->cur_ad, st->last_sd_rc, (uint32_t)rerr);
        return -1;
    }
    int32_t ev10 = siq_headroom_ev10(siq_margin_ceil(st->cfg_margin), max_w2);
    uint32_t want_dg = siq_choose_dg(st->cfg_dg, st->cur_dg, max_w2);
    uint32_t cur_ad = st->cur_ad;
    int werr = siq_write_imx_page(fd, want_dg, st->cfg_readout, &cur_ad);
    (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);

    st->last_max_w2 = max_w2;
    st->last_ev10 = ev10;
    if (werr == 0) {
        st->cur_dg = want_dg;
        st->cur_ad = cur_ad;
    }
    st->last_err = (uint32_t)werr;

    int sd_rc = siq_sd_apply(st, st->cfg_detail);
    st->last_sd_rc = (uint32_t)sd_rc;
    siq_log(tag, max_w2, (uint32_t)ev10, want_dg, cur_ad, (uint32_t)sd_rc, (uint32_t)werr);
    return (werr || sd_rc) ? -1 : 0;
}

__attribute__((visibility("default")))
int siq_on(void) {
    volatile struct stills_iq_state *st = SIQ_ST;
    st->enabled = 1u;
    return siq_evaluate(st, "siq_on ");
}

__attribute__((visibility("default")))
int siq_cfg_changed(void) {
    volatile struct stills_iq_state *st = SIQ_ST;
    if (!st->enabled) return 0;
    return siq_evaluate(st, "siq_cfg");
}

__attribute__((visibility("default")))
int siq_off(void) {
    volatile struct stills_iq_state *st = SIQ_ST;
    st->enabled = 0u;
    uint32_t cur_ad = SIQ_AD_STOCK;
    int werr = 0;
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
    if (fd < 0) {
        werr = 10;
    } else {
        werr = siq_write_imx_page(fd, SIQ_M_STOCK, SIQ_CFG_RO_STOCK, &cur_ad);
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    }
    int sd_rc = siq_sd_detach(st);
    st->cur_dg = SIQ_M_STOCK;
    st->cur_ad = cur_ad;
    st->last_err = (uint32_t)werr;
    siq_log("siq_off", st->last_max_w2, (uint32_t)st->last_ev10, 0u, cur_ad, (uint32_t)sd_rc, (uint32_t)werr);
    return (werr || sd_rc) ? -1 : 0;
}
