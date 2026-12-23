//! The command lines the brain sends in `computer.commands`, the same grammar
//! as the Python and Swift parsers (spec/line-vectors.json holds the lines all
//! three must accept or refuse alike; tests/line_vectors.rs runs them):
//!
//! ```text
//! move X Y            click X Y [left|right|middle] [xN]    double X Y
//! drag X1 Y1 X2 Y2    scroll X Y DX DY                       type "text"
//! press KEY[+KEY]     hold KEY | release KEY                 wait MS
//! press #N            type #N "text"                         focus #N
//! open "App or folder"
//! inspect/say/done/note/task/point ...   (no input: checked, then acknowledged as noop)
//! ```
//!
//! The brain strips bullets, backticks and `click(...)` brackets, then sends
//! most lines as the model wrote them: `hotkey ctrl+t`, `click 10, 20` and
//! `type hello` arrive like that and must mean here what the brain checked.
//! Element lines always arrive in the form above.
//!
//! Drawing: these clients do not send the `draw` capability, so the brain
//! sends them only `point` and the four v1 ink lines, always in this form:
//!
//! ```text
//! circle X Y R        arrow X1 Y1 X2 Y2      highlight X Y W H      clear
//! ```
//!
//! They post no input. `point X Y`, `point #N` and these four parse to
//! [`Line::Show`] with what they show, in frame pixels: a client with a
//! working overlay draws it (crate::overlay, B-R5) and acknowledges via
//! `overlay`; one without acknowledges via `noop`, as for `point`.
//!
//! TODO(draw): the full drawing set (box, step, label, card, pen, marker,
//! erase, answer; `x-draw` in spec/skydive-protocol.v1.json), its checks and
//! `draw.event` are not implemented, so these clients never declare `draw`.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Button {
    Left,
    Right,
    Middle,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Line {
    Move {
        x: i64,
        y: i64,
    },
    Click {
        x: i64,
        y: i64,
        button: Button,
        count: u32,
    },
    Double {
        x: i64,
        y: i64,
    },
    Drag {
        x1: i64,
        y1: i64,
        x2: i64,
        y2: i64,
    },
    Scroll {
        x: i64,
        y: i64,
        dx: i64,
        dy: i64,
    },
    Type {
        text: String,
    },
    Press {
        keys: Vec<String>,
    },
    Hold {
        key: String,
    },
    Release {
        key: String,
    },
    Wait {
        ms: u64,
    },
    PressElement {
        n: u32,
    },
    TypeElement {
        n: u32,
        text: String,
    },
    FocusElement {
        n: u32,
    },
    /// Open or bring forward an app, or open a folder, by name. Posts no input
    /// events, but it acts.
    Open {
        target: String,
    },
    /// `point X Y`, `point #N` and the v1 ink lines: shown on the overlay
    /// when there is one, never acted on.
    Show(Mark),
    /// say, done, note, task, inspect, `point "text"`: nothing is posted.
    NoInput {
        verb: String,
    },
}

/// What a show line shows, in pixels of the frame it was read from.
#[derive(Debug, Clone, PartialEq)]
pub enum Mark {
    /// `point X Y ["label"]`.
    Point { x: i64, y: i64, label: String },
    /// `point #N ["label"]`: an element of the named table.
    PointElement { n: u32, label: String },
    /// `circle X Y R`.
    Circle { x: i64, y: i64, r: i64 },
    /// `arrow X1 Y1 X2 Y2`.
    Arrow { x1: i64, y1: i64, x2: i64, y2: i64 },
    /// `highlight X Y W H`.
    Highlight { x: i64, y: i64, w: i64, h: i64 },
    /// `clear`: everything drawn so far goes.
    Clear,
}

impl Mark {
    /// The verb on the wire: `point` for both point forms.
    pub fn verb(&self) -> &'static str {
        match self {
            Mark::Point { .. } | Mark::PointElement { .. } => "point",
            Mark::Circle { .. } => "circle",
            Mark::Arrow { .. } => "arrow",
            Mark::Highlight { .. } => "highlight",
            Mark::Clear => "clear",
        }
    }
}

pub const MAX_TYPE_CHARS: usize = 2_000;
pub const MAX_WAIT_MS: u64 = 10_000;
pub const MAX_OPEN_CHARS: usize = 200;
pub const MAX_POINT_CHARS: usize = 200;
pub const MAX_LABEL_CHARS: usize = 120;

impl Line {
    pub fn is_element(&self) -> bool {
        matches!(
            self,
            Line::PressElement { .. } | Line::TypeElement { .. } | Line::FocusElement { .. }
        )
    }
    /// The frame-pixel point a pointer line acts on (first point for drag).
    pub fn point(&self) -> Option<(i64, i64)> {
        match *self {
            Line::Move { x, y } | Line::Click { x, y, .. } | Line::Double { x, y } | Line::Scroll { x, y, .. } => {
                Some((x, y))
            }
            Line::Drag { x1, y1, .. } => Some((x1, y1)),
            _ => None,
        }
    }
    pub fn posts_input(&self) -> bool {
        !matches!(self, Line::NoInput { .. } | Line::Show(_) | Line::Wait { .. })
    }
}

/// Arguments, separated by spaces or commas.
fn tokens(rest: &str) -> Vec<&str> {
    rest.split(|c: char| c.is_whitespace() || c == ',')
        .filter(|t| !t.is_empty())
        .collect()
}

/// What the brain's grammar ignores as prose ("Press Enter to search.", "Type
/// the query into the box"). The brain never sends prose, so it is refused.
fn prose() -> String {
    "prose, not a command".into()
}

/// `-?\d+(\.\d+)?` at the start of `s`: the length of the number, if any.
fn number_len(s: &str) -> Option<usize> {
    let b = s.as_bytes();
    let mut i = usize::from(b.first() == Some(&b'-'));
    let start = i;
    while b.get(i).is_some_and(u8::is_ascii_digit) {
        i += 1;
    }
    if i == start {
        return None;
    }
    if b.get(i) == Some(&b'.') && b.get(i + 1).is_some_and(u8::is_ascii_digit) {
        i += 1;
        while b.get(i).is_some_and(u8::is_ascii_digit) {
            i += 1;
        }
    }
    Some(i)
}

/// A whole or decimal number in the i32 range, rounded half to even like the
/// Python and Swift parsers. No exponents.
fn int(t: &str) -> Option<i64> {
    if number_len(t) != Some(t.len()) {
        return None;
    }
    let v = t.parse::<f64>().ok()?;
    (i32::MIN as f64..=i32::MAX as f64)
        .contains(&v)
        .then(|| v.round_ties_even() as i64)
}

/// The first `n` tokens as numbers, or None when there are fewer or one is not a number.
fn nums(toks: &[&str], n: usize) -> Option<Vec<i64>> {
    toks.get(..n)?.iter().map(|t| int(t)).collect()
}

fn starts_with_number(t: Option<&&str>) -> bool {
    t.is_some_and(|t| number_len(t).is_some())
}

/// With no screenshot size, a point must not be negative (the brain's check;
/// the frame bounds are checked when the line is planned).
fn on_screen(x: i64, y: i64) -> Result<(), String> {
    if x < 0 || y < 0 {
        return Err(format!("point {x},{y} outside screenshot"));
    }
    Ok(())
}

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

fn is_quote(c: Option<char>) -> bool {
    matches!(c, Some('"' | '\''))
}

/// Starts and ends with the same quote (`"a" "b"` does too: see [`one_quoted`]).
fn is_quoted(s: &str) -> bool {
    s.chars().count() >= 2 && is_quote(s.chars().next()) && s.chars().next() == s.chars().last()
}

/// A quote that never closes (a cut-off line). Escapes are skipped.
fn unterminated(s: &str) -> bool {
    let c: Vec<char> = s.trim().chars().collect();
    if !is_quote(c.first().copied()) {
        return false;
    }
    let mut i = 1;
    while i < c.len() {
        if c[i] == '\\' {
            i += 2;
            continue;
        }
        if c[i] == c[0] {
            return false;
        }
        i += 1;
    }
    true
}

/// The byte index just after the quote that closes the quoted token at the
/// start of `s`, or None when it never closes. A single quote followed by a
/// letter is an apostrophe, not the end: 'don't' is one token.
fn quoted_end(s: &str) -> Option<usize> {
    let c: Vec<(usize, char)> = s.char_indices().collect();
    let q = c.first()?.1;
    let mut i = 1;
    while i < c.len() {
        let ch = c[i].1;
        if ch == '\\' {
            i += 2;
            continue;
        }
        let apostrophe = q == '\'' && c.get(i + 1).is_some_and(|&(_, n)| is_word(n));
        if ch == q && !apostrophe {
            return Some(c[i].0 + ch.len_utf8());
        }
        i += 1;
    }
    None
}

/// Exactly one quoted token: `"a" "b"` and `"a" b` are not.
fn one_quoted(s: &str) -> bool {
    is_quote(s.chars().next()) && quoted_end(s) == Some(s.len())
}

/// Why quoted `s` is not one token (cut off, or words after the closing quote).
fn after_quote(s: &str) -> Result<(), String> {
    let end = quoted_end(s).ok_or("unterminated quoted string")?;
    match s[end..].trim() {
        "" => Ok(()),
        tail => Err(format!("unexpected words after the quoted text: {tail:?}")),
    }
}

/// The text of a line: quoted (`"` or `'`, with `\\ \" \' \n \t` escapes) or as
/// written. An unknown escape stays as it is, so the client types exactly the
/// text the brain checked.
fn unquote(s: &str) -> String {
    let s = s.trim();
    if !is_quoted(s) {
        return s.into();
    }
    let q = s.chars().next().map_or(1, char::len_utf8);
    let mut out = String::new();
    let mut chars = s[q..s.len() - q].chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('n') => out.push('\n'),
            Some('t') => out.push('\t'),
            Some(c @ ('"' | '\'' | '\\')) => out.push(c),
            Some(c) => out.extend(['\\', c]),
            None => out.push('\\'),
        }
    }
    out
}

/// The argument of type, say, done, note, open and `point "..."`: one quoted
/// token or plain text. `prose_ok`: the verb was capitalised, so an unquoted
/// rest ("Type the query into the box") or words after the quote ('Type "hi"
/// into the box') make the line a sentence.
fn text_arg(rest: &str, prose_ok: bool) -> Result<String, String> {
    if prose_ok && !is_quoted(rest) {
        return Err(prose());
    }
    let rest = rest.strip_prefix(':').map_or(rest, str::trim);
    if unterminated(rest) {
        return Err("unterminated quoted string".into());
    }
    if is_quote(rest.chars().next()) {
        let end = quoted_end(rest).ok_or("unterminated quoted string")?;
        if !rest[end..].trim().is_empty() {
            return Err(if prose_ok {
                prose()
            } else {
                after_quote(rest).unwrap_err()
            });
        }
    }
    Ok(unquote(rest))
}

/// Python's `str.isprintable()` for the characters that matter here: no
/// control or format characters, and no whitespace but the plain space.
fn printable(text: &str) -> bool {
    text.chars().all(|c| {
        c == ' '
            || !(c.is_control()
                || c.is_whitespace()
                || matches!(c, '\u{ad}' | '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{2064}' | '\u{feff}'))
    })
}

fn typed(text: String) -> Result<String, String> {
    match text.chars().count() {
        0 => Err("type needs text".into()),
        n if n > MAX_TYPE_CHARS => Err("text too long".into()),
        _ => Ok(text),
    }
}

/// An optional quoted label after a point: "" when absent.
fn label(tail: &str) -> Result<String, String> {
    let tail = tail.trim();
    let tail = tail.strip_prefix(':').map_or(tail, str::trim);
    if tail.is_empty() {
        return Ok(String::new());
    }
    let bad = || "point takes an optional quoted label".to_string();
    if !one_quoted(tail) {
        return Err(bad());
    }
    let text = unquote(tail).split_whitespace().collect::<Vec<_>>().join(" ");
    if text.chars().count() > MAX_LABEL_CHARS || !printable(&text) {
        return Err(bad());
    }
    Ok(text)
}

/// Key names the brain knows (engine/skydive/control/keys.py), canonical.
const KEYS: &[&str] = &[
    "return",
    "tab",
    "space",
    "delete",
    "escape",
    "forwarddelete",
    "home",
    "end",
    "pageup",
    "pagedown",
    "left",
    "right",
    "down",
    "up",
    "help",
    "capslock",
    "f1",
    "f2",
    "f3",
    "f4",
    "f5",
    "f6",
    "f7",
    "f8",
    "f9",
    "f10",
    "f11",
    "f12",
    "volumeup",
    "volumedown",
    "mute",
    "cmd",
    "shift",
    "option",
    "control",
    "fn",
    "rightcmd",
    "rightshift",
    "rightoption",
    "rightcontrol",
];
/// One-character keys: letters, digits and the punctuation of an ANSI keyboard.
const KEY_CHARS: &str = "abcdefghijklmnopqrstuvwxyz0123456789=+-][';\\,/.`";
const KEY_ALIASES: &[(&str, &str)] = &[
    ("command", "cmd"),
    ("meta", "cmd"),
    ("super", "cmd"),
    ("win", "cmd"),
    ("⌘", "cmd"),
    ("rightwin", "rightcmd"),
    ("rightalt", "rightoption"),
    ("rightctrl", "rightcontrol"),
    ("alt", "option"),
    ("opt", "option"),
    ("⌥", "option"),
    ("ctrl", "control"),
    ("ctl", "control"),
    ("⌃", "control"),
    ("⇧", "shift"),
    ("enter", "return"),
    ("ret", "return"),
    ("↩", "return"),
    ("esc", "escape"),
    ("backspace", "delete"),
    ("bksp", "delete"),
    ("del", "forwarddelete"),
    ("pgup", "pageup"),
    ("pgdn", "pagedown"),
    ("page_up", "pageup"),
    ("page_down", "pagedown"),
    ("arrowleft", "left"),
    ("arrowright", "right"),
    ("arrowup", "up"),
    ("arrowdown", "down"),
    ("spacebar", "space"),
    ("minus", "-"),
    ("equal", "="),
    ("equals", "="),
    ("comma", ","),
    ("period", "."),
    ("slash", "/"),
    ("backslash", "\\"),
    ("semicolon", ";"),
    ("quote", "'"),
    ("backtick", "`"),
    ("grave", "`"),
    ("plus", "+"),
];

/// One of the one-character key names (a letter, digit or ANSI punctuation).
pub fn is_key_char(key: &str) -> bool {
    let mut chars = key.chars();
    matches!((chars.next(), chars.next()), (Some(c), None) if KEY_CHARS.contains(c))
}

/// The canonical name of a key (`Ctrl` -> `control`, `pgdn` -> `pagedown`), or
/// None for a key the brain does not know.
pub fn normalize_key(name: &str) -> Option<String> {
    let k = name.trim().to_lowercase();
    let mut chars = k.chars();
    if let (Some(c), None) = (chars.next(), chars.next())
        && KEY_CHARS.contains(c)
    {
        return Some(k);
    }
    let k = KEY_ALIASES.iter().find(|(a, _)| *a == k).map_or(k.as_str(), |(_, v)| v);
    (KEYS.contains(&k) || (k.chars().count() == 1 && KEY_CHARS.contains(k))).then(|| k.to_string())
}

/// `cmd+shift+t`, `ctrl + t`, `cmd++` (cmd and "+"); None when a key is unknown.
fn combo(text: &str) -> Option<Vec<String>> {
    let text = text.trim();
    if text == "+" {
        return None;
    }
    let joined = text.replace(' ', "");
    let mut parts: Vec<&str> = joined.split('+').collect();
    if parts.last() == Some(&"") && text.ends_with("++") {
        parts.truncate(parts.len().saturating_sub(2));
        parts.push("+");
    }
    let keys = parts
        .iter()
        .map(|p| if p.is_empty() { None } else { normalize_key(p) })
        .collect::<Option<Vec<_>>>()?;
    (!keys.is_empty()).then_some(keys)
}

/// Other names the brain accepts for a verb and sends on unchanged.
fn canonical(verb: &str) -> &str {
    match verb {
        "doubleclick" | "double_click" | "dblclick" => "double",
        "rightclick" | "right_click" => "click",
        "mouse_move" | "hover" => "move",
        "key" | "hotkey" | "keypress" => "press",
        "sleep" => "wait",
        "finish" => "done",
        "write" => "type",
        v => v,
    }
}

/// The leading `[A-Za-z_]+` word and the rest, or None when the word runs on
/// into a digit or another letter (`click1 2`, `clíck`).
fn verb_word(s: &str) -> Option<(&str, &str)> {
    let end = s
        .find(|c: char| !(c.is_ascii_alphabetic() || c == '_'))
        .unwrap_or(s.len());
    let (word, rest) = s.split_at(end);
    (!word.is_empty() && !rest.starts_with(is_word)).then_some((word, rest))
}

/// Mirrors `parse_line` in engine/skydive/control/grammar.py for the verbs
/// these clients act on or acknowledge; spec/line-vectors.json holds the lines
/// all three parsers must agree on. A line the brain would ignore as prose is
/// refused, since the brain never sends one.
pub fn parse(line: &str) -> Result<Line, String> {
    let line = line.trim();
    if line.is_empty() {
        return Err("empty line".into());
    }
    if line.starts_with('#') || line.starts_with("//") {
        return Err(prose());
    }
    let Some((word, rest)) = verb_word(line) else {
        return Err(format!(
            "unknown verb {}",
            line.split_whitespace().next().unwrap_or_default()
        ));
    };
    // A capitalised verb may start a sentence: "Press Enter to search."
    let prose_ok = word.starts_with(|c: char| c.is_ascii_uppercase());
    let lower = word.to_ascii_lowercase();
    let right = matches!(lower.as_str(), "rightclick" | "right_click");
    let mut verb = canonical(&lower);
    let mut rest = rest.trim();
    if verb == "ink" {
        // `ink circle 1 2 3`: the brain sends the shape alone, but the
        // grammar takes the prefix too.
        match verb_word(rest).map(|(w, r)| (w.to_ascii_lowercase(), r)) {
            Some((s, r)) if matches!(s.as_str(), "circle" | "arrow" | "highlight" | "clear") => {
                verb = match s.as_str() {
                    "circle" => "circle",
                    "arrow" => "arrow",
                    "highlight" => "highlight",
                    _ => "clear",
                };
                rest = r.trim();
            }
            _ => return Err("this client draws only circle, arrow, highlight and clear".into()),
        }
    }
    if verb == "focus" || (matches!(verb, "press" | "click" | "type" | "point") && rest.starts_with('#')) {
        return element(verb, right, prose_ok, rest);
    }
    if verb == "point" && number_len(rest).is_some() {
        return point_at(rest);
    }
    let toks = tokens(rest);
    // Words after the arguments: a sentence when the verb is capitalised, a
    // mistake otherwise.
    let extra = |n: usize, usage: &str| -> Result<(), String> {
        match toks.get(n..) {
            Some([_, ..]) if prose_ok => Err(prose()),
            Some(more @ [_, ..]) => Err(format!("{verb} takes {usage}; unexpected {:?}", more.join(" "))),
            _ => Ok(()),
        }
    };
    let needs = |n: usize, usage: &str| -> Result<Vec<i64>, String> {
        nums(&toks, n).ok_or_else(|| format!("{verb} needs {usage}"))
    };
    Ok(match verb {
        "move" | "double" => {
            let Some(v) = nums(&toks, 2) else {
                return Err(if starts_with_number(toks.first()) {
                    format!("{verb} needs X Y")
                } else {
                    prose()
                });
            };
            extra(2, "X Y")?;
            on_screen(v[0], v[1])?;
            if verb == "move" {
                Line::Move { x: v[0], y: v[1] }
            } else {
                Line::Double { x: v[0], y: v[1] }
            }
        }
        "click" => {
            let Some(v) = nums(&toks, 2) else {
                return Err(if starts_with_number(toks.first()) {
                    "click needs X Y".into()
                } else {
                    prose()
                });
            };
            on_screen(v[0], v[1])?;
            let mut button = if right { Button::Right } else { Button::Left };
            let mut count = 1;
            for t in &toks[2..] {
                match t.to_ascii_lowercase().as_str() {
                    "left" => button = Button::Left,
                    "right" => button = Button::Right,
                    "middle" => button = Button::Middle,
                    "x1" => count = 1,
                    "x2" => count = 2,
                    "x3" => count = 3,
                    _ => return Err(format!("unknown click option {t}")),
                }
            }
            Line::Click {
                x: v[0],
                y: v[1],
                button,
                count,
            }
        }
        "drag" => {
            let v = needs(4, "X1 Y1 X2 Y2")?;
            extra(4, "X1 Y1 X2 Y2")?;
            on_screen(v[0], v[1])?;
            on_screen(v[2], v[3])?;
            Line::Drag {
                x1: v[0],
                y1: v[1],
                x2: v[2],
                y2: v[3],
            }
        }
        "scroll" => {
            let v = needs(4, "X Y DX DY")?;
            extra(4, "X Y DX DY")?;
            on_screen(v[0], v[1])?;
            Line::Scroll {
                x: v[0],
                y: v[1],
                dx: v[2],
                dy: v[3],
            }
        }
        "inspect" => {
            let v = needs(4, "X Y W H")?;
            extra(4, "X Y W H")?;
            if v[2] <= 0 || v[3] <= 0 {
                return Err("inspect needs positive W H".into());
            }
            Line::NoInput { verb: verb.into() }
        }
        "type" => Line::Type {
            text: typed(text_arg(rest, prose_ok)?)?,
        },
        "say" | "done" | "note" => {
            text_arg(rest, prose_ok)?;
            Line::NoInput { verb: verb.into() }
        }
        "point" => {
            // The brain's pointer lane (`point "Click Apply"`).
            let text = text_arg(rest, prose_ok)?;
            if text.trim().is_empty() || text.chars().count() > MAX_POINT_CHARS || !printable(&text) {
                return Err(format!(
                    "point needs one short instruction (1-{MAX_POINT_CHARS} printable chars)"
                ));
            }
            Line::NoInput { verb: verb.into() }
        }
        "open" => {
            let target = text_arg(rest, prose_ok)?;
            if target.trim().is_empty() || target.chars().count() > MAX_OPEN_CHARS || !printable(&target) {
                return Err("open needs an app, folder or link".into());
            }
            if let Some(e) = link_error(&target) {
                return Err(e.into());
            }
            Line::Open { target }
        }
        "press" => {
            if toks.is_empty() {
                return Err("press needs KEY[+KEY]".into());
            }
            let keys = if rest.contains('+') {
                combo(&rest.replace(' ', ""))
            } else {
                extra(1, "one KEY or KEY+KEY")?;
                combo(toks[0])
            };
            Line::Press {
                keys: keys.ok_or_else(|| format!("unknown key in {rest:?}"))?,
            }
        }
        "hold" | "release" => {
            let first = toks.first().ok_or_else(|| format!("{verb} needs KEY"))?;
            let key = if first.eq_ignore_ascii_case("mouse") {
                // hold mouse [left|right|middle] / release mouse [...]: a button, left by default.
                extra(2, "mouse [left|right|middle]")?;
                let button = toks.get(1).map_or("left".into(), |b| b.to_ascii_lowercase());
                if !matches!(button.as_str(), "left" | "right" | "middle") {
                    return Err(format!("unknown mouse button {button:?}"));
                }
                format!("mouse_{button}")
            } else {
                extra(1, "one KEY")?;
                match normalize_key(first) {
                    Some(k) => k,
                    None if verb == "release" && first.eq_ignore_ascii_case("all") => "all".into(),
                    None => return Err(format!("unknown key {first:?}")),
                }
            };
            if verb == "hold" {
                Line::Hold { key }
            } else {
                Line::Release { key }
            }
        }
        "wait" => {
            let v = needs(1, "MS")?;
            // "wait 500 ms" names the unit the grammar already uses.
            let unit =
                toks.len() == 2 && matches!(toks[1].to_ascii_lowercase().as_str(), "ms" | "msec" | "milliseconds");
            if !unit {
                extra(1, "MS")?;
            }
            match v[0] {
                ms if (0..=MAX_WAIT_MS as i64).contains(&ms) => Line::Wait { ms: ms as u64 },
                _ => return Err("wait out of range".into()),
            }
        }
        "task" => task(rest)?,
        "circle" | "arrow" | "highlight" | "clear" => ink(verb, rest)?,
        other => return Err(format!("unknown verb {other}")),
    })
}

/// `point X Y ["label"]`: shown, never acted on.
fn point_at(rest: &str) -> Result<Line, String> {
    let usage = || "point needs X Y: point X Y \"label\"".to_string();
    let n1 = number_len(rest).ok_or_else(usage)?;
    let after = &rest[n1..];
    let gap = after.len() - after.trim_start_matches(|c: char| c.is_whitespace() || c == ',').len();
    let n2 = number_len(&after[gap..]).filter(|_| gap > 0).ok_or_else(usage)?;
    let (x, y) = (int(&rest[..n1]), int(&after[gap..gap + n2]));
    let (Some(x), Some(y)) = (x, y) else {
        return Err(usage());
    };
    on_screen(x, y)?;
    let label = label(&after[gap + n2..])?;
    Ok(Line::Show(Mark::Point { x, y, label }))
}

/// `task add "..."`, `task activate ID`, `task done ID`: acknowledged without input.
fn task(rest: &str) -> Result<Line, String> {
    let (head, tail) = rest.split_once(' ').unwrap_or((rest, ""));
    match head.to_lowercase().as_str() {
        "add" => {
            if unterminated(tail) {
                return Err("unterminated quoted string".into());
            }
            if is_quote(tail.trim().chars().next()) {
                after_quote(tail.trim())?;
            }
            if unquote(tail).is_empty() {
                return Err("task add needs text".into());
            }
        }
        op @ ("activate" | "done") => {
            let id = tail.trim().trim_matches('"');
            if !(1..=18).contains(&id.len()) || !id.bytes().all(|b| b.is_ascii_digit()) {
                return Err(format!("task {op} needs a numeric ID"));
            }
        }
        _ => return Err("task needs add|activate|done".into()),
    }
    Ok(Line::NoInput { verb: "task".into() })
}

pub const LINK_REFUSED: &str = "open_scheme_refused: use an HTTP or HTTPS link or a mailto draft";
pub const LINK_INVALID: &str = "open_invalid_url: check the address and encode spaces as %20";

/// The scheme of an `open` name that is a link (`https`, `mailto`, any other
/// scheme too), lowercased; None for an app or folder name. A Windows drive
/// path (`C:\Users`, `D:/x`) is a path, not a one-letter scheme.
pub fn link_scheme(name: &str) -> Option<String> {
    let name = name.trim();
    let colon = name.find(':')?;
    let scheme = &name[..colon];
    let mut sc = scheme.chars();
    if !(sc.next().is_some_and(|c| c.is_ascii_alphabetic())
        && sc.all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '.' | '-')))
    {
        return None;
    }
    if scheme.len() == 1 && name[colon + 1..].starts_with(['\\', '/']) {
        return None;
    }
    Some(scheme.to_ascii_lowercase())
}

/// The brain's link rules for `open` (engine/skydive/control/links.py): a name
/// without a scheme is an app or folder; with one, only a well-formed http(s)
/// link or a mailto draft with a subject and body. An IPv6 host is refused.
pub fn link_error(name: &str) -> Option<&'static str> {
    let name = name.trim();
    let scheme = link_scheme(name)?;
    let colon = scheme.len();
    if !matches!(scheme.as_str(), "http" | "https" | "mailto") {
        return Some(LINK_REFUSED);
    }
    if name
        .chars()
        .any(|c| c.is_whitespace() || matches!(c, '\\' | '"' | '<' | '>'))
    {
        return Some(LINK_INVALID);
    }
    // Every % starts an escape; the decoded text must be printable.
    let b = name.as_bytes();
    let mut decoded = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' {
            let hex = name.get(i + 1..i + 3).and_then(|h| u8::from_str_radix(h, 16).ok());
            match hex {
                Some(v) if b[i + 1].is_ascii_hexdigit() && b[i + 2].is_ascii_hexdigit() => decoded.push(v),
                _ => return Some(LINK_INVALID),
            }
            i += 3;
        } else {
            decoded.push(b[i]);
            i += 1;
        }
    }
    if !printable(&String::from_utf8_lossy(&decoded)) {
        return Some(LINK_INVALID);
    }
    let rest = &name[colon + 1..];
    if scheme == "mailto" {
        // Only ordinary draft fields, never arbitrary mail-client options.
        if rest.starts_with("//") || name.contains('#') {
            return Some(LINK_INVALID);
        }
        let (path, query) = rest.split_once('?').unwrap_or((rest, ""));
        let Some((user, domain)) = path.split_once('@') else {
            return Some(LINK_INVALID);
        };
        let user_ok = !user.is_empty() && !user.contains(['@', '/', ':', ',', ';', '?', '&', '%']);
        let domain_ok = !domain.is_empty() && domain.chars().all(|c| is_word(c) || matches!(c, '.' | '-'));
        if !(user_ok && domain_ok) {
            return Some(LINK_INVALID);
        }
        let fields_ok = query.is_empty()
            || query.split('&').all(|f| {
                f.split_once('=')
                    .is_some_and(|(k, _)| matches!(k.to_lowercase().as_str(), "subject" | "body"))
            });
        return (!fields_ok).then_some(LINK_INVALID);
    }
    let Some(after) = rest.strip_prefix("//") else {
        return Some(LINK_INVALID); // no host
    };
    let netloc = &after[..after.find(['/', '?', '#']).unwrap_or(after.len())];
    if netloc.contains(['@', '%', '[', ']']) || netloc.ends_with(':') {
        return Some(LINK_INVALID);
    }
    let (host, port) = netloc.split_once(':').unwrap_or((netloc, ""));
    let port_ok = port.is_empty()
        || (port.bytes().all(|b| b.is_ascii_digit()) && port.parse::<u32>().is_ok_and(|p| (1..=65535).contains(&p)));
    (host.is_empty() || !port_ok).then_some(LINK_INVALID)
}

/// A v1 ink line: its numbers checked as the brain's grammar does, no
/// options or labels (the brain refuses those for clients without `draw`).
fn ink(verb: &str, rest: &str) -> Result<Line, String> {
    let need = match verb {
        "circle" => 3,
        "arrow" | "highlight" => 4,
        _ => 0, // clear
    };
    let toks = tokens(rest);
    if verb == "clear" && !rest.is_empty() {
        return Err("clear takes nothing".into());
    }
    let n = nums(&toks, need).filter(|_| toks.len() == need).ok_or_else(|| {
        match verb {
            "circle" => "circle needs X Y R",
            "arrow" => "arrow needs X1 Y1 X2 Y2",
            "highlight" => "highlight needs X Y W H",
            _ => "clear takes nothing",
        }
        .to_string()
    })?;
    match verb {
        "circle" | "highlight" => on_screen(n[0], n[1])?,
        "arrow" => {
            on_screen(n[0], n[1])?;
            on_screen(n[2], n[3])?;
            if (n[0], n[1]) == (n[2], n[3]) {
                return Err("arrow needs two different points".into());
            }
        }
        _ => {}
    }
    let sizes_ok = match verb {
        "circle" => n[2] > 0,
        "highlight" => n[2] > 0 && n[3] > 0,
        _ => true,
    };
    if !sizes_ok {
        return Err(format!("{verb} needs a positive size"));
    }
    Ok(Line::Show(match verb {
        "circle" => Mark::Circle {
            x: n[0],
            y: n[1],
            r: n[2],
        },
        "arrow" => Mark::Arrow {
            x1: n[0],
            y1: n[1],
            x2: n[2],
            y2: n[3],
        },
        "highlight" => Mark::Highlight {
            x: n[0],
            y: n[1],
            w: n[2],
            h: n[3],
        },
        _ => Mark::Clear,
    }))
}

/// `#N` (1-6 digits, not running on into a word) and what follows it.
fn element_id(rest: &str) -> Option<(u32, &str)> {
    let digits = rest.strip_prefix('#')?;
    let end = digits.find(|c: char| !c.is_ascii_digit()).unwrap_or(digits.len());
    let (n, tail) = digits.split_at(end);
    if !(1..=6).contains(&n.len()) || tail.starts_with(is_word) {
        return None;
    }
    Some((n.parse().ok()?, tail.trim()))
}

/// `press #N`, `click #N`, `type #N "text"`, `focus #N`, `point #N ["label"]`.
fn element(verb: &str, right: bool, prose_ok: bool, rest: &str) -> Result<Line, String> {
    let Some((n, tail)) = element_id(rest) else {
        return Err(if prose_ok {
            prose()
        } else {
            format!("{verb} needs #N (an element id from the table)")
        });
    };
    if !(1..=100_000).contains(&n) {
        return Err(format!("no element #{n} in the table"));
    }
    match verb {
        "point" => {
            let label = label(tail)?;
            Ok(Line::Show(Mark::PointElement { n, label }))
        }
        "type" => {
            let tail = tail.strip_prefix(':').map_or(tail, str::trim);
            if !is_quote(tail.chars().next()) {
                return Err("type #N needs quoted text".into());
            }
            after_quote(tail)?;
            Ok(Line::TypeElement {
                n,
                text: typed(unquote(tail))?,
            })
        }
        _ if right || !tail.is_empty() => Err(format!("{verb} #N takes no options")),
        "focus" => Ok(Line::FocusElement { n }),
        _ => Ok(Line::PressElement { n }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_demo_script_and_elements() {
        assert_eq!(parse("move 640 360").unwrap(), Line::Move { x: 640, y: 360 });
        assert_eq!(
            parse("click 640 360 right x2").unwrap(),
            Line::Click {
                x: 640,
                y: 360,
                button: Button::Right,
                count: 2
            }
        );
        assert_eq!(
            parse(r#"type "hello \"you\"\n""#).unwrap(),
            Line::Type {
                text: "hello \"you\"\n".into()
            }
        );
        assert_eq!(
            parse("press cmd+Space").unwrap(),
            Line::Press {
                keys: vec!["cmd".into(), "space".into()]
            }
        );
        assert_eq!(parse("press #3").unwrap(), Line::PressElement { n: 3 });
        assert_eq!(parse("click #3").unwrap(), Line::PressElement { n: 3 });
        assert_eq!(
            parse(r#"type #2 "Jev""#).unwrap(),
            Line::TypeElement {
                n: 2,
                text: "Jev".into()
            }
        );
        assert_eq!(parse("focus #9").unwrap(), Line::FocusElement { n: 9 });
        assert_eq!(
            parse(r#"say "This is a dry run.""#).unwrap(),
            Line::NoInput { verb: "say".into() }
        );
        assert_eq!(parse("drag 1 2 3 4").unwrap().point(), Some((1, 2)));
        assert_eq!(parse("hold Control").unwrap(), Line::Hold { key: "control".into() });
        assert_eq!(
            parse("hold mouse").unwrap(),
            Line::Hold {
                key: "mouse_left".into()
            }
        );
        assert_eq!(
            parse("hold mouse right").unwrap(),
            Line::Hold {
                key: "mouse_right".into()
            }
        );
        assert_eq!(
            parse("release mouse").unwrap(),
            Line::Release {
                key: "mouse_left".into()
            }
        );
        assert_eq!(parse("release all").unwrap(), Line::Release { key: "all".into() });
        assert!(parse("hold mouse sideways").is_err());
    }

    /// Lines the Python parser accepts and sends on unchanged.
    #[test]
    fn reads_lines_as_models_write_them() {
        let click = |x, y, button| Line::Click { x, y, button, count: 1 };
        assert_eq!(parse("CLICK 10, 20").unwrap(), click(10, 20, Button::Left));
        assert_eq!(parse("click 10.6 20.5").unwrap(), click(11, 20, Button::Left)); // half to even
        assert_eq!(parse("right_click 3 4").unwrap(), click(3, 4, Button::Right));
        assert_eq!(parse("double_click 3 4").unwrap(), Line::Double { x: 3, y: 4 });
        assert_eq!(parse("hover 3 4").unwrap(), Line::Move { x: 3, y: 4 });
        assert_eq!(parse("sleep 250 ms").unwrap(), Line::Wait { ms: 250 });
        for (line, keys) in [
            ("hotkey ctrl + t", ["control", "t"]),
            ("press ctrl+Enter", ["control", "return"]),
            ("press cmd++", ["cmd", "+"]),
            ("press cmd+,", ["cmd", ","]),
        ] {
            assert_eq!(
                parse(line).unwrap(),
                Line::Press {
                    keys: keys.map(String::from).into()
                },
                "{line}"
            );
        }
        for (line, text) in [
            ("type hello", "hello"),
            ("write 'hi'", "hi"),
            (r#"type: "a""#, "a"),
            (r#"type "it\'s""#, "it's"),
            (r#"type "C:\dir""#, r"C:\dir"),
            ("type 'don't stop'", "don't stop"),
            (r#"type hello "world""#, r#"hello "world""#),
        ] {
            assert_eq!(parse(line).unwrap(), Line::Type { text: text.into() }, "{line}");
        }
    }

    /// The brain refuses words after a quoted argument and ignores capitalised
    /// sentences; before, these typed the quotes and the words, or pressed Enter.
    #[test]
    fn refuses_what_the_brain_refuses_or_ignores() {
        for bad in [
            r#"type "a" b"#,
            r#"type "hunter2" and press return"#,
            "type 'it's",
            r#"say "done" now"#,
            r#"open "Safari" please"#,
            r#"type #2 "a" "b""#,
            "Press Enter to search.",
            "Type the query into the box",
            "press return to submit",
            "press cmd+t now",
            "press foo",
            "hold shift while selecting",
            "move 10 20 then click",
            "move -1 5",
            "wait 500 then press",
            "arrow 5 5 5 5",
            r#"open "ftp://example.com""#,
            r#"open "https://user@example.com""#,
            "task done +5",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
        assert_eq!(normalize_key("Ctrl").as_deref(), Some("control"));
        assert_eq!(normalize_key("insert"), None);
    }

    #[test]
    fn parses_open() {
        let open = parse(r#"open "Notepad""#).unwrap();
        assert_eq!(
            open,
            Line::Open {
                target: "Notepad".into()
            }
        );
        assert!(open.posts_input(), "open acts, so the mode gate applies");
    }

    /// T3.4: the v1 ink lines the brain sends to clients without `draw`
    /// were rejected as unknown verbs (bad_command in every Guide session).
    #[test]
    fn accepts_the_v1_ink_lines_without_input() {
        for (line, verb) in [
            ("circle 128 160 31", "circle"),
            ("arrow 1 1 384 320", "arrow"),
            ("highlight 12 16 38 32", "highlight"),
            ("clear", "clear"),
            ("ink circle 100, 200, 30", "circle"),
            ("Circle 10 20 5", "circle"),
            ("ink clear", "clear"),
        ] {
            let parsed = parse(line).unwrap_or_else(|e| panic!("{line}: {e}"));
            let Line::Show(mark) = &parsed else {
                panic!("{line}: {parsed:?}");
            };
            assert_eq!(mark.verb(), verb, "{line}");
            assert!(!parsed.posts_input(), "{line} posts nothing");
        }
        // B-R5: what each shows, in frame pixels, for the overlay.
        for (line, mark) in [
            ("circle 128 160 31", Mark::Circle { x: 128, y: 160, r: 31 }),
            (
                "arrow 1 1 384 320",
                Mark::Arrow {
                    x1: 1,
                    y1: 1,
                    x2: 384,
                    y2: 320,
                },
            ),
            (
                "highlight 12 16 38 32",
                Mark::Highlight {
                    x: 12,
                    y: 16,
                    w: 38,
                    h: 32,
                },
            ),
            ("ink circle 100, 200, 30", Mark::Circle { x: 100, y: 200, r: 30 }),
            ("clear", Mark::Clear),
            (
                r#"point 40 50 "Save""#,
                Mark::Point {
                    x: 40,
                    y: 50,
                    label: "Save".into(),
                },
            ),
            (
                "point 40.5 50",
                Mark::Point {
                    x: 40,
                    y: 50,
                    label: String::new(),
                },
            ),
            (
                r#"point #7 "here""#,
                Mark::PointElement {
                    n: 7,
                    label: "here".into(),
                },
            ),
        ] {
            assert_eq!(parse(line), Ok(Line::Show(mark)), "{line}");
        }
        // The pointer lane's instruction shows nothing: no point to draw.
        assert_eq!(
            parse(r#"point "Click Apply""#),
            Ok(Line::NoInput { verb: "point".into() })
        );
        for bad in [
            "circle 1 2",
            "circle 1 2 0",
            "circle 1 2 3 \"label\"",
            "arrow 1 2 3",
            "highlight 1 2 0 4",
            "highlight 1 2 3 4 color=red",
            "clear all",
            "ink box 1 2 3 4",
            "ink",
            "circle 1e3 2 3",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn rejects_malformed_lines() {
        for bad in [
            "",
            "click",
            "click 1",
            "click 1 2 sideways",
            "click 1 2 x9",
            "click 1e3 2",
            "click1 2",
            r#"type "cut off"#,
            r#"type """#,
            "press",
            "press a++b",
            "press +",
            "focus 3",
            "press #0",
            "press #3 x2",
            "right_click #3",
            "type #2 hello",
            "hold mouse sideways",
            "wait 99999",
            "scroll 0 0 0 2147483648",
            r#"open """#,
            "open \"a\nb\"",
            "rm -rf /",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
        let long = format!("type \"{}\"", "a".repeat(MAX_TYPE_CHARS + 1));
        assert!(parse(&long).is_err());
    }
}
