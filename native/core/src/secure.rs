//! Password fields (backlog S-16): right before a line puts text into the
//! focused field, the client asks its accessibility backend whether that
//! field is a password field, and refuses the line with `secure_field` unless
//! the brain marked it `secure_ok` (the user said yes, or turned
//! confirmations off). The brain then asks and sends the line again with the
//! flag. The macOS client does the same (`Executor.entersText`,
//! `secureTypingRefusal`); which lines count is pinned for the brain, the
//! macOS client and this crate by `spec/secure-key-vectors.json`.
//!
//! The refusal never carries the text or the keys, and nothing is posted.
//! Dry run plans as before: it never reaches the check. Nor does a session
//! whose input posts nothing in its mode (Linux Background,
//! `Input::never_posts`): its line fails with that refusal first, since a
//! `secure_field` there would make the brain ask a question whose yes could
//! not type anything.

use crate::backend::FocusedField;
use crate::lines::{self, Line};

/// The `secure_field` refusal, the same words as the macOS client's.
pub const SECURE_FIELD: &str = "secure_field: the focused field is a password field; nothing was typed";

/// How the session's log note begins when the check could not run. The
/// runner prints that note even without `--verbose`: the user should know
/// the client typed without checking.
pub const UNCHECKED: &str = "password-field check could not run";

/// Keys that put a character into the focused field: every one-character
/// key name, and Space (gate.py `CHAR_KEYS`, Swift `TypedText.charKeys`).
pub fn is_char_key(key: &str) -> bool {
    key == "space" || lines::is_key_char(key)
}

/// `rightcmd` -> `cmd`: a right-hand modifier counts as the modifier.
fn unsided(key: &str) -> &str {
    match key.strip_prefix("right") {
        Some(rest) if !rest.is_empty() => rest,
        _ => key,
    }
}

/// Whether `line` puts text into the focused field: typed text, or a
/// `press` or key `hold` of a character key or Space without Cmd or Control
/// (Shift and Option still type), or a paste (Cmd+V, Control+V), counting
/// the keys already `held`. Return, Tab, Escape, arrows, a lone modifier and
/// other shortcuts do not. `type #N` is not covered here: this client puts
/// its text into that element (UIA ValuePattern, AT-SPI EditableText), not
/// into the focused one, and a password field is never in an element table.
/// Mirrors gate.py `types_into_field` and Swift `Executor.entersText`.
pub fn enters_text(line: &Line, held: &[String]) -> bool {
    let own: Vec<&str> = match line {
        Line::Type { .. } => return true,
        Line::Press { keys } => keys.iter().map(|k| unsided(k)).collect(),
        Line::Hold { key } if key != "mouse" => vec![unsided(key)],
        _ => return false,
    };
    let down = || own.iter().copied().chain(held.iter().map(|k| unsided(k)));
    if down().any(|k| k == "cmd" || k == "control") {
        return down().any(|k| k == "v"); // a paste: the clipboard may hold a password
    }
    own.iter().any(|k| is_char_key(k))
}

/// The check right before posting. `read` asks the backend about the
/// focused element and runs only when `line` enters text without
/// `secure_ok`. A password field refuses with [`SECURE_FIELD`]. When the
/// check cannot run (`FocusedField::Unknown`) the line goes through and
/// `note` gets the reason for the local log: refusing would claim a password
/// field nobody saw, so the brain would ask "into a password field" about
/// every typed line, and a question that is nearly always wrong teaches the
/// user to say yes. The brain's gate still asks for a password field it
/// knows of.
pub fn check(
    line: &Line,
    held: &[String],
    secure_ok: bool,
    read: impl FnOnce() -> FocusedField,
    note: impl FnOnce(String),
) -> Result<(), String> {
    if secure_ok || !enters_text(line, held) {
        return Ok(());
    }
    match read() {
        FocusedField::Password => Err(SECURE_FIELD.into()),
        FocusedField::Other => Ok(()),
        FocusedField::Unknown(why) => {
            note(why);
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(s: &str) -> Line {
        lines::parse(s).unwrap()
    }

    fn held(keys: &[&str]) -> Vec<String> {
        keys.iter().map(|k| k.to_string()).collect()
    }

    #[test]
    fn which_lines_enter_text() {
        for s in [
            "type \"hunter2\"",
            "press a",
            "press shift+b",
            "press 1",
            "press space",
            "press option+p",
            "press a+b",
            "press ;",
            "hold a",
            "press cmd+v",
            "press ctrl+v",
            "press ctrl+shift+v",
            "press rightcmd+v",
        ] {
            assert!(enters_text(&line(s), &[]), "{s}");
        }
        for s in [
            "press return",
            "press tab",
            "press escape",
            "press left",
            "press delete",
            "press f5",
            "press capslock",
            "press shift",
            "press cmd+a",
            "press ctrl+c",
            "hold shift",
            "hold mouse",
            "release a",
            "click 10 10",
            "type #3 \"hunter2\"",
        ] {
            assert!(!enters_text(&line(s), &[]), "{s}");
        }
        // Held keys count: a held Cmd or Control makes a key a shortcut, and V a paste.
        assert!(enters_text(&line("press v"), &held(&["rightcmd"])));
        assert!(!enters_text(&line("press q"), &held(&["control"])));
        assert!(enters_text(&line("press b"), &held(&["shift"])));
        assert!(enters_text(&line("press cmd"), &held(&["v"])));
    }

    #[test]
    fn a_password_field_refuses_without_the_text_and_secure_ok_passes() {
        let mut notes = Vec::new();
        let l = line("type \"hunter2\"");
        let r = check(&l, &[], false, || FocusedField::Password, |n| notes.push(n));
        assert_eq!(r, Err(SECURE_FIELD.to_string()));
        assert!(!SECURE_FIELD.contains("hunter2"));
        let mut asked = false;
        let ok = check(
            &l,
            &[],
            true,
            || {
                asked = true;
                FocusedField::Password
            },
            |n| notes.push(n),
        );
        assert_eq!(ok, Ok(()));
        assert!(!asked, "secure_ok skips the read");
        assert_eq!(check(&l, &[], false, || FocusedField::Other, |n| notes.push(n)), Ok(()));
        assert!(notes.is_empty());
    }

    #[test]
    fn keys_that_type_nothing_are_never_read() {
        let mut asked = 0;
        for s in ["press tab", "press return", "press cmd+a", "click 5 5"] {
            let r = check(
                &line(s),
                &[],
                false,
                || {
                    asked += 1;
                    FocusedField::Password
                },
                |_| {},
            );
            assert_eq!(r, Ok(()), "{s}");
        }
        assert_eq!(asked, 0);
    }

    #[test]
    fn an_unknown_focus_lets_the_line_through_and_says_why() {
        let mut notes = Vec::new();
        let r = check(
            &line("press a"),
            &[],
            false,
            || FocusedField::Unknown("no AT-SPI".into()),
            |n| notes.push(n),
        );
        assert_eq!(r, Ok(()));
        assert_eq!(notes, vec!["no AT-SPI".to_string()]);
    }
}
