import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// S-16: right before typing, the client checks whether the focused element
/// is a password field (AXSecureTextField role or subrole, or, in Drive,
/// secure keyboard input on) and refuses a `type` line the brain did not
/// mark `secure_ok` with `secure_field`, so the brain asks first. Offline:
/// a fake focused element and a recording poster, nothing posted, and AX
/// typing is off wherever a real app could be reached.
@Suite struct SecureFieldTypingTests {
    static let password = Executor.FocusedRole(role: "AXTextField", subrole: "AXSecureTextField")
    static let search = Executor.FocusedRole(role: "AXTextField", subrole: "AXSearchField")

    func drive(_ focused: [Executor.FocusedRole], secureInput: Bool = false) -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, poster: poster)
        e.frontmostPID = { 999 }  // not SkyDive
        e.focusedForTyping = { _ in focused }
        e.secureEventInput = { secureInput }
        return (e, poster)
    }

    @Test func driveRefusesToTypeIntoAFocusedPasswordField() {
        let (e, poster) = drive([Self.password])
        let out = e.execute(.type(text: "hunter2"), mapping: nil)
        #expect(!out.ok && out.error?.hasPrefix("secure_field") == true)
        #expect(poster.log.isEmpty && e.postedCount == 0)
        // The refusal never carries the text, and plans nothing either.
        #expect(!(out.error ?? "").contains("hunter2") && out.planned.isEmpty)
        #expect(!out.observed.values.contains { $0.contains("hunter2") })
    }

    @Test func aRoleOfSecureTextFieldCountsToo() {
        let (e, poster) = drive([Executor.FocusedRole(role: "AXSecureTextField", subrole: "")])
        #expect(e.execute(.type(text: "hunter2"), mapping: nil).error?.hasPrefix("secure_field") == true)
        #expect(poster.log.isEmpty)
    }

    @Test func driveRefusesWhileSecureKeyboardInputIsOn() {
        // A password field has focus somewhere the AX read did not reach
        // (a web view), or Terminal's Secure Keyboard Entry is on.
        let (e, poster) = drive([], secureInput: true)
        #expect(e.execute(.type(text: "hunter2"), mapping: nil).error?.hasPrefix("secure_field") == true)
        #expect(poster.log.isEmpty)
    }

    @Test func secureOkLetsTheLineThrough() {
        let (e, poster) = drive([Self.password], secureInput: true)
        let out = e.execute(.type(text: "hunter2"), mapping: nil, secureOK: true)
        #expect(out.ok && out.via == "hid-events")
        #expect(poster.log.contains { $0.0.kind == .unicode && $0.0.text == "hunter2" })
    }

    @Test func anOrdinaryFieldTypesAsBefore() {
        let (e, poster) = drive([Self.search])
        #expect(e.execute(.type(text: "hunter2"), mapping: nil).ok)
        #expect(poster.log.contains { $0.0.kind == .unicode })
    }

    @Test func onlyTypedTextIsChecked() {
        // Keys and clicks are not typed text: the brain's gate covers them.
        let (e, _) = drive([Self.password], secureInput: true)
        #expect(e.execute(.press(keys: ["tab"]), mapping: nil).ok)
    }

    @Test func dryRunAndGuidePlanAsBefore() {
        for mode in [InputMode.dryRun, .guide] {
            let e = Executor(mode: mode, poster: RecordingPoster())
            e.focusedForTyping = { _ in [Self.password] }
            e.secureEventInput = { true }
            let out = e.execute(.type(text: "hunter2"), mapping: nil)
            #expect(out.error?.hasPrefix("secure_field") != true, "\(mode)")
        }
    }

    @Test func backgroundRefusesBeforeAnyAccessibilityWriteOrKey() {
        // Finder always runs; nothing reaches it: the refusal comes first,
        // and AX typing is off, so even without the check only the recording
        // poster would see keys.
        let poster = RecordingPoster()
        let e = Executor(mode: .background, targetApp: "com.apple.finder", poster: poster)
        e.preferAX = false
        var asked: [pid_t?] = []
        e.focusedForTyping = { pid in asked.append(pid); return [Self.password] }
        e.secureEventInput = { Issue.record("Background types into one app: the global flag is another app's"); return true }
        let out = e.execute(.type(text: "hunter2"), mapping: nil)
        #expect(!out.ok && out.error?.hasPrefix("secure_field") == true)
        #expect(poster.log.isEmpty && e.postedCount == 0)
        #expect(asked.count == 1 && asked[0] != nil)  // the target app's focused element
    }

    @Test func backgroundChecksTheTargetAppAndSkipsTheCheckWhenConfirmed() {
        let e = Executor(mode: .background, poster: RecordingPoster())
        e.focusedForTyping = { pid in pid == 42 ? [Self.password] : [Self.search] }
        e.secureEventInput = { true }
        #expect(e.secureTypingRefusal(pid: 42, secureOK: false)?.hasPrefix("secure_field") == true)
        #expect(e.secureTypingRefusal(pid: 42, secureOK: true) == nil)
        #expect(e.secureTypingRefusal(pid: 7, secureOK: false) == nil)
    }

    @Test func typeIntoAnElementThatIsAPasswordFieldIsRefusedAfterFocus() {
        for mode in [InputMode.background, .drive] {
            let poster = RecordingPoster()
            let e = Executor(mode: mode, targetApp: "FixtureApp", poster: poster)
            e.frontmostPID = { 42 }
            e.focusedForTyping = { _ in [Self.password] }
            e.secureEventInput = { false }
            var inserted = false
            let out = e.typeIntoElement("hunter2", pid: 42, mapping: nil, focus: { true },
                                        axInsert: { inserted = true; return ExecOutcome(ok: true, via: "ax-insert") },
                                        clickCenter: { ExecOutcome(ok: true, via: "stub-click") })
            #expect(!out.ok && out.error?.hasPrefix("secure_field") == true, "\(mode)")
            #expect(!inserted && poster.log.isEmpty, "\(mode)")
            // Confirmed: the AX insert runs.
            let ok = e.typeIntoElement("hunter2", pid: 42, mapping: nil, focus: { true }, secureOK: true,
                                       axInsert: { inserted = true; return ExecOutcome(ok: true, via: "ax-insert") },
                                       clickCenter: { ExecOutcome(ok: true, via: "stub-click") })
            #expect(ok.ok && inserted, "\(mode)")
        }
    }

    @Test func theConfirmedKeyFallbackOfAnElementLineKeepsTheFlag() {
        // `type #N` whose field takes no AX text falls back to keys through
        // execute: the flag travels with it, so the key path does not refuse.
        let (e, poster) = drive([Self.password], secureInput: true)
        let out = e.typeIntoElement("hunter2", pid: 999, mapping: nil, focus: { true }, secureOK: true,
                                    axInsert: { nil }, clickCenter: { ExecOutcome(ok: true, via: "stub-click") })
        #expect(out.ok && poster.log.contains { $0.0.kind == .unicode })
    }

    @Test func aTestPosterReadsNoRealFocus() {
        // Only an executor that can post to the OS reads the machine's focus
        // and secure keyboard input: other tests never depend on what has
        // focus where they run (a password field, Secure Keyboard Entry).
        let e = Executor(mode: .drive, poster: RecordingPoster())
        #expect(e.focusedForTyping(nil).isEmpty && !e.secureEventInput())
        #expect(e.secureTypingRefusal(pid: nil, secureOK: false) == nil)
    }

    @Test func theWireFieldDecodes() throws {
        let line = #"{"cmd_id":"c","line":"type \"x\"","mode":"background","secure_ok":true}"#
        let wire = try JSONDecoder().decode(WireCommand.self, from: Data(line.utf8))
        #expect(wire.secure_ok == true)
        let plain = try JSONDecoder().decode(WireCommand.self, from: Data(#"{"cmd_id":"c","line":"type \"x\""}"#.utf8))
        #expect(plain.secure_ok == nil)
    }
}
