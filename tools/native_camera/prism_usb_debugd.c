/* Freestanding, zero-libc, static ARMv7 USB debugger daemon (Protocol v2)
 * for Sony CXD90045 cameras exposing /dev/usb/usb_extcmd (feature 0x23, opcode 0x7A).
 *
 * MSC-only invariant (E0401 §7): Sony's PC Remote server exposes no usb_extcmd transport.
 * Safety invariants:
 *   - Never opens /dev/mem or /dev/stream; never writes internal flash (nflash).
 *   - OP_READ rejects "..", "/dev/mem", "/dev/stream", and "nflash" paths.
 *   - Installs raw rt_sigaction handlers for SIGTERM/SIGINT so teardown unregisters
 *     feature 0x23 (USB_UNREG = 0xc002eb01) and closes /dev/usb/usb_extcmd cleanly.
 */
#include <stdint.h>

#define FRAME        4096u
#define DATA         (FRAME - 32u)
#define MAGIC        0x44343641u /* "A64D" */
#define KLOG_MAX     0x20000u

#define OP_INFO      1u
#define OP_READ      2u
#define OP_EXEC      3u
#define OP_MEM       4u
#define OP_PS        6u
#define OP_THREADS   7u
#define OP_USB_STATE 8u
#define OP_DMESG     10u
#define OP_PING      13u
#define OP_STOP      255u

#define TRUNCATED    1u
#define TIMED_OUT    2u

#define O_RDONLY     0
#define O_WRONLY     1
#define O_RDWR       2
#define O_CREAT      0100
#define O_NOFOLLOW   0400000
#define O_NONBLOCK   04000
#define SEEK_SET     0
#define F_SETLK      6
#define F_WRLCK      1
#ifndef WNOHANG
#define WNOHANG      1
#endif
#define SIGINT       2
#define SIGKILL      9
#define SIGTERM      15
#define POLLIN       1

#define USB_REG      0xc00ceb00u
#define USB_UNREG    0xc002eb01u
#define USB_RECV     0xc014eb02u
#define USB_SEND     0xc014eb03u

#define SYS_exit         1
#define SYS_fork         2
#define SYS_read         3
#define SYS_write        4
#define SYS_open         5
#define SYS_close        6
#define SYS_unlink       10
#define SYS_execve       11
#define SYS_lseek        19
#define SYS_getpid       20
#define SYS_getuid       24
#define SYS_kill         37
#define SYS_pipe         42
#define SYS_ioctl        54
#define SYS_fcntl        55
#define SYS_dup2         63
#define SYS_syslog       103
#define SYS_wait4        114
#define SYS__llseek      140
#define SYS_nanosleep    162
#define SYS_poll         168
#define SYS_rt_sigaction 174
#define SYS_getdents64   217

struct packet {
    uint32_t magic;
    uint16_t version;
    uint16_t op;
    uint32_t id;
    int32_t  status;
    uint32_t length;
    uint32_t flags;
    uint32_t arg0;
    uint32_t arg1;
    uint8_t  data[DATA];
};

struct registration {
    uint8_t  opcode;
    uint8_t  reserved;
    uint16_t feature;
    uint32_t receive_size;
    uint32_t send_size;
};

struct transfer {
    uint32_t buffer;
    uint32_t size;
    uint32_t remaining;
    uint32_t timeout_ms;
    uint16_t flags;
    uint16_t reserved;
};

struct pollfd_s {
    int32_t fd;
    int16_t events;
    int16_t revents;
};

struct timespec_s {
    int32_t tv_sec;
    int32_t tv_nsec;
};

struct flock_s {
    int16_t  l_type;
    int16_t  l_whence;
    int32_t  l_start;
    int32_t  l_len;
    int32_t  l_pid;
};

struct k_sigaction {
    void     (*ksa_handler)(int);
    uint32_t ksa_flags;
    void     (*ksa_restorer)(void);
    uint32_t ksa_mask[2];
};

_Static_assert(sizeof(struct packet) == FRAME, "packet ABI");
_Static_assert(sizeof(struct registration) == 12u, "registration ABI");
_Static_assert(sizeof(struct transfer) == 20u, "transfer ABI");

static volatile int g_stopping = 0;
static struct packet g_req;
static struct packet g_resp;
static char g_buf[DATA];
static char g_dmesg[KLOG_MAX];

static void on_stop_sig(int sig) {
    (void)sig;
    g_stopping = 1;
}

#ifdef PRISM_DEBUGD_HOST_TEST
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

static const char *g_dbg_root = "";
static char g_dbg_path_tmp[4][512];
static uint32_t g_dbg_path_idx = 0;

static const char *dbg_path(const char *p) {
    char *dst = g_dbg_path_tmp[g_dbg_path_idx++ & 3u];
    snprintf(dst, sizeof(g_dbg_path_tmp[0]), "%s%s", g_dbg_root, p);
    return dst;
}
static int32_t dbg_open(const char *p, int flags, int mode) {
    return open(dbg_path(p), flags, mode);
}
static int32_t dbg_read(int32_t fd, void *buf, uint32_t n) {
    return (int32_t)read(fd, buf, n);
}
static int32_t dbg_close(int32_t fd) {
    return close(fd);
}
static int32_t dbg_lseek(int32_t fd, int32_t off, int whence) {
    return (int32_t)lseek(fd, off, whence);
}
static uint32_t dbg_getpid(void) { return (uint32_t)getpid(); }
static uint32_t dbg_getuid(void) { return (uint32_t)getuid(); }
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
static int32_t dbg_open(const char *p, int flags, int mode) {
    return sc3(SYS_open, (int32_t)(uintptr_t)p, flags, mode);
}
static int32_t dbg_read(int32_t fd, void *buf, uint32_t n) {
    return sc3(SYS_read, fd, (int32_t)(uintptr_t)buf, (int32_t)n);
}
static int32_t dbg_close(int32_t fd) { return sc1(SYS_close, fd); }
static int32_t dbg_lseek(int32_t fd, int32_t off, int whence) {
    return sc3(SYS_lseek, fd, off, whence);
}
static uint32_t dbg_getpid(void) { return (uint32_t)sc0(SYS_getpid); }
static uint32_t dbg_getuid(void) { return (uint32_t)sc0(SYS_getuid); }
#endif

static void mem_zero(void *dst, uint32_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (uint32_t i = 0; i < n; i++) p[i] = 0;
}
static void mem_copy(void *dst, const void *src, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (uint32_t i = 0; i < n; i++) d[i] = s[i];
}
static int str_starts(const char *s, const char *p) {
    while (*p) { if (*s++ != *p++) return 0; }
    return 1;
}
static int str_contains(const char *s, const char *sub) {
    for (uint32_t i = 0; s[i]; i++) {
        uint32_t k = 0;
        while (sub[k] && s[i + k] == sub[k]) k++;
        if (!sub[k]) return 1;
    }
    return 0;
}
static uint32_t app_str(char *dst, uint32_t pos, uint32_t cap, const char *s) {
    while (*s && pos < cap) dst[pos++] = *s++;
    return pos;
}
static uint32_t app_u32(char *dst, uint32_t pos, uint32_t cap, uint32_t v) {
    static const uint32_t p10[9] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u
    };
    int started = 0;
    for (uint32_t i = 0; i < 9u; i++) {
        uint32_t d = 0, dv = p10[i];
        while (v >= dv) { v -= dv; d++; __asm__("" : "+r"(v), "+r"(d)); }
        if (d || started) {
            if (pos < cap) dst[pos++] = (char)('0' + d);
            started = 1;
        }
    }
    if (pos < cap) dst[pos++] = (char)('0' + v);
    return pos;
}
static uint32_t app_hex(char *dst, uint32_t pos, uint32_t cap, uint32_t v) {
    static const char hx[] = "0123456789abcdef";
    for (int s = 28; s >= 0; s -= 4) {
        if (pos < cap) dst[pos++] = hx[(v >> s) & 0xfu];
    }
    return pos;
}
#ifndef PRISM_DEBUGD_HOST_TEST
static void sleep_ms(uint32_t ms) {
    struct timespec_s ts = { 0, 0 };
    while (ms >= 1000u) { ts.tv_sec++; ms -= 1000u; }
    ts.tv_nsec = (int32_t)(ms * 1000000u);
    sc2(SYS_nanosleep, (int32_t)(uintptr_t)&ts, 0);
}
#endif

static int str_eq(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

static int safe_read_path(const char *path) {
    if (path[0] != '/') return 0;
    if (str_contains(path, "..") || str_contains(path, "nflash")) return 0;
    if (str_starts(path, "/dev/mem") || str_starts(path, "/dev/stream") ||
        str_starts(path, "/dev/kmem") || str_starts(path, "/proc/kmsg") ||
        str_starts(path, "/proc/wdt") || str_starts(path, "/proc/osal/minfo") ||
        str_starts(path, "/proc/osal/ulogio") ||
        str_starts(path, "/proc/udm/dmm_global_que") ||
        str_starts(path, "/proc/udm/dmm_local_que")) return 0;
    return 1;
}

static void handle_info(struct packet *r) {
    char *o = (char *)r->data;
    uint32_t p = 0;
    p = app_str(o, p, DATA, "PRISM_USB_DEBUG_V2\nprotocol=2\npid=");
    p = app_u32(o, p, DATA, dbg_getpid());
    p = app_str(o, p, DATA, "\nuid=");
    p = app_u32(o, p, DATA, dbg_getuid());
    p = app_str(o, p, DATA, "\ntransport=usb_extcmd\nfeature=0x23\nop=0x7a\n");
    r->length = p;
}

static void handle_ping(const struct packet *q, struct packet *r) {
    char *o = (char *)r->data;
    uint32_t p = 0;
    r->arg0 = q->arg0;
    p = app_str(o, p, DATA, "PONG protocol=2 nonce=0x");
    p = app_hex(o, p, DATA, q->arg0);
    p = app_str(o, p, DATA, " pid=");
    p = app_u32(o, p, DATA, dbg_getpid());
    p = app_str(o, p, DATA, " transport=usb_extcmd\n");
    r->length = p;
}

static void handle_usb_state(struct packet *r) {
    char *o = (char *)r->data;
    uint32_t p = 0;
    p = app_str(o, p, DATA, "daemon=PRISM_USB_DEBUG_V2\npid=");
    p = app_u32(o, p, DATA, dbg_getpid());
    p = app_str(o, p, DATA, "\nnode=/dev/usb/usb_extcmd:present\nuptime=");
    int32_t fd = dbg_open("/proc/uptime", O_RDONLY | O_NONBLOCK, 0);
    if (fd >= 0) {
        int32_t n = dbg_read(fd, o + p, 48);
        if (n > 0) p += (uint32_t)n;
        dbg_close(fd);
    } else {
        p = app_str(o, p, DATA, "unknown\n");
    }
    r->length = p;
}

static void handle_read(const struct packet *q, struct packet *r) {
    if (!q->length || q->length >= 512u) { r->status = -22; return; }
    mem_copy(g_buf, q->data, q->length);
    g_buf[q->length] = 0;
    for (uint32_t i = 0; i < q->length; i++) {
        if (g_buf[i] == 0) { r->status = -22; return; }
    }
    if (!safe_read_path(g_buf)) { r->status = -13; return; }
    int32_t fd = dbg_open(g_buf, O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) { r->status = fd; return; }
    if (q->arg0 && dbg_lseek(fd, (int32_t)q->arg0, SEEK_SET) < 0) {
        dbg_close(fd);
        r->status = -29;
        return;
    }
    uint32_t want = q->arg1 ? q->arg1 : DATA;
    if (want > DATA) want = DATA;
    int32_t n = dbg_read(fd, r->data, want);
    dbg_close(fd);
    if (n < 0) r->status = n;
    else r->length = (uint32_t)n;
}

#ifndef PRISM_DEBUGD_HOST_TEST
static inline int32_t sc5(int32_t n, int32_t a, int32_t b, int32_t c, int32_t d, int32_t e) {
    register int32_t r0 __asm__("r0") = a;
    register int32_t r1 __asm__("r1") = b;
    register int32_t r2 __asm__("r2") = c;
    register int32_t r3 __asm__("r3") = d;
    register int32_t r4 __asm__("r4") = e;
    register int32_t r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7) : "memory");
    return r0;
}

static int32_t read_all_retry(int32_t fd, uint8_t *dst, uint32_t want) {
    uint32_t got = 0u;
    while (got < want) {
        int32_t n = sc3(SYS_read, fd, (int32_t)(uintptr_t)(dst + got), (int32_t)(want - got));
        if (n > 0) { got += (uint32_t)n; continue; }
        if (n == -4 /* -EINTR */) continue;
        if (n < 0) return got > 0u ? (int32_t)got : n;
        break;
    }
    return (int32_t)got;
}
#endif

struct linux_dirent64 {
    uint64_t d_ino;
    int64_t  d_off;
    uint16_t d_reclen;
    uint8_t  d_type;
    char     d_name[];
};

static int is_digits(const char *s) {
    if (!s[0]) return 0;
    for (uint32_t i = 0; s[i]; i++) {
        if (s[i] < '0' || s[i] > '9') return 0;
    }
    return 1;
}

static void append_comm_entry(const char *dir_path, const char *name,
                              char *o, uint32_t *pos) {
    char cpath[96];
    uint32_t cp = 0u;
    cp = app_str(cpath, cp, 95u, dir_path);
    cp = app_str(cpath, cp, 95u, "/");
    cp = app_str(cpath, cp, 95u, name);
    cp = app_str(cpath, cp, 95u, "/comm");
    cpath[cp] = 0;
    *pos = app_str(o, *pos, DATA, name);
    *pos = app_str(o, *pos, DATA, " ");
    int32_t cfd = dbg_open(cpath, O_RDONLY | O_NONBLOCK, 0);
    if (cfd >= 0) {
        int32_t cn = dbg_read(cfd, o + *pos, 48);
        dbg_close(cfd);
        if (cn > 0) {
            *pos += (uint32_t)cn;
            if (o[*pos - 1u] != '\n' && *pos < DATA) o[(*pos)++] = '\n';
        } else if (*pos < DATA) {
            o[(*pos)++] = '\n';
        }
    } else if (*pos < DATA) {
        o[(*pos)++] = '\n';
    }
}

static void list_proc_comm(const char *dir_path, struct packet *r) {
    uint32_t pos = 0u;
    char *o = (char *)r->data;
#ifdef PRISM_DEBUGD_HOST_TEST
    DIR *d = opendir(dbg_path(dir_path));
    if (!d) { r->status = -2; return; }
    struct dirent *de;
    while ((de = readdir(d)) && pos + 64u < DATA) {
        if (is_digits(de->d_name)) append_comm_entry(dir_path, de->d_name, o, &pos);
    }
    if (de) r->flags |= TRUNCATED;
    closedir(d);
#else
    int32_t dfd = dbg_open(dir_path, O_RDONLY | O_NONBLOCK, 0);
    if (dfd < 0) { r->status = dfd; return; }
    for (;;) {
        int32_t n = sc3(SYS_getdents64, dfd, (int32_t)(uintptr_t)g_buf, (int32_t)sizeof(g_buf));
        if (n <= 0) break;
        int32_t off = 0;
        while (off < n && pos + 64u < DATA) {
            const struct linux_dirent64 *ent = (const struct linux_dirent64 *)(g_buf + off);
            if (ent->d_reclen == 0u) break;
            if (is_digits(ent->d_name)) append_comm_entry(dir_path, ent->d_name, o, &pos);
            off += ent->d_reclen;
        }
        if (pos + 64u >= DATA) { r->flags |= TRUNCATED; break; }
    }
    dbg_close(dfd);
#endif
    r->length = pos;
}

static void handle_ps(struct packet *r) {
    list_proc_comm("/proc", r);
}

static int is_idle_wchan(const char *wc) {
    if (!wc[0] || str_eq(wc, "0")) return 1;
    if (str_eq(wc, "futex_wait_queue_me") ||
        str_eq(wc, "poll_schedule_timeout") ||
        str_eq(wc, "hrtimer_nanosleep") ||
        str_eq(wc, "ep_poll") ||
        str_eq(wc, "pipe_wait") ||
        str_eq(wc, "do_select") ||
        str_eq(wc, "sigsuspend") ||
        str_eq(wc, "rt_sigtimedwait") ||
        str_eq(wc, "osal_rcv_msg_tmo") ||
        str_eq(wc, "__k_4u_wait_cb") ||
        str_eq(wc, "utimer_res_sleep")) return 1;
    return 0;
}

static void strip_nl(char *s) {
    for (uint32_t i = 0; s[i]; i++) {
        if (s[i] == '\n' || s[i] == '\r') { s[i] = 0; break; }
    }
}

static void read_small_proc(const char *path, char *out, uint32_t cap) {
    out[0] = 0;
    int32_t fd = dbg_open(path, O_RDONLY | O_NONBLOCK, 0);
    if (fd < 0) return;
    int32_t n = dbg_read(fd, out, cap - 1u);
    dbg_close(fd);
    if (n <= 0) { out[0] = 0; return; }
    out[n] = 0;
    strip_nl(out);
}

/* Parse state (field 3) and utime (field 14) from /proc/<pid>/task/<tid>/stat. */
static char parse_stat_state_utime(const char *stat_line, char *utime_out, uint32_t utime_cap) {
    utime_out[0] = '0';
    utime_out[1] = 0;
    const char *rp = 0;
    for (const char *p = stat_line; *p; p++) {
        if (*p == ')') rp = p;
    }
    if (!rp || rp[1] != ' ' || !rp[2]) return '?';
    char st = rp[2];
    /* After ") ": field 3 is state, scan spaces to reach field 14 (utime). */
    const char *p = rp + 2;
    for (int f = 3; f < 14; f++) {
        while (*p && *p != ' ') p++;
        while (*p == ' ') p++;
        if (!*p) return st;
    }
    uint32_t k = 0;
    while (*p && *p != ' ' && k + 1u < utime_cap) utime_out[k++] = *p++;
    if (k) utime_out[k] = 0;
    return st;
}

static int append_thread_ext(const char *dir_path, const char *name,
                             uint32_t mode, char *o, uint32_t *pos,
                             struct packet *r) {
    char base[96], path[112], comm[48], stat_buf[256], wchan[64], utime[24];
    uint32_t bp = 0u;
    bp = app_str(base, bp, 95u, dir_path);
    bp = app_str(base, bp, 95u, "/");
    bp = app_str(base, bp, 95u, name);
    base[bp] = 0;

    uint32_t pp = app_str(path, 0u, 111u, base);
    pp = app_str(path, pp, 111u, "/comm");
    path[pp] = 0;
    read_small_proc(path, comm, sizeof(comm));
    if (!comm[0]) { comm[0] = '?'; comm[1] = 0; }

    pp = app_str(path, 0u, 111u, base);
    pp = app_str(path, pp, 111u, "/stat");
    path[pp] = 0;
    read_small_proc(path, stat_buf, sizeof(stat_buf));
    char state = parse_stat_state_utime(stat_buf, utime, sizeof(utime));

    pp = app_str(path, 0u, 111u, base);
    pp = app_str(path, pp, 111u, "/wchan");
    path[pp] = 0;
    read_small_proc(path, wchan, sizeof(wchan));
    if (!wchan[0]) { wchan[0] = '0'; wchan[1] = 0; }

    if (mode == 2u && state == 'S' && is_idle_wchan(wchan)) return 1;
    if (*pos + 160u >= DATA) {
        r->flags |= TRUNCATED;
        return 0;
    }
    *pos = app_str(o, *pos, DATA, name);
    *pos = app_str(o, *pos, DATA, " ");
    if (*pos < DATA) o[(*pos)++] = state;
    *pos = app_str(o, *pos, DATA, " ");
    *pos = app_str(o, *pos, DATA, utime);
    *pos = app_str(o, *pos, DATA, " ");
    *pos = app_str(o, *pos, DATA, comm);
    *pos = app_str(o, *pos, DATA, " ");
    *pos = app_str(o, *pos, DATA, wchan);
    *pos = app_str(o, *pos, DATA, "\n");
    return 1;
}

static void list_threads_ext(const char *dir_path, uint32_t mode, struct packet *r) {
    uint32_t pos = 0u;
    char *o = (char *)r->data;
#ifdef PRISM_DEBUGD_HOST_TEST
    DIR *d = opendir(dbg_path(dir_path));
    if (!d) { r->status = -2; return; }
    struct dirent *de;
    while ((de = readdir(d))) {
        if (is_digits(de->d_name) && !append_thread_ext(dir_path, de->d_name, mode, o, &pos, r)) break;
    }
    closedir(d);
#else
    int32_t dfd = dbg_open(dir_path, O_RDONLY | O_NONBLOCK, 0);
    if (dfd < 0) { r->status = dfd; return; }
    for (;;) {
        int32_t n = sc3(SYS_getdents64, dfd, (int32_t)(uintptr_t)g_buf, (int32_t)sizeof(g_buf));
        if (n <= 0) break;
        int32_t off = 0;
        while (off < n) {
            const struct linux_dirent64 *ent = (const struct linux_dirent64 *)(g_buf + off);
            if (ent->d_reclen == 0u) break;
            if (is_digits(ent->d_name) && !append_thread_ext(dir_path, ent->d_name, mode, o, &pos, r)) {
                dbg_close(dfd);
                r->length = pos;
                return;
            }
            off += ent->d_reclen;
        }
    }
    dbg_close(dfd);
#endif
    r->length = pos;
}

static void handle_threads(const struct packet *q, struct packet *r) {
    if (q->arg0 == 0u || q->arg0 > 0x7fffffffu) { r->status = -22; return; }
    char tdir[48];
    uint32_t p = 0u;
    p = app_str(tdir, p, 47u, "/proc/");
    p = app_u32(tdir, p, 47u, q->arg0);
    p = app_str(tdir, p, 47u, "/task");
    tdir[p] = 0;
    if (q->arg1 == 0u) list_proc_comm(tdir, r);
    else if (q->arg1 == 1u || q->arg1 == 2u) list_threads_ext(tdir, q->arg1, r);
    else r->status = -22;
}

#ifndef PRISM_DEBUGD_HOST_TEST
static void handle_vmem(const struct packet *q, struct packet *r) {
    if (q->arg0 == 0u || q->arg0 > 0x7fffffffu) { r->status = -22; return; }
    uint32_t want = 4u;
    if (q->length >= 4u) {
        want = (uint32_t)q->data[0] | ((uint32_t)q->data[1] << 8) |
               ((uint32_t)q->data[2] << 16) | ((uint32_t)q->data[3] << 24);
    } else if (q->length > 0u) {
        want = q->length;
    }
    if (!want || want > DATA) { r->status = -22; return; }
    char path[48];
    uint32_t p = 0;
    p = app_str(path, p, 47u, "/proc/");
    p = app_u32(path, p, 47u, q->arg0);
    p = app_str(path, p, 47u, "/mem");
    path[p] = 0;
    int32_t fd = sc3(SYS_open, (int32_t)(uintptr_t)path, O_RDONLY, 0);
    if (fd < 0) { r->status = fd; return; }
    int64_t lres = 0;
    if (sc5(SYS__llseek, fd, 0, (int32_t)q->arg1, (int32_t)(uintptr_t)&lres, SEEK_SET) < 0) {
        sc1(SYS_close, fd);
        r->status = -14;
        return;
    }
    int32_t n = read_all_retry(fd, r->data, want);
    sc1(SYS_close, fd);
    if (n < 0) r->status = n;
    else r->length = (uint32_t)n;
}

static void handle_dmesg(const struct packet *q, struct packet *r) {
    int32_t total = sc3(SYS_syslog, 3 /* SYSLOG_ACTION_READ_ALL */, (int32_t)(uintptr_t)g_dmesg, (int32_t)sizeof(g_dmesg));
    if (total < 0) { r->status = total; return; }
    uint32_t tot = (uint32_t)total;
    uint32_t off = q->arg0;
    uint32_t want = q->arg1 ? q->arg1 : DATA;
    if (want > DATA) want = DATA;
    r->arg0 = tot;
    r->arg1 = 0u;
    if (off >= tot) { r->length = 0u; return; }
    uint32_t avail = tot - off;
    if (avail > want) avail = want;
    mem_copy(r->data, g_dmesg + off, avail);
    r->length = avail;
}

static void handle_exec(const struct packet *q, struct packet *r) {
    if (!q->length || q->length >= DATA) { r->status = -22; return; }
    mem_copy(g_buf, q->data, q->length);
    g_buf[q->length] = 0;

    int32_t fds[2] = { -1, -1 };
    int32_t pr = sc1(SYS_pipe, (int32_t)(uintptr_t)fds);
    if (pr < 0) { r->status = pr; return; }
    int32_t pid = sc0(SYS_fork);
    if (pid < 0) {
        sc1(SYS_close, fds[0]);
        sc1(SYS_close, fds[1]);
        r->status = pid;
        return;
    }
    if (pid == 0) {
        static const char sh_path[] = "/bin/sh";
        static const char sh_arg0[] = "sh";
        static const char sh_arg1[] = "-c";
        static const char devnull[] = "/dev/null";
        const char *argv[4] = { sh_arg0, sh_arg1, g_buf, 0 };
        sc1(SYS_close, fds[0]);
        sc2(SYS_dup2, fds[1], 1);
        sc2(SYS_dup2, fds[1], 2);
        sc1(SYS_close, fds[1]);
        int32_t nfd = sc3(SYS_open, (int32_t)(uintptr_t)devnull, O_RDONLY, 0);
        if (nfd >= 0) { sc2(SYS_dup2, nfd, 0); if (nfd > 2) sc1(SYS_close, nfd); }
        sc3(SYS_execve, (int32_t)(uintptr_t)sh_path, (int32_t)(uintptr_t)argv, 0);
        sc1(SYS_exit, 127);
    }

    sc1(SYS_close, fds[1]);
    struct pollfd_s pfd = { fds[0], POLLIN, 0 };
    uint32_t total = 0u, elapsed_ms = 0u;
    int timed_out = 0;
    while (total < DATA) {
        pfd.revents = 0;
        int32_t ready = sc3(SYS_poll, (int32_t)(uintptr_t)&pfd, 1, 100);
        if (ready > 0) {
            int32_t n = sc3(SYS_read, fds[0], (int32_t)(uintptr_t)(r->data + total), (int32_t)(DATA - total));
            if (n > 0) total += (uint32_t)n;
            else if (n == 0 || (n != -4 && n != -11)) break;
        } else if (ready == 0) {
            elapsed_ms += 100u;
            if (elapsed_ms >= 15000u) { timed_out = 1; break; }
        } else if (ready != -4) {
            break;
        }
        int32_t st = 0;
        if (sc4(SYS_wait4, pid, (int32_t)(uintptr_t)&st, WNOHANG, 0) == pid) {
            while (total < DATA) {
                int32_t n = sc3(SYS_read, fds[0], (int32_t)(uintptr_t)(r->data + total), (int32_t)(DATA - total));
                if (n <= 0) break;
                total += (uint32_t)n;
            }
            sc1(SYS_close, fds[0]);
            r->length = total;
            r->status = ((st & 0x7f) == 0) ? ((st >> 8) & 0xff) : -10;
            return;
        }
    }
    sc1(SYS_close, fds[0]);
    if (timed_out) {
        sc2(SYS_kill, pid, SIGKILL);
        sc4(SYS_wait4, pid, 0, 0, 0);
        r->flags |= TIMED_OUT;
        r->status = -110;
    } else if (total >= DATA) {
        sc2(SYS_kill, pid, SIGKILL);
        sc4(SYS_wait4, pid, 0, 0, 0);
        r->flags |= TRUNCATED;
        r->status = 0;
    } else {
        int32_t st = 0;
        sc4(SYS_wait4, pid, (int32_t)(uintptr_t)&st, 0, 0);
        r->status = ((st & 0x7f) == 0) ? ((st >> 8) & 0xff) : -10;
    }
    r->length = total;
}

static void install_sig_handlers(void) {
    struct k_sigaction sa;
    mem_zero(&sa, sizeof(sa));
    sa.ksa_handler = on_stop_sig;
    sc4(SYS_rt_sigaction, SIGTERM, (int32_t)(uintptr_t)&sa, 0, 8);
    sc4(SYS_rt_sigaction, SIGINT, (int32_t)(uintptr_t)&sa, 0, 8);
}

__attribute__((used))
static void daemon_main(void) {
    static const char lock_path[] = "/tmp_bt/prism_usb_debugd.lock";
    static const char ext_path[] = "/dev/usb/usb_extcmd";
    static const char devnull[] = "/dev/null";
    install_sig_handlers();

    int32_t lock_fd = sc3(SYS_open, (int32_t)(uintptr_t)lock_path, O_WRONLY | O_CREAT | O_NOFOLLOW, 0600);
    if (lock_fd < 0) sc1(SYS_exit, 2);
    struct flock_s fl;
    mem_zero(&fl, sizeof(fl));
    fl.l_type = F_WRLCK;
    fl.l_whence = SEEK_SET;
    if (sc3(SYS_fcntl, lock_fd, F_SETLK, (int32_t)(uintptr_t)&fl) < 0) {
        sc1(SYS_close, lock_fd);
        sc1(SYS_exit, 0);
    }

    int32_t nfd = sc3(SYS_open, (int32_t)(uintptr_t)devnull, O_RDWR, 0);
    if (nfd >= 0) {
        sc2(SYS_dup2, nfd, 0);
        sc2(SYS_dup2, nfd, 1);
        sc2(SYS_dup2, nfd, 2);
        if (nfd > 2) sc1(SYS_close, nfd);
    }

    int32_t ext_fd = -1;
    for (uint32_t attempt = 0; attempt < 100u && !g_stopping; attempt++) {
        ext_fd = sc3(SYS_open, (int32_t)(uintptr_t)ext_path, O_RDWR, 0);
        if (ext_fd >= 0) {
            struct registration reg = { 0x7au, 0u, 0x23u, FRAME, FRAME };
            if (sc3(SYS_ioctl, ext_fd, (int32_t)USB_REG, (int32_t)(uintptr_t)&reg) == 0) break;
            sc1(SYS_close, ext_fd);
            ext_fd = -1;
        }
        sleep_ms(100u);
    }
    if (ext_fd < 0) {
        sc1(SYS_close, lock_fd);
        sc1(SYS_exit, 4);
    }

    while (!g_stopping) {
        mem_zero(&g_req, 32u);
        struct transfer rx = { (uint32_t)(uintptr_t)&g_req, FRAME, 0u, 1000u, 0u, 0u };
        int32_t rc = sc3(SYS_ioctl, ext_fd, (int32_t)USB_RECV, (int32_t)(uintptr_t)&rx);
        if (rc < 0) {
            if (!g_stopping) sleep_ms(20u);
            continue;
        }
        if (rx.size != FRAME || rx.remaining != 0u) continue;
        if (g_req.magic != MAGIC || g_req.length > DATA) continue;

        mem_zero(&g_resp, 32u);
        g_resp.magic = MAGIC;
        /* Wire header version stays 1 (camera_debugger.py PROTOCOL_VERSION);
         * OP_INFO payload advertises "protocol=2" feature-set capability. */
        g_resp.version = 1u;
        g_resp.op = g_req.op;
        g_resp.id = g_req.id;
        g_resp.arg0 = g_req.arg0;
        g_resp.arg1 = g_req.arg1;

        int stop_now = 0;
        if (g_req.op == OP_PING) handle_ping(&g_req, &g_resp);
        else if (g_req.op == OP_INFO) handle_info(&g_resp);
        else if (g_req.op == OP_USB_STATE) handle_usb_state(&g_resp);
        else if (g_req.op == OP_PS) handle_ps(&g_resp);
        else if (g_req.op == OP_THREADS) handle_threads(&g_req, &g_resp);
        else if (g_req.op == OP_READ) handle_read(&g_req, &g_resp);
        else if (g_req.op == OP_MEM) handle_vmem(&g_req, &g_resp);
        else if (g_req.op == OP_DMESG) handle_dmesg(&g_req, &g_resp);
        else if (g_req.op == OP_EXEC) handle_exec(&g_req, &g_resp);
        /* OP_RECOVER (9) and OP_RING_DUMP/INFO (11/12) intentionally stay unsupported here:
         * prism_usb_debugd never opens /dev/mem or /dev/stream (AGENTS.md §2 E0647). */
        else if (g_req.op == OP_STOP) stop_now = 1;
        else g_resp.status = -95; /* -EOPNOTSUPP */

        struct transfer tx = { (uint32_t)(uintptr_t)&g_resp, FRAME, 0u, 1000u, 0u, 0u };
        sc3(SYS_ioctl, ext_fd, (int32_t)USB_SEND, (int32_t)(uintptr_t)&tx);
        if (stop_now) break;
    }

    uint16_t feat = 0x23u;
    sc3(SYS_ioctl, ext_fd, (int32_t)USB_UNREG, (int32_t)(uintptr_t)&feat);
    sc1(SYS_close, ext_fd);
    sc1(SYS_unlink, (int32_t)(uintptr_t)lock_path);
    sc1(SYS_close, lock_fd);
    sc1(SYS_exit, 0);
}

__attribute__((naked, visibility("default")))
void _start(void) {
    __asm__ volatile(
        "bic sp, sp, #7\n"
        "bl daemon_main\n"
        "mov r0, #0\n"
        "mov r7, #1\n"
        "svc #0\n"
    );
}
#endif /* !PRISM_DEBUGD_HOST_TEST */
