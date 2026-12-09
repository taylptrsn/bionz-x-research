/* Layout of the Live Picker payload (SMOD v2 "FilmSimulations.mod").
 *
 * `film_sim_live_template.c` keeps one `struct live_payload` in `.rodata.live_payload`; the host
 * packer (`apps/isp-studio/crates/bionz-preset/src/smod_v2.rs`, `emit_live_smod_v2`) writes the body's
 * physical addresses, the look names, the stock tables and up to LIVE_MAX_LOOKS preset tables into it.
 * Slot 0 is always "Stock (Off)"; slots 1..n are the looks in library order.
 *
 * Keep the arrays fixed-size and naturally aligned. The offsets are read back from the compiled
 * object through an ARM `offsetof` probe, so nothing here is duplicated by hand.
 */
#ifndef FILM_SIM_LIVE_PAYLOAD_H
#define FILM_SIM_LIVE_PAYLOAD_H

#include <stdint.h>

#define LIVE_PAYLOAD_MAGIC 0x4C564C31u /* "LVL1" */
/* Looks the payload can carry; slot 0 is "Stock (Off)", so the picker shows up to 21 entries.
 * Twenty looks are 40,999 payload bytes, far inside the Mod Loader v2 1 MiB mod cap
 * (`tools/native_camera/mlv2/core.c`, `MLV2_MAX_MOD`). */
#define LIVE_MAX_LOOKS 20
#define LIVE_MAX_SLOTS (LIVE_MAX_LOOKS + 1)

struct live_payload {
    uint32_t magic;
    uint32_t ec_gamma_pa;
    uint32_t fc_gamma_pa;
    uint32_t color_a0_pa;
    uint32_t color_a1_pa;
    uint32_t color_b2_pa;
    uint32_t cc_tuning_pa;
    uint32_t refadr0_pa;
    /* LIVE_N_PRESETS = n_looks + 1 (slot 0 is Stock). */
    uint32_t n_presets;
    uint32_t n_looks;
    char     log_path[64];
    char     names[LIVE_MAX_SLOTS][16];
    int8_t   lut_idx[LIVE_MAX_SLOTS];
    uint32_t ec_stock[96];
    uint16_t fc_stock[96];
    int16_t  a0_stock[9];
    int16_t  a1_stock[9];
    int16_t  b2_stock[9];
    uint32_t ec[LIVE_MAX_LOOKS][96];
    uint16_t fc[LIVE_MAX_LOOKS][96];
    int16_t  a0[LIVE_MAX_LOOKS][9];
    int16_t  a1[LIVE_MAX_LOOKS][9];
    int16_t  b2[LIVE_MAX_LOOKS][9];
    uint8_t  refadr[LIVE_MAX_LOOKS][1215];
    /* Target identity and OSD mapping bases (BM-1.6/7.1). The packer writes these from the
     * target profile; a payload that leaves `oril_b8`/`oril_bc` zero predates the preflight and
     * the template skips it. `osd_a_pa`/`osd_b_pa` are the framebuffer mapping bases the banner
     * searches for in /proc/self/maps (0 disables that banner). */
    uint32_t oril_b8;
    uint32_t oril_bc;
    uint32_t osd_a_pa;
    uint32_t osd_b_pa;
    /* Optional LVT1 multi-target / multi-sensor-bank descriptor (appended at tail so all LVL1
     * offsets stay identical). When tgt_magic == LIVE_TARGETS_MAGIC and n_targets > 0, the
     * template uses targets[target_idx] (selected via SMOD v2 TGT1 in __smod_bss) and bank_off[]. */
    uint32_t tgt_magic;
    uint32_t n_targets;
    uint32_t n_banks;
    uint32_t bank_off[4];
    struct live_target_desc {
        uint32_t oril_b8;
        uint32_t oril_bc;
        uint32_t ec_gamma_pa;
        uint32_t fc_gamma_pa;
        uint32_t color_a0_pa;
        uint32_t color_a1_pa;
        uint32_t color_b2_pa;
        uint32_t cc_tuning_pa;
        uint32_t refadr0_pa;
        uint32_t osd_a_pa;
        uint32_t osd_b_pa;
        uint32_t bank_idx;
    } targets[16];
    uint32_t bss_rel_off;
    uint8_t  film_post_cfg[LIVE_MAX_SLOTS][4];
    uint8_t  categories[LIVE_MAX_SLOTS];
    /* Optional LVM2 Movie PP8 (S-Log3) extension (appended at tail so LVL1/LVT1 offsets stay
     * identical). When movie_magic == LIVE_MOVIE_MAGIC, movie_targets[target_idx] carries the
     * body's Picture Profile + Movie Record-31 + COLOR_B8 + cc_out double-buffer PAs, and the
     * arrays below carry the calibrated S-Log3 tables for slots 1..n_looks. */
    uint32_t movie_magic;
    struct live_movie_target_desc {
        uint32_t record31_ec_pa;
        uint32_t color_b8_pa;
        uint32_t movie_cc_pa;
        uint32_t pp_mode_pa;
        uint32_t pp_color_mode_pa;
        uint32_t pp_gamma_type_pa;
        uint32_t cc_out0_idx_pa;
        uint32_t cc_out0_copy2_pa;
        uint32_t cc_out1_idx_pa;
        uint32_t cc_out1_copy2_pa;
        uint32_t cc_buf_idx_pa;
    } movie_targets[16];
    uint32_t slog3_ec_stock[96];
    int16_t  b8_stock[9];
    uint16_t _mv_pad0;
    uint32_t slog3_ec[LIVE_MAX_LOOKS][96];
    int16_t  b8[LIVE_MAX_LOOKS][9];
    uint8_t  slog3_refadr[LIVE_MAX_LOOKS][1215];
    uint8_t  slog3_lut_enabled[LIVE_MAX_LOOKS];
    /* Opt-in 16-bit EC table stride (e.g. ILCE-7M3 FW 4.04 where EC_REC28_V1 and
     * RECORD31_EC_SLOG3 are u16[96] = 192 B). 0 = u32[96] (384 B, default). */
    uint8_t  ec_is_u16;
    uint8_t  tgt_ec_is_u16[16];
    uint8_t  _lcc_pad[3];
    /* Optional LCC1 4-stage LIRO CC hook extension (appended at tail; 0 = disabled). */
    uint32_t liro_cc_magic;
    struct live_liro_cc_target_desc {
        uint32_t shm_pa;
        uint32_t code_pa;
        uint32_t vtable_a_pa;
        uint32_t vtable_b_pa;
        uint32_t ec_dir_va;
        uint32_t orig_cap0;
        uint32_t orig_live0;
        uint32_t orig_ec0;
    } liro_cc_targets[16];
    int16_t  liro_coef8[LIVE_MAX_LOOKS][8];
};

#define LIVE_TARGETS_MAGIC 0x4C565431u /* "LVT1" */
#define LIVE_MOVIE_MAGIC   0x4C564D32u /* "LVM2" */
#define LIVE_LIRO_CC_MAGIC 0x4C434331u /* "LCC1" */
#define LIVE_MAX_TARGETS   16u
#define LIVE_MAX_BANKS     4u

struct live_sensor_bank {
    uint32_t ec_stock[96];
    uint16_t fc_stock[96];
    int16_t  a0_stock[9];
    int16_t  a1_stock[9];
    int16_t  b2_stock[9];
    uint32_t ec[LIVE_MAX_LOOKS][96];
    uint16_t fc[LIVE_MAX_LOOKS][96];
    int16_t  a0[LIVE_MAX_LOOKS][9];
    int16_t  a1[LIVE_MAX_LOOKS][9];
    int16_t  b2[LIVE_MAX_LOOKS][9];
    uint8_t  refadr[LIVE_MAX_LOOKS][1215];
};

#endif /* FILM_SIM_LIVE_PAYLOAD_H */
