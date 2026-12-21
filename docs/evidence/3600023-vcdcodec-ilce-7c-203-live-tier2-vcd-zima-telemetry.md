# E3600023 — Physical ILCE-7C FW 2.03 Live Tier 2 VCD/ZIMA Read-Only Telemetry

- **Date:** 2026-12-20
- **Area:** `vcdcodec`
- **Status:** `verified-physical`
- **Hardware:** Sony `ILCE-7C` (`CXD90045`, codename `ilc8g-astra`), FW `2.03` (`Linux 3.0.27_nl-rt106+ #1 SMP PREEMPT RT Sat Jan 31 03:18:22 JST 2026 armv7l`)
- **Host:** macOS arm64 (`SONYDeviceType04.kext` loaded; `diskutil unmountDisk` + `sudo` for `libusb` Senser entry `054C:0D29 -> 054C:0336`)
- **Local git-ignored receipts:**
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd_tier2_telemetry.txt` (`sha256:d9427cb40a112299f4f8e5311f7c7d74bbfd3153b885931b9d9b8950edc69543`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd_p1.txt` (`4,382` B, `sha256:766a4bf576a7f4fd8f2a24602e0daf4edbe13fef75a4cbc5b6385af6a75be098`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd_p2.txt` (`58,647` B, `sha256:77eed1269494450d43feec276c091a7004eb7dd2bdead8ce5a6c8acf6ce819df`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd_p3.txt` (`38,574` B, `sha256:a0a878ff3701b375bdeb9bbcae51baa1fcdf373548547cab4a5bccea11ae4a57`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd_p4.txt` (`124` B, `sha256:072480f2d8348b53249205497b2c48f6d871d2d60e89292f12589afd29a5778c`)
  - `artifacts/tests/ilce-7c-tier2-vcd/senser_ro_probe.txt` (`sha256:97e458abdce26387ffdcfcfb82132305ccb79529e83a3d7d07193d3e0570f928`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd_tier2_pass2_telemetry.txt` (`sha256:96d414a11c5da5da3209d62f4b2bbb16fb35a2dcce3a8fdd96328e1c6be15f29`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd2_p1.txt` (`3,599` B, `sha256:67cecc5ed4d482a1f316b383fdae08954de8c629cdfc6fd18609c6f41ba3c237`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd2_p2.txt` (`86` B, `sha256:9a43d3d9e6bd3728d6fea2e18bf25d16a85d6312140104b76ffffae1511383e3`)
  - `artifacts/tests/ilce-7c-tier2-vcd/vcd2_p3.txt` (`147` B, `sha256:4b37cb18fd7a19104db9cbcaa4b26628fb8799329a582d6f557330c84031ab87`)

## 1. Transport & Safety Boundaries Verified

1. **macOS Senser entry (`054C:0D29 -> 054C:0336`):** Unmounting `/dev/disk5` (`Untitled`) and `/dev/disk6` (`PMHOME`) and running `SenserSession(msc_pid=0x0D29)` as root (`sudo`) succeeded cleanly on macOS arm64, resolving the `E3600022` `USBError(13)` host claim block.
2. **Senser terminal & `readFile` boundaries:**
   - `SonySenserCamera.readFile('/etc/ld.so.preload')` returned `Senser file control error 128` (matching `E0811` on `ILCE-7M3`).
   - `setTerminalEnable(True)` returned without error, while `writeTerminal` on `ep=1` stalled (`GenericUsbException`), confirming the Senser UART shell is locked out on `ILCE-7C` FW `2.03`.
   - `libJiritsu` `j_read` / `j_write` / `j_delete` succeeded cleanly (`status=0x00000000`). Direct `j_read` on `/proc/*` returned `0` bytes because `libJiritsu` queries `stat().st_size` (`0` for procfs).
3. **Volatile RAM read-only collector & cleanup:**
   - A freestanding `212`-byte, zero-hook, zero-NEON, `--auto-on` SMOD v2 launcher (`VcdProbe.mod`, Unicorn-verified `execve("/bin/sh", ["/bin/sh", "/tmp_bt/vcd_probe.sh"], NULL)`) ran strictly read-only shell commands into `/tmp_bt/vcd_p1..p4.txt` (zero `/dev/mem`, zero `/dev/stream`, zero `nflasha23`, zero NAND/SD writes).
   - Monotonic `/proc/uptime` verified across both collection passes: Pass 1 **`4114.56 s -> 4115.49 s`** (`+0.93 s`, `VCD_PROBE_DONE`) and Pass 2 **`4817.42 s -> 4820.16 s`** (`+2.74 s`, `VCD_PROBE2_DONE`, zero reboot across the entire session).
   - All owned `/tmp_bt` temporary files (`vcd_probe.sh`, `mods/VcdProbe.mod`, `mods/VcdProbe2.mod`, `vcd_p1..p4.txt`, `vcd2_p1..p3.txt`) were deleted via `j_delete` after readback.

## 2. Live `/usr/codec/vcd_firmware.bin` & `/usr/sabin/sa_*.bin` Inventory & Cryptographic Parity vs `ILCE-6400 2.00`

Compared against canonical `ILCE-6400 2.00` (`firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/`), using Pass 1 `ls -la` plus Pass 2 `/bin/busybox md5sum` (all `49` live files) and `/bin/busybox sha256sum` (`vcd_firmware.bin` + all `4` `sa_jpeg_*.bin`):

- **Total live files:** `49` (`1` `/usr/codec/vcd_firmware.bin` + `48` `/usr/sabin/sa_*.bin`, all dated `Jan 30 2026`).
- **Byte-size parity:** **`49 / 49` exact byte-size match** (`0` size differences, `0` files unique to `ILCE-7C`).
- **Cryptographic parity (`45 / 49` exact MD5 match; `5 / 5` core SHA-256 match):**
  - `/usr/codec/vcd_firmware.bin`: **100% bit-for-bit identical** (`5,445,340` B, `sha256:18b06ba859d7849c702b3d77c9e86c9141f29b70c0989aa036758dc8f1c09cb2`, `md5:6578bd67fb1c55e1b2162f24933f6980`).
  - **All 4 `sa_jpeg_*` containers are 100% bit-for-bit identical (SHA-256 + MD5 match `4/4`):**
    - `sa_jpeg_dec_1core.bin` (`10,756` B): `sha256:23f89bfa8d73fb68b91389d84e37420db7dd8a090c29f685b075b7d572e5ba69`
    - `sa_jpeg_dec_1unit.bin` (`11,012` B): `sha256:30d11e6d57071b065b3c43ea3e203e20e5aeb24a10453dc21bb5ce2703a2b1a4`
    - `sa_jpeg_enc_1core.bin` (`13,956` B): `sha256:6dcb827103fb0718c1df2a25bc4bf720a79559b72b3c264761ad85908ce68304`
    - `sa_jpeg_enc_1unit.bin` (`22,532` B): `sha256:4ecb3dd8ff1b1b427e9bf6e6509344288f6ed5aadf14eb3cab9fbd4aeb41f30a`
  - **All 40 other imaging, vision, AAC-LC, crypto, and ZIMA startup SABINs** (`sa_zoom_nr.bin`, `sa_dfdet.bin`, `sa_motionshot.bin`, `sa_dtcf.bin`, `sa_staple.bin`, `sa_aed.bin`, `sa_aaclcenc.bin`, `sa_aaclcdec.bin`, `sa_apollo.bin`, `sa_smod.bin`, `sa_spica.bin`, `sa_zima_startup_*.bin`, etc.) are **100% bit-for-bit MD5 identical** to `ILCE-6400 2.00`.
- **4 same-size audio SABIN containers with distinct content on `ILCE-7C` FW `2.03` (MD5 differs vs `ILCE-6400 2.00`):**
  - `sa_bd_lpcmenc.bin` (`65,284` B): `ILCE-7C` `md5:7161fb8ac4d115b6a674bcbbc638dd64` vs `ILCE-6400` `md5:5a1c1854b42047b2f3eda8b09fcf1f6a`
  - `sa_integdec.bin` (`350,724` B): `ILCE-7C` `md5:a715606f1e2be9c80c9db627e10098ff` vs `ILCE-6400` `md5:1776be7f796fc775fe743d2cbebf6bf9`
  - `sa_integenc.bin` (`380,804` B): `ILCE-7C` `md5:b351e07b6a2582aa83c782d6e4e94cd1` vs `ILCE-6400` `md5:dc9f93234be54ec91996aeb378104460`
  - `sa_zma_lpcmdec.bin` (`153,860` B): `ILCE-7C` `md5:63ea9a608b6eb9ab2281f4c48abd3d43` vs `ILCE-6400` `md5:1d7ede70f702209f634f6d06ab918f6e`
- **10 `ILCE-6400` SABIN containers absent on `ILCE-7C` FW `2.03`:**
  - 5 ZMA AVC codec overlays: `sa_avce_performance_zma.bin`, `sa_avce_performance_plus_zma.bin`, `sa_avce_quality_zma.bin`, `sa_avcd_compatible_zma.bin`, `sa_avcd_performance_zma.bin`
  - 3 Dolby AC-3 / DD5.1 containers: `sa_ac3dec.bin`, `sa_ac3enc_ac3dec.bin`, `sa_dd51enc.bin`
  - 2 containers: `sa_aaclcenc_aaclcdec.bin`, `sa_replacer.bin`
- **Honest boundaries:** `/bin/busybox` on `ILCE-7C` FW `2.03` does not include the `head` applet (`head: applet not found`); `/bin/busybox grep ... | wc -l` confirmed `219` matching VCD/ZIMA/DMM symbols in `/proc/kallsyms`, and `/bin/busybox wc -l /proc/udm/dmm_units` returned `0` lines in the idle menu state.

## 3. Live Coprocessor Visibility, Interrupts, DMM & OSAL Telemetry

- **`/proc/iomem`:** Maps `00000000-3fffffff` (`1 GiB` System RAM), `80000000-8fffffff` (`256 MiB` System RAM), `c0000000-e7ffffff` (`PCIe0`), `e8000000-efffffff` (`PCIe1` / `mmc-pci`), `f0200000-f02fffff` (`dwc3.0`), and `f2000000`/`f2003000` (`uart0`/`uart3`). Neither MIPS32 VCD internal MMIO (`0xBF07xxxx`/`0xBE00xxxx`) nor ZIMA PE internal registers appear in Linux ARM `/proc/iomem`, confirming coprocessor MMIO isolation from the ARM Linux kernel.
- **`/proc/interrupts`:** Records `liro-*` RTOS/LIRO bridges (`liro-35`..), `dmpgles2` (IRQ 76), `dm330_0..3`/`dm330_abort` (IRQs 115–119), `ldec` (IRQ 171), `xdmac0..7` (IRQs 189–196), `emmc0` (IRQ 227), `dwc3` (IRQ 229), `mmc-pci` (IRQ 240), and `Err: 0`. No standalone Linux ARM VCD/ZIMA/IMOLA IRQ lines exist; coprocessor IRQs terminate on the RTOS/LIRO domain.
- **`/proc/udm/dmm_info` & `/proc/udm/dmm_extents`:** `dmm is active`, `dmm ver: Jan 31 2026(03:23:36)`, `config ver: for ilc8g-astra 2020/11/11 10:32:26`, with **`325` live physical DMM extents** spanning `0x0a916000..0x3fffffff`, `0x80000000..0xbfffffff`, and `0xfe000000..0xfe8999a0`, plus live `ma_memspace_info` heaps (`mpMemoryHeap`, `mpMemoryHeap2`, `mpTextHeap`, `gl_common`, etc.).
- **`/proc/osal/uipc`:** `OSAL Version 4.2` (`Compiled at Jan 31 2026 03:18:45`, `proxy threads=4`, `msgqs=870`, `sems=209`, `msgs=24`, `cbs=1176`, `misc=384`).
- **Shard maturity impact:** Unchanged (`80.03%` raw / `91.12%` curated active); this record grounds physical `ILCE-7C` FW `2.03` VCD/SABIN inventory parity and ARM↔coprocessor isolation without inflating any offline `SPEC_READY` or `DECOMPILED` grade.
