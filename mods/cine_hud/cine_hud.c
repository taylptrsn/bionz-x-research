/* CineHUD.mod (Phase 1 + Phase 2 + Phase 3) (SMOD v2 + 8-row SMNU, pure BUS1 v3) — taylptrsn
 *
 * Zero-hook, zero-/dev/mem-write, zero-backbuffer dirty-rect OSD compositor for:
 *   - Z0: Full-screen Red REC Tally border (LCD 3x4 px on 640x480; EVF 4 px on active 3:2 0,26..453)
 *   - Z3: HudDock secondary shelf (draws 0 px when dock_pill_mask == 0; LCD 176,396,200,22 / EVF 282,428,120,24)
 *         + passive FLK flicker badge on temporal 9x11 AE OPD score (cfg[3] Auto+FLK / Full+FLK)
 *         + Phase 3 thermal telemetry pill (cfg[7] Batt+Temp/All: verified IMG:Env Tnow/Tenv only;
 *           unresolved battery voltage / card-minutes fields are omitted and logged once)
 *   - Z4: Single-slot Exposure Scope (436,304,128,72) from the linear 9x11 AE OPD ring
 *         (11-Col WFM | Mini 9x11 False Color | Sparse Full-Frame FC | ETTR | Spot IRE)
 *   - Z5: Wake-Up Card (160,124,320,48), 1.5 s after wake/CLOCK_BOOTTIME delta or POWER_OFF edge, S1 dismiss
 *   - Z8: Clean-Finder Portrait Strip (4,64,40,360) / (596,64,40,360) from MMA8452Q UIPC 0x00a30281 op 5
 *         (only when no_disp_info is set; DISP mode source unresolved => fail-closed 0 px)
 *   - Z9: PAR-compensated framelines & mattes (strict dest_alpha == 0 preserve so Sony icons stay above)
 *   - OSD Theme palettes (Stock | High-Con | Astro Red) applied to CineHUD's own overlays
 *   - Telemetry Z3 (cfg[7]): Card-Min remains fail-closed (0 px, log once); Batt+Temp/All draw only
 *         verified IMG:Env thermal Tnow/Tenv (PA 0x04651a40/0x04651a3e, s16 0.01 C, RO 4 KiB page).
 *
 * Render priority tiers (-60 Framelines/Z0, -40 Z4/Z8, -20 Z3/FLK, +80 Z5) execute in that
 * order inside the single MLV2_RENDER_BEFORE subscription at prio -60 (Phase 1 subscription
 * contract preserved: one render handle, phase 0, prio -60; Z5 is drawn last = on top).
 *
 * All Phase 2 and Phase 3 sub-features default OFF via SMNU defaults.
 * Verification status: Phase 1 physically verified; Phase 2 + Phase 3 ILCE-7C FW 2.03 offline /
 * Unicorn-verified only (physical camera test pending).
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

#define CH_MAGIC        0x44554843u /* "CHUD" */
#define CH_MAX_OSD_MAPS 16u
#define CH_LOG_PATH     "/tmp_bt/mods/cine_hud.log"
#define CH_LOG_MAX      8192

/* Sony RGBA4444 little-endian: bits [15:12]=R, [11:8]=G, [7:4]=B, [3:0]=A */
#define CH_ALPHA_MASK   0x000Fu
#define CH_WHITE        0xFFFFu
#define CH_SHADOW       0x000Cu
#define CH_YELLOW       0xFF2Fu
#define CH_RED_TALLY    0xF11Fu
#define CH_MATTE_50     0x0008u
#define CH_MATTE_75     0x000Cu
#define CH_DOCK_BG      0x112Eu
#define CH_DOCK_BORDER  0x88AFu

/* Verified ILCE-7C FW 2.03 9x11 linear AE OPD ring (same layout as EShutterSpeed/AutoIQ):
 *   - PA 0x0447CB38: active slot index (0/1, flips every sensor VD)
 *   - PA 0x0447AAA4: pointer table -> two slot VAs in 0x635C6000..0x648C0000
 *   - slot PAs = VA - 0x60000000; 9 rows x 0x84 B, 11 cells x 12 B, +8 = uint32 w2
 *   - 3 resident RO O_RDONLY|O_SYNC 4 KiB pages (idx + 1 or 2 slot pages) */
#define CH_OPD_IDX_PA       0x0447CB38u
#define CH_OPD_PTRS_PA      0x0447AAA4u
#define CH_OPD_VA_MIN       0x635C6000u
#define CH_OPD_VA_MAX       0x648C0000u
#define CH_OPD_ROW_STRIDE   0x84u
#define CH_OPD_CELL_STRIDE  12u
#define CH_OPD_SLOT_BYTES   (9u * CH_OPD_ROW_STRIDE)
/* Physically calibrated OPD hard-clip ceiling (E2600047, StillsIQ v2.1): w2_max = 462,735. */
#define CH_OPD_CEIL_W2      462735u

/* Verified ILCE-7C FW 2.03 live imager thermal page (E2600054, same read as Astro.mod):
 *   - PA 0x04651000, RO O_RDONLY|O_SYNC 4 KiB page
 *   - PA 0x04651a40 = Tnow, PA 0x04651a3e = Tenv, both int16_t in 0.01 C */
#define CH_TEL_PAGE_PA      0x04651000u
#define CH_TEL_TNOW_OFF     0x0a40u
#define CH_TEL_TENV_OFF     0x0a3eu

/* MMA8452Q UIPC access protocol (tools/native_camera/native_accel_read.c, E0828). */
#define CH_UIPC_QUEUE       0x00a30281u
#define CH_UIPC_IOCTL_CONN  0x80000010u
#define CH_UIPC_IOCTL_MSG   0x80000006u
#define CH_UIPC_POOL_EXPECT 0x00100000u
#define CH_UIPC_MSG_OP_READ 5u
#define CH_UIPC_POLL_FRAMES 15u
#define CH_ACCEL_ORIENT_THRESH 400

/* Key event IDs (ILCE-7C FW 2.03 EventManager) */
#define CH_KEY_S1_PRESS_A 0x15010022u
#define CH_KEY_S1_REL_A   0x15010021u
#define CH_KEY_S1_PRESS_B 0x15010232u
#define CH_KEY_S1_REL_B   0x15010231u
#define CH_KEY_S1_PRESS_C 0x15010292u
#define CH_KEY_S1_REL_C   0x15010291u

/* Z4 / Z5 / Z8 geometry */
#define CH_Z4_X 436u
#define CH_Z4_Y 304u
#define CH_Z4_W 128u
#define CH_Z4_H 72u
#define CH_Z5_X 160u
#define CH_Z5_Y 124u
#define CH_Z5_W 320u
#define CH_Z5_H 48u
#define CH_Z5_MS 1500u
#define CH_Z8_W 40u
#define CH_Z8_H 360u
#define CH_Z8_Y 64u
#define CH_Z8_LEFT_X 4u
#define CH_Z8_RIGHT_X 596u

/* Uses ShimState directly from mlv2.h (guaranteed exact field offsets). */

typedef struct {
    uint32_t x, y, w, h;
} ChRect;

typedef struct {
    uint16_t white;
    uint16_t shadow;
    uint16_t yellow;
    uint16_t red;
    uint16_t matte50;
    uint16_t matte75;
    uint16_t dock_bg;
    uint16_t dock_border;
    uint16_t accent;
    uint16_t panel_bg;
    uint16_t text;
} ChPalette;

typedef struct {
    uint32_t magic;              /* +0x00 */
    uint8_t  cfg[8];             /* +0x04: SMNU config (submenu-bss-off = 4) */
    uint32_t self_base;          /* +0x0C */
    uint32_t bus_api_va;         /* +0x10 */
    int32_t  ev_h;               /* +0x14 */
    int32_t  rnd_h;              /* +0x18 */
    uint32_t s1_held;            /* +0x1C */
    uint32_t movrec;             /* +0x20 */
    uint32_t frame_cnt;          /* +0x24 */
    uint32_t active;             /* +0x28 */
    uint32_t render_hits;        /* +0x2C */
    uint32_t osd_map_count;      /* +0x30 */
    uint32_t dock_pill_mask;     /* +0x34: 0 => Z3 draws 0 pixels (Auto) */
    uint32_t osd_map_pa[CH_MAX_OSD_MAPS];   /* +0x38 */
    uint32_t osd_map_va[CH_MAX_OSD_MAPS];   /* +0x78 */
    uint32_t osd_map_sz[CH_MAX_OSD_MAPS];   /* +0xB8 */
    char     dock_text[16];      /* +0xF8 */
    /* ---- Phase 2 state ---- */
    uint32_t opd_tried;          /* +0x108 */
    uint32_t opd_ok;             /* +0x10C */
    uint32_t opd_idx_va;         /* +0x110 */
    uint32_t opd_lo_va;          /* +0x114 */
    uint32_t opd_hi_va;          /* +0x118 */
    uint32_t opd_lo_pa;          /* +0x11C */
    uint32_t opd_slot_va[2];     /* +0x120 */
    uint32_t opd_slot_pa[2];     /* +0x128 */
    uint32_t opd_seq;            /* +0x130 */
    uint32_t opd_last_idx;       /* +0x134 */
    uint32_t flk_score;          /* +0x138 */
    uint32_t flk_hi_cnt;         /* +0x13C */
    uint32_t flk_lo_cnt;         /* +0x140 */
    uint32_t flk_active;         /* +0x144 */
    uint8_t  opd_prev[100];      /* +0x148 */
    uint8_t  opd_cur[100];       /* +0x1AC */
    uint32_t opd_valid_frames;   /* +0x210 */
    uint32_t z4_hits;            /* +0x214 */
    uint32_t z5_hits;            /* +0x218 */
    uint32_t z8_hits;            /* +0x21C */
    uint32_t z5_wake_active;     /* +0x220 */
    uint32_t z5_poweroff_edge;   /* +0x224 */
    uint32_t z5_start_ms;        /* +0x228 */
    uint32_t z5_boot_base_ms;    /* +0x22C */
    uint32_t z5_boot_init;       /* +0x230 */
    uint32_t z5_dismiss_cnt;     /* +0x234 */
    int32_t  uipc_fd;            /* +0x238 */
    uint32_t uipc_tried;         /* +0x23C */
    uint32_t uipc_ok;            /* +0x240 */
    uint32_t uipc_pool_va;       /* +0x244 */
    uint32_t uipc_pool_sz;       /* +0x248 */
    uint32_t accel_valid;        /* +0x24C */
    int16_t  accel_x;            /* +0x250 */
    int16_t  accel_y;            /* +0x252 */
    int16_t  accel_z;            /* +0x254 */
    uint16_t accel_pad;          /* +0x256 */
    uint32_t accel_orient;       /* +0x258: 0 none, 1 left/grip-up, 2 right/grip-down */
    uint32_t accel_polls;        /* +0x25C */
    uint32_t accel_last_frame;   /* +0x260 */
    uint32_t no_disp_info;       /* +0x264: 1 only when *No Disp. Info* proven; default 0 fail-closed */
    uint32_t tel_skip_logged;    /* +0x268 */
    uint32_t opd_fail_logged;    /* +0x26C */
    uint32_t uipc_fail_logged;   /* +0x270 */
    uint32_t z4_sample_active;   /* +0x274 */
    uint32_t z4_max_luma;        /* +0x278 */
    uint32_t z4_center_luma;     /* +0x27C */
    uint32_t theme_state;        /* +0x280 */
    /* ---- Phase 3 state ---- */
    uint32_t tel_tried;          /* +0x284 */
    uint32_t tel_ok;             /* +0x288 */
    uint32_t tel_va;             /* +0x28C: RO mapped PA 0x04651000 page */
    uint32_t tel_fail_logged;    /* +0x290 */
    int16_t  tel_tnow;           /* +0x294: 0.01 C */
    int16_t  tel_tenv;           /* +0x296: 0.01 C */
    uint32_t tel_frames;         /* +0x298 */
    uint32_t z3_tel_hits;        /* +0x29C */
} CineHudState;

_Static_assert(__builtin_offsetof(CineHudState, cfg) == 0x04u, "cfg offset");
_Static_assert(__builtin_offsetof(CineHudState, movrec) == 0x20u, "movrec offset");
_Static_assert(__builtin_offsetof(CineHudState, dock_pill_mask) == 0x34u, "dock_pill_mask offset");
_Static_assert(__builtin_offsetof(CineHudState, opd_tried) == 0x108u, "Phase 2 offset");
_Static_assert(__builtin_offsetof(CineHudState, uipc_fd) == 0x238u, "Phase 2 offset");
_Static_assert(__builtin_offsetof(CineHudState, no_disp_info) == 0x264u, "Phase 2 offset");
_Static_assert(__builtin_offsetof(CineHudState, theme_state) == 0x280u, "Phase 2 offset");
_Static_assert(__builtin_offsetof(CineHudState, tel_tried) == 0x284u, "Phase 3 offset");
_Static_assert(__builtin_offsetof(CineHudState, tel_tnow) == 0x294u, "Phase 3 offset");
_Static_assert(__builtin_offsetof(CineHudState, z3_tel_hits) == 0x29Cu, "Phase 3 offset");
_Static_assert(sizeof(CineHudState) <= 1024u, "state fits --bss 1024");

static void ch_tel_close(CineHudState *st);

static inline long ch_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long ch_sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static void ch_memset(void *dst, uint8_t v, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    while (n--) *d++ = v;
}

static uint32_t ch_self_base(void) {
    uint32_t pc;
    __asm__ volatile("adr %0, 1f\n1:\n" : "=r"(pc));
    return pc & ~0xFFFu;
}

/* Locate CineHudState in .bss immediately following the mod image (packed with --bss 1024). */
__attribute__((noinline))
static CineHudState *ch_bss(void) {
    uint32_t ptr;
    __asm__ volatile(
        ".align 2\n"
        "adr %0, 3f\n"
        "b 2f\n"
        "3:\n"
        ".word _ch_bss_end - 3b\n"
        "2:\n"
        : "=r"(ptr)
    );
    uint32_t rel = *(const volatile uint32_t *)ptr;
    return (CineHudState *)(ptr + rel);
}

/* Exported dummy symbol for pack_mod_v2 --submenu-cfg */
__attribute__((visibility("default")))
int ch_cfg(int idx) {
    (void)idx;
    CineHudState *st = ch_bss();
    if (!st || st->magic != CH_MAGIC) return 0;
    for (int i = 0; i < 8; i++) {
        static const uint8_t maxv[8] = { 5u, 4u, 2u, 3u, 5u, 3u, 2u, 3u };
        if (st->cfg[i] > maxv[i]) st->cfg[i] = 0u;
    }
    if (!(st->cfg[5] == 2u || st->cfg[5] == 3u)) {
        if (st->uipc_pool_va) {
            ch_sc3(91 /* munmap */, (long)st->uipc_pool_va, (long)st->uipc_pool_sz, 0);
            st->uipc_pool_va = 0u;
            st->uipc_pool_sz = 0u;
        }
        if (st->uipc_fd >= 0) {
            ch_sc3(6 /* close */, (long)st->uipc_fd, 0, 0);
            st->uipc_fd = -1;
        }
        st->uipc_ok = 0u;
        st->uipc_tried = 0u;
        st->accel_valid = 0u;
        st->accel_orient = 0u;
    } else if (!st->uipc_ok) {
        st->uipc_tried = 0u;
    }
    if ((st->cfg[4] != 0u || st->cfg[3] >= 2u) && !st->opd_ok) st->opd_tried = 0u;
    if (st->cfg[7] == 1u || st->cfg[7] == 3u) {
        if (!st->tel_ok) st->tel_tried = 0u;
    } else {
        if (st->tel_va) ch_tel_close(st);
        st->tel_tried = 0u;
        if (st->cfg[7] == 0u) st->tel_skip_logged = 0u;
    }
    return 0;
}

static void ch_log(const char *tag, uint32_t val) {
    char buf[48];
    uint32_t n = 0u;
    while (tag[n] && n < 24u) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) {
        uint32_t nib = (val >> s) & 0xFu;
        buf[n++] = (char)(nib < 10u ? ('0' + nib) : ('a' + (nib - 10u)));
    }
    buf[n++] = '\n';
    long fd = ch_sc3(5 /* open */, (long)CH_LOG_PATH,
                     01 | 0100 | 02000 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        long sz = ch_sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
        if (sz >= CH_LOG_MAX) {
            ch_sc3(6 /* close */, fd, 0, 0);
            fd = ch_sc3(5 /* open */, (long)CH_LOG_PATH,
                        01 | 0100 | 01000 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
        }
        if (fd >= 0) {
            ch_sc3(4 /* write */, fd, (long)buf, (long)n);
            ch_sc3(6 /* close */, fd, 0, 0);
        }
    }
}

static int ch_is_hex(char c, uint32_t *v) {
    if (c >= '0' && c <= '9') { *v = (uint32_t)(c - '0'); return 1; }
    if (c >= 'a' && c <= 'f') { *v = (uint32_t)(c - 'a' + 10); return 1; }
    if (c >= 'A' && c <= 'F') { *v = (uint32_t)(c - 'A' + 10); return 1; }
    return 0;
}

static int ch_parse_hex(const char *s, int *pos, int len, uint32_t *out) {
    uint32_t v = 0u, d = 0u;
    int got = 0;
    while (*pos < len && ch_is_hex(s[*pos], &d)) {
        v = (v << 4) | d;
        (*pos)++;
        got = 1;
    }
    if (got) *out = v;
    return got;
}

static int ch_contains(const char *s, int len, const char *needle) {
    uint32_t nl = 0u;
    while (needle[nl]) nl++;
    if (nl == 0u || len < (int)nl) return 0;
    for (int i = 0; i <= len - (int)nl; i++) {
        uint32_t k = 0u;
        while (k < nl && s[i + (int)k] == needle[k]) k++;
        if (k == nl) return 1;
    }
    return 0;
}

static uint32_t ch_maps_find_lib(const char *needle) {
    long fd = ch_sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return 0u;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t found = 0u;
    long n;
    while (!found && (n = ch_sc3(3 /* read */, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (ch_contains(line, lpos, needle) && ch_contains(line, lpos, "r-xp")) {
                    int p = 0;
                    uint32_t lo = 0u;
                    if (ch_parse_hex(line, &p, lpos, &lo) && lo) {
                        found = lo;
                        break;
                    }
                }
                lpos = 0;
            } else if (lpos < (int)sizeof(line) - 1) {
                line[lpos++] = c;
            }
        }
    }
    ch_sc3(6 /* close */, fd, 0, 0);
    return found;
}

static void ch_probe_osd_maps(CineHudState *st) {
    long fd = ch_sc3(5 /* open */, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t cnt = 0u;
    long n;
    while ((n = ch_sc3(3 /* read */, fd, (long)buf, sizeof(buf))) > 0) {
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                if (cnt < CH_MAX_OSD_MAPS && ch_contains(line, lpos, "/dev/stream") &&
                    ch_contains(line, lpos, "rw-s")) {
                    int p = 0;
                    uint32_t lo = 0u, hi = 0u, off = 0u, dev = 0u;
                    if (ch_parse_hex(line, &p, lpos, &lo) && p < lpos && line[p++] == '-' &&
                        ch_parse_hex(line, &p, lpos, &hi) && hi > lo) {
                        while (p < lpos && line[p] == ' ') p++;
                        while (p < lpos && line[p] != ' ') p++; /* perms */
                        while (p < lpos && line[p] == ' ') p++;
                        if (ch_parse_hex(line, &p, lpos, &off)) {
                            (void)dev;
                            st->osd_map_va[cnt] = lo;
                            st->osd_map_pa[cnt] = off;
                            st->osd_map_sz[cnt] = hi - lo;
                            cnt++;
                        }
                    }
                }
                lpos = 0;
            } else if (lpos < (int)sizeof(line) - 1) {
                line[lpos++] = c;
            }
        }
    }
    ch_sc3(6 /* close */, fd, 0, 0);
    st->osd_map_count = cnt;
}

/* ---- Theme palettes (Stock preserves Phase 1 RGB444 values byte-for-byte) ---- */
static ChPalette ch_palette(const CineHudState *st) {
    ChPalette p;
    uint8_t theme = (st->cfg[6] <= 2u) ? st->cfg[6] : 0u;
    if (theme == 1u) {
        /* High-Con: opaque black panel, pure white border/text, bright amber accent */
        p.white = 0xFFFFu; p.shadow = 0x000Eu; p.yellow = 0xFF0Fu; p.red = 0xF00Fu;
        p.matte50 = 0x000Au; p.matte75 = 0x000Eu; p.dock_bg = 0x000Fu; p.dock_border = 0xFFFFu;
        p.accent = 0xFF0Fu; p.panel_bg = 0x000Fu; p.text = 0xFFFFu;
    } else if (theme == 2u) {
        /* Astro Red: monochrome deep-red night-vision palette */
        p.white = 0xF22Fu; p.shadow = 0x000Cu; p.yellow = 0xF33Fu; p.red = 0xF00Fu;
        p.matte50 = 0x1008u; p.matte75 = 0x100Cu; p.dock_bg = 0x100Eu; p.dock_border = 0xF22Fu;
        p.accent = 0xF22Fu; p.panel_bg = 0x100Fu; p.text = 0xF33Fu;
    } else {
        p.white = CH_WHITE; p.shadow = CH_SHADOW; p.yellow = CH_YELLOW; p.red = CH_RED_TALLY;
        p.matte50 = CH_MATTE_50; p.matte75 = CH_MATTE_75; p.dock_bg = CH_DOCK_BG;
        p.dock_border = CH_DOCK_BORDER; p.accent = CH_YELLOW; p.panel_bg = 0x000Eu; p.text = CH_WHITE;
    }
    return p;
}

/* ---- Dirty-rect RGBA4444 drawing primitives (strict dest_alpha == 0 preserve) ---- */
static inline void ch_put_px_if_empty(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                                      uint32_t x, uint32_t y, uint16_t col) {
    if (x >= w || y >= h) return;
    volatile uint16_t *p = (volatile uint16_t *)(va + y * stride) + x;
    if ((*p & CH_ALPHA_MASK) == 0u) *p = col;
}

static inline void ch_put_px_force(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                                   uint32_t x, uint32_t y, uint16_t col) {
    if (x >= w || y >= h) return;
    volatile uint16_t *p = (volatile uint16_t *)(va + y * stride) + x;
    *p = col;
}

/* Overwrite only empty pixels or pixels we already painted with `owned` (Sony icons survive). */
static inline void ch_put_px_owned(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                                   uint32_t x, uint32_t y, uint16_t col, uint16_t owned) {
    if (x >= w || y >= h) return;
    volatile uint16_t *p = (volatile uint16_t *)(va + y * stride) + x;
    uint16_t cur = *p;
    if ((cur & CH_ALPHA_MASK) == 0u || cur == owned) *p = col;
}

static void ch_fill_rect_if_empty(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                                  uint32_t x0, uint32_t y0, uint32_t rw, uint32_t rh, uint16_t col) {
    uint32_t x1 = x0 + rw;
    uint32_t y1 = y0 + rh;
    if (x1 > w) x1 = w;
    if (y1 > h) y1 = h;
    for (uint32_t y = y0; y < y1; y++) {
        volatile uint16_t *row = (volatile uint16_t *)(va + y * stride);
        for (uint32_t x = x0; x < x1; x++) {
            if ((row[x] & CH_ALPHA_MASK) == 0u) row[x] = col;
        }
    }
}

static void ch_draw_guide_box(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                              const ChRect *outer, const ChRect *r, uint8_t style,
                              const ChPalette *pal) {
    uint16_t fg = (style == 2u) ? pal->yellow : pal->white;
    uint32_t thick = (style == 1u) ? 2u : 1u;

    /* Optional matte outside crop (strict dest_alpha == 0 preserve) */
    if (style == 3u || style == 4u) {
        uint16_t mc = (style == 4u) ? pal->matte75 : pal->matte50;
        if (r->y > outer->y) {
            ch_fill_rect_if_empty(va, stride, w, h, outer->x, outer->y, outer->w, r->y - outer->y, mc);
        }
        uint32_t rb = r->y + r->h;
        uint32_t ob = outer->y + outer->h;
        if (ob > rb) {
            ch_fill_rect_if_empty(va, stride, w, h, outer->x, rb, outer->w, ob - rb, mc);
        }
        if (r->x > outer->x) {
            ch_fill_rect_if_empty(va, stride, w, h, outer->x, r->y, r->x - outer->x, r->h, mc);
        }
        uint32_t rr = r->x + r->w;
        uint32_t orr = outer->x + outer->w;
        if (orr > rr) {
            ch_fill_rect_if_empty(va, stride, w, h, rr, r->y, orr - rr, r->h, mc);
        }
    }

    /* Shadow outline for 1px White */
    if (style == 0u) {
        uint32_t bx = r->x + r->w - 1u;
        uint32_t by = r->y + r->h - 1u;
        for (uint32_t x = r->x; x < r->x + r->w; x++) {
            if (r->y > 0u) ch_put_px_if_empty(va, stride, w, h, x, r->y - 1u, pal->shadow);
            ch_put_px_if_empty(va, stride, w, h, x, by + 1u, pal->shadow);
        }
        for (uint32_t y = r->y; y < r->y + r->h; y++) {
            if (r->x > 0u) ch_put_px_if_empty(va, stride, w, h, r->x - 1u, y, pal->shadow);
            ch_put_px_if_empty(va, stride, w, h, bx + 1u, y, pal->shadow);
        }
    }

    /* Hairline / 2px border (strict dest_alpha == 0 preserve) */
    for (uint32_t t = 0u; t < thick; t++) {
        uint32_t ty = r->y + t;
        uint32_t by = (r->y + r->h - 1u) - t;
        for (uint32_t x = r->x; x < r->x + r->w; x++) {
            ch_put_px_if_empty(va, stride, w, h, x, ty, fg);
            ch_put_px_if_empty(va, stride, w, h, x, by, fg);
        }
        uint32_t lx = r->x + t;
        uint32_t rx = (r->x + r->w - 1u) - t;
        for (uint32_t y = r->y; y < r->y + r->h; y++) {
            ch_put_px_if_empty(va, stride, w, h, lx, y, fg);
            ch_put_px_if_empty(va, stride, w, h, rx, y, fg);
        }
    }
}

static void ch_draw_z9_framelines(const CineHudState *st, const ChPalette *pal,
                                  uint32_t va, uint32_t stride,
                                  uint32_t w, uint32_t h, uint32_t dev) {
    uint8_t mode = st->cfg[0];
    if (mode == 0u || mode > 5u) return;
    uint8_t style = st->cfg[1];
    ChRect outer;
    if (dev == 2u) {
        /* EVF 4:3 (PAR 1:1), active 3:2 = (0, 26, 640, 428) */
        outer.x = 0u; outer.y = 26u; outer.w = 640u; outer.h = 428u;
    } else {
        /* Rear LCD 3:2 (PAR 9:8), active = (0, 0, 640, 480) */
        outer.x = 0u; outer.y = 0u; outer.w = 640u; outer.h = 480u;
    }
    ChRect r1, r2;
    int two = 0;
    if (mode == 1u) { /* 16:9 */
        if (dev == 2u) { r1.x = 0u; r1.y = 60u; r1.w = 640u; r1.h = 360u; }
        else           { r1.x = 0u; r1.y = 37u; r1.w = 640u; r1.h = 406u; }
    } else if (mode == 2u) { /* 9:16 */
        if (dev == 2u) { r1.x = 200u; r1.y = 26u; r1.w = 240u; r1.h = 428u; }
        else           { r1.x = 200u; r1.y = 0u;  r1.w = 240u; r1.h = 480u; }
    } else if (mode == 3u) { /* Dual 16:9 + 9:16 */
        if (dev == 2u) {
            r1.x = 0u;   r1.y = 60u; r1.w = 640u; r1.h = 360u;
            r2.x = 200u; r2.y = 26u; r2.w = 240u; r2.h = 428u;
        } else {
            r1.x = 0u;   r1.y = 37u; r1.w = 640u; r1.h = 406u;
            r2.x = 200u; r2.y = 0u;  r2.w = 240u; r2.h = 480u;
        }
        two = 1;
    } else if (mode == 4u) { /* 2.39:1 */
        if (dev == 2u) { r1.x = 0u; r1.y = 106u; r1.w = 640u; r1.h = 268u; }
        else           { r1.x = 0u; r1.y = 89u;  r1.w = 640u; r1.h = 302u; }
    } else { /* 5: 4:3 + 1:1 */
        if (dev == 2u) {
            r1.x = 35u;  r1.y = 26u; r1.w = 570u; r1.h = 428u;
            r2.x = 106u; r2.y = 26u; r2.w = 428u; r2.h = 428u;
        } else {
            r1.x = 36u;  r1.y = 0u;  r1.w = 568u; r1.h = 480u;
            r2.x = 107u; r2.y = 0u;  r2.w = 426u; r2.h = 480u;
        }
        two = 1;
    }
    ch_draw_guide_box(va, stride, w, h, &outer, &r1, style, pal);
    if (two) ch_draw_guide_box(va, stride, w, h, &outer, &r2, (style == 3u || style == 4u) ? 0u : style, pal);
}

static void ch_draw_z0_tally(const CineHudState *st, const ChPalette *pal,
                             uint32_t va, uint32_t stride,
                             uint32_t w, uint32_t h, uint32_t dev) {
    uint8_t mode = st->cfg[2];
    if (!mode || mode > 2u || !st->movrec) return;
    if (mode == 2u && (st->frame_cnt & 16u) != 0u) return;

    uint32_t x0 = 0u, y0, bw, bh, lr, tb;
    if (dev == 2u) {
        /* EVF: 4 px on active 3:2 (0, 26, 640, 428) -> leaves bottom bar y=454..479 untouched */
        y0 = 26u; bw = 640u; bh = 428u; lr = 4u; tb = 4u;
    } else {
        /* LCD: PAR 9:8 balanced 3 px L/R x 4 px T/B on (0, 0, 640, 480) */
        y0 = 0u; bw = 640u; bh = 480u; lr = 3u; tb = 4u;
    }
    uint16_t rc = pal->red;
    for (uint32_t t = 0u; t < tb; t++) {
        for (uint32_t x = x0; x < x0 + bw; x++) {
            ch_put_px_force(va, stride, w, h, x, y0 + t, rc);
            ch_put_px_force(va, stride, w, h, x, y0 + bh - 1u - t, rc);
        }
    }
    for (uint32_t t = 0u; t < lr; t++) {
        for (uint32_t y = y0; y < y0 + bh; y++) {
            ch_put_px_force(va, stride, w, h, x0 + t, y, rc);
            ch_put_px_force(va, stride, w, h, x0 + bw - 1u - t, y, rc);
        }
    }
}

/* ---- Z4 / FLK: 9x11 linear AE OPD ring access ---- */
static long ch_open_devmem_ro(void) {
    return ch_sc3(5 /* open */, (long)"/dev/mem", 04010000 /* O_RDONLY|O_SYNC */, 0);
}

static volatile uint32_t *ch_map_page_ro(long mem_fd, uint32_t pa) {
    uint32_t page = pa & ~4095u;
    long r = ch_sc6(192 /* mmap2 */, 0, 4096, 1 /* PROT_READ */, 1 /* MAP_SHARED */,
                    mem_fd, (long)(page >> 12));
    if ((unsigned long)r >= 0xFFFFF000UL) return (volatile uint32_t *)0;
    return (volatile uint32_t *)(uintptr_t)r;
}

static void ch_unmap_page(const volatile uint32_t *va) {
    if (va) ch_sc3(91 /* munmap */, (long)va, 4096, 0);
}

/* ---- Phase 3: verified IMG:Env thermal telemetry (RO 4 KiB page) ---- */
static void ch_tel_close(CineHudState *st) {
    if (st->tel_va) ch_unmap_page((const volatile uint32_t *)(uintptr_t)st->tel_va);
    st->tel_va = 0u;
    st->tel_ok = 0u;
}

static int ch_tel_open(CineHudState *st) {
    if (st->tel_tried) return st->tel_ok ? 0 : -1;
    st->tel_tried = 1u;
    long fd = ch_open_devmem_ro();
    if (fd < 0) {
        if (!st->tel_fail_logged) { st->tel_fail_logged = 1u; ch_log("ch_tel_open", 1u); }
        return -1;
    }
    const volatile uint32_t *pg = ch_map_page_ro(fd, CH_TEL_PAGE_PA);
    ch_sc3(6 /* close */, fd, 0, 0); /* mapping survives close */
    if (!pg) {
        if (!st->tel_fail_logged) { st->tel_fail_logged = 1u; ch_log("ch_tel_open", 2u); }
        return -1;
    }
    st->tel_va = (uint32_t)(uintptr_t)pg;
    st->tel_ok = 1u;
    return 0;
}

static int ch_tel_sample(CineHudState *st) {
    if (!st->tel_ok || !st->tel_va) return -1;
    const volatile uint8_t *p = (const volatile uint8_t *)(uintptr_t)st->tel_va;
    uint16_t tn = (uint16_t)p[CH_TEL_TNOW_OFF] |
                  ((uint16_t)p[CH_TEL_TNOW_OFF + 1u] << 8);
    uint16_t te = (uint16_t)p[CH_TEL_TENV_OFF] |
                  ((uint16_t)p[CH_TEL_TENV_OFF + 1u] << 8);
    st->tel_tnow = (int16_t)tn;
    st->tel_tenv = (int16_t)te;
    st->tel_frames++;
    return 0;
}

static int ch_tel_drawable(const CineHudState *st) {
    if (!st->tel_ok) return 0;
    return (st->cfg[7] == 1u || st->cfg[7] == 3u) ? 1 : 0;
}

static void ch_opd_close(CineHudState *st) {
    if (st->opd_hi_va) ch_unmap_page((const volatile uint32_t *)(uintptr_t)st->opd_hi_va);
    if (st->opd_lo_va) ch_unmap_page((const volatile uint32_t *)(uintptr_t)st->opd_lo_va);
    if (st->opd_idx_va) ch_unmap_page((const volatile uint32_t *)(uintptr_t)st->opd_idx_va);
    st->opd_idx_va = 0u;
    st->opd_lo_va = 0u;
    st->opd_hi_va = 0u;
    st->opd_lo_pa = 0u;
    st->opd_slot_va[0] = 0u;
    st->opd_slot_va[1] = 0u;
    st->opd_ok = 0u;
}

static int ch_opd_open(CineHudState *st) {
    if (st->opd_tried) return st->opd_ok ? 0 : -1;
    st->opd_tried = 1u;
    long fd = ch_open_devmem_ro();
    if (fd < 0) {
        if (!st->opd_fail_logged) { st->opd_fail_logged = 1u; ch_log("ch_opd_open", 1u); }
        return -1;
    }
    const volatile uint32_t *pg_ptrs = ch_map_page_ro(fd, CH_OPD_PTRS_PA);
    if (!pg_ptrs) {
        ch_sc3(6 /* close */, fd, 0, 0);
        if (!st->opd_fail_logged) { st->opd_fail_logged = 1u; ch_log("ch_opd_open", 2u); }
        return -1;
    }
    uint32_t p_idx = (CH_OPD_PTRS_PA & 4095u) >> 2;
    uint32_t va0 = pg_ptrs[p_idx];
    uint32_t va1 = pg_ptrs[p_idx + 1u];
    ch_unmap_page(pg_ptrs);
    if (va0 < CH_OPD_VA_MIN || va0 > CH_OPD_VA_MAX - CH_OPD_SLOT_BYTES || (va0 & 3u) != 0u ||
        va1 < CH_OPD_VA_MIN || va1 > CH_OPD_VA_MAX - CH_OPD_SLOT_BYTES || (va1 & 3u) != 0u ||
        va0 == va1) {
        ch_sc3(6 /* close */, fd, 0, 0);
        if (!st->opd_fail_logged) { st->opd_fail_logged = 1u; ch_log("ch_opd_va", va0); }
        return -1;
    }
    uint32_t pa0 = va0 - 0x60000000u;
    uint32_t pa1 = va1 - 0x60000000u;
    uint32_t min_pa = (pa0 < pa1) ? pa0 : pa1;
    uint32_t max_end = ((pa0 > pa1) ? pa0 : pa1) + CH_OPD_SLOT_BYTES;
    uint32_t lo_pa = min_pa & ~4095u;
    if (max_end > lo_pa + 8192u) {
        ch_sc3(6 /* close */, fd, 0, 0);
        if (!st->opd_fail_logged) { st->opd_fail_logged = 1u; ch_log("ch_opd_sp", pa0); }
        return -1;
    }
    const volatile uint32_t *pg_idx = ch_map_page_ro(fd, CH_OPD_IDX_PA);
    const volatile uint32_t *pg_lo = ch_map_page_ro(fd, lo_pa);
    const volatile uint32_t *pg_hi = (const volatile uint32_t *)0;
    if (pg_lo && max_end > lo_pa + 4096u) pg_hi = ch_map_page_ro(fd, lo_pa + 4096u);
    ch_sc3(6 /* close */, fd, 0, 0); /* mappings survive close */
    if (!pg_idx || !pg_lo || (max_end > lo_pa + 4096u && !pg_hi)) {
        ch_unmap_page(pg_hi);
        ch_unmap_page(pg_lo);
        ch_unmap_page(pg_idx);
        if (!st->opd_fail_logged) { st->opd_fail_logged = 1u; ch_log("ch_opd_map", lo_pa); }
        return -1;
    }
    st->opd_idx_va = (uint32_t)(uintptr_t)pg_idx;
    st->opd_lo_va = (uint32_t)(uintptr_t)pg_lo;
    st->opd_hi_va = (uint32_t)(uintptr_t)pg_hi;
    st->opd_lo_pa = lo_pa;
    st->opd_slot_pa[0] = pa0;
    st->opd_slot_pa[1] = pa1;
    st->opd_slot_va[0] = st->opd_lo_va + (pa0 - lo_pa);
    st->opd_slot_va[1] = st->opd_lo_va + (pa1 - lo_pa);
    st->opd_ok = 1u;
    return 0;
}

/* 9x11 OPD w2 -> 8-bit luma (0..255 = 0..100% of the 462,735 hard-clip ceiling;
 * multiply/shift only so no runtime divide helper is emitted). */
static uint32_t ch_opd_luma8(uint32_t w2) {
    if (w2 >= CH_OPD_CEIL_W2) return 255u;
    uint32_t v = (w2 * 144u) >> 18;
    return (v > 255u) ? 255u : v;
}

/* One VD-atomic OPD snapshot with 3-try tear retry (mirrors EShutterSpeed es_sample_ae_rows). */
static int ch_opd_sample(CineHudState *st) {
    st->z4_sample_active = 0u;
    if (!st->opd_ok) return -1;
    uint32_t idx_off = (CH_OPD_IDX_PA & 4095u) >> 2;
    uint32_t idx = 0u;
    uint8_t cur[100];
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        idx = *(const volatile uint32_t *)(uintptr_t)(st->opd_idx_va + (idx_off << 2));
        __asm__ volatile("dmb" ::: "memory");
        if (idx > 1u) return -1;
        uint32_t base = st->opd_slot_va[idx];
        if (!base) return -1;
        uint32_t any = 0u;
        for (uint32_t r = 0u; r < 9u; r++) {
            uint32_t row = base + r * CH_OPD_ROW_STRIDE;
            for (uint32_t c = 0u; c < 11u; c++) {
                uint32_t w2 = *(const volatile uint32_t *)(uintptr_t)(row + c * CH_OPD_CELL_STRIDE + 8u);
                uint32_t l8 = ch_opd_luma8(w2);
                cur[r * 11u + c] = (uint8_t)l8;
                any |= l8;
            }
        }
        __asm__ volatile("dmb" ::: "memory");
        if (*(const volatile uint32_t *)(uintptr_t)(st->opd_idx_va + (idx_off << 2)) == idx) {
            if (!any) return -1; /* dark/absent ring: fail closed, do not draw garbage */
            uint32_t max_l = 0u;
            for (uint32_t r = 0u; r < 9u; r++) {
                for (uint32_t c = 0u; c < 11u; c++) {
                    uint32_t v = cur[r * 11u + c];
                    if (v > max_l) max_l = v;
                }
            }
            uint32_t score = 0u;
            if (st->opd_valid_frames != 0u) {
                uint32_t sum = 0u;
                for (uint32_t i = 0u; i < 99u; i++) {
                    uint32_t a = cur[i], b = st->opd_prev[i];
                    sum += (a >= b) ? (a - b) : (b - a);
                }
                score = (sum * 662u) >> 16; /* ~sum / 99 */
                if (score > 255u) score = 255u;
                st->flk_score = score;
                if (score >= 8u) {
                    st->flk_hi_cnt++;
                    st->flk_lo_cnt = 0u;
                    if (st->flk_hi_cnt >= 2u) st->flk_active = 1u;
                } else {
                    st->flk_hi_cnt = 0u;
                    if (score < 4u) {
                        st->flk_lo_cnt++;
                        if (st->flk_lo_cnt >= 3u) st->flk_active = 0u;
                    }
                }
            }
            for (uint32_t i = 0u; i < 99u; i++) {
                st->opd_cur[i] = cur[i];
                st->opd_prev[i] = cur[i];
            }
            st->opd_valid_frames++;
            st->opd_last_idx = idx;
            st->opd_seq++;
            st->z4_sample_active = 1u;
            st->z4_max_luma = max_l;
            st->z4_center_luma = st->opd_cur[4u * 11u + 5u];
            return 0;
        }
    }
    (void)idx;
    return -1;
}

/* Linear false-color map from 8-bit luma (0..255 = 0..100% clip). */
static uint16_t ch_fc_color(uint32_t l8) {
    if (l8 < 13u) return 0x000Fu;   /* black */
    if (l8 < 38u) return 0x33AFu;   /* blue   <15% */
    if (l8 < 77u) return 0x3FFFu;   /* cyan   <30% */
    if (l8 < 128u) return 0x3F3Fu;  /* green  <50% */
    if (l8 < 179u) return 0xFF2Fu;  /* yellow <70% */
    if (l8 < 217u) return 0xF94Fu;  /* orange <85% */
    return 0xF11Fu;                 /* red    >=85% */
}

/* Headroom in tenths of an EV relative to the 255 ceiling (0..50). */
static uint32_t ch_headroom_ev10(uint32_t l8) {
    if (l8 == 0u) return 50u;
    uint32_t ev10 = 0u;
    uint32_t v = l8;
    while ((v << 1) <= 255u && ev10 < 50u) {
        v <<= 1;
        ev10 += 10u;
    }
    if (ev10 < 50u && (v * 1414u) <= 255000u) ev10 += 5u;
    if (ev10 > 50u) ev10 = 50u;
    return ev10;
}

static void ch_draw_z4_scope(CineHudState *st, const ChPalette *pal,
                             uint32_t va, uint32_t stride,
                             uint32_t w, uint32_t h, uint32_t dev) {
    uint8_t mode = st->cfg[4];
    if (mode == 0u || mode > 5u) return;
    if (!st->z4_sample_active) return;
    uint32_t x0 = CH_Z4_X, y0 = CH_Z4_Y, bw = CH_Z4_W, bh = CH_Z4_H;
    if (x0 + bw > w || y0 + bh > h) return;

    /* Shared 1px frame (strict dest_alpha == 0 preserve) */
    uint16_t border = (mode == 1u) ? pal->accent : pal->dock_border;
    for (uint32_t x = x0; x < x0 + bw; x++) {
        ch_put_px_if_empty(va, stride, w, h, x, y0, border);
        ch_put_px_if_empty(va, stride, w, h, x, y0 + bh - 1u, border);
    }
    for (uint32_t y = y0; y < y0 + bh; y++) {
        ch_put_px_if_empty(va, stride, w, h, x0, y, border);
        ch_put_px_if_empty(va, stride, w, h, x0 + bw - 1u, y, border);
    }

    if (mode == 1u) {
        /* 11-Col WFM: per-column peak bar over the 9 rows */
        for (uint32_t c = 0u; c < 11u; c++) {
            uint32_t col_max = 0u;
            for (uint32_t r = 0u; r < 9u; r++) {
                uint32_t v = st->opd_cur[r * 11u + c];
                if (v > col_max) col_max = v;
            }
            uint32_t bar_h = (col_max * 64u) >> 8;
            if (bar_h > 64u) bar_h = 64u;
            uint32_t bx = x0 + 4u + c * 11u;
            uint32_t by = y0 + 68u - bar_h;
            uint16_t col = (col_max >= 230u) ? 0xF11Fu : pal->accent;
            ch_fill_rect_if_empty(va, stride, w, h, bx, by, 8u, bar_h, col);
        }
    } else if (mode == 2u) {
        /* Mini 9x11 False Color grid (11x9 blocks inside the 128x72 box) */
        for (uint32_t r = 0u; r < 9u; r++) {
            for (uint32_t c = 0u; c < 11u; c++) {
                uint32_t l8 = st->opd_cur[r * 11u + c];
                uint32_t bx = x0 + 2u + c * 11u;
                uint32_t by = y0 + 3u + r * 8u;
                ch_fill_rect_if_empty(va, stride, w, h, bx, by, 10u, 7u, ch_fc_color(l8));
            }
        }
    } else if (mode == 3u) {
        /* Sparse full-frame False Color clipped to active video, <= 40 KiB dirty writes.
         * Each 2-byte pixel write is alpha==0-guarded; sample grid step 12 px (~2.2k points). */
        uint32_t ax = 0u, ay = (dev == 2u) ? 26u : 0u;
        uint32_t aw = 640u, ah = (dev == 2u) ? 428u : 480u;
        if (ax + aw > w) aw = w - ax;
        if (ay + ah > h) ah = h - ay;
        uint32_t writes = 0u;
        for (uint32_t r = 0u; r < 9u; r++) {
            uint32_t zy0 = ay + (r * ah) / 9u;
            uint32_t zy1 = ay + ((r + 1u) * ah) / 9u;
            for (uint32_t c = 0u; c < 11u; c++) {
                uint32_t zx0 = ax + (c * aw) / 11u;
                uint32_t zx1 = ax + ((c + 1u) * aw) / 11u;
                uint16_t col = ch_fc_color(st->opd_cur[r * 11u + c]);
                for (uint32_t y = zy0; y < zy1; y += 12u) {
                    for (uint32_t x = zx0; x < zx1; x += 12u) {
                        if (writes >= 20000u) return;
                        volatile uint16_t *p = (volatile uint16_t *)(va + y * stride) + x;
                        if ((*p & CH_ALPHA_MASK) == 0u) {
                            *p = col;
                            writes++;
                        }
                    }
                }
            }
        }
    } else if (mode == 4u) {
        /* ETTR headroom bar: max cell luma -> EV headroom vs 462,735 clip */
        uint32_t ev10 = ch_headroom_ev10(st->z4_max_luma);
        uint32_t bar_w = ev10 * 2u;
        if (bar_w > 118u) bar_w = 118u;
        uint16_t col = (ev10 >= 10u) ? 0x3F3Fu : ((ev10 >= 5u) ? pal->yellow : 0xF11Fu);
        ch_fill_rect_if_empty(va, stride, w, h, x0 + 4u, y0 + 28u, bar_w, 16u, col);
        /* Clipped-cell count marker (>=90% luma): red pip block top-left */
        uint32_t clipped = 0u;
        for (uint32_t i = 0u; i < 99u; i++) {
            if (st->opd_cur[i] >= 230u) clipped++;
        }
        if (clipped) {
            uint32_t cw = clipped > 9u ? 9u : clipped;
            ch_fill_rect_if_empty(va, stride, w, h, x0 + 4u, y0 + 8u, cw * 4u, 6u, 0xF11Fu);
        }
    } else {
        /* Spot IRE: center zone (row 4, col 5) luma -> IRE 0..100 horizontal bar */
        uint32_t ire = (st->z4_center_luma * 101u) >> 8;
        if (ire > 100u) ire = 100u;
        uint32_t bar_w = (ire * 118u) / 100u;
        uint16_t col = (ire < 10u) ? 0x33AFu : ((ire < 40u) ? 0x3F3Fu :
                       ((ire < 70u) ? 0xFF2Fu : ((ire < 90u) ? 0xF94Fu : 0xF11Fu)));
        ch_fill_rect_if_empty(va, stride, w, h, x0 + 4u, y0 + 28u, bar_w, 16u, col);
    }
    st->z4_hits++;
}

/* ---- Z8: MMA8452Q UIPC gravity poll (fail-closed; no_disp_info gate) ---- */
static void ch_uipc_close(CineHudState *st) {
    if (st->uipc_pool_va) {
        ch_sc3(91 /* munmap */, (long)st->uipc_pool_va, (long)st->uipc_pool_sz, 0);
        st->uipc_pool_va = 0u;
        st->uipc_pool_sz = 0u;
    }
    if (st->uipc_fd >= 0) {
        ch_sc3(6 /* close */, (long)st->uipc_fd, 0, 0);
        st->uipc_fd = -1;
    }
    st->uipc_ok = 0u;
    st->accel_valid = 0u;
    st->accel_orient = 0u;
}

static int ch_uipc_open(CineHudState *st) {
    if (st->uipc_tried) return st->uipc_ok ? 0 : -1;
    st->uipc_tried = 1u;
    long fd = ch_sc3(5 /* open */, (long)"/dev/uipc", 2 /* O_RDWR */, 0);
    if (fd < 0) {
        if (!st->uipc_fail_logged) { st->uipc_fail_logged = 1u; ch_log("ch_uipc_open", 1u); }
        return -1;
    }
    uint32_t geometry[4] = { 0u, 0u, 0u, 0u };
    uint32_t handshake[2];
    handshake[0] = 0u;
    handshake[1] = (uint32_t)(uintptr_t)geometry;
    long rc = ch_sc3(54 /* ioctl */, fd, (long)CH_UIPC_IOCTL_CONN, (long)handshake);
    if (rc != 0 || geometry[0] != CH_UIPC_POOL_EXPECT) {
        ch_sc3(6 /* close */, fd, 0, 0);
        if (!st->uipc_fail_logged) { st->uipc_fail_logged = 1u; ch_log("ch_uipc_conn", (uint32_t)rc); }
        return -1;
    }
    long pool = ch_sc6(192 /* mmap2 */, 0, (long)geometry[0], 3 /* PROT_READ|PROT_WRITE */,
                       1 /* MAP_SHARED */, fd, 0);
    if ((unsigned long)pool >= 0xFFFFF000UL) {
        ch_sc3(6 /* close */, fd, 0, 0);
        if (!st->uipc_fail_logged) { st->uipc_fail_logged = 1u; ch_log("ch_uipc_mmap", 2u); }
        return -1;
    }
    st->uipc_fd = (int32_t)fd;
    st->uipc_pool_va = (uint32_t)(uintptr_t)pool;
    st->uipc_pool_sz = geometry[0];
    st->uipc_ok = 1u;
    st->accel_last_frame = st->frame_cnt;
    return 0;
}

static void ch_accel_poll(CineHudState *st) {
    if (!st->uipc_ok) return;
    uint32_t msg[9];
    for (uint32_t i = 0u; i < 9u; i++) msg[i] = 0u;
    msg[0] = 36u;                      /* sizeof(struct message) */
    msg[4] = CH_UIPC_MSG_OP_READ;      /* op 5: MMA8452Q read */
    uint8_t out[16];
    for (uint32_t i = 0u; i < 16u; i++) out[i] = 0u;
    msg[5] = (uint32_t)(uintptr_t)out;
    msg[8] = 0xFFFFFFFFu;              /* status */
    uint32_t req[2];
    req[0] = CH_UIPC_QUEUE;
    req[1] = (uint32_t)(uintptr_t)msg;
    long rc = ch_sc3(54 /* ioctl */, (long)st->uipc_fd, (long)CH_UIPC_IOCTL_MSG, (long)req);
    st->accel_polls++;
    st->accel_last_frame = st->frame_cnt;
    if (rc != 0 || msg[8] != 0u || out[0] == 0u) {
        st->accel_valid = 0u;
        st->accel_orient = 0u;
        return;
    }
    int16_t ax = (int16_t)(uint16_t)((uint16_t)out[8] | ((uint16_t)out[9] << 8));
    int16_t ay = (int16_t)(uint16_t)((uint16_t)out[10] | ((uint16_t)out[11] << 8));
    int16_t az = (int16_t)(uint16_t)((uint16_t)out[12] | ((uint16_t)out[13] << 8));
    st->accel_valid = 1u;
    st->accel_x = ax;
    st->accel_y = ay;
    st->accel_z = az;
    /* Axis/sign mapping is an offline assumption pending physical confirmation:
     * |X| dominant and >= 400 mg selects the strip side. */
    int32_t ax32 = ax, ay32 = ay;
    int32_t absx = (ax32 < 0) ? -ax32 : ax32;
    int32_t absy = (ay32 < 0) ? -ay32 : ay32;
    if (absx >= CH_ACCEL_ORIENT_THRESH && absx >= absy) {
        st->accel_orient = (ax32 > 0) ? 1u : 2u;
    } else {
        st->accel_orient = 0u;
    }
}

static void ch_draw_z8_portrait(CineHudState *st, const ChPalette *pal,
                                uint32_t va, uint32_t stride,
                                uint32_t w, uint32_t h) {
    if (!(st->cfg[5] == 2u || st->cfg[5] == 3u)) return;
    if (!st->no_disp_info) return; /* DISP mode source unresolved => fail-closed */
    if (!st->accel_valid || st->accel_orient == 0u) return;
    uint32_t x0 = (st->accel_orient == 1u) ? CH_Z8_LEFT_X : CH_Z8_RIGHT_X;
    uint32_t y0 = CH_Z8_Y;
    if (x0 + CH_Z8_W > w || y0 + CH_Z8_H > h) return;
    for (uint32_t y = y0; y < y0 + CH_Z8_H; y++) {
        for (uint32_t x = x0; x < x0 + CH_Z8_W; x++) {
            int edge = (x == x0 || x == x0 + 1u || x == x0 + CH_Z8_W - 1u || x == x0 + CH_Z8_W - 2u ||
                        y == y0 || y == y0 + 1u || y == y0 + CH_Z8_H - 1u || y == y0 + CH_Z8_H - 2u);
            if (edge) {
                ch_put_px_if_empty(va, stride, w, h, x, y, pal->accent);
            } else if (x == x0 + CH_Z8_W / 2u && ((y - y0) % 40u) < 16u) {
                ch_put_px_if_empty(va, stride, w, h, x, y, pal->dock_border);
            } else if (y == y0 + 20u || y == y0 + CH_Z8_H - 21u) {
                ch_put_px_if_empty(va, stride, w, h, x, y, pal->dock_border);
            }
        }
    }
    st->z8_hits++;
}

/* ---- 3x5 pixel font (FLK/UP badge + CINEHUD wake card) ---- */
static const char *ch_glyph(char c) {
    /* Each byte is one 3-bit row (0x80=left, 0x40=middle, 0x20=right). */
    switch (c) {
    case 'C': return "\xE0\x80\x80\x80\xE0"; /* 111 100 100 100 111 */
    case 'I': return "\xE0\x40\x40\x40\xE0"; /* 111 010 010 010 111 */
    case 'N': return "\xA0\xE0\xA0\xA0\xA0"; /* 101 111 101 101 101 */
    case 'E': return "\xE0\x80\xC0\x80\xE0"; /* 111 100 110 100 111 */
    case 'H': return "\xA0\xA0\xE0\xA0\xA0";
    case 'U': return "\xA0\xA0\xA0\xA0\xE0";
    case 'D': return "\xC0\xA0\xA0\xA0\xC0";
    case 'F': return "\xE0\x80\xC0\x80\x80";
    case 'L': return "\x80\x80\x80\x80\xE0";
    case 'K': return "\xA0\xA0\xC0\xA0\xA0";
    case 'P': return "\xE0\xA0\xE0\x80\x80";
    case 'T': return "\xE0\x40\x40\x40\x40";
    case 'B': return "\xC0\xA0\xC0\xA0\xC0";
    case 'V': return "\xA0\xA0\xA0\xA0\x40";
    case '0': return "\xE0\xA0\xA0\xA0\xE0";
    case '1': return "\x40\xC0\x40\x40\xE0";
    case '2': return "\xE0\x20\xE0\x80\xE0";
    case '3': return "\xE0\x20\xE0\x20\xE0";
    case '4': return "\xA0\xA0\xE0\x20\x20";
    case '5': return "\xE0\x80\xE0\x20\xE0";
    case '6': return "\xE0\x80\xE0\xA0\xE0";
    case '7': return "\xE0\x20\x20\x20\x20";
    case '8': return "\xE0\xA0\xE0\xA0\xE0";
    case '9': return "\xE0\xA0\xE0\x20\xE0";
    case '-': return "\x00\x00\xE0\x00\x00";
    case '/': return "\x20\x20\x40\x80\x80";
    case '.': return "\x00\x00\x00\x00\x40";
    case ':': return "\x00\x40\x00\x40\x00";
    default:  return "";
    }
}

/* mode: 0 = if_empty (preserve all), 1 = force, 2 = owned (empty or owned_col only). */
static void ch_draw_text(uint32_t va, uint32_t stride, uint32_t w, uint32_t h,
                         uint32_t x, uint32_t y, const char *s, uint32_t scale,
                         uint16_t col, int mode, uint16_t owned_col) {
    uint32_t cx = x;
    for (uint32_t i = 0u; s[i]; i++) {
        const char *g = ch_glyph(s[i]);
        for (uint32_t r = 0u; r < 5u; r++) {
            uint8_t row = (uint8_t)g[r];
            for (uint32_t c = 0u; c < 3u; c++) {
                if (!(row & (0x80u >> c))) continue;
                for (uint32_t sy = 0u; sy < scale; sy++) {
                    for (uint32_t sx = 0u; sx < scale; sx++) {
                        uint32_t px = cx + c * scale + sx;
                        uint32_t py = y + r * scale + sy;
                        if (mode == 1) ch_put_px_force(va, stride, w, h, px, py, col);
                        else if (mode == 2) ch_put_px_owned(va, stride, w, h, px, py, col, owned_col);
                        else ch_put_px_if_empty(va, stride, w, h, px, py, col);
                    }
                }
            }
        }
        cx += 4u * scale;
    }
}

/* Telemetry temperature: whole degrees C truncated toward zero, no divide helper. */
static char *ch_put_centic_c(char *p, int16_t raw) {
    int32_t v = (int32_t)raw;
    if (v < 0) { *p++ = '-'; v = -v; }
    uint32_t u = (uint32_t)v;
    uint32_t c = 0u;
    while (u >= 100u && c < 400u) { u -= 100u; c++; }
    uint32_t hundreds = 0u, tens = 0u;
    while (c >= 100u) { c -= 100u; hundreds++; }
    while (c >= 10u) { c -= 10u; tens++; }
    if (hundreds) *p++ = (char)('0' + hundreds);
    if (hundreds || tens) *p++ = (char)('0' + tens);
    *p++ = (char)('0' + c);
    return p;
}

static void ch_format_tel(const CineHudState *st, int flk_on, uint32_t dw, char *buf) {
    char *p = buf;
    *p++ = 'T';
    p = ch_put_centic_c(p, st->tel_tnow);
    *p++ = '/';
    p = ch_put_centic_c(p, st->tel_tenv);
    *p++ = 'C';
    *p = '\0';
    uint32_t len = (uint32_t)(p - buf);
    uint32_t avail = (dw > 8u) ? (dw - 8u) : 8u;
    if (flk_on && avail > 48u) avail -= 48u;
    if (len * 8u > avail) {
        p = buf;
        *p++ = 'T';
        p = ch_put_centic_c(p, st->tel_tnow);
        *p++ = 'C';
        *p = '\0';
    }
}

static void ch_draw_z3_dock(CineHudState *st, const ChPalette *pal,
                            uint32_t va, uint32_t stride,
                            uint32_t w, uint32_t h, uint32_t dev) {
    uint8_t mode = st->cfg[3];
    if (mode == 0u || mode > 3u) return;
    int flk_on = (mode == 2u || mode == 3u) && st->flk_active;
    int tel_on = ch_tel_drawable(st);
    if (mode == 1u && !st->dock_pill_mask && !tel_on) return; /* Auto: 0 px when no pills */
    if (mode == 2u && !st->dock_pill_mask && !flk_on && !tel_on) return;
    /* Full+FLK (3) draws the shelf unconditionally */
    uint32_t dx, dy, dw, dh;
    if (dev == 2u) { dx = 282u; dy = 428u; dw = 120u; dh = 24u; }
    else           { dx = 176u; dy = 396u; dw = 200u; dh = 22u; }
    for (uint32_t y = dy; y < dy + dh; y++) {
        for (uint32_t x = dx; x < dx + dw; x++) {
            uint16_t col = (y == dy || y == dy + dh - 1u || x == dx || x == dx + dw - 1u)
                               ? pal->dock_border : pal->dock_bg;
            ch_put_px_force(va, stride, w, h, x, y, col);
        }
    }
    if (tel_on) {
        char tbuf[16];
        ch_format_tel(st, flk_on, dw, tbuf);
        uint32_t tx = dx + 4u;
        uint32_t ty = dy + (dh - 10u) / 2u;
        ch_draw_text(va, stride, w, h, tx, ty, tbuf, 2u, pal->accent, 2, pal->dock_bg);
        st->z3_tel_hits++;
    }
    if (flk_on) {
        /* Amber top accent + FLK badge + UP prompt (Auto Scan on Hold UP). */
        for (uint32_t x = dx + 2u; x < dx + dw - 2u; x++) {
            ch_put_px_force(va, stride, w, h, x, dy + 1u, pal->accent);
            ch_put_px_force(va, stride, w, h, x, dy + 2u, pal->accent);
        }
        uint32_t tx = dx + dw - 46u;
        uint32_t ty = dy + (dh - 10u) / 2u;
        ch_draw_text(va, stride, w, h, tx, ty, "FLK", 2u, pal->accent, 1, 0u);
        ch_draw_text(va, stride, w, h, tx + 28u, ty, "UP", 2u, pal->text, 1, 0u);
    }
}

/* ---- Z5: Wake-Up Card ---- */
static uint32_t ch_now_ms(uint32_t clk) {
    uint32_t ts[2] = { 0u, 0u };
    ch_sc3(263 /* clock_gettime */, (long)clk, (long)ts, 0);
    return ts[0] * 1000u + (ts[1] / 1000000u);
}

static void ch_wake_update(CineHudState *st) {
    if (!(st->cfg[5] == 1u || st->cfg[5] == 3u)) {
        st->z5_wake_active = 0u;
        st->z5_poweroff_edge = 0u;
        return;
    }
    uint32_t mono = ch_now_ms(1u /* CLOCK_MONOTONIC */);
    uint32_t boot = ch_now_ms(7u /* CLOCK_BOOTTIME */);
    uint32_t base = boot - mono;
    if (!st->z5_boot_init) {
        st->z5_boot_base_ms = base;
        st->z5_boot_init = 1u;
    } else {
        int32_t delta = (int32_t)(base - st->z5_boot_base_ms);
        if (delta > 50) {
            /* Suspend wake: BOOTTIME advanced faster than MONOTONIC. */
            st->z5_boot_base_ms = base;
            st->z5_wake_active = 1u;
            st->z5_start_ms = mono;
        } else if (delta < -50) {
            st->z5_boot_base_ms = base;
        }
    }
    if (st->z5_poweroff_edge) {
        st->z5_poweroff_edge = 0u;
        st->z5_wake_active = 1u;
        st->z5_start_ms = mono;
    }
    if (st->z5_wake_active && (mono - st->z5_start_ms) >= CH_Z5_MS) {
        st->z5_wake_active = 0u;
    }
}

static void ch_draw_z5_wake(CineHudState *st, const ChPalette *pal,
                            uint32_t va, uint32_t stride,
                            uint32_t w, uint32_t h) {
    if (!(st->cfg[5] == 1u || st->cfg[5] == 3u)) return;
    if (!st->z5_wake_active) return;
    uint32_t x0 = CH_Z5_X, y0 = CH_Z5_Y;
    if (x0 + CH_Z5_W > w || y0 + CH_Z5_H > h) return;
    /* Panel body + 2px accent border (strict dest_alpha == 0 preserve). */
    for (uint32_t y = y0; y < y0 + CH_Z5_H; y++) {
        for (uint32_t x = x0; x < x0 + CH_Z5_W; x++) {
            int edge = (x == x0 || x == x0 + 1u || x == x0 + CH_Z5_W - 1u || x == x0 + CH_Z5_W - 2u ||
                        y == y0 || y == y0 + 1u || y == y0 + CH_Z5_H - 1u || y == y0 + CH_Z5_H - 2u);
            ch_put_px_if_empty(va, stride, w, h, x, y, edge ? pal->accent : pal->panel_bg);
        }
    }
    ch_draw_text(va, stride, w, h, x0 + 20u, y0 + 10u, "CINEHUD", 3u, pal->text, 2, pal->panel_bg);
    /* 1.5 s shrinking progress bar at the bottom of the card. */
    uint32_t now = ch_now_ms(1u);
    uint32_t el = (now >= st->z5_start_ms) ? (now - st->z5_start_ms) : 0u;
    if (el > CH_Z5_MS) el = CH_Z5_MS;
    uint32_t remain = CH_Z5_MS - el;
    uint32_t bar_w = (remain * 296u) / CH_Z5_MS;
    for (uint32_t y = y0 + CH_Z5_H - 8u; y < y0 + CH_Z5_H - 4u; y++) {
        for (uint32_t x = x0 + 12u; x < x0 + 12u + bar_w; x++) {
            ch_put_px_owned(va, stride, w, h, x, y, pal->accent, pal->panel_bg);
        }
    }
    st->z5_hits++;
}

/* ---- BUS1 callbacks ---- */
static int ch_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    CineHudState *st = (CineHudState *)user;
    if (event_id == MLV2_KEY_POWER_OFF) {
        st->s1_held = 0u;
        st->movrec = 0u;
        st->z5_poweroff_edge = 1u;
        return MLV2_EVT_PASS;
    }
    if (event_id == CH_KEY_S1_PRESS_A || event_id == CH_KEY_S1_PRESS_B || event_id == CH_KEY_S1_PRESS_C) {
        st->s1_held = 1u;
        if (st->z5_wake_active) {
            st->z5_wake_active = 0u;
            st->z5_dismiss_cnt++;
        }
    } else if (event_id == CH_KEY_S1_REL_A || event_id == CH_KEY_S1_REL_B || event_id == CH_KEY_S1_REL_C) {
        st->s1_held = 0u;
    }
    return MLV2_EVT_PASS; /* Always passive */
}

static void ch_render_cb(void *cmd, const void *records, int count, uint32_t phase, void *user) {
    (void)cmd;
    if (phase != MLV2_RENDER_BEFORE) return;
    CineHudState *st = (CineHudState *)user;
    if (!st->active || st->s1_held) return;
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (!bus || !bus->query_live_view || bus->query_live_view() != 1) return;
    if (bus->version >= 3u) {
        if (bus->query_fn_menu && bus->query_fn_menu()) return;
        if (bus->query_classic_disp && bus->query_classic_disp()) return;
    }
    if ((uint32_t)records < 0x00100000u || (((uint32_t)records & 3u) != 0u) || count <= 0) return;

    uint32_t dev = (bus->version >= 3u && bus->query_panel_dev) ? (uint32_t)bus->query_panel_dev() : 1u;
    ChPalette pal = ch_palette(st);
    uint8_t z4_mode = (st->cfg[4] <= 5u) ? st->cfg[4] : 0u;
    uint8_t z3_mode = (st->cfg[3] <= 3u) ? st->cfg[3] : 0u;
    uint8_t z5_mode = (st->cfg[5] <= 3u) ? st->cfg[5] : 0u;

    /* Tier -40 / FLK: open + sample the 9x11 AE OPD ring once per rendered frame. */
    if (z4_mode != 0u || z3_mode >= 2u) {
        if (ch_opd_open(st) == 0) (void)ch_opd_sample(st);
    }

    /* Tier +80 timing (wake card) computed once per frame. */
    ch_wake_update(st);

    /* Z8: fail-closed unless *No Disp. Info* is proven; lazy UIPC open + slow poll. */
    if ((z5_mode == 2u || z5_mode == 3u) && st->no_disp_info) {
        if (ch_uipc_open(st) == 0) {
            if (st->accel_polls == 0u ||
                (st->frame_cnt - st->accel_last_frame) >= CH_UIPC_POLL_FRAMES) {
                ch_accel_poll(st);
            }
        }
    }

    /* Telemetry Z3 (cfg[7]): verified IMG:Env thermal (Batt+Temp / All); battery voltage
     * and card-minutes sources are still unresolved, so those fields are omitted and logged
     * once (Card-Min draws 0 px fail-closed). */
    uint8_t tel_mode = (st->cfg[7] <= 3u) ? st->cfg[7] : 0u;
    if (tel_mode == 1u || tel_mode == 3u) {
        if (ch_tel_open(st) == 0) (void)ch_tel_sample(st);
    }
    if (tel_mode != 0u) {
        uint32_t unres = 0u;
        if (tel_mode == 1u || tel_mode == 3u) unres |= 1u; /* battery voltage unresolved */
        if (tel_mode == 2u || tel_mode == 3u) unres |= 2u; /* card-minutes unresolved */
        if (unres && st->tel_skip_logged != unres) {
            st->tel_skip_logged = unres;
            ch_log("ch_tel_skip", unres);
        }
    }

    int lim = count > 8 ? 8 : count;
    for (int i = 0; i < lim; i++) {
        uint32_t rec = (uint32_t)records + (uint32_t)i * 32u;
        uint16_t src_h = *(const volatile uint16_t *)(rec + 8u);
        uint16_t src_w = *(const volatile uint16_t *)(rec + 10u);
        int16_t  rec_fmt = *(const volatile int16_t *)(rec + 12u);
        uint32_t pa = *(const volatile uint32_t *)(rec + 20u);
        if (rec_fmt != 2 || src_w < 640u || src_w > 1280u || src_h < 480u || src_h > 1024u || !pa) continue;
        uint32_t need = (uint32_t)src_w * (uint32_t)src_h * 2u;
        uint32_t va = 0u;
        for (uint32_t k = 0u; k < st->osd_map_count && k < CH_MAX_OSD_MAPS; k++) {
            uint32_t mpa = st->osd_map_pa[k];
            uint32_t msz = st->osd_map_sz[k];
            if (pa >= mpa && (pa - mpa) <= msz && need <= msz - (pa - mpa)) {
                va = st->osd_map_va[k] + (pa - mpa);
                break;
            }
        }
        if (!va) continue;
        uint32_t stride = (uint32_t)src_w * 2u;
        st->frame_cnt++;
        st->render_hits++;
        ch_draw_z9_framelines(st, &pal, va, stride, src_w, src_h, dev);
        ch_draw_z0_tally(st, &pal, va, stride, src_w, src_h, dev);
        ch_draw_z4_scope(st, &pal, va, stride, src_w, src_h, dev);
        ch_draw_z8_portrait(st, &pal, va, stride, src_w, src_h);
        ch_draw_z3_dock(st, &pal, va, stride, src_w, src_h, dev);
        ch_draw_z5_wake(st, &pal, va, stride, src_w, src_h);
        __asm__ volatile("dsb" ::: "memory");
    }
}

/* ---- Lifecycle entry points ---- */
__attribute__((visibility("default")))
void ch_on(int arg) {
    (void)arg;
    CineHudState *st = ch_bss();
    uint8_t saved_cfg[8];
    for (int i = 0; i < 8; i++) saved_cfg[i] = st->cfg[i];
    ch_memset(st, 0, sizeof(*st));
    for (int i = 0; i < 8; i++) st->cfg[i] = saved_cfg[i];
    st->magic = CH_MAGIC;
    st->self_base = ch_self_base();
    st->ev_h = -1;
    st->rnd_h = -1;
    st->uipc_fd = -1;
    for (int i = 0; i < 8; i++) {
        static const uint8_t maxv[8] = { 5u, 4u, 2u, 3u, 5u, 3u, 2u, 3u };
        if (st->cfg[i] > maxv[i]) st->cfg[i] = 0u;
    }

    uint32_t tc = ch_maps_find_lib("/libtestcmd.so");
    if (tc) {
        uint32_t slot = *(volatile uint32_t *)(tc + 0x2800u);
        if (slot >= 0x100000u) {
            ShimState *s = (ShimState *)slot;
            if (s->magic == MLV2_SHIM_MAGIC && s->bus_api_magic == MLV2_BUS_API_MAGIC) {
                st->bus_api_va = (uint32_t)s->bus_api;
            }
        }
    }
    ch_probe_osd_maps(st);
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (bus && bus->ev_subscribe) {
        st->ev_h = bus->ev_subscribe(st->self_base, -120, ch_ev_cb, st);
    }
    if (bus && bus->render_subscribe) {
        st->rnd_h = bus->render_subscribe(st->self_base, MLV2_RENDER_BEFORE, -60, ch_render_cb, st);
    }
    st->active = 1u;
    ch_log("ch_on", st->osd_map_count);
}

__attribute__((visibility("default")))
void ch_off(int arg) {
    (void)arg;
    CineHudState *st = ch_bss();
    st->active = 0u;
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (bus) {
        if (st->ev_h >= 0 && bus->ev_unsubscribe) bus->ev_unsubscribe(st->ev_h);
        if (st->rnd_h >= 0 && bus->render_unsubscribe) bus->render_unsubscribe(st->rnd_h);
    }
    st->ev_h = -1;
    st->rnd_h = -1;
    ch_uipc_close(st);
    ch_opd_close(st);
    ch_tel_close(st);
    st->opd_tried = 0u;
    st->uipc_tried = 0u;
    st->tel_tried = 0u;
    st->tel_skip_logged = 0u;
    ch_log("ch_off", st->render_hits);
}
