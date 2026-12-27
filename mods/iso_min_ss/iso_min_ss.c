/* ISO AUTO Min. SS (SMOD v2 + 1-row SMNU) -- Sony ZV-E10 FW 2.02/2.03 & ILCE-7C FW 2.03
 * Author / contributor: taylptrsn
 *
 * Runtime ORIL header dispatch:
 *   - ZV-E10 2.02/2.03 (0x64560700 / 0x000D7A20):
 *       AE struct @ PA 0x0448E734 (mode u32, denom u32, numer u16)
 *   - ILCE-7C 2.03 (0x64588400 / 0x000CA5C4):
 *       AE struct @ PA 0x044B393C (mode u32, denom u32, numer u16)
 *       LiroSeq   @ PA 0x044B6450 (mode u32, denom u32, numer u16)
 *
 * Log: /tmp_bt/mods/iso_min_ss.log (capped at 8 KiB)
 * Verification: ILCE-7C FW 2.03 offline / Unicorn-verified only (physical test pending).
 */
#include <stdint.h>

#define AVCAM_PHYS_BASE     0x035C6000u
#define ORIL_MAGIC_0        0xEA00000Au
#define ORIL_MAGIC_1        0x4C49524Fu /* "ORIL" */
#define ORIL_VERSION        0x00000004u

#define ORIL_ZVE10_VA       0x64560700u
#define ORIL_ZVE10_SZ       0x000D7A20u
#define ZVE10_AE_MODE_PA    0x0448E734u

#define ORIL_A7C203_VA      0x64588400u
#define ORIL_A7C203_SZ      0x000CA5C4u
#define A7C203_AE_MODE_PA   0x044B393Cu
#define A7C203_LIRO_MODE_PA 0x044B6450u

#define MINSS_LOG_MAX       8192
#define ST_MAGIC            0x53534D49u /* "IMSS" */

struct st {
    uint32_t magic;        /* +0x00 */
    uint8_t  cfg[4];       /* +0x04: SMNU config (cfg[0] selects denominator index) */
    uint32_t active;       /* +0x08 */
    uint32_t saved_valid;  /* +0x0C */
    uint32_t saved_mode;   /* +0x10 */
    uint32_t saved_denom;  /* +0x14 */
    uint16_t saved_numer;  /* +0x18 */
    uint16_t pad;          /* +0x1A */
    uint32_t saved2_valid; /* +0x1C */
    uint32_t saved2_mode;  /* +0x20 */
    uint32_t saved2_denom; /* +0x24 */
    uint16_t saved2_numer; /* +0x28 */
    uint16_t pad2;         /* +0x2A */
};

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define ST ((struct st *)__smod_bss)

static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

struct lb {
    char buf[160];
    uint32_t n;
};

static void lb_ch(struct lb *l, char c) {
    if (l->n < sizeof(l->buf)) l->buf[l->n++] = c;
}

static void lb_str(struct lb *l, const char *s) {
    while (*s) lb_ch(l, *s++);
}

static void lb_hex(struct lb *l, uint32_t v) {
    for (int i = 28; i >= 0; i -= 4) {
        uint32_t d = (v >> i) & 0xfu;
        lb_ch(l, (char)(d < 10u ? ('0' + d) : ('a' + d - 10u)));
    }
}

static void lb_flush(struct lb *l) {
    char p[32];
    const char *src = "/tmp_bt/mods/iso_min_ss.log";
    uint32_t i = 0;
    while (src[i]) { p[i] = src[i]; i++; }
    p[i] = '\0';
    long fd = sc3(5 /* open */, (long)p, 0x441 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        if (sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */) >= MINSS_LOG_MAX) {
            static const char note[] = "[log] truncated at 8 KiB\n";
            sc3(6 /* close */, fd, 0, 0);
            fd = sc3(5 /* open */, (long)p, 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
            if (fd >= 0) sc3(4 /* write */, fd, (long)note, (long)sizeof(note) - 1);
        }
        if (fd >= 0) {
            sc3(4 /* write */, fd, (long)l->buf, (long)l->n);
            sc3(6 /* close */, fd, 0, 0);
        }
    }
}

static volatile uint8_t *map_page(long fd, uint32_t pa, int prot) {
    long r = sc6(192 /* mmap2 */, 0, 4096, prot, 1 /* MAP_SHARED */, fd, (long)(pa >> 12));
    if (r < 0 && r >= -4095) return (volatile uint8_t *)0;
    return (volatile uint8_t *)r;
}

static uint32_t selected_denom(uint8_t idx) {
    switch (idx) {
    case 1u:  return 500u;
    case 2u:  return 1000u;
    case 3u:  return 8000u;
    case 4u:  return 16000u;
    case 5u:  return 25600u;
    default:  return 250u;
    }
}

static void write_one(long fd, uint32_t pa, int enable, uint32_t denom,
                      uint32_t *sv_valid, uint32_t *sv_mode, uint32_t *sv_denom, uint16_t *sv_numer,
                      uint32_t *out_mode, uint32_t *out_denom) {
    volatile uint8_t *pg = map_page(fd, pa, 3 /* PROT_READ|PROT_WRITE */);
    if (!pg) return;
    volatile uint32_t *p_mode  = (volatile uint32_t *)(pg + (pa & 0xfffu));
    volatile uint32_t *p_denom = (volatile uint32_t *)(pg + ((pa + 4u) & 0xfffu));
    volatile uint32_t *p_numer = (volatile uint32_t *)(pg + ((pa + 8u) & 0xfffu));

    if (!*sv_valid) {
        *sv_mode  = *p_mode;
        *sv_denom = *p_denom;
        *sv_numer = (uint16_t)(*p_numer & 0xffffu);
        *sv_valid = 1u;
    }

    if (enable) {
        *p_mode  = 0u; /* 0 = Manual exact numer/denom */
        *p_denom = denom;
        *p_numer = (*p_numer & 0xffff0000u) | 1u;
    } else if (*sv_valid) {
        *p_mode  = *sv_mode;
        *p_denom = *sv_denom;
        *p_numer = (*p_numer & 0xffff0000u) | (uint32_t)(*sv_numer);
    }
    __asm__ volatile("dsb sy" ::: "memory");
    if (out_mode)  *out_mode  = *p_mode;
    if (out_denom) *out_denom = *p_denom;
    sc3(91 /* munmap */, (long)pg, 4096, 0);
}

static void apply(int enable, int reason) {
    struct st *s = ST;
    if (s->magic != ST_MAGIC) {
        uint8_t c0 = s->cfg[0];
        s->magic = ST_MAGIC;
        s->cfg[0] = c0;
        s->active = 0u;
        s->saved_valid = 0u;
        s->saved2_valid = 0u;
    }

    struct lb l;
    l.n = 0;
    lb_str(&l, enable ? "on r=" : "off r=");
    lb_hex(&l, (uint32_t)reason);

    char dev[16];
    const char *d = "/dev/mem";
    uint32_t di = 0;
    while (d[di]) { dev[di] = d[di]; di++; }
    dev[di] = '\0';

    long fd = sc3(5 /* open */, (long)dev, 02 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) {
        lb_str(&l, " err=open\n");
        lb_flush(&l);
        return;
    }

    volatile uint8_t *hdr_pg = map_page(fd, AVCAM_PHYS_BASE, 1 /* PROT_READ */);
    uint32_t ae_pa = 0u, liro_pa = 0u;
    if (hdr_pg) {
        volatile const uint32_t *h = (volatile const uint32_t *)(hdr_pg + (AVCAM_PHYS_BASE & 0xfffu));
        if (h[0] == ORIL_MAGIC_0 && h[1] == ORIL_MAGIC_1 && h[2] == ORIL_VERSION) {
            uint32_t va = h[0xB8u / 4u];
            uint32_t sz = h[0xBCu / 4u];
            if (va == ORIL_ZVE10_VA && sz == ORIL_ZVE10_SZ) {
                ae_pa = ZVE10_AE_MODE_PA;
            } else if (va == ORIL_A7C203_VA && sz == ORIL_A7C203_SZ) {
                ae_pa = A7C203_AE_MODE_PA;
                liro_pa = A7C203_LIRO_MODE_PA;
            }
        }
        sc3(91 /* munmap */, (long)hdr_pg, 4096, 0);
    }
    if (!ae_pa) {
        sc3(6 /* close */, fd, 0, 0);
        lb_str(&l, " err=oril\n");
        lb_flush(&l);
        return;
    }

    uint32_t denom = selected_denom(s->cfg[0]);
    uint32_t cur_mode = 0u, cur_denom = 0u;
    write_one(fd, ae_pa, enable, denom,
              &s->saved_valid, &s->saved_mode, &s->saved_denom, &s->saved_numer,
              &cur_mode, &cur_denom);
    if (liro_pa) {
        write_one(fd, liro_pa, enable, denom,
                  &s->saved2_valid, &s->saved2_mode, &s->saved2_denom, &s->saved2_numer,
                  (uint32_t *)0, (uint32_t *)0);
    }
    s->active = enable ? 1u : 0u;
    if (enable) {
        lb_str(&l, " denom=");
        lb_hex(&l, cur_denom);
    } else {
        lb_str(&l, " restored");
    }
    lb_str(&l, " m=");
    lb_hex(&l, cur_mode);
    lb_ch(&l, '\n');
    lb_flush(&l);

    sc3(6 /* close */, fd, 0, 0);
}

__attribute__((visibility("default"))) void min_ss_on(int reason) { apply(1, reason); }
__attribute__((visibility("default"))) void min_ss_off(int reason) { apply(0, reason); }
__attribute__((visibility("default"))) void min_ss_cfg(int idx) {
    (void)idx;
    if (ST->magic == ST_MAGIC && ST->active) apply(1, 2);
}
