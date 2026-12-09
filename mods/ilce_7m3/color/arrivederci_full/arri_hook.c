/* Arrivederci (full, ILCE-7M3 4.04): colour-matrix hook blob, runs inside av-cam (RTOS task context).
 * Freestanding: no libc, no syscalls, no locks. See arri_shm.h for the layout and the rule. */
#include <stdint.h>
#include "arri_shm.h"

typedef void (*arri_fn_t)(void *p1, void *p2);

static inline arri_shm_t *shm(void) { return (arri_shm_t *)(uintptr_t)ARRI_SHM_VMA; }

/* av-cam RAM window the pointers must fall in before they are dereferenced */
static inline uint32_t ram_ok(uint32_t p) { return p >= 0x60000000u && p < 0x6A000000u && (p & 1u) == 0u; }

static uint32_t eq9(volatile const int16_t *m, const int16_t *ref)
{
    for (uint32_t i = 0u; i < 9u; i++)
        if (m[i] != ref[i]) return 0u;
    return 1u;
}

static uint32_t swap9(volatile int16_t *m, const int16_t *from, const int16_t *to)
{
    if (!eq9(m, from)) return 0u;
    for (uint32_t i = 0u; i < 9u; i++) m[i] = to[i];
    return 1u;
}

static void post(arri_shm_t *s, void *p2, const int16_t *from, const int16_t *to, uint32_t fwd)
{
    uint32_t p = (uint32_t)(uintptr_t)p2;
    if (!ram_ok(p)) return;
    uint32_t out = *(volatile uint32_t *)(uintptr_t)(p + ARRI_CC_PARAM_OUT);
    if (ram_ok(out)) {
        volatile int16_t *m = (volatile int16_t *)(uintptr_t)(out + ARRI_CC_OUT_MAT);
        if (swap9(m, from, to)) {
            if (fwd) s->replaced += 1u; else s->reverted += 1u;
        } else if (!eq9(m, to)) {
            s->seen_other += 1u;
            for (uint32_t i = 0u; i < 9u; i++) s->last_other[i] = m[i];
        }
    }
    uint32_t pp = *(volatile uint32_t *)(uintptr_t)(p + ARRI_CC_PARAM_AUX);
    if (ram_ok(pp)) {
        uint32_t aux = *(volatile uint32_t *)(uintptr_t)pp;
        if (ram_ok(aux) && swap9((volatile int16_t *)(uintptr_t)(aux + ARRI_AUX_MAT), from, to)) {
            if (fwd) s->aux_replaced += 1u; else s->reverted += 1u;
        }
    }
}

static void tramp(void *p1, void *p2, uint32_t i)
{
    arri_shm_t *s = shm();
    uint32_t orig = s->orig_b[i];
    if (orig != 0u) ((arri_fn_t)(uintptr_t)orig)(p1, p2);
    if (s->magic != ARRI_SHM_MAGIC) return;
    if (s->enabled == 1u) {
        s->hits += 1u;
        post(s, p2, s->stock, s->arri, 1u);
    } else if (s->enabled == 2u) {
        post(s, p2, s->arri, s->stock, 0u);
    }
}

#define T(i) void arri_thunk_##i(void *p1, void *p2) { tramp(p1, p2, (i)); }
T(0) T(1) T(2) T(3) T(4) T(5) T(6) T(7) T(8) T(9) T(10) T(11)
T(12) T(13) T(14) T(15) T(16) T(17) T(18) T(19) T(20) T(21) T(22)
#define A(i) (uint32_t)(uintptr_t)&arri_thunk_##i

__attribute__((section(".header"), used))
const arri_hdr_t arri_header = {
    .hdr_magic = ARRI_HDR_MAGIC,
    .proto = ARRI_PROTO,
    .code_vma = ARRI_CODE_VMA,
    .shm_vma = ARRI_SHM_VMA,
    .thunks = { A(0), A(1), A(2), A(3), A(4), A(5), A(6), A(7), A(8), A(9), A(10), A(11),
                A(12), A(13), A(14), A(15), A(16), A(17), A(18), A(19), A(20), A(21), A(22) },
};
