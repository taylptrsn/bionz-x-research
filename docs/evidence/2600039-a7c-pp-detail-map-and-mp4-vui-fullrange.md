# E2600039 — `PP_Detail` Live Physical Map (`0x044b6316..0x044b631c`) & Stdlib MP4 SPS VUI Full-Range Tooling

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies) + host-side `tools/research/`
- **Status:** `verified-physical` (`PP_Detail` read-only live `phys-peek` + real `C0029`/`C0035`/`C0010` MP4 SPS VUI parsing/patching)

## 1. Part A — `PP_Detail` `LiroSeq` Static State Mapped & Live-Confirmed

Traced the `LiroSeq` Picture Profile state getter called by the `PP_Detail` `ParamCheckErr` function (`0x63c377a4` → `bl #0x63c3563c`):

- `0x63c3563c`: `ldr r0, [pc, #4]; add r0, pc; bx lr` → returns **`VA 0x644b6150` (`PA 0x044b6150`)** (`+0x300` before `IsoMinSS.mod`'s `A7C203_LIRO_MODE_PA = 0x044b6450`).
- Read-only live `phys-peek 0x044b6310 16 --go-ahead` on physical `ILCE-7C` FW 2.03 returned:
  `01 00 00 00 08 00 00 00 00 02 07 00 00 00 00 00`

| Field | `r5` Offset | PA | Live Stock Byte | Meaning |
| :--- | :--- | :--- | :---: | :--- |
| `PP_DetailMode` | `+0x1c6` | `0x044b6316` | `0x00` | `Auto` (`u8`) |
| `PP_DetailLevel` | `+0x1c7` | `0x044b6317` | `0x00` | `0` (`i8`) |
| `PP_DetailVHBalance` | `+0x1c8` | `0x044b6318` | `0x00` | `0` (`i8`) |
| `PP_DetailBWBalance` | `+0x1c9` | `0x044b6319` | `0x02` | `Type 3` default (`u8`) |
| `PP_DetailLimit` | `+0x1ca` | `0x044b631a` | `0x07` | `7` default (`u8`) |
| `PP_DetailCrispening` | `+0x1cb` | `0x044b631b` | `0x00` | `0` default (`u8`) |
| `PP_DetailHighlightDetailSet` | `+0x1cc` | `0x044b631c` | `0x00` | `0` default (`i8`) |

## 2. Part B — Stdlib-Only MP4 SPS VUI Full-Range Inspection & Copy Patcher

- **`tools/research/mp4_verify.py`:** extended `parse_h264_sps()` to parse `qpprime_y_zero_transform_bypass_flag`, scaling matrices, POC, dimensions, crop, and VUI (`video_format`, `video_full_range_flag`, `colour_primaries`, `transfer_characteristics`, `matrix_coefficients`), and added `--check-vui` CLI output.
- **`tools/research/mp4_vui_patch.py`:** stdlib-only non-re-encoding copy patcher that toggles `avcC` SPS `video_full_range_flag` (`0 <-> 1`) only when `video_signal_type_present_flag == 1` and the patched NAL preserves exact byte length (refuses in-place source overwrite and unsafe length changes).
- **Honest scope (`E2600036`):** Stock `ILCE-7C` already emits `0–255` luma codes in PP Off (`C0029.MP4`) and 4K25p (`C0010.MP4`); this tooling fixes NLE range-interpretation metadata only, not sensor bit depth.

## 3. Verification

- `./venv/bin/python -m unittest tests/test_mp4_vui_patch.py -v` → **2/2 PASS** (`0.051 s`, synthetic `0->1->0` roundtrip + real `C0029.MP4` copy patch keeping identical byte size and leaving original untouched).
- `mp4_verify --check-vui` on real `ILCE-7C` FW 2.03 clips:
  - `C0029.MP4`: `1920x1080 | High L4.2 8-bit 4:2:0 | vui full_range=0 p/t/m=1/11/1`
  - `C0035.MP4`: `1920x1080 | High L4.2 8-bit 4:2:0 | vui full_range=1 p/t/m=2/2/2`
  - `C0010.MP4`: `3840x2160 | High L5.1 8-bit 4:2:0 | vui full_range=0 p/t/m=1/11/1`
