//! Process identity on Linux: a pid plus its start time from /proc, so a
//! reused pid never passes as the bound target.

use skydive_client_core::privacy::ProcessProbe;

/// Field 22 (starttime, clock ticks since boot) of /proc/<pid>/stat. The
/// command name (field 2) is in parentheses and may hold spaces or ')', so
/// parse after the last ')'.
pub fn start_time_from_stat(stat: &str) -> Option<u64> {
    let rest = &stat[stat.rfind(')')? + 1..];
    // rest starts at field 3 (state); starttime is field 22, so index 19 here.
    rest.split_whitespace().nth(19)?.parse().ok()
}

/// Reads /proc on Linux; on other systems it knows no process.
pub struct ProcProbe;

impl ProcessProbe for ProcProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        if cfg!(target_os = "linux") {
            std::fs::read_to_string(format!("/proc/{pid}/stat"))
                .ok()
                .as_deref()
                .and_then(start_time_from_stat)
        } else {
            None
        }
    }
}

/// The names a process answers to for `--private`: /proc/PID/comm and the
/// file name of /proc/PID/exe, ordered by [`ordered_names`]. Empty off Linux.
pub fn names(pid: u32) -> Vec<String> {
    if !cfg!(target_os = "linux") {
        return Vec::new();
    }
    let comm = std::fs::read_to_string(format!("/proc/{pid}/comm")).ok();
    let exe = std::fs::read_link(format!("/proc/{pid}/exe"))
        .ok()
        .map(|p| p.to_string_lossy().into_owned());
    ordered_names(comm.as_deref(), exe.as_deref())
}

/// The kernel keeps at most this many bytes of a process name in comm
/// (TASK_COMM_LEN, 16 with the NUL).
const COMM_MAX: usize = 15;

/// A process's names from its comm and exe link (either unreadable: None),
/// in the order spec/app-name-vectors.json gives: comm, then the exe file
/// name; but when comm is the kernel's 15-byte cut of the exe file name
/// (`gnome-terminal-` for gnome-terminal-server) the full name comes first.
/// The first is the app's name in a session (`target_app`, `frontmost_app`).
pub fn ordered_names(comm: Option<&str>, exe_link: Option<&str>) -> Vec<String> {
    let comm = comm.map(str::trim).filter(|c| !c.is_empty());
    let exe = exe_link.and_then(exe_name);
    let mut out: Vec<String> = Vec::new();
    match (comm, exe) {
        (Some(c), Some(e)) if c.len() == COMM_MAX && e.len() > COMM_MAX && e.starts_with(c) => {
            out.push(e);
            out.push(c.to_string());
        }
        (c, e) => {
            out.extend(c.map(str::to_string));
            if let Some(e) = e
                && !out.contains(&e)
            {
                out.push(e);
            }
        }
    }
    out
}

/// File name of an executable path; drops the " (deleted)" suffix /proc adds.
pub fn exe_name(path: &str) -> Option<String> {
    let path = path.strip_suffix(" (deleted)").unwrap_or(path);
    path.rsplit('/').next().filter(|n| !n.is_empty()).map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// spec/app-name-vectors.json, shared with `skydive run`'s reader of the
    /// app in front (engine/skydive/policy/front_app.py).
    fn vectors() -> serde_json::Value {
        let mut dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        loop {
            let p = dir.join("spec/app-name-vectors.json");
            if p.is_file() {
                return serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
            }
            assert!(dir.pop(), "spec/app-name-vectors.json not found");
        }
    }

    #[test]
    fn exe_names_follow_the_shared_vectors() {
        let cases = vectors()["linux"]["exe"].as_array().unwrap().clone();
        assert!(!cases.is_empty());
        for c in cases {
            let exe = c["exe"].as_str().unwrap();
            assert_eq!(exe_name(exe).as_deref(), c["name"].as_str(), "{exe}");
        }
    }

    /// P-32: the first name is the one the session reports for the app.
    #[test]
    fn process_names_follow_the_shared_vectors() {
        let cases = vectors()["linux"]["process"]["cases"].as_array().unwrap().clone();
        assert!(!cases.is_empty());
        for c in cases {
            let (comm, exe) = (c["comm"].as_str(), c["exe"].as_str());
            let want: Vec<String> = c["names"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n.as_str().unwrap().to_string())
                .collect();
            assert_eq!(ordered_names(comm, exe), want, "{comm:?} {exe:?}");
        }
    }

    #[test]
    fn exe_names() {
        assert_eq!(exe_name("/usr/bin/gedit"), Some("gedit".into()));
        assert_eq!(exe_name("/opt/app/bin/app (deleted)"), Some("app".into()));
        assert_eq!(exe_name("/"), None);
    }

    #[test]
    fn parses_start_time_even_with_odd_command_names() {
        let stat = "4242 (my app) (x)) S 1 4242 4242 0 -1 4194560 1000 0 0 0 12 3 0 0 20 0 4 0 987654 123456789 2000";
        assert_eq!(start_time_from_stat(stat), Some(987654));
        assert_eq!(start_time_from_stat("garbage"), None);
        assert_eq!(start_time_from_stat("1 (x) S 1 2"), None);
    }
}
