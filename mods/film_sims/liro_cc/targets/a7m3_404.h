#ifndef BIONZ_CC_TARGET_A7M3_404_H
#define BIONZ_CC_TARGET_A7M3_404_H

#include "../bionz_cc_shm.h"

/* Verified ILCE-7M3 FW 4.04 (a7m3_404) LIRO CC addresses (E0867 / zvp_color_shm.h). */
#define A7M3_404_SHM_PA             0x04860000u
#define A7M3_404_CODE_PA            0x04864000u
#define A7M3_404_CC_VTABLE_A_PA     0x04725618u
#define A7M3_404_CC_VTABLE_B_PA     0x04725638u
#define A7M3_404_EC_DIR_VA          0x647293A0u
#define A7M3_404_EC_DIR_CNT         72u

#define A7M3_404_ORIG_CAP0          0x63b0d455u
#define A7M3_404_ORIG_LIVE0         0x63d9a34fu
#define A7M3_404_ORIG_EC0           0x63e7f708u

static inline bionz_cc_desc_t a7m3_404_cc_desc(void) {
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
        .ec_dir_cnt        = A7M3_404_EC_DIR_CNT,
        .ec_dir_va         = A7M3_404_EC_DIR_VA,
    };
    return d;
}

#endif /* BIONZ_CC_TARGET_A7M3_404_H */
