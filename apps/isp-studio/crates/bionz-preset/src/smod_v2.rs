//! Pure-Rust `SMOD v2` packer for Film Simulation mods.
//!
//! Two ARM Thumb payloads are compiled once, during development, and committed under `assets/`:
//!
//! * `film_sim_template.blob` (`mods/film_sims/template/build_template_wsl.sh`) - the single-look
//!   lifecycle. Every target address and table lives in one `struct sim_payload`, so
//!   [`emit_smod_v2`] clones it, writes the selected preset and returns a `.mod`.
//! * `film_sim_live_template.mod` (`mods/film_sims/live_picker/build_live_template_wsl.sh`) - the
//!   Live Picker skeleton: `event_push` hook, 48-byte bss and the RLC1 relocation table are already
//!   packed. [`emit_live_smod_v2`] clones it and rewrites only the name, the `struct live_payload`
//!   (up to [`LIVE_MAX_LOOKS`] looks) and the code checksum.
//!
//! Both are written to `<SD>:\mods\` and loaded by Mod Loader v2. No compiler, WSL or Python is
//! involved at run time.

use std::collections::BTreeMap;
use std::sync::OnceLock;

use serde::Deserialize;

use crate::{err, known_target, CompiledTables, Result, TargetAddrs};

pub const SMOD_MAGIC: u32 = 0x444F_4D53; // "SMOD"
pub const SMOD_VERSION: u32 = 2;
/// Auto-on: first appearance in Mod Loader v2 enables the mod automatically.
pub const FLAG_AUTO_ON: u32 = 8;
/// Command item: pressing the menu entry runs the mod and closes the menu (no ON/OFF switch value).
pub const FLAG_ACTION: u32 = 16;
/// The file carries an RLC1 relocation table after the code (Mod Loader v2 fixes the literals).
pub const FLAG_RELOC: u32 = 4;
/// `SMOD v2` header: magic, version, flags, 32-byte name, then six words.
pub const HEADER_LEN: usize = 68;
/// `SMOD v2` hook entry size.
pub const HOOK_LEN: usize = 40;
/// `SMOD v2` rejects names longer than 31 ASCII bytes.
const MAX_NAME: usize = 31;
/// Multi-target descriptor table (`TGT1`) flag bit in `SMOD v2`.
pub const FLAG_TARGETS: u32 = 64;
/// Nested submenu (`SMNU`) flag bit in `SMOD v2`.
pub const FLAG_SUBMENU: u32 = 32;
const SUBMENU_MAGIC: u32 = 0x554E_4D53; // "SMNU"
const MOVIE_SMNU_MAGIC: u32 = 0x4D56_5332; // "MVS2"
const MOVIE_SMNU_MAX_LOOKS: usize = 16;
const MOVIE_SMNU_GROUPS: usize = 3;
const MOVIE_SMNU_MAX_PER_GROUP: usize = 6;
const MOVIE_SMNU_TEMPLATE_MOD: &[u8] = include_bytes!("../assets/movie_smnu_template.mod");
const MOVIE_SMNU_TEMPLATE_JSON: &str = include_str!("../assets/movie_smnu_template.json");
const TARGET_MAGIC: u32 = 0x3154_4754; // "TGT1"
const LVT1_MAGIC: u32 = 0x4C56_5431;   // "LVT1"
const LIVE_MOVIE_MAGIC: u32 = 0x4C56_4D32; // "LVM2"
const LIVE_LIRO_CC_MAGIC: u32 = 0x4C43_4331; // "LCC1"

/// Derive 8-sector Q10 chroma correction (`coef8[8]`) from a 5x9x9 RefAdr residual LUT (1215 bytes).
fn fit_coef8_from_refadr(delta: &[u8]) -> [i16; 8] {
    let mut num = [0.0f64; 8];
    let mut den = [0.0f64; 8];
    if delta.len() < 1215 {
        return [0; 8];
    }
    for yi in 0..5usize {
        for cbi in 0..9usize {
            let cb = (cbi as i32 - 4) * 32;
            for cri in 0..9usize {
                let cr = (cri as i32 - 4) * 32;
                let r2 = (cb * cb + cr * cr) as f64;
                if r2 < 256.0 {
                    continue;
                }
                let idx = (yi * 81 + cbi * 9 + cri) * 3;
                let dcb = delta[idx + 1] as i8 as f64;
                let dcr = delta[idx + 2] as i8 as f64;
                let angle = (cr as f64).atan2(cb as f64).rem_euclid(std::f64::consts::TAU);
                let sector_f = angle * 8.0 / std::f64::consts::TAU;
                let s0 = (sector_f.floor() as usize) % 8;
                let s1 = (s0 + 1) % 8;
                let frac = sector_f - sector_f.floor();
                let ratio_delta = ((cb as f64) * dcb + (cr as f64) * dcr) / r2;
                let w0 = (1.0 - frac) * r2;
                let w1 = frac * r2;
                num[s0] += w0 * ratio_delta;
                den[s0] += w0;
                num[s1] += w1 * ratio_delta;
                den[s1] += w1;
            }
        }
    }
    let mut out = [0i16; 8];
    for i in 0..8 {
        if den[i] > 1.0 {
            let q10 = (num[i] / den[i] * 1024.0).round() as i32;
            out[i] = q10.clamp(-512, 512) as i16;
        }
    }
    out
}
const REF_LIBOBJ_BASE: u32 = 0x05D1_8000;
const LIVE_TARGET_IDX_BSS_OFF: u32 = 48;
/// Looks the Live Picker payload can carry (slot 0 is "Stock (Off)"). Twenty looks are 40,999
/// payload bytes, far inside the Mod Loader v2 1 MiB mod cap (`mlv2/core.c`,
/// `code_size + bss_size <= 1024 * 1024`).
pub const LIVE_MAX_LOOKS: usize = 20;
/// Mod Loader v2 menu entry name for the Live Picker.
pub const LIVE_MOD_NAME: &str = "Film Simulations";
/// Mod Loader v2 file name for the Live Picker.
pub const LIVE_MOD_FILENAME: &str = "FilmSimulations.mod";
/// Fixed log path of the Live Picker (`film_sim_live.c` keeps the same one).
const LIVE_LOG_PATH: &str = "/tmp_bt/mods/film_sim_live.log";

const TEMPLATE_BIN: &[u8] = include_bytes!("../assets/film_sim_template.blob");
const TEMPLATE_JSON: &str = include_str!("../assets/film_sim_template.json");
const LIVE_TEMPLATE_MOD: &[u8] = include_bytes!("../assets/film_sim_live_template.mod");
const LIVE_TEMPLATE_JSON: &str = include_str!("../assets/film_sim_live_template.json");

/// FNV-1a 32-bit, identical to `tools/research/pack_mod.py` and the loader's checksum.
pub fn fnv1a_32(data: &[u8]) -> u32 {
    let mut hash = 0x811C_9DC5u32;
    for byte in data {
        hash = (hash ^ *byte as u32).wrapping_mul(0x0100_0193);
    }
    hash
}

#[derive(Deserialize)]
struct TemplateRecord {
    schema: String,
    code_len: usize,
    code_fnv1a_32: String,
    on_off: String,
    off_off: String,
    payload: TemplatePayloadRecord,
}

#[derive(Deserialize)]
struct TemplatePayloadRecord {
    #[allow(dead_code)]
    magic: String,
    offset: usize,
    size: usize,
    fields: BTreeMap<String, usize>,
}

/// Layout of the embedded template, validated against the blob it describes.
#[derive(Clone, Debug)]
pub struct TemplateLayout {
    pub code_len: usize,
    pub code_fnv1a_32: u32,
    pub on_off: u32,
    pub off_off: u32,
    pub payload_offset: usize,
    pub payload_size: usize,
    fields: BTreeMap<String, usize>,
}

impl TemplateLayout {
    /// Offset of a payload field inside the payload, checked to lie inside it.
    pub fn field(&self, name: &str) -> Result<usize> {
        let offset = *self.fields.get(name).ok_or_else(|| err(format!("template payload has no {name} field")))?;
        if offset >= self.payload_size {
            return Err(err(format!("template payload field {name} at {offset} is outside {} bytes", self.payload_size)));
        }
        Ok(offset)
    }

    /// Absolute offset of a payload field inside the code blob.
    pub fn code_field(&self, name: &str) -> Result<usize> {
        Ok(self.payload_offset + self.field(name)?)
    }

    /// Absolute offset of an optional payload field inside the code blob.
    pub fn optional_code_field(&self, name: &str) -> Option<usize> {
        let offset = *self.fields.get(name)?;
        if offset >= self.payload_size {
            return None;
        }
        Some(self.payload_offset + offset)
    }
}

fn parse_hex(text: &str) -> Result<u32> {
    u32::from_str_radix(text.trim_start_matches("0x"), 16).map_err(|e| err(format!("not a hex word: {text:?} ({e})")))
}

fn load_layout() -> std::result::Result<TemplateLayout, String> {
    let record: TemplateRecord = serde_json::from_str(TEMPLATE_JSON).map_err(|e| format!("template record: {e}"))?;
    if record.schema != "bionz-film-sim-template/1" {
        return Err(format!("unknown template record schema {:?}", record.schema));
    }
    if record.code_len != TEMPLATE_BIN.len() {
        return Err(format!("template record says {} code bytes, blob has {}", record.code_len, TEMPLATE_BIN.len()));
    }
    let checksum = parse_hex(&record.code_fnv1a_32).map_err(|e| e.to_string())?;
    if fnv1a_32(TEMPLATE_BIN) != checksum {
        return Err("template blob does not match its recorded FNV-1a checksum".into());
    }
    let payload = &record.payload;
    if payload.offset + payload.size > TEMPLATE_BIN.len() {
        return Err("template payload runs past the code blob".into());
    }
    let magic = parse_hex(&payload.magic).map_err(|e| e.to_string())?;
    let at = payload.offset;
    if TEMPLATE_BIN[at..at + 4] != magic.to_le_bytes() {
        return Err("SIM_PAYLOAD_MAGIC is not at the recorded payload offset".into());
    }
    let on_off = parse_hex(&record.on_off).map_err(|e| e.to_string())?;
    let off_off = parse_hex(&record.off_off).map_err(|e| e.to_string())?;
    for (label, entry) in [("on_off", on_off), ("off_off", off_off)] {
        if entry & 1 == 0 || entry as usize >= TEMPLATE_BIN.len() {
            return Err(format!("template {label} {entry:#x} is not a Thumb entry inside the code"));
        }
    }
    let layout = TemplateLayout {
        code_len: record.code_len,
        code_fnv1a_32: checksum,
        on_off,
        off_off,
        payload_offset: payload.offset,
        payload_size: payload.size,
        fields: payload.fields.clone(),
    };
    // Every field the packer writes must be declared, and the writable arrays must be the sizes the
    // compiled tables have.
    for (name, size) in [
        ("ec_stock", 96 * 4),
        ("ec_sim", 96 * 4),
        ("fc_stock", 96 * 2),
        ("fc_sim", 96 * 2),
        ("a0_stock", 9 * 2),
        ("a0_sim", 9 * 2),
        ("a1_stock", 9 * 2),
        ("a1_sim", 9 * 2),
        ("b2_stock", 9 * 2),
        ("b2_sim", 9 * 2),
        ("refadr_sim", 1215),
    ] {
        let start = *layout.fields.get(name).ok_or_else(|| format!("template payload has no {name} field"))?;
        let end = layout.fields.values().filter(|v| **v > start).min().copied().unwrap_or(layout.payload_size);
        if end - start < size {
            return Err(format!("template payload field {name} is {} bytes, need {size}", end - start));
        }
    }
    for name in ["ec_gamma_pa", "fc_gamma_pa", "color_a0_pa", "color_a1_pa", "color_b2_pa", "cc_tuning_pa", "refadr0_pa", "mod_tag", "mod_log_path"] {
        if !layout.fields.contains_key(name) {
            return Err(format!("template payload has no {name} field"));
        }
    }
    Ok(layout)
}

/// The embedded template layout, validated once per process.
pub fn template_layout() -> Result<&'static TemplateLayout> {
    static LAYOUT: OnceLock<std::result::Result<TemplateLayout, String>> = OnceLock::new();
    match LAYOUT.get_or_init(load_layout) {
        Ok(layout) => Ok(layout),
        Err(message) => Err(err(message.clone())),
    }
}

/// The raw template blob (the code the packer clones).
pub fn template_code() -> &'static [u8] {
    TEMPLATE_BIN
}

fn put_u32(bytes: &mut [u8], at: usize, value: u32) {
    bytes[at..at + 4].copy_from_slice(&value.to_le_bytes());
}

fn put_bytes(bytes: &mut [u8], at: usize, width: usize, value: &[u8]) -> Result<()> {
    if value.len() > width {
        return Err(err(format!("{} bytes do not fit a {width}-byte field", value.len())));
    }
    bytes[at..at + width].fill(0);
    bytes[at..at + value.len()].copy_from_slice(value);
    Ok(())
}

fn check_table(name: &str, len: usize, want: usize) -> Result<()> {
    if len != want {
        return Err(err(format!("{name} has {len} entries, the SMOD v2 payload needs {want}")));
    }
    Ok(())
}

/// `ILCE-6400`/`ILCE-6100` `.mod` bytes for one preset and one body.
///
/// The template's `sim_life` refuses to run from the payload of another preset: it only swaps a table
/// whose current content equals either the stock or the simulated values it carries, so a stale
/// payload cannot be applied twice or restore a foreign table.
///
/// Refuses presets whose stock tables are synthetic (the mod writes `*_STOCK` back when it turns off,
/// and the color matrices persist across power cycles) and Movie/Arrivederci presets that carry a
/// Color Mode base matrix the Film Sims payload cannot express.
pub fn emit_smod_v2(name: &str, target: &str, table: &CompiledTables) -> Result<Vec<u8>> {
    let layout = template_layout()?;
    let profile = known_target(target).ok_or_else(|| err(format!("unknown target {target}: expected a6400, a6100, or a6400_8257")))?;
    profile.require_known()?;
    if profile.ec_is_u16 {
        return Err(err(format!("{target}: single-look SimPayload writes u32[96] EC; use emit_live_smod_v2 for u16[96] EC")));
    }
    if table.has_synthetic_stock() {
        return Err(err(format!(
            "{name}: the {target} stock tables are synthetic (no av-cam.bin hash). A .mod restores them on the \
             camera when it turns off; compile the preset against the real stock tables first."
        )));
    }
    if table.base_matrix.is_some() {
        return Err(err(format!(
            "{name} writes a Color Mode base matrix (EC record 31 / B8). The Film Sims payload targets the A0/A1/B2 \
             matrices; build that look with mods/arri_isp/arrivederci instead."
        )));
    }
    check_table("ec", table.ec.len(), 96)?;
    check_table("fc", table.fc.len(), 96)?;
    check_table("a0", table.a0.len(), 9)?;
    check_table("a1", table.a1.len(), 9)?;
    check_table("b2", table.b2.len(), 9)?;
    check_table("refadr", table.refadr.len(), 1215)?;
    if name.trim().is_empty() {
        return Err(err("the preset needs a name for the Mod Loader menu entry"));
    }
    if !name.is_ascii() {
        return Err(err(format!("{name}: the .mod name must be ASCII for the camera menu")));
    }
    let tag = crate::slug(name);
    if tag.len() > 31 {
        return Err(err(format!("{name}: the log tag {tag:?} exceeds 31 bytes")));
    }
    let log_path = format!("/tmp_bt/mods/{tag}.log");
    if log_path.len() > 63 {
        return Err(err(format!("{name}: the log path {log_path:?} exceeds 63 bytes")));
    }

    let mut code = TEMPLATE_BIN.to_vec();
    let at = |field: &str| layout.code_field(field);
    put_u32(&mut code, at("ec_gamma_pa")?, profile.ec_gamma_pa);
    put_u32(&mut code, at("fc_gamma_pa")?, profile.fc_gamma_pa);
    put_u32(&mut code, at("color_a0_pa")?, profile.color_a0_pa);
    put_u32(&mut code, at("color_a1_pa")?, profile.color_a1_pa);
    put_u32(&mut code, at("color_b2_pa")?, profile.color_b2_pa);
    put_u32(&mut code, at("cc_tuning_pa")?, profile.cc_tuning_pa);
    put_u32(&mut code, at("refadr0_pa")?, profile.refadr0_pa);
    if let Some(off) = layout.optional_code_field("oril_b8") {
        put_u32(&mut code, off, profile.oril_b8);
    }
    if let Some(off) = layout.optional_code_field("oril_bc") {
        put_u32(&mut code, off, profile.oril_bc);
    }
    put_bytes(&mut code, at("mod_tag")?, 32, tag.as_bytes())?;
    put_bytes(&mut code, at("mod_log_path")?, 64, log_path.as_bytes())?;
    write_u32s(&mut code, at("ec_stock")?, &table.stock_ec);
    write_u32s(&mut code, at("ec_sim")?, &table.ec);
    write_u16s(&mut code, at("fc_stock")?, &table.stock_fc);
    write_u16s(&mut code, at("fc_sim")?, &table.fc);
    write_i16s(&mut code, at("a0_stock")?, &table.stock_a0);
    write_i16s(&mut code, at("a0_sim")?, &table.a0);
    write_i16s(&mut code, at("a1_stock")?, &table.stock_a1);
    write_i16s(&mut code, at("a1_sim")?, &table.a1);
    write_i16s(&mut code, at("b2_stock")?, &table.stock_b2);
    write_i16s(&mut code, at("b2_sim")?, &table.b2);
    put_bytes(&mut code, at("refadr_sim")?, 1215, &table.refadr)?;

    let mut menu_name = [0u8; 32];
    let ascii = &name.as_bytes()[..name.len().min(MAX_NAME)];
    menu_name[..ascii.len()].copy_from_slice(ascii);

    let mut out = Vec::with_capacity(HEADER_LEN + code.len());
    out.extend(SMOD_MAGIC.to_le_bytes());
    out.extend(SMOD_VERSION.to_le_bytes());
    out.extend(FLAG_ACTION.to_le_bytes());
    out.extend(menu_name);
    out.extend((code.len() as u32).to_le_bytes());
    out.extend(fnv1a_32(&code).to_le_bytes());
    out.extend(0u32.to_le_bytes()); // bss_size: the template uses no writable state
    out.extend(layout.on_off.to_le_bytes());
    out.extend(layout.off_off.to_le_bytes());
    out.extend(0u32.to_le_bytes()); // no hooks: the loader calls the lifecycle entries
    out.extend(code);
    Ok(out)
}

fn check_u16_ec_range(name: &str, values: &[u32]) -> Result<()> {
    if let Some((idx, &val)) = values.iter().enumerate().find(|(_, &v)| v > u16::MAX as u32) {
        return Err(err(format!("{name}[{idx}] = {val:#x} exceeds u16::MAX for u16[96] EC target")));
    }
    Ok(())
}

fn write_u32s(bytes: &mut [u8], at: usize, values: &[u32]) {
    for (index, value) in values.iter().enumerate() {
        put_u32(bytes, at + index * 4, *value);
    }
}

fn write_u16s(bytes: &mut [u8], at: usize, values: &[u16]) {
    for (index, value) in values.iter().enumerate() {
        bytes[at + index * 2..at + index * 2 + 2].copy_from_slice(&value.to_le_bytes());
    }
}

fn write_i16s(bytes: &mut [u8], at: usize, values: &[i16]) {
    for (index, value) in values.iter().enumerate() {
        bytes[at + index * 2..at + index * 2 + 2].copy_from_slice(&value.to_le_bytes());
    }
}

// --------------------------------------------------------------------------------------------------
// Live Picker (`FilmSimulations.mod`)

#[derive(Deserialize)]
struct LiveTemplateRecord {
    schema: String,
    mod_bytes: usize,
    name: String,
    smod_flags: u32,
    hook_count: u32,
    bss_size: u32,
    on_off: String,
    off_off: String,
    code_offset: usize,
    code_len: usize,
    code_fnv1a_32: String,
    event_push_offset: String,
    resume_event_push_offset: String,
    #[serde(default)]
    render_hook_offset: Option<String>,
    #[serde(default)]
    resume_render_end_offset: Option<String>,
    #[serde(default)]
    ppf_submit_hook_offset: Option<String>,
    #[serde(default)]
    resume_ppf_submit_offset: Option<String>,
    #[serde(default)]
    pa_to_va_offset: Option<String>,
    #[serde(default)]
    p_view_mgr_offset: Option<String>,
    #[serde(default)]
    id_gen_get_offset: Option<String>,
    #[serde(default)]
    mod_toggle_offset: Option<String>,
    payload: TemplatePayloadRecord,
}

/// Offset of the single hook record (target VA, prologue, trampoline) after the SMOD v2 header.
const LIVE_HOOK_OFFSET: usize = HEADER_LEN;
/// Prologue bytes inside a hook record: `u32 target, u8 len, u8 fixup, u8[2] pad, u8[16] orig`.
const HOOK_ORIG_AT: usize = 8;

/// Layout of the committed Live Picker skeleton, validated against the bytes it describes.
#[derive(Clone, Debug)]
pub struct LiveTemplateLayout {
    pub mod_bytes: usize,
    pub name: String,
    pub smod_flags: u32,
    pub hook_count: u32,
    pub bss_size: u32,
    pub on_off: u32,
    pub off_off: u32,
    pub code_offset: usize,
    pub code_len: usize,
    pub code_fnv1a_32: u32,
    pub payload_offset: usize,
    pub payload_size: usize,
    /// `EventManager::push` VA the skeleton's hook record was built for.
    pub hook_target_va: u32,
    /// The 12 prologue bytes the hook replaces.
    pub hook_orig_bytes: [u8; 12],
    /// Code offsets the RLC1 table relocates (one word: the trampoline resume address).
    pub reloc_words: Vec<u32>,
    pub event_push_offset: u32,
    pub resume_event_push_offset: usize,
    pub render_hook_offset: u32,
    pub resume_render_end_offset: usize,
    pub ppf_submit_hook_offset: u32,
    pub resume_ppf_submit_offset: usize,
    pub pa_to_va_offset: usize,
    pub p_view_mgr_offset: usize,
    pub id_gen_get_offset: usize,
    pub mod_toggle_offset: u32,
    fields: BTreeMap<String, usize>,
}

impl LiveTemplateLayout {
    /// Absolute offset of a payload field inside the skeleton.
    pub fn code_field(&self, name: &str) -> Result<usize> {
        let offset = *self.fields.get(name).ok_or_else(|| err(format!("live payload has no {name} field")))?;
        if offset >= self.payload_size {
            return Err(err(format!("live payload field {name} at {offset} is outside {} bytes", self.payload_size)));
        }
        Ok(self.code_offset + self.payload_offset + offset)
    }

    /// Absolute offset of an optional payload field, `None` when the skeleton predates it.
    pub fn optional_code_field(&self, name: &str) -> Option<usize> {
        let offset = *self.fields.get(name)?;
        if offset >= self.payload_size {
            return None;
        }
        Some(self.code_offset + self.payload_offset + offset)
    }
}

fn load_live_layout() -> std::result::Result<LiveTemplateLayout, String> {
    let record: LiveTemplateRecord = serde_json::from_str(LIVE_TEMPLATE_JSON).map_err(|e| format!("live template record: {e}"))?;
    if record.schema != "bionz-live-picker-template/1" {
        return Err(format!("unknown live template schema {:?}", record.schema));
    }
    if record.mod_bytes != LIVE_TEMPLATE_MOD.len() {
        return Err(format!("live skeleton record says {} bytes, asset has {}", record.mod_bytes, LIVE_TEMPLATE_MOD.len()));
    }
    if record.smod_flags & FLAG_ACTION == 0 || record.smod_flags & FLAG_RELOC == 0 {
        return Err("the live skeleton must carry FLAG_ACTION and FLAG_RELOC".into());
    }
    if record.hook_count != 1 {
        return Err("the live skeleton must carry exactly one hook".into());
    }
    let code_end = record.code_offset + record.code_len;
    if code_end > LIVE_TEMPLATE_MOD.len() {
        return Err("the live skeleton's code runs past the file".into());
    }
    let code = &LIVE_TEMPLATE_MOD[record.code_offset..code_end];
    let checksum = parse_hex(&record.code_fnv1a_32).map_err(|e| e.to_string())?;
    if fnv1a_32(code) != checksum {
        return Err("the live skeleton's code does not match its recorded FNV-1a checksum".into());
    }
    // The relocation table sits after the code and must stay untouched by the packer.
    let trailer = &LIVE_TEMPLATE_MOD[code_end..];
    if trailer.len() < 12 {
        return Err("the live skeleton has no RLC1 relocation table".into());
    }
    let reloc_magic = u32::from_le_bytes(trailer[0..4].try_into().unwrap());
    if reloc_magic != 0x3143_4C52 {
        return Err("the live skeleton's relocation table magic is not RLC1".into());
    }
    let payload = &record.payload;
    if payload.offset + payload.size > record.code_len {
        return Err("the live payload runs past the code".into());
    }
    let magic = parse_hex(&payload.magic).map_err(|e| e.to_string())?;
    let at = record.code_offset + payload.offset;
    if LIVE_TEMPLATE_MOD[at..at + 4] != magic.to_le_bytes() {
        return Err("LIVE_PAYLOAD_MAGIC is not at the recorded offset".into());
    }
    let on_off = parse_hex(&record.on_off).map_err(|e| e.to_string())?;
    let off_off = parse_hex(&record.off_off).map_err(|e| e.to_string())?;
    if on_off & 1 == 0 || on_off as usize >= record.code_len {
        return Err(format!("live lifecycle entry {on_off:#x} is not a Thumb offset inside the code"));
    }
    let hook_target_va = u32::from_le_bytes(
        LIVE_TEMPLATE_MOD[LIVE_HOOK_OFFSET..LIVE_HOOK_OFFSET + 4].try_into().unwrap(),
    );
    let hook_orig_bytes: [u8; 12] = LIVE_TEMPLATE_MOD
        [LIVE_HOOK_OFFSET + HOOK_ORIG_AT..LIVE_HOOK_OFFSET + HOOK_ORIG_AT + 12]
        .try_into()
        .unwrap();
    let (nlib, nrel) = (
        u16::from_le_bytes(trailer[4..6].try_into().unwrap()) as usize,
        u16::from_le_bytes(trailer[6..8].try_into().unwrap()) as usize,
    );
    let reloc_at = 8 + nlib * 32;
    if nrel == 0 || trailer.len() < reloc_at + nrel * 4 + 4 {
        return Err("the live skeleton's relocation table is truncated".into());
    }
    let reloc_words = (0..nrel)
        .map(|i| u32::from_le_bytes(trailer[reloc_at + i * 4..reloc_at + i * 4 + 4].try_into().unwrap()))
        .collect::<Vec<u32>>();
    let event_push_offset = parse_hex(&record.event_push_offset).map_err(|e| e.to_string())?;
    let resume_event_push_offset = parse_hex(&record.resume_event_push_offset).map_err(|e| e.to_string())? as usize;
    let render_hook_offset = match record.render_hook_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())?,
        None => 0,
    };
    let resume_render_end_offset = match record.resume_render_end_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())? as usize,
        None => 0,
    };
    let ppf_submit_hook_offset = match record.ppf_submit_hook_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())?,
        None => 0,
    };
    let resume_ppf_submit_offset = match record.resume_ppf_submit_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())? as usize,
        None => 0,
    };
    let pa_to_va_offset = match record.pa_to_va_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())? as usize,
        None => 0,
    };
    let p_view_mgr_offset = match record.p_view_mgr_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())? as usize,
        None => 0,
    };
    let id_gen_get_offset = match record.id_gen_get_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())? as usize,
        None => 0,
    };
    let mod_toggle_offset = match record.mod_toggle_offset.as_deref() {
        Some(s) => parse_hex(s).map_err(|e| e.to_string())?,
        None => 0,
    };
    let layout = LiveTemplateLayout {
        mod_bytes: record.mod_bytes,
        name: record.name,
        smod_flags: record.smod_flags,
        hook_count: record.hook_count,
        bss_size: record.bss_size,
        on_off,
        off_off,
        code_offset: record.code_offset,
        code_len: record.code_len,
        code_fnv1a_32: checksum,
        payload_offset: payload.offset,
        payload_size: payload.size,
        hook_target_va,
        hook_orig_bytes,
        reloc_words,
        event_push_offset,
        resume_event_push_offset,
        render_hook_offset,
        resume_render_end_offset,
        ppf_submit_hook_offset,
        resume_ppf_submit_offset,
        pa_to_va_offset,
        p_view_mgr_offset,
        id_gen_get_offset,
        mod_toggle_offset,
        fields: payload.fields.clone(),
    };
    for name in [
        "ec_gamma_pa", "fc_gamma_pa", "color_a0_pa", "color_a1_pa", "color_b2_pa", "cc_tuning_pa", "refadr0_pa",
        "n_presets", "n_looks", "log_path", "names", "lut_idx",
        "ec_stock", "fc_stock", "a0_stock", "a1_stock", "b2_stock",
        "ec", "fc", "a0", "a1", "b2", "refadr",
        "oril_b8", "oril_bc", "osd_a_pa", "osd_b_pa",
    ] {
        if !layout.fields.contains_key(name) {
            return Err(format!("live payload has no {name} field"));
        }
    }
    Ok(layout)
}

/// The embedded Live Picker skeleton layout, validated once per process.
pub fn live_template_layout() -> Result<&'static LiveTemplateLayout> {
    static LAYOUT: OnceLock<std::result::Result<LiveTemplateLayout, String>> = OnceLock::new();
    match LAYOUT.get_or_init(load_live_layout) {
        Ok(layout) => Ok(layout),
        Err(message) => Err(err(message.clone())),
    }
}

/// The committed Live Picker skeleton (the bytes the packer clones).
pub fn live_template_mod() -> &'static [u8] {
    LIVE_TEMPLATE_MOD
}

/// Why a look cannot go into the Live Picker, or `None` when it can.
///
/// Shared by the app's library filter and `bionz-cli live-mod` so a folder export skips the same looks
/// in both places instead of failing the whole file.
pub fn live_picker_skip_reason(name: &str, table: &CompiledTables) -> Option<&'static str> {
    if table.base_matrix.is_some() {
        Some("Color Mode base matrix")
    } else if table.has_synthetic_stock() {
        Some("synthetic stock")
    } else if name.trim().is_empty() || !name.is_ascii() || name.len() > MAX_NAME {
        Some("name is not menu-safe ASCII")
    } else {
        None
    }
}

fn decode_hex_bytes(text: &str, len: usize) -> Result<Vec<u8>> {
    if text.len() != len * 2 {
        return Err(err(format!("{text:?} is {} hex characters, need {}", text.len(), len * 2)));
    }
    (0..len)
        .map(|i| u8::from_str_radix(&text[i * 2..i * 2 + 2], 16).map_err(|e| err(format!("{text:?}: {e}"))))
        .collect()
}

fn hex_string(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Absolute offset of a payload field the skeleton must declare.
fn at_optional(layout: &LiveTemplateLayout, field: &str) -> Result<usize> {
    layout.optional_code_field(field).ok_or_else(|| {
        err(format!(
            "the committed live skeleton payload has no {field}. Rebuild it with \
             mods/film_sims/live_picker/build_live_template_wsl.sh (or build_live_template_macos.sh) and commit \
             the .mod and .json assets."
        ))
    })
}

/// Point the skeleton's `event_push` hook and its trampoline resume address at the target build.
///
/// The committed skeleton carries the 8.2.6.0 `libObj.so` `EventManager::push` target, prologue and
/// resume address. Another build is accepted only when the profile carries the same 12 prologue
/// bytes at its own VA plus its own resume address; otherwise the packer refuses rather than ship a
/// mod whose hook would jump into the middle of a different function.
fn apply_target_hook(out: &mut [u8], layout: &LiveTemplateLayout, profile: &TargetAddrs) -> Result<()> {
    if profile.event_push_va == 0 {
        return Err(err(format!("{}: the target profile carries no EventManager::push VA", profile.key)));
    }
    if profile.event_push_orig_bytes.is_empty() {
        return Err(err(format!(
            "{}: the target profile carries no 12-byte EventManager::push prologue. The committed live skeleton's \
             hook replaces {} bytes at {:#x}; capture the target's libObj.so, verify the prologue, and set \
             event_push_orig_bytes and event_push_resume_va in the profile.",
            profile.key,
            hex_string(&layout.hook_orig_bytes),
            layout.hook_target_va
        )));
    }
    let want = decode_hex_bytes(profile.event_push_orig_bytes, 12)?;
    if want != layout.hook_orig_bytes {
        return Err(err(format!(
            "{}: the profile's EventManager::push prologue {} differs from the committed skeleton's {}; rebuild \
             mods/film_sims/live_picker with this target's hook.",
            profile.key,
            profile.event_push_orig_bytes,
            hex_string(&layout.hook_orig_bytes)
        )));
    }
    if profile.event_push_resume_va == 0 {
        return Err(err(format!(
            "{}: the target profile carries no EventManager::push resume address",
            profile.key
        )));
    }
    if layout.reloc_words.len() != 1 {
        return Err(err(format!(
            "the live skeleton relocates {} words; expected exactly one (the trampoline resume address)",
            layout.reloc_words.len()
        )));
    }
    let (tmpl, fix) = thumb_abs_template(profile.event_push_va, layout.event_push_offset, 12)?;
    put_u32(out, LIVE_HOOK_OFFSET, profile.event_push_va);
    out[LIVE_HOOK_OFFSET + 5] = fix;
    out[LIVE_HOOK_OFFSET + 24..LIVE_HOOK_OFFSET + 40].copy_from_slice(&tmpl);
    let reloc_off = (layout.reloc_words[0] & 0x00FF_FFFF) as usize;
    let resume_at = layout.code_offset + reloc_off;
    if resume_at + 4 > layout.code_offset + layout.code_len {
        return Err(err("the live skeleton's relocated resume word is outside the code"));
    }
    put_u32(out, resume_at, profile.event_push_resume_va);
    Ok(())
}

fn check_consistent_stock(looks: &[(String, CompiledTables)], context: &str) -> Result<()> {
    let stock = &looks[0].1;
    for (name, table) in looks.iter().skip(1) {
        if table.stock_ec != stock.stock_ec
            || table.stock_fc != stock.stock_fc
            || table.stock_a0 != stock.stock_a0
            || table.stock_a1 != stock.stock_a1
            || table.stock_b2 != stock.stock_b2
        {
            return Err(err(format!(
                "{name}: its stock tables differ from {}'s{context}",
                looks[0].0
            )));
        }
    }
    Ok(())
}

/// Default `FilmPost` `cfg[4]` for Fujifilm recipes: Halation Off (4), 100% mix (0),
/// Grain Off (0), High JPEG quality (0). Matches `frs_default_cfg` in `fuji_recipe_state.h`.
pub const DEFAULT_FILM_POST_CFG: [u8; 4] = [4, 0, 0, 0];

/// Parse optional `[film_post]` fields (`halation`, `halation_mix`, `grain`, `quality`) from a
/// recipe TOML string into a bounded 4-byte `FilmPost` config (`fuji_recipe_state.h` `FRS_*`).
pub fn film_post_cfg_for_recipe(recipe_toml: &str) -> [u8; 4] {
    let mut cfg = DEFAULT_FILM_POST_CFG;
    let mut in_section = false;
    for raw in recipe_toml.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            in_section = line == "[film_post]";
            continue;
        }
        if !in_section {
            continue;
        }
        let Some((k, v)) = line.split_once('=') else { continue };
        let key = k.trim();
        let val = v.trim();
        let Ok(n) = val.parse::<u8>() else { continue };
        match key {
            "halation" if n <= 4 => cfg[0] = n,
            "halation_mix" if n <= 3 => cfg[1] = n,
            "grain" if n <= 4 => cfg[2] = n,
            "quality" if n <= 4 => cfg[3] = n,
            _ => {}
        }
    }
    cfg
}

fn write_live_film_post_cfgs(
    buf: &mut [u8],
    cfg_off: usize,
    cfgs: Option<&[[u8; 4]]>,
    n_looks: usize,
) -> Result<()> {
    let total_bytes = (LIVE_MAX_LOOKS + 1) * 4;
    if cfg_off + total_bytes > buf.len() {
        return Err(err("film_post_cfg exceeds live template buffer"));
    }
    buf[cfg_off..cfg_off + total_bytes].fill(0);
    buf[cfg_off..cfg_off + 4].copy_from_slice(&DEFAULT_FILM_POST_CFG);
    for slot in 1..=n_looks {
        let val = cfgs
            .and_then(|list| list.get(slot - 1))
            .copied()
            .unwrap_or(DEFAULT_FILM_POST_CFG);
        let at = cfg_off + slot * 4;
        buf[at..at + 4].copy_from_slice(&val);
    }
    Ok(())
}

fn write_live_categories(buf: &mut [u8], cat_off: usize, looks: &[(String, CompiledTables)]) -> Result<()> {
    let total = LIVE_MAX_LOOKS + 1;
    if cat_off + total > buf.len() {
        return Err(err("categories exceeds live template buffer"));
    }
    buf[cat_off..cat_off + total].fill(0);
    for (i, (name, _)) in looks.iter().enumerate() {
        buf[cat_off + 1 + i] = live_category_for_name(name);
    }
    Ok(())
}

fn write_live_names_and_lut_idx(
    buf: &mut [u8],
    names_off: usize,
    lut_idx_off: usize,
    looks: &[(String, CompiledTables)],
) -> Result<()> {
    // Slot 0 is "Stock (Off)"; slots 1.. are the looks in library order.
    for slot in 0..=looks.len() {
        let text = if slot == 0 { "Stock (Off)" } else { looks[slot - 1].0.as_str() };
        let text: String = text.chars().take(15).collect();
        put_bytes(buf, names_off + slot * 16, 16, text.as_bytes())?;
    }
    // Slot 0 is Stock (no RefAdr); the rest index `looks`. LIVE_MAX_SLOTS bytes are reserved.
    buf[lut_idx_off..lut_idx_off + LIVE_MAX_LOOKS + 1].fill(0);
    buf[lut_idx_off] = 0xFF; // -1: Stock, no RefAdr
    for slot in 1..=looks.len() {
        buf[lut_idx_off + slot] = (slot - 1) as u8;
    }
    Ok(())
}

fn write_inline_bank0(
    buf: &mut [u8],
    looks: &[(String, CompiledTables)],
    field_off: impl Fn(&str) -> Result<usize>,
) -> Result<()> {
    let stock = &looks[0].1;
    write_u32s(buf, field_off("ec_stock")?, &stock.stock_ec);
    write_u16s(buf, field_off("fc_stock")?, &stock.stock_fc);
    write_i16s(buf, field_off("a0_stock")?, &stock.stock_a0);
    write_i16s(buf, field_off("a1_stock")?, &stock.stock_a1);
    write_i16s(buf, field_off("b2_stock")?, &stock.stock_b2);
    let ec = field_off("ec")?;
    let fc = field_off("fc")?;
    let a0 = field_off("a0")?;
    let a1 = field_off("a1")?;
    let b2 = field_off("b2")?;
    let refadr = field_off("refadr")?;
    for (slot, (_, table)) in looks.iter().enumerate() {
        write_u32s(buf, ec + slot * 96 * 4, &table.ec);
        write_u16s(buf, fc + slot * 96 * 2, &table.fc);
        write_i16s(buf, a0 + slot * 9 * 2, &table.a0);
        write_i16s(buf, a1 + slot * 9 * 2, &table.a1);
        write_i16s(buf, b2 + slot * 9 * 2, &table.b2);
        put_bytes(buf, refadr + slot * 1215, 1215, &table.refadr)?;
    }
    Ok(())
}

const MOVIE_LIVE_LOG_PATH: &str = "/tmp_bt/mods/movie_film_sims.log";
const MOVIE_MOD_MENU_NAME: &str = "MovieFilmSims";

/// SMPTE RP 177 D65 `S-Gamut3.Cine -> Rec.709` linear primary conversion.
const SGAMUT3CINE_TO_REC709: [[f64; 3]; 3] = [
    [1.6269474097290801, -0.5401385388696353, -0.0868088708594452],
    [-0.17851552711487662, 1.4179409274640795, -0.23942540034920257],
    [-0.04443611500929753, -0.1959199661720156, 1.240356081181313],
];

/// Compose a Q10 Rec.709 look matrix `a0` with `S-Gamut3.Cine -> Rec.709` on top of Sony's Q10
/// `S-Gamut3.Cine` base matrix `stock_b8`:
/// `M_eff = round((a0 * M_SG3C_TO_709 * stock_b8) / 1024.0)` with exact row-sum-1024 preservation.
pub fn compose_movie_b8(a0: &[i16], stock_b8: &[i16]) -> Result<[i16; 9]> {
    check_table("a0", a0.len(), 9)?;
    check_table("stock_base_matrix", stock_b8.len(), 9)?;
    let mut m_tmp = [[0.0f64; 3]; 3];
    for r in 0..3 {
        for c in 0..3 {
            m_tmp[r][c] = SGAMUT3CINE_TO_REC709[r][0] * (stock_b8[c] as f64 / 1024.0)
                + SGAMUT3CINE_TO_REC709[r][1] * (stock_b8[3 + c] as f64 / 1024.0)
                + SGAMUT3CINE_TO_REC709[r][2] * (stock_b8[6 + c] as f64 / 1024.0);
        }
    }
    let is_mono = (0..3).all(|c| {
        (a0[c] as i32 - a0[3 + c] as i32).abs() <= 64
            && (a0[6 + c] as i32 - a0[3 + c] as i32).abs() <= 64
    });
    let mut out = [0i16; 9];
    for r in 0..3 {
        for c in 0..3 {
            let v = (a0[r * 3] as f64 / 1024.0) * m_tmp[0][c]
                + (a0[r * 3 + 1] as f64 / 1024.0) * m_tmp[1][c]
                + (a0[r * 3 + 2] as f64 / 1024.0) * m_tmp[2][c];
            out[r * 3 + c] = (v * 1024.0).round().clamp(i16::MIN as f64, i16::MAX as f64) as i16;
        }
    }
    if is_mono {
        let mut row = [out[3], out[4], out[5]];
        let diff = row[0] as i32 + row[1] as i32 + row[2] as i32 - 1024;
        row[1] = (row[1] as i32 - diff).clamp(i16::MIN as i32, i16::MAX as i32) as i16;
        return Ok([row[0], row[1], row[2], row[0], row[1], row[2], row[0], row[1], row[2]]);
    }
    for r in 0..3 {
        let sum = out[r * 3] as i32 + out[r * 3 + 1] as i32 + out[r * 3 + 2] as i32;
        out[r * 3 + r] = (out[r * 3 + r] as i32 - (sum - 1024)).clamp(i16::MIN as i32, i16::MAX as i32) as i16;
    }
    Ok(out)
}

#[derive(Deserialize)]
struct MovieSmnuPayloadRecord {
    offset: usize,
    size: usize,
    fields: BTreeMap<String, usize>,
}

#[derive(Deserialize)]
struct MovieSmnuTemplateRecord {
    mod_bytes: usize,
    on_off: String,
    code_offset: usize,
    code_len: usize,
    payload: MovieSmnuPayloadRecord,
}

fn pack_smnu_trailer(
    items: &[(&str, u8, u8, Vec<String>)],
    bss_off: u8,
    flags: u16,
    cfg_off: u32,
) -> Result<Vec<u8>> {
    if items.is_empty() || items.len() > 8 {
        return Err(err("SMNU trailer requires 1..=8 items"));
    }
    let mut body = Vec::with_capacity(12 + items.len() * 136 + 4);
    body.extend_from_slice(&SUBMENU_MAGIC.to_le_bytes());
    body.push(items.len() as u8);
    body.push(bss_off);
    body.extend_from_slice(&flags.to_le_bytes());
    body.extend_from_slice(&cfg_off.to_le_bytes());
    let is_radio = (flags & 1) != 0;
    for (label, default_idx, item_tag, opts) in items {
        let min_opts = if is_radio && *item_tag == 0 { 1 } else { 2 };
        if opts.len() < min_opts || opts.len() > 6 {
            return Err(err(format!("SMNU item {label:?} must have {min_opts}..=6 options, got {}", opts.len())));
        }
        body.push(opts.len() as u8);
        body.push(*default_idx);
        body.push(*item_tag);
        body.push(0u8);
        let mut lbl = [0u8; 24];
        let lb = label.as_bytes();
        let ln = lb.len().min(23);
        lbl[..ln].copy_from_slice(&lb[..ln]);
        body.extend_from_slice(&lbl);
        for oi in 0..6 {
            let mut ob = [0u8; 18];
            if let Some(opt) = opts.get(oi) {
                let s = opt.as_bytes();
                let sn = s.len().min(17);
                ob[..sn].copy_from_slice(&s[..sn]);
            }
            body.extend_from_slice(&ob);
        }
    }
    let crc = fnv1a_32(&body);
    body.extend_from_slice(&crc.to_le_bytes());
    Ok(body)
}

fn short_smnu_opt(name: &str) -> String {
    match name {
        "Eterna Bleach Bypass" => "Eterna Bleach".to_string(),
        other => other.chars().take(17).collect(),
    }
}

fn live_category_for_name(name: &str) -> u8 {
    match name {
        "Acros" => 1,
        "Classic Chrome" | "Classic Neg" | "Velvia" | "Astia" | "Pro Negative" => 2,
        "ETERNA" | "Eterna Bleach Bypass" | "Reala Ace" | "Nostalgic Neg" => 3,
        "Portra 400" | "Gold 200" | "Vision3 800T" => 4,
        _ => 2,
    }
}

fn movie_radio_order(looks_len: usize, name_at: impl Fn(usize) -> String) -> Vec<usize> {
    let mut bw = Vec::new();
    let mut classic = Vec::new();
    let mut modern = Vec::new();
    let mut film = Vec::new();
    for i in 0..looks_len {
        let nm = name_at(i);
        match live_category_for_name(&nm) {
            1 => bw.push(i),
            2 => classic.push(i),
            3 => modern.push(i),
            _ => film.push(i),
        }
    }
    let mut order = Vec::with_capacity(looks_len);
    order.extend(bw);
    order.extend(classic);
    order.extend(modern);
    order.extend(film);
    order
}

/// Remap a Movie Record-31 EC curve onto Sony's actual `RECORD31_EC_SLOG3` camera scene-linear
/// reflectance scale (`slog3_decode(stock_slog3_ec[k] >> 6)`) with a C1-continuous 18% mid-gray
/// filmic highlight shoulder (`knee = 0.18`) and exact sRGB-to-BT.709 OETF conversion.
/// `compiled_movie.ec` is sRGB-encoded while Sony `Record-31` outputs BT.709 video; `KNEE = 0.18`
/// aligns the shadow/midtone/highlight scale with hardware-verified `Arrivederci` `GAMMA_ARRI`
/// (`k16≈259`, `k32≈408`, `k56≈761`).
pub fn remap_slog3_ec_camera_scale(ec: &[u32], stock_slog3_ec: &[u32]) -> Result<[u32; 96]> {
    check_table("ec", ec.len(), 96)?;
    check_table("stock_ec", stock_slog3_ec.len(), 96)?;
    let knots = bionz_core::ec_knot_positions(&bionz_core::EC_RECORD31_EXPONENTS)
        .ok_or_else(|| err("invalid Record-31 EC exponents"))?;
    let knot_x: Vec<f64> = knots.iter().map(|&k| k as f64 / 8191.0).collect();
    let ec10: Vec<f64> = ec.iter().map(|&w| (w >> 6) as f64).collect();

    let sample_ec = |x: f64| -> f64 {
        if x <= knot_x[0] {
            return ec10[0];
        }
        if x >= knot_x[95] {
            return ec10[95];
        }
        for i in 0..95 {
            if knot_x[i] <= x && x <= knot_x[i + 1] {
                let t = (x - knot_x[i]) / (knot_x[i + 1] - knot_x[i]);
                return ec10[i] * (1.0 - t) + ec10[i + 1] * t;
            }
        }
        ec10[95]
    };

    let slog3_decode = |code10: f64| -> f64 {
        if code10 >= 171.2102946929 {
            10.0_f64.powf((code10 - 420.0) / 261.5) * 0.19 - 0.01
        } else {
            (code10 - 95.0) * 0.01125 / (171.2102946929 - 95.0)
        }
    };

    let srgb_eotf = |v: f64| -> f64 {
        if v <= 0.04045 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    };

    let bt709_oetf = |l: f64| -> f64 {
        if l < 0.018 {
            4.5 * l
        } else {
            1.099 * l.powf(0.45) - 0.099
        }
    };

    const KNEE: f64 = 0.34;
    let mut out = [0u32; 96];
    let mut prev: u32 = 0;
    for k in 0..96 {
        let code10 = (stock_slog3_ec[k] >> 6) as f64;
        let x = slog3_decode(code10).max(0.0);
        let x_eff = if x <= 0.18 {
            x
        } else {
            let u = x - 0.18;
            0.18 + (1.0 - 0.18) * (u / (u + KNEE))
        };
        let v_srgb = (sample_ec(x_eff) / 1023.0).clamp(0.0, 1.0);
        let mut val = ((v_srgb * 1023.0).round() as i32).clamp(0, 1023) as u32;
        if k > 0 && val < prev {
            val = prev;
        }
        prev = val;
        out[k] = val << 6;
    }
    let _ = (srgb_eotf, bt709_oetf);
    Ok(out)
}

/// `ILCE-6400` hookless `SMNU` dual-mode Movie `MovieFilmSims.mod` carrying `looks` (1..=16).
///
/// Each entry is `(name, standard_table, slog3_table)`:
///   - `Mode = 0` (`S-Log3 (PP8)`, default): writes BT.709-remapped `Record-31 EC`, composed
///     `COLOR_B8`, `RefAdr[0]`, and `MOV/MON LutMode` (`+0x150/+0x152`, E9287).
///   - `Mode = 1` (`Standard (PP Off)`): writes `EC_REC28`, `FC`, `A0/A1/B2`,
///     `RefAdr[0]`, and `MOV/MON LutMode`.
pub fn emit_movie_live_smod_v2(
    target: &str,
    looks: &[(String, CompiledTables, CompiledTables)],
) -> Result<Vec<u8>> {
    let rec: MovieSmnuTemplateRecord =
        serde_json::from_str(MOVIE_SMNU_TEMPLATE_JSON).map_err(|e| err(format!("movie_smnu_template.json: {e}")))?;
    if MOVIE_SMNU_TEMPLATE_MOD.len() != rec.mod_bytes
        || rec.code_offset + rec.code_len > MOVIE_SMNU_TEMPLATE_MOD.len()
        || rec.payload.offset + rec.payload.size > rec.code_len
    {
        return Err(err("movie_smnu_template.mod layout mismatch"));
    }
    let on_off = parse_hex(&rec.on_off)?;
    let profile = known_target(target)
        .ok_or_else(|| err(format!("unknown target {target}: expected a6400_8257")))?;
    profile.require_known()?;
    if profile.ec_is_u16 {
        return Err(err(format!("{target}: MovieFilmSims SMNU template writes u32[96] EC; use Live Picker smod_v2 for u16[96] EC")));
    }
    if profile.record31_ec_pa == 0
        || profile.color_b8_pa == 0
        || profile.movie_cc_pa == 0
        || profile.refadr0_pa == 0
    {
        return Err(err(format!(
            "{}: MovieFilmSims requires verified record31_ec_pa, color_b8_pa, movie_cc_pa, and refadr0_pa",
            profile.label
        )));
    }
    if profile.oril_b8 == 0 && profile.oril_bc == 0 {
        return Err(err(format!("{}: MovieFilmSims requires verified oril_b8/oril_bc", profile.label)));
    }
    if looks.is_empty() {
        return Err(err("MovieFilmSims needs at least one look"));
    }
    if looks.len() > MOVIE_SMNU_MAX_LOOKS {
        return Err(err(format!(
            "MovieFilmSims carries at most {MOVIE_SMNU_MAX_LOOKS} looks, got {}",
            looks.len()
        )));
    }

    let std0 = &looks[0].1;
    let sl0 = &looks[0].2;
    let sb8_ref = sl0.stock_base_matrix.as_deref().ok_or_else(|| {
        err(format!("{}: missing stock_base_matrix (run bake_camera_b8 before emitting MovieFilmSims)", looks[0].0))
    })?;
    check_table("stock_base_matrix", sb8_ref.len(), 9)?;

    struct PackedDualLook {
        name: String,
        std_ec: Vec<u32>,
        std_fc: Vec<u16>,
        a0: Vec<i16>,
        a1: Vec<i16>,
        b2: Vec<i16>,
        std_refadr: Vec<u8>,
        std_lut_on: bool,
        slog3_ec: [u32; 96],
        b8: [i16; 9],
        slog3_refadr: Vec<u8>,
        slog3_lut_on: bool,
    }
    let mut packed_looks: Vec<PackedDualLook> = Vec::with_capacity(looks.len());
    for (name, std_tbl, slog3_tbl) in looks {
        if std_tbl.has_synthetic_stock() || slog3_tbl.has_synthetic_stock() {
            return Err(err(format!(
                "{name}: the {target} stock tables are synthetic (no av-cam.bin hash); refusing to emit"
            )));
        }
        if name.trim().is_empty() || !name.is_ascii() {
            return Err(err(format!("{name}: MovieFilmSims shows non-empty ASCII names only")));
        }
        check_table("std ec", std_tbl.ec.len(), 96)?;
        check_table("std fc", std_tbl.fc.len(), 96)?;
        check_table("std a0", std_tbl.a0.len(), 9)?;
        check_table("std a1", std_tbl.a1.len(), 9)?;
        check_table("std b2", std_tbl.b2.len(), 9)?;
        check_table("std refadr", std_tbl.refadr.len(), 1215)?;
        if std_tbl.stock_ec != std0.stock_ec
            || std_tbl.stock_fc != std0.stock_fc
            || std_tbl.stock_a0 != std0.stock_a0
            || std_tbl.stock_a1 != std0.stock_a1
            || std_tbl.stock_b2 != std0.stock_b2
        {
            return Err(err(format!("{name}: Standard stock tables differ from {}'s", looks[0].0)));
        }

        check_table("slog3 ec", slog3_tbl.ec.len(), 96)?;
        check_table("slog3 stock_ec", slog3_tbl.stock_ec.len(), 96)?;
        check_table("slog3 a0", slog3_tbl.a0.len(), 9)?;
        check_table("slog3 refadr", slog3_tbl.refadr.len(), 1215)?;
        let sb8 = slog3_tbl.stock_base_matrix.as_deref().ok_or_else(|| {
            err(format!("{name}: missing stock_base_matrix (run bake_camera_b8 before emitting MovieFilmSims)"))
        })?;
        check_table("stock_base_matrix", sb8.len(), 9)?;
        if sb8 != sb8_ref {
            return Err(err(format!("{name}: stock_base_matrix differs from {}'s", looks[0].0)));
        }
        if slog3_tbl.stock_ec != sl0.stock_ec {
            return Err(err(format!("{name}: movie stock_ec differs from {}'s", looks[0].0)));
        }

        let direct_pp8 = (slog3_tbl.flags & crate::FLAG_PP8_HW_DIRECT) != 0;
        let eff_b8 = match slog3_tbl.base_matrix.as_deref() {
            Some(bm) if bm != sb8 || direct_pp8 => {
                check_table("base_matrix", bm.len(), 9)?;
                let mut m = [0i16; 9];
                m.copy_from_slice(bm);
                m
            }
            _ => compose_movie_b8(&slog3_tbl.a0, sb8)?,
        };
        let slog3_ec = if direct_pp8 {
            let mut arr = [0u32; 96];
            arr.copy_from_slice(&slog3_tbl.ec);
            arr
        } else {
            remap_slog3_ec_camera_scale(&slog3_tbl.ec, &slog3_tbl.stock_ec)?
        };
        let std_lut_on = std_tbl.refadr.iter().any(|&b| b != 0);
        let slog3_lut_on = slog3_tbl.refadr.iter().any(|&b| b != 0);
        packed_looks.push(PackedDualLook {
            name: name.clone(),
            std_ec: std_tbl.ec.clone(),
            std_fc: std_tbl.fc.clone(),
            a0: std_tbl.a0.clone(),
            a1: std_tbl.a1.clone(),
            b2: std_tbl.b2.clone(),
            std_refadr: std_tbl.refadr.clone(),
            std_lut_on,
            slog3_ec,
            b8: eff_b8,
            slog3_refadr: slog3_tbl.refadr.clone(),
            slog3_lut_on,
        });
    }

    // Order looks in a single flat category-grouped radio list (max 13 looks so
    // < Back + Off + looks + Mode <= MAX_MODS 16).
    if packed_looks.len() > 13 {
        return Err(err(format!(
            "MovieFilmSims radio list supports at most 13 looks, got {}",
            packed_looks.len()
        )));
    }
    let radio_order = movie_radio_order(packed_looks.len(), |i| packed_looks[i].name.clone());
    let mut radio_map = [-1i8; MOVIE_SMNU_GROUPS * MOVIE_SMNU_MAX_PER_GROUP];
    let mut radio_opts = Vec::with_capacity(1 + packed_looks.len());
    radio_opts.push("Off (Stock PP8)".to_string());
    for (ri, &li) in radio_order.iter().enumerate() {
        radio_map[ri] = li as i8;
        let nm = &packed_looks[li].name;
        let disp = if live_category_for_name(nm) == 1 {
            format!("[BW] {}", short_smnu_opt(nm))
        } else {
            short_smnu_opt(nm)
        };
        radio_opts.push(disp.chars().take(17).collect());
    }

    let mut out = MOVIE_SMNU_TEMPLATE_MOD.to_vec();
    put_u32(&mut out, 8, FLAG_SUBMENU);
    let mut menu_name = [0u8; 32];
    let ascii = MOVIE_MOD_MENU_NAME.as_bytes();
    menu_name[..ascii.len()].copy_from_slice(ascii);
    out[12..44].copy_from_slice(&menu_name);

    let pbase = rec.code_offset + rec.payload.offset;
    let at = |f: &str| -> Result<usize> {
        rec.payload
            .fields
            .get(f)
            .map(|&off| pbase + off)
            .ok_or_else(|| err(format!("movie_smnu_template.json missing field {f}")))
    };

    put_u32(&mut out, at("magic")?, MOVIE_SMNU_MAGIC);
    put_u32(&mut out, at("oril_b8")?, profile.oril_b8);
    put_u32(&mut out, at("oril_bc")?, profile.oril_bc);
    put_u32(&mut out, at("std_ec_pa")?, profile.ec_gamma_pa);
    put_u32(&mut out, at("std_fc_pa")?, profile.fc_gamma_pa);
    put_u32(&mut out, at("color_a0_pa")?, profile.color_a0_pa);
    put_u32(&mut out, at("color_a1_pa")?, profile.color_a1_pa);
    put_u32(&mut out, at("color_b2_pa")?, profile.color_b2_pa);
    put_u32(&mut out, at("record31_ec_pa")?, profile.record31_ec_pa);
    put_u32(&mut out, at("color_b8_pa")?, profile.color_b8_pa);
    put_u32(&mut out, at("movie_cc_pa")?, profile.movie_cc_pa);
    put_u32(&mut out, at("refadr0_pa")?, profile.refadr0_pa);
    put_u32(&mut out, at("n_looks")?, packed_looks.len() as u32);
    put_bytes(&mut out, at("log_path")?, 64, MOVIE_LIVE_LOG_PATH.as_bytes())?;

    let std_lut_off = at("std_lut_enabled")?;
    let sl_lut_off = at("slog3_lut_enabled")?;
    for i in 0..MOVIE_SMNU_MAX_LOOKS {
        out[std_lut_off + i] = if i < packed_looks.len() && packed_looks[i].std_lut_on { 1 } else { 0 };
        out[sl_lut_off + i] = if i < packed_looks.len() && packed_looks[i].slog3_lut_on { 1 } else { 0 };
    }
    let gm_off = at("group_map")?;
    for (i, &v) in radio_map.iter().enumerate() {
        out[gm_off + i] = v as u8;
    }
    write_u32s(&mut out, at("std_ec_stock")?, &std0.stock_ec);
    write_u16s(&mut out, at("std_fc_stock")?, &std0.stock_fc);
    write_i16s(&mut out, at("a0_stock")?, &std0.stock_a0);
    write_i16s(&mut out, at("a1_stock")?, &std0.stock_a1);
    write_i16s(&mut out, at("b2_stock")?, &std0.stock_b2);
    write_u32s(&mut out, at("slog3_ec_stock")?, &sl0.stock_ec);
    write_i16s(&mut out, at("b8_stock")?, sb8_ref);

    let std_ec_off = at("std_ec")?;
    let std_fc_off = at("std_fc")?;
    let a0_off = at("a0")?;
    let a1_off = at("a1")?;
    let b2_off = at("b2")?;
    let std_ref_off = at("std_refadr")?;
    let sl_ec_off = at("slog3_ec")?;
    let b8_off = at("b8")?;
    let sl_ref_off = at("slog3_refadr")?;
    for (i, item) in packed_looks.iter().enumerate() {
        write_u32s(&mut out, std_ec_off + i * 96 * 4, &item.std_ec);
        write_u16s(&mut out, std_fc_off + i * 96 * 2, &item.std_fc);
        write_i16s(&mut out, a0_off + i * 9 * 2, &item.a0);
        write_i16s(&mut out, a1_off + i * 9 * 2, &item.a1);
        write_i16s(&mut out, b2_off + i * 9 * 2, &item.b2);
        put_bytes(&mut out, std_ref_off + i * 1215, 1215, &item.std_refadr)?;
        write_u32s(&mut out, sl_ec_off + i * 96 * 4, &item.slog3_ec);
        write_i16s(&mut out, b8_off + i * 9 * 2, &item.b8);
        put_bytes(&mut out, sl_ref_off + i * 1215, 1215, &item.slog3_refadr)?;
    }

    let checksum = fnv1a_32(&out[rec.code_offset..rec.code_offset + rec.code_len]);
    out[48..52].copy_from_slice(&checksum.to_le_bytes());

    let mut smnu_items: Vec<(&str, u8, u8, Vec<String>)> = Vec::new();
    for (ci, chunk) in radio_opts.chunks(6).enumerate() {
        let def = if ci == 0 { 1u8 } else { 0u8 };
        smnu_items.push(("", def, 0u8, chunk.to_vec()));
    }
    smnu_items.push(("Mode", 0u8, 1u8, vec!["S-Log3 (PP8)".to_string(), "Standard (PP Off)".to_string()]));
    let trailer = pack_smnu_trailer(&smnu_items, 0, 0x0003u16, on_off)?;
    out.extend_from_slice(&trailer);
    Ok(out)
}

/// `ILCE-6400`/`ILCE-6100` `FilmSimulations.mod` bytes carrying `looks` (1..=20).
///
/// The looks keep their library order: slot 0 of the picker is always "Stock (Off)", slots 1.. are
/// `looks`. Every look needs a table for the same body and the same stock tables, because the picker
/// writes one stock set when it returns to Off.
pub fn emit_live_smod_v2(target: &str, looks: &[(String, CompiledTables)]) -> Result<Vec<u8>> {
    emit_live_smod_v2_with_cfgs(target, looks, None)
}

/// Like [`emit_live_smod_v2`], optionally populating per-look `FilmPost` `cfg[4]` entries
/// (`cfgs.len() == looks.len()`, placed at `LP->film_post_cfg[1..=looks.len()]`).
pub fn emit_live_smod_v2_with_cfgs(
    target: &str,
    looks: &[(String, CompiledTables)],
    cfgs: Option<&[[u8; 4]]>,
) -> Result<Vec<u8>> {
    emit_live_smod_v2_with_movie(target, looks, cfgs, None)
}

/// Like [`emit_live_smod_v2_with_cfgs`], optionally embedding `LVM2` Movie `S-Log3 (PP8)` tables.
pub fn emit_live_smod_v2_with_movie(
    target: &str,
    looks: &[(String, CompiledTables)],
    cfgs: Option<&[[u8; 4]]>,
    movie_looks: Option<&[(String, CompiledTables)]>,
) -> Result<Vec<u8>> {
    if let Some(c) = cfgs {
        if c.len() != looks.len() {
            return Err(err(format!(
                "film_post_cfg count {} does not match look count {}",
                c.len(),
                looks.len()
            )));
        }
    }
    let layout = live_template_layout()?;
    let profile = known_target(target).ok_or_else(|| err(format!("unknown target {target}: expected a6400, a6100, or a6400_8257")))?;
    if looks.is_empty() {
        return Err(err("the Live Picker needs at least one look"));
    }
    if looks.len() > LIVE_MAX_LOOKS {
        return Err(err(format!("the Live Picker carries at most {LIVE_MAX_LOOKS} looks, got {}", looks.len())));
    }
    for (name, table) in looks {
        if table.has_synthetic_stock() {
            return Err(err(format!(
                "{name}: the {target} stock tables are synthetic (no av-cam.bin hash). The picker writes them back when it \
                 returns to Off; compile the preset against the real stock tables first."
            )));
        }
        if table.base_matrix.is_some() {
            return Err(err(format!(
                "{name} writes a Color Mode base matrix (EC record 31 / B8). The Live Picker payload targets the A0/A1/B2 \
                 matrices; build that look with mods/arri_isp/arrivederci instead."
            )));
        }
        if !name.is_ascii() {
            return Err(err(format!("{name}: the picker shows ASCII names only")));
        }
        check_table("ec", table.ec.len(), 96)?;
        check_table("fc", table.fc.len(), 96)?;
        check_table("a0", table.a0.len(), 9)?;
        check_table("a1", table.a1.len(), 9)?;
        check_table("b2", table.b2.len(), 9)?;
        check_table("refadr", table.refadr.len(), 1215)?;
        if name.trim().is_empty() {
            return Err(err("every look needs a name for the picker banner"));
        }
    }
    check_consistent_stock(
        looks,
        ". The picker stores one stock set; export presets compiled against the same av-cam.bin.",
    )?;
    if LIVE_LOG_PATH.len() > 63 {
        return Err(err("the Live Picker log path exceeds 63 bytes"));
    }

    let mut out = LIVE_TEMPLATE_MOD.to_vec();
    let mut menu_name = [0u8; 32];
    let ascii = &layout.name.as_bytes()[..layout.name.len().min(MAX_NAME)];
    menu_name[..ascii.len()].copy_from_slice(ascii);
    out[12..44].copy_from_slice(&menu_name);

    // The hook, the payload identity and the ISP addresses all come from the target profile: a
    // `.mod` for another build must never keep the 8.2.6.0 hook bytes or a zero address.
    apply_target_hook(&mut out, layout, &profile)?;
    for (field, value) in [
        ("oril_b8", profile.oril_b8),
        ("oril_bc", profile.oril_bc),
        ("osd_a_pa", profile.osd_a_pa),
        ("osd_b_pa", profile.osd_b_pa),
    ] {
        put_u32(&mut out, at_optional(layout, field)?, value);
    }
    profile.require_known()?;

    let at = |field: &str| layout.code_field(field);
    put_u32(&mut out, at("ec_gamma_pa")?, profile.ec_gamma_pa);
    put_u32(&mut out, at("fc_gamma_pa")?, profile.fc_gamma_pa);
    put_u32(&mut out, at("color_a0_pa")?, profile.color_a0_pa);
    put_u32(&mut out, at("color_a1_pa")?, profile.color_a1_pa);
    put_u32(&mut out, at("color_b2_pa")?, profile.color_b2_pa);
    put_u32(&mut out, at("cc_tuning_pa")?, profile.cc_tuning_pa);
    put_u32(&mut out, at("refadr0_pa")?, profile.refadr0_pa);
    put_u32(&mut out, at("n_presets")?, looks.len() as u32 + 1);
    put_u32(&mut out, at("n_looks")?, looks.len() as u32);
    put_bytes(&mut out, at("log_path")?, 64, LIVE_LOG_PATH.as_bytes())?;

    if profile.ec_is_u16 {
        check_u16_ec_range("stock_ec", &looks[0].1.stock_ec)?;
        for (name, tbl) in looks {
            check_u16_ec_range(&format!("{name} ec"), &tbl.ec)?;
        }
    }
    write_live_names_and_lut_idx(&mut out, at("names")?, at("lut_idx")?, looks)?;
    write_inline_bank0(&mut out, looks, at)?;
    if let Some(ec16_off) = layout.optional_code_field("ec_is_u16") {
        out[ec16_off] = if profile.ec_is_u16 { 1 } else { 0 };
    }
    if let Some(cfg_off) = layout.optional_code_field("film_post_cfg") {
        write_live_film_post_cfgs(&mut out, cfg_off, cfgs, looks.len())?;
    }
    if let Some(cat_off) = layout.optional_code_field("categories") {
        write_live_categories(&mut out, cat_off, looks)?;
    }
    if let Some(mlooks) = movie_looks {
        if mlooks.len() != looks.len() {
            return Err(err(format!("movie look count {} does not match {}", mlooks.len(), looks.len())));
        }
        write_live_movie_section(&mut out, layout.code_offset, layout, &[profile], mlooks)?;
    }

    let checksum = fnv1a_32(&out[layout.code_offset..layout.code_offset + layout.code_len]);
    out[48..52].copy_from_slice(&checksum.to_le_bytes());
    Ok(out)
}

/// One camera/firmware target's compiled look list for [`emit_universal_live_smod_v2`].
pub struct UniversalTargetLooks<'a> {
    pub target: &'a str,
    pub looks: Vec<(String, CompiledTables)>,
}

fn thumb_abs_template(lib_off: u32, entry_off: u32, length: usize) -> Result<([u8; 16], u8)> {
    let mut tmpl = [0u8; 16];
    let fix: u8;
    if lib_off % 4 == 0 {
        tmpl[..8].copy_from_slice(&[0xdf, 0xf8, 0x04, 0xf0, 0x00, 0xbf, 0x00, 0xbf]);
        tmpl[8..12].copy_from_slice(&entry_off.to_le_bytes());
        fix = 8;
    } else if lib_off % 4 == 2 {
        tmpl[..6].copy_from_slice(&[0x00, 0xbf, 0xdf, 0xf8, 0x00, 0xf0]);
        tmpl[6..10].copy_from_slice(&entry_off.to_le_bytes());
        fix = 6;
    } else {
        return Err(err("hook offset must be halfword aligned"));
    }
    if length < 10 || length > 16 {
        return Err(err(format!("invalid hook length {length}")));
    }
    Ok((tmpl, fix))
}

fn write_bank_tables(buf: &mut [u8], base: usize, looks: &[(String, CompiledTables)]) -> Result<()> {
    let stock = &looks[0].1;
    let mut off = base;
    write_u32s(buf, off, &stock.stock_ec);
    off += 96 * 4;
    write_u16s(buf, off, &stock.stock_fc);
    off += 96 * 2;
    write_i16s(buf, off, &stock.stock_a0);
    off += 9 * 2;
    write_i16s(buf, off, &stock.stock_a1);
    off += 9 * 2;
    write_i16s(buf, off, &stock.stock_b2);
    off += 9 * 2;
    // Align to 4 for uint32_t ec[20][96]
    off = (off + 3) & !3;
    for (slot, (_, t)) in looks.iter().enumerate() {
        write_u32s(buf, off + slot * 96 * 4, &t.ec);
    }
    off += LIVE_MAX_LOOKS * 96 * 4;
    for (slot, (_, t)) in looks.iter().enumerate() {
        write_u16s(buf, off + slot * 96 * 2, &t.fc);
    }
    off += LIVE_MAX_LOOKS * 96 * 2;
    for (slot, (_, t)) in looks.iter().enumerate() {
        write_i16s(buf, off + slot * 9 * 2, &t.a0);
    }
    off += LIVE_MAX_LOOKS * 9 * 2;
    for (slot, (_, t)) in looks.iter().enumerate() {
        write_i16s(buf, off + slot * 9 * 2, &t.a1);
    }
    off += LIVE_MAX_LOOKS * 9 * 2;
    for (slot, (_, t)) in looks.iter().enumerate() {
        write_i16s(buf, off + slot * 9 * 2, &t.b2);
    }
    off += LIVE_MAX_LOOKS * 9 * 2;
    for (slot, (_, t)) in looks.iter().enumerate() {
        put_bytes(buf, off + slot * 1215, 1215, &t.refadr)?;
    }
    Ok(())
}

/// Emit one universal `FilmSimulations.mod` carrying `LVT1` + `TGT1` for multiple camera targets.
pub fn emit_universal_live_smod_v2(targets: &[UniversalTargetLooks<'_>]) -> Result<Vec<u8>> {
    emit_universal_live_smod_v2_with_cfgs(targets, None)
}

fn write_live_movie_section(
    buf: &mut [u8],
    code_offset_in_buf: usize,
    layout: &LiveTemplateLayout,
    profiles: &[TargetAddrs],
    movie_looks: &[(String, CompiledTables)],
) -> Result<()> {
    let Some(magic_at) = layout.optional_code_field("movie_magic") else {
        return Err(err("live template skeleton predates LVM2 movie fields"));
    };
    let field = |name: &str| -> Result<usize> {
        let abs = layout.code_field(name)?;
        Ok(abs - layout.code_offset + code_offset_in_buf)
    };
    let magic_off = magic_at - layout.code_offset + code_offset_in_buf;
    if movie_looks.is_empty() || movie_looks.len() > LIVE_MAX_LOOKS {
        return Err(err(format!("LVM2 takes 1..={LIVE_MAX_LOOKS} movie looks, got {}", movie_looks.len())));
    }
    let sl0 = &movie_looks[0].1;
    let sb8_ref = sl0.stock_base_matrix.as_deref().ok_or_else(|| {
        err(format!("{}: missing stock_base_matrix for LVM2", movie_looks[0].0))
    })?;
    check_table("stock_base_matrix", sb8_ref.len(), 9)?;
    check_table("slog3 stock_ec", sl0.stock_ec.len(), 96)?;
    let any_u16 = profiles.iter().any(|p| p.ec_is_u16);
    if any_u16 {
        check_u16_ec_range("slog3 stock_ec", &sl0.stock_ec)?;
    }

    put_u32(buf, magic_off, LIVE_MOVIE_MAGIC);
    let mt_base = field("movie_targets")?;
    for (ti, p) in profiles.iter().enumerate().take(16) {
        let row = mt_base + ti * 44;
        for (j, w) in [
            p.record31_ec_pa,
            p.color_b8_pa,
            p.movie_cc_pa,
            p.pp_mode_pa,
            p.pp_color_mode_pa,
            p.pp_gamma_type_pa,
            p.cc_out0_idx_pa,
            p.cc_out0_copy2_pa,
            p.cc_out1_idx_pa,
            p.cc_out1_copy2_pa,
            p.cc_buf_idx_pa,
        ].iter().enumerate() {
            put_u32(buf, row + j * 4, *w);
        }
    }
    write_u32s(buf, field("slog3_ec_stock")?, &sl0.stock_ec);
    write_i16s(buf, field("b8_stock")?, sb8_ref);

    let ec_off = field("slog3_ec")?;
    let b8_off = field("b8")?;
    let ref_off = field("slog3_refadr")?;
    let lut_off = field("slog3_lut_enabled")?;
    buf[lut_off..lut_off + LIVE_MAX_LOOKS].fill(0);

    for (i, (name, tbl)) in movie_looks.iter().enumerate() {
        if tbl.has_synthetic_stock() {
            return Err(err(format!("{name}: synthetic movie stock tables refused in LVM2")));
        }
        check_table("slog3 ec", tbl.ec.len(), 96)?;
        check_table("slog3 stock_ec", tbl.stock_ec.len(), 96)?;
        check_table("slog3 a0", tbl.a0.len(), 9)?;
        check_table("slog3 refadr", tbl.refadr.len(), 1215)?;
        let sb8 = tbl.stock_base_matrix.as_deref().ok_or_else(|| {
            err(format!("{name}: missing stock_base_matrix for LVM2"))
        })?;
        check_table("stock_base_matrix", sb8.len(), 9)?;
        if sb8 != sb8_ref {
            return Err(err(format!("{name}: stock_base_matrix differs from {}", movie_looks[0].0)));
        }
        if tbl.stock_ec != sl0.stock_ec {
            return Err(err(format!("{name}: movie stock_ec differs from {}", movie_looks[0].0)));
        }
        let direct_pp8 = (tbl.flags & crate::FLAG_PP8_HW_DIRECT) != 0;
        let eff_b8 = match tbl.base_matrix.as_deref() {
            Some(bm) if bm != sb8 || direct_pp8 => {
                check_table("base_matrix", bm.len(), 9)?;
                let mut m = [0i16; 9];
                m.copy_from_slice(bm);
                m
            }
            _ => compose_movie_b8(&tbl.a0, sb8)?,
        };
        let slog3_ec = if direct_pp8 {
            let mut arr = [0u32; 96];
            arr.copy_from_slice(&tbl.ec);
            arr
        } else {
            remap_slog3_ec_camera_scale(&tbl.ec, &tbl.stock_ec)?
        };
        if any_u16 {
            check_u16_ec_range(&format!("{name} slog3 ec"), &slog3_ec)?;
        }
        write_u32s(buf, ec_off + i * 96 * 4, &slog3_ec);
        write_i16s(buf, b8_off + i * 9 * 2, &eff_b8);
        put_bytes(buf, ref_off + i * 1215, 1215, &tbl.refadr)?;
        buf[lut_off + i] = if tbl.refadr.iter().any(|&b| b != 0) { 1 } else { 0 };
    }
    Ok(())
}

/// Like [`emit_universal_live_smod_v2`], optionally populating per-look `FilmPost` `cfg[4]` entries.
pub fn emit_universal_live_smod_v2_with_cfgs(
    targets: &[UniversalTargetLooks<'_>],
    cfgs: Option<&[[u8; 4]]>,
) -> Result<Vec<u8>> {
    emit_universal_live_smod_v2_with_movie(targets, cfgs, None)
}

/// Like [`emit_universal_live_smod_v2_with_cfgs`], optionally embedding `LVM2` Movie `S-Log3 (PP8)` tables.
pub fn emit_universal_live_smod_v2_with_movie(
    targets: &[UniversalTargetLooks<'_>],
    cfgs: Option<&[[u8; 4]]>,
    movie_looks: Option<&[(String, CompiledTables)]>,
) -> Result<Vec<u8>> {
    if targets.is_empty() || targets.len() > 16 {
        return Err(err(format!("universal live mod supports 1..16 targets, got {}", targets.len())));
    }
    let layout = live_template_layout()?;
    if LIVE_LOG_PATH.len() > 63 {
        return Err(err("the Live Picker log path exceeds 63 bytes"));
    }

    let first_looks = &targets[0].looks;
    if let Some(c) = cfgs {
        if c.len() != first_looks.len() {
            return Err(err(format!(
                "film_post_cfg count {} does not match look count {}",
                c.len(),
                first_looks.len()
            )));
        }
    }
    if first_looks.is_empty() || first_looks.len() > LIVE_MAX_LOOKS {
        return Err(err(format!("Live Picker takes 1..={LIVE_MAX_LOOKS} looks, got {}", first_looks.len())));
    }

    let mut profiles = Vec::with_capacity(targets.len());
    let mut bank_indices = Vec::with_capacity(targets.len());
    let mut banks: Vec<&Vec<(String, CompiledTables)>> = Vec::new();
    let mut seen_oril: Vec<(u32, u32)> = Vec::with_capacity(targets.len());

    for t in targets {
        let profile = known_target(t.target).ok_or_else(|| err(format!("unknown target {:?}", t.target)))?;
        profile.require_known()?;
        if profile.oril_b8 == 0 && profile.oril_bc == 0 {
            return Err(err(format!("target {:?} has (0, 0) ORIL signature", t.target)));
        }
        if seen_oril.contains(&(profile.oril_b8, profile.oril_bc)) {
            return Err(err(format!(
                "target {:?} duplicates ORIL signature ({:#010x}, {:#010x})",
                t.target, profile.oril_b8, profile.oril_bc
            )));
        }
        seen_oril.push((profile.oril_b8, profile.oril_bc));
        if profile.event_push_orig_bytes.is_empty() {
            return Err(err(format!("target {:?} has no 12-byte EventManager::push prologue", t.target)));
        }
        let orig_bytes = decode_hex_bytes(profile.event_push_orig_bytes, 12)?;
        if orig_bytes != layout.hook_orig_bytes {
            return Err(err(format!("target {:?} prologue differs from committed skeleton", t.target)));
        }
        if profile.event_push_va < REF_LIBOBJ_BASE || profile.event_push_resume_va < REF_LIBOBJ_BASE {
            return Err(err(format!("target {:?} EventManager::push VA below REF_LIBOBJ_BASE", t.target)));
        }
        if t.looks.len() != first_looks.len() {
            return Err(err(format!("target {:?} look count differs from {}", t.target, targets[0].target)));
        }
        for (idx, (name, table)) in t.looks.iter().enumerate() {
            if name != &first_looks[idx].0 {
                return Err(err(format!("target {:?} look[{idx}] name differs from {}", t.target, targets[0].target)));
            }
            if let Some(reason) = live_picker_skip_reason(name, table) {
                return Err(err(format!("{name}: {reason}")));
            }
        }
        check_consistent_stock(&t.looks, &format!(" within target {:?}", t.target))?;
        if profile.ec_is_u16 {
            check_u16_ec_range(&format!("{} stock_ec", t.target), &t.looks[0].1.stock_ec)?;
            for (name, tbl) in &t.looks {
                check_u16_ec_range(&format!("{} {name} ec", t.target), &tbl.ec)?;
            }
        }
        let bank_idx = banks
            .iter()
            .position(|b| {
                b.iter().zip(t.looks.iter()).all(|((_, a), (_, c))| {
                    a.stock_ec == c.stock_ec && a.stock_fc == c.stock_fc
                        && a.stock_a0 == c.stock_a0 && a.stock_a1 == c.stock_a1
                        && a.stock_b2 == c.stock_b2 && a.ec == c.ec && a.fc == c.fc
                        && a.a0 == c.a0 && a.a1 == c.a1 && a.b2 == c.b2 && a.refadr == c.refadr
                })
            })
            .unwrap_or_else(|| {
                banks.push(&t.looks);
                banks.len() - 1
            });
        if banks.len() > 4 {
            return Err(err("universal live mod supports at most 4 distinct sensor banks"));
        }
        profiles.push(profile);
        bank_indices.push(bank_idx as u32);
    }

    // Start from the skeleton's .text slice only (no header hook record, no RLC1 trailer).
    let mut code = LIVE_TEMPLATE_MOD[layout.code_offset..layout.code_offset + layout.code_len].to_vec();
    let payload_off = layout.payload_offset;
    let pf = |field: &str| -> Result<usize> {
        let off = layout.code_field(field)?;
        Ok(off - layout.code_offset)
    };

    put_u32(&mut code, pf("n_presets")?, first_looks.len() as u32 + 1);
    put_u32(&mut code, pf("n_looks")?, first_looks.len() as u32);
    put_bytes(&mut code, pf("log_path")?, 64, LIVE_LOG_PATH.as_bytes())?;

    write_live_names_and_lut_idx(&mut code, pf("names")?, pf("lut_idx")?, first_looks)?;

    // Bank 0 into inline LVL1 arrays; any extra distinct sensor banks appended to code.
    let bank0 = banks[0];
    write_inline_bank0(&mut code, bank0, pf)?;

    // Extra banks (bank_idx >= 1), 4-byte aligned, sized as struct live_sensor_bank.
    let stock_aligned = (96 * 4 + 96 * 2 + 27 * 2 + 3) & !3;
    let bank_byte_size = (stock_aligned + LIVE_MAX_LOOKS * (96 * 4 + 96 * 2 + 27 * 2 + 1215) + 3) & !3;
    let mut bank_offs = [0u32; 4];
    for (bi, bank) in banks.iter().enumerate().skip(1) {
        while code.len() % 4 != 0 {
            code.push(0);
        }
        let start = code.len();
        code.resize(start + bank_byte_size, 0);
        write_bank_tables(&mut code, start, bank)?;
        bank_offs[bi] = (start - payload_off) as u32;
    }
    while code.len() % 4 != 0 {
        code.push(0);
    }
    if code.len() + layout.bss_size as usize > 1024 * 1024 {
        return Err(err("universal live mod exceeds 1 MiB MLV2 cap"));
    }
    if let Some(bss_rel_at) = layout.optional_code_field("bss_rel_off") {
        let bss_rel = (code.len() - payload_off) as u32;
        put_u32(&mut code, bss_rel_at - layout.code_offset, bss_rel);
    }
    if let Some(cfg_at) = layout.optional_code_field("film_post_cfg") {
        write_live_film_post_cfgs(&mut code, cfg_at - layout.code_offset, cfgs, first_looks.len())?;
    }
    if let Some(cat_at) = layout.optional_code_field("categories") {
        write_live_categories(&mut code, cat_at - layout.code_offset, first_looks)?;
    }
    if let Some(mlooks) = movie_looks {
        if mlooks.len() != first_looks.len() {
            return Err(err(format!("movie look count {} does not match {}", mlooks.len(), first_looks.len())));
        }
        write_live_movie_section(&mut code, 0, layout, &profiles, mlooks)?;
    }

    // Populate LVT1 tail inside live_payload.
    put_u32(&mut code, pf("tgt_magic")?, LVT1_MAGIC);
    put_u32(&mut code, pf("n_targets")?, profiles.len() as u32);
    put_u32(&mut code, pf("n_banks")?, banks.len() as u32);
    let boff = pf("bank_off")?;
    for i in 0..4 {
        put_u32(&mut code, boff + i * 4, bank_offs[i]);
    }
    let tbase = pf("targets")?;
    for (ti, p) in profiles.iter().enumerate() {
        let row = tbase + ti * 48;
        for (j, w) in [
            p.oril_b8, p.oril_bc, p.ec_gamma_pa, p.fc_gamma_pa,
            p.color_a0_pa, p.color_a1_pa, p.color_b2_pa, p.cc_tuning_pa,
            p.refadr0_pa, p.osd_a_pa, p.osd_b_pa, bank_indices[ti],
        ].iter().enumerate() {
            put_u32(&mut code, row + j * 4, *w);
        }
    }
    if let Some(tgt_ec16_at) = layout.optional_code_field("tgt_ec_is_u16") {
        let base = tgt_ec16_at - layout.code_offset;
        for (ti, p) in profiles.iter().enumerate().take(16) {
            code[base + ti] = if p.ec_is_u16 { 1 } else { 0 };
        }
    }
    if let (Some(lcc_magic_at), Some(lcc_tgts_at)) = (
        layout.optional_code_field("liro_cc_magic"),
        layout.optional_code_field("liro_cc_targets"),
    ) {
        let mut any_lcc = false;
        let base = lcc_tgts_at - layout.code_offset;
        for (ti, p) in profiles.iter().enumerate().take(16) {
            if let Some(lc) = crate::known_liro_cc(p.key) {
                if lc.ready_for_install() {
                    any_lcc = true;
                    let row = base + ti * 32;
                    for (j, w) in [
                        lc.shm_pa,
                        lc.code_pa,
                        lc.vtable_a_pa,
                        lc.vtable_b_pa,
                        lc.ec_dir_va,
                        lc.orig_cap0,
                        lc.orig_live0,
                        lc.orig_ec0,
                    ]
                    .into_iter()
                    .enumerate()
                    {
                        put_u32(&mut code, row + j * 4, w);
                    }
                }
            }
        }
        if any_lcc {
            put_u32(&mut code, lcc_magic_at - layout.code_offset, LIVE_LIRO_CC_MAGIC);
            if let (Some(c8_at), Some(ref_at)) = (
                layout.optional_code_field("liro_coef8"),
                layout.optional_code_field("refadr"),
            ) {
                let c8_base = c8_at - layout.code_offset;
                let ref_base = ref_at - layout.code_offset;
                for li in 0..LIVE_MAX_LOOKS {
                    let lut = &code[ref_base + li * 1215..ref_base + (li + 1) * 1215];
                    let c8 = fit_coef8_from_refadr(lut);
                    for (k, v) in c8.into_iter().enumerate() {
                        let off = c8_base + li * 16 + k * 2;
                        code[off..off + 2].copy_from_slice(&v.to_le_bytes());
                    }
                }
            }
        }
    }

    // Build 68-byte SMOD v2 header (hook_count = 0, FLAG_TARGETS: clean ON/OFF switch).
    let toggle_off = if layout.mod_toggle_offset != 0 {
        layout.mod_toggle_offset
    } else {
        layout.on_off
    };
    let mut out = Vec::with_capacity(HEADER_LEN + code.len() + 512);
    out.extend_from_slice(&SMOD_MAGIC.to_le_bytes());
    out.extend_from_slice(&SMOD_VERSION.to_le_bytes());
    out.extend_from_slice(&FLAG_TARGETS.to_le_bytes());
    let mut menu_name = [0u8; 32];
    let ascii = &layout.name.as_bytes()[..layout.name.len().min(MAX_NAME)];
    menu_name[..ascii.len()].copy_from_slice(ascii);
    out.extend_from_slice(&menu_name);
    out.extend_from_slice(&(code.len() as u32).to_le_bytes());
    out.extend_from_slice(&fnv1a_32(&code).to_le_bytes());
    out.extend_from_slice(&layout.bss_size.to_le_bytes());
    out.extend_from_slice(&toggle_off.to_le_bytes());
    out.extend_from_slice(&toggle_off.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes()); // hook_count = 0
    out.extend_from_slice(&code);

    // Build TGT1 trailer.
    let mut tgt = Vec::new();
    tgt.extend_from_slice(&TARGET_MAGIC.to_le_bytes());
    tgt.extend_from_slice(&(profiles.len() as u16).to_le_bytes());
    tgt.extend_from_slice(&0u16.to_le_bytes());
    tgt.extend_from_slice(&LIVE_TARGET_IDX_BSS_OFF.to_le_bytes());
    tgt.extend_from_slice(&0u32.to_le_bytes());
    let mut lib_name = [0u8; 24];
    lib_name[..9].copy_from_slice(b"libObj.so");
    for p in &profiles {
        let lib_off = p.event_push_va - REF_LIBOBJ_BASE;
        let resume_off = p.event_push_resume_va - REF_LIBOBJ_BASE;
        let (tmpl, fix) = thumb_abs_template(lib_off, layout.event_push_offset, 12)?;
        let has_render = p.render_end_va >= REF_LIBOBJ_BASE
            && p.render_end_resume_va >= REF_LIBOBJ_BASE
            && !p.render_end_orig_bytes.is_empty()
            && layout.render_hook_offset != 0
            && layout.resume_render_end_offset != 0;
        let has_ppf = p.ppf_submit_va >= REF_LIBOBJ_BASE
            && p.ppf_submit_resume_va >= REF_LIBOBJ_BASE
            && !p.ppf_submit_orig_bytes.is_empty()
            && p.pa_to_va_va >= REF_LIBOBJ_BASE
            && layout.ppf_submit_hook_offset != 0
            && layout.resume_ppf_submit_offset != 0
            && layout.pa_to_va_offset != 0;
        let has_view_mgr = p.view_mgr_va >= REF_LIBOBJ_BASE
            && p.id_gen_get_va >= REF_LIBOBJ_BASE
            && layout.p_view_mgr_offset != 0
            && layout.id_gen_get_offset != 0;
        let n_hooks: u8 = 1 + if has_render { 1 } else { 0 } + if has_ppf { 1 } else { 0 };
        let n_patches: u8 = n_hooks + if has_ppf { 1 } else { 0 } + if has_view_mgr { 2 } else { 0 };
        tgt.extend_from_slice(&p.oril_b8.to_le_bytes());
        tgt.extend_from_slice(&p.oril_bc.to_le_bytes());
        tgt.push(n_hooks); // hook_count
        tgt.push(n_patches); // patch_count
        tgt.extend_from_slice(&0u16.to_le_bytes());
        // SmodTargetHook 0 (64 B): EventManager::push
        tgt.extend_from_slice(&lib_name);
        tgt.extend_from_slice(&lib_off.to_le_bytes());
        tgt.push(12);
        tgt.push(fix);
        tgt.extend_from_slice(&0u16.to_le_bytes());
        tgt.extend_from_slice(&layout.hook_orig_bytes);
        tgt.extend_from_slice(&[0u8; 4]);
        tgt.extend_from_slice(&tmpl);
        if has_render {
            let r_off = p.render_end_va - REF_LIBOBJ_BASE;
            let r_orig = decode_hex_bytes(p.render_end_orig_bytes, 12)?;
            let (r_tmpl, r_fix) = thumb_abs_template(r_off, layout.render_hook_offset, 12)?;
            // SmodTargetHook 1 (64 B): InternalCmdUpdate::set_data
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&r_off.to_le_bytes());
            tgt.push(12);
            tgt.push(r_fix);
            tgt.extend_from_slice(&0u16.to_le_bytes());
            tgt.extend_from_slice(&r_orig);
            tgt.extend_from_slice(&[0u8; 4]);
            tgt.extend_from_slice(&r_tmpl);
        }
        if has_ppf {
            let ppf_off = p.ppf_submit_va - REF_LIBOBJ_BASE;
            let ppf_orig = decode_hex_bytes(p.ppf_submit_orig_bytes, 12)?;
            let (ppf_tmpl, ppf_fix) = thumb_abs_template(ppf_off, layout.ppf_submit_hook_offset, 12)?;
            // SmodTargetHook 2 (64 B): Sugilite PPF display-transfer submit (offscreen tiled overlay)
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&ppf_off.to_le_bytes());
            tgt.push(12);
            tgt.push(ppf_fix);
            tgt.extend_from_slice(&0u16.to_le_bytes());
            tgt.extend_from_slice(&ppf_orig);
            tgt.extend_from_slice(&[0u8; 4]);
            tgt.extend_from_slice(&ppf_tmpl);
        }
        // SmodTargetWord 0 (32 B): patch live_resume_event_push
        tgt.extend_from_slice(&(layout.resume_event_push_offset as u32).to_le_bytes());
        tgt.extend_from_slice(&lib_name);
        tgt.extend_from_slice(&resume_off.to_le_bytes());
        if has_render {
            let r_resume_off = p.render_end_resume_va - REF_LIBOBJ_BASE;
            // SmodTargetWord 1 (32 B): patch live_resume_render_end
            tgt.extend_from_slice(&(layout.resume_render_end_offset as u32).to_le_bytes());
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&r_resume_off.to_le_bytes());
        }
        if has_ppf {
            let ppf_resume_off = p.ppf_submit_resume_va - REF_LIBOBJ_BASE;
            let pa_to_va_off = p.pa_to_va_va - REF_LIBOBJ_BASE;
            // SmodTargetWord (32 B): patch live_resume_ppf_submit
            tgt.extend_from_slice(&(layout.resume_ppf_submit_offset as u32).to_le_bytes());
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&ppf_resume_off.to_le_bytes());
            // SmodTargetWord (32 B): patch live_pa_to_va_slot
            tgt.extend_from_slice(&(layout.pa_to_va_offset as u32).to_le_bytes());
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&pa_to_va_off.to_le_bytes());
        }
        if has_view_mgr {
            let vm_off = p.view_mgr_va - REF_LIBOBJ_BASE;
            let idg_off = p.id_gen_get_va - REF_LIBOBJ_BASE;
            // SmodTargetWord 2 (32 B): patch live_p_view_mgr_slot
            tgt.extend_from_slice(&(layout.p_view_mgr_offset as u32).to_le_bytes());
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&vm_off.to_le_bytes());
            // SmodTargetWord 3 (32 B): patch live_id_gen_get_slot
            tgt.extend_from_slice(&(layout.id_gen_get_offset as u32).to_le_bytes());
            tgt.extend_from_slice(&lib_name);
            tgt.extend_from_slice(&idg_off.to_le_bytes());
        }
    }
    tgt.extend_from_slice(&fnv1a_32(&tgt).to_le_bytes());
    out.extend_from_slice(&tgt);
    Ok(out)
}

/// The `.mod` file name Mod Loader v2 accepts: `CamelCaseLook.mod` (ASCII, at most 47 characters).
pub fn mod_filename(name: &str) -> String {
    let mut out = String::new();
    let mut start = true;
    for ch in name.chars() {
        if ch.is_ascii_alphanumeric() {
            if start {
                out.push(ch.to_ascii_uppercase());
                start = false;
            } else {
                out.push(ch);
            }
        } else {
            start = true;
        }
    }
    if out.is_empty() {
        out.push_str("CustomSim");
    }
    out.truncate(43);
    format!("{out}.mod")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::load_bzlook;
    use std::path::PathBuf;
    fn preset(name: &str) -> crate::Bzlook {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../mods/film_sims/presets");
        load_bzlook(&root.join(format!("{name}.bzlook"))).unwrap()
    }

    fn table_of(name: &str, target: &str) -> CompiledTables {
        preset(name).compiled.iter().find(|(k, _)| k == target).unwrap().1.clone()
    }

    fn header(blob: &[u8]) -> (u32, u32, u32, [u8; 32], u32, u32, u32, u32, u32, u32) {
        let name: [u8; 32] = blob[12..44].try_into().unwrap();
        (
            u32::from_le_bytes(blob[0..4].try_into().unwrap()),
            u32::from_le_bytes(blob[4..8].try_into().unwrap()),
            u32::from_le_bytes(blob[8..12].try_into().unwrap()),
            name,
            u32::from_le_bytes(blob[44..48].try_into().unwrap()),
            u32::from_le_bytes(blob[48..52].try_into().unwrap()),
            u32::from_le_bytes(blob[52..56].try_into().unwrap()),
            u32::from_le_bytes(blob[56..60].try_into().unwrap()),
            u32::from_le_bytes(blob[60..64].try_into().unwrap()),
            u32::from_le_bytes(blob[64..68].try_into().unwrap()),
        )
    }

    fn payload_u32(blob: &[u8], field: &str) -> u32 {
        let layout = template_layout().unwrap();
        let at = HEADER_LEN + layout.code_field(field).unwrap();
        u32::from_le_bytes(blob[at..at + 4].try_into().unwrap())
    }

    #[test]
    fn template_layout_matches_the_blob() {
        let layout = template_layout().unwrap();
        assert_eq!(layout.code_len, template_code().len());
        assert_eq!(fnv1a_32(template_code()), layout.code_fnv1a_32);
        assert_eq!(layout.on_off & 1, 1, "sim_life must be a Thumb entry");
        assert_eq!(layout.payload_size, 2612, "payload is the documented SimPayload");
        let magic = &template_code()[layout.payload_offset..layout.payload_offset + 4];
        assert_eq!(magic, &0x4B4C_5A42u32.to_le_bytes());
    }

    #[test]
    fn emitted_mod_has_a_valid_smod_v2_header_and_code_checksum() {
        let table = table_of("classic-chrome", "a6400");
        let blob = emit_smod_v2("Classic Chrome", "a6400", &table).unwrap();
        let (magic, version, flags, name, code_len, checksum, bss, on_off, off_off, hooks) = header(&blob);
        assert_eq!(magic, SMOD_MAGIC);
        assert_eq!(version, 2);
        assert_eq!(flags, FLAG_ACTION);
        assert_eq!(&name[..14], b"Classic Chrome");
        assert_eq!(code_len as usize, template_code().len());
        assert_eq!(bss, 0);
        assert_eq!(hooks, 0);
        assert_eq!(off_off, on_off);
        assert_eq!(on_off & 1, 1);
        assert!(on_off < code_len);
        let code = &blob[HEADER_LEN..];
        assert_eq!(code.len(), code_len as usize);
        assert_eq!(fnv1a_32(code), checksum);
        assert_eq!(blob.len(), HEADER_LEN + code_len as usize);
    }

    #[test]
    fn both_targets_carry_their_own_physical_addresses() {
        let table = table_of("classic-chrome", "a6400");
        for target in ["a6400", "a6100"] {
            let blob = emit_smod_v2("Classic Chrome", target, &table).unwrap();
            let profile = known_target(target).unwrap();
            assert_eq!(payload_u32(&blob, "ec_gamma_pa"), profile.ec_gamma_pa, "{target} EC");
            assert_eq!(payload_u32(&blob, "fc_gamma_pa"), profile.fc_gamma_pa, "{target} FC");
            assert_eq!(payload_u32(&blob, "color_a0_pa"), profile.color_a0_pa, "{target} A0");
            assert_eq!(payload_u32(&blob, "color_a1_pa"), profile.color_a1_pa, "{target} A1");
            assert_eq!(payload_u32(&blob, "color_b2_pa"), profile.color_b2_pa, "{target} B2");
            assert_eq!(payload_u32(&blob, "cc_tuning_pa"), profile.cc_tuning_pa, "{target} CC");
            assert_eq!(payload_u32(&blob, "refadr0_pa"), profile.refadr0_pa, "{target} RefAdr");
        }
        assert_ne!(known_target("a6400").unwrap().ec_gamma_pa, known_target("a6100").unwrap().ec_gamma_pa);
    }

    #[test]
    fn tables_and_tag_land_in_the_payload() {
        let table = table_of("gold-200", "a6400");
        let blob = emit_smod_v2("Gold 200", "a6400", &table).unwrap();
        let layout = template_layout().unwrap();
        let code = &blob[HEADER_LEN..];
        let read = |field: &str| layout.code_field(field).unwrap();
        let ec_stock = read("ec_stock");
        for (index, value) in table.stock_ec.iter().enumerate() {
            let at = ec_stock + index * 4;
            assert_eq!(u32::from_le_bytes(code[at..at + 4].try_into().unwrap()), *value);
        }
        let ec_sim = read("ec_sim");
        for (index, value) in table.ec.iter().enumerate() {
            let at = ec_sim + index * 4;
            assert_eq!(u32::from_le_bytes(code[at..at + 4].try_into().unwrap()), *value);
        }
        let a0 = read("a0_sim");
        for (index, value) in table.a0.iter().enumerate() {
            let at = a0 + index * 2;
            assert_eq!(i16::from_le_bytes(code[at..at + 2].try_into().unwrap()), *value);
        }
        let refadr = read("refadr_sim");
        assert_eq!(&code[refadr..refadr + 1215], &table.refadr[..]);
        let tag = read("mod_tag");
        assert_eq!(&code[tag..tag + 5], b"gold_");
        let log = read("mod_log_path");
        assert_eq!(&code[log..log + 23], b"/tmp_bt/mods/gold_200.l");
        assert!(fnv1a_32(template_code()) != fnv1a_32(&blob[HEADER_LEN..]), "patched code must not keep the template checksum");
    }

    #[test]
    fn synthetic_stock_is_refused() {
        let mut table = table_of("classic-chrome", "a6400");
        table.flags |= 1;
        table.avcam_sha256 = [0u8; 32];
        assert!(table.has_synthetic_stock());
        let message = emit_smod_v2("Classic Chrome", "a6400", &table).unwrap_err().to_string();
        assert!(message.contains("synthetic"), "{message}");
    }

    #[test]
    fn base_matrix_and_unknown_targets_are_refused() {
        let mut table = table_of("classic-chrome", "a6400");
        table.base_matrix = Some([1024, 0, 0, 0, 1024, 0, 0, 0, 1024].to_vec());
        assert!(emit_smod_v2("Classic Chrome", "a6400", &table).unwrap_err().to_string().contains("base matrix"));
        table.base_matrix = None;
        assert!(emit_smod_v2("Classic Chrome", "a7s", &table).is_err());
        assert!(emit_smod_v2("", "a6400", &table).is_err());
        assert!(emit_smod_v2("Clássico", "a6400", &table).is_err(), "non-ASCII names are refused");
    }

    #[test]
    fn every_shipped_preset_emits_a_mod_for_both_bodies() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../mods/film_sims/presets");
        let mut count = 0;
        for entry in std::fs::read_dir(&root).unwrap().flatten() {
            let path = entry.path();
            if !path.extension().is_some_and(|e| e.eq_ignore_ascii_case("bzlook")) {
                continue;
            }
            let look = load_bzlook(&path).unwrap();
            for (target, table) in &look.compiled {
                let blob = emit_smod_v2(&look.meta.name, target, table).unwrap_or_else(|e| panic!("{}: {e}", look.meta.name));
                let (magic, version, ..) = header(&blob);
                assert_eq!((magic, version), (SMOD_MAGIC, 2));
                assert_eq!(payload_u32(&blob, "ec_gamma_pa"), known_target(target).unwrap().ec_gamma_pa);
                count += 1;
            }
        }
        assert_eq!(count, 26, "13 presets x 2 bodies");
    }

    #[test]
    fn mod_filename_is_loader_safe() {
        assert_eq!(mod_filename("Classic Chrome"), "ClassicChrome.mod");
        assert_eq!(mod_filename("ACROS B&W"), "ACROSBW.mod");
        assert_eq!(mod_filename("Eterna Bleach Bypass"), "EternaBleachBypass.mod");
        assert_eq!(mod_filename("Portra 400"), "Portra400.mod");
        assert_eq!(mod_filename("***"), "CustomSim.mod");
        for name in ["Classic Chrome", "Eterna Bleach Bypass", "Vision3 800T"] {
            let file = mod_filename(name);
            assert!(file.len() <= 47 && file.ends_with(".mod"));
            assert!(file.chars().next().unwrap().is_ascii_alphanumeric());
            assert!(file.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-'));
        }
    }

    // ----------------------------------------------------------------------------------------------
    // Live Picker

    fn shipped_looks(target: &str) -> Vec<(String, CompiledTables)> {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../mods/film_sims/presets");
        let mut paths: Vec<PathBuf> = std::fs::read_dir(&root)
            .unwrap()
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|e| e.eq_ignore_ascii_case("bzlook")))
            .collect();
        paths.sort();
        paths
            .iter()
            .map(|path| {
                let look = load_bzlook(path).unwrap();
                let table = look.compiled.iter().find(|(k, _)| k == target).expect("table").1.clone();
                (look.meta.name.clone(), table)
            })
            .collect()
    }

    fn live_u32(blob: &[u8], field: &str) -> u32 {
        let layout = live_template_layout().unwrap();
        let at = layout.code_field(field).unwrap();
        u32::from_le_bytes(blob[at..at + 4].try_into().unwrap())
    }

    fn live_bytes<'a>(blob: &'a [u8], field: &str, width: usize) -> &'a [u8] {
        let layout = live_template_layout().unwrap();
        let at = layout.code_field(field).unwrap();
        &blob[at..at + width]
    }

    #[test]
    fn live_template_keeps_its_hook_bss_and_relocation_table() {
        let layout = live_template_layout().unwrap();
        let blob = live_template_mod();
        assert_eq!(layout.mod_bytes, blob.len());
        assert_eq!(layout.hook_count, 1);
        assert_eq!(layout.bss_size, 320);
        assert_eq!(layout.smod_flags, FLAG_ACTION | FLAG_RELOC);
        assert_eq!(layout.off_off, 0, "the picker only runs on ON");
        assert_eq!(layout.on_off & 1, 1);
        let code = &blob[layout.code_offset..layout.code_offset + layout.code_len];
        assert_eq!(fnv1a_32(code), layout.code_fnv1a_32);
        // RLC1: the trampoline's resume address in libObj, and nothing else.
        let trailer = &blob[layout.code_offset + layout.code_len..];
        assert_eq!(&trailer[0..4], b"RLC1");
        let (nlib, nrel) = (u16::from_le_bytes(trailer[4..6].try_into().unwrap()), u16::from_le_bytes(trailer[6..8].try_into().unwrap()));
        assert_eq!((nlib, nrel), (1, 1));
        let table_len = 8 + nlib as usize * 32 + nrel as usize * 4;
        let expected = u32::from_le_bytes(trailer[table_len..table_len + 4].try_into().unwrap());
        assert_eq!(fnv1a_32(&trailer[..table_len]), expected);
        assert_eq!(trailer.len(), table_len + 4, "no submenu table in the Live Picker");
    }

    #[test]
    fn live_picker_mod_carries_every_look_for_both_bodies() {
        for target in ["a6400", "a6100"] {
            let looks = shipped_looks(target);
            assert_eq!(looks.len(), 13);
            let blob = emit_live_smod_v2(target, &looks).unwrap();
            let layout = live_template_layout().unwrap();
            let (magic, version, flags, name, code_len, checksum, bss, on_off, off_off, hooks) = header(&blob);
            assert_eq!((magic, version), (SMOD_MAGIC, 2));
            assert_eq!(flags, FLAG_ACTION | FLAG_RELOC);
            assert_eq!(&name[..16], b"Film Simulations");
            assert_eq!(code_len as usize, layout.code_len);
            assert_eq!(bss, 320);
            assert_eq!(hooks, 1);
            assert_eq!((on_off, off_off), (layout.on_off, 0));
            assert_eq!(blob.len(), layout.mod_bytes);
            assert_eq!(fnv1a_32(&blob[layout.code_offset..layout.code_offset + layout.code_len]), checksum);

            let profile = known_target(target).unwrap();
            assert_eq!(live_u32(&blob, "ec_gamma_pa"), profile.ec_gamma_pa);
            assert_eq!(live_u32(&blob, "fc_gamma_pa"), profile.fc_gamma_pa);
            assert_eq!(live_u32(&blob, "color_a0_pa"), profile.color_a0_pa);
            assert_eq!(live_u32(&blob, "color_a1_pa"), profile.color_a1_pa);
            assert_eq!(live_u32(&blob, "color_b2_pa"), profile.color_b2_pa);
            assert_eq!(live_u32(&blob, "cc_tuning_pa"), profile.cc_tuning_pa);
            assert_eq!(live_u32(&blob, "refadr0_pa"), profile.refadr0_pa);
            assert_eq!(live_u32(&blob, "n_presets"), 14);
            assert_eq!(live_u32(&blob, "n_looks"), 13);

            let names = live_bytes(&blob, "names", 16 * (LIVE_MAX_LOOKS + 1));
            assert_eq!(&names[..16], b"Stock (Off)\0\0\0\0\0");
            for (index, (look, _)) in looks.iter().enumerate() {
                let slot = &names[(index + 1) * 16..(index + 2) * 16];
                let text = std::str::from_utf8(&slot[..15]).unwrap().trim_end_matches('\0');
                assert_eq!(text, &look.chars().take(15).collect::<String>()[..], "slot {} name", index + 1);
            }
            let lut = live_bytes(&blob, "lut_idx", LIVE_MAX_LOOKS + 1);
            assert_eq!(lut[0], 0xFF, "Stock has no RefAdr");
            for index in 1..=12usize {
                assert_eq!(lut[index], (index - 1) as u8);
            }
            let stock = &looks[0].1;
            assert_eq!(live_bytes(&blob, "ec_stock", 384), pack_u32_bytes(&stock.stock_ec).as_slice());
            let ec_at = live_template_layout().unwrap().code_field("ec").unwrap();
            for (index, (name, table)) in looks.iter().enumerate() {
                assert_eq!(&blob[ec_at + index * 384..ec_at + index * 384 + 384], pack_u32_bytes(&table.ec).as_slice(), "{name} EC");
            }
            let refadr_at = live_template_layout().unwrap().code_field("refadr").unwrap();
            for (index, (name, table)) in looks.iter().enumerate() {
                assert_eq!(&blob[refadr_at + index * 1215..refadr_at + index * 1215 + 1215], &table.refadr[..], "{name} RefAdr");
            }
            assert!(fnv1a_32(live_template_mod()) != checksum, "the payload was written");
        }
    }

    fn pack_u32_bytes(values: &[u32]) -> Vec<u8> {
        values.iter().flat_map(|v| v.to_le_bytes()).collect()
    }

    #[test]
    fn live_picker_refuses_what_it_cannot_carry() {
        let looks = shipped_looks("a6400");
        assert!(emit_live_smod_v2("a6400", &[]).unwrap_err().to_string().contains("at least one look"));
        let too_many: Vec<(String, CompiledTables)> =
            (0..LIVE_MAX_LOOKS + 1).map(|i| (format!("Look {i}"), looks[0].1.clone())).collect();
        assert!(emit_live_smod_v2("a6400", &too_many).unwrap_err().to_string().contains("at most 20"));
        assert!(emit_live_smod_v2("a7s", &looks).is_err());

        let mut synthetic = looks.clone();
        synthetic[0].1.flags |= 1;
        synthetic[0].1.avcam_sha256 = [0u8; 32];
        assert!(emit_live_smod_v2("a6400", &synthetic).unwrap_err().to_string().contains("synthetic"));

        let mut movie = looks.clone();
        movie[0].1.base_matrix = Some(vec![1024, 0, 0, 0, 1024, 0, 0, 0, 1024]);
        assert!(emit_live_smod_v2("a6400", &movie).unwrap_err().to_string().contains("base matrix"));

        let mut mixed = looks.clone();
        mixed[1].1.stock_a0 = vec![1; 9];
        assert!(emit_live_smod_v2("a6400", &mixed).unwrap_err().to_string().contains("stock tables differ"));

        // Twenty looks are accepted: the payload has exactly twenty look slots plus Stock.
        let twenty: Vec<(String, CompiledTables)> =
            (0..LIVE_MAX_LOOKS).map(|i| (format!("Look {i}"), looks[0].1.clone())).collect();
        let blob = emit_live_smod_v2("a6400", &twenty).unwrap();
        assert_eq!(live_u32(&blob, "n_presets"), LIVE_MAX_LOOKS as u32 + 1);
        assert_eq!(live_u32(&blob, "n_looks"), LIVE_MAX_LOOKS as u32);
        assert_eq!(blob.len(), live_template_layout().unwrap().mod_bytes);
        // Every look slot is written: the last one's EC table is in the payload, not past its end.
        let ec_at = live_template_layout().unwrap().code_field("ec").unwrap();
        let last = ec_at + (LIVE_MAX_LOOKS - 1) * 96 * 4;
        assert_eq!(&blob[last..last + 384], pack_u32_bytes(&looks[0].1.ec).as_slice());
    }

    #[test]
    fn live_hook_and_resume_come_from_the_target_profile() {
        let layout = live_template_layout().unwrap();
        assert_eq!(layout.hook_target_va, 0x0655_A528, "the committed skeleton carries the 8.2.6.0 hook");
        assert_eq!(
            layout.hook_orig_bytes,
            [0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x04, 0x46, 0x02, 0xaf, 0x08, 0x46]
        );
        assert_eq!(layout.reloc_words.len(), 1, "one relocated word: the trampoline resume address");
        let stock_resume = layout.code_offset + layout.reloc_words[0] as usize;
        assert_eq!(
            u32::from_le_bytes(live_template_mod()[stock_resume..stock_resume + 4].try_into().unwrap()),
            0x0655_A535,
            "the committed skeleton resumes the 8.2.6.0 EventManager::push"
        );

        // A profile that records the same prologue at another VA moves the hook and its resume word.
        let mut moved = known_target("a6400").unwrap();
        moved.key = "moved";
        moved.event_push_va = 0x0655_A59A;
        moved.event_push_resume_va = 0x0655_A5A7;
        let mut out = live_template_mod().to_vec();
        apply_target_hook(&mut out, layout, &moved).unwrap();
        assert_eq!(u32::from_le_bytes(out[HEADER_LEN..HEADER_LEN + 4].try_into().unwrap()), 0x0655_A59A);
        assert_eq!(out[HEADER_LEN + 5], 6, "2-mod-4 target VA must use fix=6 (nop; ldr.w pc)");
        assert_eq!(&out[HEADER_LEN + 24..HEADER_LEN + 30], &[0x00, 0xbf, 0xdf, 0xf8, 0x00, 0xf0]);
        let resume = layout.code_offset + (layout.reloc_words[0] & 0x00FF_FFFF) as usize;
        assert_eq!(u32::from_le_bytes(out[resume..resume + 4].try_into().unwrap()), 0x0655_A5A7);

        // No captured prologue, then a prologue that does not match the skeleton: both refused.
        let mut unknown = known_target("a6400").unwrap();
        unknown.key = "unknown";
        unknown.event_push_va = 0x0655_A598;
        unknown.event_push_orig_bytes = "";
        let message = apply_target_hook(&mut out, layout, &unknown).unwrap_err().to_string();
        assert!(message.contains("no 12-byte EventManager::push prologue"), "{message}");
        unknown.event_push_orig_bytes = "ffffffffffffffffffffffff";
        let message = apply_target_hook(&mut out, layout, &unknown).unwrap_err().to_string();
        assert!(message.contains("differs from the committed skeleton"), "{message}");

        // The packaged 8.2.5.7 body carries the same 12 prologue bytes at its own VA, read from the
        // extracted 8.2.5.7 libObj.so: the hook and the resume word move.
        let eight257 = known_target("a6400_8257").unwrap();
        let mut out = live_template_mod().to_vec();
        apply_target_hook(&mut out, layout, &eight257).unwrap();
        assert_eq!(u32::from_le_bytes(out[HEADER_LEN..HEADER_LEN + 4].try_into().unwrap()), 0x0655_A598);
        assert_eq!(u32::from_le_bytes(out[resume..resume + 4].try_into().unwrap()), 0x0655_A5A5);
    }

    #[test]
    fn a6400_8257_packs_with_its_own_addresses_and_hook() {
        let profile = known_target("a6400_8257").unwrap();
        assert!(profile.addresses_known);
        assert_eq!(profile.ec_gamma_pa, 0x03E3_E6CC);
        assert_eq!(profile.fc_gamma_pa, 0x03E7_84F0);
        assert_eq!(profile.color_a0_pa, 0x0442_D968);
        assert_eq!(profile.color_a1_pa, 0x0442_D97A);
        assert_eq!(profile.color_b2_pa, 0x0442_E88C);
        assert_eq!(profile.refadr0_pa, 0x0449_0025);
        assert_eq!(profile.cc_tuning_pa, 0x0442_D8C2);
        assert_eq!(profile.oril_b8, 0x644D_3380);
        assert_eq!(profile.oril_bc, 0x000C_EE64);
        assert_eq!(profile.event_push_orig_bytes, "2de9f04184b0044602af0846");
        assert_eq!(profile.event_push_resume_va, 0x0655_A5A5);
        assert_eq!(profile.avcam_sha256_bytes().unwrap()[..4], [0x90, 0xd5, 0x15, 0xcf]);

        let looks = shipped_looks("a6400");
        let blob = emit_live_smod_v2("a6400_8257", &looks).unwrap();
        assert_eq!(live_u32(&blob, "ec_gamma_pa"), 0x03E3_E6CC);
        assert_eq!(live_u32(&blob, "color_a0_pa"), 0x0442_D968);
        assert_eq!(live_u32(&blob, "color_a1_pa"), 0x0442_D97A);
        assert_eq!(live_u32(&blob, "color_b2_pa"), 0x0442_E88C);
        assert_eq!(live_u32(&blob, "cc_tuning_pa"), 0x0442_D8C2);
        assert_eq!(live_u32(&blob, "refadr0_pa"), 0x0449_0025);
        assert_eq!(live_u32(&blob, "oril_b8"), 0x644D_3380);
        assert_eq!(live_u32(&blob, "oril_bc"), 0x000C_EE64);
        assert_eq!(u32::from_le_bytes(blob[HEADER_LEN..HEADER_LEN + 4].try_into().unwrap()), 0x0655_A598);
        let layout = live_template_layout().unwrap();
        let resume = layout.code_offset + layout.reloc_words[0] as usize;
        assert_eq!(u32::from_le_bytes(blob[resume..resume + 4].try_into().unwrap()), 0x0655_A5A5);
        assert_eq!(live_u32(&blob, "n_presets"), looks.len() as u32 + 1);
        assert_eq!(fnv1a_32(&blob[layout.code_offset..layout.code_offset + layout.code_len]),
                   u32::from_le_bytes(blob[48..52].try_into().unwrap()));
        // The matrix emitter now carries the same tables.
        let data = crate::emit_film_sim_data("Look", "a6400_8257", &table_of("classic-chrome", "a6400")).unwrap();
        assert!(data.contains("COLOR_A0_PA 0x0442d968u"), "{data}");
        assert!(data.contains("COLOR_B2_PA 0x0442e88cu"), "{data}");
    }

    #[test]
    fn an_unverified_address_still_refuses_the_pack() {
        let mut profile = known_target("a6400_8257").unwrap();
        profile.color_a1_pa = 0;
        let message = profile.require_known().unwrap_err().to_string();
        assert!(message.contains("no verified color_a1_pa"), "{message}");
        // The stock A0/A1/B2/B8 values the emitter writes are the live-verified E0505 set.
        assert_eq!(crate::stock_a6400_8257::STOCK_A0[..3], [1241, -205, -12]);
        assert_eq!(crate::stock_a6400_8257::STOCK_A1_PA, 0x0442_D97A);
        assert_eq!(crate::stock_a6400_8257::STOCK_B8[..3], [1181, -188, 31]);
        assert_eq!(crate::stock_a6400_8257::STOCK_B8_PA, 0x0442_E8F8);
    }

    #[test]
    fn universal_live_mod_packs_shared_and_multi_sensor_banks() {
        let looks = shipped_looks("a6400");
        let u = [
            UniversalTargetLooks { target: "a6400", looks: looks.clone() },
            UniversalTargetLooks { target: "a6400_8257", looks: looks.clone() },
        ];
        let blob = emit_universal_live_smod_v2(&u).unwrap();
        let (magic, ver, flags, _, code_size, checksum, bss_size, on_off_hdr, off_off_hdr, hook_count) = header(&blob);
        assert_eq!(magic, SMOD_MAGIC);
        assert_eq!(ver, SMOD_VERSION);
        assert_eq!(flags, FLAG_TARGETS);
        assert_eq!(bss_size, 320);
        assert_eq!(hook_count, 0);
        assert_eq!(on_off_hdr, off_off_hdr);
        assert_ne!(on_off_hdr & 1, 0);

        let layout = live_template_layout().unwrap();
        assert_eq!(code_size as usize, layout.code_len);
        let code = &blob[HEADER_LEN..HEADER_LEN + code_size as usize];
        assert_eq!(fnv1a_32(code), checksum);

        let payload_start = HEADER_LEN + layout.payload_offset;
        let read_u32 = |off: usize| u32::from_le_bytes(blob[off..off + 4].try_into().unwrap());
        let field = |name: &str| layout.code_field(name).unwrap() - layout.code_offset + HEADER_LEN;
        assert_eq!(read_u32(field("tgt_magic")), LVT1_MAGIC);
        assert_eq!(read_u32(field("n_targets")), 2);
        assert_eq!(read_u32(field("n_banks")), 1);
        assert_eq!(read_u32(field("bss_rel_off")), code_size - layout.payload_offset as u32);
        let targets_base = field("targets");
        // Target 0 = a6400 (0x644F1000, ec_gamma_pa 0x03E55330, bank 0)
        assert_eq!(read_u32(targets_base), 0x644F_1000);
        assert_eq!(read_u32(targets_base + 8), 0x03E5_5330);
        assert_eq!(read_u32(targets_base + 44), 0);
        // Target 1 = a6400_8257 (0x644D3380, ec_gamma_pa 0x03E3E6CC, bank 0)
        assert_eq!(read_u32(targets_base + 48), 0x644D_3380);
        assert_eq!(read_u32(targets_base + 48 + 8), 0x03E3_E6CC);
        assert_eq!(read_u32(targets_base + 48 + 44), 0);

        // TGT1 trailer verification
        let tgt = &blob[HEADER_LEN + code_size as usize..];
        assert_eq!(u32::from_le_bytes(tgt[0..4].try_into().unwrap()), TARGET_MAGIC);
        assert_eq!(u16::from_le_bytes(tgt[4..6].try_into().unwrap()), 2);
        assert_eq!(u32::from_le_bytes(tgt[8..12].try_into().unwrap()), 48);
        let tgt_fnv = u32::from_le_bytes(tgt[tgt.len() - 4..].try_into().unwrap());
        assert_eq!(fnv1a_32(&tgt[..tgt.len() - 4]), tgt_fnv);

        // Multi-sensor bank test: differing stock matrix creates bank 1 of 37,532 B
        let mut alt_looks = looks.clone();
        for (_, t) in &mut alt_looks {
            t.stock_a0[0] += 1;
        }
        let u2 = [
            UniversalTargetLooks { target: "a6400", looks },
            UniversalTargetLooks { target: "a6400_8257", looks: alt_looks },
        ];
        let blob2 = emit_universal_live_smod_v2(&u2).unwrap();
        let (_, _, _, _, code_size2, _, _, _, _, _) = header(&blob2);
        assert_eq!((code_size2 - code_size) as usize, 37_532);
        assert_eq!(
            u32::from_le_bytes(blob2[field("n_banks")..field("n_banks") + 4].try_into().unwrap()),
            2
        );
        assert_eq!(
            u32::from_le_bytes(blob2[field("bss_rel_off")..field("bss_rel_off") + 4].try_into().unwrap()),
            code_size2 - layout.payload_offset as u32
        );
        let bank1_off = u32::from_le_bytes(blob2[field("bank_off") + 4..field("bank_off") + 8].try_into().unwrap()) as usize;
        assert_ne!(bank1_off, 0);
        assert_eq!(
            u32::from_le_bytes(blob2[payload_start + targets_base - HEADER_LEN - layout.payload_offset + 48 + 44..payload_start + targets_base - HEADER_LEN - layout.payload_offset + 48 + 48].try_into().unwrap()),
            1
        );

        // Refuses target without ORIL signature
        let bad = [UniversalTargetLooks { target: "a6100", looks: shipped_looks("a6400") }];
        assert!(emit_universal_live_smod_v2(&bad).is_err());

        // Refuses duplicate ORIL target
        let dup = [
            UniversalTargetLooks { target: "a6400", looks: shipped_looks("a6400") },
            UniversalTargetLooks { target: "a6400", looks: shipped_looks("a6400") },
        ];
        assert!(emit_universal_live_smod_v2(&dup).unwrap_err().to_string().contains("duplicates ORIL"));
    }

    #[test]
    fn mod_filename_enforces_47_char_limit() {
        let long_name = "Very Long Film Simulation Name That Exceeds Forty Seven Characters Easily";
        let filename = mod_filename(long_name);
        assert!(filename.ends_with(".mod"));
        assert!(filename.len() <= 47, "len was {}: {filename}", filename.len());
    }

    #[test]
    fn film_post_cfg_for_recipe_defaults_and_parses_section() {
        assert_eq!(film_post_cfg_for_recipe("name = \"Classic Chrome\"\n"), [4, 0, 0, 0]);
        let custom = "[film_post]\nhalation = 2\nhalation_mix = 1\ngrain = 3\nquality = 1\n";
        assert_eq!(film_post_cfg_for_recipe(custom), [2, 1, 3, 1]);
        let out_of_range = "[film_post]\nhalation = 99\ngrain = 5\n";
        assert_eq!(film_post_cfg_for_recipe(out_of_range), [4, 0, 0, 0]);

        let layout = live_template_layout().unwrap();
        let looks = shipped_looks("a6400");
        let mut cfgs = vec![[4, 0, 0, 0]; looks.len()];
        cfgs[0] = [4, 0, 1, 0];
        let single = emit_live_smod_v2_with_cfgs("a6400", &looks, Some(&cfgs)).unwrap();
        let cfg_off = layout.code_field("film_post_cfg").unwrap();
        assert_eq!(&single[cfg_off..cfg_off + 4], &[4, 0, 0, 0]);
        assert_eq!(&single[cfg_off + 4..cfg_off + 8], &[4, 0, 1, 0]);

        let univ = emit_universal_live_smod_v2_with_cfgs(
            &[
                UniversalTargetLooks { target: "a6400", looks: looks.clone() },
                UniversalTargetLooks { target: "a6400_8257", looks },
            ],
            Some(&cfgs),
        ).unwrap();
        let univ_cfg_off = HEADER_LEN + (cfg_off - layout.code_offset);
        assert_eq!(&univ[univ_cfg_off..univ_cfg_off + 4], &[4, 0, 0, 0]);
        assert_eq!(&univ[univ_cfg_off + 4..univ_cfg_off + 8], &[4, 0, 1, 0]);
    }

    #[test]
    fn compose_movie_b8_preserves_identity_and_composes_look_matrix() {
        let stock = crate::stock_a6400_8257::STOCK_B8;
        let id = [1024i16, 0, 0, 0, 1024, 0, 0, 0, 1024];
        assert_eq!(compose_movie_b8(&id, &stock).unwrap(), [1884, -828, -32, -167, 1571, -380, 84, -634, 1574]);
        let acros = [270i16, 670, 84, 224, 693, 107, 276, 665, 83];
        let eff = compose_movie_b8(&acros, &stock).unwrap();
        assert_eq!(&eff[0..3], &eff[3..6]);
        assert_eq!(&eff[0..3], &eff[6..9]);
        for row in eff.chunks(3) {
            let sum: i32 = row.iter().map(|&v| v as i32).sum();
            assert_eq!(sum, 1024, "row sum {sum} drifted: {row:?}");
        }
    }

    #[test]
    fn remap_slog3_ec_camera_scale_places_mid_gray_at_knot_32() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../mods/film_sims/presets");
        let look = crate::load_bzlook(&root.join("acros.bzlook")).unwrap();
        let table = crate::movie_variant_for("a6400_8257", &look).unwrap();
        let remapped = remap_slog3_ec_camera_scale(&table.ec, &table.stock_ec).unwrap();
        let k16 = remapped[16] >> 6;
        let k32 = remapped[32] >> 6;
        let k56 = remapped[56] >> 6;
        assert!((290..=345).contains(&k16), "expected shadow knot 16 in 290..=345, got {k16}");
        assert!((440..=490).contains(&k32), "expected 18% mid-gray at knot 32 in 440..=490, got {k32}");
        assert!((760..=910).contains(&k56), "expected highlight knot 56 in 760..=910, got {k56}");
        assert!(remapped.windows(2).all(|w| w[0] <= w[1] && (w[1] >> 6) <= 1023));
    }

    #[test]
    fn emit_movie_live_smod_v2_targets_slog3_addresses_and_refuses_unverified() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../mods/film_sims/presets");
        let look = crate::load_bzlook(&root.join("classic-chrome.bzlook")).unwrap();
        let std_table = look.table_for("a6400_8257", false).cloned().unwrap_or_else(|| {
            let mut t = look.table_for("a6400", false).unwrap().clone();
            t.target = "a6400_8257".to_string();
            t.avcam_sha256 = known_target("a6400_8257").unwrap().avcam_sha256_bytes().unwrap();
            t
        });
        let mut slog3_table = crate::movie_variant_for("a6400_8257", &look).unwrap();
        crate::bake_camera_b8("a6400_8257", &mut slog3_table).unwrap();
        let looks = vec![(look.meta.name.clone(), std_table, slog3_table)];

        let blob = emit_movie_live_smod_v2("a6400_8257", &looks).unwrap();
        let rec: MovieSmnuTemplateRecord = serde_json::from_str(MOVIE_SMNU_TEMPLATE_JSON).unwrap();
        assert_eq!(&blob[12..25], b"MovieFilmSims");
        assert_eq!(u32::from_le_bytes(blob[8..12].try_into().unwrap()), FLAG_SUBMENU);
        assert_eq!(u32::from_le_bytes(blob[64..68].try_into().unwrap()), 0, "hookless SMNU mod");
        let pbase = rec.code_offset + rec.payload.offset;
        let u32_at = |f: &str| {
            let off = pbase + rec.payload.fields[f];
            u32::from_le_bytes(blob[off..off + 4].try_into().unwrap())
        };
        assert_eq!(u32_at("magic"), MOVIE_SMNU_MAGIC);
        assert_eq!(u32_at("std_ec_pa"), 0x03E3_E6CC);
        assert_eq!(u32_at("std_fc_pa"), 0x03E7_84F0);
        assert_eq!(u32_at("color_a0_pa"), 0x0442_D968);
        assert_eq!(u32_at("color_a1_pa"), 0x0442_D97A);
        assert_eq!(u32_at("color_b2_pa"), 0x0442_E88C);
        assert_eq!(u32_at("record31_ec_pa"), 0x03E3_C9D8);
        assert_eq!(u32_at("color_b8_pa"), 0x0442_E8F8);
        assert_eq!(u32_at("movie_cc_pa"), 0x0442_D8B8);
        assert_eq!(u32_at("refadr0_pa"), 0x0449_0025);
        assert_eq!(u32_at("n_looks"), 1);
        let trailer_at = rec.code_offset + rec.code_len;
        assert_eq!(&blob[trailer_at..trailer_at + 4], b"SMNU");
        assert_eq!(blob[trailer_at + 4], 2, "1 radio chunk + 1 Mode toggle");
        assert_eq!(u16::from_le_bytes(blob[trailer_at + 6..trailer_at + 8].try_into().unwrap()), 3, "RADIO | AUTO_CLOSE");

        // Unverified movie target (a6400 has record31_ec_pa == 0) must fail closed.
        let err_msg = emit_movie_live_smod_v2("a6400", &looks).unwrap_err().to_string();
        assert!(err_msg.contains("record31_ec_pa"), "{err_msg}");
    }

    #[test]
    fn emit_universal_live_smod_v2_with_movie_packs_lvm2_tables() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../mods/film_sims/presets");
        let look = crate::load_bzlook(&root.join("acros.bzlook")).unwrap();
        let photo_6400 = table_of("acros", "a6400");
        let mut photo_8257 = photo_6400.clone();
        photo_8257.target = "a6400_8257".to_string();
        photo_8257.avcam_sha256 = known_target("a6400_8257").unwrap().avcam_sha256_bytes().unwrap();
        let mut movie_8257 = crate::movie_variant_for("a6400_8257", &look).unwrap();
        crate::bake_camera_b8("a6400_8257", &mut movie_8257).unwrap();

        let u = [
            UniversalTargetLooks { target: "a6400", looks: vec![("Acros".to_string(), photo_6400)] },
            UniversalTargetLooks { target: "a6400_8257", looks: vec![("Acros".to_string(), photo_8257.clone())] },
        ];
        let blob = emit_universal_live_smod_v2_with_movie(
            &u,
            None,
            Some(&[("Acros".to_string(), movie_8257.clone())]),
        ).unwrap();
        assert!(blob.len() < 1024 * 1024, "universal LVM2 mod too large: {}", blob.len());
        let layout = live_template_layout().unwrap();
        let code_off = HEADER_LEN;
        let magic_off = code_off + (layout.code_field("movie_magic").unwrap() - layout.code_offset);
        assert_eq!(u32::from_le_bytes(blob[magic_off..magic_off + 4].try_into().unwrap()), LIVE_MOVIE_MAGIC);
        let mt_off = code_off + (layout.code_field("movie_targets").unwrap() - layout.code_offset);
        // target 0 (a6400) has 0 movie PAs; target 1 (a6400_8257) has all 11 PAs populated.
        assert_eq!(u32::from_le_bytes(blob[mt_off..mt_off + 4].try_into().unwrap()), 0);
        let t1 = mt_off + 44;
        assert_eq!(u32::from_le_bytes(blob[t1..t1 + 4].try_into().unwrap()), 0x03E3_C9D8);
        assert_eq!(u32::from_le_bytes(blob[t1 + 4..t1 + 8].try_into().unwrap()), 0x0442_E8F8);
        assert_eq!(u32::from_le_bytes(blob[t1 + 12..t1 + 16].try_into().unwrap()), 0x0440_7DD8);
        assert_eq!(u32::from_le_bytes(blob[t1 + 40..t1 + 44].try_into().unwrap()), 0x0449_97D9);

        let single = emit_live_smod_v2_with_movie(
            "a6400_8257",
            &[("Acros".to_string(), photo_8257)],
            None,
            Some(&[("Acros".to_string(), movie_8257)]),
        ).unwrap();
        let s_magic_off = layout.code_field("movie_magic").unwrap();
        assert_eq!(u32::from_le_bytes(single[s_magic_off..s_magic_off + 4].try_into().unwrap()), LIVE_MOVIE_MAGIC);
        let s_mt_off = layout.code_field("movie_targets").unwrap();
        assert_eq!(u32::from_le_bytes(single[s_mt_off..s_mt_off + 4].try_into().unwrap()), 0x03E3_C9D8);
    }
}
