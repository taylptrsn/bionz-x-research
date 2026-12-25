/* RAM-only USB PC Remote auto-switch installer/verifier for ILCE-7C FW 2.03 (a7c_203).
 * Author: Taylor Peterson (taylptrsn)
 *
 * Installs the PIC Thumb-2 stub (usb_pc_remote_stub.S) into im.elf's unused
 * libtestcmd.so+0x2d00 RX cave via ptrace:
 *   - install-a1: hooks viewUnified2.so GOT[0xb84de8] (BackupManager::Bkup_Read)
 *                 only (0x01071C92 -> 1, 0x01071C93 -> 0 when /tmp_bt/mlv2/usb_pc_remote exists).
 *   - install-a2: install-a1 + hooks libObj.so+0x8a1894 (EventManager::push) to fire
 *                 CmnViewNetworkUtil::startRemoteUSB() once /tmp_bt/mlv2/usb_pc_remote_go appears.
 *   - restore:    reverts GOT[0xb84de8] and libObj.so+0x8a1894 back to stock bytes.
 *   - check:      prints target biases and current hook/cave state without modifying im.elf.
 *
 * Zero NAND/flash/Bkup_Write writes: a camera power cycle completely removes the hook.
 */
#define _DEFAULT_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ptrace.h>
#include <sys/wait.h>
#include <unistd.h>
#include "usb_pc_remote_stub.h"

#define CAVE_OFF            0x2d00u
#define CAVE_CAP            512u
_Static_assert(sizeof(usb_stub_bytes) <= CAVE_CAP && (sizeof(usb_stub_bytes) % 4u) == 0u, "usb_stub_bytes fits CAVE_CAP and is word-aligned");

#ifdef USB_PC_REMOTE_TARGET_ILCE7M3
#define VIEW_ACTION_OPEN_USB    0x1c4660u
#define VIEW_START_REMOTE_USB   0u
#define VIEW_BKUP_READ_PLT      0x159c50u
#define VIEW_BKUP_READ_GOT      0x8e42e4u
#define LIBOBJ_BKUP_READ_GOT    0x126b9b0u
#define VIEW_BKUP_WRITE_GOT     0x8e43a0u
#define LIBOBJ_BKUP_WRITE_GOT   0x126ba84u
#define LIBOBJ_BKUP_WRITE_FN    0x15b228u
#define LIBOBJ_EV_PUSH          0x863f88u
#define USBCTRL_GET_INSTANCE    0x11984u
#define USBCTRL_SEND_JACK       0x12b40u
#define MLV2_SHIM_OFF           0x2800u
#define MLV2_SHIM_END           0x2d00u
#define VIEW_HOOK_SET_ROOT      0x5828cau
#define VIEW_SET_ROOT_PAD       2u

static const unsigned char orig_action_open_usb[12] = {
    0x90, 0xb5, 0x83, 0xb0, 0x00, 0xaf, 0x04, 0x46, 0x38, 0x46, 0x00, 0x23
};
static const unsigned char orig_bkup_read_plt[16] = {
    0x78, 0x47, 0xc0, 0x46, 0x07, 0xc6, 0x8f, 0xe2,
    0x8a, 0xca, 0x8c, 0xe2, 0x88, 0xf6, 0xbc, 0xe5
};
static const unsigned char orig_ev_push[16] = {
    0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x04, 0x46,
    0x02, 0xaf, 0x08, 0x46, 0x0d, 0x46, 0x16, 0x46
};
static const unsigned char orig_usbctrl_get_inst[8] = { 0x13, 0x48, 0x98, 0xb5, 0x78, 0x44, 0x00, 0xaf };
static const unsigned char orig_usbctrl_send_jack[8] = { 0x2d, 0xe9, 0xf0, 0x41, 0x82, 0xb0, 0x00, 0xaf };
#elif defined(USB_PC_REMOTE_TARGET_A6400)
#define VIEW_ACTION_OPEN_USB    0x1b7facu
#define VIEW_START_REMOTE_USB   0u
#define VIEW_BKUP_READ_PLT      0x150780u
#define VIEW_BKUP_READ_GOT      0x945104u
#define LIBOBJ_BKUP_READ_GOT    0x136ae9cu
#define VIEW_BKUP_WRITE_GOT     0x9451bcu
#define LIBOBJ_BKUP_WRITE_GOT   0x136af6cu
#define LIBOBJ_BKUP_WRITE_FN    0x418274u
#define LIBOBJ_EV_PUSH          0x842598u
#define USBCTRL_GET_INSTANCE    0x11968u
#define USBCTRL_SEND_JACK       0x12b24u
#define MLV2_SHIM_OFF           0x2800u
#define MLV2_SHIM_END           0x2d00u
#define VIEW_HOOK_SET_ROOT      0x5ab654u
#define VIEW_SET_ROOT_PAD       0u

static const unsigned char orig_action_open_usb[12] = {
    0x90, 0xb5, 0x85, 0xb0, 0x00, 0xaf, 0x04, 0x46, 0x38, 0x1d, 0x00, 0x23
};
static const unsigned char orig_bkup_read_plt[16] = {
    0x78, 0x47, 0xc0, 0x46, 0x07, 0xc6, 0x8f, 0xe2,
    0xf4, 0xca, 0x8c, 0xe2, 0x78, 0xf9, 0xbc, 0xe5
};
static const unsigned char orig_ev_push[16] = {
    0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x04, 0x46,
    0x02, 0xaf, 0x08, 0x46, 0x0d, 0x46, 0x16, 0x46
};
static const unsigned char orig_usbctrl_get_inst[8] = { 0x13, 0x48, 0x98, 0xb5, 0x78, 0x44, 0x00, 0xaf };
static const unsigned char orig_usbctrl_send_jack[8] = { 0x2d, 0xe9, 0xf0, 0x41, 0x82, 0xb0, 0x00, 0xaf };
#else
#define VIEW_ACTION_OPEN_USB    0x3ece80u
#define VIEW_START_REMOTE_USB   0x474ac0u
#define VIEW_BKUP_READ_PLT      0x183490u
#define VIEW_BKUP_READ_GOT      0xb84de8u
#define LIBOBJ_BKUP_READ_GOT    0x13d3918u
#define VIEW_BKUP_WRITE_GOT     0xb84ebcu
#define LIBOBJ_BKUP_WRITE_GOT   0x13d39f0u
#define LIBOBJ_BKUP_WRITE_FN    0x16809cu
#define LIBOBJ_EV_PUSH          0x8a1894u
#define USBCTRL_GET_INSTANCE    0x11c20u
#define USBCTRL_SEND_JACK       0x12f08u
#define MLV2_SHIM_OFF           0x2800u
#define MLV2_SHIM_END           0x2d00u
#define VIEW_HOOK_SET_ROOT      0x800bc0u
#define VIEW_SET_ROOT_PAD       0u

static const unsigned char orig_action_open_usb[12] = {
    0xf0, 0xb5, 0x83, 0xb0, 0x00, 0xaf, 0x04, 0x46, 0x9b, 0xf5, 0x6a, 0xed
};
static const unsigned char orig_start_remote_usb[12] = {
    0xf0, 0xb5, 0x83, 0xb0, 0x00, 0xaf, 0x0d, 0xf5, 0xb6, 0xed, 0x0f, 0xf5
};
static const unsigned char orig_bkup_read_plt[16] = {
    0x0a, 0xc6, 0x8f, 0xe2, 0x01, 0xca, 0x8c, 0xe2,
    0x50, 0xf9, 0xbc, 0xe5, 0x78, 0x47, 0xc0, 0x46
};
static const unsigned char orig_ev_push[16] = {
    0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x04, 0x46,
    0x02, 0xaf, 0x08, 0x46, 0x0d, 0x46, 0x16, 0x46
};
static const unsigned char orig_usbctrl_get_inst[8] = { 0x13, 0x48, 0x98, 0xb5, 0x78, 0x44, 0x00, 0xaf };
static const unsigned char orig_usbctrl_send_jack[8] = { 0x2d, 0xe9, 0xf0, 0x43, 0x83, 0xb0, 0x00, 0xaf };
#endif

static const unsigned char orig_bkup_write_fn[8] = {
    0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x00, 0xaf
};

#define MAX_TIDS 256
struct user_regs_s { uint32_t uregs[18]; };

static char proc_dir[64];
static uint32_t view_base, libobj_base, testcmd_base, usb_base;
static int tids[MAX_TIDS], ntids;

static const char *proc_path(const char *leaf) {
    static char buf[96];
    snprintf(buf, sizeof(buf), "%s/%s", proc_dir, leaf);
    return buf;
}

static int ends_with(const char *s, const char *suf) {
    size_t sl = strlen(s), pl = strlen(suf);
    return sl >= pl && !strcmp(s + sl - pl, suf);
}

static uint32_t lib_base(const char *name) {
    FILE *f = fopen(proc_path("maps"), "r");
    if (!f) return 0;
    char line[512], path[256];
    uint32_t lo, hi, best = 0xffffffffu;
    while (fgets(line, sizeof(line), f)) {
        path[0] = 0;
        if (sscanf(line, "%x-%x %*s %*x %*s %*u %255s", &lo, &hi, path) >= 3 && ends_with(path, name)) {
            if (lo < best) best = lo;
        }
    }
    fclose(f);
    return best == 0xffffffffu ? 0u : best;
}

static int mapped(uint32_t addr, uint32_t size, const char *name, const char *perm) {
    FILE *f = fopen(proc_path("maps"), "r");
    if (!f) return 0;
    char line[512], perms[8], path[256];
    uint32_t lo, hi;
    int ok = 0;
    while (fgets(line, sizeof(line), f)) {
        path[0] = 0;
        if (sscanf(line, "%x-%x %7s %*x %*s %*u %255s", &lo, &hi, perms, path) >= 4 &&
            lo <= addr && addr + size <= hi && ends_with(path, name)) {
            ok = !*perm || strstr(perms, perm) != NULL;
            break;
        }
    }
    fclose(f);
    return ok;
}

static int find_target(void) {
    DIR *d = opendir("/proc");
    struct dirent *e;
    int found = 0;
    if (!d) return -1;
    while ((e = readdir(d))) {
        char *end, path[64], comm[32] = {0};
        long id = strtol(e->d_name, &end, 10);
        if (!*e->d_name || *end || id <= 0) continue;
        snprintf(path, sizeof(path), "/proc/%ld/comm", id);
        FILE *f = fopen(path, "r");
        if (!f) continue;
        if (fgets(comm, sizeof(comm), f) && !strcmp(comm, "im.elf\n")) {
            found++;
            snprintf(proc_dir, sizeof(proc_dir), "/proc/%ld", id);
        }
        fclose(f);
    }
    closedir(d);
    if (found != 1) return -1;
    view_base = lib_base("/viewUnified2.so");
    libobj_base = lib_base("/libObj.so");
    testcmd_base = lib_base("/libtestcmd.so");
    usb_base = lib_base("/libUsbControl.so");
    if (!view_base || !libobj_base || !testcmd_base || !usb_base) return -1;
    return 0;
}

static int maps_ok(void) {
    return mapped(testcmd_base + CAVE_OFF, CAVE_CAP, "/libtestcmd.so", "x") &&
           mapped(testcmd_base + MLV2_SHIM_OFF, MLV2_SHIM_END - MLV2_SHIM_OFF, "/libtestcmd.so", "x") &&
           mapped(view_base + VIEW_HOOK_SET_ROOT, 16u, "/viewUnified2.so", "x") &&
           mapped(view_base + VIEW_BKUP_READ_PLT, 16u, "/viewUnified2.so", "x") &&
           mapped(view_base + VIEW_ACTION_OPEN_USB, 12u, "/viewUnified2.so", "x") &&
           (!VIEW_START_REMOTE_USB || mapped(view_base + VIEW_START_REMOTE_USB, 12u, "/viewUnified2.so", "x")) &&
           mapped(view_base + VIEW_BKUP_READ_GOT, 4u, "/viewUnified2.so", "rw") &&
           mapped(libobj_base + LIBOBJ_BKUP_READ_GOT, 4u, "/libObj.so", "rw") &&
           mapped(view_base + VIEW_BKUP_WRITE_GOT, 4u, "/viewUnified2.so", "rw") &&
           mapped(libobj_base + LIBOBJ_BKUP_WRITE_GOT, 4u, "/libObj.so", "rw") &&
           mapped(libobj_base + LIBOBJ_BKUP_WRITE_FN, 8u, "/libObj.so", "x") &&
           mapped(libobj_base + LIBOBJ_EV_PUSH, 16u, "/libObj.so", "x") &&
           mapped(usb_base + USBCTRL_GET_INSTANCE, 8u, "/libUsbControl.so", "x") &&
           mapped(usb_base + USBCTRL_SEND_JACK, 8u, "/libUsbControl.so", "x");
}

static int readmem(int fd, uint32_t addr, void *buf, size_t n) {
    size_t got = 0;
    while (got < n) {
        ssize_t k = pread(fd, (char *)buf + got, n - got, (off_t)(addr + got));
        if (k <= 0) return -1;
        got += (size_t)k;
    }
    return 0;
}

static int stop_tid(int tid) {
    if (ptrace(PTRACE_ATTACH, tid, 0, 0)) return -1;
    int st;
    for (;;) {
        pid_t w = waitpid(tid, &st, __WALL);
        if (w < 0) { if (errno == EINTR) continue; return -1; }
        if (WIFSTOPPED(st)) {
            int sig = WSTOPSIG(st);
            if (sig == SIGSTOP) return 0;
            ptrace(PTRACE_CONT, tid, 0, (void *)(long)sig);
            continue;
        }
        return -1;
    }
}

static void resume_tids(int count) {
    for (int i = count - 1; i >= 0; i--) ptrace(PTRACE_DETACH, tids[i], 0, 0);
    ntids = 0;
}

static int freeze(void) {
    ntids = 0;
    for (int pass = 0; pass < 4; pass++) {
        DIR *d = opendir(proc_path("task"));
        if (!d) { resume_tids(ntids); return -6; }
        int added = 0;
        struct dirent *e;
        while ((e = readdir(d))) {
            char *end;
            long id = strtol(e->d_name, &end, 10);
            if (!*e->d_name || *end || id <= 0) continue;
            int seen = 0;
            for (int i = 0; i < ntids; i++) if (tids[i] == (int)id) seen = 1;
            if (seen) continue;
            if (ntids >= MAX_TIDS || stop_tid((int)id)) { closedir(d); resume_tids(ntids); return -7; }
            tids[ntids++] = (int)id;
            added = 1;
        }
        closedir(d);
        if (!added) return 0;
    }
    resume_tids(ntids);
    return -7;
}

static int poke(uint32_t addr, const unsigned char *data, size_t n) {
    if ((n & 3u) != 0u) return -1;
    for (size_t i = 0; i < n; i += 4) {
        uint32_t w = 0;
        memcpy(&w, data + i, n - i >= 4 ? 4 : n - i);
        if (ptrace(PTRACE_POKETEXT, tids[0], (void *)(addr + i), (void *)w)) return -1;
    }
    return 0;
}

static int pcs_clear(void) {
    uint32_t ev_lo = libobj_base + LIBOBJ_EV_PUSH;
    uint32_t ev_hi = ev_lo + 16u;
    for (int round = 0; round < 3; round++) {
        int hit = 0;
        for (int i = 0; i < ntids; i++) {
            struct user_regs_s r;
            if (ptrace(PTRACE_GETREGS, tids[i], 0, &r)) return -9;
            if (r.uregs[15] >= ev_lo && r.uregs[15] < ev_hi) hit = 1;
        }
        if (!hit) return 0;
        resume_tids(ntids);
        usleep(2000);
        if (freeze()) return -8;
    }
    return -8;
}

static void make_ev_push_branch(uint32_t target_va, unsigned char out[16]) {
    /* ldr.w pc, [pc, #0]; .word target_va; nop; nop; nop; nop */
    out[0] = 0xdf; out[1] = 0xf8; out[2] = 0x00; out[3] = 0xf0;
    memcpy(out + 4, &target_va, 4);
    for (int i = 8; i < 16; i += 2) { out[i] = 0x00; out[i + 1] = 0xbf; }
}

/* Dynamically resolve ml_before_set_root from an installed MLV2 shim in libtestcmd.so.
 * Returns (ml_before_set_root_va | 1u), or 0u if no valid shim is installed. */
static uint32_t resolve_mlv2_auto_boot(int mem_fd) {
    unsigned char cur_sr[16];
    if (readmem(mem_fd, view_base + VIEW_HOOK_SET_ROOT, cur_sr, sizeof(cur_sr))) return 0u;
    static const unsigned char ldr_pc[4] = { 0xdf, 0xf8, 0x00, 0xf0 };
    if (memcmp(cur_sr + VIEW_SET_ROOT_PAD, ldr_pc, 4) != 0) return 0u;
    uint32_t sr_va = 0;
    memcpy(&sr_va, cur_sr + VIEW_SET_ROOT_PAD + 4u, 4);
    uint32_t sr = sr_va & ~1u;
    if (sr < testcmd_base + MLV2_SHIM_OFF || sr + 8u > testcmd_base + MLV2_SHIM_END) return 0u;
    uint16_t hw[4];
    if (readmem(mem_fd, sr, hw, sizeof(hw))) return 0u;
    /* Verify ml_hook_set_root prologue: cbz r1, ...; push {r0, r1, r2, lr}; bl ml_before_set_root */
    if ((hw[0] & 0xfd07u) != 0xb101u || hw[1] != 0xb507u) return 0u;
    if ((hw[2] & 0xf800u) != 0xf000u || (hw[3] & 0xd000u) != 0xd000u) return 0u;
    uint32_t s = (hw[2] >> 10) & 1u;
    uint32_t j1 = (hw[3] >> 13) & 1u;
    uint32_t j2 = (hw[3] >> 11) & 1u;
    uint32_t i1 = (~(j1 ^ s)) & 1u;
    uint32_t i2 = (~(j2 ^ s)) & 1u;
    uint32_t imm = (s << 24) | (i1 << 23) | (i2 << 22) |
                   ((uint32_t)(hw[2] & 0x3ffu) << 12) |
                   ((uint32_t)(hw[3] & 0x7ffu) << 1);
    if (s) imm |= 0xfe000000u;
    uint32_t target = (sr + 8u) + imm; /* pc of BL at (sr+4) is sr+8 */
    if (target < testcmd_base + MLV2_SHIM_OFF + 12u ||
        target + 4u > testcmd_base + MLV2_SHIM_END ||
        (target & 1u) != 0u) {
        return 0u;
    }
    uint32_t first_word = 0;
    if (readmem(mem_fd, target, &first_word, 4) || first_word == 0u) return 0u;
    return target | 1u;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    int op = -1; /* 0=check, 1=install-a1, 2=install-a2, 3=restore */
    if (argc == 2) {
        if (!strcmp(argv[1], "check")) op = 0;
        else if (!strcmp(argv[1], "install-a1")) op = 1;
        else if (!strcmp(argv[1], "install-a2")) op = 2;
        else if (!strcmp(argv[1], "restore")) op = 3;
        else if (!strcmp(argv[1], "restore-ev")) op = 4;
    }
    if (op < 0) {
        fprintf(stderr, "usage: usb_pc_remote check|install-a1|install-a2|restore|restore-ev\n");
        return 2;
    }
    if (find_target() || !maps_ok()) {
        printf("USB_SWITCH_RESULT=-5 identity/maps\n");
        return 5;
    }
    uint32_t cave_va = testcmd_base + CAVE_OFF;
    uint32_t got_va = view_base + VIEW_BKUP_READ_GOT;
    uint32_t libobj_got_va = libobj_base + LIBOBJ_BKUP_READ_GOT;
    uint32_t wgot_va = view_base + VIEW_BKUP_WRITE_GOT;
    uint32_t libobj_wgot_va = libobj_base + LIBOBJ_BKUP_WRITE_GOT;
    uint32_t bkup_write_fn_va = libobj_base + LIBOBJ_BKUP_WRITE_FN;
    uint32_t ev_va = libobj_base + LIBOBJ_EV_PUSH;
    printf("TARGET %s view=%08x libobj=%08x testcmd=%08x\n",
           proc_dir, view_base, libobj_base, testcmd_base);

    int fd = open(proc_path("mem"), O_RDONLY);
    if (fd < 0) { printf("USB_SWITCH_RESULT=-10\n"); return 10; }
    int rc = 0, changed = 0;
    if (op && (rc = freeze())) { close(fd); printf("USB_SWITCH_RESULT=%d freeze\n", rc); return 1; }

    unsigned char cur_aou[12], cur_sru[12], cur_plt[16], cur_ev[16], cur_ug[8], cur_us[8], cur_bw[8], cur_cave[CAVE_CAP];
    uint32_t cur_got = 0, cur_libobj_got = 0, cur_wgot = 0, cur_libobj_wgot = 0;
    if (readmem(fd, view_base + VIEW_ACTION_OPEN_USB, cur_aou, 12) ||
        (VIEW_START_REMOTE_USB && readmem(fd, view_base + VIEW_START_REMOTE_USB, cur_sru, 12)) ||
        readmem(fd, view_base + VIEW_BKUP_READ_PLT, cur_plt, 16) ||
        readmem(fd, got_va, &cur_got, 4) ||
        readmem(fd, libobj_got_va, &cur_libobj_got, 4) ||
        readmem(fd, wgot_va, &cur_wgot, 4) ||
        readmem(fd, libobj_wgot_va, &cur_libobj_wgot, 4) ||
        readmem(fd, bkup_write_fn_va, cur_bw, 8) ||
        readmem(fd, ev_va, cur_ev, 16) ||
        readmem(fd, usb_base + USBCTRL_GET_INSTANCE, cur_ug, 8) ||
        readmem(fd, usb_base + USBCTRL_SEND_JACK, cur_us, 8) ||
        readmem(fd, cave_va, cur_cave, sizeof(usb_stub_bytes))) {
        rc = -11;
        goto done;
    }

    int sru_bad = 0;
#ifdef orig_start_remote_usb
    sru_bad = memcmp(cur_sru, orig_start_remote_usb, 12) != 0;
#elif !defined(USB_PC_REMOTE_TARGET_ILCE7M3) && !defined(USB_PC_REMOTE_TARGET_A6400)
    sru_bad = memcmp(cur_sru, orig_start_remote_usb, 12) != 0;
#else
    (void)cur_sru;
#endif
    if (memcmp(cur_aou, orig_action_open_usb, 12) ||
        sru_bad ||
        memcmp(cur_plt, orig_bkup_read_plt, 16) ||
        memcmp(cur_ug, orig_usbctrl_get_inst, 8) ||
        memcmp(cur_us, orig_usbctrl_send_jack, 8) ||
        memcmp(cur_bw, orig_bkup_write_fn, 8)) {
        printf("USB_SWITCH_RESULT=-14 target bytes mismatch\n");
        rc = -14;
        goto done;
    }

    uint32_t stub_bkup_off = 0, stub_ev_off = 0, stub_bw_off = 0;
    memcpy(&stub_bkup_off, usb_stub_bytes + 0x14, 4);
    memcpy(&stub_ev_off, usb_stub_bytes + 0x18, 4);
    memcpy(&stub_bw_off, usb_stub_bytes + 0x24, 4);
    uint32_t bkup_wrap_va = cave_va + (stub_bkup_off & ~1u) + 1u;
    uint32_t ev_wrap_va = cave_va + (stub_ev_off & ~1u) + 1u;
    uint32_t bkup_write_wrap_va = cave_va + (stub_bw_off & ~1u) + 1u;
    uint32_t orig_bkup_write = bkup_write_fn_va + 1u;
    unsigned char ev_br[16];
    make_ev_push_branch(ev_wrap_va, ev_br);

    int a1_view = (cur_got == bkup_wrap_va);
    int a1_obj = (cur_libobj_got == bkup_wrap_va);
    int bw_view = (cur_wgot == bkup_write_wrap_va);
    int bw_obj = (cur_libobj_wgot == bkup_write_wrap_va);
    if (!a1_view && !a1_obj && cur_got != cur_libobj_got) {
        printf("USB_SWITCH_RESULT=-14 got mismatch view=%08x obj=%08x\n", cur_got, cur_libobj_got);
        rc = -14;
        goto done;
    }
    int a1_active = (a1_view && a1_obj && bw_view && bw_obj);
    int a2_active = (!memcmp(cur_ev, ev_br, 16));
    int ev_stock = (!memcmp(cur_ev, orig_ev_push, 16));
    unsigned char zeros[sizeof(usb_stub_bytes)];
    memset(zeros, 0, sizeof(zeros));
    int cave_zero = !memcmp(cur_cave, zeros, sizeof(usb_stub_bytes));
    int cave_stub = !memcmp(cur_cave + 0x24, usb_stub_bytes + 0x24, sizeof(usb_stub_bytes) - 0x24);

    uint32_t ab = resolve_mlv2_auto_boot(fd);
    if (!cave_zero && !cave_stub) {
        uint32_t w0 = 0, w24 = 0;
        memcpy(&w0, cur_cave, 4);
        memcpy(&w24, cur_cave + 0x24, 4);
        printf("STATE a1=%d a2=%d got=%08x ev=%s cave=other(0=%08x,24=%08x) auto_boot=%08x\n",
               a1_active, a2_active, cur_got,
               ev_stock ? "stock" : (a2_active ? "hooked" : "other"),
               w0, w24, ab);
    } else {
        printf("STATE a1=%d a2=%d got=%08x ev=%s cave=%s auto_boot=%08x\n",
               a1_active, a2_active, cur_got,
               ev_stock ? "stock" : (a2_active ? "hooked" : "other"),
               cave_zero ? "zero" : "stub",
               ab);
    }

    if (op == 0) goto done;

    if (op == 3 || op == 4) {
        if ((rc = pcs_clear())) goto done;
        if (op == 3 && (a1_view || a1_obj)) {
            uint32_t orig_bkup = 0;
            memcpy(&orig_bkup, cur_cave, 4);
            if (!orig_bkup ||
                (a1_view && poke(got_va, (unsigned char *)&orig_bkup, 4)) ||
                (a1_obj && poke(libobj_got_va, (unsigned char *)&orig_bkup, 4))) { rc = -19; goto done; }
            changed = 1;
        }
        if (op == 3 && (bw_view || bw_obj)) {
            if ((bw_view && poke(wgot_va, (unsigned char *)&orig_bkup_write, 4)) ||
                (bw_obj && poke(libobj_wgot_va, (unsigned char *)&orig_bkup_write, 4))) { rc = -19; goto done; }
            changed = 1;
        }
        if (a2_active) {
            if (poke(ev_va, orig_ev_push, 16)) { rc = -19; goto done; }
            changed = 1;
        }
        printf("RESTORED changed=%d\n", changed);
        goto done;
    }

    if (!cave_zero && !cave_stub) { rc = -12; goto done; }
    if (!ev_stock && !a2_active) { rc = -13; goto done; }
    if ((op == 1 && a1_active) || (op == 2 && a1_active && a2_active)) {
        if (op == 2 && cave_stub) {
            uint32_t cur_ab = 0;
            memcpy(&cur_ab, cur_cave + 0x1c, 4);
            if (cur_ab != ab) {
                if ((rc = pcs_clear())) goto done;
                if (poke(cave_va + 0x1c, (unsigned char *)&ab, 4)) { rc = -15; goto done; }
                changed = 1;
                printf("UPDATED auto_boot=%08x -> %08x\n", cur_ab, ab);
                goto done;
            }
        }
        printf("ALREADY_INSTALLED\n");
        goto done;
    }

    if (cave_zero || (!a1_view && !a1_obj && !bw_view && !bw_obj && !a2_active)) {
        unsigned char patched[sizeof(usb_stub_bytes)];
        memcpy(patched, usb_stub_bytes, sizeof(usb_stub_bytes));
        uint32_t orig_bkup = !a1_view ? cur_got : cur_libobj_got;
        uint32_t start_usb = VIEW_START_REMOTE_USB ? (view_base + VIEW_START_REMOTE_USB + 1u) : 0u;
        uint32_t ev_cont = ev_va + 0x10u + 1u;
        uint32_t ug = usb_base + USBCTRL_GET_INSTANCE + 1u;
        uint32_t us = usb_base + USBCTRL_SEND_JACK + 1u;
        memcpy(patched + 0x00, &orig_bkup, 4);
        memcpy(patched + 0x04, &start_usb, 4);
        memcpy(patched + 0x08, &ev_cont, 4);
        memcpy(patched + 0x0c, &ug, 4);
        memcpy(patched + 0x10, &us, 4);
        memcpy(patched + 0x1c, &ab, 4);
        memcpy(patched + 0x20, &orig_bkup_write, 4);
        if (poke(cave_va, patched, sizeof(patched))) { rc = -15; goto done; }
    } else if (op == 2 && cave_stub) {
        uint32_t cur_ab = 0;
        memcpy(&cur_ab, cur_cave + 0x1c, 4);
        if (cur_ab != ab) {
            if (a2_active && (rc = pcs_clear())) goto done;
            if (poke(cave_va + 0x1c, (unsigned char *)&ab, 4)) { rc = -15; goto done; }
            changed = 1;
        }
    }

    if (!a1_active) {
        if ((!a1_view && poke(got_va, (unsigned char *)&bkup_wrap_va, 4)) ||
            (!a1_obj && poke(libobj_got_va, (unsigned char *)&bkup_wrap_va, 4)) ||
            (!bw_view && poke(wgot_va, (unsigned char *)&bkup_write_wrap_va, 4)) ||
            (!bw_obj && poke(libobj_wgot_va, (unsigned char *)&bkup_write_wrap_va, 4))) { rc = -15; goto done; }
        changed = 1;
    }
    if (op == 2 && !a2_active) {
        if ((rc = pcs_clear())) goto done;
        if (poke(ev_va, ev_br, 16)) { rc = -15; goto done; }
        changed = 1;
    }
    printf("INSTALLED mode=%s cave=%08x..%08x bkup_wrap=%08x ev_wrap=%08x\n",
           op == 2 ? "a2" : "a1", cave_va, cave_va + (uint32_t)sizeof(usb_stub_bytes),
           bkup_wrap_va, ev_wrap_va);

done:
    if (op) resume_tids(ntids);
    close(fd);
    printf("USB_SWITCH_RESULT=%d changed=%d\n", rc, changed);
    return rc ? 1 : 0;
}
