//! All displays in one frame on the Windows and Linux clients (P-08), pure:
//! the port of the macOS composer (`DisplayLayout.swift`, and
//! `ScreenCapturer.part` and `compose` in `Capture.swift`, T7.5).
//!
//! - The displays are laid out as they are arranged: the frame shows their
//!   bounding box in global points, every display scaled by one factor, black
//!   where no display is (a gap between displays, the empty corner of an L).
//!   Negative origins (a display left of or above the primary) are just
//!   coordinates in that box.
//! - The factor is the sharpest the least dense display allows (the smallest
//!   `scale`), and smaller when the long edge would pass [`MAX_EDGE`]: the
//!   frame budget. Each display's own picture is box-averaged into its
//!   rectangle, whatever size the backend captured it at.
//! - Rectangles are rounded at their edges, so displays that touch in global
//!   points touch in the frame too: no seam of black, no overlap.
//! - A frame pixel maps back through the display whose rectangle holds it, so
//!   a point next to a seam never lands on the neighbour or off every display.
//!   A pixel in a black gap is refused, never sent to the OS to clamp.
//! - Never-touch windows (crate::never_touch) are painted black over the
//!   composed frame, display by display, so a window across a seam is hidden
//!   on both sides at each display's own scale.
//! - The brain is told in `media.frame.meta` as the spec defines for an
//!   all-displays frame: `displays` (each display's rectangle in the frame,
//!   the pointer's marked), `region` (the bounding box in global points) and
//!   `display` (the pointer's display). Coordinates stay frame pixels.
//!
//! Unlike the macOS composer, which keeps one stream per display and drops a
//! display that went quiet, these clients grab every display afresh for each
//! frame: a display unplugged mid-session is simply not in the next layout
//! (the session reads the displays before every frame), and a line read from
//! a frame whose arrangement changed since is `stale_target`.

use crate::backend::{Capture, Frame, Image, NO_ALL_DISPLAYS, PixelView};
use crate::frame_gate::{self, PixelLayout};
use crate::never_touch;
use crate::plan::{Mapping, ToGlobal};
use crate::protocol::{DisplayInfo, FrameDisplay};

/// The long-edge cap of an all-displays frame (macOS `allDisplaysMaxEdge`).
pub const MAX_EDGE: u32 = 2560;
/// The most displays one frame may carry (the spec's `displays` maxItems).
pub const MAX_DISPLAYS: usize = 16;
/// A pixel in the black between displays.
pub const NO_DISPLAY: &str = "bad_command: point on no display";

/// One display in the frame.
#[derive(Debug, Clone, PartialEq)]
pub struct Placed {
    pub id: u32,
    /// `[x, y, w, h]` in global points.
    pub bounds: [f64; 4],
    /// `[x, y, w, h]` in frame pixels.
    pub rect: [u32; 4],
}

/// Where every display sits in one frame.
#[derive(Debug, Clone, PartialEq)]
pub struct Layout {
    /// The displays' bounding box, `[x, y, w, h]` in global points.
    pub region: [f64; 4],
    pub width: u32,
    pub height: u32,
    /// In the order the displays were listed (the primary first).
    pub displays: Vec<Placed>,
}

fn usable(d: &DisplayInfo) -> bool {
    [d.origin[0], d.origin[1], d.width_pt, d.height_pt, d.scale]
        .iter()
        .all(|v| v.is_finite())
        && d.width_pt > 0.0
        && d.height_pt > 0.0
        && d.scale > 0.0
}

/// The layout of `displays` (global points) at most `max_edge` pixels on the
/// long side. None when there is nothing to lay out: no display, more than
/// [`MAX_DISPLAYS`], a repeated id, or a display without a usable size.
pub fn layout(displays: &[DisplayInfo], max_edge: u32) -> Option<Layout> {
    if displays.is_empty() || displays.len() > MAX_DISPLAYS || max_edge == 0 {
        return None;
    }
    for (i, d) in displays.iter().enumerate() {
        if !usable(d) || displays[..i].iter().any(|e| e.id == d.id) {
            return None;
        }
    }
    let fold =
        |f: fn(f64, f64) -> f64, start: f64, v: &dyn Fn(&DisplayInfo) -> f64| displays.iter().map(v).fold(start, f);
    let x0 = fold(f64::min, f64::INFINITY, &|d| d.origin[0]);
    let y0 = fold(f64::min, f64::INFINITY, &|d| d.origin[1]);
    let x1 = fold(f64::max, f64::NEG_INFINITY, &|d| d.origin[0] + d.width_pt);
    let y1 = fold(f64::max, f64::NEG_INFINITY, &|d| d.origin[1] + d.height_pt);
    let (w, h) = (x1 - x0, y1 - y0);
    if !(w > 0.0 && h > 0.0 && w.is_finite() && h.is_finite()) {
        return None;
    }
    let density = fold(f64::min, f64::INFINITY, &|d| d.scale);
    let s = density.min(max_edge as f64 / w.max(h));
    let fw = ((w * s).round() as u32).clamp(1, max_edge);
    let fh = ((h * s).round() as u32).clamp(1, max_edge);
    // Each edge rounded on its own: displays that meet in points meet in pixels.
    let edge = |v: f64, size: u32| ((v * s).round().max(0.0) as u32).min(size);
    let span = |from: f64, len: f64, size: u32| {
        let a = edge(from, size).min(size - 1);
        let b = edge(from + len, size).max(a + 1);
        (a, b - a)
    };
    let placed = displays
        .iter()
        .map(|d| {
            let (px, pw) = span(d.origin[0] - x0, d.width_pt, fw);
            let (py, ph) = span(d.origin[1] - y0, d.height_pt, fh);
            Placed {
                id: d.id,
                bounds: [d.origin[0], d.origin[1], d.width_pt, d.height_pt],
                rect: [px, py, pw, ph],
            }
        })
        .collect();
    Some(Layout {
        region: [x0, y0, w, h],
        width: fw,
        height: fh,
        displays: placed,
    })
}

fn inside(r: [u32; 4], x: i64, y: i64) -> bool {
    x >= r[0] as i64 && y >= r[1] as i64 && x < (r[0] + r[2]) as i64 && y < (r[1] + r[3]) as i64
}

fn contains(b: [f64; 4], x: f64, y: f64) -> bool {
    x >= b[0] && y >= b[1] && x < b[0] + b[2] && y < b[1] + b[3]
}

fn intersect(a: [f64; 4], b: [f64; 4]) -> Option<[f64; 4]> {
    let x1 = a[0].max(b[0]);
    let y1 = a[1].max(b[1]);
    let x2 = (a[0] + a[2]).min(b[0] + b[2]);
    let y2 = (a[1] + a[3]).min(b[1] + b[3]);
    (x2 > x1 && y2 > y1).then_some([x1, y1, x2 - x1, y2 - y1])
}

impl Layout {
    /// The whole frame as one region scaled into it: what the never-touch
    /// window list is clipped to, and the brain's own view of the frame.
    pub fn mapping(&self) -> Mapping {
        Mapping {
            region: self.region,
            frame: [self.width, self.height],
        }
    }

    /// The display whose rectangle holds frame pixel (px, py); None in a gap.
    pub fn display_at(&self, px: i64, py: i64) -> Option<&Placed> {
        self.displays.iter().find(|d| inside(d.rect, px, py))
    }

    /// The display that shows global point (x, y); None when no display does.
    pub fn display_showing(&self, x: f64, y: f64) -> Option<&Placed> {
        self.displays.iter().find(|d| contains(d.bounds, x, y))
    }

    /// Global point -> frame pixel, through the display that shows it.
    pub fn to_frame(&self, x: f64, y: f64) -> Option<(u32, u32)> {
        let d = self.display_showing(x, y)?;
        let [bx, by, bw, bh] = d.bounds;
        let [rx, ry, rw, rh] = d.rect;
        let px = (((x - bx) * rw as f64 / bw).floor() as u32).min(rw - 1);
        let py = (((y - by) * rh as f64 / bh).floor() as u32).min(rh - 1);
        Some((rx + px, ry + py))
    }

    /// The frame metadata's display list; the pointer's display is marked
    /// when the pointer is known.
    pub fn frame_displays(&self, pointer: Option<u32>) -> Vec<FrameDisplay> {
        self.displays
            .iter()
            .map(|d| FrameDisplay {
                id: d.id,
                rect: d.rect,
                pointer: pointer.map(|p| p == d.id),
            })
            .collect()
    }

    /// Whether `displays` are arranged as this frame shows them: the same
    /// displays with the same bounds. A line read from a frame whose
    /// arrangement changed since (a display unplugged, moved or resized)
    /// would land elsewhere.
    pub fn same_arrangement(&self, displays: &[DisplayInfo]) -> bool {
        displays.len() == self.displays.len()
            && self.displays.iter().all(|p| {
                displays
                    .iter()
                    .any(|d| d.id == p.id && [d.origin[0], d.origin[1], d.width_pt, d.height_pt] == p.bounds)
            })
    }

    /// Never-touch rects (global points) in frame pixels: each clipped to
    /// every display it crosses and mapped at that display's own scale
    /// (`never_touch::frame_rects`: rounded outward, a pixel of margin,
    /// kept inside the display's rectangle).
    pub fn black_rects(&self, black: &[[f64; 4]]) -> Vec<[u32; 4]> {
        let mut out = Vec::new();
        for d in &self.displays {
            let parts: Vec<[f64; 4]> = black.iter().filter_map(|r| intersect(*r, d.bounds)).collect();
            if parts.is_empty() {
                continue;
            }
            let m = Mapping {
                region: d.bounds,
                frame: [d.rect[2], d.rect[3]],
            };
            out.extend(
                never_touch::frame_rects(&parts, &m)
                    .into_iter()
                    .map(|r| [r[0] + d.rect[0], r[1] + d.rect[1], r[2], r[3]]),
            );
        }
        out
    }

    /// A display's changed area in the frame: its whole rectangle.
    pub fn rect_of(&self, id: u32) -> Option<[u32; 4]> {
        self.displays.iter().find(|d| d.id == id).map(|d| d.rect)
    }
}

impl ToGlobal for Layout {
    /// Frame pixel -> global point, through the display whose rectangle
    /// holds the pixel: the result is always on that display.
    fn to_global(&self, px: i64, py: i64) -> Result<(f64, f64), String> {
        if px < 0 || py < 0 || px >= self.width as i64 || py >= self.height as i64 {
            return Err("bad_command: point outside the frame".into());
        }
        let d = self.display_at(px, py).ok_or(NO_DISPLAY)?;
        let [bx, by, bw, bh] = d.bounds;
        let [rx, ry, rw, rh] = d.rect;
        Ok((
            bx + ((px - rx as i64) as f64 + 0.5) * bw / rw as f64,
            by + ((py - ry as i64) as f64 + 0.5) * bh / rh as f64,
        ))
    }
}

/// `(red, green, blue)` of the pixel at byte offset `o`.
fn rgb(data: &[u8], o: usize, layout: PixelLayout) -> [u8; 3] {
    match layout {
        PixelLayout::Rgb24 => [data[o], data[o + 1], data[o + 2]],
        PixelLayout::Bgra32 => [data[o + 2], data[o + 1], data[o]],
    }
}

/// For each of `out` cells, the `[from, to)` range of `src` cells it
/// averages: at least one, every source cell in exactly one range when
/// scaling down.
fn spans(src: u32, out: u32) -> Vec<(usize, usize)> {
    let (src, out) = (src as u64, out as u64);
    (0..out)
        .map(|i| {
            let a = i * src / out;
            let b = ((i + 1) * src / out).max(a + 1).min(src);
            (a as usize, b as usize)
        })
        .collect()
}

/// Paint `src` scaled into `rect` (frame pixels) of `out`: a box average
/// when it shrinks, nearest pixel when it grows. Pixels outside `out` are
/// skipped. Errors when `src` is shorter than its size says.
pub fn paint(out: &mut Image, rect: [u32; 4], src: &PixelView<'_>) -> Result<(), String> {
    let sb = src.layout.bytes();
    let (sw, sh) = (src.width as usize, src.height as usize);
    if sw == 0 || sh == 0 || src.stride < sw * sb || src.data.len() < (sh - 1) * src.stride + sw * sb {
        return Err("capture: short display picture".into());
    }
    let x1 = rect[0].saturating_add(rect[2]).min(out.width);
    let y1 = rect[1].saturating_add(rect[3]).min(out.height);
    if rect[2] == 0 || rect[3] == 0 || rect[0] >= x1 || rect[1] >= y1 {
        return Ok(());
    }
    let cols = spans(src.width, rect[2]);
    let rows = spans(src.height, rect[3]);
    let ob = out.layout.bytes();
    let stride = out.stride();
    for oy in rect[1]..y1 {
        let (ry0, ry1) = rows[(oy - rect[1]) as usize];
        for ox in rect[0]..x1 {
            let (rx0, rx1) = cols[(ox - rect[0]) as usize];
            let mut sum = [0u32; 3];
            for sy in ry0..ry1 {
                let row = sy * src.stride;
                for sx in rx0..rx1 {
                    let p = rgb(src.data, row + sx * sb, src.layout);
                    for c in 0..3 {
                        sum[c] += p[c] as u32;
                    }
                }
            }
            let n = ((ry1 - ry0) * (rx1 - rx0)) as u32;
            let [r, g, b] = sum.map(|v| ((v + n / 2) / n) as u8);
            let o = oy as usize * stride + ox as usize * ob;
            match out.layout {
                PixelLayout::Rgb24 => out.data[o..o + 3].copy_from_slice(&[r, g, b]),
                PixelLayout::Bgra32 => out.data[o..o + 4].copy_from_slice(&[b, g, r, 255]),
            }
        }
    }
    Ok(())
}

/// Paint `black` (global points, the capture plan's never-touch rects) over
/// a composed frame of `layout`.
pub fn black_out(img: &mut Image, layout: &Layout, black: &[[f64; 4]]) {
    if black.is_empty() {
        return;
    }
    let stride = img.stride();
    let rects = layout.black_rects(black);
    never_touch::paint_black(&mut img.data, img.width, img.height, stride, img.layout, &rects);
}

/// One frame of every display in `layout`: each display read from
/// `capture` and painted into its rectangle, black between them, the
/// never-touch rects `black` painted over it, then the change grid sampled.
/// A display that cannot be read fails the whole frame (the session tries
/// again with the displays as they are then): the frame never shows a
/// layout other than the one its metadata describes.
pub fn grab(capture: &mut dyn Capture, layout: &Layout, black: &[[f64; 4]]) -> Result<Frame, String> {
    let format = capture.all_displays().ok_or(NO_ALL_DISPLAYS)?;
    let mut img = Image::black(layout.width, layout.height, format);
    for d in &layout.displays {
        let mut painted: Result<(), String> = Err(format!("capture: display {} sent no picture", d.id));
        capture.read_display(d.id, d.bounds, &mut |view| painted = paint(&mut img, d.rect, &view))?;
        painted?;
    }
    black_out(&mut img, layout, black);
    let (w, h, stride) = (img.width as usize, img.height as usize, img.stride());
    let grid = frame_gate::grid(&img.data, w, h, stride, format);
    Ok(Frame {
        width: img.width,
        height: img.height,
        owner: None,
        grid,
        encoder: capture.encoder(img),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn display(id: u32, x: f64, y: f64, w: f64, h: f64, scale: f64) -> DisplayInfo {
        DisplayInfo {
            id,
            width_pt: w,
            height_pt: h,
            scale,
            origin: [x, y],
        }
    }

    fn rects(l: &Layout) -> Vec<(u32, [u32; 4])> {
        l.displays.iter().map(|d| (d.id, d.rect)).collect()
    }

    /// The spec's checks on `displays` (perception/layout.py
    /// `checked_displays`): 1 to 16, unique ids, positive rects inside the frame.
    fn brain_accepts(l: &Layout) {
        let shown = l.frame_displays(None);
        assert!((1..=MAX_DISPLAYS).contains(&shown.len()));
        for (i, d) in shown.iter().enumerate() {
            assert!(shown[..i].iter().all(|e| e.id != d.id));
            let [x, y, w, h] = d.rect;
            assert!(w > 0 && h > 0, "{d:?}");
            assert!(
                x + w <= l.width && y + h <= l.height,
                "{d:?} in {}x{}",
                l.width,
                l.height
            );
        }
    }

    #[test]
    fn two_displays_side_by_side_meet_at_the_seam() {
        let l = layout(
            &[
                display(1, 0.0, 0.0, 1920.0, 1080.0, 1.0),
                display(2, 1920.0, 0.0, 1920.0, 1080.0, 1.0),
            ],
            MAX_EDGE,
        )
        .unwrap();
        assert_eq!(l.region, [0.0, 0.0, 3840.0, 1080.0]);
        assert_eq!((l.width, l.height), (2560, 720), "scaled to the long-edge budget");
        assert_eq!(rects(&l), vec![(1, [0, 0, 1280, 720]), (2, [1280, 0, 1280, 720])]);
        brain_accepts(&l);
        // Under the budget, one pixel per point.
        let small = layout(
            &[
                display(1, 0.0, 0.0, 800.0, 600.0, 1.0),
                display(2, 800.0, 0.0, 1024.0, 768.0, 1.0),
            ],
            MAX_EDGE,
        )
        .unwrap();
        assert_eq!((small.width, small.height), (1824, 768));
        assert_eq!(rects(&small), vec![(1, [0, 0, 800, 600]), (2, [800, 0, 1024, 768])]);
        assert_eq!(small.display_at(0, 700), None, "below the shorter display is a gap");
    }

    #[test]
    fn three_displays_with_a_negative_origin_and_a_gap() {
        // A display left of the primary (negative x), one above it (negative
        // y), and a gap: the bounding box starts at the most negative corner.
        let l = layout(
            &[
                display(1, 0.0, 0.0, 1600.0, 900.0, 1.0),
                display(2, -1280.0, 100.0, 1280.0, 1024.0, 1.0),
                display(3, 400.0, -800.0, 1000.0, 600.0, 1.0),
            ],
            MAX_EDGE,
        )
        .unwrap();
        assert_eq!(l.region, [-1280.0, -800.0, 2880.0, 1924.0]);
        // 2880 pt on the long side -> 2560 px: 8/9 of a pixel per point.
        let s = 2560.0 / 2880.0;
        assert_eq!((l.width, l.height), (2560, (1924.0f64 * s).round() as u32));
        let r = |x: f64, y: f64, w: f64, h: f64| {
            let a = ((x * s).round() as u32, (y * s).round() as u32);
            let b = (((x + w) * s).round() as u32, ((y + h) * s).round() as u32);
            [a.0, a.1, b.0 - a.0, b.1 - a.1]
        };
        assert_eq!(
            rects(&l),
            vec![
                (1, r(1280.0, 800.0, 1600.0, 900.0)),
                (2, r(0.0, 900.0, 1280.0, 1024.0)),
                (3, r(1680.0, 0.0, 1000.0, 600.0)),
            ]
        );
        brain_accepts(&l);
        // Display 3 sits above display 1 with a 200 pt gap left of it and
        // nothing above display 2: black, on no display.
        assert_eq!(l.display_at(100, 100), None);
        assert_eq!(l.display_at(1300, 600), None, "between display 3 and display 1");
        assert_eq!(l.display_showing(-1.0, 500.0).map(|d| d.id), Some(2));
        assert_eq!(l.display_showing(0.0, 500.0).map(|d| d.id), Some(1));
        assert_eq!(l.display_showing(-100.0, 50.0), None, "above display 2's top edge");
    }

    #[test]
    fn mixed_dpi_uses_the_least_dense_display_and_scales_each_picture() {
        // A 2x laptop display (3024x1964 pixels for 1512x982 points) next to
        // a 1x external one: one pixel per point, so the 2x picture shrinks.
        let ds = [
            display(1, 0.0, 0.0, 1512.0, 982.0, 2.0),
            display(2, 1512.0, -200.0, 1280.0, 1024.0, 1.0),
        ];
        let l = layout(&ds, MAX_EDGE).unwrap();
        assert_eq!(
            (l.width, l.height),
            (2560, 1084),
            "2792 x 1182 pt, the long edge capped"
        );
        let only_2x = layout(&ds[..1], 4000).unwrap();
        assert_eq!(
            (only_2x.width, only_2x.height),
            (3024, 1964),
            "one 2x display keeps its pixels"
        );
        // 1.25x and 1.5x (Windows at 125 % and 150 %): the 1.25x density wins.
        let l = layout(
            &[
                display(1, 0.0, 0.0, 800.0, 600.0, 1.5),
                display(2, 800.0, 0.0, 800.0, 600.0, 1.25),
            ],
            MAX_EDGE,
        )
        .unwrap();
        assert_eq!((l.width, l.height), (2000, 750));
        assert_eq!(rects(&l), vec![(1, [0, 0, 1000, 750]), (2, [1000, 0, 1000, 750])]);
        // Each display's picture, at whatever size it was captured, fills its rect.
        let big = solid(1200, 900, PixelLayout::Bgra32, [200, 10, 10]);
        let small = solid(1000, 750, PixelLayout::Bgra32, [10, 10, 200]);
        let mut img = Image::black(l.width, l.height, PixelLayout::Rgb24);
        paint(&mut img, l.displays[0].rect, &view(&big)).unwrap();
        paint(&mut img, l.displays[1].rect, &view(&small)).unwrap();
        assert_eq!(px(&img, 0, 0), [200, 10, 10]);
        assert_eq!(px(&img, 999, 749), [200, 10, 10]);
        assert_eq!(px(&img, 1000, 0), [10, 10, 200]);
        assert_eq!(px(&img, 1999, 749), [10, 10, 200]);
    }

    #[test]
    fn nothing_to_lay_out_gives_no_layout() {
        let d = |id| display(id, id as f64 * 100.0, 0.0, 100.0, 100.0, 1.0);
        assert_eq!(layout(&[], MAX_EDGE), None);
        assert_eq!(layout(&[d(1), d(1)], MAX_EDGE), None, "a repeated id");
        let many: Vec<_> = (1..=17).map(d).collect();
        assert_eq!(layout(&many, MAX_EDGE), None, "more than the spec allows");
        assert!(layout(&many[..16], MAX_EDGE).is_some());
        assert_eq!(layout(&[d(1), display(2, 0.0, 0.0, 0.0, 10.0, 1.0)], MAX_EDGE), None);
        assert_eq!(layout(&[display(1, f64::NAN, 0.0, 10.0, 10.0, 1.0)], MAX_EDGE), None);
        assert_eq!(layout(&[display(1, 0.0, 0.0, 10.0, 10.0, 0.0)], MAX_EDGE), None);
        assert_eq!(layout(&[d(1)], 0), None);
        // A tiny display far away still gets a pixel inside the frame.
        let l = layout(
            &[
                display(1, 0.0, 0.0, 10000.0, 100.0, 1.0),
                display(2, 10000.0, 0.0, 1.0, 1.0, 1.0),
            ],
            MAX_EDGE,
        )
        .unwrap();
        brain_accepts(&l);
    }

    #[test]
    fn frame_points_round_trip_to_global_points() {
        let ds = [
            display(1, 0.0, 0.0, 1920.0, 1080.0, 1.0),
            display(2, -2560.0, -360.0, 2560.0, 1440.0, 1.0),
            display(3, 1920.0, 300.0, 1280.0, 1024.0, 1.25),
        ];
        let l = layout(&ds, MAX_EDGE).unwrap();
        // Frame -> global -> frame is the same pixel, on every display.
        let mut checked = 0;
        for py in (0..l.height as i64).step_by(7) {
            for px in (0..l.width as i64).step_by(5) {
                match l.to_global(px, py) {
                    Ok((x, y)) => {
                        let d = l.display_at(px, py).unwrap();
                        assert_eq!(
                            l.display_showing(x, y).map(|s| s.id),
                            Some(d.id),
                            "({px},{py}) -> ({x},{y})"
                        );
                        assert_eq!(l.to_frame(x, y), Some((px as u32, py as u32)));
                        checked += 1;
                    }
                    Err(e) => {
                        assert_eq!(e, NO_DISPLAY);
                        assert!(l.display_at(px, py).is_none());
                    }
                }
            }
        }
        assert!(checked > 10_000, "{checked}");
        // Global -> frame -> global lands within one frame pixel (in points).
        for d in &ds {
            let step = d.width_pt / l.displays.iter().find(|p| p.id == d.id).unwrap().rect[2] as f64;
            for (fx, fy) in [(0.0, 0.0), (0.5, 0.5), (0.999, 0.999), (0.25, 0.75)] {
                let (x, y) = (d.origin[0] + fx * d.width_pt, d.origin[1] + fy * d.height_pt);
                let (px, py) = l.to_frame(x, y).unwrap();
                let (bx, by) = l.to_global(px as i64, py as i64).unwrap();
                assert!(
                    (bx - x).abs() <= step && (by - y).abs() <= step,
                    "{d:?} ({x},{y}) -> ({bx},{by})"
                );
            }
        }
        // Outside the frame and in a gap: refused, never sent to the OS.
        assert_eq!(l.to_global(-1, 0).unwrap_err(), "bad_command: point outside the frame");
        assert_eq!(
            l.to_global(l.width as i64, 0).unwrap_err(),
            "bad_command: point outside the frame"
        );
        let gap = (0..l.width as i64)
            .flat_map(|x| (0..l.height as i64).map(move |y| (x, y)))
            .find(|&(x, y)| l.display_at(x, y).is_none())
            .unwrap();
        assert_eq!(l.to_global(gap.0, gap.1).unwrap_err(), NO_DISPLAY);
        assert_eq!(l.to_frame(-3000.0, 2000.0), None);
    }

    #[test]
    fn a_point_by_a_seam_stays_on_its_own_display() {
        // Scaled by 2560/3840: the seam at x = 1920 pt is pixel 1280.
        let l = layout(
            &[
                display(1, 0.0, 0.0, 1920.0, 1080.0, 1.0),
                display(2, 1920.0, 0.0, 1920.0, 1080.0, 1.0),
            ],
            MAX_EDGE,
        )
        .unwrap();
        let (x, _) = l.to_global(1279, 10).unwrap();
        assert!(x < 1920.0, "{x}");
        let (x, _) = l.to_global(1280, 10).unwrap();
        assert!(x >= 1920.0, "{x}");
        // The whole-frame mapping the brain uses agrees to within a pixel.
        let m = l.mapping();
        for px in [0, 640, 1279, 1280, 2559] {
            let a = l.to_global(px, 300).unwrap();
            let b = m.to_global(px, 300).unwrap();
            assert!((a.0 - b.0).abs() <= 1.5 && (a.1 - b.1).abs() <= 1.5, "{a:?} {b:?}");
        }
    }

    fn solid(w: u32, h: u32, layout: PixelLayout, [r, g, b]: [u8; 3]) -> Image {
        let px: Vec<u8> = match layout {
            PixelLayout::Rgb24 => vec![r, g, b],
            PixelLayout::Bgra32 => vec![b, g, r, 255],
        };
        Image {
            width: w,
            height: h,
            layout,
            data: px.repeat(w as usize * h as usize),
        }
    }

    fn view(img: &Image) -> PixelView<'_> {
        PixelView {
            data: &img.data,
            width: img.width,
            height: img.height,
            stride: img.stride(),
            layout: img.layout,
        }
    }

    fn px(img: &Image, x: u32, y: u32) -> [u8; 3] {
        let o = y as usize * img.stride() + x as usize * img.layout.bytes();
        rgb(&img.data, o, img.layout)
    }

    #[test]
    fn paint_box_averages_and_converts_the_layout() {
        // A 4x2 BGRA picture of two colours, halves left and right, into 2x1 RGB.
        let mut src = solid(4, 2, PixelLayout::Bgra32, [0, 0, 0]);
        for y in 0..2 {
            for x in 0..2 {
                let o = (y * 4 + x) * 4;
                src.data[o..o + 4].copy_from_slice(&[0, 0, 200, 255]);
            }
        }
        let mut out = Image::black(4, 3, PixelLayout::Rgb24);
        paint(&mut out, [1, 1, 2, 1], &view(&src)).unwrap();
        assert_eq!(px(&out, 1, 1), [200, 0, 0]);
        assert_eq!(px(&out, 2, 1), [0, 0, 0]);
        assert_eq!(px(&out, 0, 0), [0, 0, 0], "outside the rect stays black");
        // Odd sizes average every source pixel once: a uniform picture stays uniform.
        let grey = solid(7, 5, PixelLayout::Rgb24, [90, 91, 92]);
        let mut out = Image::black(3, 2, PixelLayout::Bgra32);
        paint(&mut out, [0, 0, 3, 2], &view(&grey)).unwrap();
        assert!(out.data.chunks_exact(4).all(|p| p == [92, 91, 90, 255]));
        // Growing: nearest pixel. A rect past the frame is clipped.
        let mut out = Image::black(3, 3, PixelLayout::Rgb24);
        paint(&mut out, [1, 1, 10, 10], &view(&grey)).unwrap();
        assert_eq!(px(&out, 2, 2), [90, 91, 92]);
        assert_eq!(px(&out, 0, 2), [0, 0, 0]);
        // A short buffer is an error, not a panic.
        let short = PixelView {
            data: &grey.data[..10],
            ..view(&grey)
        };
        assert!(paint(&mut out, [0, 0, 3, 3], &short).is_err());
    }

    /// A fake backend with one solid colour per display, in BGRA (Windows).
    struct Screens {
        colours: Vec<(u32, [u8; 3], [u32; 2])>,
        fail: Option<u32>,
    }

    impl Capture for Screens {
        fn displays(&self) -> Vec<DisplayInfo> {
            Vec::new()
        }
        fn display_bounds(&self, _: u32) -> Option<[f64; 4]> {
            None
        }
        fn windows(&self) -> Vec<crate::privacy::WindowInfo> {
            Vec::new()
        }
        fn grab(&mut self, _: u32, _: &crate::privacy::CapturePlan) -> Result<Frame, String> {
            Err("not here".into())
        }
        fn all_displays(&self) -> Option<PixelLayout> {
            Some(PixelLayout::Bgra32)
        }
        fn read_display(
            &mut self,
            display: u32,
            _bounds: [f64; 4],
            paint: &mut dyn FnMut(PixelView<'_>),
        ) -> Result<(), String> {
            if self.fail == Some(display) {
                return Err("capture: display gone".into());
            }
            let (_, c, [w, h]) = *self
                .colours
                .iter()
                .find(|(id, _, _)| *id == display)
                .ok_or("unknown display")?;
            let img = solid(w, h, PixelLayout::Bgra32, c);
            paint(view(&img));
            Ok(())
        }
        fn encoder(&self, image: Image) -> crate::backend::Encoder {
            Box::new(move || Ok(image.data))
        }
    }

    fn composed(frame: Frame, layout: &Layout) -> Image {
        Image {
            width: layout.width,
            height: layout.height,
            layout: PixelLayout::Bgra32,
            data: frame.encode().unwrap(),
        }
    }

    #[test]
    fn grab_composes_every_display_black_between_them() {
        let ds = [
            display(1, 0.0, 0.0, 1000.0, 800.0, 1.0),
            display(2, -600.0, 200.0, 600.0, 400.0, 1.0),
            display(3, 1100.0, 0.0, 500.0, 500.0, 2.0),
        ];
        let l = layout(&ds, MAX_EDGE).unwrap();
        let mut screens = Screens {
            colours: vec![
                (1, [250, 0, 0], [1000, 800]),
                (2, [0, 250, 0], [600, 400]),
                (3, [0, 0, 250], [1000, 1000]),
            ],
            fail: None,
        };
        let frame = grab(&mut screens, &l, &[]).unwrap();
        assert_eq!((frame.width, frame.height), (l.width, l.height));
        assert_eq!(frame.owner, None);
        let grid_of_frame = frame.grid.clone();
        let img = composed(frame, &l);
        let at = |id: u32| {
            let r = l.rect_of(id).unwrap();
            px(&img, r[0] + r[2] / 2, r[1] + r[3] / 2)
        };
        assert_eq!((at(1), at(2), at(3)), ([250, 0, 0], [0, 250, 0], [0, 0, 250]));
        // Left of display 1 above display 2, and the 100 pt gap before display 3.
        assert_eq!(px(&img, 10, 10), [0, 0, 0]);
        let gap_x = l.rect_of(1).unwrap()[0] + l.rect_of(1).unwrap()[2] + 5;
        assert_eq!(px(&img, gap_x, 10), [0, 0, 0]);
        assert_eq!(
            grid_of_frame,
            frame_gate::grid(
                &img.data,
                img.width as usize,
                img.height as usize,
                img.stride(),
                img.layout
            ),
            "the grid is of the composed pixels"
        );
        // A display that cannot be read fails the frame (never a partial layout).
        screens.fail = Some(2);
        assert_eq!(grab(&mut screens, &l, &[]).unwrap_err(), "capture: display gone");
    }

    #[test]
    fn a_backend_without_all_displays_says_so() {
        struct One;
        impl Capture for One {
            fn displays(&self) -> Vec<DisplayInfo> {
                Vec::new()
            }
            fn display_bounds(&self, _: u32) -> Option<[f64; 4]> {
                None
            }
            fn windows(&self) -> Vec<crate::privacy::WindowInfo> {
                Vec::new()
            }
            fn grab(&mut self, _: u32, _: &crate::privacy::CapturePlan) -> Result<Frame, String> {
                Err("not here".into())
            }
        }
        let l = layout(&[display(1, 0.0, 0.0, 10.0, 10.0, 1.0)], MAX_EDGE).unwrap();
        assert_eq!(grab(&mut One, &l, &[]).unwrap_err(), NO_ALL_DISPLAYS);
        assert_eq!(One.read_display(1, [0.0; 4], &mut |_| {}).unwrap_err(), NO_ALL_DISPLAYS);
    }

    #[test]
    fn black_out_across_a_display_seam_hides_both_sides() {
        // Display 2 at 2x is left of display 1; a listed window straddles the
        // seam at x = 0, from x = -300 to x = 500.
        let ds = [
            display(1, 0.0, 0.0, 1200.0, 800.0, 1.0),
            display(2, -1000.0, 0.0, 1000.0, 800.0, 2.0),
        ];
        let l = layout(&ds, MAX_EDGE).unwrap();
        assert_eq!((l.width, l.height), (2200, 800));
        let window = [-300.0, 100.0, 800.0, 400.0];
        let mut screens = Screens {
            colours: vec![(1, [255, 255, 255], [1200, 800]), (2, [255, 255, 255], [2000, 1600])],
            fail: None,
        };
        let img = composed(grab(&mut screens, &l, &[window]).unwrap(), &l);
        // Every pixel of the window, on both sides of the seam, is black.
        for y in 100..500 {
            for x in 700..1500 {
                assert_eq!(px(&img, x, y), [0, 0, 0], "({x},{y})");
            }
        }
        // Outside it (beyond the one-pixel margin) the screens show.
        for (x, y) in [(697, 300), (1502, 300), (1000, 97), (1000, 502), (0, 0), (2199, 799)] {
            assert_eq!(px(&img, x, y), [255, 255, 255], "({x},{y})");
        }
        // Each side was mapped on its own display: the pieces meet at the seam.
        let pieces = l.black_rects(&[window]);
        assert_eq!(pieces.len(), 2, "{pieces:?}");
        assert!(
            pieces.iter().any(|r| r[0] + r[2] == 1000),
            "display 2's piece ends at the seam: {pieces:?}"
        );
        assert!(
            pieces.iter().any(|r| r[0] == 1000),
            "display 1's piece starts at the seam: {pieces:?}"
        );
        // A window wholly in a gap or off every display paints nothing.
        assert!(l.black_rects(&[[5000.0, 0.0, 10.0, 10.0]]).is_empty());
    }

    #[test]
    fn black_out_at_a_scale_hides_a_window_on_a_scaled_down_frame() {
        // Scaled to the budget (2/3): the window's frame pixels cover it.
        let ds = [
            display(1, 0.0, 0.0, 1920.0, 1080.0, 1.0),
            display(2, 1920.0, 0.0, 1920.0, 1080.0, 1.0),
        ];
        let l = layout(&ds, MAX_EDGE).unwrap();
        let window = [1800.0, 33.0, 301.0, 100.0];
        let pieces = l.black_rects(&[window]);
        let s = 2560.0 / 3840.0;
        let covers = |x: f64, y: f64| {
            let (px, py) = ((x * s) as u32, (y * s) as u32);
            pieces
                .iter()
                .any(|r| px >= r[0] && py >= r[1] && px < r[0] + r[2] && py < r[1] + r[3])
        };
        for x in [1800.0, 1919.9, 1920.0, 2100.9] {
            for y in [33.0, 80.0, 132.9] {
                assert!(covers(x, y), "({x},{y}) not covered: {pieces:?}");
            }
        }
    }

    #[test]
    fn an_unplugged_display_leaves_the_layout() {
        let mut ds = vec![
            display(1, 0.0, 0.0, 1920.0, 1080.0, 1.0),
            display(2, 1920.0, 0.0, 1280.0, 1024.0, 1.0),
            display(3, -1280.0, 0.0, 1280.0, 1024.0, 1.0),
        ];
        let before = layout(&ds, MAX_EDGE).unwrap();
        assert!(before.same_arrangement(&ds));
        ds.remove(2);
        assert!(!before.same_arrangement(&ds), "a line read before the unplug is stale");
        let after = layout(&ds, MAX_EDGE).unwrap();
        assert_eq!(after.region, [0.0, 0.0, 3200.0, 1080.0]);
        assert_eq!(after.displays.iter().map(|d| d.id).collect::<Vec<_>>(), vec![1, 2]);
        brain_accepts(&after);
        // A display that moved is a new arrangement too.
        let mut moved = ds.clone();
        moved[1].origin = [1920.0, 56.0];
        assert!(!after.same_arrangement(&moved));
        assert!(after.same_arrangement(&ds));
    }

    #[test]
    fn frame_displays_mark_the_pointer_when_it_is_known() {
        let l = layout(
            &[
                display(7, 0.0, 0.0, 100.0, 100.0, 1.0),
                display(9, 100.0, 0.0, 100.0, 100.0, 1.0),
            ],
            MAX_EDGE,
        )
        .unwrap();
        let shown = l.frame_displays(Some(9));
        assert_eq!(shown[0].pointer, Some(false));
        assert_eq!(shown[1].pointer, Some(true));
        assert!(l.frame_displays(None).iter().all(|d| d.pointer.is_none()));
        let json = serde_json::to_value(l.frame_displays(None)).unwrap();
        assert_eq!(json[1], serde_json::json!({"id": 9, "rect": [100, 0, 100, 100]}));
    }
}
