#ifndef BIONZ_CC_TARGET_A6400_8257_H
#define BIONZ_CC_TARGET_A6400_8257_H

#include "../bionz_cc_shm.h"

/* Verified ILCE-6400 Ver.2.00 (a6400_8257, av-cam.bin 90d515cf...) CC VTable & EC_DIR addresses.
 * Uniquely resolved by fail-closed structural scan (1 hit each).
 * SHM_PA=0x04700000 / CODE_PA=0x04704000 verified 0xAAAAAAAA fill on live ILCE-6400 (0x046C0000..0x04780000).
 */
#define A6400_8257_SHM_PA           0x04700000u
#define A6400_8257_CODE_PA          0x04704000u
#define A6400_8257_CC_VTABLE_A_PA   0x04560A68u
#define A6400_8257_CC_VTABLE_B_PA   0x04560A88u
#define A6400_8257_EC_DIR_VA        0x64564EC8u
#define A6400_8257_EC_DIR_CNT       72u

#define A6400_8257_ORIG_CAP0        0x63ACEC0Du
#define A6400_8257_ORIG_LIVE0       0x63D8F5A3u
#define A6400_8257_ORIG_EC0         0x63E403C0u

static inline bionz_cc_desc_t a6400_8257_cc_desc(void) {
    bionz_cc_desc_t d = {
        .coord_out_ptr_off = 0x64u,
        .off_lut_en        = 0x0Cu,
        .off_lut_blend_y   = 0x0Du,
        .off_lut_blend_c   = 0x0Eu,
        .off_lut_mode_flag = 0x0Fu,
        .off_lut_bypass_hi = 0x10u,
        .off_lut_ptr       = 0x14u,
        .off_lut_write_flag= 0x18u,
        .off_coef8         = 0x36u,
        .off_mat3x3        = 0x50u,
        .ec_dir_cnt        = A6400_8257_EC_DIR_CNT,
        .ec_dir_va         = A6400_8257_EC_DIR_VA,
    };
    return d;
}

#endif /* BIONZ_CC_TARGET_A6400_8257_H */
