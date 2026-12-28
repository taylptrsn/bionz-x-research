/* LruBump: SMOD v2 RAM-only libra 8-slot LRU cache bump for ILCE-7C FW 2.03.
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 *   libObj.so + 0x0085ed00 (inside libra::cacheRelease +0x0085ecc6):
 *     stock: 0x2b07 0x0bd9  (cmp r3, #7; bls #0x85ed1c)
 *
 * Phase 0 live walk (E2600029) proved all 4 large image_*.uxc uxd\x07 atlases
 * remain pinned in the active refcounted list (+0x4a8), NOT in the evicted
 * 8-slot LRU (+0x4a0).
 *
 * SMNU submenu (1 item, live-reconfigurable via lb_cfg_changed):
 *   0. LRU Slots: 16 (Default) | 24 | 8 (Stock)
 *
 * Diagnostics log (on ON / CFG / OFF only):
 *   /tmp_bt/mods/lru_bump.log
 */
#include <stdint.h>

#define LB_OFF_LRU_CMP7     0x0085ed00u
#define LB_STOCK_CMP_R3_7   0x2b07u
#define LB_NEXT_BLS_1C      0xd90bu

#define LB_SLOTS_16         0u  /* cmp r3, #15 (0x2b0f) */
#define LB_SLOTS_24         1u  /* cmp r3, #23 (0x2b17) */
#define LB_SLOTS_STOCK      2u  /* cmp r3, #7  (0x2b07) */

#define LB_SYS_READ         3
#define LB_SYS_WRITE        4
#define LB_SYS_OPEN         5
#define LB_SYS_CLOSE        6
#define LB_SYS_MPROTECT     125
#define LB_NR_CACHEFLUSH    0x0f0002
#define LB_O_RDONLY         0
#define LB_O_LOG            (1 | 0x40 | 0x400) /* O_WRONLY | O_CREAT | O_APPEND */
#define LB_PROT_RX          (1 | 4)
#define LB_PROT_RWX         (1 | 2 | 4)

#define LB_LOG_PATH         "/tmp_bt/mods/lru_bump.log"
#define LB_MAPS_PATH        "/proc/self/maps"

struct lru_bump_state {
    uint8_t  cfg_slots;
    uint8_t  pad[3];
    uint32_t enabled;
    uint32_t patched;
    uint32_t libobj_base;
    uint32_t orig_half;
    uint32_t cur_half;
    uint32_t last_err;
    uint32_t reserved;
};

_Static_assert(sizeof(struct lru_bump_state) == 32u, "state size must match --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define LB_STATE ((volatile struct lru_bump_state *)__smod_bss)

static inline int lb_sc3(int nr, int a, int b, int c) {
    register int r7 __asm__("r7") = nr;
    register int r0 __asm__("r0") = a;
    register int r1 __asm__("r1") = b;
    register int r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static char *lb_put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *lb_put_hex8(char *p, uint32_t v) {
    static const char hex[] = "0123456789abcdef";
    for (int i = 7; i >= 0; i--) {
        *p++ = hex[(v >> (i * 4)) & 0xfu];
    }
    return p;
}

static void lb_log_buf(const char *buf, int len) {
    int fd = lb_sc3(LB_SYS_OPEN, (int)(uintptr_t)LB_LOG_PATH, LB_O_LOG, 0644);
    if (fd >= 0) {
        (void)lb_sc3(LB_SYS_WRITE, fd, (int)(uintptr_t)buf, len);
        (void)lb_sc3(LB_SYS_CLOSE, fd, 0, 0);
    }
}

static void lb_log_ev(const char *tag, uint32_t a, uint32_t b, uint32_t c) {
    char buf[96];
    char *p = buf;
    p = lb_put_str(p, tag);
    p = lb_put_str(p, " base=");
    p = lb_put_hex8(p, a);
    p = lb_put_str(p, " hw=");
    p = lb_put_hex8(p, b);
    p = lb_put_str(p, " err=");
    p = lb_put_hex8(p, c);
    *p++ = '\n';
    lb_log_buf(buf, (int)(p - buf));
}

static int lb_hex_val(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int lb_line_has_libobj(const char *line, int len) {
    static const char needle[] = "libObj.so";
    for (int i = 0; i + 9 <= len; i++) {
        int ok = 1;
        for (int j = 0; j < 9; j++) {
            if (line[i + j] != needle[j]) { ok = 0; break; }
        }
        if (ok) return 1;
    }
    return 0;
}

static uint32_t lb_find_libobj_base(void) {
    int fd = lb_sc3(LB_SYS_OPEN, (int)(uintptr_t)LB_MAPS_PATH, LB_O_RDONLY, 0);
    if (fd < 0) return 0u;
    char buf[512];
    char line[256];
    int llen = 0;
    uint32_t found = 0u;
    while (!found) {
        int nr = lb_sc3(LB_SYS_READ, fd, (int)(uintptr_t)buf, (int)sizeof(buf));
        if (nr <= 0) break;
        for (int i = 0; i < nr; i++) {
            char ch = buf[i];
            if (ch == '\n') {
                if (llen > 20 && lb_line_has_libobj(line, llen)) {
                    uint32_t val = 0u;
                    int digits = 0;
                    for (int k = 0; k < llen && k < 8; k++) {
                        int d = lb_hex_val(line[k]);
                        if (d < 0) break;
                        val = (val << 4) | (uint32_t)d;
                        digits++;
                    }
                    if (digits >= 4 && val >= 0x00100000u) {
                        found = val;
                        break;
                    }
                }
                llen = 0;
            } else if (llen < (int)sizeof(line) - 1) {
                line[llen++] = ch;
            }
        }
    }
    (void)lb_sc3(LB_SYS_CLOSE, fd, 0, 0);
    return found;
}

static uint16_t lb_target_half(uint32_t cfg) {
    if (cfg == LB_SLOTS_16) return 0x2b0fu; /* cmp r3, #15 */
    if (cfg == LB_SLOTS_24) return 0x2b17u; /* cmp r3, #23 */
    return (uint16_t)LB_STOCK_CMP_R3_7;     /* cmp r3, #7  */
}

static int lb_write_half(uint32_t addr, uint16_t half) {
    uint32_t page = addr & ~0xfffu;
    if (lb_sc3(LB_SYS_MPROTECT, (int)page, 4096, LB_PROT_RWX) != 0) {
        return 2;
    }
    *(volatile uint16_t *)(uintptr_t)addr = half;
    __asm__ volatile("dsb sy" ::: "memory");
    (void)lb_sc3(LB_NR_CACHEFLUSH, (int)(addr & ~3u), (int)((addr + 4u + 3u) & ~3u), 0);
    __asm__ volatile("isb" ::: "memory");
    (void)lb_sc3(LB_SYS_MPROTECT, (int)page, 4096, LB_PROT_RX);
    return 0;
}

static int lb_apply_cfg(volatile struct lru_bump_state *st, const char *tag) {
    if (!st->libobj_base) {
        st->libobj_base = lb_find_libobj_base();
    }
    if (!st->libobj_base) {
        st->last_err = 1u;
        lb_log_ev(tag, 0u, 0u, 1u);
        return -1;
    }
    uint32_t addr = st->libobj_base + LB_OFF_LRU_CMP7;
    if (!st->patched) {
        uint16_t cur = *(volatile uint16_t *)(uintptr_t)addr;
        uint16_t nxt = *(volatile uint16_t *)(uintptr_t)(addr + 2u);
        if (cur != LB_STOCK_CMP_R3_7 || nxt != LB_NEXT_BLS_1C) {
            st->last_err = 3u;
            lb_log_ev(tag, st->libobj_base, ((uint32_t)nxt << 16) | cur, 3u);
            return -1;
        }
        st->orig_half = cur;
        st->patched = 1u;
    }
    uint16_t want = lb_target_half(st->cfg_slots);
    int err = lb_write_half(addr, want);
    if (err != 0) {
        st->last_err = (uint32_t)err;
        lb_log_ev(tag, st->libobj_base, want, (uint32_t)err);
        return -1;
    }
    st->cur_half = want;
    st->last_err = 0u;
    lb_log_ev(tag, st->libobj_base, ((uint32_t)st->orig_half << 16) | want, 0u);
    return 0;
}

__attribute__((visibility("default")))
int lb_on(void) {
    volatile struct lru_bump_state *st = LB_STATE;
    st->enabled = 1u;
    return lb_apply_cfg(st, "lb_on ");
}

__attribute__((visibility("default")))
int lb_cfg_changed(void) {
    volatile struct lru_bump_state *st = LB_STATE;
    if (st->enabled) {
        return lb_apply_cfg(st, "lb_cfg");
    }
    return 0;
}

__attribute__((visibility("default")))
int lb_off(void) {
    volatile struct lru_bump_state *st = LB_STATE;
    st->enabled = 0u;
    if (st->patched && st->libobj_base) {
        uint32_t addr = st->libobj_base + LB_OFF_LRU_CMP7;
        int err = lb_write_half(addr, (uint16_t)st->orig_half);
        st->cur_half = st->orig_half;
        st->patched = 0u;
        st->last_err = (uint32_t)err;
        lb_log_ev("lb_off", st->libobj_base, st->orig_half, (uint32_t)err);
        return err ? -1 : 0;
    }
    lb_log_ev("lb_off", st->libobj_base, st->orig_half, 0u);
    return 0;
}
