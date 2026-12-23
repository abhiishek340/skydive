//! `open` on Windows: the apps, folders and links a name can mean, and how
//! they launch. OS-neutral and tested on any OS; `win::open` reads Windows
//! (the registry, known folders, shortcuts) and calls ShellExecuteW.
//!
//! Apps, in precedence order for an exact name (core `open::resolve`):
//!
//! 1. Start Menu shortcuts (`.lnk`) under ProgramData's and the user's
//!    AppData Start Menu `Programs` folders, by the shortcut's name.
//!    Uninstall shortcuts are left out: a loose name never runs one.
//! 2. A few programs Windows ships in System32 with no Start Menu shortcut
//!    on Windows 11 (Notepad, Calculator, Paint), when they exist.
//! 3. App Paths in the registry (HKCU, then HKLM): `chrome.exe` is "chrome".
//!
//! Folders: the user's known folders (SHGetKnownFolderPath). Links: http,
//! https and mailto only (core `open::link`), opened by their handler.
//!
//! Everything launches with ShellExecuteW and the `open` verb: never a
//! command line, so no text is ever parsed by a shell. `front` (Drive, or a
//! user's own open) calls AllowSetForegroundWindow first so the new window
//! may take the foreground, and shows it normally. Without it, Background
//! asks for SW_SHOWNOACTIVATE: shown without taking the user's focus. An app
//! may ignore that show command, and one already running may still come
//! forward: Windows leaves it to the app.

use std::path::{Path, PathBuf};

use skydive_client_core::backend::Opener;
use skydive_client_core::open::{AppEntry, Catalog, KnownFolder, OpenTarget, PathStyle};
use skydive_client_core::privacy::TargetBinding;

/// The user's known folders the resolver offers by name.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Folder {
    Profile,
    Desktop,
    Documents,
    Downloads,
    Pictures,
    Music,
    Videos,
    Public,
}

/// Spoken names and the known folder each opens ("movies" is Videos).
pub const FOLDER_NAMES: [(&str, Folder); 9] = [
    ("home", Folder::Profile),
    ("desktop", Folder::Desktop),
    ("documents", Folder::Documents),
    ("downloads", Folder::Downloads),
    ("pictures", Folder::Pictures),
    ("music", Folder::Music),
    ("videos", Folder::Videos),
    ("movies", Folder::Videos),
    ("public", Folder::Public),
];

/// Windows programs with no Start Menu shortcut on Windows 11: name, other
/// names, file in System32.
pub const SYSTEM_APPS: [(&str, &[&str], &str); 5] = [
    ("Notepad", &[], "notepad.exe"),
    ("Calculator", &["calc"], "calc.exe"),
    ("Paint", &["mspaint"], "mspaint.exe"),
    ("File Explorer", &["explorer"], "explorer.exe"),
    ("Task Manager", &["taskmgr"], "taskmgr.exe"),
];

/// The most shortcuts read, and how deep, so a huge Start Menu stays quick.
const MAX_SHORTCUTS: usize = 4000;
const MAX_DEPTH: usize = 6;

/// What the opener reads from Windows (`win::open::System` on Windows).
pub trait WinSystem {
    /// The Start Menu `Programs` folders: ProgramData's, then the user's.
    fn start_menu_dirs(&self) -> Vec<PathBuf>;
    /// App Paths entries: the key name (`chrome.exe`) and its default value.
    fn app_paths(&self) -> Vec<(String, String)>;
    fn known_folder(&self, which: Folder) -> Option<String>;
    /// The System32 folder.
    fn system_dir(&self) -> Option<String>;
    /// The program a shortcut runs (IShellLinkW), when it names one.
    fn shortcut_target(&self, lnk: &str) -> Option<String>;
    /// The program that opens a URL scheme (`https`, `mailto`).
    fn scheme_handler(&self, scheme: &str) -> Option<String>;
    /// The executable of a running process.
    fn process_image(&self, pid: u32) -> Option<String>;
    fn is_folder(&self, path: &str) -> bool;
    fn is_file(&self, path: &str) -> bool;
}

/// How ShellExecuteW shows what it opens.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Show {
    /// SW_SHOWNORMAL: shown and activated.
    Normal,
    /// SW_SHOWNOACTIVATE: shown without taking the user's focus.
    NoActivate,
}

/// One ShellExecuteW call: `ShellExecuteW(NULL, verb, file, NULL, NULL, show)`.
/// There are no parameters: nothing is ever a command line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShellCall {
    pub verb: &'static str,
    pub file: String,
    pub show: Show,
    /// Call AllowSetForegroundWindow(ASFW_ANY) first, so what opens may come forward.
    pub allow_foreground: bool,
}

/// Runs a ShellCall (`win::open::ShellExecute` on Windows; a recorder in tests).
pub trait Shell {
    fn execute(&mut self, call: &ShellCall) -> Result<(), String>;
}

/// Every `.lnk` under `dirs` (in order; within one, shallower and then by
/// name), as apps named by the shortcut. Uninstall shortcuts are skipped.
pub fn start_menu_apps(dirs: &[PathBuf]) -> Vec<AppEntry> {
    let mut out = Vec::new();
    for dir in dirs {
        let mut found = Vec::new();
        walk(dir, 0, &mut found);
        found.sort_by_key(|p| (p.components().count(), p.to_string_lossy().to_lowercase()));
        for path in found {
            if out.len() >= MAX_SHORTCUTS {
                return out;
            }
            let Some(name) = path.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            let name = name.trim();
            if name.is_empty() || name.to_lowercase().starts_with("uninstall") {
                continue;
            }
            out.push(AppEntry::new(name, &path.to_string_lossy()));
        }
    }
    out
}

fn walk(dir: &Path, depth: usize, out: &mut Vec<PathBuf>) {
    if depth > MAX_DEPTH || out.len() >= MAX_SHORTCUTS {
        return;
    }
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let Ok(kind) = entry.file_type() else { continue };
        let path = entry.path();
        if kind.is_dir() {
            walk(&path, depth + 1, out);
        } else if kind.is_file() && path.extension().is_some_and(|e| e.eq_ignore_ascii_case("lnk")) {
            out.push(path);
        }
    }
}

/// App Paths entries as apps: `chrome.exe` = `"C:\...\chrome.exe"` is "chrome".
/// The first entry for a name wins (HKCU is read before HKLM).
pub fn app_paths_apps(entries: &[(String, String)]) -> Vec<AppEntry> {
    let mut out: Vec<AppEntry> = Vec::new();
    for (key, value) in entries {
        let program = value.trim().trim_matches('"').trim();
        let name = key.trim();
        let name = name
            .len()
            .checked_sub(4)
            .filter(|&i| name.is_char_boundary(i) && name[i..].eq_ignore_ascii_case(".exe"))
            .map_or(name, |i| &name[..i]);
        if name.is_empty() || program.is_empty() || out.iter().any(|a| a.name.eq_ignore_ascii_case(name)) {
            continue;
        }
        out.push(AppEntry {
            program: Some(program.into()),
            ..AppEntry::new(name, program)
        });
    }
    out
}

/// The System32 programs of SYSTEM_APPS that exist.
pub fn system_apps(system_dir: &str, is_file: &dyn Fn(&str) -> bool) -> Vec<AppEntry> {
    let dir = system_dir.trim_end_matches(['\\', '/']);
    SYSTEM_APPS
        .iter()
        .map(|(name, aliases, file)| (name, aliases, format!("{dir}\\{file}")))
        .filter(|(_, _, path)| is_file(path))
        .map(|(name, aliases, path)| AppEntry {
            aliases: aliases.iter().map(|a| a.to_string()).collect(),
            program: Some(path.clone()),
            ..AppEntry::new(name, &path)
        })
        .collect()
}

/// The Windows opener: resolves through `WinSystem`, launches through `Shell`.
pub struct WinOpener {
    pub sys: Box<dyn WinSystem>,
    pub shell: Box<dyn Shell>,
}

impl WinOpener {
    pub fn new(sys: Box<dyn WinSystem>, shell: Box<dyn Shell>) -> Self {
        WinOpener { sys, shell }
    }
}

/// An app named by its program (a link's handler).
fn program_app(path: &str) -> AppEntry {
    let file = path.rsplit(['\\', '/']).next().unwrap_or(path);
    let stem = file.rsplit_once('.').map_or(file, |(s, _)| s);
    AppEntry {
        program: Some(path.into()),
        ..AppEntry::new(stem, path)
    }
}

impl Opener for WinOpener {
    fn catalog(&mut self) -> Catalog {
        let sys = &self.sys;
        let mut apps = start_menu_apps(&sys.start_menu_dirs());
        if let Some(dir) = sys.system_dir() {
            apps.extend(system_apps(&dir, &|p| sys.is_file(p)));
        }
        apps.extend(app_paths_apps(&sys.app_paths()));
        let folders = FOLDER_NAMES
            .iter()
            .filter_map(|(name, f)| sys.known_folder(*f).map(|p| KnownFolder::new(name, &p)))
            .collect();
        Catalog {
            home: sys.known_folder(Folder::Profile).unwrap_or_default(),
            style: PathStyle::Windows,
            apps,
            folders,
        }
    }

    fn is_folder(&self, path: &str) -> bool {
        self.sys.is_folder(path)
    }

    /// A shortcut's program, so a shortcut and the App Paths entry of the
    /// same program are one app, and never-touch sees the program's name.
    fn describe(&self, app: &AppEntry) -> AppEntry {
        let mut app = app.clone();
        if app.program.is_none() && app.launch.to_lowercase().ends_with(".lnk") {
            app.program = self.sys.shortcut_target(&app.launch).filter(|p| !p.trim().is_empty());
        }
        app
    }

    fn link_handler(&self, url: &str) -> Option<AppEntry> {
        let scheme = url.split(':').next()?.to_ascii_lowercase();
        self.sys.scheme_handler(&scheme).map(|p| program_app(&p))
    }

    fn process_names(&self, target: TargetBinding) -> Vec<String> {
        self.sys.process_image(target.pid).into_iter().collect()
    }

    fn launch(&mut self, target: &OpenTarget, front: bool) -> Result<&'static str, String> {
        let file = match target {
            OpenTarget::App(app) => app.launch.clone(),
            OpenTarget::Folder(path) => path.clone(),
            OpenTarget::Link(url) => {
                // Checked by the session already; never hand ShellExecute another scheme.
                skydive_client_core::open::link(url)
                    .map_err(String::from)?
                    .ok_or("open_invalid_url")?
            }
        };
        let call = ShellCall {
            verb: "open",
            file,
            show: if front { Show::Normal } else { Show::NoActivate },
            allow_foreground: front,
        };
        self.shell.execute(&call)?;
        Ok("launcher")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use skydive_client_core::open::{self, NeverTouch};
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    /// A fake Windows: a Start Menu on disk (a temp folder), App Paths,
    /// known folders and shortcut targets in memory.
    #[derive(Default)]
    struct FakeWin {
        start: Vec<PathBuf>,
        app_paths: Vec<(String, String)>,
        folders: HashMap<String, String>,
        targets: HashMap<String, String>,
        handlers: HashMap<String, String>,
        files: Vec<String>,
        images: HashMap<u32, String>,
    }

    impl WinSystem for FakeWin {
        fn start_menu_dirs(&self) -> Vec<PathBuf> {
            self.start.clone()
        }
        fn app_paths(&self) -> Vec<(String, String)> {
            self.app_paths.clone()
        }
        fn known_folder(&self, which: Folder) -> Option<String> {
            self.folders.get(&format!("{which:?}")).cloned()
        }
        fn system_dir(&self) -> Option<String> {
            Some("C:\\Windows\\System32".into())
        }
        fn shortcut_target(&self, lnk: &str) -> Option<String> {
            let name = Path::new(lnk).file_stem()?.to_str()?;
            self.targets.get(name).cloned()
        }
        fn scheme_handler(&self, scheme: &str) -> Option<String> {
            self.handlers.get(scheme).cloned()
        }
        fn process_image(&self, pid: u32) -> Option<String> {
            self.images.get(&pid).cloned()
        }
        fn is_folder(&self, path: &str) -> bool {
            self.folders.values().any(|f| f == path)
        }
        fn is_file(&self, path: &str) -> bool {
            self.files.iter().any(|f| f == path)
        }
    }

    #[derive(Default, Clone)]
    struct Recorder(Rc<RefCell<Vec<ShellCall>>>);

    impl Shell for Recorder {
        fn execute(&mut self, call: &ShellCall) -> Result<(), String> {
            self.0.borrow_mut().push(call.clone());
            Ok(())
        }
    }

    /// A Start Menu tree in a fresh temp folder: (relative path) per shortcut.
    fn start_menu(tag: &str, shortcuts: &[&str]) -> PathBuf {
        let root = std::env::temp_dir().join(format!("skydive-startmenu-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        for s in shortcuts {
            let p = root.join(s);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, b"L\0\0\0").unwrap();
        }
        root
    }

    fn fake(tag: &str) -> (WinOpener, Rc<RefCell<Vec<ShellCall>>>, PathBuf, PathBuf) {
        let common = start_menu(
            &format!("{tag}-common"),
            &[
                "Google Chrome.lnk",
                "Accessories/Notepad.lnk",
                "KeePass Password Safe 2/KeePass.lnk",
                "KeePass Password Safe 2/Uninstall KeePass.lnk",
                "Visual Studio Code/Visual Studio Code.lnk",
                "Zoom/Zoom Workplace.lnk",
                "Readme.txt",
            ],
        );
        let user = start_menu(&format!("{tag}-user"), &["Spotify.lnk", "Zoom/Zoom Workplace.lnk"]);
        let mut win = FakeWin {
            start: vec![common.clone(), user.clone()],
            app_paths: vec![
                (
                    "chrome.exe".into(),
                    "\"C:\\Program Files\\Google\\Chrome\\chrome.exe\"".into(),
                ),
                ("WINWORD.EXE".into(), "C:\\Office\\WINWORD.EXE".into()),
                ("chrome.exe".into(), "C:\\Other\\chrome.exe".into()),
            ],
            files: vec!["C:\\Windows\\System32\\calc.exe".into()],
            ..Default::default()
        };
        win.folders.insert("Profile".into(), "C:\\Users\\example".into());
        win.folders
            .insert("Downloads".into(), "C:\\Users\\example\\Downloads".into());
        win.folders.insert("Music".into(), "C:\\Users\\example\\Music".into());
        win.folders.insert("Videos".into(), "C:\\Users\\example\\Videos".into());
        win.targets.insert(
            "Google Chrome".into(),
            "C:\\Program Files\\Google\\Chrome\\chrome.exe".into(),
        );
        win.targets
            .insert("KeePass".into(), "C:\\Program Files\\KeePass\\KeePass.exe".into());
        win.handlers
            .insert("https".into(), "C:\\Program Files\\Firefox\\firefox.exe".into());
        win.images.insert(7, "C:\\Windows\\System32\\notepad.exe".into());
        let rec = Recorder::default();
        let calls = rec.0.clone();
        (WinOpener::new(Box::new(win), Box::new(rec)), calls, common, user)
    }

    fn resolve(o: &mut WinOpener, name: &str) -> Option<OpenTarget> {
        let cat = o.catalog();
        open::resolve(name, &cat, &|p| o.is_folder(p), &|a| o.describe(a))
    }

    fn app_name(t: Option<OpenTarget>) -> Option<String> {
        match t {
            Some(OpenTarget::App(a)) => Some(a.name),
            _ => None,
        }
    }

    #[test]
    fn the_start_menu_lists_shortcuts_common_first_and_skips_uninstallers() {
        let (mut o, _, common, user) = fake("list");
        let cat = o.catalog();
        let names: Vec<&str> = cat.apps.iter().map(|a| a.name.as_str()).collect();
        assert_eq!(
            names,
            [
                "Google Chrome",
                "Notepad",
                "KeePass",
                "Visual Studio Code",
                "Zoom Workplace",
                "Spotify",
                "Zoom Workplace",
                "Calculator",
                "chrome",
                "WINWORD"
            ]
        );
        assert!(cat.apps[0].launch.ends_with("Google Chrome.lnk"));
        assert_eq!(cat.style, PathStyle::Windows);
        assert_eq!(cat.home, "C:\\Users\\example");
        assert!(
            cat.folders
                .contains(&KnownFolder::new("movies", "C:\\Users\\example\\Videos"))
        );
        assert!(
            !cat.folders.iter().any(|f| f.name == "pictures"),
            "no such known folder here"
        );
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }

    #[test]
    fn app_paths_names_programs_by_file_and_the_first_wins() {
        let apps = app_paths_apps(&[
            ("chrome.exe".into(), "\"C:\\A\\chrome.exe\"".into()),
            ("Chrome.EXE".into(), "C:\\B\\chrome.exe".into()),
            ("tool".into(), "C:\\T\\tool.com".into()),
            ("empty.exe".into(), "  ".into()),
        ]);
        assert_eq!(apps.len(), 2);
        assert_eq!(
            (apps[0].name.as_str(), apps[0].program.as_deref()),
            ("chrome", Some("C:\\A\\chrome.exe"))
        );
        assert_eq!(apps[1].name, "tool");
    }

    #[test]
    fn names_resolve_with_the_macos_precedence() {
        let (mut o, _, common, user) = fake("resolve");
        // An exact shortcut name.
        assert_eq!(app_name(resolve(&mut o, "notepad")).as_deref(), Some("Notepad"));
        assert_eq!(app_name(resolve(&mut o, "Notepad.exe")).as_deref(), Some("Notepad"));
        // An exact App Paths or System32 name.
        assert_eq!(app_name(resolve(&mut o, "winword")).as_deref(), Some("WINWORD"));
        assert_eq!(app_name(resolve(&mut o, "calc")).as_deref(), Some("Calculator"));
        // Known folders after exact apps; "folder" asks for the folder.
        assert_eq!(
            resolve(&mut o, "Downloads"),
            Some(OpenTarget::Folder("C:\\Users\\example\\Downloads".into()))
        );
        assert_eq!(
            resolve(&mut o, "movies folder"),
            Some(OpenTarget::Folder("C:\\Users\\example\\Videos".into()))
        );
        assert_eq!(
            resolve(&mut o, "~\\Music"),
            Some(OpenTarget::Folder("C:\\Users\\example\\Music".into()))
        );
        // Loose: the shortcut and App Paths entry of Chrome are one program.
        assert_eq!(app_name(resolve(&mut o, "chro")).as_deref(), Some("Google Chrome"));
        assert_eq!(
            app_name(resolve(&mut o, "vs code")).as_deref(),
            Some("Visual Studio Code")
        );
        assert_eq!(app_name(resolve(&mut o, "spot")).as_deref(), Some("Spotify"));
        // The same shortcut in both Start Menus (no program known): the first.
        assert_eq!(app_name(resolve(&mut o, "zoom")).as_deref(), Some("Zoom Workplace"));
        // Never an uninstaller, and nothing for a name no app has.
        assert_eq!(app_name(resolve(&mut o, "uninstall keepass")), None);
        assert_eq!(resolve(&mut o, "photoshop"), None);
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }

    #[test]
    fn two_different_programs_are_ambiguous() {
        let common = start_menu("ambiguous", &["Microsoft Word.lnk", "Microsoft Excel.lnk"]);
        let mut win = FakeWin {
            start: vec![common.clone()],
            ..Default::default()
        };
        win.targets
            .insert("Microsoft Word".into(), "C:\\Office\\WINWORD.EXE".into());
        win.targets
            .insert("Microsoft Excel".into(), "C:\\Office\\EXCEL.EXE".into());
        let mut o = WinOpener::new(Box::new(win), Box::new(Recorder::default()));
        assert_eq!(resolve(&mut o, "microsoft"), None, "open_not_found: the model picks");
        assert_eq!(app_name(resolve(&mut o, "excel")).as_deref(), Some("Microsoft Excel"));
        let _ = std::fs::remove_dir_all(common);
    }

    #[test]
    fn describe_names_a_shortcuts_program_for_the_never_touch_check() {
        let (mut o, _, common, user) = fake("describe");
        let Some(OpenTarget::App(keepass)) = resolve(&mut o, "KeePass") else {
            panic!("KeePass resolves");
        };
        assert_eq!(
            keepass.program.as_deref(),
            Some("C:\\Program Files\\KeePass\\KeePass.exe")
        );
        assert!(NeverTouch::new(&["keepass.exe"]).matches_any(keepass.all_names()));
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }

    #[test]
    fn launches_go_through_shell_execute_open_with_no_parameters() {
        let (mut o, calls, common, user) = fake("launch");
        let Some(chrome) = resolve(&mut o, "Google Chrome") else {
            panic!()
        };
        assert_eq!(o.launch(&chrome, true), Ok("launcher"));
        o.launch(&OpenTarget::Folder("C:\\Users\\example\\Downloads".into()), false)
            .unwrap();
        o.launch(&OpenTarget::Link("https://example.com/?q=a&b=c".into()), false)
            .unwrap();
        let calls = calls.borrow();
        assert_eq!(
            calls[0],
            ShellCall {
                verb: "open",
                file: common.join("Google Chrome.lnk").to_string_lossy().into_owned(),
                show: Show::Normal,
                allow_foreground: true,
            }
        );
        assert_eq!(
            calls[1],
            ShellCall {
                verb: "open",
                file: "C:\\Users\\example\\Downloads".into(),
                show: Show::NoActivate,
                allow_foreground: false,
            }
        );
        assert_eq!(calls[2].file, "https://example.com/?q=a&b=c");
        // No call ever names a shell or a command line.
        for c in calls.iter() {
            let f = c.file.to_lowercase();
            assert!(!f.contains("cmd.exe") && !f.contains("powershell"), "{c:?}");
        }
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }

    #[test]
    fn a_link_with_another_scheme_never_reaches_shell_execute() {
        let (mut o, calls, common, user) = fake("scheme");
        for bad in [
            "file:///C:/Windows/System32/cmd.exe",
            "ms-settings:display",
            "https://user@example.org",
        ] {
            let err = o.launch(&OpenTarget::Link(bad.into()), true).unwrap_err();
            assert!(err.starts_with("open_"), "{bad}: {err}");
        }
        assert!(calls.borrow().is_empty());
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }

    #[test]
    fn link_handlers_and_the_target_process_are_named_by_their_program() {
        let (o, _, common, user) = fake("handler");
        let h = o.link_handler("https://example.com").unwrap();
        assert_eq!(h.name, "firefox");
        assert_eq!(h.program.as_deref(), Some("C:\\Program Files\\Firefox\\firefox.exe"));
        assert!(o.link_handler("mailto:a@example.com").is_none());
        let names = o.process_names(TargetBinding { pid: 7, start_time: 1 });
        assert_eq!(names, ["C:\\Windows\\System32\\notepad.exe"]);
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }

    /// The session with this opener in Private mode on Notepad, Background,
    /// KeePass on the never-touch list: every refusal comes before ShellExecute.
    #[test]
    fn the_session_refuses_never_touch_and_other_apps_before_shell_execute() {
        use skydive_client_core::privacy::CaptureScope;
        use skydive_client_core::protocol::Mode;
        use skydive_client_core::transport::{Transport, mem_pair};
        use skydive_client_core::{Client, ClientConfig, fakes};
        use std::time::Duration;

        let (opener, calls, common, user) = fake("session");
        let target = TargetBinding { pid: 7, start_time: 1 };
        let (mut backends, _h) = fakes::backends(Some(target));
        backends.open = Some(Box::new(opener));
        let (client_end, mut brain) = mem_pair();
        let mut cfg = ClientConfig::new("skydive-windows/0.1");
        cfg.mode = Mode::Background;
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: target,
            name: "notepad".into(),
        };
        let created = r#"{"type":"session.created","id":"e","session":"s_1","ts":1,
            "data":{"session":"s_1","brain":"skydive/0.1","never_touch":["KeePass.exe"]}}"#;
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
        // KeePass is listed by its program, which only the shortcut names.
        let r = open("KeePass", true);
        assert_eq!(r.error.unwrap().split(':').next(), Some("never_touch"));
        assert_eq!(open("Google Chrome", true).error.as_deref(), Some("off_target_app"));
        assert_eq!(open("Downloads", true).error.as_deref(), Some("off_target_app"));
        assert!(
            calls.borrow().is_empty(),
            "nothing reached ShellExecute: {:?}",
            calls.borrow()
        );
        // The shared app itself (its process is notepad.exe) opens, without focus.
        let r = open("Notepad", false);
        let observed = r.observed.unwrap();
        assert!(observed["via"] == "launcher" && observed["open"] == "app", "{observed}");
        let calls = calls.borrow();
        assert_eq!(calls.len(), 1);
        assert!(calls[0].file.ends_with("Notepad.lnk"));
        assert_eq!((calls[0].show, calls[0].allow_foreground), (Show::NoActivate, false));
        let _ = std::fs::remove_dir_all(common);
        let _ = std::fs::remove_dir_all(user);
    }
}
