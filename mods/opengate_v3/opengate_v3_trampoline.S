.syntax unified
.thumb

/* OpenGate v3 Mod Loader v2 hook stub for libmpr.so tkhd payload serializer.
 *
 * Target function:
 *   - ILCE-6400 2.00 captured (8.2.6.0, bb31351c...): libmpr.so +0x827B24 (ref 0x0796BB24)
 *   - ILCE-6400 2.00 retail   (8.2.5.7, 40a86215...): libmpr.so +0x836FA4 (ref 0x0797AFA4)
 *
 * Exact 12-byte position-independent prologue (identical in both builds):
 *   2d e9 f0 4f  push.w {r4, r5, r6, r7, r8, r9, sl, fp, lr}
 *   b7 b0        sub sp, #0xdc
 *   04 af        add r7, sp, #16
 *   4f f0 00 08  mov.w r8, #0
 */

#if defined(TARGET_ILCE7C_203_TIERC)
#include "generated_tables_ilce_7c_203_tierc.h"
#elif defined(TARGET_ILCE7C_203)
#include "generated_tables_ilce_7c_203.h"
#elif defined(TARGET_ILCE6400_8257)
#include "generated_tables_ilce_6400_8257.h"
#else
#include "generated_tables_ilce_6400.h"
#endif

.balign 4
.global ml_orig_tkhd_ser
.type ml_orig_tkhd_ser, %function
.thumb_func
ml_orig_tkhd_ser:
    .byte 0x2d, 0xe9, 0xf0, 0x4f  /* push.w {r4-r11, lr} */
    .byte 0xb7, 0xb0              /* sub sp, #0xdc */
    .byte 0x04, 0xaf              /* add r7, sp, #16 */
    .byte 0x4f, 0xf0, 0x00, 0x08  /* mov.w r8, #0 */
    ldr.w pc, [pc, #0]
.global ml_ret_tkhd_ser
ml_ret_tkhd_ser:
    .word LIBMPR_TKHD_RET_VA

/* AAPCS-compliant trampoline forwarding r0..r3 + [sp+0..+8] + orig_addr to C. */
.balign 4
.global tkhd_ser_tramp
.type tkhd_ser_tramp, %function
.thumb_func
tkhd_ser_tramp:
    push {r4, r5, r6, lr}         /* 16 B -> keeps 8-byte SP alignment */
    ldr r4, [sp, #16]             /* arg4: desc_addr (r5 in serializer) */
    ldr r5, [sp, #20]             /* arg5 */
    ldr r6, [sp, #24]             /* arg6 */
    sub sp, sp, #16               /* 4 outgoing stack slots */
    str r4, [sp, #0]
    str r5, [sp, #4]
    str r6, [sp, #8]
    adr r4, ml_orig_tkhd_ser
    orr r4, r4, #1
    str r4, [sp, #12]             /* arg7: orig_addr (Thumb) */
    bl tkhd_ser_hook_c
    add sp, sp, #16
    pop {r4, r5, r6, pc}
