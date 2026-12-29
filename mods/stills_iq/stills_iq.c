/* StillsIQ v3.6: unified camera-side stills IQ mod (SMOD v2 + SMNU + EXC1, no RLC1)
 *
 * Author / contributor: taylptrsn
 *
 * Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
 * SD filename: STILLSIQ.MOD (AUTO_ON=0, ALIGN(8), --excl-group 2 for Astro.mod).
 *
 * Combines five camera-side controls in one module with:
 *   - Single 4 KiB /dev/mem mmap of PA 0x037b1000 covering the 3 IMX410 Mconv sites
 *   - dsb sy + isb barrier per state transition (O_SYNC DRAM write)
 *   - Atomic spinlock serializing UI (siq_on/siq_cfg_changed/siq_off) and 5 Hz worker
 *   - Persistent reused worker stack + CLONE_CHILD_SETTID/CLEARTID exit sync
 *   - Clean OFF restore (IMX410 sites + LiroSeq EC + Still Detail MNT_DETACH + HUD clear)
 *
 * Submenu (SMNU, 5 items, live-reconfigurable, --excl-group 2):
 *   0. DualGain     : Auto (OPD) | Stock | Force HCG | Force LCG
 *      Sites: PA 0x037b12b6 (b3 78), 0x037b1d60 (b3 79), 0x037b1e46 (b2 79)
 *   1. ETTR Margin  : -0.5 EV | -1.0 EV | 0.0 EV
 *      Uses 9x11 linear AE OPD ring (PA 0x0447cb38 + 0x04494e04/0x04495668)
 *      with VD-atomic idx double-read (dmb + tear check) and conservative sqrt(2) = 1.415039x.
 *      Physically calibrated against ILCE-7C hard-clipped ARW2 (E2600047,
 *      DSC01496.ARW 55.80% clipped): w1_max=65,520, w2_max=462,735 (w2/w1=9.416),
 *      HCG < 115,684 (from Stock), return < 32,000 (from LCG), LCG > 231,368.
 *   2. Still Detail : Stock | Natural 75% | Soft 50% | Subtle 87.5%
 *      Zero-blob MS_BIND on /usr/sabin/dcv_psf_table_still.bin
 *      (verified E2600042: 57,848 B, IMX157, z=5x4, k=11x7, st=1600, FNV 0x550a9864).
 *   3. ETTR HUD     : On | Off
 *      Live 5 Hz top-right RGBA4444 OSD pill (472, 10, 156, 26) on /dev/stream
 *      0x22AB2000/0x22B48000 with per-tick /proc/self/maps rescan.
 *   4. Auto-ETTR    : Off (HUD) | On (0.2% Sp) | On (0.5% Sp) | On (OPD)
 *      Drives LiroSeq sc_ExposureBias (PA 0x044b6360, SW=1 0x044b635f, Step=1 0x044b6364;
 *      verified live in A mode: 1/320s +0.00 EV -> 1/100s +1.70 EV, +5.98 dB RAW SNR)
 *      with PQD_Ydet bin-31 specular guard (PA 0x044b9f40/0x044ba088, idx PA 0x044ba1d0,
 *      read bank idx^1, 50,274 px = 294x171, hard-clip bin 31). ev10 steps run when
 *      cur_dg == STOCK; Ydet specular pull-down stays active in all DualGain modes.
 *
 * Diagnostics log: /tmp_bt/mods/stills_iq.log (<= 32 KiB cap)
 */
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"

/* Passive BUS1 S1 half-shutter event IDs (ILCE-7C FW 2.03 EventManager, mirrors CineHUD.mod). */
#define SIQ_KEY_S1_PRESS_A  0x15010022u
#define SIQ_KEY_S1_REL_A    0x15010021u
#define SIQ_KEY_S1_PRESS_B  0x15010232u
#define SIQ_KEY_S1_REL_B    0x15010231u
#define SIQ_KEY_S1_PRESS_C  0x15010292u
#define SIQ_KEY_S1_REL_C    0x15010291u

/* ---- 9x11 linear AE OPD ring (physically verified E2600040) ---- */
#define SIQ_IDX_PAGE_PA     0x0447c000u
#define SIQ_IDX_OFF         0xb38u
#define SIQ_BUF_PAGE_PA     0x04494000u
#define SIQ_BUF_MAP_LEN     8192u
#define SIQ_BUF0_OFF        0x0e04u
#define SIQ_BUF1_OFF        0x1668u
#define SIQ_OPD_ROWS        9u
#define SIQ_OPD_COLS        11u
#define SIQ_ROW_STRIDE      0x84u
#define SIQ_CELL_STRIDE     12u
#define SIQ_CELL_W2_OFF     8u

/* Physically calibrated on ILCE-7C FW 2.03 (E2600047: 10-frame Silent ARW2 ramp,
 * DSC01496.ARW hard clip 55.80% -> w1_max=65,520, w2_max=462,735, w2/w1=9.416;
 * dark floor 1/8000s -> w2 min=0, mean=121.82; E2600046 live HCG/LCG OPD step=5.14x).
 * Gain-compensated return threshold prevents closed-loop HCG<->LCG oscillation:
 * returning from LCG at w2 < 32,000 lands in HCG at ~164,480 (< 231,368). */
#define SIQ_HCG_MAX_W2      115684u     /* from Stock: >= 2.0 EV headroom -> HCG */
#define SIQ_LCG_TO_HCG_W2   32000u      /* from LCG:   gain-compensated return -> HCG */
#define SIQ_LCG_MIN_W2      231368u     /* from Stock/HCG: < 1.0 EV headroom -> LCG */
#define SIQ_CEIL_M05_EV     327203u     /* 462735 * 2^(-0.5) */
#define SIQ_CEIL_M10_EV     231368u     /* 462735 * 2^(-1.0) */
#define SIQ_CEIL_00_EV      462735u     /* true 9x11 w2 hard-clip ceiling */

/* ---- Single 4 KiB page PA 0x037b1000: DualGain ---- */
#define SIQ_IMX_PAGE_PA     0x037b1000u
#define SIQ_OFF_S1          0x2b6u      /* SetReadZ Mconv */
#define SIQ_OFF_S2          0xd60u      /* SetRead  Mconv */
#define SIQ_OFF_S3          0xe46u      /* SetRead  bit-3 */

#define SIQ_S1_STOCK        0x78b3u
#define SIQ_S1_CTX1         0xf884u
#define SIQ_S1_CTX2         0x3418u
#define SIQ_S1_HCG          0x2301u
#define SIQ_S1_LCG          0x2300u

#define SIQ_S2_STOCK        0x79b3u
#define SIQ_S2_CTX1         0xf8d4u
#define SIQ_S2_CTX2         0x0284u
#define SIQ_S2_HCG          0x2301u
#define SIQ_S2_LCG          0x2300u

#define SIQ_S3_STOCK        0x79b2u
#define SIQ_S3_CTX1         0x2300u
#define SIQ_S3_CTX2         0xf362u
#define SIQ_S3_HCG          0x2201u
#define SIQ_S3_LCG          0x2200u

/* ---- Still Detail MS_BIND table (physically verified E2600042) ---- */
#define SIQ_SD_SRC_PATH     "/tmp_bt/mods/stills_iq/dcv_psf_table_still.bin"
#define SIQ_SD_DST_PATH     "/usr/sabin/dcv_psf_table_still.bin"
#define SIQ_DIR_MODS        "/tmp_bt/mods"
#define SIQ_DIR_STAGE       "/tmp_bt/mods/stills_iq"
#define SIQ_SD_EXPECTED_LEN 57848u
#define SIQ_SD_STOCK_FNV    0x550a9864u
#define SIQ_SD_DATA_OFF     248u
#define SIQ_SD_GROUPS       360u
#define SIQ_SD_ZONE_HALFS   80u
#define SIQ_SD_ACTIVE_TAPS  77u
#define SIQ_SD_CENTER_TAP   38u
#define SIQ_SD_CHUNK_SZ     1024u

/* ---- Submenu enums ---- */
#define SIQ_CFG_DG_AUTO     0u
#define SIQ_CFG_DG_STOCK    1u
#define SIQ_CFG_DG_HCG      2u
#define SIQ_CFG_DG_LCG      3u

#define SIQ_CFG_SD_STOCK    0u
#define SIQ_CFG_SD_NAT75    1u
#define SIQ_CFG_SD_SOFT50   2u
#define SIQ_CFG_SD_SUB875   3u

#define SIQ_M_STOCK         0u
#define SIQ_M_HCG           1u
#define SIQ_M_LCG           2u

/* ---- Linux ARM EABI syscalls ---- */
#define SIQ_SYS_EXIT        1
#define SIQ_SYS_READ        3
#define SIQ_SYS_WRITE       4
#define SIQ_SYS_OPEN        5
#define SIQ_SYS_CLOSE       6
#define SIQ_SYS_LSEEK       19
#define SIQ_SYS_MOUNT       21
#define SIQ_SYS_MKDIR       39
#define SIQ_SYS_UMOUNT2     52
#define SIQ_SYS_MUNMAP      91
#define SIQ_SYS_CLONE       120
#define SIQ_SYS_NANOSLEEP   162
#define SIQ_SYS_MMAP2       192

#define SIQ_SEEK_END        2
#define SIQ_LOG_MAX_BYTES   32768L

#define SIQ_CLONE_FLAGS     0x00250f00L /* VM|FS|FILES|SIGHAND|THREAD|SYSVSEM|CHILD_CLEARTID */
#define SIQ_WORKER_STACK_SZ 16384u
#define SIQ_POLL_MS         200u        /* 5 Hz OPD watcher */
#define SIQ_DEBOUNCE_TICKS  3u          /* 3 x 200 ms = 600 ms debounce */
#define SIQ_STOP_POLL_MS    20u
#define SIQ_STOP_MAX_POLLS  30u         /* up to 600 ms graceful join */

#define SIQ_O_RDONLY        0
#define SIQ_O_RDWR_SYNC     (02 | 04010000)
#define SIQ_O_WRONLY_CR     (1 | 0x40 | 0x200)
#define SIQ_O_LOG           (1 | 0x40 | 0x400)
#define SIQ_PROT_R          1
#define SIQ_PROT_RW         (1 | 2)
#define SIQ_MAP_SHARED      1
#define SIQ_MAP_PRIV_ANON   0x22
#define SIQ_MS_BIND         4096u
#define SIQ_MNT_DETACH      2u

#define SIQ_LOG_PATH        "/tmp_bt/mods/stills_iq.log"
#define SIQ_DEVMEM_PATH     "/dev/mem"

/* ---- Verified ILCE-7C FW 2.03 /dev/stream RGBA4444 OSD (same as EShutterSpeed) ---- */
#define SIQ_OSD_A_PA        0x22AB2000u
#define SIQ_OSD_B_PA        0x22B48000u
#define SIQ_OSD_W           640u
#define SIQ_OSD_H           480u
#define SIQ_OSD_MIN_BYTES   (SIQ_OSD_W * SIQ_OSD_H * 2u)
#define SIQ_HUD_X           472u
#define SIQ_HUD_Y           10u
#define SIQ_HUD_W           156u
#define SIQ_HUD_H           26u

/* ---- Verified ILCE-7C FW 2.03 PQD_Ydet 40-bin histogram (PA base 0x035c6000) ----
 * Double-buffered 0x148-byte banks; write index at PA 0x044ba1d0; completed read bank
 * is (idx ^ 1) per 0x63c474fa (eor r0, r0, #1). Constant sum = 50,274 px.
 * Live 4.0s hard-clip sweep (w2_max=462,735) proved bin 31 is the physical clip bin
 * (11,874/50,274 px = 23.62%; bins 32..39 remain 0). */
#define SIQ_YDET_PAGE_PA    0x044b9000u
#define SIQ_YDET_MAP_LEN    8192u
#define SIQ_YDET_B0_OFF     0x0f40u     /* PA 0x044b9f40 */
#define SIQ_YDET_STRIDE     0x0148u     /* bank 1 at PA 0x044ba088 (+0x1088) */
#define SIQ_YDET_IDX_OFF    0x11d0u     /* PA 0x044ba1d0 */
#define SIQ_YDET_BINS       40u
#define SIQ_YDET_CLIP_BIN   31u

/* ---- Verified ILCE-7C FW 2.03 LiroSeq ExposureBias (0x63c3314c, base PA 0x044b6150) ---- */
#define SIQ_EB_PAGE_PA      0x044b6000u
#define SIQ_EB_SW_OFF       0x035fu     /* PA 0x044b635f: uc_ExposureBiasSW (u8) */
#define SIQ_EB_VAL_OFF      0x0360u     /* PA 0x044b6360: sc_ExposureBias (s8, 1/3 EV) */
#define SIQ_EB_STEP_OFF     0x0364u     /* PA 0x044b6364: ExposureBiasStep (u32, 1=1/3 EV) */
#define SIQ_EB_MIN_STEP     (-9)        /* -3.0 EV */
#define SIQ_EB_MAX_STEP     (6)         /* +2.0 EV */
#define SIQ_ETTR_COOLDOWN   3u          /* 3 x 200 ms = 600 ms after DualGain switch */
#define SIQ_ETTR_SLEW_TICKS 3u          /* require 3 ticks (600 ms) consistent dir before +-1/3 EV */
#define SIQ_ETTR_DEADBAND   3           /* +-0.3 EV deadband (1 step = 1/3 EV) */
#define SIQ_YDET_MAX_TOTAL  1000000u    /* sanity bound (ILCE-7C sum == 50,274 px) */

#define SIQ_CFG_ETTR_OFF    0u
#define SIQ_CFG_ETTR_SP02   1u          /* 0.2% Ydet bin-31 specular guard */
#define SIQ_CFG_ETTR_SP05   2u          /* 0.5% Ydet bin-31 specular guard */
#define SIQ_CFG_ETTR_OPD    3u          /* OPD-only Auto-ETTR */

struct stills_iq_state {
    uint8_t  cfg_dg;        /* +0x00: item 0 */
    uint8_t  cfg_margin;    /* +0x01: item 1 */
    uint8_t  cfg_detail;    /* +0x02: item 2 */
    uint8_t  cfg_hud;       /* +0x03: item 3 (0=On, 1=Off) */
    uint8_t  cfg_ettr;      /* +0x04: item 4 (0=Off, 1=0.2%Sp, 2=0.5%Sp, 3=OPD) */
    int8_t   orig_eb;       /* +0x05: saved pre-mod sc_ExposureBias */
    int8_t   cur_eb;        /* +0x06: last written sc_ExposureBias */
    uint8_t  eb_saved;      /* +0x07: 1 if orig_eb is valid */
    uint32_t enabled;       /* +0x08 */
    uint32_t cur_dg;        /* +0x0c: 0=stock, 1=HCG, 2=LCG */
    uint32_t sd_mounted;    /* +0x10 */
    uint32_t sd_out_fnv;    /* +0x14 */
    uint32_t last_max_w2;   /* +0x18 */
    int32_t  last_ev10;     /* +0x1c */
    uint32_t last_err;      /* +0x20 */
    uint32_t last_sd_rc;    /* +0x24 */
    uint32_t thread_gen;    /* +0x28 */
    uint32_t worker_running;/* +0x2c */
    uint32_t worker_stack;  /* +0x30 */
    uint32_t pend_dg;       /* +0x34 */
    uint32_t pend_cnt;      /* +0x38 */
    uint32_t sw_count;      /* +0x3c */
    uint32_t osd_a;         /* +0x40 */
    uint32_t osd_b;         /* +0x44 */
    uint32_t hud_drawn;     /* +0x48 */
    uint32_t cur_sd;        /* +0x4c: currently bound Still Detail mode */
    uint32_t state_lock;    /* +0x50: atomic lock serializing UI & worker */
    uint32_t ydet_total;    /* +0x54: latest PQD_Ydet pixel sum */
    uint32_t ydet_clip;     /* +0x58: latest PQD_Ydet bin-31 count */
    uint32_t sp_trip;       /* +0x5c: 1 if specular guard currently triggered */
    uint32_t ettr_cool;     /* +0x60: ticks remaining in DualGain cooldown */
    uint32_t ettr_ticks;    /* +0x64: consecutive ticks in ettr_dir */
    uint32_t worker_tid;    /* +0x68: CLONE_CHILD_SETTID/CLEARTID exit marker */
    int8_t   ettr_dir;      /* +0x6c: last Auto-ETTR step direction (-1/0/+1) */
    uint8_t  _pad[3];       /* +0x6d..+0x6f */
    uint32_t bus_api_va;    /* +0x70: optional BUS1 MlBusApi* VA (0 if absent) */
    int32_t  ev_h;          /* +0x74: passive BUS1 EventManager subscription handle */
    uint8_t  ev_sub;        /* +0x78: 1 if ev_h is subscribed */
    uint8_t  s1_held;       /* +0x79: 1 while S1 half-shutter is held */
    uint8_t  ui_paused;     /* +0x7a: 1 when Auto-ETTR is paused (Menu/PB/S1) */
    uint8_t  _pad2;         /* +0x7b */
    uint32_t _reserved;     /* +0x7c */
};

_Static_assert(sizeof(struct stills_iq_state) == 128u, "state size must match --bss 128");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define SIQ_ST ((volatile struct stills_iq_state *)__smod_bss)

static inline long siq_sc3(long nr, long a, long b, long c) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}

static inline long siq_sc5(long nr, long a, long b, long c, long d, long e) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4) : "memory");
    return r0;
}

static inline long siq_sc6(long nr, long a, long b, long c, long d, long e, long f) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    register long r5 __asm__("r5") = f;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory");
    return r0;
}

static char *put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *put_hex8(char *p, uint32_t v) {
    static const char hx[] = "0123456789abcdef";
    for (int i = 28; i >= 0; i -= 4) *p++ = hx[(v >> i) & 0xfu];
    return p;
}

static void siq_log(const char *tag, uint32_t max_w2, uint32_t ev10,
                    uint32_t dg, uint32_t ad, uint32_t sd_rc, uint32_t err) {
    char buf[128];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " w2=");
    p = put_hex8(p, max_w2);
    p = put_str(p, " ev=");
    p = put_hex8(p, ev10);
    p = put_str(p, " dg=");
    p = put_hex8(p, dg);
    p = put_str(p, " ad=");
    p = put_hex8(p, ad);
    p = put_str(p, " sd=");
    p = put_hex8(p, sd_rc);
    p = put_str(p, " err=");
    p = put_hex8(p, err);
    *p++ = '\n';
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_LOG_PATH, SIQ_O_LOG, 0644);
    if (fd >= 0) {
        long sz = siq_sc3(SIQ_SYS_LSEEK, fd, 0, SIQ_SEEK_END);
        if (sz >= SIQ_LOG_MAX_BYTES) {
            (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
            fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_LOG_PATH, SIQ_O_WRONLY_CR, 0644);
        }
        if (fd >= 0) {
            (void)siq_sc3(SIQ_SYS_WRITE, fd, (long)(uintptr_t)buf, (long)(p - buf));
            (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
        }
    }
}

static inline uint32_t fnv1a_step(uint32_t h, const uint8_t *buf, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        h ^= (uint32_t)buf[i];
        h *= 0x01000193u;
    }
    return h;
}

/* Conservative ETTR headroom in tenths of an EV (0.5 EV steps):
 *   - val_w2 <= ceil_w2: floors to 0.5 EV (+0.0, +0.5, ..., +5.0).
 *   - val_w2 >  ceil_w2: intentionally jumps to <= -5 (-0.5 EV) so any
 *     over-margin highlight immediately triggers the red CLIP warning. */
static int32_t siq_headroom_ev10(uint32_t ceil_w2, uint32_t val_w2) {
    if (val_w2 == 0u) return 50;
    int32_t ev10 = 0;
    if (val_w2 <= ceil_w2) {
        uint32_t v = val_w2;
        while ((v << 1) <= ceil_w2 && ev10 < 50) {
            v <<= 1;
            ev10 += 10;
        }
        if (ev10 < 50) {
            /* 425/1024 = 0.4150390625 >= sqrt(2)-1 (0.41421356): strictly conservative floor. */
            uint32_t half_step = v + (uint32_t)(((uint64_t)v * 425u + 1023u) >> 10);
            if (half_step <= ceil_w2) ev10 += 5;
        }
    } else {
        uint32_t c = ceil_w2;
        while ((c << 1) < val_w2 && ev10 > -50) {
            c <<= 1;
            ev10 -= 10;
        }
        if (ev10 > -50) {
            /* 424/1024 = 0.4140625 <= sqrt(2)-1: strictly conservative clip bound. */
            uint32_t half_step = c + (uint32_t)(((uint64_t)c * 424u) >> 10);
            ev10 -= (val_w2 > half_step) ? 10 : 5;
        }
    }
    return ev10;
}

static uint32_t siq_margin_ceil(uint8_t cfg_margin) {
    if (cfg_margin == 1u) return SIQ_CEIL_M10_EV;
    if (cfg_margin == 2u) return SIQ_CEIL_00_EV;
    return SIQ_CEIL_M05_EV;
}

static void siq_sleep_ms(uint32_t ms) {
    struct {
        int32_t tv_sec;
        int32_t tv_nsec;
    } ts, rem;
    ts.tv_sec = 0;
    ts.tv_nsec = (int32_t)(ms * 1000000u);
    for (int i = 0; i < 4; i++) {
        rem.tv_sec = 0;
        rem.tv_nsec = 0;
        long r = siq_sc3(SIQ_SYS_NANOSLEEP, (long)(uintptr_t)&ts, (long)(uintptr_t)&rem, 0);
        if (r == 0 || (rem.tv_sec == 0 && rem.tv_nsec == 0)) break;
        ts = rem;
    }
}

static int siq_lock(volatile struct stills_iq_state *st) {
    for (uint32_t i = 0u; i < 200u; i++) {
        if (__sync_lock_test_and_set(&st->state_lock, 1u) == 0u) return 1;
        siq_sleep_ms(1u);
    }
    return 0;
}

static void siq_unlock(volatile struct stills_iq_state *st) {
    __sync_lock_release(&st->state_lock);
}

static int siq_read_opd_mapped(volatile uint8_t *m_idx, volatile uint8_t *m_buf, uint32_t *out_max) {
    volatile uint32_t *idx_p = (volatile uint32_t *)(m_idx + SIQ_IDX_OFF);
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        uint32_t idx = *idx_p & 1u;
        __asm__ volatile("dmb" ::: "memory");
        volatile uint8_t *base = m_buf + (idx ? SIQ_BUF1_OFF : SIQ_BUF0_OFF);
        uint32_t max_w2 = 0u;
        for (uint32_t r = 0u; r < SIQ_OPD_ROWS; r++) {
            volatile uint8_t *row = base + r * SIQ_ROW_STRIDE;
            for (uint32_t c = 0u; c < SIQ_OPD_COLS; c++) {
                uint32_t w2 = *(volatile uint32_t *)(row + c * SIQ_CELL_STRIDE + SIQ_CELL_W2_OFF);
                if (w2 > max_w2) max_w2 = w2;
            }
        }
        __asm__ volatile("dmb" ::: "memory");
        if ((*idx_p & 1u) == idx) {
            *out_max = max_w2;
            return 0;
        }
    }
    return -1;
}

static int siq_read_opd(long fd, uint32_t *out_max) {
    long m_idx = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_IDX_PAGE_PA >> 12));
    if (m_idx < 0 && m_idx >= -4095) return 1;
    long m_buf = siq_sc6(SIQ_SYS_MMAP2, 0, SIQ_BUF_MAP_LEN, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_BUF_PAGE_PA >> 12));
    if (m_buf < 0 && m_buf >= -4095) {
        (void)siq_sc3(SIQ_SYS_MUNMAP, m_idx, 4096, 0);
        return 2;
    }
    int rerr = siq_read_opd_mapped((volatile uint8_t *)(uintptr_t)m_idx,
                                   (volatile uint8_t *)(uintptr_t)m_buf,
                                   out_max);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_buf, SIQ_BUF_MAP_LEN, 0);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_idx, 4096, 0);
    return (rerr == 0) ? 0 : 6;
}

static uint32_t siq_choose_dg(uint8_t cfg_dg, uint32_t cur_dg, uint32_t max_w2) {
    if (cfg_dg == SIQ_CFG_DG_HCG) return SIQ_M_HCG;
    if (cfg_dg == SIQ_CFG_DG_LCG) return SIQ_M_LCG;
    if (cfg_dg == SIQ_CFG_DG_STOCK) return SIQ_M_STOCK;
    uint32_t hcg_thr = (cur_dg == SIQ_M_LCG) ? SIQ_LCG_TO_HCG_W2 : SIQ_HCG_MAX_W2;
    if (max_w2 < hcg_thr) return SIQ_M_HCG;
    if (max_w2 > SIQ_LCG_MIN_W2) return SIQ_M_LCG;
    return cur_dg;
}

static uint32_t siq_auto_step(volatile struct stills_iq_state *st, uint32_t max_w2) {
    uint32_t hcg_thr = (st->cur_dg == SIQ_M_LCG) ? SIQ_LCG_TO_HCG_W2 : SIQ_HCG_MAX_W2;
    uint32_t target = SIQ_M_STOCK;
    if (max_w2 < hcg_thr) {
        target = SIQ_M_HCG;
    } else if (max_w2 > SIQ_LCG_MIN_W2) {
        target = SIQ_M_LCG;
    } else {
        st->pend_dg = 0u;
        st->pend_cnt = 0u;
        return st->cur_dg;
    }
    if (target == st->cur_dg) {
        st->pend_dg = 0u;
        st->pend_cnt = 0u;
        return st->cur_dg;
    }
    if (st->pend_dg == target) {
        st->pend_cnt++;
    } else {
        st->pend_dg = target;
        st->pend_cnt = 1u;
    }
    if (st->pend_cnt >= SIQ_DEBOUNCE_TICKS) {
        st->pend_dg = 0u;
        st->pend_cnt = 0u;
        return target;
    }
    return st->cur_dg;
}

static int siq_site_ok(uint16_t h0, uint16_t h1, uint16_t h2,
                       uint16_t stock, uint16_t a, uint16_t b,
                       uint16_t ctx1, uint16_t ctx2) {
    if (h1 != ctx1 || h2 != ctx2) return 0;
    return (h0 == stock || h0 == a || h0 == b);
}

static int siq_write_imx_mapped(volatile uint8_t *page, uint32_t dg_mode) {
    volatile uint16_t *p1 = (volatile uint16_t *)(page + SIQ_OFF_S1);
    volatile uint16_t *p2 = (volatile uint16_t *)(page + SIQ_OFF_S2);
    volatile uint16_t *p3 = (volatile uint16_t *)(page + SIQ_OFF_S3);

    int ok = siq_site_ok(p1[0], p1[1], p1[2], SIQ_S1_STOCK, SIQ_S1_HCG, SIQ_S1_LCG, SIQ_S1_CTX1, SIQ_S1_CTX2) &&
             siq_site_ok(p2[0], p2[1], p2[2], SIQ_S2_STOCK, SIQ_S2_HCG, SIQ_S2_LCG, SIQ_S2_CTX1, SIQ_S2_CTX2) &&
             siq_site_ok(p3[0], p3[1], p3[2], SIQ_S3_STOCK, SIQ_S3_HCG, SIQ_S3_LCG, SIQ_S3_CTX1, SIQ_S3_CTX2);
    if (!ok) return 4;

    uint16_t w1 = SIQ_S1_STOCK, w2 = SIQ_S2_STOCK, w3 = SIQ_S3_STOCK;
    if (dg_mode == SIQ_M_HCG) {
        w1 = SIQ_S1_HCG; w2 = SIQ_S2_HCG; w3 = SIQ_S3_HCG;
    } else if (dg_mode == SIQ_M_LCG) {
        w1 = SIQ_S1_LCG; w2 = SIQ_S2_LCG; w3 = SIQ_S3_LCG;
    }

    p1[0] = w1;
    p2[0] = w2;
    p3[0] = w3;
    /* O_SYNC DRAM write; target RTOS runs outside im.elf VA space so alias cacheflush
     * cannot invalidate remote L1 I-cache. Emit dsb sy + isb locally. */
    __asm__ volatile("dsb sy\n\tisb" ::: "memory");

    return (p1[0] != w1 || p2[0] != w2 || p3[0] != w3) ? 5 : 0;
}

static int siq_write_imx_page(long fd, uint32_t dg_mode) {
    long m = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_RW, SIQ_MAP_SHARED, fd, (long)(SIQ_IMX_PAGE_PA >> 12));
    if (m < 0 && m >= -4095) return 3;
    int bad = siq_write_imx_mapped((volatile uint8_t *)(uintptr_t)m, dg_mode);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m, 4096, 0);
    return bad;
}

static int16_t scale_tap(int32_t v, uint32_t num, uint32_t shift) {
    int32_t half = 1 << (shift - 1u);
    int32_t neg = (v < 0);
    uint32_t av = neg ? (uint32_t)(-v) : (uint32_t)v;
    uint32_t q = (av * num + (uint32_t)half) >> shift;
    int32_t r = neg ? -(int32_t)q : (int32_t)q;
    if (r > 32767) r = 32767;
    if (r < -32768) r = -32768;
    return (int16_t)r;
}

static int read_exact(long fd, uint8_t *buf, uint32_t n) {
    uint32_t off = 0;
    while (off < n) {
        long r = siq_sc3(SIQ_SYS_READ, fd, (long)(uintptr_t)(buf + off), (long)(n - off));
        if (r < 0) return (int)r;
        if (r == 0) break;
        off += (uint32_t)r;
    }
    return (int)off;
}

static int write_all(long fd, const uint8_t *buf, uint32_t n) {
    uint32_t off = 0;
    while (off < n) {
        long w = siq_sc3(SIQ_SYS_WRITE, fd, (long)(uintptr_t)(buf + off), (long)(n - off));
        if (w <= 0) return w < 0 ? (int)w : -5;
        off += (uint32_t)w;
    }
    return 0;
}

static int siq_sd_detach(volatile struct stills_iq_state *st) {
    if (!st->sd_mounted) {
        st->cur_sd = SIQ_CFG_SD_STOCK;
        return 0;
    }
    long um = siq_sc3(SIQ_SYS_UMOUNT2, (long)(uintptr_t)SIQ_SD_DST_PATH, (long)SIQ_MNT_DETACH, 0);
    if (um == 0) {
        st->sd_mounted = 0u;
        st->cur_sd = SIQ_CFG_SD_STOCK;
    }
    st->last_sd_rc = (uint32_t)um;
    return (int)um;
}

static int siq_sd_verify_stock(uint8_t *chunk) {
    long rfd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_SD_DST_PATH, SIQ_O_RDONLY, 0);
    if (rfd < 0) return (int)rfd;
    uint32_t total = 0u, sfnv = 0x811c9dc5u;
    for (;;) {
        long r = siq_sc3(SIQ_SYS_READ, rfd, (long)(uintptr_t)chunk, (long)SIQ_SD_CHUNK_SZ);
        if (r < 0) { (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0); return (int)r; }
        if (r == 0) break;
        total += (uint32_t)r;
        sfnv = fnv1a_step(sfnv, chunk, (uint32_t)r);
    }
    (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
    return (total == SIQ_SD_EXPECTED_LEN && sfnv == SIQ_SD_STOCK_FNV) ? 0 : -22;
}

static int siq_sd_apply(volatile struct stills_iq_state *st, uint8_t cfg_sd) {
    uint32_t want_mounted = (cfg_sd != SIQ_CFG_SD_STOCK) ? 1u : 0u;
    if (st->cur_sd == (uint32_t)cfg_sd && st->sd_mounted == want_mounted) {
        st->last_sd_rc = 0u;
        return 0;
    }
    if (st->sd_mounted) {
        int um_rc = siq_sd_detach(st);
        if (um_rc != 0) return um_rc;
    }
    if (cfg_sd == SIQ_CFG_SD_STOCK) {
        st->last_sd_rc = 0u;
        return 0;
    }
    uint32_t num = (cfg_sd == SIQ_CFG_SD_SOFT50) ? 1u
                 : (cfg_sd == SIQ_CFG_SD_SUB875) ? 7u : 3u;
    uint32_t shift = (cfg_sd == SIQ_CFG_SD_SOFT50) ? 1u
                   : (cfg_sd == SIQ_CFG_SD_SUB875) ? 3u : 2u;

    /* Pass 1: verify exact stock size (57,848 B) and FNV-1a 32 (0x550a9864).
     * On hot-reload with zeroed BSS, an inherited MS_BIND fails FNV; attempt
     * one MNT_DETACH and re-verify before failing closed with -22. */
    uint8_t chunk[SIQ_SD_CHUNK_SZ];
    int vrc = siq_sd_verify_stock(chunk);
    if (vrc == -22) {
        long um = siq_sc3(SIQ_SYS_UMOUNT2, (long)(uintptr_t)SIQ_SD_DST_PATH, (long)SIQ_MNT_DETACH, 0);
        if (um == 0) vrc = siq_sd_verify_stock(chunk);
    }
    if (vrc != 0) return vrc;

    /* Pass 2: verify header geometry and write scaled table to tmpfs. */
    (void)siq_sc3(SIQ_SYS_MKDIR, (long)(uintptr_t)SIQ_DIR_MODS, 0755, 0);
    (void)siq_sc3(SIQ_SYS_MKDIR, (long)(uintptr_t)SIQ_DIR_STAGE, 0755, 0);
    long rfd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_SD_DST_PATH, SIQ_O_RDONLY, 0);
    if (rfd < 0) return (int)rfd;
    if (read_exact(rfd, chunk, SIQ_SD_DATA_OFF) != (int)SIQ_SD_DATA_OFF) {
        (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
        return -5;
    }
    uint16_t zx = (uint16_t)(chunk[0x40] | (chunk[0x41] << 8));
    uint16_t zy = (uint16_t)(chunk[0x42] | (chunk[0x43] << 8));
    uint16_t kw = (uint16_t)(chunk[0x4c] | (chunk[0x4d] << 8));
    uint16_t kh = (uint16_t)(chunk[0x4e] | (chunk[0x4f] << 8));
    uint16_t stride = (uint16_t)(chunk[0x54] | (chunk[0x55] << 8));
    if (zx != 5u || zy != 4u || kw != 11u || kh != 7u || stride != 1600u) {
        (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
        return -22;
    }
    long wfd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_SD_SRC_PATH, SIQ_O_WRONLY_CR, 0644);
    if (wfd < 0) { (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0); return (int)wfd; }

    uint32_t ofnv = fnv1a_step(0x811c9dc5u, chunk, SIQ_SD_DATA_OFF);
    int rc = write_all(wfd, chunk, SIQ_SD_DATA_OFF);
    int16_t zone[SIQ_SD_ZONE_HALFS];
    for (uint32_t g = 0u; g < SIQ_SD_GROUPS && rc == 0; g++) {
        if (read_exact(rfd, (uint8_t *)zone, SIQ_SD_ZONE_HALFS * 2u) != (int)(SIQ_SD_ZONE_HALFS * 2u)) {
            rc = -5;
            break;
        }
        int32_t osum = 0, nsum = 0;
        for (uint32_t t = 0u; t < SIQ_SD_ACTIVE_TAPS; t++) {
            osum += (int32_t)zone[t];
            zone[t] = scale_tap((int32_t)zone[t], num, shift);
            nsum += (int32_t)zone[t];
        }
        int32_t cval = (int32_t)zone[SIQ_SD_CENTER_TAP] + ((int32_t)scale_tap(osum, num, shift) - nsum);
        if (cval > 32767) cval = 32767;
        if (cval < -32768) cval = -32768;
        zone[SIQ_SD_CENTER_TAP] = (int16_t)cval;
        ofnv = fnv1a_step(ofnv, (const uint8_t *)zone, SIQ_SD_ZONE_HALFS * 2u);
        rc = write_all(wfd, (const uint8_t *)zone, SIQ_SD_ZONE_HALFS * 2u);
    }
    (void)siq_sc3(SIQ_SYS_CLOSE, rfd, 0, 0);
    (void)siq_sc3(SIQ_SYS_CLOSE, wfd, 0, 0);
    if (rc != 0) return rc;
    st->sd_out_fnv = ofnv;

    long mnt = siq_sc5(SIQ_SYS_MOUNT, (long)(uintptr_t)SIQ_SD_SRC_PATH,
                       (long)(uintptr_t)SIQ_SD_DST_PATH, 0, (long)SIQ_MS_BIND, 0);
    if (mnt == 0) {
        st->sd_mounted = 1u;
        st->cur_sd = (uint32_t)cfg_sd;
    }
    st->last_sd_rc = (uint32_t)mnt;
    return (int)mnt;
}

static uint32_t siq_parse_hex(const char *s, int *consumed) {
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

static int siq_line_has_substr(const char *s, const char *needle) {
    for (int i = 0; s[i]; i++) {
        int j = 0;
        while (needle[j] && s[i + j] == needle[j]) j++;
        if (!needle[j]) return 1;
    }
    return 0;
}

static uint32_t siq_maps_find_lib(const char *needle) {
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)"/proc/self/maps", SIQ_O_RDONLY, 0);
    if (fd < 0) return 0u;
    uint32_t base = 0u;
    char rbuf[512];
    char line[256];
    int llen = 0;
    for (;;) {
        long r = siq_sc3(SIQ_SYS_READ, fd, (long)(uintptr_t)rbuf, (long)sizeof(rbuf));
        if (r <= 0) break;
        for (long i = 0; i < r; i++) {
            char ch = rbuf[i];
            if (ch != '\n') {
                if (llen < (int)sizeof(line) - 1) line[llen++] = ch;
                continue;
            }
            line[llen] = '\0';
            llen = 0;
            if (!siq_line_has_substr(line, needle)) continue;
            int n1 = 0;
            uint32_t lo = siq_parse_hex(line, &n1);
            if (n1 > 0 && line[n1] == '-' && lo >= 0x00100000u) {
                if (base == 0u || lo < base) base = lo;
            }
        }
    }
    (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    return base;
}

static int siq_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    (void)mgr; (void)ev; (void)notify;
    volatile struct stills_iq_state *st = (volatile struct stills_iq_state *)user;
    if (event_id == MLV2_KEY_POWER_OFF) {
        st->s1_held = 0u;
        return MLV2_EVT_PASS;
    }
    if (event_id == SIQ_KEY_S1_PRESS_A || event_id == SIQ_KEY_S1_PRESS_B || event_id == SIQ_KEY_S1_PRESS_C) {
        st->s1_held = 1u;
    } else if (event_id == SIQ_KEY_S1_REL_A || event_id == SIQ_KEY_S1_REL_B || event_id == SIQ_KEY_S1_REL_C) {
        st->s1_held = 0u;
    }
    return MLV2_EVT_PASS;
}

static void siq_bus_attach(volatile struct stills_iq_state *st) {
    st->s1_held = 0u;
    st->ui_paused = 0u;
    uint32_t tc = siq_maps_find_lib("/libtestcmd.so");
    if (!tc) {
        st->bus_api_va = 0u;
        return;
    }
    uint32_t slot = *(const volatile uint32_t *)(uintptr_t)(tc + 0x2800u);
    if (slot < 0x00100000u || (slot & 3u) != 0u) {
        st->bus_api_va = 0u;
        return;
    }
    ShimState *s = (ShimState *)(uintptr_t)slot;
    if (s->magic != MLV2_SHIM_MAGIC || s->bus_api_magic != MLV2_BUS_API_MAGIC) {
        st->bus_api_va = 0u;
        return;
    }
    MlBusApi *bus = s->bus_api;
    st->bus_api_va = (uint32_t)(uintptr_t)bus;
    if (bus && bus->query_live_view) {
        /* Prime view_ids_ready on Sony's UI thread before the 5 Hz worker queries it. */
        (void)bus->query_live_view();
    }
    if (bus && bus->ev_subscribe && !st->ev_sub) {
        int h = bus->ev_subscribe((uint32_t)(uintptr_t)st, -120, siq_ev_cb, (void *)st);
        if (h >= 0) {
            st->ev_h = h;
            st->ev_sub = 1u;
        }
    }
}

static void siq_bus_detach(volatile struct stills_iq_state *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (st->ev_sub && bus && bus->ev_unsubscribe) {
        (void)bus->ev_unsubscribe(st->ev_h);
    }
    st->ev_sub = 0u;
    st->ev_h = 0;
    st->s1_held = 0u;
    st->ui_paused = 0u;
    st->bus_api_va = 0u;
}

static int siq_is_live_view(volatile struct stills_iq_state *st) {
    MlBusApi *bus = (MlBusApi *)(uintptr_t)st->bus_api_va;
    if (!bus) return 1;
    if (bus->query_live_view && bus->query_live_view() == 0) return 0;
    if (bus->version >= 3u && bus->query_fn_menu && bus->query_fn_menu()) return 0;
    return 1;
}

static int siq_line_has_dev_stream(const char *s) {
    static const char needle[] = "/dev/stream";
    for (int i = 0; s[i]; i++) {
        if (i > 0 && s[i - 1] != ' ') continue;
        int j = 0;
        while (needle[j] && s[i + j] == needle[j]) j++;
        if (!needle[j] && (s[i + j] == '\0' || s[i + j] == ' ')) return 1;
    }
    return 0;
}

static void siq_probe_osd_maps(volatile struct stills_iq_state *st) {
    uint32_t new_a = 0u;
    uint32_t new_b = 0u;
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)"/proc/self/maps", SIQ_O_RDONLY, 0);
    if (fd >= 0) {
        char rbuf[512];
        char line[256];
        int llen = 0;
        for (;;) {
            long r = siq_sc3(SIQ_SYS_READ, fd, (long)(uintptr_t)rbuf, (long)sizeof(rbuf));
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
                uint32_t lo = siq_parse_hex(line, &n1);
                if (n1 <= 0 || line[n1] != '-') continue;
                uint32_t hi = siq_parse_hex(line + n1 + 1, &n2);
                if (n2 <= 0 || line[n1 + 1 + n2] != ' ') continue;
                int p = n1 + 1 + n2;
                while (line[p] == ' ') p++;
                int perm_ws = (line[p] == 'r' && line[p + 1] == 'w' && line[p + 2] == '-' && line[p + 3] == 's' && line[p + 4] == ' ') ? 1 : 0;
                while (line[p] && line[p] != ' ') p++;
                while (line[p] == ' ') p++;
                uint32_t pgoff = siq_parse_hex(line + p, &n3);
                if (n3 <= 0 || !perm_ws || lo < 0x01000000u || lo >= 0xF0000000u || hi <= lo) continue;
                if ((hi - lo) < SIQ_OSD_MIN_BYTES) continue;
                if (!siq_line_has_dev_stream(line)) continue;
                if (pgoff == SIQ_OSD_A_PA) new_a = lo;
                else if (pgoff == SIQ_OSD_B_PA) new_b = lo;
            }
        }
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    }
    st->osd_a = new_a;
    st->osd_b = new_b;
    __sync_synchronize();
}

static uint8_t siq_glyph_row(char c, uint32_t row) {
    static const uint8_t glyphs[25][8] = {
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
        { '+', 0x00,0x04,0x04,0x1F,0x04,0x04,0x00 },
        { '-', 0x00,0x00,0x00,0x1F,0x00,0x00,0x00 },
        { '.', 0x00,0x00,0x00,0x00,0x00,0x0C,0x0C },
        { '!', 0x04,0x04,0x04,0x04,0x04,0x00,0x04 },
        { ' ', 0x00,0x00,0x00,0x00,0x00,0x00,0x00 },
        { 'C', 0x0E,0x11,0x10,0x10,0x10,0x11,0x0E },
        { 'E', 0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F },
        { 'G', 0x0E,0x11,0x10,0x17,0x11,0x11,0x0F },
        { 'H', 0x11,0x11,0x11,0x1F,0x11,0x11,0x11 },
        { 'I', 0x0E,0x04,0x04,0x04,0x04,0x04,0x0E },
        { 'K', 0x11,0x12,0x14,0x18,0x14,0x12,0x11 },
        { 'L', 0x10,0x10,0x10,0x10,0x10,0x10,0x1F },
        { 'P', 0x1E,0x11,0x11,0x1E,0x10,0x10,0x10 },
        { 'S', 0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E },
        { 'T', 0x1F,0x04,0x04,0x04,0x04,0x04,0x04 },
    };
    if (row >= 7u) return 0u;
    for (uint32_t i = 0u; i < 25u; i++) {
        if (glyphs[i][0] == (uint8_t)c) return glyphs[i][1u + row];
    }
    return 0u;
}

static void siq_hud_fill(volatile uint16_t *fb, uint16_t col) {
    for (uint32_t y = SIQ_HUD_Y; y < SIQ_HUD_Y + SIQ_HUD_H; y++) {
        volatile uint16_t *row = fb + y * SIQ_OSD_W;
        for (uint32_t x = SIQ_HUD_X; x < SIQ_HUD_X + SIQ_HUD_W; x++) {
            row[x] = col;
        }
    }
}

static void siq_hud_draw_fb(volatile uint16_t *fb, const char *text, uint32_t len,
                            uint16_t bg, uint16_t br, uint16_t fg) {
    for (uint32_t ry = 0u; ry < SIQ_HUD_H; ry++) {
        volatile uint16_t *row = fb + (SIQ_HUD_Y + ry) * SIQ_OSD_W + SIQ_HUD_X;
        int is_border_y = (ry == 0u || ry == SIQ_HUD_H - 1u);
        for (uint32_t rx = 0u; rx < SIQ_HUD_W; rx++) {
            int is_border = is_border_y || (rx == 0u || rx == SIQ_HUD_W - 1u);
            row[rx] = is_border ? br : bg;
        }
    }
    /* 2x scaled 5x7 glyphs: 10 px wide, 2 px gap => 12 px/char, 14 px tall */
    uint32_t total_w = (len > 0u) ? (len * 12u - 2u) : 0u;
    uint32_t x0 = (total_w < SIQ_HUD_W) ? ((SIQ_HUD_W - total_w) >> 1) : 2u;
    uint32_t y0 = (SIQ_HUD_H - 14u) >> 1;
    for (uint32_t ci = 0u; ci < len; ci++) {
        char ch = text[ci];
        uint32_t cx = SIQ_HUD_X + x0 + ci * 12u;
        for (uint32_t gr = 0u; gr < 7u; gr++) {
            uint8_t bits = siq_glyph_row(ch, gr);
            if (!bits) continue;
            volatile uint16_t *r0 = fb + (SIQ_HUD_Y + y0 + gr * 2u) * SIQ_OSD_W + cx;
            volatile uint16_t *r1 = r0 + SIQ_OSD_W;
            for (uint32_t gc = 0u; gc < 5u; gc++) {
                if (bits & (uint8_t)(0x10u >> gc)) {
                    uint32_t px = gc * 2u;
                    r0[px] = fg; r0[px + 1u] = fg;
                    r1[px] = fg; r1[px + 1u] = fg;
                }
            }
        }
    }
}

static void siq_hud_render(volatile struct stills_iq_state *st, int show) {
    uint32_t va_a = st->osd_a;
    uint32_t va_b = st->osd_b;
    if (!show) {
        if (st->hud_drawn) {
            if (va_a) siq_hud_fill((volatile uint16_t *)(uintptr_t)va_a, 0x0000u);
            if (va_b) siq_hud_fill((volatile uint16_t *)(uintptr_t)va_b, 0x0000u);
            st->hud_drawn = 0u;
        }
        return;
    }
    if (!va_a && !va_b) return;

    int32_t ev10 = st->last_ev10;
    uint32_t dg = st->cur_dg;
    uint32_t sp_trip = st->sp_trip;
    char text[16];
    char *p = text;
    if (sp_trip) {
        p = put_str(p, "SP!  ");
    } else if (ev10 < 0) {
        p = put_str(p, "CLIP ");
    } else {
        uint32_t v = (uint32_t)ev10;
        uint32_t whole = 0u;
        while (v >= 10u && whole < 9u) {
            v -= 10u;
            whole++;
        }
        *p++ = '+';
        *p++ = (char)('0' + whole);
        *p++ = '.';
        *p++ = (v >= 5u) ? '5' : '0';
        *p++ = ' ';
    }
    if (st->cfg_ettr != SIQ_CFG_ETTR_OFF && st->eb_saved && st->cur_eb != st->orig_eb) {
        int32_t eb = (int32_t)st->cur_eb - (int32_t)st->orig_eb;
        *p++ = 'E';
        *p++ = (eb >= 0) ? '+' : '-';
        uint32_t ab = (uint32_t)((eb >= 0) ? eb : -eb);
        *p++ = (ab > 9u) ? '!' : (char)('0' + ab);
    } else if (dg == SIQ_M_HCG) p = put_str(p, "HCG");
    else if (dg == SIQ_M_LCG) p = put_str(p, "LCG");
    else p = put_str(p, "STK");
    *p = '\0';
    uint32_t len = (uint32_t)(p - text);

    uint16_t bg, br;
    uint16_t fg = 0xFFFFu;
    if (sp_trip || ev10 < 0) {
        bg = 0x811Fu; br = 0xF33Fu;   /* red clip / specular warning */
    } else if (ev10 < 10) {
        bg = 0x640Fu; br = 0xFC0Fu;   /* amber approaching margin */
    } else {
        bg = 0x142Fu; br = 0x4F6Fu;   /* green safe headroom */
    }
    if (va_a) siq_hud_draw_fb((volatile uint16_t *)(uintptr_t)va_a, text, len, bg, br, fg);
    if (va_b) siq_hud_draw_fb((volatile uint16_t *)(uintptr_t)va_b, text, len, bg, br, fg);
    st->hud_drawn = 1u;
}

static int siq_restore_eb_stock(volatile struct stills_iq_state *st);

static int siq_evaluate(volatile struct stills_iq_state *st, const char *tag, int *out_imx_touched) {
    if (out_imx_touched) *out_imx_touched = 0;
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->last_err = 10u;
        if (st->cfg_ettr == SIQ_CFG_ETTR_OFF) (void)siq_restore_eb_stock(st);
        siq_log(tag, 0u, 0u, st->cur_dg, 0u, st->last_sd_rc, 10u);
        return -1;
    }
    uint32_t max_w2 = 0u;
    int rerr = siq_read_opd(fd, &max_w2);
    if (rerr != 0) {
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
        st->last_err = (uint32_t)rerr;
        if (st->cfg_ettr == SIQ_CFG_ETTR_OFF) (void)siq_restore_eb_stock(st);
        siq_log(tag, 0u, 0u, st->cur_dg, 0u, st->last_sd_rc, (uint32_t)rerr);
        return -1;
    }
    int32_t ev10 = siq_headroom_ev10(siq_margin_ceil(st->cfg_margin), max_w2);
    uint32_t want_dg = siq_choose_dg(st->cfg_dg, st->cur_dg, max_w2);
    int werr = siq_write_imx_page(fd, want_dg);
    (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    if (werr == 0 || werr == 5) {
        if (out_imx_touched) *out_imx_touched = 1;
    }

    st->last_max_w2 = max_w2;
    st->last_ev10 = ev10;
    st->pend_dg = 0u;
    st->pend_cnt = 0u;
    uint32_t prev_dg = st->cur_dg;
    if (werr == 0) {
        st->cur_dg = want_dg;
        if (want_dg != prev_dg) st->ettr_cool = SIQ_ETTR_COOLDOWN;
    }
    st->last_err = (uint32_t)werr;

    int sd_rc = siq_sd_apply(st, st->cfg_detail);
    st->last_sd_rc = (uint32_t)sd_rc;
    int eb_rc = 0;
    if (st->cfg_ettr == SIQ_CFG_ETTR_OFF) {
        eb_rc = siq_restore_eb_stock(st);
        if (eb_rc != 0 && st->last_err == 0u) st->last_err = (uint32_t)eb_rc;
    }
    int lv_ok = siq_is_live_view(st);
    st->ui_paused = (!lv_ok || st->s1_held) ? 1u : 0u;
    if (werr == 0) {
        if (st->cfg_hud == 0u || st->hud_drawn) siq_probe_osd_maps(st);
        siq_hud_render(st, (st->cfg_hud == 0u && lv_ok) ? 1 : 0);
    }
    siq_log(tag, max_w2, (uint32_t)ev10, want_dg, 0u, (uint32_t)sd_rc, (uint32_t)(werr ? werr : eb_rc));
    return (werr || sd_rc || eb_rc) ? -1 : 0;
}

static int siq_read_ydet_mapped(volatile uint8_t *p_ydet, uint32_t *out_total, uint32_t *out_clip) {
    for (uint32_t attempt = 0u; attempt < 3u; attempt++) {
        uint32_t i1 = *(volatile uint32_t *)(p_ydet + SIQ_YDET_IDX_OFF) & 1u;
        __asm__ volatile("dmb" ::: "memory");
        uint32_t rb = i1 ^ 1u;
        volatile uint32_t *bins = (volatile uint32_t *)(p_ydet + SIQ_YDET_B0_OFF + rb * SIQ_YDET_STRIDE);
        uint64_t total64 = 0u;
        for (uint32_t b = 0u; b < SIQ_YDET_BINS; b++) {
            total64 += (uint64_t)bins[b];
        }
        uint32_t clip = bins[SIQ_YDET_CLIP_BIN];
        __asm__ volatile("dmb" ::: "memory");
        uint32_t i2 = *(volatile uint32_t *)(p_ydet + SIQ_YDET_IDX_OFF) & 1u;
        if (i1 == i2) {
            if (total64 > (uint64_t)SIQ_YDET_MAX_TOTAL || (uint64_t)clip > total64) return 7;
            *out_total = (uint32_t)total64;
            *out_clip = clip;
            return 0;
        }
    }
    return 7;
}

static uint32_t siq_ydet_specular_trip(uint8_t cfg_ettr, uint32_t total, uint32_t clip) {
    if (total == 0u || total > SIQ_YDET_MAX_TOTAL || clip > total) return 0u;
    if (cfg_ettr == SIQ_CFG_ETTR_SP02) {
        return ((uint64_t)clip * 1000u > (uint64_t)total * 2u) ? 1u : 0u;
    }
    if (cfg_ettr == SIQ_CFG_ETTR_SP05) {
        return ((uint64_t)clip * 1000u > (uint64_t)total * 5u) ? 1u : 0u;
    }
    return 0u;
}

static int siq_restore_eb_mapped(volatile struct stills_iq_state *st, volatile uint8_t *p_eb) {
    st->sp_trip = 0u;
    st->ettr_ticks = 0u;
    st->ettr_dir = 0;
    if (!st->eb_saved) return 0;
    uint8_t sw = *(volatile uint8_t *)(p_eb + SIQ_EB_SW_OFF);
    if (sw != 1u) return 14;
    *(volatile int8_t *)(p_eb + SIQ_EB_VAL_OFF) = st->orig_eb;
    __asm__ volatile("dsb sy" ::: "memory");
    st->cur_eb = st->orig_eb;
    st->eb_saved = 0u;
    return 0;
}

static int siq_restore_eb_stock(volatile struct stills_iq_state *st) {
    st->sp_trip = 0u;
    st->ettr_ticks = 0u;
    st->ettr_dir = 0;
    if (!st->eb_saved) return 0;
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
    if (fd < 0) return 11;
    long m_eb = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_RW, SIQ_MAP_SHARED, fd, (long)(SIQ_EB_PAGE_PA >> 12));
    if (m_eb < 0 && m_eb >= -4095) {
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
        return 12;
    }
    int rc = siq_restore_eb_mapped(st, (volatile uint8_t *)(uintptr_t)m_eb);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_eb, 4096, 0);
    (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    return rc;
}

static void siq_auto_ettr_step(volatile struct stills_iq_state *st,
                               volatile uint8_t *p_eb,
                               int32_t ev10,
                               uint32_t sp_trip,
                               int ydet_ok) {
    if (st->cfg_ettr == SIQ_CFG_ETTR_OFF) {
        int rc = siq_restore_eb_mapped(st, p_eb);
        if (rc != 0) st->last_err = (uint32_t)rc;
        return;
    }
    int8_t live_eb = *(volatile int8_t *)(p_eb + SIQ_EB_VAL_OFF);
    if (!st->eb_saved) {
        st->orig_eb = live_eb;
        st->cur_eb = live_eb;
        st->eb_saved = 1u;
    } else if (live_eb != st->cur_eb) {
        /* User moved physical EV dial or PTP 0x5010: respect new base. */
        st->orig_eb = live_eb;
        st->cur_eb = live_eb;
        st->ettr_ticks = 0u;
        st->ettr_dir = 0;
    }
    st->sp_trip = sp_trip;
    if (st->ettr_cool > 0u) {
        st->ettr_cool--;
        st->ettr_ticks = 0u;
        st->ettr_dir = 0;
        return;
    }
    /* Compute desired direction:
     *   - Specular guard (Ydet bin 31) always pulls down regardless of DualGain mode.
     *   - OPD ev10 steps are only safe when cur_dg == STOCK because HCG/LCG shift
     *     live OPD by ~5.3x-5.9x (E2600046/E2600050), which would otherwise push EC
     *     upward artificially after HCG->LCG transitions. */
    int8_t dir = 0;
    if (sp_trip) {
        dir = -1;
    } else if (st->cur_dg == SIQ_M_STOCK) {
        if (ev10 < -SIQ_ETTR_DEADBAND) dir = -1;
        else if (ev10 > SIQ_ETTR_DEADBAND && ydet_ok) dir = 1;
    }
    if (dir == 0) {
        st->ettr_ticks = 0u;
        st->ettr_dir = 0;
        return;
    }
    if (dir == st->ettr_dir) {
        st->ettr_ticks++;
    } else {
        st->ettr_dir = dir;
        st->ettr_ticks = 1u;
    }
    if (st->ettr_ticks < SIQ_ETTR_SLEW_TICKS) return;
    st->ettr_ticks = 0u;

    int32_t lo_eb = ((int32_t)st->orig_eb < SIQ_EB_MIN_STEP) ? (int32_t)st->orig_eb : SIQ_EB_MIN_STEP;
    int32_t hi_eb = ((int32_t)st->orig_eb > SIQ_EB_MAX_STEP) ? (int32_t)st->orig_eb : SIQ_EB_MAX_STEP;
    int32_t next_eb = (int32_t)st->cur_eb + (int32_t)dir;
    if (next_eb < lo_eb) next_eb = lo_eb;
    if (next_eb > hi_eb) next_eb = hi_eb;
    if (next_eb != (int32_t)st->cur_eb) {
        uint8_t sw = *(volatile uint8_t *)(p_eb + SIQ_EB_SW_OFF);
        uint32_t step = *(volatile uint32_t *)(p_eb + SIQ_EB_STEP_OFF);
        if (sw == 1u && step == 1u) {
            *(volatile int8_t *)(p_eb + SIQ_EB_VAL_OFF) = (int8_t)next_eb;
            __asm__ volatile("dsb sy" ::: "memory");
            st->cur_eb = (int8_t)next_eb;
            siq_log("siq_ec ", st->last_max_w2, (uint32_t)ev10, st->cur_dg, (uint32_t)(uint8_t)st->cur_eb, sp_trip, 0u);
        } else {
            siq_log("siq_ec ", st->last_max_w2, (uint32_t)ev10, st->cur_dg, (uint32_t)(uint8_t)st->cur_eb, sp_trip, 14u);
        }
    }
}

__attribute__((used))
static void siq_worker_thread(uint32_t my_gen) {
    volatile struct stills_iq_state *st = SIQ_ST;
    __sync_synchronize();
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
    if (fd < 0) {
        st->worker_running = 0u;
        __sync_synchronize();
        return;
    }
    long m_idx  = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_IDX_PAGE_PA >> 12));
    long m_buf  = siq_sc6(SIQ_SYS_MMAP2, 0, SIQ_BUF_MAP_LEN, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_BUF_PAGE_PA >> 12));
    long m_imx  = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_RW, SIQ_MAP_SHARED, fd, (long)(SIQ_IMX_PAGE_PA >> 12));
    long m_ydet = siq_sc6(SIQ_SYS_MMAP2, 0, SIQ_YDET_MAP_LEN, SIQ_PROT_R, SIQ_MAP_SHARED, fd, (long)(SIQ_YDET_PAGE_PA >> 12));
    long m_eb   = siq_sc6(SIQ_SYS_MMAP2, 0, 4096, SIQ_PROT_RW, SIQ_MAP_SHARED, fd, (long)(SIQ_EB_PAGE_PA >> 12));
    if ((m_idx < 0 && m_idx >= -4095) ||
        (m_buf < 0 && m_buf >= -4095) ||
        (m_imx < 0 && m_imx >= -4095) ||
        (m_ydet < 0 && m_ydet >= -4095) ||
        (m_eb < 0 && m_eb >= -4095)) {
        if (!(m_eb < 0 && m_eb >= -4095)) (void)siq_sc3(SIQ_SYS_MUNMAP, m_eb, 4096, 0);
        if (!(m_ydet < 0 && m_ydet >= -4095)) (void)siq_sc3(SIQ_SYS_MUNMAP, m_ydet, SIQ_YDET_MAP_LEN, 0);
        if (!(m_imx < 0 && m_imx >= -4095)) (void)siq_sc3(SIQ_SYS_MUNMAP, m_imx, 4096, 0);
        if (!(m_buf < 0 && m_buf >= -4095)) (void)siq_sc3(SIQ_SYS_MUNMAP, m_buf, SIQ_BUF_MAP_LEN, 0);
        if (!(m_idx < 0 && m_idx >= -4095)) (void)siq_sc3(SIQ_SYS_MUNMAP, m_idx, 4096, 0);
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
        st->worker_running = 0u;
        __sync_synchronize();
        return;
    }

    st->worker_running = 1u;
    __sync_synchronize();

    volatile uint8_t *p_idx  = (volatile uint8_t *)(uintptr_t)m_idx;
    volatile uint8_t *p_buf  = (volatile uint8_t *)(uintptr_t)m_buf;
    volatile uint8_t *p_imx  = (volatile uint8_t *)(uintptr_t)m_imx;
    volatile uint8_t *p_ydet = (volatile uint8_t *)(uintptr_t)m_ydet;
    volatile uint8_t *p_eb   = (volatile uint8_t *)(uintptr_t)m_eb;

    while (st->enabled && st->thread_gen == my_gen) {
        siq_sleep_ms(SIQ_POLL_MS);
        if (!st->enabled || st->thread_gen != my_gen) break;

        if (!siq_lock(st)) continue;
        if (!st->enabled || st->thread_gen != my_gen) {
            siq_unlock(st);
            break;
        }

        uint32_t max_w2 = 0u;
        if (siq_read_opd_mapped(p_idx, p_buf, &max_w2) == 0) {
            int32_t ev10 = siq_headroom_ev10(siq_margin_ceil(st->cfg_margin), max_w2);
            st->last_max_w2 = max_w2;
            st->last_ev10 = ev10;

            uint32_t ytot = 0u, yclip = 0u, sp_trip = 0u;
            int ydet_rc = siq_read_ydet_mapped(p_ydet, &ytot, &yclip);
            int ydet_ok = (ydet_rc == 0);
            if (ydet_ok) {
                st->ydet_total = ytot;
                st->ydet_clip = yclip;
                sp_trip = siq_ydet_specular_trip(st->cfg_ettr, ytot, yclip);
            } else if (st->cfg_ettr == SIQ_CFG_ETTR_SP02 || st->cfg_ettr == SIQ_CFG_ETTR_SP05) {
                st->last_err = (uint32_t)ydet_rc;
                siq_log("siq_yd ", max_w2, (uint32_t)ev10, st->cur_dg, 0u, st->last_sd_rc, (uint32_t)ydet_rc);
            }

            if (st->cfg_dg == SIQ_CFG_DG_AUTO) {
                uint32_t want_dg = siq_auto_step(st, max_w2);
                if (want_dg != st->cur_dg) {
                    int werr = siq_write_imx_mapped(p_imx, want_dg);
                    st->last_err = (uint32_t)werr;
                    if (werr == 0) {
                        st->cur_dg = want_dg;
                        st->sw_count++;
                        st->ettr_cool = SIQ_ETTR_COOLDOWN;
                    }
                    siq_log("siq_sw ", max_w2, (uint32_t)ev10, want_dg, st->sw_count, st->last_sd_rc, (uint32_t)werr);
                }
            } else {
                st->pend_dg = 0u;
                st->pend_cnt = 0u;
            }

            int lv_ok = siq_is_live_view(st);
            int ui_paused = (!lv_ok || st->s1_held) ? 1 : 0;
            st->ui_paused = (uint8_t)ui_paused;
            if (ui_paused) {
                st->ettr_ticks = 0u;
                st->ettr_dir = 0;
            } else {
                siq_auto_ettr_step(st, p_eb, ev10, sp_trip, (st->cfg_ettr == SIQ_CFG_ETTR_OPD) ? 1 : ydet_ok);
            }
        } else if (st->cfg_ettr == SIQ_CFG_ETTR_OFF && st->eb_saved) {
            siq_auto_ettr_step(st, p_eb, 0, 0u, 1);
        }

        /* Rescan /proc/self/maps every tick when HUD is enabled to eliminate stale /dev/stream VMAs. */
        int hud_lv_ok = siq_is_live_view(st);
        if (st->cfg_hud == 0u && hud_lv_ok) {
            siq_probe_osd_maps(st);
            siq_hud_render(st, 1);
        } else if (st->hud_drawn) {
            siq_probe_osd_maps(st);
            siq_hud_render(st, 0);
        }
        siq_unlock(st);
    }

    (void)siq_sc3(SIQ_SYS_MUNMAP, m_eb, 4096, 0);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_ydet, SIQ_YDET_MAP_LEN, 0);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_imx, 4096, 0);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_buf, SIQ_BUF_MAP_LEN, 0);
    (void)siq_sc3(SIQ_SYS_MUNMAP, m_idx, 4096, 0);
    (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    st->worker_running = 0u;
    __sync_synchronize();
}

static void siq_restore_imx_stock(volatile struct stills_iq_state *st) {
    long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
    int werr = 0;
    if (fd < 0) {
        werr = 10;
    } else {
        werr = siq_write_imx_page(fd, SIQ_M_STOCK);
        (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
    }
    st->cur_dg = SIQ_M_STOCK;
    st->pend_dg = 0u;
    st->pend_cnt = 0u;
    st->last_err = (uint32_t)werr;
}

static int siq_start_worker(volatile struct stills_iq_state *st) {
    /* Caller holds state_lock only after prior worker has exited. Reuse persistent
     * worker_stack across OFF->ON cycles so munmap() can never race the exit trampoline. */
    if (st->worker_running || st->worker_tid) return 0;
    if (!st->enabled) return -1;
    long stk = (long)st->worker_stack;
    if (stk == 0) {
        stk = siq_sc6(SIQ_SYS_MMAP2, 0, SIQ_WORKER_STACK_SZ, SIQ_PROT_RW, SIQ_MAP_PRIV_ANON, -1, 0);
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

    register long r0 __asm__("r0") = SIQ_CLONE_FLAGS;
    register long r1 __asm__("r1") = stk + (long)SIQ_WORKER_STACK_SZ - 64;
    register long r2 __asm__("r2") = 0;
    register long r3 __asm__("r3") = 0;
    register long r4 __asm__("r4") = (long)(uintptr_t)&st->worker_tid;
    register long r5 __asm__("r5") = (long)siq_worker_thread;
    register long r6 __asm__("r6") = (long)gen;
    register long r7 __asm__("r7") = SIQ_SYS_CLONE;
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

static void siq_stop_worker(volatile struct stills_iq_state *st) {
    st->thread_gen++;
    __sync_synchronize();
    for (uint32_t i = 0u; i < SIQ_STOP_MAX_POLLS && (st->worker_running || st->worker_tid); i++) {
        siq_sleep_ms(SIQ_STOP_POLL_MS);
    }
}

__attribute__((visibility("default")))
int siq_on(void) {
    volatile struct stills_iq_state *st = SIQ_ST;
    for (uint32_t i = 0u; i < SIQ_STOP_MAX_POLLS && (st->worker_running || st->worker_tid); i++) {
        siq_sleep_ms(SIQ_STOP_POLL_MS);
    }
    if (!siq_lock(st)) return -1;
    st->enabled = 1u;
    st->sw_count = 0u;
    st->ettr_ticks = 0u;
    st->ettr_cool = 0u;
    st->ettr_dir = 0;
    siq_bus_attach(st);
    siq_probe_osd_maps(st);
    int imx_touched = 0;
    int rc = siq_evaluate(st, "siq_on ", &imx_touched);
    if (rc == 0) {
        rc = siq_start_worker(st);
    }
    if (rc != 0) {
        st->enabled = 0u;
        siq_bus_detach(st);
        siq_hud_render(st, 0);
        (void)siq_restore_eb_stock(st);
        if (imx_touched) siq_restore_imx_stock(st);
        (void)siq_sd_detach(st);
    }
    siq_unlock(st);
    return rc;
}

__attribute__((visibility("default")))
int siq_cfg_changed(void) {
    volatile struct stills_iq_state *st = SIQ_ST;
    if (!st->enabled) return 0;
    if (!siq_lock(st)) return -1;
    int rc = 0;
    if (st->enabled) {
        uint32_t prev_dg = st->cur_dg;
        int imx_touched = 0;
        rc = siq_evaluate(st, "siq_cfg", &imx_touched);
        if (rc != 0 && imx_touched) {
            long fd = siq_sc3(SIQ_SYS_OPEN, (long)(uintptr_t)SIQ_DEVMEM_PATH, SIQ_O_RDWR_SYNC, 0);
            if (fd >= 0) {
                int rrc = siq_write_imx_page(fd, prev_dg);
                if (rrc == 0) st->cur_dg = prev_dg;
                else if (st->last_err == 0u) st->last_err = (uint32_t)rrc;
                (void)siq_sc3(SIQ_SYS_CLOSE, fd, 0, 0);
            } else if (st->last_err == 0u) {
                st->last_err = 10u;
            }
        }
    }
    siq_unlock(st);
    return rc;
}

__attribute__((visibility("default")))
int siq_off(void) {
    volatile struct stills_iq_state *st = SIQ_ST;
    st->enabled = 0u;
    siq_stop_worker(st);
    if (!siq_lock(st)) {
        st->last_err = 13u;
        siq_log("siq_off", st->last_max_w2, (uint32_t)st->last_ev10, 0u, st->sw_count, st->last_sd_rc, 13u);
        return -1;
    }
    siq_bus_detach(st);
    siq_hud_render(st, 0);
    int eb_rc = siq_restore_eb_stock(st);
    siq_restore_imx_stock(st);
    int werr = (int)st->last_err;
    if (werr == 0 && eb_rc != 0) {
        werr = eb_rc;
        st->last_err = (uint32_t)eb_rc;
    }
    int sd_rc = siq_sd_detach(st);
    siq_unlock(st);
    siq_log("siq_off", st->last_max_w2, (uint32_t)st->last_ev10, 0u, st->sw_count, (uint32_t)sd_rc, (uint32_t)werr);
    return (werr || sd_rc) ? -1 : 0;
}
