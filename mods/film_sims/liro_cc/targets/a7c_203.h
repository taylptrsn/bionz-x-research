#ifndef BIONZ_CC_TARGET_A7C_203_H
#define BIONZ_CC_TARGET_A7C_203_H

#include "../bionz_cc_shm.h"

/* Verified ILCE-7C FW 2.03 (a7c_203) CC VTable & EC_DIR addresses
 * (resolved uniquely by tools/research/cc_vtable_scanner.py against av-cam.bin 0c77df57...).
 * SHM_PA=0x04780000 / CODE_PA=0x04784000 verified inside 0x04660000..0x048C0000 free LIRO tail RAM (liro_dump_a.bin).
 */
#define A7C_203_SHM_PA              0x04780000u
#define A7C_203_CODE_PA             0x04784000u
#define A7C_203_CC_VTABLE_A_PA      0x0461B64Cu
#define A7C_203_CC_VTABLE_B_PA      0x0461B66Cu
#define A7C_203_EC_DIR_VA           0x64620A10u
#define A7C_203_EC_DIR_CNT          72u

#define A7C_203_ORIG_CAP0           0x63B4266Du
#define A7C_203_ORIG_LIVE0          0x63E05C97u
#define A7C_203_ORIG_EC0            0x63EC2B78u

static inline bionz_cc_desc_t a7c_203_cc_desc(void) {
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
        .ec_dir_cnt        = A7C_203_EC_DIR_CNT,
        .ec_dir_va         = A7C_203_EC_DIR_VA,
    };
    return d;
}

#endif /* BIONZ_CC_TARGET_A7C_203_H */
