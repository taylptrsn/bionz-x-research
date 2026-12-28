//! Multi-frame linear-Bayer RAW burst & ±EV exposure-bracket fusion.
//!
//! Author / contributor: taylptrsn
//!
//! Pure-Rust, zero-dependency port of `tools/research/raw_burst_fusion.py`
//! (`E2600032`–`E2600036`). Operates on black-subtracted, white-normalized
//! `f32` Bayer CFA planes BEFORE demosaicing while strictly preserving RGGB phase.

use serde::{Deserialize, Serialize};
use std::f32::consts::PI;

#[derive(Clone, Debug, PartialEq)]
pub enum FusionError {
    EmptyInput,
    ShapeMismatch,
    LengthMismatch,
    UncappedDarkFrame {
        dark_mean: f32,
        dark_median: f32,
        signal_mean: f32,
        ratio: f32,
        max_ratio: f32,
    },
    InvalidExposure,
}

impl std::fmt::Display for FusionError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::EmptyInput => write!(f, "no input frames provided"),
            Self::ShapeMismatch => write!(f, "frame shapes do not match"),
            Self::LengthMismatch => write!(f, "frames and ev_offsets lengths do not match"),
            Self::UncappedDarkFrame {
                dark_mean,
                dark_median,
                signal_mean,
                ratio,
                max_ratio,
            } => write!(
                f,
                "dark frame appears uncapped/illuminated: dark_mean={dark_mean:.6} \
                 (median={dark_median:.6}) vs signal_mean={signal_mean:.6} \
                 (ratio={ratio:.3} >= {max_ratio:.2})"
            ),
            Self::InvalidExposure => write!(f, "bracket mode requires positive exposure_sec on every frame"),
        }
    }
}

impl std::error::Error for FusionError {}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CalibrationStats {
    pub dark_subtracted: bool,
    pub flat_applied: bool,
    pub defect_count: usize,
    pub defect_sigma: f32,
    pub flat_gain_min: Option<f32>,
    pub flat_gain_max: Option<f32>,
}

/// Compute per-Bayer-channel median-normalized flat-field gain map (`flat / ch_median`).
///
/// Clamps gains to `[min_gain, max_gain]` to guard against dead borders or dust holes.
pub fn normalize_flat_field_cfa(
    flat_cfa: &[f32],
    width: usize,
    height: usize,
    min_gain: f32,
    max_gain: f32,
) -> Result<(Vec<f32>, f32, f32), FusionError> {
    if flat_cfa.len() != width * height || width < 2 || height < 2 {
        return Err(FusionError::ShapeMismatch);
    }
    let mut gain = vec![1.0f32; width * height];
    let mut ch_vals = Vec::with_capacity((width / 2) * (height / 2));
    let mut g_min = f32::INFINITY;
    let mut g_max = f32::NEG_INFINITY;
    for py in 0..2 {
        for px in 0..2 {
            ch_vals.clear();
            let mut y = py;
            while y < height {
                let mut x = px;
                while x < width {
                    let v = flat_cfa[y * width + x];
                    if v.is_finite() && v > 0.0 {
                        ch_vals.push(v);
                    }
                    x += 2;
                }
                y += 2;
            }
            if ch_vals.is_empty() {
                continue;
            }
            let mid = ch_vals.len() / 2;
            ch_vals.select_nth_unstable_by(mid, |a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let med = ch_vals[mid].max(1e-6);
            let mut y = py;
            while y < height {
                let mut x = px;
                while x < width {
                    let g = (flat_cfa[y * width + x] / med).clamp(min_gain, max_gain);
                    gain[y * width + x] = g;
                    if g < g_min {
                        g_min = g;
                    }
                    if g > g_max {
                        g_max = g;
                    }
                    x += 2;
                }
                y += 2;
            }
        }
    }
    if !g_min.is_finite() {
        g_min = 1.0;
        g_max = 1.0;
    }
    Ok((gain, g_min, g_max))
}

/// Divide a linear Bayer CFA frame by a normalized flat-field gain map.
pub fn apply_flat_field_cfa(cfa: &[f32], flat_gain: &[f32]) -> Result<Vec<f32>, FusionError> {
    if cfa.len() != flat_gain.len() {
        return Err(FusionError::ShapeMismatch);
    }
    Ok(cfa
        .iter()
        .zip(flat_gain.iter())
        .map(|(&s, &g)| s / g.max(1e-6))
        .collect())
}

/// Detect hot/stuck outlier pixel indices from a linear dark frame per Bayer phase.
///
/// Uses a physical 14-bit ADU floor (`min_abs_dev = 3.0 / 15871.0` ≈ 3 ADU) so
/// quantized dark frames where `MAD == 0` never falsely flag 1-2 ADU read noise.
pub fn detect_defect_pixels_from_dark(
    dark_cfa: &[f32],
    width: usize,
    height: usize,
    sigma_thresh: f32,
) -> Result<Vec<usize>, FusionError> {
    detect_defect_pixels_from_dark_with_floor(dark_cfa, width, height, sigma_thresh, 3.0 / 15871.0)
}

/// Detect hot/stuck outlier pixel indices with an explicit minimum absolute deviation floor.
pub fn detect_defect_pixels_from_dark_with_floor(
    dark_cfa: &[f32],
    width: usize,
    height: usize,
    sigma_thresh: f32,
    min_abs_dev: f32,
) -> Result<Vec<usize>, FusionError> {
    if dark_cfa.len() != width * height || width < 4 || height < 4 {
        return Err(FusionError::ShapeMismatch);
    }
    let mut defects = Vec::new();
    let mut vals = Vec::with_capacity((width / 2) * (height / 2));
    let mut devs = Vec::with_capacity((width / 2) * (height / 2));
    for py in 0..2 {
        for px in 0..2 {
            vals.clear();
            let mut y = py;
            while y < height {
                let mut x = px;
                while x < width {
                    vals.push(dark_cfa[y * width + x]);
                    x += 2;
                }
                y += 2;
            }
            if vals.is_empty() {
                continue;
            }
            let mid = vals.len() / 2;
            vals.select_nth_unstable_by(mid, |a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let med = vals[mid];
            devs.clear();
            for &v in &vals {
                devs.push((v - med).abs());
            }
            devs.select_nth_unstable_by(mid, |a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let mad = (devs[mid] * 1.4826).max(1e-6);
            let thresh = (sigma_thresh * mad).max(min_abs_dev);
            let hi = med + thresh;
            let lo = med - thresh;
            let mut y = py;
            while y < height {
                let mut x = px;
                while x < width {
                    let idx = y * width + x;
                    let v = dark_cfa[idx];
                    if v > hi || v < lo {
                        defects.push(idx);
                    }
                    x += 2;
                }
                y += 2;
            }
        }
    }
    Ok(defects)
}

/// Replace each defect pixel index with the median of its 8 same-phase Bayer neighbors.
pub fn repair_defect_pixels_cfa(
    cfa: &mut [f32],
    width: usize,
    height: usize,
    defect_indices: &[usize],
) -> Result<usize, FusionError> {
    if cfa.len() != width * height {
        return Err(FusionError::ShapeMismatch);
    }
    if defect_indices.is_empty() {
        return Ok(0);
    }
    let src = cfa.to_vec();
    let mut nb = [0.0f32; 8];
    let mut repaired = 0usize;
    for &idx in defect_indices {
        if idx >= cfa.len() {
            continue;
        }
        let y = (idx / width) as isize;
        let x = (idx % width) as isize;
        let mut n = 0usize;
        for dy in [-2isize, 0, 2] {
            for dx in [-2isize, 0, 2] {
                if dy == 0 && dx == 0 {
                    continue;
                }
                let ny = y + dy;
                let nx = x + dx;
                if ny >= 0 && ny < height as isize && nx >= 0 && nx < width as isize {
                    nb[n] = src[(ny as usize) * width + (nx as usize)];
                    n += 1;
                }
            }
        }
        if n > 0 {
            let slice = &mut nb[..n];
            slice.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            cfa[idx] = slice[n / 2];
            repaired += 1;
        }
    }
    Ok(repaired)
}

#[derive(Clone, Debug)]
pub struct BurstConfig {
    pub align: bool,
    pub min_shift_conf: f32,
    pub tile_size: usize,
    pub motion_sigma: f32,
    pub max_dark_ratio: f32,
    pub force_dark: bool,
}

impl Default for BurstConfig {
    fn default() -> Self {
        Self {
            align: true,
            min_shift_conf: 6.0,
            tile_size: 32,
            motion_sigma: 3.5,
            max_dark_ratio: 0.25,
            force_dark: false,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BurstStats {
    pub n_frames: usize,
    pub align: bool,
    pub min_shift_conf: f32,
    pub tile_size: usize,
    pub motion_sigma: f32,
    pub shifts_bayer_cells: Vec<[i32; 2]>,
    pub shift_confs_psr: Vec<f32>,
    pub rejected_tile_fracs: Vec<f32>,
    pub mean_rejected_frac: f32,
    pub pair_noise_sigmas: Vec<f32>,
    pub dark_subtracted: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BracketStats {
    pub n_frames: usize,
    pub ev_offsets: Vec<f32>,
    pub sat_threshold: f32,
    pub all_clipped_frac: f32,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CfaMetrics {
    pub mean: f64,
    pub std: f64,
    pub flat_std_med: f64,
    pub flat_mean_med: f64,
    pub flat_snr_db: f64,
    pub shadow_std_med: f64,
    pub clip_hi_pct: f64,
    pub lap_var: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mad_vs_ref: Option<f64>,
}

/// Split an even-sized Bayer CFA plane into half-resolution `(R, G1, G2, B)` planes.
pub fn split_bayer_rggb(cfa: &[f32], width: usize, height: usize) -> (Vec<f32>, Vec<f32>, Vec<f32>, Vec<f32>, usize, usize) {
    let hw = width / 2;
    let hh = height / 2;
    let n = hw * hh;
    let mut r = vec![0.0f32; n];
    let mut g1 = vec![0.0f32; n];
    let mut g2 = vec![0.0f32; n];
    let mut b = vec![0.0f32; n];
    for y in 0..hh {
        let r0 = (2 * y) * width;
        let r1 = r0 + width;
        let dst = y * hw;
        for x in 0..hw {
            let x2 = 2 * x;
            r[dst + x] = cfa[r0 + x2];
            g1[dst + x] = cfa[r0 + x2 + 1];
            g2[dst + x] = cfa[r1 + x2];
            b[dst + x] = cfa[r1 + x2 + 1];
        }
    }
    (r, g1, g2, b, hw, hh)
}

/// Merge half-resolution `(R, G1, G2, B)` planes back into a full Bayer CFA plane.
pub fn merge_bayer_rggb(r: &[f32], g1: &[f32], g2: &[f32], b: &[f32], hw: usize, hh: usize) -> Vec<f32> {
    let width = hw * 2;
    let height = hh * 2;
    let mut out = vec![0.0f32; width * height];
    for y in 0..hh {
        let r0 = (2 * y) * width;
        let r1 = r0 + width;
        let src = y * hw;
        for x in 0..hw {
            let x2 = 2 * x;
            out[r0 + x2] = r[src + x];
            out[r0 + x2 + 1] = g1[src + x];
            out[r1 + x2] = g2[src + x];
            out[r1 + x2 + 1] = b[src + x];
        }
    }
    out
}

/// Half-resolution green-average luma plane.
pub fn half_res_luma(cfa: &[f32], width: usize, height: usize) -> (Vec<f32>, usize, usize) {
    let hw = width / 2;
    let hh = height / 2;
    let mut y_plane = vec![0.0f32; hw * hh];
    for y in 0..hh {
        let r0 = (2 * y) * width;
        let r1 = r0 + width;
        let dst = y * hw;
        for x in 0..hw {
            let x2 = 2 * x;
            y_plane[dst + x] = 0.5 * (cfa[r0 + x2 + 1] + cfa[r1 + x2]);
        }
    }
    (y_plane, hw, hh)
}

fn median_f32(vals: &mut [f32]) -> f32 {
    if vals.is_empty() {
        return 0.0;
    }
    vals.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mid = vals.len() / 2;
    if vals.len() % 2 == 1 {
        vals[mid]
    } else {
        0.5 * (vals[mid - 1] + vals[mid])
    }
}

fn mean_f32(vals: &[f32]) -> f32 {
    if vals.is_empty() {
        return 0.0;
    }
    let sum: f64 = vals.iter().map(|&v| v as f64).sum();
    (sum / vals.len() as f64) as f32
}

/// Guard against accidentally subtracting an uncapped/illuminated dark frame (`E2600033`).
pub fn validate_dark_frame(dark_cfa: &[f32], signal_cfa: &[f32], max_mean_ratio: f32) -> Result<(), FusionError> {
    let dark_mean = mean_f32(dark_cfa);
    let sig_mean = mean_f32(signal_cfa);
    if sig_mean > 1e-4 && dark_mean >= max_mean_ratio * sig_mean {
        let mut copy = dark_cfa.iter().step_by((dark_cfa.len() / 4096).max(1)).copied().collect::<Vec<_>>();
        let dark_median = median_f32(&mut copy);
        return Err(FusionError::UncappedDarkFrame {
            dark_mean,
            dark_median,
            signal_mean: sig_mean,
            ratio: dark_mean / sig_mean,
            max_ratio: max_mean_ratio,
        });
    }
    Ok(())
}

// --- Zero-dependency radix-2 Cooley-Tukey FFT for phase correlation ---

fn fft_1d(re: &mut [f32], im: &mut [f32], inverse: bool) {
    let n = re.len();
    debug_assert!(n.is_power_of_two() && im.len() == n);
    // Bit-reversal permutation
    let mut j = 0usize;
    for i in 1..n {
        let mut bit = n >> 1;
        while j & bit != 0 {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if i < j {
            re.swap(i, j);
            im.swap(i, j);
        }
    }
    let sign = if inverse { 1.0f32 } else { -1.0f32 };
    let mut len = 2usize;
    while len <= n {
        let ang = sign * 2.0 * PI / (len as f32);
        let wlen_r = ang.cos();
        let wlen_i = ang.sin();
        let half = len / 2;
        for start in (0..n).step_by(len) {
            let mut wr = 1.0f32;
            let mut wi = 0.0f32;
            for k in 0..half {
                let u_idx = start + k;
                let v_idx = u_idx + half;
                let ur = re[u_idx];
                let ui = im[u_idx];
                let vr = re[v_idx] * wr - im[v_idx] * wi;
                let vi = re[v_idx] * wi + im[v_idx] * wr;
                re[u_idx] = ur + vr;
                im[u_idx] = ui + vi;
                re[v_idx] = ur - vr;
                im[v_idx] = ui - vi;
                let nwr = wr * wlen_r - wi * wlen_i;
                wi = wr * wlen_i + wi * wlen_r;
                wr = nwr;
            }
        }
        len <<= 1;
    }
    if inverse {
        let inv_n = 1.0 / (n as f32);
        for v in re.iter_mut() {
            *v *= inv_n;
        }
        for v in im.iter_mut() {
            *v *= inv_n;
        }
    }
}

fn fft_2d(re: &mut [f32], im: &mut [f32], n: usize, inverse: bool) {
    let mut row_r = vec![0.0f32; n];
    let mut row_i = vec![0.0f32; n];
    for y in 0..n {
        let off = y * n;
        row_r.copy_from_slice(&re[off..off + n]);
        row_i.copy_from_slice(&im[off..off + n]);
        fft_1d(&mut row_r, &mut row_i, inverse);
        re[off..off + n].copy_from_slice(&row_r);
        im[off..off + n].copy_from_slice(&row_i);
    }
    for x in 0..n {
        for y in 0..n {
            row_r[y] = re[y * n + x];
            row_i[y] = im[y * n + x];
        }
        fft_1d(&mut row_r, &mut row_i, inverse);
        for y in 0..n {
            re[y * n + x] = row_r[y];
            im[y * n + x] = row_i[y];
        }
    }
}

fn extract_center_pow2(plane: &[f32], w: usize, h: usize, max_size: usize) -> (Vec<f32>, usize) {
    let min_dim = w.min(h).min(max_size);
    let mut n = 1usize;
    while n * 2 <= min_dim {
        n *= 2;
    }
    let y0 = (h - n) / 2;
    let x0 = (w - n) / 2;
    let mut out = vec![0.0f32; n * n];
    let mut sum = 0.0f64;
    for y in 0..n {
        let src = (y0 + y) * w + x0;
        let dst = y * n;
        for x in 0..n {
            let v = plane[src + x];
            out[dst + x] = v;
            sum += v as f64;
        }
    }
    let mean = (sum / (n * n) as f64) as f32;
    for v in &mut out {
        *v -= mean;
    }
    (out, n)
}

/// Regularized 2D FFT phase correlation returning `(dy_bayer, dx_bayer, psr)`.
pub fn estimate_shift_fft_with_conf(ref_y: &[f32], mov_y: &[f32], w: usize, h: usize, reg: f32) -> (i32, i32, f32) {
    let (mut ar, n) = extract_center_pow2(ref_y, w, h, 256);
    let (mut br, n2) = extract_center_pow2(mov_y, w, h, 256);
    debug_assert_eq!(n, n2);
    if n < 8 {
        return (0, 0, 0.0);
    }
    let mut ai = vec![0.0f32; n * n];
    let mut bi = vec![0.0f32; n * n];
    fft_2d(&mut ar, &mut ai, n, false);
    fft_2d(&mut br, &mut bi, n, false);

    let mut cr = vec![0.0f32; n * n];
    let mut ci = vec![0.0f32; n * n];
    let mut max_mag = 0.0f32;
    for i in 0..(n * n) {
        // ref * conj(mov)
        let r = ar[i] * br[i] + ai[i] * bi[i];
        let im = ai[i] * br[i] - ar[i] * bi[i];
        let mag = (r * r + im * im).sqrt();
        if mag > max_mag {
            max_mag = mag;
        }
        cr[i] = r;
        ci[i] = im;
    }
    let eps = reg * max_mag.max(1e-12);
    for i in 0..(n * n) {
        let mag = (cr[i] * cr[i] + ci[i] * ci[i]).sqrt();
        let denom = mag + eps;
        cr[i] /= denom;
        ci[i] /= denom;
    }
    fft_2d(&mut cr, &mut ci, n, true);

    let mut peak_idx = 0usize;
    let mut peak_val = f32::NEG_INFINITY;
    let mut sum = 0.0f64;
    let mut sum_sq = 0.0f64;
    for (i, &v) in cr.iter().enumerate() {
        if v > peak_val {
            peak_val = v;
            peak_idx = i;
        }
        sum += v as f64;
        sum_sq += (v as f64) * (v as f64);
    }
    let cnt = cr.len() as f64;
    let mean = sum / cnt;
    let var = (sum_sq / cnt - mean * mean).max(0.0);
    let std = var.sqrt() as f32;
    let psr = if std > 1e-8 { (peak_val - mean as f32) / std } else { 0.0 };

    let mut py = (peak_idx / n) as i32;
    let mut px = (peak_idx % n) as i32;
    let half = (n / 2) as i32;
    if py > half {
        py -= n as i32;
    }
    if px > half {
        px -= n as i32;
    }
    (py, px, psr)
}

fn shift_cfa_bayer_cells(cfa: &[f32], width: usize, height: usize, dy_cells: i32, dx_cells: i32) -> Vec<f32> {
    if dy_cells == 0 && dx_cells == 0 {
        return cfa.to_vec();
    }
    let sy = (dy_cells * 2).rem_euclid(height as i32) as usize;
    let sx = (dx_cells * 2).rem_euclid(width as i32) as usize;
    let mut out = vec![0.0f32; width * height];
    for y in 0..height {
        let dy = (y + sy) % height;
        let src_row = y * width;
        let dst_row = dy * width;
        for x in 0..width {
            let dx = (x + sx) % width;
            out[dst_row + dx] = cfa[src_row + x];
        }
    }
    out
}

/// Phase-preserving linear-Bayer multi-frame burst fusion with optional PSR-gated FFT alignment
/// and tile-wise MAD ghost rejection.
pub fn fuse_burst_cfa(
    frames: &[&[f32]],
    width: usize,
    height: usize,
    dark: Option<&[f32]>,
    cfg: &BurstConfig,
) -> Result<(Vec<f32>, BurstStats), FusionError> {
    if frames.is_empty() {
        return Err(FusionError::EmptyInput);
    }
    let expected = width * height;
    for fr in frames {
        if fr.len() != expected {
            return Err(FusionError::ShapeMismatch);
        }
    }
    if let Some(d) = dark {
        if d.len() != expected {
            return Err(FusionError::ShapeMismatch);
        }
        if !cfg.force_dark {
            validate_dark_frame(d, frames[0], cfg.max_dark_ratio)?;
        }
    }

    let sub = |fr: &[f32]| -> Vec<f32> {
        if let Some(d) = dark {
            fr.iter().zip(d.iter()).map(|(&a, &b)| a - b).collect()
        } else {
            fr.to_vec()
        }
    };

    let ref_cfa = sub(frames[0]);
    let (ref_y, hw, hh) = half_res_luma(&ref_cfa, width, height);
    let mut accum = ref_cfa.clone();
    let mut wsum = vec![1.0f32; expected];

    let ts = (cfg.tile_size / 2).max(4) * 2; // even Bayer tile size
    let mut shifts = vec![[0i32, 0i32]];
    let mut shift_confs = vec![0.0f32];
    let mut rejected_fracs = vec![0.0f32];
    let mut noise_sigmas = vec![0.0f32];

    for fr in &frames[1..] {
        let mov = sub(fr);
        let (dy, dx, psr) = if cfg.align {
            let (mov_y, _, _) = half_res_luma(&mov, width, height);
            let (cy, cx, conf) = estimate_shift_fft_with_conf(&ref_y, &mov_y, hw, hh, 0.05);
            if conf >= cfg.min_shift_conf {
                (cy, cx, conf)
            } else {
                (0, 0, conf)
            }
        } else {
            (0, 0, 0.0)
        };
        let aligned = shift_cfa_bayer_cells(&mov, width, height, dy, dx);

        // Global MAD noise estimate on subsampled absolute diffs.
        let step = (expected / 16384).max(1);
        let mut diffs: Vec<f32> = ref_cfa
            .iter()
            .zip(aligned.iter())
            .step_by(step)
            .map(|(&a, &b)| (a - b).abs())
            .collect();
        let med_abs = median_f32(&mut diffs);
        let sigma = (1.4826 * med_abs / std::f32::consts::SQRT_2).max(1e-5);
        let thresh = cfg.motion_sigma * sigma;
        let inv_2sig2 = 0.5 / (thresh * thresh);

        let mut rej_tiles = 0usize;
        let mut tot_tiles = 0usize;
        for ty in (0..height).step_by(ts) {
            let ty_end = (ty + ts).min(height);
            for tx in (0..width).step_by(ts) {
                let tx_end = (tx + ts).min(width);
                let mut sum_d = 0.0f64;
                let mut cnt_d = 0usize;
                for y in ty..ty_end {
                    let row = y * width;
                    for x in tx..tx_end {
                        sum_d += (ref_cfa[row + x] - aligned[row + x]).abs() as f64;
                        cnt_d += 1;
                    }
                }
                let mean_d = (sum_d / cnt_d.max(1) as f64) as f32;
                let wt = if mean_d > thresh {
                    rej_tiles += 1;
                    0.0f32
                } else {
                    (-mean_d * mean_d * inv_2sig2).exp()
                };
                tot_tiles += 1;
                if wt > 0.0 {
                    for y in ty..ty_end {
                        let row = y * width;
                        for x in tx..tx_end {
                            accum[row + x] += aligned[row + x] * wt;
                            wsum[row + x] += wt;
                        }
                    }
                }
            }
        }
        let rej_frac = rej_tiles as f32 / tot_tiles.max(1) as f32;
        shifts.push([dy, dx]);
        shift_confs.push((psr * 1000.0).round() / 1000.0);
        rejected_fracs.push((rej_frac * 100000.0).round() / 100000.0);
        noise_sigmas.push((sigma * 1_000_000.0).round() / 1_000_000.0);
    }

    let merged: Vec<f32> = accum
        .iter()
        .zip(wsum.iter())
        .map(|(&a, &w)| a / w.max(1e-6))
        .collect();
    let mean_rej = if frames.len() > 1 {
        rejected_fracs[1..].iter().sum::<f32>() / (frames.len() - 1) as f32
    } else {
        0.0
    };
    Ok((
        merged,
        BurstStats {
            n_frames: frames.len(),
            align: cfg.align,
            min_shift_conf: cfg.min_shift_conf,
            tile_size: ts,
            motion_sigma: cfg.motion_sigma,
            shifts_bayer_cells: shifts,
            shift_confs_psr: shift_confs,
            rejected_tile_fracs: rejected_fracs,
            mean_rejected_frac: (mean_rej * 100000.0).round() / 100000.0,
            pair_noise_sigmas: noise_sigmas,
            dark_subtracted: dark.is_some(),
        },
    ))
}

/// Linear-light ±EV exposure-bracket fusion normalized to 0 EV.
pub fn fuse_bracket_cfa(
    frames: &[&[f32]],
    ev_offsets: &[f32],
    sat_threshold: f32,
) -> Result<(Vec<f32>, BracketStats), FusionError> {
    if frames.is_empty() {
        return Err(FusionError::EmptyInput);
    }
    if frames.len() != ev_offsets.len() {
        return Err(FusionError::LengthMismatch);
    }
    let expected = frames[0].len();
    for fr in frames {
        if fr.len() != expected {
            return Err(FusionError::ShapeMismatch);
        }
    }

    let mut accum = vec![0.0f32; expected];
    let mut wsum = vec![0.0f32; expected];
    let mut shortest_idx = 0usize;
    let mut min_ev = ev_offsets[0];

    for (idx, (fr, &ev)) in frames.iter().zip(ev_offsets.iter()).enumerate() {
        if ev < min_ev {
            min_ev = ev;
            shortest_idx = idx;
        }
        let gain = 2.0f32.powf(ev);
        let inv_gain = 1.0 / gain;
        let weight = gain * gain;
        for i in 0..expected {
            let v = fr[i];
            if v < sat_threshold {
                accum[i] += (v * inv_gain) * weight;
                wsum[i] += weight;
            }
        }
    }

    let shortest_inv = 1.0 / 2.0f32.powf(ev_offsets[shortest_idx]);
    let shortest = frames[shortest_idx];
    let mut clipped = 0usize;
    let mut merged = vec![0.0f32; expected];
    for i in 0..expected {
        if wsum[i] > 0.0 {
            merged[i] = accum[i] / wsum[i];
        } else {
            merged[i] = shortest[i] * shortest_inv;
            clipped += 1;
        }
    }

    Ok((
        merged,
        BracketStats {
            n_frames: frames.len(),
            ev_offsets: ev_offsets.to_vec(),
            sat_threshold,
            all_clipped_frac: ((clipped as f64 / expected as f64) * 1_000_000.0).round() as f32 / 1_000_000.0,
        },
    ))
}

/// Evaluate linear-light CFA quality metrics on the green-average half-res plane.
pub fn evaluate_cfa_metrics(cfa: &[f32], width: usize, height: usize, ref_cfa: Option<&[f32]>) -> CfaMetrics {
    let (y, hw, hh) = half_res_luma(cfa, width, height);
    let n = y.len().max(1) as f64;
    let mean = y.iter().map(|&v| v as f64).sum::<f64>() / n;
    let var = y.iter().map(|&v| (v as f64 - mean).powi(2)).sum::<f64>() / n;
    let std = var.sqrt();

    let block = 16usize;
    let bh = hh / block;
    let bw = hw / block;
    let mut bmeans = Vec::with_capacity(bh * bw);
    let mut bstds = Vec::with_capacity(bh * bw);
    for by in 0..bh {
        for bx in 0..bw {
            let mut s = 0.0f64;
            let mut s2 = 0.0f64;
            for dy in 0..block {
                let row = (by * block + dy) * hw + bx * block;
                for dx in 0..block {
                    let v = y[row + dx] as f64;
                    s += v;
                    s2 += v * v;
                }
            }
            let cnt = (block * block) as f64;
            let m = s / cnt;
            let sd = (s2 / cnt - m * m).max(0.0).sqrt();
            bmeans.push(m as f32);
            bstds.push(sd as f32);
        }
    }

    let (flat_std, flat_mean, shadow_std) = if bstds.is_empty() {
        (std as f32, mean as f32, std as f32)
    } else {
        let mut sorted_stds = bstds.clone();
        sorted_stds.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let p10_idx = ((sorted_stds.len() as f32) * 0.10) as usize;
        let thr = sorted_stds[p10_idx.min(sorted_stds.len() - 1)];
        let mut f_stds = Vec::new();
        let mut f_means = Vec::new();
        let mut s_stds = Vec::new();
        for (&m, &sd) in bmeans.iter().zip(bstds.iter()) {
            if sd <= thr {
                f_stds.push(sd);
                f_means.push(m);
            }
            if m > 0.0 && m <= 0.05 {
                s_stds.push(sd);
            }
        }
        let fs = median_f32(&mut f_stds);
        let fm = median_f32(&mut f_means);
        let ss = if s_stds.is_empty() { fs } else { median_f32(&mut s_stds) };
        (fs, fm, ss)
    };
    let snr_db = if flat_mean > 0.0 {
        20.0 * (flat_mean.max(1e-7) / flat_std.max(1e-7)).log10() as f64
    } else {
        0.0
    };
    let clip_hi_pct = (cfa.iter().filter(|&&v| v >= 0.99).count() as f64 / cfa.len().max(1) as f64) * 100.0;

    let mut lap_sum = 0.0f64;
    let mut lap_sq = 0.0f64;
    let mut lap_cnt = 0usize;
    if hh >= 3 && hw >= 3 {
        for r in 1..(hh - 1) {
            let row = r * hw;
            for c in 1..(hw - 1) {
                let l = (-4.0 * y[row + c] + y[row - hw + c] + y[row + hw + c] + y[row + c - 1] + y[row + c + 1]) as f64;
                lap_sum += l;
                lap_sq += l * l;
                lap_cnt += 1;
            }
        }
    }
    let lap_var = if lap_cnt > 0 {
        let lm = lap_sum / lap_cnt as f64;
        (lap_sq / lap_cnt as f64 - lm * lm).max(0.0)
    } else {
        0.0
    };

    let mad_vs_ref = ref_cfa.map(|rc| {
        let (ry, _, _) = half_res_luma(rc, width, height);
        y.iter().zip(ry.iter()).map(|(&a, &b)| (a - b).abs() as f64).sum::<f64>() / ry.len().max(1) as f64
    });

    CfaMetrics {
        mean,
        std,
        flat_std_med: flat_std as f64,
        flat_mean_med: flat_mean as f64,
        flat_snr_db: snr_db,
        shadow_std_med: shadow_std as f64,
        clip_hi_pct,
        lap_var,
        mad_vs_ref,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Lcg(u64);
    impl Lcg {
        fn next_f32(&mut self) -> f32 {
            self.0 = self.0.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            ((self.0 >> 40) as f32) / ((1u32 << 24) as f32)
        }
        fn next_gauss(&mut self, sigma: f32) -> f32 {
            // Irwin-Hall approximation (sum of 12 uniforms - 6)
            let s: f32 = (0..12).map(|_| self.next_f32()).sum();
            (s - 6.0) * sigma
        }
    }

    fn textured_cfa(w: usize, h: usize, base: f32) -> Vec<f32> {
        let hw = w / 2;
        let hh = h / 2;
        let mut plane = vec![base; hw * hh];
        for (cy, cx, s, amp) in [
            (0.28f32, 0.31f32, 0.04f32, 0.25f32),
            (0.42, 0.67, 0.03, 0.30),
            (0.18, 0.55, 0.05, 0.20),
            (0.36, 0.44, 0.025, 0.35),
        ] {
            for y in 0..hh {
                let yy = y as f32 / (hh - 1).max(1) as f32;
                for x in 0..hw {
                    let xx = x as f32 / (hw - 1).max(1) as f32;
                    let d2 = (yy - cy).powi(2) + (xx - cx).powi(2);
                    plane[y * hw + x] += amp * (-d2 / (2.0 * s * s)).exp();
                }
            }
        }
        merge_bayer_rggb(&plane, &plane, &plane, &plane, hw, hh)
    }

    #[test]
    fn split_merge_roundtrip() {
        let mut rng = Lcg(1);
        let cfa: Vec<f32> = (0..(64 * 96)).map(|_| rng.next_f32()).collect();
        let (r, g1, g2, b, hw, hh) = split_bayer_rggb(&cfa, 96, 64);
        assert_eq!(merge_bayer_rggb(&r, &g1, &g2, &b, hw, hh), cfa);
    }

    #[test]
    fn static_burst_sqrt_n_snr_gain() {
        let mut rng = Lcg(42);
        let (w, h) = (128, 128);
        let frames: Vec<Vec<f32>> = (0..8)
            .map(|_| (0..(w * h)).map(|_| 0.15 + rng.next_gauss(0.02)).collect())
            .collect();
        let refs: Vec<&[f32]> = frames.iter().map(|v| v.as_slice()).collect();
        let m1 = evaluate_cfa_metrics(&frames[0], w, h, None);
        let cfg = BurstConfig { motion_sigma: 5.0, tile_size: 16, ..Default::default() };
        let (m8_cfa, st8) = fuse_burst_cfa(&refs, w, h, None, &cfg).unwrap();
        let m8 = evaluate_cfa_metrics(&m8_cfa, w, h, None);
        let ratio = m1.flat_std_med / m8.flat_std_med;
        assert!(ratio > 2.4 && ratio < 3.3, "expected ~2.83x, got {ratio}");
        assert!(st8.mean_rejected_frac < 0.01);
    }

    #[test]
    fn shifted_burst_recovers_exact_shift() {
        let mut rng = Lcg(7);
        let (w, h) = (256, 256);
        let clean = textured_cfa(w, h, 0.25);
        let shifted = shift_cfa_bayer_cells(&clean, w, h, 4, -6);
        let f0: Vec<f32> = clean.iter().map(|&v| v + rng.next_gauss(0.008)).collect();
        let f1: Vec<f32> = shifted.iter().map(|&v| v + rng.next_gauss(0.008)).collect();
        let cfg = BurstConfig { motion_sigma: 5.0, tile_size: 16, ..Default::default() };
        let (_, stats) = fuse_burst_cfa(&[&f0, &f1], w, h, None, &cfg).unwrap();
        assert_eq!(stats.shifts_bayer_cells[1], [-4, 6]);
    }

    #[test]
    fn low_contrast_falls_back_to_zero_shift() {
        let mut rng = Lcg(17);
        let (w, h) = (128, 128);
        let f0: Vec<f32> = (0..(w * h)).map(|_| 0.006 + rng.next_gauss(0.0005)).collect();
        let f1: Vec<f32> = (0..(w * h)).map(|_| 0.006 + rng.next_gauss(0.0005)).collect();
        let (_, stats) = fuse_burst_cfa(&[&f0, &f1], w, h, None, &BurstConfig::default()).unwrap();
        assert_eq!(stats.shifts_bayer_cells, vec![[0, 0], [0, 0]]);
    }

    #[test]
    fn bracket_recovers_highlights_and_shadows() {
        let mut rng = Lcg(123);
        let (w, h) = (64, 64);
        let mut scene = vec![0.02f32; w * h];
        for y in 0..h {
            for x in 32..w {
                scene[y * w + x] = 2.0;
            }
        }
        let evs = [-2.0f32, 0.0, 2.0];
        let frames: Vec<Vec<f32>> = evs
            .iter()
            .map(|&ev| {
                let g = 2.0f32.powf(ev);
                scene.iter().map(|&v| (v * g + rng.next_gauss(0.005)).clamp(0.0, 1.0)).collect()
            })
            .collect();
        let refs: Vec<&[f32]> = frames.iter().map(|v| v.as_slice()).collect();
        let (merged, _) = fuse_bracket_cfa(&refs, &evs, 0.96).unwrap();
        let mut hi_sum = 0.0f32;
        for y in 0..h {
            for x in 32..w {
                hi_sum += merged[y * w + x];
            }
        }
        let hi_mean = hi_sum / (h * 32) as f32;
        assert!((hi_mean - 2.0).abs() < 0.05, "expected ~2.0, got {hi_mean}");
    }

    #[test]
    fn uncapped_dark_frame_errors() {
        let sig = vec![0.30f32; 64 * 64];
        let uncapped = vec![0.28f32; 64 * 64];
        let good = vec![0.001f32; 64 * 64];
        assert!(validate_dark_frame(&good, &sig, 0.25).is_ok());
        assert!(matches!(
            validate_dark_frame(&uncapped, &sig, 0.25),
            Err(FusionError::UncappedDarkFrame { .. })
        ));
    }

    #[test]
    fn flat_field_corrects_vignetting() {
        let (w, h) = (64usize, 64usize);
        let mut flat = vec![0.0f32; w * h];
        let mut sig = vec![0.0f32; w * h];
        for y in 0..h {
            let dy = (y as f32 - 31.5) / 31.5;
            for x in 0..w {
                let dx = (x as f32 - 31.5) / 31.5;
                let vig = (1.0 - 0.35 * (dx * dx + dy * dy) * 0.5).max(0.5);
                flat[y * w + x] = 0.5 * vig;
                sig[y * w + x] = 0.2 * vig;
            }
        }
        let (gain, g_min, g_max) = normalize_flat_field_cfa(&flat, w, h, 0.25, 4.0).unwrap();
        assert!(g_min < 0.9 && g_max > 1.05);
        let corr = apply_flat_field_cfa(&sig, &gain).unwrap();
        let raw_span = sig.iter().copied().fold(f32::NEG_INFINITY, f32::max)
            - sig.iter().copied().fold(f32::INFINITY, f32::min);
        let corr_span = corr.iter().copied().fold(f32::NEG_INFINITY, f32::max)
            - corr.iter().copied().fold(f32::INFINITY, f32::min);
        assert!(corr_span < raw_span * 0.05, "raw_span={raw_span}, corr_span={corr_span}");
    }

    #[test]
    fn defect_repair_replaces_hot_pixels_from_same_phase() {
        let (w, h) = (32usize, 32usize);
        let mut rng = Lcg(99);
        let mut dark: Vec<f32> = (0..(w * h)).map(|_| 0.001 + rng.next_gauss(0.0002)).collect();
        let mut sig = vec![0.10f32; w * h];
        let hot = [6 * w + 6, 15 * w + 21, 24 * w + 10];
        for &idx in &hot {
            dark[idx] = 0.25;
            sig[idx] = 0.95;
        }
        let defects = detect_defect_pixels_from_dark(&dark, w, h, 8.0).unwrap();
        for &idx in &hot {
            assert!(defects.contains(&idx), "missed hot pixel {idx}");
        }
        let repaired = repair_defect_pixels_cfa(&mut sig, w, h, &defects).unwrap();
        assert!(repaired >= hot.len());
        for &idx in &hot {
            assert!((sig[idx] - 0.10).abs() < 1e-4, "sig[{idx}]={}", sig[idx]);
        }
    }

    #[test]
    fn defect_detection_ignores_quantized_one_adu_noise_when_mad_zero() {
        let (w, h) = (32usize, 32usize);
        let one_adu = 1.0f32 / 15871.0;
        let mut dark = vec![0.0f32; w * h];
        // Sprinkle 1-ADU quantized noise on <25% of pixels so MAD == 0.
        for i in (0..(w * h)).step_by(17) {
            dark[i] = one_adu;
        }
        let hot = 10 * w + 12;
        dark[hot] = 20.0 * one_adu;
        let defects = detect_defect_pixels_from_dark(&dark, w, h, 8.0).unwrap();
        assert_eq!(defects, vec![hot]);
    }
}
