.syntax unified
.thumb
.section .text

/* ILCE-7M3 (FW 4.04) libObj.so EventManager::push trampoline.
 * Reference base of libObj.so in reference_layout_ilce7m3.txt: 0x062c0000
 * EventManager::push offset: +0x00863f88 -> ref VA 0x06b23f88
 * First 12 bytes (verified in ILCE-7M3 4.04 libObj.so):
 *   2d e9 f0 41  push.w {r4, r5, r6, r7, r8, lr}
 *   84 b0        sub    sp, #16
 *   04 46        mov    r4, r0
 *   02 af        add    r7, sp, #8
 *   08 46        mov    r0, r1
 * Resume at +12 | 1 = 0x06b23f95 (relocated by RLC1 against libObj.so).
 */
.balign 4
.global rl_original_event_push
.hidden rl_original_event_push
.thumb_func
rl_original_event_push:
    push.w {r4, r5, r6, r7, r8, lr}
    sub sp, #16
    mov r4, r0
    add r7, sp, #8
    mov r0, r1
    ldr.w pc, [pc, #0]
.global rl_resume_event_push
.hidden rl_resume_event_push
rl_resume_event_push:
    .word 0x06b23f95

/* viewUnified2.so (ref base 0x1436c000) API table, relocated by RLC1 at load time. */
.balign 4
.global rl_vu_api
.hidden rl_vu_api
rl_vu_api:
    .word 0x144c467c    /* +0x15867c ARM PLT _Znwj */
    .word 0x144c9230    /* +0x15d230 ARM PLT ParamList::ParamList(int) */
    .word 0x144c87b8    /* +0x15c7b8 ARM PLT ParamList::add(ulong, ParamBase*) */
    .word 0x144c6a58    /* +0x15aa58 ARM PLT CmnViewModelIfWrapper::requestModelExecute */
    .word 0x144cd7cd    /* +0x1617cd Thumb   ParamInt::ParamInt(int) */
    .word 0x144cd951    /* +0x161951 Thumb   getModelSingleton() */
    .word 0x149abc55    /* +0x63fc55 rodata  "@M00B" */
    /* Picture Profile read (E0869, a7_picker_common.h): the stock ACT_HLG sequence */
    .word 0x144c8808    /* +0x15c808 ARM PLT CmnViewBigModelUtil::getInstance() */
    .word 0x144c6c80    /* +0x15ac80 ARM PLT CmnViewBigModelUtil::getRecViewFromDial(bool) */
    .word 0x144c5c54    /* +0x159c54 ARM PLT BackupManager::Bkup_Read(int, void*) */
    .word 0x144c4758    /* +0x158758 ARM PLT BackupManager::Bkup_Read_Setting_Attr(int, int, void*) */

/* Ends the literal's "$d" mapping-symbol region so RLC1 relocates all 12 words above. */
.balign 4
.global rl_trampoline_end
.hidden rl_trampoline_end
.thumb_func
rl_trampoline_end:
    bx lr
    .balign 4

/* rl_spawn_thread(entry, stack_top): raw clone() for the banner keeper thread.
 * flags 0x50f00 = CLONE_VM|CLONE_FS|CLONE_FILES|CLONE_SIGHAND|CLONE_THREAD|CLONE_SYSVSEM (no TLS/tid
 * pointers: r2-r4 are ignored without SETTLS/SETTID flags). The child starts with the parent's
 * registers except r0 = 0 and sp = stack_top, calls entry() and exits only that thread. */
.balign 4
.global rl_spawn_thread
.hidden rl_spawn_thread
.thumb_func
rl_spawn_thread:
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
