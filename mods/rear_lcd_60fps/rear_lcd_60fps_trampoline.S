.syntax unified
.thumb
.section .text

#if defined(TARGET_ILCE7M3)
/* libbackup.so at 0x040b4000 in reference layout */
#define BACKUP_READ_RESUME_VA   0x040b5213
#elif defined(TARGET_A7C_203)
/* ILCE-7C 2.03 (reference_layout_ilce7c_203.txt: libbackup.so 0x040b4000, viewUnified2.so 0x155e6000):
 * Backup_read is libbackup.so + 0x1204; live-apply gate is CmnViewModelWrpPowerState::isCameraNotBatteryPowered()
 * = viewUnified2.so + 0x44a28e (0 on Battery/USB, 1 on AC; Sony's ViewStlrecToInstance/CmnPanelCommonPattern gate,
 * since TARGET_SETS_val[+0xad/+0xc1] are static 0x02/0x03 body flags); panel-output getter (model 6, property
 * 0x1200600b, -1 on failure) + 0x473f70; setCameraDispResolutionEEFrameRateNoAdapter (.dynsym) + 0x437664. */
#define BACKUP_READ_RESUME_VA   0x040b5213
#define GET_MOUNT_ADAPTER_VA    0x15a3028f
#define GET_PANEL_OUT_DEV_VA    0x15a59f71
#define SET_EE_FPS_NO_ADP_VA    0x15a1d665
#elif defined(TARGET_ILCE7RM4A)
/* ILCE-7RM4A 1.13 (reference_layout_ilce7rm4a.txt: libbackup.so 0x04030000, viewUnified2.so 0x1403a000), E0829:
 * Backup_read is libbackup.so + 0x1204 as on the ILCE-6400; getMountAdapterType = viewUnified2.so + 0x344bf0
 * (FeatureManager::TARGET_SETS_val byte +0xc1, the 8.2.5.7 code at +0x2aafe0); the panel-output getter
 * (model 6, property 0x1200600b, -1 on failure) + 0x35fd74; setCameraDispResolutionEEFrameRateNoAdapter
 * (.dynsym) + 0x446ab8. */
#define BACKUP_READ_RESUME_VA   0x04031213
#define GET_MOUNT_ADAPTER_VA    0x1437ebf1
#define GET_PANEL_OUT_DEV_VA    0x14399d75
#define SET_EE_FPS_NO_ADP_VA    0x14480ab9
#elif defined(TARGET_ILCE6400A)
#define BACKUP_READ_RESUME_VA   0x0405c213
#define GET_MOUNT_ADAPTER_VA    0x131f3a0d
#define GET_PANEL_OUT_DEV_VA    0x1334de61
#define SET_EE_FPS_NO_ADP_VA    0x1334c9e1
#elif defined(TARGET_A6100)
#define BACKUP_READ_RESUME_VA   0x0401f213
#define GET_MOUNT_ADAPTER_VA    0x15892589
#define GET_PANEL_OUT_DEV_VA    0x159eb351
#define SET_EE_FPS_NO_ADP_VA    0x159e9ed1
#else
#define BACKUP_READ_RESUME_VA   0x0401f213
#define GET_MOUNT_ADAPTER_VA    0x15890fe1
#define GET_PANEL_OUT_DEV_VA    0x159e9e21
#define SET_EE_FPS_NO_ADP_VA    0x159e89a1
#endif

/* Replays the 14-byte position-independent prologue of Backup_read (libbackup.so + 0x1204)
 * and branches to Backup_read + 14 (+0x1212 | 1):
 *   +0x00: 80b5      push   {r7, lr}
 *   +0x02: 84b0      sub    sp, #0x10
 *   +0x04: 02af      add    r7, sp, #8
 *   +0x06: 07f10803  add.w  r3, r7, #8
 *   +0x0a: 4ff0ff32  mov.w  r2, #-1
 */
.balign 4
.global rlcd_orig_backup_read
.hidden rlcd_orig_backup_read
.thumb_func
rlcd_orig_backup_read:
    push {r7, lr}
    sub sp, #0x10
    add r7, sp, #8
    add.w r3, r7, #8
    mov.w r2, #-1
    nop
    ldr.w pc, [pc, #0]
#ifdef RLCD_UNIVERSAL
.global rlcd_resume_word
.hidden rlcd_resume_word
rlcd_resume_word:
    .word 0
#else
    .word BACKUP_READ_RESUME_VA
#endif

#if !defined(TARGET_ILCE7M3)
.balign 4
.global rlcd_get_mount_adapter_type
.hidden rlcd_get_mount_adapter_type
.thumb_func
rlcd_get_mount_adapter_type:
    ldr.w pc, [pc, #0]
#ifdef RLCD_UNIVERSAL
.global rlcd_get_mount_word
.hidden rlcd_get_mount_word
rlcd_get_mount_word:
    .word 0
#else
    .word GET_MOUNT_ADAPTER_VA
#endif

.balign 4
.global rlcd_get_panel_out_device
.hidden rlcd_get_panel_out_device
.thumb_func
rlcd_get_panel_out_device:
    ldr.w pc, [pc, #0]
#ifdef RLCD_UNIVERSAL
.global rlcd_get_panel_word
.hidden rlcd_get_panel_word
rlcd_get_panel_word:
    .word 0
#else
    .word GET_PANEL_OUT_DEV_VA
#endif

.balign 4
.global rlcd_set_ee_fps_no_adapter
.hidden rlcd_set_ee_fps_no_adapter
.thumb_func
rlcd_set_ee_fps_no_adapter:
    ldr.w pc, [pc, #0]
#ifdef RLCD_UNIVERSAL
.global rlcd_set_fps_word
.hidden rlcd_set_fps_word
rlcd_set_fps_word:
    .word 0
#else
    .word SET_EE_FPS_NO_ADP_VA
#endif
#endif

.section .note.GNU-stack,"",%progbits
