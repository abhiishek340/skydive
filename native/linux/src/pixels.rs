//! Pixels: X11 ZPixmap (or PipeWire BGRx/RGBx) rows to RGB, a black canvas
//! that only the target's windows are pasted on (Private mode), downscaling
//! and JPEG. Pure, so it is tested on any OS.

use skydive_client_core::backend::Frame;
use skydive_client_core::frame_gate::{self, PixelLayout};
use skydive_client_core::privacy::TargetBinding;

/// How one pixel is laid out in the source image.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PixelFormat {
    /// 24 or 32 (X11 depth 24 and 32 visuals use 32; some servers pack 24).
    pub bits_per_pixel: u8,
    pub red_mask: u32,
    pub green_mask: u32,
    pub blue_mask: u32,
    /// Image byte order: true for LSBFirst (little endian).
    pub lsb_first: bool,
}

impl PixelFormat {
    /// The common X11 TrueColor layout on little-endian machines (BGRX bytes).
    pub const BGRX: PixelFormat = PixelFormat {
        bits_per_pixel: 32,
        red_mask: 0x00ff_0000,
        green_mask: 0x0000_ff00,
        blue_mask: 0x0000_00ff,
        lsb_first: true,
    };
    /// PipeWire `RGBx` / `RGBA` (bytes R, G, B, X).
    pub const RGBX: PixelFormat = PixelFormat {
        bits_per_pixel: 32,
        red_mask: 0x0000_00ff,
        green_mask: 0x0000_ff00,
        blue_mask: 0x00ff_0000,
        lsb_first: true,
    };
}

fn channel(pixel: u32, mask: u32) -> u8 {
    if mask == 0 {
        return 0;
    }
    let shift = mask.trailing_zeros();
    let bits = (mask >> shift).count_ones();
    let v = (pixel & mask) >> shift;
    if bits >= 8 {
        (v >> (bits - 8)) as u8
    } else {
        ((v * 255) / ((1 << bits) - 1)) as u8
    }
}

/// Where a channel sits when it is one whole byte of the pixel (the usual
/// 8-bit layouts): its byte index. `channel` then reads exactly that byte.
fn byte_index(mask: u32, bytes: usize, lsb_first: bool) -> Option<usize> {
    let shift = mask.trailing_zeros() as usize;
    if mask == 0 || shift % 8 != 0 || mask >> shift != 0xff || shift / 8 >= bytes {
        return None;
    }
    Some(if lsb_first { shift / 8 } else { bytes - 1 - shift / 8 })
}

/// Rows of `stride` bytes to tightly packed RGB.
pub fn to_rgb(data: &[u8], width: u32, height: u32, stride: usize, f: PixelFormat) -> Result<Vec<u8>, String> {
    let bytes = match f.bits_per_pixel {
        32 => 4,
        24 => 3,
        other => return Err(format!("unsupported pixel size: {other} bits")),
    };
    let (w, h) = (width as usize, height as usize);
    if stride < w * bytes || data.len() < stride * h.saturating_sub(1) + w * bytes {
        return Err("short image".into());
    }
    let mut out = vec![0u8; w * h * 3];
    if w == 0 {
        return Ok(out);
    }
    let rows = out.chunks_exact_mut(w * 3).zip(data.chunks(stride));
    let index = |mask| byte_index(mask, bytes, f.lsb_first);
    match (index(f.red_mask), index(f.green_mask), index(f.blue_mask), bytes) {
        // Byte channels (BGRX, RGBX and their kin): a byte shuffle per pixel.
        (Some(r), Some(g), Some(b), 4) => {
            for (dst, src) in rows {
                for (to, px) in dst.chunks_exact_mut(3).zip(src[..w * 4].chunks_exact(4)) {
                    to.copy_from_slice(&[px[r], px[g], px[b]]);
                }
            }
        }
        (Some(r), Some(g), Some(b), _) => {
            for (dst, src) in rows {
                for (to, px) in dst.chunks_exact_mut(3).zip(src[..w * 3].chunks_exact(3)) {
                    to.copy_from_slice(&[px[r], px[g], px[b]]);
                }
            }
        }
        _ => {
            for (dst, src) in rows {
                for (to, px) in dst.chunks_exact_mut(3).zip(src[..w * bytes].chunks_exact(bytes)) {
                    let mut v = 0u32;
                    for (i, b) in px.iter().enumerate() {
                        let shift = if f.lsb_first { 8 * i } else { 8 * (bytes - 1 - i) };
                        v |= (*b as u32) << shift;
                    }
                    to.copy_from_slice(&[
                        channel(v, f.red_mask),
                        channel(v, f.green_mask),
                        channel(v, f.blue_mask),
                    ]);
                }
            }
        }
    }
    Ok(out)
}

/// X11 scanline length in bytes for a ZPixmap row.
pub fn x11_stride(width: u32, bits_per_pixel: u8, scanline_pad: u8) -> usize {
    let bits = width as usize * bits_per_pixel as usize;
    let pad = scanline_pad.max(8) as usize;
    bits.div_ceil(pad) * pad / 8
}

/// An RGB image. Private-mode frames start black: only the target's pixels
/// are pasted in, so nothing else can show.
#[derive(Debug, Clone, PartialEq)]
pub struct Canvas {
    pub width: u32,
    pub height: u32,
    pub rgb: Vec<u8>,
}

impl Canvas {
    /// Never-touch apps: paint `black` (global pixels, the capture plan's)
    /// in this canvas, which shows `region`, before it is scaled, sampled
    /// for the change gate or encoded (`into_frame`).
    pub fn black_out(&mut self, region: [f64; 4], black: &[[f64; 4]]) {
        let stride = self.width as usize * 3;
        skydive_client_core::never_touch::black_out_frame(
            &mut self.rgb,
            [self.width, self.height],
            stride,
            PixelLayout::Rgb24,
            region,
            black,
        );
    }

    pub fn black(width: u32, height: u32) -> Canvas {
        Canvas {
            width,
            height,
            rgb: vec![0; width as usize * height as usize * 3],
        }
    }

    /// Paste `src` (RGB, `sw` x `sh`) with its top-left at (`dx`, `dy`) in
    /// canvas pixels, writing only inside `clip` (`[x, y, w, h]`, canvas
    /// pixels). Returns the number of pixels written.
    pub fn paste(&mut self, src: &[u8], sw: u32, sh: u32, dx: i64, dy: i64, clip: [i64; 4]) -> usize {
        let x1 = dx.max(clip[0]).max(0);
        let y1 = dy.max(clip[1]).max(0);
        let x2 = (dx + sw as i64).min(clip[0] + clip[2]).min(self.width as i64);
        let y2 = (dy + sh as i64).min(clip[1] + clip[3]).min(self.height as i64);
        if x2 <= x1 || y2 <= y1 || src.len() < sw as usize * sh as usize * 3 {
            return 0;
        }
        let n = (x2 - x1) as usize;
        for y in y1..y2 {
            let s = (((y - dy) as usize) * sw as usize + (x1 - dx) as usize) * 3;
            let d = ((y as usize) * self.width as usize + x1 as usize) * 3;
            self.rgb[d..d + n * 3].copy_from_slice(&src[s..s + n * 3]);
        }
        n * (y2 - y1) as usize
    }

    /// Box-average down by an integer factor so the width is at most `max_w`.
    /// Works in place: output row `y` is written only after source rows
    /// `y*k..y*k+k` are read, and it lies before every later source row.
    pub fn fit_width(self, max_w: u32) -> Canvas {
        if self.width <= max_w || max_w == 0 {
            return self;
        }
        let k = self.width.div_ceil(max_w) as usize;
        let (sw, w, h) = (self.width as usize, self.width as usize / k, self.height as usize / k);
        let mut rgb = self.rgb;
        let mut row = vec![0u8; w * 3];
        for y in 0..h {
            let src = &rgb[y * k * sw * 3..(y + 1) * k * sw * 3];
            match k {
                2 => box_row::<2>(src, sw, &mut row),
                3 => box_row::<3>(src, sw, &mut row),
                4 => box_row::<4>(src, sw, &mut row),
                _ => box_row_any(src, sw, k, &mut row),
            }
            rgb[y * w * 3..(y + 1) * w * 3].copy_from_slice(&row);
        }
        rgb.truncate(w * h * 3);
        Canvas {
            width: w as u32,
            height: h as u32,
            rgb,
        }
    }

    /// The frame this canvas sends: scaled to MAX_FRAME_WIDTH and sampled for
    /// the change gate now, encoded only if the session sends it.
    pub fn into_frame(self, owner: Option<TargetBinding>) -> Frame {
        let canvas = self.fit_width(MAX_FRAME_WIDTH);
        let (w, h) = (canvas.width as usize, canvas.height as usize);
        Frame {
            width: canvas.width,
            height: canvas.height,
            owner,
            grid: frame_gate::grid(&canvas.rgb, w, h, w * 3, PixelLayout::Rgb24),
            encoder: Box::new(move || canvas.jpeg(JPEG_QUALITY)),
        }
    }

    pub fn jpeg(&self, quality: u8) -> Result<Vec<u8>, String> {
        let (w, h) = (u16::try_from(self.width), u16::try_from(self.height));
        let (Ok(w), Ok(h)) = (w, h) else {
            return Err("frame too large for JPEG".into());
        };
        let mut out = Vec::new();
        jpeg_encoder::Encoder::new(&mut out, quality)
            .encode(&self.rgb, w, h, jpeg_encoder::ColorType::Rgb)
            .map_err(|e| format!("jpeg: {e}"))?;
        Ok(out)
    }
}

/// One output row of a `K`x`K` box average: `src` holds `K` source rows of
/// `sw` RGB pixels, `out` the output row (`sw / K` pixels).
fn box_row<const K: usize>(src: &[u8], sw: usize, out: &mut [u8]) {
    let rows: [&[u8]; K] = std::array::from_fn(|i| &src[i * sw * 3..(i + 1) * sw * 3]);
    for (x, to) in out.chunks_exact_mut(3).enumerate() {
        let mut sum = [0u32; 3];
        for r in &rows {
            let block = &r[x * K * 3..(x + 1) * K * 3];
            for px in block.chunks_exact(3) {
                for c in 0..3 {
                    sum[c] += px[c] as u32;
                }
            }
        }
        for c in 0..3 {
            to[c] = (sum[c] / (K * K) as u32) as u8;
        }
    }
}

fn box_row_any(src: &[u8], sw: usize, k: usize, out: &mut [u8]) {
    for (x, to) in out.chunks_exact_mut(3).enumerate() {
        let mut sum = [0u32; 3];
        for yy in 0..k {
            let block = &src[(yy * sw + x * k) * 3..(yy * sw + (x + 1) * k) * 3];
            for px in block.chunks_exact(3) {
                for c in 0..3 {
                    sum[c] += px[c] as u32;
                }
            }
        }
        for c in 0..3 {
            to[c] = (sum[c] / (k * k) as u32) as u8;
        }
    }
}

/// Global points `[x, y, w, h]` to canvas pixels for a canvas showing `region`.
pub fn to_canvas(rect: [f64; 4], region: [f64; 4], size: [u32; 2]) -> [i64; 4] {
    let sx = size[0] as f64 / region[2];
    let sy = size[1] as f64 / region[3];
    let x = ((rect[0] - region[0]) * sx).round() as i64;
    let y = ((rect[1] - region[1]) * sy).round() as i64;
    [x, y, (rect[2] * sx).round() as i64, (rect[3] * sy).round() as i64]
}

/// Frames wider than this are scaled down before encoding.
pub const MAX_FRAME_WIDTH: u32 = 1920;

/// A RandR monitor's bounds (root-window pixels) as a GetImage area:
/// `(x, y, w, h)` within X's 16-bit coordinates, at least one pixel. None
/// for an area X cannot address.
pub fn root_area(bounds: [f64; 4]) -> Option<(i16, i16, u16, u16)> {
    let [x, y, w, h] = bounds.map(|v| v.round());
    let fits = |v: f64, lo: f64, hi: f64| v.is_finite() && v >= lo && v <= hi;
    (fits(x, i16::MIN as f64, i16::MAX as f64)
        && fits(y, i16::MIN as f64, i16::MAX as f64)
        && fits(w, 1.0, u16::MAX as f64)
        && fits(h, 1.0, u16::MAX as f64))
    .then_some((x as i16, y as i16, w as u16, h as u16))
}

/// A frame the session composed (all displays) as the canvas the JPEG
/// encoder takes. Only RGB, the layout this backend composes in.
pub fn from_image(image: skydive_client_core::backend::Image) -> Result<Canvas, String> {
    let want = image.width as usize * image.height as usize * 3;
    if image.layout != PixelLayout::Rgb24 || image.data.len() != want {
        return Err("capture: the composed frame is not RGB of its size".into());
    }
    Ok(Canvas {
        width: image.width,
        height: image.height,
        rgb: image.data,
    })
}

pub const JPEG_QUALITY: u8 = 70;

#[cfg(test)]
mod black_out_tests {
    use super::*;

    /// P-08: a listed window across the top-left corner of a monitor right
    /// of the primary; after the black-out and the scale-down nothing of it
    /// is left.
    #[test]
    fn black_out_hides_a_listed_window_before_the_frame_is_made() {
        let region = [1920.0, 0.0, 3840.0, 2160.0];
        let listed = [1800.0, -50.0, 701.0, 401.0];
        let (w, h) = (3840usize, 2160usize);
        let mut rgb = vec![30u8; w * h * 3];
        for y in 0..350 {
            for x in 0..581 {
                rgb[(y * w + x) * 3..][..3].fill(240);
            }
        }
        let mut canvas = Canvas {
            width: w as u32,
            height: h as u32,
            rgb,
        };
        canvas.black_out(region, &[listed]);
        assert!(!canvas.rgb.contains(&240), "a listed pixel left");
        let frame = canvas.into_frame(None);
        assert!(frame.width <= MAX_FRAME_WIDTH);
        let jpeg = frame.encode().unwrap();
        assert!(!jpeg.is_empty());
    }
}

#[cfg(test)]
mod all_displays_tests {
    use super::*;
    use skydive_client_core::backend::{Image, PixelView};
    use skydive_client_core::displays::{self, MAX_EDGE};
    use skydive_client_core::protocol::DisplayInfo;

    /// The (height, width) in a baseline JPEG's SOF0 segment.
    fn jpeg_size(jpeg: &[u8]) -> (u16, u16) {
        let at = jpeg.windows(2).position(|w| w == [0xFF, 0xC0]).expect("SOF0");
        let be = |i: usize| u16::from_be_bytes([jpeg[i], jpeg[i + 1]]);
        (be(at + 5), be(at + 7))
    }

    #[test]
    fn randr_monitors_compose_into_one_jpeg_of_the_layout_size() {
        // X11 root coordinates: a 2560x1440 primary at x 1920 and a
        // 1920x1080 monitor at x 0, top-aligned: a gap under the smaller one.
        let monitors = [[1920.0, 0.0, 2560.0, 1440.0], [0.0, 0.0, 1920.0, 1080.0]];
        let listed: Vec<DisplayInfo> = monitors
            .iter()
            .enumerate()
            .map(|(i, m)| DisplayInfo {
                id: i as u32 + 1,
                width_pt: m[2],
                height_pt: m[3],
                scale: 1.0,
                origin: [m[0], m[1]],
            })
            .collect();
        let l = displays::layout(&listed, MAX_EDGE).unwrap();
        assert_eq!((l.width, l.height), (2560, 823));
        let mut img = Image::black(l.width, l.height, PixelLayout::Rgb24);
        for (d, shade) in l.displays.iter().zip([200u8, 90]) {
            let (_, _, w, h) = root_area(d.bounds).unwrap();
            let rgb = vec![shade; w as usize * h as usize * 3];
            let view = PixelView {
                data: &rgb,
                width: w as u32,
                height: h as u32,
                stride: w as usize * 3,
                layout: PixelLayout::Rgb24,
            };
            displays::paint(&mut img, d.rect, &view).unwrap();
        }
        let canvas = from_image(img).unwrap();
        let px = |x: u32, y: u32| canvas.rgb[(y * canvas.width + x) as usize * 3];
        let [x, y, w, h] = l.rect_of(1).unwrap();
        assert_eq!(px(x + w / 2, y + h / 2), 200);
        let [x, y, w, h] = l.rect_of(2).unwrap();
        assert_eq!(px(x + w / 2, y + h / 2), 90);
        assert_eq!(px(10, l.height - 1), 0, "under the smaller monitor: black");
        // Encoded at the layout's own size: never refit to MAX_FRAME_WIDTH,
        // or the display rects the brain gets would not fit the picture.
        let jpeg = canvas.jpeg(JPEG_QUALITY).unwrap();
        assert_eq!(jpeg_size(&jpeg), (823, 2560));
        assert!(from_image(Image::black(2, 2, PixelLayout::Bgra32)).is_err());
    }

    #[test]
    fn root_areas_stay_inside_x11_coordinates() {
        assert_eq!(root_area([1920.0, 0.0, 2560.0, 1440.0]), Some((1920, 0, 2560, 1440)));
        assert_eq!(root_area([0.0, 0.0, 0.0, 10.0]), None, "no width");
        assert_eq!(root_area([40000.0, 0.0, 10.0, 10.0]), None, "past i16");
        assert_eq!(root_area([0.0, 0.0, 70000.0, 10.0]), None, "past u16");
        assert_eq!(root_area([f64::NAN, 0.0, 10.0, 10.0]), None);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn converts_x11_and_pipewire_layouts() {
        // Two BGRX pixels: red, then blue; 4 bytes of row padding.
        let data = [0, 0, 255, 0, 255, 0, 0, 0, 9, 9, 9, 9];
        assert_eq!(
            to_rgb(&data, 2, 1, 12, PixelFormat::BGRX).unwrap(),
            vec![255, 0, 0, 0, 0, 255]
        );
        let rgbx = [10, 20, 30, 0];
        assert_eq!(to_rgb(&rgbx, 1, 1, 4, PixelFormat::RGBX).unwrap(), vec![10, 20, 30]);
        let msb = PixelFormat {
            lsb_first: false,
            ..PixelFormat::BGRX
        };
        assert_eq!(to_rgb(&[0, 1, 2, 3], 1, 1, 4, msb).unwrap(), vec![1, 2, 3]);
        let rgb565 = PixelFormat {
            bits_per_pixel: 32,
            red_mask: 0xf800,
            green_mask: 0x07e0,
            blue_mask: 0x1f,
            lsb_first: true,
        };
        assert_eq!(
            to_rgb(&[0xff, 0xff, 0, 0], 1, 1, 4, rgb565).unwrap(),
            vec![255, 255, 255]
        );
        assert!(
            to_rgb(&data, 4, 1, 12, PixelFormat::BGRX).is_err(),
            "row longer than the stride"
        );
        assert!(to_rgb(&data, 3, 2, 12, PixelFormat::BGRX).is_err(), "short image");
        assert!(
            to_rgb(
                &data,
                1,
                1,
                4,
                PixelFormat {
                    bits_per_pixel: 16,
                    ..PixelFormat::BGRX
                }
            )
            .is_err()
        );
        assert_eq!(x11_stride(3, 32, 32), 12);
        assert_eq!(x11_stride(3, 24, 32), 12);
    }

    #[test]
    fn paste_writes_only_inside_the_clip() {
        let mut c = Canvas::black(4, 4);
        let white = vec![255u8; 3 * 3 * 3];
        // A 3x3 window at (1,1), but only its top-left 2x2 is the target's.
        assert_eq!(c.paste(&white, 3, 3, 1, 1, [1, 1, 2, 2]), 4);
        let lit: Vec<usize> = (0..16).filter(|i| c.rgb[i * 3] == 255).collect();
        assert_eq!(lit, vec![5, 6, 9, 10]);
        assert_eq!(c.paste(&white, 3, 3, 10, 10, [0, 0, 4, 4]), 0, "outside the canvas");
        assert_eq!(c.paste(&white[..5], 3, 3, 0, 0, [0, 0, 4, 4]), 0, "short source");
    }

    /// The pixel-by-pixel conversion `to_rgb` replaced: every channel through
    /// `channel`. The byte shuffles must give the same bytes.
    fn to_rgb_per_pixel(data: &[u8], w: usize, h: usize, stride: usize, f: PixelFormat) -> Vec<u8> {
        let bytes = f.bits_per_pixel as usize / 8;
        let mut out = Vec::new();
        for y in 0..h {
            for px in data[y * stride..y * stride + w * bytes].chunks_exact(bytes) {
                let mut v = 0u32;
                for (i, b) in px.iter().enumerate() {
                    let shift = if f.lsb_first { 8 * i } else { 8 * (bytes - 1 - i) };
                    v |= (*b as u32) << shift;
                }
                out.extend_from_slice(&[
                    channel(v, f.red_mask),
                    channel(v, f.green_mask),
                    channel(v, f.blue_mask),
                ]);
            }
        }
        out
    }

    /// The per-pixel box average `fit_width` replaced.
    fn fit_width_per_pixel(c: &Canvas, max_w: u32) -> Canvas {
        if c.width <= max_w || max_w == 0 {
            return c.clone();
        }
        let k = c.width.div_ceil(max_w) as usize;
        let (w, h) = (c.width as usize / k, c.height as usize / k);
        let mut rgb = vec![0u8; w * h * 3];
        for y in 0..h {
            for x in 0..w {
                let mut sum = [0u32; 3];
                for yy in 0..k {
                    let row = (y * k + yy) * c.width as usize;
                    for xx in 0..k {
                        let p = (row + x * k + xx) * 3;
                        for (s, v) in sum.iter_mut().zip(&c.rgb[p..p + 3]) {
                            *s += *v as u32;
                        }
                    }
                }
                let d = (y * w + x) * 3;
                for (out, s) in rgb[d..d + 3].iter_mut().zip(sum) {
                    *out = (s / (k * k) as u32) as u8;
                }
            }
        }
        Canvas {
            width: w as u32,
            height: h as u32,
            rgb,
        }
    }

    struct Rng(u64);

    impl Rng {
        fn next(&mut self) -> u64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            self.0
        }

        fn bytes(&mut self, n: usize) -> Vec<u8> {
            (0..n).map(|_| self.next() as u8).collect()
        }
    }

    #[test]
    fn to_rgb_matches_the_per_pixel_conversion() {
        let lsb = |bits_per_pixel, red_mask, green_mask, blue_mask| PixelFormat {
            bits_per_pixel,
            red_mask,
            green_mask,
            blue_mask,
            lsb_first: true,
        };
        let msb = |f: PixelFormat| PixelFormat { lsb_first: false, ..f };
        let formats = [
            PixelFormat::BGRX,
            PixelFormat::RGBX,
            msb(PixelFormat::BGRX),
            msb(PixelFormat::RGBX),
            lsb(32, 0xff00_0000, 0x00ff_0000, 0x0000_ff00), // RGBX read MSB-first as LSB
            lsb(24, 0xff_0000, 0xff00, 0xff),
            msb(lsb(24, 0xff_0000, 0xff00, 0xff)),
            lsb(24, 0xff00_0000, 0xff00, 0xff),             // a channel past the pixel
            lsb(32, 0xf800, 0x07e0, 0x1f),                  // RGB565 in 32 bits
            lsb(32, 0x3ff0_0000, 0x000f_fc00, 0x0000_03ff), // 10-bit channels
            lsb(32, 0x0ff0_0000, 0x0000_ff00, 0),           // a nibble-aligned and a missing channel
        ];
        let mut r = Rng(0x2545_f491_4f6c_dd1d);
        for f in formats {
            let bytes = f.bits_per_pixel as usize / 8;
            for (w, h, pad) in [(1, 1, 0), (7, 5, 3), (33, 9, 0), (64, 3, 12), (0, 4, 4)] {
                let stride = w * bytes + pad;
                // The last row may end right after its pixels.
                let data = r.bytes((stride * h).saturating_sub(pad));
                assert_eq!(
                    to_rgb(&data, w as u32, h as u32, stride, f).unwrap(),
                    to_rgb_per_pixel(&data, w, h, stride, f),
                    "{f:?} {w}x{h}+{pad}"
                );
            }
        }
    }

    #[test]
    fn fit_width_matches_the_per_pixel_average() {
        let mut r = Rng(0x9e37_79b9_7f4a_7c15);
        // k = 2, 3, 4 (the unrolled rows) and 5, 7 (any k), uneven heights
        // and widths, all-255 sums, and frames already narrow enough.
        let cases = [
            (2560, 1600, MAX_FRAME_WIDTH),
            (97, 31, 49),
            (97, 31, 33),
            (97, 31, 25),
            (97, 31, 20),
            (97, 31, 14),
            (5, 3, 4),
            (3, 1, 1),
            (8, 4, 8),
            (8, 4, 0),
        ];
        for (w, h, max) in cases {
            let c = Canvas {
                width: w,
                height: h,
                rgb: r.bytes(w as usize * h as usize * 3),
            };
            assert_eq!(
                c.clone().fit_width(max),
                fit_width_per_pixel(&c, max),
                "{w}x{h} to {max}"
            );
            let white = Canvas {
                rgb: vec![255; c.rgb.len()],
                ..c
            };
            assert_eq!(
                white.clone().fit_width(max),
                fit_width_per_pixel(&white, max),
                "white {w}x{h}"
            );
        }
    }

    #[test]
    fn downscales_and_encodes_jpeg() {
        let mut c = Canvas::black(8, 4);
        c.rgb.iter_mut().step_by(3).for_each(|r| *r = 200);
        let small = c.fit_width(4);
        assert_eq!((small.width, small.height, small.rgb[0]), (4, 2, 200));
        let jpeg = small.jpeg(JPEG_QUALITY).unwrap();
        assert_eq!(&jpeg[..2], &[0xff, 0xd8]);
        assert_eq!(
            to_canvas([110.0, 120.0, 50.0, 40.0], [100.0, 100.0, 200.0, 100.0], [400, 200]),
            [20, 40, 100, 80]
        );
    }
}
