/* Arrivederci (full, ILCE-7M3 4.04): shared layout of the colour-matrix kit in av-cam RAM.
 *
 * The kit is a small Thumb blob plus a control block in free LIRO tail RAM (runtime tail 0x6481B300,
 * limit 0x648C5FFC), away from Film Sims 3D's window (0x64860000..0x64868000):
 *   SHM  VA 0x648A0000 (PA 0x048A0000), 4 KiB
 *   CODE VA 0x648A1000 (PA 0x048A1000), 4 KiB
 * Each of the 23 table-B entries (CC_MonLV, VA 0x64725638) is pointed at its own thunk. The thunk calls
 * the stock entry, then replaces the colour matrix in cc_out (+0x50) and its aux mirror (+0xAE) with
 * the ARRI matrix only when it equals the stock S-Gamut3.Cine matrix, which the selector 0x63aec8b0
 * copies unchanged from colour-mode index 23 (settings object + 0x1190, PA 0x04628356). Nothing that
 * Sony's backup saves is written. OFF first sets enabled = 2 so the thunks put the stock matrix back
 * for a few frames, then restores table B. */
#ifndef ARRI_SHM_H
#define ARRI_SHM_H
#include <stdint.h>

#define ARRI_VA2PA(va)        ((uint32_t)(va) - 0x60000000u)
#define ARRI_SHM_VMA          0x648A0000u
#define ARRI_SHM_SIZE         0x00001000u
#define ARRI_CODE_VMA         0x648A1000u
#define ARRI_CODE_SIZE        0x00001000u
#define ARRI_SHM_PA           ARRI_VA2PA(ARRI_SHM_VMA)
#define ARRI_CODE_PA          ARRI_VA2PA(ARRI_CODE_VMA)

#define ARRI_SHM_MAGIC        0x41525243u  /* "CRRA" */
#define ARRI_HDR_MAGIC        0x41525248u  /* "HRRA" */
#define ARRI_PROTO            1u
#define ARRI_VT_B_VA          0x64725638u
#define ARRI_VT_B_CNT         23u

#define ARRI_CC_PARAM_OUT     0x64u   /* param2 + 0x64 -> cc_out (Film Sims 3D coord_out) */
#define ARRI_CC_OUT_MAT       0x50u   /* cc_out + 0x50: 3x3 Q10 int16 */
#define ARRI_CC_PARAM_AUX     0x58u   /* param2 + 0x58 -> p; *p -> aux; aux + 0xAE: mirror */
#define ARRI_AUX_MAT          0xAEu

typedef struct {
    uint32_t magic;               /* ARRI_SHM_MAGIC, written last */
    uint32_t proto;
    uint32_t enabled;             /* 1 = stock -> ARRI, 2 = ARRI -> stock (OFF drain), else pass through */
    uint32_t hits;                /* thunk calls */
    uint32_t replaced;            /* cc_out matrices replaced */
    uint32_t aux_replaced;        /* aux mirrors replaced */
    uint32_t seen_other;          /* cc_out matrix neither stock S-Gamut3.Cine nor ARRI */
    uint32_t orig_b[ARRI_VT_B_CNT];
    int16_t  stock[9];            /* stock S-Gamut3.Cine matrix (Q10) */
    int16_t  arri[9];             /* ARRI Classic matrix (Q10) */
    uint32_t reverted;            /* cc_out / aux matrices put back to stock while enabled == 2 */
    int16_t  last_other[9];       /* last cc_out matrix counted in seen_other (diagnostic) */
    uint16_t pad;
} arri_shm_t;

typedef struct {
    uint32_t hdr_magic;           /* ARRI_HDR_MAGIC */
    uint32_t proto;
    uint32_t code_vma;
    uint32_t shm_vma;
    uint32_t thunks[ARRI_VT_B_CNT];
} arri_hdr_t;

#endif
