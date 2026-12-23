import Foundation
import Testing
@testable import SkyDiveCore

/// P-14: `client.state.window_title`, the focused window's title of the
/// shared app (the frontmost app on the whole screen). Pure: no screen, no AX.
@Suite struct WindowTitleTests {
    static let whatsapp: Int32 = 10
    static let mail: Int32 = 20
    static let vault: Int32 = 30

    func read(_ pid: Int32, _ title: String?, name: String = "WhatsApp", bundle: String = "net.whatsapp.WhatsApp") -> WindowTitleRead {
        WindowTitleRead(pid: pid, name: name, bundleID: bundle, title: title)
    }

    @Test func cleaningStripsControlsAndCaps() {
        #expect(WindowTitle.limit == 200)
        #expect(WindowTitle.clean("  Anna\tLee\n- WhatsApp\u{7} ") == "Anna Lee - WhatsApp")
        #expect(WindowTitle.clean("Anna\u{202E}eeL\u{200F}") == "AnnaeeL")  // bidi controls go
        #expect(WindowTitle.clean("Anna\u{2028}Lee") == "Anna Lee")
        let long = WindowTitle.clean(String(repeating: "é", count: 500))
        #expect(long?.unicodeScalars.count == 200)
        #expect(WindowTitle.clean(String(repeating: "x", count: 199) + "\u{1F600}y")?.unicodeScalars.count == 200)
        let edge = String(repeating: "x", count: 199)
        #expect(WindowTitle.clean(edge + " y") == edge)  // no trailing space at the cap, words never run together
        for empty in [nil, "", "   ", "\u{0}\u{1b}\n", "\u{202E}"] as [String?] {
            #expect(WindowTitle.clean(empty) == nil)
        }
    }

    @Test func titleIsSentAndChangesAreSentOnTheirOwn() throws {
        var r = WindowTitleReporter()
        #expect(r.report(read(Self.whatsapp, "Anna Lee - WhatsApp"), current: Self.whatsapp, now: 0) == "Anna Lee - WhatsApp")
        #expect(r.report(read(Self.whatsapp, "Anna Lee - WhatsApp"), current: Self.whatsapp, now: 0.5) == "Anna Lee - WhatsApp")
        #expect(r.report(read(Self.whatsapp, "Bob - WhatsApp"), current: Self.whatsapp, now: 1.5) == "Bob - WhatsApp")
        // It goes into client.state, and its absence leaves the key out.
        var s = ClientState(held: [], frontmostApp: "WhatsApp", pointerX: 1, pointerY: 2)
        s.window_title = "Bob - WhatsApp"
        let json = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(s)) as? [String: Any])
        #expect(json["window_title"] as? String == "Bob - WhatsApp")
        s.window_title = nil
        let bare = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(s)) as? [String: Any])
        #expect(bare["window_title"] == nil)
    }

    @Test func changesWithinAnAppAreThrottled() {
        var r = WindowTitleReporter(interval: 1.0)
        #expect(r.report(read(Self.whatsapp, "Anna"), current: Self.whatsapp, now: 10) == "Anna")
        // A title that changes on every keystroke (an editor, a terminal) holds
        // the last one sent until the interval has passed.
        #expect(r.report(read(Self.whatsapp, "Anna •"), current: Self.whatsapp, now: 10.2) == "Anna")
        #expect(r.report(read(Self.whatsapp, "Anna ••"), current: Self.whatsapp, now: 10.9) == "Anna")
        #expect(r.report(read(Self.whatsapp, "Anna ••"), current: Self.whatsapp, now: 11.0) == "Anna ••")
        #expect(r.report(read(Self.whatsapp, "Bob"), current: Self.whatsapp, now: 11.1) == "Anna ••")
        // Another app's title is never held back: an old title never stands for it.
        let mail = read(Self.mail, "Inbox", name: "Mail", bundle: "com.apple.mail")
        #expect(r.report(mail, current: Self.mail, now: 11.2) == "Inbox")
        // Nothing to send goes at once too.
        #expect(r.report(nil, current: Self.mail, now: 11.3) == nil)
        #expect(r.report(read(Self.mail, "Inbox"), current: Self.mail, now: 11.4) == "Inbox")
    }

    @Test func titleIsCappedAndCleaned() {
        var r = WindowTitleReporter()
        let sent = r.report(read(Self.whatsapp, "Anna\u{1b}[2J " + String(repeating: "x", count: 900)), current: Self.whatsapp, now: 0)
        #expect(sent?.unicodeScalars.count == WindowTitle.limit)
        #expect(sent?.contains("\u{1b}") == false)
        #expect(r.report(read(Self.whatsapp, "\u{0}\u{7}"), current: Self.whatsapp, now: 5) == nil)
    }

    @Test func neverTouchAppsTitlesAreNeverSent() {
        let list = NeverTouchList(["1Password", "com.example.vault"])
        var r = WindowTitleReporter()
        let byName = read(Self.vault, "Anna's logins", name: "1Password 8", bundle: "com.1password.1password")
        #expect(r.report(byName, current: Self.vault, neverTouch: list, now: 0) == nil)
        let byID = read(Self.vault, "Anna's logins", name: "Vault", bundle: "com.example.vault")
        #expect(r.report(byID, current: Self.vault, neverTouch: list, now: 5) == nil)
        // Straight after a title of an app that is not on the list: still none.
        #expect(r.report(read(Self.whatsapp, "Anna"), current: Self.whatsapp, neverTouch: list, now: 6) == "Anna")
        #expect(r.report(byName, current: Self.vault, neverTouch: list, now: 6.1) == nil)
    }

    @Test func privateModeNeverSendsAnotherAppsTitle() {
        var r = WindowTitleReporter()
        let mail = read(Self.mail, "Anna - Inbox", name: "Mail", bundle: "com.apple.mail")
        // Sharing WhatsApp: Mail's title never goes, whatever is in front.
        #expect(r.report(mail, current: Self.mail, target: .some(Self.whatsapp), now: 0) == nil)
        #expect(r.report(mail, current: Self.whatsapp, target: .some(Self.whatsapp), now: 1) == nil)
        // The target not found (or exited): no title at all.
        #expect(r.report(read(Self.whatsapp, "Anna"), current: Self.whatsapp, target: .some(nil), now: 2) == nil)
        // The shared app's own title goes.
        #expect(r.report(read(Self.whatsapp, "Anna"), current: Self.whatsapp, target: .some(Self.whatsapp), now: 3) == "Anna")
    }

    @Test func aReadOfAnotherAppThanTheCurrentOneIsNotSent() {
        // A read that finished after the user switched apps describes the old
        // app: it never goes out beside the new one.
        var r = WindowTitleReporter()
        #expect(r.report(read(Self.whatsapp, "Anna"), current: Self.mail, now: 0) == nil)
        #expect(r.report(read(Self.whatsapp, "Anna"), current: nil, now: 1) == nil)
    }
}
