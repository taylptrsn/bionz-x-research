/* Cine422 (SMOD v2 + SMNU submenu) -- ILCE-6400 FW 2.00 camera build (dd8f8d0c...)
 *
 * All-in-one RAM-only cinema video mod for ILCE-6400 (2.00, av-cam.bin dd8f8d0c...):
 *   1. Video Mode (cfg[0]):
 *        0 = 4K 10b 420   (High 10 L5.1 10-bit 4:2:0, PredMode=1, EbcMode=(4,6), <= 240M)
 *        1 = 4K 10b 422 I (High 4:2:2 L5.1 10-bit 4:2:2, PredMode=0 All-Intra, EbcMode=(6,6), <= 200M)
 *        2 = 4K 8b 422    (High 4:2:2 L5.1 8-bit 4:2:2, PredMode=1, EbcMode=(5,7), capped at 100M)
 *        3 = 6K-1080 10b  (6K-oversampled -> 1080p 10-bit 4:2:2, APL0 bypass -> 0x2d9, PredMode=3, EbcMode=(4,6))
 *        4 = Stock 420    (stock 8-bit 4:2:0)
 *      In modes 0..3, HD 50M rows (10..14) are also upgraded to High 4:2:2 10-bit L5.1 @ 100M.
 *   2. 4K Bitrate (cfg[1]): Stock 100M | 150 Mbps | 200 Mbps | 240 Mbps (rows 0, 1, 4).
 *   3. GOP (cfg[2]): Stock | Short (6/12/15f) | Short no-B (IPPP, M=1).
 *   4. Debayer / DCV (cfg[3]): Soft 50% (halves /usr/sabin/dcv_psf_table_movie*.bin via bind-mount) | Stock.
 *   5. Movie NR (cfg[4]): Off (CAMNRMOV block 1 off with CamShadow Backup-redirect guard) | Stock.
 *
 * Safety: verifies ORIL header (dd8f8d0c...), preflights all sites against stock-or-patched before
 * any write, verifies readback, rolls back on write error, and restores 100% stock on OFF.
 * Log: /tmp_bt/mods/cine422.log
 *
 * TARGET_ILCE7M3 (ILCE-7M3 4.04, av-cam.bin e1b0f84e...): same AVC row / create_ch layout and stock
 * words (rows 0..14 checked against the image), so Video Mode 0, 4K Bitrate, GOP and Debayer port
 * with new bases and DCV fingerprints. Video Mode 1 is the 1080p 24/25/30p comp=0 uncompressed 4:2:2
 * path (YC mode pool/comp, VFX formats, AIC enables, SAIC ports, IMOLA chroma + InputBufferWidth x2,
 * APL0 bypass; see docs/evidence E0822) instead of the a6400 6K->1080 bypass. The A7III YC producer
 * is 8-bit (E0824): the 4:2:2 is real, the 10 bits are container only. Movie NR is not ported yet
 * (its CamShadow / Backup addresses are not located on this body) and is compiled out.
 *
 * TARGET_ILCE7RM4A_113 (ILCE-7RM4A 1.13, av-cam.bin 44e0c17b...): same AVC row / create_ch layout and
 * stock words (rows 0..14 and create_ch rows checked against the image), DCV tables byte-identical to
 * the ILCE-6400 ones. Video Mode, 4K Bitrate, GOP, Debayer as on the ILCE-6100 (no 1080p bypass mode:
 * its runtime YC-mode words and pipeline sites are not located on this body); Movie NR ported with the
 * mods/movie_nr sites (CamShadow redirect guard, BK4 live copies 0x3C5A8 / 0x50F34).
 */
#include <stdint.h>

#define CINE_MAGIC          0x32323443u /* "C422" */
#define AVCAM_PHYS_BASE     0x035C6000u
#define ORIL_MAGIC_0        0xEA00000Au
#define ORIL_MAGIC_1        0x4C49524Fu /* "ORIL" */
#define ORIL_VERSION        0x00000004u
#if defined(CINE_UNIVERSAL)
#define CINE_FLAG_NO_NR     (1u << 0)
#define CINE_FLAG_NO_HD1080 (1u << 1)
#define CINE_FLAG_7M3       (1u << 2)
#define CINE_FLAG_7C203     (1u << 3)
#define CINE_FLAG_8257      (1u << 4)
#define CINE_FLAG_8260      (1u << 5)

struct cine_target_desc {
    uint32_t oril_b8;
    uint32_t oril_bc;
    uint32_t row_base_pa;
    uint32_t ch_4k_base_pa;
    uint32_t ch_hd_base_pa;
    uint32_t nr_got_slot_pa;
    uint32_t nr_work_va;
    uint32_t cs_ptr_nr_pa;
    uint32_t cs_id_ntsc_pa;
    uint32_t cs_id_pal_pa;
    uint32_t cs_is_pal_pa;
    uint32_t bk_live_ntsc_off;
    uint32_t bk_live_pal_off;
    uint32_t dcv_stock_fnv_mov;
    uint32_t dcv_stock_fnv_4k;
    uint32_t dcv_stock_fnv_bay;
    uint32_t dcv_corr_fnv_mov;
    uint32_t dcv_corr_fnv_4k;
    uint32_t dcv_corr_fnv_bay;
    uint32_t flags;
};

static const struct cine_target_desc cine_targets[5] = {
    /* 0: ilce_6400 8.2.6.0 */
    {0x644F1000u, 0x000D0798u, 0x03E36BD0u, 0x03E3B570u, 0x03E3B700u,
     0x045C60F4u, 0x64355318u, 0x04561648u, 0x045610DCu, 0x0456138Cu, 0x044AC8B6u, 0x00036448u, 0x0004ADD4u,
     0xc895f1e0u, 0xf7a5de6eu, 0x3075f916u, 0x6d9baa01u, 0x3c2f6e07u, 0x4ed6a75fu, CINE_FLAG_8260},
    /* 1: ilce_6400_8257 */
    {0x644D3380u, 0x000CEE64u, 0x03E24648u, 0x03E28FE8u, 0x03E29178u,
     0x045A6B04u, 0x64338B70u, 0x04542568u, 0x04541FFCu, 0x045422ACu, 0x0448FBB4u, 0x00036448u, 0x0004ADD4u,
     0xc895f1e0u, 0xf7a5de6eu, 0x3075f916u, 0x6d9baa01u, 0x3c2f6e07u, 0x4ed6a75fu, CINE_FLAG_8257},
    /* 2: ilce_7c_203 */
    {0x64588400u, 0x000CA5C4u, 0x03EA59A8u, 0x03EAA348u, 0x03EAA4D8u,
     0x046574ECu, 0x643EC99Cu, 0x045FB0F0u, 0x045FAB7Cu, 0x045FAE30u, 0x04544D29u, 0x00038348u, 0x0004CD14u,
     0x05db01e5u, 0x60f4c3eau, 0x4c57e1cfu, 0x156f910cu, 0x5d72d40eu, 0x37046986u, CINE_FLAG_7C203},
    /* 3: ilce_7m3 */
    {0x64696C80u, 0x000BCC34u, 0x03E34054u, 0x03E389F4u, 0x03E38B84u,
     0u, 0u, 0u, 0u, 0u, 0u, 0u, 0u,
     0x05db01e5u, 0x60f4c3eau, 0x4c57e1cfu, 0x156f910cu, 0x5d72d40eu, 0x37046986u, CINE_FLAG_NO_NR | CINE_FLAG_7M3},
    /* 4: ilce_7rm4a_113 */
    {0x645B1A00u, 0x000C8B1Cu, 0x03E96244u, 0x03E9ABE4u, 0x03E9AD74u,
     0x0467EFF4u, 0x6441ED1Cu, 0x04623888u, 0x04623314u, 0x046235C8u, 0x0456D7CBu, 0x0003C5A8u, 0x00050F34u,
     0xc895f1e0u, 0xf7a5de6eu, 0x3075f916u, 0x6d9baa01u, 0x3c2f6e07u, 0x4ed6a75fu, CINE_FLAG_NO_HD1080},
};
static inline const struct cine_target_desc *cine_tgt(void);
#define ORIL_DATA_VA_EXP  (cine_tgt()->oril_b8)
#define ORIL_DATA_SZ_EXP  (cine_tgt()->oril_bc)
#define CINE_ROW_BASE_PA  (cine_tgt()->row_base_pa)
#define CINE_ROW_STRIDE   0x64u
#define CINE_CH_4K_BASE_PA (cine_tgt()->ch_4k_base_pa)
#define CINE_CH_HD_BASE_PA (cine_tgt()->ch_hd_base_pa)
#define CINE_CH_STRIDE    0x28u
#elif defined(TARGET_ILCE6400_8257)
#define ORIL_DATA_VA_EXP    0x644D3380u /* retail 8.2.5.7 av-cam.bin 90d515cf... */
#define ORIL_DATA_SZ_EXP    0x000CEE64u

#ifndef CINE_ROW_BASE_PA
#define CINE_ROW_BASE_PA    0x03E24648u /* config_start_param_avc row 0 */
#endif
#define CINE_ROW_STRIDE     0x64u
#define CINE_CH_4K_BASE_PA  0x03E28FE8u /* 4K create_ch rows 0..5, stride 0x28 */
#define CINE_CH_HD_BASE_PA  0x03E29178u /* HD create_ch rows 10..14, stride 0x28 */
#define CINE_CH_STRIDE      0x28u
#elif defined(TARGET_ILCE7C_203)
#define ORIL_DATA_VA_EXP    0x64588400u /* ILCE-7C FW 2.03 av-cam.bin 0c77df57... */
#define ORIL_DATA_SZ_EXP    0x000CA5C4u

#ifndef CINE_ROW_BASE_PA
#define CINE_ROW_BASE_PA    0x03EA59A8u /* config_start_param_avc row 0 */
#endif
#define CINE_ROW_STRIDE     0x64u
#define CINE_CH_4K_BASE_PA  0x03EAA348u /* 4K create_ch rows 0..5, stride 0x28 */
#define CINE_CH_HD_BASE_PA  0x03EAA4D8u /* HD create_ch rows 10..14, stride 0x28 */
#define CINE_CH_STRIDE      0x28u
#elif defined(TARGET_ILCE7M3)
#define ORIL_DATA_VA_EXP    0x64696C80u /* ILCE-7M3 4.04 av-cam.bin e1b0f84e... */
#define ORIL_DATA_SZ_EXP    0x000BCC34u
#define CINE_NO_NR          1
#ifndef CINE_ROW_BASE_PA
#define CINE_ROW_BASE_PA    0x03E34054u /* config_start_param_avc row 0 */
#endif
#define CINE_ROW_STRIDE     0x64u
#define CINE_CH_4K_BASE_PA  0x03E389F4u /* 4K create_ch rows 0..5, stride 0x28 */
#define CINE_CH_HD_BASE_PA  0x03E38B84u /* HD create_ch rows 10..14, stride 0x28 */
#define CINE_CH_STRIDE      0x28u
#elif defined(TARGET_ILCE7RM4A_113)
#define ORIL_DATA_VA_EXP    0x645B1A00u /* ILCE-7RM4A 1.13 av-cam.bin 44e0c17b... */
#define ORIL_DATA_SZ_EXP    0x000C8B1Cu
#define CINE_NO_HD1080      1           /* no runtime YC-mode / APL0 sites located: no 1080p bypass mode */
#ifndef CINE_ROW_BASE_PA
#define CINE_ROW_BASE_PA    0x03E96244u /* config_start_param_avc row 0 */
#endif
#define CINE_ROW_STRIDE     0x64u
#define CINE_CH_4K_BASE_PA  0x03E9ABE4u /* 4K create_ch rows 0..5, stride 0x28 (row base + 0x49A0) */
#define CINE_CH_HD_BASE_PA  0x03E9AD74u /* HD create_ch rows 10..14, stride 0x28 */
#define CINE_CH_STRIDE      0x28u
#elif defined(TARGET_A6100)
#define ORIL_DATA_VA_EXP    0x644F1000u /* ILCE-6100 1.00 av-cam.bin 58b2118d... */
#define ORIL_DATA_SZ_EXP    0x000D0798u
#define CINE_NO_NR          1
#define CINE_NO_HD1080      1
#ifndef CINE_ROW_BASE_PA
#define CINE_ROW_BASE_PA    0x03E36C50u /* config_start_param_avc row 0 */
#endif
#define CINE_ROW_STRIDE     0x64u
#define CINE_CH_4K_BASE_PA  0x03E3B5F0u /* 4K create_ch rows 0..5, stride 0x28 */
#define CINE_CH_HD_BASE_PA  0x03E3B780u /* HD create_ch rows 10..14, stride 0x28 */
#define CINE_CH_STRIDE      0x28u
#else
#define ORIL_DATA_VA_EXP    0x644F1000u /* camera av-cam.bin dd8f8d0c... */
#define ORIL_DATA_SZ_EXP    0x000D0798u
#ifndef CINE_ROW_BASE_PA
#define CINE_ROW_BASE_PA    0x03E36BD0u /* config_start_param_avc row 0 */
#endif
#define CINE_CH_4K_BASE_PA  0x03E3B570u /* 4K create_ch rows 0..5, stride 0x28 */
#define CINE_CH_HD_BASE_PA  0x03E3B700u /* HD create_ch rows 10..14, stride 0x28 */
#define CINE_ROW_STRIDE     0x64u
#define CINE_CH_STRIDE      0x28u
#endif

#define OFF_MN              0x1Cu
#define OFF_IDR_SL          0x20u
#define OFF_PROF6           0x25u
#define OFF_TGT_V           0x38u
#define OFF_PEAK_S          0x3Cu
#define OFF_PEAK_V          0x40u
#define OFF_CPB_S           0x44u
#define OFF_CPB_V           0x48u

/* Stock / 100M encoder words */
#define W100_TGT_V          0x00172068u
#define W100_PEAK_S         0x00000007u
#define W100_PEAK_V         0x00002FAEu
#define W100_CPB_S          0x00000005u
#define W100_CPB_V          0x00031974u

#define W50_TGT_V           0x000BEBC1u
#define W50_PEAK_S          0x00000006u
#define W50_PEAK_V          0x00003937u
#define W50_CPB_S           0x00000004u
#define W50_CPB_V           0x0003D08Fu

#if defined(CINE_UNIVERSAL)
#define NR_GOT_SLOT_PA      (cine_tgt()->nr_got_slot_pa)
#define NR_WORK_VA          (cine_tgt()->nr_work_va)
#define NR_WORK_LEN         0x3100u
#define VA2PA               0x60000000u
#define CS_PTR_NR_PA        (cine_tgt()->cs_ptr_nr_pa)
#define CS_ID_NTSC_PA       (cine_tgt()->cs_id_ntsc_pa)
#define CS_ID_PAL_PA        (cine_tgt()->cs_id_pal_pa)
#define CS_ID_NTSC          0x0003002Eu
#define CS_ID_PAL           0x000300D7u
#define CS_IS_PAL_PA        (cine_tgt()->cs_is_pal_pa)
#define BK_RAM_PA           0x02E80000u
#define BK_LIVE_NTSC_OFF    (cine_tgt()->bk_live_ntsc_off)
#define BK_LIVE_PAL_OFF     (cine_tgt()->bk_live_pal_off)
#elif defined(TARGET_ILCE7RM4A_113)
/* Movie NR (CAMNRMOV block 1 + CamShadow Backup-redirect guard, 44e0c17b...; see mods/movie_nr) */
#ifndef NR_GOT_SLOT_PA
#define NR_GOT_SLOT_PA      0x0467EFF4u
#endif
#define NR_WORK_VA          0x6441ED1Cu
#define NR_WORK_LEN         0x3100u
#define VA2PA               0x60000000u

#ifndef CS_PTR_NR_PA
#define CS_PTR_NR_PA        0x04623888u
#endif
#define CS_ID_NTSC_PA       0x04623314u
#define CS_ID_PAL_PA        0x046235C8u
#define CS_ID_NTSC          0x0003002Eu
#define CS_ID_PAL           0x000300D7u
#define CS_IS_PAL_PA        0x0456D7CBu
#define BK_RAM_PA           0x02E80000u
#define BK_LIVE_NTSC_OFF    0x0003C5A8u
#define BK_LIVE_PAL_OFF     0x00050F34u
#elif defined(TARGET_ILCE6400_8257)
/* Movie NR (CAMNRMOV block 1 + CamShadow Backup-redirect guard, 90d515cf...) */
#ifndef NR_GOT_SLOT_PA
#define NR_GOT_SLOT_PA      0x045A6B04u
#endif
#define NR_WORK_VA          0x64338B70u
#define NR_WORK_LEN         0x3100u
#define VA2PA               0x60000000u

#ifndef CS_PTR_NR_PA
#define CS_PTR_NR_PA        0x04542568u
#endif
#define CS_ID_NTSC_PA       0x04541FFCu
#define CS_ID_PAL_PA        0x045422ACu
#define CS_ID_NTSC          0x0003002Eu
#define CS_ID_PAL           0x000300D7u
#define CS_IS_PAL_PA        0x0448FBB4u
#define BK_RAM_PA           0x02E80000u
#define BK_LIVE_NTSC_OFF    0x00036448u
#define BK_LIVE_PAL_OFF     0x0004ADD4u
#elif defined(TARGET_ILCE7C_203)
/* Movie NR (CAMNRMOV block 1 + CamShadow Backup-redirect guard, 0c77df57...) */
#ifndef NR_GOT_SLOT_PA
#define NR_GOT_SLOT_PA      0x046574ECu
#endif
#define NR_WORK_VA          0x643EC99Cu
#define NR_WORK_LEN         0x3100u
#define VA2PA               0x60000000u

#ifndef CS_PTR_NR_PA
#define CS_PTR_NR_PA        0x045FB0F0u
#endif
#define CS_ID_NTSC_PA       0x045FAB7Cu
#define CS_ID_PAL_PA        0x045FAE30u
#define CS_ID_NTSC          0x0003002Eu
#define CS_ID_PAL           0x000300D7u
#define CS_IS_PAL_PA        0x04544D29u
#define BK_RAM_PA           0x02E80000u
#define BK_LIVE_NTSC_OFF    0x00038348u
#define BK_LIVE_PAL_OFF     0x0004CD14u
#else
/* Movie NR (CAMNRMOV block 1 + CamShadow Backup-redirect guard, dd8f8d0c...) */
#ifndef NR_GOT_SLOT_PA
#define NR_GOT_SLOT_PA      0x045C60F4u
#endif
#define NR_WORK_VA          0x64355318u
#define NR_WORK_LEN         0x3100u
#define VA2PA               0x60000000u

#ifndef CS_PTR_NR_PA
#define CS_PTR_NR_PA        0x04561648u
#endif
#define CS_ID_NTSC_PA       0x045610DCu
#define CS_ID_PAL_PA        0x0456138Cu
#define CS_ID_NTSC          0x0003002Eu
#define CS_ID_PAL           0x000300D7u
#define CS_IS_PAL_PA        0x044AC8B6u
#define BK_RAM_PA           0x02E80000u
#define BK_LIVE_NTSC_OFF    0x00036448u
#define BK_LIVE_PAL_OFF     0x0004ADD4u
#endif

/* DCV Soft 50% */
#define DCV_DATA_OFF        144u
#define DCV_BUF_SZ          0x5000u
#if defined(CINE_UNIVERSAL)
#define DCV_STOCK_FNV_MOV   (cine_tgt()->dcv_stock_fnv_mov)
#define DCV_STOCK_FNV_4K    (cine_tgt()->dcv_stock_fnv_4k)
#define DCV_STOCK_FNV_BAY   (cine_tgt()->dcv_stock_fnv_bay)
#define DCV_CORR_FNV_MOV    (cine_tgt()->dcv_corr_fnv_mov)
#define DCV_CORR_FNV_4K     (cine_tgt()->dcv_corr_fnv_4k)
#define DCV_CORR_FNV_BAY    (cine_tgt()->dcv_corr_fnv_bay)
#elif defined(TARGET_ILCE7M3) || defined(TARGET_ILCE7C_203)
#define DCV_STOCK_FNV_MOV   0x05db01e5u
#define DCV_STOCK_FNV_4K    0x60f4c3eau
#define DCV_STOCK_FNV_BAY   0x4c57e1cfu
#define DCV_CORR_FNV_MOV    0x156f910cu
#define DCV_CORR_FNV_4K     0x5d72d40eu
#define DCV_CORR_FNV_BAY    0x37046986u
#else
#define DCV_STOCK_FNV_MOV   0xc895f1e0u
#define DCV_STOCK_FNV_4K    0xf7a5de6eu
#define DCV_STOCK_FNV_BAY   0x3075f916u
#define DCV_CORR_FNV_MOV    0x6d9baa01u
#define DCV_CORR_FNV_4K     0x3c2f6e07u
#define DCV_CORR_FNV_BAY    0x4ed6a75fu
#endif

struct cine_bss_state {
    uint32_t magic;
    uint8_t  cfg[8];          /* __smod_bss + 4: [0]=mode, [1]=4k_mbps, [2]=gop, [3]=dcv, [4]=nr */
    uint32_t active;
    uint32_t apply_count;
    uint32_t nr_active;
    uint32_t nr_saved0;
    uint32_t nr_saved4;
    uint32_t cs_live_va;
    uint32_t dcv_mask;
#ifdef CINE_UNIVERSAL
    uint32_t target_idx;      /* TGT1 bss_idx_off = 40, --bss 128 */
#endif
};

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define ST ((struct cine_bss_state *)__smod_bss)
#ifdef CINE_UNIVERSAL
_Static_assert(__builtin_offsetof(struct cine_bss_state, target_idx) == 40u, "CINE target_idx");
static inline const struct cine_target_desc *cine_tgt(void) {
    uint32_t idx = ST->target_idx;
    return &cine_targets[idx < 5u ? idx : 0u];
}
#endif

/* --- Syscalls & small helpers (no libc) --- */

static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long sc5(long n, long a, long b, long c, long d, long e) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7) : "memory");
    return r0;
}

static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

typedef struct { char b[192]; int n; } lbuf_t;
static void lb_ch(lbuf_t *l, char c) { if (l->n < (int)sizeof(l->b) - 1) l->b[l->n++] = c; }
static void lb_str(lbuf_t *l, const char *s) { while (*s) lb_ch(l, *s++); }
static void lb_hex(lbuf_t *l, uint32_t v) {
    for (int i = 28; i >= 0; i -= 4) {
        uint32_t d = (v >> i) & 0xfu;
        lb_ch(l, (char)(d < 10 ? ('0' + d) : ('a' + d - 10)));
    }
}
static void lb_flush(lbuf_t *l) {
    long fd = sc3(5, (long)"/tmp_bt/mods/cine422.log", 0x441 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        if (sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */) >= 65536) {
            static const char note[] = "[log] truncated at 64 KiB\n";
            sc3(6, fd, 0, 0);
            fd = sc3(5, (long)"/tmp_bt/mods/cine422.log", 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
            if (fd >= 0) sc3(4, fd, (long)note, (long)sizeof(note) - 1);
        }
        if (fd >= 0) {
            sc3(4, fd, (long)l->b, l->n);
            sc3(6, fd, 0, 0);
        }
    }
}

static void *map_page(long fd, uint32_t pa, int rw) {
    long ret = sc6(192 /* SYS_mmap2 */, 0, 4096, rw ? 3 : 1, 1 /* MAP_SHARED */, fd, (long)(pa >> 12));
    if ((unsigned long)ret >= 0xfffff000UL) return (void *)0;
    return (void *)ret;
}

static void unmap_page(const volatile void *p) { sc3(91 /* SYS_munmap */, (long)p, 4096, 0); }

static int bytes_eq(const volatile uint8_t *a, const uint8_t *b, uint8_t len) {
    for (uint8_t i = 0; i < len; i++) if (a[i] != b[i]) return 0;
    return 1;
}

static int read_u32_pa(long fd, uint32_t pa, uint32_t *out) {
    const volatile uint32_t *m = (const volatile uint32_t *)map_page(fd, pa & ~0xfffu, 0);
    if (!m) return -1;
    *out = m[(pa & 0xfffu) >> 2];
    unmap_page(m);
    return 0;
}

static int write_u32_pa(long fd, uint32_t pa, uint32_t val) {
    volatile uint32_t *m = (volatile uint32_t *)map_page(fd, pa & ~0xfffu, 1);
    if (!m) return -1;
    uint32_t idx = (pa & 0xfffu) >> 2;
    if (m[idx] == val) { unmap_page(m); return 0; }
    m[idx] = val;
    __sync_synchronize();
    int ok = (m[idx] == val);
    unmap_page(m);
    return ok ? 1 : -1;
}

static int write_bytes_pa(long fd, uint32_t pa, const uint8_t *want, uint8_t len) {
    uint32_t off = pa & 0xfffu;
    if (off + len > 4096u) return -1;
    volatile uint8_t *m = (volatile uint8_t *)map_page(fd, pa & ~0xfffu, 1);
    if (!m) return -1;
    volatile uint8_t *p = m + off;
    if (bytes_eq(p, want, len)) { unmap_page(m); return 0; }
    for (uint8_t i = 0; i < len; i++) p[i] = want[i];
    __sync_synchronize();
    int ok = bytes_eq(p, want, len);
    unmap_page(m);
    return ok ? 1 : -1;
}

static int check_oril(long fd) {
    const volatile uint32_t *h = (const volatile uint32_t *)map_page(fd, AVCAM_PHYS_BASE, 0);
    if (!h) return 0;
    int ok = (h[0] == ORIL_MAGIC_0 && h[1] == ORIL_MAGIC_1 && h[2] == ORIL_VERSION &&
              h[0xB8u / 4u] == ORIL_DATA_VA_EXP && h[0xBCu / 4u] == ORIL_DATA_SZ_EXP);
    unmap_page(h);
    return ok;
}

/* --- Tables for Video Mode / 4K Bitrate / GOP / 6K->1080p APL0 bypass --- */

static const uint8_t PROF_4K_10B_422_I[6] = {0x7Au, 0x33u, 0x02u, 0x01u, 0x06u, 0x06u};
static const uint8_t CH_4K_10B_422_I[6]   = {0x01u, 0x02u, 0x01u, 0x00u, 0x06u, 0x06u};
static const uint8_t PROF_4K_10B_420[6]   = {0x6Eu, 0x33u, 0x01u, 0x01u, 0x04u, 0x06u};
static const uint8_t CH_4K_10B_420[6]     = {0x01u, 0x01u, 0x01u, 0x01u, 0x04u, 0x06u};
static const uint8_t PROF_4K_8B_422[6]    = {0x7Au, 0x33u, 0x02u, 0x00u, 0x05u, 0x07u};
static const uint8_t CH_4K_8B_422[6]      = {0x00u, 0x02u, 0x01u, 0x01u, 0x05u, 0x07u};
static const uint8_t PROF_422_10B[6]    = {0x7Au, 0x33u, 0x02u, 0x01u, 0x04u, 0x06u};
static const uint8_t PROF_4K_STK[6]     = {0x64u, 0x33u, 0x01u, 0x00u, 0x05u, 0x07u};
static const uint8_t PROF_HD_L42[6]     = {0x64u, 0x2Au, 0x01u, 0x00u, 0x05u, 0x07u};
static const uint8_t PROF_HD_L41[6]     = {0x64u, 0x29u, 0x01u, 0x00u, 0x05u, 0x07u};
static const uint8_t CH_422_10B[6]      = {0x01u, 0x02u, 0x01u, 0x03u, 0x04u, 0x06u};
static const uint8_t CH_STK[6]          = {0x00u, 0x01u, 0x01u, 0x03u, 0x05u, 0x07u};

static const uint8_t  K4_ROWS[3]         = {0u, 1u, 4u};
static const uint32_t K4_ALL_MN_STK[6]   = {0x000F0003u, 0x000C0003u, 0x000F0003u, 0x000C0003u, 0x000C0003u, 0x000C0003u};
static const uint32_t K4_ALL_IDR_STK[6]  = {0x0800001Eu, 0x08000018u, 0x0800001Eu, 0x08000018u, 0x08000018u, 0x08000018u};
static const uint32_t K4_TIERS[4][3]   = {
    {0x00172068u, 0x00002FAEu, 0x00031974u}, /* 100M stock */
    {0x0022B09Cu, 0x00004785u, 0x0004A62Eu}, /* 150M */
    {0x002E40D1u, 0x00005F5Du, 0x000632E9u}, /* 200M */
    {0x003780FBu, 0x0000726Fu, 0x0007704Bu}, /* 240M */
};

typedef struct {
    uint8_t  row;
    uint8_t  n_short;
    uint8_t  is_l42;
    uint32_t mn_stock;
    uint32_t idr_stock;
} hd_row_t;

static const hd_row_t HD_ROWS[5] = {
    {10u, 15u, 1u, 0x001E0003u, 0x0400003Cu},
    {11u, 12u, 1u, 0x00180003u, 0x04000030u},
    {12u,  6u, 0u, 0x000F0003u, 0x0400001Eu},
    {13u,  6u, 0u, 0x000C0003u, 0x04000018u},
    {14u,  6u, 0u, 0x000C0003u, 0x04000018u},
};

typedef struct {
    uint32_t pa;
    uint8_t  len;
    uint8_t  stock[26];
    uint8_t  patched[26];
} hd1080_site_t;

#if defined(CINE_UNIVERSAL)
static const hd1080_site_t HD1080_SITES_8257[9] = {
    {0x04330b5cu, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x04330b60u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x04330ba4u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x04330ba8u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x04330bc8u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x04330bccu, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x038f81bcu, 8u, {0x01,0x3b,0x04,0x2b,0x1a,0xd8,0xe6,0x4b}, {0x00,0x2b,0x1b,0xd0,0x01,0x23,0x17,0xe0}},
    {0x03673fc6u, 2u, {0x00,0x23}, {0x01,0x23}},
    {0x039c7fe0u, 26u,
     {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f},
     {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
};
static const hd1080_site_t HD1080_SITES_7C203[9] = {
    {0x043e3af4u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x043e3af8u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x043e3b3cu, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x043e3b40u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x043e3b60u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x043e3b64u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0393c3aau, 8u, {0x01,0x3b,0x04,0x2b,0x1a,0xd8,0xe5,0x4b}, {0x00,0x2b,0x1b,0xd0,0x01,0x23,0x17,0xe0}},
    {0x03691aceu, 2u, {0x00,0x23}, {0x01,0x23}},
    {0x03a11488u, 26u,
     {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f},
     {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
};
static const hd1080_site_t HD1080_SITES_7M3[19] = {
    {0x0433a3acu,  4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0433a3b0u,  4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0433a3f4u,  4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0433a3f8u,  4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0433a418u,  4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0433a41cu,  4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x03958fa6u,  6u, {0x04,0x22,0x12,0x92,0x03,0x32}, {0x06,0x22,0x12,0x92,0x01,0x32}},
    {0x039590c0u,  6u, {0x04,0x22,0x24,0x92,0x03,0x32}, {0x06,0x22,0x24,0x92,0x01,0x32}},
    {0x03957c5eu,  4u, {0x9d,0xf8,0x14,0x31}, {0x00,0x23,0x00,0xbf}},
    {0x03957cd6u,  4u, {0x9d,0xf8,0x15,0x31}, {0x00,0x23,0x00,0xbf}},
    {0x039313fau,  2u, {0x05,0x3b}, {0x01,0x3b}},
    {0x03931422u,  8u, {0x02,0x23,0xcd,0xf8,0x78,0x34,0x01,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}},
    {0x0393145eu,  8u, {0x04,0x23,0xcd,0xf8,0x78,0x34,0x03,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}},
    {0x0393149au,  8u, {0x04,0x23,0xcd,0xf8,0x78,0x34,0x03,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}},
    {0x039314d6u,  8u, {0x02,0x23,0xcd,0xf8,0x78,0x34,0x01,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}},
    {0x03931512u,  8u, {0x04,0x23,0xcd,0xf8,0x78,0x34,0x03,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}},
    {0x03689922u,  2u, {0x00,0x23}, {0x01,0x23}},
    {0x039f1360u, 26u, {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f}, {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
    {0x03934e00u,  8u, {0x01,0x3b,0x04,0x2b,0x18,0xd8,0x67,0x4b}, {0x00,0x2b,0x19,0xd0,0x01,0x23,0x15,0xe0}},
};
static const hd1080_site_t HD1080_SITES_8260[9] = {
    {0x0434d304u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0434d308u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0434d34cu, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0434d350u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0434d370u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0434d374u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x03906f0cu, 8u, {0x01,0x3b,0x04,0x2b,0x1a,0xd8,0xe6,0x4b}, {0x00,0x2b,0x1b,0xd0,0x01,0x23,0x17,0xe0}},
    {0x03682d2eu, 2u, {0x00,0x23}, {0x01,0x23}},
    {0x039d6d3cu, 26u,
     {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f},
     {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
};
static const hd1080_site_t *cine_hd_sites(uint32_t *n_out, uint32_t *ind_out) {
    uint32_t f = cine_tgt()->flags;
    if (f & CINE_FLAG_NO_HD1080) { *n_out = 0u; *ind_out = 0u; return (const hd1080_site_t *)0; }
    if (f & CINE_FLAG_7M3)   { *n_out = 19u; *ind_out = 18u; return HD1080_SITES_7M3; }
    if (f & CINE_FLAG_7C203) { *n_out = 9u;  *ind_out = 6u;  return HD1080_SITES_7C203; }
    if (f & CINE_FLAG_8257)  { *n_out = 9u;  *ind_out = 6u;  return HD1080_SITES_8257; }
    *n_out = 9u; *ind_out = 6u; return HD1080_SITES_8260;
}
#elif defined(TARGET_ILCE6400_8257)
#define HD_SITE_N   9u
#define HD_SITE_IND 6u
static const hd1080_site_t HD1080_SITES[HD_SITE_N] = {
    {0x04330b5cu, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x04330b60u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x04330ba4u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x04330ba8u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x04330bc8u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x04330bccu, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x038f81bcu, 8u, {0x01,0x3b,0x04,0x2b,0x1a,0xd8,0xe6,0x4b}, {0x00,0x2b,0x1b,0xd0,0x01,0x23,0x17,0xe0}},
    {0x03673fc6u, 2u, {0x00,0x23}, {0x01,0x23}},
    {0x039c7fe0u, 26u,
     {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f},
     {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
};
#elif defined(TARGET_ILCE7C_203)
#define HD_SITE_N   9u
#define HD_SITE_IND 6u
static const hd1080_site_t HD1080_SITES[HD_SITE_N] = {
    {0x043e3af4u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x043e3af8u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x043e3b3cu, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x043e3b40u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x043e3b60u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x043e3b64u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0393c3aau, 8u, {0x01,0x3b,0x04,0x2b,0x1a,0xd8,0xe5,0x4b}, {0x00,0x2b,0x1b,0xd0,0x01,0x23,0x17,0xe0}},
    {0x03691aceu, 2u, {0x00,0x23}, {0x01,0x23}},
    {0x03a11488u, 26u,
     {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f},
     {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
};
#elif defined(CINE_NO_HD1080)
#define HD_SITE_N   0u
#define HD_SITE_IND 0u
#elif defined(TARGET_ILCE7M3)
/* 1080p 24/25/30p comp=0 uncompressed 4:2:2 (ILCE-7M3 4.04, E0822): YC mode pool/comp words (runtime
 * data, checked live), VFX src/dst formats, AIC enables, SAIC port counts, IMOLA input_image_chroma = 1,
 * InputBufferWidth x2 when compress == 0, APL0 bypass (last entry = the mode-1 marker). */
#define HD_SITE_N   19u
#define HD_SITE_IND 18u
static const hd1080_site_t HD1080_SITES[HD_SITE_N] = {
    {0x0433a3acu,  4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}}, /* yc_mode_b0_mem */
    {0x0433a3b0u,  4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}}, /* yc_mode_b0_comp */
    {0x0433a3f4u,  4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}}, /* yc_mode_f8_mem */
    {0x0433a3f8u,  4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}}, /* yc_mode_f8_comp */
    {0x0433a418u,  4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}}, /* yc_mode_11c_mem */
    {0x0433a41cu,  4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}}, /* yc_mode_11c_comp */
    {0x03958fa6u,  6u, {0x04,0x22,0x12,0x92,0x03,0x32}, {0x06,0x22,0x12,0x92,0x01,0x32}}, /* vfx_src_fmt */
    {0x039590c0u,  6u, {0x04,0x22,0x24,0x92,0x03,0x32}, {0x06,0x22,0x24,0x92,0x01,0x32}}, /* vfx_dst_fmt */
    {0x03957c5eu,  4u, {0x9d,0xf8,0x14,0x31}, {0x00,0x23,0x00,0xbf}}, /* aic_en1_off */
    {0x03957cd6u,  4u, {0x9d,0xf8,0x15,0x31}, {0x00,0x23,0x00,0xbf}}, /* aic_en2_off */
    {0x039313fau,  2u, {0x05,0x3b}, {0x01,0x3b}}, /* saic_port0_off */
    {0x03931422u,  8u, {0x02,0x23,0xcd,0xf8,0x78,0x34,0x01,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}}, /* saic_port4_off */
    {0x0393145eu,  8u, {0x04,0x23,0xcd,0xf8,0x78,0x34,0x03,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}}, /* saic_port9_off */
    {0x0393149au,  8u, {0x04,0x23,0xcd,0xf8,0x78,0x34,0x03,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}}, /* saic_portd_off */
    {0x039314d6u,  8u, {0x02,0x23,0xcd,0xf8,0x78,0x34,0x01,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}}, /* saic_porta_off */
    {0x03931512u,  8u, {0x04,0x23,0xcd,0xf8,0x78,0x34,0x03,0x3b}, {0x06,0x23,0xcd,0xf8,0x78,0x34,0x06,0x3b}}, /* saic_portb_off */
    {0x03689922u,  2u, {0x00,0x23}, {0x01,0x23}}, /* imola_input_chroma */
    {0x039f1360u, 26u, {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f}, {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}}, /* imola_ibufwidth_x2 */
    {0x03934e00u,  8u, {0x01,0x3b,0x04,0x2b,0x18,0xd8,0x67,0x4b}, {0x00,0x2b,0x19,0xd0,0x01,0x23,0x15,0xe0}}, /* apl0_bypass */
};
#else
#define HD_SITE_N   9u
#define HD_SITE_IND 6u
static const hd1080_site_t HD1080_SITES[HD_SITE_N] = {
    {0x0434d304u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0434d308u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0434d34cu, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0434d350u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x0434d370u, 4u, {0x95,0x02,0x00,0x00}, {0xd9,0x02,0x00,0x00}},
    {0x0434d374u, 4u, {0x01,0x00,0x00,0x00}, {0x00,0x00,0x00,0x00}},
    {0x03906f0cu, 8u, {0x01,0x3b,0x04,0x2b,0x1a,0xd8,0xe6,0x4b}, {0x00,0x2b,0x1b,0xd0,0x01,0x23,0x17,0xe0}},
    {0x03682d2eu, 2u, {0x00,0x23}, {0x01,0x23}},
    {0x039d6d3cu, 26u,
     {0x84,0xf8,0x20,0x60,0x84,0xf8,0x21,0x60,0xe3,0x61,0x02,0x23,0x84,0xf8,0x22,0x60,0x84,0xf8,0x23,0x30,0xd5,0xf8,0xb0,0x77,0x00,0x2f},
     {0x26,0x62,0xd5,0xf8,0xb0,0x77,0x00,0x2f,0x08,0xbf,0x5b,0x00,0xe3,0x61,0x02,0x23,0x84,0xf8,0x23,0x30,0x00,0x2f,0x00,0xbf,0x00,0xbf}},
};
#endif

static uint32_t gop_mn(uint32_t mn_stock, uint32_t n_short, uint8_t gop, int force_no_b) {
    if (gop == 2u) return force_no_b ? ((mn_stock & 0xFFFF0000u) | 1u) : mn_stock;
    return ((gop == 1u && !force_no_b) ? 3u : 1u) | (n_short << 16);
}

static uint32_t gop_idr(uint32_t idr_stock, uint32_t n_short, uint8_t gop) {
    if (gop == 2u) return idr_stock;
    return (idr_stock & 0xFFFF0000u) | ((n_short * 2u) & 0xFFFFu);
}

static int preflight_bytes(long fd, uint32_t pa, const uint8_t *a, const uint8_t *b, uint8_t len) {
    uint32_t off = pa & 0xfffu;
    if (off + len > 4096u) return 0;
    const volatile uint8_t *m = (const volatile uint8_t *)map_page(fd, pa & ~0xfffu, 0);
    if (!m) return 0;
    int ok = bytes_eq(m + off, a, len) || bytes_eq(m + off, b, len);
    unmap_page(m);
    return ok;
}

static int preflight_video(long fd) {
    /* Verify 4K rows 0..5 + create_ch + GOP */
    for (uint32_t r = 0; r < 6u; r++) {
        uint32_t rpa = CINE_ROW_BASE_PA + r * CINE_ROW_STRIDE;
        uint32_t cpa = CINE_CH_4K_BASE_PA + r * CINE_CH_STRIDE;
        int ok_p = preflight_bytes(fd, rpa + OFF_PROF6, PROF_4K_STK, PROF_4K_10B_422_I, 6u) ||
                   preflight_bytes(fd, rpa + OFF_PROF6, PROF_4K_10B_420, PROF_4K_8B_422, 6u) ||
                   preflight_bytes(fd, rpa + OFF_PROF6, PROF_422_10B, PROF_422_10B, 6u);
        int ok_c = preflight_bytes(fd, cpa, CH_STK, CH_4K_10B_422_I, 6u) ||
                   preflight_bytes(fd, cpa, CH_4K_10B_420, CH_4K_8B_422, 6u) ||
                   preflight_bytes(fd, cpa, CH_422_10B, CH_422_10B, 6u);
        if (!ok_p || !ok_c) return -1;
        uint32_t mn = 0, idr = 0;
        if (read_u32_pa(fd, rpa + OFF_MN, &mn) || read_u32_pa(fd, rpa + OFF_IDR_SL, &idr)) return -1;
        int ok_g = (mn == 0x00010001u && idr == ((K4_ALL_IDR_STK[r] & 0xFFFF0000u) | 1u));
        for (uint8_t g = 0; g < 3u; g++) {
            if (idr == gop_idr(K4_ALL_IDR_STK[r], 6u, g)) {
                for (int fnb = 0; fnb < 2; fnb++) {
                    if (mn == gop_mn(K4_ALL_MN_STK[r], 6u, g, fnb)) ok_g = 1;
                }
            }
        }
        if (!ok_g) return -1;
    }
    /* Verify 4K 100M rows 0, 1, 4 bitrate */
    for (uint32_t k = 0; k < 3u; k++) {
        uint32_t rpa = CINE_ROW_BASE_PA + K4_ROWS[k] * CINE_ROW_STRIDE;
        uint32_t tv = 0, pv = 0, cv = 0;
        if (read_u32_pa(fd, rpa + OFF_TGT_V, &tv) || read_u32_pa(fd, rpa + OFF_PEAK_V, &pv) ||
            read_u32_pa(fd, rpa + OFF_CPB_V, &cv)) return -1;
        int ok_t = 0;
        for (uint32_t t = 0; t < 4u; t++) {
            if (tv == K4_TIERS[t][0] && pv == K4_TIERS[t][1] && cv == K4_TIERS[t][2]) ok_t = 1;
        }
        if (!ok_t) return -1;
    }
    /* Verify HD rows 10..14 + create_ch */
    for (uint32_t k = 0; k < 5u; k++) {
        const hd_row_t *h = &HD_ROWS[k];
        uint32_t rpa = CINE_ROW_BASE_PA + h->row * CINE_ROW_STRIDE;
        uint32_t cpa = CINE_CH_HD_BASE_PA + k * CINE_CH_STRIDE;
        const uint8_t *stk = h->is_l42 ? PROF_HD_L42 : PROF_HD_L41;
        static const uint8_t PROF_HD_L51[6] = {0x64u, 0x33u, 0x01u, 0x00u, 0x05u, 0x07u};
        static const uint8_t PROF_422_10B_L42[6] = {0x7Au, 0x2Au, 0x02u, 0x01u, 0x04u, 0x06u};
        static const uint8_t PROF_422_10B_L41[6] = {0x7Au, 0x29u, 0x02u, 0x01u, 0x04u, 0x06u};
        const uint8_t *p422_stk = h->is_l42 ? PROF_422_10B_L42 : PROF_422_10B_L41;
        if (!preflight_bytes(fd, rpa + OFF_PROF6, stk, PROF_422_10B, 6u) &&
            !preflight_bytes(fd, rpa + OFF_PROF6, PROF_HD_L51, p422_stk, 6u)) return -1;
        if (!preflight_bytes(fd, cpa, CH_STK, CH_422_10B, 6u)) return -1;
        uint32_t tv = 0, pv = 0, cv = 0, mn = 0, idr = 0;
        if (read_u32_pa(fd, rpa + OFF_TGT_V, &tv) || read_u32_pa(fd, rpa + OFF_PEAK_V, &pv) ||
            read_u32_pa(fd, rpa + OFF_CPB_V, &cv) || read_u32_pa(fd, rpa + OFF_MN, &mn) ||
            read_u32_pa(fd, rpa + OFF_IDR_SL, &idr)) return -1;
        int ok_b = (tv == W50_TGT_V && pv == W50_PEAK_V && cv == W50_CPB_V) ||
                   (tv == W100_TGT_V && pv == W100_PEAK_V && cv == W100_CPB_V);
        int ok_g = 0;
        uint32_t idr_sl8 = (h->idr_stock & 0x00FFFFFFu) | 0x08000000u;
        for (uint8_t g = 0; g < 3u; g++) {
            if (mn == gop_mn(h->mn_stock, h->n_short, g, 0) &&
                (idr == gop_idr(h->idr_stock, h->n_short, g) || idr == gop_idr(idr_sl8, h->n_short, g))) ok_g = 1;
        }
        if (!ok_b || !ok_g) return -1;
    }
#if defined(CINE_UNIVERSAL)
    uint32_t hd_n = 0u, hd_ind = 0u;
    const hd1080_site_t *hd_sites = cine_hd_sites(&hd_n, &hd_ind);
    if (hd_sites && !preflight_bytes(fd, hd_sites[hd_ind].pa, hd_sites[hd_ind].stock,
                                     hd_sites[hd_ind].patched, hd_sites[hd_ind].len)) return -1;
#elif !defined(CINE_NO_HD1080)
    if (!preflight_bytes(fd, HD1080_SITES[HD_SITE_IND].pa, HD1080_SITES[HD_SITE_IND].stock,
                         HD1080_SITES[HD_SITE_IND].patched, HD1080_SITES[HD_SITE_IND].len)) return -1;
#endif
    return 0;
}

static int apply_video(long fd, int on, uint8_t mode, uint8_t tier, uint8_t gop) {
#if defined(CINE_UNIVERSAL)
    uint32_t f = cine_tgt()->flags;
    int want_hd_10b = 0, want_6k1080 = 0, k4_all_i = 0, k4_no_b = 0;
    uint8_t use_tier = 0u, use_gop = on ? (gop < 3u ? gop : 0u) : 2u;
    const uint8_t *prof_4k = PROF_4K_STK;
    const uint8_t *ch_4k   = CH_STK;
    if (f & CINE_FLAG_7M3) {
        want_hd_10b = (on && mode < 4u);
        want_6k1080 = (on && mode == 3u);
        use_tier = on ? (tier < 4u ? tier : 0u) : 0u;
        prof_4k = want_hd_10b ? PROF_422_10B : PROF_4K_STK;
        ch_4k   = want_hd_10b ? CH_422_10B : CH_STK;
    } else if (f & CINE_FLAG_NO_HD1080) {
        want_hd_10b = (on && mode < 3u);
        k4_all_i = (on && mode == 1u);
        k4_no_b = (on && (mode == 0u || mode == 2u));
        use_tier = !on ? 0u
                 : (mode == 1u) ? (tier > 2u ? 2u : tier)
                 : (mode == 2u) ? 0u
                 : (tier < 4u ? tier : 0u);
        prof_4k = (!on || mode >= 4u) ? PROF_4K_STK
                : (mode == 0u)        ? PROF_4K_10B_420
                : (mode == 1u)        ? PROF_4K_10B_422_I
                : (mode == 2u)        ? PROF_4K_8B_422 : PROF_4K_STK;
        ch_4k   = (!on || mode >= 4u) ? CH_STK
                : (mode == 0u)        ? CH_4K_10B_420
                : (mode == 1u)        ? CH_4K_10B_422_I
                : (mode == 2u)        ? CH_4K_8B_422 : CH_STK;
    } else {
        want_hd_10b = (on && mode < 4u);
        want_6k1080 = (on && mode == 3u);
        k4_all_i = (on && mode == 1u);
        k4_no_b = (on && (mode == 0u || mode == 2u));
        use_tier = !on ? 0u
                 : (mode == 1u) ? (tier > 2u ? 2u : tier)
                 : (mode == 2u) ? 0u
                 : (tier < 4u ? tier : 0u);
        prof_4k = (!on || mode >= 4u) ? PROF_4K_STK
                : (mode == 0u)        ? PROF_4K_10B_420
                : (mode == 1u)        ? PROF_4K_10B_422_I
                : (mode == 2u)        ? PROF_4K_8B_422 : PROF_422_10B;
        ch_4k   = (!on || mode >= 4u) ? CH_STK
                : (mode == 0u)        ? CH_4K_10B_420
                : (mode == 1u)        ? CH_4K_10B_422_I
                : (mode == 2u)        ? CH_4K_8B_422 : CH_422_10B;
    }
    uint32_t hd_n = 0u, hd_ind = 0u;
    const hd1080_site_t *hd_sites = cine_hd_sites(&hd_n, &hd_ind);
    if (hd_sites) {
        int is_6k1080_active = !preflight_bytes(fd, hd_sites[hd_ind].pa, hd_sites[hd_ind].stock,
                                                hd_sites[hd_ind].stock, hd_sites[hd_ind].len);
        if (want_6k1080 || is_6k1080_active) {
            for (uint32_t i = 0; i < hd_n; i++) {
                if (!preflight_bytes(fd, hd_sites[i].pa, hd_sites[i].stock,
                                     hd_sites[i].patched, hd_sites[i].len)) return -1;
            }
            for (uint32_t i = 0; i < hd_n; i++) {
                const uint8_t *want = want_6k1080 ? hd_sites[i].patched : hd_sites[i].stock;
                if (write_bytes_pa(fd, hd_sites[i].pa, want, hd_sites[i].len) < 0) return -1;
            }
        }
    }
#else
#if defined(TARGET_ILCE7M3)
    int want_hd_10b = (on && mode < 2u);
    int want_6k1080 = (on && mode == 1u);
    int k4_all_i = 0;
    int k4_no_b = 0;
    uint8_t use_tier = on ? (tier < 4u ? tier : 0u) : 0u;
    uint8_t use_gop = on ? (gop < 3u ? gop : 0u) : 2u;
    const uint8_t *prof_4k = want_hd_10b ? PROF_422_10B : PROF_4K_STK;
    const uint8_t *ch_4k   = want_hd_10b ? CH_422_10B : CH_STK;
#elif defined(CINE_NO_HD1080)
    int want_hd_10b = (on && mode < 3u);
    int k4_all_i = (on && mode == 1u);
    int k4_no_b = (on && (mode == 0u || mode == 2u));
    uint8_t use_tier = !on ? 0u
                     : (mode == 1u) ? (tier > 2u ? 2u : tier)
                     : (mode == 2u) ? 0u
                     : (tier < 4u ? tier : 0u);
    uint8_t use_gop = on ? (gop < 3u ? gop : 0u) : 2u;
    const uint8_t *prof_4k = (!on || mode >= 3u) ? PROF_4K_STK
                           : (mode == 0u)        ? PROF_4K_10B_420
                           : (mode == 1u)        ? PROF_4K_10B_422_I
                                                 : PROF_4K_8B_422;
    const uint8_t *ch_4k   = (!on || mode >= 3u) ? CH_STK
                           : (mode == 0u)        ? CH_4K_10B_420
                           : (mode == 1u)        ? CH_4K_10B_422_I
                                                 : CH_4K_8B_422;
#else
    int want_hd_10b = (on && mode < 4u);
    int want_6k1080 = (on && mode == 3u);
    int k4_all_i = (on && mode == 1u);
    int k4_no_b = (on && (mode == 0u || mode == 2u));
    uint8_t use_tier = !on ? 0u
                     : (mode == 1u) ? (tier > 2u ? 2u : tier)
                     : (mode == 2u) ? 0u
                     : (tier < 4u ? tier : 0u);
    uint8_t use_gop = on ? (gop < 3u ? gop : 0u) : 2u;
    const uint8_t *prof_4k = (!on || mode >= 4u) ? PROF_4K_STK
                           : (mode == 0u)        ? PROF_4K_10B_420
                           : (mode == 1u)        ? PROF_4K_10B_422_I
                           : (mode == 2u)        ? PROF_4K_8B_422
                                                 : PROF_422_10B;
    const uint8_t *ch_4k   = (!on || mode >= 4u) ? CH_STK
                           : (mode == 0u)        ? CH_4K_10B_420
                           : (mode == 1u)        ? CH_4K_10B_422_I
                           : (mode == 2u)        ? CH_4K_8B_422
                                                 : CH_422_10B;
#endif

#if !defined(CINE_NO_HD1080)
    int is_6k1080_active = !preflight_bytes(fd, HD1080_SITES[HD_SITE_IND].pa, HD1080_SITES[HD_SITE_IND].stock,
                                            HD1080_SITES[HD_SITE_IND].stock, HD1080_SITES[HD_SITE_IND].len);
    if (want_6k1080 || is_6k1080_active) {
        for (uint32_t i = 0; i < HD_SITE_N; i++) {
            if (!preflight_bytes(fd, HD1080_SITES[i].pa, HD1080_SITES[i].stock,
                                 HD1080_SITES[i].patched, HD1080_SITES[i].len)) return -1;
        }
        for (uint32_t i = 0; i < HD_SITE_N; i++) {
            const uint8_t *want = want_6k1080 ? HD1080_SITES[i].patched : HD1080_SITES[i].stock;
            if (write_bytes_pa(fd, HD1080_SITES[i].pa, want, HD1080_SITES[i].len) < 0) return -1;
        }
    }
#endif
#endif

    /* 2. 4K rows 0..5 */
    for (uint32_t r = 0; r < 6u; r++) {
        uint32_t rpa = CINE_ROW_BASE_PA + r * CINE_ROW_STRIDE;
        uint32_t cpa = CINE_CH_4K_BASE_PA + r * CINE_CH_STRIDE;
        uint32_t mn = k4_all_i ? 0x00010001u : gop_mn(K4_ALL_MN_STK[r], 6u, use_gop, k4_no_b);
        uint32_t idr = k4_all_i ? ((K4_ALL_IDR_STK[r] & 0xFFFF0000u) | 1u) : gop_idr(K4_ALL_IDR_STK[r], 6u, use_gop);
        if (write_bytes_pa(fd, rpa + OFF_PROF6, prof_4k, 6u) < 0) return -1;
        if (write_bytes_pa(fd, cpa, ch_4k, 6u) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_MN, mn) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_IDR_SL, idr) < 0) return -1;
    }
    for (uint32_t k = 0; k < 3u; k++) {
        uint32_t rpa = CINE_ROW_BASE_PA + K4_ROWS[k] * CINE_ROW_STRIDE;
        if (write_u32_pa(fd, rpa + OFF_TGT_V, K4_TIERS[use_tier][0]) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_PEAK_V, K4_TIERS[use_tier][1]) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_CPB_V, K4_TIERS[use_tier][2]) < 0) return -1;
    }

    /* 3. HD rows 10..14 */
    for (uint32_t k = 0; k < 5u; k++) {
        const hd_row_t *h = &HD_ROWS[k];
        uint32_t rpa = CINE_ROW_BASE_PA + h->row * CINE_ROW_STRIDE;
        uint32_t cpa = CINE_CH_HD_BASE_PA + k * CINE_CH_STRIDE;
        const uint8_t *stk = h->is_l42 ? PROF_HD_L42 : PROF_HD_L41;
        if (write_bytes_pa(fd, rpa + OFF_PROF6, want_hd_10b ? PROF_422_10B : stk, 6u) < 0) return -1;
        if (write_bytes_pa(fd, cpa, want_hd_10b ? CH_422_10B : CH_STK, 6u) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_TGT_V, want_hd_10b ? W100_TGT_V : W50_TGT_V) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_PEAK_S, want_hd_10b ? W100_PEAK_S : W50_PEAK_S) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_PEAK_V, want_hd_10b ? W100_PEAK_V : W50_PEAK_V) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_CPB_S, want_hd_10b ? W100_CPB_S : W50_CPB_S) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_CPB_V, want_hd_10b ? W100_CPB_V : W50_CPB_V) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_MN, gop_mn(h->mn_stock, h->n_short, use_gop, 0)) < 0) return -1;
        if (write_u32_pa(fd, rpa + OFF_IDR_SL, gop_idr(h->idr_stock, h->n_short, use_gop)) < 0) return -1;
    }
    return 0;
}

/* --- DCV Soft 50% (bind-mount scaled /usr/sabin/dcv_psf_table_movie*.bin) --- */

static const char *dcv_dst(int i) {
    return i == 0 ? "/usr/sabin/dcv_psf_table_movie.bin"
         : i == 1 ? "/usr/sabin/dcv_psf_table_movie_4k.bin"
                  : "/usr/sabin/dcv_psf_table_movie_bayer.bin";
}
static const char *dcv_src(int i) {
    return i == 0 ? "/tmp_bt/mods/cine422/dcv_psf_table_movie.bin"
         : i == 1 ? "/tmp_bt/mods/cine422/dcv_psf_table_movie_4k.bin"
                  : "/tmp_bt/mods/cine422/dcv_psf_table_movie_bayer.bin";
}
static uint32_t dcv_sz(int i) { return i == 2 ? 18288u : 10728u; }
static uint32_t dcv_stk_fnv(int i) { return i == 0 ? DCV_STOCK_FNV_MOV : i == 1 ? DCV_STOCK_FNV_4K : DCV_STOCK_FNV_BAY; }
static uint32_t dcv_cor_fnv(int i) { return i == 0 ? DCV_CORR_FNV_MOV : i == 1 ? DCV_CORR_FNV_4K : DCV_CORR_FNV_BAY; }

static uint32_t fnv1a(const uint8_t *p, uint32_t n) {
    uint32_t h = 0x811C9DC5u;
    for (uint32_t i = 0; i < n; i++) h = (h ^ p[i]) * 0x01000193u;
    return h;
}

static int vfs_read(const char *path, uint8_t *buf, uint32_t want) {
    long fd = sc3(5, (long)path, 0, 0);
    if (fd < 0) return -1;
    uint32_t pos = 0;
    int rc = 0;
    for (;;) {
        long r = sc3(3, fd, (long)(buf + pos), (long)(DCV_BUF_SZ - pos));
        if (r < 0) { rc = -1; break; }
        if (r == 0) break;
        pos += (uint32_t)r;
        if (pos >= DCV_BUF_SZ) { rc = -1; break; }
    }
    sc3(6, fd, 0, 0);
    return (rc == 0 && pos == want) ? 0 : -1;
}

static int vfs_write(const char *path, const uint8_t *buf, uint32_t len) {
    long fd = sc3(5, (long)path, 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
    if (fd < 0) return -1;
    uint32_t pos = 0;
    int rc = 0;
    while (pos < len) {
        long w = sc3(4, fd, (long)(buf + pos), (long)(len - pos));
        if (w <= 0) { rc = -1; break; }
        pos += (uint32_t)w;
    }
    sc3(6, fd, 0, 0);
    return rc;
}

static int32_t rnd_half(int32_t v) {
    uint32_t a = (uint32_t)(v < 0 ? -v : v) * 2u + 2u;
    int32_t q = (int32_t)(a / 4u);
    return v < 0 ? -q : q;
}
static int16_t rd16(const uint8_t *p) { return (int16_t)(uint16_t)(p[0] | (p[1] << 8)); }
static void wr16(uint8_t *p, int32_t v) { p[0] = (uint8_t)(v & 0xff); p[1] = (uint8_t)((v >> 8) & 0xff); }

static int scale_rec(uint8_t *rec, uint32_t n, uint32_t centre) {
    int32_t sum = 0, out_sum = 0;
    for (uint32_t k = 0; k < n; k++) {
        int32_t v = rd16(rec + 2 * k), s = rnd_half(v);
        sum += v; out_sum += s;
        wr16(rec + 2 * k, s);
    }
    int32_t c = rd16(rec + 2 * centre) + rnd_half(sum) - out_sum;
    if (c < -32768 || c > 32767) return -1;
    wr16(rec + 2 * centre, c);
    return 0;
}

static int scale_dcv_table(uint8_t *buf, int i) {
    if (i < 2) {
        for (uint32_t z = 0; z < 63u; z++)
            if (scale_rec(buf + DCV_DATA_OFF + z * 168u, 84u, 40u)) return -1;
    } else {
        for (uint32_t g = 0; g < 3u; g++)
            for (uint32_t z = 0; z < 63u; z++)
                if (scale_rec(buf + DCV_DATA_OFF + g * 6048u + z * 96u, 48u, g ? 12u : 22u)) return -1;
    }
    return 0;
}

static int dcv_stat_of(long nr, long arg, uint32_t id[4]) {
    uint32_t st[26];
    if (sc3(nr, arg, (long)st, 0) < 0) return -1;
    id[0] = st[0]; id[1] = st[1]; id[2] = st[24]; id[3] = st[25];
    return 0;
}

static int dcv_own_mount(int i) {
    uint32_t a[4], b[4];
    if (dcv_stat_of(195 /* stat64 */, (long)dcv_src(i), a)) return 0;
    if (dcv_stat_of(195 /* stat64 */, (long)dcv_dst(i), b)) return 0;
    return a[0] == b[0] && a[1] == b[1] && a[2] == b[2] && a[3] == b[3];
}

static char dcv_apply_one(int i, int on, uint8_t *buf) {
    uint32_t h = 0;
    if (vfs_read(dcv_dst(i), buf, dcv_sz(i))) return 'r';
    h = fnv1a(buf, dcv_sz(i));
    if (on) {
        if (h == dcv_cor_fnv(i)) {
            if (!dcv_own_mount(i)) return 'f';
            ST->dcv_mask |= 1u << i;
            return 'a';
        }
        if (h != dcv_stk_fnv(i)) return 'x';
        if (scale_dcv_table(buf, i) || fnv1a(buf, dcv_sz(i)) != dcv_cor_fnv(i)) return 'v';
        if (vfs_write(dcv_src(i), buf, dcv_sz(i))) return 'w';
        if (sc5(21 /* mount */, (long)dcv_src(i), (long)dcv_dst(i), 0, 4096 /* MS_BIND */, 0) < 0) return 'e';
        if (vfs_read(dcv_dst(i), buf, dcv_sz(i)) || fnv1a(buf, dcv_sz(i)) != dcv_cor_fnv(i) || !dcv_own_mount(i)) {
            sc3(52 /* umount2 */, (long)dcv_dst(i), 2, 0);
            return 'v';
        }
        ST->dcv_mask |= 1u << i;
        return 'm';
    } else {
        if (h == dcv_stk_fnv(i)) { ST->dcv_mask &= ~(1u << i); return 's'; }
        if (h != dcv_cor_fnv(i)) return 'x';
        if (!dcv_own_mount(i)) return 'f';
        sc3(52 /* umount2 */, (long)dcv_dst(i), 2, 0);
        if (vfs_read(dcv_dst(i), buf, dcv_sz(i)) || fnv1a(buf, dcv_sz(i)) != dcv_stk_fnv(i)) return 'v';
        ST->dcv_mask &= ~(1u << i);
        return 'u';
    }
}

static void apply_dcv(int want_soft, char out[3]) {
    out[0] = out[1] = out[2] = 'o';
    long buf = sc6(192, 0, DCV_BUF_SZ, 3, 0x22, -1, 0);
    if (buf < 0 && buf > -4096) return;
    if (want_soft) {
        sc3(39 /* mkdir */, (long)"/tmp_bt/mods", 0755, 0);
        sc3(39 /* mkdir */, (long)"/tmp_bt/mods/cine422", 0755, 0);
    }
    for (int i = 0; i < 3; i++) out[i] = dcv_apply_one(i, want_soft, (uint8_t *)buf);
    sc3(91, buf, DCV_BUF_SZ, 0);
}

#ifndef CINE_NO_NR
/* --- Movie NR block 1 (CAMNRMOV) with CamShadow Backup-redirect guard --- */

static int nr_check_backup_match(long fd, uint32_t work_pa, uint32_t bk_pa) {
    for (uint32_t page = 0; page < 4u; page++) {
        uint32_t w_p = work_pa + page * 4096u;
        uint32_t b_p = bk_pa + page * 4096u;
        const volatile uint8_t *mw = (const volatile uint8_t *)map_page(fd, w_p & ~0xfffu, 0);
        const volatile uint8_t *mb = (const volatile uint8_t *)map_page(fd, b_p & ~0xfffu, 0);
        if (!mw || !mb) { if (mw) unmap_page(mw); if (mb) unmap_page(mb); return 0; }
        uint32_t wo = w_p & 0xfffu, bo = b_p & 0xfffu;
        uint32_t start = page * 4096u;
        uint32_t todo = NR_WORK_LEN - start;
        if (todo > 4096u) todo = 4096u;
        int eq = 1;
        for (uint32_t k = 0; k < todo; k++) {
            uint32_t w_off = wo + k, b_off = bo + k;
            if (w_off >= 4096u || b_off >= 4096u) break;
            if (mw[w_off] != mb[b_off]) { eq = 0; break; }
        }
        unmap_page(mw);
        unmap_page(mb);
        if (!eq) return 0;
    }
    return 1;
}

static char apply_nr(long fd, int want_off) {
    uint32_t work_pa = NR_WORK_VA - VA2PA;
    if (want_off) {
        if (ST->nr_active) return 'a';
        uint32_t got_va = 0, cs_ptr = 0, is_pal = 0, id_ntsc = 0, id_pal = 0;
        if (read_u32_pa(fd, NR_GOT_SLOT_PA, &got_va) || got_va != NR_WORK_VA) return 'x';
        if (read_u32_pa(fd, CS_PTR_NR_PA, &cs_ptr) || cs_ptr != NR_WORK_VA) return 'x';
        if (read_u32_pa(fd, CS_ID_NTSC_PA, &id_ntsc) || id_ntsc != CS_ID_NTSC) return 'x';
        if (read_u32_pa(fd, CS_ID_PAL_PA, &id_pal) || id_pal != CS_ID_PAL) return 'x';
        const volatile uint8_t *mp = (const volatile uint8_t *)map_page(fd, CS_IS_PAL_PA & ~0xfffu, 0);
        if (!mp) return 'x';
        is_pal = mp[CS_IS_PAL_PA & 0xfffu];
        unmap_page(mp);
        if (is_pal > 1u) return 'x';
        uint32_t bk_pa = BK_RAM_PA + (is_pal ? BK_LIVE_PAL_OFF : BK_LIVE_NTSC_OFF);
        uint32_t live_va = bk_pa + VA2PA;
        if (!nr_check_backup_match(fd, work_pa, bk_pa)) return 'x';
        uint32_t w0 = 0, w4 = 0;
        if (read_u32_pa(fd, work_pa, &w0) || read_u32_pa(fd, work_pa + 4u, &w4)) return 'x';
        for (uint32_t b = 0; b < 4u; b++) {
            if (((w0 >> (b * 8u)) & 0xffu) > 1u) return 'x';
        }
        if (((w4 & 0xffu) > 1u) || (((w4 >> 8u) & 0xffu) > 1u)) return 'x';
        if (write_u32_pa(fd, CS_PTR_NR_PA, live_va) < 0) return 'e';
        if (write_u32_pa(fd, work_pa, 0u) < 0 || write_u32_pa(fd, work_pa + 4u, w4 & 0xFFFF0000u) < 0) {
            write_u32_pa(fd, work_pa, w0);
            write_u32_pa(fd, work_pa + 4u, w4);
            write_u32_pa(fd, CS_PTR_NR_PA, NR_WORK_VA);
            return 'e';
        }
        ST->nr_saved0 = w0;
        ST->nr_saved4 = w4;
        ST->cs_live_va = live_va;
        ST->nr_active = 1u;
        return 'o';
    } else {
        if (!ST->nr_active) return 's';
        uint32_t cs_ptr = 0;
        write_u32_pa(fd, work_pa, ST->nr_saved0);
        write_u32_pa(fd, work_pa + 4u, ST->nr_saved4);
        if (!read_u32_pa(fd, CS_PTR_NR_PA, &cs_ptr) && cs_ptr == ST->cs_live_va) {
            write_u32_pa(fd, CS_PTR_NR_PA, NR_WORK_VA);
        }
        ST->nr_active = 0u;
        ST->cs_live_va = 0u;
        return 's';
    }
}

#endif /* CINE_NO_NR */

/* --- Entrypoints --- */

static void cine_run(int on, int reason) {
    lbuf_t l;
    l.n = 0;
    if (ST->magic != CINE_MAGIC) {
        ST->magic = CINE_MAGIC;
        ST->active = 0u;
        ST->apply_count = 0u;
        ST->nr_active = 0u;
        ST->cs_live_va = 0u;
        ST->dcv_mask = 0u;
    }

    uint8_t mode = ST->cfg[0] < 5u ? ST->cfg[0] : 0u;
    uint8_t tier = ST->cfg[1] < 4u ? ST->cfg[1] : 0u;
    uint8_t gop  = ST->cfg[2] < 3u ? ST->cfg[2] : 0u;
    uint8_t dcv  = ST->cfg[3] < 2u ? ST->cfg[3] : 0u;
    uint8_t nr   = ST->cfg[4] < 2u ? ST->cfg[4] : 0u;

    lb_str(&l, on ? "CINE_ON" : "CINE_OFF");
    lb_str(&l, " rsn="); lb_ch(&l, (char)('0' + (reason & 7)));
    lb_str(&l, " cfg=");
    lb_ch(&l, (char)('0' + mode)); lb_ch(&l, (char)('0' + tier));
    lb_ch(&l, (char)('0' + gop));  lb_ch(&l, (char)('0' + dcv));
    lb_ch(&l, (char)('0' + nr));

    long fd = sc3(5, (long)"/dev/mem", 2 | 0x101000 /* O_RDWR|O_SYNC */, 0);
    if (fd < 0) {
        lb_str(&l, " st=open_err\n");
        lb_flush(&l);
        return;
    }
    if (!check_oril(fd)) {
        sc3(6, fd, 0, 0);
        lb_str(&l, " st=oril_err\n");
        lb_flush(&l);
        return;
    }
    if (preflight_video(fd) < 0) {
        sc3(6, fd, 0, 0);
        lb_str(&l, " st=preflight_err\n");
        lb_flush(&l);
        return;
    }
    if (apply_video(fd, on, mode, tier, gop) < 0) {
        apply_video(fd, 0, 4u, 0u, 2u);
        sc3(6, fd, 0, 0);
        lb_str(&l, " st=write_err_rb\n");
        lb_flush(&l);
        return;
    }

#if defined(CINE_UNIVERSAL)
    char nr_c = (cine_tgt()->flags & CINE_FLAG_NO_NR) ? '-' : apply_nr(fd, on && nr == 0u);
#elif defined(CINE_NO_NR)
    char nr_c = '-';
    (void)nr;
#else
    char nr_c = apply_nr(fd, on && nr == 0u);
#endif
    sc3(6, fd, 0, 0);

    char dcv_c[3];
    apply_dcv(on && dcv == 0u, dcv_c);

    ST->active = on ? 1u : 0u;
    ST->apply_count++;

    lb_str(&l, " st=ok dcv=");
    lb_ch(&l, dcv_c[0]); lb_ch(&l, dcv_c[1]); lb_ch(&l, dcv_c[2]);
    lb_str(&l, " nr="); lb_ch(&l, nr_c);
    lb_str(&l, " cnt="); lb_hex(&l, ST->apply_count);
    lb_ch(&l, '\n');
    lb_flush(&l);
}

__attribute__((visibility("default"))) void cine_on(int reason) {
    cine_run(1, reason);
}

__attribute__((visibility("default"))) void cine_off(int reason) {
    cine_run(0, reason);
}

__attribute__((visibility("default"))) void cine_cfg(int reason) {
    if (ST->magic == CINE_MAGIC && ST->active) cine_run(1, reason);
}
