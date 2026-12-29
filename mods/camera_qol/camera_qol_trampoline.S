.syntax unified
.thumb
.section .text

/* ILCE-7C FW 2.03 (reference_layout_ilce7c_203.txt)
 *   libObj.so    RX base: 0x05d18000
 *   libSysDef.so RX/RW:   0x05692e98 (DefInh::sm_refTbl)
 *
 * Combines PerfFix v2.1 (7 hooks + sys_getInstance) and SilentShutterUnlock
 * (1 ExcMgr hook + DefInh + strobe gate) = 8/8 SMOD_MAX_HOOKS. */

#define PF_WS_GET_INST           0x0632f025
#define PF_RES_SET_KEY_REPEAT    0x05e34fe5
#define PF_RES_START_ANIMATE     0x05e4cdd1
#define PF_RES_INIT_ANIMATE      0x05e4d103
#define PF_RES_FLEX_REQ_ANIM     0x05e83635
#define PF_RES_GRID_SCROLL_DIR   0x05e4d837
#define PF_RES_GRID_SET_AREA_POS 0x05e4e2bd
#define PF_RES_GRID_SCROLL_IIB   0x05e4fb1b

#define SILENT_RESUME_VA         0x069a3d8d
#define SILENT_EXC_R0            0xc03a

.balign 4
.global pf_get_widget_system
.hidden pf_get_widget_system
.thumb_func
pf_get_widget_system:
    ldr r3, .Lws_get_inst
    bx r3
.align 2
.Lws_get_inst:
    .word PF_WS_GET_INST

.balign 4
.global pf_orig_set_key_repeat
.hidden pf_orig_set_key_repeat
.thumb_func
pf_orig_set_key_repeat:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    sub sp, #8
    add r7, sp, #8
    mov r6, r0
    mov r8, r1
    ldr.w pc, [pc, #0]
    .word PF_RES_SET_KEY_REPEAT

.balign 4
.global pf_orig_start_animate
.hidden pf_orig_start_animate
.thumb_func
pf_orig_start_animate:
    stmdb sp!, {r4, r5, r6, r7, r8, lr}
    add.w r5, r0, #364
    add r7, sp, #0
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word PF_RES_START_ANIMATE

.balign 4
.global pf_orig_init_animate
.hidden pf_orig_init_animate
.thumb_func
pf_orig_init_animate:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    add.w r8, r0, #364
    mov r4, r0
    add r7, sp, #0
    ldr.w pc, [pc, #0]
    .word PF_RES_INIT_ANIMATE

.balign 4
.global pf_orig_flex_req_anim
.hidden pf_orig_flex_req_anim
.thumb_func
pf_orig_flex_req_anim:
    push {r4, r5, r6, r7, lr}
    sub sp, #12
    add r7, sp, #0
    str.w r3, [r0, #768]
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word PF_RES_FLEX_REQ_ANIM

.balign 4
.global pf_orig_grid_scroll_dir
.hidden pf_orig_grid_scroll_dir
.thumb_func
pf_orig_grid_scroll_dir:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    mov sl, r3
    ldr.w r3, [r0, #412]
    add r7, sp, #0
    ldr.w pc, [pc, #0]
    .word PF_RES_GRID_SCROLL_DIR

.balign 4
.global pf_orig_grid_set_area_pos
.hidden pf_orig_grid_set_area_pos
.thumb_func
pf_orig_grid_set_area_pos:
    stmdb sp!, {r4, r5, r6, r7, r8, lr}
    mov r4, r0
    add r7, sp, #0
    mov r5, r1
    mov r8, r2
    ldr.w pc, [pc, #0]
    .word PF_RES_GRID_SET_AREA_POS

.balign 4
.global pf_orig_grid_scroll_iib
.hidden pf_orig_grid_scroll_iib
.thumb_func
pf_orig_grid_scroll_iib:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    sub sp, #8
    add r7, sp, #8
    mov r4, r0
    mov r5, r2
    ldr.w pc, [pc, #0]
    .word PF_RES_GRID_SCROLL_IIB

.balign 4
.global silent_orig_check
.hidden silent_orig_check
.thumb_func
silent_orig_check:
    /* r0..r3, [sp+0]=dst_val, [sp+4]=out_buf, [sp+8]=resume_va */
    ldr.w ip, [sp, #8]
    push.w {r4, r5, r6, r7, r8, lr}
    mov r4, r0
    movw r0, #SILENT_EXC_R0
    add r7, sp, #0
    cmp ip, #0
    bne 1f
.balign 4
    ldr.w pc, [pc, #0]
    .word SILENT_RESUME_VA
1:
    bx ip

.section .note.GNU-stack,"",%progbits
