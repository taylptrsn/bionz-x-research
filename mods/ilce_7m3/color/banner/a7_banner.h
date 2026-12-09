/* a7_banner.h - shared live-view picker banner for FilmSims3D and RecipeLab (ILCE-7M3 4.04, E0867).
 *
 * Draws a translucent rounded card on the 640x480 RGBA4444 OSD plane (nibbles R,G,B,A from the top):
 *
 *        ╭──────────────────────────────────────────────╮
 *        │            FUJIFILM · 13 / 56                │  caption: Inter Bold 13, accent colour
 *        │  ‹          Classic Chrome               ›   │  name:    Inter SemiBold 24, white
 *        │    ━━━━━━━━━━━━━━━━━━──────────────────      │  position bar: accent fill on a grey track
 *        ╰──────────────────────────────────────────────╯
 *
 * Freestanding: no libc, no division (no libgcc on the camera), only table lookups, shifts and adds.
 * Every pixel of the card is written with a value computed from known colours: the plane is never
 * read back except for the four keeper check pixels (a7_banner_intact). */
#ifndef A7_BANNER_H
#define A7_BANNER_H
#include <stdint.h>
#include "a7_banner_font.h"

#define A7B_PITCH   640u                 /* pixels per OSD row */
#define A7B_W       460u
#define A7B_H       74u
#define A7B_X       ((640u - A7B_W) / 2u)  /* 90 */
#define A7B_Y       336u                 /* above Sony's bottom exposure row */
#define A7B_PAD     22u                  /* chevron inset */
#define A7B_BAR_Y   (A7B_Y + A7B_H - 13u)
#define A7B_BAR_X0  (A7B_X + 40u)
#define A7B_BAR_X1  (A7B_X + A7B_W - 40u)
#define A7B_CAP_BASE  (A7B_Y + 23u)
#define A7B_NAME_BASE (A7B_Y + 51u)
#define A7B_NAME_MAXW (A7B_W - 2u * 52u)

#define A7B_PANEL_A 13u                  /* card alpha (0..15): black at ~87 % */
#define A7B_PANEL   ((uint16_t)A7B_PANEL_A)
#define A7B_WHITE   0xfffu               /* RGB nibbles only; alpha is computed per pixel */
#define A7B_GREY    0xcceu               /* light grey chevrons */
#define A7B_TRACK   0x334u               /* #2A2E37-ish, lifted to stay visible over black */
#define A7B_ORANGE  0xf60u               /* #FF6B00 Sony orange */
#define A7B_GREEN   0x1b8u               /* #10B981 */
#define A7B_RED     0xe44u               /* #EF4444 */

typedef struct {
    const char *caption;   /* drawn as given (caller upper-cases); bytes 1..4 = ‹ › … · */
    const char *name;      /* bytes 1..4 as above; truncated with … to A7B_NAME_MAXW */
    uint32_t pos, total;   /* position bar: pos of total (pos 0 = empty bar); total 0 = message card */
    uint16_t accent;       /* RGB nibbles for caption + bar fill (A7B_ORANGE / A7B_GREEN / A7B_RED) */
} a7_banner_t;

static inline uint32_t a7b_mul15(uint32_t a, uint32_t c) { return a7_mul15[(a << 4) | c]; }

/* Glyph coverage c (0..15) of colour rgb over the opaque-black card (alpha A7B_PANEL_A). */
static inline uint16_t a7b_blend(uint32_t rgb, uint32_t c) {
    uint32_t r = a7b_mul15((rgb >> 8) & 15u, c), g = a7b_mul15((rgb >> 4) & 15u, c), b = a7b_mul15(rgb & 15u, c);
    uint32_t a = c + a7b_mul15(A7B_PANEL_A, 15u - c);
    return (uint16_t)((r << 12) | (g << 8) | (b << 4) | a);
}

static inline const a7_glyph_t *a7b_glyph(const a7_glyph_t *tab, char ch) {
    uint32_t c = (uint8_t)ch;
    if (c >= 1u && c <= 4u) return &tab[c - 1u];
    if (c < 32u || c > 126u) c = '?';
    return &tab[c - 32u + 4u];
}

static uint32_t a7b_text_w(const a7_glyph_t *tab, const char *s, uint32_t track, uint32_t max_chars) {
    uint32_t w = 0u;
    for (uint32_t i = 0u; s[i] && i < max_chars; i++) w += a7b_glyph(tab, s[i])->adv + track;
    return w ? w - track : 0u;
}

static void a7b_glyph_draw(volatile uint16_t *fb, const a7_glyph_t *g, const uint8_t *bits,
                           int32_t pen_x, int32_t base_y, uint32_t rgb) {
    const uint8_t *p = bits + g->off;
    for (uint32_t y = 0u; y < g->h; y++) {
        int32_t py = base_y + g->yoff + (int32_t)y;
        for (uint32_t x = 0u; x < g->w; x++) {
            uint32_t i = y * g->w + x;
            uint32_t c = (p[i >> 1] >> ((i & 1u) << 2)) & 15u;
            if (!c) continue;
            int32_t px = pen_x + g->xoff + (int32_t)x;
            if (px <= (int32_t)A7B_X || px >= (int32_t)(A7B_X + A7B_W - 1u) ||
                py <= (int32_t)A7B_Y || py >= (int32_t)(A7B_Y + A7B_H - 1u)) continue;
            fb[(uint32_t)py * A7B_PITCH + (uint32_t)px] = a7b_blend(rgb, c);
        }
    }
}

/* Draw max_chars of s starting at pen_x; returns the pen position after the text. */
static int32_t a7b_text(volatile uint16_t *fb, const a7_glyph_t *tab, const uint8_t *bits, const char *s,
                        uint32_t max_chars, int32_t pen_x, int32_t base_y, uint32_t track, uint32_t rgb) {
    for (uint32_t i = 0u; s[i] && i < max_chars; i++) {
        const a7_glyph_t *g = a7b_glyph(tab, s[i]);
        if (g->w) a7b_glyph_draw(fb, g, bits, pen_x, base_y, rgb);
        pen_x += (int32_t)(g->adv + track);
    }
    return pen_x;
}

/* Centred line; when wider than maxw, as many characters as fit followed by '…'. */
static void a7b_line(volatile uint16_t *fb, const a7_glyph_t *tab, const uint8_t *bits, const char *s,
                     int32_t base_y, uint32_t track, uint32_t maxw, uint32_t rgb) {
    uint32_t n = 0u;
    while (s[n] && n < 64u) n++;   /* 64: the 53-char Picture Profile warning caption */
    uint32_t w = a7b_text_w(tab, s, track, n);
    int ell = 0;
    if (w > maxw) {
        uint32_t ew = a7b_glyph(tab, '\x03')->adv;
        while (n && a7b_text_w(tab, s, track, n) + track + ew > maxw) n--;
        while (n && s[n - 1u] == ' ') n--;
        w = a7b_text_w(tab, s, track, n) + track + ew;
        ell = 1;
    }
    int32_t x = (int32_t)(A7B_X + (A7B_W >> 1)) - (int32_t)(w >> 1);
    x = a7b_text(fb, tab, bits, s, n, x, base_y, track, rgb);
    if (ell) a7b_text(fb, tab, bits, "\x03", 1u, x + (int32_t)track, base_y, 0u, rgb);
}

/* Card coverage (0..15) at (x, y) inside the A7B_W x A7B_H box: rounded corners, 15 elsewhere. */
static inline uint32_t a7b_card_cov(uint32_t x, uint32_t y) {
    uint32_t cx = x < A7_CORNER_R ? x : (x >= A7B_W - A7_CORNER_R ? A7B_W - 1u - x : 0xffu);
    uint32_t cy = y < A7_CORNER_R ? y : (y >= A7B_H - A7_CORNER_R ? A7B_H - 1u - y : 0xffu);
    if (cx == 0xffu || cy == 0xffu) return 15u;
    return a7_corner[cy * A7_CORNER_R + cx];
}

/* n * num / den without a divide instruction (restoring division; n*num < 2^32 here). */
static uint32_t a7b_muldiv(uint32_t n, uint32_t num, uint32_t den) {
    uint32_t v = n * num, q = 0u;
    if (!den) return 0u;
    for (int b = 31; b >= 0; b--) {
        if ((den << b) >> b != den) continue;            /* den << b would overflow */
        if (v >= (den << b)) { v -= den << b; q |= 1u << b; }
    }
    return q;
}

static void a7b_chevron(volatile uint16_t *fb, uint32_t x0, uint32_t y0, int mirror, uint32_t rgb);

static void a7_banner_draw(volatile uint16_t *fb, const a7_banner_t *b) {
    /* 1. card */
    for (uint32_t y = 0u; y < A7B_H; y++) {
        volatile uint16_t *row = fb + (A7B_Y + y) * A7B_PITCH + A7B_X;
        for (uint32_t x = 0u; x < A7B_W; x++) row[x] = (uint16_t)a7b_mul15(A7B_PANEL_A, a7b_card_cov(x, y));
    }
    /* total == 0: message card (warnings), caption + name only: no position bar, no chevrons. */
    int msg = b->total == 0u;
    /* 2. position bar: 3 px track, accent fill up to pos/total */
    uint32_t span = A7B_BAR_X1 - A7B_BAR_X0;
    uint32_t fill = (b->total && b->pos) ? a7b_muldiv(span, b->pos > b->total ? b->total : b->pos, b->total) : 0u;
    for (uint32_t y = 0u; y < (msg ? 0u : 3u); y++) {
        volatile uint16_t *row = fb + (A7B_BAR_Y + y) * A7B_PITCH;
        for (uint32_t x = 0u; x < span; x++)
            row[A7B_BAR_X0 + x] = (uint16_t)(((x < fill ? b->accent : A7B_TRACK) << 4) | 15u);
    }
    /* 3. caption, chevrons, name */
    a7b_line(fb, a7_cap_glyphs, a7_cap_bits, b->caption, (int32_t)A7B_CAP_BASE, 1u, A7B_W - 2u * A7B_PAD, b->accent);
    if (!msg) {
        a7b_chevron(fb, A7B_X + A7B_PAD - 6u, A7B_NAME_BASE - 18u, 0, A7B_GREY);
        a7b_chevron(fb, A7B_X + A7B_W - A7B_PAD + 6u - A7_CHEV_W, A7B_NAME_BASE - 18u, 1, A7B_GREY);
    }
    a7b_line(fb, a7_name_glyphs, a7_name_bits, b->name, (int32_t)A7B_NAME_BASE, 0u, A7B_NAME_MAXW, A7B_WHITE);
}

static void a7_banner_clear(volatile uint16_t *fb) {
    for (uint32_t y = 0u; y < A7B_H; y++) {
        volatile uint16_t *row = fb + (A7B_Y + y) * A7B_PITCH + A7B_X;
        for (uint32_t x = 0u; x < A7B_W; x++) row[x] = 0u;
    }
}

/* 1 while the camera has not painted over the card: the four edge midpoints still hold the card colour. */
static int a7_banner_intact(volatile const uint16_t *fb) {
    const uint32_t xm = A7B_X + (A7B_W >> 1), ym = A7B_Y + (A7B_H >> 1);
    return fb[A7B_Y * A7B_PITCH + xm] == A7B_PANEL && fb[(A7B_Y + A7B_H - 1u) * A7B_PITCH + xm] == A7B_PANEL &&
           fb[ym * A7B_PITCH + A7B_X] == A7B_PANEL && fb[ym * A7B_PITCH + A7B_X + A7B_W - 1u] == A7B_PANEL;
}

/* Chevron mask at (x0, y0); mirror = 1 draws the right-pointing one. */
static void a7b_chevron(volatile uint16_t *fb, uint32_t x0, uint32_t y0, int mirror, uint32_t rgb) {
    for (uint32_t y = 0u; y < A7_CHEV_H; y++)
        for (uint32_t x = 0u; x < A7_CHEV_W; x++) {
            uint32_t c = a7_chev[y * A7_CHEV_W + (mirror ? A7_CHEV_W - 1u - x : x)];
            if (c) fb[(y0 + y) * A7B_PITCH + x0 + x] = a7b_blend(rgb, c);
        }
}

/* Byte offsets of the first and one-past-last OSD row the card touches (for msync range checks). */
#define A7B_ROW0_BYTES (A7B_Y * A7B_PITCH * 2u)
#define A7B_ROW1_BYTES ((A7B_Y + A7B_H) * A7B_PITCH * 2u)

#endif
