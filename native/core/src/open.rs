//! `open "name"` on the Windows and Linux clients: which app, folder or link
//! a name means, and the checks that run on what it resolved to before
//! anything launches.
//!
//! The rules mirror the macOS client's (macos/Sources/SkyDiveCore/Commands/OpenTarget.swift):
//!
//! 1. A path is only ever a folder: `/x`, `~`, `~/x` (and `C:\x`, `~\x` on
//!    Windows). A relative path, `~user` or a network path is no match.
//! 2. "<name> folder" is only a folder; "<name> app", "<name> application",
//!    "<name>.app" (and "<name>.exe" on Windows) only an app.
//! 3. An app named exactly that (case-insensitive) wins: the first one listed
//!    by its own name (a Start Menu shortcut or App Paths program, a
//!    `.desktop` file's Name), then the one app with that other name (its
//!    program, desktop id or generic name: "web browser" with one browser).
//!    "open Music" is a Music app when there is one, not the Music folder.
//! 4. A well-known user folder ("downloads", "music" with no Music app).
//! 5. The one app whose name words start with the spoken words, or whose
//!    initials they are ("chrome" is Google Chrome, "vs code" is Visual
//!    Studio Code), with at least 3 letters spoken. Two or more such apps is
//!    no match (`open_not_found`): the brain hands that request to the model.
//!
//! Links are http, https and mailto only, as the brain already checks.
//!
//! Pure: the platform crates list the apps (Start Menu shortcuts and App
//! Paths on Windows, `.desktop` files on Linux) and folders, and launch;
//! nothing here touches the OS.

use crate::lines;

/// As the macOS client (Executor.ownAppRefusal): never SkyDive itself.
pub const OWN_APP: &str = "own_window: that would reach SkyDive itself, not the app";
/// As the brain and the macOS client (never_touch.REFUSAL, NeverTouchList.refusal).
pub const NEVER_TOUCH: &str = "never_touch: that would reach an app the user marked never touch";

/// One app `open` can launch.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct AppEntry {
    /// The name people see: a Start Menu shortcut's or App Paths program's
    /// name, a `.desktop` file's Name. An exact match on it wins (rule 3).
    pub name: String,
    /// Other names of the same program: its file name without extension,
    /// the desktop id, Exec's program.
    pub aliases: Vec<String>,
    /// What kind of app it is (a `.desktop` GenericName: "Web Browser").
    /// Matches only when one app has it; never names the program for the
    /// Private-mode target check.
    pub generic: Vec<String>,
    /// What the launcher runs: a shortcut or program path (Windows), a
    /// desktop id (Linux). Opaque here.
    pub launch: String,
    /// The program's full path when known: the same program listed twice
    /// (a shortcut and App Paths) is one app.
    pub program: Option<String>,
}

impl AppEntry {
    pub fn new(name: &str, launch: &str) -> Self {
        AppEntry {
            name: name.into(),
            launch: launch.into(),
            ..Default::default()
        }
    }

    /// The program's file name (`KeePass.exe`), from a Windows or Unix path.
    pub fn program_file(&self) -> Option<&str> {
        let p = self.program.as_deref()?;
        p.rsplit(['/', '\\']).next().filter(|f| !f.is_empty())
    }

    /// The program's file name without its extension (`KeePass`).
    pub fn program_stem(&self) -> Option<&str> {
        let f = self.program_file()?;
        Some(match f.rfind('.') {
            Some(i) if i > 0 => &f[..i],
            _ => f,
        })
    }

    /// The names that say which program this is: the Private-mode target
    /// check and the own-app check go by these.
    pub fn identity(&self) -> Vec<&str> {
        let mut out = vec![self.name.as_str()];
        out.extend(self.aliases.iter().map(String::as_str));
        out.extend(self.program_stem());
        out.extend(self.program_file());
        out
    }

    /// Every name the app answers to: never-touch checks all of them.
    pub fn all_names(&self) -> Vec<&str> {
        let mut out = self.identity();
        out.extend(self.generic.iter().map(String::as_str));
        out
    }

    /// The same program listed twice counts once, and so do two listings
    /// of the same name whose program is not known (one shortcut in both
    /// Start Menus): the first of them opens, as for an exact name.
    pub fn key(&self) -> String {
        match &self.program {
            Some(p) => format!("program:{}", p.to_lowercase()),
            None => format!("name:{}", collapse(&self.name)),
        }
    }
}

/// A spoken folder name ("downloads") and where that folder is.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct KnownFolder {
    pub name: String,
    pub path: String,
}

impl KnownFolder {
    pub fn new(name: &str, path: &str) -> Self {
        KnownFolder {
            name: name.into(),
            path: path.into(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PathStyle {
    Unix,
    Windows,
}

/// What a platform found to open names against, read for each `open` line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Catalog {
    pub home: String,
    pub style: PathStyle,
    /// In precedence order: the first app with the exact name wins.
    pub apps: Vec<AppEntry>,
    pub folders: Vec<KnownFolder>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OpenTarget {
    App(AppEntry),
    Folder(String),
    /// A checked http, https or mailto link.
    Link(String),
}

impl OpenTarget {
    /// `observed.open`, as the macOS client: what kind of thing opened,
    /// never another app's name.
    pub fn kind(&self) -> &'static str {
        match self {
            OpenTarget::App(_) => "app",
            OpenTarget::Folder(_) => "folder",
            OpenTarget::Link(url) if url.trim().to_ascii_lowercase().starts_with("mailto:") => "draft",
            OpenTarget::Link(_) => "url",
        }
    }
}

/// A link (`Ok(Some)`), a name to resolve (`Ok(None)`), or a refused link:
/// `open_scheme_refused` or `open_invalid_url`. A refused scheme never falls
/// through to an app lookup.
pub fn link(name: &str) -> Result<Option<String>, &'static str> {
    if lines::link_scheme(name).is_none() {
        return Ok(None);
    }
    match lines::link_error(name) {
        Some(e) => Err(e),
        None => Ok(Some(name.trim().to_string())),
    }
}

/// The folder an explicit path names, lexically normalized: Some(None) for
/// a path that is refused (relative, `~user`, a network path), None for a
/// name that is not a path.
fn explicit_path(n: &str, home: &str, style: PathStyle) -> Option<Option<String>> {
    match style {
        PathStyle::Unix => {
            if !(n.starts_with('/') || n.starts_with('~') || n.contains('/')) {
                return None;
            }
            let raw = if n.starts_with('/') {
                n.to_string()
            } else if n == "~" || n.starts_with("~/") {
                format!("{home}{}", &n[1..])
            } else {
                return Some(None); // ~user or a relative path
            };
            Some(normalize(&raw, '/'))
        }
        PathStyle::Windows => {
            let b = n.as_bytes();
            let drive = b.len() >= 2 && b[0].is_ascii_alphabetic() && b[1] == b':';
            if !(drive || n.starts_with('~') || n.contains(['\\', '/'])) {
                return None;
            }
            let raw = if drive && b.len() >= 3 && matches!(b[2], b'\\' | b'/') {
                n.to_string()
            } else if n == "~" || n.starts_with("~\\") || n.starts_with("~/") {
                format!("{home}{}", &n[1..])
            } else {
                // `C:x` (relative to a drive's current folder), `\\server`
                // (a network share: never reached by a spoken name), relative.
                return Some(None);
            };
            Some(normalize(&raw.replace('/', "\\"), '\\'))
        }
    }
}

/// `.` and `..` resolved without touching the disk (NSString.standardizingPath
/// on macOS). None when `..` climbs above the root.
fn normalize(path: &str, sep: char) -> Option<String> {
    let (root, rest) = if sep == '\\' {
        let drive = path.get(..2).filter(|d| d.ends_with(':'))?;
        (format!("{}\\", drive.to_ascii_uppercase()), &path[2..])
    } else {
        ("/".to_string(), path)
    };
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split(sep) {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop()?;
            }
            p => parts.push(p),
        }
    }
    Some(root + &parts.join(&sep.to_string()))
}

fn collapse(s: &str) -> String {
    s.to_lowercase().split_whitespace().collect::<Vec<_>>().join(" ")
}

fn strip<'a>(s: &'a str, suffixes: &[&str]) -> Option<&'a str> {
    suffixes.iter().find_map(|suffix| s.strip_suffix(suffix)).map(str::trim)
}

/// A name's words: split on spaces, `-`, `.` and `_`.
pub fn words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| c.is_whitespace() || matches!(c, '-' | '.' | '_'))
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// The spoken words match consecutive words of the name: each is the start
/// of one word ("chrome", "studio code"), or the initials of two or more
/// ("vs" is Visual Studio). As OpenTarget.wordPrefix on macOS.
pub fn word_prefix(query: &[String], name: &[String]) -> bool {
    fn from(query: &[String], name: &[String], qi: usize, wi: usize) -> bool {
        if qi == query.len() {
            return true;
        }
        if wi >= name.len() {
            return false;
        }
        let w = &query[qi];
        if name[wi].starts_with(w.as_str()) && from(query, name, qi + 1, wi + 1) {
            return true;
        }
        let n = w.chars().count();
        let end = wi + n;
        n >= 2
            && end <= name.len()
            && w.chars().zip(&name[wi..end]).all(|(c, word)| word.starts_with(c))
            && from(query, name, qi + 1, end)
    }
    !query.is_empty() && (0..name.len()).any(|wi| from(query, name, 0, wi))
}

/// What `name` opens (see the module rules), or None (`open_not_found`).
/// Links are not resolved here (see [`link`]).
///
/// - `is_folder`: true for an existing folder (not a file).
/// - `describe`: an app with what its listing left out filled in (a
///   shortcut's program), read only for apps the name matched.
pub fn resolve(
    name: &str,
    cat: &Catalog,
    is_folder: &dyn Fn(&str) -> bool,
    describe: &dyn Fn(&AppEntry) -> AppEntry,
) -> Option<OpenTarget> {
    let n = name.trim();
    if n.is_empty() || n.contains('\0') {
        return None;
    }
    if let Some(path) = explicit_path(n, &cat.home, cat.style) {
        return path.filter(|p| is_folder(p)).map(OpenTarget::Folder);
    }
    let lowered = collapse(n);
    let mut q = lowered.as_str();
    let (mut want_folder, mut want_app) = (true, true);
    let app_suffixes: &[&str] = match cat.style {
        PathStyle::Windows => &[" application", " app", ".app", ".exe"],
        PathStyle::Unix => &[" application", " app", ".app"],
    };
    if let Some(base) = strip(q, &[" folder"]) {
        (q, want_app) = (base, false);
    } else if let Some(base) = strip(q, app_suffixes) {
        (q, want_folder) = (base, false);
    }
    if q.is_empty() {
        return None;
    }
    let folder = cat
        .folders
        .iter()
        .find(|f| f.name == q)
        .map(|f| f.path.clone())
        .filter(|p| is_folder(p));
    if !want_app {
        return folder.map(OpenTarget::Folder);
    }

    // Exact: the first app by its own name, then the one app by another name.
    if let Some(app) = cat.apps.iter().find(|a| collapse(&a.name) == q) {
        return Some(OpenTarget::App(describe(app)));
    }
    let exact_other = |a: &AppEntry| a.aliases.iter().chain(&a.generic).any(|x| collapse(x) == q);
    if let Some(app) = unique(cat.apps.iter().filter(|a| exact_other(a)), describe) {
        return Some(OpenTarget::App(app));
    }

    if want_folder && let Some(folder) = folder {
        return Some(OpenTarget::Folder(folder));
    }

    // Close: the only app whose name words start with the spoken words.
    let query = words(q);
    if query.concat().chars().count() < 3 {
        return None;
    }
    let close = |a: &AppEntry| {
        std::iter::once(&a.name)
            .chain(&a.aliases)
            .chain(&a.generic)
            .any(|x| word_prefix(&query, &words(x)))
    };
    unique(cat.apps.iter().filter(|a| close(a)), describe).map(OpenTarget::App)
}

/// The one program among `hits` (described first, so a shortcut and its
/// program count once), else None.
fn unique<'a>(hits: impl Iterator<Item = &'a AppEntry>, describe: &dyn Fn(&AppEntry) -> AppEntry) -> Option<AppEntry> {
    let mut found: Option<AppEntry> = None;
    for hit in hits {
        let hit = describe(hit);
        match &found {
            None => found = Some(hit),
            Some(first) if first.key() == hit.key() => {}
            Some(_) => return None,
        }
    }
    found
}

/// Apps the user marked never touch (`session.created.never_touch`): names
/// or bundle ids, as the brain matches them (engine/skydive/policy/never_touch.py).
/// A name matches an app name that holds it as whole words ("Outlook"
/// matches "Microsoft Outlook", "Mail" does not match "Mailplane"); an id
/// (`com.example.bank`, `keepass.exe`) matches only itself.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct NeverTouch {
    /// The entries as given (trimmed, blanks dropped).
    entries: Vec<String>,
    ids: Vec<String>,
    names: Vec<String>,
}

fn nt_norm(s: &str) -> String {
    let lower = s.to_lowercase();
    let t = lower.trim();
    let t = t.strip_suffix(".app").unwrap_or(t);
    t.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn is_id(entry: &str) -> bool {
    let e = entry.trim();
    e.contains('.') && !e.contains(' ') && !e.to_lowercase().ends_with(".app")
}

fn word_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

impl NeverTouch {
    pub fn new<S: AsRef<str>>(entries: &[S]) -> Self {
        let mut nt = NeverTouch::default();
        for e in entries.iter().map(|e| e.as_ref().trim()).filter(|e| !e.is_empty()) {
            nt.entries.push(e.to_string());
            if is_id(e) {
                nt.ids.push(e.to_lowercase());
            } else {
                let n = nt_norm(e);
                if !n.is_empty() {
                    nt.names.push(n);
                }
            }
        }
        nt
    }

    pub fn is_empty(&self) -> bool {
        self.ids.is_empty() && self.names.is_empty()
    }

    /// The entries as the brain sent them, trimmed (crate::never_touch
    /// applies each one as `--private` would name an app, too).
    pub fn entries(&self) -> &[String] {
        &self.entries
    }

    pub fn matches(&self, app: &str) -> bool {
        let app = app.trim();
        if app.is_empty() || self.is_empty() {
            return false;
        }
        if self.ids.contains(&app.to_lowercase()) {
            return true;
        }
        let hay = nt_norm(app);
        self.names.iter().any(|needle| {
            hay.match_indices(needle.as_str()).any(|(i, m)| {
                let before = hay[..i].chars().next_back();
                let after = hay[i + m.len()..].chars().next();
                !before.is_some_and(word_char) && !after.is_some_and(word_char)
            })
        })
    }

    pub fn matches_any<'a>(&self, names: impl IntoIterator<Item = &'a str>) -> bool {
        names.into_iter().any(|n| self.matches(n))
    }
}

fn app_norm(s: &str) -> String {
    let lower = s.trim().to_lowercase();
    lower.strip_suffix(".exe").unwrap_or(&lower).to_string()
}

/// Whether `app` is SkyDive itself: this client's own program (`own`), or
/// an app named SkyDive (`skydive`, `skydive-windows`, `SkyDive Brain`).
pub fn is_own_app(app: &AppEntry, own: Option<&str>) -> bool {
    if let (Some(p), Some(own)) = (&app.program, own)
        && p.eq_ignore_ascii_case(own)
    {
        return true;
    }
    app.identity().iter().any(|n| {
        let n = app_norm(n);
        n == "skydive" || n.starts_with("skydive-") || n.starts_with("skydive ")
    })
}

/// Whether `app` is the Private-mode target: one of its names is one the
/// target answers to (`--private NAME`, its process and executable names).
/// A generic name ("Text Editor") never counts.
pub fn is_target_app(app: &AppEntry, target_names: &[String]) -> bool {
    let wanted: Vec<String> = target_names
        .iter()
        .map(|n| app_norm(n))
        .filter(|n| !n.is_empty())
        .collect();
    let mut names: Vec<String> = app.identity().iter().map(|n| app_norm(n)).collect();
    names.extend(app.program.iter().map(|p| app_norm(p)));
    names.iter().any(|n| wanted.contains(n))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app(name: &str) -> AppEntry {
        AppEntry::new(name, &format!("/apps/{name}"))
    }

    fn unix(apps: Vec<AppEntry>) -> Catalog {
        Catalog {
            home: "/home/u".into(),
            style: PathStyle::Unix,
            apps,
            folders: vec![
                KnownFolder::new("home", "/home/u"),
                KnownFolder::new("downloads", "/home/u/Downloads"),
                KnownFolder::new("music", "/home/u/Music"),
                KnownFolder::new("documents", "/home/u/Documents"),
            ],
        }
    }

    fn folders(p: &str) -> bool {
        matches!(
            p,
            "/home/u" | "/home/u/Downloads" | "/home/u/Music" | "/home/u/Documents" | "/tmp" | "/home/u/Projects"
        ) || p.starts_with("C:\\Users\\example")
    }

    fn same(a: &AppEntry) -> AppEntry {
        a.clone()
    }

    fn open(name: &str, cat: &Catalog) -> Option<OpenTarget> {
        resolve(name, cat, &folders, &same)
    }

    fn opened_app(name: &str, cat: &Catalog) -> Option<String> {
        match open(name, cat) {
            Some(OpenTarget::App(a)) => Some(a.name),
            _ => None,
        }
    }

    #[test]
    fn an_explicit_path_is_only_ever_a_folder() {
        let cat = unix(vec![app("tmp")]);
        assert_eq!(open("/tmp", &cat), Some(OpenTarget::Folder("/tmp".into())));
        assert_eq!(open("~", &cat), Some(OpenTarget::Folder("/home/u".into())));
        assert_eq!(
            open("~/Projects/../Downloads/.", &cat),
            Some(OpenTarget::Folder("/home/u/Downloads".into()))
        );
        // A path that is not a folder is no match, never an app of that name.
        assert_eq!(open("/apps/tmp", &cat), None);
        for refused in ["~root", "Projects/x", "./tmp", "/.."] {
            assert_eq!(open(refused, &cat), None, "{refused}");
        }
    }

    #[test]
    fn windows_paths_are_folders_and_network_paths_are_refused() {
        let cat = Catalog {
            home: "C:\\Users\\example".into(),
            style: PathStyle::Windows,
            apps: vec![],
            folders: vec![],
        };
        assert_eq!(
            open("c:/Users/example/Downloads", &cat),
            Some(OpenTarget::Folder("C:\\Users\\example\\Downloads".into()))
        );
        assert_eq!(
            open("~\\Documents", &cat),
            Some(OpenTarget::Folder("C:\\Users\\example\\Documents".into()))
        );
        assert_eq!(
            open("C:\\Users\\example\\x\\..", &cat),
            Some(OpenTarget::Folder("C:\\Users\\example".into()))
        );
        for refused in ["\\\\server\\share", "C:Users", "Users\\u", "~bob"] {
            assert_eq!(open(refused, &cat), None, "{refused}");
        }
    }

    #[test]
    fn folder_and_app_suffixes_pick_the_kind() {
        let cat = unix(vec![app("Music"), app("Downloads Helper")]);
        assert_eq!(
            open("Music", &cat),
            Some(OpenTarget::App(app("Music"))),
            "an app beats a folder"
        );
        assert_eq!(
            open("music folder", &cat),
            Some(OpenTarget::Folder("/home/u/Music".into()))
        );
        assert_eq!(
            open("Music  Folder", &cat),
            Some(OpenTarget::Folder("/home/u/Music".into()))
        );
        assert_eq!(open("projects folder", &cat), None, "only well-known folders by name");
        assert_eq!(
            open("downloads app", &cat),
            Some(OpenTarget::App(app("Downloads Helper")))
        );
        assert_eq!(open("documents app", &cat), None, "an app suffix never opens a folder");
        assert_eq!(open("folder", &cat), None);
        let win = Catalog {
            style: PathStyle::Windows,
            ..unix(vec![app("Notepad")])
        };
        assert_eq!(opened_app("notepad.exe", &win).as_deref(), Some("Notepad"));
        assert_eq!(opened_app("notepad.exe", &unix(vec![app("Notepad")])), None);
    }

    #[test]
    fn an_exact_app_name_wins_then_the_first_listed() {
        let mut second = app("Notes");
        second.launch = "/other/Notes".into();
        let cat = unix(vec![app("Notes Pro"), app("Notes"), second]);
        assert_eq!(open("notes", &cat), Some(OpenTarget::App(app("Notes"))));
        // A name the app answers to by another name, when only one does.
        let mut code = app("Visual Studio Code");
        code.aliases = vec!["code".into()];
        let mut ff = app("Firefox");
        ff.generic = vec!["Web Browser".into()];
        let cat = unix(vec![code, ff.clone()]);
        assert_eq!(opened_app("Code", &cat).as_deref(), Some("Visual Studio Code"));
        assert_eq!(opened_app("web browser", &cat).as_deref(), Some("Firefox"));
        let mut chromium = app("Chromium");
        chromium.generic = vec!["Web Browser".into()];
        let cat = unix(vec![ff, chromium]);
        assert_eq!(open("web browser", &cat), None, "two browsers: ask the model");
    }

    #[test]
    fn a_known_folder_comes_after_exact_apps_and_before_loose_ones() {
        let cat = unix(vec![app("Downloader Deluxe")]);
        assert_eq!(
            open("Downloads", &cat),
            Some(OpenTarget::Folder("/home/u/Downloads".into()))
        );
        assert_eq!(open("home", &cat), Some(OpenTarget::Folder("/home/u".into())));
        // A folder that does not exist is not opened.
        let mut cat = unix(vec![]);
        cat.folders.push(KnownFolder::new("pictures", "/home/u/Pictures"));
        assert_eq!(open("pictures", &cat), None);
    }

    #[test]
    fn a_unique_loose_match_by_word_start_or_initials() {
        let mut chrome = app("Google Chrome");
        chrome.program = Some("C:\\Program Files\\Google\\Chrome\\chrome.exe".into());
        let cat = unix(vec![chrome, app("Visual Studio Code"), app("LibreOffice Writer")]);
        assert_eq!(opened_app("chrome", &cat).as_deref(), Some("Google Chrome"));
        assert_eq!(opened_app("vs code", &cat).as_deref(), Some("Visual Studio Code"));
        assert_eq!(opened_app("studio code", &cat).as_deref(), Some("Visual Studio Code"));
        assert_eq!(opened_app("writer", &cat).as_deref(), Some("LibreOffice Writer"));
        assert_eq!(opened_app("vsc", &cat).as_deref(), Some("Visual Studio Code"));
        // Fewer than 3 letters is never a loose match.
        assert_eq!(open("go", &cat), None);
        assert_eq!(open("vs", &cat), None);
        // A word in the middle of a name word does not count.
        assert_eq!(open("rome", &cat), None);
    }

    #[test]
    fn two_loose_matches_are_no_match() {
        let cat = unix(vec![app("Google Chrome"), app("Google Earth")]);
        assert_eq!(open("google", &cat), None);
        assert_eq!(opened_app("google earth", &cat).as_deref(), Some("Google Earth"));
        // The same program listed twice (a shortcut and App Paths) is one app.
        let mut lnk = app("Google Chrome");
        lnk.program = Some("C:\\Chrome\\chrome.exe".into());
        let mut paths = app("chrome");
        paths.program = Some("c:\\chrome\\CHROME.EXE".into());
        let cat = unix(vec![lnk, paths]);
        assert_eq!(opened_app("chro", &cat).as_deref(), Some("Google Chrome"));
    }

    #[test]
    fn describe_merges_a_shortcut_with_its_program_before_counting() {
        let lnk = AppEntry::new("Google Chrome", "C:\\Start\\Google Chrome.lnk");
        let mut paths = app("chrome");
        paths.program = Some("C:\\Chrome\\chrome.exe".into());
        let cat = unix(vec![lnk, paths]);
        assert_eq!(open("chro", &cat), None, "without the shortcut's program: two apps");
        let fill = |a: &AppEntry| {
            let mut a = a.clone();
            if a.launch.ends_with(".lnk") {
                a.program = Some("C:\\Chrome\\chrome.exe".into());
            }
            a
        };
        match resolve("chro", &cat, &folders, &fill) {
            Some(OpenTarget::App(a)) => assert_eq!(a.program.as_deref(), Some("C:\\Chrome\\chrome.exe")),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn empty_and_odd_names_are_no_match() {
        let cat = unix(vec![app("Notes")]);
        for name in ["", "   ", "no\0tes", " app", "nothing here"] {
            assert_eq!(open(name, &cat), None, "{name:?}");
        }
    }

    #[test]
    fn links_are_web_and_mail_only() {
        assert_eq!(link("Notes"), Ok(None));
        assert_eq!(link("C:\\Users"), Ok(None), "a drive path is not a scheme");
        assert_eq!(link("https://example.com/a"), Ok(Some("https://example.com/a".into())));
        assert_eq!(link(" mailto:a@example.com "), Ok(Some("mailto:a@example.com".into())));
        for refused in [
            "file:///etc/passwd",
            "javascript:alert(1)",
            "ms-settings:display",
            "ftp://x.org",
        ] {
            assert_eq!(
                link(refused).unwrap_err().split(':').next(),
                Some("open_scheme_refused")
            );
        }
        for invalid in [
            "https://user@example.com",
            "https://exa mple.com",
            "mailto:a@example.com?cc=b@example.org",
        ] {
            assert_eq!(link(invalid).unwrap_err().split(':').next(), Some("open_invalid_url"));
        }
        assert_eq!(OpenTarget::Link("mailto:a@example.com".into()).kind(), "draft");
        assert_eq!(OpenTarget::Link("https://b.c".into()).kind(), "url");
    }

    #[test]
    fn never_touch_matches_whole_words_and_exact_ids() {
        let nt = NeverTouch::new(&["1Password", "Outlook", "com.example.bank", "KeePass.exe", "Mail"]);
        assert!(nt.matches("1Password 7"));
        assert!(nt.matches("Microsoft Outlook"));
        assert!(nt.matches("com.example.bank"));
        assert!(nt.matches("keepass.exe"));
        assert!(!nt.matches("KeePass"), "an id matches only itself");
        assert!(!nt.matches("Mailplane"));
        assert!(!nt.matches("com.example.bank.helper"));
        assert!(nt.matches_any(["Firefox", "Mail"]));
        assert!(NeverTouch::new::<&str>(&[]).is_empty());
        assert!(!NeverTouch::new(&["  "]).matches("anything"));
    }

    #[test]
    fn own_app_and_target_checks_go_by_the_program() {
        let mut me = app("Assistant");
        me.program = Some("C:\\SkyDive\\skydive-windows.exe".into());
        assert!(is_own_app(&me, None), "by its program's name");
        let mut renamed = app("Helper");
        renamed.program = Some("/opt/x/helper".into());
        assert!(is_own_app(&renamed, Some("/opt/x/helper")), "by this client's own path");
        assert!(is_own_app(&app("SkyDive"), None));
        assert!(!is_own_app(&app("Skype"), Some("/opt/x/helper")));

        let mut gedit = app("Text Editor");
        gedit.aliases = vec!["org.gnome.gedit".into(), "gedit".into()];
        gedit.generic = vec!["Notes".into()];
        assert!(is_target_app(&gedit, &["pid:42".into(), "gedit".into()]));
        assert!(!is_target_app(&gedit, &["notes".into()]), "a generic name never counts");
        let mut np = app("Notepad");
        np.program = Some("C:\\Windows\\notepad.exe".into());
        assert!(is_target_app(&np, &["notepad.exe".into()]));
        assert!(is_target_app(&np, &["c:\\windows\\NOTEPAD.EXE".into()]));
        assert!(!is_target_app(&np, &["wordpad".into()]));
    }

    #[test]
    fn word_prefix_matches_as_on_macos() {
        let w = |s: &str| words(s);
        assert!(word_prefix(&w("chrome"), &w("Google Chrome")));
        assert!(word_prefix(&w("vs code"), &w("Visual Studio Code")));
        assert!(word_prefix(&w("vsc"), &w("Visual Studio Code")));
        assert!(!word_prefix(&w("code studio"), &w("Visual Studio Code")));
        assert!(!word_prefix(&w(""), &w("Visual Studio Code")));
        assert!(word_prefix(&w("gedit"), &w("org.gnome.gedit")));
    }
}
