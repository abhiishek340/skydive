//! Cheap change detection for screen frames, ported from the macOS client's
//! `FrameGate` and `FrameDeliveryGate` (macos/Sources/SkyDiveDesktop/Capture/
//! FrameGate.swift). Pure: no capture, clock or encoder.
//!
//! A frame is sampled as a dense 256 x 160 luma point grid (one point every
//! ~5 px of a 1280 px frame) before it is encoded. It counts as changed when
//! any point moves by more than `threshold` since the last change reported;
//! the changed region goes to the brain as `changed_rect` (frame pixels). A
//! frame that did not change is neither encoded nor sent until the heartbeat
//! is due, and then goes out with `changed_rect: []` (same picture).

use std::time::Duration;

pub const COLS: usize = 256;
pub const ROWS: usize = 160;
/// Luma steps a point must move to count as a change (macOS `FrameGate`).
pub const THRESHOLD: u8 = 6;
/// An unchanged frame still goes out this often (macOS `CaptureOptions.heartbeat`).
pub const HEARTBEAT: Duration = Duration::from_secs(1);

/// How the bytes of one pixel are laid out.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PixelLayout {
    /// 3 bytes: red, green, blue (the Linux client's canvas).
    Rgb24,
    /// 4 bytes: blue, green, red, alpha (the Windows client's frames, and
    /// the macOS client's ScreenCaptureKit buffers).
    Bgra32,
}

impl PixelLayout {
    /// Bytes per pixel.
    pub fn bytes(self) -> usize {
        match self {
            PixelLayout::Rgb24 => 3,
            PixelLayout::Bgra32 => 4,
        }
    }
}

/// Sample the luma grid of an image: one pixel at each cell's centre, so a
/// cell's point is not always its first pixel. `stride` is bytes per row. An
/// empty or short buffer gives an all-black grid.
pub fn grid(bytes: &[u8], width: usize, height: usize, stride: usize, layout: PixelLayout) -> Vec<u8> {
    let mut out = vec![0u8; COLS * ROWS];
    let bpp = layout.bytes();
    if width == 0 || height == 0 || stride < width * bpp || bytes.len() < (height - 1) * stride + width * bpp {
        return out;
    }
    let xs: Vec<usize> = (0..COLS)
        .map(|c| (width - 1).min((c * width + width / 2) / COLS) * bpp)
        .collect();
    for (r, row_out) in out.chunks_exact_mut(COLS).enumerate() {
        let row = &bytes[(height - 1).min((r * height + height / 2) / ROWS) * stride..];
        for (to, &o) in row_out.iter_mut().zip(&xs) {
            let (red, green, blue) = match layout {
                PixelLayout::Rgb24 => (row[o], row[o + 1], row[o + 2]),
                PixelLayout::Bgra32 => (row[o + 2], row[o + 1], row[o]),
            };
            *to = ((blue as u32 * 29 + green as u32 * 150 + red as u32 * 77) >> 8) as u8;
        }
    }
    out
}

/// The change detector: compares each grid with the one of the last change.
#[derive(Debug, Clone)]
pub struct FrameGate {
    /// Points that move by more than this count as a change.
    pub threshold: u8,
    last: Option<Vec<u8>>,
}

impl FrameGate {
    pub fn new() -> Self {
        FrameGate {
            threshold: THRESHOLD,
            last: None,
        }
    }

    /// Feed a grid; None when unchanged, else the changed rect `[x, y, w, h]`
    /// in a `width` x `height` frame (the whole frame for the first grid).
    pub fn feed(&mut self, grid: &[u8], width: u32, height: u32) -> Option<Vec<i64>> {
        let Some(prev) = self.last.as_ref().filter(|p| p.len() == grid.len()) else {
            self.last = Some(grid.to_vec());
            return Some(vec![0, 0, width as i64, height as i64]);
        };
        let (mut min_c, mut min_r, mut max_c, mut max_r) = (usize::MAX, usize::MAX, 0, 0);
        let mut any = false;
        for (i, (&now, &was)) in grid.iter().zip(prev).enumerate() {
            if now.abs_diff(was) > self.threshold {
                let (r, c) = (i / COLS, i % COLS);
                (min_c, max_c, min_r, max_r) = (min_c.min(c), max_c.max(c), min_r.min(r), max_r.max(r));
                any = true;
            }
        }
        if !any {
            return None;
        }
        // Keep the baseline until a change is reported so successive small
        // updates can accumulate instead of disappearing into heartbeats.
        self.last = Some(grid.to_vec());
        let cw = width as f64 / COLS as f64;
        let rh = height as f64 / ROWS as f64;
        let (x, y) = ((min_c as f64 * cw) as i64, (min_r as f64 * rh) as i64);
        Some(vec![
            x,
            y,
            ((max_c + 1) as f64 * cw) as i64 - x,
            ((max_r + 1) as f64 * rh) as i64 - y,
        ])
    }

    pub fn reset(&mut self) {
        self.last = None;
    }
}

impl Default for FrameGate {
    fn default() -> Self {
        Self::new()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
enum Pending {
    #[default]
    None,
    Retry,
    Wait,
}

/// A frame the gate wants sent, with the `changed_rect` it goes out with
/// (`[]`: an unchanged heartbeat). Report how it went with
/// [`DeliveryGate::delivered`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Offer {
    pub rect: Vec<i64>,
    changed: bool,
}

/// A sampled change is only useful once its JPEG reaches the brain (macOS
/// `FrameDeliveryGate`). Keep no failed frame: retry with the next one, then
/// wait for another change or the usual heartbeat if that fails too. A
/// failed delivery is covered by the next frame that goes out, which reports
/// the whole frame as changed.
#[derive(Debug, Clone)]
pub struct DeliveryGate {
    pending: Pending,
    samples: FrameGate,
}

impl DeliveryGate {
    pub fn new() -> Self {
        DeliveryGate {
            pending: Pending::None,
            samples: FrameGate::new(),
        }
    }

    /// Start over, as for a new capture region: the next frame is a change.
    pub fn reset(&mut self) {
        *self = DeliveryGate::new();
    }

    /// A complete frame with this grid: what to send, or None to skip it
    /// (unchanged, no missed change to retry, heartbeat not due).
    pub fn offer(&mut self, grid: &[u8], width: u32, height: u32, heartbeat_due: bool) -> Option<Offer> {
        let change = self.samples.feed(grid, width, height);
        if change.is_none() && self.pending != Pending::Retry && !heartbeat_due {
            return None;
        }
        // A newer change can be somewhere else. Cover the missed one too.
        let rect = match self.pending {
            Pending::None => change.clone().unwrap_or_default(),
            _ => vec![0, 0, width as i64, height as i64],
        };
        Some(Offer {
            rect,
            changed: change.is_some(),
        })
    }

    /// Whether the offered frame went out.
    pub fn delivered(&mut self, offer: &Offer, sent: bool) {
        if sent {
            self.pending = Pending::None;
        } else if !offer.rect.is_empty() {
            self.pending = if offer.changed { Pending::Retry } else { Pending::Wait };
        }
    }
}

impl Default for DeliveryGate {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FULL: [i64; 4] = [0, 0, 1280, 800];
    const CELL: usize = 10 * COLS + 9;

    #[test]
    fn reports_gradual_changes_against_the_last_changed_frame() {
        let mut gate = FrameGate::new();
        let mut grid = vec![80u8; COLS * ROWS];
        assert_eq!(gate.feed(&grid, 1280, 800), Some(FULL.to_vec()));
        grid[CELL] = 84;
        assert_eq!(gate.feed(&grid, 1280, 800), None);
        grid[CELL] = 88;
        assert_eq!(gate.feed(&grid, 1280, 800), Some(vec![45, 50, 5, 5]));
        assert_eq!(gate.feed(&grid, 1280, 800), None);
    }

    fn bgra_grid(pixels: &[u8], w: usize, h: usize) -> Vec<u8> {
        grid(pixels, w, h, w * 4, PixelLayout::Bgra32)
    }

    #[test]
    fn finds_the_changed_region() {
        let (w, h) = (64, 40);
        let mut gate = FrameGate::new();
        let mut pixels = vec![128u8; w * h * 4];
        assert_eq!(gate.feed(&bgra_grid(&pixels, w, h), 1280, 800), Some(FULL.to_vec()));
        assert_eq!(gate.feed(&bgra_grid(&pixels, w, h), 1280, 800), None);
        // Paint the bottom-right quarter white.
        for y in 20..40 {
            for x in 32..64 {
                pixels[(y * w + x) * 4..][..3].fill(255);
            }
        }
        let r = gate.feed(&bgra_grid(&pixels, w, h), 1280, 800).unwrap();
        assert!(r[0] >= 600 && r[1] >= 380, "{r:?}");
        assert_eq!((r[0] + r[2], r[1] + r[3]), (1280, 800));
    }

    #[test]
    fn sees_a_few_typed_characters() {
        // An 872 x 576 crop; three dark 2 px strokes (about one typed word in
        // a field) must register, and only near where they were drawn.
        let (w, h) = (872, 576);
        for layout in [PixelLayout::Bgra32, PixelLayout::Rgb24] {
            let bpp = layout.bytes();
            let mut gate = FrameGate::new();
            let mut pixels = vec![240u8; w * h * bpp];
            let g = |p: &[u8]| grid(p, w, h, w * bpp, layout);
            gate.feed(&g(&pixels), w as u32, h as u32);
            assert_eq!(gate.feed(&g(&pixels), w as u32, h as u32), None);
            for stroke in 0..3 {
                for y in 130..150 {
                    for x in (60 + stroke * 8)..(62 + stroke * 8) {
                        pixels[(y * w + x) * bpp..][..3].fill(20);
                    }
                }
            }
            let r = gate.feed(&g(&pixels), w as u32, h as u32).expect("strokes seen");
            // Overlaps the strokes (some fall between sample points) and stays small.
            assert!(
                r[0] <= 78 && r[0] + r[2] >= 60 && r[1] <= 150 && r[1] + r[3] >= 130 && r[2] < 60 && r[3] < 40,
                "{layout:?} {r:?}"
            );
        }
    }

    #[test]
    fn both_layouts_give_the_same_luma_and_honour_the_stride() {
        let (w, h) = (300, 200);
        let mut rgb = vec![0u8; w * h * 3];
        let stride = w * 4 + 16; // padded rows
        let mut bgra = vec![0u8; stride * h];
        for y in 0..h {
            for x in 0..w {
                let (r, g, b) = ((x * 7) as u8, (y * 3) as u8, ((x + y) * 5) as u8);
                rgb[(y * w + x) * 3..][..3].copy_from_slice(&[r, g, b]);
                bgra[y * stride + x * 4..][..4].copy_from_slice(&[b, g, r, 255]);
            }
        }
        let a = grid(&rgb, w, h, w * 3, PixelLayout::Rgb24);
        assert_eq!(a, grid(&bgra, w, h, stride, PixelLayout::Bgra32));
        // The macOS weights: (29 B + 150 G + 77 R) >> 8, at cell centres.
        let (x, y) = ((w / 2) / COLS, (h / 2) / ROWS);
        let (r, g, b) = ((x * 7) as u32, (y * 3) as u32, ((x + y) * 5) as u32);
        assert_eq!(a[0] as u32, (b * 29 + g * 150 + r * 77) >> 8);
        // A buffer too short for its size samples nothing instead of panicking.
        assert_eq!(grid(&rgb[..10], w, h, w * 3, PixelLayout::Rgb24), vec![0; COLS * ROWS]);
        assert_eq!(grid(&[], 0, 0, 0, PixelLayout::Bgra32), vec![0; COLS * ROWS]);
    }

    /// Generated luma samples and a fake encoder, as the macOS
    /// FrameDeliveryTests (ported from upstream PR #681 by @Theskr142).
    struct Stream {
        gate: DeliveryGate,
        grid: Vec<u8>,
    }

    impl Stream {
        fn new() -> Self {
            Stream {
                gate: DeliveryGate::new(),
                grid: vec![80; COLS * ROWS],
            }
        }

        /// None: no attempt. An empty rectangle is an unchanged heartbeat.
        fn frame_sized(&mut self, w: u32, h: u32, sent: bool, due: bool) -> Option<Vec<i64>> {
            let offer = self.gate.offer(&self.grid, w, h, due)?;
            self.gate.delivered(&offer, sent);
            Some(offer.rect)
        }

        fn frame(&mut self, sent: bool, due: bool) -> Option<Vec<i64>> {
            self.frame_sized(1280, 800, sent, due)
        }
    }

    fn sent(s: &mut Stream) -> Option<Vec<i64>> {
        s.frame(true, false)
    }

    #[test]
    fn retry_the_first_frame_and_an_identical_successor_to_a_missed_change() {
        let mut s = Stream::new();
        assert_eq!(s.frame(false, false), Some(FULL.to_vec()));
        assert_eq!(sent(&mut s), Some(FULL.to_vec()));
        assert_eq!(sent(&mut s), None);
        s.grid[CELL] = 120;
        assert_eq!(s.frame(false, false), Some(vec![45, 50, 5, 5]));
        assert_eq!(sent(&mut s), Some(FULL.to_vec()));
        assert_eq!(sent(&mut s), None);
        assert_eq!(s.frame(true, true), Some(vec![]));
    }

    #[test]
    fn the_next_frame_covers_both_the_missed_and_the_new_change() {
        let mut s = Stream::new();
        sent(&mut s);
        s.grid[CELL] = 120;
        s.frame(false, false);
        s.grid[0] = 100;
        assert_eq!(sent(&mut s), Some(FULL.to_vec()));
        s.grid[0] = 110;
        assert_eq!(sent(&mut s), Some(vec![0, 0, 5, 5]));
    }

    #[test]
    fn one_immediate_retry_per_change_then_wait_for_the_heartbeat() {
        let mut s = Stream::new();
        sent(&mut s);
        s.grid[CELL] = 120;
        s.frame(false, false);
        assert_eq!(s.frame(false, false), Some(FULL.to_vec()));
        for _ in 0..12 {
            assert_eq!(sent(&mut s), None);
        }
        assert_eq!(s.frame(true, true), Some(FULL.to_vec()));
        assert_eq!(sent(&mut s), None);
    }

    #[test]
    fn an_unchanged_heartbeat_failure_does_not_reset_accumulated_drift() {
        let mut s = Stream::new();
        sent(&mut s);
        s.grid[CELL] = 84;
        assert_eq!(s.frame(false, true), Some(vec![]));
        assert_eq!(sent(&mut s), None);
        s.grid[CELL] = 88;
        assert_eq!(sent(&mut s), Some(vec![45, 50, 5, 5]));
    }

    #[test]
    fn resetting_for_a_new_region_starts_with_its_own_dimensions() {
        let mut s = Stream::new();
        s.frame(false, false);
        s.gate.reset();
        assert_eq!(s.frame_sized(640, 400, true, false), Some(vec![0, 0, 640, 400]));
        assert_eq!(s.frame_sized(640, 400, true, false), None);
    }

    #[test]
    fn a_static_screen_goes_out_only_on_heartbeats() {
        let mut s = Stream::new();
        assert_eq!(sent(&mut s), Some(FULL.to_vec()));
        for _ in 0..3 {
            assert_eq!(sent(&mut s), None);
        }
        assert_eq!(s.frame(true, true), Some(vec![]));
    }
}
