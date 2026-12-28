/* AutoIQ: SMOD v2 linear-OPD ETTR headroom + Smart OPD-gated DualGain (ILCE-7C FW 2.03).
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 *   1. Linear 9x11 AE OPD ring (physically verified E2600040):
 *        active slot idx : PA 0x0447cb38 (page 0x0447c000, 0 or 1)
 *        buffer 0 / 1    : PA 0x04494e04 / 0x04495668 (pages 0x04494000..0x04495fff, 8 KiB)
 *        row stride 0x84 (11 cells x 12 B; +8 = linear uint32_t w2 sum)
 *   2. IMX410 Mconv Dual Conversion Gain (physically verified E2600037):
 *        single 4 KiB page PA 0x037b1000:
 *          SetReadZ PA 0x037b12b6: b3 78 (ctx 84 f8 18 34) -> 01 23 (HCG) / 00 23 (LCG)
 *          SetRead  PA 0x037b1d60: b3 79 (ctx d4 f8 84 02) -> 01 23 (HCG) / 00 23 (LCG)
 *          SetRead  PA 0x037b1e46: b2 79 (ctx 00 23 62 f3) -> 01 22 (HCG) / 00 22 (LCG)
 *
 * SMNU submenu (2 items, live-reconfigurable via aiq_cfg_changed):
 *   0. DualGain: Auto (OPD) | Stock | Force HCG | Force LCG
 *   1. ETTR Margin: -0.5 EV | -1.0 EV | 0.0 EV
 *
 * Diagnostics log (on ON / CFG / OFF only):
 *   /tmp_bt/mods/auto_iq.log
 */
#include <stdint.h>

#define AIQ_IDX_PAGE_PA     0x0447c000u
#define AIQ_IDX_OFF         0xb38u      /* PA 0x0447cb38 */

#define AIQ_BUF_PAGE_PA     0x04494000u
#define AIQ_BUF_MAP_LEN     8192u       /* covers 0x04494e04..0x04495eef */
#define AIQ_BUF0_OFF        0x0e04u
#define AIQ_BUF1_OFF        0x1668u
#define AIQ_OPD_ROWS        9u
#define AIQ_OPD_COLS        11u
#define AIQ_ROW_STRIDE      0x84u
#define AIQ_CELL_STRIDE     12u
#define AIQ_CELL_W2_OFF     8u

#define AIQ_HCG_MAX_W2      16384u      /* >= 2.0 EV headroom -> Force HCG */
#define AIQ_LCG_MIN_W2      32768u      /* <  1.0 EV headroom -> Force LCG */

#define AIQ_CEIL_M05_EV     46341u      /* 65535 * 2^(-0.5) */
#define AIQ_CEIL_M10_EV     32768u      /* 65535 * 2^(-1.0) */
#define AIQ_CEIL_00_EV      65535u

#define AIQ_DG_PAGE_PA      0x037b1000u
#define AIQ_OFF_S1          0x2b6u
#define AIQ_OFF_S2          0xd60u
#define AIQ_OFF_S3          0xe46u

#define AIQ_S1_STOCK        0x78b3u
#define AIQ_S1_CTX1         0xf884u
#define AIQ_S1_CTX2         0x3418u
#define AIQ_S1_HCG          0x2301u
#define AIQ_S1_LCG          0x2300u

#define AIQ_S2_STOCK        0x79b3u
#define AIQ_S2_CTX1         0xf8d4u
#define AIQ_S2_CTX2         0x0284u
#define AIQ_S2_HCG          0x2301u
#define AIQ_S2_LCG          0x2300u

#define AIQ_S3_STOCK        0x79b2u
#define AIQ_S3_CTX1         0x2300u
#define AIQ_S3_CTX2         0xf362u
#define AIQ_S3_HCG          0x2201u
#define AIQ_S3_LCG          0x2200u

#define AIQ_CFG_DG_AUTO     0u
#define AIQ_CFG_DG_STOCK    1u
#define AIQ_CFG_DG_HCG      2u
#define AIQ_CFG_DG_LCG      3u

#define AIQ_M_STOCK         0u
#define AIQ_M_HCG           1u
#define AIQ_M_LCG           2u

#define AIQ_SYS_WRITE       4
#define AIQ_SYS_OPEN        5
#define AIQ_SYS_CLOSE       6
#define AIQ_SYS_MUNMAP      91
#define AIQ_SYS_MMAP2       192
#define AIQ_O_RDONLY_SYNC   (0 | 04010000)
#define AIQ_O_RDWR_SYNC     (02 | 04010000)
#define AIQ_O_LOG           (1 | 0x40 | 0x400)
#define AIQ_PROT_R          1
#define AIQ_PROT_RW         (1 | 2)
#define AIQ_MAP_SHARED      1

#define AIQ_LOG_PATH        "/tmp_bt/mods/auto_iq.log"
#define AIQ_DEVMEM_PATH     "/dev/mem"

struct auto_iq_state {
    uint8_t  cfg_dg;        /* +0x00: SMNU item 0 */
    uint8_t  cfg_margin;    /* +0x01: SMNU item 1 */
    uint8_t  pad[2];
    uint32_t enabled;       /* +0x04 */
    uint32_t cur_dg;        /* +0x08: 0=stock, 1=HCG, 2=LCG */
    uint32_t last_idx;      /* +0x0c */
    uint32_t last_max_w2;   /* +0x10 */
    uint32_t last_sec_w2;   /* +0x14 */
    int32_t  last_ev10;     /* +0x18: signed EV * 10 headroom */
    uint32_t last_err;      /* +0x1c */
};

_Static_assert(sizeof(struct auto_iq_state) == 32u, "state size must match --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define AIQ_STATE ((volatile struct auto_iq_state *)__smod_bss)

static inline long aiq_sc3(long nr, long a, long b, long c) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static inline long aiq_sc6(long nr, long a, long b, long c, long d, long e, long f) {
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

static char *aiq_put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *aiq_put_hex8(char *p, uint32_t v) {
    static const char hex[] = "0123456789abcdef";
    for (int i = 7; i >= 0; i--) {
        *p++ = hex[(v >> (i * 4)) & 0xfu];
    }
    return p;
}

static void aiq_log(const char *tag, uint32_t max_w2, uint32_t ev10, uint32_t dg, uint32_t err) {
    char buf[128];
    char *p = buf;
    p = aiq_put_str(p, tag);
    p = aiq_put_str(p, " max=");
    p = aiq_put_hex8(p, max_w2);
    p = aiq_put_str(p, " ev10=");
    p = aiq_put_hex8(p, ev10);
    p = aiq_put_str(p, " dg=");
    p = aiq_put_hex8(p, dg);
    p = aiq_put_str(p, " err=");
    p = aiq_put_hex8(p, err);
    *p++ = '\n';
    long fd = aiq_sc3(AIQ_SYS_OPEN, (long)(uintptr_t)AIQ_LOG_PATH, AIQ_O_LOG, 0644);
    if (fd >= 0) {
        (void)aiq_sc3(AIQ_SYS_WRITE, fd, (long)(uintptr_t)buf, (long)(p - buf));
        (void)aiq_sc3(AIQ_SYS_CLOSE, fd, 0, 0);
    }
}

/* Division-free integer log2(ceil / val) in tenths of an EV (clamped to [-50, +50]).
 * Uses v + ((v * 424) >> 10) = 1.4140625 * v (~sqrt(2), error < 0.0002 EV). */
static int32_t aiq_headroom_ev10(uint32_t ceil_w2, uint32_t val_w2) {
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

static uint32_t aiq_margin_ceil(uint8_t cfg_margin) {
    if (cfg_margin == 1u) return AIQ_CEIL_M10_EV;
    if (cfg_margin == 2u) return AIQ_CEIL_00_EV;
    return AIQ_CEIL_M05_EV;
}

static int aiq_read_opd(long fd, uint32_t *out_idx, uint32_t *out_max, uint32_t *out_sec) {
    long m_idx = aiq_sc6(AIQ_SYS_MMAP2, 0, 4096, AIQ_PROT_R, AIQ_MAP_SHARED, fd, (long)(AIQ_IDX_PAGE_PA >> 12));
    if (m_idx < 0 && m_idx >= -4095) return 1;
    long m_buf = aiq_sc6(AIQ_SYS_MMAP2, 0, AIQ_BUF_MAP_LEN, AIQ_PROT_R, AIQ_MAP_SHARED, fd, (long)(AIQ_BUF_PAGE_PA >> 12));
    if (m_buf < 0 && m_buf >= -4095) {
        (void)aiq_sc3(AIQ_SYS_MUNMAP, m_idx, 4096, 0);
        return 2;
    }
    volatile uint32_t *idx_p = (volatile uint32_t *)((volatile uint8_t *)(uintptr_t)m_idx + AIQ_IDX_OFF);
    uint32_t idx = 0u, max_w2 = 0u, sec_w2 = 0u;
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        idx = *idx_p & 1u;
        volatile uint8_t *base = (volatile uint8_t *)(uintptr_t)m_buf + (idx ? AIQ_BUF1_OFF : AIQ_BUF0_OFF);
        max_w2 = 0u;
        sec_w2 = 0u;
        for (uint32_t r = 0u; r < AIQ_OPD_ROWS; r++) {
            volatile uint8_t *row = base + r * AIQ_ROW_STRIDE;
            for (uint32_t c = 0u; c < AIQ_OPD_COLS; c++) {
                uint32_t w2 = *(volatile uint32_t *)(row + c * AIQ_CELL_STRIDE + AIQ_CELL_W2_OFF);
                if (w2 > max_w2) {
                    sec_w2 = max_w2;
                    max_w2 = w2;
                } else if (w2 > sec_w2) {
                    sec_w2 = w2;
                }
            }
        }
        if ((*idx_p & 1u) == idx) break;
    }
    (void)aiq_sc3(AIQ_SYS_MUNMAP, m_buf, AIQ_BUF_MAP_LEN, 0);
    (void)aiq_sc3(AIQ_SYS_MUNMAP, m_idx, 4096, 0);
    *out_idx = idx;
    *out_max = max_w2;
    *out_sec = sec_w2;
    return 0;
}

static int aiq_site_ok(uint16_t h0, uint16_t h1, uint16_t h2,
                       uint16_t stock, uint16_t hcg, uint16_t lcg,
                       uint16_t ctx1, uint16_t ctx2) {
    if (h1 != ctx1 || h2 != ctx2) return 0;
    return (h0 == stock || h0 == hcg || h0 == lcg);
}

static int aiq_write_dg(long fd, uint32_t mode) {
    long m = aiq_sc6(AIQ_SYS_MMAP2, 0, 4096, AIQ_PROT_RW, AIQ_MAP_SHARED, fd, (long)(AIQ_DG_PAGE_PA >> 12));
    if (m < 0 && m >= -4095) return 3;
    volatile uint8_t *page = (volatile uint8_t *)(uintptr_t)m;
    volatile uint16_t *p1 = (volatile uint16_t *)(page + AIQ_OFF_S1);
    volatile uint16_t *p2 = (volatile uint16_t *)(page + AIQ_OFF_S2);
    volatile uint16_t *p3 = (volatile uint16_t *)(page + AIQ_OFF_S3);

    int ok = aiq_site_ok(p1[0], p1[1], p1[2], AIQ_S1_STOCK, AIQ_S1_HCG, AIQ_S1_LCG, AIQ_S1_CTX1, AIQ_S1_CTX2) &&
             aiq_site_ok(p2[0], p2[1], p2[2], AIQ_S2_STOCK, AIQ_S2_HCG, AIQ_S2_LCG, AIQ_S2_CTX1, AIQ_S2_CTX2) &&
             aiq_site_ok(p3[0], p3[1], p3[2], AIQ_S3_STOCK, AIQ_S3_HCG, AIQ_S3_LCG, AIQ_S3_CTX1, AIQ_S3_CTX2);
    if (!ok) {
        (void)aiq_sc3(AIQ_SYS_MUNMAP, m, 4096, 0);
        return 4;
    }

    uint16_t w1 = AIQ_S1_STOCK, w2 = AIQ_S2_STOCK, w3 = AIQ_S3_STOCK;
    if (mode == AIQ_M_HCG) {
        w1 = AIQ_S1_HCG; w2 = AIQ_S2_HCG; w3 = AIQ_S3_HCG;
    } else if (mode == AIQ_M_LCG) {
        w1 = AIQ_S1_LCG; w2 = AIQ_S2_LCG; w3 = AIQ_S3_LCG;
    }
    p1[0] = w1;
    p2[0] = w2;
    p3[0] = w3;
    __asm__ volatile("dsb sy" ::: "memory");
    int bad = (p1[0] != w1 || p2[0] != w2 || p3[0] != w3) ? 5 : 0;
    (void)aiq_sc3(AIQ_SYS_MUNMAP, m, 4096, 0);
    return bad;
}

static uint32_t aiq_choose_dg(uint8_t cfg_dg, uint32_t cur_dg, uint32_t max_w2) {
    if (cfg_dg == AIQ_CFG_DG_HCG) return AIQ_M_HCG;
    if (cfg_dg == AIQ_CFG_DG_LCG) return AIQ_M_LCG;
    if (cfg_dg == AIQ_CFG_DG_STOCK) return AIQ_M_STOCK;
    /* Smart OPD-gated Auto with hysteresis */
    if (max_w2 < AIQ_HCG_MAX_W2) return AIQ_M_HCG;
    if (max_w2 > AIQ_LCG_MIN_W2) return AIQ_M_LCG;
    return cur_dg;
}

static int aiq_evaluate(volatile struct auto_iq_state *st, const char *tag) {
    long fd = aiq_sc3(AIQ_SYS_OPEN, (long)(uintptr_t)AIQ_DEVMEM_PATH, AIQ_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->last_err = 10u;
        aiq_log(tag, 0u, 0u, st->cur_dg, 10u);
        return -1;
    }
    uint32_t idx = 0u, max_w2 = 0u, sec_w2 = 0u;
    int rerr = aiq_read_opd(fd, &idx, &max_w2, &sec_w2);
    if (rerr != 0) {
        (void)aiq_sc3(AIQ_SYS_CLOSE, fd, 0, 0);
        st->last_err = (uint32_t)rerr;
        aiq_log(tag, 0u, 0u, st->cur_dg, (uint32_t)rerr);
        return -1;
    }
    uint32_t ceil_w2 = aiq_margin_ceil(st->cfg_margin);
    int32_t ev10 = aiq_headroom_ev10(ceil_w2, max_w2);
    uint32_t want_dg = aiq_choose_dg(st->cfg_dg, st->cur_dg, max_w2);
    int werr = aiq_write_dg(fd, want_dg);
    (void)aiq_sc3(AIQ_SYS_CLOSE, fd, 0, 0);

    st->last_idx = idx;
    st->last_max_w2 = max_w2;
    st->last_sec_w2 = sec_w2;
    st->last_ev10 = ev10;
    if (werr == 0) st->cur_dg = want_dg;
    st->last_err = (uint32_t)werr;
    aiq_log(tag, max_w2, (uint32_t)ev10, want_dg, (uint32_t)werr);
    return werr ? -1 : 0;
}

__attribute__((visibility("default")))
int aiq_on(void) {
    volatile struct auto_iq_state *st = AIQ_STATE;
    st->enabled = 1u;
    return aiq_evaluate(st, "aiq_on ");
}

__attribute__((visibility("default")))
int aiq_cfg_changed(void) {
    volatile struct auto_iq_state *st = AIQ_STATE;
    if (st->enabled) {
        return aiq_evaluate(st, "aiq_cfg");
    }
    return 0;
}

__attribute__((visibility("default")))
int aiq_off(void) {
    volatile struct auto_iq_state *st = AIQ_STATE;
    st->enabled = 0u;
    long fd = aiq_sc3(AIQ_SYS_OPEN, (long)(uintptr_t)AIQ_DEVMEM_PATH, AIQ_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->last_err = 10u;
        aiq_log("aiq_off", st->last_max_w2, (uint32_t)st->last_ev10, 0u, 10u);
        return -1;
    }
    int err = aiq_write_dg(fd, AIQ_M_STOCK);
    (void)aiq_sc3(AIQ_SYS_CLOSE, fd, 0, 0);
    st->cur_dg = AIQ_M_STOCK;
    st->last_err = (uint32_t)err;
    aiq_log("aiq_off", st->last_max_w2, (uint32_t)st->last_ev10, 0u, (uint32_t)err);
    return err ? -1 : 0;
}
