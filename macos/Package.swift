// swift-tools-version: 6.0
// SkyDive macOS client. Builds with Command Line Tools only (no Xcode):
//   swift build && swift test
import Foundation
import PackageDescription

let v5: [SwiftSetting] = [.swiftLanguageMode(.v5)]

// With Command Line Tools only, swift-testing's Testing.framework lives outside
// the default search path. Add it only when xcode-select points at Command Line
// Tools and the framework is present (no-op under full Xcode).
let cltFrameworks = "/Library/Developer/CommandLineTools/Library/Developer/Frameworks"
func selectedDeveloperDir() -> String? {
    let task = Process()
    task.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
    task.arguments = ["-p"]
    let pipe = Pipe()
    task.standardOutput = pipe
    task.standardError = FileHandle.nullDevice
    do {
        try task.run()
    } catch {
        return nil
    }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    task.waitUntilExit()
    guard task.terminationStatus == 0, let path = String(data: data, encoding: .utf8) else { return nil }
    return URL(fileURLWithPath: path.trimmingCharacters(in: .whitespacesAndNewlines)).resolvingSymlinksInPath().path
}
let cltDeveloperDir = URL(fileURLWithPath: "/Library/Developer/CommandLineTools").resolvingSymlinksInPath().path
let hasCLTTesting = selectedDeveloperDir() == cltDeveloperDir
    && FileManager.default.fileExists(atPath: cltFrameworks + "/Testing.framework")
// The CLT copy of _Testing_Foundation ships without a module, so the
// Testing+Foundation cross-import overlay is turned off.
let testSwift: [SwiftSetting] = v5 + (hasCLTTesting
    ? [.unsafeFlags(["-F", cltFrameworks, "-Xfrontend", "-disable-cross-import-overlays"])] : [])
let testLink: [LinkerSetting] = hasCLTTesting ? [.unsafeFlags(["-F", cltFrameworks, "-Xlinker", "-rpath", "-Xlinker", cltFrameworks])] : []

let package = Package(
    name: "SkyDive",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "SkyDiveCore", targets: ["SkyDiveCore"]),
        .library(name: "SkyDiveDesktop", targets: ["SkyDiveDesktop"]),
        .executable(name: "SkyDiveApp", targets: ["SkyDiveApp"]),
        .executable(name: "skydive-agent", targets: ["skydive-agent"]),
        .executable(name: "FixtureApp", targets: ["FixtureApp"]),
    ],
    targets: [
        // Pure Foundation: protocol, parser, mapping, event planning, kill switch.
        .target(name: "SkyDiveCore", swiftSettings: [.swiftLanguageMode(.v6)]),
        // macOS frameworks: capture, audio, executor, input tap, overlay, session.
        .target(
            name: "SkyDiveDesktop",
            dependencies: ["SkyDiveCore"],
            swiftSettings: v5,
            linkerSettings: [
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("AppKit"),
                .linkedFramework("Carbon"),
                .linkedFramework("CoreAudio"),
                .linkedFramework("AudioToolbox"),
                .linkedFramework("ServiceManagement"),
            ]
        ),
        .executableTarget(
            name: "SkyDiveApp",
            dependencies: ["SkyDiveCore", "SkyDiveDesktop"],
            swiftSettings: v5,
            linkerSettings: [.linkedFramework("Carbon"), .linkedFramework("Security")]
        ),
        .executableTarget(name: "skydive-agent", dependencies: ["SkyDiveCore", "SkyDiveDesktop"], swiftSettings: v5),
        .executableTarget(name: "FixtureApp", swiftSettings: v5),
        .testTarget(name: "SkyDiveAppTests", dependencies: ["SkyDiveApp"], swiftSettings: testSwift, linkerSettings: testLink),
        .testTarget(name: "SkyDiveCoreTests", dependencies: ["SkyDiveCore"], swiftSettings: testSwift, linkerSettings: testLink),
        .testTarget(
            name: "SkyDiveDesktopTests", dependencies: ["SkyDiveCore", "SkyDiveDesktop"],
            swiftSettings: testSwift, linkerSettings: testLink),
    ]
)
