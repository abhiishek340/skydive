import Foundation

/// An app, plain folder, web link or mail draft.
///
/// Pure: the file system and running apps are injected, so tests need no real
/// apps. Paths resolve only to existing plain folders (never a file, a package
/// or a program); names resolve to an app first and a well-known home folder
/// ("downloads", "desktop") after (see `resolve`). The client opens folders in
/// Finder and apps with NSWorkspace; nothing here launches anything.
public enum OpenTarget: Equatable, Sendable {
    case folder(path: String)
    case app(path: String)
    case link(url: URL, browser: URL?)

    public enum LinkError: String, Error {
        case scheme = "open_scheme_refused"
        case invalid = "open_invalid_url"
    }

    /// A refused scheme never falls through to an application lookup.
    public static func linkURL(_ name: String) throws -> URL? {
        let text = name.trimmingCharacters(in: .whitespaces)
        guard text.range(of: #"^[a-zA-Z][a-zA-Z0-9+.-]*:"#, options: .regularExpression) != nil else { return nil }
        let scheme = text.prefix { $0 != ":" }.lowercased()
        guard ["http", "https", "mailto"].contains(scheme) else { throw LinkError.scheme }
        guard text.count <= 200, !text.contains("\\"),
              let decoded = text.removingPercentEncoding,
              decoded.rangeOfCharacter(from: .controlCharacters) == nil,
              let url = URL(string: text, encodingInvalidCharacters: false),
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.user == nil, parts.password == nil else { throw LinkError.invalid }
        if scheme == "mailto" {
            guard parts.host == nil, parts.fragment == nil,
                  parts.percentEncodedPath.range(of: #"^[^@/:,;?&%]+@[\w.-]+$"#, options: .regularExpression) != nil,
                  (parts.queryItems ?? []).allSatisfy({ ["subject", "body"].contains($0.name.lowercased()) && $0.value != nil })
            else { throw LinkError.invalid }
        } else {
            guard let host = parts.percentEncodedHost, !host.isEmpty, !host.contains("%"),
                  parts.port.map({ (1...65535).contains($0) }) ?? true else { throw LinkError.invalid }
        }
        return url
    }

    /// Spoken folder names -> path under the home folder ("" = home itself),
    /// or an absolute path.
    public static let folders: [String: String] = [
        "home": "", "desktop": "Desktop", "documents": "Documents", "downloads": "Downloads",
        "pictures": "Pictures", "music": "Music", "movies": "Movies", "public": "Public",
        "applications": "/Applications",
    ]

    public static func appDirectories(home: String) -> [String] {
        ["/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
         home + "/Applications"]
    }

    /// A running app the resolver may pick: its bundle path and the names it
    /// answers to (bundle id, display name, executable name).
    public struct RunningApp: Equatable, Sendable {
        public var path: String
        public var names: [String]
        public init(path: String, names: [String]) {
            self.path = path
            self.names = names
        }
    }

    /// Which way a name resolves, and in what order:
    /// 1. A path (starts with / or ~, or has a slash) is only ever a folder.
    /// 2. "<name> folder" is only a folder; "<name> app" and "<name>.app" only an app.
    /// 3. An app named exactly that (case-insensitive): an `.app` in the app
    ///    folders, then a running app by bundle id, display name or executable,
    ///    then an app whose bundle name is that ("Code" is Visual Studio Code).
    ///    "open Music" is the Music app, not ~/Music.
    /// 4. A well-known home folder ("downloads", "music" with no Music app).
    /// 5. The one app whose name words start with the spoken words ("chrome"
    ///    is Google Chrome, "vs code" is Visual Studio Code). Two or more such
    ///    apps is no match: the brain hands that request to the model.
    ///
    /// - Parameters:
    ///   - isFolder: true when `path` is an existing plain folder (not a package).
    ///   - list: the entry names of a directory.
    ///   - running: the running apps.
    ///   - bundleNames: an app bundle's own names (CFBundleName, CFBundleDisplayName),
    ///     read only when no app has the exact name.
    public static func resolve(_ name: String, home: String, isFolder: (String) -> Bool,
                               list: (String) -> [String], running: [RunningApp] = [],
                               bundleNames: (String) -> [String] = { _ in [] }) -> OpenTarget? {
        let n = name.trimmingCharacters(in: .whitespaces)
        guard !n.isEmpty, !n.contains("\0") else { return nil }
        if n.hasPrefix("/") || n.hasPrefix("~") || n.contains("/") {
            guard n.hasPrefix("/") || n == "~" || n.hasPrefix("~/") else { return nil }  // never ~user or a relative path
            let raw = n.hasPrefix("~") ? home + n.dropFirst() : n
            let path = (raw as NSString).standardizingPath
            return isFolder(path) ? .folder(path: path) : nil
        }
        var q = n.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ")
        var wantFolder = true, wantApp = true
        if let base = strip(q, [" folder"]) {
            (q, wantApp) = (base, false)
        } else if let base = strip(q, [" application", " app", ".app"]) {
            (q, wantFolder) = (base, false)
        }
        guard !q.isEmpty else { return nil }
        let folder: String? = folders[q].flatMap { sub in
            let path = sub.hasPrefix("/") ? sub : sub.isEmpty ? home : home + "/" + sub
            return isFolder(path) ? path : nil
        }
        guard wantApp else { return folder.map { .folder(path: $0) } }

        // Exact: an installed app, then a running one, then a bundle name.
        let installed: [(path: String, stem: String)] = appDirectories(home: home).flatMap { dir in
            list(dir).filter { $0.lowercased().hasSuffix(".app") }.map { (dir + "/" + $0, String($0.dropLast(4))) }
        }
        if let hit = installed.first(where: { $0.stem.lowercased() == q }) { return .app(path: hit.path) }
        if let hit = running.first(where: { $0.names.contains { $0.lowercased() == q } }) { return .app(path: hit.path) }
        var own: [String: [String]] = [:]
        func names(_ path: String) -> [String] {
            if let known = own[path] { return known }
            let found = bundleNames(path)
            own[path] = found
            return found
        }
        let byBundleName = Set(installed.filter { names($0.path).contains { $0.lowercased() == q } }.map(\.path))
        if byBundleName.count == 1, let path = byBundleName.first { return .app(path: path) }

        if wantFolder, let folder { return .folder(path: folder) }

        // Close: the only app whose name words start with the spoken words.
        let query = words(q)
        guard query.joined().count >= 3 else { return nil }
        var hits = Set<String>()
        for app in installed where ([app.stem] + names(app.path)).contains(where: { wordPrefix(query, words($0)) }) {
            hits.insert((app.path as NSString).standardizingPath)
        }
        for app in running where app.names.contains(where: { wordPrefix(query, words($0)) }) {
            hits.insert((app.path as NSString).standardizingPath)
        }
        return hits.count == 1 ? hits.first.map { .app(path: $0) } : nil
    }

    private static func strip(_ s: String, _ suffixes: [String]) -> String? {
        for suffix in suffixes where s.hasSuffix(suffix) {
            return String(s.dropLast(suffix.count)).trimmingCharacters(in: .whitespaces)
        }
        return nil
    }

    static func words(_ s: String) -> [String] {
        s.lowercased().split { $0.isWhitespace || $0 == "-" || $0 == "." || $0 == "_" }.map(String.init)
    }

    /// The spoken words match consecutive words of the name: each is the start
    /// of one word ("chrome", "studio code"), or the initials of two or more
    /// ("vs" is Visual Studio).
    static func wordPrefix(_ query: [String], _ name: [String]) -> Bool {
        func from(_ qi: Int, _ wi: Int) -> Bool {
            if qi == query.count { return true }
            guard wi < name.count else { return false }
            let w = query[qi]
            if name[wi].hasPrefix(w), from(qi + 1, wi + 1) { return true }
            let end = wi + w.count
            return w.count >= 2 && end <= name.count
                && zip(w, name[wi..<end]).allSatisfy { $0 == $1.first } && from(qi + 1, end)
        }
        return !query.isEmpty && name.indices.contains { from(0, $0) }
    }
}
