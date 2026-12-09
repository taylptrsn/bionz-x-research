/* FilmSims3D: Hardware 4-channel 3D LUT + 3x3 Matrix + 8-Coef + 96-knot EC Gamma
 * Live Picker (SMOD v2 + ACTION + RLC1) for Sony A7 III (ILCE-7M3 FW 4.04).
 *
 * 100% RAM-only (zero flash / Backup.bin writes):
 * - Installs a7m3_color_hook.bin into A7 III LIRO tail RAM (CODE PA 0x04864000, SHM PA 0x04860000), only if
 *   that 32 KiB window and 64 KiB on each side hold only the (decayed) 0xAAAAAAAA boot fill (or it already holds
 *   this hook); it is never assumed free.
 * - Hooks CC_Cap VTable A (PA 0x04725618) & CC_MonLV VTable B (PA 0x04725638) after a check of every stock
 *   word; all 23 table-B pipeline states are hooked, including B[0] used by pipeline modes 0x400..0x402 (E0870).
 * - Ships all 56 pre-trained ZPLOOK01 hardware 3D LUT looks (Sony Creative Looks, Fuji Classic Chrome /
 *   Classic Neg / Eterna / Provia / Velvia / Astia / Reala Ace / Nostalgic Neg / Bleach Bypass,
 *   ARRI Vision / Eastman, Hasselblad HNCS, Kodak, Leica, Ricoh) + idx 0 = STOCK (OFF).
 *
 * Controls in Live View:
 * - Left / Right : previous / next 3D LUT look (real-time hardware preview + photo/video bake)
 * - Up / Down    : jump -5 / +5 looks
 * - Center       : lock look & disarm key capture (look stays active in ISP hardware)
 * - MENU         : disarm key capture & open MENU normally
 * - Preset key (default C1): reopens the carousel from live view while the mod stays ON; in the open carousel
 *   C1 / C2 / C3 / AEL choose the preset key (the current one closes it), Fn sets it OFF (E0869).
 * - Picture Profile PP1..PP10 active: no look is applied, a red card asks for PP Off (the looks are calibrated
 *   for the non-PP colour pipeline and their gamma would replace the PP gamma, E0869).
 * - The banner also reaches a 640x480 OSD buffer that VPH ch53 scans besides OSD_A/OSD_B (E0869).
 */
#include <stdint.h>
#include "zvp_color_shm.h"
#include "a7m3_color_blob.h"
#include "zvp_zplook_default_only.h"
#include "a7_banner.h"

#define FS3D_MAGIC          0x46533344u /* "FS3D" */
#define ZPLOOK_HDR_BYTES    24u
#define ZPLOOK_ENTRY_BYTES  2604u
#define ZPLOOK_COUNT        56u
#define FS3D_TOTAL_SLOTS    (ZPLOOK_COUNT + 1u) /* 0 = STOCK/OFF, 1..56 = 3D LUT looks */

/* Key event IDs, ILCE-7M3 4.04: the d-pad block is 0x62..0xa2 (suffix 2 = press, 1 = release).
 * Observed in sony-a7m3 QEMU running stock 4.04 (Enter->0x62, Up->0x72, Down->0x82, Right->0x92,
 * Left unmatched by the old table) and backed by the eMMC image: 0x...52 occurs 89 times, while
 * 0x...62/82/92/a2 occur 5-6k times each. The old table (0x52..0x92, MENU 0x102) was one row low.
 * MENU is 0x15010112 (confirmed in QEMU: menu_disarm). core.bin's post_menu_key() posts
 * 0x15010102 after an action starts; the hook retags that one post to 0x15010112. */
#define KEY_ENTER_PRESS     0x15010062u
#define KEY_ENTER_REL       0x15010061u
#define KEY_UP_PRESS        0x15010072u
#define KEY_UP_REL          0x15010071u
#define KEY_DOWN_PRESS      0x15010082u
#define KEY_DOWN_REL        0x15010081u
#define KEY_RIGHT_PRESS     0x15010092u
#define KEY_RIGHT_REL       0x15010091u
#define KEY_LEFT_PRESS      0x150100a2u
#define KEY_LEFT_REL        0x150100a1u
#define KEY_MENU_EVENT      0x15010112u
#define KEY_CORE_MENU_POST  0x15010102u

#define OSD_W               640u
#define OSD_H               480u
#define OSD_BYTES           (OSD_W * OSD_H * 2u)
#define OSD_A_PA            0x22a80000u
#define OSD_B_PA            0x22b16000u
#include "a7_picker_common.h"

/* Expected A7 III 4.04 stock VTable signatures (from verified av-cam.bin disassembly) */
#define A7M3_ORIG_CAP0      0x63b0d455u
#define A7M3_ORIG_LIVE0     0x63d9a34fu
#define A7M3_ORIG_EC0       0x63e7f708u

/* Complete stock 4.04 tables (av-cam.bin, E0870). Table A = CC_Cap setups (index from 0x63b0d8d8, caller
 * 0x63b0c868); table B = the 23 live-view / movie pipeline states (index from the selector 0x63b0df3c, caller
 * 0x63b0da4c, reached once per frame from the LV develop function 0x63ae8c10). Every word is checked before
 * any vtable byte is written. */
static const uint32_t A7M3_STOCK_VT_A[8] = {
    0x63b0d455u, 0x63d99b3du, 0x63d99b07u, 0x63d99ae9u, 0x63d99bbbu, 0x63d99a97u, 0x63d99a1fu, 0x63d999fdu,
};
static const uint32_t A7M3_STOCK_VT_B[23] = {
    0x63d9a40fu, 0x63d9a3a3u, 0x63d9a34fu, 0x63d9a2fbu, 0x63d9a293u, 0x63d9a293u, 0x63b0d9ddu, 0x63d9a293u,
    0x63d9a26du, 0x63d9a26du, 0x63b0da15u, 0x63d9a1adu, 0x63ae1065u, 0x63d91c29u, 0x63d91c39u, 0x63d91c3bu,
    0x63d9a22du, 0x63d9a211u, 0x63b0da15u, 0x63d9a2fbu, 0x63d9a175u, 0x63d9a293u, 0x63d9a177u,
};
static int vt_all_stock(const uint32_t *a, const uint32_t *b) {
    for (uint32_t i = 0u; i < 8u; i++) if (a[i] != A7M3_STOCK_VT_A[i]) return 0;
    for (uint32_t i = 0u; i < 23u; i++) if (b[i] != A7M3_STOCK_VT_B[i]) return 0;
    return 1;
}

struct fs3d_state {
    uint32_t magic;
    uint32_t armed;
    uint32_t skip_first_menu;
    uint32_t swallow_enter_rel;
    uint32_t idx;
    uint32_t osd_a;
    uint32_t osd_b;
    uint32_t hook_ready;
    uint32_t keeper;      /* 1 while the banner keeper thread runs */
    uint32_t kstack;      /* keeper thread stack (mmap'd once, 64 KiB) */
    uint32_t install_err; /* last ensure_liro_hook_installed() failure (0 = none), logged once */
    uint32_t pmap_due;    /* 1 = log the read-only RTOS RAM page map at the next apply (once per ON) */
    uint32_t idle;        /* keeper ticks (50 ms) since the last d-pad press while armed */
    uint32_t osd_mapped;  /* bit0/bit1: osd_a/osd_b are our own /dev/mem maps (never unmapped by the camera) */
    uint32_t mode_evt;    /* first 0x11012xxx (dial position) event seen since on(); a different one = dial turned */
    uint32_t evt_n;       /* armed-event trace: distinct IDs logged since on() */
    uint32_t evt_seen[128]; /* armed-event trace: those IDs (each logged once, max EVT_TRACE_MAX) */
    /* E0869 (appended: the offsets above are used by the Unicorn test) */
    uint32_t hk;          /* preset key: 0 = default (A7K_DEFAULT), else A7K_* + 1 */
    uint32_t hk_down;     /* candidate-key presses swallowed whose releases are still due */
    uint32_t away;        /* A7K_AWAY_* bits while the carousel is closed */
    uint32_t hk_msg;      /* 1 = caption shows the preset key until the next d-pad press */
    uint32_t pp_block;    /* 1 = Picture Profile active: warning card, no look applied */
    uint32_t pp_raw;      /* last a7_pp_read() value */
    uint32_t applied;     /* 1 = this ON session tried to apply a look (OFF then writes BYPASS) */
    a7_scan_t scan;       /* VPH ch53 follower */
    /* C4 long press (appended after scan, whose offset the Unicorn test uses) */
    uint32_t c4_down;     /* 1 = a C4 press passed to the camera, its release still due */
    uint32_t c4_t0;       /* a7k_now_ms() of that press */
    uint32_t c1_ph;       /* C1 double press phase (a7k_c1_double) */
    uint32_t c1_t0;       /* a7k_now_ms() of the first C1 press */
    uint32_t dial_grace;  /* a7k_now_ms() | 1 of the last C1 double press (0 = none): screen-return grace */
};

_Static_assert(sizeof(struct fs3d_state) <= 768, "fs3d_state must fit --bss 768 (build_film_sims_3d.py)");

struct fs3d_vu_api_table { uint32_t bmu_inst, bmu_view, bkup_read, bkup_attr; };
extern const struct fs3d_vu_api_table fs3d_vu_api __attribute__((visibility("hidden")));
extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define FS3D_STATE ((volatile struct fs3d_state *)__smod_bss)

/* clone(CLONE_VM|FS|FILES|SIGHAND|THREAD|SYSVSEM) running entry() on stack_top (trampoline .S). */
extern long fs3d_spawn_thread(void (*entry)(void), uint32_t stack_top)
    __attribute__((visibility("hidden")));

/* ---------------- Freestanding syscalls & helpers ---------------- */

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

static uint32_t rd_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int16_t rd_le16s(const uint8_t *p) {
    return (int16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static void log_raw(const char *buf, int n) {
    int fd = (int)sc3(5, (long)"/tmp_bt/mods/film_sims_3d.log", 0x441, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)buf, n);
        sc3(6, fd, 0, 0);
    }
}

static void log_line(const char *tag, uint32_t v) {
    char buf[48];
    int n = 0;
    while (tag[n] && n < 24) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        unsigned d = (v >> s) & 0xfu;
        buf[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
    }
    buf[n++] = '\n';
    log_raw(buf, n);
}

/* ---------------- Physical memory (/dev/mem) access ---------------- */

static int phys_read(int fd, uint32_t pa, void *out, uint32_t len) {
    uint8_t *dst = (uint8_t *)out;
    uint32_t done = 0u;
    while (done < len) {
        uint32_t cur = pa + done;
        uint32_t page = cur & ~0xfffu;
        uint32_t off = cur - page;
        uint32_t chunk = 4096u - off;
        if (chunk > len - done) chunk = len - done;
        long m = sc6(192, 0, 4096, 1, 1, fd, (long)(page >> 12));
        if (m < 0 && m > -4096) return -1;
        const volatile uint8_t *src = (const volatile uint8_t *)(uintptr_t)(m + (long)off);
        for (uint32_t i = 0u; i < chunk; i++) dst[done + i] = src[i];
        sc3(91, m, 4096, 0);
        done += chunk;
    }
    return 0;
}

static int phys_write(int fd, uint32_t pa, const void *in, uint32_t len) {
    const uint8_t *src = (const uint8_t *)in;
    uint32_t done = 0u;
    while (done < len) {
        uint32_t cur = pa + done;
        uint32_t page = cur & ~0xfffu;
        uint32_t off = cur - page;
        uint32_t chunk = 4096u - off;
        if (chunk > len - done) chunk = len - done;
        long m = sc6(192, 0, 4096, 3, 1, fd, (long)(page >> 12));
        if (m < 0 && m > -4096) return -1;
        if (((off & 3u) == 0u) && ((chunk & 3u) == 0u)) {
            volatile uint32_t *dst32 = (volatile uint32_t *)(uintptr_t)(m + (long)off);
            uint32_t words = chunk >> 2;
            for (uint32_t i = 0u; i < words; i++) {
                dst32[i] = rd_le32(src + done + i * 4u);
            }
        } else {
            volatile uint8_t *dst8 = (volatile uint8_t *)(uintptr_t)(m + (long)off);
            for (uint32_t i = 0u; i < chunk; i++) dst8[i] = src[done + i];
        }
        __asm__ volatile("dsb" ::: "memory");
        sc3(91, m, 4096, 0);
        done += chunk;
    }
    return 0;
}

/* ---------------- A7 III 4.04 LIRO Hook Installer (100% RAM-only, idempotent) ---------------- */

/* Unused RTOS RAM on the camera holds the boot fill 0xAAAAAAAA, with a few bits decayed (QEMU leaves it zero).
 * Camera sample (HANDOFF 4.16): 256 words of 0x04850000/0x04860000/0x048a0000/0x0481c000 were all within
 * 4 bits of the fill, mostly 0->1; real data words differ in ~16 of 32 bits. A word counts as "fill" when it
 * is 0 or within FILL_MAX_BITS of 0xAAAAAAAA (camera 2026-12-07 23:56: 0x2e2298aa = 7 bits after a restart;
 * a random word passes with p ~ 2.5%, a block of real data never does). The kit window counts as
 * free only if every word of it AND of a 64 KiB guard on each side is fill: any other word refuses. */
#define RTOS_FILL      0xAAAAAAAAu
#define FILL_MAX_BITS  10u
#define KIT_GUARD      0x00010000u
static uint32_t popcount32(uint32_t v) {
    uint32_t n = 0u;
    while (v) { v &= v - 1u; n++; }
    return n;
}
static int is_fill(uint32_t w) {
    return w == 0u || popcount32(w ^ RTOS_FILL) <= FILL_MAX_BITS;
}
static int region_is_free(int mfd, uint32_t *first_nz, uint32_t *max_bits) {
    uint32_t buf[64];
    uint32_t start = ZVP_COLOR_SHM_PA - KIT_GUARD;
    uint32_t end = ZVP_COLOR_SHM_PA + ZVP_COLOR_SHM_SIZE + ZVP_COLOR_CODE_SIZE + KIT_GUARD;
    *max_bits = 0u;
    for (uint32_t pa = start; pa < end; pa += sizeof(buf)) {
        if (phys_read(mfd, pa, buf, sizeof(buf)) != 0) return -1;
        for (uint32_t i = 0u; i < 64u; i++) {
            if (!is_fill(buf[i])) { *first_nz = pa + i * 4u; return 0; }
            if (buf[i]) {
                uint32_t b = popcount32(buf[i] ^ RTOS_FILL);
                if (b > *max_bits) *max_bits = b;
            }
        }
    }
    return 1;
}

/* The CODE window holds exactly this build's hook blob. */
/* The previous kit (pack 2207c9f6 and older, no stock restore): same window, same SHM layout prefix.
 * After a power cycle (vtables stock again) it is replaced by this one instead of refusing with ERR 22. */
#define A7M3_PREV_BLOB_SIZE 2634u
#define A7M3_PREV_BLOB_FNV  0xf323daecu
static int code_is_prev(int mfd) {
    uint8_t buf[256];
    uint32_t h = 0x811c9dc5u;
    for (uint32_t off = 0u; off < A7M3_PREV_BLOB_SIZE; off += sizeof(buf)) {
        uint32_t n = A7M3_PREV_BLOB_SIZE - off;
        if (n > sizeof(buf)) n = sizeof(buf);
        if (phys_read(mfd, ZVP_COLOR_CODE_PA + off, buf, n) != 0) return -1;
        for (uint32_t i = 0u; i < n; i++) h = (h ^ buf[i]) * 0x01000193u;
    }
    return h == A7M3_PREV_BLOB_FNV;
}

static int code_is_ours(int mfd) {
    uint8_t buf[256];
    for (uint32_t off = 0u; off < A7M3_COLOR_BLOB_SIZE; off += sizeof(buf)) {
        uint32_t n = A7M3_COLOR_BLOB_SIZE - off;
        if (n > sizeof(buf)) n = sizeof(buf);
        if (phys_read(mfd, ZVP_COLOR_CODE_PA + off, buf, n) != 0) return -1;
        for (uint32_t i = 0u; i < n; i++)
            if (buf[i] != A7M3_COLOR_BLOB[off + i]) return 0;
    }
    return 1;
}

/* ERR 22 on the camera (E0867): after a power cycle the SHM magic survives in RAM but the CODE window
 * no longer matches this build byte for byte: its bits decayed like the boot fill, or an older FilmSims3D
 * build (another hook blob) left it there. With stock vtables nothing points into the window, so it is a
 * dead kit of ours and is reinstalled when BOTH headers are ours: SHM proto_ver == 1 and the CODE window
 * starts with the hook header magic "ZPCH" (each within FILL_MAX_BITS of the expected word). Anything else
 * still refuses. Logs what it saw either way (once per error). */
static int stale_kit(int mfd) {
    uint32_t proto = 0u, hdr[2] = {0u, 0u}, w[64];
    if (phys_read(mfd, ZVP_COLOR_SHM_PA + 4u, &proto, 4u) != 0) return -1;
    if (phys_read(mfd, ZVP_COLOR_CODE_PA, hdr, sizeof(hdr)) != 0) return -1;
    uint32_t diff = 0u, maxb = 0u;
    for (uint32_t off = 0u; off + 4u <= A7M3_COLOR_BLOB_SIZE; off += sizeof(w)) {
        if (phys_read(mfd, ZVP_COLOR_CODE_PA + off, w, sizeof(w)) != 0) return -1;
        for (uint32_t i = 0u; i < 64u && off + i * 4u + 4u <= A7M3_COLOR_BLOB_SIZE; i++) {
            uint32_t want = rd_le32(A7M3_COLOR_BLOB + off + i * 4u);
            if (w[i] == want) continue;
            uint32_t b = popcount32(w[i] ^ want);
            diff++;
            if (b > maxb) maxb = b;
        }
    }
    int ok = popcount32(proto ^ ZVP_COLOR_PROTO_VER) <= FILL_MAX_BITS &&
             popcount32(hdr[0] ^ ZVP_COLOR_HDR_MAGIC) <= FILL_MAX_BITS &&
             popcount32(hdr[1] ^ ZVP_COLOR_PROTO_VER) <= FILL_MAX_BITS;
    if (ok || FS3D_STATE->install_err != 22u) {
        log_line(ok ? "stale_kit" : "foreign_kit", hdr[0]);
        log_line("kit_proto", proto);
        log_line("kit_diff_words", diff);
        log_line("kit_diff_maxbits", maxb);
    }
    return ok;
}

/* Read-only RTOS RAM survey, logged once per ON before the install check (so it shows the RAM as found):
 *   liro_tail / liro_limit : the 4-byte words at the boot log's `tail 6481b300 + 4` / `limit 648c5ffc + 4`
 *   pmap <pa> <64 chars>   : one char per 4 KiB page of PA 0x04800000..0x048fffff (4 lines),
 *                            '.' = all zero, 'a' = only fill (0 or <= FILL_MAX_BITS from 0xAAAAAAAA),
 *                            '0'..'f' = (data words, i.e. not fill) * 16 / 1024, capped at 'f'.
 * Every page is mapped PROT_READ; nothing is written. */
#define PMAP_START  0x04800000u
#define PMAP_PAGES  256u
#define LIRO_TAIL_PA  0x0481b300u
#define LIRO_LIMIT_PA 0x048c5ffcu

/* Words of one 4 KiB page that are not fill (is_fill); *all_zero = 1 if every word is 0. */
static int page_data_words(int fd, uint32_t pa, int *all_zero) {
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(pa >> 12));
    if (m < 0 && m > -4096) return -1;
    const volatile uint32_t *w = (const volatile uint32_t *)(uintptr_t)m;
    int data = 0, zero = 1;
    for (uint32_t i = 0u; i < 1024u; i++) {
        uint32_t v = w[i];
        if (v) zero = 0;
        if (!is_fill(v)) data++;
    }
    sc3(91, m, 4096, 0);
    *all_zero = zero;
    return data;
}

static void log_page_map(int mfd) {
    uint32_t v = 0u;
    if (phys_read(mfd, LIRO_TAIL_PA, &v, 4u) == 0) log_line("liro_tail", v);
    if (phys_read(mfd, LIRO_LIMIT_PA, &v, 4u) == 0) log_line("liro_limit", v);
    char line[5 + 9 + 64 + 1];
    for (uint32_t row = 0u; row < PMAP_PAGES / 64u; row++) {
        uint32_t base = PMAP_START + row * 64u * 4096u;
        int n = 0;
        const char *t = "pmap ";
        while (*t) line[n++] = *t++;
        for (int sh = 28; sh >= 0; sh -= 4) {
            unsigned d = (base >> sh) & 0xfu;
            line[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
        }
        line[n++] = ' ';
        for (uint32_t p = 0u; p < 64u; p++) {
            int all_zero = 0;
            int nz = page_data_words(mfd, base + p * 4096u, &all_zero);
            char c;
            if (nz < 0) c = '?';
            else if (nz == 0) c = all_zero ? '.' : 'a';
            else {
                unsigned b = (unsigned)nz * 16u / 1024u;
                if (b > 15u) b = 15u;
                c = (char)(b < 10u ? '0' + b : 'a' + b - 10u);
            }
            line[n++] = c;
        }
        line[n++] = '\n';
        log_raw(line, n);
    }
}

/* Cold-boot RAM (test body, 2026-12-07): after a battery pull the unused LIRO tail does NOT hold
 * the 0xAAAAAAAA fill. It holds the DRAM power-up pattern instead: the same ~22-ones-per-word noise repeats
 * every 64 KiB with only 0-6 bits flipped per word (camera: 0x04850000 vs 0x04860000 vs 0x048a0000, 1.6 bits
 * mean, 6 max), it is high-entropy inside a block (adjacent words differ by ~13 bits), and it stayed bit-for-bit
 * unchanged across 5 ON attempts and a power-switch standby. The window (plus both guards) counts as cold-boot
 * free only if, for every 256 B block:
 *   - each word differs from the word 64 KiB above it by <= COLD_WORD_MAX bits,
 *   - the block as a whole differs by COLD_BLOCK_MIN..COLD_BLOCK_MAX bits (an exact copy of real data = 0 bits
 *     refuses; unrelated data ~1000 bits refuses),
 *   - adjacent words inside it differ by >= COLD_ENTROPY_MIN bits in total (flat image/zero-like data refuses),
 * and the whole span reads identical twice, COLD_SETTLE_NS apart. Anything else refuses, nothing is written. */
#define COLD_STRIDE      0x00010000u
#define COLD_WORD_MAX    10u
#define COLD_BLOCK_MIN   16u
#define COLD_BLOCK_MAX   256u   /* 4 bits/word mean; camera 1.6, unrelated data ~16 */
#define COLD_ENTROPY_MIN 378u   /* 6 bits x 63 adjacent pairs */
#define COLD_SETTLE_NS   500000000L
static uint32_t span_hash(int mfd, uint32_t start, uint32_t end, int *err) {
    uint32_t buf[64], h = 0x811c9dc5u;
    for (uint32_t pa = start; pa < end; pa += sizeof(buf)) {
        if (phys_read(mfd, pa, buf, sizeof(buf)) != 0) { *err = 1; return 0u; }
        for (uint32_t i = 0u; i < 64u; i++) { h ^= buf[i]; h *= 0x01000193u; }
    }
    return h;
}
/* 1 = cold-boot pattern, 0 = refuse (*why = reason, *at = block), -1 = read error. */
static int region_is_cold_boot(int mfd, uint32_t *why, uint32_t *at) {
    uint32_t a[64], b[64];
    uint32_t start = ZVP_COLOR_SHM_PA - KIT_GUARD;
    uint32_t end = ZVP_COLOR_SHM_PA + ZVP_COLOR_SHM_SIZE + ZVP_COLOR_CODE_SIZE + KIT_GUARD;
    for (uint32_t pa = start; pa < end; pa += sizeof(a)) {
        if (phys_read(mfd, pa, a, sizeof(a)) != 0 || phys_read(mfd, pa + COLD_STRIDE, b, sizeof(b)) != 0) return -1;
        uint32_t diff = 0u, ent = 0u;
        for (uint32_t i = 0u; i < 64u; i++) {
            uint32_t d = popcount32(a[i] ^ b[i]);
            if (d > COLD_WORD_MAX) { *why = 1u; *at = pa + i * 4u; return 0; }
            diff += d;
            if (i) ent += popcount32(a[i] ^ a[i - 1u]);
        }
        if (diff < COLD_BLOCK_MIN) { *why = 2u; *at = pa; return 0; }
        if (diff > COLD_BLOCK_MAX) { *why = 3u; *at = pa; return 0; }
        if (ent < COLD_ENTROPY_MIN) { *why = 4u; *at = pa; return 0; }
    }
    int err = 0;
    uint32_t h1 = span_hash(mfd, start, end + COLD_STRIDE, &err);
    long ts[2] = {0, COLD_SETTLE_NS};
    sc3(162, (long)ts, 0, 0);
    uint32_t h2 = span_hash(mfd, start, end + COLD_STRIDE, &err);
    if (err) return -1;
    if (h1 != h2) { *why = 5u; *at = h2; return 0; }
    *at = h1;
    return 1;
}

/* Read-only word sample: "dump <pa> w0 .. w7" x 8 lines (256 B) at pa & ~0xff. Nothing is written. */
static void log_words(int mfd, uint32_t pa) {
    uint32_t w[8];
    char line[5 + 9 + 8 * 9 + 1];
    pa &= ~0xffu;
    for (uint32_t row = 0u; row < 8u; row++) {
        uint32_t at = pa + row * 32u;
        if (phys_read(mfd, at, w, sizeof(w)) != 0) return;
        int n = 0;
        const char *t = "dump ";
        while (*t) line[n++] = *t++;
        for (int k = -1; k < 8; k++) {
            uint32_t v = k < 0 ? at : w[k];
            for (int sh = 28; sh >= 0; sh -= 4) {
                unsigned d = (v >> sh) & 0xfu;
                line[n++] = (char)(d < 10u ? '0' + d : 'a' + d - 10u);
            }
            line[n++] = k < 7 ? ' ' : '\n';
        }
        log_raw(line, n);
    }
}

/* Install states (checked on every call, cheap when already hooked):
 *  - SHM magic + both vtables point at our thunks         -> installed, nothing to do.
 *  - SHM magic + vtables stock + CODE == this blob        -> a camera OFF/ON warm boot restored .data
 *    (vtables, EC dir) but kept RAM: install again over our own window.
 *  - no magic + window and 64 KiB guards hold only fill (is_fill) + stock -> fresh install, then a
 *    read-back of code + header must match before any vtable is patched (else -12, vtables untouched).
 *  - anything else (foreign data in the window, unknown vtables) -> refuse, write nothing. */
static int ensure_liro_hook_installed(int mfd) {
    const zvp_color_header_t *hdr = (const zvp_color_header_t *)A7M3_COLOR_BLOB;
    uint32_t shm_magic = 0u;
    if (phys_read(mfd, ZVP_COLOR_SHM_PA, &shm_magic, 4u) != 0) return -1;

    /* Read stock VTable A (8 words), VTable B (24 words), EC_DIR (72 words) */
    uint32_t vt_a[8];
    uint32_t vt_b[24];
    uint32_t ec_dir[ZVP_COLOR_EC_DIR_CNT];
    if (phys_read(mfd, ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_CC_VTABLE_A_VA), vt_a, sizeof(vt_a)) != 0) return -2;
    if (phys_read(mfd, ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_CC_VTABLE_B_VA), vt_b, sizeof(vt_b)) != 0) return -3;

    int hooked = vt_a[0] == hdr->cap_thunks[0] && vt_b[2] == hdr->live_thunks[0];
    int stock = vt_a[0] == A7M3_ORIG_CAP0 && vt_b[2] == A7M3_ORIG_LIVE0;
    if (shm_magic == ZVP_COLOR_MAGIC) {
        if (hooked) return code_is_ours(mfd) == 1 ? 0 : -26; /* installed (and really this code) */
        if (!stock) return -20;                       /* our SHM, but vtables belong to someone else */
        int ours = code_is_ours(mfd);
        if (ours < 0) return -21;
        if (!ours) {
            int prev = code_is_prev(mfd);
            if (prev == 1) log_line("kit_upgrade", A7M3_PREV_BLOB_SIZE);
            else if (stale_kit(mfd) != 1) return -22; /* magic without a kit of ours: not ours to reuse */
        }
        log_line("rehook_after_warmboot", vt_a[0]);
    } else {
        if (hooked) return -23;                       /* thunks live but SHM gone: inconsistent */
        uint32_t first_nz = 0u, max_bits = 0u;
        int zero = region_is_free(mfd, &first_nz, &max_bits);
        if (zero < 0) return -24;
        if (!zero) {
            uint32_t why = 0u, at = 0u;
            int cold = region_is_cold_boot(mfd, &why, &at);
            if (cold == 1) {
                log_line("cold_boot_ram", at);            /* span hash; install proceeds as on fill */
                goto region_ok;
            }
            if (FS3D_STATE->install_err != 25u) log_line("cold_reject", (why << 28) | (at & 0x0fffffffu));
        }
        if (!zero) {
            if (FS3D_STATE->install_err != 25u) {                                   /* once */
                log_line("region_busy", first_nz);
                log_words(mfd, first_nz);                 /* the first blocking data, in context */
                log_words(mfd, ZVP_COLOR_SHM_PA);         /* start of the kit window */
                log_words(mfd, 0x048a0000u);              /* middle of the tail..limit area */
                log_words(mfd, 0x0481c000u);              /* first page after `tail` */
            }
            return -25;
        }
        log_line("fill_maxbits", max_bits);
    }
region_ok:
    if (phys_read(mfd, ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_EC_DIR_VA), ec_dir, sizeof(ec_dir)) != 0) return -4;

    /* Strict A7 III 4.04 signature verification before writing ANY byte! */
    if (!vt_all_stock(vt_a, vt_b) || ec_dir[0] != A7M3_ORIG_EC0) {
        log_line("sig_fail_a0", vt_a[0]);
        log_line("sig_fail_b2", vt_b[2]);
        log_line("sig_fail_ec0", ec_dir[0]);
        return -5;
    }

    /* 1. Zero the 16 KiB SHM window (PA ZVP_COLOR_SHM_PA = 0x04860000) */
    {
        uint32_t zeros[64];
        for (uint32_t i = 0u; i < 64u; i++) zeros[i] = 0u;
        for (uint32_t off = 0u; off < ZVP_COLOR_SHM_SIZE; off += sizeof(zeros)) {
            if (phys_write(mfd, ZVP_COLOR_SHM_PA + off, zeros, sizeof(zeros)) != 0) return -6;
        }
    }

    /* 2. Write the LIRO hook code blob (PA ZVP_COLOR_CODE_PA = 0x04864000) */
    if (phys_write(mfd, ZVP_COLOR_CODE_PA, A7M3_COLOR_BLOB, A7M3_COLOR_BLOB_SIZE) != 0) return -7;

    /* 3. Populate orig_cap_fn[7], orig_live_fn[11], orig_ec_dir[72] in SHM */
    uint32_t orig_cap[ZVP_COLOR_CAP_HOOK_CNT] = {
        vt_a[0], vt_a[1], vt_a[2], vt_a[3], vt_a[5], vt_a[6], vt_a[7]
    };
    uint32_t orig_live[ZVP_COLOR_LIVE_HOOK_CNT] = {
        vt_b[2], vt_b[3], vt_b[4], vt_b[6], vt_b[8], vt_b[10],
        vt_b[11], vt_b[16], vt_b[17], vt_b[22], vt_b[1],
        /* E0870: the six states FS3D left out; B[0] runs for pipeline modes 0x400..0x402 */
        vt_b[0], vt_b[12], vt_b[13], vt_b[14], vt_b[15], vt_b[20]
    };
    if (phys_write(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, orig_cap_fn),
                   orig_cap, sizeof(orig_cap)) != 0) return -8;
    if (phys_write(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, orig_live_fn),
                   orig_live, sizeof(orig_live)) != 0) return -9;
    if (phys_write(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, orig_ec_dir),
                   ec_dir, sizeof(ec_dir)) != 0) return -10;

    /* Publish proto_ver = 1, mode = BYPASS, magic = "ZPCL" */
    uint32_t hdr_words[5] = { ZVP_COLOR_MAGIC, ZVP_COLOR_PROTO_VER, ZVP_COLOR_MODE_BYPASS, 0u, 0u };
    if (phys_write(mfd, ZVP_COLOR_SHM_PA, hdr_words, sizeof(hdr_words)) != 0) return -11;

    /* Read back before touching any vtable: the window must hold exactly what was written. */
    {
        uint32_t back[5];
        int ok = code_is_ours(mfd);
        if (ok != 1 || phys_read(mfd, ZVP_COLOR_SHM_PA, back, sizeof(back)) != 0) {
            log_line("readback_fail", 1u);
            return -12;
        }
        for (uint32_t i = 0u; i < 5u; i++)
            if (back[i] != hdr_words[i]) { log_line("readback_fail", 2u + i); return -12; }
    }

    /* 4. Patch VTable A & VTable B to point to our LIRO thunks */
    vt_a[0] = hdr->cap_thunks[0];
    vt_a[1] = hdr->cap_thunks[1];
    vt_a[2] = hdr->cap_thunks[2];
    vt_a[3] = hdr->cap_thunks[3];
    /* vt_a[4] skipped (passthrough copy helper) */
    vt_a[5] = hdr->cap_thunks[4];
    vt_a[6] = hdr->cap_thunks[5];
    vt_a[7] = hdr->cap_thunks[6];

    vt_b[1]  = hdr->live_thunks[10];
    vt_b[2]  = hdr->live_thunks[0];
    vt_b[3]  = hdr->live_thunks[1];
    vt_b[4]  = hdr->live_thunks[2];
    vt_b[5]  = hdr->live_thunks[2];
    vt_b[6]  = hdr->live_thunks[3];
    vt_b[7]  = hdr->live_thunks[2];
    vt_b[8]  = hdr->live_thunks[4];
    vt_b[9]  = hdr->live_thunks[4];
    vt_b[10] = hdr->live_thunks[5];
    vt_b[11] = hdr->live_thunks[6];
    vt_b[16] = hdr->live_thunks[7];
    vt_b[17] = hdr->live_thunks[8];
    vt_b[18] = hdr->live_thunks[5];
    vt_b[19] = hdr->live_thunks[1];
    vt_b[21] = hdr->live_thunks[2];
    vt_b[22] = hdr->live_thunks[9];
    vt_b[0]  = hdr->live_thunks[11];
    vt_b[12] = hdr->live_thunks[12];
    vt_b[13] = hdr->live_thunks[13];
    vt_b[14] = hdr->live_thunks[14];
    vt_b[15] = hdr->live_thunks[15];
    vt_b[20] = hdr->live_thunks[16];

    if (phys_write(mfd, ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_CC_VTABLE_A_VA), vt_a, sizeof(vt_a)) != 0) return -12;
    if (phys_write(mfd, ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_CC_VTABLE_B_VA), vt_b, sizeof(vt_b)) != 0) return -13;

    log_line("hook_installed", A7M3_COLOR_BLOB_SIZE);
    return 0;
}

/* ---------------- Apply 3D LUT Look via Ping-Pong SHM ---------------- */

static void apply_3d_look(uint32_t idx) {
    if (idx >= FS3D_TOTAL_SLOTS) return;
    int mfd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
    if (mfd < 0) {
        log_line("mem_open_err", (uint32_t)(-mfd));
        return;
    }
    if (FS3D_STATE->pmap_due) {
        FS3D_STATE->pmap_due = 0u;
        log_page_map(mfd);
    }
    int irc = ensure_liro_hook_installed(mfd);
    if (irc != 0) {
        if (FS3D_STATE->install_err != (uint32_t)(-irc)) log_line("install_refused", (uint32_t)(-irc));
        FS3D_STATE->install_err = (uint32_t)(-irc);
        FS3D_STATE->hook_ready = 0u;
        sc3(6, mfd, 0, 0);
        return;
    }
    FS3D_STATE->install_err = 0u;
    FS3D_STATE->hook_ready = 1u;

    if (idx == 0u) {
        /* Bypass -> LIRO hook cleanly restores stock EC_DIR, 3x3 matrix, coef8, and 3D LUT */
        uint32_t mode = ZVP_COLOR_MODE_BYPASS;
        phys_write(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, mode), &mode, 4u);
        sc3(6, mfd, 0, 0);
        return;
    }

    const uint8_t *e = g_zvp_zplook_default_blob + ZPLOOK_HDR_BYTES + (idx - 1u) * ZPLOOK_ENTRY_BYTES;

    uint32_t cur_bank = 0u, cur_gen = 0u;
    phys_read(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, active_bank), &cur_bank, 4u);
    phys_read(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, generation), &cur_gen, 4u);
    uint32_t next_bank = (cur_bank ^ 1u) & 1u;
    uint32_t next_gen = cur_gen + 1u;
    if (next_gen == 0u) next_gen = 1u;

    zvp_color_bank_t bank;
    {
        uint8_t *bp = (uint8_t *)&bank;
        for (uint32_t i = 0u; i < sizeof(bank); i++) bp[i] = 0u;
    }
    bank.generation = next_gen;
    bank.ch_mask = rd_le32(e + 112u);
    /* Force live LUT write on bank switch; disable dyn_chroma until 6500K ref is calibrated on A7 III */
    bank.flags = (rd_le32(e + 116u) & ~ZVP_COLOR_FLAG_DYN_CHROMA) | ZVP_COLOR_FLAG_FORCE_LUT_WRITE;

    for (uint32_t i = 0u; i < 9u; i++) {
        bank.photo_mat3x3[i] = rd_le16s(e + 120u + i * 2u);
        bank.live_mat3x3[i]  = rd_le16s(e + 138u + i * 2u);
    }
    for (uint32_t i = 0u; i < 8u; i++) {
        bank.photo_coef8[i] = rd_le16s(e + 156u + i * 2u);
        bank.live_coef8[i]  = rd_le16s(e + 172u + i * 2u);
    }
    bank.lut_blend_y   = e[188];
    bank.lut_blend_c   = e[189];
    bank.lut_mode_flag = e[190];
    bank.reserved0     = 0u;

    for (uint32_t i = 0u; i < 405u; i++) {
        bank.lut3d_hw[i] = rd_le32(e + 192u + i * 4u);
    }

    /* Convert ZPLOOK01 uint32_t y[96] + uint8_t exps[9] -> A7 III 4.04 uint16_t[109] (bit_depth=7) */
    for (uint32_t i = 0u; i < 96u; i++) {
        uint32_t y0 = rd_le32(e + 1812u + i * 4u);
        uint32_t y1 = rd_le32(e + 2196u + i * 4u);
        bank.ec_rec_sub0.y[i] = (uint16_t)(y0 > 65535u ? 65535u : y0);
        bank.ec_rec_sub1.y[i] = (uint16_t)(y1 > 65535u ? 65535u : y1);
    }
    for (uint32_t i = 0u; i < 9u; i++) {
        bank.ec_rec_sub0.exps[i] = (uint16_t)e[2580u + i];
        bank.ec_rec_sub1.exps[i] = (uint16_t)e[2589u + i];
    }
    bank.ec_rec_sub0.bit_depth = 7u;
    bank.ec_rec_sub0.flag0     = 0u;
    bank.ec_rec_sub0.flag1     = 1u;
    bank.ec_rec_sub0.flag2     = 1u;

    bank.ec_rec_sub1.bit_depth = 7u;
    bank.ec_rec_sub1.flag0     = 0u;
    bank.ec_rec_sub1.flag1     = 0u;
    bank.ec_rec_sub1.flag2     = 1u;

    uint32_t bank_pa = ZVP_COLOR_SHM_PA +
                       __builtin_offsetof(zvp_color_shm_t, banks) +
                       next_bank * (uint32_t)sizeof(zvp_color_bank_t);
    phys_write(mfd, bank_pa, &bank, sizeof(bank));

    /* Atomically flip active_bank, generation, and mode = ACTIVE */
    uint32_t ctrl[3] = { ZVP_COLOR_MODE_ACTIVE, next_bank, next_gen };
    phys_write(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, mode), ctrl, sizeof(ctrl));
    sc3(6, mfd, 0, 0);
}

/* ---------------- OSD banner (A7 III 4.04 640x480 RGBA4444) ---------------- */

static uint32_t parse_hex(const char *p, int *len) {
    uint32_t v = 0;
    int i = 0;
    for (;;) {
        char c = p[i];
        uint32_t d;
        if (c >= '0' && c <= '9') d = (uint32_t)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (uint32_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (uint32_t)(c - 'A' + 10);
        else break;
        v = (v << 4) | d;
        i++;
    }
    *len = i;
    return v;
}

static void find_osd_maps(volatile struct fs3d_state *s) {
    /* Re-find the camera's OSD maps on every call: switching to movie and back can unmap/move them,
     * and a cached address then points at nothing (crash on OFF after a movie round trip, 2026-12-07).
     * Our own /dev/mem maps stay valid and are kept. */
    if (!(s->osd_mapped & 1u)) s->osd_a = 0u;
    if (!(s->osd_mapped & 2u)) s->osd_b = 0u;
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd >= 0) {
        char buf[2048];
        int fill = 0;
        for (;;) {
            int r = (int)sc3(3, fd, (long)(buf + fill), (long)(sizeof(buf) - 1u - (unsigned)fill));
            if (r <= 0) break;
            fill += r;
            buf[fill] = '\0';
            int pos = 0;
            for (int i = 0; i < fill; i++) {
                if (buf[i] != '\n') continue;
                buf[i] = '\0';
                const char *line = buf + pos;
                int n1 = 0;
                uint32_t lo = parse_hex(line, &n1);
                if (n1 > 0 && line[n1] == '-') {
                    for (int k = n1; line[k]; k++) {
                        if (line[k] == '2' && line[k+1] == '2' && line[k+2] == 'a' &&
                            line[k+3] == '8' && line[k+4] == '0' && line[k+5] == '0' &&
                            line[k+6] == '0' && line[k+7] == '0') s->osd_a = lo;
                        if (line[k] == '2' && line[k+1] == '2' && line[k+2] == 'b' &&
                            line[k+3] == '1' && line[k+4] == '6' && line[k+5] == '0' &&
                            line[k+6] == '0' && line[k+7] == '0') s->osd_b = lo;
                    }
                }
                pos = i + 1;
            }
            if (pos == 0 && fill == (int)sizeof(buf) - 1) fill = 0;
            else {
                int rem = fill - pos;
                for (int i = 0; i < rem; i++) buf[i] = buf[pos + i];
                fill = rem;
            }
        }
        sc3(6, fd, 0, 0);
    }
    if (!s->osd_a || !s->osd_b) {
        int mfd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
        if (mfd >= 0) {
            if (!s->osd_a) {
                long m = sc6(192, 0, (long)OSD_BYTES, 3, 1, mfd, (long)(OSD_A_PA >> 12));
                if (!(m < 0 && m > -4096)) { s->osd_a = (uint32_t)m; s->osd_mapped |= 1u; }
            }
            if (!s->osd_b) {
                long m = sc6(192, 0, (long)OSD_BYTES, 3, 1, mfd, (long)(OSD_B_PA >> 12));
                if (!(m < 0 && m > -4096)) { s->osd_b = (uint32_t)m; s->osd_mapped |= 2u; }
            }
            sc3(6, mfd, 0, 0);
        }
    }
}

/* Banner rows of this OSD map still mapped in this process? msync(MS_ASYNC) (144 on ARM EABI) returns
 * -ENOMEM only when part of the range is not mapped (camera 2026-12-07: mincore rejected the live map, so
 * no banner). Any other error means "cannot tell" and counts as mapped (the pre-check behaviour). */
static long osd_chk(uint32_t addr) {
    uint32_t lo = (addr + A7B_ROW0_BYTES) & ~0xfffu;
    uint32_t hi = (addr + A7B_ROW1_BYTES - 1u) & ~0xfffu;
    return sc3(144, (long)lo, (long)(hi - lo + 0x1000u), 1 /* MS_ASYNC */);
}

static int osd_ok(uint32_t addr) {
    return addr && osd_chk(addr) != -12;
}

/* Display names + brand for slots 0..56 (fixed-size strings: no pointer table, so no relocations). */
#define FS3D_BRAND_N 9u
static const char k_brand[FS3D_BRAND_N][20] = {
    "STOCK", "SONY CREATIVE LOOK", "FUJIFILM", "RICOH GR", "LUMIX", "PENTAX", "LEICA", "ARRI", "HASSELBLAD",
};
static const struct { uint8_t brand; char name[23]; } k_look[FS3D_TOTAL_SLOTS] = {
    {0, "Off (Sony colour)"},
    {1, "Standard (ST)"}, {1, "Vivid (VV)"}, {1, "Vivid 2 (VV2)"}, {1, "Neutral (NT)"}, {1, "Portrait (PT)"},
    {1, "Film (FL)"}, {1, "Film 2 (FL2)"}, {1, "Film 3 (FL3)"}, {1, "Instant (IN)"}, {1, "Soft High-key (SH)"},
    {1, "Black & White (BW)"}, {1, "Sepia (SE)"},
    {2, "Provia"}, {2, "Velvia"}, {2, "Astia"}, {2, "Classic Chrome"}, {2, "Pro Neg. Std"}, {2, "Pro Neg. Hi"},
    {2, "Eterna"}, {2, "Reala Ace"}, {2, "Classic Neg."}, {2, "Nostalgic Neg."}, {2, "Eterna Bleach Bypass"},
    {3, "Standard"}, {3, "Vivid"}, {3, "Positive Film"}, {3, "Negative Film"}, {3, "Monotone"},
    {3, "Soft Monotone"}, {3, "Hard Monotone"},
    {4, "Classic Neo"}, {4, "Leica Monochrome"}, {4, "Monochrome D"}, {4, "Monochrome S"}, {4, "Cinelike D2"},
    {4, "Cinelike V2"}, {4, "Flat"},
    {5, "Bright"}, {5, "Landscape"}, {5, "Natural"}, {5, "Portrait"}, {5, "Vibrant"},
    {6, "M8"},
    {7, "Neutral"}, {7, "Bleach"}, {7, "Eastman"}, {7, "Eastman RM"}, {7, "Eterna"}, {7, "Ice Blue"},
    {7, "Jamaica"}, {7, "Tungsten"}, {7, "Vision"}, {7, "Vision Teal"},
    {8, "Natural"}, {8, "HNCS X2D"}, {8, "HNCS"},
};

static void paint_banner(uint32_t addr, const a7_banner_t *b) {
    if (!osd_ok(addr)) return;
    if (b) a7_banner_draw((volatile uint16_t *)addr, b);
    else a7_banner_clear((volatile uint16_t *)addr);
}

static int append_uint(char *buf, int n, uint32_t v) {
    char tmp[10];
    int k = 0;
    do {
        uint32_t q = 0;
        while (v >= 10u) { v -= 10u; q++; }
        tmp[k++] = (char)('0' + (int)v);
        v = q;
    } while (v && k < 10);
    while (k > 0) buf[n++] = tmp[--k];
    return n;
}

static void paint_all(volatile struct fs3d_state *s, const a7_banner_t *b) {
    paint_banner(s->osd_a, b);
    paint_banner(s->osd_b, b);
    for (uint32_t i = 0u; i < 2u; i++) paint_banner(a7s_live(&s->scan, i), b);
}

static void draw_banner(volatile struct fs3d_state *s) {
    if (s->idx >= FS3D_TOTAL_SLOTS) return;
    char cap[64], name[40];
    int n = 0;
    a7_banner_t b;
    if (s->pp_block) {
        /* Picture Profile active (E0869): nothing applied. Fields assigned one by one (no relocated
         * .data.rel.ro initialiser). */
        b.caption = A7PP_MSG_CAP;
        __asm__("" : "+m"(b));
        b.name = A7PP_MSG_NAME;
        b.pos = 0u;
        b.total = 0u;
        b.accent = A7B_RED;
        paint_all(s, &b);
        return;
    }
    if (s->install_err) {
        /* Hook refused (RTOS RAM in use or foreign vtables): looks are NOT applied. */
        const char *t = "FILM SIMS 3D \x04 ERROR ";
        for (int i = 0; t[i]; i++) cap[n++] = t[i];
        n = append_uint(cap, n, s->install_err);
        cap[n] = '\0';
        const char *m = "Looks not installed";
        for (n = 0; m[n]; n++) name[n] = m[n];
        name[n] = '\0';
        b.accent = A7B_RED;
        b.pos = 0u;
    } else {
        const char *br = k_brand[k_look[s->idx].brand];
        if (s->idx) {
            for (int i = 0; br[i]; i++) cap[n++] = br[i];
            cap[n++] = ' '; cap[n++] = '\x04'; cap[n++] = ' ';
            n = append_uint(cap, n, s->idx);
            cap[n++] = ' '; cap[n++] = '/'; cap[n++] = ' ';
            n = append_uint(cap, n, ZPLOOK_COUNT);
        } else {
            const char *t = "FILM SIMS 3D \x04 OFF";
            for (int i = 0; t[i]; i++) cap[n++] = t[i];
        }
        cap[n] = '\0';
        if (s->hk_msg) {
            const char *h = "PRESET KEY \x04 ";
            n = 0;
            for (int i = 0; h[i]; i++) cap[n++] = h[i];
            n = a7k_name_put(cap, n, a7k_eff(s->hk));
            cap[n] = '\0';
        }
        const char *nm = k_look[s->idx].name;
        for (n = 0; nm[n] && n < 39; n++) name[n] = nm[n];
        name[n] = '\0';
        b.accent = A7B_ORANGE;
        b.pos = s->idx;
    }
    b.caption = cap;
    b.name = name;
    b.total = ZPLOOK_COUNT;
    paint_all(s, &b);
}

static void clear_banner(volatile struct fs3d_state *s) {
    paint_all(s, 0);
}

/* Video diagnostics (E0867, read-only): in movie mode the look and the banner did not show on the camera.
 * Logs every device mapping of this process ("map " + the /proc/self/maps line) so a movie-mode log shows
 * which OSD planes the camera uses there, at most MAPS_DIAG_MAX lines per call. */
#define MAPS_DIAG_MAX 48
static void maps_diag(void) {
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return;
    char buf[1024];
    int fill = 0, logged = 0;
    for (;;) {
        int r = (int)sc3(3, fd, (long)(buf + fill), (long)(sizeof(buf) - 1u - (unsigned)fill));
        if (r <= 0) break;
        fill += r;
        int pos = 0;
        for (int i = 0; i < fill; i++) {
            if (buf[i] != '\n') continue;
            int dev = 0;
            for (int k = pos; k + 4 < i; k++)
                if (buf[k] == '/' && buf[k+1] == 'd' && buf[k+2] == 'e' && buf[k+3] == 'v' && buf[k+4] == '/') { dev = 1; break; }
            if (dev && logged < MAPS_DIAG_MAX) {
                char line[120];
                int n = 0;
                line[n++] = 'm'; line[n++] = 'a'; line[n++] = 'p'; line[n++] = ' ';
                for (int k = pos; k <= i && n < (int)sizeof(line) - 1; k++) line[n++] = buf[k];
                if (line[n - 1] != '\n') line[n++] = '\n';
                log_raw(line, n);
                logged++;
            }
            pos = i + 1;
        }
        if (pos == 0) fill = 0;              /* over-long line: drop it */
        else {
            int rem = fill - pos;
            for (int i = 0; i < rem; i++) buf[i] = buf[pos + i];
            fill = rem;
        }
    }
    sc3(6, fd, 0, 0);
}

/* Colour-hook hit counters (read-only): live = CC_MonLV calls, cap = CC_Cap calls. In movie mode these
 * show whether the hooked colour objects run at all. */
static void hits_diag(void) {
    int mfd = (int)sc3(5, (long)"/dev/mem", 0x101000 /* O_RDONLY|O_SYNC */, 0);
    if (mfd < 0) return;
    uint32_t v = 0u;
    if (phys_read(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, live_hits), &v, 4u) == 0) log_line("hits_live", v);
    if (phys_read(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, cap_hits), &v, 4u) == 0) log_line("hits_cap", v);
    /* Which hooked vtable entries ran (bit i = live_thunks[i] / cap_thunks[i] has hits, E0869): in movie
     * mode this tells whether the movie pipeline uses the hooked CC objects at all. */
    uint32_t lh[ZVP_COLOR_LIVE_HOOK_CNT], ch[ZVP_COLOR_CAP_HOOK_CNT], lm = 0u, cm = 0u;
    if (phys_read(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, live_hook_hits), lh, sizeof(lh)) == 0 &&
        phys_read(mfd, ZVP_COLOR_SHM_PA + __builtin_offsetof(zvp_color_shm_t, cap_hook_hits), ch, sizeof(ch)) == 0) {
        for (uint32_t i = 0u; i < ZVP_COLOR_LIVE_HOOK_CNT; i++) if (lh[i]) lm |= 1u << i;
        for (uint32_t i = 0u; i < ZVP_COLOR_CAP_HOOK_CNT; i++) if (ch[i]) cm |= 1u << i;
        log_line("hits_mask", (cm << 24) | lm);   /* live bits 0..16 (17 slots), cap bits 24..30 */
    }
    sc3(6, mfd, 0, 0);
}

/* ---------------- Banner keeper thread ----------------
 * On the shooting screen the camera repaints its OSD plane a few seconds after every key
 * (measured in QEMU on 4.04: the banner survives ~2-3 s at 0x22a80000, then is wiped), so a
 * banner drawn only from the key handler disappears. While armed, a small thread checks four
 * edge pixels every 50 ms and redraws the banner only when the camera has painted over it.
 * It exits as soon as the mod is disarmed (lock, MENU, OFF); off() waits for it. */
#define KEEPER_STACK    0x10000u
#define KEEPER_POLL_NS  50000000L

static int banner_intact(uint32_t addr) {
    if (!osd_ok(addr)) return 1;
    return a7_banner_intact((volatile const uint16_t *)addr);
}

/* Auto-lock: while armed, a key press the mod does not use, or AUTOLOCK_TICKS keeper ticks (~10 s) without a
 * d-pad press, locks the current look (same as Enter: banner off, look kept). The armed state crashed the
 * camera in M mode (HANDOFF 4.17); locked never did. */
#define AUTOLOCK_TICKS 200u
#define PP_MSG_TICKS   80u   /* the Picture Profile warning stays ~4 s */
#define EVT_TRACE_MAX 128u
static void auto_lock(volatile struct fs3d_state *s, const char *why, uint32_t v) {
    if (!s->armed) return;
    s->armed = 0u;
    s->skip_first_menu = 0u;
    s->hk_msg = 0u;
    clear_banner(s);
    log_line(why, v);
}

static int keeper_should_run(volatile struct fs3d_state *s) {
    return s->magic == FS3D_MAGIC && s->armed;
}

static void fs3d_keeper(void) {
    volatile struct fs3d_state *s = FS3D_STATE;
    uint32_t all[2] = {0xffffffffu, 0xffffffffu};
    sc6(175, 0 /* SIG_BLOCK */, (long)all, 0, 8, 0, 0); /* process signals never land on this thread */
    for (;;) {
        while (keeper_should_run(s)) {
            a7s_poll(&s->scan);
            if (!banner_intact(s->osd_a) || !banner_intact(s->osd_b) ||
                !banner_intact(a7s_live(&s->scan, 0)) || !banner_intact(a7s_live(&s->scan, 1))) {
                draw_banner(s);
                if (!keeper_should_run(s)) clear_banner(s); /* disarmed while drawing */
            }
            long ts[2] = {0, KEEPER_POLL_NS};
            sc3(162, (long)ts, 0, 0);
            if (keeper_should_run(s)) {
                ++s->idle;
                if (s->idle % 20u == 0u) {
                    log_line("sec", s->idle / 20u);   /* trace timing marker, ~1 s */
                    if (s->hook_ready && s->idle % 60u == 0u) hits_diag();
                }
                if (s->pp_block && s->idle >= PP_MSG_TICKS) auto_lock(s, "pp_msg_end", s->pp_raw);
                if (s->idle >= AUTOLOCK_TICKS) auto_lock(s, "autolock_idle", s->idx);
            }
        }
        s->keeper = 0u;
        __sync_synchronize();
        /* Re-armed between the loop test and the store above: keep running unless a new keeper took over. */
        if (!keeper_should_run(s) || !__sync_bool_compare_and_swap(&s->keeper, 0u, 1u)) break;
    }
}

static void keeper_start(volatile struct fs3d_state *s) {
    if (!s->osd_a && !s->osd_b && !s->scan.xva[0] && !s->scan.xva[1]) return;
    if (!s->kstack) {
        long m = sc6(192, 0, (long)KEEPER_STACK, 3 /* RW */, 0x22 /* PRIVATE|ANON */, -1, 0);
        if (m < 0 && m > -4096) { log_line("keeper_nomem", (uint32_t)(-m)); return; }
        s->kstack = (uint32_t)m;
    }
    if (!__sync_bool_compare_and_swap(&s->keeper, 0u, 1u)) return; /* already running */
    long tid = fs3d_spawn_thread(fs3d_keeper, (s->kstack + KEEPER_STACK - 16u) & ~7u);
    if (tid < 0) { s->keeper = 0u; log_line("keeper_err", (uint32_t)(-tid)); return; }
    log_line("keeper_on", (uint32_t)tid);
}

static void keeper_wait(volatile struct fs3d_state *s) {
    for (int i = 0; i < 40 && s->keeper; i++) {   /* <= 400 ms; the thread polls every 50 ms */
        long ts[2] = {0, 10000000L};
        sc3(162, (long)ts, 0, 0);
    }
}

/* ---------------- EventManager::push hook & lifecycle ---------------- */

/* Picture Profile active? Logs the raw read (E0869). Read-only. */
static int pp_check(volatile struct fs3d_state *s) {
    const volatile struct fs3d_vu_api_table *api = &fs3d_vu_api;
    uint32_t raw = a7_pp_read(api->bmu_inst, api->bmu_view, api->bkup_read, api->bkup_attr);
    s->pp_raw = raw;
    log_line("pp", raw);
    return a7_pp_active(raw);
}

/* Open the carousel from live view (preset key) without applying anything: OK keeps the look as today.
 * With a Picture Profile active it shows the warning card instead. */
static void open_picker(volatile struct fs3d_state *s, uint32_t why) {
    s->skip_first_menu = 0u;
    s->idle = 0u;
    s->mode_evt = 0u;
    s->away = 0u;
    s->hk_msg = 0u;
    find_osd_maps(s);
    a7s_poll(&s->scan);
    s->pp_block = (uint32_t)pp_check(s);
    __sync_synchronize();
    s->armed = 1u;
    draw_banner(s);
    keeper_start(s);
    log_line(s->pp_block ? "hk_open_pp" : "hk_open", why);
}

/* Candidate keys (C1/C2/C3/AEL/Fn) while the carousel is open. Returns 1 = swallow. */
static uint32_t picker_key(volatile struct fs3d_state *s, uint32_t kc, uint32_t id) {
    if ((kc & 0xfu) == 2u) {                      /* release: ours only if we swallowed its press */
        if (!s->hk_down) return 0u;
        s->hk_down--;
        return 1u;
    }
    if (s->hk_down) {                             /* second id of the same press (C1 pushes two) */
        if (s->hk_down < 4u) s->hk_down++;
        return 1u;
    }
    s->hk_down = 1u;
    uint32_t k = kc >> 4;
    if (k == A7K_C1 && a7k_eff(s->hk) != A7K_C1) k = A7K_C1D;   /* C1 in the carousel = C1 DOBLE */
    if (s->pp_block) { auto_lock(s, "pp_msg_key", id); return 1u; }
    if (k == A7K_FN) {
        s->hk = A7K_OFF + 1u;
    } else if (k == a7k_eff(s->hk)) {
        s->armed = 0u;                            /* the preset key closes the carousel, like Center */
        s->skip_first_menu = 0u;
        s->hk_msg = 0u;
        clear_banner(s);
        log_line("hk_close", s->idx);
        return 1u;
    } else {
        s->hk = k + 1u;
    }
    s->hk_msg = 1u;
    draw_banner(s);
    log_line("hk_set", a7k_eff(s->hk));
    return 1u;
}

/* Key filter, called by fs3d_hook_entry (trampoline .S) from inside EventManager::push at +0x14.
 * Returns 1 to swallow the event (push returns 0 without queueing it), 0 to let push continue. */
uint32_t fs3d_event_filter(void *ev) {
    volatile struct fs3d_state *s = FS3D_STATE;
    if (s->magic == FS3D_MAGIC && ev) {
        uint32_t id = *(const volatile uint32_t *)((uintptr_t)ev + 4u);
        if (s->evt_n < EVT_TRACE_MAX) {
            /* Diagnostic: the first time each event ID is seen while armed (finds the mode-dial ID
             * among the camera's steady background events). */
            uint32_t k = 0u;
            while (k < s->evt_n && s->evt_seen[k] != id) k++;
            if (k == s->evt_n) {
                s->evt_seen[k] = id;
                s->evt_n = k + 1u;
                log_line("evt", id);
            }
        }
        uint32_t kc = a7k_decode(id);
        if (!kc && (id & 0xffff000fu) == 0x15010002u) {   /* another key: no press pending */
            s->hk_down = 0u;
            s->c4_down = 0u;
            if (s->c1_ph < 3u) s->c1_ph = 0u;
        }
        if (s->c1_ph >= 3u && (kc >> 4) == A7K_C1) {
            /* rest of a C1 double press: first release -> half-press release, the other ids swallowed */
            uint32_t r = a7k_c1_double(&s->c1_ph, &s->c1_t0, kc);
            if (r == 3u) {
                *(volatile uint32_t *)((uintptr_t)ev + 4u) = A7K_HALF_REL;
                return 0u;
            }
            if (r == 4u) return 1u;
            return 0u;
        }
        if (!s->armed) {
            if (s->swallow_enter_rel && id == KEY_ENTER_REL) {
                s->swallow_enter_rel = 0u;
                return 1u;
            }
            if (kc && s->hk_down) {                   /* rest of a press we swallowed */
                if ((kc & 0xfu) == 2u) s->hk_down--;
                else if (s->hk_down < 4u) s->hk_down++;
                return 1u;
            }
            uint32_t hk = a7k_eff(s->hk);
            if (hk == A7K_C1D && !s->away) {
                /* C1 twice: the 1st press keeps its stock action, the 2nd becomes a half-press (back to the
                 * viewfinder from the screen the 1st one opened) and opens the carousel */
                uint32_t r = a7k_c1_double(&s->c1_ph, &s->c1_t0, kc);
                if (r == 2u) {
                    *(volatile uint32_t *)((uintptr_t)ev + 4u) = A7K_HALF_PRESS;
                    open_picker(s, id);
                    /* Leaving the screen the 1st press opened posts several 0x11012xxx (QEMU p28f after the
                     * Fn menu: 0x11012001, 0x11012008, 0x11012009): for A7K_DIAL_GRACE_MS they only move the
                     * baseline. A real dial turn still posts 0x15070050 first, which locks. */
                    s->mode_evt = 0u;
                    s->dial_grace = a7k_now_ms() | 1u;
                    log_line("c1_double", s->idx);
                    return 0u;
                }
                if (r) return 0u;
            }
            if (hk == A7K_C4L && !s->away) {
                /* C4 held: the press reaches the camera, the release opens the carousel after A7K_HOLD_MS */
                uint32_t r = a7k_c4_hold(&s->c4_down, &s->c4_t0, kc);
                if (r == 2u) {
                    open_picker(s, id);
                    return 1u;
                }
                if (r == 1u) return 0u;
            }
            if (kc == ((hk << 4) | 1u) && hk != A7K_OFF && hk != A7K_FN && hk != A7K_C4L && !s->away) {
                s->hk_down = 1u;
                open_picker(s, id);
                return 1u;
            }
            s->away = a7k_track_away(s->away, id);
            return 0u;
        }
        if ((id & 0xfffff000u) == 0x11012000u) {
            /* Mode dial (camera log 2026-12-07): every arm posts one 0x11012xxx (M: 0x11012002); turning the
             * dial posts a different one right after 0x15070050. Switching to movie while armed restarted
             * the camera, so a changed dial position locks at once. */
            if (!s->mode_evt || (s->dial_grace && a7k_now_ms() - (s->dial_grace & ~1u) < A7K_DIAL_GRACE_MS))
                s->mode_evt = id;
            else if (id != s->mode_evt) auto_lock(s, "autolock_dial", id);
        } else if (id == 0x15070050u) {
            /* First event of a mode-dial turn, before the 0x11012xxx position event. */
            auto_lock(s, "autolock_dial", id);
        }
        if (!s->armed) return 0u;
        if (id == KEY_LEFT_PRESS || id == KEY_RIGHT_PRESS || id == KEY_UP_PRESS || id == KEY_DOWN_PRESS)
            s->idle = 0u;
        if (id == KEY_CORE_MENU_POST && s->skip_first_menu) {
            /* core.bin posts 0x15010102 right after starting the action to close MENU, but the
             * A7 III 4.04 MENU key is 0x15010112. Retag only that first post (skip_first_menu is
             * set by on() and the core posts synchronously after it); later 0x15010102 events are
             * a real C4 press (candidate key C4 LARGO in the carousel). Never a disarm. */
            *(volatile uint32_t *)((uintptr_t)ev + 4u) = KEY_MENU_EVENT;
            log_line("menu_close", s->idx);
            s->skip_first_menu = 0u;
            return 0u;
        }
        if (id == KEY_CORE_MENU_POST) s->skip_first_menu = 0u;   /* a real C4 press: candidate key below */
        if (id == KEY_MENU_EVENT) {
            s->skip_first_menu = 0u;
            s->armed = 0u;
            clear_banner(s);
            s->away = A7K_AWAY_MENU;                  /* MENU is opening: the preset key acts as stock there */
            log_line("menu_disarm", s->idx);
            return 0u;
        }
        if (kc) return picker_key(s, kc, id);
        if (s->pp_block) {
            /* Warning card: Center or the d-pad only dismiss it (no look applied); any other key press
             * dismisses it and reaches the camera. */
            if (id == KEY_ENTER_PRESS || id == KEY_LEFT_PRESS || id == KEY_RIGHT_PRESS ||
                id == KEY_UP_PRESS || id == KEY_DOWN_PRESS) {
                auto_lock(s, "pp_msg_key", id);
                if (id == KEY_ENTER_PRESS) s->swallow_enter_rel = 1u;
                return 1u;
            }
            if ((id & 0xffff000fu) == 0x15010002u) {
                auto_lock(s, "pp_msg_key", id);
                s->away = a7k_track_away(0u, id);
            }
            return 0u;
        }
        if (id == KEY_LEFT_PRESS) {
            s->skip_first_menu = 0u;
            s->idx = (s->idx == 0u) ? (FS3D_TOTAL_SLOTS - 1u) : (s->idx - 1u);
            s->hk_msg = 0u;
            apply_3d_look(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("look", s->idx);
            return 1u;
        }
        if (id == KEY_RIGHT_PRESS) {
            s->skip_first_menu = 0u;
            s->idx = (s->idx + 1u >= FS3D_TOTAL_SLOTS) ? 0u : (s->idx + 1u);
            s->hk_msg = 0u;
            apply_3d_look(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("look", s->idx);
            return 1u;
        }
        if (id == KEY_UP_PRESS) {
            s->skip_first_menu = 0u;
            s->idx = (s->idx >= 5u) ? (s->idx - 5u) : (FS3D_TOTAL_SLOTS - 5u + s->idx);
            s->hk_msg = 0u;
            apply_3d_look(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("look_jump", s->idx);
            return 1u;
        }
        if (id == KEY_DOWN_PRESS) {
            s->skip_first_menu = 0u;
            s->idx = (s->idx + 5u) % FS3D_TOTAL_SLOTS;
            s->hk_msg = 0u;
            apply_3d_look(s->idx);
            s->applied = 1u;
            draw_banner(s);
            log_line("look_jump", s->idx);
            return 1u;
        }
        if (id == KEY_LEFT_REL || id == KEY_RIGHT_REL ||
            id == KEY_UP_REL || id == KEY_DOWN_REL) {
            return 1u;
        }
        if (id == KEY_ENTER_PRESS) {
            s->armed = 0u;
            s->hk_msg = 0u;
            s->swallow_enter_rel = 1u;
            clear_banner(s);
            log_line("lock", s->idx);
            return 1u;
        }
        if (id == 0x15070300u || id == 0x15070190u) {
            draw_banner(s);
        }
        if ((id & 0xffff000fu) == 0x15010002u) {
            /* Any other key press while armed (dials, shutter, REC, other buttons): lock and pass it on.
             * Playback / MENU-like keys leave live view: the preset key acts as stock there. */
            auto_lock(s, "autolock_key", id);
            s->away = a7k_track_away(0u, id);
        }
    }
    return 0u;
}

/* Read-only snapshot of the colour hook's SHM and of every coord it saved stock for (camera 2026-12-08:
 * OFF did not bring the stock colour back; this shows whether the hook ran, captured and restored).
 * when: 'a' = before BYPASS, 'b' = 300 ms after. */
static void shm_diag(char when) {
    int mfd = (int)sc3(5, (long)"/dev/mem", 0x101000 /* O_RDONLY|O_SYNC */, 0);
    if (mfd < 0) return;
    char t[8] = {when, '_', 0, 0, 0, 0, 0, 0};
#define DTAG(a, b2, c) (t[2] = a, t[3] = b2, t[4] = c, t[5] = 0, t)
    uint32_t v = 0u;
    const uint32_t sp = ZVP_COLOR_SHM_PA;
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, mode), &v, 4u);           log_line(DTAG('m','o','d'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, live_hits), &v, 4u);      log_line(DTAG('l','i','v'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, cap_hits), &v, 4u);       log_line(DTAG('c','a','p'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, bypass_hits), &v, 4u);    log_line(DTAG('b','y','p'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, lut3d_writes), &v, 4u);   log_line(DTAG('l','u','t'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, stock_captures), &v, 4u); log_line(DTAG('s','c','p'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, stock_restores), &v, 4u); log_line(DTAG('s','r','s'), v);
    phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, last_coord_out), &v, 4u); log_line(DTAG('l','c','o'), v);
    for (uint32_t i = 0u; i < ZVP_COLOR_STOCK_SAVE_CNT; i++) {
        zvp_color_stock_save_t ss;
        if (phys_read(mfd, sp + __builtin_offsetof(zvp_color_shm_t, stock_save) + i * sizeof(ss), &ss, sizeof(ss)) != 0) break;
        if (!ss.valid) continue;
        log_line(DTAG('s','v','a'), ss.coord_va);
        log_line(DTAG('s','f','l'), (uint32_t)ss.valid | ((uint32_t)ss.dirty << 8) |
                 ((uint32_t)ss.restore_left << 16) | ((uint32_t)ss.lut_en << 24));
        log_line(DTAG('s','p','t'), ss.lut_ptr);
        log_line(DTAG('s','c','0'), (uint32_t)(uint16_t)ss.coef8[0] | ((uint32_t)(uint16_t)ss.coef8[1] << 16));
        if (ss.coord_va >= 0x60000000u && ss.coord_va < 0x70000000u) {
            uint32_t cw[4];   /* coord +0x0C: en/blend y/c/mode, +0x10 bypass_hi, +0x14 ptr, +0x18 write flag */
            if (phys_read(mfd, ZVP_COLOR_VMA_TO_PA(ss.coord_va) + 0x0Cu, cw, sizeof(cw)) == 0) {
                log_line(DTAG('c','e','n'), cw[0]);
                log_line(DTAG('c','p','t'), cw[2]);
                log_line(DTAG('c','w','f'), cw[3]);
            }
            int16_t c2[2];
            if (phys_read(mfd, ZVP_COLOR_VMA_TO_PA(ss.coord_va) + ZVP_CC_OFF_COEF8, c2, sizeof(c2)) == 0)
                log_line(DTAG('c','c','0'), (uint32_t)(uint16_t)c2[0] | ((uint32_t)(uint16_t)c2[1] << 16));
        }
    }
#undef DTAG
    sc3(6, mfd, 0, 0);
}

void fs3d_life(int on) {
    volatile struct fs3d_state *s = FS3D_STATE;
    if (!on) {
        uint32_t was_armed = s->armed;
        s->armed = 0u;
        if (s->hook_ready) shm_diag('a');
        /* Clean bypass when toggled OFF in menu. A session blocked by a Picture Profile never tried to install
         * the kit: then OFF does not install it either (E0869). */
        if (s->hook_ready || s->applied) apply_3d_look(0u);
        s->applied = 0u;
        s->hk_down = 0u;
        keeper_wait(s);
        if (s->hook_ready) {
            long ts[2] = {0, 300000000L};
            sc3(162, (long)ts, 0, 0);
            shm_diag('b');
        }
        if (was_armed) {
            /* Locked mods already cleared their banner; only an armed one draws, and then re-find the
             * maps first so a stale address is never written. */
            find_osd_maps(s);
            clear_banner(s);
        }
        log_line("fs3d_off", was_armed);
        return;
    }
    /* Default to ClassicChrome (idx 16 in default_blob: 0=off, 1..12=M2_*, 13=Provia, 14=Velvia, 15=Astia, 16=ClassicChrome) */
    uint32_t init_idx = (s->magic == FS3D_MAGIC && s->idx < FS3D_TOTAL_SLOTS) ? s->idx : 16u;
    s->magic = 0u;
    __sync_synchronize();
    s->armed = 1u;
    s->skip_first_menu = 1u;
    s->swallow_enter_rel = 0u;
    s->idx = init_idx;
    s->idle = 0u;
    s->evt_n = 0u;
    s->mode_evt = 0u;
    s->pmap_due = 1u;
    s->hk_down = 0u;
    s->hk_msg = 0u;
    s->away = 0u;
    find_osd_maps(s);
    log_line("osd", (s->osd_a & 0xfffff000u) | (s->osd_mapped & 3u)); /* map address; bits 0-1 = own /dev/mem maps */
    log_line("osd_chk", s->osd_a ? (uint32_t)osd_chk(s->osd_a) : 0xffffffffu);
    maps_diag();
    a7s_poll(&s->scan);
    log_line("hk", a7k_eff(s->hk));
    s->pp_block = (uint32_t)pp_check(s);
    if (s->pp_block) {
        log_line("pp_block", s->pp_raw);    /* no look applied, kit not installed, the setting is not touched */
    } else {
        apply_3d_look(s->idx);
        s->applied = 1u;
    }
    s->pmap_due = 0u;
    draw_banner(s);
    __sync_synchronize();
    s->magic = FS3D_MAGIC;
    __sync_synchronize();
    keeper_start(s);
    if (s->hook_ready) hits_diag();
    log_line("fs3d_on", (s->idx << 16) | (s->hook_ready ? 1u : 0u));
    __sync_synchronize();
}
