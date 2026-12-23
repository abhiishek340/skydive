//! Captured pixels to the frame that is sent, pure: D3D11 readback rows to a
//! packed BGRA image, the full-screen crop, the Private-mode composite (only
//! the target's own window captures on black, nothing else), downscaling,
//! and the 24-bit BGR rows the JPEG encoder takes.

/// Packed 8-bit BGRA, `width * 4` bytes per row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Bgra {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>,
}

/// Frames wider than this are scaled down before encoding (the brain refuses
/// frames over 16 MP, and models see less detail than this anyway).
pub const MAX_WIDTH: u32 = 1920;

impl Bgra {
    /// The change gate's luma samples of this image (frame_gate::grid).
    pub fn grid(&self) -> Vec<u8> {
        let w = self.width as usize;
        skydive_client_core::frame_gate::grid(
            &self.data,
            w,
            self.height as usize,
            w * 4,
            skydive_client_core::frame_gate::PixelLayout::Bgra32,
        )
    }

    pub fn black(width: u32, height: u32) -> Bgra {
        let mut data = vec![0u8; width as usize * height as usize * 4];
        for px in data.chunks_exact_mut(4) {
            px[3] = 255;
        }
        Bgra { width, height, data }
    }

    /// Rows of a mapped staging texture (`row_pitch` bytes apart, padded).
    pub fn from_rows(width: u32, height: u32, row_pitch: usize, src: &[u8]) -> Result<Bgra, String> {
        let row = width as usize * 4;
        if row_pitch < row || src.len() < row_pitch * (height as usize).saturating_sub(1) + row {
            return Err("capture: short texture readback".into());
        }
        let mut data = Vec::with_capacity(row * height as usize);
        for y in 0..height as usize {
            data.extend_from_slice(&src[y * row_pitch..y * row_pitch + row]);
        }
        Ok(Bgra { width, height, data })
    }

    #[cfg(test)]
    fn px(&self, x: u32, y: u32) -> &[u8] {
        let i = (y as usize * self.width as usize + x as usize) * 4;
        &self.data[i..i + 4]
    }
}

/// A monitor's `[left, top, right, bottom]` (physical pixels) as the
/// `[x, y, w, h]` global points the session lays displays out in.
pub fn monitor_bounds(rect: [i32; 4]) -> [f64; 4] {
    [
        rect[0] as f64,
        rect[1] as f64,
        (rect[2] - rect[0]) as f64,
        (rect[3] - rect[1]) as f64,
    ]
}

/// A frame the session composed (all displays) as the BGRA image the JPEG
/// encoder takes. Only BGRA, the layout this backend composes in.
pub fn from_image(image: skydive_client_core::backend::Image) -> Result<Bgra, String> {
    let want = image.width as usize * image.height as usize * 4;
    if image.layout != skydive_client_core::frame_gate::PixelLayout::Bgra32 || image.data.len() != want {
        return Err("capture: the composed frame is not BGRA of its size".into());
    }
    Ok(Bgra {
        width: image.width,
        height: image.height,
        data: image.data,
    })
}

fn clamp_rect(r: [f64; 4], w: u32, h: u32) -> Option<[u32; 4]> {
    let x0 = r[0].floor().max(0.0) as i64;
    let y0 = r[1].floor().max(0.0) as i64;
    let x1 = ((r[0] + r[2]).ceil() as i64).min(w as i64);
    let y1 = ((r[1] + r[3]).ceil() as i64).min(h as i64);
    (x1 > x0 && y1 > y0).then_some([x0 as u32, y0 as u32, (x1 - x0) as u32, (y1 - y0) as u32])
}

fn crop_rect(src: &Bgra, origin: [f64; 2], region: [f64; 4]) -> Result<[u32; 4], String> {
    let local = [region[0] - origin[0], region[1] - origin[1], region[2], region[3]];
    Ok(clamp_rect(local, src.width, src.height).ok_or("capture: region outside the display")?)
}

/// The part of `src` (whose top-left pixel is at global `origin`) inside
/// `region` (global pixels).
pub fn crop(src: &Bgra, origin: [f64; 2], region: [f64; 4]) -> Result<Bgra, String> {
    let [x, y, w, h] = crop_rect(src, origin, region)?;
    let mut data = Vec::with_capacity(w as usize * h as usize * 4);
    for row in y..y + h {
        let start = (row as usize * src.width as usize + x as usize) * 4;
        data.extend_from_slice(&src.data[start..start + w as usize * 4]);
    }
    Ok(Bgra {
        width: w,
        height: h,
        data,
    })
}

/// `downscale(crop(src, origin, region)?, max_width)` without copying the
/// crop first when it is scaled down anyway.
pub fn crop_fit(src: &Bgra, origin: [f64; 2], region: [f64; 4], max_width: u32) -> Result<Bgra, String> {
    let [x, y, w, h] = crop_rect(src, origin, region)?;
    if w <= max_width {
        return crop(src, origin, region);
    }
    let view = View {
        data: &src.data,
        stride: src.width as usize * 4,
        left: x as usize * 4,
        top: y as usize,
        width: w,
        height: h,
    };
    Ok(scale(&view, max_width))
}

/// A rectangle of a `Bgra` image, read in place.
struct View<'a> {
    data: &'a [u8],
    /// Bytes per row of `data`.
    stride: usize,
    /// Byte offset of the rectangle in each row, and its first row.
    left: usize,
    top: usize,
    width: u32,
    height: u32,
}

impl View<'_> {
    fn of(image: &Bgra) -> View<'_> {
        View {
            data: &image.data,
            stride: image.width as usize * 4,
            left: 0,
            top: 0,
            width: image.width,
            height: image.height,
        }
    }

    fn row(&self, y: usize) -> &[u8] {
        let start = (self.top + y) * self.stride + self.left;
        &self.data[start..start + self.width as usize * 4]
    }
}

/// One captured window of the target: its pixels and where they sit
/// (global pixels, top-left), and the parts of it the plan keeps.
pub struct Layer<'a> {
    pub image: &'a Bgra,
    pub origin: [f64; 2],
    pub keep: [f64; 4],
}

/// Private mode: a black frame of `region`, with each layer's own pixels
/// painted inside its `keep` rect, bottom layer first. Pixels from anything
/// but these per-window captures never enter it.
pub fn composite(region: [f64; 4], layers: &[Layer]) -> Bgra {
    let w = region[2].round().max(1.0) as u32;
    let h = region[3].round().max(1.0) as u32;
    let mut out = Bgra::black(w, h);
    for l in layers {
        let local = [l.keep[0] - region[0], l.keep[1] - region[1], l.keep[2], l.keep[3]];
        let Some([x, y, kw, kh]) = clamp_rect(local, w, h) else {
            continue;
        };
        // Find contiguous source columns, then reuse each span across rows.
        let src_x = |ox: u32| region[0] + ox as f64 - l.origin[0];
        let mut ox = x;
        while ox < x + kw {
            let gx = src_x(ox);
            if !(0.0..l.image.width as f64).contains(&gx) {
                ox += 1;
                continue;
            }
            let sx = gx as u32;
            // Usually one run. With fractional origins the global-to-window
            // calculation can repeat or skip a column at a rounding boundary.
            let limit = (x + kw - ox).min(l.image.width - sx);
            let len = (1..limit).find(|&i| src_x(ox + i) as u32 != sx + i).unwrap_or(limit);
            let bytes = len as usize * 4;
            for oy in y..y + kh {
                let gy = region[1] + oy as f64 - l.origin[1];
                if !(0.0..l.image.height as f64).contains(&gy) {
                    continue;
                }
                let s = (gy as usize * l.image.width as usize + sx as usize) * 4;
                let d = (oy as usize * w as usize + ox as usize) * 4;
                let src = &l.image.data[s..s + bytes];
                let dst = &mut out.data[d..d + bytes];
                // The frame stays opaque: alpha is 255 from `black` on.
                for (to, from) in dst.chunks_exact_mut(4).zip(src.chunks_exact(4)) {
                    to.copy_from_slice(&[from[0], from[1], from[2], 255]);
                }
            }
            ox += len;
        }
    }
    out
}

/// Never-touch apps: paint `black` (global pixels, the capture plan's) in
/// `img`, which shows `region` at whatever size it has now (cropped,
/// composited or scaled down), before the change grid is sampled and the
/// JPEG encoded.
pub fn black_out(img: &mut Bgra, region: [f64; 4], black: &[[f64; 4]]) {
    let stride = img.width as usize * 4;
    skydive_client_core::never_touch::black_out_frame(
        &mut img.data,
        [img.width, img.height],
        stride,
        skydive_client_core::frame_gate::PixelLayout::Bgra32,
        region,
        black,
    );
}

/// Largest box (pixels averaged into one) the fast path takes: its sums fit
/// 16 bits (`255 * 256`) and `reciprocal` divides them exactly.
const MAX_FAST_BOX: usize = 256;

/// `m` with `(s * m) >> 24 == s / n` for every sum of `n` bytes
/// (`s <= 255 * n`), `1 <= n <= MAX_FAST_BOX`: `s * m / 2^24` overshoots
/// `s / n` by less than `255 * n / 2^24`, under `1 / n` while
/// `255 * n * n < 2^24`, so never past the next whole number; and
/// `s * m <= 255 * 2^24 + 255 * n` fits a u32.
fn reciprocal(n: usize) -> u32 {
    debug_assert!((1..=MAX_FAST_BOX).contains(&n));
    (1u32 << 24) / n as u32 + 1
}

/// Scale down to at most `max_width` wide (box filter), keeping the aspect.
/// Output pixel `(x, y)` averages source columns `x*W/w .. (x+1)*W/w` of rows
/// `y*H/h .. (y+1)*H/h` (at least one of each), rounding down.
pub fn downscale(src: Bgra, max_width: u32) -> Bgra {
    if src.width <= max_width {
        return src;
    }
    scale(&View::of(&src), max_width)
}

/// `downscale` of a rectangle wider than `max_width`.
fn scale(src: &View, max_width: u32) -> Bgra {
    let w = max_width;
    let h = ((src.height as u64 * w as u64) / src.width as u64).max(1) as u32;
    let span = |i: u32, from: u32, to: u32| {
        let a = i as u64 * from as u64 / to as u64;
        let b = ((i as u64 + 1) * from as u64 / to as u64).max(a + 1);
        (a as usize, b as usize)
    };
    let cols: Vec<(usize, usize)> = (0..w).map(|x| span(x, src.width, w)).collect();
    let rows: Vec<(usize, usize)> = (0..h).map(|y| span(y, src.height, h)).collect();
    let widest = cols.iter().map(|(a, b)| b - a).max().unwrap_or(1);
    let tallest = rows.iter().map(|(a, b)| b - a).max().unwrap_or(1);
    let mut data = vec![0u8; w as usize * h as usize * 4];
    let ow = w as usize * 4;
    if widest * tallest <= MAX_FAST_BOX {
        box_fast(src, &cols, &rows, &mut data, ow);
    } else {
        box_exact(src, &cols, &rows, &mut data, ow);
    }
    Bgra {
        width: w,
        height: h,
        data,
    }
}

/// Small boxes (every case but tiny `max_width`s): per output row, its source
/// rows summed per channel in 16 bits (vectorized; a sum of at most 256
/// bytes fits), the columns of each output pixel added, then a multiply per
/// channel divides. Boxes at most two columns wide (any source up to twice
/// `max_width`) take their column sums from the sums of each column and its
/// right neighbour, so each output pixel is one 8-byte copy.
fn box_fast(src: &View, cols: &[(usize, usize)], rows: &[(usize, usize)], out: &mut [u8], ow: usize) {
    if ow == 0 {
        return;
    }
    let sw = src.width as usize * 4;
    let pairs = cols.iter().all(|(a, b)| b - a <= 2);
    // Column sums, a zero pixel, then (pairs) each column plus the next.
    let mut sums = vec![0u16; if pairs { 2 * sw + 4 } else { sw }];
    let start: Vec<usize> = cols
        .iter()
        .map(|&(a, b)| if pairs && b - a == 2 { sw + 4 + a * 4 } else { a * 4 })
        .collect();
    let mut boxsum = vec![0u16; ow];
    // Per row height (one or two of them): each output channel's reciprocal.
    let mut recips: Vec<(usize, Vec<u32>)> = Vec::new();
    for (dst, &(y0, y1)) in out.chunks_exact_mut(ow).zip(rows) {
        let colsum = &mut sums[..sw];
        let mut src_rows = (y0..y1).map(|y| src.row(y));
        if let Some(first) = src_rows.next() {
            for (acc, v) in colsum.iter_mut().zip(first) {
                *acc = *v as u16;
            }
        }
        for row in src_rows {
            for (acc, v) in colsum.iter_mut().zip(row) {
                *acc += *v as u16;
            }
        }
        if pairs {
            let (single, pair) = sums.split_at_mut(sw + 4);
            for ((p, a), b) in pair.iter_mut().zip(&single[..sw]).zip(&single[4..]) {
                *p = a + b;
            }
            for (b, &i) in boxsum.chunks_exact_mut(4).zip(&start) {
                b.copy_from_slice(&sums[i..i + 4]);
            }
        } else {
            for (b, (&i, &(x0, x1))) in boxsum.chunks_exact_mut(4).zip(start.iter().zip(cols)) {
                let lanes =
                    |p: &[u16]| u64::from(p[0]) | u64::from(p[1]) << 16 | u64::from(p[2]) << 32 | u64::from(p[3]) << 48;
                let acc: u64 = sums[i..i + (x1 - x0) * 4].chunks_exact(4).map(lanes).sum();
                b.copy_from_slice(&[acc as u16, (acc >> 16) as u16, (acc >> 32) as u16, (acc >> 48) as u16]);
            }
        }
        let ny = y1 - y0;
        let at = match recips.iter().position(|(n, _)| *n == ny) {
            Some(i) => i,
            None => {
                let m = cols.iter().flat_map(|(a, b)| [reciprocal(ny * (b - a)); 4]);
                recips.push((ny, m.collect()));
                recips.len() - 1
            }
        };
        for ((o, s), m) in dst.iter_mut().zip(&boxsum).zip(&recips[at].1) {
            *o = ((*s as u32 * m) >> 24) as u8;
        }
    }
}

/// Any box size: sums in u64 and a division per channel.
fn box_exact(src: &View, cols: &[(usize, usize)], rows: &[(usize, usize)], out: &mut [u8], ow: usize) {
    if ow == 0 {
        return;
    }
    for (dst, &(y0, y1)) in out.chunks_exact_mut(ow).zip(rows) {
        for (px, &(x0, x1)) in dst.chunks_exact_mut(4).zip(cols) {
            let mut acc = [0u64; 4];
            for row in (y0..y1).map(|y| src.row(y)) {
                for p in row[x0 * 4..x1 * 4].chunks_exact(4) {
                    for c in 0..4 {
                        acc[c] += p[c] as u64;
                    }
                }
            }
            let n = ((y1 - y0) * (x1 - x0)) as u64;
            for c in 0..4 {
                px[c] = (acc[c] / n) as u8;
            }
        }
    }
}

/// 24-bit BGR rows (GUID_WICPixelFormat24bppBGR), each padded to 4 bytes.
/// Returns the stride and the buffer.
pub fn to_bgr24(src: &Bgra) -> (u32, Vec<u8>) {
    let stride = (src.width as usize * 3).div_ceil(4) * 4;
    let mut out = vec![0u8; stride * src.height as usize];
    let row = src.width as usize * 4;
    if row > 0 {
        for (dst, src) in out.chunks_exact_mut(stride).zip(src.data.chunks_exact(row)) {
            for (to, from) in dst.chunks_exact_mut(3).zip(src.chunks_exact(4)) {
                to.copy_from_slice(&from[..3]);
            }
        }
    }
    (stride as u32, out)
}

/// Display ids (1-based, in enumeration order) whose monitor moved, resized,
/// changed handle or went away between two enumerations: their capture
/// streams must be reopened and their bounds read again. Based on upstream
/// #748 by @Ch1nYu (the layout was read once at startup, so a rearranged
/// display kept stale bounds).
pub fn changed_displays<T: PartialEq>(before: &[T], after: &[T]) -> Vec<u32> {
    (0..before.len().max(after.len()))
        .filter(|&i| before.get(i) != after.get(i))
        .map(|i| i as u32 + 1)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn solid(w: u32, h: u32, bgr: [u8; 3]) -> Bgra {
        let mut b = Bgra::black(w, h);
        for px in b.data.chunks_exact_mut(4) {
            px[..3].copy_from_slice(&bgr);
        }
        b
    }

    #[test]
    fn readback_strips_row_padding() {
        let mut rows = vec![0u8; 2 * 16];
        rows[..8].copy_from_slice(&[1, 2, 3, 4, 5, 6, 7, 8]);
        rows[16..24].copy_from_slice(&[9, 10, 11, 12, 13, 14, 15, 16]);
        let b = Bgra::from_rows(2, 2, 16, &rows).unwrap();
        assert_eq!(b.data, (1..=16).collect::<Vec<u8>>());
        assert!(Bgra::from_rows(2, 2, 4, &rows).is_err());
        assert!(Bgra::from_rows(2, 3, 16, &rows).is_err());
    }

    #[test]
    fn crop_takes_the_region_from_a_display_with_an_origin() {
        let mut d = solid(4, 2, [0, 0, 0]);
        let (x, y, width) = (3, 1, 4);
        d.data[(y * width + x) * 4] = 77; // pixel (3, 1)
        let c = crop(&d, [-4.0, 0.0], [-1.0, 1.0, 1.0, 1.0]).unwrap();
        assert_eq!((c.width, c.height, c.data[0]), (1, 1, 77));
        assert!(crop(&d, [0.0, 0.0], [10.0, 10.0, 5.0, 5.0]).is_err());
    }

    #[test]
    fn composite_holds_only_the_target_windows_on_black() {
        let red = solid(4, 4, [0, 0, 255]);
        let blue = solid(4, 4, [255, 0, 0]);
        // Region 10x6 at (100, 100). Red window at (101, 101), blue at (104, 102) on top of it.
        let layers = [
            Layer {
                image: &red,
                origin: [101.0, 101.0],
                keep: [101.0, 101.0, 4.0, 4.0],
            },
            Layer {
                image: &blue,
                origin: [104.0, 102.0],
                keep: [104.0, 102.0, 4.0, 4.0],
            },
        ];
        let out = composite([100.0, 100.0, 10.0, 6.0], &layers);
        let at = |x: usize, y: usize| out.data[(y * 10 + x) * 4..(y * 10 + x) * 4 + 3].to_vec();
        assert_eq!((out.width, out.height), (10, 6));
        assert_eq!(at(0, 0), vec![0, 0, 0], "padding is black");
        assert_eq!(at(1, 1), vec![0, 0, 255]);
        assert_eq!(at(4, 2), vec![255, 0, 0], "upper window wins");
        assert_eq!(at(9, 0), vec![0, 0, 0]);
        // A keep rect larger than the capture: the uncaptured part stays black.
        let small = solid(1, 1, [9, 9, 9]);
        let out = composite(
            [0.0, 0.0, 3.0, 1.0],
            &[Layer {
                image: &small,
                origin: [0.0, 0.0],
                keep: [0.0, 0.0, 3.0, 1.0],
            }],
        );
        assert_eq!(&out.data[..3], &[9, 9, 9]);
        assert_eq!(&out.data[4..7], &[0, 0, 0]);
    }

    #[test]
    fn composite_keeps_lower_pixels_outside_the_upper_capture() {
        let region = [-3.0, -1.0, 5.0, 3.0];
        let lower = solid(5, 3, [9, 7, 8]);
        let mut upper = solid(3, 2, [0, 7, 8]);
        for (i, pixel) in upper.data.chunks_exact_mut(4).enumerate() {
            pixel[0] = i as u8 + 1;
            pixel[3] = 0;
        }
        // The upper window's keep rect is larger than its captured pixels.
        let layers = [
            Layer {
                image: &lower,
                origin: [-3.0, -1.0],
                keep: region,
            },
            Layer {
                image: &upper,
                origin: [-2.0, -1.0],
                keep: region,
            },
        ];
        let out = composite(region, &layers);
        let expected = [9, 1, 2, 3, 9, 9, 4, 5, 6, 9, 9, 9, 9, 9, 9];
        let pixels: Vec<_> = expected.into_iter().flat_map(|blue| [blue, 7, 8, 255]).collect();
        assert_eq!(out.data, pixels);
    }

    #[test]
    fn composite_keeps_the_pixel_mapping_at_fractional_origins() {
        let mut image = solid(7, 1, [0, 0, 0]);
        for (i, pixel) in image.data.chunks_exact_mut(4).enumerate() {
            pixel[0] = i as u8 + 1;
        }
        let layer = Layer {
            image: &image,
            origin: [0.1, 0.0],
            keep: [1.1, 0.0, 5.0, 1.0],
        };
        // At x=4, (0.1 + 4) - 0.1 rounds just below 4, repeating column 3.
        let out = composite([0.1, 0.0, 7.0, 1.0], &[layer]);
        let blue: Vec<_> = out.data.chunks_exact(4).map(|p| p[0]).collect();
        assert_eq!(blue, [0, 2, 3, 4, 4, 6, 0]);
    }

    /// The per-pixel compositor `composite` replaced: one window lookup per
    /// pixel. The column runs must give the same bytes.
    fn composite_per_pixel(region: [f64; 4], layers: &[Layer]) -> Bgra {
        let w = region[2].round().max(1.0) as u32;
        let h = region[3].round().max(1.0) as u32;
        let mut out = Bgra::black(w, h);
        for l in layers {
            let local = [l.keep[0] - region[0], l.keep[1] - region[1], l.keep[2], l.keep[3]];
            let Some([x, y, kw, kh]) = clamp_rect(local, w, h) else {
                continue;
            };
            for oy in y..y + kh {
                for ox in x..x + kw {
                    let gx = region[0] + ox as f64 - l.origin[0];
                    let gy = region[1] + oy as f64 - l.origin[1];
                    if gx < 0.0 || gy < 0.0 || gx >= l.image.width as f64 || gy >= l.image.height as f64 {
                        continue;
                    }
                    let src = l.image.px(gx as u32, gy as u32);
                    let i = (oy as usize * w as usize + ox as usize) * 4;
                    out.data[i..i + 3].copy_from_slice(&src[..3]);
                }
            }
        }
        out
    }

    struct Rng(u64);

    impl Rng {
        fn next(&mut self) -> u64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            self.0
        }

        /// A whole number in [-span, span] plus a fraction. Region and
        /// origins share these fractions, so global-to-window positions land
        /// just below or above whole columns as often as they do on screen.
        fn coord(&mut self, span: u64) -> f64 {
            const FRACTIONS: [f64; 8] = [0.0, 0.0, 0.1, 0.2, 0.25, 0.3, 0.7, 0.9];
            let whole = (self.next() % (2 * span + 1)) as f64 - span as f64;
            whole + FRACTIONS[(self.next() % 8) as usize]
        }
    }

    #[test]
    fn composite_matches_the_per_pixel_mapping_on_random_layouts() {
        let mut r = Rng(0x9e37_79b9_7f4a_7c15);
        for _ in 0..2_000 {
            let region = [
                r.coord(50),
                r.coord(50),
                r.coord(30).abs() + 1.0,
                r.coord(20).abs() + 1.0,
            ];
            let images: Vec<Bgra> = (0..1 + r.next() % 3)
                .map(|_| {
                    let (w, h) = (1 + r.next() % 40, 1 + r.next() % 30);
                    let data = (0..w * h * 4).map(|_| r.next() as u8).collect();
                    Bgra {
                        width: w as u32,
                        height: h as u32,
                        data,
                    }
                })
                .collect();
            let layers: Vec<Layer> = images
                .iter()
                .map(|image| Layer {
                    image,
                    origin: [r.coord(60), r.coord(60)],
                    keep: [r.coord(60), r.coord(60), r.coord(45).abs(), r.coord(45).abs()],
                })
                .collect();
            assert_eq!(
                composite(region, &layers).data,
                composite_per_pixel(region, &layers).data,
                "region {region:?}"
            );
        }
    }

    /// P-08: a listed window on the second monitor (left of the primary,
    /// negative origin), captured at 2560 wide and scaled down to 1920:
    /// none of its pixels survive, the rest of the monitor does.
    #[test]
    fn black_out_hides_a_listed_window_after_the_crop_and_downscale() {
        let monitor = [-2560.0, 0.0, 2560.0, 1440.0];
        let listed = [-1000.0, 200.0, 301.0, 151.0];
        let mut src = Bgra::black(2560, 1440);
        for y in 0..1440usize {
            for x in 0..2560usize {
                let (gx, gy) = (x as f64 - 2560.0, y as f64);
                let inside =
                    gx >= listed[0] && gx < listed[0] + listed[2] && gy >= listed[1] && gy < listed[1] + listed[3];
                let v = if inside { 250 } else { 40 };
                src.data[(y * 2560 + x) * 4..][..3].copy_from_slice(&[v, v, v]);
            }
        }
        let mut img = crop_fit(&src, [monitor[0], monitor[1]], monitor, MAX_WIDTH).unwrap();
        assert_eq!(img.width, 1920);
        black_out(&mut img, monitor, &[listed]);
        // Downscaling averages a listed pixel into its neighbours: anything
        // brighter than the background holds some of it.
        assert!(
            img.data.chunks_exact(4).all(|p| p[0] <= 40 && p[3] == 255),
            "a listed pixel left"
        );
        assert!(img.data.chunks_exact(4).any(|p| p[0] == 40));
        // Nothing to paint: the image is unchanged.
        let before = img.clone();
        black_out(&mut img, monitor, &[]);
        assert_eq!(img, before);
    }

    #[test]
    fn downscale_keeps_aspect_and_averages() {
        let mut b = solid(4, 2, [0, 0, 0]);
        b.data[0] = 200; // (0,0) blue 200
        let d = downscale(b.clone(), 2);
        assert_eq!((d.width, d.height), (2, 1));
        assert_eq!(d.data[0], 50, "four pixels averaged");
        assert_eq!(downscale(b.clone(), 1920), b, "small frames untouched");
    }

    /// The per-pixel box filter `downscale` replaced. The row sums must give
    /// the same bytes.
    fn downscale_per_pixel(src: Bgra, max_width: u32) -> Bgra {
        if src.width <= max_width {
            return src;
        }
        let w = max_width;
        let h = ((src.height as u64 * w as u64) / src.width as u64).max(1) as u32;
        let mut data = vec![0u8; w as usize * h as usize * 4];
        for y in 0..h {
            let y0 = y as u64 * src.height as u64 / h as u64;
            let y1 = ((y as u64 + 1) * src.height as u64 / h as u64).max(y0 + 1);
            for x in 0..w {
                let x0 = x as u64 * src.width as u64 / w as u64;
                let x1 = ((x as u64 + 1) * src.width as u64 / w as u64).max(x0 + 1);
                let mut acc = [0u64; 4];
                for sy in y0..y1 {
                    for sx in x0..x1 {
                        let p = src.px(sx as u32, sy as u32);
                        for c in 0..4 {
                            acc[c] += p[c] as u64;
                        }
                    }
                }
                let n = (y1 - y0) * (x1 - x0);
                let i = (y as usize * w as usize + x as usize) * 4;
                for c in 0..4 {
                    data[i + c] = (acc[c] / n) as u8;
                }
            }
        }
        Bgra {
            width: w,
            height: h,
            data,
        }
    }

    #[test]
    fn the_reciprocal_divides_every_box_sum_exactly() {
        for n in 1..=MAX_FAST_BOX {
            let m = reciprocal(n);
            for s in 0..=255 * n as u32 {
                assert_eq!((s * m) >> 24, s / n as u32, "{s} / {n}");
            }
        }
    }

    #[test]
    fn downscale_matches_the_per_pixel_filter() {
        let mut r = Rng(0x2545_f491_4f6c_dd1d);
        let mut image = |w: u32, h: u32| Bgra {
            width: w,
            height: h,
            data: (0..w * h * 4).map(|_| r.next() as u8).collect(),
        };
        // A display to MAX_WIDTH and the other box widths (2, 2-3) at
        // smaller sizes, odd sizes,
        // boxes past the fast path (tiny widths), and extremes.
        let cases = [
            (2560, 1600, MAX_WIDTH),
            (960, 540, 480),
            (1280, 720, 480),
            (1921, 7, MAX_WIDTH),
            (255, 255, 255),
            (255, 255, 0),
        ];
        for (w, h, max) in cases {
            let src = image(w, h);
            assert_eq!(
                downscale(src.clone(), max),
                downscale_per_pixel(src, max),
                "{w}x{h} to {max}"
            );
        }
        let mut r = Rng(0x9e37_79b9_7f4a_7c15);
        for _ in 0..400 {
            let (w, h) = (2 + r.next() as u32 % 90, 1 + r.next() as u32 % 70);
            let max = r.next() as u32 % w;
            let src = Bgra {
                width: w,
                height: h,
                data: (0..w * h * 4).map(|_| r.next() as u8).collect(),
            };
            assert_eq!(
                downscale(src.clone(), max),
                downscale_per_pixel(src, max),
                "{w}x{h} to {max}"
            );
        }
        // All 255: the largest sums, in the fast path and past it.
        for (w, h, max) in [(512, 512, 32), (512, 512, 31), (300, 9, 1)] {
            let src = solid(w, h, [255, 255, 255]);
            assert_eq!(
                downscale(src.clone(), max),
                downscale_per_pixel(src, max),
                "{w}x{h} to {max}"
            );
        }
    }

    #[test]
    fn crop_fit_is_crop_then_downscale() {
        let mut r = Rng(0x51_7cc1_b727_220a);
        let src = Bgra {
            width: 300,
            height: 120,
            data: (0..300 * 120 * 4).map(|_| r.next() as u8).collect(),
        };
        let origin = [-40.0, 10.0];
        for region in [
            [-40.0, 10.0, 300.0, 120.0], // the whole display
            [-25.5, 21.0, 211.0, 77.25], // inside, fractional
            [-100.0, 0.0, 500.0, 500.0], // larger than the display
            [200.0, 100.0, 50.0, 50.0],  // the bottom-right corner
        ] {
            for max in [0, 1, 7, 64, 150, 299, 300] {
                let expected = crop(&src, origin, region).map(|c| downscale(c, max));
                assert_eq!(crop_fit(&src, origin, region, max), expected, "{region:?} to {max}");
            }
        }
        assert!(crop_fit(&src, origin, [1000.0, 0.0, 5.0, 5.0], 64).is_err());
    }

    #[test]
    fn monitors_lay_out_at_their_physical_positions_and_compose_in_bgra() {
        use skydive_client_core::backend::{Image, PixelView};
        use skydive_client_core::displays::{self, MAX_EDGE};
        use skydive_client_core::frame_gate::PixelLayout;
        use skydive_client_core::protocol::DisplayInfo;

        // Per-monitor DPI aware: a 4K monitor at 150 % and a 1080p one at
        // 100 % left of it, 156 px higher, are 3840x2160 and 1920x1080
        // physical pixels at their EnumDisplayMonitors rects.
        let monitors = [[0, 0, 3840, 2160], [-1920, -156, 0, 924]];
        assert_eq!(monitor_bounds(monitors[1]), [-1920.0, -156.0, 1920.0, 1080.0]);
        let listed: Vec<DisplayInfo> = monitors
            .iter()
            .enumerate()
            .map(|(i, m)| {
                let b = monitor_bounds(*m);
                DisplayInfo {
                    id: i as u32 + 1,
                    width_pt: b[2],
                    height_pt: b[3],
                    scale: 1.0,
                    origin: [b[0], b[1]],
                }
            })
            .collect();
        let l = displays::layout(&listed, MAX_EDGE).unwrap();
        assert_eq!(l.region, [-1920.0, -156.0, 5760.0, 2316.0]);
        assert_eq!(l.width, MAX_EDGE);
        let mut img = Image::black(l.width, l.height, PixelLayout::Bgra32);
        for (d, colour) in l.displays.iter().zip([[0u8, 0, 200], [200, 0, 0]]) {
            let shot = solid(d.bounds[2] as u32, d.bounds[3] as u32, colour);
            let view = PixelView {
                data: &shot.data,
                width: shot.width,
                height: shot.height,
                stride: shot.width as usize * 4,
                layout: PixelLayout::Bgra32,
            };
            displays::paint(&mut img, d.rect, &view).unwrap();
        }
        let bgra = from_image(img).unwrap();
        let [x, y, w, h] = l.rect_of(1).unwrap();
        assert_eq!(bgra.px(x + w / 2, y + h / 2), &[0, 0, 200, 255]);
        let [x, y, w, h] = l.rect_of(2).unwrap();
        assert_eq!(bgra.px(x + w / 2, y + h / 2), &[200, 0, 0, 255]);
        assert_eq!(bgra.px(10, l.height - 1), &[0, 0, 0, 255], "below the left monitor");
        // Only BGRA of the stated size is encoded.
        let rgb = Image::black(4, 4, PixelLayout::Rgb24);
        assert!(from_image(rgb).is_err());
        let short = Image {
            data: vec![0; 8],
            ..Image::black(4, 4, PixelLayout::Bgra32)
        };
        assert!(from_image(short).is_err());
    }

    #[test]
    fn a_moved_or_removed_monitor_is_reported() {
        let primary = (1, [0, 0, 2560, 1440]);
        let left = (2, [-1920, 156, 0, 1236]);
        let right = (3, [2560, 165, 4480, 1245]);
        let before = [primary, left, right];
        assert!(changed_displays(&before, &before).is_empty());
        // upstream #748: the left display shifted up by 156 px
        let shifted = [primary, (2, [-1920, 0, 0, 1080]), right];
        assert_eq!(changed_displays(&before, &shifted), vec![2]);
        // unplugged: display 3 is gone; plugged in: display 4 is new
        assert_eq!(changed_displays(&before, &before[..2]), vec![3]);
        assert_eq!(changed_displays(&before[..2], &before), vec![3]);
        // same place, another monitor (new handle)
        assert_eq!(changed_displays(&before, &[primary, (9, left.1), right]), vec![2]);
    }

    #[test]
    fn bgr24_rows_are_padded_to_four_bytes() {
        let (stride, buf) = to_bgr24(&solid(3, 2, [1, 2, 3]));
        assert_eq!(stride, 12);
        assert_eq!(&buf[..9], &[1, 2, 3, 1, 2, 3, 1, 2, 3]);
        assert_eq!(buf.len(), 24);
        // Every row width modulo 4, against a pixel-by-pixel copy.
        let mut r = Rng(7);
        for w in 0..9u32 {
            let src = Bgra {
                width: w,
                height: 3,
                data: (0..w * 3 * 4).map(|_| r.next() as u8).collect(),
            };
            let (stride, buf) = to_bgr24(&src);
            let mut expected = vec![0u8; stride as usize * 3];
            for y in 0..3 {
                for x in 0..w as usize {
                    let s = (y * w as usize + x) * 4;
                    let d = y * stride as usize + x * 3;
                    expected[d..d + 3].copy_from_slice(&src.data[s..s + 3]);
                }
            }
            assert_eq!(buf, expected, "width {w}");
        }
    }
}
