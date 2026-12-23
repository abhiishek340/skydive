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
/// file name of /proc/PID/exe. Empty off Linux.
pub fn names(pid: u32) -> Vec<String> {
    let mut out = Vec::new();
    if !cfg!(target_os = "linux") {
        return out;
    }
    if let Ok(comm) = std::fs::read_to_string(format!("/proc/{pid}/comm")) {
        out.push(comm.trim().to_string());
    }
    if let Ok(exe) = std::fs::read_link(format!("/proc/{pid}/exe"))
        && let Some(name) = exe_name(&exe.to_string_lossy())
        && !out.contains(&name)
    {
        out.push(name);
    }
    out.retain(|n| !n.is_empty());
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
