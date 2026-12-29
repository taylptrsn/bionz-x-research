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

#[derive(Clone, Debug)]
pub struct SuperResConfig {
    /// Output resolution multiplier: `1` (native true-color, default) or `2` (4x pixel super-res).
    pub scale: usize,
    /// Tile size in full-resolution sensor pixels for local Lucas-Kanade refinement.
    pub tile_size: usize,
    /// Number of inverse-compositional Lucas-Kanade iterations per tile.
    pub lk_iters: usize,
    /// Gaussian splat kernel sigma in output pixels.
    pub kernel_sigma: f32,
    /// Motion/ghost rejection threshold in units of local/global noise sigma.
    pub robustness_sigma: f32,
    /// Minimum accumulated weight per output pixel/channel before blending reference demosaic.
    pub min_weight: f32,
    /// Minimum FFT phase-correlation PSR to accept a non-zero global shift.
    pub min_shift_conf: f32,
    /// Enable tile-wise Lucas-Kanade refinement after global sub-pixel FFT shift.
    pub refine_lk: bool,
    pub max_dark_ratio: f32,
    pub force_dark: bool,
}

impl Default for SuperResConfig {
    fn default() -> Self {
        Self {
            scale: 1,
            tile_size: 64,
            lk_iters: 3,
            kernel_sigma: 0.55,
            robustness_sigma: 3.0,
            min_weight: 0.25,
            min_shift_conf: 6.0,
            refine_lk: true,
            max_dark_ratio: 0.25,
            force_dark: false,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct SuperResStats {
    pub n_frames: usize,
    pub scale: usize,
    pub out_width: usize,
    pub out_height: usize,
    pub kernel_sigma: f32,
    pub robustness_sigma: f32,
    pub min_weight: f32,
    /// Global sub-pixel shifts in full-resolution sensor pixels `[dy_px, dx_px]`.
    pub global_shifts_px: Vec<[f32; 2]>,
    pub shift_confs_psr: Vec<f32>,
    /// Mean absolute local LK residual adjustment (sensor pixels) per frame.
    pub mean_lk_delta_px: Vec<f32>,
    /// Fraction of pixels rejected (robustness weight < 0.05) per frame.
    pub rejected_px_fracs: Vec<f32>,
    pub mean_rejected_frac: f32,
    /// Fraction of output RGB channel samples blended with reference demosaic fallback.
    pub fallback_frac: f32,
    pub pair_noise_sigmas: Vec<f32>,
    pub dark_subtracted: bool,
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

fn parabolic_peak_offset(vm: f32, v0: f32, vp: f32) -> f32 {
    let denom = vm - 2.0 * v0 + vp;
    if denom.abs() < 1e-9 || denom >= 0.0 {
        return 0.0;
    }
    (0.5 * (vm - vp) / denom).clamp(-0.5, 0.5)
}

fn fft_phase_corr_surface(ref_y: &[f32], mov_y: &[f32], w: usize, h: usize, reg: f32, hann: bool) -> (Vec<f32>, usize, i32, i32, f32) {
    let (mut ar, n) = extract_center_pow2(ref_y, w, h, 256);
    let (mut br, n2) = extract_center_pow2(mov_y, w, h, 256);
    debug_assert_eq!(n, n2);
    if n < 8 {
        return (Vec::new(), 0, 0, 0, 0.0);
    }
    if hann {
        let denom = (n - 1).max(1) as f32;
        let mut w1 = Vec::with_capacity(n);
        for i in 0..n {
            w1.push(0.5 * (1.0 - (2.0 * PI * i as f32 / denom).cos()));
        }
        for y in 0..n {
            let wy = w1[y];
            let row = y * n;
            for x in 0..n {
                let wt = wy * w1[x];
                ar[row + x] *= wt;
                br[row + x] *= wt;
            }
        }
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

    let py = (peak_idx / n) as i32;
    let px = (peak_idx % n) as i32;
    (cr, n, py, px, psr)
}

/// Regularized 2D FFT phase correlation returning `(dy_bayer, dx_bayer, psr)`.
pub fn estimate_shift_fft_with_conf(ref_y: &[f32], mov_y: &[f32], w: usize, h: usize, reg: f32) -> (i32, i32, f32) {
    let (_, n, mut py, mut px, psr) = fft_phase_corr_surface(ref_y, mov_y, w, h, reg, false);
    if n == 0 {
        return (0, 0, 0.0);
    }
    let half = (n / 2) as i32;
    if py > half {
        py -= n as i32;
    }
    if px > half {
        px -= n as i32;
    }
    (py, px, psr)
}

/// Fast full-resolution green-channel luma plane (preserves native G1/G2 sites and fills
/// R/B sites with the average of their 4 cardinal green neighbors, then applies a mild
/// separable [0.25, 0.5, 0.25] filter for registration-only parity invariance).
/// Splatting always uses the raw, unblurred CFA samples.
fn full_res_green_luma(cfa: &[f32], width: usize, height: usize) -> Vec<f32> {
    let mut g = vec![0.0f32; width * height];
    for y in 0..height {
        let row = y * width;
        let ym = y.saturating_sub(1) * width;
        let yp = (y + 1).min(height - 1) * width;
        for x in 0..width {
            let is_green = ((y ^ x) & 1) == 1;
            if is_green {
                g[row + x] = cfa[row + x];
            } else {
                let xm = x.saturating_sub(1);
                let xp = (x + 1).min(width - 1);
                g[row + x] = 0.25 * (cfa[ym + x] + cfa[yp + x] + cfa[row + xm] + cfa[row + xp]);
            }
        }
    }
    // Mild separable [0.25, 0.5, 0.25] blur removes Bayer checkerboard parity bias
    // while keeping full sub-pixel gradient precision for FFT + LK alignment.
    let mut tmp = vec![0.0f32; width * height];
    for y in 0..height {
        let row = y * width;
        for x in 0..width {
            let xm = x.saturating_sub(1);
            let xp = (x + 1).min(width - 1);
            tmp[row + x] = 0.25 * g[row + xm] + 0.5 * g[row + x] + 0.25 * g[row + xp];
        }
    }
    for y in 0..height {
        let row = y * width;
        let ym = y.saturating_sub(1) * width;
        let yp = (y + 1).min(height - 1) * width;
        for x in 0..width {
            g[row + x] = 0.25 * tmp[ym + x] + 0.5 * tmp[row + x] + 0.25 * tmp[yp + x];
        }
    }
    g
}

/// Sub-pixel 2D FFT phase correlation with 3x3 parabolic peak refinement.
///
/// Returns `(dy_px, dx_px, psr)` in the input plane's pixel coordinates mapping
/// moving-frame coordinates onto the reference frame (`ref[y, x] ≈ mov[y - dy_px, x - dx_px]`).
pub fn estimate_subpixel_shift_fft(ref_y: &[f32], mov_y: &[f32], w: usize, h: usize, reg: f32) -> (f32, f32, f32) {
    let (surf, n, py_raw, px_raw, psr) = fft_phase_corr_surface(ref_y, mov_y, w, h, reg, true);
    if n == 0 {
        return (0.0, 0.0, 0.0);
    }
    let ni = n as i32;
    let y0 = py_raw as usize;
    let x0 = px_raw as usize;
    let ym = ((py_raw - 1).rem_euclid(ni)) as usize;
    let yp = ((py_raw + 1).rem_euclid(ni)) as usize;
    let xm = ((px_raw - 1).rem_euclid(ni)) as usize;
    let xp = ((px_raw + 1).rem_euclid(ni)) as usize;

    let v0 = surf[y0 * n + x0];
    let frac_y = parabolic_peak_offset(surf[ym * n + x0], v0, surf[yp * n + x0]);
    let frac_x = parabolic_peak_offset(surf[y0 * n + xm], v0, surf[y0 * n + xp]);

    let half = ni / 2;
    let mut py = py_raw;
    let mut px = px_raw;
    if py > half {
        py -= ni;
    }
    if px > half {
        px -= ni;
    }
    (py as f32 + frac_y, px as f32 + frac_x, psr)
}

#[inline]
fn sample_bilinear(plane: &[f32], w: usize, h: usize, y: f32, x: f32) -> f32 {
    let y_c = y.clamp(0.0, (h - 1) as f32);
    let x_c = x.clamp(0.0, (w - 1) as f32);
    let y0 = y_c.floor() as usize;
    let x0 = x_c.floor() as usize;
    let y1 = (y0 + 1).min(h - 1);
    let x1 = (x0 + 1).min(w - 1);
    let fy = y_c - y0 as f32;
    let fx = x_c - x0 as f32;
    let top = plane[y0 * w + x0] * (1.0 - fx) + plane[y0 * w + x1] * fx;
    let bot = plane[y1 * w + x0] * (1.0 - fx) + plane[y1 * w + x1] * fx;
    top * (1.0 - fy) + bot * fy
}

/// Tile-wise inverse-compositional Lucas-Kanade sub-pixel refinement on full-res luma.
///
/// Returns `(tile_grid_y_px, tile_grid_x_px, grid_h, grid_w, mean_delta_px)` where each tile
/// entry stores the displacement in full-resolution sensor pixels mapping `mov -> ref`.
fn refine_tile_flow_lk(
    ref_y: &[f32],
    mov_y: &[f32],
    w: usize,
    h: usize,
    init_dy_px: f32,
    init_dx_px: f32,
    tile_px: usize,
    iters: usize,
) -> (Vec<f32>, Vec<f32>, usize, usize, f32) {
    let tc = tile_px.max(16);
    let gh = (h + tc - 1) / tc;
    let gw = (w + tc - 1) / tc;
    let mut flow_y = vec![init_dy_px; gh * gw];
    let mut flow_x = vec![init_dx_px; gh * gw];
    if iters == 0 || w < 4 || h < 4 {
        return (flow_y, flow_x, gh, gw, 0.0);
    }

    let mut gx_buf = vec![0.0f32; w * h];
    let mut gy_buf = vec![0.0f32; w * h];
    for y in 1..(h - 1) {
        let row = y * w;
        for x in 1..(w - 1) {
            gx_buf[row + x] = 0.5 * (ref_y[row + x + 1] - ref_y[row + x - 1]);
            gy_buf[row + x] = 0.5 * (ref_y[row + w + x] - ref_y[row - w + x]);
        }
    }

    let mut delta_sum = 0.0f64;
    let mut active_tiles = 0usize;

    for gy_i in 0..gh {
        let y0 = (gy_i * tc).max(1);
        let y1 = ((gy_i + 1) * tc).min(h - 1);
        for gx_i in 0..gw {
            let x0 = (gx_i * tc).max(1);
            let x1 = ((gx_i + 1) * tc).min(w - 1);
            if y1 <= y0 || x1 <= x0 {
                continue;
            }
            let mut h00 = 0.0f64;
            let mut h01 = 0.0f64;
            let mut h11 = 0.0f64;
            for y in y0..y1 {
                let row = y * w;
                for x in x0..x1 {
                    let g_x = gx_buf[row + x] as f64;
                    let g_y = gy_buf[row + x] as f64;
                    h00 += g_x * g_x;
                    h01 += g_x * g_y;
                    h11 += g_y * g_y;
                }
            }
            let det = h00 * h11 - h01 * h01;
            let trace = h00 + h11;
            // Skip flat / strongly 1D-degenerate tiles so noise never blows up flow.
            if det <= 1e-6 || trace <= 1e-4 || det < 0.01 * trace * trace {
                continue;
            }
            let inv_det = 1.0 / det;
            let mut uy = init_dy_px;
            let mut ux = init_dx_px;
            for _ in 0..iters {
                let mut b0 = 0.0f64;
                let mut b1 = 0.0f64;
                for y in y0..y1 {
                    let row = y * w;
                    let sy = y as f32 - uy;
                    if sy < 0.0 || sy > (h - 1) as f32 {
                        continue;
                    }
                    for x in x0..x1 {
                        let sx = x as f32 - ux;
                        if sx < 0.0 || sx > (w - 1) as f32 {
                            continue;
                        }
                        let err = (sample_bilinear(mov_y, w, h, sy, sx) - ref_y[row + x]) as f64;
                        b0 += (gx_buf[row + x] as f64) * err;
                        b1 += (gy_buf[row + x] as f64) * err;
                    }
                }
                let du_x = ((h11 * b0 - h01 * b1) * inv_det) as f32;
                let du_y = ((-h01 * b0 + h00 * b1) * inv_det) as f32;
                if !du_x.is_finite() || !du_y.is_finite() {
                    uy = init_dy_px;
                    ux = init_dx_px;
                    break;
                }
                ux += du_x.clamp(-1.0, 1.0);
                uy += du_y.clamp(-1.0, 1.0);
                if (ux - init_dx_px).abs() > 3.0 || (uy - init_dy_px).abs() > 3.0 {
                    uy = init_dy_px;
                    ux = init_dx_px;
                    break;
                }
            }
            let dy_adj = uy - init_dy_px;
            let dx_adj = ux - init_dx_px;
            flow_y[gy_i * gw + gx_i] = uy;
            flow_x[gy_i * gw + gx_i] = ux;
            delta_sum += (dy_adj * dy_adj + dx_adj * dx_adj).sqrt() as f64;
            active_tiles += 1;
        }
    }
    let mean_delta = if active_tiles > 0 {
        (delta_sum / active_tiles as f64) as f32
    } else {
        0.0
    };
    (flow_y, flow_x, gh, gw, mean_delta)
}

#[inline]
fn sample_tile_flow(flow_y: &[f32], flow_x: &[f32], gh: usize, gw: usize, tc_px: f32, y_px: f32, x_px: f32) -> (f32, f32) {
    if gh == 1 && gw == 1 {
        return (flow_y[0], flow_x[0]);
    }
    let fy = ((y_px / tc_px) - 0.5).clamp(0.0, (gh - 1) as f32);
    let fx = ((x_px / tc_px) - 0.5).clamp(0.0, (gw - 1) as f32);
    let y0 = fy.floor() as usize;
    let x0 = fx.floor() as usize;
    let y1 = (y0 + 1).min(gh - 1);
    let x1 = (x0 + 1).min(gw - 1);
    let wy = fy - y0 as f32;
    let wx = fx - x0 as f32;
    let i00 = y0 * gw + x0;
    let i01 = y0 * gw + x1;
    let i10 = y1 * gw + x0;
    let i11 = y1 * gw + x1;
    let dy = (flow_y[i00] * (1.0 - wx) + flow_y[i01] * wx) * (1.0 - wy)
        + (flow_y[i10] * (1.0 - wx) + flow_y[i11] * wx) * wy;
    let dx = (flow_x[i00] * (1.0 - wx) + flow_x[i01] * wx) * (1.0 - wy)
        + (flow_x[i10] * (1.0 - wx) + flow_x[i11] * wx) * wy;
    (dy, dx)
}

fn compute_local_3x3_std(plane: &[f32], w: usize, h: usize) -> Vec<f32> {
    let mut out = vec![0.0f32; w * h];
    for y in 0..h {
        let y0 = y.saturating_sub(1);
        let y1 = (y + 1).min(h - 1);
        for x in 0..w {
            let x0 = x.saturating_sub(1);
            let x1 = (x + 1).min(w - 1);
            let mut s = 0.0f32;
            let mut s2 = 0.0f32;
            let mut n = 0.0f32;
            for ny in y0..=y1 {
                let row = ny * w;
                for nx in x0..=x1 {
                    let v = plane[row + nx];
                    s += v;
                    s2 += v * v;
                    n += 1.0;
                }
            }
            let m = s / n;
            out[y * w + x] = (s2 / n - m * m).max(0.0).sqrt();
        }
    }
    out
}

/// Demosaic-free handheld multi-frame super-resolution via sub-pixel Bayer splatting.
///
/// Registers each frame onto frame 0 using FFT phase correlation with 3x3 parabolic peak
/// interpolation followed by optional tile-wise inverse-compositional Lucas-Kanade refinement,
/// computes smooth Tukey robustness weights to reject moving objects, and splats each native
/// RGGB sample directly into its RGB output channel on a `scale*width × scale*height` grid.
/// Any under-sampled output channels (`den < min_weight`) smoothly fall back to the
/// reference frame's edge-directed demosaic so output is always hole-free.
pub fn fuse_superres_rgb(
    frames: &[&[f32]],
    width: usize,
    height: usize,
    dark: Option<&[f32]>,
    cfg: &SuperResConfig,
) -> Result<(Vec<[f32; 3]>, usize, usize, SuperResStats), FusionError> {
    if frames.is_empty() {
        return Err(FusionError::EmptyInput);
    }
    if cfg.scale != 1 && cfg.scale != 2 {
        return Err(FusionError::ShapeMismatch);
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
    let ref_g = full_res_green_luma(&ref_cfa, width, height);
    let ref_local_std = compute_local_3x3_std(&ref_g, width, height);

    let scale = cfg.scale;
    let out_w = width * scale;
    let out_h = height * scale;
    let out_len = out_w * out_h;
    let mut num = vec![[0.0f32; 3]; out_len];
    let mut den = vec![[0.0f32; 3]; out_len];

    let sigma_k = cfg.kernel_sigma.max(0.25);
    let inv_2k2 = 0.5 / (sigma_k * sigma_k);
    let rad = (2.5 * sigma_k).ceil().clamp(1.0, 3.0) as isize;
    let scale_f = scale as f32;
    let offset_f = if scale == 2 { 0.5f32 } else { 0.0f32 };

    // RGGB channel map: (y&1)*2 + (x&1) -> 0(R), 1(G), 1(G), 2(B)
    const RGGB_TO_RGB: [usize; 4] = [0, 1, 1, 2];

    let splat_sample = |ox: f32,
                        oy: f32,
                        c: usize,
                        val: f32,
                        rw: f32,
                        num: &mut [[f32; 3]],
                        den: &mut [[f32; 3]]| {
        if rw <= 0.0 || !val.is_finite() {
            return;
        }
        let cx = ox.round() as isize;
        let cy = oy.round() as isize;
        let ix0 = (cx - rad).max(0) as usize;
        let ix1 = (cx + rad).min((out_w - 1) as isize) as usize;
        let iy0 = (cy - rad).max(0) as usize;
        let iy1 = (cy + rad).min((out_h - 1) as isize) as usize;
        for iy in iy0..=iy1 {
            let dy = iy as f32 - oy;
            let dy2 = dy * dy;
            let row = iy * out_w;
            for ix in ix0..=ix1 {
                let dx = ix as f32 - ox;
                let w = rw * (-(dx * dx + dy2) * inv_2k2).exp();
                let idx = row + ix;
                num[idx][c] += val * w;
                den[idx][c] += w;
            }
        }
    };

    // Frame 0 (reference): exact identity splat with weight 1.0.
    for y in 0..height {
        let oy = (y as f32 + offset_f) * scale_f - offset_f;
        let y_bit = (y & 1) << 1;
        let row = y * width;
        for x in 0..width {
            let ox = (x as f32 + offset_f) * scale_f - offset_f;
            let c = RGGB_TO_RGB[y_bit | (x & 1)];
            splat_sample(ox, oy, c, ref_cfa[row + x], 1.0, &mut num, &mut den);
        }
    }

    let tile_px = cfg.tile_size.max(16);
    let tc_px = tile_px as f32;
    let mut global_shifts_px = vec![[0.0f32, 0.0f32]];
    let mut shift_confs = vec![0.0f32];
    let mut mean_lk_deltas = vec![0.0f32];
    let mut rejected_fracs = vec![0.0f32];
    let mut noise_sigmas = vec![0.0f32];

    for fr in &frames[1..] {
        let mov = sub(fr);
        let mov_g = full_res_green_luma(&mov, width, height);
        let (dy_g, dx_g, psr) = estimate_subpixel_shift_fft(&ref_g, &mov_g, width, height, 0.05);
        let (dy_px, dx_px) = if psr >= cfg.min_shift_conf {
            (dy_g, dx_g)
        } else {
            (0.0, 0.0)
        };

        let (flow_y, flow_x, gh, gw, mean_delta) = if cfg.refine_lk {
            refine_tile_flow_lk(&ref_g, &mov_g, width, height, dy_px, dx_px, tile_px, cfg.lk_iters)
        } else {
            (vec![dy_px], vec![dx_px], 1, 1, 0.0)
        };

        // Estimate frame-pair noise floor via MAD of warped full-res green diffs.
        let step = (expected / 16384).max(1);
        let mut diffs = Vec::with_capacity((expected / step) + 1);
        for i in (0..expected).step_by(step) {
            let my = i / width;
            let mx = i % width;
            let rx = mx as f32 + dx_px;
            let ry = my as f32 + dy_px;
            if rx >= 0.0 && rx <= (width - 1) as f32 && ry >= 0.0 && ry <= (height - 1) as f32 {
                diffs.push((mov_g[i] - sample_bilinear(&ref_g, width, height, ry, rx)).abs());
            }
        }
        let med_abs = median_f32(&mut diffs);
        let pair_sigma = (1.4826 * med_abs / std::f32::consts::SQRT_2).max(1e-5);

        let mut rejected_px = 0usize;
        let mut valid_px = 0usize;

        for y in 0..height {
            let y_bit = (y & 1) << 1;
            let row = y * width;
            for x in 0..width {
                let (fdy, fdx) = sample_tile_flow(&flow_y, &flow_x, gh, gw, tc_px, y as f32, x as f32);
                let rx_px = x as f32 + fdx;
                let ry_px = y as f32 + fdy;
                if rx_px < -1.0 || rx_px > width as f32 || ry_px < -1.0 || ry_px > height as f32 {
                    continue;
                }
                let ref_luma = sample_bilinear(
                    &ref_g,
                    width,
                    height,
                    ry_px.clamp(0.0, (height - 1) as f32),
                    rx_px.clamp(0.0, (width - 1) as f32),
                );
                let mov_luma = mov_g[row + x];
                let local_s = ref_local_std[row + x];
                let thresh = (cfg.robustness_sigma * pair_sigma.max(local_s * 0.35)).max(1e-4);
                let diff = (mov_luma - ref_luma).abs();
                let rw = if diff >= thresh {
                    0.0
                } else {
                    let u = diff / thresh;
                    let t = 1.0 - u * u;
                    t * t
                };
                valid_px += 1;
                if rw < 0.05 {
                    rejected_px += 1;
                    continue;
                }
                let ox = (rx_px + offset_f) * scale_f - offset_f;
                let oy = (ry_px + offset_f) * scale_f - offset_f;
                let c = RGGB_TO_RGB[y_bit | (x & 1)];
                splat_sample(ox, oy, c, mov[row + x], rw, &mut num, &mut den);
            }
        }

        let rej_frac = rejected_px as f32 / valid_px.max(1) as f32;
        global_shifts_px.push([(dy_px * 1000.0).round() / 1000.0, (dx_px * 1000.0).round() / 1000.0]);
        shift_confs.push((psr * 1000.0).round() / 1000.0);
        mean_lk_deltas.push((mean_delta * 10000.0).round() / 10000.0);
        rejected_fracs.push((rej_frac * 100000.0).round() / 100000.0);
        noise_sigmas.push((pair_sigma * 1_000_000.0).round() / 1_000_000.0);
    }

    // Reference edge-directed demosaic for coverage fallback on under-sampled channels.
    let ref_rgb_flat = crate::spatial::demosaic(
        &ref_cfa,
        width,
        height,
        [0, 1, 1, 2],
        crate::spatial::DemosaicMode::Directional,
    );
    let sample_ref_rgb = |iy: usize, ix: usize, c: usize| -> f32 {
        if scale == 1 {
            ref_rgb_flat[(iy * width + ix) * 3 + c]
        } else {
            let fy = ((iy as f32 + 0.5) / 2.0 - 0.5).clamp(0.0, (height - 1) as f32);
            let fx = ((ix as f32 + 0.5) / 2.0 - 0.5).clamp(0.0, (width - 1) as f32);
            let y0 = fy.floor() as usize;
            let x0 = fx.floor() as usize;
            let y1 = (y0 + 1).min(height - 1);
            let x1 = (x0 + 1).min(width - 1);
            let wy = fy - y0 as f32;
            let wx = fx - x0 as f32;
            let p00 = ref_rgb_flat[(y0 * width + x0) * 3 + c];
            let p01 = ref_rgb_flat[(y0 * width + x1) * 3 + c];
            let p10 = ref_rgb_flat[(y1 * width + x0) * 3 + c];
            let p11 = ref_rgb_flat[(y1 * width + x1) * 3 + c];
            (p00 * (1.0 - wx) + p01 * wx) * (1.0 - wy) + (p10 * (1.0 - wx) + p11 * wx) * wy
        }
    };

    let min_w = cfg.min_weight.max(1e-4);
    let mut out = vec![[0.0f32; 3]; out_len];
    let mut fallback_count = 0usize;
    for iy in 0..out_h {
        let row = iy * out_w;
        for ix in 0..out_w {
            let idx = row + ix;
            for c in 0..3 {
                let d = den[idx][c];
                if d >= min_w {
                    out[idx][c] = num[idx][c] / d;
                } else {
                    fallback_count += 1;
                    let fb = sample_ref_rgb(iy, ix, c);
                    if d <= 1e-6 {
                        out[idx][c] = fb;
                    } else {
                        let a = (d / min_w).clamp(0.0, 1.0);
                        out[idx][c] = a * (num[idx][c] / d) + (1.0 - a) * fb;
                    }
                }
            }
        }
    }

    let mean_rej = if frames.len() > 1 {
        rejected_fracs[1..].iter().sum::<f32>() / (frames.len() - 1) as f32
    } else {
        0.0
    };
    let fallback_frac = fallback_count as f32 / (out_len * 3).max(1) as f32;

    Ok((
        out,
        out_w,
        out_h,
        SuperResStats {
            n_frames: frames.len(),
            scale,
            out_width: out_w,
            out_height: out_h,
            kernel_sigma: sigma_k,
            robustness_sigma: cfg.robustness_sigma,
            min_weight: min_w,
            global_shifts_px,
            shift_confs_psr: shift_confs,
            mean_lk_delta_px: mean_lk_deltas,
            rejected_px_fracs: rejected_fracs,
            mean_rejected_frac: (mean_rej * 100000.0).round() / 100000.0,
            fallback_frac: (fallback_frac * 100000.0).round() / 100000.0,
            pair_noise_sigmas: noise_sigmas,
            dark_subtracted: dark.is_some(),
        },
    ))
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

    fn eval_neutral_zone_plate(y: f32, x: f32, w: usize, h: usize) -> f32 {
        // Neutral achromatic multi-frequency target with strong near-Nyquist stripes
        // (stresses Bayer color aliasing / false-color moire heavily).
        let ny = y - (h as f32) * 0.5;
        let nx = x - (w as f32) * 0.5;
        let r2 = (nx * nx + ny * ny) / (w as f32 * 0.45);
        let chirp = (0.28 * r2).cos();
        let stripe = (x * 1.9 + y * 0.35).cos();
        0.45 + 0.18 * chirp + 0.18 * stripe
    }

    fn sample_rggb_shifted(w: usize, h: usize, shift_y: f32, shift_x: f32, noise: f32, rng: &mut Lcg) -> Vec<f32> {
        let mut cfa = vec![0.0f32; w * h];
        for y in 0..h {
            for x in 0..w {
                let v = eval_neutral_zone_plate(y as f32 + shift_y, x as f32 + shift_x, w, h);
                cfa[y * w + x] = (v + rng.next_gauss(noise)).clamp(0.0, 1.0);
            }
        }
        cfa
    }

    fn chroma_mse(rgb: &[[f32; 3]], w: usize, h: usize, margin: usize) -> f64 {
        let mut sum = 0.0f64;
        let mut cnt = 0usize;
        for y in margin..(h - margin) {
            for x in margin..(w - margin) {
                let p = rgb[y * w + x];
                let rg = (p[0] - p[1]) as f64;
                let bg = (p[2] - p[1]) as f64;
                sum += 0.5 * (rg * rg + bg * bg);
                cnt += 1;
            }
        }
        sum / cnt.max(1) as f64
    }

    #[test]
    fn superres_suppresses_bayer_chroma_aliasing() {
        let mut rng = Lcg(2026);
        let (w, h) = (128usize, 128usize);
        // 8 handheld-like shifts covering all 4 Bayer phases + half-pixel offsets.
        let shifts: [(f32, f32); 8] = [
            (0.0, 0.0),
            (0.0, 1.0),
            (1.0, 0.0),
            (1.0, 1.0),
            (0.5, 0.5),
            (-0.5, 0.5),
            (0.5, -0.5),
            (-0.5, -0.5),
        ];
        let frames: Vec<Vec<f32>> = shifts
            .iter()
            .map(|&(sy, sx)| sample_rggb_shifted(w, h, sy, sx, 0.005, &mut rng))
            .collect();
        let refs: Vec<&[f32]> = frames.iter().map(|f| f.as_slice()).collect();

        // Single-frame directional demosaic baseline.
        let ref_rgb_flat = crate::spatial::demosaic(
            &frames[0],
            w,
            h,
            [0, 1, 1, 2],
            crate::spatial::DemosaicMode::Directional,
        );
        let ref_rgb: Vec<[f32; 3]> = ref_rgb_flat.chunks_exact(3).map(|c| [c[0], c[1], c[2]]).collect();
        let base_cmse = chroma_mse(&ref_rgb, w, h, 8);

        let cfg = SuperResConfig {
            scale: 1,
            kernel_sigma: 0.55,
            robustness_sigma: 5.0,
            min_shift_conf: 3.0,
            refine_lk: true,
            ..Default::default()
        };
        let (sr_rgb, out_w, out_h, stats) = fuse_superres_rgb(&refs, w, h, None, &cfg).unwrap();
        assert_eq!((out_w, out_h), (w, h));
        assert!(sr_rgb.iter().all(|p| p.iter().all(|v| v.is_finite())));
        let sr_cmse = chroma_mse(&sr_rgb, w, h, 8);
        let gain_db = 10.0 * (base_cmse.max(1e-12) / sr_cmse.max(1e-12)).log10();
        assert!(
            gain_db >= 6.0,
            "expected >= 6 dB chroma aliasing reduction, got {gain_db:.2} dB (base={base_cmse:.6}, sr={sr_cmse:.6}, shifts={:?})",
            stats.global_shifts_px
        );
    }

    #[test]
    fn superres_zero_shift_tripod_control_has_no_holes() {
        let mut rng = Lcg(314);
        let (w, h) = (96usize, 96usize);
        let frames: Vec<Vec<f32>> = (0..6)
            .map(|_| sample_rggb_shifted(w, h, 0.0, 0.0, 0.008, &mut rng))
            .collect();
        let refs: Vec<&[f32]> = frames.iter().map(|f| f.as_slice()).collect();
        let (rgb, ow, oh, stats) = fuse_superres_rgb(&refs, w, h, None, &SuperResConfig::default()).unwrap();
        assert_eq!((ow, oh), (w, h));
        assert!(rgb.iter().all(|p| p.iter().all(|v| v.is_finite() && *v >= 0.0)));
        assert!(stats.fallback_frac >= 0.0);
    }

    #[test]
    fn superres_rejects_moving_object_ghost() {
        let mut rng = Lcg(555);
        let (w, h) = (96usize, 96usize);
        let mut frames: Vec<Vec<f32>> = (0..6)
            .map(|_| sample_rggb_shifted(w, h, 0.0, 0.0, 0.004, &mut rng))
            .collect();
        // Inject a bright moving square across frames 1..6.
        for k in 1..6 {
            let x0 = 16 + k * 8;
            let y0 = 24;
            for y in y0..(y0 + 10) {
                for x in x0..(x0 + 10) {
                    frames[k][y * w + x] = 0.98;
                }
            }
        }
        let refs: Vec<&[f32]> = frames.iter().map(|f| f.as_slice()).collect();
        let cfg = SuperResConfig {
            robustness_sigma: 3.0,
            ..Default::default()
        };
        let (rgb, _, _, stats) = fuse_superres_rgb(&refs, w, h, None, &cfg).unwrap();
        assert!(stats.mean_rejected_frac > 0.005, "expected rejected moving pixels, got {}", stats.mean_rejected_frac);
        // Spot-check frame 3's square position against frame 0 neutral background.
        let p = rgb[29 * w + (16 + 3 * 8 + 5)];
        let ref_val = frames[0][29 * w + (16 + 3 * 8 + 5)];
        assert!((p[1] - ref_val).abs() < 0.15, "ghost leaked: out={} ref={}", p[1], ref_val);
    }

    #[test]
    fn superres_scale2_doubles_output_dimensions() {
        let mut rng = Lcg(888);
        let (w, h) = (64usize, 64usize);
        let shifts: [(f32, f32); 4] = [(0.0, 0.0), (0.0, 0.5), (0.5, 0.0), (0.5, 0.5)];
        let frames: Vec<Vec<f32>> = shifts
            .iter()
            .map(|&(sy, sx)| sample_rggb_shifted(w, h, sy, sx, 0.004, &mut rng))
            .collect();
        let refs: Vec<&[f32]> = frames.iter().map(|f| f.as_slice()).collect();
        let cfg = SuperResConfig {
            scale: 2,
            kernel_sigma: 0.65,
            min_shift_conf: 3.0,
            ..Default::default()
        };
        let (rgb, ow, oh, stats) = fuse_superres_rgb(&refs, w, h, None, &cfg).unwrap();
        assert_eq!((ow, oh), (w * 2, h * 2));
        assert_eq!(stats.scale, 2);
        assert!(rgb.iter().all(|p| p.iter().all(|v| v.is_finite())));
    }
}
