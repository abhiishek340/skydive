import Testing
@testable import SkyDiveApp

/// T10.3: the bundle command names the file and the app's brain log, and no key reaches the child.
@Test func theDiagnosticsCommandAndItsEnvironment() {
    #expect(Diagnostics.arguments(path: "/tmp/d.zip", brainLog: "/tmp/brain.log")
            == ["doctor", "--bundle", "/tmp/d.zip", "--brain-log", "/tmp/brain.log"])
    let env = Diagnostics.environment(["PATH": "/usr/bin", "OPENAI_API_KEY": "x", "SKYDIVE_MCP_TOKEN": "y", "HOME": "/h"])
    #expect(env == ["PATH": "/usr/bin", "HOME": "/h"])
    #expect(Diagnostics.contents.contains("Nothing is uploaded"))
}
