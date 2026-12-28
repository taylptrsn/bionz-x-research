/* DualGain: SMOD v2 IMX410 Dual Conversion Gain (Mconv) control for ILCE-7C FW 2.03.
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 *   av-cam.bin (LIRO base VA 0x635c6000, PA = VA - 0x60000000), single 4 KiB page 0x037b1000:
 *     1. SetReadZ VA 0x637b12b6 (PA 0x037b12b6):
 *        stock: b3 78 84 f8 18 34 (ldrb r3, [r6, #2]; strb.w r3, [r4, #0x418])
 *        HCG:   01 23 (movs r3, #1)   LCG: 00 23 (movs r3, #0)
 *     2. SetRead  VA 0x637b1d60 (PA 0x037b1d60):
 *        stock: b3 79 d4 f8 84 02 (ldrb r3, [r6, #6]; ldr.w r0, [r4, #0x284])
 *        HCG:   01 23 (movs r3, #1)   LCG: 00 23 (movs r3, #0)
 *     3. SetRead  VA 0x637b1e46 (PA 0x037b1e46):
 *        stock: b2 79 00 23 62 f3 (ldrb r2, [r6, #6]; movs r3, #0; bfi ...)
 *        HCG:   01 22 (movs r2, #1)   LCG: 00 22 (movs r2, #0)
 *
 * Downstream IMX410 sensor registers driven by these 3 sites (E2600034, E2600036):
 *   0x05E1 (bits 0/1), 0x05A6/0x05F7 (0x2a HCG vs 0x29 LCG), 0x05A8/0x05F8,
 *   0x041F (0x1d/0x0e, 0x23/0x1b), 0x05E2 (OR 0x01/0x02), and [r4+0x17] bit 3.
 *
 * SMNU submenu (1 item, live-reconfigurable via dg_cfg_changed):
 *   0. Gain Mode: Auto (Stock) | Force HCG | Force LCG
 *
 * Diagnostics log (on ON / CFG / OFF only):
 *   /tmp_bt/mods/dual_gain.log
 */
#include <stdint.h>

#define DG_PAGE_PA          0x037b1000u

#define DG_OFF_SITE1        0x2b6u  /* SetReadZ Mconv: PA 0x037b12b6 */
#define DG_OFF_SITE2        0xd60u  /* SetRead  Mconv: PA 0x037b1d60 */
#define DG_OFF_SITE3        0xe46u  /* SetRead  bit-3: PA 0x037b1e46 */

#define DG_S1_STOCK         0x78b3u /* ldrb r3, [r6, #2] */
#define DG_S1_CTX1          0xf884u
#define DG_S1_CTX2          0x3418u
#define DG_S1_HCG           0x2301u /* movs r3, #1 */
#define DG_S1_LCG           0x2300u /* movs r3, #0 */

#define DG_S2_STOCK         0x79b3u /* ldrb r3, [r6, #6] */
#define DG_S2_CTX1          0xf8d4u
#define DG_S2_CTX2          0x0284u
#define DG_S2_HCG           0x2301u /* movs r3, #1 */
#define DG_S2_LCG           0x2300u /* movs r3, #0 */

#define DG_S3_STOCK         0x79b2u /* ldrb r2, [r6, #6] */
#define DG_S3_CTX1          0x2300u
#define DG_S3_CTX2          0xf362u
#define DG_S3_HCG           0x2201u /* movs r2, #1 */
#define DG_S3_LCG           0x2200u /* movs r2, #0 */

#define DG_MODE_AUTO        0u
#define DG_MODE_HCG         1u
#define DG_MODE_LCG         2u

#define DG_SYS_WRITE        4
#define DG_SYS_OPEN         5
#define DG_SYS_CLOSE        6
#define DG_SYS_MUNMAP       91
#define DG_SYS_MMAP2        192
#define DG_O_RDWR_SYNC      (02 | 04010000) /* O_RDWR | O_SYNC */
#define DG_O_LOG            (1 | 0x40 | 0x400) /* O_WRONLY | O_CREAT | O_APPEND */
#define DG_PROT_RW          (1 | 2)
#define DG_MAP_SHARED       1

#define DG_LOG_PATH         "/tmp_bt/mods/dual_gain.log"
#define DG_DEVMEM_PATH      "/dev/mem"

struct dual_gain_state {
    uint8_t  cfg_mode;
    uint8_t  pad[3];
    uint32_t enabled;
    uint32_t patched;
    uint32_t cur_mode;
    uint32_t last_err;
    uint32_t s1_cur;
    uint32_t s2_cur;
    uint32_t s3_cur;
};

_Static_assert(sizeof(struct dual_gain_state) == 32u, "state size must match --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define DG_STATE ((volatile struct dual_gain_state *)__smod_bss)

static inline long dg_sc3(long nr, long a, long b, long c) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static inline long dg_sc6(long nr, long a, long b, long c, long d, long e, long f) {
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

static char *dg_put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *dg_put_hex8(char *p, uint32_t v) {
    static const char hex[] = "0123456789abcdef";
    for (int i = 7; i >= 0; i--) {
        *p++ = hex[(v >> (i * 4)) & 0xfu];
    }
    return p;
}

static void dg_log_ev(const char *tag, uint32_t mode, uint32_t s12, uint32_t err) {
    char buf[96];
    char *p = buf;
    p = dg_put_str(p, tag);
    p = dg_put_str(p, " mode=");
    p = dg_put_hex8(p, mode);
    p = dg_put_str(p, " s12=");
    p = dg_put_hex8(p, s12);
    p = dg_put_str(p, " err=");
    p = dg_put_hex8(p, err);
    *p++ = '\n';
    long fd = dg_sc3(DG_SYS_OPEN, (long)(uintptr_t)DG_LOG_PATH, DG_O_LOG, 0644);
    if (fd >= 0) {
        (void)dg_sc3(DG_SYS_WRITE, fd, (long)(uintptr_t)buf, (long)(p - buf));
        (void)dg_sc3(DG_SYS_CLOSE, fd, 0, 0);
    }
}

static int dg_site_valid(uint16_t h0, uint16_t h1, uint16_t h2,
                         uint16_t stock, uint16_t hcg, uint16_t lcg,
                         uint16_t ctx1, uint16_t ctx2) {
    if (h1 != ctx1 || h2 != ctx2) return 0;
    return (h0 == stock || h0 == hcg || h0 == lcg);
}

static int dg_apply_mode(volatile struct dual_gain_state *st, uint32_t mode, const char *tag) {
    long fd = dg_sc3(DG_SYS_OPEN, (long)(uintptr_t)DG_DEVMEM_PATH, DG_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->last_err = 1u;
        dg_log_ev(tag, mode, 0u, 1u);
        return -1;
    }
    long mapped = dg_sc6(DG_SYS_MMAP2, 0, 4096, DG_PROT_RW, DG_MAP_SHARED, fd, (long)(DG_PAGE_PA >> 12));
    if (mapped < 0 && mapped >= -4095) {
        (void)dg_sc3(DG_SYS_CLOSE, fd, 0, 0);
        st->last_err = 2u;
        dg_log_ev(tag, mode, 0u, 2u);
        return -1;
    }
    volatile uint8_t *page = (volatile uint8_t *)(uintptr_t)mapped;
    volatile uint16_t *p1 = (volatile uint16_t *)(page + DG_OFF_SITE1);
    volatile uint16_t *p2 = (volatile uint16_t *)(page + DG_OFF_SITE2);
    volatile uint16_t *p3 = (volatile uint16_t *)(page + DG_OFF_SITE3);

    int ok = dg_site_valid(p1[0], p1[1], p1[2], DG_S1_STOCK, DG_S1_HCG, DG_S1_LCG, DG_S1_CTX1, DG_S1_CTX2) &&
             dg_site_valid(p2[0], p2[1], p2[2], DG_S2_STOCK, DG_S2_HCG, DG_S2_LCG, DG_S2_CTX1, DG_S2_CTX2) &&
             dg_site_valid(p3[0], p3[1], p3[2], DG_S3_STOCK, DG_S3_HCG, DG_S3_LCG, DG_S3_CTX1, DG_S3_CTX2);

    if (!ok) {
        uint32_t s12 = ((uint32_t)p1[0] << 16) | (uint32_t)p2[0];
        (void)dg_sc3(DG_SYS_MUNMAP, mapped, 4096, 0);
        (void)dg_sc3(DG_SYS_CLOSE, fd, 0, 0);
        st->last_err = 3u;
        dg_log_ev(tag, mode, s12, 3u);
        return -1;
    }

    uint16_t w1 = DG_S1_STOCK, w2 = DG_S2_STOCK, w3 = DG_S3_STOCK;
    if (mode == DG_MODE_HCG) {
        w1 = DG_S1_HCG; w2 = DG_S2_HCG; w3 = DG_S3_HCG;
    } else if (mode == DG_MODE_LCG) {
        w1 = DG_S1_LCG; w2 = DG_S2_LCG; w3 = DG_S3_LCG;
    }

    p1[0] = w1;
    p2[0] = w2;
    p3[0] = w3;
    __asm__ volatile("dsb sy" ::: "memory");

    uint32_t rb1 = p1[0];
    uint32_t rb2 = p2[0];
    uint32_t rb3 = p3[0];
    (void)dg_sc3(DG_SYS_MUNMAP, mapped, 4096, 0);
    (void)dg_sc3(DG_SYS_CLOSE, fd, 0, 0);

    st->s1_cur = rb1;
    st->s2_cur = rb2;
    st->s3_cur = rb3;
    st->cur_mode = mode;
    st->patched = (mode == DG_MODE_AUTO) ? 0u : 1u;
    uint32_t err = (rb1 == w1 && rb2 == w2 && rb3 == w3) ? 0u : 4u;
    st->last_err = err;
    dg_log_ev(tag, mode, (rb1 << 16) | rb2, err);
    return err ? -1 : 0;
}

__attribute__((visibility("default")))
int dg_on(void) {
    volatile struct dual_gain_state *st = DG_STATE;
    st->enabled = 1u;
    return dg_apply_mode(st, st->cfg_mode, "dg_on ");
}

__attribute__((visibility("default")))
int dg_cfg_changed(void) {
    volatile struct dual_gain_state *st = DG_STATE;
    if (st->enabled) {
        return dg_apply_mode(st, st->cfg_mode, "dg_cfg");
    }
    return 0;
}

__attribute__((visibility("default")))
int dg_off(void) {
    volatile struct dual_gain_state *st = DG_STATE;
    st->enabled = 0u;
    return dg_apply_mode(st, DG_MODE_AUTO, "dg_off");
}
