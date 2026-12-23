import Testing
@testable import SkyDiveCore

/// skydive-agent's arguments: `COMMAND --help` must stop before the command runs.
@Suite struct AgentArgsTests {
    @Test(arguments: [
        ["--help"],
        ["-h"],
        ["--brain", "ws://127.0.0.1:8821", "--help"],
        ["--mode", "background", "--help", "--target-app", "FixtureApp"],
        ["--help=1"],
    ])
    func helpIsSeen(_ argv: [String]) {
        #expect(AgentArgs(argv).wantsHelp)
    }

    /// `connect --help` used to connect to the app's brain and stream the
    /// screen: no option ate the flag. A value that reads `--help` or `help`
    /// is not a request for help.
    @Test(arguments: [
        [String](),
        ["--brain", "ws://127.0.0.1:8821", "--mode", "background"],
        ["--text", "help"],
        ["--text", "--help"],
        ["click 10 20"],
    ])
    func noHelpWithoutTheFlag(_ argv: [String]) {
        #expect(!AgentArgs(argv).wantsHelp)
    }

    @Test func parsesOptionsFlagsAndLines() {
        let a = AgentArgs(["--app", "FixtureApp", "--in-app-frame", "--mode=dry-run", "click 1 2", "--once"])
        #expect(a.app == "FixtureApp")
        #expect(a.options["mode"] == "dry-run")
        #expect(a.flags == ["in-app-frame", "once"])
        #expect(a.positional == ["click 1 2"])
        #expect(AgentArgs(["--target-app", "Notes"]).app == "Notes")
    }

    /// `connect --queue-restore` (P-30) is a flag: it must not take the next
    /// argument as its value (`--queue-restore --brain URL` would otherwise
    /// drop the brain URL and connect to the app's brain).
    @Test func queueRestoreIsAFlag() {
        let a = AgentArgs(["--queue-restore", "--brain", "ws://127.0.0.1:8851", "--mode", "background"])
        #expect(a.flags.contains("queue-restore"))
        #expect(a.options["brain"] == "ws://127.0.0.1:8851")
        #expect(a.options["queue-restore"] == nil)
        #expect(!AgentArgs(["--brain", "ws://127.0.0.1:8851"]).flags.contains("queue-restore"))
    }
}
