@ Prism Link (Dev) — PIC Thumb-2 hooks for ILCE-7C FW 2.03 (MrpwDeviceManager)
@ and ILCE-6400 FW 2.00 (CtrlCode2InputKey, 8.2.6.0 & 8.2.5.7).
@
@ Every reference is PC-relative (zero GOT/ABS32 relocations). Library PLT/resume
@ targets are patched at load time via TGT1 word_patches (4-byte aligned slots below).
@
@ PTP 0x9207 control codes (15 total: 0xD2F1..0xD2FF):
@   0xD2F1..0xD2FB : physical buttons (value == 1 -> press+release pair)
@   0xD2FC..0xD2FD : control wheel / dial (signed byte detents)
@   0xD2FE         : agent op (unsigned byte; consumes 0xD2FF latch -> (op<<8)|arg)
@   0xD2FF         : agent 8-bit arg latch (unsigned byte)
@
@ When bss->keypad_en == 0, ALL 65,536 codes pass through unchanged and adv_hook
@ skips appending 0xD2F1..0xD2FF.

    #include "prism_link.h"
    .syntax unified
    .thumb
    .equ NKP_ALL, 15
    .equ NKP_KEYS, 13
    .equ QUEUE_ID, 0x7A0020
    .equ MSG_ID, 0x016A8471

    .section .text.arri_life, "ax"
    .balign 4
    .global pl_mod_base
pl_mod_base:
@ ---- TGT1 word-patch slots (4-byte aligned, filled by loader before on()/hooks) ----
    .global wp_a7c_ctrl_next
wp_a7c_ctrl_next:
    .word 0
    .global wp_valloc
wp_valloc:
    .word 0
    .global wp_snd
wp_snd:
    .word 0
    .global wp_a7c_vec_push
wp_a7c_vec_push:
    .word 0
    .global wp_a64_memcpy
wp_a64_memcpy:
    .word 0
    .global wp_orig_get_desc
wp_orig_get_desc:
    .word 0
    .global wp_orig_set_val
wp_orig_set_val:
    .word 0

    .text
    .balign 4
@ Helper: return module load base (address of pl_mod_base, offset 0) in r0 (PIC, zero relocs).
    .global pl_self_base
    .type pl_self_base, %function
    .thumb_func
pl_self_base:
    ldr     r0, 1f
    .balign 4
2:  add     r0, pc
    bx      lr
    .balign 4
1:  .word   pl_mod_base - (2b + 4)

@ Helper: return pointer to __smod_bss in r0 (PIC, zero relocations).
    .global pl_get_bss_ptr
    .type pl_get_bss_ptr, %function
    .thumb_func
pl_get_bss_ptr:
    ldr     r0, 1f
    .balign 4
2:  add     r0, pc
    bx      lr
    .balign 4
1:  .word   __smod_bss - (2b + 4)

@ Helpers: return Thumb entry pointers for Bkup_Read/Bkup_Write GOT wrappers (PIC, zero relocs).
    .global pl_get_bkup_read_wrap
    .type pl_get_bkup_read_wrap, %function
    .thumb_func
pl_get_bkup_read_wrap:
    ldr     r0, 1f
    .balign 4
2:  add     r0, pc
    orrs    r0, r0, #1
    bx      lr
    .balign 4
1:  .word   pl_bkup_read_wrap - (2b + 4)

    .global pl_get_bkup_write_wrap
    .type pl_get_bkup_write_wrap, %function
    .thumb_func
pl_get_bkup_write_wrap:
    ldr     r0, 1f
    .balign 4
2:  add     r0, pc
    orrs    r0, r0, #1
    bx      lr
    .balign 4
1:  .word   pl_bkup_write_wrap - (2b + 4)

@ Helper: return Thumb entry pointer to isolated-child fault exit(signum) handler (PIC, zero relocs).
    .type pl_sigbus_exit, %function
    .thumb_func
pl_sigbus_exit:
    movs    r7, #1                  @ __NR_exit (r0 holds signum: 7=SIGBUS, 11=SIGSEGV)
    svc     #0

    .global pl_get_sigbus_handler
    .type pl_get_sigbus_handler, %function
    .thumb_func
pl_get_sigbus_handler:
    ldr     r0, 1f
    .balign 4
2:  add     r0, pc
    orrs    r0, r0, #1
    bx      lr
    .balign 4
1:  .word   pl_sigbus_exit - (2b + 4)

@ Helper: return Thumb entry pointer to opt-in pl_crash_handler (PIC, zero relocs).
    .global pl_get_crash_handler
    .type pl_get_crash_handler, %function
    .thumb_func
pl_get_crash_handler:
    ldr     r0, 1f
    .balign 4
2:  add     r0, pc
    orrs    r0, r0, #1
    bx      lr
    .balign 4
1:  .word   pl_crash_handler - (2b + 4)

@ ---- pl_clone_thread(uint32_t stack_top, void (*fn)(void *), void *arg) ----
@ Spawns a Linux thread sharing VM/FS/FILES/SIGHAND/THREAD/SYSVSEM (no libc, no TLS).
    .global pl_clone_thread
    .type pl_clone_thread, %function
    .thumb_func
pl_clone_thread:
    push    {r4, r5, r7, lr}
    bic     r0, r0, #7              @ 8-byte align child stack top
    subs    r0, r0, #8
    str     r1, [r0, #0]            @ [sp+0] = fn
    str     r2, [r0, #4]            @ [sp+4] = arg
    mov     r1, r0                  @ child_stack
    ldr     r0, =(PL_CLONE_VM | PL_CLONE_FS | PL_CLONE_FILES | PL_CLONE_SIGHAND | PL_CLONE_THREAD | PL_CLONE_SYSVSEM)
    movs    r2, #0                  @ parent_tidptr
    movs    r3, #0                  @ tls
    movs    r4, #0                  @ child_tidptr
    movs    r7, #120                @ __NR_clone
    svc     #0
    cmp     r0, #0
    bne     1f                      @ parent (tid > 0) or error (< 0)
    @ Child thread starts here on child_stack with r0 = 0.
    pop     {r1, r2}                @ r1 = fn, r2 = arg
    mov     r0, r2
    blx     r1
    movs    r0, #0
    movs    r7, #1                  @ __NR_exit
    svc     #0
1:  pop     {r4, r5, r7, pc}

@ ---- pl_vfork_exec(const char *path, char *const argv[], char *const envp[]) ----
@ Spawns an isolated child via clone(CLONE_VM|CLONE_VFORK|SIGCHLD) and execve's path.
    .global pl_vfork_exec
    .type pl_vfork_exec, %function
    .thumb_func
pl_vfork_exec:
    push    {r4, r5, r6, r7, lr}
    mov     r4, r0                  @ path
    mov     r5, r1                  @ argv
    mov     r6, r2                  @ envp
    ldr     r0, =(PL_CLONE_VM | PL_CLONE_VFORK | PL_SIGCHLD)
    movs    r1, #0                  @ child_stack = 0 (kernel shares until execve/exit)
    movs    r2, #0
    movs    r3, #0
    movs    r7, #120                @ __NR_clone
    svc     #0
    cmp     r0, #0
    bne     1f                      @ parent gets pid (>0) or -errno (<0)
    mov     r0, r4
    mov     r1, r5
    mov     r2, r6
    movs    r7, #11                 @ __NR_execve
    svc     #0
    movs    r0, #127
    movs    r7, #1                  @ __NR_exit
    svc     #0
1:  pop     {r4, r5, r6, r7, pc}

@ ---- RAM-only BackupManager::Bkup_Read / Bkup_Write GOT wrappers (E0589) ----
@ Keys: 0x0107001F (USB Connection: 4=USBREMOTEPC, 2=USBMASSSTORAGE),
@       0x01071C92 (PC Remote Function: 1=On, 0=Off),
@       0x01071C93 (PC Remote Method: 0=USB).
    .global pl_bkup_read_wrap
    .type pl_bkup_read_wrap, %function
    .thumb_func
pl_bkup_read_wrap:
    ldr     r2, 81f
    .balign 4
80: add     r2, pc
    ldr     r3, [r2, #PL_OFF_USB_OVERRIDE]
    cbz     r3, 2f                  @ 0 = stock passthrough
    ldr     r12, 82f                @ 0x0107001F
    cmp     r0, r12
    bne     1f
    cmp     r3, #1
    ite     eq
    moveq   r3, #4                  @ USBREMOTEPC
    movne   r3, #2                  @ USBMASSSTORAGE
    b       3f
1:  ldr     r12, 83f                @ 0x01071C92
    cmp     r0, r12
    bne     4f
    cmp     r3, #1
    ite     eq
    moveq   r3, #1                  @ PC Remote Func = On
    movne   r3, #0                  @ PC Remote Func = Off
    b       3f
4:  ldr     r12, 83f
    adds    r12, #1                 @ 0x01071C93
    cmp     r0, r12
    bne     2f
    cmp     r3, #1
    bne     2f                      @ MSC mode passes 0x01071C93 through
    movs    r3, #0                  @ Method = USB
3:  ldr     r12, [r2, #PL_OFF_USB_HITS]
    add     r12, r12, #1
    str     r12, [r2, #PL_OFF_USB_HITS]
    cbz     r1, 5f
    strb    r3, [r1]
    movs    r0, #0
    bx      lr
5:  movs    r0, #1
    rsbs    r0, r0, #0
    bx      lr
2:  ldr     r12, [r2, #PL_OFF_ORIG_BKUP_READ]
    bx      r12
    .balign 4
81: .word   __smod_bss - (80b + 4)
82: .word   0x0107001F
83: .word   0x01071C92

    .global pl_bkup_write_wrap
    .type pl_bkup_write_wrap, %function
    .thumb_func
pl_bkup_write_wrap:
    ldr     r2, 85f
    .balign 4
84: add     r2, pc
    ldr     r3, 86f                 @ 0x0107001F
    cmp     r0, r3
    beq     1f
    ldr     r3, 87f                 @ 0x01071C92
    sub     r3, r0, r3
    cmp     r3, #1                  @ 0x01071C92 or 0x01071C93
    bhi     2f
1:  movs    r3, #0
    str     r3, [r2, #PL_OFF_USB_OVERRIDE]
2:  ldr     r12, [r2, #PL_OFF_ORIG_BKUP_WRITE]
    bx      r12
    .balign 4
85: .word   __smod_bss - (84b + 4)
86: .word   0x0107001F
87: .word   0x01071C92

@ ---- Shared helper: pl_handle_kp_or_cmd(code_idx 0..14 in r0, uint8_t uval in r1) ----
@ Caller guarantees keypad_en != 0 and 0 <= code_idx <= 14.
@ Returns 0 (always succeeds for handled codes).
    .thumb_func
    .type pl_handle_kp_or_cmd, %function
pl_handle_kp_or_cmd:
    push    {r4, r5, r6, r7, r8, lr}
    sub     sp, #8
    mov     r4, r0                  @ code_idx 0..14
    mov     r5, r1                  @ raw unsigned byte 0..255
    @ Load __smod_bss into r8.
    ldr     r3, 99f
    .balign 4
98: add     r3, pc
    mov     r8, r3
    @ Bump hook_hits counter.
    ldr     r2, [r3, #PL_OFF_HOOK_HITS]
    adds    r2, #1
    str     r2, [r3, #PL_OFF_HOOK_HITS]
    @ Check 0xD2FF (idx 14): latch 8-bit arg.
    cmp     r4, #14
    bne     1f
    strb    r5, [r3, #PL_OFF_PTP_ARG_LATCH]
    movs    r2, #1
    strb    r2, [r3, #PL_OFF_PTP_ARG_VALID]
    b       kp_ret0
1:  @ Check 0xD2FE (idx 13): enqueue (op << 8) | latched_arg.
    cmp     r4, #13
    bne     2f
    ldrb    r2, [r3, #PL_OFF_PTP_ARG_VALID]
    movs    r1, #0
    cbz     r2, 10f
    ldrb    r1, [r3, #PL_OFF_PTP_ARG_LATCH]
10: movs    r2, #0
    strb    r2, [r3, #PL_OFF_PTP_ARG_VALID]
    strb    r2, [r3, #PL_OFF_PTP_ARG_LATCH]
    lsls    r0, r5, #8
    orrs    r0, r0, r1              @ cmd16 = (op << 8) | arg
    ldr     r2, [r3, #PL_OFF_CMD_HEAD]
    ldr     r1, [r3, #PL_OFF_CMD_TAIL]
    subs    r6, r2, r1
    cmp     r6, #PL_CMD_RING_CAP
    blo     11f
    ldrb    r6, [r3, #PL_OFF_CMD_DROPS]
    cmp     r6, #255
    bhs     kp_ret0
    adds    r6, #1
    strb    r6, [r3, #PL_OFF_CMD_DROPS]
    b       kp_ret0                 @ ring full -> count & drop cleanly
11: and     r6, r2, #(PL_CMD_RING_CAP - 1)
    add     r7, r3, #PL_OFF_CMD_RING
    strh    r0, [r7, r6, lsl #1]
    dmb     ish
    adds    r2, #1
    str     r2, [r3, #PL_OFF_CMD_HEAD]
    b       kp_ret0

2:  @ Keypad codes 0..12 (0xD2F1..0xD2FD).
    adr     r0, phys_codes
    ldrh    r6, [r0, r4, lsl #1]    @ body input code
    movs    r7, #1                  @ press state / detent step
    movs    r1, #1                  @ pair count
    cmp     r4, #(NKP_KEYS - 2)
    blo     kp_key
    @ Wheel: sign-extend byte value r5 -> [-128..127].
    sxtb    r5, r5
    orr     r6, r6, #0x10000000
    movs    r7, #24
    cmp     r5, #0
    beq     kp_ret0
    bgt     kp_wpos
    negs    r7, r7
    negs    r5, r5
kp_wpos:
    mov     r1, r5                  @ |detents| <= 128
    b       kp_pair
kp_key:
    cmp     r5, #1                  @ key: value 1 only (2,1 -> single click)
    bne     kp_ret0

kp_pair:
    mov     r4, r1                  @ remaining pairs
kp_one:
    mov     r5, r7                  @ current state (press/+24/-24 then 0)
kp_post:
    mov     r1, sp                  @ [sp] receives msg ptr
    ldr     r0, =QUEUE_ID
    movs    r2, #0x10
    movs    r3, #1
    ldr     r12, wp_valloc
    blx     r12
    cbnz    r0, kp_after
    ldr     r1, [sp]
    movs    r2, #0
    str     r6, [r1]                @ phys
    str     r2, [r1, #4]
    str     r5, [r1, #8]            @ state / signed detent
    str     r2, [r1, #12]
    ldr     r3, =MSG_ID
    str     r3, [r1, #-4]           @ msg id
    ldr     r0, =QUEUE_ID
    ldr     r12, wp_snd
    blx     r12
kp_after:
    cbz     r5, kp_next_pair
    movs    r5, #0
    b       kp_post
kp_next_pair:
    subs    r4, #1
    bne     kp_one

kp_ret0:
    movs    r0, #0
    add     sp, #8
    pop     {r4, r5, r6, r7, r8, pc}
    .balign 4
99: .word   __smod_bss - (98b + 4)

@ ---- ILCE-7C FW 2.03: MrpwDeviceManager::ControlDevice (0x691d8c) ----
@ Entry via 4B b.w to 8B RX cave veneer.
    .global pl_a7c_ctrl
    .type pl_a7c_ctrl, %function
    .thumb_func
pl_a7c_ctrl:
    uxth    r3, r0
    movw    r12, #0xD2F1
    sub     r3, r3, r12
    cmp     r3, #(NKP_ALL - 1)
    bhi     a7c_stock
    @ Check runtime keypad_en gate (preserve r0-r2 if disabled!).
    push    {r0, r1, r2, r3, lr}
    ldr     r0, 97f
    .balign 4
96: add     r0, pc
    ldr     r0, [r0, #PL_OFF_KEYPAD_EN]
    cmp     r0, #0
    pop     {r0, r1, r2, r3, lr}
    beq     a7c_stock
    @ Validate ControlDevice arguments: size != 0, data != NULL, *data != NULL.
    cbz     r1, a7c_bad
    cbz     r2, a7c_bad
    ldr     r1, [r2]
    cbz     r1, a7c_bad
    ldrb    r1, [r1]                @ unsigned byte (low byte of 2-byte PTP LE value)
    mov     r0, r3
    push    {lr}
    bl      pl_handle_kp_or_cmd
    pop     {pc}
a7c_bad:
    movs    r0, #4
    bx      lr
a7c_stock:
    push.w  {r4, r5, r6, r7, r8, sb, lr}
    ldr     r12, wp_a7c_ctrl_next
    bx      r12
    .balign 4
97: .word   __smod_bss - (96b + 4)

@ ---- ILCE-7C FW 2.03: MakeSupportedCodeListFromBoard (0x6930be) ----
@ Replaces blx std::vector<uint16_t>::push_back(vec, zero_ptr).
    .global pl_a7c_adv
    .type pl_a7c_adv, %function
    .thumb_func
pl_a7c_adv:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4
    mov     r4, r0                  @ vec
    mov     r5, r1                  @ zero_ptr
    ldr     r0, 95f
    .balign 4
94: add     r0, pc
    ldr     r0, [r0, #PL_OFF_KEYPAD_EN]
    cbz     r0, a7c_adv_term
    movw    r6, #0xD2F1
    movs    r7, #NKP_ALL
a7c_adv_loop:
    strh    r6, [sp]
    mov     r0, r4
    mov     r1, sp
    ldr     r12, wp_a7c_vec_push
    blx     r12
    adds    r6, #1
    subs    r7, #1
    bne     a7c_adv_loop
a7c_adv_term:
    mov     r0, r4
    mov     r1, r5
    ldr     r12, wp_a7c_vec_push
    blx     r12
    add     sp, #4
    pop     {r4, r5, r6, r7, pc}
    .balign 4
95: .word   __smod_bss - (94b + 4)

@ ---- ILCE-6400 FW 2.00 & ILCE-7M3 FW 4.04: CtrlCode2InputKey ----
@ Entry via 10B absolute Thumb jump (r0 = ushort code, r1 = schar value).
@ Identical except 0xD2D9 returns 0 on ILCE-7M3 4.04 (tgt_idx == 3).
    .global pl_a64_c2k
    .global pl_a7m3_c2k
    .type pl_a64_c2k, %function
    .type pl_a7m3_c2k, %function
    .thumb_func
pl_a64_c2k:
    .thumb_func
pl_a7m3_c2k:
    uxth    r0, r0
    sub     r2, r0, #0xD200
    subs    r2, #0xF1               @ r2 = code - 0xD2F1
    cmp     r2, #(NKP_ALL - 1)
    bhi     a64_stock
    push    {r0, r1, r2, lr}
    ldr     r3, 93f
    .balign 4
92: add     r3, pc
    ldr     r3, [r3, #PL_OFF_KEYPAD_EN]
    cmp     r3, #0
    pop     {r0, r1, r2, lr}
    beq     a64_stock
    mov     r0, r2                  @ code_idx 0..14
    uxtb    r1, r1                  @ unsigned low byte 0..255
    push    {lr}
    bl      pl_handle_kp_or_cmd
    pop     {pc}
a64_stock:
    subs    r3, r2, #(0xC0 - 0xF1)  @ r3 = code - 0xD2C0
    cmp     r3, #0x19
    bhi     a64_rows
    bne     3f
    ldr     r2, 89f
    .balign 4
88: add     r2, pc
    ldr     r2, [r2, #PL_OFF_TGT_IDX]
    cmp     r2, #3                  @ PL_TGT_A7M3_404 stops at 0xD2D3 (0xD2D9 -> 0)
    bne     3f
    movs    r0, #0
    bx      lr
3:  adr     r2, a64_bytetab
    ldrb    r0, [r2, r3]
    bx      lr
a64_rows:
    adr     r2, a64_stock_tab
1:  ldrh    r3, [r2], #4
    cbz     r3, 2f
    cmp     r3, r0
    bne     1b
    ldrb    r0, [r2, #-2]
    cmp     r1, #0
    it      gt
    ldrbgt  r0, [r2, #-1]
    bx      lr
2:  movs    r0, #0
    bx      lr
    .balign 4
93: .word   __smod_bss - (92b + 4)
89: .word   __smod_bss - (88b + 4)

@ ---- ILCE-6400 FW 2.00: MakeSupportedCodeList (0xd28c) ----
@ Entry via 4B bl 0x11110 -> 8B veneer.
    .global pl_a64_adv
    .type pl_a64_adv, %function
    .thumb_func
pl_a64_adv:
    push    {r4, r5, lr}
    add     r4, r0, r2              @ end of copied stock codes
    ldr     r12, wp_a64_memcpy
    blx     r12
    ldr     r0, 91f
    .balign 4
90: add     r0, pc
    ldr     r0, [r0, #PL_OFF_KEYPAD_EN]
    cbz     r0, a64_adv_done
    movw    r2, #0xD2F1
    movs    r3, #NKP_ALL
a64_adv_loop:
    strh    r2, [r4], #2
    adds    r2, #1
    subs    r3, #1
    bne     a64_adv_loop
a64_adv_done:
    pop     {r4, r5, pc}
    .balign 4
91: .word   __smod_bss - (90b + 4)

    .ltorg
    .balign 4
@ ---- Bidirectional PTP 0x9209/0x9205 Data-In / Data-Out trampolines ----
@ 0x9209 is gated by self-disarming bss->ptp_rd_armed (0 = stock Sony property list).
@ 0x9205 checks r0 == 0xD2FE; non-0xD2FE codes tail-branch straight to stock with r0..r2 preserved.
    .global pl_ptp_get_desc
    .type pl_ptp_get_desc, %function
    .thumb_func
pl_ptp_get_desc:
    ldr     r12, 4f
    .balign 4
5:  add     r12, pc
    ldrb    r12, [r12, #PL_OFF_PTP_RD_ARMED]
    cmp     r12, #0
    beq     1f
    b       pl_ptp_get_desc_c
1:  ldr     r12, 3f
    .balign 4
2:  add     r12, pc
    ldr     r12, [r12]
    bx      r12
    .balign 4
3:  .word   wp_orig_get_desc - (2b + 4)
4:  .word   __smod_bss - (5b + 4)

    .global pl_ptp_set_val
    .type pl_ptp_set_val, %function
    .thumb_func
pl_ptp_set_val:
    movw    r12, #0xD2FE
    cmp     r0, r12
    bne     1f
    b       pl_ptp_set_val_c
1:  ldr     r12, 3f
    .balign 4
2:  add     r12, pc
    ldr     r12, [r12]
    bx      r12
    .balign 4
3:  .word   wp_orig_set_val - (2b + 4)

    .ltorg
    .balign 2
a64_bytetab:                        @ 0xD2C0 + i -> remote index (stock ILCE-6400)
    .byte 0x00, 0x0D, 0x0E, 0x01, 0x02, 0x00, 0x00, 0x00
    .byte 0x14, 0x05, 0x00, 0x20, 0x20, 0x21, 0x22, 0x23
    .byte 0x24, 0x25, 0x27, 0x28, 0x00, 0x00, 0x00, 0x00
    .byte 0x00, 0x29
    .balign 2
a64_stock_tab:                      @ code, index if value <= 0, index if value > 0
    .hword 0x5007; .byte 0x08, 0x09
    .hword 0x5010; .byte 0x03, 0x04
    .hword 0xD200; .byte 0x06, 0x07
    .hword 0xD20D; .byte 0x0F, 0x10
    .hword 0xD21E; .byte 0x0A, 0x0B
    .hword 0x0000
    .balign 2
phys_codes:                         @ 0xD2F1..0xD2FD verified across ILCE-6400 & ILCE-7C 2.03
    .hword 0x01AB                   @ D2F1 MENU
    .hword 0x7095                   @ D2F2 Fn
    .hword 0x0066                   @ D2F3 C1
    .hword 0x01F8                   @ D2F4 C2 / Delete
    .hword 0x01AC                   @ D2F5 Enter
    .hword 0x01F7                   @ D2F6 Playback
    .hword 0x0003                   @ D2F7 Up
    .hword 0x0030                   @ D2F8 Down
    .hword 0x0015                   @ D2F9 Left
    .hword 0x01AF                   @ D2FA Right
    .hword 0x01F9                   @ D2FB DISP
    .hword 0x0016                   @ D2FC control wheel (0x10000016)
    .hword 0x0017                   @ D2FD control dial  (0x10000017)
