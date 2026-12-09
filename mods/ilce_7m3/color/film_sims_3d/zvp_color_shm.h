#ifndef ZVP_COLOR_SHM_H
#define ZVP_COLOR_SHM_H

/*
 * Sony A7 III (ILCE-7M3 FW 4.04) 4-channel hardware color pipeline LIRO SHM & Header ABI.
 * Adapted from ZVE10-Plugin with verified A7 III 4.04 addresses and uint16_t[109] EC gamma records.
 */

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* av-cam.bin RTOS VMA -> Linux /dev/mem PA: PA = VMA - 0x60000000 */
#define ZVP_COLOR_PA_OFFSET         0x60000000U
#define ZVP_COLOR_VMA_TO_PA(vma)    ((uint32_t)(vma) - ZVP_COLOR_PA_OFFSET)

/* Verified safe A7 III 4.04 free LIRO tail RAM (runtime LIRO tail=0x6481B300, limit=0x648C5FFC) */
#define ZVP_COLOR_SHM_VMA           0x64860000U
#define ZVP_COLOR_SHM_PA            ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_SHM_VMA)
#define ZVP_COLOR_SHM_SIZE          0x00004000U  /* 16 KiB */

#define ZVP_COLOR_CODE_VMA          0x64864000U
#define ZVP_COLOR_CODE_PA           ZVP_COLOR_VMA_TO_PA(ZVP_COLOR_CODE_VMA)
#define ZVP_COLOR_CODE_SIZE         0x00004000U  /* 16 KiB */

#define ZVP_COLOR_MAGIC             0x5A50434CU  /* "ZPCL" */
#define ZVP_COLOR_HDR_MAGIC         0x5A504348U  /* "ZPCH" */
#define ZVP_COLOR_PROTO_VER         1U

#define ZVP_COLOR_CAP_HOOK_CNT      7U
/* Table B (0x64725638, 23 pipeline states, index from the selector 0x63b0df3c): 0..10 are the original
 * hooks, 11..16 cover B[0], B[12], B[13], B[14], B[15], B[20] (E0870: modes 0x400..0x402 run B[0]). */
#define ZVP_COLOR_LIVE_HOOK_CNT     17U
#define ZVP_COLOR_EC_DIR_CNT        72U
#define ZVP_COLOR_MAT_CACHE_CNT     4U
#define ZVP_COLOR_DIAG_EVENTS_MAX   64U

/* Verified A7 III 4.04 av-cam.bin VTable & EC_DIR addresses */
#define ZVP_COLOR_CC_VTABLE_A_VA    0x64725618U
#define ZVP_COLOR_CC_VTABLE_B_VA    0x64725638U
#define ZVP_COLOR_EC_DIR_VA         0x647293A0U

/* Verified A7 III 4.04 coord_out field offsets (coord_out = *(uint8_t **)((uint8_t *)param2 + 0x64)) */
#define ZVP_CC_OFF_LUT_ENABLE       0x0CU
#define ZVP_CC_OFF_LUT_BLEND_Y      0x0DU
#define ZVP_CC_OFF_LUT_BLEND_C      0x0EU
#define ZVP_CC_OFF_LUT_MODE_FLAG    0x0FU
#define ZVP_CC_OFF_LUT_BYPASS_HI    0x10U
#define ZVP_CC_OFF_LUT_PTR          0x14U
#define ZVP_CC_OFF_LUT_WRITE_FLAG   0x18U
#define ZVP_CC_OFF_COEF8            0x36U
#define ZVP_CC_OFF_CHROMA_R1        0x46U
#define ZVP_CC_OFF_CHROMA_W0        0x48U
#define ZVP_CC_OFF_CHROMA_W1        0x4AU
#define ZVP_CC_OFF_CHROMA_W2        0x4CU
#define ZVP_CC_OFF_CHROMA_BLEND     0x4EU
#define ZVP_CC_OFF_MAT3X3           0x50U

/* Verified A7 III 4.04 chroma correction vector lookup function & prologue */
#define ZVP_COLOR_CHROMA_CORR_FN_VA     0x63AEBED9U
#define ZVP_COLOR_CHROMA_CORR_PROLOGUE  0xB510680AU

enum {
    ZVP_COLOR_MODE_BYPASS = 0U,
    ZVP_COLOR_MODE_ACTIVE = 1U
};

enum {
    ZVP_COLOR_CH_MATRIX  = (1U << 0),
    ZVP_COLOR_CH_COEF8   = (1U << 1),
    ZVP_COLOR_CH_GAMMA96 = (1U << 2),
    ZVP_COLOR_CH_LUT3D   = (1U << 3),
    ZVP_COLOR_CH_YAP     = (1U << 4)
};

enum {
    ZVP_COLOR_FLAG_FORCE_LUT_WRITE = (1U << 0),
    ZVP_COLOR_FLAG_MATRIX_MUL      = (1U << 1),
    ZVP_COLOR_FLAG_DYN_CHROMA      = (1U << 2)
};

/* CRITICAL A7 III 4.04 ABI: EC_Gamma record is strictly 109 x uint16_t = 218 bytes (bit_depth = 7) */
typedef struct zvp_ec_gamma_rec {
    uint16_t y[96];
    uint16_t exps[9];
    uint16_t bit_depth;  /* 7 on A7 III 4.04 */
    uint16_t flag0;      /* 0 */
    uint16_t flag1;      /* 1 for sub0, 0 for sub1 */
    uint16_t flag2;      /* 1 */
} zvp_ec_gamma_rec_t;

typedef struct zvp_color_bank {
    uint32_t generation;
    uint32_t ch_mask;
    uint32_t flags;

    int16_t photo_mat3x3[9];
    int16_t live_mat3x3[9];
    int16_t photo_coef8[8];
    int16_t live_coef8[8];

    uint8_t lut_blend_y;    /* default 0x20 (32 = 100%) */
    uint8_t lut_blend_c;    /* default 0x20 (32 = 100%) */
    uint8_t lut_mode_flag;  /* default 1 */
    uint8_t reserved0;

    uint32_t lut3d_hw[405]; /* pre-permuted for LUT3D_PERM (byte-identical to ZV-E10) */

    zvp_ec_gamma_rec_t ec_rec_sub0;
    zvp_ec_gamma_rec_t ec_rec_sub1;

    int16_t  dyn_d1[8];
    int16_t  dyn_d2[8];
    int16_t  dyn_ref_offset[8];
    uint16_t dyn_sat_mul_q10;
    uint16_t dyn_reserved0;
    uint32_t dyn_reserved[3];
} zvp_color_bank_t;

typedef struct zvp_color_mat_cache {
    uint32_t coord_va;
    uint32_t valid;
    int16_t stock_mat[9];
    int16_t post_mat[9];
} zvp_color_mat_cache_t;

/* Stock colour saved per coord buffer before our first write, written back in BYPASS (FS3D OFF).
 * A7 III 4.04: the firmware does not rewrite these coord fields every frame, so without this the last
 * look stays after OFF (camera 2026-12-08). Appended at the END of the SHM: all older offsets unchanged. */
#define ZVP_COLOR_STOCK_SAVE_CNT       8U
#define ZVP_COLOR_STOCK_RESTORE_FRAMES 3U
typedef struct zvp_color_stock_save {
    uint32_t coord_va;
    uint8_t  valid;          /* stock fields below hold the firmware's values */
    uint8_t  dirty;          /* our look was written into this coord since */
    uint8_t  restore_left;   /* BYPASS: calls left that write the stock back */
    uint8_t  lut_en;
    uint8_t  lut_blend_y;
    uint8_t  lut_blend_c;
    uint8_t  lut_mode_flag;
    uint8_t  lut_bypass_hi;
    uint32_t lut_ptr;
    int16_t  coef8[8];
    int16_t  mat[9];
    int16_t  last_coef8[8];  /* what we last left in the coord (to tell a firmware rewrite) */
    int16_t  last_mat[9];
    uint16_t pad[2];
} zvp_color_stock_save_t;

typedef struct zvp_color_diag_event {
    uint32_t seq;
    uint32_t flags;
    uint32_t coord_va;
    uint32_t stock_lut_ptr;
    int16_t stock_mat0;
    int16_t post_mat0;
    uint32_t live_gen;
} zvp_color_diag_event_t;

typedef struct zvp_color_shm {
    volatile uint32_t magic;
    volatile uint32_t proto_ver;
    volatile uint32_t mode;
    volatile uint32_t active_bank;
    volatile uint32_t generation;

    uint32_t orig_cap_fn[ZVP_COLOR_CAP_HOOK_CNT];
    uint32_t orig_live_fn[ZVP_COLOR_LIVE_HOOK_CNT];
    uint32_t orig_ec_dir[ZVP_COLOR_EC_DIR_CNT];

    volatile uint32_t ec_dir_redirected;
    volatile uint32_t live_lut_applied_gen;
    volatile uint32_t live_lut_refresh_left;

    volatile uint32_t cap_hits;
    volatile uint32_t live_hits;
    volatile uint32_t matrix_writes;
    volatile uint32_t coef_writes;
    volatile uint32_t lut3d_writes;
    volatile uint32_t ec_sync_count;
    volatile uint32_t bypass_hits;
    volatile uint32_t null_guard_hits;
    volatile uint32_t last_cap_slot;
    volatile uint32_t last_live_slot;
    volatile uint32_t last_coord_out;

    int16_t sampled_stock_mat[9];
    int16_t sampled_stock_coef[8];
    uint16_t pad0;
    uint32_t sampled_stock_lut_ptr;
    uint8_t sampled_stock_lut_en;
    uint8_t pad1[3];

    zvp_color_bank_t banks[2];

    zvp_color_mat_cache_t mat_cache[ZVP_COLOR_MAT_CACHE_CNT];
    volatile uint32_t diag_inited;
    volatile uint32_t diag_prev_live_idx;
    volatile uint32_t diag_prev_coord_va;
    volatile uint32_t mat_skip_rewrite_hits;
    volatile uint32_t lut_reset_hits;
    volatile uint32_t live_hook_hits[ZVP_COLOR_LIVE_HOOK_CNT];
    volatile uint32_t cap_hook_hits[ZVP_COLOR_CAP_HOOK_CNT];
    volatile uint32_t diag_seq;
    zvp_color_diag_event_t diag_events[ZVP_COLOR_DIAG_EVENTS_MAX];

    volatile int16_t  sampled_chroma_corr[8];
    volatile uint16_t sampled_chroma_weights[5];
    volatile uint16_t dyn_chroma_reserved;
    volatile int16_t  sampled_dyn_coef[8];
    volatile uint32_t dyn_chroma_writes;
    volatile uint32_t dyn_chroma_fallback;

    zvp_color_stock_save_t stock_save[ZVP_COLOR_STOCK_SAVE_CNT];
    volatile uint32_t stock_captures;
    volatile uint32_t stock_restores;
} zvp_color_shm_t;

typedef struct zvp_color_header {
    uint32_t hdr_magic;
    uint32_t proto_ver;
    uint32_t code_vma;
    uint32_t shm_vma;
    uint32_t bin_size_placeholder;
    uint32_t sync_ec_dir_fn;
    uint32_t cap_thunks[ZVP_COLOR_CAP_HOOK_CNT];
    uint32_t live_thunks[ZVP_COLOR_LIVE_HOOK_CNT];
} zvp_color_header_t;

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(zvp_ec_gamma_rec_t) == 218U, "A7 III 4.04 EC record must be 218 bytes");
_Static_assert(sizeof(zvp_color_mat_cache_t) == 44U, "zvp_color_mat_cache_t must be 44 bytes");
_Static_assert(sizeof(zvp_color_diag_event_t) == 24U, "zvp_color_diag_event_t must be 24 bytes");
_Static_assert(sizeof(zvp_color_stock_save_t) == 88U, "zvp_color_stock_save_t must be 88 bytes");
_Static_assert(sizeof(zvp_color_shm_t) <= ZVP_COLOR_SHM_SIZE, "zvp_color_shm_t exceeds 16 KiB");
_Static_assert((sizeof(zvp_color_header_t) % 4U) == 0U, "zvp_color_header_t must be 4-byte aligned");
#endif

#ifdef __cplusplus
}
#endif

#endif /* ZVP_COLOR_SHM_H */
