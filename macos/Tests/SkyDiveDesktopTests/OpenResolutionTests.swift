import Foundation
import Testing
@testable import SkyDiveDesktop
@testable import SkyDiveCore

/// `open "name"` end to end on the executor with the real resolver over fake
/// app and home folders: the app wins over a same-named folder, loose names
/// find their app, and every refusal still runs on what the name resolved to.
/// Offline: `performOpen` is replaced, nothing opens.
@Suite struct OpenResolutionTests {
    final class Opens { var calls: [(OpenTarget, Bool)] = [] }

    static let home = "/Homes/me"
    static let folders: Set<String> = ["/Homes/me", "/Homes/me/Music", "/Homes/me/Downloads", "/Homes/me/Movies"]
    static let apps: [String: [String]] = [
        "/Applications": ["Google Chrome.app", "Visual Studio Code.app", "Safari.app", "SkyDive.app",
                          "1Password 8.app", "Photo Booth.app"],
        "/System/Applications": ["Music.app", "Home.app", "Photos.app"],
    ]

    func executor(_ mode: InputMode, target: String? = nil, opens: Opens) -> Executor {
        let e = Executor(mode: mode, targetApp: target)
        e.resolveOpen = { name in
            OpenTarget.resolve(name, home: Self.home, isFolder: { Self.folders.contains($0) },
                               list: { Self.apps[$0] ?? [] })
        }
        e.performOpen = { t, activate in
            opens.calls.append((t, activate))
            return nil
        }
        e.isOwnApp = { $0.hasSuffix("/SkyDive.app") }
        e.bundleApps = { path in
            [RunningAppInfo(name: URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent, bundleID: nil)]
        }
        return e
    }

    @Test func openMusicOpensTheAppAndTheMusicFolderOpensTheFolder() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        #expect(e.execute(.open(target: "Music"), mapping: nil).observed["open"] == "app")
        #expect(e.execute(.open(target: "Home"), mapping: nil).observed["open"] == "app")
        #expect(e.execute(.open(target: "Music folder"), mapping: nil).observed["open"] == "folder")
        #expect(e.execute(.open(target: "Movies"), mapping: nil).observed["open"] == "folder")  // no Movies app
        #expect(e.execute(.open(target: "Downloads"), mapping: nil).observed["open"] == "folder")
        #expect(opens.calls.map(\.0) == [
            .app(path: "/System/Applications/Music.app"), .app(path: "/System/Applications/Home.app"),
            .folder(path: "/Homes/me/Music"), .folder(path: "/Homes/me/Movies"), .folder(path: "/Homes/me/Downloads"),
        ])
    }

    @Test func looseNamesOpenTheirApp() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        for name in ["chrome", "vs code", "safari"] {
            #expect(e.execute(.open(target: name), mapping: nil).ok)
        }
        #expect(opens.calls.map(\.0) == [
            .app(path: "/Applications/Google Chrome.app"), .app(path: "/Applications/Visual Studio Code.app"),
            .app(path: "/Applications/Safari.app"),
        ])
    }

    @Test func anAmbiguousNameIsNotFoundSoTheModelDecides() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        #expect(e.execute(.open(target: "photo"), mapping: nil).error == "open_not_found")
        #expect(e.execute(.open(target: "Safari folder"), mapping: nil).error == "open_not_found")
        #expect(opens.calls.isEmpty)
    }

    @Test func refusalsRunOnTheResolvedApp() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        // A loose name that lands on SkyDive itself, or on a Never Touch app.
        #expect(e.execute(.open(target: "sky"), mapping: nil).error == Executor.ownAppRefusal)
        e.neverTouch = NeverTouchList(["1Password 8"])
        #expect(e.execute(.open(target: "1password"), mapping: nil).error == NeverTouchList.refusal)
        // A session bound to Safari opens neither another app nor a folder.
        let bound = executor(.drive, target: "Safari", opens: opens)
        #expect(bound.execute(.open(target: "Music"), mapping: nil).error == "off_target_app")
        #expect(bound.execute(.open(target: "Downloads"), mapping: nil).error == "off_target_app")
        #expect(bound.execute(.open(target: "safa"), mapping: nil).ok)
        #expect(opens.calls.map(\.0) == [.app(path: "/Applications/Safari.app")])
    }
}
