/* Executable Thumb-2 code cave for ILCE-7C FW 2.03 av-cam.bin (VA 0x635c6600).
 * Keeps all BK4 RAM words strictly stock (0x1C00) and gates the 5 reader/ceiling
 * sites on live Electronic/Silent shutter state:
 *   ([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)
 */
    .syntax unified
    .thumb
    .arch armv7-a
    .section .text

/* Returns r2 = tv_elec_max if Electronic/Silent is active & CWB==0, else r2 = 0.
 * Preserves r0, r1, r3, r4-r12, sp, lr. */
    .balign 2
    .global is_eshutter_active
    .thumb_func
is_eshutter_active:
    push    {r3}
    ldr     r2, .L_liro_cwb
    ldr     r3, [r2]
    cbnz    r3, .L_inactive
    ldr     r2, .L_liro_silent
    ldr     r3, [r2]
    cmp     r3, #1
    beq     .L_active
    ldr     r3, [r2, #4]
    cmp     r3, #2
    bne     .L_inactive
.L_active:
    ldr     r2, .L_tv_elec_max
    pop     {r3}
    bx      lr
.L_inactive:
    movs    r2, #0
    pop     {r3}
    bx      lr

/* Site 1: GetTvMax (VA 0x63ba9cb8, PA 0x03ba9cb8), patched with b.w stub_get_tv_max.
 * Input: r0 = custom_wb_setting_display, r1 = [r4 + #0x46c]. Output: r0 = TvMax. */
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

/* Site 2: BK4 0x00030085+0x16 reader (VA 0x63bb1aa8), patched with bl stub_30085.
 * Stock instruction replaced: strh.w r3, [sp, #0x134]. */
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

/* Site 3: BK4 0x00030079+0x000 tail (VA 0x63bdfff0), patched with b.w stub_30079_tail.
 * Stock instruction replaced: b.w #0x63dff91a. */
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

/* Site 4: BK4 0x0003012b+0x16 reader (VA 0x63bae258), patched with bl stub_3012b_bae.
 * Stock instruction replaced: strh.w r1, [r4, #0x2e6]. */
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

/* Site 5: BK4 0x0003012b+0x16 clamp (VA 0x63bb1ea0), patched with bl stub_3012b_ea0.
 * Stock instruction replaced: strh.w r0, [sp, #0x12c]. r2 = shutterType, r6 = r6_max. */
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

    .balign 4
.L_liro_cwb:
    .word   0x644b68f4
.L_liro_silent:
    .word   0x644b641c
.L_got_30079:
    .word   0x64657148
.L_fn_63dff91a:
    .word   0x63dff91b

    .org 0xF8
.L_magic:
    .word   0x31535345
.L_tv_elec_max:
    .word   0x00001d00
