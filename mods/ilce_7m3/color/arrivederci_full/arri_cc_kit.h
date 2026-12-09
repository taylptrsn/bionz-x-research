/* Arrivederci (full, ILCE-7M3 4.04): colour-matrix kit installer, included by arrivederci.c when
 * ARRI_CC_KIT is defined (TARGET_ILCE7M3 only). Needs sc3 / sc6 from arrivederci.c.
 *
 * ON  : table B (CC_MonLV, 23 words at PA 0x04725638) must hold only stock entries or our thunks;
 *       anything else (Film Sims 3D, another kit) refuses with 'x' and writes nothing.
 *       The kit window (SHM PA 0x048A0000 + CODE PA 0x048A1000, 8 KiB) and a 64 KiB guard on each side
 *       must hold only the RTOS boot fill (0 or <= 10 bits from 0xAAAAAAAA) or the cold-boot DRAM
 *       pattern (Film Sims 3D rule, E0867), or already hold this kit; else 'r'.
 *       Blob and control block are written and read back, the SHM magic last, then every stock
 *       table-B word is pointed at its thunk and read back ('v' and every word back to stock on a
 *       mismatch).
 * OFF : enabled = 2 (thunks put the stock matrix back), ARRI_DRAIN_NS later table B words that are
 *       ours go back to stock, enabled = 0, and the two known cc_out banks get the stock matrix
 *       where they still hold ARRI. Code and control block stay (nothing points at them).
 * Result chars as in arrivederci.c: w written, a already, x foreign, r window busy, v verify,
 * o/m open/mmap, k kit inconsistent. A second log line "arri_cc ..." carries the counters. */
#ifndef ARRI_CC_KIT_H
#define ARRI_CC_KIT_H
#include "arri_shm.h"
#include "arri_hook_blob.h"

static const uint32_t ARRI_B_STOCK[ARRI_VT_B_CNT] = {
    0x63d9a40fu, 0x63d9a3a3u, 0x63d9a34fu, 0x63d9a2fbu, 0x63d9a293u, 0x63d9a293u, 0x63b0d9ddu, 0x63d9a293u,
    0x63d9a26du, 0x63d9a26du, 0x63b0da15u, 0x63d9a1adu, 0x63ae1065u, 0x63d91c29u, 0x63d91c39u, 0x63d91c3bu,
    0x63d9a22du, 0x63d9a211u, 0x63b0da15u, 0x63d9a2fbu, 0x63d9a175u, 0x63d9a293u, 0x63d9a177u,
};
/* cc_out banks seen in QEMU (VA 0x643AB8A0 / 0x643AC9E4): matrix at +0x50 */
static const uint32_t ARRI_CCOUT_MAT_PA[2] = {0x043AB8F0u, 0x043ACA34u};

#define ARRI_FILL        0xAAAAAAAAu
#define ARRI_FILL_BITS   10u
#define ARRI_GUARD       0x00010000u
#define ARRI_WIN_START   (ARRI_SHM_PA - ARRI_GUARD)
#define ARRI_WIN_END     (ARRI_CODE_PA + ARRI_CODE_SIZE + ARRI_GUARD)
#define ARRI_COLD_STRIDE 0x00010000u
#define ARRI_DRAIN_NS    300000000L

static uint32_t ak_pop(uint32_t v) { uint32_t n = 0u; while (v) { v &= v - 1u; n++; } return n; }
static int ak_is_fill(uint32_t w) { return w == 0u || ak_pop(w ^ ARRI_FILL) <= ARRI_FILL_BITS; }

static int ak_rw(long fd, uint32_t pa, void *buf, uint32_t len, int wr) {
    uint8_t *b = (uint8_t *)buf;
    uint32_t done = 0u;
    while (done < len) {
        uint32_t cur = pa + done, page = cur & ~0xfffu, off = cur - page, chunk = 4096u - off;
        if (chunk > len - done) chunk = len - done;
        long m = sc6(192 /* mmap2 */, 0, 4096, wr ? 3 : 1, 1 /* MAP_SHARED */, fd, (long)(page >> 12));
        if (m < 0 && m > -4096) return -1;
        volatile uint8_t *p = (volatile uint8_t *)(uintptr_t)(m + (long)off);
        if (wr && !(off & 3u) && !(chunk & 3u) && !((uintptr_t)(b + done) & 3u)) {
            for (uint32_t i = 0u; i < chunk / 4u; i++)
                ((volatile uint32_t *)p)[i] = ((const uint32_t *)(b + done))[i];
        } else if (wr && !(off & 1u) && !(chunk & 1u) && !((uintptr_t)(b + done) & 1u)) {
            for (uint32_t i = 0u; i < chunk / 2u; i++)
                ((volatile uint16_t *)p)[i] = ((const uint16_t *)(b + done))[i];
        } else if (wr) {
            for (uint32_t i = 0u; i < chunk; i++) p[i] = b[done + i];
        } else if (!(off & 3u) && !(chunk & 3u) && !((uintptr_t)(b + done) & 3u)) {
            for (uint32_t i = 0u; i < chunk / 4u; i++)
                ((uint32_t *)(b + done))[i] = ((const volatile uint32_t *)p)[i];
        } else {
            for (uint32_t i = 0u; i < chunk; i++) b[done + i] = p[i];
        }
        if (wr) __asm__ volatile("dsb sy" ::: "memory");
        sc3(91 /* munmap */, m, 4096, 0);
        done += chunk;
    }
    return 0;
}
#define AK_RD(fd, pa, buf, len) ak_rw((fd), (pa), (buf), (len), 0)
#define AK_WR(fd, pa, buf, len) ak_rw((fd), (pa), (void *)(buf), (len), 1)

static int ak_eq(const void *a, const void *b, uint32_t n) {
    const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
    for (uint32_t i = 0u; i < n; i++) if (x[i] != y[i]) return 0;
    return 1;
}

/* 1 = only boot fill, 0 = data, -1 = read error */
static int ak_region_fill(long fd) {
    uint32_t w[64];
    for (uint32_t pa = ARRI_WIN_START; pa < ARRI_WIN_END; pa += sizeof(w)) {
        if (AK_RD(fd, pa, w, sizeof(w))) return -1;
        for (uint32_t i = 0u; i < 64u; i++) if (!ak_is_fill(w[i])) return 0;
    }
    return 1;
}

/* Cold-boot DRAM pattern (Film Sims 3D, E0867): each word within 10 bits of the word 64 KiB above,
 * 16..256 bits per 256 B block, >= 378 bits between adjacent words, and the span unchanged after 0.5 s. */
static uint32_t ak_hash(long fd, int *err) {
    uint32_t w[64], h = 0x811c9dc5u;
    for (uint32_t pa = ARRI_WIN_START; pa < ARRI_WIN_END + ARRI_COLD_STRIDE; pa += sizeof(w)) {
        if (AK_RD(fd, pa, w, sizeof(w))) { *err = 1; return 0u; }
        for (uint32_t i = 0u; i < 64u; i++) { h ^= w[i]; h *= 0x01000193u; }
    }
    return h;
}
static int ak_region_cold(long fd) {
    uint32_t a[64], b[64];
    for (uint32_t pa = ARRI_WIN_START; pa < ARRI_WIN_END; pa += sizeof(a)) {
        if (AK_RD(fd, pa, a, sizeof(a)) || AK_RD(fd, pa + ARRI_COLD_STRIDE, b, sizeof(b))) return -1;
        uint32_t diff = 0u, ent = 0u;
        for (uint32_t i = 0u; i < 64u; i++) {
            uint32_t d = ak_pop(a[i] ^ b[i]);
            if (d > 10u) return 0;
            diff += d;
            if (i) ent += ak_pop(a[i] ^ a[i - 1u]);
        }
        if (diff < 16u || diff > 256u || ent < 378u) return 0;
    }
    int err = 0;
    uint32_t h1 = ak_hash(fd, &err);
    long ts[2] = {0, 500000000L};
    sc3(162 /* nanosleep */, (long)ts, 0, 0);
    uint32_t h2 = ak_hash(fd, &err);
    if (err) return -1;
    return h1 == h2;
}

static int ak_code_is_ours(long fd) {
    uint8_t buf[256];
    for (uint32_t off = 0u; off < ARRI_BLOB_SIZE; off += sizeof(buf)) {
        uint32_t n = ARRI_BLOB_SIZE - off;
        if (n > sizeof(buf)) n = sizeof(buf);
        if (AK_RD(fd, ARRI_CODE_PA + off, buf, n)) return -1;
        if (!ak_eq(buf, ARRI_BLOB + off, n)) return 0;
    }
    return 1;
}

/* A kit of ours whose bits decayed (power cycle with the magic intact, E0867): every blob word within
 * ARRI_FILL_BITS of ours and at most ARRI_STALE_WORDS of them different. 1 = close, 0 = not, -1 = error. */
#define ARRI_STALE_WORDS 16u
static int ak_code_close(long fd) {
    uint32_t w[64], diff = 0u;
    for (uint32_t off = 0u; off + 4u <= ARRI_BLOB_SIZE; off += sizeof(w)) {
        if (AK_RD(fd, ARRI_CODE_PA + off, w, sizeof(w))) return -1;
        for (uint32_t i = 0u; i < 64u && off + 4u * i + 4u <= ARRI_BLOB_SIZE; i++) {
            const uint8_t *b = ARRI_BLOB + off + 4u * i;
            uint32_t want = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
            if (w[i] == want) continue;
            if (ak_pop(w[i] ^ want) > ARRI_FILL_BITS || ++diff > ARRI_STALE_WORDS) return 0;
        }
    }
    return 1;
}

static void ak_hex(char *d, uint32_t v) {
    for (int i = 0; i < 8; i++) {
        uint32_t nib = (v >> (28 - 4 * i)) & 0xfu;
        d[i] = (char)(nib < 10u ? '0' + nib : 'a' + nib - 10u);
    }
}

/* "arri_cc st=? b=XXXXXXXX hits=XXXXXXXX rep=XXXXXXXX aux=XXXXXXXX rev=XXXXXXXX oth=XXXXXXXX m0=XXXXXXXX\n" */
static void ak_log(char st, uint32_t bmask, const arri_shm_t *s) {
    static const char tmpl[] =
        "arri_cc st=? b=00000000 hits=00000000 rep=00000000 aux=00000000 rev=00000000 oth=00000000 m0=00000000\n";
    char line[sizeof(tmpl)];
    for (volatile uint32_t i = 0u; i < sizeof(tmpl); i++) line[i] = tmpl[i];
    line[11] = st;
    ak_hex(line + 15, bmask);
    if (s) {
        ak_hex(line + 29, s->hits);
        ak_hex(line + 42, s->replaced);
        ak_hex(line + 55, s->aux_replaced);
        ak_hex(line + 68, s->reverted);
        ak_hex(line + 81, s->seen_other);
        ak_hex(line + 93, ((uint32_t)(uint16_t)s->last_other[0] << 16) | (uint16_t)s->last_other[4]);
    }
    long fd = sc3(5, (long)"/tmp_bt/mods/arrivederci.log", 01 | 0100 | 02000, 0600);
    if (fd >= 0) { sc3(4, fd, (long)line, sizeof(line) - 1); sc3(6, fd, 0, 0); }
}

/* the same tables arrivederci_data.h carries for the B8 swap on other bodies */
#define AK_STOCK COLOR_STOCK
#define AK_ARRI  COLOR_ARRI

static char ak_install(long fd, uint32_t *bmask, arri_shm_t *snap) {
    const arri_hdr_t *hdr = (const arri_hdr_t *)ARRI_BLOB;
    uint32_t vt[ARRI_VT_B_CNT];
    const uint32_t vt_pa = ARRI_VA2PA(ARRI_VT_B_VA);
    if (AK_RD(fd, vt_pa, vt, sizeof(vt))) return 'm';
    uint32_t n_ours = 0u;
    for (uint32_t i = 0u; i < ARRI_VT_B_CNT; i++) {
        if (vt[i] == hdr->thunks[i]) { n_ours++; *bmask |= 1u << i; }
        else if (vt[i] != ARRI_B_STOCK[i]) return 'x';
    }
    uint32_t magic = 0u;
    if (AK_RD(fd, ARRI_SHM_PA, &magic, 4u)) return 'm';
    int code = ak_code_is_ours(fd);
    if (code < 0) return 'm';
    int present = magic == ARRI_SHM_MAGIC && code == 1;
    if (n_ours && !present) return 'k'; /* thunks live, kit not ours byte for byte: touch nothing */
    arri_shm_t s;
    if (present) {
        if (AK_RD(fd, ARRI_SHM_PA, &s, sizeof(s))) return 'm';
        if (s.proto != ARRI_PROTO || !ak_eq(s.orig_b, ARRI_B_STOCK, sizeof(ARRI_B_STOCK)) ||
            !ak_eq(s.stock, AK_STOCK, sizeof(AK_STOCK)) || !ak_eq(s.arri, AK_ARRI, sizeof(AK_ARRI)))
            return 'k';
    } else {
        int stale = 0;
        if (ak_pop(magic ^ ARRI_SHM_MAGIC) <= ARRI_FILL_BITS) {
            stale = ak_code_close(fd);
            if (stale < 0) return 'm';
        }
        if (!stale) {
            int f = ak_region_fill(fd);
            if (f < 0) return 'm';
            if (!f) {
                int c = ak_region_cold(fd);
                if (c < 0) return 'm';
                if (!c) return 'r';
            }
        }
        /* fresh (or stale kit of ours): magic off first, code, then the control block, magic last */
        uint32_t zero = 0u;
        if (AK_WR(fd, ARRI_SHM_PA, &zero, 4u)) return 'm';
        if (AK_WR(fd, ARRI_CODE_PA, ARRI_BLOB, ARRI_BLOB_SIZE)) return 'm';
        if (ak_code_is_ours(fd) != 1) return 'v';
        uint8_t *z = (uint8_t *)&s;
        for (uint32_t i = 0u; i < sizeof(s); i++) z[i] = 0u;
        s.proto = ARRI_PROTO;
        for (uint32_t i = 0u; i < ARRI_VT_B_CNT; i++) s.orig_b[i] = ARRI_B_STOCK[i];
        for (uint32_t i = 0u; i < 9u; i++) { s.stock[i] = AK_STOCK[i]; s.arri[i] = AK_ARRI[i]; }
        s.enabled = 1u;
        if (AK_WR(fd, ARRI_SHM_PA, &s, sizeof(s))) return 'm';
        s.magic = ARRI_SHM_MAGIC;
        if (AK_WR(fd, ARRI_SHM_PA, &s.magic, 4u)) return 'm';
        arri_shm_t rb;
        if (AK_RD(fd, ARRI_SHM_PA, &rb, sizeof(rb)) || !ak_eq(&rb, &s, sizeof(s))) return 'v';
    }
    if (present && !n_ours) { /* fresh counters for this ON */
        uint32_t z5[4] = {0u, 0u, 0u, 0u}, zr = 0u;
        if (AK_WR(fd, ARRI_SHM_PA + (uint32_t)__builtin_offsetof(arri_shm_t, hits), z5, sizeof(z5)) ||
            AK_WR(fd, ARRI_SHM_PA + (uint32_t)__builtin_offsetof(arri_shm_t, reverted), &zr, 4u)) return 'm';
    }
    uint32_t one = 1u;
    if (AK_WR(fd, ARRI_SHM_PA + (uint32_t)__builtin_offsetof(arri_shm_t, enabled), &one, 4u)) return 'm';
    if (n_ours == ARRI_VT_B_CNT) {
        AK_RD(fd, ARRI_SHM_PA, snap, sizeof(*snap));
        return 'a';
    }
    int bad = 0;
    for (uint32_t i = 0u; i < ARRI_VT_B_CNT; i++) {
        if (vt[i] == hdr->thunks[i]) continue;
        uint32_t v = hdr->thunks[i], r = 0u;
        if (AK_WR(fd, vt_pa + 4u * i, &v, 4u) || AK_RD(fd, vt_pa + 4u * i, &r, 4u) || r != v) { bad = 1; break; }
        *bmask |= 1u << i;
    }
    if (bad) {
        for (uint32_t i = 0u; i < ARRI_VT_B_CNT; i++) {
            uint32_t v = ARRI_B_STOCK[i];
            AK_WR(fd, vt_pa + 4u * i, &v, 4u);
        }
        *bmask = 0u;
        return 'v';
    }
    AK_RD(fd, ARRI_SHM_PA, snap, sizeof(*snap));
    return 'w';
}

static char ak_remove(long fd, uint32_t *bmask, arri_shm_t *snap) {
    const arri_hdr_t *hdr = (const arri_hdr_t *)ARRI_BLOB;
    uint32_t vt[ARRI_VT_B_CNT];
    const uint32_t vt_pa = ARRI_VA2PA(ARRI_VT_B_VA);
    if (AK_RD(fd, vt_pa, vt, sizeof(vt))) return 'm';
    uint32_t magic = 0u;
    if (AK_RD(fd, ARRI_SHM_PA, &magic, 4u)) return 'm';
    uint32_t n_ours = 0u, n_foreign = 0u;
    for (uint32_t i = 0u; i < ARRI_VT_B_CNT; i++) {
        if (vt[i] == hdr->thunks[i]) n_ours++;
        else if (vt[i] != ARRI_B_STOCK[i]) n_foreign++;
    }
    const uint32_t en_pa = ARRI_SHM_PA + (uint32_t)__builtin_offsetof(arri_shm_t, enabled);
    if (n_ours && magic == ARRI_SHM_MAGIC && ak_code_is_ours(fd) == 1) {
        uint32_t two = 2u;
        if (AK_WR(fd, en_pa, &two, 4u)) return 'm';
        long ts[2] = {0, ARRI_DRAIN_NS};
        sc3(162 /* nanosleep */, (long)ts, 0, 0);
    }
    char res = n_ours ? 'w' : 'a';
    for (uint32_t i = 0u; i < ARRI_VT_B_CNT; i++) {
        if (vt[i] != hdr->thunks[i]) continue;
        uint32_t v = ARRI_B_STOCK[i], r = 0u;
        if (AK_WR(fd, vt_pa + 4u * i, &v, 4u) || AK_RD(fd, vt_pa + 4u * i, &r, 4u) || r != v) res = 'v';
        else *bmask |= 1u << i;
    }
    if (magic == ARRI_SHM_MAGIC) {
        uint32_t zero = 0u;
        AK_WR(fd, en_pa, &zero, 4u);
        AK_RD(fd, ARRI_SHM_PA, snap, sizeof(*snap));
    }
    /* a matrix left in ARRI by a frame that ran without the drain */
    for (uint32_t k = 0u; k < 2u; k++) {
        int16_t m[9];
        if (AK_RD(fd, ARRI_CCOUT_MAT_PA[k], m, sizeof(m)) == 0 && ak_eq(m, AK_ARRI, sizeof(m)))
            AK_WR(fd, ARRI_CCOUT_MAT_PA[k], AK_STOCK, sizeof(AK_STOCK));
    }
    if (n_foreign && res == 'a') res = 'x';
    return res;
}

static char arri_cc_kit(int on) {
    long fd = sc3(5 /* open */, (long)"/dev/mem", 02 | 04010000 /* O_RDWR | O_SYNC */, 0);
    if (fd < 0) { ak_log('o', 0u, 0); return 'o'; }
    uint32_t bmask = 0u;
    arri_shm_t snap;
    snap.magic = 0u;
    char c = on ? ak_install(fd, &bmask, &snap) : ak_remove(fd, &bmask, &snap);
    sc3(6 /* close */, fd, 0, 0);
    ak_log(c, bmask, snap.magic == ARRI_SHM_MAGIC ? &snap : 0);
    return c;
}
#endif
