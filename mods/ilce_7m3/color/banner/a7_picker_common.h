/* a7_picker_common.h - shared live-view picker helpers for FilmSims3D and RecipeLab (ILCE-7M3 4.04, E0869).
 *
 * Include after OSD_A_PA, OSD_B_PA and OSD_BYTES are defined. The including file defines sc3(), sc6() and
 * log_line() with the prototypes below (static, anywhere in the file).
 * Like a7_banner.h: no divide and no pointer tables (each mod's relocation count is asserted).
 *
 * 1. Preset key  - a key that reopens the preset carousel from live view while the mod stays ON.
 * 2. Picture Profile - the stock read of the active Picture Profile number (viewUnified2.so 4.04).
 * 3. OSD scanout follower - reads the VPH ch53 (panel OSD) DMA base so the banner also reaches an OSD
 *    buffer other than 0x22a80000 / 0x22b16000 (suspected movie-mode gap, E0867), runtime-checked only. */
#ifndef A7_PICKER_COMMON_H
#define A7_PICKER_COMMON_H
#include <stdint.h>

static long sc3(long n, long a, long b, long c);
static long sc6(long n, long a, long b, long c, long d, long e, long f);
static void log_line(const char *tag, uint32_t v);

/* ---------------- 1. Preset key ----------------
 * 4.04 event ids from viewUnified2.so's key list {local code, event base, 0x7FFFFFFE} (press = base + 2,
 * release = base + 1), named with libObj.so's key-name table (E0869 receipt):
 *   KEY_TACT_CUSTOM  (0x066) -> 0x150102e0 and 0x150103a0   C1 (two ids per press, as on the ILCE-6400)
 *   KEY_TACT_CUSTOM2 (0x70e7) -> 0x150103b0                 C2
 *   KEY_TACT_CUSTOM3 (0x70ec) -> 0x150103e0                 C3
 *   KEY_TACT_AEL     (0x7090) -> 0x15010140                 AEL
 *   KEY_TACT_DELETE  (0x1f8)  -> 0x15010100                 C4 / trash: offered only as a LONG press (A7K_C4L).
 *       Its press id 0x15010102 is also the id core.bin posts to close MENU (post_menu_key); that post comes
 *       with MENU open (away) or is retagged by skip_first_menu, and a bare press never opens anything: the
 *       carousel opens on the release, only after A7K_HOLD_MS. The press itself still reaches the camera, so a
 *       stock C4 function (if one is assigned in shooting) fires too; leave C4 "Not set" for a clean hold.
 * Static table only: the ILCE-6400 analogue of C1 and AEL was logged on a body; these 7M3 ids were not. */
#define A7K_OFF   0u
#define A7K_C1    1u
#define A7K_C2    2u
#define A7K_C3    3u
#define A7K_AEL   4u
#define A7K_FN    5u   /* never a preset key: in the open carousel Fn sets the preset key OFF */
#define A7K_C4L   6u   /* C4 (trash) held for A7K_HOLD_MS, opens on the release */
#define A7K_C1D   7u   /* C1 pressed twice within A7K_DOUBLE_MS: 1st = stock, 2nd = half-press + carousel */
#define A7K_DEFAULT A7K_C1D  /* stored value 0 = never set = this default */
#define A7K_HOLD_MS 600u
#define A7K_DOUBLE_MS 600u
#define A7K_DIAL_GRACE_MS 2000u   /* after a C1 double press, 0x11012xxx screen-return events are not a dial turn */
#define A7K_HALF_PRESS 0x15010022u   /* KEY_TACT_LOCK press: leaves any setting screen for the viewfinder */
#define A7K_HALF_REL   0x15010021u
#define A7K_TRASH_PRESS 0x15010102u
#define A7K_TRASH_REL   0x15010101u
#define A7K_MENU_PRESS  0x15010112u
#define A7K_FN_PRESS    0x15010122u
#define A7K_PLAY_PRESS  0x150100f2u
#define A7K_PLAY_RETURN 0x150702a2u   /* ILCE-6400 playback -> shooting marker (E9276); unverified on 7M3 */

/* Candidate key of an event (C1, C2, C3, AEL, Fn, C4): (key << 4) | kind, kind 1 = press, 2 = release; 0 = other. */
static inline uint32_t a7k_decode(uint32_t id) {
    uint32_t k;
    switch (id & ~0xfu) {
    case 0x150102e0u: case 0x150103a0u: k = A7K_C1; break;
    case 0x150103b0u: k = A7K_C2; break;
    case 0x150103e0u: k = A7K_C3; break;
    case 0x15010140u: k = A7K_AEL; break;
#ifdef A7K_QEMU_FN_AS_C1
    case 0x15010120u: k = A7K_C1; break;   /* QEMU-only test build: the model has no C1 key, Fn stands in */
#else
    case 0x15010120u: k = A7K_FN; break;   /* KEY_TACT_FN (0x7095) */
#endif
    case 0x15010100u: k = A7K_C4L; break;  /* KEY_TACT_DELETE (0x1f8), C4 */
    default: return 0u;
    }
    uint32_t t = id & 0xfu;
    if (t == 2u) return (k << 4) | 1u;
    if (t == 1u) return (k << 4) | 2u;
    return 0u;
}

/* Effective preset key from the stored byte (0 = default, else key + 1). */
static inline uint32_t a7k_eff(uint32_t stored) { return stored ? stored - 1u : A7K_DEFAULT; }

/* Appends the key name ("C1", "C2", "C3", "AEL", "C4 LARGO", "C1 DOBLE" or "OFF") at buf[n]; returns the new length. Built from
 * characters, not a string table: a switch over literals becomes a relocated pointer table. */
static int a7k_name_put(char *buf, int n, uint32_t k) {
    if (k >= A7K_C1 && k <= A7K_C3) {
        buf[n++] = 'C';
        buf[n++] = (char)('0' + (int)k);
    } else if (k == A7K_AEL) {
        buf[n++] = 'A'; buf[n++] = 'E'; buf[n++] = 'L';
    } else if (k == A7K_C1D) {
        buf[n++] = 'C'; buf[n++] = '1'; buf[n++] = ' ';
        buf[n++] = 'D'; buf[n++] = 'O'; buf[n++] = 'B'; buf[n++] = 'L'; buf[n++] = 'E';
    } else if (k == A7K_C4L) {
        buf[n++] = 'C'; buf[n++] = '4'; buf[n++] = ' ';
        buf[n++] = 'L'; buf[n++] = 'A'; buf[n++] = 'R'; buf[n++] = 'G'; buf[n++] = 'O';
    } else {
        buf[n++] = 'O'; buf[n++] = 'F'; buf[n++] = 'F';
    }
    return n;
}

/* Monotonic clock in ~ms (seconds * 1000 + nanoseconds >> 20: no divide, monotonic, < 50 ms short per second). */
static inline uint32_t a7k_now_ms(void) {
    volatile long ts[2];
    ts[0] = 0; ts[1] = 0;
    sc3(263 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)ts, 0);
    return (uint32_t)ts[0] * 1000u + ((uint32_t)ts[1] >> 20);
}

/* C4 long press while the carousel is closed and C4L is the preset key. kc = a7k_decode(id).
 * Returns 0 = not a C4 event, 1 = let it reach the camera, 2 = held long enough: open the carousel and
 * swallow this release. A press that repeats while held keeps the first time stamp. */
static inline uint32_t a7k_c4_hold(volatile uint32_t *down, volatile uint32_t *t0, uint32_t kc) {
    if ((kc >> 4) != A7K_C4L) return 0u;
    if ((kc & 0xfu) == 1u) {
        if (!*down) { *t0 = a7k_now_ms(); *down = 1u; }
        return 1u;
    }
    if (!*down) return 1u;
    *down = 0u;
    return a7k_now_ms() - *t0 >= A7K_HOLD_MS ? 2u : 1u;
}

/* C1 double press (preset key A7K_C1D). C1 posts two ids per press (0x150102e2, 0x150103a2) and two per
 * release. Phases: 0 idle, 1 first press down, 2 first press released (waiting), 3 second press down,
 * 4 second press: one release done. The first press and its releases reach the camera unchanged (stock
 * action). A second press within A7K_DOUBLE_MS of the first: its first id becomes a shutter half-press
 * (A7K_HALF_PRESS) and the carousel opens, its other press id is swallowed, its first release becomes the
 * half-press release and the last one is swallowed. Too late = a new first press.
 * Returns 0 = not a C1 event, 1 = pass unchanged, 2 = pass as half-press AND open the carousel,
 * 3 = pass as half-press release, 4 = swallow. Phases 3/4 must be fed even once the carousel is open. */
static inline uint32_t a7k_c1_double(volatile uint32_t *ph, volatile uint32_t *t0, uint32_t kc) {
    if ((kc >> 4) != A7K_C1) return 0u;
    uint32_t press = (kc & 0xfu) == 1u;
    switch (*ph) {
    case 1u:
        if (!press) *ph = 2u;
        return 1u;
    case 2u:
        if (!press) return 1u;
        if (a7k_now_ms() - *t0 <= A7K_DOUBLE_MS) { *ph = 3u; return 2u; }
        *t0 = a7k_now_ms();
        *ph = 1u;
        return 1u;
    case 3u:
        if (press) return 4u;
        *ph = 4u;
        return 3u;
    case 4u:
        if (!press) { *ph = 0u; return 4u; }
        break;                                  /* a press with a release still due: start over */
    default:
        break;
    }
    if (press) { *t0 = a7k_now_ms(); *ph = 1u; }
    else *ph = 0u;
    return 1u;
}

/* Shutter half/full press ids (KEY_TACT_LOCK 0x15010020 / 0x15010250 / 0x150102b0, KEY_TACT_CAP 0x15010030):
 * the camera is back on the shooting screen. */
static inline int a7k_is_shutter(uint32_t id) {
    return id == 0x15010022u || id == 0x15010252u || id == 0x150102b2u || id == 0x15010032u;
}

/* "Away from live view" bits, tracked while the picker is closed so the preset key keeps its stock
 * function inside MENU, the Fn menu and playback. Heuristic: MENU/Fn/Playback toggle their bit, any shutter
 * press or the playback-return marker clears it. Stuck "away" only means the key acts as stock until the
 * next half-press. */
#define A7K_AWAY_MENU 1u
#define A7K_AWAY_FN   2u
#define A7K_AWAY_PLAY 4u
static inline uint32_t a7k_track_away(uint32_t away, uint32_t id) {
    if (id == A7K_MENU_PRESS) return away ^ A7K_AWAY_MENU;
    if (id == A7K_FN_PRESS) return away ^ A7K_AWAY_FN;
    if (id == A7K_PLAY_PRESS) return away ^ A7K_AWAY_PLAY;
    if (id == A7K_PLAY_RETURN) return away & ~A7K_AWAY_PLAY;
    if (a7k_is_shutter(id)) return 0u;
    return away;
}

/* ---------------- 2. Picture Profile ----------------
 * viewUnified2.so 4.04 (ACT_HLG at +0x50f5f0, same pair at 30+ other sites): the current Picture Profile
 * number is a signed 16-bit backup value, PP1..PP10 = 1..10, anything else = Off:
 *   view = CmnViewBigModelUtil::getRecViewFromDial(getInstance(), false);
 *   if (view <= 20 && ((1 << view) & 0x180080)) BackupManager::Bkup_Read_Setting_Attr(0, 0x1070ee2, buf);
 *   else                                         BackupManager::Bkup_Read(0x107031c, buf);
 * buf = {s16 0, u8 0, u8 0x11}, as the stock caller builds it. Read-only; the setting is never written. */
typedef void *(*a7pp_inst_fn)(void);
typedef int (*a7pp_view_fn)(void *self, int flag);
typedef int (*a7pp_read_fn)(int id, void *buf);
typedef int (*a7pp_attr_fn)(int attr, int id, void *buf);
#define A7PP_ID_STILL 0x0107031cu
#define A7PP_ID_ATTR  0x01070ee2u
#define A7PP_MR_MASK  0x00180080u

/* Returns the raw value (low 16 bits) | 0x10000 when the setting-attr path was used; 0xffffffff = no API. */
static uint32_t a7_pp_read(uint32_t f_inst, uint32_t f_view, uint32_t f_read, uint32_t f_attr) {
    if (!f_inst || !f_view || !f_read || !f_attr) return 0xffffffffu;
    volatile uint8_t buf[8];
    for (uint32_t i = 0u; i < 8u; i++) buf[i] = 0u;
    buf[3] = 0x11u;
    void *inst = ((a7pp_inst_fn)(uintptr_t)f_inst)();
    uint32_t view = inst ? (uint32_t)((a7pp_view_fn)(uintptr_t)f_view)(inst, 0) : 0xffu;
    uint32_t attr = view <= 20u && ((1u << view) & A7PP_MR_MASK) != 0u;
    if (attr) ((a7pp_attr_fn)(uintptr_t)f_attr)(0, (int)A7PP_ID_ATTR, (void *)buf);
    else ((a7pp_read_fn)(uintptr_t)f_read)((int)A7PP_ID_STILL, (void *)buf);
    return ((uint32_t)buf[0] | ((uint32_t)buf[1] << 8)) | (attr << 16);
}

static inline int a7_pp_active(uint32_t raw) {
    if (raw == 0xffffffffu) return 0;               /* API missing: fail open (previous behaviour) */
    return (uint16_t)((raw & 0xffffu) - 1u) <= 9u;  /* PP1..PP10 */
}

/* Warning card text (ASCII; every glyph is in the Inter atlas, no new glyphs needed). */
#define A7PP_MSG_CAP  "Desactiva Picture Profile (PP Off) para usar en video"
#define A7PP_MSG_NAME "Picture Profile activo"

/* ---------------- 3. OSD scanout follower ----------------
 * VPH AIF ch53 = panel OSD DMA, register block 0xF3441300 (VPH 0xF3440000 + AIF 0x1200 + 0x80 * 2):
 * +0x20 start address, +0x24 bytes per line, +0x2C lines - 1. The ILCE-7M3 4.04 firmware programs it with
 * 0x22A80000 / 0x22B16000, lb 0x500, 480 lines in QEMU -M sony-a7m3 (E0793); a stock ILCE-6400 read the same
 * block read-only on the body (E0717). Not yet read on a 7M3 body.
 * Each poll reads the three words. A base that is neither OSD_A nor OSD_B but has exactly the 640x480 RGBA4444
 * geometry is mapped (at most two) and drawn on only while it was the scanned base in the last 2 s. Any other
 * geometry is only logged: nothing is written to an unverified buffer. If /dev/mem refuses the VPH page, the
 * follower logs once and stays off (previous behaviour). */
#define A7S_VPH_PAGE   0xf3441000u
#define A7S_CH53_ADDR  0x320u
#define A7S_CH53_LB    0x324u
#define A7S_CH53_LINES 0x32cu
#define A7S_LB         0x500u
#define A7S_LINES_M1   0x1dfu
#define A7S_LIVE_TICKS 40u
#define A7S_LOG_MAX    16u

typedef struct {
    uint32_t vph;        /* user VA of the VPH page (read-only map), 0 = not mapped */
    uint32_t vph_err;    /* nonzero = mapping refused, never retried */
    uint32_t xva[2];     /* extra OSD planes: user VA of our own /dev/mem map */
    uint32_t xpa[2];     /*                   their physical base */
    uint32_t xseen[2];   /*                   tick when last seen as the ch53 base */
    uint32_t tick;       /* poll counter */
    uint32_t last_base;  /* last ch53 base read */
    uint32_t nlog;       /* osd53 log lines written */
} a7_scan_t;

static inline int a7s_map_failed(long m) { return (m < 0 && m > -4096) || m == 0; }

static void a7s_poll(volatile a7_scan_t *o) {
    o->tick++;
    if (!o->vph) {
        if (o->vph_err) return;
        int fd = (int)sc3(5, (long)"/dev/mem", 0x101000 /* O_RDONLY|O_SYNC */, 0);
        long m = fd >= 0 ? sc6(192, 0, 0x1000, 1 /* PROT_READ */, 1 /* MAP_SHARED */, fd, (long)(A7S_VPH_PAGE >> 12))
                         : (long)fd;
        if (fd >= 0) sc3(6, fd, 0, 0);
        if (a7s_map_failed(m)) {
            o->vph_err = m ? (uint32_t)(-m) : 0xffffu;
            log_line("osd53_err", o->vph_err);
            return;
        }
        o->vph = (uint32_t)m;
    }
    const volatile uint32_t *r = (const volatile uint32_t *)(uintptr_t)o->vph;
    uint32_t base = r[A7S_CH53_ADDR / 4u], lb = r[A7S_CH53_LB / 4u], ln = r[A7S_CH53_LINES / 4u];
    int geom = lb == A7S_LB && ln == A7S_LINES_M1;
    if (base != o->last_base) {
        o->last_base = base;
        if (o->nlog < A7S_LOG_MAX) {
            o->nlog++;
            log_line("osd53", base);
            if (!geom) log_line("osd53_geom", (lb << 16) | (ln & 0xffffu));
        }
    }
    if (!geom || (base & 0xfffu) || base < 0x10000000u || base >= 0x40000000u ||
        base == OSD_A_PA || base == OSD_B_PA) return;
    for (uint32_t i = 0u; i < 2u; i++)
        if (o->xva[i] && o->xpa[i] == base) { o->xseen[i] = o->tick; return; }
    /* New plane: a free slot, else the one not seen for longer. */
    uint32_t slot = !o->xva[0] ? 0u : (!o->xva[1] ? 1u : ((o->xseen[0] <= o->xseen[1]) ? 0u : 1u));
    if (o->xva[slot]) {
        uint32_t old = o->xva[slot];
        o->xva[slot] = 0u;
        o->xpa[slot] = 0u;
        __sync_synchronize();
        sc3(91, (long)old, (long)OSD_BYTES, 0);
    }
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101002 /* O_RDWR|O_SYNC */, 0);
    if (fd < 0) return;
    long m = sc6(192, 0, (long)OSD_BYTES, 3, 1, fd, (long)(base >> 12));
    sc3(6, fd, 0, 0);
    if (a7s_map_failed(m)) { log_line("osd53_maperr", (uint32_t)(-m)); return; }
    o->xpa[slot] = base;
    o->xseen[slot] = o->tick;
    __sync_synchronize();
    o->xva[slot] = (uint32_t)m;
    log_line("osd53_map", base);
}

/* VA of extra plane i if it may be drawn on now (scanned in the last A7S_LIVE_TICKS polls), else 0. */
static inline uint32_t a7s_live(volatile a7_scan_t *o, uint32_t i) {
    uint32_t va = o->xva[i];
    return (va && o->tick - o->xseen[i] < A7S_LIVE_TICKS) ? va : 0u;
}

#endif
