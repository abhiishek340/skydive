import Foundation
import Testing
@testable import SkyDiveCore

/// `open "name"`: the line instant commands send for "open Safari" and
/// "open the Downloads folder" (engine/skydive/control/quick_commands.py).
@Suite struct OpenCommandTests {
    @Test func parses() throws {
        #expect(CommandParser.parse("open \"Safari\"")?.command == .open(target: "Safari"))
        #expect(CommandParser.parse("open \"~/Projects\"")?.command == .open(target: "~/Projects"))
        #expect(CommandParser.parse("open \"\"")?.command == nil)
        #expect(CommandParser.parse("Open the app and click Send") == nil)  // prose
        let c = Command.open(target: "Safari")
        #expect(c.verb == "open" && c.isMutating && c.point == nil)
        var held = HeldState()
        #expect(try EventPlanner.plan(c, mapping: nil, held: &held).isEmpty)  // no input events
    }

    let home = "/Homes/me"
    let folders: Set<String> = ["/Homes/me", "/Homes/me/Downloads", "/Homes/me/Desktop", "/Homes/me/Projects", "/Applications"]
    let apps: [String: [String]] = [
        "/Applications": ["Safari.app", "Visual Studio Code.app", "Notes.txt"],
        "/System/Applications": ["System Settings.app", "Notes.app"],
        "/System/Applications/Utilities": ["Terminal.app"],
    ]

    func resolve(_ name: String) -> OpenTarget? {
        OpenTarget.resolve(name, home: home, isFolder: { folders.contains($0) }, list: { apps[$0] ?? [] })
    }

    @Test func resolvesFoldersAndApps() {
        #expect(resolve("downloads") == .folder(path: "/Homes/me/Downloads"))
        #expect(resolve("Desktop") == .folder(path: "/Homes/me/Desktop"))
        #expect(resolve("home") == .folder(path: "/Homes/me"))
        #expect(resolve("applications") == .folder(path: "/Applications"))
        #expect(resolve("~/Projects") == .folder(path: "/Homes/me/Projects"))
        #expect(resolve("~") == .folder(path: "/Homes/me"))
        #expect(resolve("safari") == .app(path: "/Applications/Safari.app"))
        #expect(resolve("visual studio code") == .app(path: "/Applications/Visual Studio Code.app"))
        #expect(resolve("System Settings") == .app(path: "/System/Applications/System Settings.app"))
        #expect(resolve("terminal.app") == .app(path: "/System/Applications/Utilities/Terminal.app"))
        #expect(resolve("Notes") == .app(path: "/System/Applications/Notes.app"))  // never Notes.txt
    }

    @Test func refusesFilesMissingThingsAndTraversal() {
        #expect(resolve("Nonexistent") == nil)
        #expect(resolve("") == nil)
        #expect(resolve("~/Projects/../../../etc") == nil)  // standardized, not a known folder
        #expect(resolve("/etc/passwd") == nil)  // only plain folders, never files
        #expect(resolve("~/Downloads/../Desktop") == .folder(path: "/Homes/me/Desktop"))
        #expect(resolve("Utilities/Terminal") == nil)  // app names have no slash
        #expect(resolve("~someone") == nil)
    }
}

/// Which wins when a name is both an app and a home folder, and how loosely an
/// app name may be spoken. Fake app folders, home folders and running apps.
@Suite struct OpenPrecedenceTests {
    let home = "/Homes/me"
    let folders: Set<String> = [
        "/Homes/me", "/Homes/me/Downloads", "/Homes/me/Documents", "/Homes/me/Desktop", "/Homes/me/Music",
        "/Homes/me/Movies", "/Homes/me/Pictures", "/Homes/me/Public", "/Applications",
    ]
    var apps: [String: [String]] = [
        "/Applications": ["Google Chrome.app", "Visual Studio Code.app", "Safari.app", "GitHub Desktop.app",
                          "Microsoft Word.app", "zoom.us.app", "Photo Booth.app", "SkyDive.app"],
        "/System/Applications": ["Music.app", "Home.app", "Photos.app", "Notes.app", "TV.app"],
        "/System/Applications/Utilities": ["Terminal.app"],
    ]
    var running: [OpenTarget.RunningApp] = [
        .init(path: "/System/Library/CoreServices/Finder.app", names: ["com.apple.finder", "Finder", "Finder"]),
        .init(path: "/Users/Shared/Downloads/Cool Tool.app", names: ["com.example.cooltool", "Cool Tool", "cooltool"]),
    ]
    var bundleNames: [String: [String]] = ["/Applications/Visual Studio Code.app": ["Code"]]

    func resolve(_ name: String) -> OpenTarget? {
        OpenTarget.resolve(name, home: home, isFolder: { folders.contains($0) }, list: { apps[$0] ?? [] },
                           running: running, bundleNames: { bundleNames[$0] ?? [] })
    }

    @Test func anExplicitPathIsAlwaysAFolder() {
        #expect(resolve("~/Music") == .folder(path: "/Homes/me/Music"))
        #expect(resolve("/Homes/me/Music") == .folder(path: "/Homes/me/Music"))
        #expect(resolve("~") == .folder(path: "/Homes/me"))
        #expect(resolve("~/Safari") == nil)  // a path never falls back to an app
        #expect(resolve("Library/Music") == nil)  // a relative path is not resolved
        #expect(resolve("~me/Music") == nil)
    }

    @Test func folderSaysFolder() {
        #expect(resolve("Music folder") == .folder(path: "/Homes/me/Music"))
        #expect(resolve("music  FOLDER") == .folder(path: "/Homes/me/Music"))
        #expect(resolve("home folder") == .folder(path: "/Homes/me"))
        #expect(resolve("Downloads folder") == .folder(path: "/Homes/me/Downloads"))
        #expect(resolve("Safari folder") == nil)  // never the app
        #expect(resolve("folder") == nil)
    }

    @Test func appSaysApp() {
        #expect(resolve("Music app") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("Home application") == .app(path: "/System/Applications/Home.app"))
        #expect(resolve("music.app") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("Downloads app") == nil)  // never the folder
        #expect(resolve("Movies app") == nil)
    }

    @Test func anAppBeatsASameNamedHomeFolder() {
        #expect(resolve("Music") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("music") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("Home") == .app(path: "/System/Applications/Home.app"))
        // No Movies, Pictures or Downloads app here: those stay folders.
        #expect(resolve("Movies") == .folder(path: "/Homes/me/Movies"))
        #expect(resolve("Pictures") == .folder(path: "/Homes/me/Pictures"))
        #expect(resolve("Downloads") == .folder(path: "/Homes/me/Downloads"))
        #expect(resolve("Documents") == .folder(path: "/Homes/me/Documents"))
        #expect(resolve("applications") == .folder(path: "/Applications"))
    }

    @Test func aMoviesOrPicturesAppWinsWhenInstalled() {
        var t = self
        t.apps["/Applications", default: []] += ["Movies.app", "Pictures.app"]
        #expect(t.resolve("Movies") == .app(path: "/Applications/Movies.app"))
        #expect(t.resolve("pictures") == .app(path: "/Applications/Pictures.app"))
        #expect(t.resolve("Movies folder") == .folder(path: "/Homes/me/Movies"))
    }

    @Test func aFolderWithoutItsAppStillOpensWhenNoAppMatches() {
        var t = self
        t.apps = [:]
        t.running = []
        #expect(t.resolve("Music") == .folder(path: "/Homes/me/Music"))
        #expect(t.resolve("home") == .folder(path: "/Homes/me"))
    }

    @Test func runningAppsAndBundleNamesAreExactNames() {
        #expect(resolve("finder") == .app(path: "/System/Library/CoreServices/Finder.app"))
        #expect(resolve("com.example.cooltool") == .app(path: "/Users/Shared/Downloads/Cool Tool.app"))
        #expect(resolve("code") == .app(path: "/Applications/Visual Studio Code.app"))  // CFBundleName
        // A running app named like a folder beats the folder too.
        var t = self
        t.apps = [:]
        t.running = [.init(path: "/Volumes/X/Music.app", names: ["com.example.music", "Music"])]
        #expect(t.resolve("Music") == .app(path: "/Volumes/X/Music.app"))
    }

    @Test func exactAndCaseInsensitive() {
        #expect(resolve("safari") == .app(path: "/Applications/Safari.app"))
        #expect(resolve("SAFARI") == .app(path: "/Applications/Safari.app"))
        #expect(resolve("  Google   Chrome ") == .app(path: "/Applications/Google Chrome.app"))
        #expect(resolve("tv") == .app(path: "/System/Applications/TV.app"))  // short exact names still work
    }

    @Test func aUniqueWordPrefixFindsTheApp() {
        #expect(resolve("chrome") == .app(path: "/Applications/Google Chrome.app"))
        #expect(resolve("Chrome") == .app(path: "/Applications/Google Chrome.app"))
        #expect(resolve("vs code") == .app(path: "/Applications/Visual Studio Code.app"))
        #expect(resolve("VS Code") == .app(path: "/Applications/Visual Studio Code.app"))
        #expect(resolve("visual studio") == .app(path: "/Applications/Visual Studio Code.app"))
        #expect(resolve("studio code") == .app(path: "/Applications/Visual Studio Code.app"))
        #expect(resolve("word") == .app(path: "/Applications/Microsoft Word.app"))
        #expect(resolve("zoom") == .app(path: "/Applications/zoom.us.app"))
        #expect(resolve("cool") == .app(path: "/Users/Shared/Downloads/Cool Tool.app"))  // a running app
        #expect(resolve("term") == .app(path: "/System/Applications/Utilities/Terminal.app"))
        #expect(resolve("chrome app") == .app(path: "/Applications/Google Chrome.app"))
    }

    @Test func aWellKnownFolderBeatsALooseAppMatch() {
        // "GitHub Desktop" starts a word with "desktop": the Desktop folder still wins.
        #expect(resolve("desktop") == .folder(path: "/Homes/me/Desktop"))
        #expect(resolve("desktop app") == .app(path: "/Applications/GitHub Desktop.app"))
    }

    @Test func anAmbiguousOrWeakMatchIsNoMatch() {
        #expect(resolve("photo") == nil)  // Photos and Photo Booth: the model decides
        #expect(resolve("no") == nil)  // under three letters never matches loosely
        #expect(resolve("chrome code") == nil)  // words from two apps
        #expect(resolve("hrome") == nil)  // a word's start, never its middle
        #expect(resolve("vsc ode") == nil)
        var t = self
        t.apps["/Applications", default: []] += ["Google Chrome Canary.app"]
        #expect(t.resolve("chrome") == nil)
        #expect(t.resolve("google chrome") == .app(path: "/Applications/Google Chrome.app"))  // exact still wins
        // The same bundle running and installed counts once.
        t.running = [.init(path: "/Applications/Safari.app", names: ["com.apple.Safari", "Safari"])]
        #expect(t.resolve("safa") == .app(path: "/Applications/Safari.app"))
        // Two apps with one bundle name: no exact pick, and no loose one either.
        var u = self
        u.apps["/Applications", default: []] += ["Code - Insiders.app"]
        u.bundleNames["/Applications/Code - Insiders.app"] = ["Code"]
        #expect(u.resolve("code") == nil)
        #expect(u.resolve("visual studio code") == .app(path: "/Applications/Visual Studio Code.app"))
    }

    @Test func wordPrefixRules() {
        let w = OpenTarget.words
        #expect(OpenTarget.wordPrefix(w("vs code"), w("Visual Studio Code")))
        #expect(OpenTarget.wordPrefix(w("vsc"), w("Visual Studio Code")))
        #expect(!OpenTarget.wordPrefix(w("code vs"), w("Visual Studio Code")))  // in order
        #expect(OpenTarget.wordPrefix(w("v"), w("Visual Studio Code")))  // resolve asks for three letters
        #expect(!OpenTarget.wordPrefix(w("vsx"), w("Visual Studio Code")))
        #expect(!OpenTarget.wordPrefix([], w("Safari")))
    }
}
