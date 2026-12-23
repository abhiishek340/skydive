import Foundation
import SkyDiveCore
import Testing
@testable import SkyDiveApp

/// The installer onboarding and Settings share, driven by a fake
/// `speech-model` tool that prints fixed lines. No brain, no model, no download.
@MainActor
@Suite(.serialized) struct SpeechModelsTests {
    let dir: URL

    init() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("ffspeech-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    /// A tool that answers `speech-model status|install <id>` with `script`.
    func models(_ script: String) throws -> SpeechModels {
        let tool = dir.appendingPathComponent("tool").path
        try ("#!/bin/sh\n" + script + "\n").write(toFile: tool, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool)
        let m = SpeechModels()
        m.tool = { (tool, $0) }
        return m
    }

    func wait(_ m: SpeechModels, until done: @escaping () -> Bool) async {
        for _ in 0..<500 where !done() { try? await Task.sleep(nanoseconds: 20_000_000) }
    }

    @Test func installReportsProgressAndHandsBackTheReadyModel() async throws {
        let m = try models("""
        case "$2" in
          status) echo "parakeet:v3 missing"; echo "whisper:small ready";;
          install) echo "progress 0.5"; sleep 0.2; echo "progress 1"; echo ready;;
        esac
        """)
        m.refresh()
        await wait(m) { m.state("whisper:small") == .ready }
        #expect(m.state("parakeet:v3") == .missing)
        var picked: String?
        // The status run may still be finishing: one tool at a time, so retry until it is accepted.
        for _ in 0..<250 where m.working == nil && picked == nil {
            m.install("parakeet:v3") { picked = "parakeet:v3" }
            if m.working == nil { try? await Task.sleep(nanoseconds: 20_000_000) }
        }
        #expect(m.working == "parakeet:v3" || picked == "parakeet:v3")
        await wait(m) { picked != nil }
        #expect(picked == "parakeet:v3")
        #expect(m.state("parakeet:v3") == .ready)
        #expect(m.working == nil)
    }

    @Test func aRejectedHashIsShownAndNothingIsSelected() async throws {
        let m = try models(#"echo "progress 0.9"; echo "error The downloaded file vocab.txt is not the expected one. Try again."; exit 1"#)
        var picked = false
        m.install("whisper:small") { picked = true }
        await wait(m) { m.working == nil }
        #expect(!picked)
        #expect(m.state("whisper:small") == .failed("The downloaded file vocab.txt is not the expected one. Try again."))
    }

    @Test func aPickDuringADownloadWaitsItsTurn() async throws {
        let m = try models(#"echo "progress 0.5"; sleep 0.3; echo "progress 1"; echo ready"#)
        var picked: [String] = []
        m.install("whisper:small") { picked.append("whisper:small") }
        #expect(m.working == "whisper:small")
        m.install("whisper:turbo") { picked.append("whisper:turbo") }
        #expect(m.queued == "whisper:turbo")
        #expect(m.state("whisper:turbo") == .checking)  // nothing starts until the first ends
        await wait(m) { picked.count == 2 }
        #expect(picked == ["whisper:small", "whisper:turbo"])
        #expect(m.queued == nil)
        #expect(m.working == nil)
    }

    @Test func cancelAlsoDropsTheQueuedDownload() async throws {
        let m = try models(#"echo "progress 0.1"; exec sleep 30"#)
        var picked = false
        m.install("whisper:small") { picked = true }
        m.install("whisper:turbo") { picked = true }
        #expect(m.queued == "whisper:turbo")
        m.cancel()
        #expect(m.queued == nil)
        try? await Task.sleep(nanoseconds: 200_000_000)
        #expect(m.working == nil)
        #expect(!picked)
    }

    @Test func cancelStopsTheToolAndTheModelIsMissing() async throws {
        let m = try models(#"echo "progress 0.1"; exec sleep 30"#)
        var picked = false
        m.install("whisper:turbo") { picked = true }
        await wait(m) { m.state("whisper:turbo") == .downloading(0.1) }
        m.cancel()
        #expect(m.working == nil)
        #expect(m.state("whisper:turbo") == .missing)
        try? await Task.sleep(nanoseconds: 200_000_000)
        #expect(!picked)
        #expect(m.state("whisper:turbo") == .missing)
    }
}

extension SpeechModelsTests {
    @Test func removeDuringAStatusCheckRunsOnceTheCheckEnds() async throws {
        let log = dir.appendingPathComponent("calls").path
        let m = try models("""
        echo "$2 $3" >> '\(log)'
        case "$2" in
          status) sleep 0.3; echo "whisper:small ready";;
          remove) echo removed;;
        esac
        """)
        m.refresh()  // the check is running
        await wait(m) { (try? String(contentsOfFile: log, encoding: .utf8))?.contains("status") == true }
        m.remove("whisper:small")
        #expect(m.working == "whisper:small")  // shown as under way, not dropped
        await wait(m) { (try? String(contentsOfFile: log, encoding: .utf8))?.contains("remove") == true && m.working == nil }
        #expect(try String(contentsOfFile: log, encoding: .utf8) == "status \nremove whisper:small\n")
        #expect(m.state("whisper:small") == .missing)
        #expect(m.pendingRemoval == nil)
    }
}
