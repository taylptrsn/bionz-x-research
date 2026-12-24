/* Freestanding zero-libc volatile libJit.so constructor for touchless cold-boot
 * of Prism Link (Dev) over Senser/Jiritsu without a persistent ram_launch watcher.
 *
 * On dlopen() by libJiritsu.so SET_FILE2:
 *   1. Requires uid 0; double-forks so dlopen() returns immediately.
 *   2. Refuses to run if /tmp_bt/prism/status.json already exists or lock mkdir fails.
 *   3. Runs /tmp_bt/mlv2/usb_pc_remote_bin install-a2, creates the ordered step files
 *      (usb_pc_remote -> discon -> go -> auto_boot + reconn), cleans them up, and runs
 *      usb_pc_remote_bin restore-ev.
 *   4. Zero writes outside /tmp_bt/mlv2/.
 */
#define O_RDONLY   00000000
#define O_WRONLY   00000001
#define O_CREAT    00000100
#define O_TRUNC    00001000
#define O_APPEND   00002000
#define O_NOFOLLOW 00400000

#define SYS_exit      1
#define SYS_fork      2
#define SYS_write     4
#define SYS_open      5
#define SYS_close     6
#define SYS_unlink   10
#define SYS_execve   11
#define SYS_chmod    15
#define SYS_mkdir    39
#define SYS_rmdir    40
#define SYS_dup2     63
#define SYS_setsid   66
#define SYS_wait4   114
#define SYS_kill     37
#define SYS_nanosleep 162
#define SYS_getuid  199
#define SYS_getpid   20

#define PATH_STATUS   "/tmp_bt/prism/status.json"
#define PATH_LOCK     "/tmp_bt/mlv2/prism_autoboot.lock"
#define PATH_LOCK_PID "/tmp_bt/mlv2/prism_autoboot.lock/pid"
#define PATH_LOG       "/tmp_bt/mlv2/prism_autoboot.log"
#define PATH_GUARD_LOG "/tmp_bt/mlv2/prism_guard.log"
#define PATH_SW_BIN    "/tmp_bt/mlv2/usb_pc_remote_bin"
#define PATH_GUARD_BIN "/tmp_bt/mlv2/mlv2_guard_arm"
#define PATH_MLV2_REQ  "/tmp_bt/mlv2/mlv2.req"
#define PATH_PC_REM    "/tmp_bt/mlv2/usb_pc_remote"
#define PATH_DISCON   "/tmp_bt/mlv2/usb_pc_remote_discon"
#define PATH_GO       "/tmp_bt/mlv2/usb_pc_remote_go"
#define PATH_AUTO     "/tmp_bt/mlv2/auto_boot"
#define PATH_RECONN   "/tmp_bt/mlv2/usb_pc_remote_reconn"

struct timespec_s {
    long tv_sec;
    long tv_nsec;
};

static inline long sc0(long n) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = 0;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}
static inline long sc1(long n, long a) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}
static inline long sc2(long n, long a, long b) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1) : "memory", "cc");
    return r0;
}
static inline long sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory", "cc");
    return r0;
}
static inline long sc4(long n, long a, long b, long c, long d) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c, r3 __asm__("r3") = d;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3) : "memory", "cc");
    return r0;
}

static void sleep_s(long sec) {
    struct timespec_s ts = { sec, 0 };
    sc2(SYS_nanosleep, (long)&ts, 0);
}

static int file_exists(const char *path) {
    long fd = sc3(SYS_open, (long)path, O_RDONLY, 0);
    if (fd >= 0) {
        sc1(SYS_close, fd);
        return 1;
    }
    return 0;
}

static void touch_file(const char *path) {
    long fd = sc3(SYS_open, (long)path, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd >= 0) sc1(SYS_close, fd);
}

#define SYS_read      3
static int status_pid_alive(void) {
    char buf[256];
    long fd = sc3(SYS_open, (long)PATH_STATUS, O_RDONLY, 0);
    if (fd < 0) return 0;
    long n = sc3(SYS_read, fd, (long)buf, sizeof(buf) - 1);
    sc1(SYS_close, fd);
    if (n <= 0) return 0;
    buf[n] = 0;
    for (long i = 0; i + 6 < n; i++) {
        if (buf[i] == '"' && buf[i+1] == 'p' && buf[i+2] == 'i' && buf[i+3] == 'd' &&
            buf[i+4] == '"' && buf[i+5] == ':') {
            long j = i + 6;
            while (j < n && (buf[j] == ' ' || buf[j] == '\t')) j++;
            long pid = 0;
            while (j < n && buf[j] >= '0' && buf[j] <= '9') { pid = pid * 10 + (buf[j] - '0'); j++; }
            if (pid > 0 && sc2(SYS_kill, pid, 0) == 0) return 1;
            return 0;
        }
    }
    return 0;
}

static void sleep_ms(long msec) {
    struct timespec_s ts = { 0, msec * 1000000L };
    while (ts.tv_nsec >= 1000000000L) { ts.tv_sec++; ts.tv_nsec -= 1000000000L; }
    sc2(SYS_nanosleep, (long)&ts, 0);
}

static void write_log(const char *msg, unsigned long len) {
    long fd = sc3(SYS_open, (long)PATH_LOG, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd >= 0) {
        sc3(SYS_write, fd, (long)msg, (long)len);
        sc1(SYS_close, fd);
    }
}

static int acquire_lock(void) {
    if (sc2(SYS_mkdir, (long)PATH_LOCK, 0700) == 0) return 1;
    /* Check whether existing lock directory holds a live PID. */
    char pbuf[32];
    long fd = sc3(SYS_open, (long)PATH_LOCK_PID, O_RDONLY, 0);
    long pid = 0;
    if (fd >= 0) {
        long n = sc3(SYS_read, fd, (long)pbuf, sizeof(pbuf) - 1);
        sc1(SYS_close, fd);
        for (long i = 0; i < n && pbuf[i] >= '0' && pbuf[i] <= '9'; i++) pid = pid * 10 + (pbuf[i] - '0');
    }
    if (pid > 0 && sc2(SYS_kill, pid, 0) == 0) return 0;
    sc1(SYS_unlink, (long)PATH_LOCK_PID);
    sc1(SYS_rmdir, (long)PATH_LOCK);
    return sc2(SYS_mkdir, (long)PATH_LOCK, 0700) == 0;
}

static void release_lock(void) {
    sc1(SYS_unlink, (long)PATH_LOCK_PID);
    sc1(SYS_rmdir, (long)PATH_LOCK);
}

static void write_lock_pid(void) {
    long fd = sc3(SYS_open, (long)PATH_LOCK_PID, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd < 0) return;
    long pid = sc0(SYS_getpid);
    char buf[24];
    int n = 0;
    long tmp = pid > 0 ? pid : 1;
    char rev[24];
    int rn = 0;
    while (tmp > 0 && rn < 20) {
        long q = 0;
        while (tmp >= 10) { tmp -= 10; q++; }
        rev[rn++] = (char)('0' + tmp);
        tmp = q;
    }
    while (rn > 0) buf[n++] = rev[--rn];
    buf[n++] = '\n';
    sc3(SYS_write, fd, (long)buf, n);
    sc1(SYS_close, fd);
}

static int run_cmd(const char *bin, const char *arg1, const char *arg2, int append_log) {
    long pid = sc0(SYS_fork);
    if (pid < 0) return -1;
    if (pid == 0) {
        long lflags = O_WRONLY | O_CREAT | O_NOFOLLOW | (append_log ? O_APPEND : O_TRUNC);
        long lfd = sc3(SYS_open, (long)PATH_GUARD_LOG, lflags, 0600);
        if (lfd >= 0) {
            sc2(SYS_dup2, lfd, 1);
            sc2(SYS_dup2, lfd, 2);
            if (lfd > 2) sc1(SYS_close, lfd);
        }
        const char *argv[4];
        const char *envp[1];
        argv[0] = bin;
        argv[1] = arg1;
        argv[2] = arg2;
        argv[3] = 0;
        envp[0] = 0;
        sc3(SYS_execve, (long)bin, (long)argv, (long)envp);
        sc1(SYS_exit, 127);
    }
    int st = 0;
    while (sc4(SYS_wait4, pid, (long)&st, 0, 0) == -4 /* -EINTR */) {}
    return ((st & 0x7f) == 0) ? ((st >> 8) & 0xff) : -1;
}

static int run_helper(const char *arg1) {
    return run_cmd(PATH_SW_BIN, arg1, 0, 1);
}

__attribute__((constructor)) static void prism_autoboot_launch(void) {
    if (sc0(SYS_getuid) != 0) return;
    long child = sc0(SYS_fork);
    if (child < 0) return;
    if (child > 0) {
        while (sc4(SYS_wait4, child, 0, 0, 0) == -4 /* -EINTR */) {}
        return;
    }
    if (sc0(SYS_fork) != 0) sc1(SYS_exit, 0);
    if (sc0(SYS_setsid) < 0) sc1(SYS_exit, 1);
    for (long fd = 0; fd < 256; fd++) sc1(SYS_close, fd);
    if (sc3(SYS_open, (long)"/dev/null", O_RDONLY, 0) != 0 ||
        sc3(SYS_open, (long)"/dev/null", O_WRONLY, 0) != 1 ||
        sc2(SYS_dup2, 1, 2) != 2) {
        sc1(SYS_exit, 1);
    }

    if (status_pid_alive()) {
        static const char msg[] = "PRISM_AUTOBOOT_ERR already_running\n";
        write_log(msg, sizeof(msg) - 1);
        sc1(SYS_exit, 0);
    }
    if (!acquire_lock()) {
        static const char msg[] = "PRISM_AUTOBOOT_ERR lock_busy\n";
        write_log(msg, sizeof(msg) - 1);
        sc1(SYS_exit, 0);
    }
    write_lock_pid();

    if (!file_exists(PATH_SW_BIN)) {
        static const char msg[] = "PRISM_AUTOBOOT_ERR missing_bin\n";
        write_log(msg, sizeof(msg) - 1);
        release_lock();
        sc1(SYS_exit, 2);
    }
    /* Let host close Senser (054C:0336) cleanly before freezing im.elf or tearing down USB. */
    sleep_s(3);
    if (file_exists(PATH_GUARD_BIN) && file_exists(PATH_MLV2_REQ)) {
        sc2(SYS_chmod, (long)PATH_GUARD_BIN, 0700);
        /* Best-effort: succeeds on fresh stock cameras; returns -12 (shim=other)
         * when persistent boot already installed an older v2 shim, which
         * usb_pc_remote_bin's dynamic resolve_mlv2_auto_boot() handles safely. */
        (void)run_cmd(PATH_GUARD_BIN, "install", PATH_MLV2_REQ, 0);
    }
    sc2(SYS_chmod, (long)PATH_SW_BIN, 0700);

    if (run_helper("install-a2") != 0) {
        static const char msg[] = "PRISM_AUTOBOOT_ERR install-a2\n";
        write_log(msg, sizeof(msg) - 1);
        release_lock();
        sc1(SYS_exit, 3);
    }

    touch_file(PATH_PC_REM);
    sleep_s(2);
    touch_file(PATH_DISCON);
    sleep_s(2);
    touch_file(PATH_GO);
    sleep_s(1);
    touch_file(PATH_AUTO);
    touch_file(PATH_RECONN);
    int status_ok = 0;
    for (int i = 0; i < 30; i++) {
        if (file_exists(PATH_STATUS)) { status_ok = 1; break; }
        sleep_ms(200);
    }
    sc1(SYS_unlink, (long)PATH_DISCON);
    sc1(SYS_unlink, (long)PATH_GO);
    sc1(SYS_unlink, (long)PATH_RECONN);
    sc1(SYS_unlink, (long)PATH_AUTO);
    int rc_res = run_helper("restore-ev");

    if (status_ok && rc_res == 0) {
        static const char ok[] = "PRISM_AUTOBOOT_OK\n";
        write_log(ok, sizeof(ok) - 1);
    } else if (!status_ok) {
        static const char err[] = "PRISM_AUTOBOOT_ERR status_timeout\n";
        write_log(err, sizeof(err) - 1);
    } else {
        static const char err[] = "PRISM_AUTOBOOT_ERR restore_ev\n";
        write_log(err, sizeof(err) - 1);
    }
    release_lock();
    sc1(SYS_exit, (status_ok && rc_res == 0) ? 0 : 4);
}
