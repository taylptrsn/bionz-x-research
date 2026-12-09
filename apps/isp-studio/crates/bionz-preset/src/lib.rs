//! Universal preset container and the legacy A6LT v1 packer.

use std::fs::File;
use std::io::{Cursor, Read, Write};
use std::path::Path;

use bionz_core::{pack_esram_words, OraclePreset, Profile};
use serde::Deserialize;
use thiserror::Error;

pub const A6LT_MAGIC: &[u8; 4] = b"A6LT";
pub const BZLK_MAGIC: &[u8; 4] = b"BZLK";

/// Pure-Rust `SMOD v2` emitter: turns compiled tables into a `.mod` for `<SD>:\mods\` without a
/// compiler, WSL or Python on the user's machine.
pub mod smod_v2;
pub use smod_v2::{
    compose_movie_b8, emit_live_smod_v2, emit_live_smod_v2_with_cfgs, emit_live_smod_v2_with_movie,
    emit_movie_live_smod_v2, emit_smod_v2, emit_universal_live_smod_v2,
    emit_universal_live_smod_v2_with_cfgs, emit_universal_live_smod_v2_with_movie,
    film_post_cfg_for_recipe, live_template_layout, mod_filename, remap_slog3_ec_camera_scale,
    template_layout, UniversalTargetLooks,
};
/// redlamp `RecipeChart` v2 five-gate look linter (see `look_lint.rs`).
pub mod look_lint;
/// Stock tables extracted from the hash-verified ILCE-6400 2.00 `av-cam.bin`
/// (`apps/lut-converter/tools/emit_stock_rs.py`).
pub mod stock_a6400;
/// Stock tables extracted from the packaged ILCE-6400 8.2.5.7 `av-cam.bin`
/// (`tools/research/emit_stock_rs_8257.py`).
pub mod stock_a6400_8257;
/// Stock tables extracted from the ILCE-7C Ver.2.03 `av-cam.bin` and live LIRO dumps
/// (`tools/research/emit_stock_rs_a7c_203.py`).
pub mod stock_a7c_203;
/// Stock tables extracted from the ILCE-7M3 Ver.4.04 `av-cam.bin` and live LIRO dumps
/// (`tools/research/emit_stock_rs_a7m3_404.py`). Note: EC tables are `u16[96]`.
pub mod stock_a7m3_404;
const FLAG_PERM_VERIFIED: u32 = 1;
const FLAG_SYNTHETIC_STOCK: u32 = 1;
/// In-memory flag indicating `CompiledTables` has already been fitted directly in hardware `PP8`
/// (`Linear -> B8 -> Record-31 EC -> RefAdr`) order, bypassing `compose_movie_b8` / `remap_slog3_ec_camera_scale`.
pub const FLAG_PP8_HW_DIRECT: u32 = 0x0010;

#[derive(Debug, Error)]
pub enum PresetError {
    #[error("{0}")]
    Message(String),
    #[error(transparent)]
    Io(#[from] std::io::Error),
}

pub type Result<T> = std::result::Result<T, PresetError>;

fn err(msg: impl Into<String>) -> PresetError {
    PresetError::Message(msg.into())
}

#[derive(Clone, Debug)]
pub struct CompiledTables {
    pub target: String,
    pub avcam_sha256: [u8; 32],
    pub flags: u32,
    pub lut_level: u16,
    pub ec: Vec<u32>,
    pub fc: Vec<u16>,
    pub a0: Vec<i16>,
    pub a1: Vec<i16>,
    pub b2: Vec<i16>,
    pub refadr: Vec<u8>,
    pub stock_ec: Vec<u32>,
    pub stock_fc: Vec<u16>,
    pub stock_a0: Vec<i16>,
    pub stock_a1: Vec<i16>,
    pub stock_b2: Vec<i16>,
    /// BZLK v2 extension: a Color Mode base matrix (stage 6, for example Movie entry B8) and its stock.
    pub base_matrix: Option<Vec<i16>>,
    pub stock_base_matrix: Option<Vec<i16>>,
    /// BZLK v2 extension: subdivision exponents of the EC record the `ec` table belongs to.
    pub ec_exponents: Option<[u8; 9]>,
}

/// Marker of the optional v2 extension block written after the stock tables.
const BZX2_MAGIC: &[u8; 4] = b"BZX2";
const EXT_BASE: u32 = 1;
const EXT_STOCK_BASE: u32 = 2;
const EXT_EC_EXP: u32 = 4;

impl CompiledTables {
    /// True when the stock tables were not taken from a hash-identified `av-cam.bin`
    /// (synthetic flag set, or no av-cam digest recorded).
    pub fn has_synthetic_stock(&self) -> bool {
        self.flags & FLAG_SYNTHETIC_STOCK != 0 || self.avcam_sha256 == [0u8; 32]
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct LookMeta {
    pub name: String,
    #[serde(default)]
    pub author: String,
    #[serde(default = "one")]
    pub version: u32,
    #[serde(default)]
    pub uuid: String,
    #[serde(default)]
    pub intent_kind: String,
    #[serde(default)]
    pub tags: Vec<String>,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub created_with: String,
    #[serde(default)]
    pub cube_sha256: String,
    /// Gate names this look may violate, for example `["neutral-axis", "skin-hue"]` on a B&W or
    /// Sepia recipe. Empty means every gate is enforced (default deny).
    #[serde(default)]
    pub lint_waivers: Vec<String>,
}

fn one() -> u32 {
    1
}

#[derive(Clone, Debug)]
pub struct Bzlook {
    pub meta: LookMeta,
    pub recipe_toml: String,
    pub compiled: Vec<(String, CompiledTables)>,
    /// Optional Movie variant (`compiled/<target>_movie.bin`). Missing on older presets; the app
    /// then falls back to the Photo table in the Movie EC chain.
    pub compiled_movie: Vec<(String, CompiledTables)>,
    pub report_json: Vec<(String, String)>,
    pub thumb_png: Vec<u8>,
    /// Spatial tables stored under `spatial/<name>`, for example `dcv_psf_table_movie_bayer.bin`.
    /// They are parsed and validated by `bionz_core::spatial` when used.
    pub spatial: Vec<(String, Vec<u8>)>,
}

pub fn pack_a6lt(preset: &OraclePreset, profile: &Profile) -> Result<Vec<u8>> {
    if preset.gamma.len() != profile.gamma_size {
        return Err(err("gamma length does not match the profile"));
    }
    if preset.delta.len() != profile.n_nodes() * 3 {
        return Err(err("delta length does not match the profile"));
    }
    for value in &preset.delta {
        if !(-64..64).contains(value) {
            return Err(err("delta entries must be signed 7-bit integers"));
        }
    }
    let mut payload = Vec::new();
    for value in &preset.gamma {
        payload.extend(value.to_le_bytes());
    }
    for value in &preset.matrix {
        payload.extend(value.to_le_bytes());
    }
    payload.extend([0, 0]);
    for word in pack_esram_words(&preset.delta, &profile.permutation) {
        payload.extend(word.to_le_bytes());
    }
    let [ny, ncb, ncr] = profile.grid();
    let flags = if profile.permutation_verified { FLAG_PERM_VERIFIED } else { 0 };
    let crc = crc32fast::hash(&payload);
    let mut out = Vec::with_capacity(32 + payload.len());
    out.extend(A6LT_MAGIC);
    out.extend(1u16.to_le_bytes());
    out.extend(32u16.to_le_bytes());
    out.extend(flags.to_le_bytes());
    out.extend((profile.gamma_size as u16).to_le_bytes());
    out.extend((profile.gamma_max_val as u16).to_le_bytes());
    out.extend((profile.matrix_q as u16).to_le_bytes());
    out.push(ny as u8);
    out.push(ncb as u8);
    out.push(ncr as u8);
    out.push(0);
    out.extend((payload.len() as u32).to_le_bytes());
    out.extend(crc.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.extend(payload);
    Ok(out)
}

pub fn unpack_a6lt(buf: &[u8], profile: &Profile) -> Result<OraclePreset> {
    if buf.len() < 32 || &buf[0..4] != A6LT_MAGIC {
        return Err(err("not an A6LT v1 preset"));
    }
    let ver = u16::from_le_bytes([buf[4], buf[5]]);
    let hsz = u16::from_le_bytes([buf[6], buf[7]]) as usize;
    let flags = u32::from_le_bytes(buf[8..12].try_into().unwrap());
    if ver != 1 || hsz != 32 || buf.len() < hsz {
        return Err(err("invalid A6LT header"));
    }
    let gs_hdr = u16::from_le_bytes([buf[12], buf[13]]) as usize;
    let grid_hdr = [buf[18] as usize, buf[19] as usize, buf[20] as usize];
    if gs_hdr != profile.gamma_size || grid_hdr != profile.grid() {
        return Err(err("A6LT profile dimensions do not match target profile"));
    }
    if profile.permutation_verified && flags & FLAG_PERM_VERIFIED == 0 {
        return Err(err("legacy unverified ordering: supply the profile used to write this preset"));
    }
    let plen = u32::from_le_bytes(buf[22..26].try_into().unwrap()) as usize;
    let expected_plen = profile.gamma_size * 2 + 20 + profile.n_nodes() * 4;
    if plen != expected_plen || buf.len() != hsz + plen {
        return Err(err("invalid preset size"));
    }
    let crc = u32::from_le_bytes(buf[26..30].try_into().unwrap());
    let payload = &buf[hsz..hsz + plen];
    if crc32fast::hash(payload) != crc {
        return Err(err("preset truncated or CRC mismatch"));
    }
    let gs = profile.gamma_size;
    let gamma = (0..gs)
        .map(|i| u16::from_le_bytes([payload[i * 2], payload[i * 2 + 1]]))
        .collect();
    let o = gs * 2;
    let mut matrix = [0i16; 9];
    for i in 0..9 {
        matrix[i] = i16::from_le_bytes([payload[o + i * 2], payload[o + i * 2 + 1]]);
    }
    let words_off = o + 20;
    let mut natural = vec![0u32; profile.n_nodes()];
    let words: Vec<u32> = (0..profile.n_nodes())
        .map(|i| {
            let p = words_off + i * 4;
            u32::from_le_bytes(payload[p..p + 4].try_into().unwrap())
        })
        .collect();
    for (slot, &node) in profile.permutation.iter().enumerate() {
        natural[node] = words[slot];
    }
    let delta = natural
        .into_iter()
        .flat_map(|w| {
            [sx7((w >> 16) as u8), sx7((w >> 8) as u8), sx7(w as u8)]
        })
        .collect();
    Ok(OraclePreset { gamma, matrix, delta })
}

fn sx7(v: u8) -> i8 {
    let v = v & 0x7f;
    (if v & 0x40 != 0 { v as i16 - 128 } else { v as i16 }) as i8
}

fn push_i16_matrix9(out: &mut Vec<u8>, m: &[i16]) {
    let mut fixed = [0i16; 9];
    for (dst, src) in fixed.iter_mut().zip(m.iter().take(9)) {
        *dst = *src;
    }
    push_i16s(out, &fixed);
}

pub fn encode_compiled(table: &CompiledTables) -> Vec<u8> {
    let mut key = [0u8; 32];
    let bytes = table.target.as_bytes();
    key[..bytes.len().min(32)].copy_from_slice(&bytes[..bytes.len().min(32)]);
    let mut payload = Vec::new();
    payload.extend(BZLK_MAGIC);
    payload.extend(1u16.to_le_bytes());
    payload.extend(key);
    payload.extend(table.avcam_sha256);
    payload.extend(table.flags.to_le_bytes());
    payload.extend(table.lut_level.to_le_bytes());
    push_u32s(&mut payload, &table.ec);
    push_u16s(&mut payload, &table.fc);
    push_i16s(&mut payload, &table.a0);
    push_i16s(&mut payload, &table.a1);
    push_i16s(&mut payload, &table.b2);
    payload.extend(&table.refadr);
    push_u32s(&mut payload, &table.stock_ec);
    push_u16s(&mut payload, &table.stock_fc);
    push_i16s(&mut payload, &table.stock_a0);
    push_i16s(&mut payload, &table.stock_a1);
    push_i16s(&mut payload, &table.stock_b2);
    let mut mask = 0u32;
    let mut ext = Vec::new();
    if let Some(m) = &table.base_matrix {
        mask |= EXT_BASE;
        push_i16_matrix9(&mut ext, m);
    }
    if let Some(m) = &table.stock_base_matrix {
        mask |= EXT_STOCK_BASE;
        push_i16_matrix9(&mut ext, m);
    }
    if let Some(e) = &table.ec_exponents {
        mask |= EXT_EC_EXP;
        ext.extend_from_slice(e);
    }
    if mask != 0 {
        payload[4..6].copy_from_slice(&2u16.to_le_bytes());
        payload.extend(BZX2_MAGIC);
        payload.extend(mask.to_le_bytes());
        payload.extend(ext);
    }
    let crc = crc32fast::hash(&payload);
    payload.extend(crc.to_le_bytes());
    payload
}

pub fn decode_compiled(buf: &[u8]) -> Result<CompiledTables> {
    if buf.len() < 8 || &buf[0..4] != BZLK_MAGIC {
        return Err(err("not a BZLK table"));
    }
    let crc_pos = buf.len() - 4;
    let crc = u32::from_le_bytes(buf[crc_pos..].try_into().unwrap());
    if crc32fast::hash(&buf[..crc_pos]) != crc {
        return Err(err("BZLK CRC mismatch"));
    }
    let mut c = Cursor::new(&buf[..crc_pos]);
    let mut magic = [0u8; 4];
    c.read_exact(&mut magic)?;
    let _ver = read_u16(&mut c)?;
    let mut key = [0u8; 32];
    c.read_exact(&mut key)?;
    let mut sha = [0u8; 32];
    c.read_exact(&mut sha)?;
    let flags = read_u32(&mut c)?;
    let lut_level = read_u16(&mut c)?;
    let ec = read_u32s(&mut c, 96)?;
    let fc = read_u16s(&mut c, 96)?;
    let a0 = read_i16s(&mut c, 9)?;
    let a1 = read_i16s(&mut c, 9)?;
    let b2 = read_i16s(&mut c, 9)?;
    let mut refadr = vec![0u8; 1215];
    c.read_exact(&mut refadr)?;
    let stock_ec = read_u32s(&mut c, 96)?;
    let stock_fc = read_u16s(&mut c, 96)?;
    let stock_a0 = read_i16s(&mut c, 9)?;
    let stock_a1 = read_i16s(&mut c, 9)?;
    let stock_b2 = read_i16s(&mut c, 9)?;
    let target = String::from_utf8_lossy(&key).trim_end_matches('\0').to_string();
    let (mut base_matrix, mut stock_base_matrix, mut ec_exponents) = (None, None, None);
    let mut magic = [0u8; 4];
    let rem = (crc_pos as u64).saturating_sub(c.position());
    if rem > 0 {
        if rem < 4 {
            return Err(err("trailing bytes after the BZLK stock tables"));
        }
        c.read_exact(&mut magic)?;
        if &magic != BZX2_MAGIC {
            return Err(err("unknown data after the BZLK stock tables"));
        }
        let mask = read_u32(&mut c)?;
        if mask & EXT_BASE != 0 {
            base_matrix = Some(read_i16s(&mut c, 9)?);
        }
        if mask & EXT_STOCK_BASE != 0 {
            stock_base_matrix = Some(read_i16s(&mut c, 9)?);
        }
        if mask & EXT_EC_EXP != 0 {
            let mut e = [0u8; 9];
            c.read_exact(&mut e)?;
            if bionz_core::ec_knot_positions(&e).is_none() {
                return Err(err("EC exponents do not give 96 knots"));
            }
            ec_exponents = Some(e);
        }
        if c.position() != crc_pos as u64 {
            return Err(err("trailing bytes after BZX2 extension"));
        }
    }
    let _ = FLAG_SYNTHETIC_STOCK;
    Ok(CompiledTables {
        base_matrix,
        stock_base_matrix,
        ec_exponents,
        target,
        avcam_sha256: sha,
        flags,
        lut_level,
        ec,
        fc,
        a0,
        a1,
        b2,
        refadr,
        stock_ec,
        stock_fc,
        stock_a0,
        stock_a1,
        stock_b2,
    })
}

fn push_u32s(out: &mut Vec<u8>, values: &[u32]) {
    for v in values {
        out.extend(v.to_le_bytes());
    }
}
fn push_u16s(out: &mut Vec<u8>, values: &[u16]) {
    for v in values {
        out.extend(v.to_le_bytes());
    }
}
fn push_i16s(out: &mut Vec<u8>, values: &[i16]) {
    for v in values {
        out.extend(v.to_le_bytes());
    }
}
fn read_u16(c: &mut Cursor<&[u8]>) -> Result<u16> {
    let mut b = [0u8; 2];
    c.read_exact(&mut b)?;
    Ok(u16::from_le_bytes(b))
}
fn read_u32(c: &mut Cursor<&[u8]>) -> Result<u32> {
    let mut b = [0u8; 4];
    c.read_exact(&mut b)?;
    Ok(u32::from_le_bytes(b))
}
fn read_u32s(c: &mut Cursor<&[u8]>, n: usize) -> Result<Vec<u32>> {
    (0..n).map(|_| read_u32(c)).collect()
}
fn read_u16s(c: &mut Cursor<&[u8]>, n: usize) -> Result<Vec<u16>> {
    (0..n).map(|_| read_u16(c)).collect()
}
fn read_i16s(c: &mut Cursor<&[u8]>, n: usize) -> Result<Vec<i16>> {
    (0..n)
        .map(|_| {
            let mut b = [0u8; 2];
            c.read_exact(&mut b)?;
            Ok(i16::from_le_bytes(b))
        })
        .collect()
}

pub fn load_bzlook(path: &Path) -> Result<Bzlook> {
    let data = std::fs::read(path)?;
    load_bzlook_bytes(&data)
}

/// Parse a `.bzlook` container held in memory. The portable app embeds its presets with
/// `include_bytes!` and has no file beside the executable to open.
pub fn load_bzlook_bytes(data: &[u8]) -> Result<Bzlook> {
    let mut zip = zip::ZipArchive::new(Cursor::new(data)).map_err(|e| err(e.to_string()))?;
    let mut meta_text = String::new();
    zip.by_name("look.toml").map_err(|e| err(e.to_string()))?.read_to_string(&mut meta_text)?;
    let meta: LookMeta = toml::from_str(&meta_text).map_err(|e| err(e.to_string()))?;
    let mut recipe_toml = String::new();
    if zip.by_name("intent/recipe.toml").is_ok() {
        zip.by_name("intent/recipe.toml").unwrap().read_to_string(&mut recipe_toml)?;
    }
    let mut compiled = Vec::new();
    let mut compiled_movie = Vec::new();
    let mut report_json = Vec::new();
    let names: Vec<String> = zip.file_names().map(|s| s.to_string()).collect();
    for name in names {
        if name.starts_with("compiled/") && name.ends_with(".bin") {
            let mut bytes = Vec::new();
            zip.by_name(&name).unwrap().read_to_end(&mut bytes)?;
            let key = name.trim_start_matches("compiled/").trim_end_matches(".bin").to_string();
            if let Some(target) = key.strip_suffix("_movie") {
                compiled_movie.push((target.to_string(), decode_compiled(&bytes)?));
            } else {
                compiled.push((key, decode_compiled(&bytes)?));
            }
        } else if name.starts_with("compiled/") && name.ends_with(".json") {
            let mut text = String::new();
            zip.by_name(&name).unwrap().read_to_string(&mut text)?;
            let key = name.trim_start_matches("compiled/").trim_end_matches(".json").to_string();
            report_json.push((key, text));
        }
    }
    let mut spatial = Vec::new();
    let names: Vec<String> = zip.file_names().map(|s| s.to_string()).collect();
    for name in names {
        if let Some(file_name) = name.strip_prefix("spatial/") {
            if file_name.is_empty() || file_name.contains('/') {
                continue;
            }
            let mut bytes = Vec::new();
            zip.by_name(&name).unwrap().read_to_end(&mut bytes)?;
            spatial.push((file_name.to_string(), bytes));
        }
    }
    spatial.sort_by(|a, b| a.0.cmp(&b.0));
    let mut thumb_png = Vec::new();
    if let Ok(mut file) = zip.by_name("thumb.png") {
        file.read_to_end(&mut thumb_png)?;
    }
    Ok(Bzlook { meta, recipe_toml, compiled, compiled_movie, report_json, thumb_png, spatial })
}

pub fn store_bzlook(path: &Path, look: &Bzlook) -> Result<()> {
    if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent)?;
    }
    let file = File::create(path)?;
    let mut zip = zip::ZipWriter::new(file);
    let opts = zip::write::SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
    zip.start_file("look.toml", opts).map_err(|e| err(e.to_string()))?;
    zip.write_all(toml_from_meta(&look.meta).as_bytes())?;
    if !look.recipe_toml.is_empty() {
        zip.start_file("intent/recipe.toml", opts).map_err(|e| err(e.to_string()))?;
        zip.write_all(look.recipe_toml.as_bytes())?;
    }
    for (key, table) in &look.compiled {
        zip.start_file(format!("compiled/{key}.bin"), opts).map_err(|e| err(e.to_string()))?;
        zip.write_all(&encode_compiled(table))?;
        if let Some((_, report)) = look.report_json.iter().find(|(k, _)| k == key) {
            zip.start_file(format!("compiled/{key}.json"), opts).map_err(|e| err(e.to_string()))?;
            zip.write_all(report.as_bytes())?;
        }
    }
    for (key, table) in &look.compiled_movie {
        zip.start_file(format!("compiled/{key}_movie.bin"), opts).map_err(|e| err(e.to_string()))?;
        zip.write_all(&encode_compiled(table))?;
        if let Some((_, report)) = look.report_json.iter().find(|(k, _)| k == &format!("{key}_movie")) {
            zip.start_file(format!("compiled/{key}_movie.json"), opts).map_err(|e| err(e.to_string()))?;
            zip.write_all(report.as_bytes())?;
        }
    }
    for (name, bytes) in &look.spatial {
        if name.is_empty() || name.contains('/') || name.contains('\\') {
            return Err(err(format!("invalid spatial table name {name:?}")));
        }
        zip.start_file(format!("spatial/{name}"), opts).map_err(|e| err(e.to_string()))?;
        zip.write_all(bytes)?;
    }
    if !look.thumb_png.is_empty() {
        zip.start_file("thumb.png", opts).map_err(|e| err(e.to_string()))?;
        zip.write_all(&look.thumb_png)?;
    }
    zip.finish().map_err(|e| err(e.to_string()))?;
    Ok(())
}

fn toml_from_meta(meta: &LookMeta) -> String {
    let waivers = meta
        .lint_waivers
        .iter()
        .map(|w| format!("{w:?}"))
        .collect::<Vec<_>>()
        .join(", ");
    format!(
        "name = {:?}\nauthor = {:?}\nversion = {}\nuuid = {:?}\nintent_kind = {:?}\ntags = [{}]\nnotes = {:?}\ncreated_with = {:?}\ncube_sha256 = {:?}\nlint_waivers = [{}]\n",
        meta.name,
        meta.author,
        meta.version,
        meta.uuid,
        meta.intent_kind,
        meta.tags.iter().map(|t| format!("{t:?}")).collect::<Vec<_>>().join(", "),
        meta.notes,
        meta.created_with,
        meta.cube_sha256,
        waivers,
    )
}

#[derive(Clone, Debug)]
pub struct TargetAddrs {
    pub key: &'static str,
    pub label: &'static str,
    /// SHA-256 of the `av-cam.bin` the addresses belong to, lowercase hex (empty when unknown).
    pub avcam_sha256: &'static str,
    /// False while any address below is still unverified: the emitters then refuse to write it.
    pub addresses_known: bool,
    pub ec_gamma_pa: u32,
    pub ec_is_u16: bool,
    pub fc_gamma_pa: u32,
    pub color_a0_pa: u32,
    pub color_a1_pa: u32,
    pub color_b2_pa: u32,
    pub cc_tuning_pa: u32,
    pub refadr0_pa: u32,
    /// `libObj.so` `EventManager::push(Event*, bool)` target VA, 0 when unmapped.
    pub event_push_va: u32,
    /// The 12 prologue bytes at `event_push_va`, lowercase hex; empty when not captured.
    pub event_push_orig_bytes: &'static str,
    /// Address the trampoline resumes at inside `EventManager::push`, 0 when unmapped.
    pub event_push_resume_va: u32,
    /// `libObj.so` `dmpNative::InternalCmdUpdate::set_data` VA (pre-`osd_pin` flip), 0 when unmapped.
    pub render_end_va: u32,
    /// The 12 prologue bytes at `render_end_va`, lowercase hex; empty when not captured.
    pub render_end_orig_bytes: &'static str,
    /// Address the render-end trampoline resumes at, 0 when unmapped.
    pub render_end_resume_va: u32,
    /// `libObj.so` Sugilite PPF display-transfer submit VA and PA->VA helper (Thumb), 0 when unmapped.
    pub ppf_submit_va: u32,
    pub ppf_submit_orig_bytes: &'static str,
    pub ppf_submit_resume_va: u32,
    pub pa_to_va_va: u32,
    /// `libObj.so` `pViewManager` VA under E0261 ref base `0x05D18000`, 0 when unmapped.
    pub view_mgr_va: u32,
    /// `libObj.so` `IdGenerator::Get(const char*)` Thumb VA under E0261 ref base `0x05D18000`, 0 when unmapped.
    pub id_gen_get_va: u32,
    /// `ORIL` header words at PA 0x035C6000 + 0xB8/0xBC; 0 when not verified.
    pub oril_b8: u32,
    pub oril_bc: u32,
    /// Framebuffer mapping bases the Live Picker banner searches for, 0 when unknown.
    pub osd_a_pa: u32,
    pub osd_b_pa: u32,
    /// Movie addresses (BM-3.5): record-31 EC table, Color Mode B8 matrix, Movie CC tuning and
    /// the CC output table. All zero when the profile does not record them; the movie emitter
    /// then refuses the target instead of writing page 0.
    pub record31_ec_pa: u32,
    pub color_b8_pa: u32,
    pub movie_cc_pa: u32,
    /// Superseded: the CC output record is a runtime pointer (E9256), never a constant.
    pub cc_out_pa: u32,
    /// `av-cam.bin` CC dispatcher entry; at its entry `r1 + 0x0c` is the active CC output record.
    pub movie_cc_dispatch_va: u32,
    /// The dispatcher's 12-byte prologue, lowercase hex; empty when not captured.
    pub movie_cc_dispatch_orig_bytes: &'static str,
    /// Live Picture Profile state PAs (`PP_Mode` u32, `PP_ColorMode` u32, `PP_GammaType` u8).
    pub pp_mode_pa: u32,
    pub pp_color_mode_pa: u32,
    pub pp_gamma_type_pa: u32,
    /// Static `cc_out` double-buffer PAs for live `COLOR_B8` refresh without `MENU` exit.
    pub cc_out0_idx_pa: u32,
    pub cc_out0_copy2_pa: u32,
    pub cc_out1_idx_pa: u32,
    pub cc_out1_copy2_pa: u32,
    pub cc_buf_idx_pa: u32,
}

impl TargetAddrs {
    /// The `av-cam.bin` digest the profile names, or `None` when it records none.
    pub fn avcam_sha256_bytes(&self) -> Option<[u8; 32]> {
        if self.avcam_sha256.len() != 64 {
            return None;
        }
        let mut out = [0u8; 32];
        for (index, byte) in out.iter_mut().enumerate() {
            *byte = u8::from_str_radix(&self.avcam_sha256[index * 2..index * 2 + 2], 16).ok()?;
        }
        Some(out)
    }

    /// Refuse to emit a payload while any address it writes is still unverified. A zero address in
    /// a `.mod` or a header is a write to physical page 0 (E0647 warm reboot), never "no-op".
    pub fn require_known(&self) -> Result<()> {
        for (name, value) in [
            ("ec_gamma_pa", self.ec_gamma_pa),
            ("fc_gamma_pa", self.fc_gamma_pa),
            ("color_a0_pa", self.color_a0_pa),
            ("color_a1_pa", self.color_a1_pa),
            ("color_b2_pa", self.color_b2_pa),
            ("cc_tuning_pa", self.cc_tuning_pa),
            ("refadr0_pa", self.refadr0_pa),
        ] {
            if value == 0 {
                return Err(err(format!(
                    "{}: the target profile has no verified {name}. Packing it would put physical page 0 in the \
                     payload; map the address and record it with its av-cam.bin first.",
                    self.key
                )));
            }
        }
        Ok(())
    }
}

pub fn known_target(key: &str) -> Option<TargetAddrs> {
    match key {
        "a6400" => Some(TargetAddrs {
            key: "a6400",
            label: "ILCE-6400 Ver.2.00",
            avcam_sha256: "dd8f8d0cc74ad4b70100e5728cf8b159b5155e7fb50eaf1147b99c9054740209",
            addresses_known: true,
            ec_gamma_pa: 0x03E55330,
            ec_is_u16: false,
            fc_gamma_pa: 0x03E8F154,
            color_a0_pa: 0x0444A244,
            color_a1_pa: 0x0444A256,
            color_b2_pa: 0x0444B168,
            cc_tuning_pa: 0x0444A19E,
            refadr0_pa: 0x044ACD27,
            event_push_va: 0x0655A528,
            event_push_orig_bytes: "2de9f04184b0044602af0846",
            event_push_resume_va: 0x0655A535,
            render_end_va: 0,
            render_end_orig_bytes: "",
            render_end_resume_va: 0,
            ppf_submit_va: 0,
            ppf_submit_orig_bytes: "",
            ppf_submit_resume_va: 0,
            pa_to_va_va: 0,
            view_mgr_va: 0,
            id_gen_get_va: 0,
            // Verified ORIL header words at PA 0x035C6000 + 0xB8 / 0xBC (open_gate.c:159-160).
            oril_b8: 0x644F1000,
            oril_bc: 0x000D0798,
            osd_a_pa: 0x23A80000,
            osd_b_pa: 0x23B16000,
            // Movie addresses are not recorded in the bundled a6400 profile yet.
            record31_ec_pa: 0,
            color_b8_pa: 0,
            movie_cc_pa: 0,
            cc_out_pa: 0,
            movie_cc_dispatch_va: 0,
            movie_cc_dispatch_orig_bytes: "",
            pp_mode_pa: 0,
            pp_color_mode_pa: 0,
            pp_gamma_type_pa: 0,
            cc_out0_idx_pa: 0,
            cc_out0_copy2_pa: 0,
            cc_out1_idx_pa: 0,
            cc_out1_copy2_pa: 0,
            cc_buf_idx_pa: 0,
        }),
        "a6100" => Some(TargetAddrs {
            key: "a6100",
            label: "ILCE-6100 Ver.1.00",
            avcam_sha256: "58b2118db858f3eb1594ae6cef3f628b7fa3cc6db9173b094565535d48e6ff9e",
            addresses_known: true,
            ec_gamma_pa: 0x03E553B0,
            ec_is_u16: false,
            fc_gamma_pa: 0x03E8F1D4,
            color_a0_pa: 0x0444A254,
            color_a1_pa: 0x0444A266,
            color_b2_pa: 0x0444B178,
            cc_tuning_pa: 0x0444A1AE,
            refadr0_pa: 0x044ACD37,
            event_push_va: 0x0655A528,
            event_push_orig_bytes: "2de9f04184b0044602af0846",
            event_push_resume_va: 0x0655A535,
            render_end_va: 0,
            render_end_orig_bytes: "",
            render_end_resume_va: 0,
            ppf_submit_va: 0,
            ppf_submit_orig_bytes: "",
            ppf_submit_resume_va: 0,
            pa_to_va_va: 0,
            view_mgr_va: 0,
            id_gen_get_va: 0,
            oril_b8: 0,
            oril_bc: 0,
            osd_a_pa: 0x23A80000,
            osd_b_pa: 0x23B16000,
            record31_ec_pa: 0,
            color_b8_pa: 0,
            movie_cc_pa: 0,
            cc_out_pa: 0,
            movie_cc_dispatch_va: 0,
            movie_cc_dispatch_orig_bytes: "",
            pp_mode_pa: 0,
            pp_color_mode_pa: 0,
            pp_gamma_type_pa: 0,
            cc_out0_idx_pa: 0,
            cc_out0_copy2_pa: 0,
            cc_out1_idx_pa: 0,
            cc_out1_copy2_pa: 0,
            cc_buf_idx_pa: 0,
        }),
        // The packaged QEMU body: Sony's public retail updater `8.2.5.7` (`av-cam.bin` 90d515cf...).
        // Only the addresses verified against that image are populated (BM-1.1/BM-1.2); every
        // other field stays zero so the emitters refuse the target instead of inventing a table.
        "a6400_8257" => Some(TargetAddrs {
            key: "a6400_8257",
            label: "ILCE-6400 Ver.2.00 (8.2.5.7 retail updater)",
            avcam_sha256: "90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e",
            addresses_known: true,
            ec_gamma_pa: 0x03E3E6CC,
            ec_is_u16: false,
            fc_gamma_pa: 0x03E784F0,
            // Live 8.2.5.7 LIRO RAM, single content hits at the recorded PAs (E0802).
            color_a0_pa: 0x0442D968,
            color_a1_pa: 0x0442D97A,
            color_b2_pa: 0x0442E88C,
            cc_tuning_pa: 0x0442D8C2,
            refadr0_pa: 0x04490025,
            event_push_va: 0x0655A598,
            // `libObj.so` 60ffd2b0... (the extracted 8.2.5.7 library), file offset 0x842598:
            // prologue `2de9f04184b0044602af0846`, resume at 0x8425A4 (Thumb 0x0655A5A5).
            event_push_orig_bytes: "2de9f04184b0044602af0846",
            event_push_resume_va: 0x0655A5A5,
            // `libObj.so` 60ffd2b0... file offset 0x70AB9A (dmpNative post-GPU OSD update entry,
            // calls UpdateStatusMonitor::draw_rects then InternalCmdUpdate::set_data).
            render_end_va: 0x06422B9A,
            render_end_orig_bytes: "2de9f04700f1080800af0446",
            render_end_resume_va: 0x06422BA7,
            ppf_submit_va: 0x06443430,
            ppf_submit_orig_bytes: "2de9f04184b0054604af036b",
            ppf_submit_resume_va: 0x0644343D,
            pa_to_va_va: 0x06448151,
            view_mgr_va: 0x0713CEAC,
            id_gen_get_va: 0x0611ADB5,
            oril_b8: 0x644D3380,
            oril_bc: 0x000CEE64,
            // VPH ch53 scanout bases in the packaged 8.2.5.7 boot (E9256, E0535).
            osd_a_pa: 0x23A80000,
            osd_b_pa: 0x23B16000,
            // BM-3.4 movie addresses recorded in `profiles/a6400_8257.toml` (E0505/E0802).
            record31_ec_pa: 0x03E3C9D8,
            color_b8_pa: 0x0442E8F8,
            movie_cc_pa: 0x0442D8B8,
            // The CC output table is a runtime pointer (E9256); the movie emission resolves it
            // from the dispatcher entry instead of carrying a constant PA.
            cc_out_pa: 0,
            // `av-cam.bin` 0x63D8FEC6 (ORIL offset 0x7C9EC6); `[r1+0xc]` is the active cc_out.
            movie_cc_dispatch_va: 0x63D8FEC6,
            movie_cc_dispatch_orig_bytes: "70b505460c4644f5a4fa2846",
            pp_mode_pa: 0x04407DD8,
            pp_color_mode_pa: 0x04407DDC,
            pp_gamma_type_pa: 0x04407DFD,
            cc_out0_idx_pa: 0x043AE994,
            cc_out0_copy2_pa: 0x043AEF3E,
            cc_out1_idx_pa: 0x043AFB84,
            cc_out1_copy2_pa: 0x043B012E,
            cc_buf_idx_pa: 0x044997D9,
        }),
        // ILCE-7C Ver.2.00: unverified address layout; fail-closed stub so FW 2.03 or
        // ILCE-6400 addresses are never silently borrowed for FW 2.00.
        "a7c" => Some(TargetAddrs {
            key: "a7c",
            label: "ILCE-7C Ver.2.00 (unverified addresses)",
            avcam_sha256: "",
            addresses_known: false,
            ec_gamma_pa: 0,
            ec_is_u16: false,
            fc_gamma_pa: 0,
            color_a0_pa: 0,
            color_a1_pa: 0,
            color_b2_pa: 0,
            cc_tuning_pa: 0,
            refadr0_pa: 0,
            event_push_va: 0,
            event_push_orig_bytes: "",
            event_push_resume_va: 0,
            render_end_va: 0,
            render_end_orig_bytes: "",
            render_end_resume_va: 0,
            ppf_submit_va: 0,
            ppf_submit_orig_bytes: "",
            ppf_submit_resume_va: 0,
            pa_to_va_va: 0,
            view_mgr_va: 0,
            id_gen_get_va: 0,
            oril_b8: 0,
            oril_bc: 0,
            osd_a_pa: 0,
            osd_b_pa: 0,
            record31_ec_pa: 0,
            color_b8_pa: 0,
            movie_cc_pa: 0,
            cc_out_pa: 0,
            movie_cc_dispatch_va: 0,
            movie_cc_dispatch_orig_bytes: "",
            pp_mode_pa: 0,
            pp_color_mode_pa: 0,
            pp_gamma_type_pa: 0,
            cc_out0_idx_pa: 0,
            cc_out0_copy2_pa: 0,
            cc_out1_idx_pa: 0,
            cc_out1_copy2_pa: 0,
            cc_buf_idx_pa: 0,
        }),
        // ILCE-7C Ver.2.03: verified against extracted FW 2.03 binaries and live `-M sony-a7c`
        // LIRO `pmemsave` dumps. Unverified fields stay 0/"" (fail-closed).
        "a7c_203" => Some(TargetAddrs {
            key: "a7c_203",
            label: "ILCE-7C Ver.2.03",
            avcam_sha256: "0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9",
            addresses_known: true,
            ec_gamma_pa: 0x03EC0E84,
            ec_is_u16: false,
            fc_gamma_pa: 0x03EFF90A,
            color_a0_pa: 0x044DECDE,
            color_a1_pa: 0x044DECF0,
            color_b2_pa: 0x044DFC02,
            cc_tuning_pa: 0x044DEC38,
            refadr0_pa: 0x04544F9A,
            event_push_va: 0x065B9894,
            event_push_orig_bytes: "2de9f04184b0044602af0846",
            event_push_resume_va: 0x065B98A1,
            render_end_va: 0x0640EE0E,
            render_end_orig_bytes: "2de9f04700f1080800af0446",
            render_end_resume_va: 0x0640EE1B,
            ppf_submit_va: 0x0648CFF0,
            ppf_submit_orig_bytes: "2de9f04184b0054604af036b",
            ppf_submit_resume_va: 0x0648CFFD,
            pa_to_va_va: 0x0649_F221,
            view_mgr_va: 0x071A534C,
            id_gen_get_va: 0x05E6993B,
            oril_b8: 0x64588400,
            oril_bc: 0x000CA5C4,
            osd_a_pa: 0x22AB2000,
            osd_b_pa: 0x22B48000,
            record31_ec_pa: 0x03EBF190,
            color_b8_pa: 0x044DFC6E,
            movie_cc_pa: 0x044DEC2E,
            cc_out_pa: 0,
            movie_cc_dispatch_va: 0x63DFD1D8,
            movie_cc_dispatch_orig_bytes: "70b505460c461bf599fa2846",
            pp_mode_pa: 0x044B62E8,
            pp_color_mode_pa: 0x044B62EC,
            pp_gamma_type_pa: 0x044B630D,
            cc_out0_idx_pa: 0x04457EA0,
            cc_out0_copy2_pa: 0x044584A2,
            cc_out1_idx_pa: 0x04459120,
            cc_out1_copy2_pa: 0x04459722,
            cc_buf_idx_pa: 0x0454EA77,
        }),
        // ILCE-7M3 Ver.4.04: verified FW 4.04 addresses (`ec_is_u16: true`)
        // because EC_REC28_V1 and RECORD31_EC_SLOG3 are `u16[96]` (192 B), whereas
        // `film_sim_live_template.mod` currently writes `u32[96]` (384 B).
        "a7m3_404" => Some(TargetAddrs {
            key: "a7m3_404",
            label: "ILCE-7M3 Ver.4.04",
            avcam_sha256: "e1b0f84e8323005a34b43de6dd0083fca712d2c654f0d9716512e0a54631bbe7",
            addresses_known: true,
            ec_gamma_pa: 0x03E7F7E2,
            ec_is_u16: true,
            fc_gamma_pa: 0x03E80C28,
            color_a0_pa: 0x046273C6,
            color_a1_pa: 0x046273D8,
            color_b2_pa: 0x046282EA,
            cc_tuning_pa: 0x04627320,
            refadr0_pa: 0x04686235,
            event_push_va: 0x0657BF88,
            event_push_orig_bytes: "2de9f04184b0044602af0846",
            event_push_resume_va: 0x0657BF95,
            render_end_va: 0x063D2DFE,
            render_end_orig_bytes: "2de9f04700f1080800af0446",
            render_end_resume_va: 0x063D2E0B,
            ppf_submit_va: 0x06452100,
            ppf_submit_orig_bytes: "2de9f04184b0054604af036b",
            ppf_submit_resume_va: 0x0645210D,
            pa_to_va_va: 0x06462761,
            view_mgr_va: 0x070409F4,
            id_gen_get_va: 0x05E5D18D,
            oril_b8: 0x64696C80,
            oril_bc: 0x000BCC34,
            osd_a_pa: 0x22A80000,
            osd_b_pa: 0x22B16000,
            record31_ec_pa: 0x03E7D90C,
            color_b8_pa: 0x04628356,
            movie_cc_pa: 0x04627316,
            cc_out_pa: 0,
            movie_cc_dispatch_va: 0x63D9348A,
            movie_cc_dispatch_orig_bytes: "70b505460c4659f5fefa2846",
            pp_mode_pa: 0x045FF904,
            pp_color_mode_pa: 0x045FF908,
            pp_gamma_type_pa: 0x045FF929,
            cc_out0_idx_pa: 0x043AB8A0,
            cc_out0_copy2_pa: 0x043ABDCE,
            cc_out1_idx_pa: 0x043AC9E4,
            cc_out1_copy2_pa: 0x043ACF12,
            cc_buf_idx_pa: 0x0468D498,
        }),
        _ => None,
    }
}

fn slug(name: &str) -> String {
    let mut out = String::new();
    let mut sep = false;
    for ch in name.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
            sep = false;
        } else if !sep && !out.is_empty() {
            out.push('_');
            sep = true;
        }
    }
    let out = out.trim_matches('_').to_string();
    if out.is_empty() { "custom_sim".into() } else { out }
}

fn fmt_dec(values: &[impl std::fmt::Display]) -> String {
    values.iter().map(|v| v.to_string()).collect::<Vec<_>>().join(",")
}

fn fmt_hex_u32(values: &[u32]) -> String {
    values.iter().map(|v| format!("{v:#x}")).collect::<Vec<_>>().join(",")
}

fn fmt_bytes(values: &[u8]) -> String {
    values.iter().map(|v| format!("0x{v:02x}")).collect::<Vec<_>>().join(",")
}

fn c_escape_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\r' | '\n' => out.push(' '),
            c if c.is_control() => out.push(' '),
            c => out.push(c),
        }
    }
    out
}

fn c_safe_comment(s: &str) -> String {
    s.replace("*/", "* /").replace(['\r', '\n'], " ")
}

pub fn emit_film_sim_data(name: &str, target: &str, table: &CompiledTables) -> Result<String> {
    let prof = known_target(target).ok_or_else(|| err(format!("unknown target {target}")))?;
    prof.require_known()?;
    if prof.ec_is_u16 {
        return Err(err(format!("{target}: single-look C emitter writes u32[96] EC; use Live Picker smod_v2 for u16[96] EC")));
    }
    let tag = slug(name);
    let safe_name = c_safe_comment(name);
    Ok(format!(
        "/* Auto-generated by mods/film_sims/studio_core.py for {safe_name} ({label}) */\n#include <stdint.h>\n\n#define EC_GAMMA_PA 0x{ec:08x}u\n#define FC_GAMMA_PA 0x{fcpa:08x}u\n#define COLOR_A0_PA 0x{a0pa:08x}u\n#define COLOR_A1_PA 0x{a1pa:08x}u\n#define COLOR_B2_PA 0x{b2pa:08x}u\n#define MOD_TAG \"{tag}\"\n#define MOD_LOG_PATH \"/tmp_bt/mods/{tag}.log\"\n\nstatic const uint32_t EC_GAMMA_STOCK[96] = {{{stock_ec}}};\nstatic const uint32_t EC_GAMMA_SIM[96] = {{{ecsim}}};\nstatic const uint16_t FC_GAMMA_STOCK[96] = {{{stock_fc}}};\nstatic const uint16_t FC_GAMMA_SIM[96] = {{{fcsim}}};\nstatic const int16_t COLOR_A0_STOCK[9] = {{{stock_a0}}};\nstatic const int16_t COLOR_A0_SIM[9] = {{{a0sim}}};\nstatic const int16_t COLOR_A1_STOCK[9] = {{{stock_a1}}};\nstatic const int16_t COLOR_A1_SIM[9] = {{{a1sim}}};\nstatic const int16_t COLOR_B2_STOCK[9] = {{{stock_b2}}};\nstatic const int16_t COLOR_B2_SIM[9] = {{{b2sim}}};\n#define REFADR_ENABLED 1\n#define CC_TUNING_PA 0x{cc:08x}u\n#define REFADR0_PA 0x{refpa:08x}u\nstatic const uint8_t REFADR_SIM[1215] = {{{refadr}}};\n",
        label = prof.label,
        ec = prof.ec_gamma_pa,
        fcpa = prof.fc_gamma_pa,
        a0pa = prof.color_a0_pa,
        a1pa = prof.color_a1_pa,
        b2pa = prof.color_b2_pa,
        stock_ec = fmt_hex_u32(&table.stock_ec),
        ecsim = fmt_hex_u32(&table.ec),
        stock_fc = fmt_dec(&table.stock_fc),
        fcsim = fmt_dec(&table.fc),
        stock_a0 = fmt_dec(&table.stock_a0),
        a0sim = fmt_dec(&table.a0),
        stock_a1 = fmt_dec(&table.stock_a1),
        a1sim = fmt_dec(&table.a1),
        stock_b2 = fmt_dec(&table.stock_b2),
        b2sim = fmt_dec(&table.b2),
        cc = prof.cc_tuning_pa,
        refpa = prof.refadr0_pa,
        refadr = fmt_bytes(&table.refadr),
    ))
}

/// Bake the verified camera movie B8 matrix into a table that does not carry one (E0686/E0687
/// left the Movie variants with `base_matrix = None`). Only targets with a bundled, verified B8
/// constant are accepted; anything else is refused rather than filled with a guess.
pub fn bake_camera_b8(target: &str, table: &mut CompiledTables) -> Result<()> {
    let stock: Option<[i16; 9]> = match target {
        "a6400_8257" => Some(crate::stock_a6400_8257::STOCK_B8),
        "a7c_203" => Some(crate::stock_a7c_203::STOCK_B6_SG3C),
        "a7m3_404" => Some(crate::stock_a7m3_404::STOCK_B8),
        _ => None,
    };
    let Some(stock) = stock else {
        return Err(err(format!(
            "{target}: no verified movie B8 matrix is bundled for this target; refusing to bake an \
             unverified base matrix"
        )));
    };
    if table.base_matrix.is_none() {
        table.base_matrix = Some(stock.to_vec());
    }
    if table.stock_base_matrix.is_none() {
        table.stock_base_matrix = Some(stock.to_vec());
    }
    Ok(())
}

/// Offset inside the CC dispatcher's `r1` that holds the active `cc_out` pointer at its entry
/// (`ldr.w r9,[r1,#0xc]` in `FUN_63AD0FC8`, E9252). The movie code resolves the pointer per call.
pub const MOVIE_CC_CTX_OFF: u32 = 0x0c;
/// Bytes the movie hook replaces at the dispatcher entry. Twelve bytes end at an instruction
/// boundary (`push`, `mov`, `mov`, `bl`, `mov` at +10), so the trampoline can resume at +12.
pub const MOVIE_CC_HOOK_PATCH: u32 = 12;

/// The movie addresses BM-3.5 needs before a movie header can be written. The CC output record is
/// not one of them: it is resolved at runtime from the dispatcher entry (E9256).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MovieAddresses {
    pub record31_ec_pa: u32,
    pub color_b8_pa: u32,
    pub movie_cc_pa: u32,
    /// `av-cam.bin` CC dispatcher entry (`r1 + 0x0c` = active `cc_out`).
    pub dispatch_va: u32,
    /// The dispatcher's 12 prologue bytes; the emitted hook record replaces them.
    pub dispatch_orig: [u8; 12],
}

/// Decode a profile's 12-byte prologue field. `None` means "not captured".
fn hook_prologue(text: &str) -> Option<[u8; 12]> {
    if text.len() != 24 {
        return None;
    }
    let mut out = [0u8; 12];
    for (index, byte) in out.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[index * 2..index * 2 + 2], 16).ok()?;
    }
    Some(out)
}

/// Collect the movie addresses of a profile, refusing (never zero-filling) any that are unset.
/// `cc_out_pa` is intentionally not required: E9256 proved the CC output record is a two-buffer
/// runtime pointer, so the emission carries the dispatcher and resolves it per call instead.
pub fn movie_addresses(addrs: &TargetAddrs) -> Result<MovieAddresses> {
    if !addrs.addresses_known {
        return Err(err(format!("{}: the packing addresses are not verified yet", addrs.label)));
    }
    let mut missing = Vec::new();
    if addrs.record31_ec_pa == 0 {
        missing.push("record31_ec_pa");
    }
    if addrs.color_b8_pa == 0 {
        missing.push("color_b8_pa");
    }
    if addrs.movie_cc_pa == 0 {
        missing.push("movie_cc_pa");
    }
    if addrs.movie_cc_dispatch_va == 0 {
        missing.push("movie_cc_dispatch_va");
    }
    let dispatch_orig = hook_prologue(addrs.movie_cc_dispatch_orig_bytes);
    if dispatch_orig.is_none() {
        missing.push("movie_cc_dispatch_orig_bytes");
    }
    if !missing.is_empty() {
        return Err(err(format!(
            "{}: the movie pack needs {missing:?} but the profile leaves them unset; a movie header \
             written without them would point at physical page 0 (E0647) or patch an unverified \
             prologue.",
            addrs.label,
            missing = missing
        )));
    }
    Ok(MovieAddresses {
        record31_ec_pa: addrs.record31_ec_pa,
        color_b8_pa: addrs.color_b8_pa,
        movie_cc_pa: addrs.movie_cc_pa,
        dispatch_va: addrs.movie_cc_dispatch_va,
        dispatch_orig: dispatch_orig.expect("checked above"),
    })
}

/// The Movie variant of `look` for `target`.
///
/// Stored variants (`compiled/<target>_movie.bin`) win. `a6400_8257` has none shipped, so it is
/// derived from a stored Movie variant: the Movie chain is S-Log3-based (`STOCK_EC` is the
/// record-31 S-Log3 curve, the stock matrices are the identity), so the look's fitted EC/FC/A0/A1/
/// B2/RefAdr tables and the S-Log3 stock set are target-portable; only the `av-cam.bin` identity
/// changes. The derivation is verified against the bundled 8.2.5.7 S-Log3 EC table and refuses
/// any donor whose stock set is not that S-Log3 one.
/// Resolve or derive a Photo [`CompiledTables`] for `target` from `look`.
///
/// Stored tables (`compiled/<target>.bin`) win. When absent, `a6400_8257`, `a7c_203`, and
/// `a7m3_404` are derived from a stored `a6400` table after verifying that `stock_ec`/`stock_fc`
/// match the target's verified `av-cam.bin` constants, composing relative `A0`/`A1`/`B2` matrices
/// onto the target's verified stock sensor matrices.
pub fn derive_target_table(look: &Bzlook, target: &str) -> Result<CompiledTables> {
    if let Some(table) = look.table_for(target, false) {
        return Ok(table.clone());
    }
    if target == "a6400_8257" {
        if let Some(base) = look.table_for("a6400", false) {
            let matches_stock = base.stock_ec.as_slice() == crate::stock_a6400_8257::EC_REC28_V1.as_slice()
                && base.stock_fc.as_slice() == crate::stock_a6400_8257::FC_TBL0.as_slice()
                && base.stock_a0.as_slice() == crate::stock_a6400_8257::STOCK_A0.as_slice()
                && base.stock_a1.as_slice() == crate::stock_a6400_8257::STOCK_A1.as_slice()
                && base.stock_b2.as_slice() == crate::stock_a6400_8257::STOCK_B2.as_slice();
            if !matches_stock {
                return Err(err("a6400 stock tables do not match a6400_8257"));
            }
            let mut derived = base.clone();
            let profile = known_target("a6400_8257")
                .ok_or_else(|| err("unknown target a6400_8257"))?;
            derived.avcam_sha256 = profile
                .avcam_sha256_bytes()
                .ok_or_else(|| err("missing avcam_sha256 for a6400_8257"))?;
            return Ok(derived);
        }
    }
    if target == "a7c_203" || target == "a7m3_404" {
        if let Some(base) = look.table_for("a6400", false) {
            let (t_ec, t_fc, t_a0, t_a1, t_b2): (Vec<u32>, &[u16; 96], [i16; 9], [i16; 9], [i16; 9]) =
                if target == "a7c_203" {
                    (
                        crate::stock_a7c_203::EC_REC28_V1.to_vec(),
                        &crate::stock_a7c_203::FC_TBL0,
                        crate::stock_a7c_203::STOCK_A0,
                        crate::stock_a7c_203::STOCK_A1,
                        crate::stock_a7c_203::STOCK_B2,
                    )
                } else {
                    (
                        crate::stock_a7m3_404::EC_REC28_V1.iter().copied().map(u32::from).collect(),
                        &crate::stock_a7m3_404::FC_TBL0,
                        crate::stock_a7m3_404::STOCK_A0,
                        crate::stock_a7m3_404::STOCK_A1,
                        crate::stock_a7m3_404::STOCK_B2,
                    )
                };
            if base.stock_ec != t_ec || base.stock_fc.as_slice() != t_fc.as_slice() {
                return Err(err(format!("a6400 EC/FC stock tables do not match {target}")));
            }
            let rel_i16 = |sim: &[i16], stk: &[i16]| -> [i16; 9] {
                let q = relative_q10_matrix(sim, stk);
                std::array::from_fn(|i| q[i].clamp(i16::MIN as i32, i16::MAX as i32) as i16)
            };
            let mut derived = base.clone();
            derived.a0 = compose_stock_matrix(&t_a0, &rel_i16(&base.a0, &base.stock_a0), 1024).to_vec();
            derived.a1 = compose_stock_matrix(&t_a1, &rel_i16(&base.a1, &base.stock_a1), 1024).to_vec();
            derived.b2 = compose_stock_matrix(&t_b2, &rel_i16(&base.b2, &base.stock_b2), 1024).to_vec();
            derived.stock_ec = t_ec;
            derived.stock_fc = t_fc.to_vec();
            derived.stock_a0 = t_a0.to_vec();
            derived.stock_a1 = t_a1.to_vec();
            derived.stock_b2 = t_b2.to_vec();
            let profile = known_target(target)
                .ok_or_else(|| err(format!("unknown target {target}")))?;
            derived.avcam_sha256 = profile
                .avcam_sha256_bytes()
                .ok_or_else(|| err(format!("missing avcam_sha256 for {target}")))?;
            return Ok(derived);
        }
    }
    Err(err(format!("no {target} table")))
}

pub fn movie_variant_for(target: &str, look: &Bzlook) -> Result<CompiledTables> {
    if let Some(table) = look.table_for(target, true) {
        return Ok(table.clone());
    }
    let slog3_ec: Vec<u32> = match target {
        "a6400_8257" => crate::stock_a6400_8257::RECORD31_EC_SLOG3.to_vec(),
        "a7c_203" => crate::stock_a7c_203::RECORD31_EC_SLOG3.to_vec(),
        "a7m3_404" => crate::stock_a7m3_404::RECORD31_EC_SLOG3.iter().copied().map(u32::from).collect(),
        _ => {
            return Err(err(format!(
                "{} has no {target} Movie variant (compiled/{target}_movie.bin); a Photo table cannot \
                 stand in for the Movie EC record 31 and B8 matrix",
                look.meta.name
            )));
        }
    };
    let mut reason = "no Movie variant to derive from".to_string();
    for (donor_target, donor) in &look.compiled_movie {
        if donor.ec_exponents != Some(bionz_core::EC_RECORD31_EXPONENTS) {
            reason = format!("{donor_target}'s Movie variant does not carry the record-31 EC knots");
            continue;
        }
        if donor.stock_ec != slog3_ec {
            reason = format!("{donor_target}'s Movie stock EC is not the S-Log3 record-31 curve");
            continue;
        }
        let identity = [1024i16, 0, 0, 0, 1024, 0, 0, 0, 1024];
        if donor.stock_a0 != identity[..].to_vec()
            || donor.stock_a1 != identity[..].to_vec()
            || donor.stock_b2 != identity[..].to_vec()
        {
            reason = format!("{donor_target}'s Movie stock matrices are not the identity");
            continue;
        }
        let mut derived = donor.clone();
        derived.target = target.to_string();
        derived.avcam_sha256 = known_target(target)
            .and_then(|profile| profile.avcam_sha256_bytes())
            .ok_or_else(|| err(format!("{target}: the profile has no av-cam.bin digest")))?;
        return Ok(derived);
    }
    Err(err(format!(
        "{} has no {target} Movie variant and none can be derived: {reason}",
        look.meta.name
    )))
}

/// Format the multi-look movie header. Every table must carry the Movie variant (a record-31 EC
/// curve plus both B8 base matrices). One stock set is emitted for slot 0; `LIVE_MAX_LOOKS` slots
/// are reserved, matching the photo Live Picker payload (D3).
pub fn movie_header_text(label: &str, addrs: &MovieAddresses, looks: &[(String, CompiledTables)]) -> Result<String> {
    let cap = smod_v2::LIVE_MAX_LOOKS;
    if looks.is_empty() {
        return Err(err("the movie header needs at least one look"));
    }
    if looks.len() > cap {
        return Err(err(format!("the movie header carries at most {cap} looks, got {}", looks.len())));
    }
    for (name, table) in looks {
        if table.base_matrix.is_none() {
            return Err(err(format!(
                "{name}: the movie table carries no Color Mode B8 base matrix; rebuild the look with \
                 the Movie variant before packing it"
            )));
        }
        if table.stock_base_matrix.is_none() {
            return Err(err(format!(
                "{name}: the movie table carries no stock B8 matrix; the mod could not restore it"
            )));
        }
    }
    let stock = &looks[0].1;
    for (name, table) in looks.iter().skip(1) {
        if table.stock_ec != stock.stock_ec
            || table.stock_fc != stock.stock_fc
            || table.stock_a0 != stock.stock_a0
            || table.stock_a1 != stock.stock_a1
            || table.stock_b2 != stock.stock_b2
            || table.stock_base_matrix != stock.stock_base_matrix
        {
            return Err(err(format!(
                "{name}: its movie stock tables differ from {}'s. The header stores one stock set; \
                 export looks compiled against the same camera tables.",
                looks[0].0
            )));
        }
    }
    let n_slots = looks.len() + 1;
    let mut names = vec!["\"Stock (Off)\"".to_string()];
    let mut idxs = vec!["-1".to_string()];
    for (slot, (name, _)) in looks.iter().enumerate() {
        let short: String = name.chars().take(15).collect();
        names.push(format!("\"{}\"", c_escape_string(&short)));
        idxs.push(slot.to_string());
    }
    for _ in n_slots..=cap {
        names.push("\"\"".to_string());
        idxs.push("-1".to_string());
    }
    let mut ec_rows = Vec::new();
    let mut b8_rows = Vec::new();
    for (_slot, (_, table)) in looks.iter().enumerate() {
        ec_rows.push(format!("{{{}}}", fmt_hex_u32(&table.ec)));
        b8_rows.push(format!("{{{}}}", fmt_dec(table.base_matrix.as_deref().unwrap_or(&[]))));
    }
    for _ in looks.len()..cap {
        ec_rows.push(format!("{{{}}}", vec!["0"; 96].join(",")));
        b8_rows.push("{0,0,0,0,0,0,0,0,0}".to_string());
    }
    let orig = addrs.dispatch_orig.iter().map(|b| format!("0x{b:02x}")).collect::<Vec<_>>().join(",");
    Ok(format!(
        "/* Auto-generated by bionz-cli pack --mode movie ({label}, {n} look(s)); MovieFilmSims.mod\n \
         consumer is gated on the shared Live Picker movie build (BM-3.5). */\n#include <stdint.h>\n\n\
         #define MOVIE_EC_PA 0x{ec:08x}u\n#define MOVIE_CC_PA 0x{cc:08x}u\n#define COLOR_B8_PA 0x{b8:08x}u\n\
         #define MOVIE_CC_DISPATCH_VA 0x{dv:08x}u\n#define MOVIE_CC_CTX_OFF 0x{off:08x}u\n\
         #define MOVIE_CC_HOOK_PATCH {patch}u\n#define MOVIE_CC_HOOK_RESUME 0x{resume:08x}u\n\
         #define MOVIE_LOOK_CAP {cap}u\n#define MOVIE_N_LOOKS {n}u\n#define MOVIE_N_SLOTS {slots}u\n\
         #define MOD_TAG \"movie-film-sims\"\n\n\
         /* SMOD v2 hook record: 12 stock bytes at MOVIE_CC_DISPATCH_VA, resume at +12. The movie\n \
          trampoline must reproduce the prologue and call the PC-relative bl at +6 by absolute\n \
          address before resuming; cc_out = *(r1 + MOVIE_CC_CTX_OFF) at every call. */\n\
         static const uint8_t MOVIE_CC_HOOK_ORIG[MOVIE_CC_HOOK_PATCH] = {{{orig}}};\n\n\
         const char MOVIE_NAMES[MOVIE_LOOK_CAP + 1][16] = {{{names}}};\n\
         const int8_t MOVIE_LUT_IDX[MOVIE_LOOK_CAP + 1] = {{{idxs}}};\n\n\
         static const uint32_t MOVIE_EC_STOCK[96] = {{{stock_ec}}};\n\
         static const int16_t COLOR_B8_STOCK[9] = {{{stock_base}}};\n\n\
         static const uint32_t MOVIE_EC[MOVIE_LOOK_CAP][96] = {{{ec_rows}}};\n\
         static const int16_t COLOR_B8[MOVIE_LOOK_CAP][9] = {{{b8_rows}}};\n",
        ec = addrs.record31_ec_pa,
        cc = addrs.movie_cc_pa,
        b8 = addrs.color_b8_pa,
        dv = addrs.dispatch_va,
        off = MOVIE_CC_CTX_OFF,
        patch = MOVIE_CC_HOOK_PATCH,
        resume = addrs.dispatch_va + MOVIE_CC_HOOK_PATCH,
        cap = cap,
        n = looks.len(),
        slots = n_slots,
        orig = orig,
        names = names.join(","),
        idxs = idxs.join(","),
        stock_ec = fmt_hex_u32(&stock.stock_ec),
        stock_base = fmt_dec(stock.stock_base_matrix.as_deref().unwrap_or(&[])),
        ec_rows = ec_rows.join(","),
        b8_rows = b8_rows.join(","),
    ))
}

/// Emit the multi-look movie header for one target, refusing when the profile does not record the
/// movie addresses or a look cannot supply a Movie variant.
pub fn emit_movie_header(target: &str, looks: &[(String, CompiledTables)]) -> Result<String> {
    let prof = known_target(target).ok_or_else(|| err(format!("unknown target {target}")))?;
    let addrs = movie_addresses(&prof)?;
    movie_header_text(prof.label, &addrs, looks)
}

pub fn emit_live_header(target: &str, looks: &[(String, CompiledTables)]) -> Result<String> {
    let prof = known_target(target).ok_or_else(|| err(format!("unknown target {target}")))?;
    prof.require_known()?;
    if looks.is_empty() {
        return Err(err("live header needs at least one preset"));
    }
    if looks.len() > smod_v2::LIVE_MAX_LOOKS {
        return Err(err(format!("live header carries at most {} looks, got {}", smod_v2::LIVE_MAX_LOOKS, looks.len())));
    }
    let stock = &looks[0].1;
    for (name, table) in looks.iter().skip(1) {
        if table.stock_ec != stock.stock_ec
            || table.stock_fc != stock.stock_fc
            || table.stock_a0 != stock.stock_a0
            || table.stock_a1 != stock.stock_a1
            || table.stock_b2 != stock.stock_b2
        {
            return Err(err(format!(
                "{name}: its stock tables differ from {}'s; live header stores one stock set",
                looks[0].0
            )));
        }
    }
    let n = looks.len() + 1;
    let mut names = vec!["\"Stock (Off)\"".to_string()];
    for (name, _) in looks {
        let short: String = name.chars().take(15).collect();
        names.push(format!("\"{}\"", c_escape_string(&short)));
    }
    let idxs = (0..n).map(|i| if i == 0 { "-1".into() } else { (i - 1).to_string() }).collect::<Vec<_>>().join(",");
    let mut ec = Vec::new();
    let mut fc = Vec::new();
    let mut a0 = Vec::new();
    let mut a1 = Vec::new();
    let mut b2 = Vec::new();
    let mut luts = Vec::new();
    for (_, table) in looks {
        ec.push(format!("{{{}}}", fmt_hex_u32(&table.ec)));
        fc.push(format!("{{{}}}", fmt_dec(&table.fc)));
        a0.push(format!("{{{}}}", fmt_dec(&table.a0)));
        a1.push(format!("{{{}}}", fmt_dec(&table.a1)));
        b2.push(format!("{{{}}}", fmt_dec(&table.b2)));
        luts.push(format!("{{{}}}", fmt_bytes(&table.refadr)));
    }
    Ok(format!(
        "/* Auto-generated by mods/film_sims/studio_core.py for FilmSimLive.mod ({label}) */\n#include <stdint.h>\n\n#define EC_GAMMA_PA 0x{ecpa:08x}u\n#define FC_GAMMA_PA 0x{fcpa:08x}u\n#define COLOR_A0_PA 0x{a0pa:08x}u\n#define COLOR_A1_PA 0x{a1pa:08x}u\n#define COLOR_B2_PA 0x{b2pa:08x}u\n#define CC_TUNING_PA 0x{cc:08x}u\n#define REFADR0_PA 0x{refpa:08x}u\n#define LIVE_N_PRESETS {n}u\n\nconst char LIVE_NAMES[{n}][16] = {{{names}}};\nconst int8_t LIVE_LUT_IDX[{n}] = {{{idxs}}};\n\nconst uint32_t EC_GAMMA_STOCK[96] = {{{stock_ec}}};\nconst uint16_t FC_GAMMA_STOCK[96] = {{{stock_fc}}};\nconst int16_t COLOR_A0_STOCK[9] = {{{stock_a0}}};\nconst int16_t COLOR_A1_STOCK[9] = {{{stock_a1}}};\nconst int16_t COLOR_B2_STOCK[9] = {{{stock_b2}}};\n\nconst uint32_t LIVE_EC[{pn}][96] = {{{ec}}};\nconst uint16_t LIVE_FC[{pn}][96] = {{{fc}}};\nconst int16_t LIVE_A0[{pn}][9] = {{{a0}}};\nconst int16_t LIVE_A1[{pn}][9] = {{{a1}}};\nconst int16_t LIVE_B2[{pn}][9] = {{{b2}}};\nconst uint8_t LIVE_REFADR[{pn}][1215] = {{{luts}}};\n",
        label = prof.label,
        ecpa = prof.ec_gamma_pa,
        fcpa = prof.fc_gamma_pa,
        a0pa = prof.color_a0_pa,
        a1pa = prof.color_a1_pa,
        b2pa = prof.color_b2_pa,
        cc = prof.cc_tuning_pa,
        refpa = prof.refadr0_pa,
        names = names.join(","),
        stock_ec = fmt_hex_u32(&stock.stock_ec),
        stock_fc = fmt_dec(&stock.stock_fc),
        stock_a0 = fmt_dec(&stock.stock_a0),
        stock_a1 = fmt_dec(&stock.stock_a1),
        stock_b2 = fmt_dec(&stock.stock_b2),
        pn = looks.len(),
        ec = ec.join(","),
        fc = fc.join(","),
        a0 = a0.join(","),
        a1 = a1.join(","),
        b2 = b2.join(","),
        luts = luts.join(","),
    ))
}

#[derive(Clone, Debug)]
pub struct Cube {
    pub size: usize,
    pub domain_min: [f64; 3],
    pub domain_max: [f64; 3],
    pub table: Vec<f64>,
    pub title: String,
}

pub fn parse_cube(text: &str) -> Result<Cube> {
    let mut size = None;
    let mut dmin = [0.0; 3];
    let mut dmax = [1.0; 3];
    let mut title = String::new();
    let mut rows = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let parts: Vec<&str> = line.split_whitespace().collect();
        let key = parts[0].to_ascii_uppercase();
        match key.as_str() {
            "TITLE" => title = line[5..].trim().trim_matches('"').to_string(),
            "LUT_3D_SIZE" => {
                if parts.len() < 2 {
                    return Err(err("LUT_3D_SIZE missing value"));
                }
                size = Some(parts[1].parse::<usize>().map_err(|e| err(e.to_string()))?);
            }
            "LUT_1D_SIZE" => return Err(err("1D .cube LUTs are not supported")),
            "LUT_3D_INPUT_RANGE" => {
                if parts.len() < 3 {
                    return Err(err("LUT_3D_INPUT_RANGE requires two values"));
                }
                let low: f64 = parts[1].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?;
                let high: f64 = parts[2].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?;
                dmin = [low; 3];
                dmax = [high; 3];
            }
            "DOMAIN_MIN" => dmin = parse3(&parts[1..])?,
            "DOMAIN_MAX" => dmax = parse3(&parts[1..])?,
            other if other.starts_with("LUT_") || other.starts_with("DOMAIN_") => {}
            _ => {
                if parts.len() < 3 {
                    return Err(err("cube data row requires 3 values"));
                }
                let r: f64 = parts[0].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?;
                let g: f64 = parts[1].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?;
                let b: f64 = parts[2].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?;
                rows.extend([r, g, b]);
            }
        }
    }
    let size = size.ok_or_else(|| err("LUT_3D_SIZE must be at least 2"))?;
    if !(2..=256).contains(&size) {
        return Err(err("LUT_3D_SIZE must be in 2..=256"));
    }
    for c in 0..3 {
        if !dmin[c].is_finite() || !dmax[c].is_finite() || dmax[c] <= dmin[c] {
            return Err(err("invalid cube domain bounds"));
        }
    }
    let n_rows = size.checked_mul(size).and_then(|v| v.checked_mul(size)).ok_or_else(|| err("LUT_3D_SIZE overflow"))?;
    if rows.len() != n_rows * 3 {
        return Err(err(format!("expected {n_rows} rows")));
    }
    let mut table = vec![0.0; rows.len()];
    for b in 0..size {
        for g in 0..size {
            for r in 0..size {
                let src = ((b * size + g) * size + r) * 3;
                let dst = ((r * size + g) * size + b) * 3;
                table[dst..dst + 3].copy_from_slice(&rows[src..src + 3]);
            }
        }
    }
    Ok(Cube { size, domain_min: dmin, domain_max: dmax, table, title })
}

fn parse3(parts: &[&str]) -> Result<[f64; 3]> {
    if parts.len() < 3 {
        return Err(err("expected 3 domain values"));
    }
    Ok([
        parts[0].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?,
        parts[1].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?,
        parts[2].parse().map_err(|e: std::num::ParseFloatError| err(e.to_string()))?,
    ])
}

pub fn cube_to_text(cube: &Cube) -> String {
    let mut out = format!(
        "TITLE \"{}\"\nLUT_3D_SIZE {}\nDOMAIN_MIN {} {} {}\nDOMAIN_MAX {} {} {}\n",
        cube.title, cube.size, cube.domain_min[0], cube.domain_min[1], cube.domain_min[2], cube.domain_max[0], cube.domain_max[1], cube.domain_max[2]
    );
    let n = cube.size;
    for b in 0..n {
        for g in 0..n {
            for r in 0..n {
                let i = ((r * n + g) * n + b) * 3;
                out.push_str(&format!("{:.6} {:.6} {:.6}\n", cube.table[i], cube.table[i + 1], cube.table[i + 2]));
            }
        }
    }
    out
}

pub fn sample_cube(cube: &Cube, raw: &[f64]) -> Vec<f64> {
    let mut unit = Vec::with_capacity(raw.len());
    for px in raw.chunks(3) {
        for c in 0..3 {
            let span = cube.domain_max[c] - cube.domain_min[c];
            let norm = if span.abs() > 1e-12 { (px[c] - cube.domain_min[c]) / span } else { 0.0 };
            unit.push(norm * (cube.size - 1) as f64);
        }
    }
    bionz_core::trilinear(&cube.table, [cube.size; 3], 3, &unit)
}

/// Planes are dY, dCb, dCr in natural node order. This is the Film Sims RefAdr layout.
pub fn pack_refadr(delta: &[i8]) -> Vec<u8> {
    let nodes = delta.len() / 3;
    let mut out = Vec::with_capacity(nodes * 3);
    for plane in 0..3 {
        for node in 0..nodes {
            out.push(delta[node * 3 + plane] as u8);
        }
    }
    out
}

/// `fit @ stock`, then the diagonal restores the stock row sum. Python `round` is half-to-even.
pub fn compose_stock_matrix(stock: &[i16], fit: &[i16], matrix_q: i32) -> [i16; 9] {
    let q = matrix_q as f64;
    let mut out = [0i16; 9];
    for row in 0..3 {
        let mut values = [0i64; 3];
        for col in 0..3 {
            let mut acc = 0.0;
            for k in 0..3 {
                acc += fit[row * 3 + k] as f64 / q * stock[k * 3 + col] as f64;
            }
            values[col] = bionz_core::np_rint(acc) as i64;
        }
        let target: i64 = stock[row * 3..row * 3 + 3].iter().map(|v| *v as i64).sum();
        let sum: i64 = values.iter().sum();
        values[row] -= sum - target;
        for col in 0..3 {
            out[row * 3 + col] = values[col] as i16;
        }
    }
    out
}

fn sample_gamma(x: f64, gamma: &[u16], gamma_max: f64) -> f64 {
    let n = gamma.len();
    let pos = x.clamp(0.0, 1.0) * (n - 1) as f64;
    let i = (pos.floor() as usize).min(n - 2);
    let t = pos - i as f64;
    let a = gamma[i] as f64 / gamma_max;
    let b = gamma[i + 1] as f64 / gamma_max;
    a * (1.0 - t) + b * t
}

fn linear_to_srgb(x: f64) -> f64 {
    let x = x.clamp(0.0, 1.0);
    if x <= 0.003_130_8 {
        12.92 * x
    } else {
        1.055 * x.powf(1.0 / 2.4) - 0.055
    }
}

/// Evaluate a fitted 96-knot display-referred curve directly at each Movie EC knot position
/// `linear_to_srgb(knot / 8191.0)` so highlights above `stock_ec`'s plateau keep smooth gradation.
pub fn apply_movie_gamma(gamma: &[u16], gamma_max: i32, exponents: &[u8; 9]) -> Vec<u32> {
    let max = gamma_max as f64;
    let Some(knots) = bionz_core::ec_knot_positions(exponents) else {
        return Vec::new();
    };
    let mut ec = Vec::with_capacity(96);
    let mut last = 0i64;
    for k in knots {
        let s = linear_to_srgb(k as f64 / 8191.0);
        let mapped = bionz_core::np_rint(sample_gamma(s, gamma, max) * 1023.0).clamp(0.0, 1023.0) as i64;
        last = last.max(mapped);
        ec.push((last as u32) << 6);
    }
    ec
}

/// Map stock EC (`10-bit << 6`) and FC (10-bit) through a fitted 96-knot curve, then force them monotonic.
pub fn apply_fitted_gamma(stock_ec: &[u32], stock_fc: &[u16], gamma: &[u16], gamma_max: i32) -> (Vec<u32>, Vec<u16>) {
    let max = gamma_max as f64;
    let mut fc = Vec::with_capacity(stock_fc.len());
    let mut last = 0i64;
    for value in stock_fc {
        let mapped = bionz_core::np_rint(sample_gamma(*value as f64 / 1023.0, gamma, max) * 1023.0).clamp(0.0, 1023.0) as i64;
        last = last.max(mapped);
        fc.push(last as u16);
    }
    let mut ec = Vec::with_capacity(stock_ec.len());
    last = 0;
    for value in stock_ec {
        let code = (value >> 6) as f64 / 1023.0;
        let mapped = bionz_core::np_rint(sample_gamma(code, gamma, max) * 1023.0).clamp(0.0, 1023.0) as i64;
        last = last.max(mapped);
        ec.push((last as u32) << 6);
    }
    (ec, fc)
}

#[cfg(test)]
fn to_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0xf) as usize] as char);
    }
    out
}

/// The same chain with the target's stock tables and an empty residual LUT: the camera without the look.
pub fn stock_params_from_compiled(table: &CompiledTables) -> bionz_core::IntegerParams {
    integer_params_from_stock(table)
}

const Q10_IDENTITY: [i32; 9] = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024];

fn invert3(m: [[f64; 3]; 3]) -> Option<[[f64; 3]; 3]> {
    let det = m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
    if det.abs() < 1e-9 {
        return None;
    }
    let inv = [
        [
            (m[1][1] * m[2][2] - m[1][2] * m[2][1]) / det,
            (m[0][2] * m[2][1] - m[0][1] * m[2][2]) / det,
            (m[0][1] * m[1][2] - m[0][2] * m[1][1]) / det,
        ],
        [
            (m[1][2] * m[2][0] - m[1][0] * m[2][2]) / det,
            (m[0][0] * m[2][2] - m[0][2] * m[2][0]) / det,
            (m[0][2] * m[1][0] - m[0][0] * m[1][2]) / det,
        ],
        [
            (m[1][0] * m[2][1] - m[1][1] * m[2][0]) / det,
            (m[0][1] * m[2][0] - m[0][0] * m[2][1]) / det,
            (m[0][0] * m[1][1] - m[0][1] * m[1][0]) / det,
        ],
    ];
    Some(inv)
}

/// `M_sim * M_stock^-1` in Q10, rounded the way Python's `round` does, with each row adjusted on
/// the diagonal so it sums to `1024`. This is the look's *relative* matrix: applied after
/// `cam_to_srgb` it must not apply the stock A0 green boost a second time.
pub fn relative_q10_matrix(sim: &[i16], stock: &[i16]) -> [i32; 9] {
    if sim.len() < 9 || stock.len() < 9 {
        return Q10_IDENTITY;
    }
    let mut ms = [[0.0f64; 3]; 3];
    let mut mk = [[0.0f64; 3]; 3];
    for r in 0..3 {
        for c in 0..3 {
            ms[r][c] = sim[r * 3 + c] as f64 / 1024.0;
            mk[r][c] = stock[r * 3 + c] as f64 / 1024.0;
        }
    }
    let Some(inv) = invert3(mk) else { return Q10_IDENTITY };
    let mut out = [0i32; 9];
    for r in 0..3 {
        for c in 0..3 {
            let acc = ms[r][0] * inv[0][c] + ms[r][1] * inv[1][c] + ms[r][2] * inv[2][c];
            out[r * 3 + c] = bionz_core::np_rint(acc * 1024.0) as i32;
        }
        let sum: i32 = out[r * 3..r * 3 + 3].iter().sum();
        out[r * 3 + r] -= sum - 1024;
    }
    out
}

/// Compose the preset's FC transfer (defined by `sim` over `stock`'s output axis) onto `base`.
/// `out[i] = interp(sim, k)` where `k` is the index whose `stock[k]` equals `base[i]`, i.e. the
/// relative tone delta the film look applies in the stock curve's own output space. Monotone by
/// construction; `sim == stock` returns `base` unchanged.
pub fn compose_relative_fc(base: &[i32; 96], sim: &[u16], stock: &[u16]) -> [i32; 96] {
    if sim.len() < 96 || stock.len() < 96 {
        return *base;
    }
    let simf: Vec<f64> = sim[..96].iter().map(|v| *v as f64).collect();
    let mut out = [0i32; 96];
    for (i, b) in base.iter().enumerate() {
        let x = (*b as f64).clamp(0.0, 1023.0);
        let mut idx = if x <= stock[0] as f64 {
            0.0
        } else {
            95.0
        };
        if x > stock[0] as f64 && x < stock[95] as f64 {
            for k in 0..95 {
                let (a, c) = (stock[k] as f64, stock[k + 1] as f64);
                if x >= a && x <= c {
                    idx = if c > a { k as f64 + (x - a) / (c - a) } else { (k + 1) as f64 };
                    break;
                }
            }
        }
        let k = idx.floor().clamp(0.0, 94.0) as usize;
        let t = (idx - k as f64).clamp(0.0, 1.0);
        let y = simf[k] * (1.0 - t) + simf[k + 1] * t;
        out[i] = bionz_core::np_rint(y).clamp(0.0, 1023.0) as i32;
    }
    for i in 1..96 {
        out[i] = out[i].max(out[i - 1]);
    }
    out
}

/// Fill the still-JPEG chain into `params`: `cam_to_srgb` as `base_matrix` (unless the preset
/// embeds one), the preset's relative Q10 look matrix, and its relative tone composed onto the
/// calibrated still Standard FC. EC is bypassed and FC runs; output is full range.
pub fn apply_still_jpeg_look(params: &mut bionz_core::IntegerParams, table: &CompiledTables, cam_to_srgb: Option<[i32; 9]>) {
    if let Some(m) = &table.base_matrix {
        for (slot, v) in params.base_matrix.iter_mut().zip(m) {
            *slot = *v as i32;
        }
    } else if let Some(m) = cam_to_srgb {
        params.base_matrix = m;
    }
    params.color_matrix = relative_q10_matrix(&table.a0, &table.stock_a0);
    params.fc = compose_relative_fc(&bionz_core::STILL_STANDARD_FC, &table.fc, &table.stock_fc);
    params.bypass[6] = true;
    params.bypass[7] = false;
    params.legal_range = false;
}

/// A full `IntegerParams` for the still-JPEG look chain (see [`apply_still_jpeg_look`]).
pub fn still_jpeg_params_from_compiled(table: &CompiledTables, cam_to_srgb: Option<[i32; 9]>) -> bionz_core::IntegerParams {
    let mut params = integer_params_from_compiled(table);
    apply_still_jpeg_look(&mut params, table, cam_to_srgb);
    params
}

/// The same still-JPEG chain with the calibrated stock curve and an identity matrix: side B.
pub fn still_jpeg_stock_params(cam_to_srgb: Option<[i32; 9]>) -> bionz_core::IntegerParams {
    let mut params = bionz_core::IntegerParams::default();
    if let Some(m) = cam_to_srgb {
        params.base_matrix = m;
    }
    params.color_matrix = Q10_IDENTITY;
    params.fc = bionz_core::STILL_STANDARD_FC;
    params.bypass[6] = true;
    params.bypass[7] = false;
    params.legal_range = false;
    params
}

/// Fill the Movie EC chain: `base_matrix` from the preset BZX2 (or `cam_to_srgb`), the preset's
/// absolute A0 matrix, EC record-31 knots and the residual LUT. FC is bypassed; the encoder runs
/// legal or full range as requested. Mirrors [`apply_still_jpeg_look`] for the Movie domain.
pub fn apply_movie_look(
    params: &mut bionz_core::IntegerParams,
    table: &CompiledTables,
    cam_to_srgb: Option<[i32; 9]>,
    legal: bool,
) {
    if let Some(m) = &table.base_matrix {
        for (slot, v) in params.base_matrix.iter_mut().zip(m) {
            *slot = *v as i32;
        }
    } else if let Some(m) = cam_to_srgb {
        params.base_matrix = m;
    }
    for index in 0..9 {
        if let Some(value) = table.a0.get(index) {
            params.color_matrix[index] = *value as i32;
        }
    }
    if let Some(knots) = table.ec_exponents.as_ref().and_then(bionz_core::ec_knot_positions) {
        params.ec_knots = knots;
    }
    params.bypass[6] = false;
    params.bypass[7] = true;
    params.legal_range = legal;
}

/// Apply the advanced routing overrides on top of a mode-built chain.
///
/// `Auto` keeps whatever the mode set (preset BZX2 or `cam_to_srgb` for the base; the mode's own
/// matrix for the colour stage). `lut_strength` scales the RefAdr delta toward zero without touching
/// the stock tables. `ec_record = Some(31)` selects record-31 knots, `Some(0)` uniform knots.
pub fn apply_routing(
    params: &mut bionz_core::IntegerParams,
    table: &CompiledTables,
    routing: &bionz_core::IspRouting,
    cam_to_srgb: Option<[i32; 9]>,
) {
    use bionz_core::BaseMatrixSource;
    match routing.base_matrix_source {
        BaseMatrixSource::Auto => {
            if let Some(m) = &table.base_matrix {
                for (slot, v) in params.base_matrix.iter_mut().zip(m) {
                    *slot = *v as i32;
                }
            }
        }
        BaseMatrixSource::CameraToSrgb => {
            if let Some(m) = cam_to_srgb {
                params.base_matrix = m;
            }
        }
        BaseMatrixSource::PresetBaseMatrix => {
            params.base_matrix = match &table.base_matrix {
                Some(m) if m.len() >= 9 => {
                    let mut out = Q10_IDENTITY;
                    for i in 0..9 {
                        out[i] = m[i] as i32;
                    }
                    out
                }
                _ => Q10_IDENTITY,
            };
        }
        BaseMatrixSource::Identity => params.base_matrix = Q10_IDENTITY,
    }
    use bionz_core::ColorMatrixMode;
    let absolute = |m: &[i16]| -> [i32; 9] {
        let mut out = Q10_IDENTITY;
        for i in 0..9 {
            if let Some(v) = m.get(i) {
                out[i] = *v as i32;
            }
        }
        out
    };
    params.color_matrix = match routing.color_matrix_mode {
        ColorMatrixMode::Auto => params.color_matrix,
        ColorMatrixMode::RelativeToStock => relative_q10_matrix(&table.a0, &table.stock_a0),
        ColorMatrixMode::AbsoluteA0 => absolute(&table.a0),
        ColorMatrixMode::AbsoluteA1 => absolute(&table.a1),
        ColorMatrixMode::AbsoluteB2 => absolute(&table.b2),
    };
    bionz_core::scale_lut(&mut params.delta, routing.lut_strength);
    match routing.ec_record {
        Some(31) => {
            if let Some(knots) = bionz_core::ec_knot_positions(&bionz_core::EC_RECORD31_EXPONENTS) {
                params.ec_knots = knots;
            }
        }
        Some(0) => params.ec_knots = bionz_core::uniform_ec_knots(),
        _ => {}
    }
}

impl Bzlook {
    /// The Photo (`compiled/<target>.bin`) or Movie (`compiled/<target>_movie.bin`) table.
    pub fn table_for(&self, target: &str, movie: bool) -> Option<&CompiledTables> {
        let set = if movie { &self.compiled_movie } else { &self.compiled };
        set.iter().find(|(k, _)| k == target).map(|(_, t)| t)
    }

    /// Movie table with the documented fallback to the Photo table for older presets.
    pub fn movie_table_or_photo(&self, target: &str) -> Option<(&CompiledTables, bool)> {
        self.table_for(target, true).map(|t| (t, true)).or_else(|| self.table_for(target, false).map(|t| (t, false)))
    }
}


pub fn integer_params_from_compiled(table: &CompiledTables) -> bionz_core::IntegerParams {
    let mut params = bionz_core::IntegerParams::default();
    if let Some(m) = &table.base_matrix {
        for (slot, v) in params.base_matrix.iter_mut().zip(m) {
            *slot = *v as i32;
        }
    }
    if let Some(knots) = table.ec_exponents.as_ref().and_then(bionz_core::ec_knot_positions) {
        params.ec_knots = knots;
    }
    if (1..=8).contains(&table.lut_level) {
        params.lut_level = table.lut_level as i32;
    }
    for (index, value) in table.ec.iter().take(96).enumerate() {
        params.ec[index] = ((*value >> 6) as i32).clamp(0, 1023) * 4095 / 1023;
    }
    for (index, value) in table.fc.iter().take(96).enumerate() {
        params.fc[index] = (*value as i32).clamp(0, 1023);
    }
    for index in 0..9 {
        if let Some(value) = table.a0.get(index) {
            params.color_matrix[index] = *value as i32;
        }
    }
    let nodes = 5 * 9 * 9;
    if table.refadr.len() >= nodes * 3 {
        for node in 0..nodes {
            params.delta[node * 3] = table.refadr[node] as i8;
            params.delta[node * 3 + 1] = table.refadr[nodes + node] as i8;
            params.delta[node * 3 + 2] = table.refadr[nodes * 2 + node] as i8;
        }
    }
    params
}

/// The same chain built from the table's recorded *stock* arrays: the camera without the look.
///
/// This is the lint baseline (see [`look_lint`]) so the five gates measure what the look adds,
/// and it is also the shape of the stock tables the mods restore when a look turns off.
pub fn integer_params_from_stock(table: &CompiledTables) -> bionz_core::IntegerParams {
    let mut params = bionz_core::IntegerParams::default();
    if let Some(m) = &table.stock_base_matrix {
        for (slot, v) in params.base_matrix.iter_mut().zip(m) {
            *slot = *v as i32;
        }
    }
    if let Some(knots) = table.ec_exponents.as_ref().and_then(bionz_core::ec_knot_positions) {
        params.ec_knots = knots;
    }
    for (index, value) in table.stock_ec.iter().take(96).enumerate() {
        params.ec[index] = ((*value >> 6) as i32).clamp(0, 1023) * 4095 / 1023;
    }
    for (index, value) in table.stock_fc.iter().take(96).enumerate() {
        params.fc[index] = (*value as i32).clamp(0, 1023);
    }
    for index in 0..9 {
        if let Some(value) = table.stock_a0.get(index) {
            params.color_matrix[index] = *value as i32;
        }
    }
    params
}

/// The Movie EC chain with the stock tables and the stock `B8` base matrix: the lint baseline for
/// a Movie look.  Mirrors [`apply_movie_look`] so the two renders differ only by the look.
pub fn movie_stock_params(table: &CompiledTables, legal: bool) -> bionz_core::IntegerParams {
    let mut params = integer_params_from_stock(table);
    params.bypass[6] = false;
    params.bypass[7] = true;
    params.legal_range = legal;
    params
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn root() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../..")
    }

    #[test]
    fn a6lt_matches_golden_blob() {
        let profile = Profile::a6400();
        let stages: serde_json::Value = serde_json::from_str(include_str!("../../../../../artifacts/tests/bionz-golden/stages.json")).unwrap();
        let gamma: Vec<u16> = stages["gamma_u16"].as_array().unwrap().iter().map(|v| v.as_i64().unwrap() as u16).collect();
        let matrix_v: Vec<i16> = stages["matrix_i16"].as_array().unwrap().iter().map(|v| v.as_i64().unwrap() as i16).collect();
        let mut matrix = [0i16; 9];
        matrix.copy_from_slice(&matrix_v);
        let delta: Vec<i8> = stages["delta_i8"].as_array().unwrap().iter().map(|v| v.as_i64().unwrap() as i8).collect();
        let preset = OraclePreset { gamma, matrix, delta };
        let blob = pack_a6lt(&preset, &profile).unwrap();
        assert_eq!(to_hex(&blob), stages["pack_preset_hex"].as_str().unwrap());
        let back = unpack_a6lt(&blob, &profile).unwrap();
        assert_eq!(back.gamma, preset.gamma);
        assert_eq!(back.matrix, preset.matrix);
        assert_eq!(back.delta, preset.delta);
        let a6lt = std::fs::read(root().join("apps/lut-converter/exported/arri-logc3-awg3.a6lt")).unwrap();
        let imported = unpack_a6lt(&a6lt, &profile).unwrap();
        let again = pack_a6lt(&imported, &profile).unwrap();
        assert_eq!(again, a6lt);
    }

    #[test]
    fn headers_match_python() {
        let order = [
            "classic-chrome",
            "classic-neg",
            "portra-400",
            "gold-200",
            "vision3-800t",
            "eterna",
            "eterna-bleach-bypass",
            "pro-negative",
            "reala-ace",
            "velvia",
            "astia",
            "acros",
        ];
        let data_h = root().join("artifacts/tests/bionz-golden/film_sim_data.h");
        let live_h = root().join("artifacts/tests/bionz-golden/film_sim_live_data.h");
        if !data_h.is_file() || !live_h.is_file() {
            return;
        }
        let dir = root().join("mods/film_sims/presets");
        let mut looks = Vec::new();
        for name in order {
            let look = load_bzlook(&dir.join(format!("{name}.bzlook"))).unwrap();
            let table = look.compiled.iter().find(|(k, _)| k == "a6400").unwrap().1.clone();
            if name == "classic-chrome" {
                let header = emit_film_sim_data(&look.meta.name, "a6400", &table).unwrap();
                let expect = std::fs::read_to_string(&data_h).unwrap().replace("\r\n", "\n");
                assert_eq!(header, expect);
            }
            looks.push((look.meta.name, table));
        }
        let live = emit_live_header("a6400", &looks).unwrap();
        let expect = std::fs::read_to_string(&live_h).unwrap().replace("\r\n", "\n");
        assert_eq!(live, expect);
    }

    #[test]
    fn cube_roundtrip_sample() {
        let text = "LUT_3D_SIZE 2\nLUT_3D_INPUT_RANGE 0.2 0.8\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n";
        let cube = parse_cube(text).unwrap();
        let sampled = sample_cube(&cube, &[0.2, 0.5, 0.8]);
        assert!((sampled[0] - 0.0).abs() < 1e-9);
        assert!((sampled[1] - 0.5).abs() < 1e-9);
        assert!((sampled[2] - 1.0).abs() < 1e-9);
        let again = parse_cube(&cube_to_text(&cube)).unwrap();
        assert_eq!(again.table.len(), cube.table.len());
    }

    #[test]
    fn identity_matrix_keeps_stock_row_sums() {
        let stock = [1241i16, -205, -12, 62, 1116, -154, 30, -251, 1245];
        let fit = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024];
        let out = compose_stock_matrix(&stock, &fit, 1024);
        assert_eq!(out, stock);
        let gamma: Vec<u16> = (0..96).map(|i| (i * 4095 / 95) as u16).collect();
        let (ec, fc) = apply_fitted_gamma(&[0, 1023 << 6], &[0, 1023], &gamma, 4095);
        assert!(ec[0] <= ec[1]);
        assert!(fc[0] <= fc[1]);
        let delta = [1i8, 2, 3, 4, 5, 6];
        assert_eq!(pack_refadr(&delta), vec![1, 4, 2, 5, 3, 6]);
        let look = load_bzlook(&root().join("mods/film_sims/presets/classic-chrome.bzlook")).unwrap();
        let table = &look.compiled.iter().find(|(key, _)| key == "a6400").unwrap().1;
        let params = integer_params_from_compiled(table);
        assert_eq!(params.color_matrix[0], table.a0[0] as i32);
        assert!(params.delta.iter().any(|value| *value != 0));
    }

    #[test]
    fn movie_variant_round_trips_and_routing_overrides_the_chain() {
        use bionz_core::{BaseMatrixSource, ColorMatrixMode, IspRouting};
        let path = root().join("mods/film_sims/presets/gold-200.bzlook");
        let look = load_bzlook(&path).unwrap();
        let (movie, is_movie) = look.movie_table_or_photo("a6400").unwrap();
        assert!(is_movie, "shipped presets carry a Movie variant");
        assert_eq!(movie.ec_exponents, Some(bionz_core::EC_RECORD31_EXPONENTS));
        let cam = [1241, -205, -12, 62, 1116, -154, 30, -251, 1245];
        let mut params = integer_params_from_compiled(movie);
        apply_movie_look(&mut params, movie, Some(cam), true);
        assert!(!params.bypass[6]);
        assert!(params.bypass[7]);
        assert!(params.legal_range);
        assert_eq!(params.base_matrix, cam, "Movie base falls back to cam_to_srgb when the preset has no BZX2 base");
        assert_eq!(params.ec_knots, bionz_core::ec_knot_positions(&bionz_core::EC_RECORD31_EXPONENTS).unwrap());
        // Manual routing: identity base, absolute A1, LUT off, uniform knots.
        let routing = IspRouting {
            base_matrix_source: BaseMatrixSource::Identity,
            color_matrix_mode: ColorMatrixMode::AbsoluteA1,
            lut_strength: 0.0,
            ec_record: Some(0),
        };
        apply_routing(&mut params, movie, &routing, Some(cam));
        assert_eq!(params.base_matrix, Q10_IDENTITY);
        for i in 0..9 {
            assert_eq!(params.color_matrix[i], movie.a1[i] as i32);
        }
        assert!(params.delta.iter().all(|v| *v == 0));
        assert_eq!(params.ec_knots, bionz_core::uniform_ec_knots());
        // A preset without a Movie variant falls back to its Photo table.
        let mut no_movie = look.clone();
        no_movie.compiled_movie.clear();
        let (fallback, is_movie) = no_movie.movie_table_or_photo("a6400").unwrap();
        assert!(!is_movie);
        assert_eq!(fallback.a0, look.compiled[0].1.a0);
        // Round-trip preserves both variants.
        let dir = root().join("apps/isp-studio/target/preset-movie-roundtrip");
        std::fs::create_dir_all(&dir).unwrap();
        let out = dir.join("gold-200.bzlook");
        store_bzlook(&out, &look).unwrap();
        let back = load_bzlook(&out).unwrap();
        assert_eq!(back.compiled_movie.len(), look.compiled_movie.len());
        assert_eq!(back.compiled_movie[0].1.ec, look.compiled_movie[0].1.ec);
        assert_eq!(back.compiled_movie[0].1.refadr, look.compiled_movie[0].1.refadr);
        assert_eq!(back.compiled[0].1.fc, look.compiled[0].1.fc);
    }

    #[test]
    fn a6400_8257_movie_variant_derives_from_the_slog3_stock() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/classic-chrome.bzlook")).unwrap();
        let donor = look.table_for("a6400", true).unwrap().clone();
        let derived = movie_variant_for("a6400_8257", &look).unwrap();
        assert_eq!(derived.target, "a6400_8257");
        assert_eq!(derived.avcam_sha256, stock_a6400_8257::avcam_sha256_bytes());
        assert_eq!(derived.stock_ec, stock_a6400_8257::RECORD31_EC_SLOG3.to_vec());
        assert_eq!(derived.ec_exponents, Some(bionz_core::EC_RECORD31_EXPONENTS));
        // The look's fit is the movie-domain fit and is target-portable (S-Log3 stock).
        assert_eq!(derived.ec, donor.ec);
        assert_eq!(derived.fc, donor.fc);
        assert_eq!(derived.refadr, donor.refadr);
        assert_eq!(derived.stock_a0, donor.stock_a0);
        // The 8.2.5.7 B8 matrix is baked on top of the derived variant.
        let mut baked = derived;
        bake_camera_b8("a6400_8257", &mut baked).unwrap();
        assert_eq!(baked.base_matrix.as_deref(), Some(&stock_a6400_8257::STOCK_B8[..]));

        // No Movie variant at all: refuse instead of deriving from the Photo table.
        let mut no_movie = look.clone();
        no_movie.compiled_movie.clear();
        let message = movie_variant_for("a6400_8257", &no_movie).unwrap_err().to_string();
        assert!(message.contains("Movie variant"), "{message}");
    }

    #[test]
    fn movie_variant_derivation_refuses_a_non_slog3_donor() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/classic-chrome.bzlook")).unwrap();
        let mut wrong_stock = look.clone();
        for (_, donor) in &mut wrong_stock.compiled_movie {
            donor.stock_ec[0] += 1;
        }
        let message = movie_variant_for("a6400_8257", &wrong_stock).unwrap_err().to_string();
        assert!(message.contains("S-Log3"), "{message}");
        let mut wrong_knots = look;
        for (_, donor) in &mut wrong_knots.compiled_movie {
            donor.ec_exponents = None;
        }
        let message = movie_variant_for("a6400_8257", &wrong_knots).unwrap_err().to_string();
        assert!(message.contains("record-31"), "{message}");
    }

    #[test]
    fn movie_header_refuses_mixed_stock_and_too_many_looks() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/classic-chrome.bzlook")).unwrap();
        let mut table = movie_variant_for("a6400_8257", &look).unwrap();
        bake_camera_b8("a6400_8257", &mut table).unwrap();
        let addrs = movie_addresses(&known_target("a6400_8257").unwrap()).unwrap();
        let one = ("Classic Chrome".to_string(), table.clone());
        assert!(movie_header_text("x", &addrs, std::slice::from_ref(&one)).is_ok());
        let message = movie_header_text("x", &addrs, &[]).unwrap_err().to_string();
        assert!(message.contains("at least one"), "{message}");
        let many: Vec<(String, CompiledTables)> = (0..smod_v2::LIVE_MAX_LOOKS + 1).map(|_| one.clone()).collect();
        let message = movie_header_text("x", &addrs, &many).unwrap_err().to_string();
        assert!(message.contains("at most 20"), "{message}");
        let mut other = table;
        other.stock_ec[0] += 1;
        let message = movie_header_text("x", &addrs, &[one, ("Other".to_string(), other)])
            .unwrap_err()
            .to_string();
        assert!(message.contains("stock tables differ"), "{message}");
    }

    #[test]
    fn movie_chain_is_legal_range_and_differs_from_stock() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/gold-200.bzlook")).unwrap();
        let (movie, _) = look.movie_table_or_photo("a6400").unwrap();
        let cam = [1241, -205, -12, 62, 1116, -154, 30, -251, 1245];
        let mut look_params = integer_params_from_compiled(movie);
        apply_movie_look(&mut look_params, movie, Some(cam), true);
        let mut stock_params = stock_params_from_compiled(movie);
        stock_params.bypass[6] = false;
        stock_params.bypass[7] = true;
        stock_params.legal_range = true;
        if stock_params.base_matrix == Q10_IDENTITY {
            stock_params.base_matrix = cam;
        }
        // A neutral ramp through the Movie EC + matrix + LUT.
        let pixels: Vec<bionz_core::RgbI> = (0..256)
            .map(|i| {
                let v = i * 4095 / 255;
                bionz_core::RgbI { r: v, g: v, b: v }
            })
            .collect();
        let look_taps = bionz_core::integer_pipeline(&pixels, 256, &look_params);
        let stock_taps = bionz_core::integer_pipeline(&pixels, 256, &stock_params);
        assert!(look_taps.iter().all(|t| (16..=235).contains(&t.encoded_y)), "Y must stay legal");
        assert!(look_taps.iter().all(|t| (16..=240).contains(&t.encoded_cb) && (16..=240).contains(&t.encoded_cr)));
        assert!(look_taps.iter().zip(&stock_taps).any(|(a, b)| a.encoded_y != b.encoded_y), "the look must change the Movie chain");
    }

    #[test]
    fn stock_tables_for_the_packaged_8257_image_are_verified() {
        let sha = stock_a6400_8257::avcam_sha256_bytes();
        assert_eq!(sha, known_target("a6400_8257").unwrap().avcam_sha256_bytes().unwrap());
        assert_ne!(sha, stock_a6400::avcam_sha256_bytes(), "8.2.5.7 and 8.2.6.0 are different images");
        assert_eq!(stock_a6400_8257::EC_REC28_V1_PA, 0x03E3_E6CC);
        assert_eq!(stock_a6400_8257::FC_TBL0_PA, 0x03E7_84F0);
        assert_eq!(stock_a6400_8257::RECORD31_EC_SLOG3_PA, 0x03E3_C9D8);
        assert_eq!(stock_a6400_8257::EC_REC28_V1[..3], [2432, 4352, 6016]);
        assert_eq!(stock_a6400_8257::FC_TBL0[..3], [9, 24, 40]);
        assert_eq!(stock_a6400_8257::RECORD31_EC_SLOG3[..4], [0x1500, 0x2100, 0x29C0, 0x3040]);
        assert!(stock_a6400_8257::EC_REC28_V1.windows(2).all(|w| w[0] <= w[1]));
    }

    #[test]
    fn shipped_presets_carry_the_verified_avcam_stock() {
        let sha = stock_a6400::avcam_sha256_bytes();
        let order = [
            "classic-chrome",
            "classic-neg",
            "portra-400",
            "gold-200",
            "vision3-800t",
            "eterna",
            "eterna-bleach-bypass",
            "pro-negative",
            "reala-ace",
            "velvia",
            "astia",
            "acros",
        ];
        let dir = root().join("mods/film_sims/presets");
        for name in order {
            let look = load_bzlook(&dir.join(format!("{name}.bzlook"))).unwrap();
            for target in ["a6400", "a6100"] {
                let table = &look.compiled.iter().find(|(k, _)| k == target).unwrap_or_else(|| panic!("{}: no {target}", look.meta.name)).1;
                assert!(!table.has_synthetic_stock(), "{} {target}", look.meta.name);
                // a6100 reuses the a6400 capture because the cross-body stock tables are identical.
                assert_eq!(table.avcam_sha256, sha, "{} {target}", look.meta.name);
                assert_eq!(table.stock_ec, stock_a6400::EC_REC28_V1.to_vec(), "{} {target} stock EC", look.meta.name);
                assert_eq!(table.stock_fc, stock_a6400::FC_TBL0.to_vec(), "{} {target} stock FC", look.meta.name);
                assert_eq!(table.stock_a0, stock_a6400::STOCK_A0.to_vec(), "{} {target} stock A0", look.meta.name);
                assert_eq!(table.stock_a1, stock_a6400::STOCK_A1.to_vec(), "{} {target} stock A1", look.meta.name);
                assert_eq!(table.stock_b2, stock_a6400::STOCK_B2.to_vec(), "{} {target} stock B2", look.meta.name);
            }
        }
    }

    #[test]
    fn relative_matrix_is_identity_for_stock_and_sums_to_1024() {
        let stock = [1241i16, -205, -12, 62, 1116, -154, 30, -251, 1245];
        assert_eq!(relative_q10_matrix(&stock, &stock), Q10_IDENTITY);
        let look = load_bzlook(&root().join("mods/film_sims/presets/gold-200.bzlook")).unwrap();
        let table = &look.compiled.iter().find(|(key, _)| key == "a6400").unwrap().1;
        let rel = relative_q10_matrix(&table.a0, &table.stock_a0);
        for row in 0..3 {
            assert_eq!(rel[row * 3..row * 3 + 3].iter().sum::<i32>(), 1024);
        }
        // Neutral gray stays neutral: rows also keep the column sums near the Q10 identity.
        assert!(rel.iter().all(|v| v.abs() < 4096));
    }

    #[test]
    fn relative_fc_is_identity_when_the_preset_curve_matches_stock() {
        let base = bionz_core::STILL_STANDARD_FC;
        let stock: Vec<u16> = (0..96).map(|i| (i * 1023 / 95) as u16).collect();
        let composed = compose_relative_fc(&base, &stock, &stock);
        assert_eq!(composed, base);
    }

    #[test]
    fn relative_fc_and_matrix_match_python() {
        let mut base = [0i32; 96];
        let mut stock_fc = [0u16; 96];
        let mut sim_fc = [0u16; 96];
        for i in 0..96 {
            base[i] = (i as i32 * 1023) / 95;
            stock_fc[i] = ((i as f64 / 95.0).powf(0.9) * 1023.0).round().clamp(0.0, 1023.0) as u16;
            sim_fc[i] = ((i as f64 / 95.0).powf(1.15) * 1023.0).round().clamp(0.0, 1023.0) as u16;
        }
        let rel_fc = compose_relative_fc(&base, &sim_fc, &stock_fc);
        assert_eq!((rel_fc[0], rel_fc[10], rel_fc[48], rel_fc[95]), (0, 57, 426, 1023));

        let sim_m = [1180i16, -120, -36, 40, 1090, -106, 15, -180, 1189];
        let stock_m = [1241i16, -205, -12, 62, 1116, -154, 30, -251, 1245];
        let rel_m = relative_q10_matrix(&sim_m, &stock_m);
        assert_eq!(rel_m, [971, 65, -12, -18, 1005, 37, -14, 54, 984]);
    }

    #[test]
    fn still_jpeg_look_uses_cam_matrix_relative_look_and_stock_fc_domain() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/gold-200.bzlook")).unwrap();
        let table = &look.compiled.iter().find(|(key, _)| key == "a6400").unwrap().1;
        let cam = [1241, -205, -12, 62, 1116, -154, 30, -251, 1245];
        let params = still_jpeg_params_from_compiled(table, Some(cam));
        assert_eq!(params.base_matrix, cam, "sensor RGB must be calibrated once");
        assert_eq!(params.bypass[6], true, "still look bypasses EC");
        assert_eq!(params.bypass[7], false, "still look runs FC");
        assert!(!params.legal_range);
        assert!(params.fc.windows(2).all(|w| w[0] <= w[1]), "FC must be monotone");
        assert!(params.fc.iter().all(|v| (0..=1023).contains(v)));
        // The relative look curve must not inject the log EC domain: both ends stay anchored.
        // The shipped Gold 200 carries black_fade 0.022 (22 codes); Phase 2 lowers it to 0.006.
        assert!(params.fc[0] <= 32, "black {}", params.fc[0]);
        assert!(params.fc[95] >= 980, "white {}", params.fc[95]);
        // A stock-only chain keeps the calibrated curve untouched.
        let stock = still_jpeg_stock_params(Some(cam));
        assert_eq!(stock.base_matrix, cam);
        assert_eq!(stock.color_matrix, Q10_IDENTITY);
        assert_eq!(stock.fc, bionz_core::STILL_STANDARD_FC);
        assert!(stock.bypass[6] && !stock.bypass[7]);
    }

    #[test]
    fn unpack_a6lt_and_parse_cube_reject_malformed_inputs_without_panicking() {
        let profile = Profile::a6400();
        let mut short_a6lt = vec![0u8; 32];
        short_a6lt[0..4].copy_from_slice(A6LT_MAGIC);
        short_a6lt[4..6].copy_from_slice(&1u16.to_le_bytes());
        short_a6lt[6..8].copy_from_slice(&32u16.to_le_bytes());
        short_a6lt[12..14].copy_from_slice(&(profile.gamma_size as u16).to_le_bytes());
        short_a6lt[18] = 5;
        short_a6lt[19] = 9;
        short_a6lt[20] = 9;
        assert!(unpack_a6lt(&short_a6lt, &profile).is_err());

        for bad in [
            "LUT_3D_SIZE\n",
            "LUT_3D_INPUT_RANGE 0.0\nLUT_3D_SIZE 2\n",
            "DOMAIN_MIN 0.0 0.0\nLUT_3D_SIZE 2\n",
            "LUT_3D_SIZE 2\n0.1 0.2\n",
            "LUT_3D_SIZE 999999999\n",
            "LUT_3D_SIZE 2\nDOMAIN_MIN 1.0 1.0 1.0\nDOMAIN_MAX 1.0 1.0 1.0\n0 0 0\n0 0 0\n0 0 0\n0 0 0\n0 0 0\n0 0 0\n0 0 0\n0 0 0\n",
        ] {
            assert!(parse_cube(bad).is_err(), "expected err for {bad:?}");
        }
    }

    #[test]
    fn store_bzlook_bare_filename_and_decode_compiled_trailing_bytes() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/classic-chrome.bzlook")).unwrap();
        let tmp = std::env::temp_dir().join("bionz-preset-bare-test");
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        let prev = std::env::current_dir().unwrap();
        std::env::set_current_dir(&tmp).unwrap();
        let res = store_bzlook(Path::new("bare.bzlook"), &look);
        std::env::set_current_dir(prev).unwrap();
        assert!(res.is_ok(), "{res:?}");
        assert!(tmp.join("bare.bzlook").is_file());
        let _ = std::fs::remove_dir_all(&tmp);

        let table = &look.compiled[0].1;
        let mut blob = encode_compiled(table);
        // Remove CRC, append 2 stray bytes, recompute CRC -> must fail.
        blob.truncate(blob.len() - 4);
        blob.extend_from_slice(&[0xaa, 0xbb]);
        let crc = crc32fast::hash(&blob);
        blob.extend_from_slice(&crc.to_le_bytes());
        assert!(decode_compiled(&blob).is_err());
    }

    #[test]
    fn c_header_emitters_escape_names_and_enforce_live_cap_and_stock() {
        let look = load_bzlook(&root().join("mods/film_sims/presets/classic-chrome.bzlook")).unwrap();
        let table = look.compiled[0].1.clone();
        let hdr = emit_film_sim_data("Bad \"*/ Name", "a6400", &table).unwrap();
        assert!(!hdr.contains("Bad \"*/ Name"));
        assert!(hdr.contains("* /"));

        let live = emit_live_header("a6400", &[("Look \"A\"".to_string(), table.clone())]).unwrap();
        assert!(live.contains("\\\"A\\\""));

        let too_many: Vec<(String, CompiledTables)> = (0..smod_v2::LIVE_MAX_LOOKS + 1)
            .map(|i| (format!("L{i}"), table.clone()))
            .collect();
        assert!(emit_live_header("a6400", &too_many).is_err());

        let mut mismatch = table.clone();
        mismatch.stock_ec[0] ^= 1;
        assert!(emit_live_header("a6400", &[("A".into(), table), ("B".into(), mismatch)]).is_err());
    }

    #[test]
    fn stock_tables_for_a7c_203_are_verified_and_a7c_is_fail_closed() {
        let sha = stock_a7c_203::avcam_sha256_bytes();
        assert_eq!(sha, known_target("a7c_203").unwrap().avcam_sha256_bytes().unwrap());
        assert_ne!(sha, stock_a6400_8257::avcam_sha256_bytes());
        assert_eq!(stock_a7c_203::EC_REC28_V1_PA, 0x03EC_0E84);
        assert_eq!(stock_a7c_203::FC_TBL0_PA, 0x03EF_F90A);
        assert_eq!(stock_a7c_203::RECORD31_EC_SLOG3_PA, 0x03EB_F190);
        assert_eq!(stock_a7c_203::STOCK_A0, [1141, -205, 88, -52, 1229, -154, 70, -225, 1179]);
        assert_eq!(stock_a7c_203::STOCK_B8, [1063, -5, -34, -55, 1048, 31, 0, -190, 1214]);
        assert!(!known_target("a7c").unwrap().addresses_known);
    }

    #[test]
    fn stock_tables_for_a7m3_404_are_verified_with_u16_ec() {
        let sha = stock_a7m3_404::avcam_sha256_bytes();
        let tgt = known_target("a7m3_404").unwrap();
        assert_eq!(sha, tgt.avcam_sha256_bytes().unwrap());
        assert_eq!(stock_a7m3_404::EC_REC28_V1_PA, 0x03E7_F7E2);
        assert_eq!(stock_a7m3_404::FC_TBL0_PA, 0x03E8_0C28);
        assert_eq!(stock_a7m3_404::RECORD31_EC_SLOG3_PA, 0x03E7_D90C);
        assert_eq!(stock_a7m3_404::STOCK_A0, [1141, -205, 88, -52, 1229, -154, 70, -225, 1179]);
        assert_eq!(stock_a7m3_404::STOCK_B8, [1181, -188, 31, 51, 1024, -51, 118, -356, 1263]);
        assert!(tgt.addresses_known);
        assert!(tgt.ec_is_u16);
    }
}

/// Verified clean-room LIRO CC VTable & EC_DIR descriptor for a CXD90045 target.
/// `shm_pa` and `code_pa` stay 0 (fail-closed) until free tail RAM is hardware-surveyed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LiroCcAddrs {
    pub key: &'static str,
    pub shm_pa: u32,
    pub code_pa: u32,
    pub vtable_a_pa: u32,
    pub vtable_b_pa: u32,
    pub ec_dir_va: u32,
    pub orig_cap0: u32,
    pub orig_live0: u32,
    pub orig_ec0: u32,
}

impl LiroCcAddrs {
    pub fn ready_for_install(&self) -> bool {
        self.shm_pa != 0
            && self.code_pa != 0
            && self.vtable_a_pa != 0
            && self.vtable_b_pa != 0
            && self.ec_dir_va != 0
    }
}

pub fn known_liro_cc(key: &str) -> Option<LiroCcAddrs> {
    match key {
        "a7m3_404" => Some(LiroCcAddrs {
            key: "a7m3_404",
            shm_pa: 0x0486_0000,
            code_pa: 0x0486_4000,
            vtable_a_pa: 0x0472_5618,
            vtable_b_pa: 0x0472_5638,
            ec_dir_va: 0x6472_93A0,
            orig_cap0: 0x63B0_D455,
            orig_live0: 0x63D9_A34F,
            orig_ec0: 0x63E7_F708,
        }),
        "a6400_8257" => Some(LiroCcAddrs {
            key: "a6400_8257",
            shm_pa: 0x0470_0000,
            code_pa: 0x0470_4000,
            vtable_a_pa: 0x0456_0A68,
            vtable_b_pa: 0x0456_0A88,
            ec_dir_va: 0x6456_4EC8,
            orig_cap0: 0x63AC_EC0D,
            orig_live0: 0x63D8_F5A3,
            orig_ec0: 0x63E4_03C0,
        }),
        "a7c_203" => Some(LiroCcAddrs {
            key: "a7c_203",
            shm_pa: 0x0478_0000,
            code_pa: 0x0478_4000,
            vtable_a_pa: 0x0461_B64C,
            vtable_b_pa: 0x0461_B66C,
            ec_dir_va: 0x6462_0A10,
            orig_cap0: 0x63B4_266D,
            orig_live0: 0x63E0_5C97,
            orig_ec0: 0x63EC_2B78,
        }),
        _ => None,
    }
}

#[cfg(test)]
mod liro_cc_tests {
    use super::known_liro_cc;

    #[test]
    fn liro_cc_descriptors_fail_closed_until_tail_ram_surveyed() {
        let a7m3 = known_liro_cc("a7m3_404").expect("a7m3_404");
        assert!(a7m3.ready_for_install());
        let a6400 = known_liro_cc("a6400_8257").expect("a6400_8257");
        assert!(a6400.ready_for_install());
        assert_eq!(a6400.vtable_a_pa, 0x0456_0A68);
        let a7c = known_liro_cc("a7c_203").expect("a7c_203");
        assert!(a7c.ready_for_install());
        assert_eq!(a7c.vtable_a_pa, 0x0461_B64C);
        assert!(known_liro_cc("unknown").is_none());
    }
}
