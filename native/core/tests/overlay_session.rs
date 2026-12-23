//! B-R5: `point` and the v1 ink lines through a whole client session with a
//! fake overlay, against a scripted brain in memory. Nothing on this machine
//! is drawn, captured or touched.

use std::cell::RefCell;
use std::rc::Rc;
use std::time::Duration;

use serde_json::{Value, json};
use skydive_client_core::backend::{Capture, Frame};
use skydive_client_core::fakes::{self, FakeCapture, FakeHandles, FakeOverlay, FakeScreens};
use skydive_client_core::media;
use skydive_client_core::overlay::{Cmd, Shape};
use skydive_client_core::privacy::{AxNode, CapturePlan, CaptureScope, TargetBinding, WindowInfo};
use skydive_client_core::protocol::*;
use skydive_client_core::safety::{UserEvent, UserEventKind};
use skydive_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use skydive_client_core::{Client, ClientConfig};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (_, _, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({ "seq": seq }))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    /// The metadata of the next frame, skipping its element table.
    fn frame(&mut self) -> Value {
        self.expect("media");
        self.expect("media.frame.meta")
    }
}

/// What the overlay is like in a session.
#[derive(Clone, Copy)]
enum Kind {
    /// No overlay (Wayland, X11 without a compositor, before B-R5).
    None,
    /// Kept out of every capture (Windows with WDA_EXCLUDEFROMCAPTURE).
    Everywhere,
    /// Kept out of Private mode's capture only (X11: the root capture shows it).
    PrivateOnly,
}

struct Run {
    c: Client<MemTransport>,
    brain: Brain,
    h: FakeHandles,
    drawn: Rc<RefCell<Vec<Cmd>>>,
    gone: Rc<RefCell<bool>>,
    create: Value,
}

fn start(mode: Mode, private: bool, kind: Kind, capture: Option<Box<dyn Capture>>) -> Run {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, h) = fakes::backends(private.then_some(APP));
    if let Some(capture) = capture {
        backends.capture = capture;
    }
    let overlay = FakeOverlay {
        full_screen: matches!(kind, Kind::Everywhere),
        private: !matches!(kind, Kind::None),
        ..FakeOverlay::default()
    };
    let (drawn, gone) = (overlay.drawn.clone(), overlay.gone.clone());
    if !matches!(kind, Kind::None) {
        backends.overlay = Some(Box::new(overlay));
    }
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.mode = mode;
    cfg.heartbeat = Duration::ZERO;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    let create = brain.expect("session.create");
    Run {
        c,
        brain,
        h,
        drawn,
        gone,
        create,
    }
}

impl Run {
    fn command(&mut self, cmds: Value) -> Vec<Value> {
        self.brain.say("computer.commands", json!({ "cmds": cmds }));
        self.c.pump(T).unwrap();
        loop {
            let (k, d) = self.brain.next();
            if k == "computer.command.results" {
                return d["results"].as_array().unwrap().clone();
            }
        }
    }

    fn line(&mut self, line: &str, seq: u64) -> Value {
        self.command(json!([{"cmd_id": "c", "line": line, "frame_seq": seq, "mode": "guide"}]))
            .remove(0)
    }

    fn capabilities(&self) -> Vec<String> {
        serde_json::from_value(self.create["capabilities"].clone()).unwrap()
    }

    fn drawn(&self) -> Vec<Cmd> {
        self.drawn.borrow().clone()
    }
}

/// Frame position (pixels, fractional) to global points through a frame's
/// `region` and size.
fn to_global(meta: &Value, px: f64, py: f64) -> (f64, f64) {
    let [rx, ry, rw, rh]: [f64; 4] = serde_json::from_value(meta["region"].clone()).unwrap();
    let (fw, fh) = (meta["width"].as_f64().unwrap(), meta["height"].as_f64().unwrap());
    (rx + px * rw / fw, ry + py * rh / fh)
}

const SHOW_LINES: [&str; 5] = [
    "point 100 50",
    "circle 640 400 20",
    "arrow 10 10 200 100",
    "highlight 100 100 50 20",
    "clear",
];

#[test]
fn draw_and_draw_visible_are_never_declared_with_or_without_an_overlay() {
    // `draw` brings the full drawing set (box, step, card, pen, answer...),
    // which these clients do not implement; `draw.visible` promises the
    // drawings are in the frames, and they are kept out. So neither, ever.
    for kind in [Kind::None, Kind::Everywhere, Kind::PrivateOnly] {
        for private in [false, true] {
            let r = start(Mode::Guide, private, kind, None);
            let caps = r.capabilities();
            assert!(!caps.iter().any(|c| c.starts_with("draw")), "{caps:?}");
        }
    }
}

#[test]
fn without_an_overlay_show_lines_are_acknowledged_as_showing_nothing() {
    let mut r = start(Mode::Guide, false, Kind::None, None);
    assert!(r.c.capture_once().unwrap());
    r.brain.frame();
    for line in SHOW_LINES {
        let res = r.line(line, 1);
        assert_eq!(res["ok"], json!(true), "{line}: {res}");
        // The brain reads `noop` as "no overlay" and tells the planner to use words.
        assert_eq!(res["observed"]["via"], json!("noop"), "{line}");
    }
    assert!(r.h.posted.borrow().is_empty());
}

#[test]
fn with_an_overlay_kept_out_of_the_capture_points_and_ink_are_drawn_where_the_model_saw_them() {
    for mode in [Mode::Guide, Mode::DryRun, Mode::Background] {
        let mut r = start(mode, false, Kind::Everywhere, None);
        assert!(r.c.capture_once().unwrap());
        r.brain.frame();
        let seq = 1;
        let mode_name = mode.as_str();
        let res = r.command(json!([
            {"cmd_id": "p", "line": "point 100 50 \"Save\"", "frame_seq": seq, "mode": mode_name},
            {"cmd_id": "c", "line": "circle 640 400 20", "frame_seq": seq, "mode": mode_name},
            {"cmd_id": "a", "line": "arrow 10 10 200 100", "frame_seq": seq, "mode": mode_name},
            {"cmd_id": "h", "line": "highlight 100 100 50 20", "frame_seq": seq, "mode": mode_name},
            {"cmd_id": "x", "line": "clear", "frame_seq": seq, "mode": mode_name},
        ]));
        for res in &res {
            assert_eq!(res["observed"]["via"], json!("overlay"), "{mode_name}: {res}");
        }
        // The fake display is 1280x800 points at 0,0, sent at that size.
        assert_eq!(
            r.drawn(),
            vec![
                Cmd::Show(vec![Shape::Pointer { x: 100.5, y: 50.5 }]),
                Cmd::Show(vec![Shape::Ring {
                    cx: 640.5,
                    cy: 400.5,
                    r: 20.0
                }]),
                Cmd::Show(vec![Shape::Arrow {
                    x1: 10.5,
                    y1: 10.5,
                    x2: 200.5,
                    y2: 100.5
                }]),
                Cmd::Show(vec![Shape::Rect {
                    x: 100.0,
                    y: 100.0,
                    w: 50.0,
                    h: 20.0
                }]),
                Cmd::Clear,
            ],
            "{mode_name}"
        );
        assert!(r.h.posted.borrow().is_empty(), "{mode_name}: drawing posts no input");
    }
}

#[test]
fn a_show_line_is_checked_against_its_frame_like_a_pointer_line() {
    let mut r = start(Mode::Guide, false, Kind::Everywhere, None);
    assert!(r.c.capture_once().unwrap());
    r.brain.frame();
    assert_eq!(r.line("point 100 50", 9)["error"], json!("no_frame_mapping"));
    assert_eq!(
        r.line("circle 1280 10 5", 1)["error"],
        json!("bad_command: point outside the frame")
    );
    // `clear` needs no frame.
    assert_eq!(r.line("clear", 9)["observed"]["via"], json!("overlay"));
    assert_eq!(r.drawn(), vec![Cmd::Clear]);
}

#[test]
fn an_overlay_the_full_screen_capture_would_show_is_used_only_in_private_mode() {
    // X11: the root window capture shows every window, the overlay too.
    let mut full = start(Mode::Guide, false, Kind::PrivateOnly, None);
    assert!(full.c.capture_once().unwrap());
    full.brain.frame();
    for line in SHOW_LINES {
        assert_eq!(full.line(line, 1)["observed"]["via"], json!("noop"), "{line}");
    }
    assert!(full.drawn().is_empty(), "nothing drawn that a frame could show");

    // Private mode reads only the target's own windows.
    let mut private = start(Mode::Guide, true, Kind::PrivateOnly, None);
    assert!(private.c.capture_once().unwrap());
    let meta = private.brain.frame();
    assert_eq!(private.line("point 8 8", 1)["observed"]["via"], json!("overlay"));
    // The frame shows the crop around the target's window, scaled to its size.
    let (gx, gy) = to_global(&meta, 8.5, 8.5);
    assert_eq!(private.drawn(), vec![Cmd::Show(vec![Shape::Pointer { x: gx, y: gy }])]);
}

#[test]
fn a_point_on_an_element_outlines_it_and_a_moved_target_is_stale() {
    let mut r = start(Mode::Guide, true, Kind::Everywhere, None);
    r.h.tree.borrow_mut().push(AxNode {
        role: "button".into(),
        title: Some("Search".into()),
        enabled: true,
        owner: Some(APP),
        rect: [600, 300, 80, 30],
        ..Default::default()
    });
    assert!(r.c.capture_once().unwrap());
    let meta = r.brain.frame();
    let table = r.brain.expect("ax.elements");
    let el = &table["elements"][0];
    let (x, y, w, h) = (
        el["x"].as_f64().unwrap(),
        el["y"].as_f64().unwrap(),
        el["w"].as_f64().unwrap(),
        el["h"].as_f64().unwrap(),
    );
    let res = r.command(json!([
        {"cmd_id": "p", "line": "point #1 \"here\"", "frame_seq": 1, "mode": "guide", "element": {"table": "t1", "n": 1}},
        {"cmd_id": "q", "line": "point #1", "frame_seq": 1, "mode": "guide", "element": {"table": "t9", "n": 1}},
        {"cmd_id": "r", "line": "point #2", "frame_seq": 1, "mode": "guide", "element": {"table": "t1", "n": 2}},
    ]));
    assert_eq!(res[0]["observed"]["via"], json!("overlay"), "{}", res[0]);
    assert_eq!(res[1]["error"], json!("stale_target"));
    assert_eq!(res[2]["error"], json!("stale_target"));
    // The element's pixels in global points, the outline 4 points out.
    let (x0, y0) = to_global(&meta, x, y);
    let (x1, y1) = to_global(&meta, x + w, y + h);
    let close = |a: f64, b: f64| (a - b).abs() < 1e-9;
    let drawn = r.drawn();
    let [Cmd::Show(shapes)] = drawn.as_slice() else {
        panic!("{drawn:?}")
    };
    let [
        Shape::Rect {
            x: rx,
            y: ry,
            w: rw,
            h: rh,
        },
        Shape::Pointer { x: px, y: py },
    ] = shapes.as_slice()
    else {
        panic!("{shapes:?}")
    };
    assert!(close(*rx, x0 - 4.0) && close(*ry, y0 - 4.0), "{shapes:?}");
    assert!(close(*rw, x1 - x0 + 8.0) && close(*rh, y1 - y0 + 8.0), "{shapes:?}");
    assert!(close(*px, (x0 + x1) / 2.0) && close(*py, (y0 + y1) / 2.0), "{shapes:?}");
    // The target's window moved since that frame: its pixels point elsewhere now.
    r.h.windows.borrow_mut()[0] = WindowInfo {
        owner: APP,
        rect: [300.0, 100.0, 800.0, 500.0],
        on_screen: true,
    };
    assert_eq!(r.line("point 8 8", 1)["error"], json!("stale_target"));
    assert_eq!(r.drawn().len(), 1);
}

#[test]
fn across_all_displays_a_point_lands_on_the_display_the_model_saw_it_on() {
    let screens = FakeScreens::new(vec![
        DisplayInfo {
            id: 1,
            width_pt: 1440.0,
            height_pt: 900.0,
            scale: 2.0,
            origin: [0.0, 0.0],
        },
        DisplayInfo {
            id: 2,
            width_pt: 1920.0,
            height_pt: 1080.0,
            scale: 1.0,
            origin: [1440.0, -180.0],
        },
    ]);
    let (client_end, brain_end) = mem_pair();
    let (mut backends, _h) = fakes::backends(None);
    backends.capture = Box::new(screens);
    let overlay = FakeOverlay {
        full_screen: true,
        private: true,
        ..FakeOverlay::default()
    };
    let drawn = overlay.drawn.clone();
    backends.overlay = Some(Box::new(overlay));
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.all_displays = true;
    cfg.mode = Mode::Guide;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    let meta = brain.frame();
    let d2 = meta["displays"]
        .as_array()
        .unwrap()
        .iter()
        .find(|d| d["id"] == json!(2))
        .unwrap()["rect"]
        .clone();
    let [rx, ry, rw, rh]: [f64; 4] = serde_json::from_value(d2).unwrap();
    // The middle of display 2 in the frame.
    let (px, py) = ((rx + rw / 2.0) as i64, (ry + rh / 2.0) as i64);
    brain.say(
        "computer.commands",
        json!({"cmds": [{"cmd_id": "p", "line": format!("point {px} {py}"), "frame_seq": 1, "mode": "guide"}]}),
    );
    c.pump(T).unwrap();
    let res = brain.expect("computer.command.results");
    assert_eq!(res["results"][0]["observed"]["via"], json!("overlay"), "{res}");
    let Cmd::Show(shapes) = drawn.borrow()[0].clone() else {
        panic!()
    };
    let Shape::Pointer { x, y } = shapes[0] else { panic!() };
    // Display 2 spans 1440..3360 x -180..900 in global points; its middle is 2400, 360.
    assert!((x - 2400.0).abs() < 4.0 && (y - 360.0).abs() < 4.0, "{x},{y}");
}

#[test]
fn esc_twice_takes_everything_drawn_away() {
    let mut r = start(Mode::Guide, false, Kind::Everywhere, None);
    assert!(r.c.capture_once().unwrap());
    r.brain.frame();
    r.line("point 100 50", 1);
    for t in [1.0, 1.2] {
        r.c.on_user_event(UserEvent {
            kind: UserEventKind::KeyDown { escape: true },
            tag: 0,
            t,
        })
        .unwrap();
    }
    assert!(r.c.stopped());
    assert_eq!(r.drawn().last(), Some(&Cmd::Clear));
    // Nothing is drawn after the stop.
    let n = r.drawn().len();
    assert!(r.line("point 100 50", 1)["error"].as_str().unwrap().contains("stopped"));
    assert_eq!(r.drawn().len(), n);
}

#[test]
fn an_overlay_that_went_away_turns_into_noop_for_the_rest_of_the_session() {
    let mut r = start(Mode::Guide, false, Kind::Everywhere, None);
    assert!(r.c.capture_once().unwrap());
    r.brain.frame();
    *r.gone.borrow_mut() = true;
    assert_eq!(r.line("point 100 50", 1)["observed"]["via"], json!("noop"));
    *r.gone.borrow_mut() = false;
    assert_eq!(r.line("point 100 50", 1)["observed"]["via"], json!("noop"));
    assert!(r.drawn().is_empty());
    assert!(r.c.log.iter().any(|l| l.starts_with("overlay:")), "{:?}", r.c.log);
}

/// A screen the overlay is on: a grab shows it (a bright square at its first
/// point) unless the overlay is kept out of that capture, as a real one is
/// with WDA_EXCLUDEFROMCAPTURE or a capture of the target's windows only.
struct ScreenWithOverlay {
    inner: FakeCapture,
    drawn: Rc<RefCell<Vec<Cmd>>>,
    kept_out: bool,
    shows: Rc<RefCell<u32>>,
}

impl Capture for ScreenWithOverlay {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.inner.displays()
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.inner.display_bounds(display)
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.inner.windows()
    }
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let on_screen = self.drawn.borrow().iter().any(|c| matches!(c, Cmd::Show(_)));
        let mut screen = fakes::fixture_pixels();
        if on_screen && !self.kept_out {
            *self.shows.borrow_mut() += 1;
            for y in 40..60 {
                for x in 90..110 {
                    screen[(y * 1280 + x) * 3..][..3].copy_from_slice(&[255, 0, 0]);
                }
            }
        }
        *self.inner.screen.borrow_mut() = Some(screen);
        self.inner.grab(display, plan)
    }
}

#[test]
fn frames_after_a_point_never_show_the_overlay() {
    for (kind, kept_out) in [(Kind::Everywhere, true), (Kind::PrivateOnly, false)] {
        let drawn_for_capture = Rc::new(RefCell::new(Vec::new()));
        let shows = Rc::new(RefCell::new(0));
        let capture = ScreenWithOverlay {
            inner: FakeCapture::new(),
            drawn: drawn_for_capture.clone(),
            kept_out,
            shows: shows.clone(),
        };
        let mut r = start(Mode::Guide, false, kind, Some(Box::new(capture)));
        assert!(r.c.capture_once().unwrap());
        r.brain.frame();
        r.line("point 100 50", 1);
        *drawn_for_capture.borrow_mut() = r.drawn();
        assert!(r.c.capture_once().unwrap());
        // The screen did not change in the frame: the overlay is not in it.
        assert_eq!(r.brain.frame()["changed_rect"], json!([]));
        assert_eq!(*shows.borrow(), 0, "a grab saw the overlay");
    }
}
