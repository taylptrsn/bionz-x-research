"""What the ILCE-6400 stock kernel lets /dev/mem reach, and what the hardware survives (E0647).

The stock kernel (3.0.27_nl-rt106+, Image SHA-256 d7a9ae09...) puts no useful guard in front
of /dev/mem:

  * no CONFIG_STRICT_DEVMEM (no devmem_is_allowed in the live symbols);
  * valid_mmap_phys_addr_range accepts any range below 4 GiB;
  * Sony's mach-cxd900x0/mmap.c attribute check (phys_mem_access_prot_allowed) is off: the
    module parameter mmap.debug is 0 (BSS default, read on the camera). When non-zero it warns
    (1), refuses (2) or BUG()s (other values) on a cached/uncached attribute conflict;
  * phys_mem_access_prot: pages the kernel tracks as RAM (sparsemem section present) become
    Normal non-cacheable with O_SYNC and *cacheable* without it; everything else is
    Strongly-ordered;
  * read()/write() on /dev/mem go through the kernel linear map (valid_phys_addr_range up to
    high_memory), so a bad address faults in kernel mode.

The hardware is the only limit, and Sony's exception monitor (em_exception_monitor) turns
any synchronous external abort -- even one taken by a user process -- into "Entering
exception monitor" followed by WARMBOOT. Measured on 2026-11-19 (persisted /proc/klog):
_ro_page reading PA 0x000F8000 -> "external abort on non-linefetch (0x008)" -> warm reboot.
The monitor is reached only from die() (kernel-mode faults) and do_coredump() (an uncaught
SIGBUS). A reader that handles SIGBUS survives a precise abort: on 2026-11-19, with an explicit
go-ahead, ro_page v2 (sigsetjmp + SIGBUS handler) read PA 0x000F8000 on the camera, the kernel
logged "Unhandled fault: external abort on non-linefetch (0x008)", ro_page reported
"bus error caught", and the camera kept running. Imprecise aborts and kernel-mode accesses
cannot be caught this way.

Policy, from that evidence:
  ALLOWED     verified passive register / SRAM pages (VERIFIED_PAGES), and, when catching=True,
              verified ORIL_RAM pages (VERIFIED_ORIL_PAGES) and verified WBIMEM_RAM pages
              (VERIFIED_WBIMEM_PAGES)
  GO          other pages inside the io table or the kernel-mapped SRAM: need an explicit
              per-address user go-ahead (registers may have read side effects; unverified SRAM
              pages remain per-address GO)
  With catching=True (the reader handles SIGBUS, like ro_page v2), the reserved first MiB,
  undecoded holes, unverified ORIL_RAM pages, and unverified WBIMEM_RAM pages move from
  FORBIDDEN to GO: a precise abort is survivable, but each address still needs a go-ahead
  because an imprecise abort would not be. Previously verified ORIL_RAM pages
  (VERIFIED_ORIL_PAGES) and WBIMEM_RAM pages (VERIFIED_WBIMEM_PAGES) are ALLOWED with
  catching=True. The rest of DRAM stays FORBIDDEN (the risk there is the attribute alias,
  not an abort).
  FORBIDDEN   everything else: the reserved first MiB, all DRAM (use process memory/ptrace
              through the owner's mapping instead, E0298), unmapped holes, SRAM beyond 1 MiB,
              multi-page/bulk ranges, read() on /dev/mem, /dev/kmem, /dev/stream
"""
from __future__ import annotations

from dataclasses import dataclass

PAGE = 0x1000

# Static io table of cxd900x0_map_io (iotable at 0x604B4AF0, 8 entries, all MT_DEVICE).
IOTABLE = (
    (0xF0000000, 0x05000000), (0xF5000000, 0x00100000), (0xF6000000, 0x00100000),
    (0xF8000000, 0x00100000), (0xF9000000, 0x00100000), (0xFA000000, 0x04000000),
    (0xBF800000, 0x00100000), (0xBFC00000, 0x00100000),
)
SRAM = (0xFE000000, 0x00100000)          # 1 MiB SRAM; the kernel maps a 16 MiB window from here
SRAM_WINDOW = (0xFE000000, 0x01000000)
DRAM_BANKS = ((0x00000000, 0x40000000), (0x80000000, 0x10000000))
RESERVED_FIRST_MIB = (0x00000000, 0x00100000)
# The reserved wbimem region in DRAM: kernel cmdline reserves wbimem=0x500000@0x03085000 (E0527,
# /proc/osal/ulogio in E1895), covering sub-micro link buffers and ulogio log/print buffers.
# Unverified WBIMEM_RAM pages are per-address GO (catching=True only); verified pages
# (VERIFIED_WBIMEM_PAGES) are ALLOWED for a SIGBUS-catching reader.
WBIMEM_RAM = (0x03085000, 0x00500000)

# The av-cam ORIL image in DRAM: av-cam.bin is preloaded at PA 0x035C6000 (VA 0x635C6000, E0521)
# and the ORIL descriptor's limit word sits at VA 0x648C5FFC (E0765), so the image, its RW copy and
# BSS end before PA 0x048C6000. Single-page ro_page v2 reads inside it ran on the physical camera
# without harm in E0144, E0752, E0754, E0755, E1880, and E1895. Verified pages (VERIFIED_ORIL_PAGES)
# are ALLOWED for a SIGBUS-catching reader; unverified ORIL_RAM pages stay per-address GO
# (catching=True only), and the rest of DRAM stays FORBIDDEN.
ORIL_RAM = (0x035C6000, 0x048C6000 - 0x035C6000)

# Pages read on the physical camera without harm, with their evidence.
VERIFIED_PAGES = {
    0xF1000000: "GPES/Sugilite BAR page 0 (0xF1000000), read-only mmap OK (E0313)",
    0xF1001000: "GPES/Sugilite BAR page 1 (0xF1001000), read-only mmap OK (E0313)",
    0xF2800000: "CLKGEN clock control registers (0xF2800000), single-page ro_page v2 read OK (2026-11-29 receipt)",
    0xF2915000: "CXD90045 MISCREG/eFuse ID registers, single-page read OK (E0643)",
    0xF2927000: "ASV voltage-binning register (0xF2927000, E0643), single-page ro_page v2 read OK (2026-11-29 receipt)",
    0xF3000000: "IDT_RCRAW (0xF3000200..0xF300023F), single-page read OK (E0755)",
    0xF3002000: "AIF0 W2 / CamPig0_480 (0xF3002480), single-page read OK (E0755)",
    0xF3020000: "PQD (0xF3020280/0xF3020380/0xF3020480), single-page read OK (E0755)",
    0xF3030000: "cRAW2 (0xF3030000), single-page read OK (E0755)",
    0xF3031000: "cRAW2 / IDT 512-word RAM (0xF3031160..0xF30317EC), single-page read OK (E0755)",
    0xF3102000: "CamPig 1 (0xF3102200/0xF3102400), single-page read OK (E0755)",
    0xF3881000: "RC0_280 (0xF3881280), single-page read OK (E0755)",
    0xFE005000: "1 MiB SRAM / SMP mailbox page (0xFE005000), single-page ro_page v2 read OK (2026-11-29 receipt)",
}
VERIFIED_ORIL_PAGES = {
    0x035C6000: "av-cam ORIL header and runtime service table, single-page ro_page v2 read OK (E1880)",
    0x03A90000: "av-cam ORIL ScalarInfraAsyncMain receiver (0x63A90C38..0x63A90FFF), read OK (E0144)",
    0x03A91000: "av-cam ORIL ScalarInfraAsyncMain receiver tail (0x63A91000..0x63A91137), read OK (E0144)",
    0x03D94000: "av-cam ORIL scalar JPEG helpers (0x63D94894), read OK (E0144)",
    0x03E43000: "av-cam ORIL scalar JPEG queue static table (0x63E43400), read OK (E0144)",
    0x03F77000: "av-cam ORIL scalar JPEG strings (0x63F77958), read OK (E0144)",
    0x041F1000: "av-cam .bss (tbl_0x34 runtime copy and 0x637617FC/0x63761BF8 structs), single-page ro_page v2 read OK (E0752)",
    0x041F2000: "av-cam .bss (desc_0xAC runtime copy), single-page ro_page v2 read OK (E0752)",
    0x0434F000: "av-cam .bss (avlog Part A: ImagingMain head and noreboot byte), single-page ro_page v2 read OK (E1895)",
    0x04367000: "av-cam .bss (avlog Part A: side and ref counters), single-page ro_page v2 read OK (E1895)",
    0x04378000: "av-cam .bss (avlog_state, init struct, and budget counter), single-page ro_page v2 read OK (E0752, E1895)",
    0x043C3000: "av-cam .bss scalar JPEG object snapshot (0x643C3708), read OK (E0144)",
    0x043D1000: "av-cam .bss (RCRAW_EN), single-page ro_page v2 read OK (E0755)",
    0x04407000: "av-cam .bss (SET_RAW_EXTERNAL_OUTPUT start), single-page ro_page v2 read OK (E0755)",
    0x04408000: "av-cam .bss (SET_RAW_EXTERNAL_OUTPUT tail), single-page ro_page v2 read OK (E0755)",
    0x04427000: "av-cam .bss (EC_GAMMA_BUF), single-page ro_page v2 read OK (E0755)",
    0x0444C000: "av-cam .bss (avlog Part A: category table and control block), single-page ro_page v2 read OK (E1895)",
    0x044B0000: "av-cam .bss (avlog Part A: enable and level bytes), single-page ro_page v2 read OK (E1895)",
    0x04504000: "av-cam ORIL static table page, single-page ro_page v2 read OK (E1880)",
    0x045C1000: "av-cam ORIL avlog Part A optional slot, single-page ro_page v2 read OK (E1895)",
    0x045C5000: "av-cam ORIL avlog Part A slot, single-page ro_page v2 read OK (E1895)",
    0x045C6000: "av-cam ORIL avlog Part A slot, single-page ro_page v2 read OK (E0144, E1895)",
}
VERIFIED_WBIMEM_PAGES = {
    0x03443000: "wbimem sub-micro link RX/TX frame buffers (E0527), single-page ro_page v2 read OK (2026-11-29 receipt)",
    0x034FD000: "wbimem ulogio print buffer page 0 (E1895), single-page ro_page v2 read OK (2026-11-29 receipt)",
}
# Pages proven to reboot the camera.
PROVEN_FATAL = {
    0x000F8000: "AXI DECERR (FSR 0x008): uncaught SIGBUS -> core dump -> exception monitor -> WARMBOOT; "
                "caught by ro_page v2 on the camera without a reboot (E0647)",
}


@dataclass(frozen=True)
class BodyMemProfile:
    """Per-body /dev/mem verification and prohibition profile."""

    name: str
    oril_ram: tuple[int, int]
    verified_oril_pages: dict[int, str]
    verified_wbimem_pages: dict[int, str]
    forbidden_pages: dict[int, str]


_ILCE7C_203_VERIFIED_ORIL_PAGES = {
    0x035C6000: "ILCE-7C FW 2.03 av-cam ORIL header (PA 0x035C6000)",
    0x0447A000: "ILCE-7C FW 2.03 9x11 AE OPD pointer table (0x0447AAA4, EShutterSpeed v3)",
    0x0447C000: "ILCE-7C FW 2.03 9x11 AE OPD active slot index (0x0447CB38, EShutterSpeed v3)",
    0x04494000: "ILCE-7C FW 2.03 9x11 AE OPD buffer 0 (0x04494E04, EShutterSpeed v3)",
    0x04495000: "ILCE-7C FW 2.03 9x11 AE OPD buffer 1 (0x04495668, EShutterSpeed v3)",
    0x044B6000: "ILCE-7C FW 2.03 LiroSeq / EShutterSpeed Sites 1-5 (E2600001)",
    0x04651000: "ILCE-7C FW 2.03 IMG:Env Tnow/Tenv thermal page (0x04651a40/0x04651a3e, E2600054; CineHUD Phase 3)",
}
_ILCE7C_203_FORBIDDEN_PAGES = {
    0x0445C000: "Ydet 0x0445C27C has zero references in ILCE-7C FW 2.03 av-cam.bin; do not probe",
}
_CONSERVATIVE_ORIL_HEADER = {
    0x035C6000: "av-cam ORIL header page (body-specific pages not yet promoted)",
}

BODY_PROFILES: dict[str, BodyMemProfile] = {
    "ilce_6400_200": BodyMemProfile(
        name="ilce_6400_200",
        oril_ram=ORIL_RAM,
        verified_oril_pages=VERIFIED_ORIL_PAGES,
        verified_wbimem_pages=VERIFIED_WBIMEM_PAGES,
        forbidden_pages={},
    ),
    "ilce_7c_203": BodyMemProfile(
        name="ilce_7c_203",
        oril_ram=ORIL_RAM,
        verified_oril_pages=_ILCE7C_203_VERIFIED_ORIL_PAGES,
        verified_wbimem_pages={},
        forbidden_pages=_ILCE7C_203_FORBIDDEN_PAGES,
    ),
    "ilce_7m3_404": BodyMemProfile(
        name="ilce_7m3_404",
        oril_ram=ORIL_RAM,
        verified_oril_pages=_CONSERVATIVE_ORIL_HEADER,
        verified_wbimem_pages={},
        forbidden_pages={},
    ),
    "ilce_7rm4a_113": BodyMemProfile(
        name="ilce_7rm4a_113",
        oril_ram=ORIL_RAM,
        verified_oril_pages=_CONSERVATIVE_ORIL_HEADER,
        verified_wbimem_pages={},
        forbidden_pages={},
    ),
    "zve10_203": BodyMemProfile(
        name="zve10_203",
        oril_ram=ORIL_RAM,
        verified_oril_pages=_CONSERVATIVE_ORIL_HEADER,
        verified_wbimem_pages={},
        forbidden_pages={},
    ),
}


@dataclass(frozen=True)
class Verdict:
    level: str        # "ALLOWED", "GO", "FORBIDDEN"
    reason: str


def _inside(pa: int, size: int, region: tuple[int, int]) -> bool:
    return region[0] <= pa and pa + size <= region[0] + region[1]


def _overlaps(pa: int, size: int, region: tuple[int, int]) -> bool:
    return pa < region[0] + region[1] and region[0] < pa + size


def classify(
    pa: int,
    size: int = PAGE,
    method: str = "mmap",
    catching: bool = False,
    target: str = "ilce_6400_200",
) -> Verdict:
    """Classify one /dev/mem access of [pa, pa + size) made with `method` ("mmap" or "read").

    `catching` means the reader handles SIGBUS (ro_page v2), so a precise abort does not reboot.
    """
    if target not in BODY_PROFILES:
        raise ValueError(f"Unknown devmem_policy target {target!r}; expected one of {sorted(BODY_PROFILES)}")
    profile = BODY_PROFILES[target]
    if method != "mmap":
        return Verdict("FORBIDDEN", "read()/write() on /dev/mem fault in kernel mode via the linear map")
    if pa % PAGE or size != PAGE:
        return Verdict("FORBIDDEN", "only single, page-aligned 4 KiB mappings are considered (no bulk ranges)")
    if pa in profile.forbidden_pages:
        return Verdict("FORBIDDEN", profile.forbidden_pages[pa])
    if pa in PROVEN_FATAL:
        return Verdict("GO" if catching else "FORBIDDEN", PROVEN_FATAL[pa])
    if _overlaps(pa, size, RESERVED_FIRST_MIB):
        return Verdict("GO" if catching else "FORBIDDEN",
                       "reserved first MiB (memrsv=1M@0) is not plain DRAM: 0x000F8000 is an AXI decode "
                       "error (E0647); only a SIGBUS-catching reader, one address per go-ahead")
    if catching and _inside(pa, size, profile.oril_ram):
        if pa in profile.verified_oril_pages:
            return Verdict("ALLOWED", profile.verified_oril_pages[pa])
        return Verdict("GO", "av-cam ORIL image in DRAM (PA 0x035C6000..0x048C5FFF, E0521/E0765): single-page "
                             "ro_page v2 reads ran without harm (E0752, E0754, E0755, E1880, E1895); one address per go-ahead")
    if catching and _inside(pa, size, WBIMEM_RAM):
        if pa in profile.verified_wbimem_pages:
            return Verdict("ALLOWED", profile.verified_wbimem_pages[pa])
        return Verdict("GO", "reserved wbimem region in DRAM (PA 0x03085000..0x03584FFF, wbimem=0x500000@0x03085000, "
                             "E0527/E1895): single-page ro_page v2 reads only; one address per go-ahead")
    for bank in DRAM_BANKS:
        if _overlaps(pa, size, bank):
            return Verdict("FORBIDDEN", "DRAM (precautionary, not proven per page): /dev/mem would add a "
                                        "differently-attributed alias; a /dev/stream DRAM read (E0297) and a "
                                        "bulk /dev/mem scan (E0314) both rebooted the camera. Read through the "
                                        "owning process (ptrace / debugger mem, E0298) instead")
    if pa in VERIFIED_PAGES:
        return Verdict("ALLOWED", VERIFIED_PAGES[pa])
    if any(_inside(pa, size, r) for r in IOTABLE):
        return Verdict("GO", "inside the kernel's static device map, but registers may have read side "
                             "effects (FIFO pops, read-to-clear status): needs a per-address go-ahead")
    if _inside(pa, size, SRAM):
        return Verdict("GO", "kernel-mapped SRAM (0xFE005000 verified; other 1 MiB SRAM pages not yet read "
                             "from user space on the camera): needs a per-address go-ahead")
    if _inside(pa, size, SRAM_WINDOW):
        return Verdict("FORBIDDEN", "inside the 16 MiB SRAM window but beyond the 1 MiB SRAM: backing unknown")
    return Verdict("GO" if catching else "FORBIDDEN",
                   "not RAM and not in the kernel's device map: likely an undecoded hole (bus error); only a "
                   "SIGBUS-catching reader, one address per go-ahead")


def check_pages(
    pages: list[int],
    go: set[int] = frozenset(),
    catching: bool = False,
    target: str = "ilce_6400_200",
) -> list[tuple[int, Verdict, bool]]:
    """Return (page, verdict, permitted) for each page; GO pages are permitted only if listed in `go`."""
    out = []
    for pa in pages:
        v = classify(pa, catching=catching, target=target)
        out.append((pa, v, v.level == "ALLOWED" or (v.level == "GO" and pa in go)))
    return out


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:] or ["0x0", "0xF8000", "0xFE005000", "0xF2915000", "0xF2402000", "0x10000000"]:
        v = classify(int(arg, 0))
        print(f"0x{int(arg, 0):08X}  {v.level:9}  {v.reason}")
