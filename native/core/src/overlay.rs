//! The overlay of the Windows and Linux clients (B-R5): what `point X Y`,
//! `point #N` and the v1 ink lines (`circle`, `arrow`, `highlight`, `clear`)
//! show on the user's screen, decided here so it is tested on any OS.
//!
//! - [`place`]: a parsed mark (frame pixels) to [`Shape`]s in global points,
//!   through the frame's own mapping (one display, the Private-mode crop, or
//!   every display in one frame), so a drawing lands where the model saw it.
//! - [`Board`]: what is on screen, with the macOS client's timings: a drawing
//!   fades in over 0.15 s, stays [`LIFE_S`] seconds, fades out over 0.8 s;
//!   `clear` takes everything away; at most [`MAX_ON_SCREEN`] at once.
//! - [`paint`]: the shapes on one overlay surface (a window over one display),
//!   in that surface's pixels, with stroke widths scaled for its DPI.
//! - [`Canvas`]: a premultiplied BGRA picture the shapes are drawn into, the
//!   format both a Windows layered window and a 32-bit X11 window take.
//! - [`Driver`] and [`Screen`]: the overlay thread. The OS side only creates
//!   the windows and puts the canvas on them ([`Screen`]).
//!
//! An overlay must never be in a frame sent to the brain: the session uses one
//! only when the OS keeps it out of that session's capture
//! (`backend::Overlay::kept_out_of_capture`). Windows excludes it with
//! `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`; Private mode on both
//! clients reads only the target's own windows. The X11 root window capture
//! (full screen) shows every mapped window, an override-redirect one too, and
//! hiding it for each grab cannot be synchronised with the compositor, so the
//! Linux client does not draw there. These clients never declare `draw` (the
//! full drawing set is not implemented) nor `draw.visible` (the drawings are
//! kept out of the frames, the opposite of what it promises).

use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender, TryRecvError};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use crate::lines::Mark;
use crate::plan::ToGlobal;

/// Seconds a drawing stays before it fades out (macOS `DrawLimits.life` and
/// `BuddyModel.guideInkSeconds`).
pub const LIFE_S: f64 = 6.0;
/// Fade-in and fade-out, seconds (macOS `DrawItem.fadeIn` and `fadeOut`).
pub const FADE_IN_S: f64 = 0.15;
pub const FADE_OUT_S: f64 = 0.8;
/// Drawings on screen at once; the oldest goes first (macOS `maxOnScreen`).
pub const MAX_ON_SCREEN: usize = 24;
/// Line width in points at 100% scaling.
pub const STROKE_PT: f64 = 4.0;
/// The pointer mark: dot and ring radii, points.
pub const POINTER_DOT_PT: f64 = 7.0;
pub const POINTER_RING_PT: f64 = 18.0;
/// How far an element's outline sits outside its frame, points (macOS insets by 4).
pub const ELEMENT_PAD_PT: f64 = 4.0;
/// Arrowhead side length, points.
pub const ARROW_HEAD_PT: f64 = 18.0;
/// SkyDive blue (the brain's inspect ink, #4285ff), and white for contrast.
pub const ACCENT: [u8; 3] = [0x42, 0x85, 0xff];
pub const WHITE: [u8; 3] = [0xff, 0xff, 0xff];
/// How opaque a highlight's fill is (its outline is fully opaque).
pub const HIGHLIGHT_FILL: f64 = 0.18;

/// One drawing, in global points (the coordinates input is posted in).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Shape {
    /// The pointer mark centred on (x, y).
    Pointer { x: f64, y: f64 },
    /// A circle's outline.
    Ring { cx: f64, cy: f64, r: f64 },
    /// From (x1, y1) to the head at (x2, y2).
    Arrow { x1: f64, y1: f64, x2: f64, y2: f64 },
    /// A rectangle's outline over a light fill.
    Rect { x: f64, y: f64, w: f64, h: f64 },
}

impl Shape {
    /// `[x, y, w, h]` around the geometry (strokes not included).
    pub fn bounds(&self) -> [f64; 4] {
        match *self {
            Shape::Pointer { x, y } => [x, y, 0.0, 0.0],
            Shape::Ring { cx, cy, r } => [cx - r, cy - r, 2.0 * r, 2.0 * r],
            Shape::Arrow { x1, y1, x2, y2 } => [x1.min(x2), y1.min(y2), (x2 - x1).abs(), (y2 - y1).abs()],
            Shape::Rect { x, y, w, h } => [x, y, w, h],
        }
    }

    fn map(&self, f: impl Fn(f64, f64) -> (f64, f64), k: f64) -> Shape {
        match *self {
            Shape::Pointer { x, y } => {
                let (x, y) = f(x, y);
                Shape::Pointer { x, y }
            }
            Shape::Ring { cx, cy, r } => {
                let (cx, cy) = f(cx, cy);
                Shape::Ring { cx, cy, r: r * k }
            }
            Shape::Arrow { x1, y1, x2, y2 } => {
                let (x1, y1) = f(x1, y1);
                let (x2, y2) = f(x2, y2);
                Shape::Arrow { x1, y1, x2, y2 }
            }
            Shape::Rect { x, y, w, h } => {
                let (x, y) = f(x, y);
                Shape::Rect {
                    x,
                    y,
                    w: w * k,
                    h: h * k,
                }
            }
        }
    }
}

const OUTSIDE: &str = "bad_command: point outside the frame";

/// Global points per frame pixel around pixel (x, y), from its neighbours
/// (all displays in one frame: the display under the pixel).
fn scale_at(map: &dyn ToGlobal, x: i64, y: i64) -> Result<(f64, f64), String> {
    let (gx, gy) = map.to_global(x, y)?;
    let along = |dx: i64, dy: i64| -> Option<f64> {
        for s in [1, -1] {
            if let Ok((nx, ny)) = map.to_global(x + s * dx, y + s * dy) {
                let d = if dx != 0 {
                    (nx - gx) * s as f64
                } else {
                    (ny - gy) * s as f64
                };
                if d > 0.0 {
                    return Some(d);
                }
            }
        }
        None
    };
    // A one-pixel frame has no neighbour: points and pixels alike, then.
    let sx = along(1, 0);
    let sy = along(0, 1);
    Ok((sx.or(sy).unwrap_or(1.0), sy.or(sx).unwrap_or(1.0)))
}

/// The global point of a pixel *edge* (x, y), 0..=frame size: the far edge of
/// the last pixel is the frame's edge. Anything further is clipped to it.
fn edge(map: &dyn ToGlobal, frame: [u32; 2], x: i64, y: i64) -> Result<(f64, f64), String> {
    let (w, h) = (frame[0] as i64, frame[1] as i64);
    if w == 0 || h == 0 {
        return Err(OUTSIDE.into());
    }
    let (x, y) = (x.clamp(0, w), y.clamp(0, h));
    let (cx, cy) = (x.min(w - 1), y.min(h - 1));
    let (gx, gy) = map.to_global(cx, cy)?;
    let (sx, sy) = scale_at(map, cx, cy)?;
    Ok((gx + ((x - cx) as f64 - 0.5) * sx, gy + ((y - cy) as f64 - 0.5) * sy))
}

/// A rectangle of frame pixels to global points, clipped to the frame; its
/// top-left corner must be in the frame.
fn rect(map: &dyn ToGlobal, frame: [u32; 2], x: i64, y: i64, w: i64, h: i64) -> Result<[f64; 4], String> {
    map.to_global(x, y)?;
    let (x1, y1) = edge(map, frame, x, y)?;
    let (x2, y2) = edge(map, frame, x.saturating_add(w), y.saturating_add(h))?;
    Ok([x1, y1, x2 - x1, y2 - y1])
}

/// What a show line draws, in global points. `map` is the frame the line was
/// read from (`frame` its size in pixels); `element` the frame-pixel
/// rectangle of `#N` for `point #N`. A point outside the frame is refused as
/// a pointer line's is. `clear` draws nothing (the board clears).
pub fn place(
    mark: &Mark,
    map: &dyn ToGlobal,
    frame: [u32; 2],
    element: Option<[i64; 4]>,
) -> Result<Vec<Shape>, String> {
    Ok(match *mark {
        Mark::Point { x, y, .. } => {
            let (x, y) = map.to_global(x, y)?;
            vec![Shape::Pointer { x, y }]
        }
        Mark::PointElement { .. } => {
            let [x, y, w, h] = element.ok_or("stale_target")?;
            if w <= 0 || h <= 0 {
                return Err("stale_target".into());
            }
            let [gx, gy, gw, gh] = rect(map, frame, x, y, w, h)?;
            let p = ELEMENT_PAD_PT;
            vec![
                Shape::Rect {
                    x: gx - p,
                    y: gy - p,
                    w: gw + 2.0 * p,
                    h: gh + 2.0 * p,
                },
                Shape::Pointer {
                    x: gx + gw / 2.0,
                    y: gy + gh / 2.0,
                },
            ]
        }
        Mark::Circle { x, y, r } => {
            let (cx, cy) = map.to_global(x, y)?;
            let (sx, sy) = scale_at(map, x, y)?;
            vec![Shape::Ring {
                cx,
                cy,
                r: r as f64 * (sx + sy) / 2.0,
            }]
        }
        Mark::Arrow { x1, y1, x2, y2 } => {
            let (x1, y1) = map.to_global(x1, y1)?;
            let (x2, y2) = map.to_global(x2, y2)?;
            vec![Shape::Arrow { x1, y1, x2, y2 }]
        }
        Mark::Highlight { x, y, w, h } => {
            let [x, y, w, h] = rect(map, frame, x, y, w, h)?;
            vec![Shape::Rect { x, y, w, h }]
        }
        Mark::Clear => Vec::new(),
    })
}

/// One drawing on the board.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Item {
    pub shape: Shape,
    /// When it appeared, and when it starts fading out (seconds).
    pub start: f64,
    pub until: f64,
}

impl Item {
    /// 0..=1: fades in, holds, fades out over its last FADE_OUT_S.
    pub fn opacity(&self, t: f64) -> f64 {
        let fade_in = ((t - self.start) / FADE_IN_S).clamp(0.0, 1.0);
        let fade_out = ((self.until + FADE_OUT_S - t) / FADE_OUT_S).clamp(0.0, 1.0);
        fade_in * fade_out
    }

    pub fn gone(&self, t: f64) -> bool {
        t >= self.until + FADE_OUT_S
    }
}

/// What the overlay shows.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Board {
    items: Vec<Item>,
}

impl Board {
    pub fn new() -> Board {
        Board::default()
    }

    /// Add drawings at `now`; past MAX_ON_SCREEN the oldest go.
    pub fn add(&mut self, shapes: &[Shape], now: f64) {
        self.items.extend(shapes.iter().map(|&shape| Item {
            shape,
            start: now,
            until: now + LIFE_S,
        }));
        let over = self.items.len().saturating_sub(MAX_ON_SCREEN);
        self.items.drain(..over);
    }

    pub fn clear(&mut self) {
        self.items.clear();
    }

    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }

    /// What shows at `now`, with its opacity; drawings that have faded out
    /// are dropped.
    pub fn frame(&mut self, now: f64) -> Vec<(Shape, f64)> {
        self.items.retain(|i| !i.gone(now));
        self.items.iter().map(|i| (i.shape, i.opacity(now))).collect()
    }
}

/// One overlay window over one display.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Surface {
    /// Where it is, `[x, y, w, h]` in global points.
    pub bounds: [f64; 4],
    /// Its size in pixels.
    pub size: [u32; 2],
    /// The display's scaling (1.0 at 96 DPI on Windows, 1.5 at 144 DPI):
    /// how much thicker strokes and marks are drawn.
    pub scale: f64,
}

/// A shape to draw on one surface: its pixels, its opacity, and the sizes
/// of its strokes and marks in those pixels.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Paint {
    pub shape: Shape,
    pub alpha: f64,
    /// Surface pixels per point at this display's scaling.
    pub unit: f64,
}

impl Paint {
    /// `[x0, y0, x1, y1]` of every pixel this paint can touch.
    pub fn reach(&self) -> [f64; 4] {
        let [x, y, w, h] = self.shape.bounds();
        let m = match self.shape {
            Shape::Pointer { .. } => POINTER_RING_PT + STROKE_PT,
            Shape::Arrow { .. } => ARROW_HEAD_PT + STROKE_PT,
            _ => STROKE_PT,
        } * self.unit
            + 2.0;
        [x - m, y - m, x + w + m, y + h + m]
    }
}

/// The shapes that touch `surface`, in its pixels.
pub fn paint(surface: &Surface, shown: &[(Shape, f64)]) -> Vec<Paint> {
    let [bx, by, bw, bh] = surface.bounds;
    if bw <= 0.0 || bh <= 0.0 {
        return Vec::new();
    }
    let kx = surface.size[0] as f64 / bw;
    let ky = surface.size[1] as f64 / bh;
    let unit = surface.scale.max(0.1) * (kx + ky) / 2.0;
    shown
        .iter()
        .filter(|(_, alpha)| *alpha > 0.0)
        .map(|(shape, alpha)| Paint {
            shape: shape.map(|x, y| ((x - bx) * kx, (y - by) * ky), (kx + ky) / 2.0),
            alpha: *alpha,
            unit,
        })
        .filter(|p| {
            let [x0, y0, x1, y1] = p.reach();
            x1 > 0.0 && y1 > 0.0 && x0 < surface.size[0] as f64 && y0 < surface.size[1] as f64
        })
        .collect()
}

/// `[x, y, w, h]` of pixels.
pub type PixelRect = [u32; 4];

fn union(a: Option<PixelRect>, b: Option<PixelRect>) -> Option<PixelRect> {
    match (a, b) {
        (Some(a), Some(b)) => {
            let x = a[0].min(b[0]);
            let y = a[1].min(b[1]);
            Some([
                x,
                y,
                (a[0] + a[2]).max(b[0] + b[2]) - x,
                (a[1] + a[3]).max(b[1] + b[3]) - y,
            ])
        }
        (a, None) => a,
        (None, b) => b,
    }
}

/// A premultiplied BGRA picture, rows top first, transparent where nothing
/// is drawn.
#[derive(Debug, Clone, PartialEq)]
pub struct Canvas {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>,
    /// What the last `draw` painted, to be cleared by the next one.
    painted: Option<PixelRect>,
}

impl Canvas {
    pub fn new(width: u32, height: u32) -> Canvas {
        Canvas {
            width,
            height,
            data: vec![0; width as usize * height as usize * 4],
            painted: None,
        }
    }

    /// `[b, g, r, a]` at (x, y).
    pub fn pixel(&self, x: u32, y: u32) -> [u8; 4] {
        let o = (y as usize * self.width as usize + x as usize) * 4;
        [self.data[o], self.data[o + 1], self.data[o + 2], self.data[o + 3]]
    }

    fn clip(&self, r: [f64; 4]) -> Option<PixelRect> {
        let x0 = r[0].floor().max(0.0) as u32;
        let y0 = r[1].floor().max(0.0) as u32;
        let x1 = (r[2].ceil().max(0.0) as u32).min(self.width);
        let y1 = (r[3].ceil().max(0.0) as u32).min(self.height);
        (x1 > x0 && y1 > y0).then_some([x0, y0, x1 - x0, y1 - y0])
    }

    fn clear_rect(&mut self, r: PixelRect) {
        let w = self.width as usize;
        for y in r[1]..r[1] + r[3] {
            let o = (y as usize * w + r[0] as usize) * 4;
            self.data[o..o + r[2] as usize * 4].fill(0);
        }
    }

    /// Clear what the last call drew, draw `paints`, and return the part
    /// that changed (None: nothing did, the canvas is and was empty).
    pub fn draw(&mut self, paints: &[Paint]) -> Option<PixelRect> {
        let old = self.painted.take();
        if let Some(r) = old {
            self.clear_rect(r);
        }
        let mut new = None;
        for p in paints {
            if let Some(r) = self.clip(p.reach()) {
                self.paint_one(p, r);
                new = union(new, Some(r));
            }
        }
        self.painted = new;
        union(old, new)
    }

    /// Blend one colour over pixel (x, y) at `cover` (0..=1), premultiplied.
    fn blend(&mut self, x: u32, y: u32, rgb: [u8; 3], cover: f64) {
        if cover <= 0.0 {
            return;
        }
        let a = cover.min(1.0);
        let o = (y as usize * self.width as usize + x as usize) * 4;
        let px = &mut self.data[o..o + 4];
        let keep = 1.0 - a;
        let src = [rgb[2], rgb[1], rgb[0], 255];
        for (d, s) in px.iter_mut().zip(src) {
            *d = (s as f64 * a + *d as f64 * keep).round().clamp(0.0, 255.0) as u8;
        }
    }

    fn paint_one(&mut self, p: &Paint, area: PixelRect) {
        let u = p.unit;
        let half = STROKE_PT * u / 2.0;
        // Coverage of a stroke `half` wide each side of a curve `d` away.
        let stroke = |d: f64, half: f64| (half + 0.5 - d).clamp(0.0, 1.0);
        for y in area[1]..area[1] + area[3] {
            for x in area[0]..area[0] + area[2] {
                let (px, py) = (x as f64 + 0.5, y as f64 + 0.5);
                match p.shape {
                    Shape::Pointer { x: cx, y: cy } => {
                        let d = ((px - cx).powi(2) + (py - cy).powi(2)).sqrt();
                        let ring = POINTER_RING_PT * u;
                        let dot = POINTER_DOT_PT * u;
                        // A white rim makes the ring and dot readable on any background.
                        self.blend(x, y, WHITE, p.alpha * stroke((d - ring).abs(), half + u));
                        self.blend(x, y, ACCENT, p.alpha * stroke((d - ring).abs(), half));
                        self.blend(x, y, WHITE, p.alpha * (dot + u + 0.5 - d).clamp(0.0, 1.0));
                        self.blend(x, y, ACCENT, p.alpha * (dot + 0.5 - d).clamp(0.0, 1.0));
                    }
                    Shape::Ring { cx, cy, r } => {
                        let d = (((px - cx).powi(2) + (py - cy).powi(2)).sqrt() - r).abs();
                        self.blend(x, y, ACCENT, p.alpha * stroke(d, half));
                    }
                    Shape::Arrow { x1, y1, x2, y2 } => {
                        let mut d = segment(px, py, (x1, y1), (x2, y2));
                        for wing in arrow_head((x1, y1), (x2, y2), ARROW_HEAD_PT * u) {
                            d = d.min(segment(px, py, (x2, y2), wing));
                        }
                        self.blend(x, y, ACCENT, p.alpha * stroke(d, half));
                    }
                    Shape::Rect { x: rx, y: ry, w, h } => {
                        let inside = px >= rx && px <= rx + w && py >= ry && py <= ry + h;
                        if inside {
                            self.blend(x, y, ACCENT, p.alpha * HIGHLIGHT_FILL);
                        }
                        let d = rect_edge(px, py, [rx, ry, w, h]);
                        self.blend(x, y, ACCENT, p.alpha * stroke(d, half));
                    }
                }
            }
        }
    }
}

/// Distance from (px, py) to the segment a-b.
fn segment(px: f64, py: f64, a: (f64, f64), b: (f64, f64)) -> f64 {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let len2 = dx * dx + dy * dy;
    let t = if len2 == 0.0 {
        0.0
    } else {
        (((px - a.0) * dx + (py - a.1) * dy) / len2).clamp(0.0, 1.0)
    };
    ((px - a.0 - t * dx).powi(2) + (py - a.1 - t * dy).powi(2)).sqrt()
}

/// The two ends of an arrowhead at `tip`, `len` long (at most half the shaft).
fn arrow_head(tail: (f64, f64), tip: (f64, f64), len: f64) -> [(f64, f64); 2] {
    let (dx, dy) = (tail.0 - tip.0, tail.1 - tip.1);
    let shaft = (dx * dx + dy * dy).sqrt();
    if shaft == 0.0 {
        return [tip, tip];
    }
    let len = len.min(shaft / 2.0);
    let (ux, uy) = (dx / shaft, dy / shaft);
    let (s, c) = 0.5f64.sin_cos();
    [
        (tip.0 + len * (ux * c - uy * s), tip.1 + len * (ux * s + uy * c)),
        (tip.0 + len * (ux * c + uy * s), tip.1 + len * (-ux * s + uy * c)),
    ]
}

/// Distance from (px, py) to the outline of `r`.
fn rect_edge(px: f64, py: f64, r: [f64; 4]) -> f64 {
    let [x, y, w, h] = r;
    let corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)];
    (0..4)
        .map(|i| segment(px, py, corners[i], corners[(i + 1) % 4]))
        .fold(f64::INFINITY, f64::min)
}

/// What the session sends the overlay thread.
#[derive(Debug, Clone, PartialEq)]
pub enum Cmd {
    Show(Vec<Shape>),
    Clear,
}

/// The OS side of the overlay, on the overlay thread: its windows.
pub trait Screen {
    /// One surface per display, read when drawing starts on an empty
    /// overlay (it may create or move its windows to match the displays).
    fn surfaces(&mut self) -> Vec<Surface>;
    /// Put `canvas` on surface `i` and keep it on top; `dirty` (canvas
    /// pixels) is the part that changed. Never takes focus or input.
    fn present(&mut self, i: usize, canvas: &Canvas, dirty: PixelRect) -> Result<(), String>;
    /// Take surface `i` off the screen: nothing is drawn on it.
    fn hide(&mut self, i: usize);
    /// Handle the OS's messages for the windows (Windows). Called at least
    /// every [`IDLE_TICK`].
    fn pump(&mut self) {}
}

/// How often the overlay thread redraws while something fades, and wakes
/// for the OS's messages while nothing is shown.
pub const FRAME_TICK: Duration = Duration::from_millis(33);
pub const IDLE_TICK: Duration = Duration::from_millis(100);

/// The overlay thread's state: the board, each surface's canvas, and what
/// is on screen. OS-neutral; [`run`] drives it with a [`Screen`].
#[derive(Debug, Default)]
pub struct Driver {
    board: Board,
    surfaces: Vec<Surface>,
    canvases: Vec<Canvas>,
    last: Vec<Vec<Paint>>,
    shown: Vec<bool>,
    /// Failures to present, noted for the log (never fatal: the session's
    /// lines were acknowledged when the shapes were handed over).
    pub errors: Vec<String>,
}

impl Driver {
    pub fn new() -> Driver {
        Driver::default()
    }

    pub fn apply(&mut self, screen: &mut dyn Screen, cmd: Cmd, now: f64) {
        match cmd {
            Cmd::Show(shapes) => {
                if self.board.is_empty() {
                    self.resync(screen);
                }
                self.board.add(&shapes, now);
            }
            Cmd::Clear => self.board.clear(),
        }
    }

    fn resync(&mut self, screen: &mut dyn Screen) {
        let surfaces = screen.surfaces();
        if surfaces != self.surfaces {
            self.hide_all(screen);
            self.canvases = surfaces.iter().map(|s| Canvas::new(s.size[0], s.size[1])).collect();
            self.last = vec![Vec::new(); surfaces.len()];
            self.shown = vec![false; surfaces.len()];
            self.surfaces = surfaces;
        }
    }

    /// Redraw what changed at `now`.
    pub fn tick(&mut self, screen: &mut dyn Screen, now: f64) {
        let shown = self.board.frame(now);
        for i in 0..self.surfaces.len() {
            let paints = paint(&self.surfaces[i], &shown);
            if paints == self.last[i] {
                continue;
            }
            let dirty = self.canvases[i].draw(&paints);
            self.last[i] = paints;
            if self.last[i].is_empty() {
                if self.shown[i] {
                    screen.hide(i);
                    self.shown[i] = false;
                }
                continue;
            }
            // Just shown: the whole window, since what it held is unknown.
            let c = &self.canvases[i];
            let dirty = if self.shown[i] {
                dirty.unwrap_or([0, 0, c.width, c.height])
            } else {
                [0, 0, c.width, c.height]
            };
            match screen.present(i, c, dirty) {
                Ok(()) => self.shown[i] = true,
                Err(e) => self.errors.push(e),
            }
        }
    }

    /// Whether anything is on the board (it needs redrawing as it fades).
    pub fn busy(&self) -> bool {
        !self.board.is_empty() || self.shown.iter().any(|s| *s)
    }

    pub fn hide_all(&mut self, screen: &mut dyn Screen) {
        for (i, shown) in self.shown.iter_mut().enumerate() {
            if *shown {
                screen.hide(i);
                *shown = false;
            }
        }
        for (c, last) in self.canvases.iter_mut().zip(&mut self.last) {
            c.draw(&[]);
            last.clear();
        }
    }
}

/// The overlay thread: apply what the session sends and redraw as drawings
/// fade, until the session drops its sender (then everything is hidden).
/// `now`: seconds on any steady clock.
pub fn run(screen: &mut dyn Screen, rx: &Receiver<Cmd>, now: &dyn Fn() -> f64) {
    let mut d = Driver::new();
    loop {
        screen.pump();
        let wait = if d.busy() { FRAME_TICK } else { IDLE_TICK };
        let mut cmds = Vec::new();
        match rx.recv_timeout(wait) {
            Ok(c) => cmds.push(c),
            Err(RecvTimeoutError::Timeout) => {}
            Err(RecvTimeoutError::Disconnected) => break,
        }
        loop {
            match rx.try_recv() {
                Ok(c) => cmds.push(c),
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => {
                    d.hide_all(screen);
                    return;
                }
            }
        }
        let t = now();
        for c in cmds {
            d.apply(screen, c, t);
        }
        d.tick(screen, t);
    }
    d.hide_all(screen);
}

/// An overlay drawn by its own thread (backend::Overlay): the OS windows
/// live there, so they are redrawn as drawings fade and their messages are
/// handled even while the session waits on the brain.
pub struct ThreadOverlay {
    tx: Option<Sender<Cmd>>,
    full_screen_kept_out: bool,
    thread: Option<JoinHandle<()>>,
}

impl ThreadOverlay {
    /// Start the overlay thread. `make` runs on it and creates the OS side,
    /// saying whether a full-screen capture keeps the overlay out (a
    /// Private-mode capture reads only the target's windows, so it always
    /// does). An error from `make`: no overlay.
    pub fn spawn<S, F>(make: F) -> Result<ThreadOverlay, String>
    where
        S: Screen,
        F: FnOnce() -> Result<(S, bool), String> + Send + 'static,
    {
        let (tx, rx) = mpsc::channel();
        let (ready_tx, ready_rx) = mpsc::channel();
        let thread = std::thread::Builder::new()
            .name("skydive-overlay".into())
            .spawn(move || {
                let mut screen = match make() {
                    Ok((screen, kept_out)) => {
                        let _ = ready_tx.send(Ok(kept_out));
                        screen
                    }
                    Err(e) => {
                        let _ = ready_tx.send(Err(e));
                        return;
                    }
                };
                let start = Instant::now();
                run(&mut screen, &rx, &|| start.elapsed().as_secs_f64());
            })
            .map_err(|e| format!("overlay: {e}"))?;
        let full_screen_kept_out = ready_rx
            .recv()
            .map_err(|_| "overlay: the overlay thread ended".to_string())??;
        Ok(ThreadOverlay {
            tx: Some(tx),
            full_screen_kept_out,
            thread: Some(thread),
        })
    }

    fn send(&self, cmd: Cmd) -> Result<(), String> {
        self.tx
            .as_ref()
            .ok_or("overlay: closed")?
            .send(cmd)
            .map_err(|_| "overlay: the overlay thread ended".to_string())
    }
}

impl crate::backend::Overlay for ThreadOverlay {
    fn kept_out_of_capture(&self, private: bool) -> bool {
        private || self.full_screen_kept_out
    }
    fn show(&mut self, shapes: Vec<Shape>) -> Result<(), String> {
        self.send(Cmd::Show(shapes))
    }
    fn clear(&mut self) -> Result<(), String> {
        self.send(Cmd::Clear)
    }
}

impl Drop for ThreadOverlay {
    /// The thread hides every window and ends once its sender is gone.
    fn drop(&mut self) {
        self.tx = None;
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::displays::{self, Layout};
    use crate::plan::Mapping;
    use crate::protocol::DisplayInfo;

    fn one(region: [f64; 4], frame: [u32; 2]) -> Mapping {
        Mapping { region, frame }
    }

    fn close(a: f64, b: f64) -> bool {
        (a - b).abs() < 1e-6
    }

    #[test]
    fn a_point_lands_where_a_click_on_that_pixel_would() {
        // A 2560x1600 display sent as a 1280x800 frame: 2 points per pixel.
        let m = one([0.0, 0.0, 2560.0, 1600.0], [1280, 800]);
        let mark = Mark::Point {
            x: 100,
            y: 50,
            label: String::new(),
        };
        let shapes = place(&mark, &m, m.frame, None).unwrap();
        let (cx, cy) = m.to_global(100, 50).unwrap();
        assert_eq!(shapes, vec![Shape::Pointer { x: cx, y: cy }]);
        assert_eq!((cx, cy), (201.0, 101.0));
    }

    #[test]
    fn sizes_scale_with_the_frame_and_rectangles_cover_whole_pixels() {
        let m = one([100.0, 50.0, 2560.0, 1600.0], [1280, 800]);
        let ring = place(&Mark::Circle { x: 10, y: 10, r: 30 }, &m, m.frame, None).unwrap();
        assert_eq!(
            ring,
            vec![Shape::Ring {
                cx: 121.0,
                cy: 71.0,
                r: 60.0
            }]
        );
        let hl = place(
            &Mark::Highlight {
                x: 10,
                y: 20,
                w: 30,
                h: 40,
            },
            &m,
            m.frame,
            None,
        )
        .unwrap();
        // Pixels 10..40 x 20..60: global 120..180 x 90..170.
        assert_eq!(
            hl,
            vec![Shape::Rect {
                x: 120.0,
                y: 90.0,
                w: 60.0,
                h: 80.0
            }]
        );
        // One running off the frame is clipped to its edge.
        let edge = place(
            &Mark::Highlight {
                x: 1270,
                y: 790,
                w: 50,
                h: 50,
            },
            &m,
            m.frame,
            None,
        )
        .unwrap();
        assert_eq!(
            edge,
            vec![Shape::Rect {
                x: 100.0 + 2540.0,
                y: 50.0 + 1580.0,
                w: 20.0,
                h: 20.0
            }]
        );
    }

    #[test]
    fn points_outside_the_frame_are_refused_like_pointer_lines() {
        let m = one([0.0, 0.0, 1280.0, 800.0], [1280, 800]);
        for mark in [
            Mark::Point {
                x: 1280,
                y: 0,
                label: String::new(),
            },
            Mark::Circle { x: 5, y: 800, r: 3 },
            Mark::Arrow {
                x1: 0,
                y1: 0,
                x2: 2000,
                y2: 10,
            },
            Mark::Highlight {
                x: 1300,
                y: 0,
                w: 5,
                h: 5,
            },
        ] {
            assert_eq!(place(&mark, &m, m.frame, None), Err(OUTSIDE.into()), "{mark:?}");
        }
    }

    fn display(id: u32, origin: [f64; 2], size: [f64; 2], scale: f64) -> DisplayInfo {
        DisplayInfo {
            id,
            width_pt: size[0],
            height_pt: size[1],
            scale,
            origin,
        }
    }

    /// Every display in one frame: a 1920x1080 display and a 2560x1440 one
    /// to its right, a bit higher.
    fn two_displays() -> Layout {
        displays::layout(
            &[
                display(1, [0.0, 0.0], [1920.0, 1080.0], 1.0),
                display(2, [1920.0, -200.0], [2560.0, 1440.0], 1.0),
            ],
            displays::MAX_EDGE,
        )
        .unwrap()
    }

    #[test]
    fn across_displays_each_mark_goes_through_the_display_under_it() {
        let l = two_displays();
        let size = [l.width, l.height];
        for d in &l.displays {
            let [rx, ry, rw, rh] = d.rect;
            let (px, py) = ((rx + rw / 2) as i64, (ry + rh / 2) as i64);
            let shapes = place(
                &Mark::Point {
                    x: px,
                    y: py,
                    label: String::new(),
                },
                &l,
                size,
                None,
            )
            .unwrap();
            let Shape::Pointer { x, y } = shapes[0] else { panic!() };
            let [bx, by, bw, bh] = d.bounds;
            assert!(
                x > bx && x < bx + bw && y > by && y < by + bh,
                "display {}: {x},{y}",
                d.id
            );
            // And the same place a click on that pixel would go.
            assert_eq!((x, y), l.to_global(px, py).unwrap());
            // A circle's radius uses that display's scale.
            let ring = place(&Mark::Circle { x: px, y: py, r: 10 }, &l, size, None).unwrap();
            let Shape::Ring { r, .. } = ring[0] else { panic!() };
            let want = 10.0 * bw / rw as f64;
            assert!((r - want).abs() < want * 0.01, "display {}: r {r}, want {want}", d.id);
        }
        // An arrow from one display to the other.
        let (a, b) = (&l.displays[0].rect, &l.displays[1].rect);
        let arrow = Mark::Arrow {
            x1: (a[0] + 5) as i64,
            y1: (a[1] + 5) as i64,
            x2: (b[0] + 5) as i64,
            y2: (b[1] + 5) as i64,
        };
        let Shape::Arrow { x1, x2, .. } = place(&arrow, &l, size, None).unwrap()[0] else {
            panic!()
        };
        assert!(x1 < 1920.0 && x2 > 1920.0);
    }

    #[test]
    fn a_point_on_an_element_outlines_it_and_points_at_its_centre() {
        let m = one([0.0, 0.0, 1280.0, 800.0], [1280, 800]);
        let mark = Mark::PointElement {
            n: 3,
            label: String::new(),
        };
        let shapes = place(&mark, &m, m.frame, Some([100, 200, 80, 20])).unwrap();
        assert_eq!(
            shapes,
            vec![
                Shape::Rect {
                    x: 96.0,
                    y: 196.0,
                    w: 88.0,
                    h: 28.0
                },
                Shape::Pointer { x: 140.0, y: 210.0 },
            ]
        );
        assert_eq!(place(&mark, &m, m.frame, None), Err("stale_target".into()));
    }

    #[test]
    fn drawings_fade_in_hold_fade_out_and_go() {
        let mut b = Board::new();
        let s = Shape::Pointer { x: 1.0, y: 1.0 };
        b.add(&[s], 10.0);
        assert_eq!(b.frame(10.0), vec![(s, 0.0)]);
        assert!(close(b.frame(10.075)[0].1, 0.5));
        assert_eq!(b.frame(10.5), vec![(s, 1.0)]);
        assert_eq!(b.frame(10.0 + LIFE_S), vec![(s, 1.0)]);
        assert!(close(b.frame(10.0 + LIFE_S + 0.4)[0].1, 0.5));
        assert_eq!(b.frame(10.0 + LIFE_S + FADE_OUT_S), vec![]);
        assert!(b.is_empty());
    }

    #[test]
    fn clear_takes_everything_and_the_oldest_go_past_the_limit() {
        let mut b = Board::new();
        for i in 0..MAX_ON_SCREEN + 3 {
            b.add(&[Shape::Pointer { x: i as f64, y: 0.0 }], i as f64 * 0.01);
        }
        let shown = b.frame(1.0);
        assert_eq!(shown.len(), MAX_ON_SCREEN);
        assert_eq!(shown[0].0, Shape::Pointer { x: 3.0, y: 0.0 });
        b.clear();
        assert!(b.frame(1.0).is_empty());
    }

    #[test]
    fn each_surface_gets_its_shapes_in_its_own_pixels_with_strokes_for_its_dpi() {
        // Windows: global points are physical pixels. A 100% display and a
        // 150% one to its right.
        let left = Surface {
            bounds: [0.0, 0.0, 1920.0, 1080.0],
            size: [1920, 1080],
            scale: 1.0,
        };
        let right = Surface {
            bounds: [1920.0, 0.0, 2880.0, 1620.0],
            size: [2880, 1620],
            scale: 1.5,
        };
        let shown = [
            (Shape::Pointer { x: 100.0, y: 100.0 }, 1.0),
            (
                Shape::Ring {
                    cx: 2000.0,
                    cy: 500.0,
                    r: 40.0,
                },
                0.5,
            ),
        ];
        assert_eq!(
            paint(&left, &shown),
            vec![Paint {
                shape: Shape::Pointer { x: 100.0, y: 100.0 },
                alpha: 1.0,
                unit: 1.0
            }]
        );
        assert_eq!(
            paint(&right, &shown),
            vec![Paint {
                shape: Shape::Ring {
                    cx: 80.0,
                    cy: 500.0,
                    r: 40.0
                },
                alpha: 0.5,
                unit: 1.5
            }]
        );
        // A surface whose pixels are not points (a 2x backing store).
        let retina = Surface {
            bounds: [0.0, 0.0, 1440.0, 900.0],
            size: [2880, 1800],
            scale: 1.0,
        };
        let p = paint(
            &retina,
            &[(
                Shape::Rect {
                    x: 10.0,
                    y: 10.0,
                    w: 20.0,
                    h: 5.0,
                },
                1.0,
            )],
        );
        assert_eq!(
            p[0].shape,
            Shape::Rect {
                x: 20.0,
                y: 20.0,
                w: 40.0,
                h: 10.0
            }
        );
        assert_eq!(p[0].unit, 2.0);
        // Faded out: nothing to paint.
        assert!(paint(&left, &[(Shape::Pointer { x: 5.0, y: 5.0 }, 0.0)]).is_empty());
    }

    #[test]
    fn the_canvas_draws_premultiplied_and_clears_what_it_drew() {
        let mut c = Canvas::new(200, 100);
        let ring = Paint {
            shape: Shape::Ring {
                cx: 50.0,
                cy: 50.0,
                r: 30.0,
            },
            alpha: 1.0,
            unit: 1.0,
        };
        let dirty = c.draw(&[ring]).unwrap();
        // On the ring: opaque SkyDive blue (BGRA).
        assert_eq!(c.pixel(80, 50), [ACCENT[2], ACCENT[1], ACCENT[0], 255]);
        // Its centre and far away: transparent.
        assert_eq!(c.pixel(50, 50), [0, 0, 0, 0]);
        assert_eq!(c.pixel(150, 50), [0, 0, 0, 0]);
        assert!(dirty[0] <= 18 && dirty[0] + dirty[2] >= 82);
        // Half faded: premultiplied, every channel at most alpha.
        let faded = Paint { alpha: 0.5, ..ring };
        c.draw(&[faded]);
        let [b, g, r, a] = c.pixel(80, 50);
        assert!((126..=129).contains(&a), "alpha {a}");
        assert!(b <= a && g <= a && r <= a);
        // Moved: the old place is cleared, the change covers both.
        let moved = Paint {
            shape: Shape::Ring {
                cx: 150.0,
                cy: 50.0,
                r: 30.0,
            },
            ..ring
        };
        let dirty = c.draw(&[moved]).unwrap();
        assert_eq!(c.pixel(80, 50), [0, 0, 0, 0]);
        assert_eq!(c.pixel(180, 50)[3], 255);
        assert!(dirty[0] <= 18 && dirty[0] + dirty[2] >= 182, "{dirty:?}");
        // Nothing: all clear again.
        assert!(c.draw(&[]).is_some());
        assert!(c.data.iter().all(|b| *b == 0));
        assert_eq!(c.draw(&[]), None);
    }

    #[test]
    fn every_shape_draws_where_it_is() {
        let mut c = Canvas::new(300, 300);
        c.draw(&[
            Paint {
                shape: Shape::Pointer { x: 50.0, y: 50.0 },
                alpha: 1.0,
                unit: 1.0,
            },
            Paint {
                shape: Shape::Arrow {
                    x1: 100.0,
                    y1: 250.0,
                    x2: 250.0,
                    y2: 250.0,
                },
                alpha: 1.0,
                unit: 1.0,
            },
            Paint {
                shape: Shape::Rect {
                    x: 150.0,
                    y: 50.0,
                    w: 100.0,
                    h: 100.0,
                },
                alpha: 1.0,
                unit: 1.0,
            },
        ]);
        assert_eq!(c.pixel(50, 50)[3], 255, "pointer dot");
        assert_eq!(c.pixel(50 + 18, 50)[3], 255, "pointer ring");
        assert_eq!(c.pixel(175, 250)[3], 255, "arrow shaft");
        assert_eq!(c.pixel(240, 244)[3], 255, "arrowhead");
        assert_eq!(c.pixel(150, 100)[3], 255, "outline");
        let fill = c.pixel(200, 100)[3];
        assert!((40..=50).contains(&fill), "light fill {fill}");
        assert_eq!(c.pixel(120, 200), [0, 0, 0, 0]);
    }

    /// Records what the overlay thread puts on screen.
    #[derive(Default)]
    struct FakeScreen {
        surfaces: Vec<Surface>,
        presented: Vec<(usize, PixelRect)>,
        hidden: Vec<usize>,
        on: Vec<Option<Canvas>>,
    }

    impl Screen for FakeScreen {
        fn surfaces(&mut self) -> Vec<Surface> {
            self.on = vec![None; self.surfaces.len()];
            self.surfaces.clone()
        }
        fn present(&mut self, i: usize, canvas: &Canvas, dirty: PixelRect) -> Result<(), String> {
            self.presented.push((i, dirty));
            self.on[i] = Some(canvas.clone());
            Ok(())
        }
        fn hide(&mut self, i: usize) {
            self.hidden.push(i);
            self.on[i] = None;
        }
    }

    fn screen() -> FakeScreen {
        FakeScreen {
            surfaces: vec![
                Surface {
                    bounds: [0.0, 0.0, 400.0, 300.0],
                    size: [400, 300],
                    scale: 1.0,
                },
                Surface {
                    bounds: [400.0, 0.0, 400.0, 300.0],
                    size: [400, 300],
                    scale: 2.0,
                },
            ],
            ..FakeScreen::default()
        }
    }

    #[test]
    fn the_driver_shows_only_the_surfaces_drawn_on_and_hides_them_when_done() {
        let mut s = screen();
        let mut d = Driver::new();
        d.apply(&mut s, Cmd::Show(vec![Shape::Pointer { x: 500.0, y: 100.0 }]), 0.0);
        d.tick(&mut s, 0.0); // alpha 0: nothing yet
        assert!(s.presented.is_empty());
        d.tick(&mut s, 0.5);
        assert_eq!(
            s.presented,
            vec![(1, [0, 0, 400, 300])],
            "only the display it is on, whole at first"
        );
        let canvas = s.on[1].as_ref().unwrap();
        assert_eq!(canvas.pixel(100, 100)[3], 255, "at 500 - 400");
        // Holding: nothing changes, nothing is presented again.
        d.tick(&mut s, 3.0);
        assert_eq!(s.presented.len(), 1);
        // Fading: presented again, only the part that changed.
        d.tick(&mut s, LIFE_S + 0.4);
        assert_eq!(s.presented.len(), 2);
        let (_, dirty) = s.presented[1];
        assert!(dirty[2] < 400 && dirty[3] < 300, "{dirty:?}");
        // Gone: hidden.
        d.tick(&mut s, LIFE_S + FADE_OUT_S);
        assert_eq!(s.hidden, vec![1]);
        assert!(!d.busy());
    }

    #[test]
    fn clear_hides_everything_at_once() {
        let mut s = screen();
        let mut d = Driver::new();
        d.apply(
            &mut s,
            Cmd::Show(vec![
                Shape::Pointer { x: 100.0, y: 100.0 },
                Shape::Pointer { x: 600.0, y: 100.0 },
            ]),
            0.0,
        );
        d.tick(&mut s, 1.0);
        assert_eq!(s.presented.len(), 2);
        d.apply(&mut s, Cmd::Clear, 1.1);
        d.tick(&mut s, 1.1);
        assert_eq!(s.hidden, vec![0, 1]);
        assert!(s.on.iter().all(Option::is_none));
    }

    #[test]
    fn a_thread_overlay_says_what_its_capture_keeps_out_and_cleans_up() {
        use crate::backend::Overlay as _;
        let on = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let seen = on.clone();
        struct Shared(std::sync::Arc<std::sync::Mutex<Vec<String>>>);
        impl Screen for Shared {
            fn surfaces(&mut self) -> Vec<Surface> {
                vec![Surface {
                    bounds: [0.0, 0.0, 100.0, 100.0],
                    size: [100, 100],
                    scale: 1.0,
                }]
            }
            fn present(&mut self, i: usize, _c: &Canvas, _d: PixelRect) -> Result<(), String> {
                self.0.lock().unwrap().push(format!("present {i}"));
                Ok(())
            }
            fn hide(&mut self, i: usize) {
                self.0.lock().unwrap().push(format!("hide {i}"));
            }
        }
        let mut o = ThreadOverlay::spawn(move || Ok((Shared(seen), false))).unwrap();
        assert!(o.kept_out_of_capture(true), "Private mode reads only the target");
        assert!(!o.kept_out_of_capture(false));
        o.show(vec![Shape::Pointer { x: 50.0, y: 50.0 }]).unwrap();
        std::thread::sleep(Duration::from_millis(300));
        drop(o);
        let log = on.lock().unwrap().clone();
        assert_eq!(log.first().map(String::as_str), Some("present 0"));
        assert_eq!(log.last().map(String::as_str), Some("hide 0"));
        // A screen that cannot start: no overlay.
        let failed = ThreadOverlay::spawn(|| Err::<(Shared, bool), _>("no compositor".to_string()));
        assert_eq!(failed.err(), Some("no compositor".to_string()));
    }

    #[test]
    fn the_thread_hides_everything_when_the_session_goes() {
        let (tx, rx) = std::sync::mpsc::channel();
        let start = std::time::Instant::now();
        let handle = std::thread::spawn(move || {
            let mut s = screen();
            run(&mut s, &rx, &|| start.elapsed().as_secs_f64() + 1.0);
            (s.presented.len(), s.hidden.clone(), s.on.iter().all(Option::is_none))
        });
        tx.send(Cmd::Show(vec![Shape::Pointer { x: 100.0, y: 100.0 }])).unwrap();
        std::thread::sleep(Duration::from_millis(300));
        drop(tx);
        let (presented, hidden, all_off) = handle.join().unwrap();
        assert!(presented >= 1);
        assert_eq!(hidden, vec![0]);
        assert!(all_off);
    }
}
