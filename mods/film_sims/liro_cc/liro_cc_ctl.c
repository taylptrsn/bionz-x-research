#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "bionz_cc_install.h"
#if defined(TARGET_A7C_203)
#include "targets/a7c_203.h"
#define TGT_NAME         "a7c_203"
#define TGT_SHM_PA       A7C_203_SHM_PA
#define TGT_CODE_PA      A7C_203_CODE_PA
#define TGT_VTABLE_A_PA  A7C_203_CC_VTABLE_A_PA
#define TGT_VTABLE_B_PA  A7C_203_CC_VTABLE_B_PA
#define TGT_EC_DIR_VA    A7C_203_EC_DIR_VA
#define TGT_ORIG_CAP0    A7C_203_ORIG_CAP0
#define TGT_ORIG_LIVE0   A7C_203_ORIG_LIVE0
#define TGT_ORIG_EC0     A7C_203_ORIG_EC0
#define TGT_CC_DESC()    a7c_203_cc_desc()
#elif defined(TARGET_A7M3_404)
#include "targets/a7m3_404.h"
#define TGT_NAME         "a7m3_404"
#define TGT_SHM_PA       A7M3_404_SHM_PA
#define TGT_CODE_PA      A7M3_404_CODE_PA
#define TGT_VTABLE_A_PA  A7M3_404_CC_VTABLE_A_PA
#define TGT_VTABLE_B_PA  A7M3_404_CC_VTABLE_B_PA
#define TGT_EC_DIR_VA    A7M3_404_EC_DIR_VA
#define TGT_ORIG_CAP0    A7M3_404_ORIG_CAP0
#define TGT_ORIG_LIVE0   A7M3_404_ORIG_LIVE0
#define TGT_ORIG_EC0     A7M3_404_ORIG_EC0
#define TGT_CC_DESC()    a7m3_404_cc_desc()
#else
#include "targets/a6400_8257.h"
#define TGT_NAME         "a6400_8257"
#define TGT_SHM_PA       A6400_8257_SHM_PA
#define TGT_CODE_PA      A6400_8257_CODE_PA
#define TGT_VTABLE_A_PA  A6400_8257_CC_VTABLE_A_PA
#define TGT_VTABLE_B_PA  A6400_8257_CC_VTABLE_B_PA
#define TGT_EC_DIR_VA    A6400_8257_EC_DIR_VA
#define TGT_ORIG_CAP0    A6400_8257_ORIG_CAP0
#define TGT_ORIG_LIVE0   A6400_8257_ORIG_LIVE0
#define TGT_ORIG_EC0     A6400_8257_ORIG_EC0
#define TGT_CC_DESC()    a6400_8257_cc_desc()
#endif
#include "bionz_cc_blob.h"

static int phys_rw(int fd, uint32_t pa, void *buf, uint32_t len, int is_write) {
    uint8_t *p = (uint8_t *)buf;
    uint32_t done = 0u;
    while (done < len) {
        uint32_t cur = pa + done;
        uint32_t page = cur & ~0xfffu;
        uint32_t off = cur - page;
        uint32_t chunk = 4096u - off;
        if (chunk > len - done) chunk = len - done;
        int prot = is_write ? (PROT_READ | PROT_WRITE) : PROT_READ;
        void *m = mmap(NULL, 4096u, prot, MAP_SHARED, fd, (off_t)page);
        if (m == MAP_FAILED) return -1;
        volatile uint8_t *v = (volatile uint8_t *)m + off;
        for (uint32_t i = 0u; i < chunk; i++) {
            if (is_write) v[i] = p[done + i];
            else p[done + i] = v[i];
        }
        munmap(m, 4096u);
        done += chunk;
    }
    return 0;
}

static int check_free_window(int fd) {
    uint32_t start = TGT_SHM_PA - BIONZ_CC_GUARD_BYTES;
    uint32_t end = TGT_CODE_PA + 0x4000u + BIONZ_CC_GUARD_BYTES;
    uint32_t buf[64];
    for (uint32_t pa = start; pa < end; pa += sizeof(buf)) {
        if (phys_rw(fd, pa, buf, sizeof(buf), 0) != 0) return -1;
        for (uint32_t i = 0u; i < 64u; i++) {
            if (!bionz_cc_word_is_fill(buf[i])) {
                printf("BUSY pa=0x%08x val=0x%08x\n", pa + i * 4u, buf[i]);
                return 0;
            }
        }
    }
    return 1;
}

static int do_install(int fd) {
    uint32_t vt_a[8], vt_b[24], ec_dir[72];
    if (phys_rw(fd, TGT_VTABLE_A_PA, vt_a, sizeof(vt_a), 0) != 0) return -2;
    if (phys_rw(fd, TGT_VTABLE_B_PA, vt_b, sizeof(vt_b), 0) != 0) return -3;
    if (phys_rw(fd, TGT_EC_DIR_VA - 0x60000000u, ec_dir, sizeof(ec_dir), 0) != 0) return -4;

    if (vt_a[0] != TGT_ORIG_CAP0 || vt_b[2] != TGT_ORIG_LIVE0 || ec_dir[0] != TGT_ORIG_EC0) {
        printf("SIG_FAIL vt_a0=%08x vt_b2=%08x ec0=%08x\n", vt_a[0], vt_b[2], ec_dir[0]);
        return -5;
    }
    int free_ok = check_free_window(fd);
    if (free_ok != 1) return -6;

    /* Zero 16 KiB SHM */
    uint32_t zeros[64];
    memset(zeros, 0, sizeof(zeros));
    for (uint32_t off = 0u; off < 0x4000u; off += sizeof(zeros)) {
        if (phys_rw(fd, TGT_SHM_PA + off, zeros, sizeof(zeros), 1) != 0) return -7;
    }

    /* Patch hdr_code_vma (+0x08) and hdr_shm_vma (+0x0c) in blob and write to CODE_PA */
    uint8_t blob[BIONZ_CC_BLOB_SIZE];
    memcpy(blob, BIONZ_CC_BLOB, sizeof(blob));
    uint32_t code_vma = 0x60000000u + TGT_CODE_PA;
    uint32_t shm_vma = 0x60000000u + TGT_SHM_PA;
    memcpy(blob + 8u, &code_vma, 4u);
    memcpy(blob + 12u, &shm_vma, 4u);
    if (phys_rw(fd, TGT_CODE_PA, blob, sizeof(blob), 1) != 0) return -8;

    /* Populate SHM descriptor + orig tables + header (BYPASS mode) */
    bionz_cc_desc_t desc = TGT_CC_DESC();
    uint32_t orig_cap[7] = { vt_a[0], vt_a[1], vt_a[2], vt_a[3], vt_a[5], vt_a[6], vt_a[7] };
    uint32_t orig_live[11] = { vt_b[2], vt_b[3], vt_b[4], vt_b[6], vt_b[8], vt_b[10], vt_b[11], vt_b[16], vt_b[17], vt_b[22], vt_b[1] };
    phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, desc), &desc, sizeof(desc), 1);
    phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, orig_cap_fn), orig_cap, sizeof(orig_cap), 1);
    phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, orig_live_fn), orig_live, sizeof(orig_live), 1);
    phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, orig_ec_dir), ec_dir, sizeof(ec_dir), 1);
    uint32_t hdr[5] = { BIONZ_CC_SHM_MAGIC, BIONZ_CC_PROTO_VER, BIONZ_CC_MODE_BYPASS, 0u, 0u };
    phys_rw(fd, TGT_SHM_PA, hdr, sizeof(hdr), 1);

    /* Mandatory readback before touching VTables */
    uint8_t back[BIONZ_CC_BLOB_SIZE];
    if (phys_rw(fd, TGT_CODE_PA, back, sizeof(back), 0) != 0 || memcmp(back, blob, sizeof(blob)) != 0) {
        printf("READBACK_FAIL\n");
        return -9;
    }

    /* Patch VTable A & VTable B */
    uint32_t cap0 = code_vma + BIONZ_CC_CAP_THUNK0_OFF + 1u;
    uint32_t live0 = code_vma + BIONZ_CC_LIVE_THUNK0_OFF + 1u;
    vt_a[0] = cap0 + 0u * 8u; vt_a[1] = cap0 + 1u * 8u; vt_a[2] = cap0 + 2u * 8u; vt_a[3] = cap0 + 3u * 8u;
    vt_a[5] = cap0 + 4u * 8u; vt_a[6] = cap0 + 5u * 8u; vt_a[7] = cap0 + 6u * 8u;

    vt_b[1]  = live0 + 10u * 8u; vt_b[2]  = live0 + 0u * 8u; vt_b[3]  = live0 + 1u * 8u;
    vt_b[4]  = live0 + 2u * 8u;  vt_b[5]  = live0 + 2u * 8u; vt_b[6]  = live0 + 3u * 8u;
    vt_b[7]  = live0 + 2u * 8u;  vt_b[8]  = live0 + 4u * 8u; vt_b[9]  = live0 + 4u * 8u;
    vt_b[10] = live0 + 5u * 8u;  vt_b[11] = live0 + 6u * 8u; vt_b[16] = live0 + 7u * 8u;
    vt_b[17] = live0 + 8u * 8u;  vt_b[18] = live0 + 5u * 8u; vt_b[19] = live0 + 1u * 8u;
    vt_b[21] = live0 + 2u * 8u;  vt_b[22] = live0 + 9u * 8u;

    if (phys_rw(fd, TGT_VTABLE_A_PA, vt_a, sizeof(vt_a), 1) != 0) return -10;
    if (phys_rw(fd, TGT_VTABLE_B_PA, vt_b, sizeof(vt_b), 1) != 0) return -11;
    printf("INSTALLED target=%s shm=0x%08x code=0x%08x size=%u\n", TGT_NAME, TGT_SHM_PA, TGT_CODE_PA, BIONZ_CC_BLOB_SIZE);
    return 0;
}

static int do_status(int fd) {
    uint32_t hdr[5], cnt[8];
    if (phys_rw(fd, TGT_SHM_PA, hdr, sizeof(hdr), 0) != 0) return -1;
    if (phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, ec_dir_redirected), cnt, sizeof(cnt), 0) != 0) return -2;
    printf("SHM magic=%08x ver=%u mode=%u bank=%u gen=%u\n", hdr[0], hdr[1], hdr[2], hdr[3], hdr[4]);
    printf("HITS cap=%u live=%u bypass=%u captures=%u restores=%u matmul=%u null=%u\n",
           cnt[1], cnt[2], cnt[3], cnt[4], cnt[5], cnt[6], cnt[7]);
    return 0;
}

static int do_acros(int fd) {
    bionz_cc_bank_t bank;
    memset(&bank, 0, sizeof(bank));
    bank.generation = 1u;
    bank.ch_mask = BIONZ_CC_CH_MATRIX;
    bank.flags = 0u;
    const int16_t mono[9] = { 306, 601, 117, 306, 601, 117, 306, 601, 117 };
    memcpy(bank.photo_mat3x3, mono, sizeof(mono));
    memcpy(bank.live_mat3x3, mono, sizeof(mono));
    phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, banks), &bank, sizeof(bank), 1);
    uint32_t ctrl[3] = { BIONZ_CC_MODE_ACTIVE, 0u, 1u };
    phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, mode), ctrl, sizeof(ctrl), 1);
    printf("ACROS_ACTIVE\n");
    return 0;
}

static int do_bypass(int fd) {
    uint32_t magic = 0u;
    if (phys_rw(fd, TGT_SHM_PA, &magic, 4u, 0) != 0 || magic != BIONZ_CC_SHM_MAGIC) {
        printf("MAGIC_FAIL 0x%08x\n", magic);
        return -1;
    }
    uint32_t mode = BIONZ_CC_MODE_BYPASS;
    if (phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, mode), &mode, 4u, 1) != 0) {
        printf("BYPASS_FAIL\n");
        return -2;
    }
    printf("BYPASS_SET\n");
    return 0;
}

static int do_read_telemetry(int fd) {
    uint32_t hdr[5], cnt[8];
    bionz_cc_stock_slot_t slots[BIONZ_CC_STOCK_SLOTS];
    if (phys_rw(fd, TGT_SHM_PA, hdr, sizeof(hdr), 0) != 0) return -1;
    if (hdr[0] != BIONZ_CC_SHM_MAGIC) {
        printf("{\"error\":\"magic_mismatch\",\"magic\":\"0x%08x\"}\n", hdr[0]);
        return -2;
    }
    if (phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, ec_dir_redirected), cnt, sizeof(cnt), 0) != 0) return -3;
    if (phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, stock_slots), slots, sizeof(slots), 0) != 0) return -4;

    printf("{\"target\":\"%s\",\"shm_pa\":\"0x%08x\",\"proto_ver\":%u,\"mode\":%u,\"active_bank\":%u,\"generation\":%u,",
           TGT_NAME, TGT_SHM_PA, hdr[1], hdr[2], hdr[3], hdr[4]);
    printf("\"counters\":{\"ec_dir_redirected\":%u,\"cap_hits\":%u,\"live_hits\":%u,\"bypass_hits\":%u,\"stock_captures\":%u,\"stock_restores\":%u,\"mat_mul_hits\":%u,\"null_guard_hits\":%u},\"stock_slots\":[",
           cnt[0], cnt[1], cnt[2], cnt[3], cnt[4], cnt[5], cnt[6], cnt[7]);
    for (uint32_t s = 0u; s < BIONZ_CC_STOCK_SLOTS; s++) {
        if (s > 0u) printf(",");
        printf("{\"idx\":%u,\"coord_va\":\"0x%08x\",\"valid\":%u,\"dirty\":%u,\"restore_left\":%u,\"lut_en\":%u,\"lut_blend_y\":%u,\"lut_blend_c\":%u,\"lut_mode_flag\":%u,\"lut_bypass_hi\":%u,\"lut_ptr\":\"0x%08x\",\"coef8\":[",
               s, slots[s].coord_va, slots[s].valid, slots[s].dirty, slots[s].restore_left,
               slots[s].lut_en, slots[s].lut_blend_y, slots[s].lut_blend_c, slots[s].lut_mode_flag,
               slots[s].lut_bypass_hi, slots[s].lut_ptr);
        for (int i = 0; i < 8; i++) printf("%s%d", i ? "," : "", (int)slots[s].coef8[i]);
        printf("],\"mat\":[");
        for (int i = 0; i < 9; i++) printf("%s%d", i ? "," : "", (int)slots[s].mat[i]);
        printf("]}");
    }
    printf("]}\n");
    return 0;
}

/* Single-publisher invariant: keep FilmSimulations.mod at Stock/Off during Phase 2
 * write-bank streaming so im.elf and liro_cc_ctl never race on the inactive SHM bank. */
static int do_write_bank(int fd, const char *path) {
    FILE *fp = fopen(path, "rb");
    if (!fp) { printf("BANK_OPEN_FAIL\n"); return -1; }
    bionz_cc_bank_t bank;
    size_t n = fread(&bank, 1u, sizeof(bank), fp);
    int extra = fgetc(fp);
    fclose(fp);
    if (n != sizeof(bank) || extra != EOF) {
        printf("BANK_SIZE_FAIL got=%u want=%u\n", (unsigned)n, (unsigned)sizeof(bank));
        return -2;
    }
    uint32_t hdr[5];
    if (phys_rw(fd, TGT_SHM_PA, hdr, sizeof(hdr), 0) != 0 || hdr[0] != BIONZ_CC_SHM_MAGIC) {
        printf("MAGIC_FAIL 0x%08x\n", hdr[0]);
        return -3;
    }
    uint32_t next_bank = (hdr[3] ^ 1u) & 1u;
    uint32_t next_gen = hdr[4] + 1u;
    if (next_gen == 0u) next_gen = 1u;
    bank.generation = next_gen;
    uint32_t bpa = TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, banks) + next_bank * (uint32_t)sizeof(bank);
    if (phys_rw(fd, bpa, &bank, sizeof(bank), 1) != 0) {
        printf("BANK_WRITE_FAIL\n");
        return -4;
    }
    uint32_t ctrl[3] = { BIONZ_CC_MODE_ACTIVE, next_bank, next_gen };
    if (phys_rw(fd, TGT_SHM_PA + __builtin_offsetof(bionz_cc_shm_t, mode), ctrl, sizeof(ctrl), 1) != 0) {
        printf("CTRL_WRITE_FAIL\n");
        return -5;
    }
    printf("BANK_ACTIVE bank=%u gen=%u\n", next_bank, next_gen);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2 || argc > 3) {
        printf("usage: liro_cc_ctl install|status|read-telemetry|acros|bypass|write-bank <file>\n");
        return 2;
    }
    int is_ro = (!strcmp(argv[1], "status") || !strcmp(argv[1], "read-telemetry"));
    int fd = open("/dev/mem", (is_ro ? O_RDONLY : O_RDWR) | O_SYNC);
    if (fd < 0) { printf("OPEN_MEM_FAIL\n"); return 1; }
    int rc = 2;
    if (argc == 2 && !strcmp(argv[1], "install")) rc = do_install(fd);
    else if (argc == 2 && !strcmp(argv[1], "status")) rc = do_status(fd);
    else if (argc == 2 && !strcmp(argv[1], "read-telemetry")) rc = do_read_telemetry(fd);
    else if (argc == 2 && !strcmp(argv[1], "acros")) rc = do_acros(fd);
    else if (argc == 2 && !strcmp(argv[1], "bypass")) rc = do_bypass(fd);
    else if (argc == 2 && !strcmp(argv[1], "install-a1")) { rc = do_install(fd); if (rc == 0) rc = do_acros(fd); }
    else if (argc == 3 && !strcmp(argv[1], "write-bank")) rc = do_write_bank(fd, argv[2]);
    close(fd);
    return rc;
}
