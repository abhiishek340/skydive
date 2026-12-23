//! `open` on Linux: the apps, folders and links a name can mean, and how
//! they launch. Pure Rust over std::fs and std::process, so all of it is
//! tested on any OS with a fake spawner and temp folders.
//!
//! - Apps: `.desktop` files under `$XDG_DATA_HOME/applications` (default
//!   `~/.local/share`) and each `$XDG_DATA_DIRS/applications` (default
//!   `/usr/local/share:/usr/share`), the first file of a desktop id winning
//!   (a user's copy hides the system's). Only `Type=Application`; NoDisplay
//!   and Hidden entries are skipped. Name is the app's name; the desktop id,
//!   its last dotted part and Exec's program are other names; GenericName
//!   ("Web Browser") matches when one app has it.
//! - Folders: the XDG user dirs from `~/.config/user-dirs.dirs` (what
//!   `xdg-user-dir` reads), the English defaults otherwise.
//! - Launch, always argv and never a shell: `gtk-launch <desktop id>`, or,
//!   without gtk-launch, the entry's Exec with its field codes removed.
//!   Folders and links: `xdg-open <path or link>`. The user's words never
//!   reach a command line: an app launches by its desktop id, a folder by
//!   the path it resolved to, a link only once checked (http, https, mailto).
//! - Focus: Linux has no common way to open a window without focus. Without
//!   `front`, the launch drops XDG_ACTIVATION_TOKEN and DESKTOP_STARTUP_ID so
//!   a compositor with focus-stealing prevention may keep the user's window
//!   in front; many desktops focus the new window anyway.

use std::path::{Path, PathBuf};
use std::time::Duration;

use skydive_client_core::backend::Opener;
use skydive_client_core::open::{self, AppEntry, Catalog, KnownFolder, OpenTarget, PathStyle};
use skydive_client_core::privacy::TargetBinding;

/// The keys of one `[Desktop Entry]` group the opener reads.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct DesktopEntry {
    pub name: String,
    pub generic: Option<String>,
    pub exec: Option<String>,
    pub app: bool,
    pub no_display: bool,
    pub hidden: bool,
}

/// A desktop file string value with its escapes (`\s`, `\n`, `\t`, `\r`, `\\`) decoded.
fn unescape_value(v: &str) -> String {
    let mut out = String::with_capacity(v.len());
    let mut chars = v.chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('s') => out.push(' '),
            Some('n') => out.push('\n'),
            Some('t') => out.push('\t'),
            Some('r') => out.push('\r'),
            Some('\\') => out.push('\\'),
            Some(other) => {
                out.push('\\');
                out.push(other);
            }
            None => out.push('\\'),
        }
    }
    out
}

/// The `[Desktop Entry]` group of a desktop file (localized keys such as
/// `Name[de]` are ignored); None without a Name.
pub fn parse_desktop(text: &str) -> Option<DesktopEntry> {
    let mut entry = DesktopEntry::default();
    let mut in_group = false;
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.starts_with('[') {
            in_group = line == "[Desktop Entry]";
            continue;
        }
        if !in_group {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let (key, value) = (key.trim(), value.trim());
        match key {
            "Name" => entry.name = unescape_value(value),
            "GenericName" => entry.generic = Some(unescape_value(value)).filter(|g| !g.is_empty()),
            "Exec" => entry.exec = Some(unescape_value(value)).filter(|e| !e.is_empty()),
            "Type" => entry.app = value == "Application",
            "NoDisplay" => entry.no_display = value == "true",
            "Hidden" => entry.hidden = value == "true",
            _ => {}
        }
    }
    (!entry.name.trim().is_empty()).then_some(entry)
}

/// Exec as argv, with the desktop entry spec's quoting (double quotes;
/// `\"`, `` \` ``, `\$` and `\\` inside them) and every field code removed
/// (`%f %F %u %U %d %D %n %N %i %c %k %v %m`; `%%` is `%`). None when
/// nothing is left or a quote never closes.
pub fn exec_argv(exec: &str) -> Option<Vec<String>> {
    let mut args: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut started = false;
    let mut quoted = false;
    let mut chars = exec.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '"' => {
                quoted = !quoted;
                started = true;
            }
            '\\' if quoted => match chars.next() {
                Some(e @ ('"' | '`' | '$' | '\\')) => cur.push(e),
                Some(other) => {
                    cur.push('\\');
                    cur.push(other);
                }
                None => return None,
            },
            c if c.is_whitespace() && !quoted => {
                if started {
                    args.push(std::mem::take(&mut cur));
                    started = false;
                }
            }
            c => {
                cur.push(c);
                started = true;
            }
        }
    }
    if quoted {
        return None;
    }
    if started {
        args.push(cur);
    }
    let codes = ['f', 'F', 'u', 'U', 'd', 'D', 'n', 'N', 'i', 'c', 'k', 'v', 'm'];
    let mut out = Vec::new();
    for arg in args {
        if arg.len() == 2 && arg.starts_with('%') && arg[1..].chars().all(|c| codes.contains(&c)) {
            continue; // a field code alone: no files, no icon
        }
        let mut s = String::new();
        let mut it = arg.chars();
        while let Some(c) = it.next() {
            if c != '%' {
                s.push(c);
                continue;
            }
            // `%%` is a percent sign; any other `%x` is an embedded field code.
            if it.next() == Some('%') {
                s.push('%');
            }
        }
        out.push(s);
    }
    (!out.is_empty() && !out[0].is_empty()).then_some(out)
}

/// Exec's program name, for matching: `/usr/bin/gedit %U` is "gedit". A
/// wrapper (env, flatpak, sh) names nothing: the desktop id does.
fn exec_program(exec: &str) -> Option<String> {
    let base = |a: &str| a.rsplit('/').next().unwrap_or(a).to_string();
    let argv = exec_argv(exec)?;
    let mut args = argv.iter().peekable();
    if args.peek().is_some_and(|a| base(a) == "env") {
        args.next();
        while args.peek().is_some_and(|a| a.contains('=')) {
            args.next(); // env VAR=value program
        }
    }
    let name = base(args.next()?);
    let wrappers = [
        "env",
        "flatpak",
        "snap",
        "sh",
        "bash",
        "dash",
        "zsh",
        "gtk-launch",
        "sudo",
        "pkexec",
    ];
    (!name.is_empty() && !wrappers.contains(&name.as_str())).then_some(name)
}

/// An app for a desktop id and its entry.
pub fn app_entry(id: &str, entry: &DesktopEntry) -> AppEntry {
    let stem = id.strip_suffix(".desktop").unwrap_or(id);
    let mut aliases = vec![stem.to_string()];
    if let Some((_, last)) = stem.rsplit_once('.')
        && !last.is_empty()
    {
        aliases.push(last.to_string());
    }
    aliases.extend(entry.exec.as_deref().and_then(exec_program));
    aliases.dedup();
    AppEntry {
        name: entry.name.trim().to_string(),
        aliases,
        generic: entry.generic.iter().cloned().collect(),
        launch: id.to_string(),
        program: None,
    }
}

/// The `applications` folders, in precedence order.
pub fn application_dirs(env: &dyn Fn(&str) -> Option<String>) -> Vec<PathBuf> {
    let home = env("HOME").unwrap_or_default();
    let data_home = env("XDG_DATA_HOME")
        .filter(|v| v.starts_with('/'))
        .unwrap_or_else(|| format!("{home}/.local/share"));
    let data_dirs = env("XDG_DATA_DIRS")
        .filter(|v| !v.trim().is_empty())
        .unwrap_or_else(|| "/usr/local/share:/usr/share".into());
    std::iter::once(data_home.as_str())
        .chain(data_dirs.split(':'))
        .filter(|d| d.starts_with('/'))
        .map(|d| Path::new(d).join("applications"))
        .collect()
}

const MAX_DESKTOP_FILES: usize = 5000;

/// Every app the desktop files in `dirs` list, with its Exec: the first file
/// of an id wins, then NoDisplay, Hidden and non-application entries are
/// dropped (a hidden user copy hides the system's entry).
pub fn desktop_apps(dirs: &[PathBuf]) -> Vec<(AppEntry, Option<String>)> {
    let mut seen: Vec<String> = Vec::new();
    let mut out = Vec::new();
    for dir in dirs {
        let mut files = Vec::new();
        walk(dir, dir, 0, &mut files);
        files.sort();
        for (id, path) in files {
            if seen.contains(&id) || seen.len() >= MAX_DESKTOP_FILES {
                continue;
            }
            seen.push(id.clone());
            let Some(entry) = std::fs::read_to_string(&path).ok().as_deref().and_then(parse_desktop) else {
                continue;
            };
            if !entry.app || entry.no_display || entry.hidden {
                continue;
            }
            out.push((app_entry(&id, &entry), entry.exec.clone()));
        }
    }
    out
}

/// Desktop files under `dir` as (desktop id, path): `kde/okular.desktop` is `kde-okular.desktop`.
fn walk(root: &Path, dir: &Path, depth: usize, out: &mut Vec<(String, PathBuf)>) {
    if depth > 4 || out.len() >= MAX_DESKTOP_FILES {
        return;
    }
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(kind) = entry.file_type() else { continue };
        if kind.is_dir() {
            walk(root, &path, depth + 1, out);
        } else if path.extension().is_some_and(|e| e == "desktop")
            && let Ok(rel) = path.strip_prefix(root)
        {
            let id = rel.to_string_lossy().replace('/', "-");
            out.push((id, path));
        }
    }
}

/// `~/.config/user-dirs.dirs`: `XDG_DOWNLOAD_DIR="$HOME/Downloads"` and the like,
/// as (key, absolute path). Only `$HOME/...` and absolute values count.
pub fn parse_user_dirs(text: &str, home: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let Some(key) = key.trim().strip_prefix("XDG_").and_then(|k| k.strip_suffix("_DIR")) else {
            continue;
        };
        let value = value.trim().trim_matches('"');
        let path = if value == "$HOME" {
            home.to_string()
        } else if let Some(rest) = value.strip_prefix("$HOME/") {
            format!("{home}/{rest}")
        } else if value.starts_with('/') {
            value.to_string()
        } else {
            continue;
        };
        out.push((key.to_string(), path.trim_end_matches('/').to_string()));
    }
    out
}

/// Spoken folder names, their user-dirs key, and the default folder name.
const FOLDERS: [(&str, &str, &str); 8] = [
    ("desktop", "DESKTOP", "Desktop"),
    ("documents", "DOCUMENTS", "Documents"),
    ("downloads", "DOWNLOAD", "Downloads"),
    ("pictures", "PICTURES", "Pictures"),
    ("music", "MUSIC", "Music"),
    ("videos", "VIDEOS", "Videos"),
    ("movies", "VIDEOS", "Videos"),
    ("templates", "TEMPLATES", "Templates"),
];

/// The well-known folders: home, then the user dirs (a dir set to the home
/// folder itself is turned off, as xdg-user-dirs means it), else the
/// English default; `public` only from user-dirs.
pub fn known_folders(home: &str, user_dirs: &[(String, String)]) -> Vec<KnownFolder> {
    let mut out = vec![KnownFolder::new("home", home)];
    let get = |key: &str| user_dirs.iter().find(|(k, _)| k == key).map(|(_, p)| p.clone());
    for (name, key, default) in FOLDERS {
        let path = get(key).unwrap_or_else(|| format!("{home}/{default}"));
        if path != home {
            out.push(KnownFolder::new(name, &path));
        }
    }
    if let Some(p) = get("PUBLICSHARE").filter(|p| p != home) {
        out.push(KnownFolder::new("public", &p));
    }
    out
}

/// One process start: argv only, never a shell.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Spawn {
    pub argv: Vec<String>,
    /// False: drop the activation token so the new window need not take focus.
    pub activate: bool,
    /// How long to watch for an early failure (gtk-launch and xdg-open
    /// exit at once; an app run from Exec keeps running).
    pub watch: Duration,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SpawnError {
    /// The program is not installed.
    NotFound,
    Failed(String),
}

pub trait Spawner {
    fn spawn(&mut self, s: &Spawn) -> Result<(), SpawnError>;
}

/// std::process::Command with argv, stdio closed, SkyDive's own variables
/// (SKYDIVE_*) and the AppImage runtime's removed, in a process group of its
/// own (so Ctrl-C or closing SkyDive's terminal does not take it down). A process that exits with an error within
/// `watch` is a failure; one still running is reaped by a thread.
pub struct ProcessSpawner;

/// Set by the AppImage runtime and SkyDive's AppRun, never meant for apps it
/// opens (APPIMAGE can make an Electron updater treat SkyDive as its own file;
/// PYTHONNOUSERSITE hides a Python app's user packages).
const APPIMAGE_VARS: [&str; 5] = ["APPIMAGE", "APPDIR", "ARGV0", "OWD", "PYTHONNOUSERSITE"];

impl Spawner for ProcessSpawner {
    fn spawn(&mut self, s: &Spawn) -> Result<(), SpawnError> {
        use std::process::{Command, Stdio};
        let (program, args) = s
            .argv
            .split_first()
            .ok_or(SpawnError::Failed("nothing to run".into()))?;
        let mut cmd = Command::new(program);
        cmd.args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        for (key, _) in std::env::vars_os() {
            if key.to_string_lossy().starts_with("SKYDIVE_") {
                cmd.env_remove(key);
            }
        }
        for key in APPIMAGE_VARS {
            cmd.env_remove(key);
        }
        #[cfg(unix)]
        {
            // Out of SkyDive's process group: the terminal's SIGINT (Ctrl-C)
            // and SIGHUP (closing it) go to that group, not to apps it opened.
            use std::os::unix::process::CommandExt;
            cmd.process_group(0);
        }
        if !s.activate {
            cmd.env_remove("XDG_ACTIVATION_TOKEN").env_remove("DESKTOP_STARTUP_ID");
        }
        let mut child = cmd.spawn().map_err(|e| match e.kind() {
            std::io::ErrorKind::NotFound => SpawnError::NotFound,
            _ => SpawnError::Failed(e.to_string()),
        })?;
        let deadline = std::time::Instant::now() + s.watch;
        loop {
            match child.try_wait() {
                Ok(Some(status)) if status.success() => return Ok(()),
                Ok(Some(status)) => return Err(SpawnError::Failed(format!("{program} exited with {status}"))),
                Ok(None) if std::time::Instant::now() < deadline => std::thread::sleep(Duration::from_millis(20)),
                _ => break,
            }
        }
        std::thread::spawn(move || child.wait());
        Ok(())
    }
}

/// Runs a query command and returns its output (`xdg-mime query default ...`).
pub type Query = Box<dyn Fn(&[&str]) -> Option<String>>;

/// The real query: argv, stdin closed, stdout read.
pub fn run_query(argv: &[&str]) -> Option<String> {
    let (program, args) = argv.split_first()?;
    let out = std::process::Command::new(program)
        .args(args)
        .stdin(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .output()
        .ok()?;
    out.status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
        .filter(|s| !s.is_empty())
}

const LAUNCHER_WATCH: Duration = Duration::from_secs(2);
const EXEC_WATCH: Duration = Duration::from_millis(300);

/// The Linux opener.
pub struct LinuxOpener {
    home: String,
    app_dirs: Vec<PathBuf>,
    config_home: String,
    pub spawner: Box<dyn Spawner>,
    pub query: Query,
    pub process_names: Box<dyn Fn(u32) -> Vec<String>>,
}

impl LinuxOpener {
    /// `env` reads the environment (HOME, XDG_DATA_HOME, XDG_DATA_DIRS, XDG_CONFIG_HOME).
    pub fn new(env: &dyn Fn(&str) -> Option<String>, spawner: Box<dyn Spawner>, query: Query) -> Self {
        let home = env("HOME").unwrap_or_default().trim_end_matches('/').to_string();
        let config_home = env("XDG_CONFIG_HOME")
            .filter(|v| v.starts_with('/'))
            .unwrap_or_else(|| format!("{home}/.config"));
        LinuxOpener {
            app_dirs: application_dirs(env),
            home,
            config_home,
            spawner,
            query,
            process_names: Box::new(crate::proc::names),
        }
    }

    /// The real one: the process environment, real processes.
    pub fn system() -> Self {
        LinuxOpener::new(
            &|k| std::env::var(k).ok(),
            Box::new(ProcessSpawner),
            Box::new(run_query),
        )
    }

    fn apps(&self) -> Vec<(AppEntry, Option<String>)> {
        desktop_apps(&self.app_dirs)
    }

    fn spawn(&mut self, argv: Vec<String>, activate: bool, watch: Duration) -> Result<(), SpawnError> {
        self.spawner.spawn(&Spawn { argv, activate, watch })
    }
}

fn failed(e: SpawnError) -> String {
    match e {
        SpawnError::NotFound => "open_failed: xdg-open is not installed".into(),
        SpawnError::Failed(why) => format!("open_failed: {why}"),
    }
}

impl Opener for LinuxOpener {
    fn catalog(&mut self) -> Catalog {
        let user_dirs = std::fs::read_to_string(format!("{}/user-dirs.dirs", self.config_home))
            .map(|t| parse_user_dirs(&t, &self.home))
            .unwrap_or_default();
        Catalog {
            home: self.home.clone(),
            style: PathStyle::Unix,
            apps: self.apps().into_iter().map(|(a, _)| a).collect(),
            folders: known_folders(&self.home, &user_dirs),
        }
    }

    fn is_folder(&self, path: &str) -> bool {
        Path::new(path).is_dir()
    }

    /// The desktop entry `xdg-mime` names for the link's scheme.
    fn link_handler(&self, url: &str) -> Option<AppEntry> {
        let scheme = url.split(':').next()?.to_ascii_lowercase();
        let mime = format!("x-scheme-handler/{scheme}");
        let id = (self.query)(&["xdg-mime", "query", "default", &mime])?;
        let id = id.lines().next()?.trim().to_string();
        self.apps()
            .into_iter()
            .map(|(a, _)| a)
            .find(|a| a.launch == id)
            .or_else(|| Some(app_entry(&id, &DesktopEntry::default())))
    }

    fn process_names(&self, target: TargetBinding) -> Vec<String> {
        (self.process_names)(target.pid)
    }

    fn launch(&mut self, target: &OpenTarget, front: bool) -> Result<&'static str, String> {
        match target {
            OpenTarget::App(app) => {
                let id = app.launch.strip_suffix(".desktop").unwrap_or(&app.launch).to_string();
                if !id.is_empty() && !id.starts_with('-') {
                    match self.spawn(vec!["gtk-launch".into(), id], front, LAUNCHER_WATCH) {
                        Err(SpawnError::NotFound) => {} // no GTK: run Exec ourselves
                        other => return other.map(|_| "launcher").map_err(failed),
                    }
                }
                let exec = self
                    .apps()
                    .into_iter()
                    .find(|(a, _)| a.launch == app.launch)
                    .and_then(|(_, exec)| exec)
                    .and_then(|e| exec_argv(&e))
                    .ok_or("open_failed: the app's desktop file has no command to run")?;
                self.spawn(exec, front, EXEC_WATCH).map_err(failed)?;
                Ok("launcher")
            }
            OpenTarget::Folder(path) => {
                if !path.starts_with('/') {
                    return Err("open_failed: not an absolute path".into());
                }
                self.spawn(vec!["xdg-open".into(), path.clone()], front, LAUNCHER_WATCH)
                    .map_err(failed)?;
                Ok("launcher")
            }
            OpenTarget::Link(url) => {
                // Checked by the session already; never hand xdg-open another scheme.
                let url = open::link(url).map_err(String::from)?.ok_or("open_invalid_url")?;
                self.spawn(vec!["xdg-open".into(), url], front, LAUNCHER_WATCH)
                    .map_err(failed)?;
                Ok("launcher")
            }
        }
    }
}

// The tests use Unix paths and spawn /bin/sh: CI also builds this crate's
// tests on Windows, where they do not apply.
#[cfg(all(test, unix))]
mod tests {

    /// Ctrl-C in SkyDive's terminal goes to its process group: an app it
    /// opened must be in a group of its own, or it dies with SkyDive.
    #[test]
    fn an_opened_app_runs_in_its_own_process_group() {
        let ours = std::process::Command::new("ps")
            .args(["-o", "pgid=", "-p", &std::process::id().to_string()])
            .output()
            .expect("ps");
        let ours = String::from_utf8_lossy(&ours.stdout).trim().to_string();
        assert!(!ours.is_empty());
        let check = format!("[ \"$(ps -o pgid= -p $$ | tr -d ' ')\" != \"{ours}\" ]");
        let run = Spawn {
            argv: vec!["/bin/sh".into(), "-c".into(), check],
            activate: false,
            watch: Duration::from_secs(5),
        };
        assert_eq!(ProcessSpawner.spawn(&run), Ok(()));
    }

    use super::*;
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    /// A spawner that records every argv; `missing` programs are NotFound.
    #[derive(Default, Clone)]
    struct Recorder {
        calls: Rc<RefCell<Vec<Spawn>>>,
        missing: Rc<RefCell<Vec<String>>>,
    }

    impl Spawner for Recorder {
        fn spawn(&mut self, s: &Spawn) -> Result<(), SpawnError> {
            if self.missing.borrow().contains(&s.argv[0]) {
                return Err(SpawnError::NotFound);
            }
            self.calls.borrow_mut().push(s.clone());
            Ok(())
        }
    }

    struct Fixture {
        root: PathBuf,
        opener: LinuxOpener,
        rec: Recorder,
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.root);
        }
    }

    fn desktop(name: &str, extra: &str) -> String {
        format!("[Desktop Entry]\nType=Application\nName={name}\n{extra}\n")
    }

    /// A home folder, user and system application folders and user dirs in
    /// a fresh temp folder.
    fn fixture(tag: &str) -> Fixture {
        let root = std::env::temp_dir().join(format!("skydive-xdg-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let home = root.join("home");
        let user = home.join(".local/share/applications");
        let sys = root.join("usr/share/applications");
        let files: Vec<(PathBuf, String)> = vec![
            (
                sys.join("firefox.desktop"),
                desktop("Firefox", "GenericName=Web Browser\nExec=firefox %u"),
            ),
            (
                sys.join("org.gnome.gedit.desktop"),
                desktop("Text Editor", "GenericName=Text Editor\nExec=gedit %U"),
            ),
            (
                sys.join("code.desktop"),
                desktop("Visual Studio Code", "Exec=/usr/share/code/code --unity-launch %F"),
            ),
            (
                sys.join("org.keepassxc.KeePassXC.desktop"),
                desktop("KeePassXC", "Exec=flatpak run org.keepassxc.KeePassXC"),
            ),
            (
                sys.join("hidden-helper.desktop"),
                desktop("Helper Tool", "NoDisplay=true\nExec=helper"),
            ),
            (sys.join("gone.desktop"), desktop("Gone App", "Exec=gone")),
            (sys.join("kde/okular.desktop"), desktop("Okular", "Exec=okular %U")),
            (
                sys.join("link.desktop"),
                "[Desktop Entry]\nType=Link\nName=Some Link\nURL=https://x.org\n".into(),
            ),
            (
                sys.join("chromium.desktop"),
                desktop("Chromium", "GenericName=Web Browser\nExec=chromium"),
            ),
            // The user's copy of gone.desktop hides it.
            (user.join("gone.desktop"), desktop("Gone App", "Hidden=true")),
            (
                user.join("music-player.desktop"),
                desktop("Music", "Exec=\"/opt/My Music/player\" --x"),
            ),
            (
                home.join(".config/user-dirs.dirs"),
                concat!(
                    "# written by xdg-user-dirs-update\n",
                    "XDG_DESKTOP_DIR=\"$HOME/Desktop\"\n",
                    "XDG_DOWNLOAD_DIR=\"$HOME/Téléchargements\"\n",
                    "XDG_MUSIC_DIR=\"$HOME/Musik\"\n",
                    "XDG_PUBLICSHARE_DIR=\"$HOME\"\n",
                    "XDG_VIDEOS_DIR=\"/data/videos\"\n",
                )
                .into(),
            ),
        ];
        for (path, text) in files {
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, text).unwrap();
        }
        for d in ["Desktop", "Téléchargements", "Musik", "Documents"] {
            std::fs::create_dir_all(home.join(d)).unwrap();
        }
        let mut env = HashMap::new();
        env.insert("HOME", home.to_string_lossy().into_owned());
        env.insert("XDG_DATA_DIRS", root.join("usr/share").to_string_lossy().into_owned());
        let rec = Recorder::default();
        let mut opener = LinuxOpener::new(
            &|k| env.get(k).cloned(),
            Box::new(rec.clone()),
            Box::new(|argv: &[&str]| {
                (argv == ["xdg-mime", "query", "default", "x-scheme-handler/https"]).then(|| "firefox.desktop\n".into())
            }),
        );
        opener.process_names = Box::new(|pid| if pid == 9 { vec!["gedit".into()] } else { vec![] });
        Fixture { root, opener, rec }
    }

    fn resolve(f: &mut Fixture, name: &str) -> Option<OpenTarget> {
        let cat = f.opener.catalog();
        let o = &f.opener;
        open::resolve(name, &cat, &|p| o.is_folder(p), &|a| o.describe(a))
    }

    fn app(t: Option<OpenTarget>) -> Option<AppEntry> {
        match t {
            Some(OpenTarget::App(a)) => Some(a),
            _ => None,
        }
    }

    fn name(t: Option<OpenTarget>) -> Option<String> {
        app(t).map(|a| a.name)
    }

    #[test]
    fn desktop_files_list_apps_and_skip_hidden_nodisplay_and_links() {
        let mut f = fixture("list");
        let cat = f.opener.catalog();
        let mut names: Vec<&str> = cat.apps.iter().map(|a| a.name.as_str()).collect();
        names.sort();
        assert_eq!(
            names,
            [
                "Chromium",
                "Firefox",
                "KeePassXC",
                "Music",
                "Okular",
                "Text Editor",
                "Visual Studio Code"
            ]
        );
        let okular = cat.apps.iter().find(|a| a.name == "Okular").unwrap();
        assert_eq!(
            okular.launch, "kde-okular.desktop",
            "a subfolder is part of the desktop id"
        );
        let gedit = cat.apps.iter().find(|a| a.name == "Text Editor").unwrap();
        assert_eq!(gedit.aliases, ["org.gnome.gedit", "gedit"]);
        assert_eq!(gedit.generic, ["Text Editor"]);
        let keepass = cat.apps.iter().find(|a| a.name == "KeePassXC").unwrap();
        assert_eq!(
            keepass.aliases,
            ["org.keepassxc.KeePassXC", "KeePassXC"],
            "flatpak is no name"
        );
    }

    #[test]
    fn names_resolve_with_the_macos_precedence() {
        let mut f = fixture("resolve");
        let home = f.root.join("home").to_string_lossy().into_owned();
        // An exact Name beats the Music folder.
        assert_eq!(name(resolve(&mut f, "music")).as_deref(), Some("Music"));
        assert_eq!(
            resolve(&mut f, "music folder"),
            Some(OpenTarget::Folder(format!("{home}/Musik")))
        );
        // Another exact name of one app: the program, the desktop id, its last part.
        assert_eq!(name(resolve(&mut f, "gedit")).as_deref(), Some("Text Editor"));
        assert_eq!(name(resolve(&mut f, "keepassxc")).as_deref(), Some("KeePassXC"));
        assert_eq!(name(resolve(&mut f, "okular")).as_deref(), Some("Okular"));
        // A generic name only when one app has it.
        assert_eq!(resolve(&mut f, "web browser"), None);
        // XDG user dirs, localized.
        assert_eq!(
            resolve(&mut f, "Downloads"),
            Some(OpenTarget::Folder(format!("{home}/Téléchargements")))
        );
        assert_eq!(
            resolve(&mut f, "documents"),
            Some(OpenTarget::Folder(format!("{home}/Documents")))
        );
        assert_eq!(
            resolve(&mut f, "public folder"),
            None,
            "set to the home folder: turned off"
        );
        assert_eq!(resolve(&mut f, "videos"), None, "/data/videos does not exist here");
        assert_eq!(resolve(&mut f, "~"), Some(OpenTarget::Folder(home.clone())));
        // Loose: a unique word start or initials.
        assert_eq!(name(resolve(&mut f, "vs code")).as_deref(), Some("Visual Studio Code"));
        assert_eq!(name(resolve(&mut f, "fire")).as_deref(), Some("Firefox"));
        assert_eq!(name(resolve(&mut f, "chrom")).as_deref(), Some("Chromium"));
        // Hidden and NoDisplay entries never resolve.
        assert_eq!(resolve(&mut f, "gone app"), None);
        assert_eq!(resolve(&mut f, "helper tool"), None);
        assert_eq!(resolve(&mut f, "nothing like it"), None);
    }

    #[test]
    fn ambiguous_loose_names_are_no_match() {
        let mut f = fixture("ambiguous");
        // "web" starts a word of both browsers' generic name.
        assert_eq!(resolve(&mut f, "web"), None);
        assert_eq!(resolve(&mut f, "te"), None, "fewer than 3 letters");
    }

    #[test]
    fn apps_launch_with_gtk_launch_and_argv_only() {
        let mut f = fixture("gtk");
        let code = resolve(&mut f, "vs code").unwrap();
        assert_eq!(f.opener.launch(&code, true), Ok("launcher"));
        let calls = f.rec.calls.borrow();
        assert_eq!(
            calls[0],
            Spawn {
                argv: vec!["gtk-launch".into(), "code".into()],
                activate: true,
                watch: LAUNCHER_WATCH,
            }
        );
    }

    #[test]
    fn without_gtk_launch_exec_runs_with_field_codes_removed() {
        let mut f = fixture("exec");
        f.rec.missing.borrow_mut().push("gtk-launch".into());
        let code = resolve(&mut f, "vs code").unwrap();
        f.opener.launch(&code, false).unwrap();
        let music = resolve(&mut f, "music").unwrap();
        f.opener.launch(&music, false).unwrap();
        let calls = f.rec.calls.borrow();
        assert_eq!(calls[0].argv, ["/usr/share/code/code", "--unity-launch"]);
        assert!(!calls[0].activate);
        assert_eq!(calls[0].watch, EXEC_WATCH);
        assert_eq!(
            calls[1].argv,
            ["/opt/My Music/player", "--x"],
            "a quoted program stays one argument"
        );
    }

    #[test]
    fn folders_and_links_open_with_xdg_open_and_the_users_words_stay_one_argument() {
        let mut f = fixture("xdg");
        let home = f.root.join("home").to_string_lossy().into_owned();
        let downloads = resolve(&mut f, "downloads").unwrap();
        f.opener.launch(&downloads, true).unwrap();
        let link = OpenTarget::Link("https://example.com/?q=$(reboot)&x=`id`".into());
        f.opener.launch(&link, false).unwrap();
        let calls = f.rec.calls.borrow();
        assert_eq!(
            calls[0].argv,
            ["xdg-open".to_string(), format!("{home}/Téléchargements")]
        );
        assert_eq!(calls[1].argv, ["xdg-open", "https://example.com/?q=$(reboot)&x=`id`"]);
        assert!(!calls[1].activate);
        for c in calls.iter() {
            assert!(!["sh", "bash", "/bin/sh"].contains(&c.argv[0].as_str()), "{c:?}");
            assert!(!c.argv.iter().any(|a| a == "-c"), "{c:?}");
        }
    }

    #[test]
    fn a_refused_link_or_a_relative_folder_never_spawns() {
        let mut f = fixture("refuse");
        for bad in ["file:///etc/passwd", "javascript:alert(1)", "https://user@example.org"] {
            let err = f.opener.launch(&OpenTarget::Link(bad.into()), true).unwrap_err();
            assert!(err.starts_with("open_"), "{bad}: {err}");
        }
        assert!(f.opener.launch(&OpenTarget::Folder("-rf".into()), true).is_err());
        assert!(f.rec.calls.borrow().is_empty());
    }

    #[test]
    fn a_missing_xdg_open_is_a_failure_in_words() {
        let mut f = fixture("noxdg");
        f.rec.missing.borrow_mut().push("xdg-open".into());
        let err = f
            .opener
            .launch(&OpenTarget::Link("https://x.org".into()), true)
            .unwrap_err();
        assert_eq!(err, "open_failed: xdg-open is not installed");
    }

    #[test]
    fn the_link_handler_and_target_names_come_from_xdg_mime_and_proc() {
        let f = fixture("handler");
        let h = f.opener.link_handler("https://example.com").unwrap();
        assert_eq!((h.name.as_str(), h.launch.as_str()), ("Firefox", "firefox.desktop"));
        assert!(f.opener.link_handler("mailto:a@example.com").is_none());
        let names = f.opener.process_names(TargetBinding { pid: 9, start_time: 1 });
        assert_eq!(names, ["gedit"]);
    }

    #[test]
    fn exec_lines_parse_as_the_desktop_entry_spec_says() {
        assert_eq!(exec_argv("gedit %U").unwrap(), ["gedit"]);
        assert_eq!(
            exec_argv("app --file=%f --pct=100%%").unwrap(),
            ["app", "--file=", "--pct=100%"]
        );
        assert_eq!(
            exec_argv(r#""/opt/a b/app" "say \"hi\"" \$x"#).unwrap(),
            ["/opt/a b/app", "say \"hi\"", "\\$x"]
        );
        assert_eq!(exec_argv("%U"), None);
        assert_eq!(exec_argv("\"unclosed"), None);
        assert_eq!(exec_argv("   "), None);
        assert_eq!(exec_program("env GTK_THEME=x gimp %U").as_deref(), Some("gimp"));
        assert_eq!(exec_program("/usr/bin/gimp-2.10 %U").as_deref(), Some("gimp-2.10"));
        assert_eq!(exec_program("flatpak run org.x.Y"), None);
    }

    #[test]
    fn desktop_files_decode_escapes_and_read_only_their_own_group() {
        let text = "[Desktop Entry]\nType=Application\nName=My\\sApp\nName[de]=Meine App\nExec=x\n\
                    [Desktop Action New]\nName=New Window\nExec=x --new\n";
        let e = parse_desktop(text).unwrap();
        assert_eq!(e.name, "My App");
        assert_eq!(e.exec.as_deref(), Some("x"));
        assert!(parse_desktop("[Desktop Entry]\nType=Application\n").is_none());
    }

    #[test]
    fn user_dirs_parse_home_relative_and_absolute_values() {
        let dirs = parse_user_dirs(
            "XDG_DOCUMENTS_DIR=\"$HOME/Docs\"\nXDG_MUSIC_DIR=\"/srv/music/\"\nXDG_X_DIR=\"relative\"\nbad line\n",
            "/home/u",
        );
        assert_eq!(
            dirs,
            [
                ("DOCUMENTS".to_string(), "/home/u/Docs".to_string()),
                ("MUSIC".to_string(), "/srv/music".to_string())
            ]
        );
        let folders = known_folders("/home/u", &dirs);
        assert!(folders.contains(&KnownFolder::new("documents", "/home/u/Docs")));
        assert!(
            folders.contains(&KnownFolder::new("downloads", "/home/u/Downloads")),
            "the default"
        );
        assert!(folders.contains(&KnownFolder::new("movies", "/home/u/Videos")));
    }

    #[test]
    fn xdg_data_dirs_default_and_order() {
        let dirs = application_dirs(&|k| (k == "HOME").then(|| "/home/u".into()));
        assert_eq!(
            dirs,
            [
                PathBuf::from("/home/u/.local/share/applications"),
                PathBuf::from("/usr/local/share/applications"),
                PathBuf::from("/usr/share/applications"),
            ]
        );
    }

    /// The session with this opener in Private mode on gedit (`--private
    /// pid:9`), Background, KeePassXC on the never-touch list: every refusal
    /// comes before anything spawns.
    #[test]
    fn the_session_refuses_never_touch_and_other_apps_before_spawning() {
        use skydive_client_core::privacy::CaptureScope;
        use skydive_client_core::protocol::Mode;
        use skydive_client_core::transport::{Transport, mem_pair};
        use skydive_client_core::{Client, ClientConfig, fakes};

        let mut f = fixture("session");
        let idle = LinuxOpener::new(&|_| None, Box::new(Recorder::default()), Box::new(|_: &[&str]| None));
        let opener = std::mem::replace(&mut f.opener, idle);
        let rec = f.rec.clone();
        let target = TargetBinding { pid: 9, start_time: 1 };
        let (mut backends, _h) = fakes::backends(Some(target));
        backends.open = Some(Box::new(opener));
        let (client_end, mut brain) = mem_pair();
        let mut cfg = ClientConfig::new("skydive-linux/0.1");
        cfg.mode = Mode::Background;
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: target,
            name: "pid:9".into(),
        };
        let created = r#"{"type":"session.created","id":"e","session":"s_1","ts":1,
            "data":{"session":"s_1","brain":"skydive/0.1","never_touch":["org.keepassxc.KeePassXC"]}}"#;
        brain.send_text(created.into()).unwrap();
        let mut c = Client::new(cfg, client_end, backends);
        c.start(Duration::from_secs(1)).unwrap();
        let mut open = |name: &str, front: bool| {
            let cmd = format!(
                r#"{{"type":"computer.commands","id":"e","session":"s_1","ts":1,
                "data":{{"cmds":[{{"cmd_id":"c","line":"open \"{name}\"","mode":"background","front":{front}}}]}}}}"#
            );
            brain.send_text(cmd).unwrap();
            c.pump(Duration::from_millis(200)).unwrap();
            c.results.last().unwrap().clone()
        };
        // Listed by its desktop id; the name the user said is another.
        let r = open("keepass", true);
        assert_eq!(r.error.unwrap().split(':').next(), Some("never_touch"));
        assert_eq!(open("Firefox", true).error.as_deref(), Some("off_target_app"));
        assert_eq!(open("Downloads", true).error.as_deref(), Some("off_target_app"));
        assert_eq!(
            open("https://example.com", true).error.as_deref(),
            Some("off_target_app")
        );
        assert!(
            rec.calls.borrow().is_empty(),
            "nothing spawned: {:?}",
            rec.calls.borrow()
        );
        // The shared app (its process is gedit) opens by its desktop id, without focus.
        let r = open("Text Editor", false);
        let observed = r.observed.unwrap();
        assert!(observed["via"] == "launcher" && observed["open"] == "app", "{observed}");
        let calls = rec.calls.borrow();
        assert_eq!(calls.len(), 1);
        assert_eq!(calls[0].argv, ["gtk-launch", "org.gnome.gedit"]);
        assert!(!calls[0].activate);
    }
}
