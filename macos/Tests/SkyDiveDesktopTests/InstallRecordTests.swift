import Darwin
import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// S-08: brain.json names the interpreter SkyDive runs, so a record another
/// user could have written is ignored.
@Suite struct InstallRecordTests {
    func record(mode: mode_t) throws -> URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("skydive-install-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        chmod(dir.path, 0o700)
        let url = dir.appendingPathComponent("brain.json")
        try Data(#"{"python":"/r/.venv/bin/python","root":"/r"}"#.utf8).write(to: url)
        chmod(url.path, mode)
        return url
    }

    @Test func aPrivateRecordIsRead() throws {
        let url = try record(mode: 0o600)
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        #expect(BrainProcess.readInstall(at: url) == BrainLaunch.Install(python: "/r/.venv/bin/python", root: "/r"))
    }

    @Test func aRecordOthersCanWriteIsIgnored() throws {
        let url = try record(mode: 0o666)
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        #expect(BrainProcess.readInstall(at: url) == nil)
    }

    @Test func aRecordInAFolderOthersCanWriteIsIgnored() throws {
        let url = try record(mode: 0o600)
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        chmod(url.deletingLastPathComponent().path, 0o777)
        #expect(BrainProcess.readInstall(at: url) == nil)
    }

    @Test func theOwnershipCheckIsTheOneInjected() throws {
        let url = try record(mode: 0o600)
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        #expect(BrainProcess.readInstall(at: url, safeItem: { _ in false }) == nil)
    }
}
