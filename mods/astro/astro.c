/* Astro.mod v1.0: astrophotography mod for Sony ILCE-7C FW 2.03 (SMOD v2 + SMNU + EXC1, no RLC1)
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 * SD filename: ASTRO.MOD (AUTO_ON=0, ALIGN(8), --excl-group 2 with StillsIQ.mod).
 *
 * Submenu (SMNU, 5 items, live-reconfigurable, --excl-group 2):
 *   0. Star-Eater  : Bypass | Stock
 *      PA 0x0390c9ea (av-cam.bin Stage_ExpRead.cpp LongExpDefectCorr gate):
 *      ctx 0x0390c9e8 = 00 2b (cmp r3, #0), 0x0390c9ec = 04 db (blt ...)
 *      Stock = 10 d0 (beq #0x6390ca0e -> long-exp 0x63e3ac1a r1=2)
 *      Bypass = 10 e0 (b #0x6390ca0e -> clean short-exp 0x63e3acb6 r1=1)
 *   1. Astro Gain  : Force HCG | Stock | Force LCG
 *      Single 4 KiB /dev/mem mmap of PA 0x037b1000:
 *      0x037b12b6 (b3 78), 0x037b1d60 (b3 79), 0x037b1e46 (b2 79)
 *   2. Bulb 14-bit : Stock | Force 1H2H
 *      Same PA 0x037b1000 page: 0x037b1e4e (b2 7a stock / 02 22 Force 1H2H)
 *   3. Night HUD   : Red Pill | Dim Red Tint | Off
 *      Dark-red-only top-right OSD pill (472, 10, 156, 26) on /dev/stream
 *      0x22AB2000/0x22B48000 (RGBA4444: bg=0x200F, br=0x900F, fg=0xF00F),
 *      optional translucent red tint (0x3005) on transparent pixels only,
 *      with optional BUS1 query_live_view()/query_fn_menu() gating.
 *   4. Thermal Log : On | Off
 *      Reads live IMG:Env Tnow (PA 0x04651a40, s16 0.01 C) and Tenv (PA 0x04651a3e)
 *      + 9x11 AE OPD sky-fog max_w2; logs ast_on/ast_cfg/ast_th (30 s)/ast_off
 *      to /tmp_bt/mods/astro.log (capped at 32 KiB via SYS_LSEEK + O_TRUNC).
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

/* ---- Linux EABI ARM syscall numbers ---- */
#define AST_SYS_READ        3
#define AST_SYS_WRITE       4
#define AST_SYS_OPEN        5
#define AST_SYS_CLOSE       6
#define AST_SYS_LSEEK       19
#define AST_SYS_MKDIR       39
#define AST_SYS_MUNMAP      91
#define AST_SYS_CLONE       120
#define AST_SYS_NANOSLEEP   162
#define AST_SYS_MMAP2       192

#define AST_O_RDONLY        0
#define AST_O_WRONLY_APP    0x0441  /* O_WRONLY|O_CREAT|O_APPEND */
#define AST_O_WRONLY_TRUNC  0x0241  /* O_WRONLY|O_CREAT|O_TRUNC */
#define AST_O_RDWR_SYNC     0x1002  /* O_RDWR|O_SYNC */
#define AST_SEEK_END        2

#define AST_PROT_R          1
#define AST_PROT_RW         3
#define AST_MAP_SHARED      1
#define AST_MAP_PRIV_ANON   0x22

/* CLONE_VM|CLONE_FS|CLONE_FILES|CLONE_SIGHAND|CLONE_THREAD|CLONE_SYSVSEM|CLONE_CHILD_CLEARTID|CLONE_CHILD_SETTID */
#define AST_CLONE_FLAGS     0x00250f00L
#define AST_WORKER_STACK_SZ 16384u
#define AST_POLL_MS         500u    /* 2 Hz worker */
#define AST_THERMAL_TICKS   60u     /* 60 x 500 ms = 30 s */
#define AST_STOP_POLL_MS    20u
#define AST_STOP_MAX_POLLS  30u
#define AST_LOCK_MAX_POLLS  40u
#define AST_LOCK_POLL_MS    5u
#define AST_LOG_MAX_BYTES   32768L

#define AST_DEVMEM_PATH     "/dev/mem"
#define AST_DIR_MODS        "/tmp_bt/mods"
#define AST_LOG_PATH        "/tmp_bt/mods/astro.log"

/* ---- Verified ILCE-7C FW 2.03 Star-Eater gate (LongExpDefectCorr, Stage_ExpRead.cpp) ---- */
#define AST_SE_PAGE_PA      0x0390c000u
#define AST_SE_OFF          0x09eau  /* 0x0390c9ea */
#define AST_SE_STOCK_HW     0xd010u  /* bytes 10 d0: beq #0x6390ca0e */
#define AST_SE_BYPASS_HW    0xe010u  /* bytes 10 e0: b   #0x6390ca0e */
#define AST_SE_CTX_PRE      0x2b00u  /* bytes 00 2b @ 0x0390c9e8: cmp r3, #0 */
#define AST_SE_CTX_POST     0xdb04u  /* bytes 04 db @ 0x0390c9ec: blt ... */

/* ---- Verified ILCE-7C FW 2.03 IMX410 Mconv + ADnum page (PA 0x037b1000) ---- */
#define AST_IMX_PAGE_PA     0x037b1000u
#define AST_S1_OFF          0x02b6u
#define AST_S2_OFF          0x0d60u
#define AST_S3_OFF          0x0e46u
#define AST_AD_OFF          0x0e4eu

#define AST_S1_STOCK        0x78b3u
#define AST_S2_STOCK        0x79b3u
#define AST_S3_STOCK        0x79b2u
#define AST_S1_HCG          0x2301u
#define AST_S2_HCG          0x2301u
#define AST_S3_HCG          0x2201u
#define AST_S1_LCG          0x2300u
#define AST_S2_LCG          0x2300u
#define AST_S3_LCG          0x2200u
#define AST_AD_STOCK        0x7ab2u
#define AST_AD_1H2H         0x2202u

/* ---- Verified ILCE-7C FW 2.03 live Imager Temperature (IMG:Env:Tnow/Tenv, 0.01 C s16) ---- */
#define AST_TEMP_PAGE_PA    0x04651000u
#define AST_TENV_OFF        0x0a3eu  /* PA 0x04651a3e */
#define AST_TNOW_OFF        0x0a40u  /* PA 0x04651a40 */

/* ---- Verified ILCE-7C FW 2.03 9x11 AE OPD sky-fog ring ---- */
#define AST_IDX_PAGE_PA     0x0447c000u
#define AST_IDX_OFF         0x0b38u
#define AST_BUF_PAGE_PA     0x04494000u
#define AST_BUF_MAP_LEN     0x2000u
#define AST_BUF0_OFF        0x0e04u
#define AST_BUF1_OFF        0x1668u
#define AST_OPD_ROWS        9u
#define AST_OPD_COLS        11u
#define AST_OPD_ROW_STRIDE  0x84u
#define AST_OPD_CELL_STRIDE 12u

/* ---- Verified ILCE-7C FW 2.03 /dev/stream RGBA4444 OSD buffers ---- */
#define AST_OSD_A_PA        0x22ab2000u
#define AST_OSD_B_PA        0x22b48000u
#define AST_OSD_W           640u
#define AST_OSD_H           480u
#define AST_OSD_MIN_BYTES   (AST_OSD_W * AST_OSD_H * 2u)
#define AST_HUD_X           472u
#define AST_HUD_Y           10u
#define AST_HUD_W           156u
#define AST_HUD_H           26u

#define AST_COL_BG          0x200Fu  /* dark red pill fill */
#define AST_COL_BR          0x900Fu  /* medium red pill border */
#define AST_COL_FG          0xF00Fu  /* bright red glyph */
#define AST_COL_TINT        0x3005u  /* subtle translucent red tint (only replaces 0x0000) */

/* Submenu config values */
#define AST_CFG_SE_BYPASS   0u
#define AST_CFG_SE_STOCK    1u
#define AST_CFG_DG_HCG      0u
#define AST_CFG_DG_STOCK    1u
#define AST_CFG_DG_LCG      2u
#define AST_CFG_14B_STOCK   0u
#define AST_CFG_14B_1H2H    1u
#define AST_CFG_HUD_PILL    0u
#define AST_CFG_HUD_TINT    1u
#define AST_CFG_HUD_OFF     2u
#define AST_CFG_TH_ON       0u
#define AST_CFG_TH_OFF      1u

struct astro_state {
    uint8_t  cfg_se;          /* +0x00: item 0 Star-Eater (0=Bypass, 1=Stock) */
    uint8_t  cfg_dg;          /* +0x01: item 1 Astro Gain (0=Force HCG, 1=Stock, 2=Force LCG) */
    uint8_t  cfg_14b;         /* +0x02: item 2 Bulb 14-bit (0=Stock, 1=Force 1H2H) */
    uint8_t  cfg_hud;         /* +0x03: item 3 Night HUD (0=Red Pill, 1=Dim Red Tint, 2=Off) */
    uint8_t  cfg_th;          /* +0x04: item 4 Thermal Log (0=On, 1=Off) */
    uint8_t  hud_drawn;       /* +0x05: 1 if pill currently drawn */
    uint8_t  tint_drawn;      /* +0x06: 1 if Dim Red Tint currently drawn */
    uint8_t  ui_paused;       /* +0x07: 1 when outside Live View (BUS1) */
    uint32_t enabled;         /* +0x08 */
    uint32_t cur_se;          /* +0x0c: 0=stock, 1=bypass */
    uint32_t cur_dg;          /* +0x10: 0=stock, 1=HCG, 2=LCG */
    uint32_t cur_14b;         /* +0x14: 0=stock, 1=1H2H */
    int32_t  last_tnow;       /* +0x18: 0.01 C */
    int32_t  last_tenv;       /* +0x1c: 0.01 C */
    uint32_t last_max_w2;     /* +0x20 */
    uint32_t last_err;        /* +0x24 */
    uint32_t thread_gen;      /* +0x28 */
    uint32_t worker_running;  /* +0x2c */
    uint32_t worker_stack;    /* +0x30 */
    uint32_t worker_tid;      /* +0x34 */
    uint32_t osd_a;           /* +0x38 */
    uint32_t osd_b;           /* +0x3c */
    uint32_t state_lock;      /* +0x40 */
    uint32_t th_ticks;        /* +0x44: ticks since last thermal log */
    uint32_t bus_api_va;      /* +0x48: optional BUS1 MlBusApi* */
    uint32_t _pad[5];         /* +0x4c..+0x5f */
};

_Static_assert(sizeof(struct astro_state) == 96u, "state size must match --bss 96");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define AST_ST ((volatile struct astro_state *)__smod_bss)

/* ---- Raw EABI syscall wrappers ---- */
static inline long ast_sc3(long nr, long a0, long a1, long a2) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory", "cc");
    return r0;
}

static inline long ast_sc6(long nr, long a0, long a1, long a2, long a3, long a4, long a5) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a0;
    register long r1 __asm__("r1") = a1;
    register long r2 __asm__("r2") = a2;
    register long r3 __asm__("r3") = a3;
    register long r4 __asm__("r4") = a4;
    register long r5 __asm__("r5") = a5;
    __asm__ volatile("svc #0"
                     : "+r"(r0)
                     : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7)
                     : "memory", "cc");
    return r0;
}

struct ast_timespec {
    long tv_sec;
    long tv_nsec;
};

static void ast_sleep_ms(uint32_t ms) {
    struct ast_timespec req;
    req.tv_sec = 0;
    req.tv_nsec = (long)ms * 1000000L;
    struct ast_timespec rem;
    for (uint32_t tries = 0u; tries < 4u; tries++) {
        rem.tv_sec = 0;
        rem.tv_nsec = 0;
        long rc = ast_sc3(AST_SYS_NANOSLEEP, (long)(uintptr_t)&req, (long)(uintptr_t)&rem, 0);
        if (rc != -4L) break; /* EINTR */
        if (rem.tv_sec <= 0 && rem.tv_nsec <= 0) break;
        req = rem;
    }
}

static int ast_lock(volatile struct astro_state *st) {
    for (uint32_t i = 0u; i < AST_LOCK_MAX_POLLS; i++) {
        if (__sync_lock_test_and_set(&st->state_lock, 1u) == 0u) return 1;
        ast_sleep_ms(AST_LOCK_POLL_MS);
    }
    return 0;
}

static void ast_unlock(volatile struct astro_state *st) {
    __sync_lock_release(&st->state_lock);
}

/* ---- Minimal freestanding string/log helpers (zero libc/div) ---- */
static char *put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *put_hex8(char *p, uint32_t v) {
    static const char hex[] = "0123456789abcdef";
    for (int s = 28; s >= 0; s -= 4) *p++ = hex[(v >> s) & 0xfu];
    return p;
}

static int32_t ast_centic_to_c(int32_t cdeg) {
    int32_t neg = (cdeg < 0) ? 1 : 0;
    uint32_t v = (uint32_t)(neg ? -cdeg : cdeg);
    int32_t q = 0;
    while (v >= 100u && q < 199) {
        v -= 100u;
        q++;
    }
    return neg ? -q : q;
}

static char *put_sdec(char *p, int32_t v) {
    if (v < 0) {
        *p++ = '-';
        v = -v;
    }
    uint32_t u = (uint32_t)v;
    uint32_t tens = 0u, hundreds = 0u;
    while (u >= 100u) { u -= 100u; hundreds++; }
    while (u >= 10u) { u -= 10u; tens++; }
    if (hundreds) *p++ = (char)('0' + hundreds);
    if (hundreds || tens) *p++ = (char)('0' + tens);
    *p++ = (char)('0' + u);
    return p;
}

static void ast_log(const char *tag, int32_t tnow, int32_t tenv, uint32_t w2, uint32_t flags, uint32_t err) {
    char buf[128];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " tn=");
    p = put_sdec(p, ast_centic_to_c(tnow));
    p = put_str(p, "C te=");
    p = put_sdec(p, ast_centic_to_c(tenv));
    p = put_str(p, "C w2=");
    p = put_hex8(p, w2);
    p = put_str(p, " fl=");
    p = put_hex8(p, flags);
    p = put_str(p, " err=");
    p = put_hex8(p, err);
    *p++ = '\n';

    (void)ast_sc3(AST_SYS_MKDIR, (long)(uintptr_t)AST_DIR_MODS, 0755, 0);
    long fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)AST_LOG_PATH, AST_O_WRONLY_APP, 0644);
    if (fd < 0) return;
    long sz = ast_sc3(AST_SYS_LSEEK, fd, 0, AST_SEEK_END);
    if (sz >= AST_LOG_MAX_BYTES) {
        (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
        fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)AST_LOG_PATH, AST_O_WRONLY_TRUNC, 0644);
        if (fd < 0) return;
    }
    (void)ast_sc3(AST_SYS_WRITE, fd, (long)(uintptr_t)buf, (long)(p - buf));
    (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
}

static uint32_t ast_flags(uint32_t se, uint32_t dg, uint32_t r14) {
    return (se & 1u) | ((dg & 3u) << 4) | ((r14 & 1u) << 8);
}

/* ---- Hardware readers / writers (fail-closed) ---- */
static inline uint16_t rd16(volatile uint8_t *base, uint32_t off) {
    return (uint16_t)((uint16_t)base[off] | ((uint16_t)base[off + 1u] << 8));
}

static inline void wr16(volatile uint8_t *base, uint32_t off, uint16_t v) {
    base[off] = (uint8_t)(v & 0xffu);
    base[off + 1u] = (uint8_t)((v >> 8) & 0xffu);
}

static int ast_write_se_mapped(volatile uint8_t *p_se, uint32_t want_bypass) {
    uint16_t pre = rd16(p_se, AST_SE_OFF - 2u);
    uint16_t post = rd16(p_se, AST_SE_OFF + 2u);
    uint16_t cur = rd16(p_se, AST_SE_OFF);
    if (pre != AST_SE_CTX_PRE || post != AST_SE_CTX_POST) return 21;
    if (cur != AST_SE_STOCK_HW && cur != AST_SE_BYPASS_HW) return 22;
    uint16_t want = want_bypass ? AST_SE_BYPASS_HW : AST_SE_STOCK_HW;
    if (cur != want) {
        wr16(p_se, AST_SE_OFF, want);
        __asm__ volatile("dsb sy\n\tisb" ::: "memory");
        if (rd16(p_se, AST_SE_OFF) != want) return 23;
    }
    return 0;
}

static int ast_imx_site_ok(volatile uint8_t *p, uint32_t off, uint16_t s, uint16_t h, uint16_t l) {
    uint16_t v = rd16(p, off);
    return (v == s || v == h || v == l);
}

static int ast_write_imx_mapped(volatile uint8_t *p_imx, uint32_t want_dg, uint32_t want_14b) {
    /* Verify surrounding context bytes at all 4 sites first (fail-closed). */
    if (rd16(p_imx, AST_S1_OFF + 2u) != 0xf884u || rd16(p_imx, AST_S1_OFF + 4u) != 0x3418u) return 1;
    if (rd16(p_imx, AST_S2_OFF + 2u) != 0xf8d4u || rd16(p_imx, AST_S2_OFF + 4u) != 0x0284u) return 2;
    if (rd16(p_imx, AST_S3_OFF + 2u) != 0x2300u || rd16(p_imx, AST_S3_OFF + 4u) != 0xf362u) return 3;
    if (rd16(p_imx, AST_AD_OFF - 2u) != 0x03c3u || rd16(p_imx, AST_AD_OFF + 2u) != 0xf36fu) return 4;

    if (!ast_imx_site_ok(p_imx, AST_S1_OFF, AST_S1_STOCK, AST_S1_HCG, AST_S1_LCG) ||
        !ast_imx_site_ok(p_imx, AST_S2_OFF, AST_S2_STOCK, AST_S2_HCG, AST_S2_LCG) ||
        !ast_imx_site_ok(p_imx, AST_S3_OFF, AST_S3_STOCK, AST_S3_HCG, AST_S3_LCG)) {
        return 5;
    }
    uint16_t cur_ad = rd16(p_imx, AST_AD_OFF);
    if (cur_ad != AST_AD_STOCK && cur_ad != AST_AD_1H2H) return 6;

    uint16_t w1 = (want_dg == 1u) ? AST_S1_HCG : (want_dg == 2u) ? AST_S1_LCG : AST_S1_STOCK;
    uint16_t w2 = (want_dg == 1u) ? AST_S2_HCG : (want_dg == 2u) ? AST_S2_LCG : AST_S2_STOCK;
    uint16_t w3 = (want_dg == 1u) ? AST_S3_HCG : (want_dg == 2u) ? AST_S3_LCG : AST_S3_STOCK;
    uint16_t wad = want_14b ? AST_AD_1H2H : AST_AD_STOCK;

    wr16(p_imx, AST_S1_OFF, w1);
    wr16(p_imx, AST_S2_OFF, w2);
    wr16(p_imx, AST_S3_OFF, w3);
    wr16(p_imx, AST_AD_OFF, wad);
    __asm__ volatile("dsb sy\n\tisb" ::: "memory");

    if (rd16(p_imx, AST_S1_OFF) != w1 || rd16(p_imx, AST_S2_OFF) != w2 ||
        rd16(p_imx, AST_S3_OFF) != w3 || rd16(p_imx, AST_AD_OFF) != wad) {
        return 7;
    }
    return 0;
}

static void ast_read_temp_mapped(volatile uint8_t *p_temp, int32_t *out_tnow, int32_t *out_tenv) {
    int16_t tn = (int16_t)rd16(p_temp, AST_TNOW_OFF);
    int16_t te = (int16_t)rd16(p_temp, AST_TENV_OFF);
    *out_tnow = (int32_t)tn;
    *out_tenv = (int32_t)te;
}

static int ast_read_opd_mapped(volatile uint8_t *p_idx, volatile uint8_t *p_buf, uint32_t *out_max_w2) {
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        uint32_t i1 = *(volatile uint32_t *)(p_idx + AST_IDX_OFF) & 1u;
        __asm__ volatile("dmb" ::: "memory");
        uint32_t base = i1 ? AST_BUF1_OFF : AST_BUF0_OFF;
        uint32_t mx = 0u;
        for (uint32_t r = 0u; r < AST_OPD_ROWS; r++) {
            uint32_t roff = base + r * AST_OPD_ROW_STRIDE;
            for (uint32_t c = 0u; c < AST_OPD_COLS; c++) {
                uint32_t w2 = *(volatile uint32_t *)(p_buf + roff + c * AST_OPD_CELL_STRIDE + 8u);
                if (w2 > mx) mx = w2;
            }
        }
        __asm__ volatile("dmb" ::: "memory");
        uint32_t i2 = *(volatile uint32_t *)(p_idx + AST_IDX_OFF) & 1u;
        if (i1 == i2) {
            *out_max_w2 = mx;
            return 0;
        }
    }
    return 8;
}

/* ---- /proc/self/maps parsing (OSD + optional BUS1) ---- */
static uint32_t ast_parse_hex(const char *s, int *consumed) {
    uint32_t v = 0u;
    int n = 0;
    for (;;) {
        char c = s[n];
        uint32_t d;
        if (c >= '0' && c <= '9') d = (uint32_t)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (uint32_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (uint32_t)(c - 'A' + 10);
        else break;
        v = (v << 4) | d;
        n++;
    }
    *consumed = n;
    return v;
}

static int ast_line_has_substr(const char *s, const char *needle) {
    for (int i = 0; s[i]; i++) {
        int j = 0;
        while (needle[j] && s[i + j] == needle[j]) j++;
        if (!needle[j]) return 1;
    }
    return 0;
}

static int ast_line_has_dev_stream(const char *s) {
    static const char needle[] = "/dev/stream";
    for (int i = 0; s[i]; i++) {
        if (i > 0 && s[i - 1] != ' ') continue;
        int j = 0;
        while (needle[j] && s[i + j] == needle[j]) j++;
        if (!needle[j] && (s[i + j] == '\0' || s[i + j] == ' ')) return 1;
    }
    return 0;
}

static uint32_t ast_maps_find_lib(const char *needle) {
    long fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)"/proc/self/maps", AST_O_RDONLY, 0);
    if (fd < 0) return 0u;
    uint32_t base = 0u;
    char rbuf[512];
    char line[256];
    int llen = 0;
    for (;;) {
        long r = ast_sc3(AST_SYS_READ, fd, (long)(uintptr_t)rbuf, (long)sizeof(rbuf));
        if (r <= 0) break;
        for (long i = 0; i < r; i++) {
            char ch = rbuf[i];
            if (ch != '\n') {
                if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                continue;
            }
            line[llen] = '\0';
            llen = 0;
            if (!ast_line_has_substr(line, needle)) continue;
            int n1 = 0;
            uint32_t lo = ast_parse_hex(line, &n1);
            if (n1 > 0 && line[n1] == '-' && lo >= 0x00100000u) {
                if (base == 0u || lo < base) base = lo;
            }
        }
    }
    (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
    return base;
}

static void ast_bus_attach(volatile struct astro_state *st) {
    st->ui_paused = 0u;
    uint32_t tc = ast_maps_find_lib("/libtestcmd.so");
    if (!tc) { st->bus_api_va = 0u; return; }
    uint32_t slot = *(const volatile uint32_t *)(uintptr_t)(tc + 0x2800u);
    if (slot < 0x00100000u || (slot & 3u) != 0u) { st->bus_api_va = 0u; return; }
    ShimState *s = (ShimState *)(uintptr_t)slot;
    if (s->magic != MLV2_SHIM_MAGIC || s->bus_api_magic != MLV2_BUS_API_MAGIC) {
        st->bus_api_va = 0u;
        return;
    }
    MlBusApi *bus = s->bus_api;
    st->bus_api_va = (uint32_t)(uintptr_t)bus;
    if (bus && bus->query_live_view) (void)bus->query_live_view();
}

static int ast_is_live_view(volatile struct astro_state *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus) return 1;
    if (bus->query_live_view && bus->query_live_view() == 0) return 0;
    if (bus->version >= 3u && bus->query_fn_menu && bus->query_fn_menu()) return 0;
    return 1;
}

static void ast_probe_osd_maps(volatile struct astro_state *st) {
    uint32_t new_a = 0u, new_b = 0u;
    long fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)"/proc/self/maps", AST_O_RDONLY, 0);
    if (fd >= 0) {
        char rbuf[512];
        char line[256];
        int llen = 0;
        for (;;) {
            long r = ast_sc3(AST_SYS_READ, fd, (long)(uintptr_t)rbuf, (long)sizeof(rbuf));
            if (r <= 0) break;
            for (long i = 0; i < r; i++) {
                char ch = rbuf[i];
                if (ch != '\n') {
                    if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                    continue;
                }
                line[llen] = '\0';
                llen = 0;
                int n1 = 0, n2 = 0, n3 = 0;
                uint32_t lo = ast_parse_hex(line, &n1);
                if (n1 <= 0 || line[n1] != '-') continue;
                uint32_t hi = ast_parse_hex(line + n1 + 1, &n2);
                if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
                int p = n1 + 1 + n2;
                while (line[p] == ' ') p++;
                int perm_ws = (line[p] == 'r' && line[p + 1] == 'w' && line[p + 2] == '-' &&
                               line[p + 3] == 's' && line[p + 4] == ' ') ? 1 : 0;
                while (line[p] && line[p] != ' ') p++;
                while (line[p] == ' ') p++;
                uint32_t pgoff = ast_parse_hex(line + p, &n3);
                if (n3 <= 0 || !perm_ws || lo < 0x01000000u || lo >= 0xF0000000u || hi <= lo) continue;
                if ((hi - lo) < AST_OSD_MIN_BYTES) continue;
                if (!ast_line_has_dev_stream(line)) continue;
                if (pgoff == AST_OSD_A_PA) new_a = lo;
                else if (pgoff == AST_OSD_B_PA) new_b = lo;
            }
        }
        (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
    }
    st->osd_a = new_a;
    st->osd_b = new_b;
    __sync_synchronize();
}

/* ---- Red Night HUD renderer ---- */
static uint8_t ast_glyph_row(char c, uint32_t row) {
    static const uint8_t glyphs[21][8] = {
        { '0', 0x0E,0x11,0x13,0x15,0x19,0x11,0x0E },
        { '1', 0x04,0x0C,0x04,0x04,0x04,0x04,0x0E },
        { '2', 0x0E,0x11,0x01,0x06,0x08,0x10,0x1F },
        { '3', 0x1E,0x01,0x01,0x0E,0x01,0x01,0x1E },
        { '4', 0x02,0x06,0x0A,0x12,0x1F,0x02,0x02 },
        { '5', 0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E },
        { '6', 0x06,0x08,0x10,0x1E,0x11,0x11,0x0E },
        { '7', 0x1F,0x01,0x02,0x04,0x08,0x08,0x08 },
        { '8', 0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E },
        { '9', 0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C },
        { '-', 0x00,0x00,0x00,0x1F,0x00,0x00,0x00 },
        { ' ', 0x00,0x00,0x00,0x00,0x00,0x00,0x00 },
        { 'C', 0x0E,0x11,0x10,0x10,0x10,0x11,0x0E },
        { 'E', 0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F },
        { 'G', 0x0E,0x11,0x10,0x17,0x11,0x11,0x0F },
        { 'H', 0x11,0x11,0x11,0x1F,0x11,0x11,0x11 },
        { 'K', 0x11,0x12,0x14,0x18,0x14,0x12,0x11 },
        { 'L', 0x10,0x10,0x10,0x10,0x10,0x10,0x1F },
        { 'S', 0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E },
        { 'T', 0x1F,0x04,0x04,0x04,0x04,0x04,0x04 },
        { 'B', 0x1E,0x11,0x11,0x1E,0x11,0x11,0x1E },
    };
    if (row >= 7u) return 0u;
    for (uint32_t i = 0u; i < 21u; i++) {
        if (glyphs[i][0] == (uint8_t)c) return glyphs[i][1u + row];
    }
    return 0u;
}

static void ast_hud_fill(volatile uint16_t *fb, uint16_t col) {
    for (uint32_t y = AST_HUD_Y; y < AST_HUD_Y + AST_HUD_H; y++) {
        volatile uint16_t *row = fb + y * AST_OSD_W;
        for (uint32_t x = AST_HUD_X; x < AST_HUD_X + AST_HUD_W; x++) row[x] = col;
    }
}

static void ast_tint_apply(volatile uint16_t *fb, uint16_t from, uint16_t to) {
    uint32_t total = AST_OSD_W * AST_OSD_H;
    for (uint32_t i = 0u; i < total; i++) {
        if (fb[i] == from) fb[i] = to;
    }
}

static void ast_hud_draw_fb(volatile uint16_t *fb, const char *text, uint32_t len) {
    for (uint32_t ry = 0u; ry < AST_HUD_H; ry++) {
        volatile uint16_t *row = fb + (AST_HUD_Y + ry) * AST_OSD_W + AST_HUD_X;
        int is_by = (ry == 0u || ry == AST_HUD_H - 1u);
        for (uint32_t rx = 0u; rx < AST_HUD_W; rx++) {
            int is_b = is_by || (rx == 0u || rx == AST_HUD_W - 1u);
            row[rx] = is_b ? AST_COL_BR : AST_COL_BG;
        }
    }
    uint32_t tw = (len > 0u) ? (len * 12u - 2u) : 0u;
    uint32_t x0 = (tw < AST_HUD_W) ? ((AST_HUD_W - tw) >> 1) : 2u;
    uint32_t y0 = (AST_HUD_H - 14u) >> 1;
    for (uint32_t ci = 0u; ci < len; ci++) {
        uint32_t cx = AST_HUD_X + x0 + ci * 12u;
        for (uint32_t gr = 0u; gr < 7u; gr++) {
            uint8_t bits = ast_glyph_row(text[ci], gr);
            if (!bits) continue;
            volatile uint16_t *r0 = fb + (AST_HUD_Y + y0 + gr * 2u) * AST_OSD_W + cx;
            volatile uint16_t *r1 = r0 + AST_OSD_W;
            for (uint32_t gc = 0u; gc < 5u; gc++) {
                if (bits & (uint8_t)(0x10u >> gc)) {
                    uint32_t px = gc * 2u;
                    r0[px] = AST_COL_FG; r0[px + 1u] = AST_COL_FG;
                    r1[px] = AST_COL_FG; r1[px + 1u] = AST_COL_FG;
                }
            }
        }
    }
}

static void ast_hud_render(volatile struct astro_state *st, int show_pill, int show_tint) {
    uint32_t va_a = st->osd_a;
    uint32_t va_b = st->osd_b;
    if (!show_tint && st->tint_drawn) {
        if (va_a) ast_tint_apply((volatile uint16_t *)(uintptr_t)va_a, AST_COL_TINT, 0x0000u);
        if (va_b) ast_tint_apply((volatile uint16_t *)(uintptr_t)va_b, AST_COL_TINT, 0x0000u);
        st->tint_drawn = 0u;
    }
    if (!show_pill) {
        if (st->hud_drawn) {
            if (va_a) ast_hud_fill((volatile uint16_t *)(uintptr_t)va_a, 0x0000u);
            if (va_b) ast_hud_fill((volatile uint16_t *)(uintptr_t)va_b, 0x0000u);
            st->hud_drawn = 0u;
        }
        return;
    }
    if (!va_a && !va_b) return;
    if (show_tint) {
        if (va_a) ast_tint_apply((volatile uint16_t *)(uintptr_t)va_a, 0x0000u, AST_COL_TINT);
        if (va_b) ast_tint_apply((volatile uint16_t *)(uintptr_t)va_b, 0x0000u, AST_COL_TINT);
        st->tint_drawn = 1u;
    }
    char text[16];
    char *p = text;
    if (st->cur_se) p = put_str(p, "SE ");
    if (st->cur_dg == 1u) p = put_str(p, "HCG ");
    else if (st->cur_dg == 2u) p = put_str(p, "LCG ");
    else p = put_str(p, "STK ");
    p = put_sdec(p, ast_centic_to_c(st->last_tnow));
    *p++ = 'C';
    *p = '\0';
    uint32_t len = (uint32_t)(p - text);
    if (len > 12u) len = 12u;
    if (va_a) ast_hud_draw_fb((volatile uint16_t *)(uintptr_t)va_a, text, len);
    if (va_b) ast_hud_draw_fb((volatile uint16_t *)(uintptr_t)va_b, text, len);
    st->hud_drawn = 1u;
}

/* ---- State application & rollback ---- */
static uint32_t ast_want_se(uint8_t cfg_se) {
    return (cfg_se == AST_CFG_SE_BYPASS) ? 1u : 0u;
}
static uint32_t ast_want_dg(uint8_t cfg_dg) {
    return (cfg_dg == AST_CFG_DG_HCG) ? 1u : (cfg_dg == AST_CFG_DG_LCG) ? 2u : 0u;
}
static uint32_t ast_want_14b(uint8_t cfg_14b) {
    return (cfg_14b == AST_CFG_14B_1H2H) ? 1u : 0u;
}

static int ast_apply_pages(long fd, volatile struct astro_state *st,
                           uint32_t want_se, uint32_t want_dg, uint32_t want_14b,
                           int *out_se_touched, int *out_imx_touched) {
    if (out_se_touched) *out_se_touched = 0;
    if (out_imx_touched) *out_imx_touched = 0;

    long m_se   = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_RW, AST_MAP_SHARED, fd, (long)(AST_SE_PAGE_PA >> 12));
    long m_imx  = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_RW, AST_MAP_SHARED, fd, (long)(AST_IMX_PAGE_PA >> 12));
    long m_temp = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_R,  AST_MAP_SHARED, fd, (long)(AST_TEMP_PAGE_PA >> 12));
    long m_idx  = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_R,  AST_MAP_SHARED, fd, (long)(AST_IDX_PAGE_PA >> 12));
    long m_buf  = ast_sc6(AST_SYS_MMAP2, 0, AST_BUF_MAP_LEN, AST_PROT_R, AST_MAP_SHARED, fd, (long)(AST_BUF_PAGE_PA >> 12));

    if ((m_se < 0 && m_se >= -4095) || (m_imx < 0 && m_imx >= -4095) ||
        (m_temp < 0 && m_temp >= -4095) || (m_idx < 0 && m_idx >= -4095) ||
        (m_buf < 0 && m_buf >= -4095)) {
        if (!(m_buf < 0 && m_buf >= -4095))  (void)ast_sc3(AST_SYS_MUNMAP, m_buf, AST_BUF_MAP_LEN, 0);
        if (!(m_idx < 0 && m_idx >= -4095))  (void)ast_sc3(AST_SYS_MUNMAP, m_idx, 4096, 0);
        if (!(m_temp < 0 && m_temp >= -4095))(void)ast_sc3(AST_SYS_MUNMAP, m_temp, 4096, 0);
        if (!(m_imx < 0 && m_imx >= -4095))  (void)ast_sc3(AST_SYS_MUNMAP, m_imx, 4096, 0);
        if (!(m_se < 0 && m_se >= -4095))    (void)ast_sc3(AST_SYS_MUNMAP, m_se, 4096, 0);
        return 11;
    }

    int32_t tnow = 0, tenv = 0;
    ast_read_temp_mapped((volatile uint8_t *)(uintptr_t)m_temp, &tnow, &tenv);
    st->last_tnow = tnow;
    st->last_tenv = tenv;
    uint32_t max_w2 = 0u;
    if (ast_read_opd_mapped((volatile uint8_t *)(uintptr_t)m_idx, (volatile uint8_t *)(uintptr_t)m_buf, &max_w2) == 0) {
        st->last_max_w2 = max_w2;
    }

    int rc = ast_write_se_mapped((volatile uint8_t *)(uintptr_t)m_se, want_se);
    if (rc == 0) {
        if (out_se_touched) *out_se_touched = 1;
        rc = ast_write_imx_mapped((volatile uint8_t *)(uintptr_t)m_imx, want_dg, want_14b);
        if (rc == 0) {
            if (out_imx_touched) *out_imx_touched = 1;
        } else if (rc == 7) {
            if (out_imx_touched) *out_imx_touched = 1;
        }
    }

    (void)ast_sc3(AST_SYS_MUNMAP, m_buf, AST_BUF_MAP_LEN, 0);
    (void)ast_sc3(AST_SYS_MUNMAP, m_idx, 4096, 0);
    (void)ast_sc3(AST_SYS_MUNMAP, m_temp, 4096, 0);
    (void)ast_sc3(AST_SYS_MUNMAP, m_imx, 4096, 0);
    (void)ast_sc3(AST_SYS_MUNMAP, m_se, 4096, 0);
    return rc;
}

static int ast_restore_all_stock(volatile struct astro_state *st) {
    long fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)AST_DEVMEM_PATH, AST_O_RDWR_SYNC, 0);
    if (fd < 0) { st->last_err = 10u; return 10; }
    long m_se  = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_RW, AST_MAP_SHARED, fd, (long)(AST_SE_PAGE_PA >> 12));
    long m_imx = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_RW, AST_MAP_SHARED, fd, (long)(AST_IMX_PAGE_PA >> 12));
    int rc_se = 0, rc_imx = 0;
    if (!(m_se < 0 && m_se >= -4095)) {
        rc_se = ast_write_se_mapped((volatile uint8_t *)(uintptr_t)m_se, 0u);
        (void)ast_sc3(AST_SYS_MUNMAP, m_se, 4096, 0);
    } else rc_se = 11;
    if (!(m_imx < 0 && m_imx >= -4095)) {
        rc_imx = ast_write_imx_mapped((volatile uint8_t *)(uintptr_t)m_imx, 0u, 0u);
        (void)ast_sc3(AST_SYS_MUNMAP, m_imx, 4096, 0);
    } else rc_imx = 12;
    (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
    st->cur_se = 0u;
    st->cur_dg = 0u;
    st->cur_14b = 0u;
    int err = rc_se ? rc_se : rc_imx;
    st->last_err = (uint32_t)err;
    return err;
}

static int ast_evaluate(volatile struct astro_state *st, const char *tag) {
    uint32_t prev_se = st->cur_se;
    uint32_t prev_dg = st->cur_dg;
    uint32_t prev_14b = st->cur_14b;
    uint32_t want_se = ast_want_se(st->cfg_se);
    uint32_t want_dg = ast_want_dg(st->cfg_dg);
    uint32_t want_14b = ast_want_14b(st->cfg_14b);

    long fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)AST_DEVMEM_PATH, AST_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->last_err = 10u;
        ast_log(tag, st->last_tnow, st->last_tenv, st->last_max_w2, ast_flags(prev_se, prev_dg, prev_14b), 10u);
        return -1;
    }
    int se_touched = 0, imx_touched = 0;
    int rc = ast_apply_pages(fd, st, want_se, want_dg, want_14b, &se_touched, &imx_touched);
    if (rc != 0) {
        /* Roll back any touched site to previous state. */
        if (se_touched) {
            long m_se = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_RW, AST_MAP_SHARED, fd, (long)(AST_SE_PAGE_PA >> 12));
            if (!(m_se < 0 && m_se >= -4095)) {
                (void)ast_write_se_mapped((volatile uint8_t *)(uintptr_t)m_se, prev_se);
                (void)ast_sc3(AST_SYS_MUNMAP, m_se, 4096, 0);
            }
        }
        if (imx_touched) {
            long m_imx = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_RW, AST_MAP_SHARED, fd, (long)(AST_IMX_PAGE_PA >> 12));
            if (!(m_imx < 0 && m_imx >= -4095)) {
                (void)ast_write_imx_mapped((volatile uint8_t *)(uintptr_t)m_imx, prev_dg, prev_14b);
                (void)ast_sc3(AST_SYS_MUNMAP, m_imx, 4096, 0);
            }
        }
        (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
        st->last_err = (uint32_t)rc;
        ast_log(tag, st->last_tnow, st->last_tenv, st->last_max_w2, ast_flags(prev_se, prev_dg, prev_14b), (uint32_t)rc);
        return -1;
    }
    (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
    st->cur_se = want_se;
    st->cur_dg = want_dg;
    st->cur_14b = want_14b;
    st->last_err = 0u;

    int lv_ok = ast_is_live_view(st);
    st->ui_paused = lv_ok ? 0u : 1u;
    int show_pill = (st->cfg_hud != AST_CFG_HUD_OFF && lv_ok) ? 1 : 0;
    int show_tint = (st->cfg_hud == AST_CFG_HUD_TINT && lv_ok) ? 1 : 0;
    if (show_pill || st->hud_drawn || st->tint_drawn) ast_probe_osd_maps(st);
    ast_hud_render(st, show_pill, show_tint);
    ast_log(tag, st->last_tnow, st->last_tenv, st->last_max_w2, ast_flags(want_se, want_dg, want_14b), 0u);
    return 0;
}

/* ---- 2 Hz background worker (Night HUD + 30 s thermal log) ---- */
__attribute__((used))
static void ast_worker_thread(uint32_t my_gen) {
    volatile struct astro_state *st = AST_ST;
    __sync_synchronize();
    long fd = ast_sc3(AST_SYS_OPEN, (long)(uintptr_t)AST_DEVMEM_PATH, AST_O_RDONLY, 0);
    if (fd < 0) {
        st->worker_running = 0u;
        __sync_synchronize();
        return;
    }
    long m_temp = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_R, AST_MAP_SHARED, fd, (long)(AST_TEMP_PAGE_PA >> 12));
    long m_idx  = ast_sc6(AST_SYS_MMAP2, 0, 4096, AST_PROT_R, AST_MAP_SHARED, fd, (long)(AST_IDX_PAGE_PA >> 12));
    long m_buf  = ast_sc6(AST_SYS_MMAP2, 0, AST_BUF_MAP_LEN, AST_PROT_R, AST_MAP_SHARED, fd, (long)(AST_BUF_PAGE_PA >> 12));
    if ((m_temp < 0 && m_temp >= -4095) || (m_idx < 0 && m_idx >= -4095) || (m_buf < 0 && m_buf >= -4095)) {
        if (!(m_buf < 0 && m_buf >= -4095))  (void)ast_sc3(AST_SYS_MUNMAP, m_buf, AST_BUF_MAP_LEN, 0);
        if (!(m_idx < 0 && m_idx >= -4095))  (void)ast_sc3(AST_SYS_MUNMAP, m_idx, 4096, 0);
        if (!(m_temp < 0 && m_temp >= -4095))(void)ast_sc3(AST_SYS_MUNMAP, m_temp, 4096, 0);
        (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
        st->worker_running = 0u;
        __sync_synchronize();
        return;
    }

    st->worker_running = 1u;
    __sync_synchronize();

    while (st->enabled && st->thread_gen == my_gen) {
        ast_sleep_ms(AST_POLL_MS);
        if (!st->enabled || st->thread_gen != my_gen) break;
        if (!ast_lock(st)) continue;
        if (!st->enabled || st->thread_gen != my_gen) {
            ast_unlock(st);
            break;
        }
        int32_t tnow = 0, tenv = 0;
        ast_read_temp_mapped((volatile uint8_t *)(uintptr_t)m_temp, &tnow, &tenv);
        st->last_tnow = tnow;
        st->last_tenv = tenv;
        uint32_t max_w2 = 0u;
        if (ast_read_opd_mapped((volatile uint8_t *)(uintptr_t)m_idx, (volatile uint8_t *)(uintptr_t)m_buf, &max_w2) == 0) {
            st->last_max_w2 = max_w2;
        }

        if (st->cfg_th == AST_CFG_TH_ON) {
            st->th_ticks++;
            if (st->th_ticks >= AST_THERMAL_TICKS) {
                st->th_ticks = 0u;
                ast_log("ast_th ", st->last_tnow, st->last_tenv, st->last_max_w2,
                        ast_flags(st->cur_se, st->cur_dg, st->cur_14b), st->last_err);
            }
        } else {
            st->th_ticks = 0u;
        }

        int lv_ok = ast_is_live_view(st);
        st->ui_paused = lv_ok ? 0u : 1u;
        int show_pill = (st->cfg_hud != AST_CFG_HUD_OFF && lv_ok) ? 1 : 0;
        int show_tint = (st->cfg_hud == AST_CFG_HUD_TINT && lv_ok) ? 1 : 0;
        if (show_pill || st->hud_drawn || st->tint_drawn) ast_probe_osd_maps(st);
        ast_hud_render(st, show_pill, show_tint);
        ast_unlock(st);
    }

    (void)ast_sc3(AST_SYS_MUNMAP, m_buf, AST_BUF_MAP_LEN, 0);
    (void)ast_sc3(AST_SYS_MUNMAP, m_idx, 4096, 0);
    (void)ast_sc3(AST_SYS_MUNMAP, m_temp, 4096, 0);
    (void)ast_sc3(AST_SYS_CLOSE, fd, 0, 0);
    st->worker_running = 0u;
    __sync_synchronize();
}

static int ast_start_worker(volatile struct astro_state *st) {
    if (st->worker_running || st->worker_tid) return 0;
    if (!st->enabled) return -1;
    long stk = (long)st->worker_stack;
    if (stk == 0) {
        stk = ast_sc6(AST_SYS_MMAP2, 0, AST_WORKER_STACK_SZ, AST_PROT_RW, AST_MAP_PRIV_ANON, -1, 0);
        if (stk < 0 && stk >= -4095) {
            st->last_err = 15u;
            return -1;
        }
        st->worker_stack = (uint32_t)stk;
    }
    uint32_t gen = st->thread_gen + 1u;
    st->thread_gen = gen;
    st->worker_running = 1u;
    st->worker_tid = 1u;
    __sync_synchronize();

    register long r0 __asm__("r0") = AST_CLONE_FLAGS;
    register long r1 __asm__("r1") = stk + (long)AST_WORKER_STACK_SZ - 64;
    register long r2 __asm__("r2") = 0;
    register long r3 __asm__("r3") = 0;
    register long r4 __asm__("r4") = (long)(uintptr_t)&st->worker_tid;
    register long r5 __asm__("r5") = (long)ast_worker_thread;
    register long r6 __asm__("r6") = (long)gen;
    register long r7 __asm__("r7") = AST_SYS_CLONE;
    __asm__ volatile(
        "svc #0\n\t"
        "cmp r0, #0\n\t"
        "bne 1f\n\t"
        "mov r0, r6\n\t"
        "blx r5\n\t"
        "movs r7, #1\n\t"
        "svc #0\n\t"
        "1:\n\t"
        : "+r"(r0)
        : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r6), "r"(r7)
        : "memory", "cc", "lr");
    if (r0 <= 0) {
        st->worker_running = 0u;
        st->worker_tid = 0u;
        st->last_err = 15u;
        return -1;
    }
    return 0;
}

static void ast_stop_worker(volatile struct astro_state *st) {
    st->thread_gen++;
    __sync_synchronize();
    for (uint32_t i = 0u; i < AST_STOP_MAX_POLLS && (st->worker_running || st->worker_tid); i++) {
        ast_sleep_ms(AST_STOP_POLL_MS);
    }
}

__attribute__((visibility("default")))
int ast_on(void) {
    volatile struct astro_state *st = AST_ST;
    for (uint32_t i = 0u; i < AST_STOP_MAX_POLLS && (st->worker_running || st->worker_tid); i++) {
        ast_sleep_ms(AST_STOP_POLL_MS);
    }
    if (!ast_lock(st)) return -1;
    st->enabled = 1u;
    st->th_ticks = 0u;
    ast_bus_attach(st);
    ast_probe_osd_maps(st);
    int rc = ast_evaluate(st, "ast_on ");
    if (rc == 0) rc = ast_start_worker(st);
    if (rc != 0) {
        st->enabled = 0u;
        st->bus_api_va = 0u;
        ast_hud_render(st, 0, 0);
        (void)ast_restore_all_stock(st);
    }
    ast_unlock(st);
    return rc;
}

__attribute__((visibility("default")))
int ast_cfg_changed(void) {
    volatile struct astro_state *st = AST_ST;
    if (!st->enabled) return 0;
    if (!ast_lock(st)) return -1;
    int rc = 0;
    if (st->enabled) rc = ast_evaluate(st, "ast_cfg");
    ast_unlock(st);
    return rc;
}

__attribute__((visibility("default")))
int ast_off(void) {
    volatile struct astro_state *st = AST_ST;
    st->enabled = 0u;
    ast_stop_worker(st);
    if (!ast_lock(st)) {
        st->last_err = 13u;
        ast_log("ast_off", st->last_tnow, st->last_tenv, st->last_max_w2,
                ast_flags(st->cur_se, st->cur_dg, st->cur_14b), 13u);
        return -1;
    }
    st->bus_api_va = 0u;
    st->ui_paused = 0u;
    ast_hud_render(st, 0, 0);
    int err = ast_restore_all_stock(st);
    ast_unlock(st);
    ast_log("ast_off", st->last_tnow, st->last_tenv, st->last_max_w2, 0u, (uint32_t)err);
    return err ? -1 : 0;
}
