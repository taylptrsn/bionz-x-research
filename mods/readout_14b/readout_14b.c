/* Readout14b (SMOD v2 + SMNU, no RLC1) -- ILCE-7C FW 2.03
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 * Controls the IMX410 ADnum (1H1H vs 1H2H) field consumed by
 * C_ImagerCtrl_IMX410::SetRead at a single 2-byte Thumb-2 site on
 * physical page 0x037b1000 (PA = VA - 0x60000000):
 *
 *   SetRead VA 0x637b1e4e (PA 0x037b1e4e):
 *     stock : b2 7a        (ldrb r2, [r6, #0xa] -> ADnum into [r4+0x17] bits [7:5])
 *     ctx   : pre  c3 03   (last halfword of bfi r3, r2, #3, #1 at 0x637b1e4a)
 *             post f3 6f   (first halfword of bfc r3, #4, #1 at 0x637b1e50)
 *     1H2H  : 02 22        (movs r2, #2  -- force ADnum=2, 14-bit 1H2H readout)
 *     1H1H  : 01 22        (movs r2, #1  -- force ADnum=1, 12-bit 1H1H readout)
 *
 * Does NOT overlap DualGain.mod sites (0x2b6, 0xd60, 0xe46).
 *
 * SMNU submenu (1 item, live-reconfigurable):
 *   0. Readout Mode: Force 1H2H (14b) | Auto (Stock) | Force 1H1H (12b)
 *
 * Diagnostics log: /tmp_bt/mods/readout_14b.log
 */
#include <stdint.h>

#define R14_PAGE_PA     0x037b1000u
#define R14_OFF         0xe4eu      /* PA 0x037b1e4e */

#define R14_STOCK       0x7ab2u     /* b2 7a: ldrb r2, [r6, #0xa] */
#define R14_PRE_CTX     0x03c3u     /* c3 03 */
#define R14_POST_CTX    0xf36fu     /* 6f f3 */
#define R14_FORCE_1H2H  0x2202u     /* 02 22: movs r2, #2 */
#define R14_FORCE_1H1H  0x2201u     /* 01 22: movs r2, #1 */

#define R14_CFG_1H2H    0u
#define R14_CFG_STOCK   1u
#define R14_CFG_1H1H    2u

#define R14_SYS_WRITE   4
#define R14_SYS_OPEN    5
#define R14_SYS_CLOSE   6
#define R14_SYS_MUNMAP  91
#define R14_SYS_MMAP2   192

#define R14_O_RDWR_SYNC (02 | 04010000)
#define R14_O_LOG       (1 | 0x40 | 0x400)
#define R14_PROT_RW     (1 | 2)
#define R14_MAP_SHARED  1

#define R14_LOG_PATH    "/tmp_bt/mods/readout_14b.log"
#define R14_DEVMEM_PATH "/dev/mem"

struct r14_state {
    uint8_t  cfg_mode;      /* +0x00: 0=1H2H, 1=Stock, 2=1H1H */
    uint8_t  pad[3];
    uint32_t enabled;       /* +0x04 */
    uint32_t cur_hw;        /* +0x08 */
    uint32_t last_err;      /* +0x0c */
};

_Static_assert(sizeof(struct r14_state) == 16u, "state size must match --bss 16");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define R14_ST ((volatile struct r14_state *)__smod_bss)

static inline long r14_sc3(long nr, long a, long b, long c) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static inline long r14_sc6(long nr, long a, long b, long c, long d, long e, long f) {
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

static inline void r14_cacheflush(uint32_t start, uint32_t end) {
    register uint32_t r0 __asm__("r0") = start;
    register uint32_t r1 __asm__("r1") = end;
    register uint32_t r2 __asm__("r2") = 0;
    register uint32_t r7 __asm__("r7") = 0x0f0002u;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
}

static char *put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *put_hex4(char *p, uint32_t v) {
    static const char hx[] = "0123456789abcdef";
    for (int i = 12; i >= 0; i -= 4) *p++ = hx[(v >> i) & 0xfu];
    return p;
}

static char *put_hex8(char *p, uint32_t v) {
    p = put_hex4(p, v >> 16);
    return put_hex4(p, v);
}

static void r14_log(const char *tag, uint32_t cfg, uint32_t hw, uint32_t err) {
    char buf[64];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " c=");
    p = put_hex4(p, cfg);
    p = put_str(p, " hw=");
    p = put_hex4(p, hw);
    p = put_str(p, " err=");
    p = put_hex8(p, err);
    *p++ = '\n';
    long fd = r14_sc3(R14_SYS_OPEN, (long)R14_LOG_PATH, R14_O_LOG, 0644);
    if (fd >= 0) {
        (void)r14_sc3(R14_SYS_WRITE, fd, (long)buf, (long)(p - buf));
        (void)r14_sc3(R14_SYS_CLOSE, fd, 0, 0);
    }
}

static int r14_apply(const char *tag, uint32_t cfg) {
    uint16_t want = (cfg == R14_CFG_1H2H) ? R14_FORCE_1H2H
                  : (cfg == R14_CFG_1H1H) ? R14_FORCE_1H1H
                  : R14_STOCK;

    long fd = r14_sc3(R14_SYS_OPEN, (long)R14_DEVMEM_PATH, R14_O_RDWR_SYNC, 0);
    if (fd < 0) {
        R14_ST->last_err = (uint32_t)fd;
        r14_log(tag, cfg, 0u, (uint32_t)fd);
        return (int)fd;
    }
    long map = r14_sc6(R14_SYS_MMAP2, 0, 4096, R14_PROT_RW, R14_MAP_SHARED, fd, (long)(R14_PAGE_PA >> 12));
    if ((unsigned long)map >= (unsigned long)(-4096)) {
        (void)r14_sc3(R14_SYS_CLOSE, fd, 0, 0);
        R14_ST->last_err = (uint32_t)map;
        r14_log(tag, cfg, 0u, (uint32_t)map);
        return (int)map;
    }

    volatile uint16_t *p = (volatile uint16_t *)((uintptr_t)map + R14_OFF);
    uint16_t pre = p[-1];
    uint16_t cur = p[0];
    uint16_t post = p[1];

    int known = (cur == R14_STOCK || cur == R14_FORCE_1H2H || cur == R14_FORCE_1H1H);
    uint32_t err = 0u;
    if (pre != R14_PRE_CTX || post != R14_POST_CTX || !known) {
        err = 0xbad00001u;
    } else if (cur != want) {
        p[0] = want;
        __asm__ volatile("dsb sy" ::: "memory");
        r14_cacheflush((uint32_t)(uintptr_t)p, (uint32_t)(uintptr_t)(p + 1));
        cur = p[0];
    }

    (void)r14_sc3(R14_SYS_MUNMAP, map, 4096, 0);
    (void)r14_sc3(R14_SYS_CLOSE, fd, 0, 0);
    R14_ST->cur_hw = cur;
    R14_ST->last_err = err;
    r14_log(tag, cfg, cur, err);
    return err ? -22 : 0;
}

__attribute__((visibility("default"))) int r14_on(void) {
    R14_ST->enabled = 1u;
    return r14_apply("r14_on ", R14_ST->cfg_mode);
}

__attribute__((visibility("default"))) int r14_cfg_changed(void) {
    if (!R14_ST->enabled) return 0;
    return r14_apply("r14_cfg", R14_ST->cfg_mode);
}

__attribute__((visibility("default"))) int r14_off(void) {
    R14_ST->enabled = 0u;
    return r14_apply("r14_off", R14_CFG_STOCK);
}
