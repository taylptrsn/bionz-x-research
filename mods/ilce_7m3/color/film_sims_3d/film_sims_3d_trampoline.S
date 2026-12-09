.syntax unified
.thumb
.section .text

/* ILCE-7M3 (FW 4.04) libObj.so EventManager::push(mgr, ev, notify) hook for FilmSims3D.mod.
 * libObj.so ref base 0x062c0000; push at +0x00863f88 (ref VA 0x06b23f88).
 *
 * RecipeLab.mod owns the 12-byte hook at push+0. The loader refuses a second hook on bytes that
 * are already patched (tgl_err 2 -> ERR), so FilmSims3D hooks push+0x14 (ref VA 0x06b23f9c)
 * instead. RecipeLab's trampoline resumes at push+0xc and reaches this hook, so both chain.
 * The 12 displaced bytes (verified in ILCE-7M3 4.04 libObj.so):
 *   0x06b23f9c 01 28  cmp  r0, #1          r0 = byte 9 of the event (bl 0x06b23e74 just before)
 *   0x06b23f9e 80 46  mov  r8, r0
 *   0x06b23fa0 01 d0  beq  0x06b23fa6
 *   0x06b23fa2 03 28  cmp  r0, #3
 *   0x06b23fa4 36 d1  bne  0x06b24014
 *   0x06b23fa6 20 46  mov  r0, r4
 * Only one address outside the window enters it: 0x06b23f9c itself, the return address of the
 * preceding bl, which lands on the first instruction of the loader's jump. Nothing that is
 * still live is in r1-r3/r12 here (the bl clobbered them; ev is in r5, notify in r6, mgr in r4).
 * Swallow = push's own epilogue (0x06b2402c): return 0, sp = r7 + 8, pop {r4-r8, pc}. */
.balign 4
.global fs3d_hook_entry
.hidden fs3d_hook_entry
.thumb_func
fs3d_hook_entry:
    push {r0, lr}
    mov r0, r5
    bl fs3d_event_filter
    mov r3, r0
    pop.w {r0, lr}
    cbnz r3, 2f
    cmp r0, #1
    mov r8, r0
    beq 1f
    cmp r0, #3
    beq 1f
    ldr.w pc, fs3d_resume_exit
1:  mov r0, r4
    ldr.w pc, fs3d_resume_body
2:  movs r0, #0
    add.w r7, r7, #8
    mov sp, r7
    pop.w {r4, r5, r6, r7, r8, pc}

/* Resume addresses (ref VA | 1), relocated by RLC1 against libObj.so. */
.balign 4
.global fs3d_resume_body
.hidden fs3d_resume_body
fs3d_resume_body:
    .word 0x06b23fa9
.global fs3d_resume_exit
.hidden fs3d_resume_exit
fs3d_resume_exit:
    .word 0x06b24015

/* viewUnified2.so (ref base 0x1436c000) Picture Profile read API (E0869, a7_picker_common.h), relocated by
 * RLC1 against viewUnified2.so: the stock ACT_HLG sequence. */
.balign 4
.global fs3d_vu_api
.hidden fs3d_vu_api
fs3d_vu_api:
    .word 0x144c8808    /* +0x15c808 ARM PLT CmnViewBigModelUtil::getInstance() */
    .word 0x144c6c80    /* +0x15ac80 ARM PLT CmnViewBigModelUtil::getRecViewFromDial(bool) */
    .word 0x144c5c54    /* +0x159c54 ARM PLT BackupManager::Bkup_Read(int, void*) */
    .word 0x144c4758    /* +0x158758 ARM PLT BackupManager::Bkup_Read_Setting_Attr(int, int, void*) */

.balign 4
.global fs3d_trampoline_end
.hidden fs3d_trampoline_end
.thumb_func
fs3d_trampoline_end:
    bx lr
    .balign 4

/* fs3d_spawn_thread(entry, stack_top): raw clone() for the banner keeper thread.
 * flags 0x50f00 = CLONE_VM|CLONE_FS|CLONE_FILES|CLONE_SIGHAND|CLONE_THREAD|CLONE_SYSVSEM (no TLS/tid
 * pointers: r2-r4 are ignored without SETTLS/SETTID flags). The child starts with the parent's
 * registers except r0 = 0 and sp = stack_top, calls entry() and exits only that thread. */
.balign 4
.global fs3d_spawn_thread
.hidden fs3d_spawn_thread
.thumb_func
fs3d_spawn_thread:
    push {r4, r7, lr}
    mov r4, r0
    movw r0, #0x0f00
    movt r0, #0x0005
    movs r2, #0
    movs r3, #0
    movs r7, #120
    svc #0
    cmp r0, #0
    bne 1f
    blx r4
    movs r0, #0
    movs r7, #1
    svc #0
1:  pop {r4, r7, pc}
    .balign 4

.section .note.GNU-stack,"",%progbits
