/*
 * ModsUI (SMOD v2, auto-on): Modern 60 FPS animated & touch-enabled Mods menu for Sony ILCE-6400.
 *
 * Preserves Sony's stock top tab bar (y = 0..65) untouched and renders a modern dark card UI
 * across y = 66..479 (854x480 logical 16:9 canvas squeezed to 640x480 RGBA4444 OSD A/B)
 * whenever Sony's menu is on Tab 7 (Mods).
 *
 * Architecture:
 *   - Hooks InfraInput::SendAttachEvent (libObj.so + 0x860444, E0649). Zero conflict with
 *     MenuTouchFull (which hooks ux::wgtsys touch press/release).
 *   - Discovers OSD A/B (/dev/stream PA 0x23A80000 / 0x23B16000) and MlUiApi (via libtestcmd.so
 *     shim slot) dynamically from /proc/self/maps.
 *   - Single-owner render thread (generation-guarded) runs a 60 FPS Q8.8 fixed-point animation
 *     engine with dirty-scanline OSD writes and zero-work idle sleep when not on Tab 7.
 *   - Build rules: -mgeneral-regs-only, -fpie, zero absolute relocations, zero VFP/NEON,
 *     zero libgcc div/memcpy/memset helpers.
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"
#include "modsui_font.h"

#define W            854
#define PW           640
#define H            480
#define CONTENT_Y0   66     /* Sony stock tab bar occupies y = 0..65 (height 0x42) */
#ifdef TARGET_ILCE7RM4A_113
/* ILCE-7RM4A 1.13: im.elf maps the two 640 x 480 OSD planes from /dev/stream at offsets 0x22a87000 and
 * 0x22b1d000, 0x96000 B each (QEMU sony-a7rm4a /proc/<im.elf>/maps, E0893); VPH ch53 shows 0x22b1d000. */
#  define OSD_A_PA 0x22A87000u
#  define OSD_B_PA 0x22B1D000u
#endif
#ifndef OSD_A_PA
#  ifdef TARGET_A7C_203
#    define OSD_A_PA 0x22AB2000u
#  else
#    define OSD_A_PA 0x23A80000u
#  endif
#endif
#ifndef OSD_B_PA
#  ifdef TARGET_A7C_203
#    define OSD_B_PA 0x22B48000u
#  else
#    define OSD_B_PA 0x23B16000u
#  endif
#endif
#define SHIM_OFF     0x2800u

#define KEY_CENTER   0x15010050u
#define KEY_UP       0x15010060u
#define KEY_DOWN     0x15010070u
#define KEY_RIGHT    0x15010080u
#define KEY_LEFT     0x15010090u
#define KEY_MOVIE    0x15010040u
#define KEY_PLAY     0x150100E0u
#define KEY_C2       0x150100F0u
#define KEY_MENU     0x15010100u
#define KEY_FN       0x15010110u
#define KEY_SHUTTER  0x15040010u
#define KEY_WHEEL    0x15070040u
#define KEY_DIAL     0x15070030u
#define KEY_MODEDIAL 0x15070050u

#define TP_CODE_MAIN 0x11013001u
#define TP_CODE_A    0x000f69b5u
#define TP_CODE_B    0x000f69b6u
#define TP_CODE_C    0x06000001u
#define TP_CODE_D    0x06000081u

#define MAX_MODS     16u
#define MAX_ROWS     16u
#define EVT_SLOTS    32u
#define ESCAPE_MS    3000u
#define MUI_MAX_STREAM_MAPS 16u
#define MUI_OWNER_TOK       0x4D554931u /* "MUI1" */

/* View modes */
#define VIEW_TOP     0
#define VIEW_FOLDER  1
#define VIEW_SUBMENU 2

/* Palette (matching custom_os/hybrid/hybrid_gui.c) */
static inline uint32_t rgba(uint8_t r, uint8_t g, uint8_t b, uint8_t a) {
    return ((uint32_t)a << 24) | ((uint32_t)b << 16) | ((uint32_t)g << 8) | r;
}

static inline uint32_t div255_round(uint32_t v) {
    v += 128u;
    return (v + (v >> 8)) >> 8;
}

static inline uint32_t mix_col(uint32_t c0, uint32_t c1, uint32_t t) {
    if (t == 0u) return c0;
    if (t >= 255u) return c1;
    uint32_t inv = 255u - t;
    uint32_t r = div255_round((c0 & 0xFFu) * inv + (c1 & 0xFFu) * t);
    uint32_t g = div255_round(((c0 >> 8) & 0xFFu) * inv + ((c1 >> 8) & 0xFFu) * t);
    uint32_t b = div255_round(((c0 >> 16) & 0xFFu) * inv + ((c1 >> 16) & 0xFFu) * t);
    uint32_t a = div255_round(((c0 >> 24) & 0xFFu) * inv + ((c1 >> 24) & 0xFFu) * t);
    return rgba((uint8_t)r, (uint8_t)g, (uint8_t)b, (uint8_t)a);
}

/* Hasselblad HUI / X2D inspired minimalist OLED-black & orange palette */
#define C_BG        rgba(0, 0, 0, 255)
#define C_PANEL     rgba(0, 0, 0, 255)
#define C_ROW_HI    rgba(26, 21, 16, 255)
#define C_LINE      rgba(56, 56, 60, 255)
#define C_ROW_LINE  rgba(32, 32, 36, 255)
#define C_TRACK_OFF rgba(22, 22, 25, 255)
#define C_BORDER_OF rgba(135, 135, 142, 255)
#define C_TEXT      rgba(255, 255, 255, 255)
#define C_DIM       rgba(154, 154, 160, 255)
#define C_FAINT     rgba(96, 96, 102, 255)
#define C_ORANGE    rgba(255, 122, 0, 255)
#define C_RED       rgba(240, 78, 66, 255)
#define C_TOAST_BG  rgba(12, 12, 14, 248)

extern uint32_t mui_original_send(void *, void *, void *) __attribute__((visibility("hidden")));
extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));

typedef struct {
    uint32_t code;
    int32_t  status;
    int16_t  tp_x;
    int16_t  tp_y;
    uint16_t repeat;
    uint16_t pad;
} mui_evt_t;

typedef struct {
    int16_t kind;      /* >=0: mod index; -2..-5: folder index = (-kind - 2) */
    int16_t sub_idx;   /* for VIEW_SUBMENU: -1 = Mod Status, 0..7 = sub item index */
} mui_row_t;

typedef struct {
    volatile uint32_t on;
    volatile uint32_t ui_active;       /* 1 while ModsUI owns OSD y=66..479 + input */
    volatile uint32_t in_subview;      /* 1 when inside folder or submenu (swallow Left/Right) */
    volatile uint32_t escape;
    volatile uint32_t menu_down_ms;
    volatile uint32_t thread_gen;      /* single-owner generation counter */
    volatile uint32_t evt_head;
    volatile uint32_t evt_tail;
    uint32_t written;
    uint32_t tp_logged;
    uint8_t *osd_a;
    uint8_t *osd_b;
    uint32_t shim_slot_addr;
    void    *gfx_mem;                  /* mmap2'd mui_gfx_t */
    mui_evt_t evt[EVT_SLOTS];
    /* Appended strictly after evt[] to preserve Unicorn test BSS offsets (OFF_ON..OFF_EVT_BASE). */
    uint8_t *static_osd_a;
    uint8_t *static_osd_b;
    volatile uint32_t dyn_pa[2];
    volatile uint32_t dyn_dirty;
    volatile uint32_t render_seq;
    uint32_t smap_cnt;
    uint32_t smap_va[MUI_MAX_STREAM_MAPS];
    uint32_t smap_pa[MUI_MAX_STREAM_MAPS];
    uint32_t smap_sz[MUI_MAX_STREAM_MAPS];
    int32_t  rnd_h;
    uint32_t rnd_sub_active;
    uint32_t log_flags;
    uint32_t last_dyn_logged;
} mui_state_t;
_Static_assert(sizeof(mui_state_t) <= 2048u, "mui_state_t fits --bss 2048");

typedef struct {
    uint32_t bb[W * H];                /* 854x480 logical RGBA8888 canvas */
    uint16_t prev_osd[PW * H];         /* 640x480 previous RGBA4444 frame for dirty scanlines */
    uint8_t  corner_lut[21][20][20];   /* precomputed 4x4 supersampled corner coverage */
    int16_t  p_s0[PW];                 /* horizontal squeeze map 640 -> 854 */
    int      tables_ready;
    int      cx0, cy0, cx1, cy1;
    /* UI state */
    int      view_mode;                /* VIEW_TOP / VIEW_FOLDER / VIEW_SUBMENU */
    int      folder_idx;               /* 0..3 when VIEW_FOLDER */
    int      sub_mod_idx;              /* mod index when VIEW_SUBMENU */
    int      sel;                      /* selected row index */
    int      row_count;
    mui_row_t rows[MAX_ROWS];
    MlUiModInfo mods[MAX_MODS];
    uint32_t mod_count;
    uint32_t folder_count;
    char     folder_names[4][24];
    /* 60 FPS Q8.8 fixed-point animations */
    int32_t  anim_focus_y;             /* Q8.8 logical Y of highlight pill */
    int32_t  anim_scroll_y;            /* Q8.8 scroll offset */
    int32_t  target_scroll_y;          /* Q8.8 target scroll offset */
    int32_t  anim_slide_x;             /* Q8.8 horizontal slide transition */
    int32_t  anim_enter;               /* Q8.8 0..256 entrance fade/slide */
    int32_t  anim_knob[MAX_MODS];      /* Q8.8 0..256 toggle switch knob per mod */
    int32_t  anim_toast;               /* Q8.8 0..256 toast alpha/slide */
    uint32_t toast_until_ms;
    uint32_t toast_col;
    char     toast_msg[48];
    /* Touch gesture tracking */
    int      tp_down;
    int      tp_dragging;
    int      tp_start_x, tp_start_y;
    int      tp_last_x, tp_last_y;
    int32_t  tp_scroll_start;
    int      force_full;
} mui_gfx_t;

/* ---------------- Freestanding syscalls & integer math (zero libgcc) ---------------- */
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

static uint32_t u32_div(uint32_t num, uint32_t den) {
    if (!den) return 0u;
    uint32_t q = 0u, r = 0u;
    for (int i = 31; i >= 0; i--) {
        r = (r << 1) | ((num >> i) & 1u);
        if (r >= den) { r -= den; q |= (1u << i); }
    }
    return q;
}

static int iabs(int v) { return v < 0 ? -v : v; }

static void copy_str(char *dst, const char *src, uint32_t cap) {
    uint32_t i = 0;
    while (src[i] && i + 1u < cap) { dst[i] = src[i]; i++; }
    dst[i] = 0;
}

static int str_eq(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

static uint32_t now_ms(void) {
    uint32_t ts[2];
    ts[0] = 0; ts[1] = 0;
    sc3(263 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)ts, 0);
    return ts[0] * 1000u + u32_div(ts[1], 1000000u);
}

static void sleep_ms(uint32_t ms) {
    uint32_t ts[2];
    ts[0] = u32_div(ms, 1000u);
    ts[1] = (ms - ts[0] * 1000u) * 1000000u;
    sc3(162 /* nanosleep */, (long)ts, 0, 0);
}

static char *put_str(char *d, const char *s) { while (*s) *d++ = *s++; return d; }
static char *put_hex(char *d, uint32_t v, int n) {
    for (int i = (n - 1) * 4; i >= 0; i -= 4) {
        uint32_t x = (v >> i) & 15u;
        *d++ = (char)(x < 10 ? '0' + x : 'a' + x - 10);
    }
    return d;
}

static char *put_uint(char *d, uint32_t v) {
    char tmp[12];
    int n = 0;
    if (v == 0u) { *d++ = '0'; return d; }
    while (v > 0u && n < 10) {
        uint32_t q = u32_div(v, 10u);
        tmp[n++] = (char)('0' + (v - q * 10u));
        v = q;
    }
    while (n > 0) *d++ = tmp[--n];
    return d;
}

static void mui_log(mui_state_t *st, const char *msg, uint32_t v) {
    char line[96], *p = line;
    p = put_str(p, "mui "); p = put_str(p, msg); *p++ = ' '; p = put_hex(p, v, 8); *p++ = '\n';
    long fd = sc3(5, (long)"/tmp_bt/mods/modsui.log", 01 | 0100 | 02000, 0644);
    if (fd < 0) return;
    /* Cap by real file size (WiFiSync pattern). The old 8 KiB in-BSS counter
     * reset at every ON, so the file still grew ~8 KiB per cycle forever. */
    if (sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */) >= 65536) {
        static const char note[] = "[mui] log truncated at 64 KiB\n";
        sc3(6, fd, 0, 0);
        fd = sc3(5, (long)"/tmp_bt/mods/modsui.log", 01 | 0100 | 01000 /* O_TRUNC */, 0644);
        if (fd >= 0) sc3(4, fd, (long)note, (long)sizeof(note) - 1);
    }
    if (fd >= 0 && sc3(4, fd, (long)line, p - line) == p - line) st->written += (uint32_t)(p - line);
    if (fd >= 0) sc3(6, fd, 0, 0);
}

/* ---------------- /proc/self/maps: find OSD A/B & libtestcmd.so shim slot ---------------- */
static uint32_t parse_hex(const char **pp) {
    const char *p = *pp; uint32_t v = 0;
    for (;;) {
        char c = *p;
        uint32_t d = (c >= '0' && c <= '9') ? (uint32_t)(c - '0') :
                     (c >= 'a' && c <= 'f') ? (uint32_t)(c - 'a' + 10) : 99u;
        if (d > 15u) break;
        v = (v << 4) | d; p++;
    }
    *pp = p;
    return v;
}

static int line_contains(const char *s, const char *e, const char *needle, int nlen) {
    for (const char *p = s; p + nlen <= e; p++) {
        int k = 0;
        while (k < nlen && p[k] == needle[k]) k++;
        if (k == nlen) return 1;
    }
    return 0;
}

static int discover_maps(mui_state_t *st) {
    long fd = sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return st->shim_slot_addr != 0u;
    uint8_t *sa = 0, *sb = 0;
    uint32_t tc_base = 0;
    uint32_t va[MUI_MAX_STREAM_MAPS], pa[MUI_MAX_STREAM_MAPS], sz[MUI_MAX_STREAM_MAPS];
    uint32_t cnt = 0u;
    const uint32_t min_osd = (uint32_t)(PW * H * 2);
    char rbuf[512];
    char line[192];
    int llen = 0;
    for (;;) {
        long r = sc3(3, fd, (long)rbuf, (long)sizeof(rbuf));
        if (r <= 0) break;
        for (int i = 0; i < (int)r; i++) {
            char ch = rbuf[i];
            if (ch != '\n') {
                if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                continue;
            }
            line[llen] = '\0';
            const char *e = line + llen;
            llen = 0;
            const char *q = line;
            uint32_t lo = parse_hex(&q), hi = 0, off = 0;
            if (*q != '-') continue;
            q++;
            hi = parse_hex(&q);
            while (*q == ' ') q++;
            const char *perms = q;
            while (*q && *q != ' ') q++;
            int is_w = (q - perms >= 2 && perms[1] == 'w');
            while (*q == ' ') q++;
            off = parse_hex(&q);
            if (!tc_base && off == 0u && line_contains(q, e, "libtestcmd.so", 13)) {
                tc_base = lo;
            }
            if (is_w && hi > lo && (hi - lo) >= min_osd && line_contains(q, e, "/dev/stream", 11)) {
                if (cnt < MUI_MAX_STREAM_MAPS) {
                    va[cnt] = lo;
                    pa[cnt] = off;
                    sz[cnt] = hi - lo;
                    cnt++;
                }
                if (off == OSD_A_PA) sa = (uint8_t *)lo;
                if (off == OSD_B_PA) sb = (uint8_t *)lo;
            }
        }
    }
    sc3(6, fd, 0, 0);
    for (uint32_t k = 0; k < cnt; k++) {
        st->smap_va[k] = va[k];
        st->smap_pa[k] = pa[k];
        st->smap_sz[k] = sz[k];
    }
    st->smap_cnt = cnt;
    st->static_osd_a = sa;
    st->static_osd_b = sb;
    if (tc_base) st->shim_slot_addr = tc_base + SHIM_OFF;
    return st->shim_slot_addr != 0u;
}

static MlUiApi *get_ui_api(mui_state_t *st) {
    if (!st->shim_slot_addr) return 0;
    ShimState *s = *(ShimState *volatile *)st->shim_slot_addr;
    if (!s || s->magic != MLV2_SHIM_MAGIC || s->ui_api_magic != MLV2_UI_API_MAGIC) return 0;
    MlUiApi *api = (MlUiApi *)s->ui_api;
    if (!api || api->magic != MLV2_UI_API_MAGIC) return 0;
    return api;
}

static MlBusApi *get_bus_api(mui_state_t *st) {
    if (!st->shim_slot_addr) return 0;
    ShimState *s = *(ShimState *volatile *)st->shim_slot_addr;
    if (!s || s->magic != MLV2_SHIM_MAGIC || s->bus_api_magic != MLV2_BUS_API_MAGIC) return 0;
    MlBusApi *bus = (MlBusApi *)s->bus_api;
    if (!bus || bus->magic != MLV2_BUS_API_MAGIC) return 0;
    return bus;
}

static void mui_render_cb(void *cmd, const void *records, int count, uint32_t phase, void *user) {
    (void)cmd;
    if (phase != MLV2_RENDER_BEFORE) return;
    mui_state_t *st = (mui_state_t *)user;
    if (!st || (uint32_t)records < 0x00100000u || (((uint32_t)records & 3u) != 0u) || count <= 0) return;
    int lim = count > 8 ? 8 : count;
    for (int i = 0; i < lim; i++) {
        uint32_t rec = (uint32_t)records + (uint32_t)i * 32u;
        uint16_t src_h = *(const volatile uint16_t *)(rec + 8u);
        uint16_t src_w = *(const volatile uint16_t *)(rec + 10u);
        int16_t  rec_fmt = *(const volatile int16_t *)(rec + 12u);
        uint32_t pa = *(const volatile uint32_t *)(rec + 20u);
        if (rec_fmt != 2 || src_w != PW || src_h != H || !pa) continue;
        if (pa != st->dyn_pa[0] && pa != st->dyn_pa[1]) {
            st->dyn_pa[1] = st->dyn_pa[0];
            st->dyn_pa[0] = pa;
            __sync_synchronize();
            st->dyn_dirty = 1u;
        }
        st->render_seq++;
    }
}

static void bus_sub_ensure(mui_state_t *st) {
    if (st->rnd_sub_active) return;
    MlBusApi *bus = get_bus_api(st);
    if (!bus || !(bus->caps & MLV2_BUS_CAP_RENDER) || !bus->render_subscribe) return;
    int h = bus->render_subscribe(MUI_OWNER_TOK, MLV2_RENDER_BEFORE, 100, mui_render_cb, st);
    if (h >= 0) {
        st->rnd_h = h;
        st->rnd_sub_active = 1u;
        if (!(st->log_flags & 4u)) {
            st->log_flags |= 4u;
            mui_log(st, "bus_ok", (uint32_t)h);
        }
    }
}

static void bus_sub_release(mui_state_t *st) {
    if (!st->rnd_sub_active) return;
    MlBusApi *bus = get_bus_api(st);
    if (bus && bus->render_unsubscribe) bus->render_unsubscribe(st->rnd_h);
    st->rnd_sub_active = 0u;
    st->rnd_h = -1;
}

static uint8_t *lookup_smap_pa(const mui_state_t *st, uint32_t pa) {
    if (!pa) return 0;
    const uint32_t need = (uint32_t)(PW * H * 2);
    for (uint32_t k = 0; k < st->smap_cnt && k < MUI_MAX_STREAM_MAPS; k++) {
        uint32_t mpa = st->smap_pa[k];
        uint32_t msz = st->smap_sz[k];
        if (pa >= mpa && (pa - mpa) <= msz && need <= msz - (pa - mpa)) {
            return (uint8_t *)(st->smap_va[k] + (pa - mpa));
        }
    }
    return 0;
}

static int resolve_osd_planes(mui_state_t *st, int allow_rescan) {
    uint32_t p0 = st->dyn_pa[0];
    uint32_t p1 = st->dyn_pa[1];
    uint8_t *v0 = lookup_smap_pa(st, p0);
    uint8_t *v1 = lookup_smap_pa(st, p1);
    if (((p0 && !v0) || (p1 && !v1)) && allow_rescan) {
        discover_maps(st);
        v0 = lookup_smap_pa(st, p0);
        v1 = lookup_smap_pa(st, p1);
    }
    if (v0) {
        st->osd_a = v0;
        st->osd_b = (v1 && v1 != v0) ? v1 : 0;
        if (p0 != st->last_dyn_logged) {
            st->last_dyn_logged = p0;
            mui_log(st, "dyn_pa", p0);
        }
    } else {
        if (!st->static_osd_a && allow_rescan) discover_maps(st);
        st->osd_a = st->static_osd_a;
        st->osd_b = st->static_osd_b;
    }
    st->dyn_dirty = 0u;
    return st->osd_a != 0;
}

/* ---------------- Fast 854x480 software rasterizer (adapted from hybrid_gui.c) ---------------- */
static void gfx_init_tables(mui_gfx_t *g) {
    if (g->tables_ready) return;
    for (int r = 1; r <= 20; r++) {
        int r2_64 = r * r * 64;
        for (int dy = 0; dy < r; dy++) {
            for (int dx = 0; dx < r; dx++) {
                int inside = 0;
                for (int sy = 0; sy < 4; sy++) {
                    int py = dy * 8 + sy * 2 + 1 - r * 8;
                    int py2 = py * py;
                    for (int sx = 0; sx < 4; sx++) {
                        int px = dx * 8 + sx * 2 + 1 - r * 8;
                        if (px * px + py2 <= r2_64) inside++;
                    }
                }
                g->corner_lut[r][dy][dx] = (uint8_t)((inside * 255) >> 4);
            }
        }
    }
    for (int x = 0; x < PW; x++) {
        uint32_t sx = u32_div((uint32_t)(x * W + PW / 2), (uint32_t)PW);
        if (sx >= (uint32_t)W) sx = W - 1;
        g->p_s0[x] = (int16_t)sx;
    }
    g->tables_ready = 1;
}

static void gfx_clip(mui_gfx_t *g, int x, int y, int w, int h) {
    g->cx0 = x < 0 ? 0 : x;
    g->cy0 = y < CONTENT_Y0 ? CONTENT_Y0 : y;
    g->cx1 = x + w > W ? W : x + w;
    g->cy1 = y + h > H ? H : y + h;
    if (g->cx1 < g->cx0) g->cx1 = g->cx0;
    if (g->cy1 < g->cy0) g->cy1 = g->cy0;
}

static void gfx_reset_clip(mui_gfx_t *g) {
    g->cx0 = 0; g->cy0 = CONTENT_Y0; g->cx1 = W; g->cy1 = H;
}

static inline void blend_px(uint32_t *dst, uint32_t col, uint32_t cov) {
    uint32_t sa = div255_round((col >> 24) * cov);
    if (sa == 0u) return;
    if (sa >= 255u) { *dst = col | 0xFF000000u; return; }
    uint32_t sr = col & 0xFFu, sg = (col >> 8) & 0xFFu, sb = (col >> 16) & 0xFFu;
    uint32_t d = *dst, inv = 255u - sa;
    uint32_t dr = d & 0xFFu, dg = (d >> 8) & 0xFFu, db = (d >> 16) & 0xFFu;
    *dst = rgba((uint8_t)div255_round(sr * sa + dr * inv),
                (uint8_t)div255_round(sg * sa + dg * inv),
                (uint8_t)div255_round(sb * sa + db * inv),
                255);
}

static void fill_rect(mui_gfx_t *g, int x, int y, int w, int h, uint32_t col) {
    uint32_t ca = col >> 24;
    if (ca == 0u || w <= 0 || h <= 0) return;
    int x0 = x < g->cx0 ? g->cx0 : x;
    int y0 = y < g->cy0 ? g->cy0 : y;
    int x1 = x + w > g->cx1 ? g->cx1 : x + w;
    int y1 = y + h > g->cy1 ? g->cy1 : y + h;
    if (x0 >= x1 || y0 >= y1) return;
    if (ca == 255u) {
        int cnt = x1 - x0;
        for (int yy = y0; yy < y1; yy++) {
            uint32_t *dst = &g->bb[yy * W + x0];
            for (int n = 0; n < cnt; n++) dst[n] = col;
        }
        return;
    }
    uint32_t sr = (col & 0xFFu) * ca;
    uint32_t sg = ((col >> 8) & 0xFFu) * ca;
    uint32_t sb = ((col >> 16) & 0xFFu) * ca;
    uint32_t inv = 255u - ca;
    for (int yy = y0; yy < y1; yy++) {
        uint32_t *dst = &g->bb[yy * W + x0];
        for (int n = 0; n < x1 - x0; n++) {
            uint32_t d = dst[n];
            uint32_t dr = d & 0xFFu, dg = (d >> 8) & 0xFFu, db = (d >> 16) & 0xFFu;
            dst[n] = rgba((uint8_t)div255_round(sr + dr * inv),
                          (uint8_t)div255_round(sg + dg * inv),
                          (uint8_t)div255_round(sb + db * inv), 255);
        }
    }
}

static void round_rect(mui_gfx_t *g, int x, int y, int w, int h, int r, uint32_t col) {
    if ((col >> 24) == 0u || w <= 0 || h <= 0) return;
    if (r * 2 > h) r = h >> 1;
    if (r * 2 > w) r = w >> 1;
    if (r > 20) r = 20;
    if (r <= 0) { fill_rect(g, x, y, w, h, col); return; }
    fill_rect(g, x + r, y, w - 2 * r, r, col);
    fill_rect(g, x, y + r, w, h - 2 * r, col);
    fill_rect(g, x + r, y + h - r, w - 2 * r, r, col);
    int xr = x + w - r, yb = y + h - r;
    for (int dy = 0; dy < r; dy++) {
        int ty = y + dy, by = yb + (r - 1 - dy);
        for (int dx = 0; dx < r; dx++) {
            uint8_t cov = g->corner_lut[r][dy][dx];
            if (!cov) continue;
            int lx = x + dx, rx = xr + (r - 1 - dx);
            if (ty >= g->cy0 && ty < g->cy1) {
                if (lx >= g->cx0 && lx < g->cx1) blend_px(&g->bb[ty * W + lx], col, cov);
                if (rx >= g->cx0 && rx < g->cx1) blend_px(&g->bb[ty * W + rx], col, cov);
            }
            if (by >= g->cy0 && by < g->cy1) {
                if (lx >= g->cx0 && lx < g->cx1) blend_px(&g->bb[by * W + lx], col, cov);
                if (rx >= g->cx0 && rx < g->cx1) blend_px(&g->bb[by * W + rx], col, cov);
            }
        }
    }
}

static void round_border(mui_gfx_t *g, int x, int y, int w, int h, int r, int t, uint32_t col) {
    if (t <= 0 || (col >> 24) == 0u) return;
    if (r * 2 > h) r = h >> 1;
    if (r * 2 > w) r = w >> 1;
    if (r > 20) r = 20;
    if (r <= t) {
        fill_rect(g, x, y, w, t, col);
        fill_rect(g, x, y + h - t, w, t, col);
        fill_rect(g, x, y + t, t, h - 2 * t, col);
        fill_rect(g, x + w - t, y + t, t, h - 2 * t, col);
        return;
    }
    fill_rect(g, x + r, y, w - 2 * r, t, col);
    fill_rect(g, x + r, y + h - t, w - 2 * r, t, col);
    fill_rect(g, x, y + r, t, h - 2 * r, col);
    fill_rect(g, x + w - t, y + r, t, h - 2 * r, col);
    int xr = x + w - r, yb = y + h - r;
    int inner_r = r - t;
    for (int dy = 0; dy < r; dy++) {
        int ty = y + dy, by = yb + (r - 1 - dy);
        for (int dx = 0; dx < r; dx++) {
            uint8_t outer = g->corner_lut[r][dy][dx];
            int idx = dx - t, idy = dy - t;
            uint8_t inner = (idx >= 0 && idy >= 0 && inner_r > 0) ? g->corner_lut[inner_r][idy][idx] : 0;
            int cov = (int)outer - (int)inner;
            if (cov <= 0) continue;
            int lx = x + dx, rx = xr + (r - 1 - dx);
            if (ty >= g->cy0 && ty < g->cy1) {
                if (lx >= g->cx0 && lx < g->cx1) blend_px(&g->bb[ty * W + lx], col, (uint32_t)cov);
                if (rx >= g->cx0 && rx < g->cx1) blend_px(&g->bb[ty * W + rx], col, (uint32_t)cov);
            }
            if (by >= g->cy0 && by < g->cy1) {
                if (lx >= g->cx0 && lx < g->cx1) blend_px(&g->bb[by * W + lx], col, (uint32_t)cov);
                if (rx >= g->cx0 && rx < g->cx1) blend_px(&g->bb[by * W + rx], col, (uint32_t)cov);
            }
        }
    }
}

/* ---------------- Compact 4-bit antialiased text rendering ---------------- */
static int text_w24(const char *s) {
    int w = 0;
    while (*s) {
        unsigned c = (unsigned)(uint8_t)*s++;
        if (c < 32u || c > 127u) c = 32u;
        w += mf24_meta[c - 32u].adv;
    }
    return w;
}

static int text_w19(const char *s) {
    int w = 0;
    while (*s) {
        unsigned c = (unsigned)(uint8_t)*s++;
        if (c < 32u || c > 127u) c = 32u;
        w += mf19_meta[c - 32u].adv;
    }
    return w;
}

static void draw_text24(mui_gfx_t *g, int x, int y, const char *s, uint32_t col) {
    while (*s) {
        unsigned c = (unsigned)(uint8_t)*s++;
        if (c < 32u || c > 127u) c = 32u;
        const mf24_glyph_t *gl = &mf24_meta[c - 32u];
        if (gl->w && gl->h) {
            const uint8_t *src = &mf24_data[gl->off];
            int stride = (gl->w + 1) >> 1;
            int gx0 = x + gl->x0, gy0 = y + gl->y0;
            for (int yy = 0; yy < gl->h; yy++) {
                int py = gy0 + yy;
                if (py < g->cy0 || py >= g->cy1) continue;
                const uint8_t *row = src + yy * stride;
                uint32_t *dst = &g->bb[py * W];
                for (int xx = 0; xx < gl->w; xx++) {
                    int px = gx0 + xx;
                    if (px < g->cx0 || px >= g->cx1) continue;
                    uint8_t b = row[xx >> 1];
                    uint32_t a4 = (xx & 1) ? (b >> 4) : (b & 0xFu);
                    if (a4) blend_px(&dst[px], col, a4 * 17u);
                }
            }
        }
        x += gl->adv;
    }
}

static void draw_text19(mui_gfx_t *g, int x, int y, const char *s, uint32_t col) {
    while (*s) {
        unsigned c = (unsigned)(uint8_t)*s++;
        if (c < 32u || c > 127u) c = 32u;
        const mf19_glyph_t *gl = &mf19_meta[c - 32u];
        if (gl->w && gl->h) {
            const uint8_t *src = &mf19_data[gl->off];
            int stride = (gl->w + 1) >> 1;
            int gx0 = x + gl->x0, gy0 = y + gl->y0;
            for (int yy = 0; yy < gl->h; yy++) {
                int py = gy0 + yy;
                if (py < g->cy0 || py >= g->cy1) continue;
                const uint8_t *row = src + yy * stride;
                uint32_t *dst = &g->bb[py * W];
                for (int xx = 0; xx < gl->w; xx++) {
                    int px = gx0 + xx;
                    if (px < g->cx0 || px >= g->cx1) continue;
                    uint8_t b = row[xx >> 1];
                    uint32_t a4 = (xx & 1) ? (b >> 4) : (b & 0xFu);
                    if (a4) blend_px(&dst[px], col, a4 * 17u);
                }
            }
        }
        x += gl->adv;
    }
}

/* Is this cached OSD VA still mapped across its full 640x480 RGBA4444 span? */
static int osd_map_alive(uint32_t addr) {
    if (!addr) return 0;
    uint32_t last = addr + (uint32_t)(PW * H * 2) - 1u;
    return sc3(144 /* msync */, (long)(addr & ~0xfffu), 4096, 1 /* MS_ASYNC */) == 0 &&
           sc3(144 /* msync */, (long)(last & ~0xfffu), 4096, 1 /* MS_ASYNC */) == 0;
}

/* ---------------- Dirty-scanline RGBA4444 flush (strictly y = CONTENT_Y0 .. H-1) ---------------- */
static void flush_to_osd(mui_state_t *st, mui_gfx_t *g) {
    if (!st->osd_a) return;
    if (!osd_map_alive((uint32_t)st->osd_a)) {
        mui_log(st, "osd_dead", (uint32_t)st->osd_a);
        st->osd_a = 0;
        st->osd_b = 0;
        st->dyn_dirty = 1u;
        g->force_full = 1;
        return;
    }
    if (st->osd_b && !osd_map_alive((uint32_t)st->osd_b)) {
        st->osd_b = 0;
        st->dyn_dirty = 1u;
    }
    uint8_t *plane_a = st->osd_a;
    uint8_t *plane_b = (st->osd_b && st->osd_b != plane_a) ? st->osd_b : 0;
    uint16_t line_buf[PW];
    for (int y = CONTENT_Y0; y < H; y++) {
        const uint32_t *src = &g->bb[y * W];
        uint16_t *prev = &g->prev_osd[y * PW];
        int dirty = g->force_full;
        for (int x = 0; x < PW; x++) {
            uint32_t c = src[g->p_s0[x]];
            uint16_t px = (uint16_t)((((c >> 4) & 0xFu) << 12) |
                                     (((c >> 12) & 0xFu) << 8) |
                                     (((c >> 20) & 0xFu) << 4) |
                                     ((c >> 28) & 0xFu));
            line_buf[x] = px;
            if (px != prev[x]) dirty = 1;
        }
        if (!dirty) continue;
        volatile uint32_t *da = (volatile uint32_t *)(plane_a + y * PW * 2);
        volatile uint32_t *db = plane_b ? (volatile uint32_t *)(plane_b + y * PW * 2) : 0;
        uint32_t *dp = (uint32_t *)prev;
        const uint32_t *sp = (const uint32_t *)line_buf;
        for (int i = 0; i < PW / 2; i++) {
            uint32_t w = sp[i];
            dp[i] = w;
            da[i] = w;
            if (db) db[i] = w;
        }
    }
    __asm__ volatile("dsb" ::: "memory");
    g->force_full = 0;
    if (!(st->log_flags & 8u)) {
        st->log_flags |= 8u;
        mui_log(st, "flush_ok", (uint32_t)plane_a);
    }
}

/* ---------------- Model sync & navigation ---------------- */
static void set_toast(mui_gfx_t *g, const char *a, const char *b, uint32_t col, uint32_t t_ms) {
    char *p = g->toast_msg;
    uint32_t rem = sizeof(g->toast_msg) - 1u;
    while (*a && rem) { *p++ = *a++; rem--; }
    if (b && *b && rem > 2u) { *p++ = ':'; *p++ = ' '; rem -= 2u; }
    while (b && *b && rem) { *p++ = *b++; rem--; }
    *p = 0;
    g->toast_col = col;
    g->toast_until_ms = t_ms + 1500u;
    g->anim_toast = 256;
}

static void sync_model(mui_gfx_t *g, MlUiApi *api) {
    uint32_t mc = api->mod_count;
    if (mc > MAX_MODS) mc = MAX_MODS;
    g->mod_count = mc;
    g->folder_count = api->folder_count;
    if (g->folder_count > 4u) g->folder_count = 4u;
    for (uint32_t i = 0; i < g->folder_count; i++)
        copy_str(g->folder_names[i], api->folder_names[i], 24u);
    for (uint32_t i = 0; i < mc; i++)
        api->get_mod(i, &g->mods[i]);

    /* Rebuild visible rows for current view_mode */
    g->row_count = 0;
    if (g->view_mode == VIEW_SUBMENU) {
        if (g->sub_mod_idx < 0 || (uint32_t)g->sub_mod_idx >= mc || !g->mods[g->sub_mod_idx].sub_count) {
            g->view_mode = VIEW_TOP;
        } else {
            g->rows[g->row_count].kind = (int16_t)g->sub_mod_idx;
            g->rows[g->row_count].sub_idx = -1; /* Mod Status master toggle */
            g->row_count++;
            for (uint32_t s = 0; s < g->mods[g->sub_mod_idx].sub_count && g->row_count < (int)MAX_ROWS; s++) {
                g->rows[g->row_count].kind = (int16_t)g->sub_mod_idx;
                g->rows[g->row_count].sub_idx = (int16_t)s;
                g->row_count++;
            }
        }
    }
    if (g->view_mode == VIEW_FOLDER) {
        if (g->folder_idx < 0 || (uint32_t)g->folder_idx >= g->folder_count) {
            g->view_mode = VIEW_TOP;
        } else {
            const char *fn = g->folder_names[g->folder_idx];
            for (uint32_t i = 0; i < mc && g->row_count < (int)MAX_ROWS; i++) {
                if (str_eq(g->mods[i].folder, fn)) {
                    g->rows[g->row_count].kind = (int16_t)i;
                    g->rows[g->row_count].sub_idx = -1;
                    g->row_count++;
                }
            }
        }
    }
    if (g->view_mode == VIEW_TOP) {
        for (uint32_t f = 0; f < g->folder_count && g->row_count < (int)MAX_ROWS; f++) {
            g->rows[g->row_count].kind = (int16_t)(-2 - (int)f);
            g->rows[g->row_count].sub_idx = -1;
            g->row_count++;
        }
        for (uint32_t i = 0; i < mc && g->row_count < (int)MAX_ROWS; i++) {
            if (!g->mods[i].folder[0]) {
                g->rows[g->row_count].kind = (int16_t)i;
                g->rows[g->row_count].sub_idx = -1;
                g->row_count++;
            }
        }
    }
    if (g->sel >= g->row_count) g->sel = g->row_count > 0 ? g->row_count - 1 : 0;
    if (g->sel < 0) g->sel = 0;
}

#define LIST_Y0    122
#define LIST_Y1    442
#define CARD_H     62
#define CARD_GAP   2
#define CARD_STEP  (CARD_H + CARD_GAP)

static void ensure_sel_visible(mui_gfx_t *g) {
    int vis_h = LIST_Y1 - LIST_Y0;
    int total_h = g->row_count * CARD_STEP - CARD_GAP;
    int max_scroll = total_h > vis_h ? total_h - vis_h : 0;
    int row_top = g->sel * CARD_STEP;
    int row_bot = row_top + CARD_H;
    int cur = g->target_scroll_y >> 8;
    if (row_top < cur) cur = row_top;
    if (row_bot > cur + vis_h) cur = row_bot - vis_h;
    if (cur < 0) cur = 0;
    if (cur > max_scroll) cur = max_scroll;
    g->target_scroll_y = cur << 8;
}

static void go_back(mui_state_t *st, mui_gfx_t *g, MlUiApi *api) {
    if (g->view_mode == VIEW_SUBMENU) {
        int prev_mod = g->sub_mod_idx;
        if (prev_mod >= 0 && (uint32_t)prev_mod < g->mod_count && g->mods[prev_mod].folder[0]) {
            g->view_mode = VIEW_FOLDER;
        } else {
            g->view_mode = VIEW_TOP;
        }
        g->anim_slide_x = -(W << 8);
        sync_model(g, api);
        g->sel = 0;
        for (int i = 0; i < g->row_count; i++)
            if (g->rows[i].kind == prev_mod) { g->sel = i; break; }
        g->target_scroll_y = 0;
        ensure_sel_visible(g);
        g->anim_focus_y = (g->sel * CARD_STEP) << 8;
    } else if (g->view_mode == VIEW_FOLDER) {
        int prev_f = g->folder_idx;
        g->view_mode = VIEW_TOP;
        g->anim_slide_x = -(W << 8);
        sync_model(g, api);
        g->sel = (prev_f >= 0 && prev_f < g->row_count) ? prev_f : 0;
        g->target_scroll_y = 0;
        ensure_sel_visible(g);
        g->anim_focus_y = (g->sel * CARD_STEP) << 8;
    }
    st->in_subview = (g->view_mode != VIEW_TOP) ? 1u : 0u;
}

static void activate_row(mui_state_t *st, mui_gfx_t *g, MlUiApi *api, int dir, uint32_t t_ms) {
    if (g->sel < 0 || g->sel >= g->row_count) return;
    mui_row_t r = g->rows[g->sel];
    if (g->view_mode == VIEW_SUBMENU) {
        uint32_t mi = (uint32_t)r.kind;
        if (r.sub_idx < 0) {
            int rc = api->toggle_mod(mi);
            sync_model(g, api);
            if (mi < g->mod_count)
                set_toast(g, g->mods[mi].name, rc > 0 ? "ON" : (rc == 0 ? "OFF" : "ERR"),
                          rc > 0 ? C_ORANGE : (rc == 0 ? C_DIM : C_RED), t_ms);
        } else {
            uint32_t s = (uint32_t)r.sub_idx;
            if (mi < g->mod_count && s < g->mods[mi].sub_count) {
                uint8_t cnt = g->mods[mi].sub_items[s].opt_count;
                if (cnt > 0u) {
                    int nxt = (int)g->mods[mi].sub_vals[s] + (dir < 0 ? -1 : 1);
                    if (nxt < 0) nxt = (int)cnt - 1;
                    if (nxt >= (int)cnt) nxt = 0;
                    api->set_sub_val(mi, s, (uint8_t)nxt);
                    sync_model(g, api);
                    set_toast(g, g->mods[mi].sub_items[s].label,
                              g->mods[mi].sub_items[s].opts[nxt], C_ORANGE, t_ms);
                }
            }
        }
        return;
    }
    if (r.kind <= -2) {
        g->folder_idx = -r.kind - 2;
        g->view_mode = VIEW_FOLDER;
        g->anim_slide_x = (W << 8);
        sync_model(g, api);
        g->sel = 0;
        g->target_scroll_y = 0;
        g->anim_scroll_y = 0;
        g->anim_focus_y = 0;
        st->in_subview = 1u;
        return;
    }
    uint32_t mi = (uint32_t)r.kind;
    if (mi >= g->mod_count) return;
    if (g->mods[mi].sub_count > 0u && !g->mods[mi].invalid) {
        g->sub_mod_idx = (int)mi;
        g->view_mode = VIEW_SUBMENU;
        g->anim_slide_x = (W << 8);
        sync_model(g, api);
        g->sel = 0;
        g->target_scroll_y = 0;
        g->anim_scroll_y = 0;
        g->anim_focus_y = 0;
        st->in_subview = 1u;
        return;
    }
    int was_action = g->mods[mi].is_action;
    int was_on = g->mods[mi].enabled;
    int rc = api->toggle_mod(mi);
    sync_model(g, api);
    if (!st->on) {
        /* User switched Mods UI itself OFF: yield and restore classic Sony menu rows */
        st->ui_active = 0u;
        api->ui_active = 0u;
        if (api->force_stock_refresh) api->force_stock_refresh();
        return;
    }
    if (was_action && !was_on && rc > 0) {
        st->ui_active = 0u;
        api->ui_active = 0u;
        return;
    }
    if (mi < g->mod_count)
        set_toast(g, g->mods[mi].name, rc > 0 ? "ON" : (rc == 0 ? "OFF" : "ERR"),
                  rc > 0 ? C_ORANGE : (rc == 0 ? C_DIM : C_RED), t_ms);
}

/* ---------------- 60 FPS Q8.8 Fixed-Point Animation Step ---------------- */
static int32_t approach_q8(int32_t cur, int32_t target, int shift) {
    int32_t diff = target - cur;
    if (diff == 0) return cur;
    int32_t step = diff >> shift;
    if (step == 0) step = diff > 0 ? 1 : -1;
    cur += step;
    if ((diff > 0 && cur > target) || (diff < 0 && cur < target)) cur = target;
    return cur;
}

static int step_animations(mui_gfx_t *g, uint32_t t_ms) {
    int moving = 0;
    int32_t prev;

    prev = g->anim_enter;
    g->anim_enter = approach_q8(g->anim_enter, 256, 2);
    if (g->anim_enter != prev) moving = 1;

    prev = g->anim_slide_x;
    g->anim_slide_x = approach_q8(g->anim_slide_x, 0, 2);
    if (g->anim_slide_x != prev) moving = 1;

    prev = g->anim_scroll_y;
    g->anim_scroll_y = approach_q8(g->anim_scroll_y, g->target_scroll_y, 2);
    if (g->anim_scroll_y != prev) moving = 1;

    int32_t target_fy = (g->sel * CARD_STEP) << 8;
    prev = g->anim_focus_y;
    g->anim_focus_y = approach_q8(g->anim_focus_y, target_fy, 2);
    if (g->anim_focus_y != prev) moving = 1;

    for (uint32_t i = 0; i < g->mod_count && i < MAX_MODS; i++) {
        int32_t tk = g->mods[i].enabled ? 256 : 0;
        prev = g->anim_knob[i];
        g->anim_knob[i] = approach_q8(g->anim_knob[i], tk, 2);
        if (g->anim_knob[i] != prev) moving = 1;
    }

    int32_t target_toast = (g->toast_msg[0] && (int32_t)(g->toast_until_ms - t_ms) > 0) ? 256 : 0;
    prev = g->anim_toast;
    g->anim_toast = approach_q8(g->anim_toast, target_toast, 2);
    if (g->anim_toast != prev) moving = 1;
    if (target_toast == 0 && g->anim_toast == 0) g->toast_msg[0] = 0;

    return moving;
}

/* ---------------- Hasselblad Minimalist Dark Renderer (y = 66..479) ---------------- */
static void draw_chevron(mui_gfx_t *g, int cx, int cy, int size, int dir_right, uint32_t col) {
    /* Crisp minimalist '<' (dir_right=0) or '>' (dir_right=1) stroke chevron */
    for (int i = 0; i <= size; i++) {
        int x = dir_right ? (cx - size / 2 + i) : (cx + size / 2 - i);
        int dy = size - i;
        fill_rect(g, x, cy - dy - 1, 3, 3, col);
        fill_rect(g, x, cy + dy - 1, 3, 3, col);
    }
}

static void draw_toggle_pill(mui_gfx_t *g, int x, int y, int32_t knob_q8) {
    /* Iconic Hasselblad orange pill switch: 76x38, crisp 2px white border, large white knob */
    uint32_t t = (uint32_t)(knob_q8 < 0 ? 0 : (knob_q8 > 255 ? 255 : knob_q8));
    uint32_t track = mix_col(C_TRACK_OFF, C_ORANGE, t);
    uint32_t border = mix_col(C_BORDER_OF, C_TEXT, t);
    round_rect(g, x, y, 76, 38, 19, track);
    round_border(g, x, y, 76, 38, 19, 2, border);
    int kx = x + 3 + (int)((36u * t) >> 8);
    round_rect(g, kx, y + 3, 32, 32, 16, C_TEXT);
}

static void render_frame(mui_gfx_t *g) {
    gfx_reset_clip(g);
    /* Pure OLED-black canvas strictly below Sony's stock top tab bar */
    fill_rect(g, 0, CONTENT_Y0, W, H - CONTENT_Y0, C_BG);

    /* Subtle hairline separator right below Sony's stock tab bar + Hasselblad orange accent under Tab 7 */
    fill_rect(g, 0, CONTENT_Y0, W, 1, C_ROW_LINE);
    fill_rect(g, 710, CONTENT_Y0, 124, 2, C_ORANGE);

    /* Minimalist centered header (y = 67..118) */
    int enter_dy = ((256 - g->anim_enter) * 16) >> 8;
    int slide_dx = g->anim_slide_x >> 8;

    const char *title = "Mods";
    if (g->view_mode == VIEW_FOLDER && g->folder_idx >= 0) {
        title = g->folder_names[g->folder_idx];
    } else if (g->view_mode == VIEW_SUBMENU && g->sub_mod_idx >= 0) {
        title = g->mods[g->sub_mod_idx].name;
    }

    if (g->view_mode != VIEW_TOP) {
        /* Crisp minimalist '<' chevron on the far left (touchable back area) */
        draw_chevron(g, 38, 93, 10, 0, C_TEXT);
    }

    /* Centered white title */
    int tw = text_w24(title);
    draw_text24(g, (W - tw) / 2, 76, title, C_TEXT);

    /* Subtle right-aligned active count or item index */
    if (g->view_mode == VIEW_TOP) {
        uint32_t active_cnt = 0;
        for (uint32_t i = 0; i < g->mod_count; i++)
            if (g->mods[i].enabled) active_cnt++;
        char cnt_buf[20], *p = cnt_buf;
        p = put_uint(p, active_cnt);
        p = put_str(p, " Active");
        *p = 0;
        int cw = text_w19(cnt_buf);
        draw_text19(g, W - 32 - cw, 82, cnt_buf, active_cnt ? C_ORANGE : C_DIM);
    } else if (g->row_count > 0) {
        char idx_buf[20], *p = idx_buf;
        p = put_uint(p, (uint32_t)(g->sel + 1));
        p = put_str(p, " / ");
        p = put_uint(p, (uint32_t)g->row_count);
        *p = 0;
        int iw = text_w19(idx_buf);
        draw_text19(g, W - 32 - iw, 82, idx_buf, C_DIM);
    }

    /* Crisp Hasselblad hairline divider under header */
    fill_rect(g, 0, 118, W, 1, C_LINE);

    /* Scrollable flat list area */
    gfx_clip(g, 0, LIST_Y0, W, LIST_Y1 - LIST_Y0);
    int scroll_px = g->anim_scroll_y >> 8;

    if (g->row_count == 0) {
        const char *empty = "No mods found";
        int ew = text_w24(empty);
        draw_text24(g, (W - ew) / 2, 250, empty, C_DIM);
    } else {
        /* Smoothly gliding 60 FPS focus row highlight + Hasselblad orange left bar */
        int fy = LIST_Y0 + (g->anim_focus_y >> 8) - scroll_px + enter_dy;
        fill_rect(g, slide_dx, fy, W, CARD_H, C_ROW_HI);
        fill_rect(g, slide_dx, fy + 8, 4, CARD_H - 16, C_ORANGE);

        for (int i = 0; i < g->row_count; i++) {
            int cy = LIST_Y0 + i * CARD_STEP - scroll_px + enter_dy;
            if (cy + CARD_H < LIST_Y0 || cy > LIST_Y1) continue;
            int is_sel = (i == g->sel);
            int cx = slide_dx;
            int text_y = cy + 15;
            mui_row_t r = g->rows[i];

            /* Subtle hairline divider between rows */
            fill_rect(g, cx + 28, cy + CARD_H, W - 56, 1, C_ROW_LINE);

            if (g->view_mode == VIEW_SUBMENU) {
                uint32_t mi = (uint32_t)r.kind;
                const MlUiModInfo *m = &g->mods[mi];
                if (r.sub_idx < 0) {
                    draw_text24(g, cx + 32, text_y, "Enable", C_TEXT);
                    if (m->invalid) {
                        int ew = text_w24("ERR");
                        draw_text24(g, cx + W - 36 - ew, text_y, "ERR", C_RED);
                    } else {
                        draw_toggle_pill(g, cx + W - 110, cy + 12, g->anim_knob[mi]);
                    }
                } else {
                    uint32_t s = (uint32_t)r.sub_idx;
                    uint8_t v = m->sub_vals[s] < m->sub_items[s].opt_count ? m->sub_vals[s] : 0u;
                    draw_text24(g, cx + 32, text_y, m->sub_items[s].label, C_TEXT);
                    const char *val = m->sub_items[s].opts[v];
                    int vw = text_w24(val);
                    draw_text24(g, cx + W - 36 - vw, text_y, val, is_sel ? C_ORANGE : C_TEXT);
                }
            } else if (r.kind <= -2) {
                uint32_t fi = (uint32_t)(-r.kind - 2);
                const char *fn = g->folder_names[fi];
                const char *active_name = 0;
                for (uint32_t k = 0; k < g->mod_count; k++)
                    if (g->mods[k].enabled && str_eq(g->mods[k].folder, fn)) { active_name = g->mods[k].name; break; }
                draw_text24(g, cx + 32, text_y, fn, C_TEXT);
                if (active_name) {
                    int aw = text_w19(active_name);
                    draw_text19(g, cx + W - 64 - aw, cy + 20, active_name, C_ORANGE);
                }
                draw_chevron(g, cx + W - 40, cy + CARD_H / 2, 9, 1, C_TEXT);
            } else {
                uint32_t mi = (uint32_t)r.kind;
                const MlUiModInfo *m = &g->mods[mi];
                draw_text24(g, cx + 32, text_y, m->name, C_TEXT);

                if (m->invalid) {
                    int ew = text_w24("ERR");
                    draw_text24(g, cx + W - 36 - ew, text_y, "ERR", C_RED);
                } else if (m->sub_count > 0u) {
                    if (m->enabled) {
                        int ow = text_w19("ON");
                        draw_text19(g, cx + W - 64 - ow, cy + 20, "ON", C_ORANGE);
                    }
                    draw_chevron(g, cx + W - 40, cy + CARD_H / 2, 9, 1, C_TEXT);
                } else if (m->is_action) {
                    const char *lbl = m->enabled ? (m->status_text[0] ? m->status_text : "Active") : "Run";
                    int lw = text_w24(lbl);
                    draw_text24(g, cx + W - 64 - lw, text_y, lbl, m->enabled ? C_ORANGE : C_DIM);
                    draw_chevron(g, cx + W - 40, cy + CARD_H / 2, 9, 1, C_TEXT);
                } else {
                    draw_toggle_pill(g, cx + W - 110, cy + 12, g->anim_knob[mi]);
                }
            }
        }

        /* Ultra-thin Hasselblad orange scrollbar when list overflows */
        int vis_h = LIST_Y1 - LIST_Y0;
        int total_h = g->row_count * CARD_STEP - CARD_GAP;
        if (total_h > vis_h) {
            int max_s = total_h - vis_h;
            int bar_h = (int)u32_div((uint32_t)(vis_h * vis_h), (uint32_t)total_h);
            if (bar_h < 32) bar_h = 32;
            int bar_y = LIST_Y0 + (int)u32_div((uint32_t)(scroll_px * (vis_h - bar_h)), (uint32_t)max_s);
            round_rect(g, W - 8, bar_y, 3, bar_h, 1, C_ORANGE);
        }
    }

    /* Minimalist animated toast */
    gfx_reset_clip(g);
    if (g->anim_toast > 4 && g->toast_msg[0]) {
        int tw2 = text_w19(g->toast_msg) + 40;
        if (tw2 > W - 60) tw2 = W - 60;
        int tx = (W - tw2) / 2;
        int ty = 398 + (((256 - g->anim_toast) * 28) >> 8);
        round_rect(g, tx, ty, tw2, 36, 18, C_TOAST_BG);
        round_border(g, tx, ty, tw2, 36, 18, 1, g->toast_col);
        draw_text19(g, tx + 20, ty + 8, g->toast_msg, C_TEXT);
    }

    /* Minimalist footer (y = 446..479) */
    fill_rect(g, 0, 446, W, 1, C_ROW_LINE);
    const char *hint = (g->view_mode == VIEW_TOP)
        ? "Tap / OK: Toggle     L / R: Switch Tab     MENU: Close"
        : "Tap / OK: Change     < / Left: Back     MENU: Close";
    int hw = text_w19(hint);
    draw_text19(g, (W - hw) / 2, 453, hint, C_FAINT);
}

/* ---------------- Touch & Key Event Processing ---------------- */
static int is_touch_code(uint32_t code) {
    return (code >= 0x11013001u && code <= 0x11013004u) ||
           code == TP_CODE_A || code == TP_CODE_B || code == TP_CODE_C || code == TP_CODE_D;
}

static void process_events(mui_state_t *st, mui_gfx_t *g, MlUiApi *api, uint32_t t_ms) {
    while (st->evt_tail != st->evt_head) {
        mui_evt_t e = st->evt[st->evt_tail % EVT_SLOTS];
        st->evt_tail++;

        if (is_touch_code(e.code)) {
            /* Convert 640x480 OSD touch coords to 854x480 logical coords */
            int lx = (int)u32_div((uint32_t)((e.tp_x < 0 ? 0 : e.tp_x) * W), (uint32_t)PW);
            int ly = (int)(e.tp_y < 0 ? 0 : e.tp_y);
            if (e.status == 1) {
                g->tp_down = 1;
                g->tp_dragging = 0;
                g->tp_start_x = g->tp_last_x = lx;
                g->tp_start_y = g->tp_last_y = ly;
                g->tp_scroll_start = g->target_scroll_y;
            } else if (e.status == 0) {
                if (g->tp_down) {
                    int dx = lx - g->tp_start_x;
                    int dy = ly - g->tp_start_y;
                    g->tp_down = 0;
                    if (!g->tp_dragging && iabs(dx) < 28 && iabs(dy) < 24) {
                        /* Tap */
                        if (g->view_mode != VIEW_TOP && ly >= CONTENT_Y0 && ly < LIST_Y0 && lx < 160) {
                            go_back(st, g, api);
                        } else if (ly >= LIST_Y0 && ly < LIST_Y1 && g->row_count > 0) {
                            int y_in_list = (ly - LIST_Y0) + (g->anim_scroll_y >> 8);
                            int hit = (int)u32_div((uint32_t)(y_in_list < 0 ? 0 : y_in_list), (uint32_t)CARD_STEP);
                            if (hit >= 0 && hit < g->row_count) {
                                g->sel = hit;
                                ensure_sel_visible(g);
                                activate_row(st, g, api, 1, t_ms);
                            }
                        }
                    } else if (g->view_mode != VIEW_TOP && dx > 90 && iabs(dy) < 60) {
                        /* Swipe right to go back */
                        go_back(st, g, api);
                    }
                }
                g->tp_dragging = 0;
            } else if (g->tp_down) {
                /* Move / drag */
                int dy = ly - g->tp_start_y;
                if (iabs(dy) > 14) g->tp_dragging = 1;
                if (g->tp_dragging) {
                    int vis_h = LIST_Y1 - LIST_Y0;
                    int total_h = g->row_count * CARD_STEP - CARD_GAP;
                    int max_s = total_h > vis_h ? total_h - vis_h : 0;
                    int ns = (g->tp_scroll_start >> 8) - dy;
                    if (ns < 0) ns = 0;
                    if (ns > max_s) ns = max_s;
                    g->target_scroll_y = ns << 8;
                }
                g->tp_last_x = lx;
                g->tp_last_y = ly;
            }
            continue;
        }

        /* Wheel / top dial */
        if (e.code == KEY_WHEEL || e.code == KEY_DIAL) {
            if (e.status != 0 && g->row_count > 0) {
                g->sel += (e.status > 0) ? 1 : -1;
                if (g->sel < 0) g->sel = g->row_count - 1;
                if (g->sel >= g->row_count) g->sel = 0;
                ensure_sel_visible(g);
            }
            continue;
        }

        /* Tactile keys: accept press (status == 1) or hold-repeat */
        if (e.status != 1 && e.status != 2 && e.repeat == 0u) continue;
        if (e.status == 0) continue;

        if (e.code == KEY_UP && g->row_count > 0) {
            g->sel = (g->sel > 0) ? g->sel - 1 : g->row_count - 1;
            ensure_sel_visible(g);
        } else if (e.code == KEY_DOWN && g->row_count > 0) {
            g->sel = (g->sel + 1 < g->row_count) ? g->sel + 1 : 0;
            ensure_sel_visible(g);
        } else if (e.code == KEY_CENTER) {
            activate_row(st, g, api, 1, t_ms);
        } else if (e.code == KEY_RIGHT && g->view_mode == VIEW_SUBMENU) {
            activate_row(st, g, api, 1, t_ms);
        } else if (e.code == KEY_LEFT && g->view_mode != VIEW_TOP) {
            if (g->view_mode == VIEW_SUBMENU && g->sel > 0) {
                activate_row(st, g, api, -1, t_ms);
            } else {
                go_back(st, g, api);
            }
        }
    }
}

/* ---------------- 60 FPS Single-Owner Render Thread ---------------- */
/* Exit this thread after unmapping its own stack. The munmap and exit syscalls
 * run in one asm block: any C call after the munmap would push a frame onto the
 * just-unmapped stack. Never returns. */
__attribute__((noreturn)) static void thread_unstack_exit(uint32_t stack_base, uint32_t stack_len) {
    register uint32_t b __asm__("r2") = stack_base;
    register uint32_t l __asm__("r3") = stack_len;
    __asm__ volatile(
        "mov r0, r2\n\t"
        "mov r1, r3\n\t"
        "mov r7, #91\n\t" /* munmap */
        "svc #0\n\t"
        "mov r7, #1\n\t"  /* exit */
        "mov r0, #0\n\t"
        "svc #0\n\t"
        : : "r"(b), "r"(l) : "memory");
    for (;;) { __asm__ volatile("" ::: "memory"); }
}

__attribute__((noreturn, used)) static void mui_thread(uint32_t my_stack) { /* own stack base, passed via clone */
    mui_state_t *st = (mui_state_t *)__smod_bss;
    __sync_synchronize(); /* acquire: pairs with start_thread's thread_gen store before clone */
    uint32_t my_gen = st->thread_gen;
    sc3(172 /* prctl */, 15 /* PR_SET_NAME */, (long)"ModsUI", 0);
    mui_log(st, "thread", my_gen);

    mui_gfx_t *g = (mui_gfx_t *)st->gfx_mem;
    uint32_t gfx_sz = (sizeof(mui_gfx_t) + 0xfffu) & ~0xfffu;
    if (!g) {
        long m = sc6(192 /* mmap2 */, 0, (long)gfx_sz, 3, 0x22, -1, 0);
        if (m < 0 && m > -4096) {
            mui_log(st, "gfx_oom", (uint32_t)m);
            if (my_stack) thread_unstack_exit(my_stack, 65536u);
            sc3(1 /* exit */, 0, 0, 0);
        }
        g = (mui_gfx_t *)m;
        st->gfx_mem = g;
    }
    gfx_init_tables(g);

    uint32_t last_enter_seq = 0u;
    uint32_t last_render_seq = 0u;
    uint32_t was_active = 0u;
    uint32_t need_redraw = 0u;

    for (;;) {
        /* Acquire barrier: pairs with the producer's __sync_synchronize() before it publishes
         * evt_head (hook thread) and with the plain lifecycle stores (mui_life thread_gen/on);
         * without it the reads below lean on sleep_ms's syscall asm barrier alone. */
        __sync_synchronize();
        if (st->thread_gen != my_gen) {
            bus_sub_release(st);
            mui_log(st, "thread_exit", my_gen);
            /* Superseded by the next ON's thread (MLv2 zeroes BSS there, losing
             * gfx_mem and the stack base): release both mappings before exiting so
             * ON cycles do not orphan ~2.3 MB + 64 KiB each. g is ours alone. */
            if (g) {
                if (st->gfx_mem == (void *)g) st->gfx_mem = 0;
                sc3(91 /* munmap */, (long)g, (long)gfx_sz, 0);
            }
            if (my_stack) thread_unstack_exit(my_stack, 65536u);
            sc3(1 /* exit */, 0, 0, 0);
        }
        uint32_t t = now_ms();
        if (st->menu_down_ms && (int32_t)(t - st->menu_down_ms) > (int32_t)ESCAPE_MS)
            st->escape = 1u;

        if (!st->on || st->escape) {
            bus_sub_release(st);
            if (was_active) {
                st->ui_active = 0u;
                st->in_subview = 0u;
                MlUiApi *a = get_ui_api(st);
                if (a) a->ui_active = 0u;
                was_active = 0u;
            }
            sleep_ms(40u);
            continue;
        }

        if (!st->shim_slot_addr) {
            if (!discover_maps(st)) { sleep_ms(200u); continue; }
            mui_log(st, "shim_ok", st->shim_slot_addr);
        }

        bus_sub_ensure(st);

        MlUiApi *api = get_ui_api(st);
        if (!api) { sleep_ms(100u); continue; }

        if (st->dyn_dirty || !st->osd_a) {
            if (resolve_osd_planes(st, 1) && !(st->log_flags & 2u)) {
                st->log_flags |= 2u;
                mui_log(st, "maps_ok", (uint32_t)st->osd_a);
            }
        }

        if (!api->on_mods_tab) {
            if (was_active) {
                st->ui_active = 0u;
                st->in_subview = 0u;
                api->ui_active = 0u;
                was_active = 0u;
                mui_log(st, "leave_tab", 0u);
            }
            sleep_ms(25u);
            continue;
        }

        /* Entered or refreshed Tab 7 (Mods) */
        uint32_t seq = api->enter_seq;
        if (!was_active || seq != last_enter_seq) {
            last_enter_seq = seq;
            if (!was_active) {
                /* Wait briefly so Sony finishes drawing the stock top tab bar into OSD */
                sleep_ms(45u);
                if (!api->on_mods_tab || !st->on || st->escape) continue;
                if (!resolve_osd_planes(st, 1)) {
                    sleep_ms(30u);
                    continue;
                }
                g->view_mode = VIEW_TOP;
                g->sel = 0;
                g->target_scroll_y = 0;
                g->anim_scroll_y = 0;
                g->anim_focus_y = 0;
                g->anim_slide_x = 0;
                g->anim_enter = 0;
                st->in_subview = 0u;
                st->evt_tail = st->evt_head;
                sync_model(g, api);
                for (uint32_t i = 0; i < g->mod_count && i < MAX_MODS; i++)
                    g->anim_knob[i] = g->mods[i].enabled ? 256 : 0;
                st->ui_active = 1u;
                api->ui_active = 1u;
                was_active = 1u;
                last_render_seq = st->render_seq;
                mui_log(st, "enter_tab", g->mod_count);
            } else {
                sync_model(g, api);
            }
            g->force_full = 1;
            need_redraw = 1u;
        }

        if (!st->ui_active) {
            /* Yielded by MENU / Playback / Fn press */
            api->ui_active = 0u;
            api->on_mods_tab = 0u;
            was_active = 0u;
            st->in_subview = 0u;
            sleep_ms(30u);
            continue;
        }

        if (st->dyn_dirty) {
            resolve_osd_planes(st, 1);
            g->force_full = 1;
            need_redraw = 1u;
        }
        if (st->render_seq != last_render_seq) {
            last_render_seq = st->render_seq;
            g->force_full = 1;
            need_redraw = 1u;
        }

        if (st->evt_tail != st->evt_head) {
            process_events(st, g, api, t);
            need_redraw = 1u;
            if (!st->ui_active) continue;
        }

        int moving = step_animations(g, t);
        if (moving || need_redraw) {
            render_frame(g);
            flush_to_osd(st, g);
            need_redraw = 0u;
            sleep_ms(16u); /* ~60 FPS while animating */
        } else {
            sleep_ms(16u); /* responsive 60 Hz polling, zero OSD writes when idle */
        }
    }
}

static void start_thread(mui_state_t *st) {
    st->thread_gen++;
    long stk = sc6(192, 0, 65536, 3, 0x22, -1, 0);
    if (stk < 0 && stk > -4096) { mui_log(st, "stack_fail", (uint32_t)stk); return; }
    register long r0 __asm__("r0") = 0x00050f00; /* VM|FS|FILES|SIGHAND|THREAD|SYSVSEM */
    register long r1 __asm__("r1") = stk + 65536 - 64;
    register long r2 __asm__("r2") = 0, r3 __asm__("r3") = 0, r4 __asm__("r4") = 0;
    register long r5 __asm__("r5") = (long)mui_thread;
    register long r6 __asm__("r6") = stk;        /* child arg: own stack base */
    register long r7 __asm__("r7") = 120;        /* clone */
    __asm__ volatile(
        "svc #0\n\t"
        "cmp r0, #0\n\t"
        "bne 1f\n\t"
        "mov r0, r6\n\t"
        "blx r5\n\t"
        "movs r7, #1\n\t"
        "svc #0\n\t"
        "1:\n\t"
        : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r6), "r"(r7) : "memory", "cc", "lr");
    mui_log(st, "clone", (uint32_t)r0);
    if (r0 < 0 && r0 > -4096) { /* clone failed: no thread owns the stack yet */
        sc3(91 /* munmap */, stk, 65536, 0);
    }
}

/* ---------------- InfraInput::SendAttachEvent hook ---------------- */
__attribute__((visibility("default")))
uint32_t mui_send_hook(void *self, void *node, void *ev) {
    mui_state_t *st = (mui_state_t *)__smod_bss;
    if (ev && st->on && !st->escape) {
        const volatile uint32_t *e = (const volatile uint32_t *)ev;
        uint32_t code = e[0], status = e[2];
        if (code == KEY_MENU)
            st->menu_down_ms = (status == 1u) ? (now_ms() | 1u) : 0u;

        if (st->ui_active) {
            if (e[1] != 0u && st->tp_logged < 6u) {
                st->tp_logged++;
                mui_log(st, "tp_code", code);
                mui_log(st, "tp_xy", e[1]);
                mui_log(st, "tp_st", status);
            }
            /* Touch events: e[1] packs y in low 16 bits, x in high 16 bits (640x480 OSD space). */
            if (is_touch_code(code)) {
                int16_t tx = (int16_t)(e[1] >> 16);
                int16_t ty = (int16_t)(e[1] & 0xFFFFu);
                /* Taps on Sony's stock top tab bar (y < 66) pass straight through to Sony! */
                if (ty >= 0 && ty < CONTENT_Y0) {
                    return mui_original_send(self, node, ev);
                }
                uint32_t h = st->evt_head;
                if (h - st->evt_tail < EVT_SLOTS) {
                    mui_evt_t *slot = &st->evt[h % EVT_SLOTS];
                    slot->code = code;
                    slot->status = (int32_t)status;
                    slot->tp_x = tx;
                    slot->tp_y = ty;
                    slot->repeat = (uint16_t)e[5];
                    __sync_synchronize();
                    st->evt_head = h + 1u;
                }
                return 0u;
            }

            /* Exit / mode-switch keys yield immediately and pass through to Sony */
            if (code == KEY_MENU || code == KEY_PLAY || code == KEY_FN ||
                code == KEY_MOVIE || code == KEY_SHUTTER || code == KEY_MODEDIAL) {
                if (status == 1u || code == KEY_MODEDIAL) {
                    st->ui_active = 0u;
                    st->in_subview = 0u;
                }
                return mui_original_send(self, node, ev);
            }

            /* At top-level Mods list, Left/Right pass through to switch Sony stock tabs */
            if (!st->in_subview && (code == KEY_LEFT || code == KEY_RIGHT)) {
                return mui_original_send(self, node, ev);
            }

            /* Navigation & dial events are swallowed and handled by our 60 FPS UI */
            if (code == KEY_UP || code == KEY_DOWN || code == KEY_CENTER ||
                code == KEY_LEFT || code == KEY_RIGHT ||
                code == KEY_WHEEL || code == KEY_DIAL) {
                uint32_t h = st->evt_head;
                if (h - st->evt_tail < EVT_SLOTS) {
                    mui_evt_t *slot = &st->evt[h % EVT_SLOTS];
                    slot->code = code;
                    slot->status = (int32_t)status;
                    slot->tp_x = 0;
                    slot->tp_y = 0;
                    slot->repeat = (uint16_t)e[5];
                    __sync_synchronize();
                    st->evt_head = h + 1u;
                }
                return 0u;
            }
        }
    }
    return mui_original_send(self, node, ev);
}

__attribute__((visibility("default")))
int mui_life(int on) {
    mui_state_t *st = (mui_state_t *)__smod_bss;
    st->escape = 0u;
    st->on = (uint32_t)(on ? 1u : 0u);
    if (!on) {
        st->ui_active = 0u;
        st->in_subview = 0u;
    }
    mui_log(st, on ? "ON" : "OFF", st->thread_gen);
    if (on) start_thread(st);
    return 0;
}
