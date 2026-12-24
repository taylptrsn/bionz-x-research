/* Executable Thumb-2 code cave for ILCE-7C FW 2.03 av-cam.bin (VA 0x635c6600, 640 B).
 *
 * 1) Extended electronic shutter ceiling (Sites 1-5):
 *    Keeps all BK4 RAM words strictly stock (0x1C00) and gates the 5 reader/ceiling
 *    sites on live Electronic/Silent shutter state and (tv_elec_max > 0x1C00):
 *      ([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)
 *
 * 2) Variable Shutter Speed (Sites 6-16):
 *    Single-word parameter block at cave + 0x26C:
 *      +0x26C var_us_q8  (0 = disabled; non-zero = active exposure time in 1/256 us, <= 16.77 s)
 *      +0x270 var_tv_q8  (0x1000..0x1F00)
 *    Writer stores var_tv_q8, issues dsb, then stores var_us_q8.
 *    Each reader loads one aligned 32-bit word (single-copy atomic on ARMv7).
 *    Sites 6-11 cover S2 / main EC_ElecShutter_Main & Sec paths.
 *    Sites 12-16 cover Live View (EE) SVR/SHR solver, delta_Tv, and tv_to_us_32 callers.
 *    Active strictly when var_us_q8 != 0, CWB==0, and one of:
 *      - Movie / S&Q mode:           ([0x644b6290] - 1) <= 2
 *      - Active Movie REC:           [0x644b6264] == 1
 *      - Silent / Electronic Still:  [0x644b641c] == 1 || [0x644b6420] == 2
 *    Mechanical / EFCS stills remain 100% stock.
 */
    .syntax unified
    .thumb
    .arch armv7-a
    .section .text

/* Returns r2 = tv_elec_max if Electronic/Silent is active, CWB==0, and tv_elec_max > 0x1C00,
 * else r2 = 0. Preserves r0, r1, r3, r4-r12, sp, lr. */
    .balign 2
    .global is_eshutter_active
    .thumb_func
is_eshutter_active:
    push    {r3}
    ldr     r2, .L_liro_base
    ldr.w   r3, [r2, #0x7a4]
    cbnz    r3, .L_inactive
    ldr.w   r3, [r2, #0x2cc]
    cmp     r3, #1
    beq     .L_active
    ldr.w   r3, [r2, #0x2d0]
    cmp     r3, #2
    bne     .L_inactive
.L_active:
    ldr     r2, .L_tv_elec_max
    movw    r3, #0x1c00
    cmp     r2, r3
    bls     .L_inactive
    pop     {r3}
    bx      lr
.L_inactive:
    movs    r2, #0
    pop     {r3}
    bx      lr

/* Returns r2 = &.L_var_us_q8 if Variable Shutter is active, else r2 = 0.
 * [r2, #0] = var_us_q8, [r2, #4] = var_tv_q8.
 * Preserves r0, r1, r3, r4-r12, sp, lr. */
    .balign 2
    .global is_var_shutter_active
    .thumb_func
is_var_shutter_active:
    push    {r3}
    adr.w   r2, .L_var_us_q8
    ldr     r3, [r2]
    cbz     r3, .L_vsa_off
    ldr     r2, .L_liro_base
    ldr.w   r3, [r2, #0x7a4]
    cbnz    r3, .L_vsa_off
    ldr.w   r3, [r2, #0x140]
    subs    r3, r3, #1
    cmp     r3, #2
    bls     .L_vsa_on
    ldr.w   r3, [r2, #0x114]
    cmp     r3, #1
    beq     .L_vsa_on
    ldr.w   r3, [r2, #0x2cc]
    cmp     r3, #1
    beq     .L_vsa_on
    ldr.w   r3, [r2, #0x2d0]
    cmp     r3, #2
    bne     .L_vsa_off
.L_vsa_on:
    adr.w   r2, .L_var_us_q8
    pop     {r3}
    bx      lr
.L_vsa_off:
    movs    r2, #0
    pop     {r3}
    bx      lr

/* Site 1: GetTvMax (VA 0x63ba9cb8), patched with b.w stub_get_tv_max. */
    .balign 2
    .global stub_get_tv_max
    .thumb_func
stub_get_tv_max:
    cbnz    r0, .L_gtm_orig
    push    {lr}
    bl      is_eshutter_active
    pop     {lr}
    cbz     r2, .L_gtm_orig
    mov     r0, r2
    bx      lr
.L_gtm_orig:
    ldr     r3, .L_got_30079
    ldr     r3, [r3]
    cmp     r1, #2
    bne     .L_gtm_mech
    cbnz    r0, .L_gtm_mech
    ldrh.w  r0, [r3, #0x98]
    b       .L_gtm_chk
.L_gtm_mech:
    ldrh.w  r0, [r3, #0xb8]
.L_gtm_chk:
    cmp     r0, #0
    it      eq
    moveq.w r0, #0x1c00
    bx      lr

/* Site 2: BK4 0x00030085+0x16 reader (VA 0x63bb1aa8), patched with bl stub_30085. */
    .balign 2
    .global stub_30085
    .thumb_func
stub_30085:
    push    {r2, lr}
    bl      is_eshutter_active
    cbz     r2, .L_30085_done
    cmp     r3, r2
    it      lo
    movlo   r3, r2
.L_30085_done:
    pop     {r2, lr}
    strh.w  r3, [sp, #0x134]
    bx      lr

/* Site 3: BK4 0x00030079+0x000 tail (VA 0x63bdfff0), patched with b.w stub_30079_tail. */
    .balign 2
    .global stub_30079_tail
    .thumb_func
stub_30079_tail:
    push    {r2, lr}
    movw    r3, #0xffff
    cmp     r0, r3
    beq     .L_30079_go
    bl      is_eshutter_active
    cbz     r2, .L_30079_go
    cmp     r0, r2
    it      lo
    movlo   r0, r2
.L_30079_go:
    pop     {r2, lr}
    ldr     r3, .L_fn_63dff91a
    bx      r3

/* Site 4: BK4 0x0003012b+0x16 reader (VA 0x63bae258), patched with bl stub_3012b_bae. */
    .balign 2
    .global stub_3012b_bae
    .thumb_func
stub_3012b_bae:
    push    {r2, lr}
    bl      is_eshutter_active
    cbz     r2, .L_bae_done
    cmp     r1, r2
    it      lo
    movlo   r1, r2
.L_bae_done:
    pop     {r2, lr}
    strh.w  r1, [r4, #0x2e6]
    bx      lr

/* Site 5: BK4 0x0003012b+0x16 clamp (VA 0x63bb1ea0), patched with bl stub_3012b_ea0. */
    .balign 2
    .global stub_3012b_ea0
    .thumb_func
stub_3012b_ea0:
    push    {r2, lr}
    cmp     r2, #2
    bne     .L_ea0_done
    bl      is_eshutter_active
    cbz     r2, .L_ea0_done
    cmp     r2, r6
    it      hi
    movhi   r2, r6
    cmp     r0, r2
    it      lo
    movlo   r0, r2
.L_ea0_done:
    pop     {r2, lr}
    strh.w  r0, [sp, #0x12c]
    bx      lr

/* Site 6: pre_Tv_helper call in 0x63ba0340 (VA 0x63ba0448), patched with bl stub_var_tv_primary.
 * Calls stock 0x63e31df0 (preserving 5th stack arg), then writes var_tv_q8 into [r3] ([r4+0x38]). */
    .balign 2
    .global stub_var_tv_primary
    .thumb_func
stub_var_tv_primary:
    push    {r3, r4, r5, lr}
    ldr     r4, [sp, #16]
    sub     sp, #8
    str     r4, [sp]
    ldr     r4, .L_fn_63e31df0
    blx     r4
    add     sp, #8
    bl      is_var_shutter_active
    cbz     r2, .L_s6_done
    ldr     r0, [sp]
    ldr     r1, [r2, #4]
    strh    r1, [r0]
.L_s6_done:
    pop     {r3, r4, r5, pc}

/* Site 7: tv_to_us_64 call in 0x63b9f944 (VA 0x63b9f948), patched with bl stub_var_tv_to_us64.
 * Returns exact 64-bit us_q8 + (r4 >> 1) for nearest-line rounding (r4 = 1H_q8). */
    .balign 2
    .global stub_var_tv_to_us64
    .thumb_func
stub_var_tv_to_us64:
    push    {r2, r3, r4, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s7_orig
    ldr     r0, [r2, #0]
    movs    r1, #0
    lsrs    r3, r4, #1
    adds    r0, r0, r3
    adc     r1, r1, #0
    pop     {r2, r3, r4, pc}
.L_s7_orig:
    pop     {r2, r3, r4, lr}
    ldr     r3, .L_fn_63ba9034
    bx      r3

/* Site 8: tv_to_us_32 call in 0x63b9f988 (VA 0x63b9f9c0), patched with bl stub_var_tv_to_us32.
 * Returns exact 32-bit us_q8 + (r5 >> 1) for nearest-line rounding (r5 = 1H_q8). */
    .balign 2
    .global stub_var_tv_to_us32
    .thumb_func
stub_var_tv_to_us32:
    push    {r2, r3, r4, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s8_orig
    ldr     r0, [r2, #0]
    lsrs    r3, r5, #1
    adds    r0, r0, r3
    pop     {r2, r3, r4, pc}
.L_s8_orig:
    pop     {r2, r3, r4, lr}
    ldr     r3, .L_fn_63ba8fe4
    bx      r3

/* Site 9: strh.w r0, [sp, #0x44] in 0x63b9f9f0 (VA 0x63b9fab8), patched with bl stub_var_tv_secondary. */
    .balign 2
    .global stub_var_tv_secondary
    .thumb_func
stub_var_tv_secondary:
    push    {r2, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s9_done
    ldr     r0, [r2, #4]
.L_s9_done:
    pop     {r2, lr}
    strh.w  r0, [sp, #0x44]
    bx      lr

/* Site 10: bl 0x63e26bae inside fast_Tv_delta (VA 0x63e26bc8), patched with bl stub_var_fast_delta.
 * Returns 0 when Variable Shutter is active so DGain does not fight fractional exposure. */
    .balign 2
    .global stub_var_fast_delta
    .thumb_func
stub_var_fast_delta:
    push    {r2, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s10_orig
    movs    r0, #0
    pop     {r2, pc}
.L_s10_orig:
    pop     {r2, lr}
    ldr     r3, .L_fn_63e26bae
    bx      r3

/* Site 11: entry of fast_Tv_delta2 (VA 0x63e26c68), patched with b.w stub_var_fast_delta2.
 * Preserves r0-r3 (all 4 args) using ip when falling through to stock body at 0x63e26c6c. */
    .balign 2
    .global stub_var_fast_delta2
    .thumb_func
stub_var_fast_delta2:
    push    {r2, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s11_orig
    movs    r0, #0
    pop     {r2, pc}
.L_s11_orig:
    pop     {r2, lr}
    push    {r3, r4, r5, r6, r7, lr}
    mov     r4, r0
    ldr     ip, .L_fn_63e26c6c
    bx      ip

/* Site 12: entry of ee_us_to_svr_shr (VA 0x63bd5b14), patched with b.w stub_var_ee_svr_shr.
 * Overrides r0 with exact slot->us_q8_lo when Variable Shutter is active in Live View. */
    .balign 2
    .global stub_var_ee_svr_shr
    .thumb_func
stub_var_ee_svr_shr:
    push    {r2, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s12_orig
    ldr     r0, [r2, #0]
.L_s12_orig:
    pop     {r2, lr}
    push.w  {r4, r5, r6, r7, r8, sb, sl, lr}
    ldr     ip, .L_fn_63bd5b18
    bx      ip

/* Site 13: entry of ee_delta_tv (VA 0x63e2c824), patched with b.w stub_var_ee_delta.
 * Returns 0 when Variable Shutter is active so DGain does not fight fractional Live View exposure. */
    .balign 2
    .global stub_var_ee_delta
    .thumb_func
stub_var_ee_delta:
    push    {r2, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_s13_orig
    movs    r0, #0
    pop     {r2, pc}
.L_s13_orig:
    pop     {r2, lr}
    push.w  {r3, r4, r5, r6, r7, r8, sb, lr}
    ldr     ip, .L_fn_63e2c828
    bx      ip

/* Sites 14-16: Live View tv_to_us_32 callers (0x63bd6fa4, 0x63bd78d4, 0x63be4828),
 * patched with bl stub_var_ee_tv32. Returns exact slot->us_q8_lo when active. */
    .balign 2
    .global stub_var_ee_tv32
    .thumb_func
stub_var_ee_tv32:
    push    {r2, lr}
    bl      is_var_shutter_active
    cbz     r2, .L_eetv_orig
    ldr     r0, [r2, #0]
    pop     {r2, pc}
.L_eetv_orig:
    pop     {r2, lr}
    ldr     r3, .L_fn_63ba8fe4
    bx      r3

    .balign 4
.L_liro_base:
    .word   0x644b6150
.L_got_30079:
    .word   0x64657148
.L_fn_63dff91a:
    .word   0x63dff91b
.L_fn_63e31df0:
    .word   0x63e31df1
.L_fn_63ba9034:
    .word   0x63ba9035
.L_fn_63ba8fe4:
    .word   0x63ba8fe5
.L_fn_63e26bae:
    .word   0x63e26baf
.L_fn_63e26c6c:
    .word   0x63e26c6d
.L_fn_63bd5b18:
    .word   0x63bd5b19
.L_fn_63e2c828:
    .word   0x63e2c829

/* Single-word Variable Shutter parameter block:
 *   +0x26C var_us_q8  (0 = off, non-zero = active exposure time in 1/256 us)
 *   +0x270 var_tv_q8  (0x1000..0x1F00)
 */
    .org 0x26C
.L_var_us_q8:
    .word   0x00000000
    .org 0x270
.L_var_tv_q8:
    .word   0x00000000
.L_cave_version:
    .word   0x00000004
.L_magic:
    .word   0x32535345
.L_tv_elec_max:
    .word   0x00001d00
