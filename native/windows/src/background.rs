//! Background mode for raw lines (click X Y, type, press): window messages
//! posted to the bound target only, pure. The user's pointer never moves and
//! nothing goes to the foreground app: each message is posted to a window
//! the real backend has checked belongs to the target instance (the window
//! under the point for mouse messages, the target's focused window for keys).
//!
//! Element lines (press #N, type #N, focus #N) do not come here: they go
//! through UI Automation patterns ([`crate::uia`]), which is the preferred
//! path. Posted messages do not change the keyboard state, so shortcuts with
//! modifiers (ctrl+s) are refused here: they need drive mode.

use skydive_client_core::lines::Button;
use skydive_client_core::plan::PlannedEvent;

use crate::keys::{self, Vk};

pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_KEYUP: u32 = 0x0101;
pub const WM_CHAR: u32 = 0x0102;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONDOWN: u32 = 0x0204;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MBUTTONDOWN: u32 = 0x0207;
pub const WM_MBUTTONUP: u32 = 0x0208;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_MOUSEHWHEEL: u32 = 0x020E;
pub const MK_LBUTTON: usize = 0x0001;
pub const MK_RBUTTON: usize = 0x0002;
pub const MK_MBUTTON: usize = 0x0010;

/// One message to post. Mouse messages carry the global point; the backend
/// finds the window under it, checks its owner and converts to client
/// coordinates (wheel messages keep screen coordinates, as Windows does).
#[derive(Debug, Clone, PartialEq)]
pub enum Msg {
    Mouse { msg: u32, x: f64, y: f64, wparam: usize },
    Wheel { msg: u32, x: f64, y: f64, delta: i16 },
    Key { msg: u32, vk: u16 },
    Char { unit: u16 },
    Sleep { ms: u64 },
}

fn button_msgs(b: Button) -> (u32, u32, usize) {
    match b {
        Button::Left => (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
        Button::Right => (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
        Button::Middle => (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
    }
}

const MODIFIER_NAMES: [&str; 12] = [
    "cmd",
    "win",
    "rightcmd",
    "shift",
    "rightshift",
    "control",
    "ctrl",
    "rightcontrol",
    "option",
    "alt",
    "rightoption",
    "fn",
];

/// The messages for planned events. Mouse events need a point first (every
/// planned click starts with a move); modifier keys are refused.
pub fn messages(events: &[PlannedEvent]) -> Result<Vec<Msg>, String> {
    let mut out = Vec::new();
    let mut at: Option<(f64, f64)> = None;
    let mut buttons = 0usize;
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => at = Some((*x, *y)),
            PlannedEvent::MouseDown { button } | PlannedEvent::MouseUp { button } => {
                let (x, y) = at.ok_or("bad_command: no point for the click")?;
                let (down, up, mk) = button_msgs(*button);
                let msg = if matches!(e, PlannedEvent::MouseDown { .. }) {
                    buttons |= mk;
                    down
                } else {
                    buttons &= !mk;
                    up
                };
                out.push(Msg::Mouse {
                    msg,
                    x,
                    y,
                    wparam: buttons,
                });
            }
            PlannedEvent::Scroll { dx, dy } => {
                let (x, y) = at.ok_or("bad_command: no point for the scroll")?;
                // Same signs as drive mode's SendInput records (keys::records).
                for (flags, delta) in keys::wheel_deltas(*dx, *dy)? {
                    let msg = if flags == keys::MOUSEEVENTF_WHEEL {
                        WM_MOUSEWHEEL
                    } else {
                        WM_MOUSEHWHEEL
                    };
                    let delta = i16::try_from(delta).map_err(|_| "scroll distance exceeds the Windows wheel range")?;
                    out.push(Msg::Wheel { msg, x, y, delta });
                }
            }
            PlannedEvent::KeyDown { key } | PlannedEvent::KeyUp { key } => {
                if MODIFIER_NAMES.contains(&key.to_ascii_lowercase().as_str()) {
                    return Err("bad_command: shortcuts with modifiers need drive mode on Windows".into());
                }
                let vk = match keys::virtual_key(key)? {
                    Vk::Code(vk) => vk,
                    Vk::NeedsLayout(c) => {
                        // A punctuation key in background: its character, typed.
                        if matches!(e, PlannedEvent::KeyDown { .. }) {
                            out.extend(
                                keys::utf16_units(&c.to_string())
                                    .into_iter()
                                    .map(|unit| Msg::Char { unit }),
                            );
                        }
                        continue;
                    }
                };
                let msg = if matches!(e, PlannedEvent::KeyDown { .. }) {
                    WM_KEYDOWN
                } else {
                    WM_KEYUP
                };
                out.push(Msg::Key { msg, vk });
            }
            PlannedEvent::Unicode { text } => {
                out.extend(keys::utf16_units(text).into_iter().map(|unit| Msg::Char { unit }));
            }
            PlannedEvent::Sleep { ms } => out.push(Msg::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// lParam of a WM_KEYDOWN or WM_KEYUP: repeat count 1, the scan code, and
/// for key up the previous-state and transition bits.
pub fn key_lparam(msg: u32, scan: u32, extended: bool) -> isize {
    let mut l = 1u32 | ((scan & 0xFF) << 16);
    if extended {
        l |= 1 << 24;
    }
    if msg == WM_KEYUP {
        l |= (1 << 30) | (1 << 31);
    }
    l as i32 as isize
}

/// The button-up message and MK_ flag for a button-down message.
pub fn up_for(down: u32) -> Option<(u32, usize)> {
    match down {
        WM_LBUTTONDOWN => Some((WM_LBUTTONUP, MK_LBUTTON)),
        WM_RBUTTONDOWN => Some((WM_RBUTTONUP, MK_RBUTTON)),
        WM_MBUTTONDOWN => Some((WM_MBUTTONUP, MK_MBUTTON)),
        _ => None,
    }
}

/// The window every mouse and wheel message goes to, found and checked
/// before anything is posted: `window_at` returns the target's window under
/// a global point, or None when it is not the target's. One such point
/// refuses the whole batch (`off_target_window`), so a click is never cut
/// in half by a refusal between its down and its up. Key and char messages
/// get None (they go to the target's focused window).
pub fn resolve_windows<W: Copy>(
    msgs: &[Msg],
    mut window_at: impl FnMut(f64, f64) -> Option<W>,
) -> Result<Vec<Option<W>>, String> {
    msgs.iter()
        .map(|m| match m {
            Msg::Mouse { x, y, .. } | Msg::Wheel { x, y, .. } => window_at(*x, *y)
                .map(Some)
                .ok_or_else(|| "off_target_window".to_string()),
            _ => Ok(None),
        })
        .collect()
}

/// Post `msgs` in order (each with its window from [`resolve_windows`]).
/// When a post fails, every button still down is released first: the
/// matching up goes to the window that got the down, at the same point.
/// Then the first error is returned.
pub fn deliver<W: Copy>(
    msgs: &[Msg],
    windows: &[Option<W>],
    mut post: impl FnMut(&Msg, Option<W>) -> Result<(), String>,
) -> Result<(), String> {
    // (up message, MK_ flag, window, point) for every button down posted.
    let mut down: Vec<(u32, usize, W, f64, f64)> = Vec::new();
    for (i, m) in msgs.iter().enumerate() {
        let w = windows.get(i).copied().flatten();
        if let Err(e) = post(m, w) {
            let mut buttons = down.iter().fold(0, |b, d| b | d.1);
            for (up, mk, w, x, y) in down.into_iter().rev() {
                buttons &= !mk;
                let _ = post(
                    &Msg::Mouse {
                        msg: up,
                        x,
                        y,
                        wparam: buttons,
                    },
                    Some(w),
                );
            }
            return Err(e);
        }
        if let (Msg::Mouse { msg, x, y, .. }, Some(w)) = (m, w) {
            match up_for(*msg) {
                Some((up, mk)) => {
                    down.retain(|d| d.1 != mk);
                    down.push((up, mk, w, *x, *y));
                }
                None => down.retain(|d| d.0 != *msg),
            }
        }
    }
    Ok(())
}

/// lParam with a point: x in the low word, y in the high word, both signed.
pub fn point_lparam(x: i32, y: i32) -> isize {
    (((y as u16 as u32) << 16) | (x as u16 as u32)) as i32 as isize
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_click_is_down_and_up_at_the_planned_point() {
        let ev = [
            PlannedEvent::MouseMove { x: 120.5, y: 40.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
        ];
        assert_eq!(
            messages(&ev).unwrap(),
            vec![
                Msg::Mouse {
                    msg: WM_LBUTTONDOWN,
                    x: 120.5,
                    y: 40.5,
                    wparam: MK_LBUTTON
                },
                Msg::Mouse {
                    msg: WM_LBUTTONUP,
                    x: 120.5,
                    y: 40.5,
                    wparam: 0
                },
            ]
        );
        assert!(
            messages(&[PlannedEvent::MouseDown { button: Button::Left }]).is_err(),
            "no point"
        );
    }

    #[test]
    fn text_is_chars_and_named_keys_are_key_messages() {
        let ev = [
            PlannedEvent::Unicode { text: "é😀".into() },
            PlannedEvent::KeyDown { key: "return".into() },
            PlannedEvent::KeyUp { key: "return".into() },
            PlannedEvent::KeyDown { key: ";".into() },
            PlannedEvent::KeyUp { key: ";".into() },
        ];
        let m = messages(&ev).unwrap();
        assert_eq!(m.len(), 3 + 2 + 1);
        assert_eq!(
            m[3],
            Msg::Key {
                msg: WM_KEYDOWN,
                vk: 0x0D
            }
        );
        assert_eq!(m[5], Msg::Char { unit: ';' as u16 });
    }

    #[test]
    fn modifier_shortcuts_are_refused_in_background() {
        let ev = [
            PlannedEvent::KeyDown { key: "control".into() },
            PlannedEvent::KeyDown { key: "s".into() },
        ];
        assert!(messages(&ev).unwrap_err().contains("drive mode"));
    }

    #[test]
    fn wheel_deltas_match_drive_mode() {
        let ev = [
            PlannedEvent::MouseMove { x: 1.0, y: 2.0 },
            PlannedEvent::Scroll { dx: 40, dy: -80 },
        ];
        assert_eq!(
            messages(&ev).unwrap(),
            vec![
                Msg::Wheel {
                    msg: WM_MOUSEWHEEL,
                    x: 1.0,
                    y: 2.0,
                    delta: 240
                },
                Msg::Wheel {
                    msg: WM_MOUSEHWHEEL,
                    x: 1.0,
                    y: 2.0,
                    delta: 120
                },
            ]
        );
        // The same numbers drive mode sends through SendInput.
        let drive = keys::records(&ev, [0, 0, 100, 100]).unwrap();
        assert_eq!(
            drive[1],
            keys::Record::Mouse {
                dx: 0,
                dy: 0,
                data: 240,
                flags: keys::MOUSEEVENTF_WHEEL
            }
        );
        assert_eq!(
            drive[2],
            keys::Record::Mouse {
                dx: 0,
                dy: 0,
                data: 120,
                flags: keys::MOUSEEVENTF_HWHEEL
            }
        );
    }

    fn click_at(x: f64, y: f64) -> Vec<PlannedEvent> {
        vec![
            PlannedEvent::MouseMove { x, y },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
        ]
    }

    #[test]
    fn every_mouse_window_is_checked_before_anything_is_posted() {
        let mut events = click_at(10.0, 10.0);
        events.extend(click_at(500.0, 10.0));
        let msgs = messages(&events).unwrap();
        // Only x < 100 is the target's (window 7).
        let at = |x: f64, _y: f64| (x < 100.0).then_some(7u32);
        assert_eq!(resolve_windows(&msgs, at), Err("off_target_window".into()));
        let msgs = messages(&click_at(10.0, 10.0)).unwrap();
        assert_eq!(resolve_windows(&msgs, at).unwrap(), vec![Some(7), Some(7)]);
        let keys = messages(&[PlannedEvent::Unicode { text: "a".into() }]).unwrap();
        assert_eq!(resolve_windows(&keys, |_, _| None::<u32>).unwrap(), vec![None]);
    }

    #[test]
    fn a_failed_post_after_a_down_releases_it_on_the_same_window() {
        let mut events = vec![
            PlannedEvent::MouseMove { x: 10.0, y: 20.0 },
            PlannedEvent::MouseDown { button: Button::Left },
        ];
        events.push(PlannedEvent::Unicode { text: "x".into() });
        events.push(PlannedEvent::MouseUp { button: Button::Left });
        let msgs = messages(&events).unwrap();
        let windows = resolve_windows(&msgs, |_, _| Some(7u32)).unwrap();
        let mut posted = Vec::new();
        // The char post fails (no focus window, a full queue).
        let r = deliver(&msgs, &windows, |m, w| {
            if matches!(m, Msg::Char { .. }) {
                return Err("off_target_window".into());
            }
            posted.push((m.clone(), w));
            Ok(())
        });
        assert_eq!(r, Err("off_target_window".into()));
        assert_eq!(
            posted,
            vec![
                (
                    Msg::Mouse {
                        msg: WM_LBUTTONDOWN,
                        x: 10.0,
                        y: 20.0,
                        wparam: MK_LBUTTON
                    },
                    Some(7)
                ),
                (
                    Msg::Mouse {
                        msg: WM_LBUTTONUP,
                        x: 10.0,
                        y: 20.0,
                        wparam: 0
                    },
                    Some(7)
                ),
            ]
        );

        // A complete click releases nothing extra; a failure after it neither.
        let mut msgs = messages(&click_at(1.0, 2.0)).unwrap();
        msgs.push(Msg::Char { unit: 0x61 });
        let windows = resolve_windows(&msgs, |_, _| Some(3u32)).unwrap();
        let mut ups = 0;
        let r = deliver(&msgs, &windows, |m, _| match m {
            Msg::Char { .. } => Err("post".into()),
            Msg::Mouse { msg: WM_LBUTTONUP, .. } => {
                ups += 1;
                Ok(())
            }
            _ => Ok(()),
        });
        assert!(r.is_err());
        assert_eq!(ups, 1, "the click's own up only");
    }

    #[test]
    fn up_for_pairs_every_button() {
        assert_eq!(up_for(WM_LBUTTONDOWN), Some((WM_LBUTTONUP, MK_LBUTTON)));
        assert_eq!(up_for(WM_RBUTTONDOWN), Some((WM_RBUTTONUP, MK_RBUTTON)));
        assert_eq!(up_for(WM_MBUTTONDOWN), Some((WM_MBUTTONUP, MK_MBUTTON)));
        assert_eq!(up_for(WM_LBUTTONUP), None);
    }

    #[test]
    fn lparams_pack_like_win32() {
        assert_eq!(point_lparam(10, 20), 0x0014_000A);
        assert_eq!(point_lparam(-1, 0), 0x0000_FFFF);
        assert_eq!(key_lparam(WM_KEYDOWN, 0x1C, false), 0x001C_0001);
        assert_eq!(key_lparam(WM_KEYUP, 0x1C, false) as u32, 0xC01C_0001);
    }
}
