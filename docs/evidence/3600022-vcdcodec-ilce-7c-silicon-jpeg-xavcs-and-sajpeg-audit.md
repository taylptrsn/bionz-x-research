# E3600022: Physical `ILCE-7C` CXD90045 Silicon JPEG & XAVC S Ground Truth and `sa_jpeg_*` `pe_cfg[14]` Audit

- **Date:** 2026-12-20
- **Area:** `vcdcodec` (`#vcdcodec` ZIMA SA5 JPEG + IMOLA H.264/AVC verification against physical `ILCE-7C` `CXD90045` silicon output)
- **Status:** Verified physical (Tier 1 SD card bitstreams, zero flash writes, zero `/dev/mem`); `4` `sa_jpeg_*` containers honestly retained at `DECOMPILED`
- **Inputs & Receipts (git-ignored, LF-only):**
  - `artifacts/tests/ilce-7c-tier1-vcd/tier1_silicon_receipt.json` (`22,258` B, `sha256:731416e9891a1828385cf2d16736579b672899499f35ab77c966accddd087d0b`)
  - `artifacts/tests/ilce-7c-tier1-vcd/sa_jpeg_silicon_crosscheck.json` (`20,817` B, `sha256:c104e7cfded6474a53431a50f4b67af4c26d2ff72299a65d18881c0a23f548da`)
  - Canonical SABIN directory: `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/`

## 1. Tier 1 Physical `ILCE-7C` Silicon JPEG Ground Truth

Captured read-only from mounted SD card (`/Volumes/Untitled/DCIM/100MSDCF/`):

- **`DSC04103.JPG` (`16,220,160` B) & `DSC04102.JPG` (`19,169,280` B):**
  - `SOF0`: `6000×4000`, 8-bit, YUV 4:2:2 (`comps = [(1, 2×1, tq=0), (2, 1×1, tq=1), (3, 1×1, tq=1)]`).
  - `DQT`: `2` tables (`8`-bit luma `id=0` & chroma `id=1`, Extra-Fine quantizers `1..2`).
  - `DHT`: `4` standard Huffman tables (`DC0`/`DC1` `12` symbols, `AC0`/`AC1` `162` symbols).
  - `DRI`: absent (`0` restart markers).
  - `SOS`/`ECS`: `FF 00` byte stuffing (`71,277` / `81,716`), valid `EOI` (`FF D9`).
  - First 4 MCUs of `DSC04103.JPG` decode cleanly under standard **ITU-T T.81 baseline 4:2:2 Huffman** (`Y DC = 1016`, `Cb = 0`, `Cr = 0`, `AC = 0`, `96` bits consumed).

## 2. Offline `sa_jpeg_*` `pe_cfg[14]` VLE/VLD Coprocessor Audit

Cross-checking the 4 `sa_jpeg_*` containers under Wave 6 (`tools/research/zima_dsp_isa.py`, `wave4=True, wave5=True, wave6=True`):

| Container | PE Segment | Bundles | `pe_cfg[14]` Write Bundles | Stream `imm_a` Values | Non-`[O]` Bundles |
| :--- | :--- | ---: | :--- | :--- | ---: |
| `sa_jpeg_dec_1core.bin` | `seg[1]` | `71` | `[3, 27]` | `0x10`, `0x12`, `0x20` | `1` (`M1:set_ptr0(R10) [I]`) |
| `sa_jpeg_dec_1unit.bin` | `seg[1]` | `71` | `[3, 27]` | `0x0`, `0x10`, `0x12`, `0x20`, `0xa` | `1` (`M1:set_ptr0(R10) [I]`) |
| `sa_jpeg_enc_1core.bin` | `seg[1]` | `122` | `[2, 21, 77, 112]` | `0x10`, `0x12`, `0x8` | `20` (`22` `[I]` ops) |
| `sa_jpeg_enc_1unit.bin` | `seg[2]`, `seg[3]` | `122`, `87` | `[2, 21, 77, 112]`, `[61]` | `0x10`, `0x12`, `0x8` | `20`, `5` |

All 4 containers retain `U=0` under Wave 6 disassembly, **but** they enter the dedicated hardware JPEG VLE/VLD coprocessor mode (`pe_cfg[14] = 0x10 / 0x20`) whose silicon register interface is not yet proven via unmodified live execution. They are therefore honestly retained at `DECOMPILED`.

## 3. Tier 1 Physical `ILCE-7C` Silicon XAVC S H.264 Ground Truth

Parsed directly from MP4 `avcC` boxes on `/Volumes/Untitled/PRIVATE/M4ROOT/CLIP/`:

- **`C0001.MP4` / `C0002.MP4` (`1080p59.94`):** High Profile (`100`) L4.2, `120×68` MBs (`1920×1080`, `crop bottom=4`), `CABAC=1`, `aspect_ratio_idc=1`, `video_format=5`, `full_range=0`, `primaries=1`, `transfer=11`, `matrix=1`, `num_units_in_tick=2002 / time_scale=240000`, `nal_hrd` + `vcl_hrd`: `bit_rate_scale=6, bit_rate_value_minus1=14647` (`60.0 Mbps` max VBR, `cbr_flag=0`), `cpb_size_scale=4, cpb_size_value_minus1=249999` (`64.0 Mbit` CPB), `init_cpb_delay_len=24, cpb_delay_len=16, dpb_output_delay_len=6, time_offset_len=24`.
- **`C0003.MP4` (`1080p59.94`):** Identical except `full_range=1, primaries=2, transfer=2, matrix=2`.
- **`C0004.MP4` (`1080p50`):** High Profile (`100`) L5.1, `num_units_in_tick=2400 / time_scale=240000`, `bit_rate_scale=7, bit_rate_value_minus1=12206` (`100.0 Mbps` max VBR), `cpb_size_scale=5, cpb_size_value_minus1=203124`.

## 4. Tier 2 Live `serviceshell` Probe Outcome (macOS MSC Binding Limit)

- The `ILCE-7C` (`054C:0D29`, Mass Storage) opened read-only via macOS IOKit MSC without unmounting, while `pmca` `serviceshell` requires `libusb` (`GenericUsbDriver`) to switch into Senser mode.
- Both before and after cleanly unmounting `/dev/disk5` (`/Volumes/Untitled`) and `/dev/disk6` (`/Volumes/PMHOME`), `usb.util.claim_interface(dev, 0)` returned `USBError(13, 'Access denied (insufficient permissions)')` because macOS `IOUSBMassStorageDriver` retains exclusive USB ownership without a codeless kext.
- Both volumes were immediately remounted cleanly; zero driver/kext changes, zero flash writes, and zero camera state changes occurred.
