@ Remote Keypad MrpwDeviceManager port for ILCE-7C FW 2.03 (libInfraRemote.so sha256 86f9ef51...d858).
@
@ Placed in the 408-byte zero-filled RX page-tail cave at file/VA 0x81ae68..0x81afff.
@ Two 4-byte in-place hooks in libInfraRemote.so .text:
@   1. MrpwDeviceManager::ControlDevice (0x691d8c): `b.w ctrl_dev_hook`
@      - Stock codes (outside 0xD2F1..0xD2FD): execute displaced `push.w {r4-r8,sb,lr}` and
@        branch to 0x691d90 (`sub sp, #0x14`), preserving r0/r1/r2/r4-r11/sp/lr identically.
@      - Keypad codes 0xD2F1..0xD2FD: validate (size != 0, data != NULL, *data != NULL), read
@        signed byte value `*(int8_t*)(*data)`, post {phys, 0, state, 0} (msg id 0x016A8471)
@        directly to InfraInput queue 0x7A0020 via osal_valloc_msg_wait (PLT 0x65feec) +
@        osal_snd_msg (PLT 0x67412c), and return 0.
@   2. MrpwDeviceManager::MakeSupportedCodeListFromBoard (0x6930be): `bl adv_hook`
@      - Replaces the `blx std::vector<uint16_t>::push_back` (PLT 0x669e3c) call that pushes
@        the 0x0000 terminator onto the control-code vector [r5+4]; appends 0xD2F1..0xD2FD
@        first, then pushes the original 0x0000 terminator.
@
@ All 13 KEY_TACT_* / KEY_OTHER_WHEEL* body input codes were verified directly in
@ artifacts/ilce7c-203/libObj.so (identical to ILCE-6400 FW 2.00).

    .syntax unified
    .equ NKP, 13
    .equ QUEUE_ID, 0x7A0020
    .equ MSG_ID, 0x016A8471
    .thumb
    .text

    .global ctrl_dev_hook
    .type ctrl_dev_hook, %function
    .thumb_func
ctrl_dev_hook:
    uxth    r3, r0
    movw    r12, #0xD2F1
    sub     r3, r3, r12             @ r3 = code - 0xD2F1
    cmp     r3, #(NKP - 1)
    bls     keypad
    push.w  {r4, r5, r6, r7, r8, sb, lr}
    b.w     CTRL_DEV_NEXT

keypad:                             @ r1 = size, r2 = uint8_t **data, r3 = code - 0xD2F1
    cbz     r1, bad_arg
    cbz     r2, bad_arg
    ldr     r1, [r2]
    cbz     r1, bad_arg
    ldrsb   r1, [r1]                @ signed byte (low byte of 2-byte PTP LE value)
    push    {r3, r4, r5, r6, r7, lr}
    adr     r0, phys
    ldrh    r4, [r0, r3, lsl #1]    @ body input (low half)
    movs    r5, #1                  @ press state for keys
    movs    r6, #1                  @ press/release pair count
    cmp     r3, #(NKP - 2)
    blo     key                     @ last two codes are wheels
    orr     r4, r4, #0x10000000
    movs    r5, #24                 @ one physical detent
    cmp     r1, #0
    beq     done_ok
    bgt     wheel_pos
    negs    r5, r5
    negs    r1, r1
wheel_pos:
    mov     r6, r1                  @ |value| <= 128
    b       pair_loop
key:
    cmp     r1, #1                  @ key: value 1 only (2,1 -> single click)
    bne     done_ok
pair_loop:
    mov     r7, r5
post_msg:
    mov     r1, sp                  @ [sp] receives allocated message pointer
    ldr     r0, =QUEUE_ID
    movs    r2, #0x10
    movs    r3, #1
    blx     PLT_VALLOC
    cbnz    r0, after_send
    ldr     r1, [sp]
    movs    r2, #0
    str     r4, [r1]                @ phys
    str     r2, [r1, #4]
    str     r7, [r1, #8]            @ state / signed detent value
    str     r2, [r1, #12]
    ldr     r3, =MSG_ID
    str     r3, [r1, #-4]           @ message id
    ldr     r0, =QUEUE_ID
    blx     PLT_SND
after_send:
    cbz     r7, pair_done
    movs    r7, #0
    b       post_msg
pair_done:
    subs    r6, #1
    bne     pair_loop
done_ok:
    movs    r0, #0
    pop     {r3, r4, r5, r6, r7, pc}
bad_arg:
    movs    r0, #4                  @ matches stock ControlDevice error return
    bx      lr

@ adv_hook(std::vector<uint16_t> *vec, const uint16_t *zero_ptr)
@ Appends 0xD2F1..0xD2FD, then pushes the original 0x0000 terminator.
    .global adv_hook
    .type adv_hook, %function
    .thumb_func
adv_hook:
    push    {r4, r5, r6, r7, lr}
    sub     sp, #4                  @ keep 8-byte stack alignment + 2-byte code slot
    mov     r4, r0                  @ vec
    mov     r5, r1                  @ zero_ptr
    movw    r6, #0xD2F1
    movs    r7, #NKP
adv_loop:
    strh    r6, [sp]
    mov     r0, r4
    mov     r1, sp
    blx     PLT_VEC_PUSH
    adds    r6, #1
    subs    r7, #1
    bne     adv_loop
    mov     r0, r4
    mov     r1, r5
    blx     PLT_VEC_PUSH
    add     sp, #4
    pop     {r4, r5, r6, r7, pc}

    .ltorg
    .balign 2
phys:                               @ 0xD2F1 + i -> verified ILCE-7C FW 2.03 libObj.so codes
    .hword 0x01AB                   @ D2F1 MENU          KEY_TACT_MENU
    .hword 0x7095                   @ D2F2 Fn            KEY_TACT_FN
    .hword 0x0066                   @ D2F3 C1            KEY_TACT_CUSTOM
    .hword 0x01F8                   @ D2F4 C2 / Delete   KEY_TACT_DELETE
    .hword 0x01AC                   @ D2F5 Enter         KEY_TACT_ENTER
    .hword 0x01F7                   @ D2F6 Playback      KEY_TACT_PLAY
    .hword 0x0003                   @ D2F7 Up            KEY_TACT_UP
    .hword 0x0030                   @ D2F8 Down          KEY_TACT_DOWN
    .hword 0x0015                   @ D2F9 Left          KEY_TACT_LEFT
    .hword 0x01AF                   @ D2FA Right         KEY_TACT_RIGHT
    .hword 0x01F9                   @ D2FB DISP          KEY_TACT_DISP
    .hword 0x0016                   @ D2FC control wheel KEY_OTHER_WHEEL  (0x10000016)
    .hword 0x0017                   @ D2FD control dial  KEY_OTHER_WHEEL2 (0x10000017)
    .global mrpw_end
mrpw_end:
