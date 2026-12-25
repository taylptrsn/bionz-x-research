/* Freestanding, zero-libc, static ARMv7 report-only freeze watchdog daemon
 * for Sony CXD90045 cameras running PrismLink.mod (Phase 2).
 *
 * Safety invariants:
 *   - Strictly report-only: NO SYS_reboot (#88), NO /dev/mem, NO /dev/stream,
 *     NO ptrace, NO internal flash (nflash) writes.
 *   - Sleeps strictly in interruptible nanosleep(1s) so suspend freezing (5 s
 *     deadline in kernel/power/suspend.c:214, E2760) always succeeds.
 *   - Uses CLOCK_MONOTONIC + (CLOCK_BOOTTIME - CLOCK_MONOTONIC) delta to detect
 *     mem suspend/wake (E0895) and avoid false-positive freeze reports.
 *   - Opt-in SysRq 'w' (+ klog tail) fires ONLY if /tmp_bt/prism/watchd.sysrq exists.
 *   - Opt-in SD mirror writes ONLY if /tmp_bt/prism/watchd.sd exists and /proc/mounts
 *     resolves a non-nflash /dev/mmca* mountpoint (E0222).
 */
#include <stdint.h>

#define PL_HB_MAGIC        0x42484C50u /* "PLHB" */
#define PL_HB_VER          1u
#define REPORT_CAP         32768u
#define LOW_MEM_FLOOR_KB   8192u
#define DEFAULT_THRESH_S   15u
#define MIN_THRESH_S       5u
#define MAX_THRESH_S       300u
#define WAKE_JUMP_MS       1500
#define WAKE_GRACE_S       10u

#define O_RDONLY           0
#define O_WRONLY           1
#define O_CREAT            0100
#define O_TRUNC            01000
#define O_NOFOLLOW         0400000
#define O_NONBLOCK         04000
#define F_SETLK            6
#define F_WRLCK            1
#define SIGINT             2
#define SIGTERM            15
#define CLOCK_REALTIME     0
#define CLOCK_MONOTONIC    1
#define CLOCK_BOOTTIME     7

#define SYS_exit           1
#define SYS_read           3
#define SYS_write          4
#define SYS_open           5
#define SYS_close          6
#define SYS_unlink         10
#define SYS_getpid         20
#define SYS_rename         38
#define SYS_mkdir          39
#define SYS_fcntl          55
#define SYS_syslog         103
#define SYS_fsync          118
#define SYS_nanosleep      162
#define SYS_rt_sigaction   174
#define SYS_getdents64     217
#define SYS_clock_gettime  263

struct pl_heartbeat {
    uint32_t magic;
    uint32_t version;
    uint32_t pid;
    uint32_t ui_tid;
    uint32_t helper_tid;
    uint32_t ui_hb_seq;
    uint32_t helper_hb_seq;
    uint32_t flags; /* bit0=ml_ctrl_en, bit1=suspending, bit2=live_view */
};

struct timespec_s {
    int32_t tv_sec;
    int32_t tv_nsec;
};

struct flock_s {
    int16_t l_type;
    int16_t l_whence;
    int32_t l_start;
    int32_t l_len;
    int32_t l_pid;
};

struct k_sigaction {
    void     (*ksa_handler)(int);
    uint32_t ksa_flags;
    void     (*ksa_restorer)(void);
    uint32_t ksa_mask[2];
};

struct linux_dirent64 {
    uint64_t d_ino;
    int64_t  d_off;
    uint16_t d_reclen;
    uint8_t  d_type;
    char     d_name[];
};

_Static_assert(sizeof(struct pl_heartbeat) == 32u, "PlHeartbeat ABI");

enum wd_state {
    WD_OK = 0,
    WD_NO_HB = 1,
    WD_SUSPENDING = 2,
    WD_WAKE_GRACE = 3,
    WD_STALLED = 4,
    WD_IM_GONE = 5
};

struct wd_ctx {
    uint32_t thresh_s;
    uint32_t have_hb;
    uint32_t last_im_pid;
    uint32_t last_ui_hb;
    uint32_t last_helper_hb;
    uint32_t stall_s;
    uint32_t wake_grace_s;
    uint32_t wake_count;
    uint32_t dump_count;
    uint32_t reported;
    uint32_t last_state;
    uint32_t last_status_ms;
    int64_t  last_mono_ms;
    int64_t  last_boot_diff_ms;
    uint32_t have_clock;
    uint32_t own_pid;
    uint32_t avail_kb;
    uint32_t low_mem;
    int      boot_clock_id;
};

#ifdef PRISM_WATCHD_HOST_TEST
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
static const char *g_host_root = "";
static char g_path_tmp[4][512];
static uint32_t g_path_idx = 0;
static const char *wd_path(const char *p) {
    char *dst = g_path_tmp[g_path_idx++ & 3u];
    snprintf(dst, 512, "%s%s", g_host_root, p);
    return dst;
}
static int32_t wd_open(const char *p, int flags, int mode) { return open(wd_path(p), flags, mode); }
static int32_t wd_read(int32_t fd, void *buf, uint32_t n) { return (int32_t)read(fd, buf, n); }
static int32_t wd_write(int32_t fd, const void *buf, uint32_t n) { return (int32_t)write(fd, buf, n); }
static int32_t wd_close(int32_t fd) { return close(fd); }
static int32_t wd_unlink(const char *p) { return unlink(wd_path(p)); }
static int32_t wd_mkdir(const char *p, int mode) { return mkdir(wd_path(p), (mode_t)mode); }
static int32_t wd_fsync(int32_t fd) { return fsync(fd); }
static int32_t wd_rename(const char *a, const char *b) {
    char ba[512], bb[512];
    snprintf(ba, sizeof(ba), "%s%s", g_host_root, a);
    snprintf(bb, sizeof(bb), "%s%s", g_host_root, b);
    return rename(ba, bb);
}
static char g_klog_buf[65536];
static int32_t wd_syslog_tail(char *dst, uint32_t max_bytes) {
    int32_t fd = wd_open("/proc/klog", O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) return 0;
    uint32_t tot = 0u;
    while (tot < sizeof(g_klog_buf)) {
        int32_t n = wd_read(fd, g_klog_buf + tot, (uint32_t)sizeof(g_klog_buf) - tot);
        if (n <= 0) break;
        tot += (uint32_t)n;
    }
    wd_close(fd);
    uint32_t off = (tot > max_bytes) ? (tot - max_bytes) : 0u;
    uint32_t len = tot - off;
    for (uint32_t i = 0; i < len; i++) dst[i] = g_klog_buf[off + i];
    return (int32_t)len;
}
#else
static inline int32_t sc0(int32_t n) {
    register int32_t r0 __asm__("r0") = 0;
    register int32_t r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7) : "memory");
    return r0;
}
static inline int32_t sc1(int32_t n, int32_t a) {
    register int32_t r0 __asm__("r0") = a;
    register int32_t r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7) : "memory");
    return r0;
}
static inline int32_t sc2(int32_t n, int32_t a, int32_t b) {
    register int32_t r0 __asm__("r0") = a;
    register int32_t r1 __asm__("r1") = b;
    register int32_t r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r7) : "memory");
    return r0;
}
static inline int32_t sc3(int32_t n, int32_t a, int32_t b, int32_t c) {
    register int32_t r0 __asm__("r0") = a;
    register int32_t r1 __asm__("r1") = b;
    register int32_t r2 __asm__("r2") = c;
    register int32_t r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}
static inline int32_t sc4(int32_t n, int32_t a, int32_t b, int32_t c, int32_t d) {
    register int32_t r0 __asm__("r0") = a;
    register int32_t r1 __asm__("r1") = b;
    register int32_t r2 __asm__("r2") = c;
    register int32_t r3 __asm__("r3") = d;
    register int32_t r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r7) : "memory");
    return r0;
}
static int32_t wd_open(const char *p, int flags, int mode) {
    return sc3(SYS_open, (int32_t)(uintptr_t)p, flags, mode);
}
static int32_t wd_read(int32_t fd, void *buf, uint32_t n) {
    return sc3(SYS_read, fd, (int32_t)(uintptr_t)buf, (int32_t)n);
}
static int32_t wd_write(int32_t fd, const void *buf, uint32_t n) {
    return sc3(SYS_write, fd, (int32_t)(uintptr_t)buf, (int32_t)n);
}
static int32_t wd_close(int32_t fd) { return sc1(SYS_close, fd); }
static int32_t wd_unlink(const char *p) { return sc1(SYS_unlink, (int32_t)(uintptr_t)p); }
static int32_t wd_mkdir(const char *p, int mode) { return sc2(SYS_mkdir, (int32_t)(uintptr_t)p, mode); }
static int32_t wd_fsync(int32_t fd) { return sc1(SYS_fsync, fd); }
static int32_t wd_rename(const char *a, const char *b) {
    return sc2(SYS_rename, (int32_t)(uintptr_t)a, (int32_t)(uintptr_t)b);
}
static char g_klog_buf[65536];
static int32_t wd_syslog_tail(char *dst, uint32_t max_bytes) {
    int32_t tot = sc3(SYS_syslog, 3 /* SYSLOG_ACTION_READ_ALL */,
                      (int32_t)(uintptr_t)g_klog_buf, (int32_t)sizeof(g_klog_buf));
    if (tot <= 0) return 0;
    uint32_t utot = (uint32_t)tot;
    if (utot > sizeof(g_klog_buf)) utot = (uint32_t)sizeof(g_klog_buf);
    uint32_t off = (utot > max_bytes) ? (utot - max_bytes) : 0u;
    uint32_t len = utot - off;
    for (uint32_t i = 0; i < len; i++) dst[i] = g_klog_buf[off + i];
    return (int32_t)len;
}
static volatile int g_stopping = 0;
static void on_stop_sig(int sig) { (void)sig; g_stopping = 1; }
#endif

static char g_report[REPORT_CAP];
static char g_scratch[1024];
static char g_line[512];
static char g_dirbuf[2048];
static struct wd_ctx g_ctx;

static void zmem(void *p, uint32_t n) {
    uint8_t *b = (uint8_t *)p;
    for (uint32_t i = 0; i < n; i++) b[i] = 0;
}
static int seq_str(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}
static int s_starts(const char *s, const char *p) {
    while (*p) { if (*s++ != *p++) return 0; }
    return 1;
}
static int s_contains(const char *s, const char *sub) {
    for (uint32_t i = 0; s[i]; i++) {
        uint32_t k = 0;
        while (sub[k] && s[i + k] == sub[k]) k++;
        if (!sub[k]) return 1;
    }
    return 0;
}
static int is_digits(const char *s) {
    if (!s[0]) return 0;
    for (uint32_t i = 0; s[i]; i++) {
        if (s[i] < '0' || s[i] > '9') return 0;
    }
    return 1;
}
static uint32_t parse_u32(const char *s) {
    uint32_t v = 0u;
    while (*s == ' ' || *s == '\t') s++;
    while (*s >= '0' && *s <= '9') { v = v * 10u + (uint32_t)(*s - '0'); s++; }
    return v;
}
static void strip_nl(char *s) {
    for (uint32_t i = 0; s[i]; i++) {
        if (s[i] == '\n' || s[i] == '\r') { s[i] = 0; break; }
    }
}
static uint32_t app_str(char *dst, uint32_t pos, uint32_t cap, const char *s) {
    while (*s && pos < cap) dst[pos++] = *s++;
    return pos;
}
static uint32_t app_ch(char *dst, uint32_t pos, uint32_t cap, char c) {
    if (pos < cap) dst[pos++] = c;
    return pos;
}
static uint32_t app_u32(char *dst, uint32_t pos, uint32_t cap, uint32_t v) {
    static const uint32_t p10[9] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u
    };
    int started = 0;
    for (uint32_t i = 0; i < 9u; i++) {
        uint32_t d = 0u, dv = p10[i];
        while (v >= dv) { v -= dv; d++; __asm__("" : "+r"(v), "+r"(d)); }
        if (d || started) {
            pos = app_ch(dst, pos, cap, (char)('0' + d));
            started = 1;
        }
    }
    return app_ch(dst, pos, cap, (char)('0' + v));
}

static int read_small(const char *path, char *buf, uint32_t cap) {
    if (!cap) return 0;
    buf[0] = 0;
    int32_t fd = wd_open(path, O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) return 0;
    int32_t n = wd_read(fd, buf, cap - 1u);
    wd_close(fd);
    if (n <= 0) { buf[0] = 0; return 0; }
    buf[n] = 0;
    return n;
}

static int atomic_write_sync(const char *tmp, const char *dst, const void *buf, uint32_t len, int do_sync) {
    int32_t fd = wd_open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0644);
    if (fd < 0) return -1;
    uint32_t off = 0u;
    while (off < len) {
        int32_t n = wd_write(fd, (const uint8_t *)buf + off, len - off);
        if (n <= 0) { wd_close(fd); wd_unlink(tmp); return -1; }
        off += (uint32_t)n;
    }
    if (do_sync) wd_fsync(fd);
    wd_close(fd);
    return wd_rename(tmp, dst);
}

static int atomic_write(const char *tmp, const char *dst, const void *buf, uint32_t len) {
    return atomic_write_sync(tmp, dst, buf, len, 0);
}

static const char *state_name(uint32_t st) {
    switch (st) {
    case WD_OK: return "ok";
    case WD_NO_HB: return "no_hb";
    case WD_SUSPENDING: return "suspending";
    case WD_WAKE_GRACE: return "wake_grace";
    case WD_STALLED: return "stalled";
    case WD_IM_GONE: return "im_gone";
    default: return "unknown";
    }
}

static uint32_t read_mem_avail_kb(void) {
    if (!read_small("/proc/meminfo", g_scratch, sizeof(g_scratch))) return 0u;
    uint32_t mem_free = 0u, inactive_file = 0u;
    const char *p = g_scratch;
    while (*p) {
        if (s_starts(p, "MemFree:")) mem_free = parse_u32(p + 8);
        else if (s_starts(p, "Inactive(file):")) inactive_file = parse_u32(p + 15);
        while (*p && *p != '\n') p++;
        if (*p == '\n') p++;
    }
    return mem_free + inactive_file;
}

static int check_im_alive(uint32_t im_pid) {
    if (!im_pid) return 0;
    char path[48], comm[32];
    uint32_t p = 0u;
    p = app_str(path, p, 47u, "/proc/");
    p = app_u32(path, p, 47u, im_pid);
    p = app_str(path, p, 47u, "/comm");
    path[p] = 0;
    if (!read_small(path, comm, sizeof(comm))) return 0;
    strip_nl(comm);
    return seq_str(comm, "im.elf");
}

static int is_idle_wchan(const char *wc) {
    if (!wc[0] || seq_str(wc, "0")) return 1;
    return seq_str(wc, "futex_wait_queue_me") ||
           seq_str(wc, "poll_schedule_timeout") ||
           seq_str(wc, "hrtimer_nanosleep") ||
           seq_str(wc, "ep_poll") ||
           seq_str(wc, "pipe_wait") ||
           seq_str(wc, "do_select") ||
           seq_str(wc, "sigsuspend") ||
           seq_str(wc, "rt_sigtimedwait") ||
           seq_str(wc, "osal_rcv_msg_tmo") ||
           seq_str(wc, "__k_4u_wait_cb") ||
           seq_str(wc, "utimer_res_sleep");
}

static char parse_stat_state(const char *stat_line) {
    const char *rp = 0;
    for (const char *p = stat_line; *p; p++) {
        if (*p == ')') rp = p;
    }
    if (!rp || rp[1] != ' ' || !rp[2]) return '?';
    return rp[2];
}

static uint32_t append_file_lines(char *dst, uint32_t pos, uint32_t cap,
                                  const char *path, uint32_t max_lines) {
    int32_t fd = wd_open(path, O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) return app_str(dst, pos, cap, "(unavailable)\n");
    uint32_t lp = 0u, lines = 0u;
    int32_t n;
    while (lines < max_lines && pos + 8u < cap &&
           (n = wd_read(fd, g_scratch, sizeof(g_scratch))) > 0) {
        for (int32_t i = 0; i < n && lines < max_lines; i++) {
            char c = g_scratch[i];
            if (c == '\n') {
                g_line[lp] = 0;
                pos = app_str(dst, pos, cap, g_line);
                pos = app_ch(dst, pos, cap, '\n');
                lp = 0u;
                lines++;
            } else if (lp + 1u < sizeof(g_line)) {
                g_line[lp++] = c;
            }
        }
    }
    if (lp && lines < max_lines && pos + 8u < cap) {
        g_line[lp] = 0;
        pos = app_str(dst, pos, cap, g_line);
        pos = app_ch(dst, pos, cap, '\n');
    }
    wd_close(fd);
    return pos;
}

static int uipc_row_has_pending(const char *s) {
    while (*s == ' ' || *s == '\t') s++;
    if (!*s) return 0;
    while (*s && *s != ' ' && *s != '\t') s++;
    while (*s == ' ' || *s == '\t') s++;
    if (*s < '0' || *s > '9') return 0;
    uint32_t v = 0u;
    while (*s >= '0' && *s <= '9') {
        v = v * 10u + (uint32_t)(*s - '0');
        s++;
    }
    return v > 0u && (*s == 0 || *s == ' ' || *s == '\t');
}

static uint32_t append_uipc_highlights(char *dst, uint32_t pos, uint32_t cap) {
    int32_t fd = wd_open("/proc/osal/uipc", O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) return app_str(dst, pos, cap, "(unavailable)\n");
    uint32_t lp = 0u, line_no = 0u, matched = 0u;
    int in_msgq = 0;
    int32_t n;
    while (matched < 48u && pos + 16u < cap &&
           (n = wd_read(fd, g_scratch, sizeof(g_scratch))) > 0) {
        for (int32_t i = 0; i < n && matched < 48u; i++) {
            char c = g_scratch[i];
            if (c == '\n') {
                g_line[lp] = 0;
                int is_msgq_hdr = s_contains(g_line, "GMSGQ") || s_contains(g_line, "LMSGQ");
                if (is_msgq_hdr) {
                    in_msgq = 1;
                } else if (g_line[0] == 0 || s_starts(g_line, "===") || s_starts(g_line, "[")) {
                    in_msgq = 0;
                }
                int keep = (line_no < 6u) ||
                           is_msgq_hdr ||
                           s_contains(g_line, "F=1") ||
                           s_contains(g_line, "vblock") ||
                           (s_contains(g_line, "M=") && !s_contains(g_line, "M=0 ")) ||
                           (in_msgq && uipc_row_has_pending(g_line));
                if (keep && pos + lp + 2u < cap) {
                    pos = app_str(dst, pos, cap, g_line);
                    pos = app_ch(dst, pos, cap, '\n');
                    matched++;
                }
                lp = 0u;
                line_no++;
            } else if (lp + 1u < sizeof(g_line)) {
                g_line[lp++] = c;
            }
        }
    }
    wd_close(fd);
    return pos;
}

static void record_one_thread(char *dst, uint32_t *pos, uint32_t cap,
                              const char *tdir, const char *tid_name,
                              uint32_t ui_tid, uint32_t helper_tid,
                              uint32_t *total_out, uint32_t *stuck_out) {
    char base[96], path[112], comm[48], stat_buf[192], wchan[64];
    uint32_t bp = 0u;
    bp = app_str(base, bp, 95u, tdir);
    bp = app_ch(base, bp, 95u, '/');
    bp = app_str(base, bp, 95u, tid_name);
    base[bp] = 0;

    (*total_out)++;
    uint32_t tid_num = parse_u32(tid_name);
    int force_keep = (ui_tid && tid_num == ui_tid) || (helper_tid && tid_num == helper_tid);

    uint32_t pp = app_str(path, 0u, 111u, base);
    pp = app_str(path, pp, 111u, "/comm");
    path[pp] = 0;
    read_small(path, comm, sizeof(comm));
    strip_nl(comm);

    pp = app_str(path, 0u, 111u, base);
    pp = app_str(path, pp, 111u, "/stat");
    path[pp] = 0;
    read_small(path, stat_buf, sizeof(stat_buf));
    char st = parse_stat_state(stat_buf);

    pp = app_str(path, 0u, 111u, base);
    pp = app_str(path, pp, 111u, "/wchan");
    path[pp] = 0;
    read_small(path, wchan, sizeof(wchan));
    strip_nl(wchan);
    if (!wchan[0]) { wchan[0] = '0'; wchan[1] = 0; }

    if (!force_keep && st == 'S' && is_idle_wchan(wchan)) return;
    (*stuck_out)++;
    if (*pos + 160u < cap) {
        *pos = app_str(dst, *pos, cap, tid_name);
        *pos = app_ch(dst, *pos, cap, ' ');
        *pos = app_ch(dst, *pos, cap, st);
        *pos = app_ch(dst, *pos, cap, ' ');
        *pos = app_str(dst, *pos, cap, comm[0] ? comm : "?");
        *pos = app_ch(dst, *pos, cap, ' ');
        *pos = app_str(dst, *pos, cap, wchan);
        if (ui_tid && tid_num == ui_tid) *pos = app_str(dst, *pos, cap, " [UI]");
        else if (helper_tid && tid_num == helper_tid) *pos = app_str(dst, *pos, cap, " [HELPER]");
        *pos = app_ch(dst, *pos, cap, '\n');
    }
}

static uint32_t append_threads(char *dst, uint32_t pos, uint32_t cap, uint32_t im_pid,
                               uint32_t ui_tid, uint32_t helper_tid) {
    if (!im_pid) return app_str(dst, pos, cap, "(no im_pid)\n");
    char tdir[48];
    uint32_t tp = 0u;
    tp = app_str(tdir, tp, 47u, "/proc/");
    tp = app_u32(tdir, tp, 47u, im_pid);
    tp = app_str(tdir, tp, 47u, "/task");
    tdir[tp] = 0;

    uint32_t total = 0u, stuck = 0u;
#ifdef PRISM_WATCHD_HOST_TEST
    DIR *d = opendir(wd_path(tdir));
    if (!d) return app_str(dst, pos, cap, "(task dir unavailable)\n");
    struct dirent *de;
    while ((de = readdir(d))) {
        if (is_digits(de->d_name)) {
            record_one_thread(dst, &pos, cap, tdir, de->d_name, ui_tid, helper_tid, &total, &stuck);
        }
    }
    closedir(d);
#else
    int32_t dfd = wd_open(tdir, O_RDONLY | O_NONBLOCK, 0);
    if (dfd < 0) return app_str(dst, pos, cap, "(task dir unavailable)\n");
    for (;;) {
        int32_t n = sc3(SYS_getdents64, dfd, (int32_t)(uintptr_t)g_dirbuf, (int32_t)sizeof(g_dirbuf));
        if (n <= 0) break;
        int32_t off = 0;
        while (off < n) {
            const struct linux_dirent64 *ent = (const struct linux_dirent64 *)(g_dirbuf + off);
            if (ent->d_reclen == 0u) break;
            if (is_digits(ent->d_name)) {
                record_one_thread(dst, &pos, cap, tdir, ent->d_name, ui_tid, helper_tid, &total, &stuck);
            }
            off += ent->d_reclen;
        }
    }
    wd_close(dfd);
#endif
    pos = app_str(dst, pos, cap, "threads_total=");
    pos = app_u32(dst, pos, cap, total);
    pos = app_str(dst, pos, cap, " threads_active_or_stuck=");
    pos = app_u32(dst, pos, cap, stuck);
    return app_ch(dst, pos, cap, '\n');
}

static int maybe_trigger_sysrq_w(void) {
    int32_t f = wd_open("/tmp_bt/prism/watchd.sysrq", O_RDONLY | O_NONBLOCK, 0);
    if (f < 0) return 0;
    wd_close(f);
    int32_t sr = wd_open("/proc/sysrq-trigger", O_WRONLY | O_NONBLOCK, 0);
    if (sr < 0) return 0;
    char ch = 'w';
    int32_t n = wd_write(sr, &ch, 1u);
    wd_close(sr);
    return n == 1;
}

static const char *next_tok_buf(const char *s, char *out, uint32_t cap) {
    while (*s == ' ' || *s == '\t') s++;
    uint32_t i = 0u;
    while (*s && *s != ' ' && *s != '\t' && i + 1u < cap) out[i++] = *s++;
    out[i] = 0;
    while (*s && *s != ' ' && *s != '\t') s++;
    return s;
}

static int match_sd_mount_line(const char *line, char *mnt_out, uint32_t cap) {
    char dev[64], mnt[64];
    const char *p = next_tok_buf(line, dev, sizeof(dev));
    next_tok_buf(p, mnt, sizeof(mnt));
    if (s_starts(dev, "/dev/mmca") &&
        !s_contains(dev, "nflash") &&
        !s_contains(mnt, "nflash") &&
        mnt[0] == '/' &&
        !s_contains(mnt, "..")) {
        uint32_t mp = app_str(mnt_out, 0u, cap - 1u, mnt);
        mnt_out[mp] = 0;
        return 1;
    }
    return 0;
}

static int find_sd_mount(char *mnt_out, uint32_t cap) {
    mnt_out[0] = 0;
    int32_t fd = wd_open("/proc/mounts", O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) return 0;
    uint32_t lp = 0u;
    int found = 0;
    int32_t n;
    while (!found && (n = wd_read(fd, g_scratch, sizeof(g_scratch))) > 0) {
        for (int32_t i = 0; i < n && !found; i++) {
            char c = g_scratch[i];
            if (c == '\n') {
                g_line[lp] = 0;
                found = match_sd_mount_line(g_line, mnt_out, cap);
                lp = 0u;
            } else if (lp + 1u < sizeof(g_line)) {
                g_line[lp++] = c;
            }
        }
    }
    if (!found && lp > 0u) {
        g_line[lp] = 0;
        found = match_sd_mount_line(g_line, mnt_out, cap);
    }
    wd_close(fd);
    return found;
}

static int maybe_mirror_report_sd(const char *up, const char *buf, uint32_t len) {
    int32_t flag = wd_open("/tmp_bt/prism/watchd.sd", O_RDONLY | O_NONBLOCK, 0);
    if (flag < 0) return 0;
    wd_close(flag);
    char mnt[64], dir[96], dst[144], tmp[152];
    if (!find_sd_mount(mnt, sizeof(mnt))) return 0;
    uint32_t dp = app_str(dir, 0u, sizeof(dir) - 1u, mnt);
    dp = app_str(dir, dp, sizeof(dir) - 1u, "/prism_diag");
    dir[dp] = 0;
    wd_mkdir(dir, 0755);
    uint32_t up_s = parse_u32(up);
    uint32_t fp = app_str(dst, 0u, sizeof(dst) - 1u, dir);
    fp = app_str(dst, fp, sizeof(dst) - 1u, "/freeze_");
    fp = app_u32(dst, fp, sizeof(dst) - 1u, up_s);
    fp = app_str(dst, fp, sizeof(dst) - 1u, ".txt");
    dst[fp] = 0;
    uint32_t tp = app_str(tmp, 0u, sizeof(tmp) - 1u, dst);
    tp = app_str(tmp, tp, sizeof(tmp) - 1u, ".tmp");
    tmp[tp] = 0;
    return atomic_write_sync(tmp, dst, buf, len, 1) == 0;
}

static void write_freeze_report(const struct wd_ctx *c, const char *reason,
                                const struct pl_heartbeat *hb) {
    uint32_t p = 0u;
    const uint32_t cap = REPORT_CAP - 1u;
    int sr = maybe_trigger_sysrq_w();
    char up[48], bid[48];
    read_small("/proc/uptime", up, sizeof(up));
    strip_nl(up);
    read_small("/proc/sys/kernel/random/boot_id", bid, sizeof(bid));
    strip_nl(bid);

    p = app_str(g_report, p, cap, "PRISM_FREEZE_REPORT v1\nreason=");
    p = app_str(g_report, p, cap, reason);
    p = app_str(g_report, p, cap, "\nuptime=");
    p = app_str(g_report, p, cap, up);
    p = app_str(g_report, p, cap, "\nboot_id=");
    p = app_str(g_report, p, cap, bid);
    p = app_str(g_report, p, cap, "\nim_pid=");
    p = app_u32(g_report, p, cap, hb ? hb->pid : c->last_im_pid);
    p = app_str(g_report, p, cap, " ui_hb=");
    p = app_u32(g_report, p, cap, hb ? hb->ui_hb_seq : c->last_ui_hb);
    p = app_str(g_report, p, cap, " helper_hb=");
    p = app_u32(g_report, p, cap, hb ? hb->helper_hb_seq : c->last_helper_hb);
    p = app_str(g_report, p, cap, " stall_s=");
    p = app_u32(g_report, p, cap, c->stall_s);
    p = app_str(g_report, p, cap, " wakes=");
    p = app_u32(g_report, p, cap, c->wake_count);
    p = app_str(g_report, p, cap, " avail_kb=");
    p = app_u32(g_report, p, cap, c->avail_kb);
    p = app_str(g_report, p, cap, " sysrq_w=");
    p = app_u32(g_report, p, cap, (uint32_t)sr);
    p = app_str(g_report, p, cap, "\n\n=== THREADS (active/stuck) ===\n");
    p = append_threads(g_report, p, cap, hb ? hb->pid : c->last_im_pid,
                       hb ? hb->ui_tid : 0u, hb ? hb->helper_tid : 0u);
    p = app_str(g_report, p, cap, "\n=== OSAL UIPC ===\n");
    p = append_uipc_highlights(g_report, p, cap);
    p = app_str(g_report, p, cap, "\n=== DMM INFO ===\n");
    p = append_file_lines(g_report, p, cap, "/proc/udm/dmm_info", 8u);
    p = app_str(g_report, p, cap, "\n=== DMM RULE ===\n");
    p = append_file_lines(g_report, p, cap, "/proc/udm/dmm_rule", 4u);
    p = app_str(g_report, p, cap, "\n=== DMM UNITS ===\n");
    p = append_file_lines(g_report, p, cap, "/proc/udm/dmm_units", 32u);
    p = app_str(g_report, p, cap, "\n=== DMM LOG ===\n");
    p = append_file_lines(g_report, p, cap, "/proc/udm/dmm_log", 40u);
    p = app_str(g_report, p, cap, "\n=== TMONITOR ===\n");
    p = append_file_lines(g_report, p, cap, "/proc/tmonitor", 40u);
    if (sr && p + 64u < cap) {
        p = app_str(g_report, p, cap, "\n=== SYSRQ / KLOG TAIL ===\n");
        uint32_t avail = cap - p;
        if (avail > 4096u) avail = 4096u;
        int32_t kn = wd_syslog_tail(g_report + p, avail);
        if (kn > 0) p += (uint32_t)kn;
    }
    g_report[p] = 0;
    atomic_write("/tmp_bt/prism/freeze_report.txt.tmp",
                 "/tmp_bt/prism/freeze_report.txt", g_report, p);
    maybe_mirror_report_sd(up, g_report, p);
}

static void write_status(const struct wd_ctx *c, uint32_t st) {
    char buf[256];
    uint32_t p = 0u;
    p = app_str(buf, p, 255u, "pid=");
    p = app_u32(buf, p, 255u, c->own_pid);
    p = app_str(buf, p, 255u, " im_pid=");
    p = app_u32(buf, p, 255u, c->last_im_pid);
    p = app_str(buf, p, 255u, " ui_hb=");
    p = app_u32(buf, p, 255u, c->last_ui_hb);
    p = app_str(buf, p, 255u, " helper_hb=");
    p = app_u32(buf, p, 255u, c->last_helper_hb);
    p = app_str(buf, p, 255u, " stall_s=");
    p = app_u32(buf, p, 255u, c->stall_s);
    p = app_str(buf, p, 255u, " wakes=");
    p = app_u32(buf, p, 255u, c->wake_count);
    p = app_str(buf, p, 255u, " avail_kb=");
    p = app_u32(buf, p, 255u, c->avail_kb);
    p = app_str(buf, p, 255u, " low_mem=");
    p = app_u32(buf, p, 255u, c->low_mem);
    p = app_str(buf, p, 255u, " dumps=");
    p = app_u32(buf, p, 255u, c->dump_count);
    p = app_str(buf, p, 255u, " state=");
    p = app_str(buf, p, 255u, state_name(st));
    p = app_ch(buf, p, 255u, '\n');
    atomic_write("/tmp_bt/prism/watchd.status.tmp",
                 "/tmp_bt/prism/watchd.status", buf, p);
}

static uint32_t div_u32(uint32_t v, uint32_t dv) {
    uint32_t q = 0u;
    while (v >= dv) { v -= dv; q++; __asm__("" : "+r"(v), "+r"(q)); }
    return q;
}

static void wd_step(struct wd_ctx *c, int64_t mono_ms, int64_t boot_ms) {
    uint32_t dt_s = 1u;
    int64_t diff_ms = boot_ms - mono_ms;
    if (c->have_clock) {
        int64_t dm = mono_ms - c->last_mono_ms;
        if (dm <= 0) dt_s = 0u;
        else if (dm > 60000) dt_s = 60u;
        else dt_s = div_u32((uint32_t)dm + 500u, 1000u);
        if (diff_ms - c->last_boot_diff_ms >= WAKE_JUMP_MS) {
            c->wake_count++;
            c->stall_s = 0u;
            c->wake_grace_s = WAKE_GRACE_S;
        }
    }
    c->have_clock = 1u;
    c->last_mono_ms = mono_ms;
    c->last_boot_diff_ms = diff_ms;

    c->avail_kb = read_mem_avail_kb();
    c->low_mem = (c->avail_kb > 0u && c->avail_kb < LOW_MEM_FLOOR_KB) ? 1u : 0u;

    struct pl_heartbeat hb;
    zmem(&hb, sizeof(hb));
    int32_t hfd = wd_open("/tmp_bt/prism/hb.bin", O_RDONLY | O_NONBLOCK, 0);
    int hb_ok = 0;
    if (hfd >= 0) {
        int32_t n = wd_read(hfd, &hb, sizeof(hb));
        wd_close(hfd);
        if (n == (int32_t)sizeof(hb) && hb.magic == PL_HB_MAGIC && hb.version == PL_HB_VER) {
            hb_ok = 1;
        }
    }

    uint32_t st = WD_NO_HB;
    if (!hb_ok) {
        if (c->have_hb && c->last_im_pid && !check_im_alive(c->last_im_pid)) {
            st = WD_IM_GONE;
            if (!c->reported) {
                c->reported = 1u;
                c->dump_count++;
                write_freeze_report(c, "im_gone", 0);
            }
        }
    } else if (!check_im_alive(hb.pid)) {
        st = WD_IM_GONE;
        c->last_im_pid = hb.pid;
        if (!c->reported) {
            c->reported = 1u;
            c->dump_count++;
            write_freeze_report(c, "im_gone", &hb);
        }
    } else {
        int fresh_hb = (!c->have_hb || hb.pid != c->last_im_pid);
        c->have_hb = 1u;
        c->last_im_pid = hb.pid;
        if (hb.flags & 2u) {
            c->stall_s = 0u;
            c->last_ui_hb = hb.ui_hb_seq;
            c->last_helper_hb = hb.helper_hb_seq;
            st = WD_SUSPENDING;
        } else if (c->wake_grace_s > 0u) {
            if (dt_s >= c->wake_grace_s) c->wake_grace_s = 0u;
            else c->wake_grace_s -= dt_s;
            c->last_ui_hb = hb.ui_hb_seq;
            c->last_helper_hb = hb.helper_hb_seq;
            c->stall_s = 0u;
            st = WD_WAKE_GRACE;
        } else {
            int ui_req = (hb.flags & 1u) != 0u;
            int ui_ok = !ui_req || fresh_hb || (hb.ui_hb_seq != c->last_ui_hb);
            int hl_ok = fresh_hb || (hb.helper_hb_seq != c->last_helper_hb);
            c->last_ui_hb = hb.ui_hb_seq;
            c->last_helper_hb = hb.helper_hb_seq;
            if (ui_ok && hl_ok) {
                c->stall_s = 0u;
                c->reported = 0u;
                st = WD_OK;
            } else {
                c->stall_s += dt_s;
                if (c->stall_s >= c->thresh_s) {
                    st = WD_STALLED;
                    if (!c->reported) {
                        c->reported = 1u;
                        c->dump_count++;
                        const char *why = (!ui_ok && !hl_ok) ? "ui_and_helper_stall"
                                        : (!ui_ok ? "ui_stall" : "helper_stall");
                        write_freeze_report(c, why, &hb);
                    }
                } else {
                    st = WD_OK;
                }
            }
        }
    }

    uint32_t now_ms = (uint32_t)mono_ms;
    if (st != c->last_state || !c->last_status_ms || now_ms - c->last_status_ms >= 5000u) {
        c->last_state = st;
        c->last_status_ms = now_ms;
        write_status(c, st);
    }
}

#ifndef PRISM_WATCHD_HOST_TEST
static int64_t read_clock_ms(int clk_id) {
    struct timespec_s ts = { 0, 0 };
    int32_t r = sc2(SYS_clock_gettime, clk_id, (int32_t)(uintptr_t)&ts);
    if (r < 0) return -1;
    uint32_t ns = (ts.tv_nsec > 0) ? (uint32_t)ts.tv_nsec : 0u;
    return (int64_t)ts.tv_sec * 1000 + (int64_t)div_u32(ns, 1000000u);
}

static void sleep_1s(void) {
    struct timespec_s ts = { 1, 0 };
    sc2(SYS_nanosleep, (int32_t)(uintptr_t)&ts, 0);
}

__attribute__((used))
static void watchd_main(uint32_t *sp) {
    static const char lock_path[] = "/tmp_bt/prism/watchd.lock";
    static const char pid_tmp[] = "/tmp_bt/prism/watchd.pid.tmp";
    static const char pid_path[] = "/tmp_bt/prism/watchd.pid";

    struct k_sigaction sa;
    zmem(&sa, sizeof(sa));
    sa.ksa_handler = on_stop_sig;
    sc4(SYS_rt_sigaction, SIGTERM, (int32_t)(uintptr_t)&sa, 0, 8);
    sc4(SYS_rt_sigaction, SIGINT, (int32_t)(uintptr_t)&sa, 0, 8);

    int32_t lock_fd = wd_open(lock_path, O_WRONLY | O_CREAT | O_NOFOLLOW, 0600);
    if (lock_fd < 0) sc1(SYS_exit, 2);
    struct flock_s fl;
    zmem(&fl, sizeof(fl));
    fl.l_type = F_WRLCK;
    if (sc3(SYS_fcntl, lock_fd, F_SETLK, (int32_t)(uintptr_t)&fl) < 0) {
        wd_close(lock_fd);
        sc1(SYS_exit, 0);
    }

    zmem(&g_ctx, sizeof(g_ctx));
    g_ctx.thresh_s = DEFAULT_THRESH_S;
    if (sp && sp[0] > 1u) {
        uint32_t v = parse_u32((const char *)sp[2]);
        if (v < MIN_THRESH_S) v = MIN_THRESH_S;
        if (v > MAX_THRESH_S) v = MAX_THRESH_S;
        g_ctx.thresh_s = v;
    }
    g_ctx.own_pid = (uint32_t)sc0(SYS_getpid);
    g_ctx.boot_clock_id = (read_clock_ms(CLOCK_BOOTTIME) >= 0) ? CLOCK_BOOTTIME : CLOCK_REALTIME;

    {
        char pbuf[24];
        uint32_t plen = app_u32(pbuf, 0u, 22u, g_ctx.own_pid);
        plen = app_ch(pbuf, plen, 23u, '\n');
        atomic_write(pid_tmp, pid_path, pbuf, plen);
    }

    while (!g_stopping) {
        int64_t mono_ms = read_clock_ms(CLOCK_MONOTONIC);
        int64_t boot_ms = read_clock_ms(g_ctx.boot_clock_id);
        if (mono_ms >= 0 && boot_ms >= 0) wd_step(&g_ctx, mono_ms, boot_ms);
        sleep_1s();
    }

    wd_unlink(pid_path);
    wd_unlink(lock_path);
    wd_close(lock_fd);
    sc1(SYS_exit, 0);
}

__attribute__((naked, visibility("default")))
void _start(void) {
    __asm__ volatile(
        "mov r0, sp\n"
        "bic sp, sp, #7\n"
        "bl watchd_main\n"
        "mov r0, #0\n"
        "mov r7, #1\n"
        "svc #0\n"
    );
}
#endif /* !PRISM_WATCHD_HOST_TEST */
