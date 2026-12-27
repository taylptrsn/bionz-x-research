/* CineHUD.mod Phase 1 (SMOD v2 + 8-row SMNU, pure BUS1 v3) — taylptrsn
 *
 * Zero-hook, zero-/dev/mem-write, zero-backbuffer dirty-rect OSD compositor for:
 *   - Z0: Full-screen Red REC Tally border (LCD 3x4 px on 640x480; EVF 4 px on active 3:2 0,26..453)
 *   - Z3: HudDock secondary shelf (draws 0 px when dock_pill_mask == 0; LCD 176,396,200,22 / EVF 282,428,120,24)
 *   - Z9: PAR-compensated framelines & mattes (strict dest_alpha == 0 preserve so Sony icons stay above)
 *
 * Phase 2/3 SMNU rows (cfg[4], cfg[5], cfg[7]) are reserved in the 8-row contract and default to Off.
 * Verification status: ILCE-7C FW 2.03 offline / Unicorn-verified only (physical camera test pending).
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

/* Key event IDs (ILCE-7C FW 2.03 EventManager) */
#define CH_KEY_S1_PRESS_A 0x15010022u
#define CH_KEY_S1_REL_A   0x15010021u
#define CH_KEY_S1_PRESS_B 0x15010232u
#define CH_KEY_S1_REL_B   0x15010231u
#define CH_KEY_S1_PRESS_C 0x15010292u
#define CH_KEY_S1_REL_C   0x15010291u

/* Uses ShimState directly from mlv2.h (guaranteed exact field offsets). */

typedef struct {
    uint32_t x, y, w, h;
} ChRect;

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
    uint32_t dock_pill_mask;     /* +0x34: 0 => Z3 draws 0 pixels */
    uint32_t osd_map_pa[CH_MAX_OSD_MAPS];
    uint32_t osd_map_va[CH_MAX_OSD_MAPS];
    uint32_t osd_map_sz[CH_MAX_OSD_MAPS];
    char     dock_text[16];
} CineHudState;

static inline long ch_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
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

/* Locate CineHudState in .bss immediately following the mod image (packed with --bss 512). */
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
void ch_cfg(int idx) {
    (void)idx;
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
                              const ChRect *outer, const ChRect *r, uint8_t style) {
    uint16_t fg = (style == 2u) ? CH_YELLOW : CH_WHITE;
    uint32_t thick = (style == 1u) ? 2u : 1u;

    /* Optional matte outside crop (strict dest_alpha == 0 preserve) */
    if (style == 3u || style == 4u) {
        uint16_t mc = (style == 4u) ? CH_MATTE_75 : CH_MATTE_50;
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
            if (r->y > 0u) ch_put_px_if_empty(va, stride, w, h, x, r->y - 1u, CH_SHADOW);
            ch_put_px_if_empty(va, stride, w, h, x, by + 1u, CH_SHADOW);
        }
        for (uint32_t y = r->y; y < r->y + r->h; y++) {
            if (r->x > 0u) ch_put_px_if_empty(va, stride, w, h, r->x - 1u, y, CH_SHADOW);
            ch_put_px_if_empty(va, stride, w, h, bx + 1u, y, CH_SHADOW);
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

static void ch_draw_z9_framelines(const CineHudState *st, uint32_t va, uint32_t stride,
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
    ch_draw_guide_box(va, stride, w, h, &outer, &r1, style);
    if (two) ch_draw_guide_box(va, stride, w, h, &outer, &r2, (style == 3u || style == 4u) ? 0u : style);
}

static void ch_draw_z0_tally(const CineHudState *st, uint32_t va, uint32_t stride,
                             uint32_t w, uint32_t h, uint32_t dev) {
    uint8_t mode = st->cfg[2];
    if (!mode || !st->movrec) return;
    if (mode == 2u && (st->frame_cnt & 16u) != 0u) return;

    uint32_t x0 = 0u, y0, bw, bh, lr, tb;
    if (dev == 2u) {
        /* EVF: 4 px on active 3:2 (0, 26, 640, 428) -> leaves bottom bar y=454..479 untouched */
        y0 = 26u; bw = 640u; bh = 428u; lr = 4u; tb = 4u;
    } else {
        /* LCD: PAR 9:8 balanced 3 px L/R x 4 px T/B on (0, 0, 640, 480) */
        y0 = 0u; bw = 640u; bh = 480u; lr = 3u; tb = 4u;
    }
    for (uint32_t t = 0u; t < tb; t++) {
        for (uint32_t x = x0; x < x0 + bw; x++) {
            ch_put_px_force(va, stride, w, h, x, y0 + t, CH_RED_TALLY);
            ch_put_px_force(va, stride, w, h, x, y0 + bh - 1u - t, CH_RED_TALLY);
        }
    }
    for (uint32_t t = 0u; t < lr; t++) {
        for (uint32_t y = y0; y < y0 + bh; y++) {
            ch_put_px_force(va, stride, w, h, x0 + t, y, CH_RED_TALLY);
            ch_put_px_force(va, stride, w, h, x0 + bw - 1u - t, y, CH_RED_TALLY);
        }
    }
}

static void ch_draw_z3_dock(const CineHudState *st, uint32_t va, uint32_t stride,
                            uint32_t w, uint32_t h, uint32_t dev) {
    if (!st->cfg[3] || !st->dock_pill_mask) return;
    uint32_t dx, dy, dw, dh;
    if (dev == 2u) { dx = 282u; dy = 428u; dw = 120u; dh = 24u; }
    else           { dx = 176u; dy = 396u; dw = 200u; dh = 22u; }
    for (uint32_t y = dy; y < dy + dh; y++) {
        for (uint32_t x = dx; x < dx + dw; x++) {
            uint16_t col = (y == dy || y == dy + dh - 1u || x == dx || x == dx + dw - 1u)
                               ? CH_DOCK_BORDER : CH_DOCK_BG;
            ch_put_px_force(va, stride, w, h, x, y, col);
        }
    }
}

/* ---- BUS1 callbacks ---- */
static int ch_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    CineHudState *st = (CineHudState *)user;
    if (event_id == MLV2_KEY_POWER_OFF) {
        st->s1_held = 0u;
        st->movrec = 0u;
        return MLV2_EVT_PASS;
    }
    if (event_id == CH_KEY_S1_PRESS_A || event_id == CH_KEY_S1_PRESS_B || event_id == CH_KEY_S1_PRESS_C) {
        st->s1_held = 1u;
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
        ch_draw_z9_framelines(st, va, stride, src_w, src_h, dev);
        ch_draw_z0_tally(st, va, stride, src_w, src_h, dev);
        ch_draw_z3_dock(st, va, stride, src_w, src_h, dev);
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
    ch_log("ch_off", st->render_hits);
}
