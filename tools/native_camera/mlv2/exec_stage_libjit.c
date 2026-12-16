/* Tiny -nostdlib libJit.so runner that executes /tmp/jiritsu/pa_stage/pa_run.sh. */
#define SCRIPT "/tmp/jiritsu/pa_stage/pa_run.sh"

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

__attribute__((constructor)) static void launch(void) {
    if (sc0(199 /* SYS_getuid32 */) != 0) return;
    if (sc2(33 /* SYS_access */, (long)SCRIPT, 4 /* R_OK */) != 0) return;
    long child = sc0(2 /* SYS_fork */);
    if (child < 0) return;
    if (child > 0) {
        while (sc4(114 /* SYS_wait4 */, child, 0, 0, 0) == -4) {}
        return;
    }
    if (sc0(2 /* SYS_fork */) != 0) sc1(1, 0);
    if (sc0(66 /* SYS_setsid */) < 0) sc1(1, 1);
    for (long fd = 0; fd < 256; fd++) sc1(6, fd);
    if (sc3(5, (long)"/dev/null", 0, 0) != 0 ||
        sc3(5, (long)"/dev/null", 1, 0) != 1 ||
        sc2(63, 1, 2) != 2)
        sc1(1, 1);
    const char *argv[3];
    argv[0] = "sh";
    argv[1] = SCRIPT;
    argv[2] = 0;
    const char *envp[2];
    envp[0] = "PATH=/usr/bin:/bin:/sbin:/usr/sbin";
    envp[1] = 0;
    sc3(11 /* SYS_execve */, (long)"/bin/sh", (long)argv, (long)envp);
    sc1(1, 127);
}
