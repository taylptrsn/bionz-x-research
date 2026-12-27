/* Prism Link (Dev) — shared ABI, state layout, opcodes, and raw ARM EABI syscall helpers.
 * Freestanding PIC Thumb-2 mod (no libc, no TLS, no GOT/ABS32 relocations).
 */
#ifndef PRISM_LINK_H
#define PRISM_LINK_H

#ifndef __ASSEMBLER__
#include <stdint.h>
#include "../../tools/native_camera/mlv2/mlv2.h"
#include "../../tools/native_camera/mlv2/mlv2_sys.h"
#endif

/* Target indices matching TGT1 entry order in build_macos.sh / targets.json */
#define PL_TGT_A7C_203    0u
#define PL_TGT_A64_8260   1u
#define PL_TGT_A64_8257   2u
#define PL_TGT_A7M3_404   3u
#define PL_TGT_A6400A     4u
#define PL_TGT_A7RM4A     5u
#define PL_TGT_ZVE10_203  6u
#define PL_TGT_ZVE10_202  7u

#define PL_MAGIC          0x4B4E4C50u /* "PLNK" */
#define PL_ABI_VER        2u
#define PL_BSS_SIZE       16384u
#define PL_THREAD_STACK   16384u
#define PL_CMD_RING_CAP   16u
#define PL_UI_Q_CAP       8u
#define PL_EVT_RING_CAP   256u

/* Offsets inside PrismLinkState accessed from prism_link_hooks.S (verified by _Static_assert). */
#define PL_OFF_TGT_IDX         0
#define PL_OFF_KEYPAD_EN       12
#define PL_OFF_PTP_ARG_LATCH   16
#define PL_OFF_PTP_ARG_VALID   17
#define PL_OFF_PTP_RD_ARMED    18
#define PL_OFF_CMD_DROPS       19
#define PL_OFF_HOOK_HITS       20
#define PL_OFF_CMD_HEAD        24
#define PL_OFF_CMD_TAIL        28
#define PL_OFF_CMD_RING        32
#define PL_OFF_USB_OVERRIDE    64
#define PL_OFF_ORIG_BKUP_READ  68
#define PL_OFF_ORIG_BKUP_WRITE 72
#define PL_OFF_USB_HITS        76

/* Standard result codes reported in results.txt */
#define PL_RC_OK             0u
#define PL_RC_ERR_ARGS       1u
#define PL_RC_ERR_UNSUP      2u
#define PL_RC_ERR_BUSY       3u
#define PL_RC_ERR_RANGE      4u
#define PL_RC_ERR_IO         5u
#define PL_RC_ERR_THREAD     6u

/* PTP 0x9207 0xD2FE opcodes (paired with 0xD2FF 8-bit arg latch) */
#define PL_OP_STATUS         0x01u
#define PL_OP_SELFTEST       0x02u
#define PL_OP_RELOAD         0x03u
#define PL_OP_UNLOAD_ALL     0x04u
#define PL_OP_DUMP           0x05u
#define PL_OP_HUD            0x06u
#define PL_OP_EVENTS_MODE    0x07u
#define PL_OP_EVENTS_FLUSH   0x08u
#define PL_OP_SHOT           0x09u /* arg 0=SD, 1=RAM full, 2=RAM half (320x240) */
#define PL_OP_MODS           0x0Au /* arg 0=list, 0x40|idx=on, 0x80|idx=off */
#define PL_OP_USB            0x0Bu
#define PL_OP_KEYPAD         0x0Cu
#define PL_OP_DEBUGGER       0x0Du
#define PL_OP_BREADCRUMBS    0x0Eu
#define PL_OP_PREPARE_OFF    0x0Fu

/* UI-thread command kinds (drained by EV callback only when Step 0 confirms same tid). */
#define PL_UI_NONE           0u
#define PL_UI_MODS           1u
#define PL_UI_MOD_ON         2u
#define PL_UI_MOD_OFF        3u
#define PL_UI_MOD_SET        4u
#define PL_UI_RELOAD         5u
#define PL_UI_UNLOAD_ALL     6u
#define PL_UI_PREPARE_OFF    7u
#define PL_UI_EMIT           8u
#define PL_UI_TAP            9u
#define PL_UI_WIDGET         10u
#define PL_UI_USB_START_REMOTE 11u
#define PL_UI_USB_STOP_REMOTE  12u
#define PL_UI_USB_SEND_JACK    13u
#define PL_UI_BOOT_CHECK_PC    14u
#define PL_UI_PING             15u
#define PL_UI_FLAG_SILENT      0x80000000u

/* Phase 2 freeze-detection & suspend-awareness constants */
#define PL_KEY_POWER_OFF       0x15010012u
#define PL_SIGSEGV             11
#define PL_HB_MAGIC            0x42484C50u /* "PLHB" */
#define PL_HB_VER              1u
#define PL_HB_PATH             "/tmp_bt/prism/hb.bin"
#define PL_WATCHD_PID_PATH     "/tmp_bt/prism/watchd.pid"

/* Feature flags reported in status.json */
#define PL_DBG_OFF           0u
#define PL_DBG_RUNNING       1u
#define PL_DBG_NO_BIN        2u
#define PL_DBG_UNQUALIFIED   3u
#define PL_DBG_ERR           4u

#define PL_USB_STOCK         0u
#define PL_USB_PCREMOTE      1u
#define PL_USB_MSC           2u
#define PL_USB_UNSUPPORTED   3u

/* Volatile IPC paths */
#define PL_DIR               "/tmp_bt/prism"
#define PL_CMD_PATH          "/tmp_bt/prism/cmd"
#define PL_STATUS_PATH       "/tmp_bt/prism/status.json"
#define PL_STATUS_TMP        "/tmp_bt/prism/status.json.tmp"
#define PL_RESULTS_PATH      "/tmp_bt/prism/results.txt"
#define PL_RESULTS_TMP       "/tmp_bt/prism/results.txt.tmp"
#define PL_SELFTEST_PATH     "/tmp_bt/prism/selftest.txt"
#define PL_SELFTEST_TMP      "/tmp_bt/prism/selftest.txt.tmp"
#define PL_EVENTS_PATH       "/tmp_bt/prism/events.txt"
#define PL_EVENTS_TMP        "/tmp_bt/prism/events.txt.tmp"
#define PL_MAPS_PATH         "/tmp_bt/prism/maps.txt"
#define PL_MAPS_TMP          "/tmp_bt/prism/maps.txt.tmp"
#define PL_PEEK_PATH         "/tmp_bt/prism/peek.bin"
#define PL_PEEK_TMP          "/tmp_bt/prism/peek.bin.tmp"
#define PL_READ_PATH         "/tmp_bt/prism/read.bin"
#define PL_READ_TMP          "/tmp_bt/prism/read.bin.tmp"
#define PL_MODS_PATH         "/tmp_bt/prism/mods.json"
#define PL_MODS_TMP          "/tmp_bt/prism/mods.json.tmp"
#define PL_DBG_BIN           "/setting/usb_debugd"
#define PL_DBG_BIN_ALT       "/setting/a6400_usb_debugd.elf"
#define PL_DBG_BIN_TMP       "/tmp_bt/a6400_usb_debugd.elf"
#define PL_DBG_BIN_TMP_ALT   "/tmp_bt/usb_debugd.elf"
#define PL_DBG_BIN_PRISM     "/tmp_bt/prism_usb_debugd.elf"
#define PL_DBG_ALLOW_FLAG    "/tmp_bt/prism/allow_dbg"
#define PL_MAX_OSD_MAPS      16u
#define PL_DBG_NODE          "/dev/usb/usb_extcmd"
#define PL_SHOT_RAM_PATH     "/tmp_bt/prism/shot.ppm"
#define PL_SHOT_RAM_TMP      "/tmp_bt/prism/shot.ppm.tmp"
#define PL_SHOT_RAW_PATH     "/tmp_bt/prism/shot.bin"
#define PL_SHOT_RAW_TMP      "/tmp_bt/prism/shot.bin.tmp"
#define PL_CMD_TMP           "/tmp_bt/prism/cmd.tmp"
#define PL_SHOT_RAW_MAGIC    0x48534C50u /* "PLSH" */
#define PL_PTP_RD_MAGIC      0x30524C50u /* "PLR0" */
#define PL_PTP_SEEK_MAGIC    0x30534C50u /* "PLS0" */
#define PL_PTP_WR_MAGIC      0x30574C50u /* "PLW0" */
#define PL_PTP_UP_MAGIC      0x30554C50u /* "PLU0" */
#define PL_SHOT_MAX_BYTES    (640u * 480u * 2u)

/* PTP 0x9203 (0xD2FE) Data-In channel IDs */
#define PL_CH_STATUS         0u
#define PL_CH_RESULTS        1u
#define PL_CH_MODS           2u
#define PL_CH_EVENTS         3u
#define PL_CH_MAPS           4u
#define PL_CH_PEEK           5u
#define PL_CH_READ           6u
#define PL_CH_SELFTEST       7u
#define PL_CH_SHOT_BUF       8u
#define PL_CH_LOADER_LOG     9u
#define PL_CH_RELOAD_RES     10u
#define PL_CH_AUTOBOOT_LOG   11u
#define PL_CH_FLIGHT         12u

/* Slice 3 in-RAM flight-recorder ring */
#define PL_FLIGHT_CAP        64u
#define PL_FLT_UI_ENTER      1u
#define PL_FLT_UI_EXIT       2u
#define PL_FLT_CMD           3u
#define PL_FLT_USB_STEP      4u
#define PL_FLT_POWER_OFF     5u
#define PL_FLT_WAKE          6u
#define PL_FLT_SHOT          7u
#define PL_FLT_RELOAD        8u
#define PL_FLT_DBG           9u

#define PL_O_WR_APPEND       0x401

/* ARM Linux syscall constants */
#define PL_O_NONBLOCK        0x800
#define PL_O_WR_TRUNC        0x201
#define PL_O_WR_CREAT_TRUNC  0x241
#define PL_O_WR_CREAT_APP    0x441
#define PL_O_SYNC            0x101000
#define PL_CLONE_VM          0x00000100u
#define PL_CLONE_FS          0x00000200u
#define PL_CLONE_FILES       0x00000400u
#define PL_CLONE_SIGHAND     0x00000800u
#define PL_CLONE_VFORK       0x00004000u
#define PL_CLONE_THREAD      0x00010000u
#define PL_CLONE_SYSVSEM     0x00040000u
#define PL_SIGBUS            7
#define PL_SIGILL            4
#define PL_SIGABRT           6
#define PL_SIGCHLD           17u
#define PL_SIGTERM           15
#define PL_SA_SIGINFO        0x00000004u
#define PL_SA_ONSTACK        0x08000000u
#define PL_SA_RESETHAND      0x80000000u
#define PL_SS_DISABLE        2
#define PL_CRASH_STACK_SIZE  4096u
#define PL_CRASH_PATH        "/tmp_bt/prism/crash.txt"
#define PL_KMSG_PATH         "/tmp_bt/prism/kmsg"
#define PL_WNOHANG           1
#define PL_EFAULT            14

#define PL_MAX_PEEK          4096u
#define PL_MAX_READ          65536u
#define PL_MAX_DUMP          (256u * 1024u)

#ifndef __ASSEMBLER__

typedef struct {
    uint32_t ts_ms;
    uint32_t kind;     /* 1 = key/ev, 2 = touch */
    uint32_t a;        /* event_id or touch kind */
    uint32_t b;        /* (type<<8)|flag or (px<<16)|(py&0xffff) */
} PlEvent;

typedef struct {
    uint32_t kind;
    uint32_t a;
    uint32_t b;
    uint32_t c;
    uint32_t seq;
    char     arg[44];
} PlUiCmd;

typedef struct {
    uint32_t magic;         /* PL_HB_MAGIC ("PLHB") */
    uint32_t version;       /* PL_HB_VER (1) */
    uint32_t pid;           /* im.elf PID */
    uint32_t ui_tid;        /* Sony UI thread TID */
    uint32_t helper_tid;    /* PrismLink helper thread TID */
    uint32_t ui_hb_seq;     /* incremented on Sony UI thread (PL_UI_PING / UI drain) */
    uint32_t helper_hb_seq; /* incremented on helper thread tick */
    uint32_t flags;         /* bit0=ml_ctrl_en, bit1=suspending, bit2=live_view */
} PlHeartbeat;

_Static_assert(sizeof(PlHeartbeat) == 32u, "PlHeartbeat ABI");

typedef struct {
    uint32_t ts_ms;
    uint32_t tag;   /* (kind & 0xffffu) | ((tid & 0xffffu) << 16) */
    uint32_t a;
    uint32_t b;
} PlFlightRec;

_Static_assert(sizeof(PlFlightRec) == 16u, "PlFlightRec ABI");

typedef struct {
    /* Fixed offsets read/written by prism_link_hooks.S */
    uint32_t tgt_idx;                   /* +0   (TGT1 bss_idx_off = 0) */
    uint32_t magic;                     /* +4   */
    uint32_t self_base;                 /* +8   */
    volatile uint32_t keypad_en;        /* +12  */
    volatile uint8_t  ptp_arg_latch;    /* +16  */
    volatile uint8_t  ptp_arg_valid;    /* +17  */
    volatile uint8_t  ptp_rd_armed;     /* +18  */
    volatile uint8_t  cmd_drops;        /* +19  (saturating CMD_RING drop counter) */
    volatile uint32_t hook_hits;        /* +20  */
    volatile uint32_t cmd_head;         /* +24  */
    volatile uint32_t cmd_tail;         /* +28  */
    uint16_t cmd_ring[PL_CMD_RING_CAP]; /* +32..+63 */
    volatile uint32_t usb_override;     /* +64: 0=stock, 1=pcremote, 2=msc */
    volatile uint32_t orig_bkup_read;   /* +68: saved BackupManager::Bkup_Read fn */
    volatile uint32_t orig_bkup_write;  /* +72: saved BackupManager::Bkup_Write fn */
    volatile uint32_t usb_hits;         /* +76 */

    /* UI-thread command queue (drained via BUS1 v2 ui_drain or matching EV thread) */
    volatile uint32_t ui_head;
    volatile uint32_t ui_tail;
    PlUiCmd  ui_q[PL_UI_Q_CAP];

    /* Helper thread lifecycle */
    volatile uint32_t stop_flag;
    volatile uint32_t thread_alive;
    volatile uint32_t thread_tid;
    uint32_t thread_stack_va;
    uint32_t ui_tid;
    uint32_t ml_ctrl_en;       /* 1 if BUS1 v2 ui_drain or ev_tid == ui_tid */
    uint32_t ev_tid;

    /* Mod Loader API pointers */
    uint32_t shim_va;
    uint32_t ui_api_va;
    uint32_t bus_api_va;
    uint32_t owner_tok;
    int32_t  ev_h;
    int32_t  ppf_h;
    int32_t  tch_h;
    int32_t  rnd_h;
    int32_t  uxc_h;
    int32_t  ui_drain_h;

    /* Service states */
    volatile uint32_t hud_mode;         /* 0=off, 1=corner, 2=full */
    volatile uint32_t evt_mode;         /* bit0=keys, bit1=touch, bit2=uxc */
    volatile uint32_t breadcrumbs_en;
    uint32_t usb_state;
    uint32_t usb_got_installed;
    uint32_t view_base;
    uint32_t libobj_base;
    uint32_t usb_base;
    uint32_t saved_view_got;
    uint32_t saved_obj_got;
    uint32_t saved_view_wgot;
    uint32_t saved_obj_wgot;
    uint32_t dbg_pid;
    uint32_t dbg_state;
    uint32_t ack_seq;
    uint32_t last_rc;
    uint32_t boot_uptime_ms;

    /* PPF / HUD / GFX / Async Shot telemetry */
    volatile uint32_t ppf_frames;
    volatile uint32_t ppf_win_ms;
    volatile uint32_t ppf_win_frames;
    volatile uint32_t ppf_fps_x10;
    volatile uint32_t hud_draws;
    uint32_t gfx_ctx_off;
    uint32_t osd_src;                   /* 0=none, 1=gfx_ctx */
    uint32_t osd_va;
    uint32_t osd_w;
    uint32_t osd_h;
    uint32_t osd_stride;
    volatile uint32_t shot_state;       /* 0=idle, 1=armed, 2=captured */
    uint32_t shot_ram;                  /* bit0=RAM dst, bit1=2x2 half-res */
    uint32_t shot_buf_va;
    uint32_t shot_buf_cap;
    uint32_t shot_w;
    uint32_t shot_h;
    uint32_t shot_stride;
    uint32_t shot_bytes;
    uint32_t shot_count;

    /* Active screen/status cache */
    uint32_t last_live_view;
    uint32_t last_rss_kb;
    uint32_t last_threads;
    uint32_t mod_list_ver;
    uint32_t status_dirty;
    uint32_t ui_need_status;

    /* Event ring buffer */
    volatile uint32_t evt_head;
    volatile uint32_t evt_count;
    PlEvent  evt_ring[PL_EVT_RING_CAP];

    /* Strings & helper-thread scratch buffers (zero disk size) */
    char     last_msg[64];
    char     last_uxc[32];
    char     sd_mount[48];
    char     cmd_buf[1024];
    char     io_buf[2048];
    char     line_buf[256];
    char     path_buf[128];

    /* Bidirectional PTP 0x9203/0x9205 (0xD2FE) + fast wakeup (appended to keep fixed asm offsets intact) */
    volatile uint32_t cmd_kick;
    volatile uint32_t shot_ready;
    volatile uint32_t ptp_rd_chan;
    volatile uint32_t ptp_rd_off;
    volatile uint32_t ptp_io_hits;

    /* Active front-buffer render OSD map cache & live USB switch trigger */
    uint32_t osd_map_count;
    uint32_t osd_map_pa[PL_MAX_OSD_MAPS];
    uint32_t osd_map_va[PL_MAX_OSD_MAPS];
    uint32_t osd_map_sz[PL_MAX_OSD_MAPS];
    volatile uint32_t osd_miss_pa;
    volatile uint32_t render_hits;
    volatile uint32_t hud_was_drawn;
    volatile uint32_t usb_apply_pending; /* 0=idle, 1=pcremote, 2=msc, 3=stock */
    uint32_t shot_armed_ms;
    volatile uint32_t plu0_errs;
    uint32_t last_tmp_free_kb;
    uint32_t shot_ppf_ticks;
    uint32_t boot_guard_done;

    /* Phase 1 concurrency hardening fields (appended to keep all existing offsets intact) */
    volatile uint32_t ptp_shot_readers;
    volatile uint32_t ptp_rd_armed_ms;
    volatile uint32_t last_uptime_ms;
    volatile uint32_t sync_lock;
    volatile uint32_t boot_want_pc;

    /* Phase 2 freeze-detection & telemetry fields (appended at end) */
    volatile uint32_t ui_hb_seq;
    volatile uint32_t ui_hb_ms;
    volatile uint32_t helper_hb_seq;
    volatile uint32_t suspending;
    uint32_t watch_active;
    uint32_t last_mem_avail_kb;
    uint32_t hb_ping_ms;
    char     last_cmd[24];
    char     boot_id[40];

    /* Slice 3 in-RAM flight-recorder ring (1,032 B .bss, 0 B on disk) */
    volatile uint32_t flight_head;
    volatile uint32_t flight_count;
    PlFlightRec       flight_ring[PL_FLIGHT_CAP];

    /* Slice 4 opt-in crash-guard state (default OFF; 92 B .bss, 0 B on disk) */
    uint32_t crash_guard_en;
    uint32_t crash_stack_va;
    int32_t  crash_kmsg_fd;
    uint32_t crash_saved_sa[4][5];
    uint32_t shot_buf_last_ms;
} PrismLinkState;

_Static_assert(__builtin_offsetof(PrismLinkState, tgt_idx) == PL_OFF_TGT_IDX, "tgt_idx off");
_Static_assert(__builtin_offsetof(PrismLinkState, keypad_en) == PL_OFF_KEYPAD_EN, "keypad_en off");
_Static_assert(__builtin_offsetof(PrismLinkState, ptp_arg_latch) == PL_OFF_PTP_ARG_LATCH, "latch off");
_Static_assert(__builtin_offsetof(PrismLinkState, ptp_arg_valid) == PL_OFF_PTP_ARG_VALID, "valid off");
_Static_assert(__builtin_offsetof(PrismLinkState, ptp_rd_armed) == PL_OFF_PTP_RD_ARMED, "rd_armed off");
_Static_assert(__builtin_offsetof(PrismLinkState, hook_hits) == PL_OFF_HOOK_HITS, "hook_hits off");
_Static_assert(__builtin_offsetof(PrismLinkState, cmd_head) == PL_OFF_CMD_HEAD, "cmd_head off");
_Static_assert(__builtin_offsetof(PrismLinkState, cmd_tail) == PL_OFF_CMD_TAIL, "cmd_tail off");
_Static_assert(__builtin_offsetof(PrismLinkState, cmd_ring) == PL_OFF_CMD_RING, "cmd_ring off");
_Static_assert(__builtin_offsetof(PrismLinkState, usb_override) == PL_OFF_USB_OVERRIDE, "usb_override off");
_Static_assert(__builtin_offsetof(PrismLinkState, orig_bkup_read) == PL_OFF_ORIG_BKUP_READ, "orig_bkup_read off");
_Static_assert(__builtin_offsetof(PrismLinkState, orig_bkup_write) == PL_OFF_ORIG_BKUP_WRITE, "orig_bkup_write off");
_Static_assert(__builtin_offsetof(PrismLinkState, usb_hits) == PL_OFF_USB_HITS, "usb_hits off");
_Static_assert(__builtin_offsetof(PrismLinkState, thread_alive) == 604u, "thread_alive off");
_Static_assert(sizeof(PrismLinkState) <= PL_BSS_SIZE, "PrismLinkState exceeds PL_BSS_SIZE");

/* Extra ARM EABI syscall wrappers */
static inline int pl_sc4(int n, int a, int b, int c, int d) {
    register int r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c, r3 __asm__("r3") = d;
    register int r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r7) : "memory");
    return r0;
}
static inline int pl_sc2(int n, int a, int b) { return ml_sc3(n, a, b, 0); }
static inline int pl_sc1(int n, int a) { return ml_sc3(n, a, 0, 0); }
static inline int pl_mkdir(const char *p, int mode) { return ml_sc3(39, (int)p, mode, 0); }
static inline int pl_rename(const char *oldp, const char *newp) { return ml_sc3(38, (int)oldp, (int)newp, 0); }
static inline int pl_fsync(int fd) { return pl_sc1(118, fd); }
static inline int pl_sync(void) { return pl_sc1(36, 0); } /* __NR_sync */
static inline uint32_t pl_getpid(void) { return (uint32_t)ml_sc3(20, 0, 0, 0); }
static inline uint32_t pl_gettid(void) { return (uint32_t)ml_sc3(224, 0, 0, 0); }
static inline int pl_pipe(int fds[2]) { return pl_sc1(42, (int)fds); }
static inline int pl_kill(int pid, int sig) { return pl_sc2(37, pid, sig); }
static inline int pl_wait4(int pid, int *status, int opts) { return pl_sc4(114, pid, (int)status, opts, 0); }
static inline int pl_chmod(const char *path, uint32_t mode) { return pl_sc2(15, (int)path, (int)mode); }
static inline int pl_execve(const char *path, char *const argv[], char *const envp[]) {
    return ml_sc3(11, (int)path, (int)argv, (int)envp);
}
static inline int pl_fcntl(int fd, int cmd, int arg) { return ml_sc3(55, fd, cmd, arg); }
static inline int pl_lseek_set(int fd, uint32_t off) { return ml_sc3(19, fd, (int)off, 0); }
static inline int pl_lseek_end(int fd) { return ml_sc3(19, fd, 0, 2); }
static inline int pl_nanosleep(uint32_t sec, uint32_t nsec) {
    uint32_t req[2] = { sec, nsec };
    uint32_t rem[2] = { 0, 0 };
    return pl_sc2(162, (int)req, (int)rem);
}
static inline int pl_fork(void) {
    register int r0 __asm__("r0") = 0;
    register int r7 __asm__("r7") = 2; /* __NR_fork */
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7) : "memory");
    return r0;
}
static inline int pl_rt_sigaction(int sig, const void *act, void *oldact, uint32_t sigsetsize) {
    return pl_sc4(174, sig, (int)act, (int)oldact, (int)sigsetsize);
}
static inline int pl_mknod(const char *path, uint32_t mode, uint32_t dev) {
    return ml_sc3(14, (int)path, (int)mode, (int)dev);
}
static inline int pl_sigaltstack(const void *ss, void *oss) {
    return pl_sc2(186, (int)ss, (int)oss);
}
static inline int pl_tgkill(int tgid, int tid, int sig) {
    return ml_sc3(268, tgid, tid, sig);
}
static inline int pl_statfs64(const char *path, uint32_t sz, void *buf) {
    return ml_sc3(266, (int)path, (int)sz, (int)buf);
}
static inline int pl_ftruncate(int fd, uint32_t len) {
    return pl_sc2(93, fd, (int)len);
}
static inline uint32_t pl_mmap_ro_sync(int fd, uint32_t len, uint32_t pgoff) {
    register int r0 __asm__("r0") = 0;
    register int r1 __asm__("r1") = (int)((len + 0xfffu) & ~0xfffu);
    register int r2 __asm__("r2") = 1; /* PROT_READ */
    register int r3 __asm__("r3") = 1; /* MAP_SHARED */
    register int r4 __asm__("r4") = fd;
    register int r5 __asm__("r5") = (int)pgoff;
    register int r7 __asm__("r7") = 192; /* mmap2 */
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return (uint32_t)r0 >= 0xfffff000u ? 0u : (uint32_t)r0;
}
static inline uint32_t pl_mmap_rw(uint32_t len) {
    register int r0 __asm__("r0") = 0;
    register int r1 __asm__("r1") = (int)((len + 0xfffu) & ~0xfffu);
    register int r2 __asm__("r2") = 3; /* PROT_READ | PROT_WRITE */
    register int r3 __asm__("r3") = ML_MAP_ANON_PRIV;
    register int r4 __asm__("r4") = -1;
    register int r5 __asm__("r5") = 0;
    register int r7 __asm__("r7") = 192; /* mmap2 */
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return (uint32_t)r0 >= 0xfffff000u ? 0u : (uint32_t)r0;
}
static inline void pl_exit(int code) {
    register int r0 __asm__("r0") = code;
    register int r7 __asm__("r7") = 1;
    __asm__ volatile("svc #0" :: "r"(r0), "r"(r7) : "memory");
    __builtin_unreachable();
}

/* Helpers implemented in prism_link_hooks.S (clean stack switch, PIC base/bss, GOT wrappers). */
extern int pl_clone_thread(uint32_t stack_top, void (*fn)(void *), void *arg);
extern int pl_vfork_exec(const char *path, char *const argv[], char *const envp[]);
extern int pl_bkup_read_wrap(int key, void *out);
extern int pl_bkup_write_wrap(int key, const void *in);
extern uint32_t pl_get_bkup_read_wrap(void);
extern uint32_t pl_get_bkup_write_wrap(void);
extern uint32_t pl_get_sigbus_handler(void);
extern uint32_t pl_get_crash_handler(void);
extern uint32_t pl_self_base(void);
extern PrismLinkState *pl_get_bss_ptr(void);

/* Compile-time gate: enabled in Phase 2 with strict runtime thread safety
 * (BUS1 v2 ui_drain runs on core UI thread, or EV callback only when ev_tid == ui_tid). */
#ifndef PL_ENABLE_ML_CTRL
#define PL_ENABLE_ML_CTRL 1
#endif

#endif /* !__ASSEMBLER__ */
#endif /* PRISM_LINK_H */
