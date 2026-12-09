/*
 * ZV-E10 净室自研色彩管道 LIRO ARMv7-A Thumb-2 Hook。
 *
 * 设计约束：
 *  1. 严格 freestanding（零 libc / libm 符号依赖，禁止 memset/memcpy 外部调用）。
 *  2. 运行于 av-cam 进程内 RTOS 任务上下文，严禁系统调用/堆分配/锁等待。
 *  3. 通过 0x64720000 的无锁 Ping-Pong SHM 获取当前参数槽。
 */

#include <stdint.h>
#include "zvp_color_shm.h"

typedef void (*zvp_cc_slot_fn_t)(void *param1, void *param2);

static inline void zvp_dmb(void)
{
    __asm__ volatile("dmb" ::: "memory");
}

static inline zvp_color_shm_t *zvp_shm_ptr(void)
{
    return (zvp_color_shm_t *)(uintptr_t)ZVP_COLOR_SHM_VMA;
}

static inline int16_t zvp_clamp_i16(int32_t v)
{
    if (v > 32767) {
        return 32767;
    }
    if (v < -32768) {
        return -32768;
    }
    return (int16_t)v;
}

static inline int16_t zvp_clamp_range(int32_t v, int32_t lo, int32_t hi)
{
    if (v < lo) {
        return (int16_t)lo;
    }
    if (v > hi) {
        return (int16_t)hi;
    }
    return (int16_t)v;
}

/* 与 ARM Thumb-2 asr #8 等价的向负无穷取整有符号右移（规避 C 实现差异） */
static inline int32_t zvp_asr8(int32_t v)
{
    return (v >= 0) ? (v >> 8) : -(((-v) + 255) >> 8);
}

/*
 * 同步 EC_Gamma 72 项指针目录 (0x645F5C28)：
 *  - GAMMA96 激活时，将所有非空原厂槽位无锁切换到 active bank 的 sub0/sub1 记录；
 *  - BYPASS 或 GAMMA96 关闭时，原子恢复原厂 72 项指针。
 */
void zvp_color_sync_ec_dir(void)
{
    zvp_color_shm_t *shm = zvp_shm_ptr();
    volatile uint32_t *ec_dir = (volatile uint32_t *)(uintptr_t)ZVP_COLOR_EC_DIR_VA;
    uint32_t active;
    const zvp_color_bank_t *bank;
    uint32_t want;
    uint32_t i;

    if (shm->magic != ZVP_COLOR_MAGIC) {
        return;
    }

    active = shm->active_bank & 1U;
    bank = &shm->banks[active];

    if (shm->mode == ZVP_COLOR_MODE_ACTIVE && (bank->ch_mask & ZVP_COLOR_CH_GAMMA96) != 0U) {
        want = active + 1U;
    } else {
        want = 0U;
    }

    if (shm->ec_dir_redirected == want) {
        return;
    }

    zvp_dmb();
    if (want == 0U) {
        for (i = 0U; i < ZVP_COLOR_EC_DIR_CNT; ++i) {
            ec_dir[i] = shm->orig_ec_dir[i];
        }
    } else {
        uint32_t rec0 = (uint32_t)(uintptr_t)&bank->ec_rec_sub0;
        uint32_t rec1 = (uint32_t)(uintptr_t)&bank->ec_rec_sub1;
        for (i = 0U; i < ZVP_COLOR_EC_DIR_CNT; ++i) {
            if (shm->orig_ec_dir[i] != 0U) {
                ec_dir[i] = ((i & 1U) != 0U) ? rec1 : rec0;
            }
        }
    }
    zvp_dmb();

    shm->ec_dir_redirected = want;
    shm->ec_sync_count += 1U;
}

static void zvp_sync_aux_matrix(void *param2, const int16_t *mat)
{
    uint32_t i;

    if (param2 == (void *)0) {
        return;
    }

    {
        void *p58 = *(void **)((uint8_t *)param2 + 0x58U);
        if (p58 != (void *)0) {
            uint8_t *aux = *(uint8_t **)p58;
            if (aux != (uint8_t *)0) {
                volatile int16_t *dst_aux = (volatile int16_t *)(aux + 0xAEU);
                for (i = 0U; i < 9U; ++i) {
                    dst_aux[i] = mat[i];
                }
            }
        }
    }
}

static uint32_t zvp_mat_eq9(const int16_t *a, const volatile int16_t *b)
{
    uint32_t i;
    for (i = 0U; i < 9U; ++i) {
        if (a[i] != b[i]) {
            return 0U;
        }
    }
    return 1U;
}

static zvp_color_mat_cache_t *zvp_find_mat_cache(zvp_color_shm_t *shm,
                                                   uint32_t coord_va,
                                                   uint32_t create)
{
    uint32_t i;
    zvp_color_mat_cache_t *empty_slot = (zvp_color_mat_cache_t *)0;

    for (i = 0U; i < ZVP_COLOR_MAT_CACHE_CNT; ++i) {
        zvp_color_mat_cache_t *c = &shm->mat_cache[i];
        if (c->valid != 0U) {
            if (c->coord_va == coord_va) {
                return c;
            }
        } else if (empty_slot == (zvp_color_mat_cache_t *)0) {
            empty_slot = c;
        }
    }

    if (create == 0U) {
        return (zvp_color_mat_cache_t *)0;
    }
    if (empty_slot != (zvp_color_mat_cache_t *)0) {
        return empty_slot;
    }
    return &shm->mat_cache[(coord_va >> 4) & (ZVP_COLOR_MAT_CACHE_CNT - 1U)];
}

typedef struct zvp_pre_state {
    uint8_t valid;
    uint8_t pre_lut_en;
    uint8_t mat_restored;
    uint8_t is_new_coord;
    uint32_t pre_lut_ptr;
    uint32_t coord_va;
    int16_t pre_mat[9];
} zvp_pre_state_t;

enum {
    ZVP_DIAG_EV_INIT      = (1U << 0),
    ZVP_DIAG_EV_CAP       = (1U << 1),
    ZVP_DIAG_EV_GEN_CHG   = (1U << 2),
    ZVP_DIAG_EV_SLOT_CHG  = (1U << 3),
    ZVP_DIAG_EV_NEW_COORD = (1U << 4),
    ZVP_DIAG_EV_PTR_ZERO  = (1U << 5),
    ZVP_DIAG_EV_EN_DROP   = (1U << 6)
};

static void zvp_cc_pre(void *param2, zvp_pre_state_t *pre)
{
    zvp_color_shm_t *shm = zvp_shm_ptr();
    uint8_t *coord_out;
    uint32_t coord_va;
    zvp_color_mat_cache_t *cache;
    volatile int16_t *dst_cc;
    uint32_t i;

    pre->valid = 0U;
    pre->pre_lut_en = 0U;
    pre->mat_restored = 0U;
    pre->is_new_coord = 0U;
    pre->pre_lut_ptr = 0U;
    pre->coord_va = 0U;

    if (shm->magic != ZVP_COLOR_MAGIC || param2 == (void *)0) {
        return;
    }

    coord_out = *(uint8_t **)((uint8_t *)param2 + 0x64U);
    if (coord_out == (uint8_t *)0) {
        return;
    }

    coord_va = (uint32_t)(uintptr_t)coord_out;
    pre->valid = 1U;
    pre->coord_va = coord_va;
    pre->pre_lut_en = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_ENABLE);
    pre->pre_lut_ptr = *(const volatile uint32_t *)(coord_out + ZVP_CC_OFF_LUT_PTR);

    dst_cc = (volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3);
    cache = zvp_find_mat_cache(shm, coord_va, 0U);
    if (cache == (zvp_color_mat_cache_t *)0) {
        pre->is_new_coord = 1U;
    } else if (cache->valid >= 2U && zvp_mat_eq9(cache->post_mat, dst_cc) != 0U) {
        /* 还原原厂矩阵，避免 orig_fn 条件跳过写盘时在下一次 zvp_cc_post 发生 M^N 连乘 */
        for (i = 0U; i < 9U; ++i) {
            dst_cc[i] = cache->stock_mat[i];
        }
        zvp_sync_aux_matrix(param2, cache->stock_mat);
        zvp_dmb();
        pre->mat_restored = 1U;
        if (shm->mode != ZVP_COLOR_MODE_ACTIVE) {
            cache->valid = 1U;
        }
    }

    for (i = 0U; i < 9U; ++i) {
        pre->pre_mat[i] = dst_cc[i];
    }
}

static void zvp_apply_matrix(uint8_t *coord_out, void *param2,
                             const zvp_color_bank_t *bank, uint32_t is_capture,
                             int16_t out_mat[9])
{
    const int16_t *src = is_capture ? bank->photo_mat3x3 : bank->live_mat3x3;
    volatile int16_t *dst_cc = (volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3);
    int16_t final_mat[9];
    uint32_t i;

    if ((bank->flags & ZVP_COLOR_FLAG_MATRIX_MUL) != 0U) {
        int16_t stock_mat[9];
        uint32_t r, c, k;
        for (i = 0U; i < 9U; ++i) {
            stock_mat[i] = dst_cc[i];
        }
        /* Q10 矩阵乘：C = src * stock_mat */
        for (r = 0U; r < 3U; ++r) {
            for (c = 0U; c < 3U; ++c) {
                int32_t sum = 0;
                for (k = 0U; k < 3U; ++k) {
                    sum += (int32_t)src[r * 3U + k] * (int32_t)stock_mat[k * 3U + c];
                }
                final_mat[r * 3U + c] = zvp_clamp_i16((sum + 512) >> 10);
            }
        }
    } else {
        for (i = 0U; i < 9U; ++i) {
            final_mat[i] = src[i];
        }
    }

    for (i = 0U; i < 9U; ++i) {
        dst_cc[i] = final_mat[i];
        if (out_mat != (int16_t *)0) {
            out_mat[i] = final_mat[i];
        }
    }

    /* 同步镜像到 aux + 0xAE（参见 CC_3x3Matrix 0x63B01E48..0x63B01E76） */
    zvp_sync_aux_matrix(param2, final_mat);
}

typedef void (*zvp_chroma_corr_fn_t)(int16_t corr[8], const void *param1);

/*
 * 24-Coef 动态色度补偿：
 *  读取 coord_out(+0x46..+0x4E) 实时色温平面插值权重与 0x63B024B5 查询的矢量偏移，
 *  按原厂 0x63B0083D 线性插值公式计算相对于 6500K 标定基准的色度增量并叠加到 src_coef。
 */
static uint32_t zvp_compute_dyn_coef8(const void *param1, const uint8_t *coord_out,
                                      const zvp_color_bank_t *bank, const int16_t src_coef[8],
                                      zvp_color_shm_t *shm, int16_t out_coef[8])
{
    const volatile uint32_t *fn_word =
        (const volatile uint32_t *)(uintptr_t)(ZVP_COLOR_CHROMA_CORR_FN_VA & ~1U);
    uint16_t r1;
    uint16_t w0;
    uint16_t w1;
    uint16_t w2;
    uint16_t blend;
    int16_t corr[8];
    uint32_t i;

    if (param1 == (const void *)0 || *fn_word != ZVP_COLOR_CHROMA_CORR_PROLOGUE) {
        for (i = 0U; i < 8U; ++i) {
            out_coef[i] = src_coef[i];
        }
        return 0U;
    }

    r1 = *(const volatile uint16_t *)(coord_out + ZVP_CC_OFF_CHROMA_R1);
    w0 = *(const volatile uint16_t *)(coord_out + ZVP_CC_OFF_CHROMA_W0);
    w1 = *(const volatile uint16_t *)(coord_out + ZVP_CC_OFF_CHROMA_W1);
    w2 = *(const volatile uint16_t *)(coord_out + ZVP_CC_OFF_CHROMA_W2);
    blend = *(const volatile uint16_t *)(coord_out + ZVP_CC_OFF_CHROMA_BLEND);

    shm->sampled_chroma_weights[0] = r1;
    shm->sampled_chroma_weights[1] = w0;
    shm->sampled_chroma_weights[2] = w1;
    shm->sampled_chroma_weights[3] = w2;
    shm->sampled_chroma_weights[4] = blend;

    if (r1 > 1024U || blend > 256U || ((uint32_t)w1 + (uint32_t)w2) > 256U) {
        for (i = 0U; i < 8U; ++i) {
            out_coef[i] = src_coef[i];
        }
        return 0U;
    }

    for (i = 0U; i < 8U; ++i) {
        corr[i] = 0;
    }

    ((zvp_chroma_corr_fn_t)(uintptr_t)ZVP_COLOR_CHROMA_CORR_FN_VA)(corr, param1);

    for (i = 0U; i < 8U; ++i) {
        int32_t d1 = (int32_t)bank->dyn_d1[i];
        int32_t d2 = (int32_t)bank->dyn_d2[i];
        int32_t a_d = zvp_asr8(d1 * (int32_t)r1);
        int32_t b_d = zvp_asr8(d1 * (int32_t)w2 + d2 * (int32_t)w1);
        int32_t interp = zvp_asr8((256 - (int32_t)blend) * a_d + (int32_t)blend * b_d);
        int32_t delta = (int32_t)corr[i] + interp - (int32_t)bank->dyn_ref_offset[i];
        int32_t sat_q10 = (int32_t)bank->dyn_sat_mul_q10;
        int16_t clamped;

        shm->sampled_chroma_corr[i] = corr[i];
        if (sat_q10 != 0 && sat_q10 != 1024) {
            delta = (delta * sat_q10 + (delta >= 0 ? 512 : -512)) / 1024;
        }
        clamped = (i < 4U)
            ? zvp_clamp_range((int32_t)src_coef[i] + delta, -256, 255)
            : zvp_clamp_range((int32_t)src_coef[i] + delta, 0, 255);
        out_coef[i] = clamped;
        shm->sampled_dyn_coef[i] = clamped;
    }
    return 1U;
}

/* ---- Stock save / restore (A7 III FS3D, 2026-12-08) ---- */
static zvp_color_stock_save_t *zvp_find_stock(zvp_color_shm_t *shm, uint32_t coord_va, uint32_t create)
{
    uint32_t i;
    zvp_color_stock_save_t *empty_slot = (zvp_color_stock_save_t *)0;

    for (i = 0U; i < ZVP_COLOR_STOCK_SAVE_CNT; ++i) {
        zvp_color_stock_save_t *s = &shm->stock_save[i];
        if (s->valid != 0U) {
            if (s->coord_va == coord_va) {
                return s;
            }
        } else if (empty_slot == (zvp_color_stock_save_t *)0) {
            empty_slot = s;
        }
    }
    if (create == 0U) {
        return (zvp_color_stock_save_t *)0;
    }
    if (empty_slot != (zvp_color_stock_save_t *)0) {
        empty_slot->valid = 0U;
        return empty_slot;
    }
    /* Full: prefer a slot that holds nothing to restore. */
    for (i = 0U; i < ZVP_COLOR_STOCK_SAVE_CNT; ++i) {
        if (shm->stock_save[i].dirty == 0U) {
            shm->stock_save[i].valid = 0U;
            return &shm->stock_save[i];
        }
    }
    return (zvp_color_stock_save_t *)0;
}

static uint32_t zvp_is_our_lut(const zvp_color_shm_t *shm, uint32_t ptr)
{
    return ptr == (uint32_t)(uintptr_t)&shm->banks[0].lut3d_hw[0] ||
           ptr == (uint32_t)(uintptr_t)&shm->banks[1].lut3d_hw[0];
}

/* ACTIVE, after orig_fn and before our writes: keep the firmware's current values as "stock".
 * A field is (re)captured when we never wrote it, or when it no longer holds what we last wrote
 * (the firmware rewrote it, e.g. after a setting change). */
static zvp_color_stock_save_t *zvp_stock_capture(zvp_color_shm_t *shm, const uint8_t *coord_out, uint32_t coord_va)
{
    const volatile int16_t *cf = (const volatile int16_t *)(coord_out + ZVP_CC_OFF_COEF8);
    const volatile int16_t *mt = (const volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3);
    uint32_t cur_ptr = *(const volatile uint32_t *)(coord_out + ZVP_CC_OFF_LUT_PTR);
    zvp_color_stock_save_t *s = zvp_find_stock(shm, coord_va, 1U);
    uint32_t i, fresh, lut_fw, coef_fw = 1U, mat_fw = 1U;

    if (s == (zvp_color_stock_save_t *)0) {
        return s;
    }
    fresh = (s->valid == 0U) ? 1U : 0U;
    lut_fw = fresh || zvp_is_our_lut(shm, cur_ptr) == 0U;
    if (!fresh && s->dirty != 0U) {
        coef_fw = 0U;
        mat_fw = 0U;
        for (i = 0U; i < 8U; ++i) {
            if (cf[i] != s->last_coef8[i]) coef_fw = 1U;
        }
        for (i = 0U; i < 9U; ++i) {
            if (mt[i] != s->last_mat[i]) mat_fw = 1U;
        }
    }
    if (lut_fw) {
        s->lut_en = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_ENABLE);
        s->lut_blend_y = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BLEND_Y);
        s->lut_blend_c = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BLEND_C);
        s->lut_mode_flag = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_MODE_FLAG);
        s->lut_bypass_hi = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BYPASS_HI);
        s->lut_ptr = cur_ptr;
    }
    if (coef_fw) {
        for (i = 0U; i < 8U; ++i) s->coef8[i] = cf[i];
    }
    if (mat_fw) {
        for (i = 0U; i < 9U; ++i) s->mat[i] = mt[i];
    }
    if (fresh) {
        s->coord_va = coord_va;
        s->dirty = 0U;
        shm->stock_captures += 1U;
    }
    s->restore_left = 0U;
    zvp_dmb();
    s->valid = 1U;
    return s;
}

/* ACTIVE, after our writes: remember what we left in the coord. */
static void zvp_stock_mark(zvp_color_stock_save_t *s, const uint8_t *coord_out)
{
    const volatile int16_t *cf = (const volatile int16_t *)(coord_out + ZVP_CC_OFF_COEF8);
    const volatile int16_t *mt = (const volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3);
    uint32_t i;

    if (s == (zvp_color_stock_save_t *)0) {
        return;
    }
    for (i = 0U; i < 8U; ++i) s->last_coef8[i] = cf[i];
    for (i = 0U; i < 9U; ++i) s->last_mat[i] = mt[i];
    s->dirty = 1U;
}

/* BYPASS: write the saved stock back into a coord we changed, for a few calls, then forget it. */
static void zvp_stock_restore(zvp_color_shm_t *shm, void *param2)
{
    uint8_t *coord_out;
    zvp_color_stock_save_t *s;
    volatile int16_t *cf;
    volatile int16_t *mt;
    uint32_t i;

    if (param2 == (void *)0) {
        return;
    }
    coord_out = *(uint8_t **)((uint8_t *)param2 + 0x64U);
    if (coord_out == (uint8_t *)0) {
        return;
    }
    s = zvp_find_stock(shm, (uint32_t)(uintptr_t)coord_out, 0U);
    if (s == (zvp_color_stock_save_t *)0 || s->dirty == 0U) {
        return;
    }
    if (s->restore_left == 0U) {
        s->restore_left = ZVP_COLOR_STOCK_RESTORE_FRAMES;
    }
    cf = (volatile int16_t *)(coord_out + ZVP_CC_OFF_COEF8);
    mt = (volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3);
    for (i = 0U; i < 8U; ++i) cf[i] = s->coef8[i];
    for (i = 0U; i < 9U; ++i) mt[i] = s->mat[i];
    zvp_sync_aux_matrix(param2, s->mat);
    *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BLEND_Y) = s->lut_blend_y;
    *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BLEND_C) = s->lut_blend_c;
    *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_MODE_FLAG) = s->lut_mode_flag;
    *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BYPASS_HI) = s->lut_bypass_hi;
    *(volatile uint32_t *)(coord_out + ZVP_CC_OFF_LUT_PTR) = s->lut_ptr;
    *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_ENABLE) = s->lut_en;
    if (s->lut_en != 0U && s->lut_ptr != 0U) {
        /* reload the stock table; never with a null/disabled table */
        *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_WRITE_FLAG) = 1U;
    }
    zvp_dmb();
    s->restore_left -= 1U;
    if (s->restore_left == 0U) {
        s->dirty = 0U;
        shm->stock_restores += 1U;
    }
}

static void zvp_cc_post(void *param1, void *param2, uint32_t is_capture, uint32_t orig_idx,
                        const zvp_pre_state_t *pre)
{
    zvp_color_shm_t *shm = zvp_shm_ptr();
    uint8_t *coord_out;
    uint32_t coord_va;
    uint32_t active;
    const zvp_color_bank_t *bank;
    uint32_t mask;
    uint32_t i;
    uint32_t ev_triggers = 0U;
    uint8_t do_write = 0U;
    uint8_t mat_skipped = 0U;
    int16_t post_mat[9];
    zvp_color_stock_save_t *stock;

    if (shm->magic != ZVP_COLOR_MAGIC) {
        return;
    }

    if (is_capture != 0U) {
        shm->cap_hits += 1U;
        shm->last_cap_slot = orig_idx;
        if (orig_idx < ZVP_COLOR_CAP_HOOK_CNT) {
            shm->cap_hook_hits[orig_idx] += 1U;
        }
    } else {
        shm->live_hits += 1U;
        shm->last_live_slot = orig_idx;
        if (orig_idx < ZVP_COLOR_LIVE_HOOK_CNT) {
            shm->live_hook_hits[orig_idx] += 1U;
        }
    }

    zvp_color_sync_ec_dir();

    if (shm->mode != ZVP_COLOR_MODE_ACTIVE) {
        shm->bypass_hits += 1U;
        zvp_stock_restore(shm, param2);
        return;
    }

    if (param2 == (void *)0) {
        shm->null_guard_hits += 1U;
        return;
    }

    coord_out = *(uint8_t **)((uint8_t *)param2 + 0x64U);
    if (coord_out == (uint8_t *)0) {
        shm->null_guard_hits += 1U;
        return;
    }

    coord_va = (uint32_t)(uintptr_t)coord_out;
    shm->last_coord_out = coord_va;

    /* 回采原厂参数快照，供诊断与后续标定读取 */
    {
        const volatile int16_t *sm = (const volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3);
        const volatile int16_t *sc = (const volatile int16_t *)(coord_out + ZVP_CC_OFF_COEF8);
        for (i = 0U; i < 9U; ++i) {
            shm->sampled_stock_mat[i] = sm[i];
            post_mat[i] = sm[i];
        }
        for (i = 0U; i < 8U; ++i) {
            shm->sampled_stock_coef[i] = sc[i];
        }
        shm->sampled_stock_lut_ptr = *(const volatile uint32_t *)(coord_out + ZVP_CC_OFF_LUT_PTR);
        shm->sampled_stock_lut_en = *(const volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_ENABLE);
    }
    stock = zvp_stock_capture(shm, coord_out, coord_va);

    if (pre != (const zvp_pre_state_t *)0 && pre->valid != 0U && pre->coord_va == coord_va) {
        if (pre->mat_restored != 0U &&
            zvp_mat_eq9(pre->pre_mat, (const volatile int16_t *)(coord_out + ZVP_CC_OFF_MAT3X3)) != 0U) {
            shm->mat_skip_rewrite_hits += 1U;
            mat_skipped = 1U;
        }
        if (pre->is_new_coord != 0U) {
            ev_triggers |= ZVP_DIAG_EV_NEW_COORD;
        }
    }

    active = shm->active_bank & 1U;
    bank = &shm->banks[active];
    zvp_dmb();
    mask = bank->ch_mask;

    {
        zvp_color_mat_cache_t *cache = zvp_find_mat_cache(shm, coord_va, 1U);
        cache->coord_va = coord_va;
        if ((mask & ZVP_COLOR_CH_MATRIX) != 0U) {
            zvp_apply_matrix(coord_out, param2, bank, is_capture, post_mat);
            if ((bank->flags & ZVP_COLOR_FLAG_MATRIX_MUL) != 0U) {
                for (i = 0U; i < 9U; ++i) {
                    cache->stock_mat[i] = shm->sampled_stock_mat[i];
                    cache->post_mat[i] = post_mat[i];
                }
                cache->valid = 2U;
            } else {
                cache->valid = 1U;
            }
            shm->matrix_writes += 1U;
        } else {
            cache->valid = 1U;
        }
    }

    if ((mask & ZVP_COLOR_CH_COEF8) != 0U) {
        const int16_t *src_coef = is_capture ? bank->photo_coef8 : bank->live_coef8;
        volatile int16_t *dst_coef = (volatile int16_t *)(coord_out + ZVP_CC_OFF_COEF8);
        int16_t final_coef[8];
        if ((bank->flags & ZVP_COLOR_FLAG_DYN_CHROMA) != 0U) {
            if (zvp_compute_dyn_coef8(param1, coord_out, bank, src_coef, shm, final_coef) != 0U) {
                shm->dyn_chroma_writes += 1U;
            } else {
                shm->dyn_chroma_fallback += 1U;
            }
        } else {
            for (i = 0U; i < 8U; ++i) {
                final_coef[i] = src_coef[i];
            }
        }
        for (i = 0U; i < 8U; ++i) {
            dst_coef[i] = final_coef[i];
        }
        shm->coef_writes += 1U;
    }

    if ((mask & ZVP_COLOR_CH_LUT3D) != 0U) {
        uint8_t by = bank->lut_blend_y != 0U ? bank->lut_blend_y : 0x20U;
        uint8_t bc = bank->lut_blend_c != 0U ? bank->lut_blend_c : 0x20U;
        uint32_t want_lut_ptr = (uint32_t)(uintptr_t)&bank->lut3d_hw[0];
        uint32_t need_rearm = 0U;

        *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_ENABLE) = 1U;
        *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BLEND_Y) = by;
        *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BLEND_C) = bc;
        *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_MODE_FLAG) = bank->lut_mode_flag;
        *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_BYPASS_HI) = 0U;
        *(volatile uint32_t *)(coord_out + ZVP_CC_OFF_LUT_PTR) = want_lut_ptr;

        if (is_capture != 0U) {
            do_write = 1U;
            shm->live_lut_refresh_left = 3U;
            ev_triggers |= ZVP_DIAG_EV_CAP;
        } else {
            if (*(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_WRITE_FLAG) != 0U) {
                do_write = 1U;
            }
            if ((bank->flags & ZVP_COLOR_FLAG_FORCE_LUT_WRITE) != 0U) {
                do_write = 1U;
            }
            if (shm->live_lut_applied_gen != bank->generation) {
                shm->live_lut_applied_gen = bank->generation;
                need_rearm = 1U;
                ev_triggers |= ZVP_DIAG_EV_GEN_CHG;
            }
            if (shm->diag_inited != 0U && shm->diag_prev_live_idx != orig_idx) {
                need_rearm = 1U;
                ev_triggers |= ZVP_DIAG_EV_SLOT_CHG;
            }
            if (shm->diag_inited != 0U && shm->diag_prev_coord_va != coord_va) {
                /* 双缓冲 A/B 切换时同样重武装写入，不单独写入 diag_events 防止刷屏 */
                need_rearm = 1U;
            }
            if (shm->sampled_stock_lut_ptr == 0U) {
                need_rearm = 1U;
                shm->lut_reset_hits += 1U;
                ev_triggers |= ZVP_DIAG_EV_PTR_ZERO;
            } else if (pre != (const zvp_pre_state_t *)0 && pre->valid != 0U &&
                       pre->coord_va == coord_va &&
                       shm->sampled_stock_lut_ptr == want_lut_ptr &&
                       pre->pre_lut_en != 0U &&
                       shm->sampled_stock_lut_en == 0U) {
                need_rearm = 1U;
                shm->lut_reset_hits += 1U;
                ev_triggers |= ZVP_DIAG_EV_EN_DROP;
            }

            if (need_rearm != 0U) {
                shm->live_lut_refresh_left = 3U;
            }
            if (shm->live_lut_refresh_left > 0U) {
                shm->live_lut_refresh_left -= 1U;
                do_write = 1U;
            }
        }

        if (do_write != 0U) {
            *(volatile uint8_t *)(coord_out + ZVP_CC_OFF_LUT_WRITE_FLAG) = 1U;
        }
        shm->lut3d_writes += 1U;
    } else if (is_capture != 0U) {
        ev_triggers |= ZVP_DIAG_EV_CAP;
    } else {
        if (shm->diag_inited != 0U && shm->diag_prev_live_idx != orig_idx) {
            ev_triggers |= ZVP_DIAG_EV_SLOT_CHG;
        }
    }

    zvp_stock_mark(stock, coord_out);

    if (is_capture == 0U) {
        if (shm->diag_inited == 0U) {
            ev_triggers |= ZVP_DIAG_EV_INIT;
            shm->diag_inited = 1U;
        }
        shm->diag_prev_live_idx = orig_idx;
        shm->diag_prev_coord_va = coord_va;
    }

    if (ev_triggers != 0U) {
        uint32_t seq = shm->diag_seq;
        zvp_color_diag_event_t *ev = &shm->diag_events[seq & (ZVP_COLOR_DIAG_EVENTS_MAX - 1U)];
        uint32_t meta = (ev_triggers & 0xFFU)
                      | ((orig_idx & 0xFFU) << 8)
                      | ((is_capture != 0U ? 1U : 0U) << 16)
                      | (((pre != (const zvp_pre_state_t *)0 && pre->pre_lut_en != 0U) ? 1U : 0U) << 17)
                      | ((shm->sampled_stock_lut_en != 0U ? 1U : 0U) << 18)
                      | ((do_write != 0U ? 1U : 0U) << 19)
                      | (((pre != (const zvp_pre_state_t *)0 && pre->mat_restored != 0U) ? 1U : 0U) << 20)
                      | ((mat_skipped != 0U ? 1U : 0U) << 21)
                      | ((active & 1U) << 22);
        ev->seq = seq;
        ev->flags = meta;
        ev->coord_va = coord_va;
        ev->stock_lut_ptr = shm->sampled_stock_lut_ptr;
        ev->stock_mat0 = shm->sampled_stock_mat[0];
        ev->post_mat0 = post_mat[0];
        ev->live_gen = bank->generation;
        shm->diag_seq = seq + 1U;
    }

    zvp_dmb();
}

static void zvp_cc_trampoline(void *param1, void *param2, uint32_t orig_idx, uint32_t is_capture)
{
    zvp_color_shm_t *shm = zvp_shm_ptr();
    uint32_t orig_addr = 0U;
    zvp_pre_state_t pre;

    zvp_cc_pre(param2, &pre);

    if (shm->magic == ZVP_COLOR_MAGIC) {
        if (is_capture != 0U && orig_idx < ZVP_COLOR_CAP_HOOK_CNT) {
            orig_addr = shm->orig_cap_fn[orig_idx];
        } else if (is_capture == 0U && orig_idx < ZVP_COLOR_LIVE_HOOK_CNT) {
            orig_addr = shm->orig_live_fn[orig_idx];
        }
    }

    if (orig_addr != 0U) {
        ((zvp_cc_slot_fn_t)(uintptr_t)orig_addr)(param1, param2);
    }

    zvp_cc_post(param1, param2, is_capture, orig_idx, &pre);
}

#define DEFINE_CAP_THUNK(idx) \
    void thunk_cap_##idx(void *param1, void *param2) { zvp_cc_trampoline(param1, param2, (idx), 1U); }

#define DEFINE_LIVE_THUNK(idx) \
    void thunk_live_##idx(void *param1, void *param2) { zvp_cc_trampoline(param1, param2, (idx), 0U); }

DEFINE_CAP_THUNK(0)
DEFINE_CAP_THUNK(1)
DEFINE_CAP_THUNK(2)
DEFINE_CAP_THUNK(3)
DEFINE_CAP_THUNK(4)
DEFINE_CAP_THUNK(5)
DEFINE_CAP_THUNK(6)

DEFINE_LIVE_THUNK(0)
DEFINE_LIVE_THUNK(1)
DEFINE_LIVE_THUNK(2)
DEFINE_LIVE_THUNK(3)
DEFINE_LIVE_THUNK(4)
DEFINE_LIVE_THUNK(5)
DEFINE_LIVE_THUNK(6)
DEFINE_LIVE_THUNK(7)
DEFINE_LIVE_THUNK(8)
DEFINE_LIVE_THUNK(9)
DEFINE_LIVE_THUNK(10)
DEFINE_LIVE_THUNK(11)
DEFINE_LIVE_THUNK(12)
DEFINE_LIVE_THUNK(13)
DEFINE_LIVE_THUNK(14)
DEFINE_LIVE_THUNK(15)
DEFINE_LIVE_THUNK(16)

__attribute__((section(".header"), used))
const zvp_color_header_t zvp_color_header = {
    .hdr_magic = ZVP_COLOR_HDR_MAGIC,
    .proto_ver = ZVP_COLOR_PROTO_VER,
    .code_vma = ZVP_COLOR_CODE_VMA,
    .shm_vma = ZVP_COLOR_SHM_VMA,
    .bin_size_placeholder = 0U,
    .sync_ec_dir_fn = (uint32_t)(uintptr_t)&zvp_color_sync_ec_dir,
    .cap_thunks = {
        (uint32_t)(uintptr_t)&thunk_cap_0,
        (uint32_t)(uintptr_t)&thunk_cap_1,
        (uint32_t)(uintptr_t)&thunk_cap_2,
        (uint32_t)(uintptr_t)&thunk_cap_3,
        (uint32_t)(uintptr_t)&thunk_cap_4,
        (uint32_t)(uintptr_t)&thunk_cap_5,
        (uint32_t)(uintptr_t)&thunk_cap_6,
    },
    .live_thunks = {
        (uint32_t)(uintptr_t)&thunk_live_0,
        (uint32_t)(uintptr_t)&thunk_live_1,
        (uint32_t)(uintptr_t)&thunk_live_2,
        (uint32_t)(uintptr_t)&thunk_live_3,
        (uint32_t)(uintptr_t)&thunk_live_4,
        (uint32_t)(uintptr_t)&thunk_live_5,
        (uint32_t)(uintptr_t)&thunk_live_6,
        (uint32_t)(uintptr_t)&thunk_live_7,
        (uint32_t)(uintptr_t)&thunk_live_8,
        (uint32_t)(uintptr_t)&thunk_live_9,
        (uint32_t)(uintptr_t)&thunk_live_10,
        (uint32_t)(uintptr_t)&thunk_live_11,
        (uint32_t)(uintptr_t)&thunk_live_12,
        (uint32_t)(uintptr_t)&thunk_live_13,
        (uint32_t)(uintptr_t)&thunk_live_14,
        (uint32_t)(uintptr_t)&thunk_live_15,
        (uint32_t)(uintptr_t)&thunk_live_16,
    },
};
